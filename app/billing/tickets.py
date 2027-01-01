"""Billing tickets: one document per request in the "billing" collection, and the only code that changes them.

  new -> link_sent (or invoice_sent, when the customer needs the invoice first) -> paid -> recorded.   closed = not billed

Every change goes through change(), one at a time, and is written to the ticket's history with who did it. An email is
marked "sending" and saved before it goes out, so a double click or a restart can never send it twice."""
from __future__ import annotations

import datetime as dt
import threading
import uuid
from typing import Callable, Optional

from ..store import get_store
from . import clients, drafts, mail, rules

COLL, LINKS = "billing", "billing_links"
TICKET, SETTINGS, STATE, LINK = "billing_ticket", "billing_settings", "billing_state", "billing_link"
DETAILS = ("customer", "company", "email", "country", "state", "address", "gstin", "currency", "amount", "description", "invoice_first")
SAME_DAYS, OLD_DAYS = 30, 14                       # same client and amount within: maybe the same request; older on arrival: an old email
EARLY_DAYS = 30                                     # a payment this long before its request is probably a wrong date
ASK = "Please check: "                              # a refusal that starts like this can be answered with "it is right"
SENDING_LIMIT = 600                                 # seconds after which "sending" means the server stopped midway
_lock = threading.RLock()


class Refused(ValueError):
    """What was asked cannot be done; the text says why, for the person."""


def now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


# ------------------------------------------------------------------------ settings and mailbox state
def settings() -> dict:
    s = get_store().get(COLL, "billing-settings") or {}
    ents = {k: {**v, **((s.get("entities") or {}).get(k) or {})} for k, v in rules.DEFAULT_ENTITIES.items()}
    return {"kind": SETTINGS, "entities": ents, "senders": s.get("senders") or [], "auto_reminders": bool(s.get("auto_reminders")), "start_from": s.get("start_from") or ""}


def save_settings(s: dict) -> None:
    """links, when given, are the whole list and go to their own table."""
    with _lock:
        s = dict(s)
        if "links" in s:
            _save_links(s.pop("links"))
        get_store().put(COLL, "billing-settings", {**settings(), **s, "kind": SETTINGS})


def links() -> list[dict]:
    out = [x for x in get_store().list(LINKS) if x.get("kind") == LINK and not x.get("removed")]
    return sorted(({k: x[k] for k in ("entity", "currency", "amount", "url")} for x in out), key=lambda x: (rules.ENTITIES.index(x["entity"]), x["currency"], x["amount"]))


def _save_links(new: list[dict]) -> None:
    """One row per company, currency and amount. A removed link stays in the table, marked as removed."""
    key, have = (lambda x: f"link-{x['entity']}-{x['currency']}-{x['amount']}"), {}
    for x in get_store().list(LINKS):
        if x.get("kind") == LINK:
            have[key(x)] = x
    want = {key(x): {**x, "kind": LINK, "removed": False} for x in new}
    for k in {**have, **want}:
        row = want.get(k) or {**have[k], "removed": True}
        if row != have.get(k):
            get_store().put(LINKS, k, row)


def state() -> dict:
    s = get_store().get(COLL, "billing-state") or {}
    return {"kind": STATE, "mailboxes": s.get("mailboxes") or [], "skipped": s.get("skipped") or [], "dropped": s.get("dropped") or []}


def change_state(fn: Callable[[dict], None]) -> None:
    with _lock:
        s = state()
        fn(s)
        get_store().put(COLL, "billing-state", s)


# ------------------------------------------------------------------------ tickets
def get(tid: str) -> Optional[dict]:
    t = get_store().get(COLL, tid)
    return t if t and t.get("kind") == TICKET else None


def all_tickets() -> list[dict]:
    out = [t for t in get_store().list(COLL) if t.get("kind") == TICKET]
    out.sort(key=lambda t: t.get("received_at") or t["created_at"], reverse=True)
    return out


def _save(t: dict) -> None:
    t["updated_at"] = now().isoformat()
    get_store().put(COLL, t["id"], t)


