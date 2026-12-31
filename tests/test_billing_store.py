"""Billing data in DB Dash while everything else stays in the local file. DB Dash is pretend."""
import json
import re

import pytest

from app import store as S


class Dash:
    def __init__(self):
        self.rows, self.calls, self.down, self.loses = [{"rowid": f"r{i}", "name": None, "data": None} for i in range(3)], [], False, False      # DB Dash's own starter rows

    def req(self, me, method, table, params=None, body=None):
        assert table == "tblnew"                                                             # never one of the live app's tables
        self.calls.append(method)
        if self.down:
            raise S.StoreError("down")
        if method == "GET":
            rows = self.rows
            if params.get("filter"):
                rows = [r for r in rows if r["name"] == re.fullmatch("name='(.*)'", params["filter"]).group(1)]
            i = int(params.get("offset") or 0)
            return {"rows": [dict(r) for r in rows[i:i + 2]], "offset": str(i + 2) if i + 2 < len(rows) else None}
        rec = body["records"][0]
        if method == "POST":
            if not self.loses:
                self.rows.append({"rowid": f"r{len(self.rows)}", **rec})
            return [{"rowid": f"r{len(self.rows) - 1}"}]
        next(r for r in self.rows if f"rowid='{r['rowid']}'" == rec["where"]).update(rec["fields"])

    def docs(self):
        return {r["name"]: json.loads(r["data"]) for r in self.rows if r["name"]}


@pytest.fixture()
def dash(tmp_path, monkeypatch):
    monkeypatch.setenv("RECON_DATA_DIR", str(tmp_path))
    for k, v in {"STORAGE": "sqlite", "BILLING_STORAGE": "dbdash", "DBDASH_DB_ID": "d", "DBDASH_AUTH_KEY": "k", "DBDASH_TABLE_BILLING": "tblnew", "DBDASH_TABLE_USERS": "tbllive"}.items():
        monkeypatch.setenv(k, v)
    for k in ("DBDASH_TABLE_BILLING_CLIENTS", "DBDASH_TABLE_BILLING_LINKS"):
        monkeypatch.delenv(k, raising=False)
    old = S.SqliteStore()
    old.put("billing", "t1", {"id": "t1", "n": 1})
    old.put("billing", "billing-settings", {"a": "ü"})
    old.put("billing_clients", "c1", {"id": "c1"})
    old.put("users", "ann", {"id": "ann"})
    d = Dash()
    monkeypatch.setattr(S.DbDashStore, "_req", lambda me, *a, **k: d.req(me, *a, **k))
    S.reset_store()
    yield d
    S.reset_store()


def test_what_is_there_is_copied_once_and_only_billing(dash):
    s = S.get_store()
    assert dash.calls == [] and s.get("users", "ann") == {"id": "ann"} and dash.calls == []    # the ledger pages never wait for DB Dash
    assert s.get("billing", "t1") == {"id": "t1", "n": 1} and set(dash.docs()) == {"t1", "billing-settings", "c1"}
    s.put("billing", "t1", {"id": "t1", "n": 2})
    S.reset_store()
    assert S.get_store().get("billing", "t1")["n"] == 2 and dash.docs()["t1"]["n"] == 2       # the old copy did not come back
    assert len([r for r in dash.rows if r["name"]]) == 3 and S.SqliteStore().get("billing", "t1")["n"] == 1


def test_reading_is_kept_in_memory_and_changes_go_to_dbdash(dash):
    s = S.get_store()
    s.list("billing")
    dash.calls.clear()
    s.put("billing", "t2", {"id": "t2"})
    s.put("billing", "t2", {"id": "t2", "x": 1})
    assert dash.calls.count("POST") == 1 and dash.calls.count("PATCH") == 1 and dash.docs()["t2"] == {"id": "t2", "x": 1}
    dash.calls.clear()
    got = s.get("billing", "t2")
    got["x"] = 9                                                                              # a reader's own copy
    assert s.get("billing", "t2")["x"] == 1 and len(s.list("billing")) == 4 and dash.calls == []


def test_a_copy_that_did_not_arrive_is_not_believed(dash):
    dash.loses = True
    with pytest.raises(S.StoreError, match="did not keep 3"):
        S.get_store().get("billing", "t1")
    dash.loses = False
    assert S.get_store().get("billing", "t1")["n"] == 1 and len(dash.docs()) == 3


def test_dbdash_down_stops_billing_but_not_the_rest(dash):
    s = S.get_store()
    s.list("billing")
    dash.down = True
    with pytest.raises(S.StoreError):
        s.put("billing", "t1", {"id": "t1", "n": 5})
    s.put("users", "ann", {"id": "ann", "ok": 1})
    dash.down = False
    assert s.get("billing", "t1")["n"] == 1 and s.get("users", "ann")["ok"] == 1


