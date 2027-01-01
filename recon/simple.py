"""The simple reconciliation: what a person reads (the results page and the main Excel download).

The full engine output (tiers, bridge, every entry) stays available as the detailed report, for checking. This
module boils it down to the accounts team's own format, in three parts:

  1. Balances     both books on the SAME date (the earlier of the two ledgers' last dates), and the difference.
  2. Why          the difference in a few plain reasons, each with what to do; they add up to the difference.
  3. Still due    invoice by invoice: invoice, TDS cut, amount after TDS, received, remaining. Only the invoices
                  with something left; every invoice is on the second sheet. An advance the customer had at the
                  start covers invoices it later paid short (see _use_advance).

Pure maths on the extracted ledgers (W and C already in their right roles). Amounts out are rupees (2 decimals).
"""
from __future__ import annotations

import copy
from typing import Optional

from .classify import INVOICE, TDS

ROUND_OK = 200                    # Rs 2: a remaining amount this small is rounding, the invoice counts as paid


def _rs(paise: int) -> float:
    return round(paise / 100, 2)


def _refs(item) -> list[str]:
    if item is None:
        return []
    es = [item] if hasattr(item, "ref") else list(getattr(item, "w", [])) + list(getattr(item, "c", []))
    return [e.ref or e.ref2 for e in es if getattr(e, "ref", "") or getattr(e, "ref2", "")]


def _reason(bl, name: str) -> tuple[str, str]:
    """A bridge line in plain words: (reason, what to do)."""
    lab, cat = bl.label, bl.category
    if cat == "opening":
        if "before the counterparty's ledger starts" in lab or "before Walkover's ledger starts" in lab:
            return ("Entries before the other side's statement starts (inside its opening balance)",
                    "None: the other side's opening balance already includes them")
        return ("Opening balance on the first day differs", f"Agree last year's closing balance with {name}")
    if cat == "tds":
        return ("TDS", "")                                     # split further by the caller
    if "Booked twice" in lab:
        return (f"Invoice booked twice by {name}", f"Ask {name} to reverse the second booking")
    if "Receipt booked by Walkover" in lab or "Refund" in lab:
        return (f"Payment / refund in Walkover's books, not in {name}'s", f"Ask {name} to book it")
    if "Invoice booked by Walkover" in lab:
        return (f"Walkover invoice not yet booked by {name}", f"Send the invoice to {name}")
    if "Credit note issued by Walkover" in lab:
        return (f"Walkover credit note not yet booked by {name}", f"Send the credit note to {name}")
    if "Payment made by counterparty" in lab:
        return (f"Payment by {name} not yet in Walkover's books", "Find the receipt in the bank and book it")
    if "Credit/debit note raised by counterparty" in lab:
        return (f"Debit / credit note raised by {name}, not in Walkover's books", f"Agree it with {name}")
    if "counterparty" in lab and cat == "not accounted":
        return (f"Entry in {name}'s books that Walkover does not have", f"Ask {name} what it is")
    if cat == "timing":
        return ("Entry after the other side's last date", "None: it will appear in the next statement")
    if cat == "amount":
        return (f"Invoice booked by {name} at a different amount", f"Agree the amount with {name}")
    if cat == "posting":
        return ("Invoice partly posted to another Walkover ledger", "Check Walkover's posting")
    return ("Small rounding differences", "None")


ADJUSTED = "Adjusted against advance"
SETTLED = ("Paid", ADJUSTED)


