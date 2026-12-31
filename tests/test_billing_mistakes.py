"""Cases that went wrong once: each could have billed somebody wrongly, or twice. All made up."""
import pytest

from tests.test_billing import D, MAIL, Ai, again, details, do, first, gmail, make_first, paid, read, send, tickets  # noqa: F401
from tests.test_billing_giddh import client, voucher  # noqa: F401

UK = MAIL.replace("Germany", "UK")


def codes(t):
    return [p["code"] for p in t["problems"]]


def get(c, t):
    return c.get(f"/api/billing/tickets/{t['id']}").json()


# ------------------------------------------------------------------------ 1. a UK client who pays in dollars
def test_a_uk_client_in_dollars_is_asked_about_before_anything_goes_out(client, gmail):  # noqa: F811
    t = first(client, gmail, UK)
    assert codes(t) == ["who_bills"] and "GBP" in t["problems"][0]["text"]
    do(client, t, "/drafts", 409, kind="payment_link")
    paid(client, t, 409, giddh=True)
    assert client.fake.calls == []


def test_the_dollar_company_can_bill_the_uk_client(client, gmail):  # noqa: F811
    t = do(client, first(client, gmail, UK), "/who-bills", who="INTL")
    assert (t["billed_by"], t["problems"], t["link"]) == ("Superhero", [], "https://pay.example/150")
    assert paid(client, t, giddh=True)["status"] == "recorded" and list(client.fake.vouchers) == [("demo-usd", "v1")]


def test_or_the_uk_company_bills_in_dollars_at_a_rate(client, gmail):  # noqa: F811
    t = do(client, first(client, gmail, UK), "/who-bills", who="own")
    assert t["billed_by"] == "UK company" and t["problems"] == [] and t["needs_rate"]
    t = paid(client, t, giddh=True)
    assert t["status"] == "paid" and "exchange rate" in t["giddh"]["error"] and client.fake.calls == []
    do(client, t, "/rate", 422, rate=0)
    do(client, t, "/rate", rate=0.8)
    t = do(client, t, "/giddh/record")
    sent = voucher(client)["sent"]
    assert t["status"] == "recorded" and list(client.fake.vouchers) == [("demo-uk", "v1")] and sent["exchangeRate"] == 0.8 and sent["account"]["currency"]["code"] == "USD"
    assert sent["entries"][0]["transactions"][0]["amount"] == {"amountForAccount": 150, "amountForCompany": 120}


def test_the_choice_is_only_for_uk_and_uae_and_ends_with_the_invoice(client, gmail):  # noqa: F811
    t = first(client, gmail)
    do(client, t, "/who-bills", 409, who="INTL")
    t = do(client, t, "", method="put", **details(t, country="United Kingdom"))
    t = do(client, t, "/who-bills", who="INTL")
    t = do(client, t, "", method="put", **details(t, currency="GBP"))
    assert t["billed_as"] == "" and t["billed_by"] == "UK company" and t["problems"] == []
    make_first(client, t)
    do(client, t, "/who-bills", 409, who="INTL")


# ------------------------------------------------------------------------ 2. the same request twice
def test_a_request_sent_again_is_pointed_out(client, gmail):  # noqa: F811
    a = send(client, first(client, gmail), "payment_link")
    gmail.add("accounts", "m2", "Please send this soon\n" + MAIL, subject="Reminder", date="2026-12-22T10:00:00.000Z")
    again(client)
    b = next(t for t in tickets(client) if t["id"] != a["id"])
    assert codes(b) == ["duplicate"] and get(client, b)["maybe_same"] == a["id"] and codes(get(client, a)) == []
    do(client, b, "/drafts", 409, kind="payment_link")
    paid(client, b, 409, giddh=True)
    assert do(client, b, "/separate")["problems"] == []


@pytest.mark.parametrize("change,date,same", [(("$150", "$90"), "2026-12-22", False), (("Nordlicht Test GmbH", "Other AG"), "2026-12-22", False), (("", ""), "2026-11-10", False), (("", ""), "2026-12-05", True)])
def test_what_counts_as_the_same_request(client, gmail, change, date, same):  # noqa: F811
    client.tickets.save_settings({"start_from": D("2026-11-01")[:10]})
    gmail.add("accounts", "m2", (MAIL + "\nx").replace(*change) if change[0] else MAIL + "\nx", date=date + "T10:00:00.000Z")
    first(client, gmail)
    again(client)
    assert any("duplicate" in codes(t) for t in tickets(client)) is same


