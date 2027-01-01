"""The billing dashboard. Every name, address and amount is made up, and no mailbox is ever contacted."""
import datetime as dt
import importlib
import sys

import httpx
import pytest

from app.billing import extract, rules

MAIL = """Hi team,

Please generate the payment link for the following transaction.

Customer Name: Maya Fischer
Company Name: Nordlicht Test GmbH
Email: maya@nordlicht.example
Country: Germany
Plan: Blog inclusion
Amount: 126.05
GST: 23.95
Total Amount: $150.00

Thanks"""
INDIA = "Please generate the payment link.\nCustomer Name: Asha Rao\nCompany: Testcraft Pvt Ltd\nCountry: India\nGSTIN: 29ABCDE1234F1Z5\nTotal Amount: INR 1,18,000.50"
LINK = "https://pay.example/150"


def D(date):
    """Dates here are written as if today were 30 December 2026, and move along with the real day."""
    return (dt.datetime.fromisoformat(date.replace("Z", "+00:00")) + (dt.date.today() - dt.date(2026, 12, 30))).isoformat()


def read(subject, text, ai=None):
    return extract.read(subject, text, ai)[0]


# ------------------------------------------------------------------------ rules
@pytest.mark.parametrize("name,entity", [("India", "IN"), ("in", "IN"), ("UK", "UK"), ("England", "UK"), ("U.K.", "UK"), ("Dubai", "UAE"), ("U.A.E", "UAE"), ("usa", "INTL"),
                                         ("Germany", "INTL"), ("Indonesia", "INTL"), ("Jersey", "INTL"), ("Ukraine", "INTL"), ("Unted Kingdom", None), ("", None), ("Europe", None)])
def test_the_country_decides_the_company_and_an_unknown_one_decides_nothing(name, entity):
    assert rules.entity_for(rules.country(name)) == entity


def test_every_alias_points_to_a_country_in_the_list():
    assert set(rules._LOOKUP.values()) == set(rules.COUNTRIES) and len(set(rules.COUNTRIES)) == len(rules.COUNTRIES)


@pytest.mark.parametrize("text,minor", [("1,18,000.50", 11800050), ("150", 15000), ("0.1", 10), ("0", None), ("-5", None), ("1.234", None), ("abc", None), ("", None), (None, None)])
def test_amounts(text, minor):
    assert rules.to_minor(text) == minor


def test_amounts_are_shown_with_indian_grouping_for_rupees_only():
    assert rules.show(11800050, "INR") == "INR 1,18,000.50" and rules.show(123456700, "USD") == "USD 1,234,567.00" and rules.show(99900, "INR") == "INR 999.00"
    assert rules.show(1234567800, "INR") == "INR 1,23,45,678.00"


# ------------------------------------------------------------------------ reading an email
class Ai:
    def __init__(self, **answer):
        yes = answer.pop("is_request", True)
        self.answer = {"is_request": yes, "requests": [{f: "" for f in extract.FIELDS} | {"invoice_first": False} | answer]}

    def json(self, *a, **k):
        return self.answer


def test_labelled_lines_are_read_without_ai_and_the_total_wins():
    r = read("Payment link", MAIL)
    assert (r["customer"], r["company"], r["email"], r["country"], r["currency"], r["amount"], r["description"]) == (
        "Maya Fischer", "Nordlicht Test GmbH", "maya@nordlicht.example", "Germany", "USD", 15000, "Blog inclusion")
    assert r["unverified"] == [] and r["read_by"] == "rules"
    r = read("", INDIA)
    assert (r["amount"], r["currency"], r["gstin"], r["country"]) == (11800050, "INR", "29ABCDE1234F1Z5", "India")


def test_what_ai_makes_up_is_dropped():
    r = read("", MAIL, Ai(customer="John Invented", company="Nordlicht Test GmbH", email="x@evil.example", amount="999", currency="USD", country="Germany", gstin="27AAAAA0000A1Z5"))
    assert (r["customer"], r["email"], r["amount"], r["gstin"]) == ("", "", None, "") and r["company"] == "Nordlicht Test GmbH" and r["read_by"] == "ai"


