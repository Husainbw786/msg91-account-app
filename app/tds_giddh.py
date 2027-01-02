"""The TDS receivable ledger as booked in Giddh. It only reads: nothing is ever posted or changed there.

There are two ways in. GIDDH_AUTH_KEY_TDS, when it is set on the server, is the Auth-Key of a Giddh user who may view the books: it goes
straight to Giddh's API, is used for this alone, and leaves Billing's connection out of it. Without it, the connection made in Billing
settings is used, which goes through Giddh's MCP server. Nothing else has to be set: the company is the one named on the Government statement, and the
account is its "TDS RECEIVABLE" account of that financial year. When either is not certain the reason is given instead of a guess.
The entries are used only when they add up to the totals and the closing balance that Giddh itself gives for the account."""
from __future__ import annotations

import datetime as dt
import os
import re
from decimal import Decimal
from urllib.parse import quote

import httpx

from recon.tdsreco import inr, name_key, same_company

from .billing import giddh, giddh_mcp, tickets

CONNECTIONS = ("ALL", "IN", "UK", "UAE", "INTL")
OWN, OWN_KEY, API = "TDS", "GIDDH_AUTH_KEY_TDS", "https://api.giddh.com"
PAGE, PAGES = 200, 100
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
CONNECT = "An administrator connects it in Billing, Settings, with a Giddh login that can open the company's books."


class NoBooks(RuntimeError):
    """The booked entries could not be read, with the reason in plain words. No result is shown without them."""


def _get(conn: str, path: str, **params):
    try:
        return (_direct(path, params) if conn == OWN else giddh.request(conn, "GET", path, params or None)) or {}
    except (giddh.Refused, giddh.Unclear) as exc:
        if conn != OWN and "401" in str(exc):                       # the MCP server took our sign-in, and was refused itself behind it
            raise NoBooks("Giddh is connected, but its MCP server was refused the data (401). This is on Giddh's side: our sign-in was accepted, so connecting again does not help. "
                          f"Try again later, or an administrator sets {OWN_KEY} on the server so that the books are read from Giddh directly.") from exc
        raise NoBooks(f"Giddh: {exc}") from exc


def _direct(path: str, params: dict):
    """One GET to Giddh's own API with the key that is only for this."""
    query = {k: str(v).lower() if isinstance(v, bool) else v for k, v in params.items()}
    try:
        with httpx.Client(timeout=60) as c:
            r = c.get(API + path, params=query, headers={"Auth-Key": os.environ[OWN_KEY].strip(), "Accept": "application/json", "User-Agent": "accounts-tds/1.0"})
    except httpx.HTTPError as exc:
        raise giddh.Unclear("no answer in time. Try again.") from exc
    try:
        data = r.json()
    except ValueError:
        data = {}
    if isinstance(data, dict) and data.get("code") == "INVALID_AUTH_KEY":
        raise giddh.Refused(f"the key in {OWN_KEY} is not valid. Copy the Auth-Key again from the Giddh profile of that user.", 401)
    return giddh._answer(r.status_code, data if isinstance(data, dict) else {}, False)


def _paise(v) -> int:
    return int((Decimal(str(v or 0)) * 100).to_integral_value(rounding="ROUND_HALF_UP"))


def _signed(b: dict | None) -> int:
    """{amount, type} -> paise, debit positive."""
    b = b or {}
    return _paise(b.get("amount")) * (-1 if b.get("type") == "CREDIT" else 1)


def _connections() -> list[str]:
    """Each Giddh login once: the key for TDS alone when there is one; otherwise the shared login and those of single companies."""
    if os.environ.get(OWN_KEY, "").strip():
        return [OWN]
    signed = giddh_mcp.public()
    return [c for c in CONNECTIONS if (c in signed and not signed[c]["ended"]) or os.environ.get("GIDDH_AUTH_KEY" + ("" if c == "ALL" else f"_{c}"))]


def _companies(conn: str) -> dict[str, str]:
    """unique name -> name of every company this Giddh login can open."""
    last = _get(conn, "/state-details").get("companyUniqueName") or ""
    out: dict[str, str] = {}
    if last:
        co = _get(conn, "/company/" + quote(last, safe=""))
        out[co.get("uniqueName") or last] = co.get("name") or ""
        # Giddh answers 401 for the list of anybody but the user who asks, and a shared company names several users
        for login in dict.fromkeys(r["sharedWith"]["uniqueName"] for r in co.get("userEntityRoles") or [] if (r.get("sharedWith") or {}).get("uniqueName")):
            try:
                rows = _get(conn, f"/users/{quote(login, safe='')}/v2/companies")
            except NoBooks:
                continue
            out |= {c["uniqueName"]: c.get("name") or "" for c in (rows if isinstance(rows, list) else []) if isinstance(c, dict) and c.get("uniqueName")}
            break
    chosen = ((tickets.settings()["entities"].get(conn) or {}).get("giddh") or {}).get("company")
    if chosen and chosen not in out:
        out[chosen] = giddh.company(conn, chosen)["name"]
    return out