# ------------------------------------------------------------------------ 3. several customers in one email
TWO = "Payment links please.\n\nCustomer Name: Maya Fischer\nCompany: Nord GmbH\nCountry: Germany\nTotal: $150\n\nCustomer Name: Bob Two\nCompany: Second Co\nCountry: France\nTotal: $90"


@pytest.mark.parametrize("ai", [False, True])
def test_every_customer_of_an_email_gets_a_request(client, gmail, monkeypatch, ai):  # noqa: F811
    if ai:
        a = Ai(customer="Maya Fischer", company="Nord GmbH", country="Germany", amount="150", currency="USD")
        a.answer["requests"].append(Ai(customer="Bob Two", company="Second Co", country="France", amount="90", currency="USD").answer["requests"][0])
        monkeypatch.setattr(client.sync, "default_backend", lambda: a)
    gmail.add("accounts", "m1", TWO, thread="T")
    assert client.sync.run()["tickets"] == 2
    assert sorted((t["customer"], t["amount_text"], t["country"]) for t in tickets(client)) == [("Bob Two", "USD 90.00", "France"), ("Maya Fischer", "USD 150.00", "Germany")]
    assert all("unverified" in codes(t) for t in tickets(client))                         # a person confirms who pays what
    assert again(client, forget=True)["tickets"] == 0
    gmail.add("accounts", "m2", "Any news?", "maya@x.example", "Re", "2026-12-22T10:00:00.000Z", thread="T")
    again(client)
    assert all(t["new_reply"] for t in tickets(client))                                   # an answer may concern each of them


def test_a_signature_is_not_a_second_customer():
    from app.billing import extract
    assert len(extract.read("", MAIL + "\n\nName: Sam Seller\nCompany: Sales Co")) == 1


# ------------------------------------------------------------------------ 4. amounts and currencies
@pytest.mark.parametrize("line,said,amount,currency,check", [
    ("INR 1.5 lakh", "1.5", 15000000, "INR", True), ("INR 1.5 lakh", "1.5 lakh", 15000000, "INR", True), ("INR 2 Crore", "2", 2000000000, "INR", True), ("USD 5k", "5k", 500000, "USD", True),
    ("AUD $150", "150", 15000, "", False), ("C$150", "150", 15000, "", False), ("US$150", "150", 15000, "USD", False), ("$150 (not CAD, US$)", "150", 15000, "USD", False),
    ("1.500,00 EUR", "1.500,00", 150000, "EUR", True), ("Rs.11,800/-", "11,800", 1180000, "INR", False), ("USD 1,500.00", "1500", 150000, "USD", False), ("USD 150", "15", None, "USD", False)])
def test_amounts_are_read_as_they_are_meant(line, said, amount, currency, check):
    text = f"payment link\nCompany: Acme\nCountry: France\nTotal: {line}"
    r = read("", text, Ai(company="Acme", country="France", amount=said, currency=currency or "USD"))
    assert (r["amount"], r["currency"], "amount" in r["unverified"]) == (amount, currency, check)
    if amount:
        r = read("", text)
        assert (r["amount"], r["currency"]) == (amount, currency)


@pytest.mark.parametrize("text", ["Customer Name\tMaya Fischer\nCountry\tGermany\nTotal Amount\t$150", "Customer Name:\nMaya Fischer\n\nCountry:\nGermany\n\nTotal:\n$150",
                                  "*Customer Name:* Maya Fischer\n*Country:* Germany\n*Total Amount:* $150"])
def test_layouts_people_use(text):
    from app.billing import extract
    r = read("", extract.plain(text))
    assert (r["customer"], r["country"], r["amount"], r["currency"]) == ("Maya Fischer", "Germany", 15000, "USD")