def test_placeholders_change_nothing(dash, monkeypatch):
    monkeypatch.delenv("BILLING_STORAGE")
    S.reset_store()
    assert isinstance(S.get_store(), S.SqliteStore)


def test_a_row_deleted_in_dbdash_is_made_again(dash, monkeypatch):
    monkeypatch.setattr(S.BillingInDbDash, "FRESH", -1)
    s = S.get_store()
    s.list("billing")
    dash.rows[:] = [r for r in dash.rows if r["name"] != "t1"]
    assert s.get("billing", "t1") is None
    s.put("billing", "t1", {"id": "t1", "n": 7})
    assert dash.docs()["t1"]["n"] == 7


def test_the_page_says_when_the_database_is_away(dash, monkeypatch):
    import sys
    from fastapi.testclient import TestClient
    monkeypatch.setenv("AUTH_DISABLED", "1")
    monkeypatch.setenv("SECRET_KEY", "x")
    for m in [m for m in sys.modules if m.startswith("app.") and m != "app.store"][::-1]:
        parent, _, child = m.rpartition(".")
        if hasattr(sys.modules.get(parent), child):       # the package remembers its old modules too
            monkeypatch.delattr(sys.modules[parent], child)
        monkeypatch.delitem(sys.modules, m)
    import app
    monkeypatch.setitem(sys.modules, "app.store", S)      # other tests load the app anew; this one is about the store at hand
    monkeypatch.setattr(app, "store", S, raising=False)
    import app.main as main
    c = TestClient(main.app)
    assert c.get("/api/billing").status_code == 200
    S.get_store()._rows.clear()
    dash.down = True
    r = c.get("/api/billing")
    assert r.status_code == 503 and "cannot be reached" in r.json()["detail"] and c.get("/api/me").status_code == 200


def test_people_can_read_a_request_in_the_table(dash):
    from app.billing.table import COLUMNS
    for r in dash.rows:
        r.update(dict.fromkeys(COLUMNS))
    t = {"id": "t9", "kind": "billing_ticket", "status": "recorded", "customer": "Asha Test", "company": "Testcraft", "country": "India", "currency": "INR", "amount": 11800, "received_at": "2026-12-31T07:11:00.000Z",
         "link": "https://pay.example/1", "messages": [{"from": "sam@sales.example"}], "kyc": {"status": "received"}, "invoice": {"number": "261231-3", "url": "https://app.example/i.pdf"},
         "payment": {"amount": 11800, "gateway": "Razorpay", "reference": "pay_1", "received_on": "2026-12-31"}, "giddh": {"receipt": "RCPT-3"}, "history": [{"at": "2026-12-31T08:06:00", "by": "x", "what": "Receipt recorded"}],
         "drafts": [{"kind": "payment_link", "state": "sent", "sent_at": "2026-12-31T07:30:00", "to": "a@b.example"}, {"kind": "invoice", "state": "draft", "to": "no"}]}
    s = S.get_store()
    s.put("billing", "t9", t)
    row = lambda: next(r for r in dash.rows if r["name"] == "t9")
    assert {k: row()[k] for k in ("record", "status", "customer", "amount", "billed_by", "kyc", "received_on", "payment_link", "payment_link_sent_on", "payment_link_sent_to", "invoice_number", "invoice_link", "invoice_sent_on", "paid_through", "receipt_number")} == {
        "record": "Request", "status": "Recorded in Giddh", "customer": "Asha Test", "amount": "118.00", "billed_by": "Technology (India)", "kyc": "Received", "received_on": "2026-12-31 12:41", "payment_link": "https://pay.example/1",
        "payment_link_sent_on": "2026-12-31 13:00", "payment_link_sent_to": "a@b.example", "invoice_number": "261231-3", "invoice_link": "https://app.example/i.pdf", "invoice_sent_on": "", "paid_through": "Razorpay", "receipt_number": "RCPT-3"}
    s.put("billing", "t9", {**t, "payment": None, "status": "invoice_sent"})
    assert row()["paid_through"] == "" and row()["status"].startswith("Invoice sent") and s.get("billing", "t9")["payment"] is None
    assert next(r for r in dash.rows if r["name"] == "c1")["record"]                                   # copied rows have their columns too


def test_a_column_taken_out_of_the_table_is_no_error(dash):
    s = S.get_store()
    s.put("billing", "t1", {"id": "t1", "kind": "billing_ticket", "status": "new"})
    assert set(next(r for r in dash.rows if r["name"] == "t1")) == {"rowid", "name", "data"}
