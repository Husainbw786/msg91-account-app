"""Invoices and receipts in Giddh, the invoice email after the payment, and automatic reminders. Giddh and Gmail are pretend."""
import datetime as dt
import sys

import httpx
import pytest

from tests.fake_giddh import pdf
from tests.test_billing import D, INDIA, MAIL, details, do, first, fresh, gmail, make_first, paid, send, tickets  # noqa: F401


@pytest.fixture()
def client(tmp_path, monkeypatch, gmail):  # noqa: F811
    c = fresh(tmp_path, monkeypatch)
    monkeypatch.setenv("GIDDH_AUTH_KEY", "test-key")
    monkeypatch.delitem(sys.modules, "tests.fake_giddh", raising=False)
    from tests.fake_giddh import LINKS, FakeGiddh
    c.giddh, c.books, c.reminders = sys.modules["app.billing.giddh"], sys.modules["app.billing.books"], sys.modules["app.billing.reminders"]
    c.fake = FakeGiddh()
    monkeypatch.setattr(c.giddh, "request", c.fake.request)
    ents = {k: {**v, "giddh": LINKS[k]} for k, v in c.tickets.settings()["entities"].items()}
    c.tickets.save_settings({"entities": ents, "links": [{"entity": "INTL", "currency": "USD", "amount": 15000, "url": "https://pay.example/150"}], "start_from": D("2026-12-01")[:10]})
    c.tickets.change_state(lambda s: s["mailboxes"].append({"email": "accounts@co.example", "script_id": "accounts", "auth_id": "x"}))
    return c


def voucher(c):
    assert len(c.fake.vouchers) == 1
    return next(iter(c.fake.vouchers.values()))


def test_confirming_the_payment_makes_the_invoice_and_the_receipt_and_drafts_the_email(client, gmail):  # noqa: F811
    t = send(client, first(client, gmail), "payment_link")
    assert t["giddh_ready"]
    t = paid(client, t, giddh=True)
    v, day = voucher(client), dt.date.fromisoformat(D("2026-12-21")[:10]).strftime("%d-%m-%Y")
    assert (t["status"], t["invoice"]["number"], t["invoice"]["url"], t["giddh"]["state"]) == ("recorded", "USD-1", "https://giddh.example/demo-usd/v1", "done")
    assert (v["status"], v["into"], v["paid_on"], v["date"]) == ("PAID", "stripe", day, day)
    d = next(d for d in t["drafts"] if d["state"] == "draft")
    assert d["kind"] == "invoice" and "USD-1" in d["body"] and v["viewInvoiceLink"] in d["body"] and "received the payment" in d["body"] and not t["invoice_emailed"]
    t = do(client, t, f"/drafts/{d['id']}/send", **{k: d[k] for k in ("to", "cc", "body")})
    assert t["invoice_emailed"] and t["status"] == "recorded" and "USD-1" in gmail.sent[-1][1]["messageBody"]


@pytest.mark.parametrize("country,currency,company", [("Germany", "$", "demo-usd"), ("UK", "GBP ", "demo-uk"), ("Dubai", "AED ", "demo-uae")])
def test_each_country_goes_to_its_own_giddh_company(client, gmail, country, currency, company):  # noqa: F811
    t = first(client, gmail, MAIL.replace("Germany", country).replace("$", currency))
    paid(client, t, giddh=True)
    assert list(client.fake.vouchers) == [(company, "v1")] and voucher(client)["sent"]["entries"][0]["taxes"] == []


def test_india_has_gst_inside_the_amount_and_the_state_from_the_gstin(client, gmail):  # noqa: F811
    t = first(client, gmail, INDIA)
    assert t["state"] == "Karnataka"
    t = paid(client, t, amount="118000.50", gateway="Razorpay", giddh=True)
    v = voucher(client)
    e, party = v["sent"]["entries"][0], v["sent"]["account"]["billingDetails"]
    assert t["status"] == "recorded" and v["grandTotal"]["amountForAccount"] == 118000.5 and e["transactions"][0]["amount"]["amountForAccount"] == 100000.42
    assert e["taxes"][0]["uniqueName"] == "gst18" and (party["stateCode"], party["gstNumber"]) == ("KA", "29ABCDE1234F1Z5") and v["into"] == "razorpay"