def find_company(name: str) -> tuple[str, str, str]:
    """(connection, unique name, name) of the Giddh company with the name on the Government statement."""
    conns = _connections()
    if not conns:
        raise NoBooks(f"Giddh is not connected, so the booked TDS could not be read. {CONNECT}")
    hits, seen, trouble = {}, {}, None
    for c in conns:
        try:
            for unique, title in _companies(c).items():
                seen[unique] = title
                if name_key(title) == name_key(name) and same_company(title, name):
                    hits.setdefault(unique, (c, unique, title))
        except (NoBooks, giddh.Refused, giddh.Unclear) as exc:       # another connection may still have it
            trouble = exc
    if len(hits) == 1:
        return next(iter(hits.values()))
    if hits:
        raise NoBooks(f"Giddh has {len(hits)} companies named {name}. Keep access to only one of them for this login.")
    if trouble:
        raise trouble if isinstance(trouble, NoBooks) else NoBooks(f"Giddh: {trouble}")
    can = ", ".join(sorted(filter(None, seen.values()))) or "no company"
    raise NoBooks(f"The Government sheet is for {name}, but the connected Giddh login cannot open that company. It can open: {can}. {CONNECT}")


def find_account(conn: str, company: str, year: str) -> tuple[str, str]:
    """(unique name, name) of the TDS receivable account of the financial year, such as '2026-27'."""
    found: dict[str, str] = {}
    for page in range(1, 11):
        b = _get(conn, f"/company/{quote(company, safe='')}/v3/account-search", q="tds", page=page, count=PAGE)
        rows = b.get("results") or []
        for a in rows:
            groups = {g.get("uniqueName") for g in a.get("parentGroups") or []}
            if a.get("type", "ACCOUNT") == "ACCOUNT" and a.get("uniqueName") and (re.search(r"tds\W*receivable", a.get("name") or "", re.I) or "tdsreceivable" in groups):
                found[a["uniqueName"]] = a.get("name") or a["uniqueName"]
        if len(rows) < PAGE:
            break
    y, z = year[:4], year[-2:]
    of_year = {k: v for k, v in found.items() if re.search(rf"(?<!\d)({y}|{y[2:]})\s*[-/–_]\s*({y[:2]}{z}|{z})(?!\d)", v)}
    undated = {k: v for k, v in found.items() if not re.search(r"\d{2}\s*[-/–_]\s*\d{2}", v)}
    pick = of_year or (undated if len(found) == len(undated) else {})
    if len(pick) == 1:
        return next(iter(pick.items()))
    names = ", ".join(sorted((pick or found).values()))
    raise NoBooks(f"Giddh has no TDS receivable account for {year}." + (f" It has: {names}." if names else "") if not pick else
                  f"Giddh has more than one TDS receivable account for {year}: {names}. Keep one of them for the year, then try again.")


def _entries(conn: str, path: str, period: dict) -> list[dict]:
    rows, page = [], 1
    while True:
        b = _get(conn, path + "/giddh-ledger", **period, page=page, count=PAGE, sort="asc", accountCurrency=False)
        for side, key in (("debit", "debitTransactions"), ("credit", "creditTransactions")):
            for t in b.get(key) or []:
                p = t.get("particular") or {}
                day = dt.datetime.strptime(t["entryDate"], "%d-%m-%Y").date().isoformat()
                rows.append({"date": day, "name": (p.get("name") or "").strip(), "user": (p.get("uniqueName") or "").strip(), "debit": 0, "credit": 0, side: _paise(t.get("amount")),
                             "voucher": str(t.get("voucherNumber") or ""), "note": str(t.get("description") or "")[:200]})
        if page >= int(b.get("totalPages") or 0) or page >= PAGES:
            break
        page += 1
    return sorted(rows, key=lambda r: r["date"])                     # stable: Giddh's order stays within a date


def fetch(company: str, year: str) -> dict:
    """The booked entries of the year so far, checked against Giddh's own totals. Amounts in paise."""
    if not company:
        raise NoBooks("The Government sheet does not say whose statement it is (Name of Assessee), so the company in Giddh cannot be chosen.")
    conn, unique, title = find_company(company)
    acc, acc_name = find_account(conn, unique, year)
    start, today = dt.date(int(year[:4]), 4, 1), dt.datetime.now(IST).date()
    end = max(start, min(today, dt.date(start.year + 1, 3, 31)))
    period = {"from": start.strftime("%d-%m-%Y"), "to": end.strftime("%d-%m-%Y")}
    path = f"/company/{quote(unique, safe='')}/accounts/{quote(acc, safe='')}"
    for attempt in (1, 2):                                          # once more when somebody was posting in between
        rows = _entries(conn, path, period)
        b = _get(conn, "/v2" + path + "/balance", **period, accountCurrency=False)
        opening, closing = _signed(b.get("forwardedBalance")), _signed(b.get("closingBalance"))
        debit, credit = sum(r["debit"] for r in rows), sum(r["credit"] for r in rows)
        if (debit, credit, opening + debit - credit) == (_paise(b.get("debitTotal")), _paise(b.get("creditTotal")), closing):
            return {"company": title, "account": acc_name, "from": start.isoformat(), "to": end.isoformat(), "opening": opening, "debit": debit, "credit": credit,
                    "closing": closing, "entries": rows, "read_at": dt.datetime.now(IST).strftime("%d %b %Y, %H:%M")}
    raise NoBooks(f"The entries read from Giddh ({inr(opening + debit - credit)}) do not add up to its closing balance ({inr(closing)}), so they are not used. Try again.")
