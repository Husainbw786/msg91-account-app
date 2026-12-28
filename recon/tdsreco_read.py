"""TDS reconciliation, step 1: read workbooks and find the tables in them.

Understands Form 26AS / Annual Tax Statement downloads (deductor rows with transaction rows nested under them),
working copies of it, name lists and TDS receivable ledgers, whatever their column names. Rules only: no AI and no
network. Cells are kept as (column number, value); nothing here decides what an amount means.

A small xlsx reader is used instead of openpyxl because an Annual Tax Statement has thousands of merged cells and
the server has 256 MB of memory.
"""
from __future__ import annotations

import csv
import datetime as dt
import html
import io
import re
import zipfile
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Optional

MAX_XML = 60 * 1024 * 1024               # unpacked size of one sheet; keeps a zip bomb from filling the memory
TAN = re.compile(r"^[A-Z]{4}\d{5}[A-Z]$")
FIELD_LABELS = {"party": "Party name", "tan": "TAN", "user": "Username / customer code", "date": "Date",
                "tax": "TDS amount", "gross": "Amount paid / credited", "debit": "Debit", "credit": "Credit",
                "amount": "Amount", "status": "Booking status", "section": "Section", "doc": "Invoice / voucher no."}


class UnreadableFile(ValueError):
    """The file cannot be read; the message is shown to the user."""


