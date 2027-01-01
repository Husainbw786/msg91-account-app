"""The web API of the billing dashboard. Everyone here needs billing access; settings and mailboxes need an administrator."""
from __future__ import annotations

import datetime as dt
import hmac
import logging
import os
import re
import secrets
from html import escape
from typing import Literal, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from pydantic import BaseModel, Field

from recon.ai import default_backend

from .. import auth
from . import books, clients, extract, giddh, giddh_mcp, mail, rules, sync, tickets

log = logging.getLogger("app.billing")
router = APIRouter()


def user_(request: Request) -> dict:
    user = auth.current_user(request)
    if not (user.get("is_admin") or user.get("billing")):
        raise HTTPException(403, "You do not have access to billing. Ask an administrator to turn it on.")
    return user


def admin_(request: Request) -> dict:
    return auth.require_admin(request)


def _do(fn, *args) -> dict:
    """Run a change and return the ticket as the page shows it."""
    try:
        return tickets.public(fn(*args), tickets.settings(), full=True)
    except KeyError:
        raise HTTPException(404, "Billing request not found")
    except tickets.Refused as exc:
        raise HTTPException(409, str(exc))


def _site(request: Request) -> str:
    """This app's address as a customer reaches it. Behind the host's proxy a request can look like http."""
    base = (os.environ.get("APP_URL") or str(request.base_url)).rstrip("/")
    return base if os.environ.get("APP_URL") or request.url.hostname in ("localhost", "127.0.0.1", "testserver") else re.sub(r"^http:", "https:", base)


def _amount(value: str) -> int:
    n = rules.to_minor(value)
    if n is None:
        raise HTTPException(400, "Enter the amount as a number, for example 1500 or 1500.50.")
    return n


def _addresses(value: str, required: bool) -> str:
    parts = [p.strip() for p in re.split(r"[,;]", value or "") if p.strip()]
    bad = [p for p in parts if not rules.EMAIL.fullmatch(p)]
    if bad:
        raise HTTPException(400, f"This is not an email address: {bad[0][:100]}")
    if required and not parts:
        raise HTTPException(400, "Add who the email goes to.")
    return ", ".join(parts)


# ------------------------------------------------------------------------ list, one, new
@router.get("/api/billing")
def overview(user: dict = Depends(user_)):
    conf, st, every = tickets.settings(), tickets.state(), tickets.all_tickets()
    return {"tickets": [tickets.public(t, conf) for t in every[:1000]], "skipped": st["skipped"],
            "mailboxes": [{k: b.get(k) for k in ("email", "checked_to", "error")} for b in st["mailboxes"]], "checking": sync.running(),
            "companies": [{"id": k, "name": e["name"], "currency": rules.books_in(e), "ready": books.linked(k, conf)} for k, e in conf["entities"].items()],
            "totals": _totals(conf, every), "auto_reminders": conf["auto_reminders"], "ai": default_backend() is not None, "can_connect": mail.configured()}


def _totals(conf: dict, every: list[dict]) -> list[dict]:
    """Per company and currency: money still to come, and money received this month (India time)."""
    month, rows = books.today()[:7], {}
    for t in every:
        ent = rules.entity_of(t)
        if not ent or not t.get("amount") or not t.get("currency"):
            continue
        r = rows.setdefault((ent, t["currency"]), {"waiting": 0, "waiting_count": 0, "received": 0, "received_count": 0})
        if t["status"] in ("link_sent", "invoice_sent"):
            r["waiting"] += t["amount"]
            r["waiting_count"] += 1
        elif t.get("payment") and t["payment"]["received_on"][:7] == month:
            r["received"] += t["payment"]["amount"]
            r["received_count"] += 1
    return [{"entity": e, "company": conf["entities"][e]["name"], **r, "waiting": rules.show(r["waiting"], c), "received": rules.show(r["received"], c)}
            for (e, c), r in sorted(rows.items(), key=lambda x: rules.ENTITIES.index(x[0][0])) if r["waiting_count"] or r["received_count"]]