def test_a_country_worked_out_from_an_address_has_to_be_confirmed():
    text = "Send the payment link for 150 to Acme, 12 Main Road, Bengaluru. Contact us in case of doubt."
    r = read("", text, Ai(company="Acme", country="India", amount="150", currency="INR"))
    assert r["country"] == "India" and r["unverified"] == ["currency", "country"]
    assert read("", text, Ai(company="Acme", country="United States", amount="150"))["unverified"] == ["country"]           # "us" is a word here


def test_ai_failing_falls_back_to_the_rules():
    class Broken:
        def json(self, *a, **k):
            raise RuntimeError
    assert read("", MAIL, Broken())["amount"] == 15000


def test_html_only_emails():
    t = extract.plain("", "<style>p{}</style><table><tr><td>Country:</td><td>Germany</td></tr><tr><td>Total:</td><td>&euro;90</td></tr></table>")
    r = read("", t)
    assert "p{}" not in t and (r["country"], r["amount"], r["currency"]) == ("Germany", 9000, "EUR")


# ------------------------------------------------------------------------ the app, with a pretend Gmail
class Gmail:
    def __init__(self):
        self.boxes, self.sent, self.fail = {}, [], None

    def add(self, box, id, text=MAIL, sender="Sam Seller <sam@sales.example>", subject="Payment link", date="2026-12-20T10:00:00.000Z", thread=None, labels=("INBOX",), **k):
        self.boxes.setdefault(box, []).insert(0, {"id": id, "threadId": thread or "t-" + id, "from": sender, "to": "accounts@co.example", "cc": "", "subject": subject, "date": D(date) if date[:2] == "20" else date,
                                                  "body": {"plain": text, "html": ""}, "labelIds": list(labels), "emailUrl": "https://mail.google.com/" + id} | k)

    def run(self, script, action, data, version=None, timeout=0):
        if action == "List_all_Mails":
            mails = self.boxes.get(script, [])
            i = int(data.get("pageToken") or 0)
            return {"emails": mails[i:i + 2], **({"nextPageToken": str(i + 2)} if i + 2 < len(mails) else {})} if mails else {"message": "No emails"}
        assert action == "Reply_To_Thread"
        if self.fail:
            raise self.fail
        self.sent.append((script, data))
        return {"id": f"sent{len(self.sent)}"}


def fresh(tmp_path, monkeypatch, signed_in=True):
    monkeypatch.setenv("RECON_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SECRET_KEY", "test")
    monkeypatch.setenv("HTTPS_ONLY", "0")
    monkeypatch.setenv("PBKDF2_ITERATIONS", "1000")
    if signed_in:
        monkeypatch.setenv("AUTH_DISABLED", "1")
    else:
        monkeypatch.delenv("AUTH_DISABLED", raising=False)
        monkeypatch.setenv("ADMIN_USERNAME", "admin")
        monkeypatch.setenv("ADMIN_PASSWORD", "Bootstrap-Pass1")
    for m in [m for m in sys.modules if m == "app" or m.startswith("app.")]:
        monkeypatch.delitem(sys.modules, m)
    from fastapi.testclient import TestClient
    c = TestClient(importlib.import_module("app.main").app)
    c.tickets, c.sync = importlib.import_module("app.billing.tickets"), importlib.import_module("app.billing.sync")
    return c


@pytest.fixture()
def gmail(monkeypatch):
    from recon import viasocket
    g = Gmail()
    monkeypatch.setattr(viasocket, "run_action", g.run)
    return g


@pytest.fixture()
def client(tmp_path, monkeypatch, gmail):
    c = fresh(tmp_path, monkeypatch)
    c.tickets.save_settings({"links": [{"entity": "INTL", "currency": "USD", "amount": 15000, "url": LINK}], "start_from": D("2026-12-01")[:10]})
    c.tickets.change_state(lambda s: s["mailboxes"].extend({"email": f"{n}@co.example", "script_id": n, "auth_id": "secret-" + n} for n in ("accounts", "jay")))
    return c


def tickets(c):
    return c.get("/api/billing").json()["tickets"]


def do(c, t, path, want=200, method="post", **body):
    r = getattr(c, method)(f"/api/billing/tickets/{t['id']}{path}", json=body)
    assert r.status_code == want, r.text
    return r.json()


