"""Two stages, kept apart on purpose:

  extract()            reads each workbook into the standard ledger format: rules first and AI only when the
                       rules' reading is in doubt (EXTRACTION=auto, the default; see autoread.py), AI for every
                       file (EXTRACTION=ai) or rules only, nothing sent to AI (EXTRACTION=rules).
  reconcile_ledgers()  pure maths on the extracted ledgers: matching, bridge, TDS. No AI here.

Used by both the command line and the web app.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Optional

from .ai import AIStats
from .bridge import Bridge, build_bridge
from .classify import classify
from .match import Result, reconcile
from .parser import Ledger, parse_file
from .profiles import ProfileStore
from .tds import TdsReport, analyse_tds


def extraction_mode() -> str:
    """rules: rules only, nothing is sent to AI. ai: AI reads every file. auto (default): the rules read every file
    and AI only the ones whose reading is in doubt (recon/autoread.py)."""
    mode = os.environ.get("EXTRACTION", "auto").lower()
    return mode if mode in ("rules", "ai") else "auto"


@dataclass
class Outcome:
    W: Ledger
    C: Ledger
    res: Result
    bridge: Bridge
    tds: TdsReport
    ai: AIStats = field(default_factory=AIStats)
    swapped: bool = False          # the two files had been uploaded in each other's places; reconciled swapped
    swap_detail: dict = field(default_factory=dict)


class ExtractionUnavailable(RuntimeError):
    pass


def extract(path, side: str, counterparty: str, store: Optional[ProfileStore] = None, ai=None,
            stats: Optional[AIStats] = None, sheet: Optional[str] = None, overrides=None) -> Ledger:
    from .rows import PARTY_HINT
    token = PARTY_HINT.set(counterparty or "")
    try:
        return _extract(path, side, counterparty, store, ai, stats, sheet, overrides)
    finally:
        PARTY_HINT.reset(token)


def _extract(path, side: str, counterparty: str, store: Optional[ProfileStore] = None, ai=None,
             stats: Optional[AIStats] = None, sheet: Optional[str] = None, overrides=None) -> Ledger:
    stats = stats or AIStats()
    if extraction_mode() == "rules":
        led = parse_file(path, side, sheet or None, store=store, role_overrides=overrides or None)
        info = classify(led.entries, led.party_account or "")
        led.meta = {"invoice_side": info["invoice_side"], "extraction": "rules"}
        led.notes.insert(0, "Extracted with rules (EXTRACTION=rules); AI extraction is switched off.")
        return led
    label = "Walkover's books" if side == "W" else f"{counterparty}'s books"
    if extraction_mode() == "auto":
        from .autoread import auto_extract
        return auto_extract(path, side, label, store, ai, stats, sheet, overrides,
                            lambda: _ai_read(path, side, label, store, ai, stats, sheet, None))
    if ai is None:
        raise ExtractionUnavailable("AI extraction is not configured on the server: set the viaSocket keys "
                                    "(VIASOCKET_ORG_ID, VIASOCKET_PROJECT_ID, VIASOCKET_EMBED_SECRET).")
    return _ai_read(path, side, label, store, ai, stats, sheet, overrides)


def _ai_read(path, side: str, label: str, store, ai, stats: AIStats, sheet: Optional[str], overrides) -> Ledger:
    """AI reads the whole file (the page-image reader too, for a PDF whose text reading is not proven)."""
    from .extract import extract_ledger
    is_pdf = str(path).lower().endswith(".pdf")
    first_error = None
    try:
        led = extract_ledger(str(path), side, ai, stats, store, sheet, overrides, label)
        led.meta["extraction"] = "ai"
    except Exception as exc:
        if not is_pdf:
            raise
        led, first_error = None, exc
    # a PDF whose text reading is not proven (or unreadable, e.g. a scan): read the page images instead, and keep
    # that reading only if the ledger's own totals prove it better. Never used for a user's own column choice.
    from . import vision
    if is_pdf and not overrides and (led is None or led.confidence != "green") and vision.enabled(ai):
        alt = _vision_ledger(str(path), side, ai, stats)
        rank = {"green": 2, "amber": 1, "red": 0}
        if alt is not None and (led is None or rank[alt.confidence] > rank[led.confidence]):
            if led is not None:
                alt.notes.insert(1, f"The text reading of this PDF was {RANK_WORD[led.confidence]}; the page-image "
                                    f"reading is used instead.")
            led = alt
        elif led is not None:
            stats.note("vision: the page-image reading was not better than the text reading; kept the text reading")
    if led is None:
        raise first_error
    return led


RANK_WORD = {"green": "proven", "amber": "only partly proven", "red": "not proven"}


def _vision_ledger(path: str, side: str, ai, stats: AIStats) -> Optional[Ledger]:
    from . import vision
    from .extract import _direction_guard
    from .parser import _parse_sheet
    from .validate import Check, confidence
    try:
        sheet, notes, (found, total, has_text) = vision.read(path, ai, stats)
    except Exception as exc:                      # the vision reader is a second chance, never a new failure
        stats.note(f"vision: could not read the page images ({type(exc).__name__}: {str(exc)[:120]})")
        return None
    if sheet is None:
        for n in notes:
            stats.note("vision: " + n)
        return None
    led = _parse_sheet(sheet, side, path, None, None, None)
    if led is None:
        stats.note("vision: the rows read from the page images held no ledger")
        return None
    if has_text and total:
        # every amount must also be printed in the PDF's own text; one that is not keeps the ledger unproven
        led.checks.append(Check("amounts found in the PDF's text", found, total,
                                f"{found} of {total} amounts read from the images are in the PDF's text"))
    led.confidence = confidence(led.checks)
    if has_text and total and found < total and led.confidence == "green":
        led.confidence = "amber"
    info = classify(led.entries, led.party_account or "")
    _direction_guard(led.entries, info["invoice_side"], stats)
    led.meta = {"invoice_side": info["invoice_side"], "extraction": "vision"}
    led.notes = notes + led.notes
    return led


def paired_counts(res) -> dict:
    """How many entries on each side ended up paired with the other side (openings and zero lines not counted)."""
    from .classify import OPENING
    paired_w = {e.idx for m in res.matches for e in m.w}
    paired_c = {e.idx for m in res.matches for e in m.c}
    real = lambda es: [e for e in es if e.kind != OPENING and (e.dr or e.cr)]
    ws, cs = real(res.W.entries), real(res.C.entries)
    return {"w_paired": sum(e.idx in paired_w for e in ws), "w_total": len(ws),
            "c_paired": sum(e.idx in paired_c for e in cs), "c_total": len(cs)}


def swap_sides(walkover_file: Ledger, counterparty_file: Ledger) -> tuple[Ledger, Ledger]:
    """Copies of two ledgers with their roles set: the first becomes Walkover's, the second the counterparty's."""
    import copy
    W, C = copy.deepcopy(walkover_file), copy.deepcopy(counterparty_file)
    for led, side in ((W, "W"), (C, "C")):
        led.side = side
        for e in led.entries:
            e.side = side
    return W, C


# Whose books is a ledger? Walkover's own books speak of sales, receipts, the messaging wallet and debtors; the
# customer's books of purchases, bills, payments, expenses, vendors and creditors. Every export carries some of these
# words in its voucher types, narrations or account names.
_SALES_WORDS = re.compile(r"\bsales?\b|\breceipts?\b|\breceived\b|debtors?\b|\bcustomer\b|revenue|income|wallet|output",
                          re.I)
_PURCHASE_WORDS = re.compile(r"purchase|\bbills?\b|payable|creditors?\b|vendor|supplier|expense|\bpaid\b|\bpayments?\b"
                             r"|voucher \(ar/ap\)|\binput\b", re.I)


def whose_books(led: Ledger, min_words: int = 3) -> Optional[float]:
    """+1 = reads like Walkover's own books, -1 = like the customer's; None when the words say too little."""
    sales = purchase = 0
    for e in led.entries:
        text = " ".join([e.vtype or "", e.narration or "", e.account or ""])
        code = (e.vtype or "").strip().upper()          # SAP document types: customer vs vendor account
        sales += bool(_SALES_WORDS.search(text)) or code in ("DR", "DZ", "DG", "RV")
        purchase += bool(_PURCHASE_WORDS.search(text)) or code in ("RE", "KR", "KZ", "KG")
    if sales + purchase < min_words:
        return None
    return (sales - purchase) / (sales + purchase)


def detect_swap(W: Ledger, C: Ledger) -> Optional[dict]:
    """Were the two files uploaded in each other's places? Two signs, both pure maths:
      words    the file in Walkover's place reads like a customer's books (purchases, bills, payments) and the other
               like Walkover's (sales, receipts) - see whose_books;
      pairing  reconciled the other way round, clearly more entries pair (half as many again and 3 more) and at most
               half as much is left open.
    Swapped when the words say so on both files (and pairing does not clearly disagree), or on one file with
    pairing agreeing, or - when the words say nothing - on pairing alone. Never when the words say the files are
    in their right places. Returns None or the evidence."""
    import copy
    from .match import _open_amount
    vw, vc = whose_books(W), whose_books(C)
    clear = lambda v, sign: v is not None and v * sign >= 0.5
    if clear(vw, +1) or clear(vc, -1):
        return None                                    # at least one file is plainly in its right place
    if vw is None or vc is None:
        # a tiny file (a handful of entries): two telling words are enough when they agree with the other file
        sw = vw if vw is not None else whose_books(W, 2)
        sc = vc if vc is not None else whose_books(C, 2)
        if clear(sw, -1) and clear(sc, +1):
            vw, vc = sw, sc
        elif clear(sw, +1) or clear(sc, -1):
            return None
    a = reconcile(copy.deepcopy(W), copy.deepcopy(C))
    ca = paired_counts(a)
    words_both = clear(vw, -1) and clear(vc, +1)
    words_one = clear(vw, -1) or clear(vc, +1)
    share = min(ca["w_paired"] / max(ca["w_total"], 1), ca["c_paired"] / max(ca["c_total"], 1))
    if not words_one and share >= 0.6:
        return None
    W2, C2 = swap_sides(C, W)
    b = reconcile(W2, C2)
    cb = paired_counts(b)
    pa, pb = ca["w_paired"] + ca["c_paired"], cb["w_paired"] + cb["c_paired"]
    oa, ob = _open_amount(a), _open_amount(b)
    pairs_better = pb >= max(1.5 * pa, pa + 3) and ob <= oa // 2
    pairs_not_worse = pb >= 0.8 * pa and ob <= oa * 1.25 + 100
    if (words_both and pairs_not_worse) or (words_one and pb >= pa and ob <= oa + 100) or pairs_better:
        why = []
        if words_one:
            why.append("the file in Walkover's place reads like the customer's books (purchases, bills, payments) "
                       "and the other like Walkover's (sales, receipts)" if words_both else
                       "the wording of the files (sales and receipts against purchases and payments) shows whose "
                       "books each one is")
        if pb > pa:
            why.append(f"{pb} entries pair this way round against {pa} as uploaded")
        return {"paired_as_uploaded": pa, "paired_swapped": pb, "open_as_uploaded": oa, "open_swapped": ob,
                "words": {"walkover_slot": vw, "counterparty_slot": vc}, "reason": "; ".join(why)}
    return None


def reconcile_ledgers(W: Ledger, C: Ledger, counterparty: str, store: Optional[ProfileStore] = None,
                      stats: Optional[AIStats] = None, check_swap: bool = True,
                      swapped_already: Optional[dict] = None) -> Outcome:
    """Pure maths: no AI is called in this function or anything it calls. W and C are the files as uploaded; if they
    were uploaded in each other's places (detect_swap), they are reconciled the right way round and the Outcome says
    so (swapped, swap_detail; its W and C are then the corrected roles). Callers that can read the files again in
    their right roles do so (more exact: a file read in the wrong role may be typed wrongly) and pass the evidence as
    swapped_already."""
    swapped, detail = bool(swapped_already), dict(swapped_already or {})
    if check_swap and not swapped:
        found = detect_swap(W, C)
        if found:
            W, C = swap_sides(C, W)
            swapped, detail = True, found
    res = reconcile(W, C)
    if swapped:
        res.notes.insert(0, f"The two files had been uploaded in each other's places, so they were reconciled the "
                            f"other way round: {detail.get('reason') or 'they pair better that way'}.")
    br = build_bridge(res)
    tds = analyse_tds(res)
    if store is not None:
        store.put_counterparty(counterparty, orient=res.orient, tds_basis=res.c_amount_basis, tds_rate=tds.rate,
                               tds_divisor=tds.divisor, party_account=C.party_account,
                               invoice_side=(C.meta or {}).get("invoice_side"))
    return Outcome(W, C, res, br, tds, stats or AIStats(), swapped, detail)


def run(w_path, c_path, counterparty: str, store: Optional[ProfileStore] = None, ai=None,
        w_sheet=None, c_sheet=None, w_overrides=None, c_overrides=None) -> Outcome:
    stats = getattr(ai, "stats", None) or AIStats()
    W = extract(w_path, "W", counterparty, store, ai, stats, w_sheet, w_overrides)
    C = extract(c_path, "C", counterparty, store, ai, stats, c_sheet, c_overrides)
    found = detect_swap(W, C)
    if found:                                   # given in each other's places: read both again in their real roles
        W = extract(c_path, "W", counterparty, store, ai, stats, c_sheet, c_overrides)
        C = extract(w_path, "C", counterparty, store, ai, stats, w_sheet, w_overrides)
    return reconcile_ledgers(W, C, counterparty, store, stats, check_swap=False, swapped_already=found)