def test_india_without_a_state_waits_for_it(client, gmail):  # noqa: F811
    t = first(client, gmail, INDIA.replace("GSTIN: 29ABCDE1234F1Z5\n", ""))
    r = paid(client, t, amount="118000.50", gateway="Razorpay", giddh=True)
    assert r["status"] == "paid" and "state" in r["giddh"]["error"] and client.fake.calls == []


def test_the_same_customer_keeps_one_account(client, gmail):  # noqa: F811
    paid(client, first(client, gmail), giddh=True)
    b = {"id": client.post("/api/billing/tickets", json={"text": MAIL + "\nsecond order"}).json()["id"]}
    do(client, b, "/separate")
    paid(client, b, giddh=True)
    assert len(client.fake.customers) == 1 and len(client.fake.vouchers) == 2


def test_invoice_first_then_payment_makes_one_invoice(client, gmail):  # noqa: F811
    t = make_first(client, first(client, gmail))
    assert t["invoice"]["number"] == "USD-1" and t["status"] == "new" and voucher(client)["status"] == "UNPAID"
    do(client, t, "/giddh/invoice", 409)
    do(client, t, "", 409, method="put", **details(t, amount="10"))
    do(client, t, "/invoice", 409, number="OTHER")
    t = send(client, t, "invoice")
    assert t["status"] == "invoice_sent"
    t = paid(client, t, giddh=True)
    assert t["status"] == "recorded" and voucher(client)["status"] == "PAID" and client.fake.calls == ["customer", "invoice", "pay"]
    assert not [d for d in t["drafts"] if d["state"] == "draft"]                       # it already has its invoice


def test_no_clear_answer_never_makes_a_second_invoice(client, gmail):  # noqa: F811
    client.fake.fail = {("invoice", "after"): client.giddh.Unclear("timeout")}
    t = paid(client, first(client, gmail), giddh=True)
    assert t["status"] == "paid" and t["giddh"]["state"] == "unclear"
    client.fake.fail = {}
    do(client, t, "/giddh/record", 409)
    t = do(client, t, "/giddh/recheck")
    assert t["invoice"]["number"] == "USD-1" and t["giddh"]["state"] == "invoiced"       # it had been made: taken over
    assert do(client, t, "/giddh/record")["status"] == "recorded" and client.fake.made("invoice") == ["invoice"]


def test_an_invoice_that_was_not_made_can_be_made_after_checking(client, gmail):  # noqa: F811
    client.fake.fail = {"invoice": client.giddh.Unclear("timeout")}
    t = paid(client, first(client, gmail), giddh=True)
    client.fake.fail = {}
    t = do(client, t, "/giddh/recheck")
    assert not t["giddh"]["state"] and not t["invoice"]["number"]
    assert do(client, t, "/giddh/record")["status"] == "recorded" and len(client.fake.vouchers) == 1


def test_an_unclear_receipt_is_checked_and_not_paid_twice(client, gmail):  # noqa: F811
    client.fake.fail = {("pay", "after"): client.giddh.Unclear("timeout")}
    t = paid(client, first(client, gmail), giddh=True)
    assert t["giddh"]["state"] == "unclear" and t["status"] == "paid"
    client.fake.fail = {}
    assert do(client, t, "/giddh/recheck")["status"] == "recorded" and client.fake.made("pay") == ["pay"]


def test_a_refusal_says_why_and_can_be_tried_again(client, gmail):  # noqa: F811
    client.fake.fail = {"invoice": client.giddh.Refused("You have exhausted your voucher limit.", 406)}
    t = paid(client, first(client, gmail), giddh=True)
    assert t["status"] == "paid" and t["giddh"]["state"] == "failed" and "voucher limit" in t["giddh"]["error"]
    client.fake.fail = {}
    assert do(client, t, "/giddh/record")["status"] == "recorded"