def _note(t: dict, by: str, what: str) -> None:
    t["history"].append({"at": now().isoformat(), "by": by, "what": what})


def _age(date: Optional[str]) -> float:
    return (now() - dt.datetime.fromisoformat(date)).total_seconds() / 86400 if date else 0


def same_as(t: dict) -> str:
    """Another request of the same client for the same amount, not long before or after: it may be the same one sent again."""
    if not t.get("amount"):
        return ""
    name = lambda x: clients._name(x.get("company") or x.get("customer"))
    for o in all_tickets():
        if o["id"] == t["id"] or o["status"] == "closed" or (o.get("amount"), o.get("currency")) != (t["amount"], t.get("currency")):
            continue
        if (o["client_id"] == t["client_id"] if o.get("client_id") and t.get("client_id") else name(o) and name(o) == name(t)) \
                and abs(_age(o.get("received_at")) - _age(t.get("received_at"))) <= SAME_DAYS:
            return o["id"]
    return ""


def create(tid: str, message: dict, source: Optional[dict], fields: dict, by: str) -> dict:
    """message: {from, to, cc, subject, date, text, url, fp}; source: {mailbox, thread_id} or None when it was pasted."""
    with _lock:
        have = get(tid)
        if have:
            return have
        t = {"id": tid, "kind": TICKET, "created_at": now().isoformat(), "received_at": message.get("date"), "status": "new",
             **{k: fields.get(k) for k in DETAILS}, "unverified": fields.get("unverified") or [], "read_by": fields.get("read_by"),
             "client_id": None, "kyc": None, "kyc_docs": False, "link": "", "messages": [message], "sources": [source] if source else [], "new_reply": False,
             "drafts": [], "payment": None, "invoice": {"number": "", "url": ""}, "giddh": None, "no_reminders": False,
             "billed_as": "", "rate": None, "maybe_same": "", "separate": False, "old": bool(source) and _age(message.get("date")) > OLD_DAYS, "billed_hint": False,
             "reply_amounts": [], "sum_check": fields.get("sum_check"), "offered": None, "history": []}
        clients.link(t)
        t["maybe_same"] = same_as(t)
        t["link"] = suggest_link(t)
        _note(t, by, "Ticket created from an email" if source else "Ticket created from pasted text")
        _save(t)
        return t


def change(tid: str, fn: Callable[[dict], Optional[str]], by: str) -> dict:
    """fn changes the ticket and returns the line for its history (None: nothing worth noting)."""
    with _lock:
        t = get(tid)
        if t is None:
            raise KeyError(tid)
        what = fn(t)
        if what:
            _note(t, by, what)
        _save(t)
        return t


def _open(t: dict) -> None:
    if t["status"] not in rules.OPEN:
        raise Refused("This request is already paid or closed.")


def suggest_link(t: dict) -> str:
    """A saved link for exactly this company, currency and amount."""
    ent = rules.entity_of(t)
    return next((x["url"] for x in links() if (x["entity"], x["currency"], x["amount"]) == (ent, t.get("currency"), t.get("amount"))), "")


def set_details(tid: str, fields: dict, by: str, confirm: bool = True) -> dict:
    """Saving also confirms what could not be checked against the email. A link belongs to one amount and company: when
    those change, the old link goes, a saved one for the new amount is put in, and a link already sent no longer counts.
    confirm=False: only these fields were looked at, the rest still has to be confirmed."""
    def fn(t):
        _open(t)
        old_link = t["link"]
        changed = [k for k in DETAILS if k in fields and fields[k] != t.get(k)]
        money = bool(set(changed) & {"country", "currency", "amount"})
        sent = {d["kind"] for d in t["drafts"] if d["state"] == "sent"}
        if money and "invoice" in sent:
            raise Refused("The invoice has already gone out, so its country, currency and amount cannot change. Close this request and start a new one.")
        g = t.get("giddh") or {}
        if money and (g.get("uid") or g.get("state") in ("working", "unclear")):
            raise Refused("The invoice is already in Giddh, so its country, currency and amount cannot change here.")
        t.update({k: fields[k] for k in changed})
        if set(changed) & {"country", "currency"}:
            t["billed_as"], t["rate"] = "", None
        who = t.get("client_id")
        clients.link(t)
        if money or t["client_id"] != who:
            t["maybe_same"], t["separate"] = same_as(t), False
        link = fields.get("link", old_link)
        t["link"] = ("" if money and link == old_link else link) or suggest_link(t)
        if changed or t["link"] != old_link:        # unsent emails quote the old details
            t["drafts"] = [d for d in t["drafts"] if d["state"] not in ("draft", "failed")]
        if "amount" in changed:
            t["sum_check"] = None
        confirmed = t["unverified"]
        t["unverified"] = [] if confirm else [f for f in confirmed if f not in fields]
        what = [*changed, *(["payment link"] if t["link"] != old_link else [])]
        if money and t["status"] == "link_sent":
            t["status"] = "new"
            return "Changed " + ", ".join(what) + ". The payment link sent earlier was for the old details, so a new one has to go out"
        return "Changed " + ", ".join(what) if what else "Confirmed the details" if confirmed else None
    return change(tid, fn, by)


