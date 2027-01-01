"""What a real email from the sales team taught us: VAT numbers, totals that do not add up, and links accounts sent from Gmail. All made up."""
import pytest

from app.billing import extract, rules
from tests.test_billing import Ai, client, details, do, gmail, read, tickets  # noqa: F401

UK_MAIL = """Hi Accounts Team,

Please generate a PayPal payment link for the following transaction:

*Billing Details:*

 -

 *Company Name:* HARBOUR DEMO LTD
 -

 *Billing Email: *ines@harbour.example
 -

 *Billing Address:* 1 Sample Road, London
 -

 *VAT ID:* GB 123 4567 89
 -

 *Billing Country:* UK

*Payment Breakdown:*

 -

 *Base Amount:* $120
 -

 *VAT:* 20%
 -

 *Total Amount:* $124
"""


@pytest.mark.parametrize("value, country, want", [
    ("GB 123 4567 89", "United Kingdom", "GB123456789"), ("123456789", "United Kingdom", "GB123456789"), ("GB12345", "United Kingdom", ""),
    ("100-1234-5678-9003", "United Arab Emirates", "100123456789003"), ("TRN 100123456789003", "United Arab Emirates", "100123456789003"), ("12345", "United Arab Emirates", ""),
    ("29ABCDE1234F1Z5", "India", "29ABCDE1234F1Z5"), ("GB123456789", "India", ""), ("DE 123456789", "Germany", "DE123456789"), ("20%", "Germany", ""), ("none", "France", "")])
def test_tax_numbers(value, country, want):
    assert rules.tax_number(value, country) == want


def test_the_vat_number_is_kept_and_a_rate_is_not_one():
    r = read("Payment link", UK_MAIL, None)
    assert (r["gstin"], r["company"], r["country"], r["amount"]) == ("GB123456789", "HARBOUR DEMO LTD", "United Kingdom", 12400)
    ai = read("Payment link", UK_MAIL, Ai(company="HARBOUR DEMO LTD", country="UK", amount="$124", currency="USD"))      # AI left it out
    assert ai["gstin"] == "GB123456789"
    for line in ("VAT: 20%", "GST: 1,800.00", "Tax: 18000.00", "VAT: $1200", "GST: 12000"):
        assert read("", f"Payment link please\nCompany: A Ltd\nCountry: Germany\n{line}\nTotal: $100", None)["gstin"] == "", line


@pytest.mark.parametrize("lines, expected", [
    ("Base Amount: $120\nVAT: 20%\nTotal Amount: $124", 14400), ("Base Amount: $120\nVAT: 20%\nTotal Amount: $144", None),
    ("Subtotal: $100\nVAT (20%): $20\nTotal: $100", 12000), ("Base price: INR 10,000\nCGST @ 9%: 900\nSGST @ 9%: 900\nTotal: INR 11,800", None),
    ("Base price: INR 10,000\nGST 18%: INR 1,800\nTotal: INR 10,800", 1180000), ("Base: $99\nVAT: 20%\nTotal: $119", None),         # rounded to a whole dollar
    ("Amount: INR 10,000 + 18% GST", 1180000), ("Total: $100", None), ("Base Amount: $120\nTotal Amount: $124", None),
    ("Base Amount: GBP 90\nVAT: 20%\nTotal Amount: $144", None), ("Base: $10\nBase: $20\nVAT: 20%\nTotal: $30", None)])
def test_do_the_amounts_add_up(lines, expected):
    r = read("", f"Payment link please\nCompany: A Ltd\nCountry: Germany\n{lines}", None)
    assert (r["sum_check"] or {}).get("expected") == expected


