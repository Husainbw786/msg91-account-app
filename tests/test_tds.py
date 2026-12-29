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
from recon.tdsreco_report import report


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
    b = L["BRIGHT RETAIL VENTURES LIMITED"]                                            # only a username links it: asked, not merged
    assert (b["status"], b["matched"], b["alias_tax"]) == (tdsreco.ALIAS, 0, 100000) and [x["ledger"] for x in r["reviews"]["parties"]] == ["Shiny Stores"]


def test_settings_change_the_result_not_the_balance():
    files = [f("26AS_Q1.csv", Q1), f("26AS_Q2.csv", Q2), f("Tally export.csv", TALLY)]
    r = tdsreco.reconcile(files, {"tolerance": 100, "covered_to": "2025-06-30", "ignore_parties": ["omega labs"], "same_party": []})
    assert r["totals"]["left_out"] == 100000 and r["totals"]["confirm_books"] == 2540000 and r["totals"]["difference"] == 0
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


LATER = f("ledger.csv", csv("Date,Particulars,Debit,Credit", "30-06-2025,Alpha Foods Pvt Ltd,20000,", "30-09-2025,Beta Steel Ltd,9000,", "30-09-2025,Alpha Foods Pvt Ltd,7000,"))


def test_later_entries_are_asked_about_never_assumed():
    files = [f("26AS_Q1.csv", Q1), LATER]
    r = tdsreco.reconcile(files)
    b, t = lines(r)["BETA STEEL LTD"], r["totals"]
    assert (b["status"], b["matched"], b["confirm_tax"], b["confirm_books"], b["book"]) == (tdsreco.TIMING, 0, 540000, 900000, 0)
    assert [(x["key"], x["shape"], x["decision"]) for x in r["reviews"]["timing"]] == [("DELB54321C", "larger", "")] and t["difference"] == 0
    assert lines(r)["ALPHA FOODS PRIVATE LIMITED"]["timing"] == 700000                        # its Q1 credit is fully booked: plain timing
    yes, no = (tdsreco.reconcile(files, {"timing": {"DELB54321C": v}}) for v in ("includes", "separate"))
    b = lines(yes)["BETA STEEL LTD"]
    assert (b["status"], b["matched"], b["timing"], b["book"]) == (tdsreco.CONFIRMED, 540000, 360000, 0)
    b = lines(no)["BETA STEEL LTD"]
    assert (b["status"], b["only_tax"], b["timing"], b["book"]) == ("In 26AS, not in books", 540000, 900000, 540000)
    assert all(c["ok"] for x in (r, yes, no) for c in x["checks"])


def test_the_same_amount_booked_later_is_also_asked_about():
    led = f("ledger.csv", csv("Date,Particulars,Debit,Credit", "30-06-2025,Alpha Foods Pvt Ltd,20000,", "30-09-2025,Beta Steel Ltd,5400,", "30-09-2025,Beta Steel Ltd,6000,"))
    r = tdsreco.reconcile([f("26AS_Q1.csv", Q1), led])
    assert [x["shape"] for x in r["reviews"]["timing"]] == ["equal"] and lines(r)["BETA STEEL LTD"]["matched"] == 0
    r = tdsreco.reconcile([f("26AS_Q1.csv", Q1), led], {"timing": {"DELB54321C": "includes"}})
    assert {e["amount"]: e["status"] for e in r["entries"] if e["name"] == "Beta Steel Ltd"} == {540000: tdsreco.CONFIRMED, 600000: tdsreco.LATE}


