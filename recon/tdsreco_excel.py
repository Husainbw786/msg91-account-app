"""The TDS reconciliation workbook: the statement with live formulas, one sheet per result, proposed entries, flags,
every ledger row marked, and how each file was read. Written as plain XML so large results stay small in memory."""
from __future__ import annotations

import datetime as dt
import io
import re
import zipfile
from xml.sax.saxutils import escape

from .tdsreco import LATE, ROLES

TITLE, HEAD, AMT, DATE, BOLD, SUM, OK, AMBER, RED, GREY, WRAP, BLUE, NOTE = range(1, 14)
PLAIN = 20                                    # plain text, aligned to the top like the wrapped cells
_NEG = {AMT: 14, SUM: 17}                     # the same formats with a minus sign, by size (lakh / crore commas)


def _col(n: int) -> str:
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _style(p: int, s: int) -> int:
    return _NEG[s] + (2 if p <= -10 ** 9 else 1 if p <= -10 ** 7 else 0) if p < 0 and s in _NEG else s


def A(p):                                     # an amount cell, from paise
    return ("n", p / 100, _style(p, AMT))


def F(formula, p, s=AMT):                     # a formula with its value
    return ("f", formula, p / 100, _style(p, s))


def T(v, s=0):
    return ("t", v, s)


def D(iso):
    return ("n", (dt.date.fromisoformat(iso) - dt.date(1899, 12, 30)).days, DATE) if iso else None


def _tone(s: str) -> int:
    return OK if s.startswith("Matched") else AMBER if s.startswith("Partially") else BLUE if s.startswith("Awaiting") else GREY if s.startswith("Left out") else RED


