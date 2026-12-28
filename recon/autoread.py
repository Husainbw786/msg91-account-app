"""EXTRACTION=auto: the rules read every file first; AI reads a file only when the rules' reading is in doubt.

Order for one file:
  1. A layout AI once read and the file's own numbers proved: reused by code, no AI (header row matched exactly).
  2. The rules read it (a saved rules layout is reused). Proven, and none of the doubts below → done, no AI.
  3. Doubt about the reading (not proven, no table found, an opening balance among the entries, Walkover invoices
     without numbers) → AI reads the whole file. Its reading is kept only if the file's own numbers support it
     better; a reading AI proved is saved so step 1 handles that layout next time.
     Doubt only about the row labels (many rows no rule could label) → AI labels the rows of the rules' reading.
  4. Neither reading proven → the better one is kept, and step 1 of the web app shows it for a person to check.

A layout where AI was tried and did no better is remembered too, so AI is not asked again for it.
AI never types a number: amounts and dates are always copied from the cells, and reconciliation uses no AI.
"""
from __future__ import annotations

import copy
import datetime as dt
from pathlib import Path
from typing import Callable, Optional

from .ai import AIStats
from .classify import INVOICE, OPENING, UNKNOWN, classify
from .grid import Sheet, load
from .parser import Ledger, _parse_sheet, parse_file, split_sheet

RANK = {"green": 2, "amber": 1, "red": 0}
RANK_WORD = {"green": "proven", "amber": "only partly proven", "red": "not proven"}

# doubts about the reading (AI reads the whole file) and about the labels only (AI labels the rows)
READING, LABELS = "reading", "labels"
MIN_ROWS = 3                # a doubt about rows needs at least this many rows ...
UNNUMBERED_SHARE = 0.3      # ... and this share of Walkover's invoices without a number
UNLABELLED_SHARE = 0.2      # ... or this share of all rows with no rule-based label


def doubts(led: Optional[Ledger], side: str) -> list[tuple[str, str]]:
    """Why a rules reading should not be trusted on its own: (READING | LABELS, plain reason). Empty = trust it."""
    if led is None:
        return [(READING, "the rules found no ledger table in the file")]
    out: list[tuple[str, str]] = []
    if led.confidence != "green":
        out.append((READING, f"the rules' reading is {RANK_WORD[led.confidence]} by the file's own totals and "
                             f"balances"))
    if any(t.meta.get("date_basis") == "default" for t in led.tables) and len(led.entries) >= MIN_ROWS:
        out.append((READING, "its dates could be read day-first or month-first, and nothing in the file settles "
                             "which"))
    stray = [e for e in led.entries if e.kind == OPENING]
    if stray:
        out.append((READING, f"an opening balance row sits among the entries (row {stray[0].rows[0]})"))
    if side == "W":
        inv = [e for e in led.entries if e.kind == INVOICE]
        debits = [e for e in led.entries if e.kind != OPENING and e.dr > e.cr]
        if not inv and len(debits) >= MIN_ROWS:
            out.append((READING, f"none of its {len(debits)} debit entries was read as an invoice"))
        bare = [e for e in inv if not (e.inv_key or e.ref or e.ref2)]
        if len(bare) >= MIN_ROWS and len(bare) >= UNNUMBERED_SHARE * len(inv):
            out.append((READING, f"{len(bare)} of {len(inv)} invoices were read without an invoice number"))
    real = [e for e in led.entries if e.kind != OPENING]
    unlabelled = [e for e in real if e.kind == UNKNOWN or (e.kind_why or "default") == "default"]
    if len(unlabelled) >= MIN_ROWS and len(unlabelled) >= UNLABELLED_SHARE * len(real):
        out.append((LABELS, f"{len(unlabelled)} of {len(real)} rows could not be labelled by the rules"))
    return out