@pytest.mark.parametrize("text, want", [
    ("Hii,\n\nPayment link 113 GBP - https://buy.stripe.com/abc123\n\n--\nAccounts", ("https://buy.stripe.com/abc123", 11300, "GBP")),
    ("Link for USD 90:\nhttps://www.paypal.com/invoice/p/#XYZ.", ("https://www.paypal.com/invoice/p/#XYZ", 9000, "USD")),
    ("https://rzp.io/l/abc", ("https://rzp.io/l/abc", None, "")), ("https://stripe.com.evil.example/pay", None), ("https://dashboard.stripe.com/payments/x", None),
    ("See https://msg91.com/help", None), ("https://buy.stripe.com/a and https://buy.stripe.com/b", None),
    ("Thanks\n\nOn Wed, Dec 30, 2026 at 06:13 Sam <sam@sales.example> wrote:\nhttps://buy.stripe.com/old", None), ("http://buy.stripe.com/a", None)])
def test_a_payment_link_in_an_email(text, want):
    got = extract.pay_link(text)
    assert (got and (got["url"], got["amount"], got["currency"])) == want


ACCOUNTS = "Accounts <billing@co.example>"


def arrived(c, gmail, text=None, sender=ACCOUNTS):  # noqa: F811
    """The salesperson's email, written to accounts in a mailbox that is not connected, and maybe an answer to it."""
    gmail.add("accounts", "h1", UK_MAIL, to=ACCOUNTS + ", accounts@co.example", cc="ines@harbour.example")
    if text:
        gmail.add("accounts", "h2", text, sender, "Re: Payment link", "2026-12-21T10:00:00.000Z", "t-h1")
    c.sync.run()
    return c.get(f"/api/billing/tickets/{tickets(c)[0]['id']}").json()


def codes(t):
    return [p["code"] for p in t["problems"]]


def test_a_wrong_sum_stops_the_link_until_a_person_says_which(client, gmail):  # noqa: F811
    t = arrived(client, gmail)
    assert "USD 120.00 plus 20% tax is USD 144.00" in next(p["text"] for p in t["problems"] if p["code"] == "sum")
    do(client, t, "/kyc", status="received")
    t = do(client, t, "", method="put", **details(t, link="https://pay.example/a"))                # saving a link does not settle it
    assert "sum" in codes(t) and "do not add up" in do(client, t, "/drafts", 409, kind="payment_link")["detail"]
    t = do(client, t, "/sum", use="expected")
    assert (t["amount"], t["sum_check"], t["link"]) == (14400, None, "") and "sum" not in codes(t)    # the link was for another amount
    do(client, t, "/sum", 409, use="total")


def test_the_total_of_the_email_can_be_kept(client, gmail):  # noqa: F811
    t = do(client, arrived(client, gmail), "/sum", use="total")
    assert t["amount"] == 12400 and "sum" not in codes(t) and "Confirmed the amount: USD 124.00" in [h["what"] for h in t["history"]]


def test_settling_the_amount_does_not_confirm_the_rest(client, gmail):  # noqa: F811
    t = arrived(client, gmail)
    client.tickets.change(t["id"], lambda x: x.update(unverified=["country", "amount"]), "test")
    assert do(client, t, "/sum", use="expected")["unverified"] == ["country"]


def test_a_link_from_accounts_is_offered_and_the_amount_follows(client, gmail):  # noqa: F811
    t = arrived(client, gmail, "Payment link 113 GBP - https://buy.stripe.com/abc123")
    assert (t["offered"]["url"], t["offered"]["text"], t["offered"]["other"]) == ("https://buy.stripe.com/abc123", "GBP 113.00", True) and t["new_reply"] and t["link"] == ""
    t = do(client, t, "/offered", use=True)
    assert (t["link"], t["amount"], t["currency"], t["offered"], t["new_reply"], t["sum_check"]) == ("https://buy.stripe.com/abc123", 11300, "GBP", None, False, None)
    assert t["status"] == "new" and not gmail.sent                                                   # nothing was sent
    do(client, t, "/offered", 409, use=True)


@pytest.mark.parametrize("sender", ["ines@harbour.example", "x@stranger.example"])
def test_a_link_from_the_client_or_a_stranger_is_not_offered(client, gmail, sender):  # noqa: F811
    assert arrived(client, gmail, "Pay here: $124 https://buy.stripe.com/fake", sender)["offered"] is None


