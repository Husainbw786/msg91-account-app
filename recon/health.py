"""Warning signs that a reconciliation which balances may still be wrong.

The bridge always closes (every unpaired entry lands in a named line), so "Unexplained difference: 0" alone does not
prove the ledgers were read right. A reading problem shows instead as invoices left open on BOTH sides that are
plainly the same invoices: same dates, amounts a steady few percent apart. These checks look for that and for the
reading faults that cause it, and say what to check. They change no number.
"""
from __future__ import annotations

from .classify import INVOICE, JOURNAL, OPENING
from .match import Result

MIN = 3


def warnings(res: Result) -> list[str]:
    W, C, o = res.W, res.C, res.orient
    out: list[str] = []

    # 1. Walkover's invoices without a number cannot be paired by number (tiers T1/T2)
    w_inv = [e for e in W.entries if e.kind == INVOICE]
    unnumbered = [e for e in w_inv if not (e.inv_key or e.ref or e.ref2)]
    if len(unnumbered) >= MIN and len(unnumbered) >= 0.3 * len(w_inv):
        out.append(f"Walkover's ledger: {len(unnumbered)} of {len(w_inv)} invoices were read without an invoice "
                   f"number, so they cannot be paired by number. Check that the invoice / voucher number column "
                   f"was read (Check columns again).")

    # 2. the same invoices left open on both sides: close dates, counterparty amount a little below Walkover's
    w_open = [e for e in res.unmatched_w if e.kind == INVOICE and e.date and e.dr > e.cr]
    c_open = [e for e in res.unmatched_c if e.kind in (INVOICE, JOURNAL) and e.date and o * (e.dr - e.cr) > 0]
    from .match import _tds_pattern
    pairs, exact, used = 0, 0, set()
    for w in sorted(w_open, key=lambda e: -(e.dr - e.cr)):
        wa = w.dr - w.cr
        for c in c_open:
            if c.idx in used:
                continue
            ca = o * (c.dr - c.cr)
            if -7 <= (c.date - w.date).days <= 45 and 0.8 <= ca / wa <= 1.0001:
                pairs += 1
                exact += bool(abs(wa - ca) <= 100 or _tds_pattern(wa, wa - ca))   # same amount, or less exact TDS
                used.add(c.idx)
                break
    if pairs >= 2 or exact:
        out.append(f"{pairs} invoice{'s are' if pairs != 1 else ' is'} open on both sides with matching dates and "
                   f"amounts a few percent apart (or less exact TDS): probably the same invoice{'s' if pairs != 1 else ''}"
                   f", not real differences. The ledgers were most likely not "
                   f"read right (often the invoice number column); check the columns before relying on this result.")

    # 3. an opening balance that sits among the entries instead of being the ledger's opening
    for name, led in (("Walkover's", W), ("The counterparty's", C)):
        stray = [e for e in led.entries if e.kind == OPENING]
        if stray:
            out.append(f"{name} ledger has an opening balance row inside its entries (row {stray[0].rows[0]}); its "
                       f"opening balance shows as {led.opening / 100:,.2f}. Check the opening balance.")
    return out
