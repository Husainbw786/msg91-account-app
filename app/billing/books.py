"""A ticket's invoice and receipt in Giddh.

  invoice()  makes the invoice (before the payment when the customer needs it first)
  record()   after the payment: the invoice when there is none yet, then the receipt, then the email with the invoice is drafted
  recheck()  looks in Giddh what became of a step that got no clear answer

Each step is saved on the ticket before Giddh is asked, so a double click or a restart never makes a second invoice or receipt."""
from __future__ import annotations

import datetime as dt
import hmac
import logging
import re
import secrets
import threading

from . import giddh, rules, tickets
from .tickets import Refused

log = logging.getLogger("app.billing")
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
STALE = 600                                         # seconds after which a running step means the server stopped
PDF_PATH = "/billing/invoice/"                       # the customer's own link to the invoice
_busy: set[str] = set()
_guard = threading.Lock()


def today() -> str:
    return dt.datetime.now(IST).date().isoformat()


def view(t: dict) -> dict:
    """The Giddh state, with a step that a stopped server left behind shown as unclear."""
    return (t.get("giddh") or {}) if t["id"] in _busy else _settled(t)


def _settled(t: dict) -> dict:
    g = t.get("giddh") or {}
    if g.get("state") == "working" and (tickets.now() - dt.datetime.fromisoformat(g["at"])).total_seconds() > STALE:
        return {**g, "state": "unclear", "error": "The server stopped while Giddh was being updated."}
    return g


def setup(t: dict) -> tuple[str, dict]:
    """(entity, its Giddh settings), or Refused with what is missing."""
    ent = rules.entity_of(t)
    if not ent:
        raise Refused("Choose the customer's country first.")
    e = tickets.settings()["entities"][ent]
    conf, name = e.get("giddh") or {}, e["name"]
    if not giddh.configured(ent):
        raise Refused(f"Giddh is not connected for {name}. An administrator does this in Billing settings.")
    if not conf.get("company") or not conf.get("income"):
        raise Refused(f"{name} is not linked to Giddh yet. An administrator does this in Billing settings.")
    if conf.get("currency") != t.get("currency") and ent in ("UK", "UAE") and t.get("billed_as") == "own":
        if not t.get("rate"):
            raise Refused(f"Enter the exchange rate first: how much {conf.get('currency')} is 1 {t.get('currency')}?")
    elif conf.get("currency") != t.get("currency"):
        raise Refused(f"{name} keeps its books in {conf.get('currency') or 'an unknown currency'}, but this request is in {t.get('currency') or 'no currency'}. Make this invoice in Giddh by hand.")
    if ent == "IN" and conf.get("tax") and not t.get("state"):
        raise Refused("Choose the customer's state. It decides which GST applies.")
    return ent, conf


def linked(ent: str | None, conf: dict) -> bool:
    g = (conf["entities"].get(ent) or {}).get("giddh") if ent else None
    return bool(g and g.get("company") and g.get("income") and giddh.configured(ent))


def _set(tid: str, by: str, note: str | None = None, fields: dict | None = None, **g) -> dict:
    def fn(t):
        t["giddh"] = {**(t.get("giddh") or {}), **g, "at": tickets.now().isoformat()}
        t.update(fields or {})
        return note
    return tickets.change(tid, fn, by)


def _run(tid: str, by: str, steps) -> dict:
    """steps(ticket) with nobody else working on this ticket; what Giddh said is kept on the ticket."""
    with _guard:
        if tid in _busy:
            raise Refused("Giddh is already being updated for this request.")
        _busy.add(tid)
    try:
        t = tickets.get(tid)
        if t is None:
            raise KeyError(tid)
        state = _settled(t).get("state")            # nobody is working on it now: this call holds the place
        if state == "working":
            raise Refused("Giddh was being updated when the server restarted. Wait ten minutes, then click 'Check in Giddh'.")
        if state == "unclear":
            raise Refused("The last step in Giddh got no clear answer. Click 'Check in Giddh' first.")
        return steps(t)
    except giddh.Unclear as exc:
        return _set(tid, by, "Giddh gave no clear answer", state="unclear", error=str(exc))
    except giddh.Refused as exc:
        return _set(tid, by, f"Giddh refused: {exc}", state="failed", error=str(exc))
    finally:
        with _guard:
            _busy.discard(tid)


