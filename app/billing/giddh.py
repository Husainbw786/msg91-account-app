"""Giddh over its API (https://giddh.com/api), one company at a time. Only what billing needs; tickets are not known here.

It goes through Giddh's MCP server once an administrator has connected it (giddh_mcp.py). Without that, a key from the
environment works too: GIDDH_AUTH_KEY for all companies, or GIDDH_AUTH_KEY_IN, _UK, _UAE, _INTL for one. A change that gets no clear answer raises Unclear: it may have happened, so it is never repeated blindly."""
from __future__ import annotations

import base64
import binascii
import datetime as dt
import hashlib
import os
import re
from typing import Any, Optional
from urllib.parse import quote

import httpx

from . import giddh_mcp, rules

DEBTORS = "sundrydebtors"
V2 = {"voucherVersion": 2}
NOT_MONEY = {"taxonexport", "taxonadvance", "reversecharge"}       # current assets of every Giddh company that no payment arrives in


class Refused(RuntimeError):
    """Giddh said no. Nothing was changed."""

    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


class Unclear(RuntimeError):
    """No clear answer to a change."""


def _key(entity: str) -> str:
    return os.environ.get(f"GIDDH_AUTH_KEY_{entity}") or os.environ.get("GIDDH_AUTH_KEY") or ""


def configured(entity: str) -> bool:
    return giddh_mcp.connected(entity) or bool(_key(entity))


def request(entity: str, method: str, path: str, params: Optional[dict] = None, body: Any = None) -> Any:
    """The "body" of Giddh's answer. path parts must be quoted by the caller."""
    if giddh_mcp.connected(entity) or not _key(entity):
        try:
            return _answer(*giddh_mcp.request(entity, method, path, params, body), method != "GET")
        except giddh_mcp.NoAnswer as exc:
            raise (Unclear if method != "GET" else Refused)(str(exc)) from exc
        except (giddh_mcp.SignInEnded, giddh_mcp.NotReached) as exc:
            raise Refused(str(exc)) from exc
    base = (os.environ.get("GIDDH_API_URL") or "https://api.giddh.com").rstrip("/")
    changes = method != "GET"
    try:
        with httpx.Client(timeout=60) as c:
            r = c.request(method, base + path, params=params, json=body, headers={"Auth-Key": _key(entity), "Accept": "application/json", "User-Agent": "accounts-billing/1.0"})
    except httpx.ConnectError as exc:
        raise Refused("Could not reach Giddh.") from exc
    except httpx.HTTPError as exc:
        raise (Unclear if changes else Refused)("Giddh did not answer in time.") from exc
    try:
        data = r.json()
    except ValueError:
        data = {}
    return _answer(r.status_code, data if isinstance(data, dict) else {}, changes)


def _answer(status: int, data: dict, changes: bool) -> Any:
    """What Giddh's API said, whichever way it was asked."""
    if status >= 500 or status == 408:
        raise (Unclear if changes else Refused)(str(data.get("message") or f"Giddh had a problem ({status})."))
    if status >= 400 or data.get("status") == "error":
        text = "Giddh did not accept the sign-in or key." if status == 401 else str(data.get("message") or f"Giddh refused the request ({status}).")
        raise Refused(text[:300], status)
    if data.get("status") != "success":
        raise (Unclear if changes else Refused)("Giddh gave an answer this app does not understand.")
    return data.get("body")


def _co(company: str) -> str:
    return "/company/" + quote(company, safe="")


def day(iso: str) -> str:
    """2026-12-30 -> 30-12-2026, as Giddh writes dates."""
    return dt.date.fromisoformat(iso[:10]).strftime("%d-%m-%Y")


def minor(value) -> int:
    return round(float(value or 0) * 100)


# ------------------------------------------------------------------------ setting up
def company(entity: str, unique: str) -> dict:
    b = request(entity, "GET", _co(unique)) or {}
    return {"unique": b.get("uniqueName") or unique, "name": b.get("name") or "", "currency": b.get("baseCurrency") or "", "version": b.get("voucherVersion"),
            "invoices_left": (b.get("subscription") or {}).get("invoicesRemaining")}


def companies(entity: str, login: str) -> list[dict]:
    """The companies a Giddh login can open. login: its email address, which is how Giddh names a user."""
    b = request(entity, "GET", f"/users/{quote(login, safe='')}/v2/companies") or []
    return [{"unique": c.get("uniqueName"), "name": c.get("name")} for c in b if isinstance(c, dict) and c.get("uniqueName")]


