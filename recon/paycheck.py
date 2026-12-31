"""Payment check: one Walkover ledger, one row per invoice, checked against the payment received on that row.

Reading the file
  1. Rules find the header row and name each column from its header (Invoice Amount, TDS, Amount after, Payment...).
  2. The maths checks that reading against the sheet's own numbers (amount after = invoice - TDS, column totals).
  3. Only when the rules cannot name the required columns, or the numbers do not hold up, AI is asked once to map
     the columns from the header and a few sample rows. AI never reads or types an amount: code copies every cell.

Checking each row (maths only, amounts in paise)
  TDS is a percentage of the taxable value (invoice / 1.18, i.e. before 18% GST), rounded to the rupee.
  Expected receipt = invoice - TDS. The payment is tried against 2% TDS, then 10% TDS, then 0% (paid in full).
  Within Rs 2 of one of them -> remaining 0. Otherwise remaining = expected receipt - payment, using the rate the
  sheet's own TDS column shows for that row (2% when it shows none). No payment -> the whole expected receipt.
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field, replace
from typing import Optional

from .grid import AMOUNT, DATE, EMPTY, Cell, Sheet, load

GST = 1.18
TOL = 200                                   # Rs 2, in paise: payers round the payment and the TDS separately
TRY_RATES = (("2%", 2), ("10%", 10))        # tried in this order; then "paid in full" (0%)
ROLES = ("invoice_date", "invoice_no", "invoice_amount", "tds", "net", "received_date", "payment", "remaining")
LABELS = {"invoice_date": "Invoice date", "invoice_no": "Invoice number", "invoice_amount": "Invoice amount",
          "tds": "TDS (in the sheet)", "net": "Amount after TDS (in the sheet)", "received_date": "Payment date",
          "payment": "Payment received", "remaining": "Remaining"}
REQUIRED = ("invoice_amount", "payment")


def col_letter(c: int) -> str:
    s, c = "", c + 1
    while c:
        c, r = divmod(c - 1, 26)
        s = chr(65 + r) + s
    return s


def col_index(letter: str) -> Optional[int]:
    letter = (letter or "").strip().upper()
    if not letter.isalpha() or len(letter) > 3:
        return None
    n = 0
    for ch in letter:
        n = n * 26 + (ord(ch) - 64)
    return n - 1


# ----------------------------------------------------------------------------------------------- column names
def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9%#]+", " ", (s or "").lower())).strip()


def role_of(header: str) -> Optional[str]:
    """What a header names. 'date' means a date column whose role is decided by position."""
    t = _norm(header)
    if not t:
        return None
    words = set(t.split())
    if "date" in words or t.endswith(" dt") or t == "dt":
        if re.search(r"receiv|payment|paid|realis|realiz|credit|utr|clear", t):
            return "received_date"
        if re.search(r"invoice|inv|bill", t):
            return "invoice_date"
        return "date"
    if re.search(r"\b(received|receipt|paid|payment|realis\w*|realiz\w*|credited|collected) on\b", t):
        return "received_date"
    # "Amount after TDS", "Net of TDS", "Less TDS" are the amount after the deduction, not the deduction
    if re.search(r"\bafter (tds|deduction)|\bnet of\b|\bless tds\b|\bnet receivable|\bnet amount", t):
        return "net"
    if "tds" in words or "tax deducted" in t or "withholding" in t:
        return "tds"
    if re.search(r"remain|outstanding|pending|balance|due|short", t):
        return "remaining"
    if re.search(r"\bafter\b|\bnet\b|receivable|less tds", t):
        return "net"
    if re.search(r"\b(inv|invoice|bill)\b.*\b(no|number|num|#|ref)\b|^(inv|invoice|bill) ?#|^voucher|^invoice id", t):
        return "invoice_no"
    if re.search(r"\b(no|number|num|#|ref|reference|id|mode|bank|utr)\b|#$", t):
        return None          # "Receipt No", "Payment Ref", "Payment Mode": not an amount
    if re.search(r"payment|received|receipt|\bpaid\b|realis|realiz|collected|credited", t):
        return "payment"
    if re.search(r"amount|amt|value|gross|total", t):
        return "invoice_amount"
    return None


def rules_mapping(sheet: Sheet) -> tuple[Optional[int], dict]:
    """Best header row in the first 40 rows, and the columns its headers name."""
    best = (0, None, {})
    for r in range(min(40, sheet.nrows)):
        found: dict[str, int] = {}
        dates: list[int] = []
        for c, cell in enumerate(sheet.rows[r]):
            if cell.kind == EMPTY or not isinstance(cell.value, str):
                continue
            role = role_of(cell.value)
            if role == "date":
                dates.append(c)
            elif role and role not in found:
                found[role] = c
        for c in dates:                       # plain "Date" columns: the first is the invoice date, the next the payment's
            if "invoice_date" not in found:
                found["invoice_date"] = c
            elif "received_date" not in found:
                found["received_date"] = c
        score = len(found) + sum(2 for k in REQUIRED if k in found)
        if score > best[0]:
            best = (score, r, found)
    return best[1], best[2]


# ----------------------------------------------------------------------------------------------- rows
@dataclass
class Row:
    row: int                                  # 1-based sheet row
    invoice_no: str = ""
    invoice_date: Optional[str] = None
    received_date: Optional[str] = None
    invoice: Optional[int] = None             # paise
    tds_sheet: Optional[int] = None
    net_sheet: Optional[int] = None
    payment: Optional[int] = None
    remaining_sheet: Optional[int] = None
    # results
    status: str = ""                          # matched | paid_full | advance | unpaid | short | excess
    rate: str = ""                            # 2% / 10% / 0%
    expected: Optional[int] = None
    remaining: int = 0
    note: str = ""
    # ledger files only
    is_opening: bool = False
    entry_no: str = ""                        # the voucher's own entry number, when the ledger has one
    parts: list = field(default_factory=list) # vouchers joined under this number: [row, entry no., amount] each
    of_payment: int = 0                       # split rows: what was received on the whole invoice
    from_advance: int = 0                     # taken from the advance the customer had when the ledger opens
    applied: list = field(default_factory=list)   # receipts / credit notes applied to this invoice


def _amount(cell: Cell) -> Optional[int]:
    if cell.kind == AMOUNT and cell.paise is not None:
        return cell.paise
    return None


def _date(cell: Cell) -> Optional[str]:
    return cell.date.isoformat() if cell.kind == DATE and cell.date else None


def _is_total(sheet: Sheet, r: int) -> bool:
    return any(isinstance(c.value, str) and re.search(r"\btotal\b", c.value, re.I) for c in sheet.rows[r])


def read_rows(sheet: Sheet, header: int, cols: dict) -> tuple[list[Row], Optional[int]]:
    """Data rows under the header, down to a Total row or the end. Returns (rows, total row index or None)."""
    rows, total = [], None
    blank_run = 0
    for r in range(header + 1, sheet.nrows):
        if _is_total(sheet, r):
            total = r
            break
        get = lambda role: sheet.cell(r, cols[role]) if role in cols else Cell(r, -1, None)
        inv = _amount(get("invoice_amount"))
        if inv is None or inv == 0:
            blank_run = blank_run + 1 if all(c.kind == EMPTY for c in sheet.rows[r]) else 0
            if blank_run >= 5:
                break
            continue
        blank_run = 0
        rows.append(Row(row=r + 1, invoice_no=get("invoice_no").text, invoice_date=_date(get("invoice_date")),
                        received_date=_date(get("received_date")), invoice=inv, tds_sheet=_amount(get("tds")),
                        net_sheet=_amount(get("net")), payment=_amount(get("payment")),
                        remaining_sheet=_amount(get("remaining"))))
    return rows, total


# ----------------------------------------------------------------------------------------------- maths
def tds_for(invoice: int, pct: int) -> int:
    """TDS in paise: pct% of the taxable value (invoice / 1.18), rounded to the rupee."""
    return round(invoice / GST * pct / 100 / 100) * 100


def check_row(x: Row) -> Row:
    tries = [(label, x.invoice - tds_for(x.invoice, pct)) for label, pct in TRY_RATES] + [("0%", x.invoice)]
    if x.is_opening:
        tries = [("0%", x.invoice)]
    # the rate used when nothing matches: the one the sheet's TDS figure shows, else 2%
    default = "0%" if x.is_opening else "2%"
    if x.tds_sheet:
        for label, pct in TRY_RATES:
            if abs(x.tds_sheet - tds_for(x.invoice, pct)) <= TOL:
                default = label
    expected = dict(tries)
    if not x.payment:
        x.status, x.rate, x.expected = "unpaid", default, expected[default]
        x.remaining = expected[default]
        x.note = "No payment received yet"
        return x
    for label, exp in _expected_options(x.invoice, x.is_opening):
        if abs(x.payment - exp) <= TOL:
            x.status = "paid_full" if label == "0%" and not x.is_opening else "matched"
            x.rate, x.expected, x.remaining = label, exp, 0
            x.note = ("Opening balance paid" if x.is_opening else
                      "Customer paid the full amount, no TDS deducted" if label == "0%"
                      else f"Payment matches invoice less {label} TDS")
            return x
    x.rate, x.expected = default, expected[default]
    x.remaining = expected[default] - x.payment
    x.status = "short" if x.remaining > 0 else "excess"
    what = "the opening balance" if x.is_opening else f"invoice less {default} TDS"
    x.note = (f"Short by {x.remaining / 100:,.2f} against {what}" if x.remaining > 0
              else f"Paid {-x.remaining / 100:,.2f} more than {what}")
    return x


def proofs(rows: list[Row], sheet: Sheet, total: Optional[int], cols: dict) -> list[dict]:
    """Checks of the column reading against the sheet's own numbers."""
    out = []
    pairs = [x for x in rows if x.tds_sheet is not None and x.net_sheet is not None]
    if pairs:
        ok = sum(abs(x.invoice - x.tds_sheet - x.net_sheet) <= TOL for x in pairs)
        out.append({"name": "Amount after TDS = invoice amount − TDS", "ok": ok == len(pairs),
                    "detail": f"{ok} of {len(pairs)} rows agree"})
    tds_rows = [x for x in rows if x.tds_sheet]
    if tds_rows:
        ok = sum(any(abs(x.tds_sheet - tds_for(x.invoice, p)) <= TOL for _, p in TRY_RATES) for x in tds_rows)
        out.append({"name": "TDS is 2% or 10% of the amount before GST", "ok": ok == len(tds_rows),
                    "detail": f"{ok} of {len(tds_rows)} rows agree", "informational": ok != len(tds_rows) and ok > 0})
    if total is not None:
        agree, seen = [], 0
        for role, attr in (("invoice_amount", "invoice"), ("tds", "tds_sheet"), ("net", "net_sheet"),
                           ("payment", "payment")):
            if role not in cols:
                continue
            printed = _amount(sheet.cell(total, cols[role]))
            if printed is None:
                continue
            seen += 1
            s = sum(getattr(x, attr) or 0 for x in rows)
            agree.append((LABELS[role], abs(s - printed) <= max(TOL, 100 * len(rows) // 2), s, printed))
        if seen:
            out.append({"name": "Column totals match the Total row", "ok": all(a[1] for a in agree),
                        "detail": "; ".join(f"{n}: {s / 100:,.2f} vs printed {p / 100:,.2f}" for n, _, s, p in agree)})
    return out


def confidence(cols: dict, rows: list[Row], checks: list[dict]) -> str:
    if any(k not in cols for k in REQUIRED) or not rows:
        return "red"
    hard = [c for c in checks if not c.get("informational")]
    if hard and all(c["ok"] for c in hard):
        return "green"
    if not hard:
        return "amber"                        # nothing in the sheet to prove the reading against
    return "amber" if any(c["ok"] for c in hard) else "red"


# ----------------------------------------------------------------------------------------------- AI mapping
AI_SYSTEM = (
    "You map the columns of an accounts-receivable sheet. Each data row is one sales invoice of the company and "
    "the payment received against it. Answer with the column LETTER for each field, or an empty string if the "
    "sheet has no such column. Fields: invoice_date (date of the invoice), invoice_no, invoice_amount (gross "
    "invoice value), tds (TDS deducted), net (amount after TDS / net receivable), received_date (date the payment "
    "came in), payment (amount actually received), remaining (balance / outstanding). header_row is the 1-based "
    "row number of the column headers. Never invent a column; judge from the headers and the sample values.")
AI_SCHEMA = {"type": "object", "additionalProperties": False,
             "required": ["header_row", *ROLES],
             "properties": {"header_row": {"type": "integer"}, **{r: {"type": "string"} for r in ROLES}}}


def ai_mapping(sheet: Sheet, ai, stats) -> tuple[Optional[int], dict]:
    lines = []
    for r in range(min(25, sheet.nrows)):
        cells = [f"{col_letter(c)}={str(cell.value)[:40]!r}" for c, cell in enumerate(sheet.rows[r]) if cell.kind != EMPTY]
        if cells:
            lines.append(f"row {r + 1}: " + ", ".join(cells))
    ans = ai.json("paycheck-columns", AI_SYSTEM, f"Sheet '{sheet.name}':\n" + "\n".join(lines), AI_SCHEMA,
                  "low", 2000)
    if not ans:
        return None, {}
    cols = {}
    for role in ROLES:
        c = col_index(ans.get(role) or "")
        if c is not None and c < sheet.ncols and c not in cols.values():
            cols[role] = c
    hr = ans.get("header_row")
    header = hr - 1 if isinstance(hr, int) and 1 <= hr <= sheet.nrows else None
    if stats is not None:
        stats.note("AI mapped the columns: " + ", ".join(f"{LABELS[k]} = {col_letter(v)}" for k, v in cols.items()))
    return header, cols


# ----------------------------------------------------------------------------------------------- whole file
@dataclass
class Check:
    sheet: str
    sheets: list
    header_row: Optional[int]                 # 1-based
    cols: dict                                # role -> 0-based column
    columns: list                             # [{col, letter, label, samples}]
    rows: list
    total_row: Optional[int]                  # 1-based
    checks: list
    confidence: str
    mapped_by: str                            # rules | ai | you
    notes: list = field(default_factory=list)
    advance: Optional[dict] = None            # ledger files: opening / paid_back / used / left, in paise
    summary: Optional[dict] = None            # counts per invoice, taken before the rows are split per entry


def _evaluate(sheet: Sheet, header: int, cols: dict):
    rows, total = read_rows(sheet, header, cols)
    checks = proofs(rows, sheet, total, cols)
    return rows, total, checks, confidence(cols, rows, checks)


def analyse(path: str, sheet_name: Optional[str] = None, override: Optional[dict] = None,
            ai=None, stats=None) -> Check:
    sheets = load(path)
    if not sheets:
        raise ValueError("the file has no sheets")
    names = [s.name for s in sheets]
    candidates = [s for s in sheets if s.name == sheet_name] or sheets
    notes, opened, back = [], 0, 0
    if override:                               # columns chosen by the user
        sheet = candidates[0]
        header = int(override.get("header_row", 1)) - 1
        cols = {k: int(v) for k, v in override.get("cols", {}).items() if k in ROLES and v is not None}
        rows, total, checks, conf = _evaluate(sheet, header, cols)
        mapped = "you"
    else:
        best = None
        for sheet in candidates:               # the sheet whose reading proves best
            header, cols = rules_mapping(sheet)
            if header is None:
                continue
            rows, total, checks, conf = _evaluate(sheet, header, cols)
            rank = ({"green": 3, "amber": 2, "red": 1}[conf], len(rows))
            if best is None or rank > best[0]:
                best = (rank, sheet, header, cols, rows, total, checks, conf)
        if best is None:
            sheet, header, cols, rows, total, checks, conf = candidates[0], 0, {}, [], None, [], "red"
        else:
            _, sheet, header, cols, rows, total, checks, conf = best
        mapped = "rules"
        if conf != "green":                    # no proven payment column: a ledger with receipts on their own rows?
            lg = read_ledger(path, sheet_name)
            order = {"green": 3, "amber": 2, "red": 1}
            if lg is not None and lg.confidence != "red" and (
                    order[lg.confidence] > order[conf] or len(lg.rows) > len(rows)):
                sheet = next((s for s in candidates if s.name == lg.sheet), sheet)
                header, cols, rows, total, checks = (lg.header_row or 1) - 1, {}, lg.rows, None, []
                conf, mapped = lg.confidence, "ledger"
                notes += lg.notes
                opened, back = lg.advance, lg.paid_back
                checks = [{"name": "Ledger proven by its own balances and totals", "ok": conf == "green",
                           "detail": "running balance / column totals / closing balance, as in the reconciliation"}]
        if conf != "green" and ai is not None and mapped != "ledger":  # one AI call, only when rules cannot prove
            a_header, a_cols = ai_mapping(sheet, ai, stats)
            if a_header is not None and all(k in a_cols for k in REQUIRED):
                a = _evaluate(sheet, a_header, a_cols)
                order = {"green": 3, "amber": 2, "red": 1}
                if order[a[3]] > order[conf] or (order[a[3]] == order[conf] and len(a[0]) > len(rows)):
                    header, cols, (rows, total, checks, conf) = a_header, a_cols, a
                    mapped = "ai"
                else:
                    notes.append("AI was asked to map the columns; its reading did not prove better, so the "
                                 "rules' reading was kept.")
    for x in rows:
        check_row(x)
        if x.applied:
            x.note += " · " + "; ".join(x.applied)
    advance = use_advance(rows, opened, back) if opened else None
    if advance:
        notes.append(advance_note(advance))
    counts = summary(rows)
    rows = [y for x in rows for y in split_row(x)]
    columns = []
    if header is not None and header < sheet.nrows:
        for c in range(sheet.ncols):
            h = sheet.cell(header, c)
            samples = [sheet.cell(r, c).text for r in range(header + 1, min(header + 6, sheet.nrows))
                       if sheet.cell(r, c).kind != EMPTY][:3]
            if h.kind == EMPTY and not samples:
                continue
            columns.append({"col": c, "letter": col_letter(c), "label": h.text, "samples": samples})
    return Check(sheet=sheet.name, sheets=names, header_row=header + 1 if header is not None else None, cols=cols,
                 columns=columns, rows=rows, total_row=(total + 1) if total is not None else None, checks=checks,
                 confidence=conf, mapped_by=mapped, notes=notes, advance=advance, summary=counts)


# ----------------------------------------------------------------------------------------------- ledger files
# A ledger (Tally, Zoho, ...) has no "payment received" column: invoices and receipts are separate rows. It is read
# with the same proven reader as the two-party reconciliation, then each receipt is applied to the invoice(s) it
# pays: first an invoice it pays exactly (less 2% / 10% TDS, or in full), then several invoices it pays together,
# else the oldest open invoices (first in, first out), which then show as short or excess paid.
MAX_TOGETHER = 4


def _expected_options(inv: int, opening: bool) -> list[tuple[str, int]]:
    """(rate, expected receipt) pairs. TDS both rounded to the rupee and exact: payers round either way."""
    if opening:
        return [("0%", inv)]
    out = []
    for label, pct in TRY_RATES:
        out.append((label, inv - tds_for(inv, pct)))
        out.append((label, inv - round(inv / GST * pct / 100)))
    return out + [("0%", inv)]


def _fits(amount: int, inv: int, opening: bool) -> Optional[str]:
    for label, exp in _expected_options(inv, opening):
        if abs(amount - exp) <= TOL:
            return label
    return None


def _together(amount: int, open_rows: list[Row]) -> Optional[list[Row]]:
    """The oldest few open invoices that a receipt pays together, all at one TDS rate (or in full)."""
    from itertools import combinations
    pool = open_rows[:10]
    for n in range(2, min(MAX_TOGETHER, len(pool)) + 1):
        for combo in combinations(pool, n):
            if any(x.is_opening for x in combo):
                continue
            for label, pct in (*TRY_RATES, ("0%", 0)):
                exp = sum(x.invoice - (tds_for(x.invoice, pct) if pct else 0) for x in combo)
                if abs(amount - exp) <= TOL * n:
                    return list(combo)
    return None


@dataclass
class _Ledgerish:
    ok: bool
    rows: list
    notes: list
    header_row: Optional[int]
    sheet: str
    confidence: str
    advance: int = 0                          # the customer's advance when the ledger opens (paise)
    paid_back: int = 0                        # what Walkover paid back to the customer


def paid_back(led, sign: int = 1) -> int:
    """Money that went back to the customer (Walkover's books: a payment on the debit side; sign -1 mirrors it)."""
    from .classify import PAYMENT, REFUND
    return sum(max(sign * (e.dr - e.cr), 0) for e in led.entries if e.kind in (PAYMENT, REFUND))


def spread_advance(available: int, shorts: list[int]) -> list[int]:
    """How much of the advance each short payment takes, first come first served (the caller sorts oldest first).
    The one rule for the two-party page (recon/simple.py) and the payment check."""
    takes = []
    for s in shorts:
        takes.append(max(min(available, s), 0))
        available -= takes[-1]
    return takes


def use_advance(rows: list[Row], opened: int, back: int) -> dict:
    """Settle short-paid invoices, oldest first, from the advance the customer had when the ledger opens, less what
    was paid back. An invoice with no payment at all is left alone, as on the two-party page. Only Walkover's books
    are read here, so the customer has not confirmed the advance (the two-party page uses the smaller of the two)."""
    todo = sorted((x for x in rows if x.status == "short"), key=lambda x: x.invoice_date or "")
    available = max(opened - back, 0)
    for x, take in zip(todo, spread_advance(available, [x.remaining for x in todo])):
        if not take:
            continue
        x.from_advance, x.remaining = take, x.remaining - take
        if x.remaining <= TOL:
            x.status, x.remaining = "advance", 0
            x.note += f" · settled from the opening advance: {take / 100:,.2f}"
        else:
            x.note += f" · {take / 100:,.2f} taken from the opening advance, {x.remaining / 100:,.2f} still due"
    used = sum(x.from_advance for x in rows)
    return {"opening": opened, "paid_back": back, "used": used, "left": available - used}


def advance_note(a: dict) -> str:
    start = f"Opening balance is a credit of {a['opening'] / 100:,.2f} (the customer's advance or excess)"
    if a["paid_back"]:
        start += f", less {a['paid_back'] / 100:,.2f} paid back"
    if not a["used"]:
        return start + "; not used, because no invoice was paid short or nothing of it is left."
    return (start + f". {a['used'] / 100:,.2f} of it is used on invoices paid short, oldest first; {a['left'] / 100:,.2f} "
            f"is left. Only Walkover's ledger was read, so confirm the advance with the customer.")


# Vouchers with the same number and date are one invoice to the customer, who pays them together: they are matched as
# one, then shown as one row each. The payment (then the advance) fills them in ledger order, so a shortage lands on
# the last ones; the ledger does not say which was left unpaid.
def split_invoice(parts: list, invoice: int, after: int, paid: int, advance: int, remaining: int) -> list[dict]:
    """One dict per voucher (row, entry_no, amount, after, received, from_advance, remaining), in paise, adding up to
    the invoice's own figures. remaining 0 means the invoice is settled, whatever paise are left by rounding."""
    amounts = [p[2] for p in parts]
    cut = sum(amounts) - invoice                          # a credit note: off the voucher of that amount, else the largest
    for i in sorted(range(len(amounts)), key=lambda i: (amounts[i] != cut, -amounts[i])):
        take = min(cut, amounts[i])
        amounts[i], cut = amounts[i] - take, cut - take
    tds = [round((invoice - after) * a / invoice) if invoice else 0 for a in amounts]
    tds[amounts.index(max(amounts))] += invoice - after - sum(tds)
    out = []
    for i, (p, a, t) in enumerate(zip(parts, amounts, tds)):
        due, last = a - t, i == len(parts) - 1
        got = paid if last and paid > due else min(due, paid)     # anything paid in excess stays on the last one
        adv = min(max(due - got, 0), advance)
        paid, advance = paid - got, advance - adv
        out.append({"row": p[0], "entry_no": p[1], "amount": a, "after": due, "received": got, "from_advance": adv,
                    "remaining": due - got - adv if remaining else 0})
    return out


def split_row(x: Row) -> list[Row]:
    """The payment check's row for an invoice, one per voucher."""
    if len(x.parts) < 2 or x.invoice <= 0:
        return [x]
    out = []
    pieces = split_invoice(x.parts, x.invoice, x.expected, x.payment or 0, x.from_advance, x.remaining)
    for i, p in enumerate(pieces, 1):
        rem = p["remaining"]
        status = (("advance" if p["from_advance"] else x.status if x.status in ("matched", "paid_full") else "matched")
                  if rem == 0 else "excess" if rem < 0 else "short" if p["received"] or p["from_advance"] else "unpaid")
        out.append(replace(x, row=p["row"], entry_no=p["entry_no"], invoice=p["amount"], expected=p["after"],
                           payment=p["received"] or None, from_advance=p["from_advance"], remaining=rem, status=status,
                           received_date=x.received_date if p["received"] else None, of_payment=x.payment or 0, parts=[],
                           note=f"Entry {i} of {len(pieces)} with this invoice number. Together: {x.note}"))
    return out


def _parts(e, numbered: bool) -> list:
    """The vouchers inside a ledger entry; the entry itself when it is a single one."""
    net = e.dr - e.cr
    if len(e.parts) > 1 and sum(p[2] for p in e.parts) == net:
        return [[p[0], p[1] if numbered else "", p[2]] for p in e.parts]
    return [[e.rows[0], e.ref2 if numbered else "", net]]


def ledger_rows(led) -> tuple[list[Row], list[str]]:
    """Invoice rows of a classified Walkover ledger, with each receipt applied to the invoice(s) it pays. Used by the
    payment check (read_ledger) and by the reconciliation's simple summary (recon/simple.py)."""
    from .classify import CN, INVOICE, PAYMENT, REFUND, TDS
    invoices = [e for e in led.entries if e.kind == INVOICE and e.dr > e.cr]
    receipts = [e for e in led.entries if e.kind in (PAYMENT, REFUND) and e.cr > e.dr]
    t0 = led.tables[0] if led.tables else None
    label = t0.labels.get(t0.roles.get("ref2"), "") if t0 else ""
    numbered = bool(re.search(r"entry|vch|voucher|doc", str(label), re.I))   # else ref2 is some other reference
    lines = sum(len(_parts(e, numbered)) for e in invoices)
    notes = [f"Read as a ledger: invoices and receipts are separate rows ({lines} invoice lines, "
             f"{len(receipts)} receipts). Each receipt is applied to the invoice(s) it pays."]

    # one row per invoice: lines with the same number on the same day are one invoice (an add-on raised with it);
    # Row.parts keeps each of them, to list them separately once the payments are matched (split_invoice)
    groups: dict = {}
    for e in invoices:
        # without a number (an export with no voucher-number column), the lines of one day are one invoice: a sale and
        # the small add-on raised with it, as the voucher number would have joined them
        groups.setdefault((e.ref or "", e.date), []).append(e)
    rows: list[Row] = []
    if led.opening and led.opening > 0:          # dues brought forward are paid first
        rows.append(Row(row=(led.tables[0].header_row + 2) if led.tables else 1, invoice_no="Opening balance",
                        invoice=led.opening, is_opening=True))
    for (ref, d), es in sorted(groups.items(), key=lambda kv: (kv[0][1] or dt.date.min, kv[1][0].idx)):
        parts = [p for e in es for p in _parts(e, numbered)]
        rows.append(Row(row=es[0].rows[0], invoice_no=ref if not ref.startswith("#") else "", parts=parts,
                        entry_no=parts[0][1],
                        invoice_date=d.isoformat() if d else None, invoice=sum(e.dr - e.cr for e in es)))
    # credit notes against an invoice reduce that invoice
    by_no = {x.invoice_no: x for x in rows if x.invoice_no}
    for e in led.entries:
        if e.kind == CN and e.cr > e.dr:
            target = next((by_no[k] for k in [*e.refs_to, e.inv_key] if k in by_no), None)
            if target:
                target.invoice -= e.cr - e.dr
                target.applied.append(f"credit note {e.ref or ''} {(e.cr - e.dr) / 100:,.2f}".replace("  ", " "))
            else:
                notes.append(f"Credit note {e.ref or e.narration[:30]} of {(e.cr - e.dr) / 100:,.2f} names no invoice "
                             f"in this ledger; not applied.")

    def owed(x: Row) -> int:
        """Still to come in on this invoice: invoice less 2% TDS (opening balances in full), less what was paid."""
        net = x.invoice if x.is_opening else x.invoice - tds_for(x.invoice, 2)
        if x.status == "closed":
            return 0
        return net - (x.payment or 0)

    # 1. Across the whole year first: each receipt that pays one invoice exactly (less 2% / 10% TDS, or in full)
    #    is paired with it, nearest dates first, one receipt per invoice. Done before anything else, so one
    #    receipt that over- or under-pays cannot shift every later receipt onto the wrong invoice.
    import numpy as np
    from scipy.optimize import linear_sum_assignment
    receipts = sorted(receipts, key=lambda e: (e.date or dt.date.min, e.idx))
    exact: dict[int, Row] = {}
    if rows:
        cost = np.full((len(receipts), len(rows)), 1e9)
        for i, rc in enumerate(receipts):
            for j, x in enumerate(rows):
                if x.invoice_date and rc.date and x.invoice_date > rc.date.isoformat():
                    continue                                  # a receipt does not pay a later invoice
                if _fits(rc.cr - rc.dr, x.invoice, x.is_opening):
                    gap = (rc.date - dt.date.fromisoformat(x.invoice_date)).days if x.invoice_date and rc.date else 0
                    cost[i, j] = gap
        for i, j in zip(*linear_sum_assignment(cost)):
            if cost[i, j] < 1e9:
                exact[i] = rows[j]

    for i, rc in enumerate(receipts):
        amount = rc.cr - rc.dr
        if i in exact:
            x = exact[i]
            x.payment = (x.payment or 0) + amount
            x.received_date = rc.date.isoformat() if rc.date else x.received_date
            x.applied.append(f"{rc.ref or 'receipt'} {rc.date.strftime('%d-%b-%y') if rc.date else ''}".strip()
                             + f": {amount / 100:,.2f}")
            x.status = "closed"
    for i, rc in enumerate(receipts):
        if i in exact:
            continue
        amount = rc.cr - rc.dr
        tag = f"{rc.ref or 'receipt'} {rc.date.strftime('%d-%b-%y') if rc.date else ''}".strip()
        due = [x for x in rows if owed(x) > TOL and (not x.invoice_date or not rc.date
                                                     or x.invoice_date <= rc.date.isoformat())]
        unpaid = [x for x in due if not x.payment]
        # 2. exactly one invoice not yet paired, or exactly what is left on a part-paid one
        single = next((x for x in unpaid if _fits(amount, x.invoice, x.is_opening)), None) or \
            next((x for x in due if x.payment and abs(amount - owed(x)) <= TOL), None)
        targets: list = []
        closes = False
        if single is not None:
            targets, closes = [(single, amount)], True
        # 3. several invoices paid together
        elif (combo := _together(amount, unpaid)) is not None:
            share = [x.invoice for x in combo]
            targets = [(x, amount * s // sum(share)) for x, s in zip(combo, share)]
            targets[-1] = (targets[-1][0], amount - sum(a for _, a in targets[:-1]))
            closes = True
        # 4. a short payment of one invoice: up to 10% less than what is owed on it (oldest first)
        elif (near := next((x for x in due if 0.9 * owed(x) <= amount < owed(x)), None)) is not None:
            targets = [(near, amount)]
            notes.append(f"Receipt {tag} of {amount / 100:,.2f} is a part payment of "
                         f"{'the opening balance' if near.is_opening else near.invoice_no or 'the invoice of ' + str(near.invoice_date)} (owed {owed(near) / 100:,.2f} after TDS).")
        # 5. first in, first out over what is still owed; any excess stays on the last invoice it reached
        else:
            left = amount
            for x in due:
                if left <= 0:
                    break
                take = min(owed(x), left)
                targets.append((x, take))
                left -= take
            if left > 0 and targets:
                targets[-1] = (targets[-1][0], targets[-1][1] + left)
            if targets:
                notes.append(f"Receipt {tag} of {amount / 100:,.2f} matched no invoice; applied to the oldest open "
                             f"invoice(s) first.")
            else:
                notes.append(f"Receipt {tag} of {amount / 100:,.2f} found no open invoice; not applied.")
        for x, a in targets:
            x.payment = (x.payment or 0) + a
            x.received_date = rc.date.isoformat() if rc.date else x.received_date
            x.applied.append(f"{tag}: {a / 100:,.2f}")
            if closes:
                x.status = "closed"              # paid as invoiced (TDS deducted or not): nothing more due
    for x in rows:
        if x.status == "closed":
            x.status = ""

    tds_booked = sum(e.cr - e.dr for e in led.entries if e.kind == TDS)
    if tds_booked:
        notes.append(f"TDS booked in the ledger (e.g. from 26AS): {tds_booked / 100:,.2f}. The check expects TDS per "
                     f"invoice instead, so this is not applied to any invoice.")
    refunds = [e for e in led.entries if e.kind in (PAYMENT, REFUND) and e.dr > e.cr]
    if refunds:
        notes.append("Paid back to the customer: " + ", ".join(f"{e.ref or e.narration[:20]} "
                                                               f"{(e.dr - e.cr) / 100:,.2f}" for e in refunds) + ".")
    return rows, notes


def read_ledger(path: str, sheet_name: Optional[str] = None) -> Optional[_Ledgerish]:
    """Read a ledger file and turn it into invoice rows with the receipts applied. None if it is not a ledger."""
    from .classify import CN, INVOICE, PAYMENT, REFUND, TDS, classify
    from .parser import parse_file
    try:
        led = parse_file(path, "W", sheet_name)
    except Exception:
        return None
    classify(led.entries, led.party_account or "")
    invoices = [e for e in led.entries if e.kind == INVOICE and e.dr > e.cr]
    receipts = [e for e in led.entries if e.kind in (PAYMENT, REFUND) and e.cr > e.dr]
    if not invoices or not receipts:
        return None
    rows, notes = ledger_rows(led)
    t0 = led.tables[0] if led.tables else None
    return _Ledgerish(True, rows, notes, (t0.header_row + 1) if t0 else None, led.sheet, led.confidence,
                      max(-(led.opening or 0), 0), paid_back(led))


def summary(rows: list[Row]) -> dict:
    by = lambda s: [x for x in rows if x.status == s]
    open_rows = [x for x in rows if x.remaining != 0]
    return {"invoices": len(rows), "matched_2": sum(1 for x in by("matched") if x.rate == "2%"),
            "matched_10": sum(1 for x in by("matched") if x.rate == "10%"), "paid_full": len(by("paid_full")),
            "unpaid": len(by("unpaid")), "short": len(by("short")), "excess": len(by("excess")),
            "advance": len(by("advance")), "advance_used": sum(x.from_advance for x in rows),
            "open": len(open_rows), "remaining_total": sum(x.remaining for x in rows),
            "invoice_total": sum(x.invoice for x in rows), "payment_total": sum(x.payment or 0 for x in rows),
            "all_clear": bool(rows) and not open_rows}


# ----------------------------------------------------------------------------------------------- output file
STATUS_TEXT = {"matched": "Matched", "paid_full": "Matched, full amount paid", "unpaid": "Not paid",
               "short": "Short paid", "excess": "Excess paid", "advance": "Adjusted against advance"}


def write_output(src: str, ext: str, chk: "Check | dict", out: str) -> None:
    """The user's own sheet with Remaining filled in and a check column added. xlsx keeps its formulas and
    formatting; other formats are rebuilt as a plain xlsx."""
    import openpyxl
    from openpyxl.styles import Font, PatternFill

    d = chk if isinstance(chk, dict) else as_dict(chk)
    rows, cols, header = d["rows"], d["cols"], d["header_row"]
    if ext in (".xlsx", ".xlsm"):
        wb = openpyxl.load_workbook(src, keep_vba=ext == ".xlsm")
        ws = wb[d["sheet"]]
    else:
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = (re.sub(r"[\\/?*:\[\]]", " ", d["sheet"] or "") or "Sheet1")[:31]
        for sh in load(src):
            if sh.name == d["sheet"]:
                for r in sh.rows:
                    ws.append([c.value for c in r])
                break
    width = max(ws.max_column, max(cols.values(), default=0) + 1)
    rem = cols.get("remaining")
    if rem is None:
        rem = width
        width += 1
        ws.cell(row=header, column=rem + 1, value="Remaining").font = Font(bold=True)
    chk_col = width                                     # 0-based, next free column
    ws.cell(row=header, column=chk_col + 1, value="Payment check").font = Font(bold=True)
    yellow = PatternFill("solid", fgColor="FFFF00")
    blue = PatternFill("solid", fgColor="DDEBFF")
    for x in rows:
        r = x["row"]
        ws.cell(row=r, column=rem + 1, value=round(x["remaining"] / 100, 2))
        c = ws.cell(row=r, column=chk_col + 1, value=f"{STATUS_TEXT[x['status']]}: {x['note']}")
        if x["remaining"] != 0:
            ws.cell(row=r, column=rem + 1).fill = yellow
            c.fill = yellow
        elif x["status"] == "paid_full":                # matched, but flagged: no TDS was deducted
            c.fill = blue
    if d.get("total_row"):
        cell = ws.cell(row=d["total_row"], column=rem + 1)
        if not (isinstance(cell.value, str) and cell.value.startswith("=")):
            cell.value = round(sum(x["remaining"] for x in rows) / 100, 2)
        cell.font = Font(bold=True)
    ws.column_dimensions[col_letter(chk_col)].width = 48
    wb.save(out)


def as_dict(c: Check) -> dict:
    return {"sheet": c.sheet, "sheets": c.sheets, "header_row": c.header_row, "cols": c.cols, "columns": c.columns,
            "rows": [x.__dict__ for x in c.rows], "total_row": c.total_row, "checks": c.checks,
            "confidence": c.confidence, "mapped_by": c.mapped_by, "notes": c.notes, "advance": c.advance, "summary": c.summary or summary(c.rows)}