def details(t, **new):
    return {k: t[k] or "" for k in ("customer", "company", "email", "country", "address", "gstin", "currency", "description", "link")} | {
        "amount": f"{t['amount'] / 100:.2f}" if t["amount"] else "", "invoice_first": bool(t["invoice_first"])} | new


def send(c, t, kind, status=200, how="send", **over):
    t = do(c, t, "/drafts", kind=kind)
    d = next(d for d in t["drafts"] if d["state"] == "draft")
    return do(c, t, f"/drafts/{d['id']}/{how}", status, **({k: d[k] for k in ("to", "cc", "body")} | over))


def paid(c, t, status=200, **k):
    """The link has gone out before anybody pays; tests that are not about that email skip it."""
    if c.tickets.get(t["id"])["status"] == "new":
        c.tickets.change(t["id"], lambda x: x.update(status="link_sent"), "dev")
    return do(c, t, "/payment", status, **{"amount": "150", "gateway": "Stripe", "received_on": D("2026-12-21")[:10], **k})


def make_first(c, t, status=200):
    """This customer needs the invoice before paying: it is made now."""
    c.tickets.change(t["id"], lambda x: x.update(invoice_first=True), "dev")
    return do(c, t, "/giddh/invoice", status)


def again(c, forget=False):
    """The next check, reading back to the start: the emails here carry dates long before today."""
    c.tickets.change_state(lambda s: [b.update(checked_to=None, **({"seen": []} if forget else {})) for b in s["mailboxes"]] and None)
    return c.sync.run()


def first(c, gmail, text=MAIL, kyc=True):
    gmail.add("accounts", "m1", text)
    c.sync.run()
    t = c.get(f"/api/billing/tickets/{tickets(c)[0]['id']}").json()
    return do(c, t, "/kyc", status="received") if kyc else t


def test_from_email_to_recorded(client, gmail):
    t = first(client, gmail)
    assert (t["status"], t["entity"], t["billed_by"], t["amount_text"], t["link"], t["problems"]) == ("new", "INTL", "Superhero", "USD 150.00", LINK, [])
    t = send(client, t, "payment_link")
    script, data = gmail.sent[0]
    assert script == "accounts" and data["threadId"] == "t-m1" and data["to"] == "sam@sales.example" and LINK in data["messageBody"] and "cc" not in data
    assert t["status"] == "link_sent"
    do(client, t, "/invoice", 409, number="INV-1", recorded=True)                        # not before the money
    paid(client, t, 409, amount="140")                                                   # a different amount has to be confirmed
    assert paid(client, t)["status"] == "paid"
    paid(client, t, 409)
    t = do(client, t, "/invoice", number="INV-1", recorded=True)
    assert t["status"] == "recorded" and any("INV-1" in h["what"] for h in t["history"])
    assert do(client, t, "/undo")["status"] == "paid"
    t = do(client, t, "/undo")
    assert t["status"] == "link_sent" and t["payment"] is None


def test_one_email_in_two_mailboxes_and_read_twice_is_one_ticket(client, gmail):
    gmail.add("accounts", "a1")
    gmail.add("jay", "j1")
    assert client.sync.run()["tickets"] == 1
    r = again(client, forget=True)
    assert r["emails"] == 2 and r["tickets"] == 0 and len(tickets(client)) == 1
    assert again(client)["emails"] == 0


def test_replies_join_their_request_whatever_the_order(client, gmail):
    gmail.add("accounts", "m1", thread="T")
    gmail.add("accounts", "m2", "Please share the invoice too", "maya@nordlicht.example", "Re: Payment link", "2026-12-21T10:00:00.000Z", thread="T")
    assert client.sync.run()["tickets"] == 1
    t = client.get(f"/api/billing/tickets/{tickets(client)[0]['id']}").json()
    assert t["sender"].startswith("Sam") and len(t["messages"]) == 2 and t["new_reply"]
    assert do(client, t, "/seen")["new_reply"] is False
    gmail.add("accounts", "m3", "Our own answer", "accounts@co.example", "Re: Payment link", "2026-12-22T10:00:00.000Z", thread="T")
    assert again(client)["replies"] == 1 and tickets(client)[0]["new_reply"] is False
    gmail.add("accounts", "m4", "Any news?", "maya@nordlicht.example", "Re: Payment link", "2026-12-23T10:00:00.000Z", thread="T")
    assert again(client)["replies"] == 1 and tickets(client)[0]["new_reply"] is True