# ------------------------------------------------------------------------------------------------ cell values
def paise(v: Any) -> Optional[int]:
    """'₹ 1,23,456.00', '(4,321.00)', '500.00 Cr' or a number, in whole paise. None when it is not an amount."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return int((Decimal(repr(v)) * 100).quantize(Decimal(1), ROUND_HALF_UP))
    s = re.sub(r"₹|rs\.?|inr|,|\s", "", str(v), flags=re.I)
    sign = 1
    if re.fullmatch(r"\(.*\)", s):
        sign, s = -1, s[1:-1]
    if re.search(r"cr\.?$", s, re.I):
        sign = -sign
    s = re.sub(r"(dr|cr)\.?$", "", s, flags=re.I)
    if not re.fullmatch(r"[-+]?[0-9]+(\.[0-9]+)?", s):
        return None
    return sign * int((Decimal(s) * 100).quantize(Decimal(1), ROUND_HALF_UP))


_MON = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
_DATE = re.compile(r"^(\d{1,2})[-/. ]([A-Za-z]{3,9}|\d{1,2})[-/. ,]+(\d{4}|\d{2})$")


def iso_date(v: Any) -> Optional[str]:
    """A date cell or text (Indian day-first) as YYYY-MM-DD."""
    s = str(v if v is not None else "").strip()
    if re.match(r"^\d{4}-\d\d-\d\d", s):
        return s[:10]
    m = _DATE.match(s)
    if not m:
        return None
    d, mon, y = int(m[1]), m[2], m[3]
    if mon.isdigit():
        mo = int(mon)
    else:
        mo = _MON.index(mon[:3].lower()) + 1 if mon[:3].lower() in _MON else 0
    if mo > 12 and d <= 12:
        d, mo = mo, d
    try:
        return dt.date(int("20" + y if len(y) == 2 else y), mo, d).isoformat()
    except ValueError:
        return None


# ------------------------------------------------------------------------------------------------ xlsx / xls / csv
_ERRORS = re.compile(r"^#(N/A|REF!|VALUE!|NAME\?|DIV/0!|NULL!|NUM!)$")
_TAG = re.compile(r"<(?:\w+:)?(row|c)(\s[^>]*?)?(/?)>")
_CLOSE_C = re.compile(r"</(?:\w+:)?c>")
_V = re.compile(r"<(?:\w+:)?v(?:\s[^>]*)?>(.*?)</(?:\w+:)?v>", re.S)
_T = re.compile(r"<(?:\w+:)?t(?:\s[^>]*)?>(.*?)</(?:\w+:)?t>", re.S)
_RPH = re.compile(r"<(?:\w+:)?rPh.*?</(?:\w+:)?rPh>", re.S)


def _attr(s: str, k: str) -> Optional[str]:
    m = re.search(r'(?:^|\s)' + re.escape(k) + r'="([^"]*)"', s)
    return m[1] if m else None


def _texts(x: str) -> str:
    return "".join(html.unescape(t) for t in _T.findall(_RPH.sub("", x)))


def _clean(v: Any) -> Any:
    if isinstance(v, str):
        v = v.strip()
        return None if not v or _ERRORS.match(v) else v
    return v


def _col(ref: str) -> int:
    n = 0
    for ch in ref:
        if ch.isalpha():
            n = n * 26 + ord(ch.upper()) - 64
    return n


def _read_xlsx(data: bytes) -> list[dict]:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        names = {i.filename: i.file_size for i in z.infolist()}
    except zipfile.BadZipFile:
        raise UnreadableFile("the Excel file is damaged. Open it in Excel, save it again and upload it.")

    def get(name: str) -> str:
        if name not in names:
            return ""
        if names[name] > MAX_XML:
            raise UnreadableFile("a sheet in this workbook is too large. Keep only the needed rows, or save the sheet as CSV.")
        return z.read(name).decode("utf-8", "replace")

    if "xl/workbook.xml" not in names:
        raise UnreadableFile("this is not an Excel workbook, or it is protected with a password.")
    sst = [_texts(x) for x in re.findall(r"<(?:\w+:)?si>(.*?)</(?:\w+:)?si>", get("xl/sharedStrings.xml"), re.S)]
    st = get("xl/styles.xml")
    custom = {_attr(m, "numFmtId"): html.unescape(_attr(m, "formatCode") or "")
              for m in re.findall(r"<(?:\w+:)?numFmt(\s[^>]*)>", st)}
    block = re.search(r"<(?:\w+:)?cellXfs.*?</(?:\w+:)?cellXfs>", st, re.S)
    dates = []
    for x in re.findall(r"<(?:\w+:)?xf(\s[^>]*)>", block[0] if block else ""):
        fid = _attr(x, "numFmtId") or "0"
        code = re.sub(r'\[[^\]]*\]|"[^"]*"|\\.', "", custom.get(fid, ""))
        dates.append(14 <= int(fid) <= 22 or bool(re.search(r"[dy]", code, re.I)))
    wb = get("xl/workbook.xml")
    epoch = 1462 if re.search(r'date1904="(1|true)"', wb) else 0
    rels = {_attr(m, "Id"): _attr(m, "Target") or "" for m in
            re.findall(r"<(?:\w+:)?Relationship(\s[^>]*)>", get("xl/_rels/workbook.xml.rels"))}
    out = []
    for m in re.findall(r"<(?:\w+:)?sheet(\s[^>]*)>", wb):
        target = rels.get(_attr(m, "r:id"), "")
        xml = get(target[1:] if target.startswith("/") else "xl/" + target)
        rows: list = []
        r = c = hidden = pos = 0
        cur: Optional[list] = None
        while True:
            t = _TAG.search(xml, pos)
            if not t:
                break
            pos, a = t.end(), t[2] or ""
            if t[1] == "row":
                r, c, cur = int(_attr(a, "r") or r + 1), 0, None
                hidden += bool(re.search(r'hidden="(1|true)"', a))
                continue
            ref = _attr(a, "r")
            c = _col(ref) if ref else c + 1
            if t[3]:
                continue
            end = _CLOSE_C.search(xml, pos)
            if not end:
                break
            body, pos = xml[pos:end.start()], end.end()
            ty = _attr(a, "t")
            if ty == "e":
                continue
            vm = _V.search(body)
            v: Any = _texts(body) if ty == "inlineStr" else vm[1] if vm else None
            if v is None or v == "":
                continue
            if ty == "s":
                v = sst[int(v)] if int(v) < len(sst) else None
            elif ty == "str":
                v = html.unescape(v)
            elif ty not in ("inlineStr", "b"):
                try:
                    v = float(v)
                except ValueError:
                    pass
                else:
                    s = int(_attr(a, "s") or 0)
                    if s < len(dates) and dates[s] and 20000 < v < 80000:
                        v = (dt.date(1899, 12, 30) + dt.timedelta(days=int(v) + epoch)).isoformat()
            v = _clean(v)
            if v is None:
                continue
            if cur is None:
                cur = []
                rows.append((r, cur))
            cur.append((c, v))
        out.append({"sheet": html.unescape(_attr(m, "name") or ""), "rows": rows, "hidden": hidden})
    return out


def _read_xls(data: bytes) -> list[dict]:
    import xlrd
    try:
        wb = xlrd.open_workbook(file_contents=data)
    except Exception:
        raise UnreadableFile("this .xls file could not be read. Save it as .xlsx and upload it again.")
    out = []
    for ws in wb.sheets():
        rows = []
        for i in range(ws.nrows):
            cells = []
            for j in range(ws.ncols):
                ty, v = ws.cell_type(i, j), ws.cell_value(i, j)
                if ty in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK, xlrd.XL_CELL_ERROR):
                    continue
                if ty == xlrd.XL_CELL_DATE:
                    try:
                        v = xlrd.xldate_as_datetime(v, wb.datemode).date().isoformat()
                    except Exception:
                        pass
                v = _clean(v)
                if v is not None:
                    cells.append((j + 1, v))
            if cells:
                rows.append((i + 1, cells))
        out.append({"sheet": ws.name, "rows": rows, "hidden": 0})
    return out


def _read_csv(data: bytes) -> list[dict]:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = data.decode("utf-16", "replace")
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1252", "replace")
    head = text[:2000]
    delim = max([",", "\t", ";", "|"], key=head.count)
    csv.field_size_limit(1_000_000)
    rows = []
    try:
        for i, line in enumerate(csv.reader(io.StringIO(text, newline=""), delimiter=delim), 1):
            cells = [(j, v.strip()) for j, v in enumerate(line, 1) if _clean(v) is not None]
            if cells:
                rows.append((i, cells))
    except csv.Error:
        raise UnreadableFile("this CSV file could not be read. Save it as .xlsx and upload it again.")
    return [{"sheet": "csv", "rows": rows, "hidden": 0}]


def read_sheets(data: bytes) -> list[dict]:
    """Every sheet of an xlsx, xls or csv file: [{sheet, rows: [(row number, [(column, value)])], hidden}]."""
    if data[:2] == b"PK":
        return _read_xlsx(data)
    if data[:4] == b"\xd0\xcf\x11\xe0":
        return _read_xls(data)
    if re.match(rb"\s*<(!doctype|html)", data[:200], re.I):
        raise UnreadableFile("this is a web page, not a sheet. Open it in Excel and save it as .xlsx.")
    return _read_csv(data)


# ------------------------------------------------------------------------------------------------ headings
_FIELD = [(k, re.compile(p)) for k, p in [
    ("skip", r"default|interest|late fil|\bshort\b|refund|other than|tax ?year|assessment|surcharge|\bcess\b|deductee|\bbuyer|\bseller"),
    ("tan", r"\btan\b"), ("pan", r"\bpan\b"),
    ("user", r"user ?(name|id)|\blogin\b|(customer|client|party) ?(code|id)\b|\balias\b"),
    ("bookdate", r"date of booking|booking date"), ("status", r"status"), ("remark", r"remark"),
    ("section", r"section|nature of payment"), ("date", r"\bdate\b|^month"), ("quarter", r"quarter|\bqtr\b|^period"),
    ("balance", r"balance"),
    ("gross", r"amount (paid|credited|received)|paid ?/ ?credited|taxable|\bgross|(invoice|bill|basic) ?(amount|amt|value)|assessable"),
    ("deposited", r"deposited"),
    ("tax", r"\b(tax|tds|tcs)\b.*(deducted|collected|amount|amt|credit|receivable|withheld)|^(total )?(tds|tax)\b|\btds$"),
    ("party", r"name of|deductor|collector|\bparty|particulars|customer|\bclient|company|account name|ledger name|^name$|narration|description"),
    ("debit", r"\bdebit|^dr\b"), ("credit", r"\bcredit|^cr\b"), ("doc", r"voucher|\bvch|invoice|\bbill|\bdoc|\bref"),
    ("amount", r"amount|\bamt\b|value"), ("sno", r"^(s|sr|sl)\b.*no|^#$")]]


def field_of(label: Any) -> Optional[str]:
    s = re.sub(r"[₹*\n]+", " ", str(label).lower())
    s = re.sub(r"\s+", " ", re.sub(r"\(\s*\)", " ", s)).strip()
    return next((k for k, rx in _FIELD if rx.search(s)), None)


def _heading(cells: list) -> Any:
    """{field: column} for a usable heading row, 'other' for a heading of something else, None for a data row."""
    if len(cells) < 2 or any(not isinstance(v, str) or paise(v) is not None or iso_date(v) or TAN.match(v)
                             or len(v) > 90 for _, v in cells):
        return None
    cols: dict = {}
    for c, v in cells:
        k = field_of(v)
        if k and k not in cols:
            cols[k] = c
    money = any(k in cols for k in ("tax", "deposited", "debit", "credit", "amount"))
    ok = "skip" not in cols and (("party" in cols and (money or ("user" in cols and "gross" not in cols)))
                                 or ("date" in cols and money) or ("tan" in cols and money))
    return cols if ok else "other" if len(cols) >= 2 and len(cells) >= 3 else None


def find_tables(files: list[dict]) -> list[dict]:
    """files: [{file, role, sheets}]. One entry per table, with its column guess and its data rows."""
    tables: list[dict] = []
    for f in files:
        for s in f["sheets"]:
            cur: Optional[dict] = None
            title, loose, before = "", [], len(tables)

            def add(cols, r, cells):
                t = {"id": f"T{len(tables) + 1}", "file": f["file"], "sheet": s["sheet"], "role": f.get("role") or "",
                     "hidden": s["hidden"], "title": title, "hdr": r, "cols": cols, "child": None,
                     "headers": [(c, re.sub(r"\s+", " ", str(v))) for c, v in cells], "rows": [], "pre": loose[-4:],
                     "unknown": False}
                tables.append(t)
                return t

            rows, i = s["rows"], 0
            while i < len(rows):
                r, cells = rows[i]
                i += 1
                if len(cells) == 1 and isinstance(cells[0][1], str):
                    if re.match(r"part\b", cells[0][1], re.I):
                        if cells[0][1] != title:
                            cur = None                                 # a new part (e.g. TCS) never continues the last table
                        title = cells[0][1]
                    if cur is None:
                        loose.append(re.sub(r"\s+", " ", cells[0][1])[:160])
                    continue
                h = _heading(cells)
                if h is None and cur is None and i < len(rows) and len(cells) > 2:     # heading split over two rows
                    m: dict = {}
                    for c, v in list(cells) + list(rows[i][1]):
                        m[c] = f"{m[c]} {v}" if c in m else v
                    two = sorted(m.items())
                    h2 = _heading(two)
                    if isinstance(h2, dict):
                        cur = add(h2, r, two)
                        i += 1
                        continue
                if h == "other":
                    cur = None
                    continue
                if h:
                    if cur and h in (cur["cols"], cur["child"]):       # the same heading again on the next page
                        continue
                    if cur and "party" in cur["cols"] and "party" not in h and "tan" not in h and "date" in h:
                        cur["child"] = h                               # transaction rows nested under each deductor
                        continue
                    cur = add(h, r, cells)
                    continue
                if cur:
                    cur["rows"].append((r, cells))
            if len(tables) == before and len(rows) > 1:                # no heading recognised: the user picks columns
                cur = None
                k = next((k for k, (_, c) in enumerate(rows[:15]) if len(c) > 1), 0)
                t = add({}, rows[k][0], rows[k][1])
                t["rows"], t["unknown"] = rows[k + 1:], True
    kept = [t for t in tables if t["rows"] and "no transactions" not in str(t["rows"][0]).lower()]
    return kept
