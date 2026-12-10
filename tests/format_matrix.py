"""Run every scenario (scenario_truth) in every file format (scenario_formats) through the app's pipeline and
check the answer. Used by tests/test_format_matrix.py and by `python tests/format_matrix.py` (prints the matrix).

A run passes only if:
  read      both ledgers are read and not 'not proven' (red)
  balances  each ledger's opening and closing balance equal the truth
  pairs     every Walkover entry the truth pairs with a customer entry ends up in the same match
  bridge    each bridge category (opening / tds / not accounted / timing) holds the truth's amount (within Rs 1),
            nothing lands in 'amount differs', and the unexplained difference is 0
  warnings  the health check raises no warning (a clean reconciliation must not cry wolf)
"""
from __future__ import annotations

import os
import sys
import tempfile
import traceback
import warnings
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
warnings.filterwarnings("ignore")

from scenario_formats import C_FORMATS, FORMATS, W_FORMATS  # noqa: E402
from scenario_truth import SCENARIOS, Scenario  # noqa: E402

TOL = 100


# ---------------------------------------------------------------------------------------------- oracle AI
class OracleAI:
    """Answers the structure request as a correct AI would: the sheet, header row and columns named by LABELS.
    Row typing is left unanswered (the rule-based types stay), as when the AI call fails."""

    def __init__(self, labels: dict, us_dates: bool, party_account: str = ""):
        self.labels, self.us, self.party = labels, us_dates, party_account
        self.calls = 0

    def json(self, task, system, user, schema, effort="medium", max_tokens=0):
        self.calls += 1
        if task != "extract-structure":
            return None
        from recon.grid import load
        path = self.path
        for sh in load(path):
            for r in range(min(sh.nrows, 60)):
                texts = {(c.text or "").strip(): c.c for c in sh.rows[r] if c.text}
                if self.labels.get("date") in texts and sum(v in texts for v in self.labels.values()) >= len(self.labels) - 1:
                    cols = [{"field": f, "column": _letter(texts[lab])} for f, lab in self.labels.items() if lab in texts]
                    return {"ledger_sheet": sh.name, "party_account": self.party, "notes": "",
                            "tables": [{"header_row": r + 1, "first_data_row": r + 2, "last_data_row": 0,
                                        "date_format": "MM/DD/YYYY" if self.us else "DD/MM/YYYY", "columns": cols}]}
        return None


def _letter(c: int) -> str:
    s, c = "", c + 1
    while c:
        c, r = divmod(c - 1, 26)
        s = chr(65 + r) + s
    return s


# ---------------------------------------------------------------------------------------------- one run
@dataclass
class Outcome:
    scenario: str
    w_format: str
    c_format: str
    mode: str
    ok: bool = True
    problems: list = field(default_factory=list)
    info: dict = field(default_factory=dict)

    def fail(self, area: str, msg: str):
        self.ok = False
        self.problems.append(f"{area}: {msg}")


def _extract(path, side, customer, mode, fmt):
    from recon.ai import AIStats
    from recon.pipeline import extract
    if mode == "rules":
        os.environ["EXTRACTION"] = "rules"
        return extract(path, side, customer)
    os.environ["EXTRACTION"] = mode                      # "ai": AI reads every file; "auto": only when in doubt
    labels = FORMATS[fmt][1]
    party = ("Walkover Web Solutions Pvt Ltd" if side == "C" else customer) if fmt == "gl_dump_xlsx" else ""
    ai = OracleAI(labels, fmt == "us_newest_csv", party)
    ai.path = str(path)
    led = extract(path, side, customer, None, ai, AIStats())
    AI_CALLS.append((side, fmt, ai.calls, (led.meta or {}).get("extraction"), (led.meta or {}).get("extraction_why")))
    return led


AI_CALLS: list = []          # (side, format, AI calls, how it was read, why AI was asked) per file read


def _find(entries, b, side):
    """The entry for a booking: by its document number, else by date and amount."""
    amt = b.dr - b.cr
    if b.no:
        for e in entries:
            if b.no in (e.ref, e.ref2):
                return e
    if b.ref:                                   # only the other party's number on the row (a hand-made sheet)
        for e in entries:
            if b.ref in (e.ref, e.ref2) and (e.dr - e.cr) == amt:
                return e
    for e in entries:
        if e.date == b.date and (e.dr - e.cr) == amt:
            return e
    if b.no:                                    # the number only in the narration: same amount too
        for e in entries:
            if b.no in (e.narration or "") and abs((e.dr - e.cr) - amt) <= TOL:
                return e
    return None