def test_one_odd_email_does_not_hold_up_the_rest(client, gmail):
    gmail.add("accounts", "good")
    gmail.add("accounts", "odd", date="yesterday", body="not what we expect")
    r = client.sync.run()
    assert (r["tickets"], r["skipped"], r["complete"]) == (1, 1, True) and client.get("/api/billing").json()["skipped"][0]["why"]


def test_storage_being_down_loses_no_email(client, gmail, monkeypatch):
    from app.store import StoreError
    gmail.add("accounts", "m1")
    with monkeypatch.context() as m:
        m.setattr(client.tickets, "create", lambda *a: (_ for _ in ()).throw(StoreError("down")))
        assert client.sync.run()["errors"]
    assert client.sync.run()["tickets"] == 1


def test_only_requests_from_the_sales_team(client, gmail):
    client.tickets.save_settings({"senders": ["@sales.example", "boss@co.example"]})
    gmail.add("accounts", "1", sender="spam@other.example")
    gmail.add("accounts", "2", sender="x@notsales.example")
    gmail.add("accounts", "3", "Lunch at one?", subject="Lunch")
    gmail.add("accounts", "4", labels=("SENT",))
    gmail.add("accounts", "5", date="2026-11-01T10:00:00.000Z")
    gmail.boxes["accounts"].sort(key=lambda e: e["date"], reverse=True)
    assert client.sync.run()["tickets"] == 0
    gmail.add("accounts", "6", sender="Boss <BOSS@co.example>", date="2026-12-21T10:00:00.000Z")
    assert again(client)["tickets"] == 1


def test_what_ai_says_is_not_a_request_is_listed_and_not_lost(client, gmail, monkeypatch):
    monkeypatch.setattr(client.sync, "default_backend", lambda: Ai(is_request=False))
    gmail.add("accounts", "m1", subject="Your invoice from a vendor")
    assert client.sync.run()["skipped"] == 1 and tickets(client) == []
    assert client.get("/api/billing").json()["skipped"][0]["subject"] == "Your invoice from a vendor"


def test_a_broken_mailbox_does_not_stop_the_other(client, gmail, monkeypatch):
    from recon import viasocket
    gmail.add("jay", "j1")
    real = gmail.run
    monkeypatch.setattr(viasocket, "run_action", lambda s, *a, **k: (_ for _ in ()).throw(viasocket.ViaSocketError("sign in again", 401)) if s == "accounts" else real(s, *a, **k))
    r = client.sync.run()
    assert r["tickets"] == 1 and r["errors"] == {"accounts@co.example": "sign in again"} and not r["complete"]
    assert {b["email"]: b["error"] for b in client.get("/api/billing").json()["mailboxes"]}["accounts@co.example"] == "sign in again"


def test_a_long_import_goes_on_where_it_stopped(client, gmail, monkeypatch):
    monkeypatch.setattr(client.sync, "BATCH", 2)
    for i in range(5):
        gmail.add("accounts", f"m{i}", MAIL + f"\nRef {i}", date=f"2026-12-1{i}T10:00:00.000Z")
    seen = []
    for _ in range(4):
        r = client.sync.run()
        seen.append(r["tickets"])
    assert sum(seen) == 5 and r["complete"]


@pytest.mark.parametrize("country", ["India", "UK", "Dubai", "Germany"])
def test_kyc_is_needed_in_every_country(client, gmail, country):
    t = first(client, gmail, MAIL.replace("Germany", country).replace("$150.00", {"India": "INR 150.00"}.get(country, "$150.00")), kyc=False)
    assert [p["code"] for p in t["problems"]] == ["kyc"]
    do(client, t, "/drafts", 409, kind="payment_link")
    do(client, t, "/drafts", 409, kind="invoice")


