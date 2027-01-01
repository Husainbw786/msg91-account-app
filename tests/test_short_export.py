"""Bug F1 (docs/IDEAS.md): Walkover's ledger exported WITHOUT the Vch Type and Voucher Number columns (only Date,
Particulars, Debit, Credit, Balance).

Before the fix every sale was read as a "journal" (its IGST line looked like a tax journal), so "Still to be received"
listed no invoices, the bridge showed two huge cancelling lines, and nothing warned. Now:
  - each sale and its IGST line is an invoice; a day's unnumbered lines are one invoice in the list;
  - unnumbered invoices pair with the counterparty's booking by amount (gross, or less an exact TDS) and date (T4b);
  - a red warning asks for the export with Vch Type and Voucher Number, and auto mode counts it as "in doubt".
"""
import datetime as dt
import warnings
from pathlib import Path

import pytest

from scenario_formats import FORMATS
from scenario_truth import SCENARIOS

warnings.filterwarnings("ignore")
TOL = 100

# Two scenarios turn on a disputed or GST-less amount, which only the invoice number can tie together: without it
# the invoice stays open on both sides (and the red warning says why).
NEEDS_NUMBERS = {"s_amount_dispute", "s_gst_excluded"}
CASES = [pytest.param(m, marks=pytest.mark.xfail(reason="a disputed amount needs the invoice number", strict=True))
         if m.__name__ in NEEDS_NUMBERS else m for m in SCENARIOS]


def _read(make, folder):
    from recon.pipeline import extract, reconcile_ledgers
    s = make()
    W = extract(FORMATS["w_short_xlsx"][0](s, "W", folder), "W", s.customer, None, None, None)
    C = extract(FORMATS["tally_xlsx"][0](s, "C", folder), "C", s.customer, None, None, None)
    return s, W, C, reconcile_ledgers(W, C, s.customer)


@pytest.mark.parametrize("make", CASES, ids=[m.__name__[2:] for m in SCENARIOS])
def test_short_walkover_export_reconciles_like_the_full_one(make, tmp_path, monkeypatch):
    monkeypatch.setenv("EXTRACTION", "rules")
    from recon.simple import summary
    s, W, C, out = _read(make, tmp_path)
    assert W.confidence == "green"
    # every sale is an invoice, and the invoice list holds them all
    sales = [b for b in s.w_books() if b.vtype == "Sales"]
    sm = summary(out.W, out.C, s.customer)
    listed = [i for i in sm["invoices"] if i["invoice"] != "Opening balance"]
    assert abs(sum(i["amount"] for i in listed) * 100 - sum(b.dr for b in sales)) <= TOL
    assert len(listed) == len(sales)                             # one row each
    opening = len(sm["invoices"]) - len(listed)
    assert sm["counts"]["all"] - opening == len({b.date for b in sales})   # a day's unnumbered lines: one invoice
    assert all(i["invoice"] == "No number" for i in listed)
    # the bridge holds the right amount in every category, as with the full export
    got: dict = {}
    for bl in out.bridge.lines:
        got[bl.category] = got.get(bl.category, 0) + bl.amount
    exp = s.expected()
    for cat in ("opening", "tds", "not accounted", "timing", "amount"):
        assert abs(got.get(cat, 0) - exp.get(cat, 0)) <= TOL, (cat, got, exp)
    assert out.bridge.residual == 0
    assert sm["unexplained"] == 0


def test_short_export_warns_and_is_in_doubt(tmp_path, monkeypatch):
    monkeypatch.setenv("EXTRACTION", "rules")
    from recon.autoread import READING, doubts
    from recon.health import warnings as health_warnings
    s, W, C, out = _read(SCENARIOS[6], tmp_path)                 # a year of invoices
    w = health_warnings(out.res)
    assert any("Vch Type and Voucher Number" in x for x in w), w
    assert any(kind == READING for kind, _ in doubts(W, "W"))    # auto mode asks AI


def test_gst_input_and_tax_journals_stay_journals():
    """Only GST charged on a sale is an invoice: input credit, reversals and provisions stay journals."""
    from recon.classify import INVOICE, JOURNAL, classify
    from recon.rows import Entry
    d = dt.date(2025, 4, 5)
    es = [Entry(side="W", idx=0, date=d, dr=118000, cr=0, narration="Messaging Wallet (wallet1)",
                account="IGST (GST18) (igst)", rows=[2]),
          Entry(side="W", idx=1, date=d, dr=5000, cr=0, narration="IGST input reversal", account="IGST Input",
                rows=[3]),
          Entry(side="W", idx=2, date=d, dr=0, cr=118000, narration="ICICI BANK LTD.", rows=[4])]
    classify(es)
    assert es[0].kind == INVOICE
    assert es[1].kind == JOURNAL


# ---------------------------------------------------------------------------------------------- real files
# The real pair that showed the bug, kept out of git in private-samples/ (skipped where it is not present).
import os  # noqa: E402
SAMPLES = Path(os.environ.get("RECON_PRIVATE_SAMPLES") or Path(__file__).resolve().parent.parent / "private-samples")
SHORT = SAMPLES / "issues file" / "Snitch Apparels Pvt Ltd.---finance@snitch.co.in (10).xlsx"
FULL = SAMPLES / "Snitch Apparels Pvt Ltd.---finance@snitch.co.in (8).xlsx"
CUSTOMER = SAMPLES / "issues file" / "Walkover Solution (3).pdf"


@pytest.mark.skipif(not (SHORT.exists() and FULL.exists() and CUSTOMER.exists()), reason="private samples absent")
def test_real_short_export_gives_the_same_reasons_as_the_full_export(monkeypatch):
    monkeypatch.setenv("EXTRACTION", "rules")
    from recon.pipeline import extract, reconcile_ledgers
    from recon.simple import summary
    got = {}
    for name, path in (("short", SHORT), ("full", FULL)):
        W = extract(str(path), "W", "Snitch", None, None, None)
        C = extract(str(CUSTOMER), "C", "Snitch", None, None, None)
        out = reconcile_ledgers(W, C, "Snitch")
        sm = summary(out.W, out.C, "Snitch")
        got[name] = (sorted((r["reason"], r["amount"]) for r in sm["reasons"]),
                     round(sum(i["amount"] for i in sm["invoices"]), 2), sm["balances"])
    assert got["short"] == got["full"]