class Pasted(BaseModel):
    sender: str = Field("", max_length=300)
    subject: str = Field("", max_length=300)
    text: str = Field(min_length=1, max_length=50000)


@router.post("/api/billing/tickets")
def paste(body: Pasted, user: dict = Depends(user_)):
    """A request that did not come through a connected mailbox: the email's text, pasted."""
    text = extract.plain(body.text)
    if not text:
        raise HTTPException(400, "Paste the text of the email.")
    sender, date = _addresses(body.sender, False), tickets.now().isoformat()
    tid = sync.ticket_id(fp := sync.fingerprint(sender, body.subject, text, date))
    if tickets.get(tid):
        raise HTTPException(409, "This email was already added today.")
    msg = {"from": sender, "to": "", "cc": "", "subject": body.subject.strip() or "Pasted request", "date": date, "text": text, "files": 0, "url": "", "fp": fp}
    got = extract.read(body.subject, text, default_backend()) or [extract.checked({}, text)]          # a person says it is a request
    return {"id": tid, "ids": [tickets.create(sync.ticket_id(fp, i), msg, None, g, user["username"])["id"] for i, g in enumerate(got)]}


@router.get("/api/billing/options")
def options(user: dict = Depends(user_)):
    return {"countries": rules.COUNTRIES, "states": rules.STATE_NAMES, "currencies": rules.CURRENCIES, "gateways": rules.GATEWAYS, "entities": tickets.settings()["entities"]}


@router.get("/api/billing/tickets/{tid}")
def one(tid: str, user: dict = Depends(user_)):
    return _do(lambda: tickets.get(tid) or _missing())


def _missing():
    raise KeyError


# ------------------------------------------------------------------------ changes
class Details(BaseModel):
    customer: str = Field("", max_length=200)
    company: str = Field("", max_length=200)
    email: str = Field("", max_length=300)
    country: str = Field("", max_length=80)
    state: str = Field("", max_length=80)
    address: str = Field("", max_length=500)
    gstin: str = Field("", max_length=30)
    currency: Literal["", "INR", "USD", "GBP", "AED", "EUR"] = ""
    amount: str = Field("", max_length=30)
    description: str = Field("", max_length=300)
    invoice_first: bool = False
    link: str = Field("", max_length=1000)


@router.put("/api/billing/tickets/{tid}")
def details(tid: str, body: Details, user: dict = Depends(user_)):
    f = {k: v.strip() if isinstance(v, str) else v for k, v in body.model_dump().items()}
    f["email"] = _addresses(f["email"], False)
    f["amount"] = _amount(f["amount"]) if f["amount"] else None
    if f["country"] and f["country"] not in rules.COUNTRIES:
        raise HTTPException(400, "Choose the country from the list.")
    if f["gstin"]:
        f["gstin"] = rules.tax_number(f["gstin"], f["country"])
        if not f["gstin"]:
            raise HTTPException(400, {rules.IN: "This GSTIN is not in the right format (15 characters).", rules.UK: "This is not a UK VAT number. It is GB and 9 digits.",
                                      rules.UAE: "This is not a UAE tax number (TRN). It has 15 digits."}.get(f["country"], "This tax number is not in a format we know."))
    f["state"] = (rules.state_for(f["country"], f["gstin"]) or f["state"]) if f["country"] == rules.IN else ""
    if f["state"] and f["state"] not in rules.STATE_NAMES:
        raise HTTPException(400, "Choose the state from the list.")
    if f["link"] and not rules.is_link(f["link"]):
        raise HTTPException(400, "The payment link must be a full address starting with https://")
    return _do(tickets.set_details, tid, f, user["username"])


class InvoiceFirst(BaseModel):
    on: bool
    link: str = Field("", max_length=1000)


@router.post("/api/billing/tickets/{tid}/invoice-first")
def invoice_first(tid: str, body: InvoiceFirst, user: dict = Depends(user_)):
    return _do(tickets.set_invoice_first, tid, body.on, body.link.strip(), user["username"])


class Sum(BaseModel):
    use: Literal["expected", "total"]