def set_invoice_first(tid: str, on: bool, link: str, by: str) -> dict:
    """The client needs the invoice before paying, or does not. link: what stands in the box, so that it is not lost."""
    def fn(t):
        _open(t)
        if not on and t["invoice"].get("number"):
            raise Refused("The invoice is already made, so it goes out before the payment.")
        if rules.is_link(link):
            t["link"] = link
        if bool(t.get("invoice_first")) == on:
            return None
        t["invoice_first"] = on
        t["drafts"] = [d for d in t["drafts"] if d["state"] not in ("draft", "failed") or d["kind"] not in ("payment_link", "invoice")]
        return "The client needs the invoice before paying" if on else "The invoice follows after the payment"
    return change(tid, fn, by)


def settle_sum(tid: str, use: str, by: str) -> dict:
    """The amounts of the email did not add up: a person takes the worked-out total ("expected") or keeps the one it asks for."""
    with _lock:
        t = get(tid)
        if t is None:
            raise KeyError(tid)
        if not t.get("sum_check"):
            raise Refused("There is nothing to settle about the amount.")
        if use == "expected":
            return set_details(tid, {"amount": t["sum_check"]["expected"]}, by, confirm=False)
        return change(tid, lambda x: x.update(sum_check=None, unverified=[f for f in x["unverified"] if f != "amount"]) or f"Confirmed the amount: {rules.show(x['amount'], x.get('currency') or '')}", by)


def offered(t: dict) -> Optional[dict]:
    """A payment link that our accounts team wrote in the conversation and that is not used here yet."""
    o = t.get("offered")
    if not o or t["status"] != "new" or o["url"] == t.get("link") or any(o["url"] in d["body"] for d in t["drafts"]):
        return None
    return {**o, "other": bool(o.get("amount")) and (o["amount"], o["currency"]) != (t.get("amount"), t.get("currency")),
            "text": rules.show(o["amount"], o["currency"]) if o.get("amount") else ""}


def take_offered(tid: str, use: bool, by: str) -> dict:
    """Use the link of the email. It is for one amount, so the request follows that amount when it is another one."""
    with _lock:
        t = get(tid)
        if t is None:
            raise KeyError(tid)
        o = offered(t)
        if not o:
            raise Refused("There is no payment link to take over.")
        if use:
            set_details(tid, {"link": o["url"], **({"amount": o["amount"], "currency": o["currency"]} if o["other"] else {})}, by, confirm=False)
        seen = not any(not m.get("own") and (m.get("date") or "") > o["at"] for m in t["messages"])

        def fn(x):
            x["offered"] = None
            if use and seen:                        # that email was the news
                x.update(new_reply=False, reply_amounts=[])
            return None if use else "The payment link in the email is not used"
        return change(tid, fn, by)