def _use_advance(invoices: list[dict], W, C, orient: int, comparable: bool) -> Optional[dict]:
    """Take the shortfall on short-paid invoices, oldest first, from the advance the customer had when the ledgers
    open. Works on paise in `short` (removed here) and changes from_advance / remaining / status.

    Only the part of the advance both books show is used, less anything Walkover paid back: where they disagree, the
    smaller figure cannot hide money that is really due. An invoice with no payment at all is left alone: the
    customer has not settled it. None when there is nothing to say (no advance, or no short payment)."""
    short = {id(i): i.pop("short") for i in invoices}
    todo = [i for i in invoices if i["status"] == "Short paid"]
    if W.opening >= 0 or not todo:
        return None
    from .paycheck import paid_back, spread_advance
    w_adv, c_adv = -W.opening, max(-orient * C.opening, 0) if comparable else 0
    agreed = max(min(w_adv - paid_back(W), c_adv - paid_back(C, orient)), 0)
    left = agreed
    todo.sort(key=lambda i: i["date"] or "")
    for i, take in zip(todo, spread_advance(agreed, [short[id(i)] for i in todo])):
        if take <= 0:
            break
        left -= take
        rest = short[id(i)] - take
        i["from_advance"], i["remaining"] = _rs(take), _rs(rest)
        if rest <= ROUND_OK:
            i["remaining"], i["status"] = 0, ADJUSTED
    return {"walkover": _rs(w_adv), "customer": _rs(c_adv), "available": _rs(agreed), "used": _rs(agreed - left),
            "left": _rs(left), "invoices": [{"invoice": i["invoice"], "amount": i["from_advance"]}
                                            for i in invoices if i["from_advance"]]}


def _split(i: dict) -> list[dict]:
    """An invoice of several vouchers with one number, as one row each (paycheck.split_invoice has the rule)."""
    from .paycheck import split_invoice
    parts, p = i.pop("parts"), lambda k: round(i[k] * 100)
    if len(parts) < 2 or i["amount"] <= 0:
        return [i]
    out = []
    for x in split_invoice(parts, p("amount"), p("after_tds"), p("received"), p("from_advance"), p("remaining")):
        rem = x["remaining"]
        status = ((ADJUSTED if x["from_advance"] else "Paid") if rem == 0 else "Excess paid" if rem < 0
                  else "Short paid" if x["received"] or x["from_advance"] else "Not paid")
        out.append({**i, "entry_no": x["entry_no"], "amount": _rs(x["amount"]), "tds": _rs(x["amount"] - x["after"]),
                    "after_tds": _rs(x["after"]), "received": _rs(x["received"]),
                    "received_on": i["received_on"] if x["received"] else None, "of_payment": i["received"],
                    "from_advance": _rs(x["from_advance"]), "remaining": _rs(rem), "status": status})
    return out


def advance_note(s: dict) -> str:
    """The advance in plain words, for the page and the Excel; '' when there is nothing to say."""
    a, name = s.get("advance"), s["customer"]
    if not a:
        return ""
    m = lambda v: _inr(v)
    if not a["used"]:
        return (f"Walkover's books open with an advance of {m(a['walkover'])} from {name}, but {name}'s books do not "
                f"confirm it (or it was paid back), so it is not used here. Check it before chasing the short payments.")
    differ = abs(a["walkover"] - a["customer"]) > 2
    return (f"{m(a['used'])} of the advance {name} had at the start is used on invoices it paid short: "
            + ", ".join(f"{x['invoice']} ({m(x['amount'])})" for x in a["invoices"])
            + f". Advance not used on these: {m(a['left'])}. "
            + (f"The books open with different advances ({m(a['walkover'])} in Walkover's, {m(a['customer'])} in "
               f"{name}'s), so the smaller one is the limit. " if differ else "")
            + f"The ledgers do not say this themselves: confirm it with {name}.")


def _inr(v: float) -> str:
    whole, dec = f"{abs(v):.2f}".split(".")
    head, tail = whole[:-3], whole[-3:]
    while head:
        tail, head = head[-2:] + "," + tail, head[:-2]
    return ("-" if v < 0 else "") + tail + "." + dec