def test_a_wrong_total_stops_before_the_receipt(client, gmail):  # noqa: F811
    client.fake.ignore_tax = True
    t = paid(client, first(client, gmail, INDIA), amount="118000.50", gateway="Razorpay", giddh=True)
    assert t["status"] == "paid" and t["giddh"]["state"] == "wrong" and "INR 1,00,000.42" in t["giddh"]["error"] and client.fake.made("pay") == []
    voucher(client).update(grandTotal={"amountForAccount": 118000.5}, balanceTotal={"amountForAccount": 118000.5})                    # corrected in Giddh
    assert do(client, t, "/giddh/recheck")["giddh"]["state"] == "invoiced"
    assert do(client, t, "/giddh/record")["status"] == "recorded"


def test_a_stopped_server_leaves_an_unclear_step(client, gmail):  # noqa: F811
    t = first(client, gmail)
    old = (client.tickets.now() - dt.timedelta(minutes=11)).isoformat()
    client.tickets.change(t["id"], lambda x: x.update(giddh={"state": "working", "step": "invoice", "at": old, "account": "a", "date": "2026-12-21"}), "dev")
    assert client.get(f"/api/billing/tickets/{t['id']}").json()["giddh"]["state"] == "unclear"
    do(client, t, "/giddh/invoice", 409)
    client.tickets.change(t["id"], lambda x: x["giddh"].update(at=client.tickets.now().isoformat()), "dev")       # it stopped a moment ago
    do(client, t, "/giddh/invoice", 409)
    assert client.fake.calls == []


def test_what_only_a_person_can_book(client, gmail):  # noqa: F811
    t = first(client, gmail)
    r = paid(client, t, amount="140", confirm=True, giddh=True)
    assert "different" in r["giddh"]["error"] and client.fake.calls == []
    do(client, t, "/undo")
    assert "No Giddh account" in paid(client, t, gateway="Other", giddh=True)["giddh"]["error"]
    do(client, t, "/undo")
    do(client, t, "/invoice", number="HAND-1")
    assert "by hand" in paid(client, t, giddh=True)["giddh"]["error"] and client.fake.calls == []
    assert do(client, t, "/invoice", number="HAND-1", url="https://giddh.example/h", recorded=True)["status"] == "recorded"
    assert "HAND-1" in send(client, t, "invoice")["drafts"][-1]["body"]


def test_undone_and_recorded_again_pays_once(client, gmail):  # noqa: F811
    t = paid(client, first(client, gmail), giddh=True)
    do(client, t, "/undo")
    assert do(client, t, "/giddh/record")["status"] == "recorded" and client.fake.calls == ["customer", "invoice", "pay"]


def test_settings_check_the_company_in_giddh(client):
    s = client.get("/api/billing/settings").json()
    assert "test-key" not in str(s) and s["companies"]["IN"]["connected"] is True
    c = client.get("/api/billing/giddh/IN", params={"company": "demo-in"}).json()
    assert (c["name"], c["currency"], [x["unique"] for x in c["income"]], c["taxes"][0]["rate"]) == ("Demo India", "INR", ["blog-inclusion"], 18)
    assert {x["unique"] for x in c["money"]} == {"stripe", "razorpay", "paypal", "bank"}
    assert client.get("/api/billing/giddh/IN", params={"company": "nope"}).status_code == 400

    def put(k, company, **more):
        return client.put(f"/api/billing/companies/{k}", json={"name": k, "giddh": {**{x: v for x, v in s["companies"][k]["giddh"].items() if x != "currency"}, "company": company}, **more})
    assert put("UK", "demo-uk").status_code == 200 and client.tickets.settings()["entities"]["UK"]["giddh"]["currency"] == "GBP"
    assert put("INTL", "").status_code == 200
    assert "keeps its books in USD" in put("IN", "demo-usd", currency="INR").json()["detail"]
    assert "Giddh company of" in put("UK", "demo-uae").json()["detail"]
    assert put("UK", "nope").status_code == 400
    assert put("UK", "").status_code == 200 and client.tickets.settings()["entities"]["UK"]["giddh"] == {}