def build_workbook(R: dict) -> bytes:
    t, X, E, J, src = R["totals"], R["lines"], R["entries"], R["adjustments"], R["sources"]
    sheets: list = []

    def grid(name, cols, rows, sums=()):
        body = [[T(c[0], HEAD) for c in cols], *rows]
        if rows and sums:
            last = []
            for i in range(len(cols)):
                if i in sums:
                    c = _col(i + 1)
                    val = sum((r[i][1] if r[i][0] == "n" else r[i][2]) for r in rows if r[i])
                    last.append(F(f"SUM({c}2:{c}{len(rows) + 1})", round(val * 100), SUM))
                else:
                    last.append(T("Total" if i == 0 else "", BOLD))
            body.append(last)
        if not rows:
            body.append([T("None", NOTE)])
        sheets.append((name, [c[1] for c in cols], body, f"A1:{_col(len(cols))}{len(rows) + 1}" if rows else None))

    many, n = len(src) > 1, len(X) + 1
    pc = [("Status", 33), ("Deductor", 44), ("TAN", 13), ("Name in ledger", 44)]
    if many:
        pc += [(f"TDS sheet {i}: {s['file']}", 18) for i, s in enumerate(src, 1)]
    c0 = len(pc)
    pc += [("26AS TDS used", 16), ("Booked in period", 16), ("Booked later", 16), ("Books less 26AS", 16), ("Matched", 16), ("Awaiting next 26AS", 16),
           ("Booked, not in 26AS", 16), ("Booked in excess", 16), ("In 26AS, not booked", 16), ("Booked short", 16), ("Rounding", 11), ("Unexplained", 12),
           ("How it was matched", 34), ("Confidence %", 11), ("Remark", 70)]
    at = lambda i: _col(c0 + i + 1)                                  # noqa: E731
    rows = []
    for r, x in enumerate(X, 2):
        g = lambda k, r=r: f"{at(k)}{r}"                             # noqa: E731
        rows.append([T(x["status"], _tone(x["status"])), T(x["party"]), T(x["tan"]), T(x["ledger"]),
                     *([A(x["by_sheet"].get(s["id"], 0)) for s in src] if many else []),
                     A(x["tax"]), A(x["in_period"]), A(x["later"]), F(f"{g(1)}+{g(2)}-{g(0)}", x["in_period"] + x["later"] - x["tax"]),
                     *(A(x[k]) for k in ("matched", "timing", "only_books", "excess", "only_tax", "short", "rounding")),
                     F(f"ROUND({g(3)}-{g(5)}-{g(6)}-{g(7)}+{g(8)}+{g(9)}-{g(10)},2)", 0),
                     T(x["basis"], WRAP), None if x["sure"] is None else ("n", x["sure"], 0), T(x["note"], WRAP)])
    grid("Party Reco", pc, rows, range(4, c0 + 12))
    lc = [("Ledger row", 10), ("Date", 12), ("Name in ledger", 48), ("Username / code", 28), ("Amount", 16), ("Status", 32), ("Matched deductor", 44), ("TAN", 13),
          ("How it was matched", 40), ("Confidence %", 12)]

    def ledger_row(e, amount=None, status=None, tone=None):
        st = status or e.get("status") or e["basis"]
        return [("n", e["row"], 0), D(e["date"]), T(e["name"]), T(e["user"]), A(e["amount"] if amount is None else amount), T(st, tone or _tone(st)),
                T(e.get("to") or e["official"]), T(e.get("to_tan") or e["tan"])]

    grid("Ledger Marked", lc, [ledger_row(e) + [T(e["basis"], WRAP), ("n", e["sure"], 0) if e["sure"] else None] for e in E], [4])

    # the statement, first in the workbook
    S = lambda i: f"SUM('Party Reco'!{at(i)}2:{at(i)}{n})"           # noqa: E731
    cover = R["covered_to"]
    st: list = [[T("TDS Reconciliation Statement", TITLE)],
                [T(f"26AS period covered: up to {'-'.join(reversed(cover.split('-')))} (from {R['covered_by']})" if cover
                   else "26AS period covered: not dated, so all entries are compared", NOTE)], [],
                [T("Particulars", HEAD), T("Parties", HEAD), T("Amount (₹)", HEAD)]]

    def line(label, count, cell, bold=False):
        st.append([T(label, BOLD if bold else 0), None if count is None else ("n", count, 0), cell])
        return len(st)

    cnt = lambda k: sum(1 for x in X if x[k])                        # noqa: E731
    r1 = line("Balance as per TDS Receivable ledger", None, F(f"SUM('Ledger Marked'!E2:E{len(E) + 1})+{t['opening'] / 100}", t["books"], SUM), True)
    line("Less: ledger entries waiting for the next 26AS", cnt("timing"), F("-" + S(5), -t["timing"]))
    line("Less: booked, but the deductor has not reported it", cnt("only_books"), F("-" + S(6), -t["only_books"]))
    line("Less: booked in excess of 26AS", cnt("excess"), F("-" + S(7), -t["excess"]))
    line("Add: in 26AS, not booked", cnt("only_tax"), F(S(8), t["only_tax"]))
    line("Add: booked short of 26AS", cnt("short"), F(S(9), t["short"]))
    line("Rounding differences", cnt("rounding"), F("-" + S(10), -t["rounding"]))
    if t["opening"]:
        line("Less: opening balance brought forward (earlier years)", None, A(-t["opening"]))
    if t["left_out"]:
        line("Less: ledger parties left out by your setting", None, A(-t["left_out"]))
    r3 = line("Reconciled balance", None, F(f"SUM(C{r1}:C{len(st)})", t["reconciled"], SUM), True)
    r4 = line("Balance as per 26AS" + (" (without the parties left out)" if t["left_tax"] else ""), cnt("tax"), F(S(0), t["tax"], SUM), True)
    st.append([T("Difference", BOLD), None, ("f", f"ROUND(C{r3}-C{r4},2)", t["difference"] / 100, RED if t["difference"] else SUM)])
    kind = lambda k: [a for a in J if a["type"] == k]                # noqa: E731
    js = lambda k: f"SUMIF('Adjustments'!A2:A{len(J) + 1},\"{k}\",'Adjustments'!F2:F{len(J) + 1})"     # noqa: E731
    st += [[], [T("Ledger after the proposed entries", HEAD), T("Entries", HEAD), T("Amount (₹)", HEAD)]]
    a1 = line("Balance as per TDS Receivable ledger", None, F(f"C{r1}", t["books"], SUM), True)
    line("Add: credits to book", len(kind("Book")), F(js("Book"), t["book"]))
    line("Less: entries to reverse", len(kind("Reverse")), F("-" + js("Reverse"), -t["reverse"]))
    line("Adjusted ledger balance", None, F(f"SUM(C{a1}:C{a1 + 2})", t["adjusted"], SUM), True)
    line("Of which on hold, to follow up with deductors", len(kind("Hold")), F(js("Hold"), t["hold"]))
    line("Of which waiting for the next 26AS", cnt("timing"), F(S(5), t["timing"]))
    st += [[], [T(h, HEAD) for h in ("Result by status", "Parties", "26AS TDS (₹)", "Ledger (₹)")]]
    st += [[T(k, _tone(k)), ("n", c["parties"], 0), A(c["tax"]), A(c["books"])] for k, c in R["counts"].items()]
    st += [[], [T(h, HEAD) for h in ("Checks", "Result", "Figure A (₹)", "Figure B (₹)", "Where")]]
    st += [[T(c["check"], WRAP), T("Pass" if c["ok"] else "FAIL", OK if c["ok"] else RED), A(c["a"]), A(c["b"]), T(c["where"], WRAP)] for c in R["checks"]]
    sheets.insert(0, ("Reconciliation", [58, 11, 20, 20, 60], st, None))

    def part(name, keep, amounts):
        grid(name, [("Status", 32), ("Deductor", 44), ("TAN", 13), ("Name in ledger", 44), *((a, 17) for a, _ in amounts), ("How it was matched", 34), ("Remark", 80)],
             [[T(x["status"], _tone(x["status"])), T(x["party"]), T(x["tan"]), T(x["ledger"]), *(A(f(x)) for _, f in amounts), T(x["basis"], WRAP), T(x["note"], WRAP)]
              for x in X if keep(x)], range(4, 4 + len(amounts)))

    f = lambda k: (lambda x: x[k])                                   # noqa: E731
    booked, wait = ("Booked", lambda x: x["in_period"] + x["later"]), ("Awaiting next 26AS", f("timing"))
    part("Matched", lambda x: x["status"].startswith("Matched"), [("26AS TDS", f("tax")), booked, ("Matched", f("matched")), wait])
    part("Partially Matched", lambda x: x["status"].startswith("Partially"),
         [("26AS TDS", f("tax")), booked, ("Matched", f("matched")), wait, ("Booked in excess", f("excess")), ("Booked short", f("short"))])
    part("In 26AS not in Books", f("only_tax"), [("Amount paid / credited", f("gross")), ("26AS TDS", f("tax"))])
    part("In Books not in 26AS", f("only_books"), [("Booked in period", f("only_books")), wait])
    by_id = {e["id"]: e for e in E}
    split = [x for x in X if x["timing"] and not x["in_period"] and x["status"] == "Partially matched"]
    grid("Awaiting 26AS", lc[:8], [ledger_row(e) for e in E if e.get("status") == LATE]
         + [ledger_row(by_id[x["entries"][0]], x["timing"], "Balance of a part-matched entry", AMBER) for x in split], [4])
    adj = []
    for a in J:
        hold, rev = a["type"] == "Hold", a["type"] == "Reverse" or a["amount"] < 0
        dr, cr = ("No entry", "No entry") if hold else (a["party"], "TDS Receivable") if rev else ("TDS Receivable", a["party"])
        adj.append([T(a["type"], OK if a["type"] == "Book" else BLUE if hold else AMBER), T(a["party"]), T(a["tan"]), T(dr), T(cr), A(a["amount"]), T(a["why"], WRAP), T(a["action"], WRAP)])
    grid("Adjustments", [("Type", 11), ("Deductor", 44), ("TAN", 13), ("Debit", 36), ("Credit", 36), ("Amount", 16), ("Reason", 56), ("What to do", 48)], adj)
    fl = [[T(q["kind"], BLUE if re.search("Reversed|after the covered", q["kind"]) else AMBER), T(q["party"]), T(q["tan"]), A(q["amount"]), T(q["detail"], WRAP)] for q in R["flags"]]
    if not any(re.search("Duplicate|Repeated", q["kind"]) for q in R["flags"]):
        fl.insert(0, [T("Duplicates", OK), T("No duplicate ledger entries or deductor rows found"), T(""), A(0), T("")])
    grid("Duplicates and Flags", [("Flag", 32), ("Party", 44), ("TAN", 13), ("Amount", 16), ("Detail", 90)], fl)

    head = lambda *h: [T(v, HEAD) for v in h]                        # noqa: E731
    label = lambda q: "; ".join(f"{k} = " + next((c["label"] for c in q["columns"] if c["col"] == n and c["label"]), f"column {_col(n)}") for k, n in q["cols"].items())     # noqa: E731
    info = [[T("How each sheet was read", TITLE)], head("File", "Sheet", "Used as", "Decided by", "Rows", "Total (₹)", "Columns")]
    info += [[T(q["file"], WRAP), T(q["sheet"]), T(ROLES[q["role"]]), T(q["role_by"], WRAP), T(f"{q['records']}" + (f" + {q['lines']} lines" if q["lines"] else "")),
              A(q["total"]) if q["role"] in ("tax_statement", "books") else None,
              T(label(q) + (f". {q['hidden']} hidden rows were included." if q["hidden"] else ""), WRAP)] for q in R["tables"]]
    info += [[], [T("TDS sheets compared", TITLE)], head("File", "Sheet", "Use", "", "Deductors", "Total (₹)", "Dates")]
    info += [[T(s["file"], WRAP), T(s["sheet"]), T("Same statement, used as a cross-check" if s["copy"] else "Used", WRAP), None, ("n", s["parties"], 0), A(s["total"]),
              T(f"{s['from']} to {s['to']}" if s["from"] else "No dates")] for s in src]
    if R["ai_log"]:
        info += [[], [T("Names matched by AI", TITLE)], head("Name in ledger", "Deductor suggested", "Confidence %", "", "", "", "Reason and result")]
        info += [[T(a["ledger"], WRAP), T(a["deductor"], WRAP), ("n", a["confidence"], 0), None, None, None,
                  T(("Used, please confirm. " if a["used"] else "Not used, for your review. ") + a["reason"], WRAP)] for a in R["ai_log"]]
    ru = R["rules"]
    info += [[], [T("Settings used", TITLE)], [T("Ignore differences up to (₹)"), ("n", ru["tolerance"] / 100, 0)],
             [T("Left out"), T(", ".join(ru["ignore_parties"]) or "None", WRAP)],
             [T("Same party, two names"), T("; ".join(f"{a} = {b}" for a, b in ru["same_party"]) or "None", WRAP)]]
    sheets.append(("How It Was Read", [40, 30, 24, 18, 18, 18, 90], info, None))
    return _write(sheets)