def test_india_needs_kyc_or_a_decision(client, gmail):
    t = first(client, gmail, INDIA, kyc=False)
    assert t["entity"] == "IN" and [p["code"] for p in t["problems"]] == ["kyc"]
    t = do(client, t, "", method="put", **details(t, link="https://rzp.example/x"))
    do(client, t, "/drafts", 409, kind="payment_link")
    assert send(client, t, "kyc_request")["status"] == "new" and "KYC" in gmail.sent[0][1]["messageBody"]
    t = do(client, t, "/kyc", status="waived")
    assert t["kyc"]["by"] == "dev" and t["problems"] == []
    assert send(client, t, "payment_link")["status"] == "link_sent"
    do(client, t, "/drafts", 409, kind="kyc_request")


def test_the_wrong_currency_is_stopped(client, gmail):
    t = first(client, gmail, MAIL.replace("Germany", "India"))
    assert "currency_mismatch" in [p["code"] for p in t["problems"]] and t["link"] == ""
    do(client, t, "/drafts", 409, kind="payment_link")


def test_unconfirmed_details_block_until_saved(client, gmail, monkeypatch):
    monkeypatch.setattr(client.sync, "default_backend", lambda: Ai(company="Nordlicht Test GmbH", country="Austria", amount="150.00", currency="USD"))
    t = first(client, gmail)
    assert [p["code"] for p in t["problems"]] == ["unverified"]
    assert do(client, t, "", method="put", **details(t))["problems"] == []


def test_a_new_amount_drops_the_old_link_and_asks_for_a_new_email(client, gmail):
    t = send(client, first(client, gmail), "payment_link")
    t = do(client, t, "", method="put", **details(t, amount="200"))
    assert t["link"] == "" and t["status"] == "new"
    t = do(client, t, "", method="put", **details(t, amount="150"))
    assert t["link"] == LINK                                                             # the saved link for 150 again
    t = do(client, t, "", method="put", **details(t, link="https://pay.example/other"))
    assert t["link"] == "https://pay.example/other"
    assert do(client, t, "", method="put", **details(t, customer="Maya F"))["link"] == "https://pay.example/other"


def test_an_email_is_never_sent_twice(client, gmail):
    t = do(client, first(client, gmail), "/drafts", kind="payment_link")
    d = t["drafts"][0]
    body = {k: d[k] for k in ("to", "cc", "body")}
    do(client, t, f"/drafts/{d['id']}/send", **body)
    do(client, t, f"/drafts/{d['id']}/send", 409, **body)
    assert len(gmail.sent) == 1


def test_an_unclear_send_is_settled_by_a_person(client, gmail):
    gmail.fail = httpx.ReadTimeout("slow")
    t = send(client, first(client, gmail), "payment_link")
    assert t["status"] == "new" and t["drafts"][0]["state"] == "unknown" and t["unclear"]
    do(client, t, "/drafts", 409, kind="payment_link")                                   # it may have gone out: no second one
    t = do(client, t, f"/settle/{t['drafts'][0]['id']}", went_out=True)
    assert t["status"] == "link_sent" and not t["unclear"]


def test_a_refused_send_can_be_tried_again(client, gmail):
    from recon.viasocket import ViaSocketError
    gmail.fail = ViaSocketError("bad address", 400)
    t = send(client, first(client, gmail), "payment_link")
    d = t["drafts"][0]
    assert d["state"] == "failed" and t["status"] == "new"
    gmail.fail = None
    assert do(client, t, f"/drafts/{d['id']}/send", to=d["to"], cc="", body=d["body"])["status"] == "link_sent"


def test_the_server_stopping_while_sending_is_unclear_not_lost(client, gmail):
    t = do(client, first(client, gmail), "/drafts", kind="payment_link")
    old = (client.tickets.now() - dt.timedelta(minutes=11)).isoformat()
    client.tickets.change(t["id"], lambda x: x["drafts"][0].update(state="sending", sent_at=old), "dev")
    assert client.get(f"/api/billing/tickets/{t['id']}").json()["drafts"][0]["state"] == "unknown"


def test_who_the_email_is_written_to(client, gmail):
    t = do(client, first(client, gmail), "/drafts", kind="payment_link")
    d = t["drafts"][0]
    assert d["to"] == "sam@sales.example" and "Hi Maya" not in d["body"] and "for Maya Fischer (Nordlicht Test GmbH)" in d["body"]
    d = do(client, t, "/drafts", kind="payment_link", to_customer=True)["drafts"][0]
    assert (d["to"], d["cc"]) == ("maya@nordlicht.example", "sam@sales.example") and d["body"].startswith("Hi Maya Fischer,")
    do(client, t, "", method="put", **details(t, email=""))
    do(client, t, "/drafts", 409, kind="payment_link", to_customer=True)


