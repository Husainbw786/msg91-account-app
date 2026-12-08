"""A typical quarter with one customer: Tally-style Walkover ledger vs the customer's ERP vendor ledger.

The ledgers and the hand-worked answer are in tests/typical_ledgers.py. Every difference must land in the right
bridge line, every pair must be the right pair, and nothing may be left unexplained.
"""
import warnings
from collections import Counter

from recon.pipeline import extract, reconcile_ledgers
from recon.report import write_report

from typical_ledgers import EXPECTED, build

warnings.filterwarnings("ignore")
R = 100   # paise per rupee


def _run(tmp_path):
    w_path, c_path = build(tmp_path)
    W = extract(w_path, "W", "Brightline Retail")
    C = extract(c_path, "C", "Brightline Retail")
    return reconcile_ledgers(W, C, "Brightline Retail")


def _line(br, text):
    return sum(l.amount for l in br.lines if text in l.label)


def test_both_ledgers_are_read_and_proven(tmp_path):
    out = _run(tmp_path)
    assert out.W.confidence == "green" and out.C.confidence == "green"
    assert out.W.closing == EXPECTED["w_closing"] * R
    assert out.bridge.c_closing_w == EXPECTED["c_closing_w"] * R


def test_bridge_explains_every_rupee(tmp_path):
    br = _run(tmp_path).bridge
    assert br.residual == EXPECTED["residual"]
    assert _line(br, "Invoice booked by Walkover, not yet accounted") == EXPECTED["not_booked_by_customer"] * R
    assert _line(br, "Timing: payment after Walkover's last entry") == EXPECTED["timing_payment"] * R
    assert _line(br, "Credit/debit note raised by counterparty") == EXPECTED["customer_debit_note"] * R
    tds = sum(l.amount for l in br.lines if l.category == "tds")
    assert tds == EXPECTED["tds"] * R
    assert _line(br, "Opening balance difference") == 0


def test_every_entry_is_paired_with_the_right_partner(tmp_path):
    res = _run(tmp_path).res
    assert Counter(m.tier for m in res.matches) == Counter({
        "T1 reference": 4,                 # 2 invoices quoting our number, 1 more invoice, the credit note
        "T3 bank reference": 3,            # NEFT / RTGS payments with the same UTR
        "T2 reference + arithmetic": 1,    # invoice booked net of 2% TDS
        "T5 one-to-many": 1,               # one payment = Walkover's two bank receipts
    })
    t2 = next(m for m in res.matches if m.tier.startswith("T2"))
    assert t2.w[0].ref == "250412-14" and t2.diff == 4000 * R
    t5 = next(m for m in res.matches if m.tier.startswith("T5"))
    assert sorted(e.ref for e in t5.w) == ["RCPT/25-26/060", "RCPT/25-26/061"]
    assert [e.ref2 or e.ref for e in t5.c] == ["BP/25-26/079"]
    assert sorted(e.ref for e in res.unmatched_w if e.kind != "opening") == ["250620-35"]
    # left open on the customer's side (their debits): TDS journal, penalty debit note, late advance
    assert sorted(e.dr - e.cr for e in res.unmatched_c) == [1500 * R, 2000 * R, 50000 * R]


def test_tds_is_found_without_configuration(tmp_path):
    tds = _run(tmp_path).tds
    assert "2%" in tds.rate_label
    assert sum(r["counterparty"] for r in tds.fy_rows) == 6000 * R


def test_excel_report_is_written(tmp_path):
    out = _run(tmp_path)
    p = tmp_path / "report.xlsx"
    write_report(out.res, out.bridge, str(p), "Walkover", "Brightline Retail", out.tds)
    assert p.stat().st_size > 5000


def test_excel_report_with_characters_excel_forbids_in_sheet_names(tmp_path):
    """'M/s Acme' and 'Acme: India' crashed the download: Excel forbids / \\ ? * [ ] : in sheet names."""
    out = _run(tmp_path)
    for name in ("M/s Brightline Retail", "Brightline: India [HO]", "A*B?C\\D"):
        p = tmp_path / "report.xlsx"
        write_report(out.res, out.bridge, str(p), "Walkover", name, out.tds)
        assert p.stat().st_size > 5000
