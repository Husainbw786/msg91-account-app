"""TDS reconciliation: 26AS / TDS sheets against the TDS receivable ledger (recon/tdsreco*.py and the /api/tds routes).

Every company, TAN and amount below is made up."""
import importlib
import io
import json
import sys

import pytest
from openpyxl import Workbook, load_workbook

from recon import tdsreco, tdsreco_ai
from recon.tdsreco_excel import build_workbook
from recon.tdsreco_read import UnreadableFile, iso_date, paise, read_sheets


def csv(*lines):
    return "\n".join(lines).encode()


HEAD = "Name of Deductor,TAN of Deductor,Transaction Date,Status of Booking,Amount Paid/Credited,Tax Deducted"
Q1 = csv(HEAD, 'ALPHA FOODS PRIVATE LIMITED,MUMA12345B,05-Apr-2025,F,"1,00,000.00","10,000.00"', 'ALPHA FOODS PRIVATE LIMITED,MUMA12345B,05-May-2025,F,"1,00,000.00","10,000.00"',
         'BETA STEEL LTD,DELB54321C,30-Jun-2025,F,"2,70,000.00","5,400.00"', 'GAMMA & SONS LLP,PNEG11111D,12-Jun-2025,U,"50,000.00","5,000.00"', 'Total,,,,"5,20,000.00","30,400.00"')
Q2 = csv(HEAD, 'ALPHA FOODS PRIVATE LIMITED,MUMA12345B,05-Jul-2025,F,"1,00,000.00","10,000.00"', 'BETA STEEL LTD,DELB54321C,30-Sep-2025,F,"2,70,000.00","5,400.00"',
         'DELTA TRADERS,DELD22222E,01-Aug-2025,F,"10,000.00",(200.00)')
TALLY = csv("Acme Consulting LLP", "TDS Receivable FY 25-26 Ledger", "Date;Particulars;Vch Type;Vch No.;Debit;Credit", "1-4-2025;Opening Balance;;;25,000.00;",
            "30-06-2025;Alpha Foods Pvt Ltd;Receipt;R1;20,000.00;", "30-06-2025;Beta Steel Limited;Receipt;R2;4,500.00;", "30-09-2025;Alpha Foods Pvt Ltd;Receipt;R9;10,000.00;",
            "30-09-2025;Alpha Foods Pvt Ltd;Receipt;R9;10,000.00;", "30-09-2025;Beta Steel Limited;Receipt;R12;5,400.00;", "15-08-2025;Omega Labs;Receipt;R8;1,500.00;",
            "20-08-2025;Omega Labs;Journal;J3;;500.00", "Closing Balance;;;;;75,900.00")


def f(name, data, role=""):
    return {"name": name, "data": data, "role": role}


def lines(res):
    return {x["party"]: x for x in res["lines"]}


def statement_xlsx():
    """An Annual Tax Statement as downloaded: deductor rows with their own transaction rows nested below."""
    wb = Workbook(); ws = wb.active; ws.title = "AnnualTaxStatement"
    child = ["S.No.", None, "Section Code", "Transaction Date", "Status of Booking*", None, "Amount Paid/Credited (₹)", "Tax Deducted (₹)", "TDS Deposited (₹)"]
    for r in [["Annual Tax Statement"], [], ["PART I - Details of Tax Deducted at Source"],
              ["S.No.", "Name of Deductor", None, None, None, "TAN of Deductor", "Total Amount Paid/Credited (₹)", "Total Tax Deducted (₹)", "Total TDS Deposited (₹)"],
              ["1", "ALPHA FOODS PRIVATE LIMITED", None, None, None, "MUMA12345B", "1,23,456.00", "3,350.46", "3,350.46"], child,
              ["1.1", None, "1024", "06-Jun-2025", "Final", None, "1,87,523.00", "3,750.46", "3,750.46"], ["1.2", None, "1024", "21-May-2025", "Final", None, "(20,000.00)", "(400.00)", "(400.00)"],
              ["Page 1 of", " 2"],
              ["2", "BRIGHT RETAIL VENTURES LIMITED", None, None, None, "DELB54321C", "50,000.00", "1,000.00", "1,000.00"], child,
              ["2.1", None, "1024", "30-Apr-2025", "Overbooked", None, "50,000.00", "1,000.00", "1,000.00"],
              ["Gross Total(₹)", None, None, None, None, None, "2,17,523.00", "4,350.46", "4,350.46"],
              ["PART VI - Details of Tax Collected at Source"], ["S.No.", "Name of Collector", None, None, None, "TAN of Collector", "Total Amount Received", "Total Tax Collected (₹)", "Total TCS Deposited (₹)"],
              ["1", "CAR DEALER LIMITED", None, None, None, "DELC99999C", "10,00,000.00", "10,000.00", "10,000.00"],
              ["PART X (a)-TDS/TCS Defaults"], ["S.No.", "Tax Year", "Short Payment (₹)", "Interest on TDS Payments Default (₹)", "Total Default (₹)"], ["1", "2025", "0.00", "52.00", "52.00"]]:
        ws.append(r)
    b = io.BytesIO(); wb.save(b)
    return b.getvalue()