@router.post("/api/billing/tickets/{tid}/sum")
def settle_sum(tid: str, body: Sum, user: dict = Depends(user_)):
    return _do(tickets.settle_sum, tid, body.use, user["username"])


class Offered(BaseModel):
    use: bool


@router.post("/api/billing/tickets/{tid}/offered")
def offered(tid: str, body: Offered, user: dict = Depends(user_)):
    return _do(tickets.take_offered, tid, body.use, user["username"])


class Kyc(BaseModel):
    status: Literal["received", "waived", "missing"]


@router.post("/api/billing/tickets/{tid}/kyc")
def kyc(tid: str, body: Kyc, user: dict = Depends(user_)):
    return _do(tickets.set_kyc, tid, body.status, user["username"])


@router.post("/api/billing/tickets/{tid}/seen")
def seen(tid: str, user: dict = Depends(user_)):
    return _do(tickets.change, tid, lambda t: t.update(new_reply=False, reply_amounts=[]), user["username"])


class NewDraft(BaseModel):
    kind: Literal["payment_link", "kyc_request", "invoice", "receipt", "reminder"]
    to_customer: bool = False                                   # to the customer, with the salesperson in copy


@router.post("/api/billing/tickets/{tid}/drafts")
def draft(tid: str, body: NewDraft, user: dict = Depends(user_)):
    return _do(tickets.new_draft, tid, body.kind, body.to_customer, user["username"])


@router.delete("/api/billing/tickets/{tid}/drafts/{did}")
def discard(tid: str, did: str, user: dict = Depends(user_)):
    return _do(tickets.discard, tid, did, user["username"])


class SendIn(BaseModel):
    to: str = Field(max_length=2000)
    cc: str = Field("", max_length=2000)
    body: str = Field(min_length=1, max_length=20000)


@router.post("/api/billing/tickets/{tid}/drafts/{did}/{how}")
def send(tid: str, did: str, how: Literal["send", "sent-by-hand"], body: SendIn, user: dict = Depends(user_)):
    fn = tickets.send if how == "send" else tickets.mark_sent
    return _do(fn, tid, did, _addresses(body.to, True), _addresses(body.cc, False), body.body.strip(), user["username"])


class Settle(BaseModel):
    went_out: bool


@router.post("/api/billing/tickets/{tid}/settle/{did}")
def settle(tid: str, did: str, body: Settle, user: dict = Depends(user_)):
    return _do(tickets.resolve, tid, did, body.went_out, user["username"])


class Payment(BaseModel):
    amount: str = Field(max_length=30)
    gateway: Literal["Stripe", "Razorpay", "PayPal", "Bank transfer", "Other"]
    reference: str = Field("", max_length=200)
    received_on: dt.date
    confirm: bool = False
    no_kyc: bool = False                                        # record it although KYC is missing
    sure: bool = False                                          # the unusual date or reference is right
    giddh: bool = False                                         # also make the invoice (if there is none) and the receipt in Giddh


@router.post("/api/billing/tickets/{tid}/payment")
def payment(tid: str, body: Payment, request: Request, user: dict = Depends(user_)):
    if body.received_on > dt.date.today() + dt.timedelta(days=1):
        raise HTTPException(400, "The payment date is in the future.")
    done = _do(tickets.set_payment, tid, _amount(body.amount), body.gateway, body.reference.strip(), body.received_on.isoformat(), body.confirm, body.no_kyc, user["username"], body.sure)
    if not body.giddh:
        return done
    try:
        return _do(books.record, tid, user["username"], _site(request))
    except HTTPException as exc:                                # the payment stays confirmed; the page says what is missing for Giddh
        return {**done, "giddh": {**done["giddh"], "state": "failed", "error": exc.detail}}


@router.post("/api/billing/tickets/{tid}/giddh/{step}")
def in_giddh(tid: str, step: Literal["invoice", "record", "recheck"], request: Request, user: dict = Depends(user_)):
    return _do(getattr(books, step), tid, user["username"], _site(request))