def run_one(s: Scenario, w_fmt: str, c_fmt: str, mode: str, folder: Path, swap_upload: bool = False) -> Outcome:
    """swap_upload: the user puts the two files in each other's places; the app must notice and give the same answer."""
    from recon.health import warnings as health_warnings
    from recon.pipeline import reconcile_ledgers
    out = Outcome(s.name, w_fmt, c_fmt, mode + ("-swapped" if swap_upload else ""))
    try:
        wp = FORMATS[w_fmt][0](s, "W", folder)
        cp = FORMATS[c_fmt][0](s, "C", folder)
        if swap_upload:              # read each file in the slot it was (wrongly) uploaded to
            W = _extract(cp, "W", s.customer, mode, c_fmt)
            C = _extract(wp, "C", s.customer, mode, w_fmt)
        else:
            W = _extract(wp, "W", s.customer, mode, w_fmt)
            C = _extract(cp, "C", s.customer, mode, c_fmt)
    except Exception as exc:
        out.fail("read", f"{type(exc).__name__}: {str(exc)[:160]}")
        out.info["trace"] = traceback.format_exc()[-800:]
        return out
    out.info["confidence"] = (W.confidence, C.confidence)
    for name, led in (("first slot", W), ("second slot", C)):
        if led.confidence == "red":
            out.fail("read", f"{name}'s ledger not proven ({'; '.join(c.name for c in led.checks if not c.ok) or 'nothing to check'})")
    try:
        from recon.pipeline import detect_swap
        found = detect_swap(W, C)
        if found:                    # as the app does: read both files again in their right places
            W = _extract(wp if swap_upload else cp, "W", s.customer, mode, w_fmt if swap_upload else c_fmt)
            C = _extract(cp if swap_upload else wp, "C", s.customer, mode, c_fmt if swap_upload else w_fmt)
        res_out = reconcile_ledgers(W, C, s.customer, check_swap=False, swapped_already=found)
    except Exception as exc:
        out.fail("reconcile", f"{type(exc).__name__}: {str(exc)[:160]}")
        return out
    if res_out.swapped != swap_upload:
        out.fail("swap", "files were swapped although uploaded correctly" if res_out.swapped
                 else "the swapped upload was not noticed")
    W, C = res_out.W, res_out.C                      # the roles the app settled on
    # balances
    for name, led, op, cl in (("Walkover", W, s.w_opening, s.w_closing()), ("customer", C, s.c_opening, s.c_closing())):
        if abs(led.closing - cl) > TOL:
            out.fail("balances", f"{name} closing {led.closing / 100:,.2f}, truth {cl / 100:,.2f}")
        elif abs((led.opening or 0) - op) > TOL:
            out.fail("balances", f"{name} opening {(led.opening or 0) / 100:,.2f}, truth {op / 100:,.2f}")
    res, br = res_out.res, res_out.bridge
    # pairs
    match_of = {}
    for i, m in enumerate(res.matches):
        for e in m.w + m.c:
            match_of[(e.side, e.idx)] = i
    missed = []
    for ev in s.events:
        if not (ev.pair and ev.w and ev.c):
            continue
        we, ce = _find(res.W.entries, ev.w, "W"), _find(res.C.entries, ev.c, "C")
        if we is None or ce is None:
            missed.append(f"{ev.name} (entry not found)")
        elif match_of.get(("W", we.idx)) is None or match_of.get(("W", we.idx)) != match_of.get(("C", ce.idx)):
            missed.append(ev.name)
    if missed:
        out.fail("pairs", f"{len(missed)} not paired: {', '.join(missed[:5])}")
    # bridge
    got: dict[str, int] = {}
    for bl in br.lines:
        got[bl.category] = got.get(bl.category, 0) + bl.amount
    exp = s.expected()
    for cat in ("opening", "tds", "not accounted", "timing", "amount"):     # amount: 'Amount differs' lines
        if abs(got.get(cat, 0) - exp.get(cat, 0)) > TOL:
            out.fail("bridge", f"{cat} {got.get(cat, 0) / 100:,.2f}, truth {exp.get(cat, 0) / 100:,.2f}")
    if br.residual:
        out.fail("bridge", f"unexplained {br.residual / 100:,.2f}")
    w = health_warnings(res)
    if w:
        out.fail("warnings", w[0][:140])
    if not swap_upload:              # the simple summary (page and Excel) must explain the whole difference too
        from recon.simple import summary
        sm = summary(W, C, s.customer)
        if sm["unexplained"] or abs(sum(r["amount"] for r in sm["reasons"]) - sm["balances"]["difference"]) > 0.01:
            out.fail("simple", f"reasons {sum(r['amount'] for r in sm['reasons']):,.2f} vs difference "
                               f"{sm['balances']['difference']:,.2f}, unexplained {sm['unexplained']}")
    out.info["tiers"] = sorted({m.tier.split()[0] for m in res.matches})
    return out