# ------------------------------------------------------------------------ 5. a reply that corrects the amount
def test_an_unread_reply_holds_the_link_back(client, gmail):  # noqa: F811
    t = first(client, gmail)
    gmail.add("accounts", "m2", "Sorry, it is $200, not 150.\n\nOn Sun, 20 Dec 2026 Sam wrote:\n> Total Amount: $150.00", subject="Re: Payment link", date="2026-12-21T10:00:00.000Z", thread="t-m1")
    again(client)
    t = get(client, t)
    assert codes(t) == ["reply"] and "200.00" in t["problems"][0]["text"] and "150" not in t["problems"][0]["text"]
    do(client, t, "/drafts", 409, kind="payment_link")
    assert do(client, t, "/seen")["problems"] == []


# ------------------------------------------------------------------------ 6. a payment while KYC is missing
def test_a_payment_without_kyc_needs_a_decision_and_stays_visible(client, gmail):  # noqa: F811
    t = first(client, gmail, kyc=False)
    assert "KYC" in paid(client, t, 409, giddh=True)["detail"] and client.fake.calls == []
    t = paid(client, t, giddh=True, no_kyc=True)
    assert t["status"] == "recorded" and t["kyc_missing"] and any("while KYC was missing" in h["what"] for h in t["history"])
    assert not do(client, t, "/kyc", status="received")["kyc_missing"]


# ------------------------------------------------------------------------ 7. old emails
def old(c, gmail, answer="Payment received, please find the invoice attached."):  # noqa: F811
    c.tickets.save_settings({"start_from": D("2026-11-01")[:10]})
    gmail.add("accounts", "m1", date="2026-12-02T10:00:00.000Z", thread="T")
    gmail.add("accounts", "m2", answer, "accounts@co.example", "Re: Payment link", "2026-12-04T10:00:00.000Z", thread="T", labels=("SENT",))
    gmail.add("accounts", "m3", "Our own new email about an invoice", "accounts@co.example", labels=("SENT",))
    c.sync.run()
    return get(c, tickets(c)[0])


def test_an_old_email_is_asked_about_and_can_be_kept_as_billed(client, gmail):  # noqa: F811
    t = old(client, gmail)
    assert len(tickets(client)) == 1 and t["old"] and t["billed_hint"] and len(t["messages"]) == 2 and not t["new_reply"] and "old" in codes(t)
    paid(client, t, 409, giddh=True, no_kyc=True)
    do(client, t, "/drafts", 409, kind="payment_link")
    t = do(client, t, "/already-billed", number="OLD-7", gateway="Stripe", received_on="2026-12-03")
    assert t["status"] == "recorded" and not t["old"] and t["invoice_emailed"] and client.fake.calls == [] and gmail.sent == []


def test_an_old_email_can_still_be_billed(client, gmail):  # noqa: F811
    t = old(client, gmail, "Thanks, we will look at it.")
    assert not t["billed_hint"]
    assert codes(do(client, t, "/still-to-bill")) == ["kyc"]


def test_the_same_words_sent_again_are_not_swallowed(client, gmail):  # noqa: F811
    """31 December 2026 on staging: a second email with the text of the first one, two hours later, was dropped without a word."""
    first(client, gmail)
    client.tickets.change_state(lambda s: s["mailboxes"].append({"email": "two@co.example", "script_id": "two", "auth_id": "y"}))
    gmail.add("two", "copy", date="2026-12-20T10:00:40.000Z")                                    # the first one, in another mailbox
    again(client)
    assert len(tickets(client)) == 1
    gmail.add("accounts", "m2", date="2026-12-20T12:30:00.000Z")                                  # sent again
    gmail.add("two", "copy2", date="2026-12-20T12:30:30.000Z")
    again(client)
    ts = tickets(client)
    assert len(ts) == 2 and [p["code"] for p in ts[0]["problems"]][:1] == ["duplicate"]            # a person decides
    again(client)
    client.tickets.change_state(lambda s: [b.update(seen=[], checked_to=None) for b in s["mailboxes"]])
    again(client)                                                                                # everything read again
    assert len(tickets(client)) == 2
    t = client.tickets.all_tickets()
    assert all({s["mailbox"] for s in x["sources"]} == {"accounts@co.example", "two@co.example"} and len(x["sources"]) == 2 for x in t)
    gmail.add("accounts", "m3", date="2026-12-20T12:33:00.000Z")                                  # clicked Send twice
    again(client)
    assert len(tickets(client)) == 3