def add_money_account(entity: str, unique: str, name: str, currency: str) -> None:
    """A bank account in the company's books, for the money that comes through one gateway."""
    request(entity, "POST", f"/v2{_co(unique)}/groups/bankaccounts/accounts", body={
        "name": name, "uniqueName": re.sub(r"[^a-z0-9]+", "", name.lower()), "openingBalanceType": "DEBIT", "openingBalance": 0, "currency": currency})


def choices(entity: str, unique: str) -> dict:
    """What can be picked in the settings: income accounts, accounts money arrives in, and taxes. Customers are left out."""
    income, money = [], []
    for page in range(1, 21):
        b = request(entity, "GET", _co(unique) + "/flatten-accounts", {"page": page, "count": 200}) or {}
        for a in b.get("results") or []:
            groups, row = {g.get("uniqueName") for g in a.get("parentGroups") or []}, {"unique": a.get("uniqueName"), "name": a.get("name")}
            if groups & {"revenuefromoperations", "otherincome"}:
                income.append(row)
            elif a.get("uniqueName") in NOT_MONEY:
                continue
            elif groups & {"bankaccounts", "cash"} or ("currentassets" in groups and DEBTORS not in groups):
                money.append(row)
        if page >= (b.get("totalPages") or 1):
            break
    taxes = [{"unique": t.get("uniqueName"), "name": t.get("name"), "rate": (t.get("taxDetail") or [{}])[-1].get("taxValue") or 0} for t in request(entity, "GET", _co(unique) + "/tax") or []]
    return {"income": income, "money": money, "taxes": taxes}


# ------------------------------------------------------------------------ customers
def find_customers(entity: str, unique: str, q: str) -> list[dict]:
    b = request(entity, "GET", _co(unique) + "/v3/account-search", {"q": q, "page": 1, "count": 30}) or {}
    return [{"unique": a.get("uniqueName"), "name": a.get("name")} for a in b.get("results") or []
            if a.get("type", "ACCOUNT") == "ACCOUNT" and any(g.get("uniqueName") == DEBTORS for g in a.get("parentGroups") or [])][:15]


def customer_id(t: dict) -> str:
    """The same client always gets the same account, one for each currency (a Giddh account has one)."""
    who = (t.get("client_id") or t.get("gstin") or t.get("email") or t.get("company") or t.get("customer") or "").strip().lower()
    slug = re.sub(r"[^a-z0-9]+", "", (t.get("company") or t.get("customer") or "").lower())[:20]
    return f"{slug or 'customer'}{hashlib.sha256(who.encode()).hexdigest()[:8]}{(t.get('currency') or '').lower()}"


def _tax_number(t: dict) -> str:
    """Giddh refuses "GB123456789": it wants a UK VAT number as digits only. Other countries' numbers go as they are."""
    n = t.get("gstin") or ""
    return n[2:] if t.get("country") == rules.UK and n[:2] in ("GB", "XI") else n


def _address(t: dict) -> dict:
    state = next(((code, name, digits) for digits, (code, name) in rules.STATES.items() if name == t.get("state")), None)
    return {"address": t.get("address") or "", "gstNumber": _tax_number(t), "isDefault": True, "isComposite": False,
            **({"stateCode": state[0], "stateName": state[1]} if state else {})}


def ensure_customer(entity: str, unique: str, t: dict) -> str:
    acc = customer_id(t)
    try:
        request(entity, "GET", f"/v2{_co(unique)}/accounts/{quote(acc, safe='')}")
        return acc
    except Refused as exc:
        if exc.status != 404:
            raise
    body = {"name": t.get("company") or t.get("customer"), "uniqueName": acc, "email": t.get("email") or "", "openingBalanceType": "DEBIT", "openingBalance": 0,
            "currency": t["currency"], "country": {"countryCode": rules.CODES[t["country"]]}, "addresses": [_address(t)]}
    path = f"/v2{_co(unique)}/groups/{DEBTORS}/accounts"
    try:
        made = request(entity, "POST", path, body=body)
    except Refused as exc:                          # Giddh checks that the address can get mail; the account does not need one
        if not (body["email"] and "email" in str(exc).lower() and "invalid" in str(exc).lower()):
            raise
        made = request(entity, "POST", path, body={**body, "email": ""})
    return (made or {}).get("uniqueName") or acc


# ------------------------------------------------------------------------ invoices and payments
def _voucher(b: dict) -> dict:
    return {"number": str(b.get("number") or b.get("voucherNumber") or ""), "uid": b.get("uniqueName") or "", "url": b.get("viewInvoiceLink") or "",
            "total": minor((b.get("grandTotal") or {}).get("amountForAccount")), "due": minor((b.get("balanceTotal") or b.get("balanceDue") or {}).get("amountForAccount")),
            "status": str(b.get("status") if b.get("balanceTotal") else b.get("balanceStatus") or b.get("status") or "").upper()}