@router.get(books.PDF_PATH + "{tid}/{key}/{name}")
def invoice_pdf(tid: str, key: str, name: str):
    """The invoice for the customer, without a sign-in: the address has a long random key, like the link Giddh would send."""
    try:
        pdf = books.pdf(tid, key, name)
    except (giddh.Refused, giddh.Unclear):
        log.exception("billing: invoice pdf")
        return _say("Document", "This document cannot be opened right now. Please try again in a few minutes.", 503)
    if pdf is None:
        return _say("Document not found", "This link is not valid. Please ask the accounts team for a new one.", 404)
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": "inline", "Cache-Control": "private, no-store", "X-Robots-Tag": "noindex", "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff"})


class WhoBills(BaseModel):
    who: Literal["own", "INTL"]


@router.post("/api/billing/tickets/{tid}/who-bills")
def who_bills(tid: str, body: WhoBills, user: dict = Depends(user_)):
    return _do(tickets.who_bills, tid, body.who, user["username"])


class Rate(BaseModel):
    rate: float = Field(gt=0, lt=100000)


@router.post("/api/billing/tickets/{tid}/rate")
def rate(tid: str, body: Rate, user: dict = Depends(user_)):
    return _do(tickets.set_rate, tid, body.rate, user["username"])


@router.post("/api/billing/tickets/{tid}/separate")
def separate(tid: str, user: dict = Depends(user_)):
    return _do(tickets.settle_same, tid, user["username"])


@router.post("/api/billing/tickets/{tid}/still-to-bill")
def still_to_bill(tid: str, user: dict = Depends(user_)):
    return _do(tickets.still_to_bill, tid, user["username"])


class Before(BaseModel):
    number: str = Field(min_length=1, max_length=60)
    gateway: Literal["Stripe", "Razorpay", "PayPal", "Bank transfer", "Other"]
    received_on: dt.date


@router.post("/api/billing/tickets/{tid}/already-billed")
def already_billed(tid: str, body: Before, user: dict = Depends(user_)):
    if body.received_on > dt.date.today() + dt.timedelta(days=1):
        raise HTTPException(400, "The payment date is in the future.")
    if not body.number.strip():
        raise HTTPException(400, "Enter the invoice number from Giddh.")
    return _do(tickets.already_billed, tid, body.number.strip(), body.gateway, body.received_on.isoformat(), user["username"])


class Reminders(BaseModel):
    on: bool


@router.post("/api/billing/tickets/{tid}/reminders")
def set_reminders(tid: str, body: Reminders, user: dict = Depends(user_)):
    return _do(tickets.set_reminders, tid, body.on, user["username"])


class Invoice(BaseModel):
    number: str = Field(min_length=1, max_length=60)
    url: str = Field("", max_length=1000)
    recorded: bool = False


@router.post("/api/billing/tickets/{tid}/invoice")
def invoice(tid: str, body: Invoice, user: dict = Depends(user_)):
    number, url = body.number.strip(), body.url.strip()
    if not number:
        raise HTTPException(400, "Enter the invoice number from Giddh.")
    if url and not rules.is_link(url):
        raise HTTPException(400, "The invoice link must be a full address starting with https://")
    return _do(tickets.set_invoice, tid, number, url, body.recorded, user["username"])


class Close(BaseModel):
    reason: str = Field(min_length=1, max_length=300)


@router.post("/api/billing/tickets/{tid}/close")
def close(tid: str, body: Close, user: dict = Depends(user_)):
    return _do(tickets.close, tid, body.reason.strip() or "No reason given", user["username"])


@router.post("/api/billing/tickets/{tid}/undo")
def undo(tid: str, user: dict = Depends(user_)):
    return _do(books.undo, tid, user["username"])


# ------------------------------------------------------------------------ clients
def _own(every: list[dict], cid: str) -> list[dict]:
    return [t for t in every if t.get("client_id") == cid]


@router.get("/api/billing/clients")
def list_clients(user: dict = Depends(user_)):
    every = tickets.all_tickets()
    return [clients.public(c, _own(every, c["id"])) for c in clients.all_clients()]