def test_without_a_key_everything_still_works_by_hand(client, gmail, monkeypatch):  # noqa: F811
    monkeypatch.delenv("GIDDH_AUTH_KEY")
    t = first(client, gmail)
    assert not t["giddh_ready"] and paid(client, t)["status"] == "paid"
    do(client, t, "/giddh/record", 409)
    monkeypatch.setenv("GIDDH_AUTH_KEY_INTL", "only-usd")
    assert client.get(f"/api/billing/tickets/{t['id']}").json()["giddh_ready"]


@pytest.mark.parametrize("answer,method,error", [
    ((200, {"status": "success", "body": 1}), "POST", None), ((406, {"status": "error", "message": "no"}), "POST", "Refused"), ((401, {}), "GET", "Refused"),
    ((200, {"status": "error", "message": "no"}), "POST", "Refused"), ((500, {}), "POST", "Unclear"), ((500, {}), "GET", "Refused"), ((408, {}), "POST", "Unclear"),
    ((200, "<html>"), "POST", "Unclear"), (httpx.ReadTimeout("slow"), "POST", "Unclear"), (httpx.ConnectError("down"), "POST", "Refused")])
def test_what_an_answer_from_giddh_means(monkeypatch, answer, method, error):
    from app.billing import giddh
    monkeypatch.setenv("GIDDH_AUTH_KEY", "k")
    seen, real = [], httpx.Client

    def reply(req):
        seen.append(req)
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(answer[0], json=answer[1]) if isinstance(answer[1], dict) else httpx.Response(answer[0], text=answer[1])
    monkeypatch.setattr(giddh.httpx, "Client", lambda **k: real(transport=httpx.MockTransport(reply), **k))
    if error:
        with pytest.raises(getattr(giddh, error)):
            giddh.request("IN", method, "/company/x")
    else:
        assert giddh.request("IN", method, "/company/x") == 1
    assert seen[0].headers["auth-key"] == "k" and seen[0].url.host == "api.giddh.com"


# ------------------------------------------------------------------------ automatic reminders
NOON = dt.datetime(2026, 12, 30, 12)                                                    # a Wednesday


def waiting(c, gmail):  # noqa: F811
    t = send(c, make_first(c, first(c, gmail)), "invoice")
    age(c, t, "invoice", 5)
    return t


def age(c, t, kind, days):
    when = (c.tickets.now() - dt.timedelta(days=days)).isoformat()
    c.tickets.change(t["id"], lambda x: [d.update(sent_at=when) for d in x["drafts"] if d["kind"] == kind] and None, "dev")


def test_reminders_go_to_the_customer_and_the_salesperson(client, gmail):  # noqa: F811
    t = waiting(client, gmail)
    run = lambda now=NOON: client.reminders.run(lambda: False, now)
    assert run() == 0                                                                   # off until someone turns them on
    client.tickets.save_settings({"auto_reminders": True})
    assert run(NOON.replace(hour=9)) == run(NOON.replace(day=27)) == 0                  # early; Sunday
    assert run() == 1
    m = gmail.sent[-1][1]
    assert m["to"] == "maya@nordlicht.example" and "sam@sales.example" in m["cc"] and "still unpaid" in m["messageBody"] and "USD-1" in m["messageBody"]
    assert run() == 0
    for _ in range(4):
        age(client, t, "reminder", 3)
        assert run() == 1
    age(client, t, "reminder", 3)
    assert run() == 0 and tickets(client)[0]["reminder_due"]                            # five are enough: now a person decides


def test_when_a_reminder_is_held_back(client, gmail):  # noqa: F811
    client.tickets.save_settings({"auto_reminders": True})
    t, run = waiting(client, gmail), lambda: client.reminders.run(lambda: False, NOON)
    client.tickets.change(t["id"], lambda x: x.update(new_reply=True), "dev")
    assert run() == 0
    do(client, t, "/seen")
    do(client, t, "/reminders", on=False)
    assert run() == 0
    do(client, t, "/reminders", on=True)
    client.fake.vouchers[("demo-usd", "v1")].update(balanceTotal={"amountForAccount": 0}, status="PAID")        # booked in Giddh itself
    assert run() == 0 and tickets(client)[0]["giddh"]["paid"]