def set_kyc(tid: str, status: str, by: str) -> dict:
    """received and missing are about the client, so they count for all its open requests. waived is for this request only."""
    said = {"received": "KYC received", "waived": "Continued without KYC", "missing": "KYC marked as missing"}

    def fn(t):
        if status == "received" and t.get("kyc_docs"):  # the new email was the one with the documents
            t["new_reply"], t["reply_amounts"] = False, []
        t["kyc"], t["kyc_docs"] = {"status": status, "by": by, "at": now().isoformat()}, False
        return said[status]
    with _lock:
        t = change(tid, fn, by)
        if status != "waived" and t.get("client_id"):
            client_kyc(t["client_id"], status, by, skip=tid)
        return t


def who_bills(tid: str, who: str, by: str) -> dict:
    """A UK or UAE client who pays in another currency: billed by its own company ("own") or by the USD company ("INTL")."""
    def fn(t):
        _open(t)
        if rules.entity_for(t.get("country")) not in ("UK", "UAE"):
            raise Refused("This choice is only for clients in the UK and the UAE.")
        if (t.get("giddh") or {}).get("uid") or t["invoice"].get("number"):
            raise Refused("There is already an invoice, so the company cannot change.")
        if t.get("billed_as") != who:
            t["billed_as"], t["link"] = who, ""
            t["link"] = suggest_link(t)
            t["drafts"] = [d for d in t["drafts"] if d["state"] not in ("draft", "failed")]
            t["status"] = "new"                     # a link that already went out was another company's
        return f"Billed by {settings()['entities'][rules.entity_of(t)]['name']}"
    return change(tid, fn, by)


def set_rate(tid: str, rate: float, by: str) -> dict:
    def fn(t):
        t["rate"] = rate
        return f"Exchange rate: 1 {t.get('currency')} = {rate:g}"
    return change(tid, fn, by)


def settle_same(tid: str, by: str) -> dict:
    return change(tid, lambda t: t.update(separate=True) or "Confirmed: a separate order, not the same request again", by)


def still_to_bill(tid: str, by: str) -> dict:
    return change(tid, lambda t: t.update(old=False) or "Old email: still to be billed", by)


def already_billed(tid: str, number: str, gateway: str, received_on: str, by: str) -> dict:
    """An old email whose billing was finished before this dashboard: kept for the record, nothing goes to Giddh or to anyone."""
    with _lock:
        def fn(t):
            _open(t)
            ent = rules.entity_of(t)
            if not (ent and t.get("amount") and t.get("currency")):
                raise Refused("Complete the country, currency and amount first.")
            if any(o["id"] != tid and rules.entity_of(o) == ent and o["invoice"].get("number", "").lower() == number.lower() for o in all_tickets()):
                raise Refused(f"Invoice {number} is already on another request.")
            t["payment"] = {"amount": t["amount"], "gateway": gateway, "reference": "", "received_on": received_on, "by": by, "at": now().isoformat()}
            t["invoice"] = {"number": number, "url": t["invoice"].get("url") or ""}
            t.update(status="recorded", old=False, before=True, new_reply=False, reply_amounts=[], drafts=[d for d in t["drafts"] if d["state"] == "sent"])
            return f"Already billed before this dashboard: invoice {number}"
        return change(tid, fn, by)


def client_kyc(cid: str, status: str, by: str, skip: str = "") -> dict:
    with _lock:
        c = clients.get(cid)
        if c is None:
            raise KeyError(cid)
        c["kyc"] = {"status": status, "by": by, "at": now().isoformat()}
        clients.save(c)
        for t in all_tickets():
            if t.get("client_id") == cid and t["id"] != skip and t["status"] in rules.OPEN and t["kyc"]["status"] not in ("waived", status):
                change(t["id"], lambda x: x.update(kyc=dict(c["kyc"]), kyc_docs=False) or f"KYC of this client: {status}", by)
        return c


# ------------------------------------------------------------------------ emails
def invoice_emailed(t: dict) -> bool:
    return bool(t.get("before")) or any(d["kind"] == "invoice" and d["state"] == "sent" for d in t["drafts"])


def receipt_due(t: dict) -> bool:
    """There is a receipt the client has not been sent yet."""
    url = (t.get("receipt") or {}).get("url")
    return bool(url) and t["status"] == "recorded" and not any(d["state"] == "sent" and url in d["body"] for d in t["drafts"])