@router.get("/api/billing/clients/{cid}")
def one_client(cid: str, user: dict = Depends(user_)):
    c, conf = clients.get(cid), tickets.settings()
    if not c:
        raise HTTPException(404, "Client not found")
    own = _own(tickets.all_tickets(), cid)
    return {**clients.public(c, own), "tickets": [tickets.public(t, conf) for t in own]}


class ClientKyc(BaseModel):
    status: Literal["received", "missing"]


@router.post("/api/billing/clients/{cid}/kyc")
def set_client_kyc(cid: str, body: ClientKyc, user: dict = Depends(user_)):
    try:
        tickets.client_kyc(cid, body.status, user["username"])
    except KeyError:
        raise HTTPException(404, "Client not found")
    return one_client(cid, user)


# ------------------------------------------------------------------------ settings (administrators)
class LinkIn(BaseModel):
    entity: Literal["IN", "UK", "UAE", "INTL"]
    currency: Literal["INR", "USD", "GBP", "AED", "EUR"]
    amount: str = Field(max_length=30)
    url: str = Field(max_length=1000)


class GiddhIn(BaseModel):
    company: str = Field("", max_length=120)                    # Giddh's unique names
    income: str = Field("", max_length=120)
    income_name: str = Field("", max_length=200)
    tax: str = Field("", max_length=120)
    tax_rate: float = Field(0, ge=0, le=100)
    accounts: dict[Literal["Stripe", "Razorpay", "PayPal", "Bank transfer", "Other"], str] = Field(default_factory=dict)


class EntityIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    currency: Literal["", "INR", "USD", "GBP", "AED", "EUR"] = ""
    giddh: GiddhIn = Field(default_factory=GiddhIn)


class SettingsIn(BaseModel):
    senders: list[str] = Field(default_factory=list, max_length=300)
    links: list[LinkIn] = Field(default_factory=list, max_length=300)
    auto_reminders: bool = False
    start_from: Optional[dt.date] = None


def _missing_steps(k: str, e: dict) -> list[str]:
    """What is still to be done before this company's invoices and receipts can be made in Giddh."""
    g, out = e.get("giddh") or {}, []
    if not giddh.configured(k):
        out.append("Connect its Giddh account")
    if not g.get("company"):
        return [*out, "Choose the Giddh company"]
    if not g.get("income"):
        out.append("Choose the income account")
    if k == "IN" and not g.get("tax"):
        out.append("Choose the GST")
    if not g.get("accounts"):
        out.append("Choose where the money arrives")
    return out


def _companies() -> dict:
    s, signed = tickets.settings()["entities"], giddh_mcp.public()
    return {k: {**e, "own_login": signed.get(k), "connected": giddh.configured(k), "missing": _missing_steps(k, e)} for k, e in s.items()} | {"shared": signed.get("ALL")}


@router.get("/api/billing/settings")
def get_settings(admin: dict = Depends(admin_)):
    s = tickets.settings()
    return {**{k: s[k] for k in ("senders", "start_from", "auto_reminders")}, "companies": _companies(), "links": [{**x, "amount": f"{x['amount'] / 100:.2f}"} for x in tickets.links()]}


@router.put("/api/billing/settings")
def put_settings(body: SettingsIn, admin: dict = Depends(admin_)):
    senders = list(dict.fromkeys(s.strip().lower() for s in body.senders if s.strip()))
    for s in senders:
        if not (rules.EMAIL.fullmatch(s) or rules.EMAIL.fullmatch("x" + s)):
            raise HTTPException(400, f"Not an email address or a domain like @company.com: {s[:100]}")
    links = [{**x.model_dump(), "amount": _amount(x.amount), "url": x.url.strip()} for x in body.links]
    if any(not rules.is_link(x["url"]) for x in links):
        raise HTTPException(400, "Every saved payment link must start with https://")
    if len({(x["entity"], x["currency"], x["amount"]) for x in links}) < len(links):
        raise HTTPException(400, "Two saved links have the same company, currency and amount. Keep one.")
    tickets.save_settings({"senders": senders, "links": links, "auto_reminders": body.auto_reminders,
                           "start_from": body.start_from.isoformat() if body.start_from else ""})
    return {"ok": True}


