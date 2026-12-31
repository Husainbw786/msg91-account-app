"""The columns people read in the DB Dash table, next to `data`, which holds the whole record for the app.

Filled again on every change and never read back: correcting a column in DB Dash does not change the request."""
from __future__ import annotations

import datetime as dt

from . import rules

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
COLUMNS = ("record", "status", "customer", "company", "email", "country", "state", "address", "gstin", "description", "currency", "amount", "billed_by", "kyc",
           "requested_by", "received_on", "payment_link", "payment_link_sent_on", "payment_link_sent_to", "invoice_number", "invoice_link", "invoice_sent_on",
           "invoice_sent_to", "reminders_sent", "amount_received", "paid_on", "paid_through", "payment_reference", "receipt_number", "receipt_link", "receipt_sent_on", "last_change", "changed_on")
STATUS = {"new": "New", "link_sent": "Payment link sent", "invoice_sent": "Invoice sent, waiting for payment", "paid": "Paid", "recorded": "Recorded in Giddh", "closed": "Closed without billing"}
KYC = {"received": "Received", "waived": "Continued without it"}


def _when(value) -> str:
    """Saved times are UTC; people read India time."""
    try:
        d = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return str(value or "")
    return (d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)).astimezone(IST).strftime("%Y-%m-%d %H:%M")


def _money(minor) -> str:
    return f"{minor / 100:.2f}" if isinstance(minor, (int, float)) else ""


def row(doc: dict, settings: dict | None) -> dict[str, str]:
    """Every column of one record; "" clears what no longer holds."""
    kind, out = str(doc.get("kind") or ""), dict.fromkeys(COLUMNS, "")
    names = {k: ((settings or {}).get("entities") or {}).get(k, {}).get("name") or v["name"] for k, v in rules.DEFAULT_ENTITIES.items()}
    if kind == "billing_link":
        out.update(record="Saved payment link", status="Removed" if doc.get("removed") else "In use", billed_by=names.get(doc.get("entity")), currency=doc.get("currency"), amount=_money(doc.get("amount")), payment_link=doc.get("url"))
    elif kind in ("billing_client", "billing_ticket"):
        out.update({k: doc.get(k) for k in ("customer", "company", "email", "country", "state", "address", "gstin")}, record="Client", kyc=KYC.get((doc.get("kyc") or {}).get("status"), "Not received"))
        if kind == "billing_ticket":
            out.update(_request(doc, names))
    else:
        out["record"] = "App settings"
    return {k: str(v or "") for k, v in out.items()}


def _request(t: dict, names: dict) -> dict:
    first, inv, pay = (t.get("messages") or [{}])[0], t.get("invoice") or {}, t.get("payment") or {}
    last = (t.get("history") or [{}])[-1]
    sent = {k: [d for d in t.get("drafts") or [] if d.get("kind") == k and d.get("state") == "sent"] for k in ("payment_link", "invoice", "reminder")}
    rec = t.get("receipt") or {}
    with_receipt = [d for d in t.get("drafts") or [] if d.get("state") == "sent" and rec.get("url") and rec["url"] in (d.get("body") or "")]
    link, mail = (sent[k][-1] if sent[k] else {} for k in ("payment_link", "invoice"))
    return {"record": "Request", "status": STATUS.get(t.get("status"), t.get("status")), "description": t.get("description"), "currency": t.get("currency"), "amount": _money(t.get("amount")),
            "billed_by": names.get(rules.entity_of(t)), "requested_by": first.get("from"), "received_on": _when(t.get("received_at") or t.get("created_at")),
            "payment_link": t.get("link"), "payment_link_sent_on": _when(link.get("sent_at")), "payment_link_sent_to": link.get("to"),
            "invoice_number": inv.get("number"), "invoice_link": inv.get("url"), "invoice_sent_on": _when(mail.get("sent_at")), "invoice_sent_to": mail.get("to"),
            "reminders_sent": len(sent["reminder"]) or "", "amount_received": _money(pay.get("amount")), "paid_on": pay.get("received_on"), "paid_through": pay.get("gateway"),
            "payment_reference": pay.get("reference"), "receipt_number": (t.get("giddh") or {}).get("receipt"), "receipt_link": rec.get("url"),
            "receipt_sent_on": _when(with_receipt[-1].get("sent_at")) if with_receipt else "", "last_change": last.get("what"), "changed_on": _when(last.get("at"))}