def test_totals_by_company(client, gmail):  # noqa: F811
    t = send(client, first(client, gmail), "payment_link")
    assert client.get("/api/billing").json()["totals"] == [{"entity": "INTL", "company": "Superhero", "waiting": "USD 150.00", "waiting_count": 1, "received": "USD 0.00", "received_count": 0}]
    paid(client, t, received_on=client.books.today())
    r = client.get("/api/billing").json()["totals"][0]
    assert (r["waiting_count"], r["received"], r["received_count"]) == (0, "USD 150.00", 1)


# ------------------------------------------------------------------------ what the real Giddh showed on 31 December 2026
def test_the_receipt_is_a_receipt_of_its_own_linked_to_the_invoice(client, gmail):  # noqa: F811
    t = paid(client, first(client, gmail), giddh=True)
    r = client.fake.receipts
    assert len(r) == 1 and r[0]["entries"][0]["transactions"][0]["account"]["uniqueName"] == "stripe" and r[0]["adjustments"][0]["uniqueName"] == t["giddh"]["uid"]
    assert any("Receipt RCPT-1 for invoice USD-1" in h["what"] for h in t["history"])
    assert "request" not in voucher(client)["sent"]["entries"][0]["description"]          # the customer reads this line


def test_a_receipt_giddh_did_not_link_is_never_made_twice(client, gmail):  # noqa: F811
    client.fake.ignore_link = True
    t = paid(client, first(client, gmail), giddh=True)
    assert t["status"] == "paid" and t["giddh"]["state"] == "unclear"
    do(client, t, "/giddh/recheck")
    assert "RCPT-1" in client.post(f"/api/billing/tickets/{t['id']}/giddh/record").json()["detail"] and len(client.fake.receipts) == 1
    voucher(client).update(balanceTotal={"amountForAccount": 0}, status="PAID")             # linked by hand in Giddh
    assert do(client, t, "/giddh/record")["status"] == "recorded" and len(client.fake.receipts) == 1


def test_an_address_giddh_does_not_accept_does_not_stop_the_invoice(client, gmail):  # noqa: F811
    t = first(client, gmail, MAIL.replace("maya@nordlicht.example", "maya@no-mail.example"))
    assert paid(client, t, giddh=True)["status"] == "recorded" and next(iter(client.fake.customers.values()))["email"] == ""


def test_the_customer_opens_the_invoice_without_a_sign_in_and_gets_it_attached(client, gmail, monkeypatch):  # noqa: F811
    monkeypatch.setenv("APP_URL", "https://billing.example")
    t = paid(client, first(client, gmail), giddh=True)
    url = t["invoice"]["url"]
    assert url.startswith(f"https://billing.example/billing/invoice/{t['id']}/") and url.endswith("/Invoice-USD-1.pdf")
    d = next(d for d in t["drafts"] if d["state"] == "draft")
    assert url in d["body"]
    do(client, t, f"/drafts/{d['id']}/send", **{k: d[k] for k in ("to", "cc", "body")})
    receipt = t["receipt"]["url"]
    assert receipt.endswith("/Receipt-RCPT-1.pdf") and receipt in d["body"] and gmail.sent[-1][1]["attachments"] == f"{url}, {receipt}"
    monkeypatch.setattr(sys.modules["app.auth"], "AUTH_DISABLED", False)                     # nobody is signed in
    client.cookies.clear()
    path = url.removeprefix("https://billing.example")
    r = client.get(path)
    assert (r.status_code, r.headers["content-type"], r.content) == (200, "application/pdf", pdf("USD-1"))
    assert client.get(receipt.removeprefix("https://billing.example")).content == pdf("RCPT-1")
    assert client.get("/api/billing").status_code == 401
    key = path.split("/")[4]
    assert client.get(path.replace(key, "x" * len(key))).status_code == 404 and client.get(path.replace(t["id"], "nope")).status_code == 404
    monkeypatch.setattr(client.giddh, "request", lambda *a, **k: (_ for _ in ()).throw(client.giddh.Refused("down")))
    assert client.get(path).status_code == 503