@router.get("/api/billing/companies")
def get_companies(admin: dict = Depends(admin_)):
    return _companies()


@router.put("/api/billing/companies/{entity}")
def put_company(entity: Literal["IN", "UK", "UAE", "INTL"], body: EntityIn, admin: dict = Depends(admin_)):
    """One company, saved on its own. A newly chosen Giddh company must exist, and its currency is Giddh's word, not typed in."""
    every, e = tickets.settings()["entities"], {"name": body.name.strip(), "currency": body.currency}
    g, had = body.giddh.model_dump(), every[entity].get("giddh") or {}
    g["company"], g["accounts"] = g["company"].strip(), {a: v.strip() for a, v in g["accounts"].items() if v.strip()}
    if not e["name"]:
        raise HTTPException(400, "Give the company a name.")
    if g["company"]:
        twin = next((o["name"] for k, o in every.items() if k != entity and (o.get("giddh") or {}).get("company") == g["company"]), None)
        if twin:
            raise HTTPException(400, f"This is the Giddh company of {twin} already.")
        g["currency"] = had["currency"] if g["company"] == had.get("company") and had.get("currency") else _ask(giddh.company, entity, g["company"])["currency"]
        if e["currency"] and g["currency"] != e["currency"]:
            raise HTTPException(400, f"{e['name']} is set to {e['currency']}, but this Giddh company keeps its books in {g['currency']}.")
    tickets.save_settings({"entities": {**every, entity: {**e, "giddh": g if g["company"] else {}}}})
    return _companies()


def _ask(fn, entity: str, *args):
    if not giddh.configured(entity):
        raise HTTPException(409, "Connect Giddh first.")
    try:
        return fn(entity, *args)
    except (giddh.Refused, giddh.Unclear) as exc:
        raise HTTPException(400, f"Giddh: {exc}")


_signing: dict[str, dict] = {}                                 # state -> what finish() needs; on the server, used once
LINK_MINUTES = 30


class GiddhLogin(BaseModel):
    which: Literal["ALL", "IN", "UK", "UAE", "INTL"] = "ALL"
    link: bool = False                                          # to be opened somewhere else: a private window, or by whoever has that Giddh login


@router.post("/api/billing/giddh-login")
def giddh_login(body: GiddhLogin, request: Request, admin: dict = Depends(admin_)):
    """The address of Giddh's own sign-in page. It sends the browser back to /billing/giddh-connected.

    Giddh's page ignores the request in a browser that is signed in to Giddh already, so a second account has to be connected
    from another window. A link works without a sign-in to this app: once, for half an hour, for the company it was made for."""
    base = _site(request)
    try:
        url, pending = giddh_mcp.start(base + "/billing/giddh-connected", body.which)
    except Exception as exc:
        log.exception("billing: giddh sign-in")
        raise HTTPException(502, f"Giddh's sign-in page could not be opened: {exc}")
    now = tickets.now()
    for k in [k for k, v in _signing.items() if (now - v["began"]).total_seconds() > LINK_MINUTES * 60]:
        del _signing[k]
    _signing[pending["state"]] = {**pending, "began": now, "link": body.link, "by": admin["username"]}
    if not body.link:
        request.session["giddh_login"] = pending["state"]
    return {"url": url}