# ------------------------------------------------------------------------------------------------ xlsx parts
_NS = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
_RN = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PK = "http://schemas.openxmlformats.org/package/2006"
_XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'


def _esc(s) -> str:
    return escape(re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(s))[:32000], {'"': "&quot;"})


def _cell(c, ref: str) -> str:
    if c is None:
        return ""
    if c[0] == "t" and not c[1] and not c[-1]:
        return ""
    s = f' s="{c[-1] or PLAIN}"'
    if c[0] == "f":
        return f'<c r="{ref}"{s}><f>{_esc(c[1])}</f><v>{c[2]}</v></c>'
    if c[0] == "n":
        return f'<c r="{ref}"{s}><v>{c[1]}</v></c>'
    return f'<c r="{ref}"{s} t="inlineStr"><is><t xml:space="preserve">{_esc(c[1])}</t></is></c>' if c[1] else f'<c r="{ref}"{s}/>'


def _styles() -> str:
    font = lambda x, c, z=10: f'<font>{x}<sz val="{z}"/><color rgb="FF{c}"/><name val="Arial"/></font>'          # noqa: E731
    fonts = [font("", "1F2933"), font("<b/>", "1F2933", 15), font("<b/>", "FFFFFF"), font("<b/>", "1F2933"), font("<i/>", "5F6B7A")]
    fills = ['<fill><patternFill patternType="none"/></fill>', '<fill><patternFill patternType="gray125"/></fill>'] + [
        f'<fill><patternFill patternType="solid"><fgColor rgb="FF{c}"/></patternFill></fill>' for c in ("1F3A5F", "DCEFE1", "FCEBC8", "F8D9D6", "E7EAEE", "DAE7F6")]
    lakh, crore = r"##\,##\,##0.00", r"##\,##\,##\,##0.00"
    fmts = [f"[>=10000000]{crore};[>=100000]{lakh};#,##0.00", r"dd\-mmm\-yyyy", r"#,##0.00;\-#,##0.00", rf"#,##0.00;\-{lakh}", rf"#,##0.00;\-{crore}"]
    xf = lambda fo=0, fi=0, nf=0, bo=0, wrap=0: (f'<xf numFmtId="{nf}" fontId="{fo}" fillId="{fi}" borderId="{bo}" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" '      # noqa: E731
                                                 f'applyBorder="1" applyAlignment="1"><alignment vertical="top"{" wrapText=" + chr(34) + "1" + chr(34) if wrap else ""}/></xf>')
    xfs = [xf(), xf(1), xf(2, 2, wrap=1), xf(nf=164), xf(nf=165), xf(3), xf(3, nf=164, bo=1), xf(fi=3), xf(fi=4), xf(fi=5), xf(fi=6), xf(wrap=1), xf(fi=7), xf(4),
           xf(nf=166), xf(nf=167), xf(nf=168), xf(3, nf=166, bo=1), xf(3, nf=167, bo=1), xf(3, nf=168, bo=1), xf()]
    return (f'{_XML}<styleSheet {_NS}><numFmts count="{len(fmts)}">' + "".join(f'<numFmt numFmtId="{164 + i}" formatCode="{_esc(f)}"/>' for i, f in enumerate(fmts))
            + f'</numFmts><fonts count="{len(fonts)}">{"".join(fonts)}</fonts><fills count="{len(fills)}">{"".join(fills)}</fills><borders count="2"><border/><border><left/><right/>'
              '<top style="thin"><color rgb="FF5F6B7A"/></top><bottom/></border></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
              f'<cellXfs count="{len(xfs)}">{"".join(xfs)}</cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')