def test_the_link_cannot_be_edited_out(client, gmail):
    send(client, first(client, gmail), "payment_link", 409, body="Hello")
    assert gmail.sent == []


def test_invoice_first_then_reminders(client, gmail):
    t = first(client, gmail)
    do(client, t, "/drafts", 409, kind="invoice")
    t = do(client, t, "/invoice", number="INV-7", url="https://giddh.example/7")
    t = send(client, t, "invoice")
    assert t["status"] == "invoice_sent" and not t["reminder_due"] and "INV-7" in gmail.sent[0][1]["messageBody"]
    do(client, t, "", 409, method="put", **details(t, amount="10"))                       # the invoice is out

    def age(kind, days):
        when = (client.tickets.now() - dt.timedelta(days=days)).isoformat()
        client.tickets.change(t["id"], lambda x: [d.update(sent_at=when) for d in x["drafts"] if d["kind"] == kind] and None, "dev")
    age("invoice", 4.9)
    assert not tickets(client)[0]["reminder_due"]
    age("invoice", 5)
    assert tickets(client)[0]["reminder_due"]
    assert not send(client, t, "reminder")["reminder_due"]
    age("reminder", 3)
    assert tickets(client)[0]["reminder_due"]
    assert not paid(client, t)["reminder_due"]


def test_an_invoice_number_belongs_to_one_request_of_a_company(client, gmail):
    a = first(client, gmail)
    do(client, a, "/invoice", number="INV-1")
    b = {"id": client.post("/api/billing/tickets", json={"text": MAIL + "\nsecond", "sender": "sam@sales.example"}).json()["id"]}
    do(client, b, "/invoice", 409, number="inv-1")
    do(client, b, "/invoice", number="INV-2")


def test_a_pasted_request_is_sent_by_hand(client, gmail):
    r = client.post("/api/billing/tickets", json={"text": MAIL, "sender": "sam@sales.example", "subject": "Link"})
    assert client.post("/api/billing/tickets", json={"text": MAIL, "sender": "sam@sales.example", "subject": "Link"}).status_code == 409
    t = do(client, r.json(), "/kyc", status="received")
    assert t["send_from"] == ""
    send(client, t, "payment_link", 409)
    t = send(client, t, "payment_link", how="sent-by-hand")
    assert t["status"] == "link_sent" and gmail.sent == []


def test_close_and_open_again(client, gmail):
    t = do(client, first(client, gmail), "/close", reason="Test request")
    assert t["status"] == "closed"
    do(client, t, "/drafts", 409, kind="payment_link")
    assert do(client, t, "/undo")["status"] == "new"


def test_bad_input(client, gmail):
    t = first(client, gmail)
    for bad in ({"country": "Narnia"}, {"amount": "-1"}, {"email": "nope"}, {"link": "http://x.example"}, {"link": "javascript:alert(1)"}, {"gstin": "123"}):
        do(client, t, "", 400, method="put", **details(t, **bad))
    paid(client, t, 400, received_on="2999-01-01")
    assert client.get("/api/billing/tickets/none").status_code == 404 and client.get("/api/billing/tickets/billing-state").status_code == 404
    s = client.get("/api/billing/settings").json()
    assert client.put("/api/billing/settings", json={**s, "start_from": None}).status_code == 200
    for bad in ({"senders": ["sam"]}, {"links": [{**s["links"][0], "url": "http://x.example"}]}, {"links": s["links"] * 2}):
        assert client.put("/api/billing/settings", json={**s, "start_from": None, **bad}).status_code == 400


def test_mailbox_secrets_stay_on_the_server_and_other_lists_stay_clean(client, gmail):
    first(client, gmail)
    whole = client.get("/api/billing").text + client.get("/api/billing/settings").text
    assert "secret-" not in whole and "script_id" not in whole
    assert client.get("/api/runs").json() == [] and client.get("/api/checks").json() == [] and client.get("/api/tds").json() == []