@router.get("/billing/giddh-connected")
async def giddh_connected(request: Request, code: str = "", state: str = "", error: str = ""):
    p = _signing.get(state)
    if p and p["link"]:
        _signing.pop(state)
        fresh = (tickets.now() - p["began"]).total_seconds() <= LINK_MINUTES * 60
        name = "Giddh" if p["which"] == "ALL" else tickets.settings()["entities"][p["which"]]["name"]
        try:
            if not fresh or error or not code:
                raise ValueError("not finished")
            await run_in_threadpool(giddh_mcp.finish, code, p, p["by"])
            return _say("Connected", f"The Giddh account for {name} is connected to the billing dashboard. You can close this window.")
        except Exception:
            log.exception("billing: connecting Giddh by link")
            return _say("Not connected", "This did not work. Ask for a new link and open it again.", 400)
    try:
        admin = auth.require_admin(request)
    except HTTPException:
        return _say("Not connected", "This link was used already or is too old. Ask for a new one.", 400) if state else RedirectResponse("/#/billing", status_code=303)
    want = request.session.pop("giddh_login", "")
    pending = _signing.pop(want, None) if want and hmac.compare_digest(want.encode(), state.encode()) else None
    if pending and code and not error:
        try:
            await run_in_threadpool(giddh_mcp.finish, code, pending, admin["username"])
            return RedirectResponse("/#/billing/settings/giddh", status_code=303)
        except Exception:
            log.exception("billing: connecting Giddh")
    return RedirectResponse("/#/billing/settings/" + ("cancelled" if error == "access_denied" else "giddh-failed"), status_code=303)