def summary(W, C, name: str, w_file: Optional[str] = None, c_file: Optional[str] = None) -> dict:
    from .paycheck import check_row, ledger_rows
    from .pipeline import reconcile_ledgers

    # ---- both books on the same date
    dates = [d for d in (W.last_date, C.last_date) if d]
    asof = min(dates) if dates else None
    Wa, Ca = copy.deepcopy(W), copy.deepcopy(C)
    if asof:
        Wa.entries = [e for e in Wa.entries if not e.date or e.date <= asof]
        Ca.entries = [e for e in Ca.entries if not e.date or e.date <= asof]
    left_out = [e for led in (W, C) for e in led.entries if asof and e.date and e.date > asof]
    out = reconcile_ledgers(Wa, Ca, name, check_swap=False)
    br = out.bridge
    w_bal, c_bal = br.w_closing, br.c_closing_w

    # ---- why: the bridge in a few plain reasons
    reasons: dict[str, dict] = {}

    def add(reason: str, action: str, amount: int, refs: list[str]):
        r = reasons.setdefault(reason, {"reason": reason, "amount": 0, "action": action, "entries": []})
        r["amount"] += amount
        for x in refs:
            if x and x not in r["entries"]:
                r["entries"].append(x)

    tds_total, tds_refs = 0, []
    for bl in br.lines:
        reason, action = _reason(bl, name)
        refs = [x for it in bl.items for x in _refs(it)]
        if reason == "TDS":
            tds_total += bl.amount
            tds_refs += refs
        elif bl.amount:
            add(reason, action, bl.amount, refs)
    if tds_total:
        # TDS the customer cut that Walkover has not booked yet. Part of it Walkover booked after the as-on date
        # (its 26AS entries come in lump sums, after the quarter); the rest is not in 26AS yet.
        later = sum(e.cr - e.dr for e in W.entries if e.kind == TDS and asof and e.date and e.date > asof)
        later_refs = [e.ref for e in W.entries if e.kind == TDS and asof and e.date and e.date > asof and e.ref]
        if tds_total < 0 and later > 0:
            part = -min(later, -tds_total)
            add(f"TDS cut by {name}, booked by Walkover after {asof:%d-%b-%Y}", "None: already in Walkover's books",
                part, later_refs)
            tds_total -= part
        if tds_total < 0:
            add(f"TDS cut by {name}, not yet in Walkover's books (not in 26AS yet)",
                f"Check 26AS; if it is not there, ask {name} to deposit or correct the TDS", tds_total, tds_refs)
        elif tds_total > 0:
            add(f"TDS booked by Walkover is more than {name} cut", "Check the TDS entries against 26AS",
                tds_total, tds_refs)
    reason_list = sorted(reasons.values(), key=lambda r: -abs(r["amount"]))

    # ---- invoice by invoice
    # What the customer booked for each Walkover invoice, net of its own TDS: either booked net, or booked gross
    # with a separate TDS journal against the invoice (linked by our invoice number, or its own entry number).
    # An invoice is known by its number; one without a number (an export with no voucher-number column) by its date,
    # as ledger_rows joins the unnumbered lines of one day into one invoice.
    def inv_id(ref: str, d) -> str:
        return ref or f"@{d.isoformat() if hasattr(d, 'isoformat') else d}"

    booked, key_to_ref = {}, {}
    for m in out.res.matches:
        if m.w and m.c and m.w[0].kind == INVOICE:
            k = inv_id(m.w[0].ref, m.w[0].date)
            booked[k] = booked.get(k, 0) + m.c_amount
            for e in m.w + m.c:
                if e.inv_key:
                    key_to_ref[e.inv_key] = k
    o = out.res.orient
    for e in out.res.C.entries:
        ref = key_to_ref.get(e.inv_key) if e.kind == TDS and e.inv_key else None
        if ref in booked:
            booked[ref] += o * (e.dr - e.cr)
    rows, _notes = ledger_rows(Wa)
    invoices = []
    for x in rows:
        check_row(x)
        if x.is_opening and x.remaining == 0:
            continue
        after = booked.get(inv_id(x.invoice_no, x.invoice_date))
        if after is None or not (0 <= x.invoice - after <= 0.15 * x.invoice):
            after = x.expected if x.expected is not None else x.invoice
        tds = x.invoice - after
        received = x.payment or 0
        remaining = after - received
        if abs(remaining) <= ROUND_OK:
            status, remaining = "Paid", 0
        else:
            status = "Not paid" if not received else ("Short paid" if remaining > 0 else "Excess paid")
        pct = round(tds / (x.invoice / 1.18) * 100) if tds and x.invoice else 0
        invoices.append({"date": x.invoice_date, "invoice": "Opening balance" if x.is_opening else (x.invoice_no or "No number"),
                         "amount": _rs(x.invoice), "tds_pct": pct, "tds": _rs(tds), "after_tds": _rs(after),
                         "received_on": x.received_date, "received": _rs(received), "from_advance": 0, "remaining": _rs(remaining),
                         "entry_no": x.entry_no, "of_payment": 0, "parts": x.parts,
                         "status": status, "short": remaining})
    # a customer ledger that starts later opens with a balance of another day: its advance cannot be compared
    comparable = not any(bl.category == "opening" and "ledger starts" in bl.label for bl in br.lines)
    advance = _use_advance(invoices, Wa, Ca, o, comparable)
    counts = {"all": len(invoices), "pending": sum(i["status"] not in SETTLED for i in invoices)}
    invoices = [y for i in invoices for y in _split(i)]
    pending = [i for i in invoices if i["status"] not in SETTLED]
    tot = lambda rows_, k: round(sum(r[k] for r in rows_), 2)
    keys = ("amount", "tds", "after_tds", "received", "from_advance", "remaining")
    out_ = {
        "customer": name, "as_on": asof.isoformat() if asof else None, "walkover_file": w_file, "customer_file": c_file,
        "balances": {"walkover": _rs(w_bal), "customer": _rs(c_bal), "difference": _rs(c_bal - w_bal)},
        "reasons": [{**r, "amount": _rs(r["amount"])} for r in reason_list],
        "explained": _rs(sum(r["amount"] for r in reason_list)), "unexplained": _rs(br.residual),
        "invoices": invoices, "pending": pending, "counts": counts,     # counts: invoices; the lists: one row per entry
        "totals": {k: tot(pending, k) for k in keys},
        "all_totals": {k: tot(invoices, k) for k in keys},
        "left_out": [{"side": "Walkover" if e.side == "W" else name, "date": e.date.isoformat(),
                      "ref": e.ref or e.ref2 or "", "amount": _rs(abs(e.dr - e.cr)), "narration": e.narration[:60]}
                     for e in left_out],
        "advance": advance,
    }
    out_["advance_note"] = advance_note(out_)
    return out_


