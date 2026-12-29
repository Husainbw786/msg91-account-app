"""What the TDS page shows, worked out here so that the page only displays it. The workbook uses the same rows.

report(result) takes the saved result of tdsreco.reconcile() and returns totals, differences, party-wise mismatches, duplicates,
timing differences and the checks. Nothing uncertain is counted as matched: it is listed as "to confirm"."""
from __future__ import annotations

from .tdsreco import ALIAS, SLOTS, TIMING, inr, name_key, same_company

DUPLICATES = ("Duplicate ledger entry", "Repeated deductor row")
SHEETS = "TDS sheets disagree"
WARN = ("Check the upload fields", "Check the cutoff date")
GROUPS = {"not_booked": "Reported, not booked", "not_reported": "Booked, not reported", "excess": "Booked in excess", "short": "Booked short",
          "timing": "Timing to confirm", "name": "Party name to confirm", "sheets": "Government and Giddh differ"}


def _group(x: dict) -> str:
    """Why a party does not agree. '' when it does."""
    if x["status"] == TIMING:
        return "timing"
    if x["status"] == ALIAS:
        return "name"
    return next((g for g, k in (("not_booked", "only_tax"), ("not_reported", "only_books"), ("excess", "excess"), ("short", "short")) if x[k]), "")


def mismatches(R: dict) -> list[dict]:
    """One row per party that does not agree between the Government sheet, the Giddh sheet and the ledger."""
    cross = R.get("cross") or {}
    giddh = dict(cross.get("by") or {})
    differ = {(f["party"], f["tan"]) for f in R["flags"] if f["kind"] == SHEETS}
    rows = []
    for x in R["lines"]:
        g = giddh.pop(x.get("key") or "", None)
        if g is None and not x["tax"] and giddh:                 # in the ledger and only in the Giddh sheet
            k = next((k for k, v in giddh.items() if (v["name"], v["tan"]) in differ and name_key(v["name"]) == name_key(x["party"]) and same_company(v["name"], x["party"])), None)
            g = giddh.pop(k) if k else None
        why = _group(x)
        off = g is not None and (g["name"], g["tan"]) in differ or (x["party"], x["tan"]) in differ
        if not why and not off:
            continue
        note = x["note"]
        if off:
            note = f"{note} Government shows {inr(x['tax'])}, Giddh shows {inr(g['tax'] if g else 0)}.".strip()
        booked = x["in_period"] + x["later"]
        rows.append({"group": why or "sheets", "party": x["party"], "tan": x["tan"], "ledger": x["ledger"], "gov": x["tax"], "giddh": g["tax"] if g else 0,
                     "booked": booked, "diff": booked - x["tax"], "note": note})
    for v in giddh.values():                                      # only in the Giddh sheet: no credit is taken from it
        if (v["name"], v["tan"]) in differ:
            rows.append({"group": "sheets", "party": v["name"], "tan": v["tan"], "ledger": "", "gov": 0, "giddh": v["tax"], "booked": 0, "diff": 0,
                         "note": "Only in the Giddh sheet. Not in the Government 26AS, so no credit is counted."})
    order = list(GROUPS)
    return sorted(rows, key=lambda r: (order.index(r["group"]), -abs(r["diff"]), -abs(r["gov"] - r["giddh"])))


def report(R: dict) -> dict:
    t, X, cross = R["totals"], R["lines"], R.get("cross")
    names = [r for r in R["reviews"]["parties"] if not r["decision"]]
    times = [r for r in R["reviews"]["timing"] if not r["decision"]]
    dup = [f for f in R["flags"] if f["kind"] in DUPLICATES]
    n = lambda k: sum(1 for x in X if x[k])                       # noqa: E731
    items = [
        ("not_booked", "TDS reported but not booked", n("only_tax"), t["only_tax"], "In the Government 26AS, no ledger entry found."),
        ("not_reported", "TDS booked but not reported", n("only_books"), t["only_books"], "In the ledger, but the deductor has not reported it."),
        ("excess", "Booked in excess", n("excess"), t["excess"], "The ledger has more than the 26AS."),
        ("short", "Booked short", n("short"), t["short"], "The ledger has less than the 26AS."),
        ("waiting", "Timing: waiting for the next 26AS", n("timing"), t["timing"], "Ledger entries dated after the period the 26AS covers."),
        ("timing", "Timing: to confirm", len(times), t["confirm_tax"],
         f"26AS credits not booked in time, where later entries of {inr(t['confirm_books'])} may include them. Not assumed." if times else "No open questions."),
        ("name", "Party names: to confirm", len(names), t["alias_tax"],
         f"26AS credits whose party name differs from ledger entries of {inr(t['alias_books'])}. Not merged." if names else "No open questions."),
        ("duplicates", "Possible duplicate entries", len(dup), sum(f["amount"] for f in dup), "Same party, date and amount more than once. May also be counted in a row above." if dup else "None found."),
    ]
    if cross:
        items.append(("sheets", "Government and Giddh sheets differ", cross["differ"], cross["gov"] - cross["giddh"],
                      "Compared party by party, never added." if cross["differ"] else f"All {cross['gov_parties']} deductors agree."))
    upto, by_id = R["covered_to"], {e["id"]: e for e in R["entries"]}
    waiting = []
    for x in X:
        if x["timing"]:
            late = [by_id[i] for i in x.get("entries") or [] if upto and (by_id[i]["date"] or "") > upto]
            waiting.append({"party": x["party"], "tan": x["tan"], "amount": x["timing"], "dates": [[e["row"], e["date"], e["amount"]] for e in late]})
    failed = [c for c in R["checks"] if not c["ok"]]
    rows: dict = {}                                               # what was read from each uploaded file
    for q in R["tables"]:
        if q["role"] in ("tax_statement", "books"):
            f = rows.setdefault((q.get("slot") or "", q["file"]), {"label": SLOTS.get(q.get("slot") or "", "File"), "file": q["file"], "rows": 0, "lines": 0})
            f["rows"] += q["records"]
            f["lines"] += q["lines"]
    return {
        "totals": {"gov": cross["gov"] if cross else t["tax"], "giddh": cross["giddh"] if cross else None, "ledger": t["books"], "book": t["book"], "reverse": t["reverse"], "hold": t["hold"],
                   "final": t["adjusted"], "provisional": bool(names or times), "to_confirm": len(names) + len(times),
                   "gov_parties": cross["gov_parties"] if cross else sum(1 for x in X if x["tax"]), "giddh_parties": cross["giddh_parties"] if cross else None,
                   "sheets_differ": cross["differ"] if cross else None},
        "read": list(rows.values()), "ai": bool(R.get("ai")),
        "period": {"to": upto, "from": R["covered_by"]},
        "items": [dict(zip(("key", "label", "count", "amount", "note"), i)) for i in items],
        "groups": GROUPS, "mismatches": mismatches(R),
        "duplicates": [{k: f[k] for k in ("kind", "party", "amount", "detail")} for f in dup],
        "waiting": sorted(waiting, key=lambda w: -abs(w["amount"])),
        "warnings": [f["detail"] for f in R["flags"] if f["kind"] in WARN],
        "other": [{k: f[k] for k in ("kind", "party", "amount", "detail")} for f in R["flags"] if f["kind"] not in (*DUPLICATES, *WARN, SHEETS)],
        "checks": {"ok": not failed and not t["difference"], "passed": len(R["checks"]) - len(failed), "total": len(R["checks"]),
                   "failed": [{"check": c["check"], "where": c["where"], "a": c["a"], "b": c["b"]} for c in failed]},
        "expected": R["expected_tds"]["why"],
    }