def test_the_timer_needs_its_secret(client, gmail, monkeypatch):
    assert client.get("/tasks/billing-sync").status_code == 401
    assert client.get("/tasks/billing-sync", headers={"Authorization": "Bearer "}).status_code == 401
    monkeypatch.setenv("CRON_SECRET", "s3")
    assert client.get("/tasks/billing-sync", headers={"Authorization": "Bearer no"}).status_code == 401
    gmail.add("accounts", "m1")
    r = client.get("/tasks/billing-sync", headers={"Authorization": "Bearer s3"})
    assert r.status_code == 200 and "1 new requests" in r.text


def test_who_may_use_billing(tmp_path, monkeypatch, gmail):
    admin = fresh(tmp_path, monkeypatch, signed_in=False)
    assert admin.get("/api/billing").status_code == 401 and admin.post("/api/billing/tickets", json={"text": "x"}).status_code == 401
    admin.post("/auth/login", json={"username": "admin", "password": "Bootstrap-Pass1"})
    admin.post("/api/me/password", json={"old_password": "Bootstrap-Pass1", "new_password": "Admin-Pass-22"})
    temp = admin.post("/api/users", json={"username": "priya"}).json()["temporary_password"]
    priya = type(admin)(admin.app)
    priya.post("/auth/login", json={"username": "priya", "password": temp})
    assert priya.get("/api/runs").status_code == 403 and priya.get("/api/me").status_code == 200                     # a temporary password opens nothing
    assert priya.post("/api/me/password", json={"old_password": temp, "new_password": "Priya-Pass-22"}).status_code == 200
    assert priya.get("/api/billing").status_code == 403 and priya.get("/api/runs").status_code == 200
    assert admin.patch("/api/users/priya", json={"billing": True}).json()["billing"] is True
    assert priya.get("/api/billing").status_code == 200 and priya.get("/api/me").json()["user"]["billing"] is True
    assert priya.get("/api/billing/settings").status_code == 403 and priya.post("/api/billing/mailboxes").status_code == 403
    assert priya.post("/api/billing/sync", json={"since": "2026-01-01"}).status_code == 403


def test_connecting_a_mailbox(tmp_path, monkeypatch, gmail):
    from urllib.parse import parse_qs, urlparse

    from recon import viasocket
    c = fresh(tmp_path, monkeypatch)
    for k in ("ORG_ID", "PROJECT_ID", "EMBED_SECRET"):
        monkeypatch.setenv("VIASOCKET_" + k, "x")
    monkeypatch.setattr(viasocket, "api_call", lambda u, m, p, b=None, **k: {"url": f"https://connect.example/?state={b['state']}"})
    monkeypatch.setattr(viasocket, "list_connections", lambda u: [{"id": "auth1"}])
    monkeypatch.setattr(viasocket, "find_enabled_app", lambda *a: None)
    monkeypatch.setattr(viasocket, "enable_app", lambda *a: "script1")
    monkeypatch.setattr(viasocket, "run_action", lambda *a, **k: {"emailAddress": "Accounts@co.example"})

    def back(**q):
        return c.get("/billing/connected", params=q, follow_redirects=False).headers["location"]

    def state():
        return parse_qs(urlparse(c.post("/api/billing/mailboxes").json()["url"]).query)["state"][0]
    assert back(auth_id="auth1", state="").endswith("/failed")                             # nobody asked for it
    state()
    assert back(auth_id="auth1", state="guess").endswith("/failed")
    assert back(auth_id="someone-elses", state=state()).endswith("/failed")
    assert c.tickets.state()["mailboxes"] == []
    assert back(auth_id="auth1", state=state()).endswith("/connected")
    assert [b["email"] for b in c.get("/api/billing").json()["mailboxes"]] == ["accounts@co.example"]
    assert c.delete("/api/billing/mailboxes/accounts@co.example").status_code == 200 and c.tickets.state()["mailboxes"] == []