def run_mismatch(s_w: Scenario, s_c: Scenario, w_fmt: str, c_fmt: str, folder: Path) -> tuple[bool, str]:
    """Walkover's ledger for one customer against another customer's ledger: the app must say they do not belong
    together, and must not 'fix' it by swapping them."""
    from recon.health import mismatch, warnings as health_warnings
    from recon.pipeline import reconcile_ledgers
    os.environ["EXTRACTION"] = "rules"
    W = _extract(FORMATS[w_fmt][0](s_w, "W", folder), "W", s_w.customer, "rules", w_fmt)
    C = _extract(FORMATS[c_fmt][0](s_c, "C", folder), "C", s_w.customer, "rules", c_fmt)
    out = reconcile_ledgers(W, C, s_w.customer)
    flagged = mismatch(out.res) and any("nothing in common" in w for w in health_warnings(out.res))
    return flagged and not out.swapped, f"mismatch={mismatch(out.res)} swapped={out.swapped}"


def matrix(modes=("rules", "ai")) -> list[Outcome]:
    outs = []
    for mode in modes:
        for si, make in enumerate(SCENARIOS):
            for ci, c_fmt in enumerate(C_FORMATS):
                w_fmt = W_FORMATS[(si + ci) % len(W_FORMATS)]
                with tempfile.TemporaryDirectory() as d:
                    outs.append(run_one(make(), w_fmt, c_fmt, mode, Path(d)))
    return outs


if __name__ == "__main__":
    os.environ.setdefault("RECON_LOAD_DOTENV", "0")
    modes = sys.argv[1:] or ["rules", "ai"]
    outs = matrix(tuple(modes))
    for mode in modes:
        rows = [o for o in outs if o.mode == mode]
        print(f"\n=== mode: {mode}  —  {sum(o.ok for o in rows)}/{len(rows)} pass")
        scen = list(dict.fromkeys(o.scenario for o in rows))
        print(f"{'customer format':<16}" + "".join(f"{x[:11]:>12}" for x in scen))
        for cf in C_FORMATS:
            cells = []
            for sc in scen:
                o = next(o for o in rows if o.c_format == cf and o.scenario == sc)
                cells.append("ok" if o.ok else o.problems[0].split(":")[0].upper())
            print(f"{cf:<16}" + "".join(f"{c:>12}" for c in cells))
    print("\nFailures:")
    for o in outs:
        if not o.ok:
            print(f"- [{o.mode}] {o.scenario} / W {o.w_format} / C {o.c_format}: " + " | ".join(o.problems))


# ---------------------------------------------------------------------------------------------- imperfect AI
FLAWS = {
    "drop_ref": "AI leaves out the invoice / voucher number column",
    "ref_to_entry_no": "AI maps an internal entry number as the invoice number",
    "swap_drcr": "AI swaps the Debit and Credit columns",
    "header_off_by_one": "AI names the first data row as the header",
    "no_balance": "AI leaves out the running balance",
    "narration_as_ref": "AI maps the narration column as the invoice number",
    "wrong_sheet": "AI picks the summary sheet instead of the ledger",
}


class FlawedAI(OracleAI):
    def __init__(self, flaw, *a, **k):
        super().__init__(*a, **k)
        self.flaw = flaw

    def json(self, task, system, user, schema, effort="medium", max_tokens=0):
        spec = super().json(task, system, user, schema, effort, max_tokens)
        if not spec or task != "extract-structure":
            return spec
        t = spec["tables"][0]
        cols = {c["field"]: c["column"] for c in t["columns"]}
        f = self.flaw
        if f == "drop_ref":
            cols.pop("ref", None)
        elif f == "ref_to_entry_no" and "ref2" in cols:
            cols["ref"] = cols.pop("ref2")
        elif f == "swap_drcr" and "debit" in cols and "credit" in cols:
            cols["debit"], cols["credit"] = cols["credit"], cols["debit"]
        elif f == "header_off_by_one":
            t["header_row"] += 1
            t["first_data_row"] += 1
        elif f == "no_balance":
            cols.pop("balance", None)
        elif f == "narration_as_ref" and "narration" in cols:
            cols["ref"] = cols.pop("narration")
        elif f == "wrong_sheet":
            spec["ledger_sheet"] = "Summary"
            t.update(header_row=1, first_data_row=2)
            cols = {"date": "A", "debit": "C", "credit": "B"}
        t["columns"] = [{"field": k, "column": v} for k, v in cols.items()]
        return spec