# ============================================================================== the Excel a person reads
INVOICE_HEADERS = ["Invoice date", "Invoice no.", "Invoice amount", "TDS %", "TDS cut", "Amount after TDS",
                   "Received on", "Received", "Remaining", "Status"]


def write_excel(s: dict, path: str) -> None:
    """Two sheets: 'Reconciliation' (balances, why they differ, what is still due) and 'All invoices'."""
    import datetime as dt
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    name = s["customer"]
    bold, title, part = Font(bold=True), Font(bold=True, size=15), Font(bold=True, size=13)
    head_fill = PatternFill("solid", fgColor="E8EEF7")
    due_fill = PatternFill("solid", fgColor="FFF4CC")
    thin = Side(style="thin", color="B7C3D4")
    box = Border(top=thin, bottom=thin, left=thin, right=thin)
    money = "#,##,##0.00;-#,##,##0.00"
    asof = dt.date.fromisoformat(s["as_on"]) if s.get("as_on") else None
    d = lambda iso: dt.date.fromisoformat(iso) if iso else None

    def table(ws, r, headers, rows, money_cols, total=False, due=None):
        for c, h in enumerate(headers, 1):
            cell = ws.cell(r, c, h)
            cell.font, cell.fill, cell.border = bold, head_fill, box
            cell.alignment = Alignment(wrap_text=True, vertical="center")
        for i, row in enumerate(rows, 1):
            last = total and i == len(rows)
            for c, v in enumerate(row, 1):
                cell = ws.cell(r + i, c, v)
                cell.border = box
                cell.alignment = Alignment(wrap_text=c == 4 and len(headers) == 4, vertical="top")
                if c in money_cols:
                    cell.number_format = money
                if isinstance(v, dt.date):
                    cell.number_format = "DD-MMM-YY"
                if last:
                    cell.font = bold
                elif due and due(row):
                    cell.fill = due_fill
        return r + len(rows) + 1

    # the column "From advance" is there only when an advance was used
    adv = bool((s.get("advance") or {}).get("used"))
    # "Entry no." only when the ledger has them, "Part of payment" only when a payment is shared between entries
    ent = any(i.get("entry_no") for i in s["invoices"])
    shared = any(i.get("of_payment") for i in s["invoices"])
    headers = INVOICE_HEADERS[:2] + (["Entry no."] if ent else []) + INVOICE_HEADERS[2:8] \
        + (["Part of payment"] if shared else []) + (["From advance"] if adv else []) + INVOICE_HEADERS[8:]
    inv_money = {headers.index(h) + 1 for h in headers
                 if h in ("Invoice amount", "TDS cut", "Amount after TDS", "Received", "Part of payment", "From advance",
                          "Remaining")}
    is_due = lambda row: row[-1] not in SETTLED

    def inv_row(i):
        return [d(i["date"]), i["invoice"]] + ([i.get("entry_no", "")] if ent else []) \
            + [i["amount"], f"{i['tds_pct']}%", i["tds"], i["after_tds"], d(i["received_on"]), i["received"]] \
            + ([(i["of_payment"] if i["received"] else 0) or None] if shared else []) \
            + ([i["from_advance"]] if adv else []) + [i["remaining"], i["status"]]

    def total_row(t):
        return ["Total", ""] + ([""] if ent else []) + [t["amount"], "", t["tds"], t["after_tds"], "", t["received"]] \
            + ([""] if shared else []) + ([t["from_advance"]] if adv else []) + [t["remaining"], ""]

    wb = Workbook()
    ws = wb.active
    ws.title = "Reconciliation"
    ws["A1"] = f"Reconciliation: Walkover Web Solutions and {name}"
    ws["A1"].font = title
    ws["A2"] = (f"Both books compared as on {asof:%d-%b-%Y}. " if asof else "") + \
        f"Amounts in rupees. A positive balance means {name} owes Walkover."
    if s.get("left_out"):
        ws["A3"] = "Left out (dated after that day): " + "; ".join(
            f"{x['side']} {x['ref'] or x['narration']} {x['amount']:,.2f}" for x in s["left_out"][:6])

    ws["A5"] = "1. Balances"
    ws["A5"].font = part
    b = s["balances"]
    r = table(ws, 6, ["", "Amount"], [["Balance as per Walkover's books", b["walkover"]],
                                      [f"Balance as per {name}'s books", b["customer"]],
                                      ["Difference", b["difference"]]], {2}, total=True)

    ws.cell(r + 1, 1, "2. Why the two balances differ").font = part
    rows = [[x["reason"], x["amount"], x["action"], ", ".join(x["entries"][:12]) +
             (f" and {len(x['entries']) - 12} more" if len(x["entries"]) > 12 else "")] for x in s["reasons"]]
    rows.append(["Total explained", s["explained"], "", ""])
    r = table(ws, r + 2, ["Reason", "Amount", "What to do", "Entries"], rows, {2}, total=True)
    ws.cell(r, 1, f"Unexplained difference: {s['unexplained']:,.2f}" +
            ("   (0: every rupee is explained)" if not s["unexplained"] else "   CHECK: should be 0"))

    ws.cell(r + 2, 1, f"3. Still to be received from {name}, invoice by invoice (after TDS)").font = part
    pend = [inv_row(i) for i in s["pending"]]
    if pend:
        r = table(ws, r + 3, headers, pend + [total_row(s["totals"])], inv_money, total=True, due=is_due)
    else:
        ws.cell(r + 3, 1, "Nothing: every invoice is settled.")
        r += 4
    if s.get("advance_note"):
        note = ws.cell(r, 1, s["advance_note"])
        note.alignment = Alignment(wrap_text=True, vertical="top")
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=len(headers))
        ws.row_dimensions[r].height = 48
        r += 1
    ws.cell(r, 1, "Every invoice, the paid ones too, is on the sheet 'All invoices'.")
    # columns A-D of the first sheet also hold the balances and the reasons
    wide = {"Invoice date": 13, "TDS %": 8, "TDS cut": 13, "Amount after TDS": 17, "Received on": 13, "Entry no.": 11,
            "Remaining": 14, "Status": 25 if adv else 13}
    for c, h in enumerate(headers):
        ws.column_dimensions[get_column_letter(c + 1)].width = {0: 48, 1: 16, 2: 40, 3: 44}.get(c, wide.get(h, 16))

    ws2 = wb.create_sheet("All invoices")
    ws2["A1"] = f"Every invoice to {name}: TDS cut, received and remaining"
    ws2["A1"].font = part
    table(ws2, 3, headers, [inv_row(i) for i in s["invoices"]] + [total_row(s["all_totals"])],
          inv_money, total=True, due=is_due)
    for c, h in enumerate(headers):
        ws2.column_dimensions[get_column_letter(c + 1)].width = wide.get(h, 16)
    wb.save(path)