@pytest.mark.parametrize("text,want", [("₹ 1,23,456.00", 12345600), ("(4,321.00)", -432100), ("500.50 Cr", -50050), ("9,876,543.21 Dr.", 987654321), (0.1 + 0.2, 30), (1.005, 101), ("Final", None), ("", None)])
def test_amounts_are_exact_paise(text, want):
    assert paise(text) == want


def test_dates_are_day_first():
    assert [iso_date(d) for d in ("06-Jun-2025", "05/04/2025", "2025-04-05", "13-13-2025", "31-02-2025")] == ["2025-06-06", "2025-04-05", "2025-04-05", None, None]


def test_two_quarters_are_added_and_every_difference_is_named():
    r = tdsreco.reconcile([f("26AS_Q1.csv", Q1), f("26AS_Q2.csv", Q2), f("Tally export.csv", TALLY)])
    t, L = r["totals"], lines(r)
    assert r["status"] == "done" and r["covered_to"] == "2025-09-30"
    assert (t["books"], t["tax"], t["difference"], t["opening"]) == (7590000, 4560000, 0, 2500000)
    assert all(c["ok"] for c in r["checks"]) and len(r["checks"]) >= 6
    assert L["ALPHA FOODS PRIVATE LIMITED"]["excess"] == 1000000 and "duplicate" in L["ALPHA FOODS PRIVATE LIMITED"]["note"]
    assert L["BETA STEEL LTD"]["short"] == 90000 and "digits look swapped" in L["BETA STEEL LTD"]["note"]
    assert L["GAMMA & SONS LLP"]["only_tax"] == 500000 and L["DELTA TRADERS"]["only_tax"] == -20000
    assert L["Omega Labs"]["only_books"] == 100000
    assert {x["kind"] for x in r["flags"]} == {"Likely keying error", "Duplicate ledger entry", "Credit not final", "Reversed by deductor"}


def test_the_nested_statement_and_its_working_copy_are_one_statement():
    copy = csv("Name of Deductor,TAN of Deductor,User name,Total Tax Deducted", "ALPHA FOODS PRIVATE LIMITED,MUMA12345B,alpha1,3350.46", "BRIGHT RETAIL VENTURES LIMITED,DELB54321C,shiny,1000", ",,,4350.46")
    ledger = csv("Date,Particulars,Debit,Credit", "30-06-2025,Alpha Foods Pvt Ltd (alpha1),3000.46,", "30-06-2025,Alpha Foods Pvt Ltd. (alpha2),350,", "30-09-2025,Shiny Stores (shiny),2500,", "Total,,5850.46,")
    r = tdsreco.reconcile([f("ATS.xlsx", statement_xlsx()), f("26AS working.csv", copy), f("TDS Receivable.csv", ledger)])
    L = lines(r)
    assert r["totals"]["tax"] == 435046 and r["totals"]["difference"] == 0 and all(c["ok"] for c in r["checks"])     # not doubled; TCS and defaults left out
    assert [s["copy"] for s in r["sources"]] == [False, True] and r["covered_to"] == "2025-06-30"
    assert L["ALPHA FOODS PRIVATE LIMITED"]["status"] == "Matched (grouped)"
    b = L["BRIGHT RETAIL VENTURES LIMITED"]                                            # placed by username; the later entry covers more
    assert (b["status"], b["matched"], b["timing"]) == ("Partially matched", 100000, 150000) and "name differs" in b["basis"]