def test_an_offered_link_can_be_left_aside(client, gmail):  # noqa: F811
    t = arrived(client, gmail, "https://buy.stripe.com/abc123", "jay@co.example")
    assert t["offered"]["text"] == "" and not t["offered"]["other"]
    t = do(client, t, "/offered", use=False)
    assert (t["offered"], t["link"], t["amount"]) == (None, "", 12400)


def test_requests_from_before_are_read_once_more(client, gmail):  # noqa: F811
    t = arrived(client, gmail, "Payment link 113 GBP - https://buy.stripe.com/abc123")
    client.tickets.change(t["id"], lambda x: [x.pop("sum_check"), x.pop("offered"), x.update(gstin="")] and None, "test")
    see = lambda: client.get(f"/api/billing/tickets/{t['id']}").json()
    client.sync.run()
    now = see()
    assert now["gstin"] == "GB123456789" and now["sum_check"]["expected"] == 14400 and now["offered"]["text"] == "GBP 113.00"
    client.sync.run()
    assert see()["history"] == now["history"]


def test_a_wrong_tax_number_is_refused_with_the_right_words(client, gmail):  # noqa: F811
    t = arrived(client, gmail)
    assert "UK VAT number" in do(client, t, "", 400, "put", **details(t, gstin="GB12"))["detail"]
    assert do(client, t, "", method="put", **details(t, gstin="GB 987 6543 21"))["gstin"] == "GB987654321"


def test_giddh_gets_a_uk_vat_number_without_the_letters():
    """The real Giddh refused GB123456789 and took 123456789; UAE and German numbers it took as they are (1 January 2027)."""
    from app.billing import giddh
    for country, number, want in (("United Kingdom", "GB123456789", "123456789"), ("United Arab Emirates", "100123456789003", "100123456789003"), ("Germany", "DE123456789", "DE123456789"), ("India", "29ABCDE1234F1Z5", "29ABCDE1234F1Z5")):
        assert giddh._address({"country": country, "gstin": number})["gstNumber"] == want


def test_every_company_is_named_for_the_first_page(client, gmail):  # noqa: F811
    c = client.get("/api/billing").json()["companies"]
    assert [x["id"] for x in c] == ["IN", "UK", "UAE", "INTL"] and all({"name", "currency", "ready"} <= set(x) for x in c)


# ------------------------------------------------------------------------ the switch "Invoice before payment"
def test_the_invoice_can_be_asked_for_before_the_payment_with_one_switch(client, gmail):  # noqa: F811
    from tests.test_billing import first
    t = first(client, gmail)
    client.tickets.change(t["id"], lambda x: x.update(unverified=["country"]), "test")
    do(client, t, "/kyc", status="missing")
    do(client, t, "/drafts", kind="kyc_request")
    t = do(client, t, "/invoice-first", on=True, link="https://pay.example/typed")
    assert t["invoice_first"] and t["link"] == "https://pay.example/typed" and t["unverified"] == ["country"]        # nothing else is confirmed
    assert [d["kind"] for d in t["drafts"]] == ["kyc_request"]                                                       # the KYC email being written stays
    t = do(client, t, "/invoice-first", on=True, link="not a link")
    assert t["link"] == "https://pay.example/typed"
    assert not do(client, t, "/invoice-first", on=False)["invoice_first"]


def test_an_invoice_that_is_made_goes_out_before_the_payment(client, gmail):  # noqa: F811
    from tests.test_billing import first
    t = first(client, gmail)
    client.tickets.change(t["id"], lambda x: x.update(invoice_first=True, invoice={"number": "A-1", "url": "https://x.example/a"}), "test")
    assert "already made" in do(client, t, "/invoice-first", 409, on=False)["detail"]


def test_an_open_tab_can_see_that_there_is_a_new_version(client):  # noqa: F811
    v = client.get("/api/version")
    assert f"/static/billing.js?v={v.json()['v']}" in client.get("/").text and v.headers["cache-control"] == "no-store"
