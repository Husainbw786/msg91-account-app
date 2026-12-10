"""The simple reconciliation (recon/simple.py): the page and the Excel a person reads. Synthetic data only.

Three parts: both books on the same date, the difference in a few plain reasons that add up to it, and the invoices
still to be received after TDS. The full engine workbook stays available as the detailed report.
"""
import importlib
import sys
import warnings

import pytest
from openpyxl import load_workbook

import scenario_formats as F
import scenario_truth as T
from recon.pipeline import extract
from recon.simple import summary, write_excel
from typical_ledgers import EXPECTED, build

warnings.filterwarnings("ignore")


def _pair(tmp_path, s, w_fmt="system_xlsx", c_fmt="tally_xlsx"):
    W = extract(F.FORMATS[w_fmt][0](s, "W", tmp_path), "W", s.customer)
    C = extract(F.FORMATS[c_fmt][0](s, "C", tmp_path), "C", s.customer)
    return W, C


def test_reasons_add_up_to_the_difference_on_the_same_date(tmp_path):
    w, c = build(tmp_path)
    s = summary(extract(w, "W", "Brightline"), extract(c, "C", "Brightline"), "Brightline")
    # the customer's ledger runs to 29-Jun, Walkover's to 20-Jun: both are compared on 20-Jun
    assert s["as_on"] == "2025-06-20"
    assert [x["ref"] for x in s["left_out"]] == ["BP/25-26/090"]            # the advance paid on 29-Jun
    assert s["balances"]["walkover"] == EXPECTED["w_closing"]
    assert abs(sum(r["amount"] for r in s["reasons"]) - s["balances"]["difference"]) < 0.01
    assert s["unexplained"] == 0
    assert all(r["action"] for r in s["reasons"])                           # every reason says what to do


def test_still_to_receive_lists_only_what_is_left(tmp_path):
    w, c = build(tmp_path)
    s = summary(extract(w, "W", "Brightline"), extract(c, "C", "Brightline"), "Brightline")
    due = {i["invoice"]: i for i in s["pending"]}
    assert set(due) == {"250620-35"} and due["250620-35"]["status"] == "Not paid"
    paid = {i["invoice"]: i for i in s["invoices"]}["250412-14"]           # booked net of 2% TDS, paid net
    assert paid["status"] == "Paid" and paid["tds"] == 4000 and paid["tds_pct"] == 2
    assert all(i["status"] == "Paid" for i in s["invoices"] if i["invoice"] not in due)


def test_tds_taken_by_a_separate_journal_is_not_short_payment(tmp_path):
    """A customer that books each bill gross and its TDS in a separate journal (an ERP sub-ledger) paid in full
    when it paid the bill less that journal."""
    s = T.s_tds_on_own_entry()
    W, C = _pair(tmp_path, s, c_fmt="erp_subledger_xlsx")
    out = summary(W, C, s.customer)
    invoices = [i for i in out["invoices"] if i["invoice"] != "Opening balance"]
    assert invoices and all(i["status"] == "Paid" for i in invoices)
    assert all(i["tds_pct"] == 2 for i in invoices)


def test_tds_booked_by_walkover_after_the_date_is_its_own_reason(tmp_path):
    s = T.s_standard()
    W, C = _pair(tmp_path, s)
    import datetime as dt
    from recon.rows import Entry
    # Walkover books the customer's TDS from 26AS after the customer's statement ends
    W.entries.append(Entry("W", len(W.entries), [999], dt.date(2025, 7, 15), ref="JV-26AS-Q1", narration="26AS Q1",
                           cr=400000, kind="tds"))
    out = summary(W, C, s.customer)
    later = [r for r in out["reasons"] if "booked by Walkover after" in r["reason"]]
    assert later and later[0]["entries"] == ["JV-26AS-Q1"]
    assert abs(sum(r["amount"] for r in out["reasons"]) - out["balances"]["difference"]) < 0.01


def test_excel_has_two_sheets_a_person_can_read(tmp_path):
    w, c = build(tmp_path)
    s = summary(extract(w, "W", "M/s Brightline"), extract(c, "C", "M/s Brightline"), "M/s Brightline")
    p = tmp_path / "simple.xlsx"
    write_excel(s, str(p))
    wb = load_workbook(p)
    assert wb.sheetnames == ["Reconciliation", "All invoices"]
    text = [str(c.value) for row in wb["Reconciliation"].iter_rows() for c in row if c.value is not None]
    for part in ("1. Balances", "2. Why the two balances differ", "Total explained", "Invoice no.", "Remaining"):
        assert any(part in t for t in text), part
    assert not any(h in text for h in ("Tier", "Key", "Kind", "Why", "Flags"))     # no engine columns


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTH_DISABLED", "1")
    monkeypatch.setenv("RECON_DATA_DIR", str(tmp_path))
    for m in [m for m in sys.modules if m.startswith("app")]:
        del sys.modules[m]
    main = importlib.import_module("app.main")
    from fastapi.testclient import TestClient
    return TestClient(main.app)


def test_web_run_gives_the_simple_result_and_both_downloads(client, tmp_path):
    w, c = build(tmp_path)
    with open(w, "rb") as fw, open(c, "rb") as fc:
        r = client.post("/api/runs", data={"counterparty": "M/s Brightline"},
                        files={"walkover_file": ("w.xlsx", fw), "counterparty_file": ("c.xlsx", fc)})
    rid = r.json()["id"]
    assert client.get(f"/api/runs/{rid}").json()["status"] == "parsed"
    client.post(f"/api/runs/{rid}/reconcile")
    run = client.get(f"/api/runs/{rid}").json()
    assert run["status"] == "done"
    simple = run["result"]["simple"]
    assert simple["unexplained"] == 0 and simple["pending"]
    for url, sheets in ((f"/api/runs/{rid}/report.xlsx", ["Reconciliation", "All invoices"]),
                        (f"/api/runs/{rid}/report-detailed.xlsx", None)):
        resp = client.get(url)
        assert resp.status_code == 200
        p = tmp_path / "dl.xlsx"
        p.write_bytes(resp.content)
        names = load_workbook(p).sheetnames
        assert names == sheets if sheets else ("Matches" in names and "Bridge details" in names)
