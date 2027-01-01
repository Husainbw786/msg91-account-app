"""What the end-to-end test of 1 January 2027 found: receipts that no longer fit, odd dates and references, and links nobody pays. All made up."""
import datetime as dt

from tests.test_billing import D, MAIL, again, do, first, paid, send, tickets
from tests.test_billing import gmail  # noqa: F401
from tests.test_billing_giddh import client  # noqa: F401


def test_a_payment_is_taken_back_only_when_its_receipt_is_gone_in_giddh(client, gmail):  # noqa: F811
    """Confirmed again through PayPal, the app used to say PayPal while Giddh kept the Stripe receipt."""
    t = paid(client, send(client, first(client, gmail), "payment_link"), giddh=True)
    old = t["receipt"]["number"]
    assert do(client, t, "/undo")["status"] == "paid"
    assert f"Receipt {old}" in do(client, t, "/undo", 409)["detail"] and client.get(f"/api/billing/tickets/{t['id']}").json()["status"] == "paid"
    for v in client.fake.vouchers.values():                                                  # deleted in Giddh: the invoice is unpaid again
        v.update(balanceTotal={"amountForAccount": 150}, status="UNPAID")
    t = do(client, t, "/undo")
    assert t["status"] == "link_sent" and t["receipt"] is None and t["invoice"]["number"]
    t = paid(client, t, gateway="PayPal", giddh=True)
    assert t["status"] == "recorded" and t["receipt"]["number"] != old and client.fake.calls.count("invoice") == 1 and client.fake.calls.count("pay") == 2


def test_without_a_receipt_a_payment_is_taken_back_at_once(client, gmail):  # noqa: F811
    t = paid(client, send(client, first(client, gmail), "payment_link"))
    assert do(client, t, "/undo")["status"] == "link_sent" and client.fake.calls == []


def test_a_date_long_ago_has_to_be_confirmed(client, gmail):  # noqa: F811
    t = first(client, gmail)
    ago = (dt.date.fromisoformat(D("2026-12-20")[:10]) - dt.timedelta(days=365)).isoformat()
    assert paid(client, t, 409, received_on=ago)["detail"].startswith("Please check: The payment date")
    near = (dt.date.fromisoformat(D("2026-12-20")[:10]) - dt.timedelta(days=10)).isoformat()    # paid first, asked for the invoice later
    assert paid(client, t, received_on=near)["status"] == "paid"
    do(client, t, "/undo")
    assert paid(client, t, received_on=ago, sure=True)["status"] == "paid"


def test_a_reference_used_before_has_to_be_confirmed(client, gmail):  # noqa: F811
    paid(client, first(client, gmail), reference="pi_123")
    gmail.add("accounts", "m2", MAIL.replace("Nordlicht Test GmbH", "Other Demo Ltd").replace("maya@nordlicht", "o@other").replace("Maya Fischer", "Otto"), subject="Other")
    again(client)
    u = next(x for x in tickets(client) if x["company"] == "Other Demo Ltd")
    do(client, u, "/kyc", status="received")
    said = paid(client, u, 409, reference="PI_123")["detail"]
    assert said.startswith("Please check: ") and "Maya Fischer" in said
    assert paid(client, u, gateway="PayPal", reference="pi_123")["status"] == "paid"            # another gateway has its own numbers
    do(client, u, "/undo")
    assert paid(client, u, reference="pi_123", sure=True)["payment"]["reference"] == "pi_123"


def older(c, t, days):
    def fn(x):
        for d in x["drafts"]:
            if d.get("sent_at"):
                d["sent_at"] = (dt.datetime.fromisoformat(d["sent_at"]) - dt.timedelta(days=days)).isoformat()
    c.tickets.change(t["id"], fn, "test")


def test_a_link_nobody_pays_is_suggested_for_a_reminder_but_never_sent_alone(client, gmail):  # noqa: F811
    from app.billing import reminders
    client.tickets.save_settings({"auto_reminders": True})
    t = send(client, first(client, gmail), "payment_link")
    see = lambda: client.get(f"/api/billing/tickets/{t['id']}").json()
    assert not see()["reminder_due"]
    older(client, t, 6)
    assert see()["reminder_due"]
    n, noon = len(gmail.sent), dt.datetime(2026, 12, 30, 12, tzinfo=reminders.books.IST)
    assert reminders.run(lambda: False, noon) == 0 and len(gmail.sent) == n
    t = send(client, t, "reminder")
    assert "https://pay.example/150" in gmail.sent[-1][1]["messageBody"] and not see()["reminder_due"]
    older(client, t, 4)
    assert see()["reminder_due"] and not do(client, t, "/reminders", on=False)["reminder_due"]