def test_only_the_invoice_email_has_an_attachment(client, gmail):  # noqa: F811
    send(client, first(client, gmail), "payment_link")
    assert "attachments" not in gmail.sent[-1][1]


def test_a_customer_who_needs_the_invoice_first_gets_it_with_the_payment_link(client, gmail):  # noqa: F811
    t = first(client, gmail)
    assert "once the payment is received" in send(client, t, "payment_link")["drafts"][0]["body"]
    t = do(client, t, "", method="put", **details(tickets(client)[0] | {"link": "https://pay.example/150"}, invoice_first=True))
    assert "invoice before paying" in client.post(f"/api/billing/tickets/{t['id']}/drafts", json={"kind": "payment_link"}).json()["detail"]
    t = make_first(client, t)
    t = do(client, t, "/drafts", kind="payment_link")
    body = next(d for d in t["drafts"] if d["state"] == "draft")["body"]
    assert "once the payment is received" not in body and "Your invoice is USD-1:\nhttps://giddh.example" in body
    t = send(client, t, "invoice")
    text = gmail.sent[-1][1]["messageBody"]
    assert t["status"] == "invoice_sent" and "invoice USD-1" in text and "https://pay.example/150" in text and "once the payment" not in text


# ------------------------------------------------------------------------ the receipt goes to the client too
def test_the_receipt_goes_out_with_the_invoice(client, gmail, monkeypatch):  # noqa: F811
    monkeypatch.setenv("APP_URL", "https://billing.example")
    t = paid(client, first(client, gmail), giddh=True)
    d = next(d for d in t["drafts"] if d["state"] == "draft")
    assert d["kind"] == "invoice" and "Invoice USD-1:" in d["body"] and "Receipt RCPT-1:" in d["body"] and t["receipt_due"] and t["receipt"]["number"] == "RCPT-1"
    r = client.post(f"/api/billing/tickets/{t['id']}/drafts/{d['id']}/send", json={"to": d["to"], "cc": "", "body": d["body"].replace(t["receipt"]["url"], "")})
    assert r.status_code == 409 and "receipt" in r.json()["detail"]
    t = do(client, t, f"/drafts/{d['id']}/send", **{k: d[k] for k in ("to", "cc", "body")})
    assert t["invoice_emailed"] and not t["receipt_due"]


def test_invoice_first_then_the_receipt_follows_in_its_own_email(client, gmail, monkeypatch):  # noqa: F811
    monkeypatch.setenv("APP_URL", "https://billing.example")
    t = send(client, make_first(client, first(client, gmail)), "invoice")
    do(client, t, "/drafts", 409, kind="receipt")                                             # no receipt yet
    t = paid(client, t, giddh=True)
    d = next(d for d in t["drafts"] if d["state"] == "draft")
    assert d["kind"] == "receipt" and "RCPT-1 for invoice USD-1" in d["body"] and t["receipt_due"]
    t = do(client, t, f"/drafts/{d['id']}/send", **{k: d[k] for k in ("to", "cc", "body")})
    assert gmail.sent[-1][1]["attachments"] == t["receipt"]["url"] and not t["receipt_due"]


def test_an_email_that_was_only_written_can_be_thrown_away(client, gmail):  # noqa: F811
    t = do(client, first(client, gmail, kyc=False), "/drafts", kind="kyc_request")
    did = t["drafts"][0]["id"]
    t = client.delete(f"/api/billing/tickets/{t['id']}/drafts/{did}").json()
    assert t["drafts"] == [] and not t["kyc_asked"]
    t = send(client, t, "kyc_request")
    assert client.delete(f"/api/billing/tickets/{t['id']}/drafts/{t['drafts'][0]['id']}").status_code == 409


def test_the_invoice_waits_for_the_payment_unless_the_customer_needs_it_first(client, gmail):  # noqa: F811
    t = first(client, gmail)
    assert "when the payment is confirmed" in client.post(f"/api/billing/tickets/{t['id']}/giddh/invoice").json()["detail"] and client.fake.calls == []
    assert make_first(client, t)["invoice"]["number"] == "USD-1"