def _check_can_send(t: dict, kind: str) -> None:
    if kind not in ("invoice", "receipt") or t["status"] == "closed":    # these also go out after the payment
        _open(t)
    if kind in ("payment_link", "invoice") and t["status"] in rules.OPEN:
        found = rules.problems(t, settings()["entities"])
        if found:
            raise Refused(found[0]["text"])
    if kind == "payment_link" and t.get("invoice_first") and not t["invoice"].get("number"):
        raise Refused("This customer needs the invoice before paying. Create the invoice first, then send the invoice email: it has the payment link in it too.")
    if kind == "payment_link" and not rules.is_link(t.get("link") or ""):
        raise Refused("Add the payment link first. It must start with https://")
    if kind == "receipt" and not (t["status"] == "recorded" and (t.get("receipt") or {}).get("url")):
        raise Refused("There is no receipt from Giddh to send yet.")
    if kind == "invoice" and not (t["invoice"].get("number") and rules.opens(t["invoice"].get("url") or "")):
        raise Refused("Add the invoice number and the link to the invoice first.")
    if kind == "kyc_request" and rules.kyc_ok(t):
        raise Refused("KYC is already settled for this request.")
    if kind == "reminder" and t["status"] == "new":
        raise Refused("Nothing has been sent to this customer yet, so there is nothing to remind them of.")
    if any(d["kind"] == kind and settle(d)["state"] in ("sending", "unknown") for d in t["drafts"]):
        raise Refused("An earlier email of this kind may already have gone out. Settle that one first.")


def recipients(t: dict) -> tuple[str, str]:
    """Reply to whoever wrote, keeping the others on the email in copy (our own mailboxes left out)."""
    from email.utils import getaddresses
    ours = {m["email"] for m in state()["mailboxes"]}
    first = t["messages"][0]
    to = [a.lower() for _, a in getaddresses([first.get("from") or ""]) if "@" in a]
    rest = [a.lower() for _, a in getaddresses([first.get("to") or "", first.get("cc") or ""]) if "@" in a]
    return ", ".join(to), ", ".join(dict.fromkeys(a for a in rest if a not in ours and a not in to))


def new_draft(tid: str, kind: str, to_customer: bool, by: str) -> dict:
    def fn(t):
        _check_can_send(t, kind)
        ent = rules.entity_of(t)
        company = settings()["entities"][ent]["name"] if ent else ""
        to, cc = recipients(t)
        customer = (t.get("email") or "").lower()
        if to_customer and customer not in to.split(", "):
            if not customer:
                raise Refused("Add the customer's email address first.")
            to, cc = customer, ", ".join(a for a in dict.fromkeys((to + ", " + cc).split(", ")) if a and a != customer)
        t["drafts"] = [d for d in t["drafts"] if d["state"] != "draft"]      # one open draft at a time
        t["drafts"].append({"id": str(uuid.uuid4()), "kind": kind, "state": "draft", "to": to, "cc": cc, "created_by": by,
                            "body": drafts.body(kind, t, company, bool(customer) and customer in to.split(", "))})
        return None
    return change(tid, fn, by)


def _draft(t: dict, did: str) -> dict:
    d = next((d for d in t["drafts"] if d["id"] == did), None)
    if d is None:
        raise Refused("This draft was replaced. Reload the page.")
    return d


def settle(d: dict) -> dict:
    """An email left "sending" by a server that stopped: nobody knows whether it went out."""
    if d["state"] == "sending" and (now() - dt.datetime.fromisoformat(d["sent_at"])).total_seconds() > SENDING_LIMIT:
        return {**d, "state": "unknown", "error": "The server stopped while sending."}
    return d


def discard(tid: str, did: str, by: str) -> dict:
    """An email that was written but not sent, taken away again."""
    def fn(t):
        d = _draft(t, did)
        if d["state"] not in ("draft", "failed"):
            raise Refused("This email was already sent, or is being sent now.")
        t["drafts"] = [x for x in t["drafts"] if x["id"] != did]
    return change(tid, fn, by)


