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


EXPORT_ADVICE = ("Export Walkover's ledger again with the Vch Type and Voucher Number columns (Date, Particulars, Vch "
                 "Type, Entry No., Voucher Number, Voucher Amount, Debit, Credit, Balance) and reconcile that file.")
MISMATCH_SHARE = 0.2      # under this share of entries paired on BOTH sides, the ledgers do not belong together
MISMATCH_MIN = 4          # ...when each side has at least this many entries


def mismatch(res: Result) -> bool:
    """The two ledgers have (almost) nothing in common: different companies, the wrong file, or different periods.
    A real pair always shares most payments and invoices, even when many items are still open."""
    from .pipeline import paired_counts
    c = paired_counts(res)
    if min(c["w_total"], c["c_total"]) < 2 or max(c["w_total"], c["c_total"]) < MISMATCH_MIN:
        return False                     # too little on either side to judge
    # The larger ledger hardly pairs, and the smaller one not mostly either. A real but short ledger (a customer
    # who sent only its last quarter) pairs mostly, so it is not flagged; one coincidental pair in a tiny ledger
    # does not hide a mismatch.
    (big_total, big_paired), (small_total, small_paired) = sorted(
        [(c["w_total"], c["w_paired"]), (c["c_total"], c["c_paired"])], reverse=True)
    return big_paired < MISMATCH_SHARE * big_total and small_paired < 0.6 * small_total


def warnings(res: Result) -> list[str]:
    W, C, o = res.W, res.C, res.orient
    out: list[str] = []

    # 0. two ledgers that do not belong together: every entry would be "not yet accounted" and the bridge would
    #    still close, so this must be said before anything else
    if mismatch(res):
        from .pipeline import paired_counts
        c = paired_counts(res)
        first = [d for d in (W.first_date, C.first_date) if d]
        last = [d for d in (W.last_date, C.last_date) if d]
        apart = first and last and (max(first) > min(last))
        out.append(f"These two ledgers have almost nothing in common: {c['w_paired']} of {c['w_total']} entries in "
                   f"Walkover's ledger and {c['c_paired']} of {c['c_total']} in the counterparty's pair with each "
                   f"other. They are probably for different companies, or a wrong file was uploaded"
                   + (", or they cover different periods (they do not overlap)" if apart else "")
                   + ". Check both files before using this result.")
        return out                       # the other checks would only repeat it

    # 1. Walkover's invoices without a number cannot be paired by number (tiers T1/T2)
    w_inv = [e for e in W.entries if e.kind == INVOICE]
    unnumbered = [e for e in w_inv if not (e.inv_key or e.ref or e.ref2)]
    no_number_column = bool(W.tables) and not any({"ref", "ref2"} & set(t.roles) for t in W.tables)
    debits = [e for e in W.entries if e.kind != OPENING and e.dr > e.cr]
    if not w_inv and len(debits) >= MIN:
        out.append(f"Walkover's ledger: none of its {len(debits)} debit entries was read as an invoice, so the "
                   f"invoice list is empty. "
                   + (EXPORT_ADVICE if no_number_column else "Check the columns (Check columns again)."))
    elif len(unnumbered) >= MIN and len(unnumbered) >= 0.3 * len(w_inv):
        if no_number_column:
            out.append(f"Walkover's ledger has no invoice / voucher number column, so its {len(w_inv)} invoices "
                       f"could only be paired by amount and date, and invoices raised on the same day show as one. "
                       + EXPORT_ADVICE)
        else:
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