def test_part_booked_in_time_and_the_rest_later():
    led = f("ledger.csv", csv("Date,Particulars,Debit,Credit", "30-06-2025,Alpha Foods Pvt Ltd,12000,", "30-09-2025,Alpha Foods Pvt Ltd,3000,"))
    a = lines(tdsreco.reconcile([f("26AS_Q1.csv", Q1), led]))["ALPHA FOODS PRIVATE LIMITED"]
    assert (a["status"], a["matched"], a["confirm_tax"], a["confirm_books"], a["short"]) == (tdsreco.TIMING, 1200000, 800000, 300000, 0)
    a = lines(tdsreco.reconcile([f("26AS_Q1.csv", Q1), led], {"timing": {"MUMA12345B": "includes"}}))["ALPHA FOODS PRIVATE LIMITED"]
    assert (a["matched"], a["short"], a["timing"], a["book"]) == (1500000, 500000, 0, 500000)


def test_uncertain_names_are_suggested_never_merged():
    tax = csv("Name of Deductor,TAN of Deductor,Total Tax Deducted", "ACME WORKS LLP,DELA00001A,1000", "BRIGHTLINE MEDIA PRIVATE LIMITED,DELB00002B,2000", "STONE CAPITAL PRIVATE LIMITED,DELC00003C,3000",
              "KESTREL INDIA PRIVATE LIMITED,DELK00004D,4000")
    names = csv("Customer Code,Company Name,TAN", "ST1,Stone Investments Private Limited,DELC00003C", "KE1,Kestrel India Private Limited,DELK00004D")
    led = csv("Date,Particulars,Customer Code,Debit,Credit", "30-06-2025,Acme Works Pvt Ltd,,1000,", "30-06-2025,Brightlines Media Pvt Ltd,,2000,", "30-06-2025,Stone Investments Pvt Ltd,,3000,",
              "30-06-2025,Blue Falcon,KE1,4000,")
    files = [f("26AS.csv", tax), f("customers.csv", names), f("TDS receivable ledger.csv", led)]
    r = tdsreco.reconcile(files)
    P = r["reviews"]["parties"]
    assert [(x["ledger"], x["source"]) for x in P] == [("Acme Works Pvt Ltd", "Name"), ("Brightlines Media Pvt Ltd", "Similar name"), ("Stone Investments Pvt Ltd", "Name list"), ("Blue Falcon", "Username list")]
    t = r["totals"]
    assert (t["matched"], t["alias_books"], t["alias_tax"], t["book"], t["hold"], t["difference"]) == (0, 1000000, 1000000, 0, 0, 0)
    own = {x["ledger"]: (x["party"], x["tan"]) for x in r["lines"] if x["alias_books"]}
    assert own == {n: (n, "") for n in own if "(" not in n} | {"Blue Falcon (KE1)": ("Blue Falcon", "")}                   # no TAN or name borrowed from the suggestion
    rules = {"same_party": [["Blue Falcon", "DELK00004D"]], "not_same": [["Acme Works Pvt Ltd", "DELA00001A"]]}
    r = tdsreco.reconcile(files, rules)
    L = lines(r)
    assert L["KESTREL INDIA PRIVATE LIMITED"]["status"] == "Matched" and L["ACME WORKS LLP"]["book"] == 100000 and L["Acme Works Pvt Ltd"]["only_books"] == 100000 and L["Acme Works Pvt Ltd"]["tan"] == ""
    assert [x["decision"] for x in r["reviews"]["parties"]] == ["different", "", "", "same"] and r["totals"]["difference"] == 0


def test_expected_tds_is_never_claimed():
    r = tdsreco.reconcile([f("26AS_Q1.csv", Q1), LATER])
    assert r["expected_tds"]["determined"] is False and "only the TDS booked" in r["expected_tds"]["why"]
    inv = csv("Invoice No,Invoice Date,Customer Name,Invoice Value,TDS Amount", "I1,30-06-2025,Beta Steel Ltd,270000,5400")
    assert "invoice amounts on 1 of 1 rows" in tdsreco.reconcile([f("26AS_Q1.csv", Q1), f("invoice register.csv", inv)])["expected_tds"]["why"]