def _sent(t: dict, d: dict, how: str) -> str:
    d.update(state="sent", error=None, sent_at=now().isoformat())
    if d["kind"] == "invoice":
        t["status"] = "invoice_sent" if t["status"] in rules.OPEN else t["status"]
    elif d["kind"] == "payment_link" and t["status"] == "new":
        t["status"] = "link_sent"
    return f"{drafts.KINDS[d['kind']]} email {how} to {d['to']}"


def _fill(t: dict, did: str, to: str, cc: str, body: str) -> dict:
    d = _draft(t, did)
    if d["state"] != "draft" and d["state"] != "failed":
        raise Refused("This email was already sent, or is being sent now.")
    _check_can_send(t, d["kind"])
    if d["kind"] == "payment_link" and t["link"] not in body:
        raise Refused("The email no longer contains the payment link.")
    if d["kind"] == "invoice" and (t["invoice"]["number"] not in body or t["invoice"]["url"] not in body):
        raise Refused("The email no longer contains the invoice number and link.")
    if d["kind"] in ("invoice", "receipt") and t["status"] == "recorded" and (t.get("receipt") or {}).get("url") and t["receipt"]["url"] not in body:
        raise Refused("The email no longer contains the link to the receipt.")
    d.update(to=to, cc=cc, body=body)
    return d


def mailbox_for(t: dict) -> Optional[tuple[dict, str]]:
    """The connected mailbox that received this request, and the conversation to answer in."""
    boxes = {m["email"]: m for m in state()["mailboxes"]}
    return next(((boxes[s["mailbox"]], s["thread_id"]) for s in t["sources"] if s["mailbox"] in boxes), None)


def send(tid: str, did: str, to: str, cc: str, body: str, by: str) -> dict:
    where = {}

    def start(t):
        d = _fill(t, did, to, cc, body)
        found = mailbox_for(t)
        if not found:
            raise Refused("No connected mailbox received this request. Send the email yourself, then click 'I sent it myself'.")
        where["box"], where["thread"] = found
        key = (t.get("giddh") or {}).get("key")
        files = {"invoice": ("invoice", "receipt"), "receipt": ("receipt",)}.get(d["kind"], ())
        urls = [(t.get(f) or {}).get("url") or "" for f in files]
        where["attach"] = ", ".join(u for u in urls if key and key in u and u in body)
        d.update(state="sending", sent_at=now().isoformat(), sent_by=by, error=None)

    change(tid, start, by)
    state_, error = "sent", None
    try:
        mail.reply(where["box"]["script_id"], where["thread"], to, cc, body, where["attach"])
    except mail.NotSent as exc:
        state_, error = "failed", str(exc)
    except Exception as exc:                        # anything unclear counts as "may have been sent"
        state_, error = "unknown", str(exc)

    def finish(t):
        d = _draft(t, did)
        if state_ == "sent":
            return _sent(t, d, f"sent from {where['box']['email']}")
        d.update(state=state_, error=error[:300])
        return f"{drafts.KINDS[d['kind']]} email " + ("was not sent" if state_ == "failed" else "may not have been sent")
    return change(tid, finish, by)


def mark_sent(tid: str, did: str, to: str, cc: str, body: str, by: str) -> dict:
    """The person sent it from their own mail."""
    def fn(t):
        _fill(t, did, to, cc, body)
        d = _draft(t, did)
        d["sent_by"] = by
        return _sent(t, d, "sent by hand")
    return change(tid, fn, by)


def resolve(tid: str, did: str, went_out: bool, by: str) -> dict:
    """A person looked in Gmail's Sent folder and says what happened to an unclear email."""
    def fn(t):
        d = _draft(t, did)
        if settle(d)["state"] != "unknown":
            raise Refused("There is nothing to settle for this email.")
        if went_out:
            return _sent(t, d, "found in the Sent folder, sent")
        d.update(state="failed", error="Not sent, checked by " + by)
        return f"{drafts.KINDS[d['kind']]} email was not sent"
    return change(tid, fn, by)


