"""Clients and their KYC, documents arriving by email, and the table of payment links. All made up."""
import pytest

from app.billing import clients
from tests.test_billing import LINK, MAIL, again, client, details, do, first, gmail, paid, send, tickets  # noqa: F401


def paste(c, text):
    return c.get("/api/billing/tickets/" + c.post("/api/billing/tickets", json={"text": text}).json()["id"]).json()


A = {"company": "Acme Pvt. Ltd.", "country": "India", "email": "a@acme.example", "gstin": ""}


@pytest.mark.parametrize("change,same", [
    ({}, True), ({"email": "other@acme.example"}, True), ({"company": "ACME Private Limited", "email": ""}, True), ({"company": "", "country": ""}, True),
    ({"company": "Other Co"}, False), ({"country": "Germany", "email": "x@acme.example"}, False), ({"company": "", "email": "b@b.example"}, False)])
def test_who_is_the_same_client(change, same):
    assert clients.same(A, A | change) is same


def test_a_gstin_decides():
    a = A | {"gstin": "29ABCDE1234F1Z5"}
    assert clients.same(a, {"gstin": "29ABCDE1234F1Z5", "company": "New Name"}) and not clients.same(a, A | {"gstin": "27ABCDE1234F1Z5"})


def test_kyc_is_asked_for_once(client, gmail):  # noqa: F811
    t = first(client, gmail)                                                            # KYC received here
    b = paste(client, MAIL + "\nsecond order")
    assert b["client_id"] == t["client_id"] and b["kyc"]["status"] == "received" and [p["code"] for p in b["problems"]] == ["duplicate"]
    other = paste(client, MAIL.replace("Nordlicht Test GmbH", "Someone Else AG").replace("maya@nordlicht.example", "x@else.example"))
    assert other["client_id"] != t["client_id"] and other["kyc"]["status"] == "missing"


def test_continuing_without_kyc_counts_for_one_request_only(client, gmail):  # noqa: F811
    do(client, first(client, gmail, kyc=False), "/kyc", status="waived")
    b = paste(client, MAIL + "\nsecond order")
    assert b["kyc"]["status"] == "missing"
    do(client, b, "/kyc", status="received")
    assert [t["kyc"]["status"] for t in tickets(client) if t["id"] != b["id"]] == ["waived"]


def test_kyc_on_the_clients_page_reaches_open_requests(client, gmail):  # noqa: F811
    t = first(client, gmail, kyc=False)
    c = client.post(f"/api/billing/clients/{t['client_id']}/kyc", json={"status": "received"}).json()
    assert c["kyc"]["by"] == "dev" and c["tickets"][0]["problems"] == []
    client.post(f"/api/billing/clients/{t['client_id']}/kyc", json={"status": "missing"})
    assert tickets(client)[0]["kyc"]["status"] == "missing"
    assert client.get("/api/billing/clients/none").status_code == 404 and client.post("/api/billing/clients/none/kyc", json={"status": "received"}).status_code == 404


def test_correcting_a_request_to_another_client_drops_the_first_ones_kyc(client, gmail):  # noqa: F811
    t = first(client, gmail)
    t2 = do(client, t, "", method="put", **details(t, company="Quite Different BV", email="q@different.example"))
    assert t2["client_id"] != t["client_id"] and t2["kyc"]["status"] == "missing"
    assert do(client, t, "", method="put", **details(t))["kyc"]["status"] == "received"
    assert do(client, t, "", method="put", **details(t, company="", email=""))["client_id"] is None       # a name alone is nobody in particular


def test_the_clients_list(client, gmail):  # noqa: F811
    paid(client, first(client, gmail))
    paste(client, MAIL + "\nsecond order")
    r = client.get("/api/billing/clients").json()
    assert len(r) == 1 and (r[0]["requests"], r[0]["open"], r[0]["received"], r[0]["country"]) == (2, 1, ["USD 150.00"], "Germany")
    assert len(client.get(f"/api/billing/clients/{r[0]['id']}").json()["tickets"]) == 2


def test_the_kyc_email_is_personal_and_fits_the_country(client, gmail):  # noqa: F811
    t = first(client, gmail, kyc=False)
    d = do(client, t, "/drafts", kind="kyc_request", to_customer=True)["drafts"][0]
    assert d["to"] == "maya@nordlicht.example" and d["body"].startswith("Hi Maya Fischer,") and "of Nordlicht Test GmbH" in d["body"] and "PAN" not in d["body"]
    t = do(client, t, "", method="put", **details(t, country="India"))
    assert "PAN card" in do(client, t, "/drafts", kind="kyc_request")["drafts"][0]["body"]


@pytest.mark.parametrize("thread", ["t-m1", "a-new-conversation"])
def test_documents_arriving_are_pointed_out_but_not_accepted(client, gmail, thread):  # noqa: F811
    t = first(client, gmail, kyc=False)
    mail = dict(sender="Maya <maya@nordlicht.example>", subject="Documents", thread=thread)
    if thread == "t-m1":
        gmail.add("accounts", "early", "logo", date="2026-12-20T11:00:00.000Z", attachmentCount=1, **mail)
        again(client)
        assert not tickets(client)[0]["kyc_docs"]                                       # nobody had asked yet
    assert not t["kyc_asked"] and send(client, t, "kyc_request")["kyc_asked"]
    gmail.add("accounts", "plain", "Will do", date="2026-12-21T10:00:00.000Z", **(mail | {"thread": "t-m1"}))
    again(client)
    assert not tickets(client)[0]["kyc_docs"]
    gmail.add("accounts", "docs", "Here they are", date="2026-12-22T10:00:00.000Z", attachmentCount=2, **mail)
    again(client)
    t = client.get(f"/api/billing/tickets/{tickets(client)[0]['id']}").json()
    assert len(tickets(client)) == 1 and t["kyc_docs"] and t["messages"][-1]["files"] == 2 and t["kyc"]["status"] == "missing"
    assert "Documents have arrived" in t["problems"][0]["text"]
    do(client, t, "/drafts", 409, kind="payment_link")
    t = do(client, t, "/kyc", status="received")
    assert not t["kyc_docs"] and t["problems"] == []


def test_payment_links_have_their_own_table(client):  # noqa: F811
    store = client.tickets.get_store()
    x = {"entity": "INTL", "currency": "USD", "amount": 10000, "url": "https://pay.example/100"}
    assert [r["url"] for r in store.list("billing_links")] == [LINK] and "links" not in store.get("billing", "billing-settings")
    client.tickets.save_settings({"links": [x]})
    assert client.tickets.links() == [x] and len(store.list("billing_links")) == 2      # the removed one stays, marked
    client.tickets.save_settings({"links": [x | {"url": "https://pay.example/new"}]})
    assert [r["url"] for r in client.tickets.links()] == ["https://pay.example/new"]


def test_dbdash_tables(monkeypatch):
    from app.store import DbDashStore
    for k in ("DB_ID", "AUTH_KEY", "TABLE_USERS", "TABLE_RUNS", "TABLE_FILES", "TABLE_PROFILES", "TABLE_BILLING"):
        monkeypatch.setenv("DBDASH_" + k, k.lower())
    monkeypatch.delenv("DBDASH_TABLE_BILLING_CLIENTS", raising=False)
    monkeypatch.setenv("DBDASH_TABLE_BILLING_LINKS", "links")
    s = DbDashStore()
    assert (s.tables["billing_clients"], s.tables["billing_links"]) == ("table_billing", "links")