def test_dbdash_keeps_billing_in_the_runs_table_until_it_has_its_own(monkeypatch):
    from app.store import DbDashStore
    for k in ("DB_ID", "AUTH_KEY", "TABLE_USERS", "TABLE_RUNS", "TABLE_FILES", "TABLE_PROFILES"):
        monkeypatch.setenv("DBDASH_" + k, k.lower())
    monkeypatch.delenv("DBDASH_TABLE_BILLING", raising=False)
    assert DbDashStore().tables["billing"] == "table_runs"
    monkeypatch.setenv("DBDASH_TABLE_BILLING", "own")
    assert DbDashStore().tables["billing"] == "own"


def test_behind_the_hosts_proxy_the_connect_pages_come_back_over_https(tmp_path, monkeypatch, gmail):
    """The host passes requests on as http; viaSocket refuses a return address that is not https."""
    c, seen = fresh(tmp_path, monkeypatch), []
    monkeypatch.delenv("APP_URL", raising=False)
    monkeypatch.setattr(sys.modules["app.billing.mail"], "configured", lambda: True)
    monkeypatch.setattr(sys.modules["app.billing.mail"], "connect_url", lambda back, state: seen.append(back) or "https://connect.example")
    monkeypatch.setattr(sys.modules["app.billing.giddh_mcp"], "start", lambda back, which: seen.append(back) or ("https://giddh.example", {"state": "s", "which": which}))
    for host in ("http://staging.example.app", "http://localhost:8000"):
        for path in ("mailboxes", "giddh-login"):
            assert c.post(f"{host}/api/billing/{path}", json={}).status_code == 200
    assert seen == ["https://staging.example.app/billing/connected", "https://staging.example.app/billing/giddh-connected",
                    "http://localhost:8000/billing/connected", "http://localhost:8000/billing/giddh-connected"]


def test_a_mailbox_is_found_when_the_connect_page_does_not_come_back(tmp_path, monkeypatch, gmail):
    """What happened on staging on 31 December 2026: the browser ended on the home page, never on /billing/connected."""
    from recon import viasocket
    c = fresh(tmp_path, monkeypatch)
    for k in ("ORG_ID", "PROJECT_ID", "EMBED_SECRET"):
        monkeypatch.setenv("VIASOCKET_" + k, "x")
    there = [{"id": "half", "service_id": "g", "limit_pending": True}, {"id": "old", "service_id": "g", "isExpired": True}, {"id": "sheet", "service_id": "other"}]
    monkeypatch.setattr(viasocket, "service_id_for", lambda *a: "g")
    monkeypatch.setattr(viasocket, "list_connections", lambda u: there)
    monkeypatch.setattr(viasocket, "find_enabled_app", lambda u, s, auth: "script-" + auth)
    monkeypatch.setattr(viasocket, "run_action", lambda script, *a, **k: {"emailAddress": "accounts@co.example"})
    find = lambda: c.post("/api/billing/mailboxes/find").json()
    boxes = lambda: [(b["email"], b["auth_id"]) for b in c.tickets.state()["mailboxes"]]
    assert find() == {"found": [], "half": True, "error": None} and boxes() == []
    there[:] = [{"id": "a1", "service_id": "g"}, {"id": "a2", "service_id": "g"}]            # tried twice with the same mailbox
    assert find()["found"] == ["accounts@co.example"] * 2 and boxes() == [("accounts@co.example", "a2")]
    assert find()["found"] == [] and boxes() == [("accounts@co.example", "a2")]
    c.delete("/api/billing/mailboxes/accounts@co.example")
    assert find()["found"] == [] and boxes() == []                                           # a mailbox someone stopped reading stays away
    there.append({"id": "a3", "service_id": "g"})
    monkeypatch.setattr(viasocket, "run_action", lambda *a, **k: (_ for _ in ()).throw(viasocket.ViaSocketError("no permission", 403)))
    assert "no permission" in find()["error"] and boxes() == []


def test_a_payment_cannot_be_confirmed_before_the_link_is_sent(client, gmail):
    """KYC, then the link, then the payment. The form used to be open from the start."""
    t = first(client, gmail)
    r = client.post(f"/api/billing/tickets/{t['id']}/payment", json={"amount": "150", "gateway": "Stripe", "received_on": D("2026-12-21")[:10]})
    assert r.status_code == 409 and "has not been sent yet" in r.json()["detail"] and not t["can_pay"]
    t = send(client, t, "payment_link")
    assert t["can_pay"] and paid(client, t)["status"] == "paid"