# ------------------------------------------------------------------------ money and Giddh
def can_pay(t: dict) -> bool:
    """The client has the link or the invoice to pay with, or Giddh itself shows the money."""
    return t["status"] in ("link_sent", "invoice_sent") or bool((t.get("giddh") or {}).get("paid"))


def set_payment(tid: str, amount: int, gateway: str, reference: str, received_on: str, confirm: bool, no_kyc: bool, by: str, sure: bool = False) -> dict:
    """sure: a person has looked at what is unusual (a date long ago, a reference that was used before) and says it is right."""
    used = next((o for o in all_tickets() if reference and o["id"] != tid and (o.get("payment") or {}).get("gateway") == gateway and o["payment"].get("reference", "").lower() == reference.lower()), None)

    def fn(t):
        _open(t)
        if not (t.get("amount") and t.get("currency") and rules.entity_of(t)):
            raise Refused("Complete the country, currency and amount first.")
        stop = next((p for p in rules.problems(t, settings()["entities"]) if p["code"] in ("old", "duplicate", "who_bills")), None)
        if stop:
            raise Refused(stop["text"])
        if not can_pay(t):
            raise Refused("The payment link has not been sent yet. Send it first, then confirm the payment.")
        if not rules.kyc_ok(t) and not no_kyc:
            raise Refused("KYC of this client is still missing. Settle it first, or tick the box to record the payment without it.")
        if amount != t["amount"] and not confirm:
            raise Refused(f"The request is for {rules.show(t['amount'], t['currency'])}, but you entered {rules.show(amount, t['currency'])}. Tick the box to record it anyway.")
        if not sure and used:
            raise Refused(f"{ASK}The payment reference {reference} is already on the request of {used.get('customer') or used.get('company') or 'another client'}.")
        if not sure and (dt.date.fromisoformat((t.get("received_at") or t["created_at"])[:10]) - dt.date.fromisoformat(received_on)).days > EARLY_DAYS:
            raise Refused(f"{ASK}The payment date {dt.date.fromisoformat(received_on):%d %b %Y} is long before this request came in. The invoice would get that date too.")
        t["payment"] = {"amount": amount, "gateway": gateway, "reference": reference, "received_on": received_on, "by": by, "at": now().isoformat()}
        t["status"] = "paid"
        return f"Payment of {rules.show(amount, t['currency'])} received through {gateway}" + ("" if rules.kyc_ok(t) else ", while KYC was missing")
    return change(tid, fn, by)


def set_invoice(tid: str, number: str, url: str, recorded: bool, by: str) -> dict:
    """The invoice made in Giddh. One number belongs to one ticket of a company; recorded: the receipt is in Giddh too."""
    with _lock:
        t0 = get(tid)
        if t0 is None:
            raise KeyError(tid)
        ent = rules.entity_of(t0)
        if not ent:
            raise Refused("Choose the customer's country first.")
        if any(o["id"] != tid and rules.entity_of(o) == ent and o["invoice"].get("number", "").lower() == number.lower() for o in all_tickets()):
            raise Refused(f"Invoice {number} is already on another request.")

        def fn(t):
            if t["status"] in ("recorded", "closed"):
                raise Refused("This request is already finished.")
            if recorded and t["status"] != "paid":
                raise Refused("Confirm the payment first.")
            old = t["invoice"].get("number")
            g = t.get("giddh") or {}
            if g.get("state") == "working":
                raise Refused("Giddh is being updated right now. Try again in a moment.")
            if g.get("uid") and old != number:
                raise Refused(f"Invoice {old} was made in Giddh by this app. Its number cannot be changed here.")
            if not g.get("uid"):
                t["giddh"] = None                   # a person took over: this one is kept by hand
            t["invoice"] = {"number": number, "url": url or t["invoice"].get("url") or ""}
            t["drafts"] = [d for d in t["drafts"] if d["state"] != "draft" or d["kind"] not in ("invoice", "reminder")]
            if recorded:
                t["status"] = "recorded"
                return f"Invoice {number} and its receipt recorded in Giddh"
            return f"Invoice number changed from {old} to {number}" if old and old != number else f"Invoice {number} added"
        return change(tid, fn, by)


