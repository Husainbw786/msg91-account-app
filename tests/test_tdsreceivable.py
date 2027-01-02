"""The two uploads against the books in Giddh (recon/tdsbooks.py, app/tds_giddh.py). Every company, TAN and amount is made up, and so is Giddh."""
import datetime as dt
import importlib
import io
import json

import pytest
from openpyxl import Workbook, load_workbook

from app import tds_giddh
from recon import tdsbooks as T
from recon import tdsreceivable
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


BOOKED = [("30-06-2026", "Alpha Foods Pvt Ltd", "alpha_sms", 1000), ("30-06-2026", "Bravo Steel Ltd", "ops@bravo.test", 20005), ("31-10-2026", "Zulu Motors Ltd", "zulu", 75.5)]   # Bravo: a zero too many


class Giddh:
    """Giddh's API as documented, for one login. It refuses anything that is not a GET."""

    def __init__(self, booked=BOOKED, company="Acme Consulting LLP", accounts=(("tdsrec2627", "TDS RECEIVABLE 2026-27"), ("tdsrec2526", "TDS RECEIVABLE 2025-26")), opening=0.0, page=200):
        self.booked, self.company, self.accounts, self.opening, self.page, self.asked, self.lose = list(booked), company, accounts, opening, page, [], 0

    def __call__(self, conn, method, path, params=None, body=None):
        assert method == "GET" and body is None, "TDS must never change anything in Giddh"
        self.asked.append((path, dict(params or {})))
        if path == "/state-details":
            return {"companyUniqueName": "other1"}
        if path == "/company/other1":
            return {"uniqueName": "other1", "name": "Other Company", "userEntityRoles": [{"sharedWith": {"uniqueName": "someone@acme.test"}}]}
        if path == "/users/someone%40acme.test/v2/companies":
            return [{"uniqueName": "other1", "name": "Other Company"}, *([{"uniqueName": "acme9", "name": self.company}] if self.company else [])]
        if path == "/company/acme9/v3/account-search":
            return {"results": [{"type": "ACCOUNT", "uniqueName": u, "name": n, "parentGroups": []} for u, n in self.accounts] + [{"type": "ACCOUNT", "uniqueName": "tdspay", "name": "TDS payable", "parentGroups": []}]}
        a = "/company/acme9/accounts/tdsrec2627"
        rows = [{"particular": {"name": n, "uniqueName": u}, "amount": abs(v), "entryDate": d, "voucherNumber": "J-1"} for d, n, u, v in self.booked]
        if path == a + "/giddh-ledger":
            k, size = int(params["page"]), self.page
            part = lambda x: x[(k - 1) * size:k * size]  # noqa: E731
            dr, cr = [r for r, b in zip(rows, self.booked) if b[3] >= 0], [r for r, b in zip(rows, self.booked) if b[3] < 0]
            if self.lose:
                self.lose -= 1
                dr = dr[1:]
            return {"page": k, "totalPages": max(1, -(-max(len(dr), len(cr)) // size)), "debitTransactions": part(dr), "creditTransactions": part(cr)}
        if path == "/v2" + a + "/balance":
            dr, cr = sum(b[3] for b in self.booked if b[3] >= 0), -sum(b[3] for b in self.booked if b[3] < 0)
            total = self.opening + dr - cr
            return {"forwardedBalance": {"amount": abs(self.opening), "type": "DEBIT" if self.opening >= 0 else "CREDIT"}, "debitTotal": dr, "creditTotal": cr, "closingBalance": {"amount": abs(total), "type": "DEBIT" if total >= 0 else "CREDIT"}}
        raise AssertionError(path)


@pytest.fixture
def books(monkeypatch):
    def use(connected=True, **k):
        g = Giddh(**k)
        for reader in (tds_giddh, importlib.import_module("app.tds_giddh")):                 # the web tests load the app afresh
            monkeypatch.setattr(reader.giddh, "request", g)
            monkeypatch.setattr(reader, "_connections", lambda: ["ALL"] if connected else [])
        return g
    return use


def run(*a, **k):
    return json.loads(json.dumps(T.reconcile(two(*a, **k), {}, {}, None, tds_giddh.fetch)))


def test_equal_uploads_do_not_hide_what_is_not_booked(books):
    books()
    R = run()
    P, t = T.report(R), R["totals"]
    assert R["status"] == "done" and all(c["ok"] for c in R["checks"]) and R["cross"]["differ"] == 0                  # the two uploads agree
    assert (t["tax"], t["books"], P["difference"]) == (421075, 2108050, 421075 - 2108050)                              # and the books do not
    items = {x["key"]: (x["count"], x["amount"]) for x in P["items"]}
    assert items["excess"] == (1, 1800450) and items["not_booked"][0] == 3 and items["waiting"] == (1, 7550)
    assert {x["party"]: x["group"] for x in P["mismatches"]}["BRAVO STEEL LIMITED"] == "excess"


def test_sheet_has_booked_entries_then_marked_suggestions_in_the_giddh_layout(books):
    books()
    R = run()
    wb = load_workbook(io.BytesIO(T.workbook(R)))
    ws, day = wb["Ledger"], dt.datetime
    assert wb.sheetnames == ["Ledger", "Reconciliation"] and ws["A1"].value.startswith("\nACME CONSULTING LLP\n\n\nTDS RECEIVABLE 2026-27\nLedger Account\n\nApr 01 2026 to ")
    v = [[c.value for c in r] for r in ws.iter_rows(min_row=11, max_col=5)]
    assert v[:5] == [["Date", "Particulars", "Debit", "Credit", "Balance"], ["Opening Balance", None, "0.00 Dr.", None, None],
                     [day(2026, 6, 30), "Alpha Foods Pvt Ltd (alpha_sms)", 1000, None, "1000.00 Dr."], [day(2026, 6, 30), "Bravo Steel Ltd (ops@bravo.test)", 20005, None, "21005.00 Dr."],
                     [day(2026, 10, 31), "Zulu Motors Ltd (zulu)", 75.5, None, "21080.50 Dr."]]
    more = v[5:-5]
    assert more and all("[Suggested: " in r[1] for r in more) and [day(2026, 6, 30), f"BRAVO STEEL LIMITED (ops@bravo.test) {T.REVERSE}", None, 18004.5] in [r[:4] for r in more]
    assert [day(2026, 6, 30), f"CHARLIE TRADERS {T.NOT_BOOKED}", 300, None] in [r[:4] for r in more]
    dr, cr = sum(r[2] or 0 for r in v[2:-5]), sum(r[3] or 0 for r in v[2:-5])
    close = f"{R['totals']['adjusted'] / 100:,.2f} Dr."
    assert v[-5:] == [["Total", None, dr, cr, None], [None] * 5, ["Closing Balance", None, close, None, None], [None] * 5, ["Reckoning", None, round(dr + dr - cr, 2), round(dr + dr - cr, 2), None]]
    n = ws.max_row - 4
    assert {str(m) for m in ws.merged_cells.ranges} == {"A1:E9", "A10:E10", "A12:B12", "C12:E12", f"A{n}:B{n}", f"A{n + 1}:E{n + 1}", f"A{n + 2}:B{n + 2}", f"C{n + 2}:E{n + 2}", f"A{n + 3}:E{n + 3}", f"A{n + 4}:B{n + 4}"}
    assert [round(ws.column_dimensions[c].width, 2) for c in "ABCDE"] == [11.72, 29.3, 15.62, 15.62, 15.62]
    look = lambda r: (bool(ws[r].font.b), ws[r].number_format, ws[r].alignment.horizontal, bool(ws[r].alignment.wrap_text))  # noqa: E731
    assert (look("A1"), look("A11"), look("A12"), look("A13"), look("B13"), look("C13")) == (
        (False, "@", None, True), (True, "General", None, False), (True, "General", "right", False), (False, "dd-mm-yyyy", None, False), (False, "General", None, True), (False, "General", None, False))
    m = ws.page_margins
    assert (m.left, m.right, m.top, m.bottom, m.header, m.footer) == (0.7, 0.7, 0.75, 0.75, 0.3, 0.3)
    flat = [r for r in wb["Reconciliation"].iter_rows(values_only=True)]
    assert ("Difference", None, None, 4210.75 - 21080.5) in [(r[0], r[1] or None, r[2] or None, r[3]) for r in flat]


def test_everything_booked_right_is_the_only_way_to_zero(books):
    books(booked=[("30-06-2026", "Bravo Steel Ltd", "ops@bravo.test", 2000.5), ("30-06-2026", "Charlie Traders", "charlie", 300), ("30-06-2026", "Echo Media Pvt Ltd", "echo", 700),
                  ("30-06-2026", "Alpha Foods Pvt Ltd", "alpha_sms", 1250.25), ("30-06-2026", "Delta Labs LLP", "delta", -40)])
    R = run()
    assert T.report(R)["difference"] == 0 and R["suggested"] == [] and R["totals"]["adjusted"] == 421075 and T.report(R)["mismatches"] == []


def test_opening_balance_credits_and_pages_are_all_read(books):
    g = books(booked=[*BOOKED, ("30-09-2026", "Alpha Foods Pvt Ltd", "alpha_sms", -25.25), *[("31-07-2026", f"Party {i} Ltd", f"p{i}", 1.1) for i in range(25)]], opening=-500.0, page=4)
    b = tds_giddh.fetch("ACME CONSULTING LLP", "2026-27")
    assert (b["opening"], b["debit"], b["credit"], b["closing"], len(b["entries"])) == (-50000, 2110800, 2525, 2058275, 29)
    assert [p["page"] for path, p in g.asked if path.endswith("giddh-ledger")] == list(range(1, 8)) and b["from"] == "2026-04-01"
    R = run()
    assert R["totals"]["books"] == 2058275 and all(c["ok"] for c in R["checks"])


def test_entries_that_do_not_reach_giddhs_own_balance_are_refused(books):
    books().lose = 1
    assert tds_giddh.fetch("ACME CONSULTING LLP", "2026-27")["closing"] == 2108050                                      # posted in between: read once more
    books().lose = 9
    with pytest.raises(tds_giddh.NoBooks, match="do not add up to its closing balance"):
        tds_giddh.fetch("ACME CONSULTING LLP", "2026-27")


def test_the_company_and_account_are_never_guessed(books):
    for k, text in (({"company": None}, "is for ACME CONSULTING LLP, but the connected Giddh login cannot open that company. It can open: Other Company"),
                    ({"company": "Acme Consulting Private Limited"}, "cannot open that company"),                       # another legal form
                    ({"accounts": (("x", "TDS RECEIVABLE 2025-26"),)}, "no TDS receivable account for 2026-27. It has: TDS RECEIVABLE 2025-26"),
                    ({"accounts": ()}, "no TDS receivable account for 2026-27."),
                    ({"accounts": (("x", "TDS RECEIVABLE 2026-27"), ("y", "TDS Receivable FY 26-27 (old)"))}, "more than one TDS receivable account")):
        books(**k)
        with pytest.raises(tds_giddh.NoBooks) as e:
            run()
        assert text in str(e.value)
    books(booked=[])
    with pytest.raises(UnreadableFile, match="has no entries from 2026-04-01"):
        run()
    with pytest.raises(tds_giddh.NoBooks, match="Name of Assessee"):
        tds_giddh.fetch("", "2026-27")
    books(connected=False)
    with pytest.raises(tds_giddh.NoBooks, match="Giddh is not connected"):
        run()


def test_swapped_files(books):
    books()
    a, b = two()
    with pytest.raises(UnreadableFile, match="look swapped"):
        T.reconcile([{**a, "role": "giddh"}, {**b, "role": "gov"}], {}, {}, None, tds_giddh.fetch)


# ------------------------------------------------------------------------------------------------ through the API
def send(client, *fs):  # noqa: F811
    return client.post("/api/tds", data={"meta": json.dumps({"roles": [x["role"] for x in fs]})}, files=[("files", (x["name"], x["data"])) for x in fs])


def test_api_two_files_against_the_books(client, books):  # noqa: F811
    books()
    i = send(client, *two()).json()["id"]
    d = client.get(f"/api/tds/{i}").json()
    P = d["result"]["report"]
    assert d["status"] == "done" and d["result"]["kind"] == "books" and d["summary"]["tax"] == 421075 and d["summary"]["books"] == 2108050 and P["difference"] == -1686975
    assert P["books"]["account"] == "TDS RECEIVABLE 2026-27" and P["books"]["entries"] == 3 and P["sheet"][-1]["balance"] == T.side(P["closing"])
    r = client.get(f"/api/tds/{i}/report.xlsx")
    assert r.status_code == 200 and 'filename="TDS_Receivable_2026-27.xlsx"' in r.headers["content-disposition"]
    ws = load_workbook(io.BytesIO(r.content))["Ledger"]
    assert [ws.cell(n, 2).value for n in range(13, 13 + len(P["sheet"]))] == [e["particulars"] for e in P["sheet"]]


def test_api_without_giddh_gives_the_reason_and_can_be_tried_again(client, books):  # noqa: F811
    books(connected=False)
    i = send(client, *two()).json()["id"]
    d = client.get(f"/api/tds/{i}").json()
    assert d["status"] == "failed" and d["retry"] and "Giddh is not connected" in d["error"] and d["result"] is None and d["summary"] is None
    books()
    assert client.post(f"/api/tds/{i}/settings", json={}).status_code == 200
    d = client.get(f"/api/tds/{i}").json()
    assert d["status"] == "done" and not d["retry"] and d["error"] is None and d["summary"]["books"] == 2108050


def test_api_a_decision_is_applied_and_the_books_are_read_again(client, books):  # noqa: F811
    books(booked=[*BOOKED, ("31-10-2026", "Echo Media Pvt Ltd", "echo", 700)])
    i = send(client, *two()).json()["id"]
    T1 = client.get(f"/api/tds/{i}").json()["result"]["reviews"]["timing"]
    assert [(t["deductor"], t["decision"]) for t in T1] == [("ECHO MEDIA PRIVATE LIMITED", "")]
    assert client.post(f"/api/tds/{i}/decisions", json={"timing": {T1[0]["key"]: "includes"}}).status_code == 200
    d = client.get(f"/api/tds/{i}").json()
    assert d["status"] == "done" and d["result"]["reviews"]["timing"][0]["decision"] == "includes" and d["summary"]["to_confirm"] == 0


def test_api_a_result_of_only_the_two_uploads_still_opens_and_can_be_reconciled(client, books):  # noqa: F811
    old = {"kind": "receivable", "status": "done", "tables": [], "head": {"company": "ACME CONSULTING LLP", "year": "2026-27", "from": "2026-04-01", "to": "2026-06-30"}, "differences": [], "flags": [], "checks": [], "nil": [], "no_user": [],
           "groups": {k: {"count": 0, "gov": 0, "giddh": 0} for k in tdsreceivable.LABELS}, "entries": [{"date": "2026-06-30", "particulars": "CHARLIE TRADERS", "party": "CHARLIE TRADERS", "tan": "", "user": "", "debit": 30000, "credit": 0, "balance": 30000}],
           "totals": {"gov": 30000, "giddh": 30000, "difference": 0, "gov_parties": 1, "giddh_parties": 1, "differ": 0, "debit": 30000, "credit": 0, "closing": 30000}}
    tds = importlib.import_module("app.tds")
    doc = tds.create("Q1", "admin", [(x["data"], {"name": x["name"], "ext": x["name"][-4:], "role": x["role"], "url": None}) for x in two()], {})
    tds.put_json(f"tds/{doc['id']}/result.json", old)
    tds.update(doc["id"], status="done", has_result=True, summary={"tax": 30000, "giddh": 30000, "final": 30000, "difference": 0, "checks_ok": True, "sheets_differ": 0, "to_confirm": 0})
    d = client.get(f"/api/tds/{doc['id']}").json()
    assert d["result"]["kind"] == "receivable" and d["result"]["report"]["entries"][0]["balance"] == "300.00 Dr."
    ws = load_workbook(io.BytesIO(client.get(f"/api/tds/{doc['id']}/report.xlsx").content)).active
    assert ws["C15"].value is None and ws["C16"].value == "300.00 Dr."
    books()
    client.post(f"/api/tds/{doc['id']}/settings", json={})
    assert client.get(f"/api/tds/{doc['id']}").json()["result"]["kind"] == "books"


def test_api_needs_exactly_the_two_files(client):  # noqa: F811
    gov, work = two()
    book = f("ledger.csv", b"Date,Particulars,Debit\n30-06-2026,Alpha,5\n", "books")
    for fs, text in (((gov,), "Add the Giddh TDS working sheet."), ((work,), "Add the Government 26AS."), ((gov, work, book), "Only two files are needed"), ((gov, {**gov, "role": "giddh"}), "The same file is in two fields")):
        r = send(client, *fs)
        assert r.status_code == 400 and text in r.json()["detail"], r.text


def test_api_choosing_the_columns_of_a_sheet(client, books):  # noqa: F811
    books()
    odd = csv("Aaa,Bbb,Ccc", *(",".join([x.split(",")[0], x.split(",")[2], x.split(",")[4]]) for x in GIDDH[1:]))
    i = send(client, two()[0], f("odd.csv", odd, "giddh")).json()["id"]
    d = client.get(f"/api/tds/{i}").json()
    assert d["status"] == "needs_columns" and d["result"]["missing"] == ["any TDS amounts in the Giddh TDS working sheet (odd.csv)"]
    t = next(x for x in d["result"]["tables"] if x["file"] == "odd.csv")
    client.post(f"/api/tds/{i}/settings", json={"setup": {t["id"]: {"role": "tax_statement", "cols": {"party": 1, "user": 2, "tax": 3}}}})
    assert client.get(f"/api/tds/{i}").json()["status"] == "done"


# ------------------------------------------------------------------------------------------------ ways into Giddh
@pytest.fixture
def key(monkeypatch):
    """TDS with a key of its own: a made-up api.giddh.com behind it, and Billing's connection must not be touched."""
    g, seen = Giddh(), []

    def answer(request):
        import httpx
        seen.append(request)
        if request.headers["auth-key"] != "k3y":
            return httpx.Response(401, json={"status": "error", "message": "Provided auth key is not valid", "code": "INVALID_AUTH_KEY"})
        return httpx.Response(200, json={"status": "success", "body": g("TDS", request.method, request.url.raw_path.decode().split("?")[0], dict(request.url.params))})

    import httpx
    real = httpx.Client
    monkeypatch.setattr(tds_giddh.httpx, "Client", lambda **k: real(transport=httpx.MockTransport(answer), **k))
    monkeypatch.setattr(tds_giddh.giddh, "request", lambda *a, **k: pytest.fail("Billing's connection was used"))
    monkeypatch.setenv("GIDDH_AUTH_KEY_TDS", " k3y ")
    return seen


def test_a_key_of_its_own_goes_straight_to_giddh_and_only_reads(key, monkeypatch):
    R = run()
    assert R["totals"]["books"] == 2108050 and all(c["ok"] for c in R["checks"])
    assert {(r.method, r.url.host, r.url.scheme) for r in key} == {("GET", "api.giddh.com", "https")} and not any("k3y" in str(r.url) for r in key)
    assert "k3y" not in json.dumps(R)
    monkeypatch.setenv("GIDDH_AUTH_KEY_TDS", "old")
    with pytest.raises(tds_giddh.NoBooks, match="the key in GIDDH_AUTH_KEY_TDS is not valid") as e:
        run()
    assert "old" not in str(e.value)


def test_a_refusal_behind_the_mcp_server_is_explained(books, monkeypatch):
    books()
    said = "Giddh's MCP server: Error: this tool's API refused the request as unauthorized (https://flow.example/func/x?mode=read reported 401). The user is signed in and their sign-in is still valid, so signing in again"

    def refuse(*a, **k):
        raise tds_giddh.giddh.Refused(said)
    monkeypatch.setattr(tds_giddh.giddh, "request", refuse)
    with pytest.raises(tds_giddh.NoBooks, match="This is on Giddh's side") as e:
        run()
    assert "flow.example" not in str(e.value)


def test_the_company_list_is_asked_for_the_right_user(books):
    g = books()
    plain = g.__call__

    def shared(conn, method, path, params=None, body=None):
        if path == "/users/first%40acme.test/v2/companies":
            raise tds_giddh.giddh.Refused("no permission (401)", 401)
        got = plain(conn, method, path, params, body)
        if path == "/company/other1":
            got = {**got, "userEntityRoles": [{"sharedWith": {"uniqueName": "first@acme.test"}}, *got["userEntityRoles"]]}
        return got
    tds_giddh.giddh.request = shared                                # the fixture puts the real one back
    assert tds_giddh.fetch("ACME CONSULTING LLP", "2026-27")["closing"] == 2108050