def test_a_wrong_cutoff_is_pointed_out():
    w = tdsreco.reconcile([f("26AS_Q1.csv", Q1), LATER], {"covered_to": "2025-09-30"})
    assert w["totals"]["difference"] == 0 and w["totals"]["excess"] == 1060000                  # adds up, but for the wrong reason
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
    ai = FakeAI({"matches": [{"id": "B1", "deductor": "D0", "confidence": 0.99, "reason": "brand"}, {"id": "B2", "deductor": "D1", "confidence": 0.4, "reason": "guess"},
                             {"id": "B2", "deductor": "D9", "confidence": 1, "reason": "no such id"}]})
    r = tdsreco.reconcile([f("26AS.csv", tax), f("ledger.csv", led)], assist=tdsreco_ai.Assistant(ai))
    assert r["totals"]["matched"] == 0 and [(x["ledger"], x["source"], x["decision"]) for x in r["reviews"]["parties"]] == [("PayBrand", "AI", "")]     # even at 99%
    assert lines(r)["ONE BIG HOLDCO LIMITED"]["status"] == tdsreco.ALIAS and r["totals"]["difference"] == 0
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
    assert wb.sheetnames == ["Final Reconciled Receivable", "Reconciliation", "To Confirm", "Party Mismatches", "Party Reco", "Ledger Marked", "Matched", "Partially Matched", "In 26AS not in Books", "In Books not in 26AS",
                             "Awaiting 26AS", "Adjustments", "Duplicates and Flags", "How It Was Read"]
    first = wb.worksheets[0]
    top = {row[0]: row[4] for row in first.iter_rows(max_row=21, values_only=True) if row[0]}
    assert top["Final reconciled TDS receivable"] == r["totals"]["adjusted"] / 100 == 71600 and top["Expected TDS"] == "Not determined" and top["Accounting review"] == "Needed"
    body = [row for row in first.iter_rows(min_row=24, values_only=True) if row[0] and row[0] != "Total"]
    assert round(sum(row[7] for row in body), 2) == 71600 and all(abs(row[7] - sum(row[8:12])) < 0.005 for row in body)      # each line is fully made up of its parts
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