def _say(title: str, text: str, status: int = 200) -> HTMLResponse:
    """A page of its own for somebody who is not signed in here."""
    return HTMLResponse(f'<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>{escape(title)}</title><link rel="stylesheet" href="/static/styles.css">'
                        f'<div class="panel" style="max-width:460px;margin:80px auto"><h1>{escape(title)}</h1><p>{escape(text)}</p></div>', status_code=status, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


@router.delete("/api/billing/giddh-login/{which}")
def giddh_logout(which: Literal["ALL", "IN", "UK", "UAE", "INTL"], admin: dict = Depends(admin_)):
    giddh_mcp.disconnect(which)
    return {"ok": True}


@router.get("/api/billing/giddh/{entity}/companies")
def giddh_companies(entity: Literal["IN", "UK", "UAE", "INTL"], login: str, admin: dict = Depends(admin_)):
    if not rules.EMAIL.fullmatch(login.strip()):
        raise HTTPException(400, "Enter the email address of the Giddh login.")
    return _ask(giddh.companies, entity, login.strip().lower())


class MoneyAccount(BaseModel):
    company: str = Field(min_length=1, max_length=120)
    gateway: Literal["Stripe", "Razorpay", "PayPal", "Bank transfer", "Other"]


@router.post("/api/billing/giddh/{entity}/account")
def giddh_account(entity: Literal["IN", "UK", "UAE", "INTL"], body: MoneyAccount, admin: dict = Depends(admin_)):
    """Makes an account named after the gateway in the company's Giddh, and returns the accounts to choose from."""
    co = _ask(giddh.company, entity, body.company.strip())
    _ask(giddh.add_money_account, entity, co["unique"], body.gateway, co["currency"])
    return {**co, **_ask(giddh.choices, entity, co["unique"])}


@router.get("/api/billing/giddh/{entity}")
def giddh_choices(entity: Literal["IN", "UK", "UAE", "INTL"], company: str, admin: dict = Depends(admin_)):
    """The company as Giddh knows it, with the accounts and taxes to choose from. Changes nothing."""
    return {**_ask(giddh.company, entity, company.strip()), **_ask(giddh.choices, entity, company.strip())}


@router.post("/api/billing/mailboxes")
def connect_mailbox(request: Request, admin: dict = Depends(admin_)):
    """The address of viaSocket's connect page. It sends the browser back to /billing/connected."""
    if not mail.configured():
        raise HTTPException(409, "Set the VIASOCKET_* values on the server first.")
    base = _site(request)
    request.session["billing_connect"] = state = secrets.token_urlsafe(24)
    try:
        return {"url": mail.connect_url(base + "/billing/connected", state)}
    except Exception as exc:
        log.exception("billing: connect link")
        raise HTTPException(502, f"viaSocket did not give a connect page: {exc}")


@router.get("/billing/connected")
async def connected(request: Request, auth_id: str = "", state: str = "", error: str = "", status: str = ""):
    try:
        auth.require_admin(request)
    except HTTPException:
        return RedirectResponse("/#/billing", status_code=303)
    want = request.session.pop("billing_connect", "")
    ok = bool(want) and hmac.compare_digest(want.encode(), state.encode())
    if ok and auth_id and not error and status != "cancelled":
        try:
            box = await run_in_threadpool(mail.open_mailbox, auth_id)
            await run_in_threadpool(tickets.change_state, lambda s: _put_box(s, box))
            return RedirectResponse("/#/billing/settings/connected", status_code=303)
        except Exception:
            log.exception("billing: connecting a mailbox")
    return RedirectResponse("/#/billing/settings/" + ("cancelled" if status == "cancelled" else "failed"), status_code=303)


@router.post("/api/billing/mailboxes/find")
def find_mailboxes(admin: dict = Depends(admin_)):
    """Takes over mailboxes that were connected on viaSocket's page although the browser never came back to /billing/connected."""
    if not mail.configured():
        return {"found": [], "half": False, "error": None}
    st, found = tickets.state(), []
    try:
        new, half = mail.finished({b.get("auth_id") for b in st["mailboxes"]} | set(st["dropped"]))
        log.warning("billing: %d new mailbox connection(s), one unfinished: %s", len(new), half)
        for auth_id in new:
            box = mail.open_mailbox(auth_id)
            tickets.change_state(lambda s: _put_box(s, box))
            found.append(box["email"])
    except Exception as exc:
        log.exception("billing: looking for connected mailboxes")
        return {"found": found, "half": False, "error": f"viaSocket could not open the mailbox: {exc}"}
    return {"found": found, "half": half, "error": None}


def _put_box(s: dict, box: dict) -> None:
    gone = {b.get("auth_id") for b in s["mailboxes"] if b["email"] == box["email"]}       # an older connection of the same mailbox
    s["dropped"] = [a for a in dict.fromkeys([*s["dropped"], *gone]) if a and a != box["auth_id"]]
    old = next((b for b in s["mailboxes"] if b["email"] == box["email"]), {})
    s["mailboxes"] = [b for b in s["mailboxes"] if b["email"] != box["email"]] + [{**old, **box, "error": None}]


@router.delete("/api/billing/mailboxes/{email}")
def drop_mailbox(email: str, admin: dict = Depends(admin_)):
    """Stop reading it here. The Google connection itself stays in viaSocket until it is removed there."""
    def fn(s):
        s["dropped"] = list(dict.fromkeys([*s["dropped"], *(b["auth_id"] for b in s["mailboxes"] if b["email"] == email and b.get("auth_id"))]))
        s["mailboxes"] = [b for b in s["mailboxes"] if b["email"] != email]
    tickets.change_state(fn)
    return {"ok": True}


# ------------------------------------------------------------------------ reading the mail
class SyncIn(BaseModel):
    since: Optional[dt.date] = None                             # administrators: read older mail again from this day


@router.post("/api/billing/sync")
def sync_now(body: SyncIn, background: BackgroundTasks, user: dict = Depends(user_)):
    if body.since and not user["is_admin"]:
        raise HTTPException(403, "Only an administrator can read older mail.")
    if not tickets.state()["mailboxes"]:
        raise HTTPException(409, "No mailbox is connected yet.")
    if sync.running():
        raise HTTPException(409, "The mail is already being checked.")
    background.add_task(sync.run, dt.datetime.combine(body.since, dt.time()) if body.since else None)
    return {"ok": True}


@router.get("/tasks/billing-sync")
def sync_task(request: Request):
    """Called by Embarko's timer (embarko.json), which sends CRON_SECRET."""
    secret, given = os.environ.get("CRON_SECRET") or "", request.headers.get("authorization") or ""
    if not secret or not hmac.compare_digest(given.encode(), f"Bearer {secret}".encode()):
        raise HTTPException(401, "Not allowed")
    r = sync.run()
    if r["busy"]:
        return PlainTextResponse("A check is already running")
    text = f"{r['emails']} emails read, {r['tickets']} new requests, {r['replies']} replies, {r['reminders']} reminders sent"
    return PlainTextResponse(text + (f". Problems: {len(r['errors'])} mailbox(es)" if r["errors"] else ""), status_code=502 if r["errors"] else 200)