# ------------------------------------------------------------------ layouts AI proved
def _norm(s: str) -> str:
    import re
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def header_signature(sheet: Sheet, row: int) -> str:
    """The header row exactly as laid out: each labelled column and its label. Two files with the same signature
    have the same columns in the same places, so the columns AI chose for one fit the other."""
    if row < 0 or row >= sheet.nrows:
        return ""
    cells = [f"{c}={_norm(sheet.cell(row, c).text)}" for c in range(sheet.ncols) if _norm(sheet.cell(row, c).text)]
    return "|".join(cells) if len(cells) >= 3 else ""


def _layouts(store) -> dict:
    return store.data.setdefault("ai_layouts", {}) if store is not None else {}


def save_ai_layout(store, led: Ledger, path) -> bool:
    """Remember the layout AI chose for a ledger the file's own numbers proved."""
    spec = (led.meta or {}).get("ai_spec")
    if store is None or not spec or led.confidence != "green":
        return False
    p = split_sheet(str(path))[0]
    sheet = next((s for s in load(p) if s.name == spec.get("ledger_sheet")), None)
    tables = [t for t in spec.get("tables", []) if int(t.get("header_row") or 0) > 0]
    if sheet is None or not tables:
        return False
    first = tables[0]
    sig = header_signature(sheet, int(first["header_row"]) - 1)
    if not sig:
        return False
    keep = {k: first[k] for k in ("columns", "date_format") if k in first}
    keep["data_offset"] = int(first.get("first_data_row") or first["header_row"] + 1) - int(first["header_row"])
    entry = _layouts(store).setdefault(sig, {"first_seen": str(dt.date.today()), "uses": 0})
    entry.update({"table": keep, "party_account": spec.get("party_account") or "", "last_source": Path(p).name})
    return True


def read_with_saved_ai_layout(path, side: str, store, sheet_name: Optional[str] = None) -> Optional[Ledger]:
    """A file whose header row matches a layout AI read and proved before: read it with that layout, no AI."""
    saved = _layouts(store)
    if not saved:
        return None
    from .extract import tables_from_spec
    p = split_sheet(str(path))[0]
    for sh in load(p):
        if sheet_name and sh.name.lower() != sheet_name.lower():
            continue
        for r in range(min(sh.nrows, 80)):
            sig = header_signature(sh, r)
            hit = saved.get(sig) if sig else None
            if not hit:
                continue
            # the same header can repeat further down (a sheet that restarts): one table per repeat
            starts = [r] + [x for x in range(r + 1, sh.nrows) if header_signature(sh, x) == sig]
            t = hit["table"]
            spec = {"ledger_sheet": sh.name, "party_account": hit.get("party_account", ""),
                    "tables": [{"header_row": x + 1, "first_data_row": x + 1 + t.get("data_offset", 1),
                                "last_data_row": 0, "date_format": t.get("date_format", "unknown"),
                                "columns": t.get("columns", [])} for x in starts]}
            tables = tables_from_spec(sh, spec)
            led = _parse_sheet(sh, side, p, None, None, tables) if tables else None
            if led is None or led.confidence != "green":
                return None                      # the saved layout does not prove this file: read it afresh
            info = classify(led.entries, led.party_account or "")
            led.meta = {"invoice_side": info["invoice_side"], "extraction": "ai-layout"}
            hit["uses"] = hit.get("uses", 0) + 1
            led.notes.insert(0, "Read with a layout AI chose for an earlier file of this format and the file's own "
                                "numbers proved; no AI was needed this time.")
            return led
    return None


# ------------------------------------------------------------------ the auto reader
def _ai_not_better(store, led: Optional[Ledger]) -> bool:
    if store is None or led is None or not led.tables:
        return False
    tried = store.data.get("ai_not_better", {})
    return all(t.meta.get("fingerprint") in tried for t in led.tables)


def _mark_ai_not_better(store, led: Optional[Ledger]) -> None:
    if store is None or led is None:
        return
    tried = store.data.setdefault("ai_not_better", {})
    for t in led.tables:
        if t.meta.get("fingerprint"):
            tried[t.meta["fingerprint"]] = str(dt.date.today())


def _score(led: Optional[Ledger], side: str) -> tuple[int, int]:
    """Higher is better: proof level first, then fewer doubts."""
    if led is None:
        return (-1, 0)
    return (RANK[led.confidence], -len(doubts(led, side)))