def test_api_decisions(client):
    names = f("customers.csv", csv("Customer Code,Company Name,TAN", "SH1,Beta Steel Limited,DELB54321C"))
    led = f("ledger.csv", csv("Date,Particulars,Customer Code,Debit,Credit", "30-06-2025,Alpha Foods Pvt Ltd,,20000,", "30-09-2025,Shiny Rods,SH1,9000,"))
    tid = post(client, [f("26AS_Q1.csv", Q1), names, led]).json()["id"]
    get, decide = (lambda: client.get(f"/api/tds/{tid}").json()), (lambda **b: client.post(f"/api/tds/{tid}/decisions", json=b).status_code)
    d = get()
    assert d["summary"]["to_confirm"] == 1 and d["result"]["reviews"]["parties"][0]["ledger"] == "Shiny Rods" and any("Expected TDS" in x[0] for x in d["result"]["review_items"])
    assert decide(parties=[{"ledger": "Shiny Rods", "key": "DELB54321C", "decision": "same"}]) == 200
    d = get()                                                              # once merged, its later entry raises the timing question
    assert d["result"]["reviews"]["parties"][0]["decided"].startswith("dev, ") and [x["decision"] for x in d["result"]["reviews"]["timing"]] == [""]
    assert decide(timing={"DELB54321C": "includes"}) == 200
    d = get()
    assert d["summary"]["to_confirm"] == 0 and d["result"]["totals"]["timing"] == 360000
    assert client.post(f"/api/tds/{tid}/settings", json={"rules": {"tolerance": 2, "same_party": [["Shiny Rods", "DELB54321C"]]}}).status_code == 200
    assert get()["summary"]["to_confirm"] == 0                               # other settings keep the decisions
    assert client.post(f"/api/tds/{tid}/settings", json={"rules": {"covered_to": "2025-05-31", "same_party": [["Shiny Rods", "DELB54321C"]]}}).status_code == 200
    assert [x["decision"] for x in get()["result"]["reviews"]["timing"]][-1] == ""                                         # a new cutoff asks again
    assert decide(parties=[{"ledger": "Shiny Rods", "key": "DELB54321C", "decision": ""}]) == 200 and get()["result"]["reviews"]["parties"][0]["decision"] == ""
    assert decide(timing={"DELB54321C": "maybe"}) == 422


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
    assert c.post("/api/tds/x/decisions", json={}).status_code == 401
    r = c.get("/api/tds/x/report.xlsx", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/#/tds/x"


# ------------------------------------------------------------------------------------------------ the three upload fields
GOV = csv("Name of Deductor,TAN of Deductor,Total Tax Deducted", "ALPHA FOODS PRIVATE LIMITED,MUMA12345B,20000", "BETA STEEL LTD,DELB54321C,5400", "GAMMA LLP,DELG00001G,3000")
SAME = csv("Name of Deductor,TAN of Deductor,User name,Total Tax Deducted", "ALPHA FOODS PRIVATE LIMITED,MUMA12345B,alpha1,20000", "BETA STEEL LTD,DELB54321C,beta1,5400", "GAMMA LLP,DELG00001G,gamma1,3000")
OTHER = csv("Name of Deductor,TAN of Deductor,User name,Total Tax Deducted", "ALPHA FOODS PRIVATE LIMITED,MUMA12345B,alpha1,18000", "BETA STEEL LTD,DELB54321C,beta1,5000", "GAMMA LLP,DELG00001G,gamma1,3000",
            "OMEGA LTD,DELO00001O,omega1,900")
BOOK = csv("Date,Particulars,Debit,Credit", "30-06-2025,Alpha Foods Pvt Ltd,20000,", "30-06-2025,Beta Steel Ltd,5400,", "30-06-2025,Omega Ltd,900,")


def three(gov=GOV, giddh=SAME, book=BOOK):
    return [f("form.csv", gov, "gov")] + ([f("working.csv", giddh, "giddh")] if giddh else []) + [f("ledger.csv", book, "books")]


def test_a_giddh_sheet_is_compared_and_never_added():
    alone, same, other = (tdsreco.reconcile(three(giddh=g)) for g in (None, SAME, OTHER))
    assert alone["cross"] is None and same["cross"]["differ"] == 0
    for r in (same, other):                                                  # the government sheet decides, whatever the Giddh sheet says
        assert r["totals"] == alone["totals"] and r["totals"]["tax"] == 2840000
        assert [(x["party"], x["status"], x["tax"]) for x in r["lines"]] == [(x["party"], x["status"], x["tax"]) for x in alone["lines"]]
        assert [(s["slot"], s["copy"]) for s in r["sources"]] == [("gov", False), ("giddh", True)] and all(c["ok"] for c in r["checks"])
    x = other["cross"]
    assert (x["gov"], x["giddh"], x["gov_parties"], x["giddh_parties"], x["differ"]) == (2840000, 2690000, 3, 4, 3)
    assert {q["party"]: q["amount"] for q in other["flags"] if q["kind"] == "TDS sheets disagree"} == {"ALPHA FOODS PRIVATE LIMITED": 200000, "BETA STEEL LTD": 40000, "OMEGA LTD": -90000}
    assert lines(other)["Omega Ltd"]["status"] == "In books, not in 26AS"          # only in the Giddh sheet: not a 26AS credit
    order = tdsreco.reconcile(three(giddh=OTHER)[::-1])
    assert order["totals"] == other["totals"] and order["cross"] == other["cross"]      # the order of the files does not matter


def test_files_without_a_field_are_read_as_before():
    r = tdsreco.reconcile([f("26AS_Q1.csv", Q1), f("26AS_Q2.csv", Q2), f("Tally export.csv", TALLY)])
    assert r["cross"] is None and [s["copy"] for s in r["sources"]] == [False, False] and r["totals"]["tax"] == sum(s["total"] for s in r["sources"])


def test_a_giddh_sheet_split_by_quarter_is_compared_as_a_whole():
    wb = Workbook()
    for n, (title, rows) in enumerate((("Q1", [("ALPHA FOODS PRIVATE LIMITED", "MUMA12345B", 15000), ("BETA STEEL LTD", "DELB54321C", 5400)]), ("Q2", [("ALPHA FOODS PRIVATE LIMITED", "MUMA12345B", 5000), ("GAMMA LLP", "DELG00001G", 3000)]))):
        ws = wb.active if not n else wb.create_sheet()
        ws.title = title
        ws.append(["Name of Deductor", "TAN of Deductor", "Total Tax Deducted"])
        for row in rows:
            ws.append(row)
    b = io.BytesIO()
    wb.save(b)
    r = tdsreco.reconcile(three(giddh=b.getvalue()))
    assert r["cross"]["differ"] == 0 and r["cross"]["giddh"] == r["cross"]["gov"] == r["totals"]["tax"] == 2840000


def test_files_in_the_wrong_field():
    with pytest.raises(UnreadableFile, match="look swapped"):
        tdsreco.reconcile([f("ledger.csv", BOOK, "gov"), f("working.csv", SAME, "giddh"), f("form 26as.csv", GOV, "books")])
    r = tdsreco.reconcile([f("form.csv", GOV, "gov"), f("ledger b.csv", BOOK, "giddh"), f("ledger.csv", BOOK, "books")])
    assert r["flags"][0]["kind"] == "Check the upload fields" and "Giddh" in r["flags"][0]["detail"] and r["totals"]["tax"] == 2840000


def test_tcs_in_the_government_file_is_still_left_out():
    r = tdsreco.reconcile([f("ATS.xlsx", statement_xlsx(), "gov"), f("ledger.csv", BOOK, "books")])
    assert r["totals"]["tax"] == 435046


def test_workbook_shows_the_cross_check():
    for g, note in ((SAME, "Every deductor agrees."), (OTHER, "3 deductor(s) differ. See Duplicates and Flags.")):
        wb = load_workbook(io.BytesIO(build_workbook(json.loads(json.dumps(tdsreco.reconcile(three(giddh=g)))))), data_only=True)
        rows = list(wb["Reconciliation"].iter_rows(values_only=True))
        i = next(i for i, r in enumerate(rows) if r[0] == "Cross-check of the two TDS sheets")
        assert rows[i + 3][2] == 28400 and rows[i + 5][2] == (0 if g is SAME else 1500) and rows[i + 5][4] == note
        assert any("Government 26AS and the Giddh" in str(r[0]) for r in rows) == (g is OTHER)


def test_api_three_upload_fields(client):
    def send(*fs):
        return client.post("/api/tds", data={"meta": json.dumps({"name": "Q1", "roles": [x["role"] for x in fs]})}, files=[("files", (x["name"], x["data"])) for x in fs])

    gov, giddh, book = three(giddh=OTHER)
    d = client.get(f"/api/tds/{send(book, giddh, gov).json()['id']}").json()             # any order
    assert d["status"] == "done" and {x["name"]: x["role"] for x in d["files"]} == {"form.csv": "gov", "working.csv": "giddh", "ledger.csv": "books"}
    assert d["result"]["totals"]["tax"] == 2840000 and d["result"]["cross"]["differ"] == 3 and d["summary"]["sheets_differ"] == 3
    assert client.post(f"/api/tds/{d['id']}/settings", json={"rules": {"tolerance": 5}}).status_code == 200      # reconciling again keeps the fields
    assert client.get(f"/api/tds/{d['id']}").json()["result"]["cross"]["differ"] == 3
    assert client.get(f"/api/tds/{d['id']}/report.xlsx").status_code == 200
    for fs, text in (((gov, book), "Add the Giddh TDS working sheet."), ((giddh, book), "Add the Government 26AS."), ((gov, giddh), "Add the TDS receivable ledger."), ((gov, gov, giddh, book), "one file in each field"),
                     ((gov, {**gov, "role": "giddh"}, book), "The same file is in two fields: Government 26AS and Giddh TDS working sheet")):
        r = send(*fs)
        assert r.status_code == 400 and text in r.json()["detail"]


# ------------------------------------------------------------------------------------------------ what the page shows
def test_report_has_every_figure():
    """One party of each kind; the expected figures are worked out by hand."""
    head = "Name of Deductor,TAN of Deductor,Transaction Date,Tax Deducted"
    names = [("ALPHA PRIVATE LIMITED", "DELA00001A", 1000), ("BRAVO PRIVATE LIMITED", "DELB00002B", 2000), ("CHARLIE PRIVATE LIMITED", "DELC00003C", 3000), ("DELTA PRIVATE LIMITED", "DELD00004D", 4000),
             ("ECHO PRIVATE LIMITED", "DELE00005E", 5000), ("FOXTROT PRIVATE LIMITED", "DELF00006F", 6000), ("GOLF PRIVATE LIMITED", "DELG00007G", 7000)]
    gov = csv(head, *(f"{n},{t},15-05-2025,{a}" for n, t, a in names))
    giddh = csv(head, *(f"{n},{t},15-05-2025,{2500 if n.startswith('BRAVO') else a}" for n, t, a in names), "OSCAR PRIVATE LIMITED,DELO00008H,15-05-2025,800")
    led = csv("Date,Particulars,Debit,Credit", "30-06-2025,Alpha Pvt Ltd,1000,", "30-06-2025,Charlie Pvt Ltd,3500,", "30-06-2025,Delta Pvt Ltd,3000,", "30-09-2025,Echo Pvt Ltd,9000,",
              "30-06-2025,Foxtrot LLP,6000,", "30-06-2025,Golf Pvt Ltd,7000,", "30-06-2025,Golf Pvt Ltd,7000,", "30-06-2025,Oscar Pvt Ltd,800,", "30-06-2025,Zulu Pvt Ltd,600,", "30-09-2025,Alpha Pvt Ltd,250,")
    R = json.loads(json.dumps(tdsreco.reconcile([f("gov.csv", gov, "gov"), f("giddh.csv", giddh, "giddh"), f("ledger.csv", led, "books")])))
    P = report(R)
    t = P["totals"]
    assert (t["gov"], t["giddh"], t["ledger"]) == (2800000, 2930000, 3815000)
    assert {i["key"]: (i["count"], i["amount"]) for i in P["items"]} == {
        "not_booked": (1, 200000), "not_reported": (2, 140000), "excess": (2, 750000), "short": (1, 100000), "waiting": (1, 25000), "timing": (1, 500000), "name": (1, 600000),
        "duplicates": (1, 700000), "sheets": (2, -130000)}
    assert t["provisional"] and t["to_confirm"] == 2 and t["final"] == t["ledger"] + t["book"] - t["reverse"] == 3815000 + 300000 - 700000
    assert t["hold"] == 140000 + 50000                                       # not reported, and an excess that is not a clear duplicate: nothing is reversed on a guess
    M = {(x["party"], x["group"]): (x["gov"], x["giddh"], x["booked"], x["diff"]) for x in P["mismatches"]}
    assert M == {("BRAVO PRIVATE LIMITED", "not_booked"): (200000, 250000, 0, -200000), ("CHARLIE PRIVATE LIMITED", "excess"): (300000, 300000, 350000, 50000),
                 ("DELTA PRIVATE LIMITED", "short"): (400000, 400000, 300000, -100000), ("ECHO PRIVATE LIMITED", "timing"): (500000, 500000, 900000, 400000),
                 ("FOXTROT PRIVATE LIMITED", "name"): (600000, 600000, 0, -600000), ("Foxtrot LLP", "name"): (0, 0, 600000, 600000), ("GOLF PRIVATE LIMITED", "excess"): (700000, 700000, 1400000, 700000),
                 ("Oscar Pvt Ltd", "not_reported"): (0, 80000, 80000, 80000), ("Zulu Pvt Ltd", "not_reported"): (0, 0, 60000, 60000)}      # Alpha agrees: only its later entry waits
    assert "Giddh shows ₹2,500.00" in next(x["note"] for x in P["mismatches"] if x["party"].startswith("BRAVO"))
    assert [(w["party"], w["amount"], len(w["dates"])) for w in P["waiting"]] == [("ALPHA PRIVATE LIMITED", 25000, 1)] and P["duplicates"][0]["party"] == "Golf Pvt Ltd"
    assert P["checks"]["ok"] and P["checks"]["passed"] == P["checks"]["total"] and "Expected" not in P["checks"]
    wb = load_workbook(io.BytesIO(build_workbook(R)), data_only=True)                                                     # the workbook has the same rows
    rows = [r for r in wb["Party Mismatches"].iter_rows(min_row=2, values_only=True) if r[0] and r[0] != "Total"]
    assert sorted((r[1], r[4], r[5], r[6], r[7]) for r in rows) == sorted((p, a / 100, b / 100, c / 100, d / 100) for (p, _), (a, b, c, d) in M.items())
    top = {r[0]: r[4] for r in wb.worksheets[0].iter_rows(max_row=21, values_only=True) if r[0]}
    assert top["Total TDS as per Government 26AS"] == 28000 and top["Total TDS as per Giddh working sheet (compared only, not added)"] == 29300


def test_report_lists_a_deductor_only_in_the_giddh_sheet_without_counting_it():
    book = csv("Date,Particulars,Debit,Credit", "30-06-2025,Alpha Foods Pvt Ltd,20000,", "30-06-2025,Beta Steel Ltd,5400,", "30-06-2025,Gamma LLP,3000,")
    P = report(tdsreco.reconcile(three(giddh=SAME + b"\nOMEGA LTD,DELO00001O,omega1,900", book=book)))
    assert [(x["party"], x["group"], x["gov"], x["giddh"]) for x in P["mismatches"]] == [("OMEGA LTD", "sheets", 0, 90000)] and P["totals"]["final"] == 2840000 and not P["totals"]["provisional"]


def test_report_for_a_result_saved_before_the_upload_fields():
    r = json.loads(json.dumps(tdsreco.reconcile([f("26AS_Q1.csv", Q1), f("26AS_Q2.csv", Q2), f("Tally export.csv", TALLY)])))
    r.pop("cross")
    for x in r["lines"]:
        x.pop("key")
    P = report(r)
    assert P["totals"]["giddh"] is None and P["totals"]["gov"] == r["totals"]["tax"] and "sheets" not in {i["key"] for i in P["items"]} and P["mismatches"] and len(build_workbook(r)) > 5000


def test_api_needs_only_the_three_files(client):
    gov, giddh, book = three(giddh=OTHER)
    r = client.post("/api/tds", data={"meta": json.dumps({"roles": ["gov", "giddh", "books"]})}, files=[("files", (x["name"], x["data"])) for x in (gov, giddh, book)])
    d = client.get(f"/api/tds/{r.json()['id']}").json()
    P = d["result"]["report"]
    assert P["totals"]["gov"] == 2840000 and P["totals"]["giddh"] == 2690000 and P["totals"]["sheets_differ"] == 3 and d["summary"]["giddh"] == 2690000
    assert "by" not in d["result"]["cross"]


# ------------------------------------------------------------------------------------------------ never stuck, and AI only as a last resort
def send3(client, *fs):
    r = client.post("/api/tds", data={"meta": json.dumps({"roles": [x["role"] for x in fs]})}, files=[("files", (x["name"], x["data"])) for x in fs])
    assert r.status_code == 200, r.text
    return client.get(f"/api/tds/{r.json()['id']}").json()


def test_all_three_files_are_received_and_read(client):
    d = send3(client, *three(giddh=OTHER))
    assert [(x["label"], x["file"], x["rows"]) for x in d["result"]["report"]["read"]] == [("Government 26AS", "form.csv", 3), ("Giddh TDS working sheet", "working.csv", 4), ("TDS receivable ledger", "ledger.csv", 3)]
    assert d["seconds"] < 5 and d["result"]["report"]["ai"] is False


@pytest.mark.parametrize("slot,label", [("gov", "Government 26AS"), ("giddh", "Giddh TDS working sheet"), ("books", "TDS receivable ledger")])
def test_a_file_that_cannot_be_read_is_named_not_skipped(client, slot, label):
    fs = [{**x, "data": b"alpha,beta\nfoo,bar\n", "name": "odd.csv"} if x["role"] == slot else x for x in three()]
    d = send3(client, *fs)
    assert d["status"] == "needs_columns" and d["result"]["missing"] == [f"any TDS amounts in the {label} (odd.csv)"]


def test_a_run_that_takes_too_long_is_stopped(client, monkeypatch):
    import threading
    from app import tds
    gate = threading.Event()
    monkeypatch.setattr(tds, "LIMIT", 0.2)
    monkeypatch.setattr(tds.tdsreco, "reconcile", lambda *a, **k: gate.wait(5) and {})
    d = send3(client, *three())
    gate.set()
    assert d["status"] == "failed" and "stopped" in d["error"]
    monkeypatch.undo()
    assert not tds._one_at_a_time.locked()                                   # the next one is not blocked


def test_waiting_for_another_run_ends_too(client, monkeypatch):
    from app import tds
    monkeypatch.setattr(tds, "LIMIT", 0.1)
    with tds._one_at_a_time:
        d = send3(client, *three())
    assert d["status"] == "failed" and "busy" in d["error"]


def test_a_run_interrupted_by_a_restart_does_not_stay_working(client):
    from app import tds
    from app.store import get_store
    d = send3(client, *three())
    doc = {**get_store().get(tds.COLL, d["id"]), "status": "working"}
    get_store().put(tds.COLL, d["id"], doc)                                  # just started: still working
    assert client.get(f"/api/tds/{d['id']}").json()["status"] == "working"
    get_store().put(tds.COLL, d["id"], {**doc, "updated_at": "2026-01-01T00:00:00"})
    got = client.get(f"/api/tds/{d['id']}").json()
    assert got["status"] == "failed" and "interrupted" in got["error"] and [x["status"] for x in client.get("/api/tds").json()] == ["failed"]
    assert client.post(f"/api/tds/{d['id']}/settings", json={}).status_code == 200                       # and it can be run again
    assert client.get(f"/api/tds/{d['id']}").json()["status"] == "done"


def test_ai_is_asked_only_when_a_sheet_cannot_be_read(client, monkeypatch):
    from app import tds
    asked = []

    class Slow:
        def layouts(self, tables):
            asked.append(len(tables))
            raise TimeoutError("no answer")

        def names(self, *a):
            pytest.fail("names were sent to AI")

    monkeypatch.setattr(tds, "assistant", lambda: Slow())
    assert send3(client, *three(giddh=OTHER))["status"] == "done" and not asked                          # readable files: AI is not called at all
    d = send3(client, *[{**x, "data": b"alpha,beta\nfoo,12\nbar,30\n"} if x["role"] == "giddh" else x for x in three()])
    assert d["status"] == "needs_columns" and asked == [1]                                               # asked once; no answer: the user picks the columns


def test_the_ai_fallback_has_a_time_limit(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.delenv("RECON_AI", raising=False)
    a = tdsreco_ai.assistant()
    assert a.backend.client.timeout == tdsreco_ai.AI_SECONDS == 30 and a.backend.client.max_retries == 0 and a.names([1], [1]) == []