def test_settings_change_the_result_not_the_balance():
    files = [f("26AS_Q1.csv", Q1), f("26AS_Q2.csv", Q2), f("Tally export.csv", TALLY)]
    r = tdsreco.reconcile(files, {"tolerance": 100, "covered_to": "2025-06-30", "ignore_parties": ["omega labs"], "same_party": []})
    assert r["totals"]["left_out"] == 100000 and r["totals"]["timing"] > 0 and r["totals"]["difference"] == 0
    r = tdsreco.reconcile(files, {"same_party": [["Omega Labs", "PNEG11111D"], ["Omega Labs", "Nobody"]]})
    assert lines(r)["GAMMA & SONS LLP"]["matched"] == 100000 and r["unknown_pairs"] == ["Omega Labs = Nobody"] and r["totals"]["difference"] == 0


def test_one_company_under_two_tans():
    """Branches deduct under their own TAN; the ledger has one name. A zero difference hid this mistake once."""
    tax = csv("Name of Deductor,TAN of Deductor,Transaction Date,Tax Deducted", "PEARL EXPORTS PRIVATE LIMITED,DELP17171P,19-05-2025,2000", "PEARL EXPORTS PRIVATE LIMITED,MUMP18181P,23-06-2025,3000",
              "PEARL EXPORTS PRIVATE LIMITED,CHEP19191P,23-06-2025,900")
    led = csv("Date,Particulars,Debit,Credit", "31-05-2025,Pearl Exports Pvt Ltd,3000,", "30-06-2025,Pearl Exports Pvt Ltd,1500,", "30-06-2025,Pearl Exports Pvt Ltd,500,", "30-06-2025,Pearl Exports Pvt Ltd,850,")
    r = tdsreco.reconcile([f("26AS.csv", tax), f("ledger.csv", led)])
    got = {x["tan"]: (x["status"], x["matched"], x["short"]) for x in r["lines"]}
    assert got == {"DELP17171P": ("Matched (grouped)", 200000, 0), "MUMP18181P": ("Matched", 300000, 0), "CHEP19191P": ("Partially matched", 85000, 5000)}


def test_a_wrong_cutoff_and_timing_assumptions_are_pointed_out():
    led = f("ledger.csv", csv("Date,Particulars,Debit,Credit", "30-06-2025,Alpha Foods Pvt Ltd,20000,", "30-09-2025,Beta Steel Ltd,9000,", "30-09-2025,Alpha Foods Pvt Ltd,7000,"))
    r = tdsreco.reconcile([f("26AS_Q1.csv", Q1), led])
    assert r["covered_to"] == "2025-06-30" and [x["party"] for x in r["flags"] if x["kind"].startswith("Timing assumed")] == ["BETA STEEL LTD"]
    w = tdsreco.reconcile([f("26AS_Q1.csv", Q1), led], {"covered_to": "2025-09-30"})
    assert w["totals"]["difference"] == 0 and w["totals"]["excess"] == 1060000                  # balances, but for the wrong reason
    assert w["flags"][0]["kind"] == "Check the cutoff date" and "0 of 4 lines" in w["flags"][0]["detail"]


def test_a_printed_total_that_includes_the_opening_balance():
    led = csv("TDS Receivable ledger", "Date,Particulars,Debit,Credit", "01-04-2025,Opening Balance,40000,", "30-06-2025,Beta Steel Ltd,5400,", "Total,,45400,0", "Closing Balance,,,45400")
    r = tdsreco.reconcile([f("26AS_Q1.csv", Q1), f("ledger.csv", led)])
    assert all(c["ok"] for c in r["checks"]) and r["totals"]["books"] == 4540000
    led = led.replace(b"Total,,45400", b"Total,,45900")                                   # a real mismatch still fails
    assert [c["check"] for c in tdsreco.reconcile([f("26AS_Q1.csv", Q1), f("ledger.csv", led)])["checks"] if not c["ok"]] == ["Rows read add up to the total printed in the sheet"]


ODD = [f("dept.csv", csv("Who paid us,Reg. ref,How much,Withheld", "Solaris Power Private Limited,CHES00001A,500000,10000", "Mango Retail Private Limited,CHEM00002B,300000,6000", "Total,,800000,16000")),
       f("own.csv", csv("When,From whom,Kept back", "30/06/2025,Solaris Power,10000", "30/06/2025,Mango Retail,6500"))]
