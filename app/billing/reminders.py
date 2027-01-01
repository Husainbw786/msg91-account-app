"""Automatic reminders for invoices that went out before the payment: to the customer, with the salesperson in copy.

A payment link without an invoice is only suggested for a reminder; a person sends that one. Off until an administrator turns them on. Runs after every email check, in office hours. A reminder is held back when the
customer has just written, when Giddh already shows the money, after REMIND_MAX of them, or when an earlier one is unclear."""
from __future__ import annotations

import datetime as dt
import logging
from typing import Callable

from . import books, rules, tickets

log = logging.getLogger("app.billing")
OPENS, CLOSES = 10, 18                              # IST; not on Sundays
BY = "automatic reminder"


def office_hours(now: dt.datetime) -> bool:
    return now.weekday() != 6 and OPENS <= now.hour < CLOSES


def run(late: Callable[[], bool], now: dt.datetime | None = None) -> int:
    if not tickets.settings()["auto_reminders"] or not office_hours(now or dt.datetime.now(books.IST)):
        return 0
    sent = 0
    for t in tickets.all_tickets():
        if late():
            break
        done = sum(d["kind"] == "reminder" and d["state"] == "sent" for d in t["drafts"])
        if t["status"] != "invoice_sent" or not rules.reminder_due(t, tickets.now()) or t["new_reply"] or done >= rules.REMIND_MAX or not t.get("email") or not tickets.mailbox_for(t):
            continue
        if any(tickets.settle(d)["state"] in ("draft", "failed", "sending", "unknown") for d in t["drafts"]):
            continue                                # a person is working on an email of this request, or has to look at one
        try:
            if books.paid_in_giddh(t):
                tickets.change(t["id"], lambda x: x["giddh"].update(paid=True) or "Giddh shows this invoice as paid", BY)
                continue
            t = tickets.new_draft(t["id"], "reminder", True, BY)
            d = next(d for d in t["drafts"] if d["state"] == "draft")
            t = tickets.send(t["id"], d["id"], d["to"], d["cc"], d["body"], BY)
            sent += next(x["state"] for x in t["drafts"] if x["id"] == d["id"]) == "sent"
        except Exception:                           # one request must not stop the others
            log.exception("billing: reminder for %s", t["id"])
    return sent