def _exchange(conf: dict, t: dict) -> float:
    return float(t.get("rate") or 1) if conf.get("currency") not in (None, "", t["currency"]) else 1


def create_invoice(entity: str, conf: dict, account: str, t: dict, date: str, due: str, note: str) -> dict:
    """A sales invoice whose total, tax included, is the ticket's amount. In another currency than the books, at the ticket's rate."""
    exchange = _exchange(conf, t)
    rate = float(conf.get("tax_rate") or 0) if conf.get("tax") else 0
    net = round(t["amount"] / (1 + rate / 100)) / 100
    a = _address(t)
    party = {"name": t.get("company") or t.get("customer"), "address": [a["address"]] if a["address"] else [], "countryCode": rules.CODES[t["country"]], "gstNumber": a["gstNumber"],
             **({"stateCode": a["stateCode"], "state": {"code": a["stateCode"], "name": a["stateName"]}} if a.get("stateCode") else {})}
    b = request(entity, "POST", f"/v4{_co(conf['company'])}/accounts/{quote(account, safe='')}/vouchers/generate", V2, {
        "type": "sales", "date": day(date), "dueDate": day(due), "exchangeRate": exchange,
        "account": {"uniqueName": account, "name": party["name"], "currency": {"code": t["currency"]}, "billingDetails": party, "shippingDetails": party},
        "entries": [{"date": day(date), "description": note, "voucherType": "sales",
                     "transactions": [{"account": {"uniqueName": conf["income"], "name": conf.get("income_name") or conf["income"]}, "amount": {"amountForAccount": net, "amountForCompany": round(net * exchange, 2)}}],
                     "taxes": [{"uniqueName": conf["tax"], "calculationMethod": "OnTaxableAmount"}] if conf.get("tax") else [], "discounts": []}],
        "templateDetails": {"other": {}}}) or {}
    v = _voucher(b)
    if not v["number"] or not v["uid"]:
        raise Unclear("Giddh did not say which invoice it made.")
    return v


def get_invoice(entity: str, unique: str, account: str, uid: str) -> dict:
    return _voucher(request(entity, "POST", f"/v4{_co(unique)}/accounts/{quote(account, safe='')}/vouchers", V2, {"uniqueName": uid, "type": "sales"}) or {})


def find_invoices(entity: str, unique: str, account: str, date: str) -> list[dict]:
    """The customer's invoices of one day, to see whether an unclear one was made."""
    b = request(entity, "POST", _co(unique) + "/vouchers/get-all", {**V2, "type": "sales", "page": 1, "count": 200, "from": day(date), "to": day(date)}, {"from": day(date), "to": day(date)}) or {}
    return [_voucher(i) for i in b.get("items") or [] if (i.get("account") or {}).get("uniqueName") == account]


def pay(entity: str, conf: dict, account: str, t: dict, uid: str, number: str, amount: int, date: str, into: str, note: str) -> dict:
    """A receipt for the whole invoice, linked to it in the same step: {number, uid}.

    Giddh's own "mark as paid" (/invoices/{id}/action) is not used: for these companies it answers "Voucher updated" and records nothing."""
    exchange = _exchange(conf, t)
    money = {"amountForAccount": amount / 100, "amountForCompany": round(amount / 100 * exchange, 2)}
    b = request(entity, "POST", f"/v4{_co(conf['company'])}/accounts/{quote(account, safe='')}/vouchers/generate", V2, {
        "type": "receipt", "date": day(date), "exchangeRate": exchange, "account": {"uniqueName": account, "currency": {"code": t["currency"]}},
        "entries": [{"date": day(date), "description": note, "voucherType": "receipt", "transactions": [{"account": {"uniqueName": into}, "amount": money}], "taxes": [], "discounts": []}],
        "adjustments": [{"uniqueName": uid, "voucherType": "sales", "voucherNumber": number, "amount": money}], "templateDetails": {"other": {}}}) or {}
    if not b.get("number"):
        raise Unclear("Giddh did not say which receipt it made.")
    return {"number": str(b["number"]), "uid": b.get("uniqueName") or ""}


def pdf(entity: str, unique: str, uid: str, kind: str = "sales") -> bytes:
    """An invoice (sales) or a receipt, as Giddh prints it."""
    b = request(entity, "POST", _co(unique) + "/download-file", {**V2, "fileType": "base64", "downloadOption": "VOUCHER"}, {"uniqueName": uid, "voucherType": kind})
    try:
        pdf = base64.b64decode((b or {}).get("data") or "")
    except (binascii.Error, ValueError, AttributeError):
        pdf = b""
    if not pdf.startswith(b"%PDF"):
        raise Refused("Giddh did not give the PDF.")
    return pdf