def _invoice(t: dict, by: str, date: str, site: str) -> dict:
    ent, conf = setup(t)
    _set(t["id"], by, state="working", step="customer", error=None)
    account = (t.get("giddh") or {}).get("account") or giddh.ensure_customer(ent, conf["company"], t)
    due = date if t.get("payment") else (dt.date.fromisoformat(date) + dt.timedelta(days=rules.REMIND_FIRST)).isoformat()
    _set(t["id"], by, state="working", step="invoice", account=account, date=date, company=conf["company"])
    v = giddh.create_invoice(ent, conf, account, t, date, due, t.get("description") or "Services")
    return _keep(t, v, by, site)


def _link(site: str, tid: str, key: str, what: str, number: str) -> str:
    return f"{site}{PDF_PATH}{tid}/{key}/{what}-{re.sub(r'[^A-Za-z0-9.-]+', '-', number)}.pdf"


def _keep(t: dict, v: dict, by: str, site: str) -> dict:
    key = (tickets.get(t["id"]).get("giddh") or {}).get("key") or secrets.token_urlsafe(24)
    ours = _link(site, t["id"], key, "Invoice", v["number"])
    off = abs(v["total"] - t["amount"]) > 2         # a paisa or two is rounding of the tax
    text = f"Giddh's invoice is {rules.show(v['total'], t['currency'])}, but this request is {rules.show(t['amount'], t['currency'])}. Correct it in Giddh, then click 'Check in Giddh'." if off else None
    return _set(t["id"], by, f"Invoice {v['number']} made in Giddh", {"invoice": {"number": v["number"], "url": ours if rules.opens(ours) else v["url"] or t["invoice"].get("url") or ""}},
                key=key, uid=v["uid"], total=v["total"], state="wrong" if off else "invoiced", step="invoice", error=text)


def invoice(tid: str, by: str, site: str = "") -> dict:
    def steps(t):
        if t["status"] not in rules.OPEN:
            raise Refused("This request is already paid or closed.")
        found = rules.problems(t, tickets.settings()["entities"])
        if found:
            raise Refused(found[0]["text"])
        if t["invoice"].get("number"):
            raise Refused("This request already has an invoice.")
        if not t.get("invoice_first"):
            raise Refused("The invoice is made when the payment is confirmed. If this customer needs it before paying, tick that in Details first.")
        return _invoice(t, by, today(), site)
    return _run(tid, by, steps)


def record(tid: str, by: str, site: str = "") -> dict:
    def steps(t):
        p = t.get("payment")
        if t["status"] != "paid" or not p:
            raise Refused("Confirm the payment first.")
        ent, conf = setup(t)
        g = t.get("giddh") or {}
        if t["invoice"].get("number") and not g.get("uid"):
            raise Refused("This invoice was entered by hand, so its receipt has to be made in Giddh by hand too.")
        if p["amount"] != t["amount"]:
            raise Refused("The amount received is different from the invoice. Record this one in Giddh by hand.")
        into = (conf.get("accounts") or {}).get(p["gateway"])
        if not into:
            raise Refused(f"No Giddh account is chosen for {p['gateway']}. An administrator does this in Billing settings.")
        if not g.get("uid"):
            t = _invoice(t, by, min(p["received_on"], today()), site)
        if t["giddh"]["state"] == "wrong":
            return t
        g = t["giddh"]
        if giddh.get_invoice(ent, conf["company"], g["account"], g["uid"])["due"] > 0:
            if g.get("receipt"):
                raise Refused(f"Receipt {g['receipt']} was already made, but Giddh does not count it for invoice {t['invoice']['number']}. Link the two in Giddh, then click 'Record the receipt in Giddh' again.")
            _set(tid, by, state="working", step="receipt", error=None)
            made = giddh.pay(ent, conf, g["account"], t, g["uid"], t["invoice"]["number"], g["total"], p["received_on"], into, " ".join(filter(None, [p["gateway"], p["reference"], f"(request {tid[:8]})"])))
            t = _set(tid, by, receipt=made["number"], receipt_uid=made["uid"])
        return _finish(t, ent, conf, by, site)
    return _run(tid, by, steps)


def _finish(t: dict, ent: str, conf: dict, by: str, site: str) -> dict:
    """Done only when Giddh itself shows nothing left to pay."""
    g = t["giddh"]
    left = giddh.get_invoice(ent, conf["company"], g["account"], g["uid"])["due"]
    if left > 0:
        return _set(t["id"], by, "Giddh still shows the invoice as unpaid", state="unclear", step="receipt", error=f"Giddh still shows {rules.show(left, t['currency'])} to be paid.")
    t = _set(t["id"], by, f"Receipt {g['receipt'] + ' ' if g.get('receipt') else ''}for invoice {t['invoice']['number']} recorded in Giddh", {"status": "recorded", "receipt": _receipt(t, site)}, state="done", step="receipt", error=None)
    kind = "invoice" if not tickets.invoice_emailed(t) and rules.opens(t["invoice"].get("url") or "") else "receipt" if tickets.receipt_due(t) else None
    if kind:
        try:
            return tickets.new_draft(t["id"], kind, False, by)
        except Refused:
            pass
    return t


