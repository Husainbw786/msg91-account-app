"""The TDS receivable sheet made from the Government 26AS and the Giddh sheet (recon/tdsreceivable.py). Every company, TAN and amount is made up."""
import datetime as dt
import io
import json

import pytest
from openpyxl import Workbook, load_workbook

from recon import tdsreceivable as T
from recon.tdsreco_read import UnreadableFile
from tests.test_tds import client, csv, f  # noqa: F401  (client is a fixture)


def statement(rows, company="ACME CONSULTING LLP", printed=None):
    """An Annual Tax Statement: rows = [(name, tan, [(date, tax)])]."""
    wb = Workbook()
    ws = wb.active
    for r in [["Annual Tax Statement"], ["Permanent Account Number (PAN)", "Tax Year"], ["AAAAA0000A", "2026-27"], [None, "Name of Assessee"], [None, company], ["PART I - Details of Tax Deducted at Source"],
              ["S.No.", "Name of Deductor", "TAN of Deductor", "Total Amount Paid/Credited (₹)", "Total Tax Deducted (₹)", "Total TDS Deposited (₹)"]]:
        ws.append(r)
    for i, (name, tan, lines) in enumerate(rows, 1):
        total = sum(x[1] for x in lines)
        ws.append([str(i), name, tan, f"{total * 50:,.2f}", f"{total:,.2f}", f"{total:,.2f}"])
        ws.append(["S.No.", "Section Code", "Transaction Date", "Status of Booking*", "Amount Paid/Credited (₹)", "Tax Deducted (₹)"])
        for j, (d, v, *st) in enumerate(lines, 1):
            ws.append([f"{i}.{j}", "1024", d, st[0] if st else "Final", f"{v * 50:,.2f}" if v >= 0 else f"({-v * 50:,.2f})", f"{v:,.2f}" if v >= 0 else f"({-v:,.2f})"])
    ws.append(["Gross Total(₹)", None, None, None, f"{printed if printed is not None else sum(x[1] for r in rows for x in r[2]):,.2f}"])
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


ROWS = [("BRAVO STEEL LIMITED", "DELB00002B", [("06-Jun-2026", 1500.5), ("21-May-2026", 500)]),
        ("ALPHA FOODS PRIVATE LIMITED", "DELA00001A", [("30-Apr-2026", 1000), ("02-Jul-2026", 250.25, "Overbooked")]),
        ("CHARLIE TRADERS", "DELC00003C", [("10-Jun-2026", 300)]),
        ("DELTA LABS LLP", "DELD00004D", [("10-Jul-2026", -40)]),
        ("ECHO MEDIA PRIVATE LIMITED", "DELE00005E", [("10-Jun-2026", 700)]),
        ("NIL PRIVATE LIMITED", "DELN00009N", [("10-Jun-2026", 0)])]
GIDDH = ["Name of Deductor,TAN of Deductor,User name,Total Amount Paid/Credited (₹),Total Tax Deducted (₹),Total TDS Deposited (₹)",
         "ALPHA FOODS PRIVATE LIMITED,DELA00001A,alpha_sms,62512.5,1250.25,1250.25", "BRAVO STEEL LIMITED,DELB00002B,ops@bravo.test,100025,2000.5,2000.5",
         "CHARLIE TRADERS,DELC00003C,#N/A,15000,300,300", "DELTA LABS LLP,DELD00004D,delta,-2000,-40,-40", "ECHO MEDIA PRIVATE LIMITED,DELE00005E,echo,35000,700,700", "NIL PRIVATE LIMITED,DELN00009N,nil,0,0,0"]


def two(gov=None, giddh=None):
    return [f("ats.xlsx", gov or statement(ROWS), "gov"), f("giddh.csv", csv(*(giddh or GIDDH)), "giddh")]


def run(*a, **k):
    return json.loads(json.dumps(T.reconcile(two(*a, **k))))


def sheet(R):
    wb = load_workbook(io.BytesIO(T.workbook(R)))
    assert wb.sheetnames == ["Ledger"]
    return wb["Ledger"]


def test_one_row_per_deductor_and_quarter():
    R = run()
    assert R["status"] == "done" and all(c["ok"] for c in R["checks"]) and R["differences"] == []
    assert [(e["date"], e["particulars"], e["debit"], e["credit"], e["balance"]) for e in R["entries"]] == [
        ("2026-06-30", "BRAVO STEEL LIMITED (ops@bravo.test)", 200050, 0, 200050), ("2026-06-30", "ALPHA FOODS PRIVATE LIMITED (alpha_sms)", 100000, 0, 300050),
        ("2026-06-30", "CHARLIE TRADERS", 30000, 0, 330050), ("2026-06-30", "ECHO MEDIA PRIVATE LIMITED (echo)", 70000, 0, 400050),
        ("2026-09-30", "ALPHA FOODS PRIVATE LIMITED (alpha_sms)", 25025, 0, 425075), ("2026-09-30", "DELTA LABS LLP (delta)", 0, 4000, 421075)]
    t = R["totals"]
    assert (t["gov"], t["giddh"], t["closing"], t["debit"], t["credit"]) == (421075, 421075, 421075, 425075, 4000)              # the two sheets are not added
    assert R["no_user"] == ["CHARLIE TRADERS"] and R["nil"] == ["NIL PRIVATE LIMITED"]
    assert {(n["kind"], n["count"], n["amount"]) for n in T.report(R)["notes"]} == {("Credit not final", 1, 25025), ("Reversed by deductor", 1, -4000)}


