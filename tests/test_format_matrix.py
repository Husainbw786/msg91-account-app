"""Every business scenario in every file format, through the real pipeline (see format_matrix.py for the checks).

  - 8 scenarios x 13 customer formats x 2 readers (rule-based, and an oracle AI that maps columns correctly)
  - imperfect AI answers (drops / misplaces the invoice number, swaps Debit and Credit, header off by one, no
    balance, narration as number, wrong sheet): the result must still be right
  - the payment check on invoice registers with different header wordings and on ledgers in 8 formats

Add a scenario to scenario_truth.py or a format to scenario_formats.py and it is covered here automatically.
"""
import tempfile
import warnings
from pathlib import Path

import pytest

import format_matrix as M
import paycheck_matrix as P
from scenario_formats import C_FORMATS, W_FORMATS
from scenario_truth import SCENARIOS

warnings.filterwarnings("ignore")

CASES = [(mode, make, c_fmt, W_FORMATS[(si + ci) % len(W_FORMATS)])
         for mode in ("rules", "ai")
         for si, make in enumerate(SCENARIOS)
         for ci, c_fmt in enumerate(C_FORMATS)]


@pytest.mark.parametrize("mode,make,c_fmt,w_fmt", CASES,
                         ids=[f"{m}-{mk.__name__[2:]}-{c}" for m, mk, c, _ in CASES])
def test_scenario_in_format(mode, make, c_fmt, w_fmt, tmp_path):
    out = M.run_one(make(), w_fmt, c_fmt, mode, tmp_path)
    assert out.ok, " | ".join(out.problems)


FLAWED = []
for _make in (SCENARIOS[0], SCENARIOS[2], SCENARIOS[6]):           # standard, own numbers, volume
    for _flaw in M.FLAWS:
        if _flaw not in ("wrong_sheet",):
            FLAWED.append((_make, "system_xlsx", "tally_xlsx", "W", _flaw))
        for _cf in ("tally_xlsx", "zoho_csv", "sap_xlsx", "multisheet_xlsx"):
            if _flaw == "wrong_sheet" and _cf != "multisheet_xlsx":
                continue
            FLAWED.append((_make, "tally_xlsx", _cf, "C", _flaw))


@pytest.mark.parametrize("make,w_fmt,c_fmt,side,flaw", FLAWED,
                         ids=[f"{mk.__name__[2:]}-{sd}-{(w if sd == 'W' else c)}-{fl}" for mk, w, c, sd, fl in FLAWED])
def test_imperfect_ai_answer_is_recovered(make, w_fmt, c_fmt, side, flaw, tmp_path, monkeypatch):
    res, why = M.run_flawed(make(), w_fmt, c_fmt, side, flaw, tmp_path)
    assert res == "correct", f"{res}: {why}"


@pytest.mark.parametrize("name", list(P.REGISTERS))
def test_payment_check_register(name, tmp_path):
    from recon import paycheck
    invs = P.truth()
    chk = paycheck.analyse(P.write_register(name, invs, tmp_path))
    assert chk.confidence == "green"
    assert P.check(chk.rows, invs) == []


@pytest.mark.parametrize("fmt", P.LEDGER_FORMATS)
def test_payment_check_ledger(fmt, tmp_path):
    from recon import paycheck
    from scenario_formats import FORMATS
    invs = P.truth()
    chk = paycheck.analyse(FORMATS[fmt][0](P.as_scenario(invs), "W", tmp_path))
    assert chk.mapped_by == "ledger" and chk.confidence == "green"
    assert P.check(chk.rows, invs) == []


# ---------------------------------------------------------------------------------------------- uploaded swapped
SWAPPED = [(make, c_fmt, W_FORMATS[(si + ci) % len(W_FORMATS)])
           for si, make in enumerate(SCENARIOS) for ci, c_fmt in enumerate(C_FORMATS)]


@pytest.mark.parametrize("make,c_fmt,w_fmt", SWAPPED, ids=[f"{mk.__name__[2:]}-{c}" for mk, c, _ in SWAPPED])
def test_files_uploaded_in_each_others_places_are_put_right(make, c_fmt, w_fmt, tmp_path):
    out = M.run_one(make(), w_fmt, c_fmt, "rules", tmp_path, swap_upload=True)
    assert out.ok, " | ".join(out.problems)


# ---------------------------------------------------------------------------------------------- different companies
_OTHER = {"standard": "volume", "tds10": "standard", "own_numbers": "part_payments", "opening_diff": "tds10",
          "part_payments": "own_numbers", "cancel_rebill": "volume", "volume": "standard", "no_refs": "tds10",
          "tds_own_entry": "standard"}
MISMATCHED = []
for _i, _mk in enumerate(SCENARIOS):
    _other = next(m for m in SCENARIOS if m().name == _OTHER[_mk().name])
    for _cf in ("tally_xlsx", "tally_pdf", "zoho_csv", "sap_xlsx", "erp_subledger_xlsx", "manual_xlsx"):
        MISMATCHED.append((_mk, _other, W_FORMATS[_i % len(W_FORMATS)], _cf))


@pytest.mark.parametrize("make_w,make_c,w_fmt,c_fmt", MISMATCHED,
                         ids=[f"{a.__name__[2:]}-vs-{b.__name__[2:]}-{c}" for a, b, _, c in MISMATCHED])
def test_ledgers_of_different_companies_are_flagged(make_w, make_c, w_fmt, c_fmt, tmp_path):
    ok, why = M.run_mismatch(make_w(), make_c(), w_fmt, c_fmt, tmp_path)
    assert ok, why