def _receipt(t: dict, site: str) -> dict | None:
    """Its number and the client's link. Without Giddh's own id (a receipt made by hand, or before this was kept) there is no link."""
    g = t["giddh"]
    if not g.get("receipt"):
        return None
    ours = _link(site, t["id"], g["key"], "Receipt", g["receipt"]) if g.get("receipt_uid") and g.get("key") else ""
    return {"number": g["receipt"], "url": ours if rules.opens(ours) else ""}


def recheck(tid: str, by: str, site: str = "") -> dict:
    """Look, never create: an invoice that was made is taken over; one that was not may then be made again."""
    with _guard:
        if tid in _busy:
            raise Refused("Giddh is being updated right now. Try again in a moment.")
    t = tickets.get(tid)
    if t is None:
        raise KeyError(tid)
    g = view(t)
    if g.get("state") not in ("unclear", "wrong", "failed"):
        raise Refused("There is nothing to check in Giddh.")
    ent, conf = setup(t)
    try:
        if not g.get("uid"):
            if g.get("step") != "invoice":
                return _set(tid, by, "Checked in Giddh: no invoice was made", state="", error=None)
            used = {(o.get("giddh") or {}).get("uid") for o in tickets.all_tickets()}
            found = [v for v in giddh.find_invoices(ent, conf["company"], g["account"], g["date"]) if v["uid"] not in used and abs(v["total"] - t["amount"]) <= 2]
            if len(found) > 1:
                raise Refused("Giddh has several invoices for this customer and amount today. Look there and enter the right number by hand.")
            if not found:
                return _set(tid, by, "Checked in Giddh: no invoice was made", state="", error=None)
            v = giddh.get_invoice(ent, conf["company"], g["account"], found[0]["uid"])
            return _keep(t, {**v, "url": v["url"] or found[0]["url"]}, by, site)
        v = giddh.get_invoice(ent, conf["company"], g["account"], g["uid"])
        if abs(v["total"] - t["amount"]) > 2:
            return _keep(t, v, by, site)
        if v["due"] <= 0 and t["status"] == "paid":
            return _finish(t, ent, conf, by, site)
        return _set(tid, by, "Checked in Giddh: the invoice is there, not paid yet", total=v["total"], state="invoiced", error=None)
    except (giddh.Refused, giddh.Unclear) as exc:
        raise Refused(f"Giddh could not be checked: {exc}")


def undo(tid: str, by: str) -> dict:
    """A payment whose receipt is in Giddh can only be taken back once the receipt is gone there. Otherwise a payment that is
    confirmed again, through another gateway or on another day, would leave the old receipt in the books."""
    t = tickets.get(tid)
    if t is None:
        raise KeyError(tid)
    g = t.get("giddh") or {}
    if t["status"] != "paid" or not g.get("receipt"):
        return tickets.undo(tid, by)
    ent, conf = setup(t)
    try:
        due = giddh.get_invoice(ent, conf["company"], g["account"], g["uid"])["due"]
    except (giddh.Refused, giddh.Unclear) as exc:
        raise Refused(f"Giddh could not be asked about receipt {g['receipt']}: {exc}")
    if due <= 0:
        raise Refused(f"Receipt {g['receipt']} for this payment is in Giddh. Delete it in Giddh first, then undo the payment here, so that the two agree.")
    return tickets.undo(tid, by, receipt_gone=True)


def paid_in_giddh(t: dict) -> bool:
    """Someone recorded the payment in Giddh itself: no reminder then."""
    g = t.get("giddh") or {}
    if not g.get("uid"):
        return False
    ent, conf = setup(t)
    return giddh.get_invoice(ent, conf["company"], g["account"], g["uid"])["due"] <= 0


def pdf(tid: str, key: str, name: str) -> bytes | None:
    """The invoice, or the receipt when the name starts with it, as Giddh prints it now, for whoever has its link. Giddh's own link asks the customer to sign in. None: no such link."""
    t = tickets.get(tid)
    g = (t or {}).get("giddh") or {}
    if not g.get("uid") or not g.get("key") or not hmac.compare_digest(g["key"].encode(), key.encode()):
        return None
    ent = rules.entity_of(t)
    uid, kind = (g.get("receipt_uid"), "receipt") if name.startswith("Receipt-") else (g["uid"], "sales")
    return giddh.pdf(ent, g["company"], uid, kind) if ent and g.get("company") and uid else None