def test_the_layout_is_the_giddh_ledger_export():
    ws = sheet(run())
    assert ws["A1"].value == "\nACME CONSULTING LLP\n\n\nTDS RECEIVABLE 2026-27\nLedger Account\n\nApr 01 2026 to Sep 30 2026"
    v = [[c.value for c in r] for r in ws.iter_rows(min_row=10)]
    day = dt.datetime
    assert v == [[None] * 5, ["Date", "Particulars", "Debit", "Credit", "Balance"], ["Opening Balance", None, "0.00 Dr.", None, None],
                 [day(2026, 6, 30), "BRAVO STEEL LIMITED (ops@bravo.test)", 2000.5, None, "2000.50 Dr."], [day(2026, 6, 30), "ALPHA FOODS PRIVATE LIMITED (alpha_sms)", 1000, None, "3000.50 Dr."],
                 [day(2026, 6, 30), "CHARLIE TRADERS", 300, None, "3300.50 Dr."], [day(2026, 6, 30), "ECHO MEDIA PRIVATE LIMITED (echo)", 700, None, "4000.50 Dr."],
                 [day(2026, 9, 30), "ALPHA FOODS PRIVATE LIMITED (alpha_sms)", 250.25, None, "4250.75 Dr."], [day(2026, 9, 30), "DELTA LABS LLP (delta)", None, 40, "4210.75 Dr."],
                 ["Total", None, 4250.75, 40, None], [None] * 5, ["Closing Balance", None, "4,210.75 Dr.", None, None], [None] * 5, ["Reckoning", None, 8461.5, 8461.5, None]]
    assert {str(m) for m in ws.merged_cells.ranges} == {"A1:E9", "A10:E10", "A12:B12", "C12:E12", "A19:B19", "A20:E20", "A21:B21", "C21:E21", "A22:E22", "A23:B23"}
    assert [round(ws.column_dimensions[c].width, 2) for c in "ABCDE"] == [11.72, 29.3, 15.62, 15.62, 15.62]
    m = ws.page_margins
    assert (m.left, m.right, m.top, m.bottom, m.header, m.footer) == (0.7, 0.7, 0.75, 0.75, 0.3, 0.3)
    look = lambda r: (ws[r].font.name, ws[r].font.sz, bool(ws[r].font.b), ws[r].number_format, ws[r].alignment.horizontal, bool(ws[r].alignment.wrap_text))  # noqa: E731
    assert {r: look(r)[2:] for r in ("A1", "A11", "E11", "A12", "C12", "A13", "B13", "C13", "E13", "A19", "C19", "A21", "C21", "A23", "D23")} == {
        "A1": (False, "@", None, True), "A11": (True, "General", None, False), "E11": (True, "General", None, False), "A12": (True, "General", "right", False), "C12": (True, "General", "right", False),
        "A13": (False, "dd-mm-yyyy", None, False), "B13": (False, "General", None, True), "C13": (False, "General", None, False), "E13": (False, "General", None, False), "A19": (False, "General", "right", False),
        "C19": (False, "General", None, False), "A21": (True, "General", "right", False), "C21": (True, "General", "right", False), "A23": (False, "General", "right", False), "D23": (False, "General", None, False)}
    assert all(c.font.name == "Calibri" and c.font.sz == 11 for r in ws.iter_rows() for c in r if c.value is not None)


def test_the_government_amount_is_used_and_every_difference_is_shown():
    other = [GIDDH[0], GIDDH[1].replace("1250.25,1250.25", "1300.25,1300.25"), GIDDH[2], GIDDH[4], GIDDH[5], GIDDH[6], "OSCAR LIMITED,DELO00008O,oscar,45000,900,900"]        # Alpha +50, Charlie missing, Oscar extra
    R = run(giddh=other)
    assert [(d["kind"], d["party"], d["gov"], d["giddh"], d["diff"]) for d in R["differences"]] == [
        ("differ", "ALPHA FOODS PRIVATE LIMITED", 125025, 130025, -5000), ("only_gov", "CHARLIE TRADERS", 30000, 0, 30000), ("only_giddh", "OSCAR LIMITED", 0, 90000, -90000)]
    assert R["totals"]["closing"] == R["totals"]["gov"] == 421075 and R["totals"]["difference"] == 421075 - 486075 and all(c["ok"] for c in R["checks"])
    assert [e["debit"] for e in R["entries"]] == [e["debit"] for e in run()["entries"]] and not any("OSCAR" in e["particulars"] for e in R["entries"])