def set_reminders(tid: str, on: bool, by: str) -> dict:
    def fn(t):
        t["no_reminders"] = not on
        return "Reminders turned on" if on else "Reminders turned off"
    return change(tid, fn, by)


def close(tid: str, reason: str, by: str) -> dict:
    def fn(t):
        _open(t)
        t["status"], t["new_reply"], t["old"] = "closed", False, False
        return "Closed: " + reason
    return change(tid, fn, by)


def undo(tid: str, by: str, receipt_gone: bool = False) -> dict:
    """One step back: recorded -> paid -> what it was before the payment. closed -> open again. books.undo looks after the
    receipt in Giddh; receipt_gone: it was deleted there, so the next payment gets a new one."""
    def fn(t):
        was = t["status"]
        if was == "recorded":
            t["status"] = "paid"
            return "Taken back: recorded in Giddh"
        if was not in ("paid", "closed"):
            raise Refused("There is nothing to undo.")
        kinds = {d["kind"] for d in t["drafts"] if d["state"] == "sent"}
        t["status"] = "invoice_sent" if "invoice" in kinds else "link_sent" if "payment_link" in kinds else "new"
        t["payment"] = None
        if receipt_gone:
            old, t["receipt"] = t["giddh"].get("receipt"), None
            t["giddh"].update(receipt=None, receipt_uid=None, paid=False, state="invoiced", error=None)
            return f"Taken back: payment. Receipt {old} is no longer in Giddh"
        return "Taken back: payment" if was == "paid" else "Opened again"
    return change(tid, fn, by)


# ------------------------------------------------------------------------ what the page shows
def public(t: dict, conf: dict, full: bool = False) -> dict:
    ent = rules.entity_of(t)
    open_ = t["status"] in rules.OPEN
    out = {k: t.get(k) for k in ("id", "status", "received_at", "created_at", "updated_at", *DETAILS, "unverified", "read_by", "kyc", "kyc_docs", "client_id", "new_reply", "payment", "invoice", "receipt", "no_reminders", "old", "before", "billed_hint", "billed_as", "rate")}
    out["kyc_asked"] = not rules.kyc_ok(t) and any(d["kind"] == "kyc_request" and d["state"] == "sent" for d in t["drafts"])
    out.update(entity=ent, billed_by=conf["entities"][ent]["name"] if ent else "", problems=rules.problems(t, conf["entities"]) if open_ else [],
               reminder_due=rules.reminder_due(t, now()), subject=t["messages"][0].get("subject"), sender=t["messages"][0].get("from"),
               amount_text=rules.show(t.get("amount"), t.get("currency") or ""), unclear=any(settle(d)["state"] in ("unknown", "failed") for d in t["drafts"]))
    from . import books                             # books builds on this module
    g = books.view(t)
    out.update(giddh={k: g.get(k) for k in ("state", "step", "error", "uid", "account", "paid")}, giddh_ready=books.linked(ent, conf), invoice_emailed=invoice_emailed(t), receipt_due=receipt_due(t), can_pay=open_ and can_pay(t))
    out.update(kyc_missing=not rules.kyc_ok(t), sum_check={**s, **{k + "_text": rules.show(s[k], t.get("currency") or "") for k in ("base", "expected")}} if (s := t.get("sum_check")) and open_ else None, offered=offered(t) if open_ else None)
    if full:
        base, cur = conf["entities"].get(ent) or {}, t.get("currency")
        out.update(maybe_same=t.get("maybe_same") if not t.get("separate") else "", books_in=rules.books_in(base), needs_rate=bool(cur and t.get("billed_as") == "own" and rules.books_in(base) not in ("", cur)),
                   own_name=(conf["entities"].get(rules.entity_for(t.get("country"))) or {}).get("name"), usd_name=conf["entities"]["INTL"]["name"])
        box = mailbox_for(t)
        out.update(link=t["link"], messages=[{k: m.get(k) for k in ("from", "to", "cc", "subject", "date", "text", "url", "files", "own")} for m in t["messages"]],
                   drafts=[settle(d) for d in t["drafts"]], history=t["history"], send_from=box[0]["email"] if box else "")
    return out