def run_flawed(s: Scenario, w_fmt: str, c_fmt: str, side: str, flaw: str, folder: Path) -> tuple[str, str]:
    """('correct' | 'flagged' | 'SILENTLY WRONG' | 'refused', detail). Flagged = the app says the result needs
    checking (a ledger not proven, or a health warning); refused = the app stops with an error message."""
    from recon.ai import AIStats
    from recon.health import warnings as health_warnings
    from recon.pipeline import extract, reconcile_ledgers
    os.environ["EXTRACTION"] = "ai"
    wp = FORMATS[w_fmt][0](s, "W", folder)
    cp = FORMATS[c_fmt][0](s, "C", folder)
    leds = {}
    try:
        for sd, p, fmt in (("W", wp, w_fmt), ("C", cp, c_fmt)):
            ai = (FlawedAI(flaw, FORMATS[fmt][1], fmt == "us_newest_csv") if sd == side
                  else OracleAI(FORMATS[fmt][1], fmt == "us_newest_csv"))
            ai.path = p
            leds[sd] = extract(p, sd, s.customer, None, ai, AIStats())
        out = reconcile_ledgers(leds["W"], leds["C"], s.customer)
    except Exception as exc:
        return "refused", f"{type(exc).__name__}: {str(exc)[:90]}"
    ok = run_check(s, leds["W"], leds["C"], out)
    if ok:
        return "correct", ""
    if any(l.confidence == "red" for l in leds.values()) or health_warnings(out.res):
        why = "not proven" if any(l.confidence == "red" for l in leds.values()) else "warning shown"
        return "flagged", why
    return "SILENTLY WRONG", "; ".join(ok_problems(s, leds["W"], leds["C"], out))[:160]


def _problems(s, W, C, out):
    o = Outcome(s.name, "", "", "")
    if abs(W.closing - s.w_closing()) > TOL or abs(C.closing - s.c_closing()) > TOL:
        o.fail("balances", f"closing W {W.closing / 100:,.2f} / {s.w_closing() / 100:,.2f}, C {C.closing / 100:,.2f} / {s.c_closing() / 100:,.2f}")
    got: dict[str, int] = {}
    for bl in out.bridge.lines:
        got[bl.category] = got.get(bl.category, 0) + bl.amount
    exp = s.expected()
    for cat in ("opening", "tds", "not accounted", "timing"):
        if abs(got.get(cat, 0) - exp.get(cat, 0)) > TOL:
            o.fail("bridge", f"{cat} {got.get(cat, 0) / 100:,.2f} vs {exp.get(cat, 0) / 100:,.2f}")
    if abs(got.get("amount", 0)) > TOL or out.bridge.residual:
        o.fail("bridge", "amount differs / unexplained")
    return o.problems


def run_check(s, W, C, out) -> bool:
    return not _problems(s, W, C, out)


def ok_problems(s, W, C, out):
    return _problems(s, W, C, out)


def flawed_matrix():
    from scenario_truth import s_own_numbers, s_standard, s_volume
    cases = []
    for make in (s_standard, s_own_numbers, s_volume):
        for flaw in FLAWS:
            # Walkover's side in its own system format, and the customer's side in three common formats
            if flaw in ("drop_ref", "ref_to_entry_no", "narration_as_ref", "swap_drcr", "header_off_by_one", "no_balance"):
                cases.append((make, "system_xlsx", "tally_xlsx", "W", flaw))
            for cf in ("tally_xlsx", "zoho_csv", "sap_xlsx", "multisheet_xlsx"):
                if flaw == "wrong_sheet" and cf != "multisheet_xlsx":
                    continue
                cases.append((make, "tally_xlsx", cf, "C", flaw))
    rows = []
    for make, wf, cf, side, flaw in cases:
        with tempfile.TemporaryDirectory() as d:
            res, why = run_flawed(make(), wf, cf, side, flaw, Path(d))
        rows.append((make.__name__[2:], side, wf if side == "W" else cf, flaw, res, why))
    return rows