def test_one_rupee_or_one_paisa_is_a_difference():
    R = run(giddh=[x.replace("300,300", "300.01,300.01") for x in GIDDH])
    assert [(d["party"], d["diff"]) for d in R["differences"]] == [("CHARLIE TRADERS", -1)]


def test_usernames_from_a_second_sheet_and_matching_without_a_tan():
    wb = Workbook()
    ws = wb.active
    ws.append(["Name of Deductor", "User name", "Total Tax Deducted"])
    for r in [("Alpha Foods Pvt Ltd", "alpha_sms", 1250.25), ("Bravo Steel Ltd", None, 2000.5), ("Charlie Traders", "User not found", 300), ("Delta Labs LLP", "delta", -40), ("Echo Media Pvt. Ltd.", "echo", 700), ("Nil Pvt Ltd", "nil", 0)]:
        ws.append(r)
    ws = wb.create_sheet("User name")
    ws.append(["Name of Deductor", "Username", "TAN of Deductor"])
    ws.append(["BRAVO STEEL LIMITED", "bravo_list", "DELB00002B"])
    ws.append(["ALPHA FOODS PRIVATE LIMITED", "older_name", "DELA00001A"])
    b = io.BytesIO()
    wb.save(b)
    R = T.reconcile([two()[0], f("giddh.xlsx", b.getvalue(), "giddh")])
    assert R["differences"] == [] and {e["party"]: e["user"] for e in R["entries"]} == {
        "BRAVO STEEL LIMITED": "bravo_list", "ALPHA FOODS PRIVATE LIMITED": "alpha_sms", "CHARLIE TRADERS": "", "DELTA LABS LLP": "delta", "ECHO MEDIA PRIVATE LIMITED": "echo"}


def test_a_username_is_not_borrowed_from_another_tan():
    gov = csv("Name of Deductor,TAN of Deductor,Transaction Date,Tax Deducted", "ALPHA FOODS PRIVATE LIMITED,DELA00001A,05-05-2026,100", "ALPHA FOODS PRIVATE LIMITED,MUMA00001A,05-05-2026,200")
    R = T.reconcile([f("gov.csv", gov, "gov"), f("giddh.csv", csv(GIDDH[0], "ALPHA FOODS PRIVATE LIMITED,DELA00001A,alpha_sms,1,100,100", "ALPHA FOODS PRIVATE LIMITED,MUMA00001A,#N/A,1,200,200"), "giddh")])
    assert [e["particulars"] for e in R["entries"]] == ["ALPHA FOODS PRIVATE LIMITED (alpha_sms)", "ALPHA FOODS PRIVATE LIMITED"] and R["differences"] == []


def test_the_order_of_the_files_does_not_matter():
    a, b = T.reconcile(two()), T.reconcile(two()[::-1])
    assert a["entries"] == b["entries"] and a["totals"] == b["totals"] and a["head"] == b["head"]


def test_undated_sheets_leave_the_date_blank_instead_of_guessing():
    gov = csv("Name of Deductor,TAN of Deductor,Total Tax Deducted", "ALPHA FOODS PRIVATE LIMITED,DELA00001A,1250.25")
    R = T.reconcile([f("gov.csv", gov, "gov"), f("giddh.csv", csv(*GIDDH[:2]), "giddh")])
    assert [(e["date"], e["debit"]) for e in R["entries"]] == [("", 125025)] and T.report(R)["undated"]
    ws = sheet(R)
    assert ws["A13"].value is None and ws["C13"].value == 1250.25 and ws["A1"].value == "\n\n\n\nTDS RECEIVABLE\nLedger Account\n\n" and T.filename(R) == "TDS_Receivable.xlsx"


def test_lines_that_do_not_add_up_are_reported_and_the_deductor_total_is_kept():
    gov = csv("Name of Deductor,TAN of Deductor,Transaction Date,Tax Deducted", "ALPHA FOODS PRIVATE LIMITED,DELA00001A,05-05-2026,1000", "Total,,,1500")
    R = T.reconcile([f("gov.csv", gov, "gov"), f("giddh.csv", csv(*GIDDH[:2]), "giddh")])
    assert R["totals"]["closing"] == 100000 and not T.report(R)["checks"]["ok"] and T.report(R)["checks"]["failed"][0]["b"] == 150000