ODD_SETUP = {"T1": {"role": "tax_statement", "cols": {"party": 1, "tan": 2, "tax": 4}}, "T2": {"role": "books", "cols": {"date": 1, "party": 2, "amount": 3}}}


def test_unfamiliar_sheets_ask_for_columns_then_work():
    r = tdsreco.reconcile(ODD)
    assert r["status"] == "needs_columns" and len(r["missing"]) == 2 and r["tables"][0]["columns"][3]["samples"][0] == "10000"
    r = tdsreco.reconcile(ODD, None, ODD_SETUP)
    assert r["status"] == "done" and r["totals"]["difference"] == 0 and lines(r)["Mango Retail Private Limited"]["excess"] == 50000


class FakeAI:
    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def json(self, task, system, user, schema, effort="medium", max_tokens=16000):
        self.asked.append((task, user))
        return self.answers.pop(0) if self.answers else None


def test_ai_proposals_are_checked_and_ids_are_masked():
    col = lambda **k: [{"field": a, "column": c} for a, c in k.items()]     # noqa: E731
    ai = FakeAI({"tables": [{"id": "T1", "role": "tax_statement", "columns": col(party=1, tan=2, tax=4, user=99)}, {"id": "T2", "role": "books", "columns": col(date=1, party=2, amount=3)}]})
    assert tdsreco.reconcile(ODD, assist=tdsreco_ai.Assistant(ai))["totals"]["tax"] == 1600000
    assert "CHES00001A" not in ai.asked[0][1]
    tax = csv("Name of Deductor,TAN of Deductor,Total Tax Deducted", "ONE BIG HOLDCO LIMITED,MRTO00001A,10000", "SUNRISE POLYMERS LIMITED,MUMS00003C,10000")
    led = csv("Date,Particulars,Debit,Credit", "30-06-2025,PayBrand,10000,", "30-06-2025,Kite Tours,777,")
    ai = FakeAI({"matches": [{"id": "B1", "deductor": "D0", "confidence": 0.95, "reason": "brand"}, {"id": "B2", "deductor": "D1", "confidence": 0.4, "reason": "guess"},
                             {"id": "B2", "deductor": "D9", "confidence": 1, "reason": "no such id"}]})
    r = tdsreco.reconcile([f("26AS.csv", tax), f("ledger.csv", led)], assist=tdsreco_ai.Assistant(ai))
    assert lines(r)["ONE BIG HOLDCO LIMITED"]["status"] == "Matched" and [a["used"] for a in r["ai_log"]] == [True, False] and r["totals"]["difference"] == 0
    assert [u["name"] for u in r["unplaced"]] == ["Kite Tours"]


def test_ai_is_off_without_a_direct_key(monkeypatch):
    for k in ("VIASOCKET_ORG_ID", "VIASOCKET_PROJECT_ID", "VIASOCKET_EMBED_SECRET"):
        monkeypatch.setenv(k, "set")                                      # viaSocket AI is never used for TDS
    assert tdsreco_ai.assistant() is None


def test_bad_files_say_what_to_do():
    with pytest.raises(UnreadableFile, match="book.xlsx: .*damaged"):
        tdsreco.reconcile([f("book.xlsx", b"PK\x03\x04 broken")])
    with pytest.raises(UnreadableFile, match="web page"):
        read_sheets(b"<!DOCTYPE html><html></html>")


def test_workbook_ties_to_the_result():
    r = json.loads(json.dumps(tdsreco.reconcile([f("26AS_Q1.csv", Q1), f("26AS_Q2.csv", Q2), f("Tally export.csv", TALLY)])))
    wb = load_workbook(io.BytesIO(build_workbook(r)), data_only=True)
    assert wb.sheetnames == ["Reconciliation", "Party Reco", "Ledger Marked", "Matched", "Partially Matched", "In 26AS not in Books", "In Books not in 26AS",
                             "Awaiting 26AS", "Adjustments", "Duplicates and Flags", "How It Was Read"]
    st = {row[0]: row[2] for row in wb["Reconciliation"].iter_rows(values_only=True) if row[0]}
    assert st["Balance as per 26AS"] == 45600 and st["Reconciled balance"] == 45600 and st["Difference"] == 0
    assert sum(row[4] for row in wb["Ledger Marked"].iter_rows(min_row=2, values_only=True) if row[1]) == 50900