def _write(sheets: list) -> bytes:
    ct = "application/vnd.openxmlformats-officedocument.spreadsheetml."
    ids = range(1, len(sheets) + 1)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", f'{_XML}<Types xmlns="{_PK}/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   f'<Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="{ct}sheet.main+xml"/>'
                   f'<Override PartName="/xl/styles.xml" ContentType="{ct}styles+xml"/>'
                   + "".join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="{ct}worksheet+xml"/>' for i in ids) + "</Types>")
        z.writestr("_rels/.rels", f'{_XML}<Relationships xmlns="{_PK}/relationships"><Relationship Id="rId1" Type="{_RN}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        names = "".join(f'<definedName name="_xlnm._FilterDatabase" localSheetId="{i}" hidden="1">\'{_esc(s[0])}\'!{re.sub(r"([A-Z]+)([0-9]+)", r"$\1$\2", s[3])}</definedName>'
                        for i, s in enumerate(sheets) if s[3])
        z.writestr("xl/workbook.xml", f'{_XML}<workbook {_NS} xmlns:r="{_RN}"><sheets>' + "".join(f'<sheet name="{_esc(s[0])}" sheetId="{i}" r:id="rId{i}"/>' for i, s in zip(ids, sheets))
                   + "</sheets>" + (f"<definedNames>{names}</definedNames>" if names else "") + '<calcPr calcId="191029" fullCalcOnLoad="1"/></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", f'{_XML}<Relationships xmlns="{_PK}/relationships">'
                   + "".join(f'<Relationship Id="rId{i}" Type="{_RN}/worksheet" Target="worksheets/sheet{i}.xml"/>' for i in ids)
                   + f'<Relationship Id="rId{len(sheets) + 1}" Type="{_RN}/styles" Target="styles.xml"/></Relationships>')
        z.writestr("xl/styles.xml", _styles())
        for i, (_name, widths, rows, flt) in zip(ids, sheets):
            pane = '<pane xSplit="2" ySplit="1" topLeftCell="C2" activePane="bottomRight" state="frozen"/>' if i > 1 and i < len(sheets) else ""
            cols = "".join(f'<col min="{k}" max="{k}" width="{w}" customWidth="1"/>' for k, w in enumerate(widths, 1))
            body = "".join(f'<row r="{r}">{"".join(_cell(c, f"{_col(k)}{r}") for k, c in enumerate(row, 1))}</row>' for r, row in enumerate(rows, 1))
            z.writestr(f"xl/worksheets/sheet{i}.xml", f'{_XML}<worksheet {_NS}><sheetPr><pageSetUpPr fitToPage="1"/></sheetPr><sheetViews><sheetView showGridLines="0" workbookViewId="0"'
                       f'{" tabSelected=" + chr(34) + "1" + chr(34) if i == 1 else ""}>{pane}</sheetView></sheetViews><cols>{cols}</cols><sheetData>{body}</sheetData>'
                       + (f'<autoFilter ref="{flt}"/>' if flt else "") + '<pageSetup paperSize="9" orientation="landscape" fitToWidth="1" fitToHeight="0"/></worksheet>')
    return buf.getvalue()