def test_two_financial_years_and_a_name_that_looks_like_a_formula():
    gov = statement([("=ALPHA FOODS", "DELA00001A", [("10-Feb-2026", 10), ("10-Apr-2026", 20)])])
    R = T.reconcile([f("gov.xlsx", gov, "gov"), f("giddh.csv", csv(GIDDH[0], "=ALPHA FOODS,DELA00001A,=1+1,1500,30,30"), "giddh")])
    ws = sheet(R)
    assert [(e["date"], e["debit"]) for e in R["entries"]] == [("2026-03-31", 1000), ("2026-06-30", 2000)]
    assert "TDS RECEIVABLE 2025-26 to 2026-27" in ws["A1"].value and "Apr 01 2025 to Jun 30 2026" in ws["A1"].value and ws["B13"].data_type == "s"


def test_files_in_the_wrong_field():
    a, b = two()
    with pytest.raises(UnreadableFile, match="look swapped"):
        T.reconcile([{**a, "role": "giddh"}, {**b, "role": "gov"}])
    ledger = csv("Date,Particulars,Debit,Credit", "30-06-2026,Alpha Foods Pvt Ltd,1000,")
    assert "looks like a ledger" in T.report(T.reconcile([a, f("ledger.csv", ledger, "giddh")]))["warnings"][0]


# ------------------------------------------------------------------------------------------------ through the API
def send(client, *fs):  # noqa: F811
    return client.post("/api/tds", data={"meta": json.dumps({"roles": [x["role"] for x in fs]})}, files=[("files", (x["name"], x["data"])) for x in fs])


def test_api_two_files_to_a_sheet(client):  # noqa: F811
    i = send(client, *two()).json()["id"]
    d = client.get(f"/api/tds/{i}").json()
    P = d["result"]["report"]
    assert d["status"] == "done" and d["seconds"] < 5 and P["ai"] is False and [(x["label"], x["rows"], x["lines"]) for x in P["read"]] == [("Government 26AS", 6, 8), ("Giddh TDS working sheet", 6, 0)]
    assert d["summary"]["tax"] == d["summary"]["giddh"] == d["summary"]["final"] == 421075 and P["entries"][-1] == {"date": "2026-09-30", "particulars": "DELTA LABS LLP (delta)", "debit": 0, "credit": 4000, "balance": "4210.75 Dr."}
    r = client.get(f"/api/tds/{i}/report.xlsx")
    assert r.status_code == 200 and 'filename="TDS_Receivable_2026-27.xlsx"' in r.headers["content-disposition"]
    ws = load_workbook(io.BytesIO(r.content))["Ledger"]
    assert [ws.cell(n, 2).value for n in range(13, 19)] == [e["particulars"] for e in P["entries"]]
    assert [x["id"] for x in client.get("/api/tds").json()] == [i]


def test_api_needs_exactly_the_two_files(client):  # noqa: F811
    gov, giddh = two()
    book = f("ledger.csv", b"Date,Particulars,Debit\n30-06-2026,Alpha,5\n", "books")
    for fs, text in (((gov,), "Add the Giddh TDS working sheet."), ((giddh,), "Add the Government 26AS."), ((gov, giddh, book), "Only two files are needed"), ((gov, giddh, giddh), "Only two files are needed"),
                     ((gov, {**gov, "role": "giddh"}), "The same file is in two fields")):
        r = send(client, *fs)
        assert r.status_code == 400 and text in r.json()["detail"], r.text


@pytest.mark.parametrize("slot,label", [("gov", "Government 26AS"), ("giddh", "Giddh TDS working sheet")])
def test_api_an_unreadable_sheet_is_named(client, slot, label):  # noqa: F811
    d = client.get(f"/api/tds/{send(client, *[{**x, 'data': b'alpha,beta', 'name': 'odd.csv'} if x['role'] == slot else x for x in two()]).json()['id']}").json()
    assert (d["status"] == "needs_columns" and d["result"]["missing"] == [f"any TDS amounts in the {label} (odd.csv)"]) or "odd.csv" in (d["error"] or "")


def test_api_choosing_the_columns_of_a_sheet(client):  # noqa: F811
    odd = csv("Aaa,Bbb,Ccc", *(",".join([x.split(",")[0], x.split(",")[2], x.split(",")[4]]) for x in GIDDH[1:]))
    i = send(client, two()[0], f("odd.csv", odd, "giddh")).json()["id"]
    d = client.get(f"/api/tds/{i}").json()
    assert d["status"] == "needs_columns"
    t = next(x for x in d["result"]["tables"] if x["file"] == "odd.csv")
    assert client.post(f"/api/tds/{i}/settings", json={"setup": {t["id"]: {"role": "tax_statement", "cols": {"party": 1, "user": 2, "tax": 3}}}}).status_code == 200
    d = client.get(f"/api/tds/{i}").json()
    assert d["status"] == "done" and d["result"]["report"]["differences"] == [] and d["result"]["report"]["no_user"] == ["CHARLIE TRADERS"]