def auto_extract(path, side: str, label: str, store, ai, stats: AIStats, sheet: Optional[str],
                 overrides, ai_read: Callable[[], Ledger]) -> Ledger:
    """Rules first, AI only when needed. `ai_read` reads the whole file with AI (and the page-image reader for
    PDFs); it is called at most once."""
    if overrides:
        # the user set the columns in step 1: follow them, no AI
        led = parse_file(path, side, sheet or None, store=store, role_overrides=overrides)
        info = classify(led.entries, led.party_account or "")
        led.meta = {"invoice_side": info["invoice_side"], "extraction": "rules"}
        led.notes.insert(0, "Read with the columns you set.")
        return led

    led = read_with_saved_ai_layout(path, side, store, sheet)
    if led is not None and not [d for d in doubts(led, side) if d[0] == READING]:
        stats.note(f"{label}: read with a saved AI layout; no AI call")
        return led

    formats_before = copy.deepcopy(store.data.get("formats", {})) if store is not None else None
    try:
        rules = parse_file(path, side, sheet or None, store=store)
    except ValueError:
        rules = None
    if rules is not None:
        info = classify(rules.entries, rules.party_account or "")
        rules.meta = {"invoice_side": info["invoice_side"], "extraction": "rules"}

    found = doubts(rules, side)
    if not found:
        rules.notes.insert(0, "Read by rules and proven by the file's own totals and balances; AI was not needed.")
        stats.note(f"{label}: read by rules and proven; no AI call")
        return rules
    why = "; ".join(r for _, r in found)
    if ai is None:
        if rules is None:
            raise ValueError("No ledger table found, and AI reading is not available on this server to try "
                             "instead.")
        rules.notes.insert(0, f"Read by rules. AI would have been asked to read it ({why}), but AI reading is not "
                              f"available on this server.")
        return rules
    if _ai_not_better(store, rules):
        rules.notes.insert(0, f"Read by rules ({why}). AI read this layout before and did no better, so it was "
                              f"not asked again.")
        stats.note(f"{label}: AI skipped; it did no better on this layout before")
        return rules

    if rules is not None and all(kind == LABELS for kind, _ in found):
        # the reading is proven; only the labels are in doubt: AI labels the rows, the reading stays
        from .extract import _direction_guard, type_entries
        type_entries(rules.entries, ai, stats, label)
        _direction_guard(rules.entries, rules.meta["invoice_side"], stats)
        rules.meta["extraction"] = "rules+ai-labels"
        rules.meta["extraction_why"] = why
        rules.notes.insert(0, f"Read by rules; AI labelled the rows because {why}.")
        stats.note(f"{label}: AI labelled the rows ({why})")
        return rules

    stats.note(f"{label}: AI asked to read the file because {why}")
    try:
        alt = ai_read()
    except Exception as exc:                     # AI is a second chance, never a new failure
        alt = None
        stats.note(f"{label}: AI could not read the file ({type(exc).__name__}: {str(exc)[:120]})")
    if alt is not None and _score(alt, side) > _score(rules, side):
        if store is not None and formats_before is not None:
            store.data["formats"] = formats_before          # do not keep the layout the rules got wrong
        saved = save_ai_layout(store, alt, path)
        alt.meta["extraction_why"] = why
        alt.notes.insert(0, f"Read with AI because {why}. The AI's reading is {RANK_WORD[alt.confidence]}"
                            + ("; its layout is saved, so files of this format are read without AI next time."
                               if saved else "."))
        return alt
    if rules is None:
        if alt is not None:
            alt.meta["extraction_why"] = why
            return alt
        raise ValueError("No ledger table found: no sheet has rows with both a date and an amount, and AI could "
                         "not find one either.")
    _mark_ai_not_better(store, rules)
    rules.meta["extraction_why"] = why
    rules.notes.insert(0, f"Read by rules ({why}). AI was asked to read it too"
                          + (f", but its reading was {RANK_WORD[alt.confidence]} and no better" if alt is not None
                             else ", but could not") + "; the rules' reading is kept. Check it below.")
    return rules