# ------------------------------------------------------------------------------------------------ the web app
@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTH_DISABLED", "1")
    monkeypatch.setenv("RECON_DATA_DIR", str(tmp_path))
    for m in [m for m in sys.modules if m.startswith("app")]:
        del sys.modules[m]
    main = importlib.import_module("app.main")
    from fastapi.testclient import TestClient
    return TestClient(main.app)


def post(c, files, **meta):
    return c.post("/api/tds", data={"meta": json.dumps(meta)}, files=[("files", (x["name"], x["data"])) for x in files])


def test_api_flow(client, monkeypatch):
    from recon import viasocket
    monkeypatch.setattr(viasocket, "ask_ai", lambda *a, **k: pytest.fail("viaSocket was called"))
    r = post(client, [f("26AS_Q1.csv", Q1), f("26AS_Q2.csv", Q2), f("Tally export.csv", TALLY)], name="H1", rules={"tolerance": 1})
    assert r.status_code == 200
    tid = r.json()["id"]
    d = client.get(f"/api/tds/{tid}").json()
    assert d["status"] == "done" and d["summary"]["difference"] == 0 and d["summary"]["checks_ok"] and "entries" not in d["result"]
    x = client.get(f"/api/tds/{tid}/report.xlsx")
    assert x.status_code == 200 and "TDS_Reconciliation_H1.xlsx" in x.headers["content-disposition"] and x.content[:2] == b"PK"
    assert client.post(f"/api/tds/{tid}/settings", json={"rules": {"ignore_parties": ["Omega Labs"]}}).status_code == 200
    assert client.get(f"/api/tds/{tid}").json()["result"]["totals"]["left_out"] == 100000
    # it stays out of the other two features' lists, and they stay out of its list
    assert [d["id"] for d in client.get("/api/tds").json()] == [tid]
    assert client.get("/api/runs").json() == [] and client.get("/api/checks").json() == []
    assert client.get(f"/api/checks/{tid}").status_code == 404


def test_api_choosing_columns(client):
    tid = post(client, ODD).json()["id"]
    assert client.get(f"/api/tds/{tid}").json()["status"] == "needs_columns"
    assert client.get(f"/api/tds/{tid}/report.xlsx").status_code == 404
    bad = client.post(f"/api/tds/{tid}/settings", json={"setup": {"T1": {"role": "tax_statement", "cols": {"tan": 2}}}})
    assert bad.status_code == 400 and "party name" in bad.json()["detail"]
    assert client.post(f"/api/tds/{tid}/settings", json={"setup": ODD_SETUP}).status_code == 200
    assert client.get(f"/api/tds/{tid}").json()["result"]["totals"]["difference"] == 0


def test_api_refuses_what_it_cannot_use(client):
    assert post(client, []).status_code == 400
    assert post(client, [f("scan.pdf", b"%PDF-1.4")]).status_code == 400
    assert post(client, [f("a.csv", Q1)], rules={"tolerance": -1}).status_code == 400
    assert post(client, [f("a.csv", Q1)], links=[{"url": "https://example.com/x"}]).status_code == 400
    assert client.post("/api/tds", data={"meta": "not json"}, files=[("files", ("a.csv", Q1))]).status_code == 400
    tid = post(client, [f("broken.xlsx", b"PK\x03\x04 nope")]).json()["id"]
    d = client.get(f"/api/tds/{tid}").json()
    assert d["status"] == "failed" and "broken.xlsx" in d["error"]


def test_sign_in_is_required(tmp_path, monkeypatch):
    monkeypatch.delenv("AUTH_DISABLED", raising=False)
    monkeypatch.setenv("RECON_DATA_DIR", str(tmp_path))
    for m in [m for m in sys.modules if m.startswith("app")]:
        del sys.modules[m]
    from fastapi.testclient import TestClient
    c = TestClient(importlib.import_module("app.main").app)
    assert c.get("/api/tds").status_code == 401 and post(c, [f("a.csv", Q1)]).status_code == 401
    assert c.get("/api/tds/x").status_code == 401 and c.post("/api/tds/x/settings", json={}).status_code == 401
    r = c.get("/api/tds/x/report.xlsx", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/#/tds/x"
