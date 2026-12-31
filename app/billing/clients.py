"""Clients: who has been billed before, and whether their KYC is done. One document per client, in a table of its own.

KYC belongs to the client, so it is asked for once. Two requests are the same client when the GSTIN is the same, or the
company and country are, or the email address is and the companies do not differ (an agency may write for several)."""
from __future__ import annotations

import datetime as dt
import re
import uuid
from typing import Optional

from ..store import get_store
from . import rules

COLL, KIND = "billing_clients", "billing_client"
FIELDS = ("customer", "company", "email", "country", "state", "address", "gstin")


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None).isoformat()


def _name(s: Optional[str]) -> str:
    """'Acme Pvt. Ltd.' and 'ACME Private Limited' are one company."""
    s = re.sub(r"[^\w\s]", " ", (s or "").lower())
    s = re.sub(r"\bprivate\b", "pvt", re.sub(r"\blimited\b", "ltd", s))
    return re.sub(r"\s+", " ", s).strip()


def get(cid: Optional[str]) -> Optional[dict]:
    c = get_store().get(COLL, cid) if cid else None
    return c if c and c.get("kind") == KIND else None


def all_clients() -> list[dict]:
    out = [c for c in get_store().list(COLL) if c.get("kind") == KIND]
    out.sort(key=lambda c: _name(c.get("company") or c.get("customer")))
    return out


def same(c: dict, t: dict) -> bool:
    a, b = (c.get("gstin") or "").upper(), (t.get("gstin") or "").upper()
    if a and b:
        return a == b
    x, y = _name(c.get("company")), _name(t.get("company"))
    if x and y and x != y:
        return False
    if x and x == y and c.get("country") and c.get("country") == t.get("country"):
        return True
    return bool(c.get("email")) and (c["email"] or "").lower() == (t.get("email") or "").lower()


def _known(t: dict) -> bool:
    """A name alone is not enough to say who somebody is."""
    return bool(t.get("gstin") or t.get("email") or (t.get("company") and t.get("country")))


def link(t: dict) -> None:
    """Give the ticket its client (made when new) and the client's KYC. Called with the tickets' lock held; changes t."""
    old = t.get("client_id")
    if not _known(t):
        t["client_id"] = None
    else:
        current = get(old)
        c = current if current and same(current, t) else next((c for c in all_clients() if same(c, t)), None)
        if c is None:
            c = {"id": str(uuid.uuid4()), "kind": KIND, "created_at": _now(), "kyc": {"status": "missing"}}
        before = dict(c)
        for k in ("gstin", "state", "address"):         # what an earlier request already told us
            if not t.get(k) and c.get(k) and c.get("country") == t.get("country"):
                t[k] = c[k]
        c.update({k: t[k] for k in FIELDS if t.get(k)})
        if c != before:
            save(c)
        t["client_id"] = c["id"]
    if t["client_id"] != old or not t.get("kyc"):       # another client: what was decided for the old one does not count
        c = get(t["client_id"])
        t["kyc"] = dict(c["kyc"]) if c else {"status": "missing"}
        t["kyc_docs"] = False


def save(c: dict) -> None:
    c["updated_at"] = _now()
    get_store().put(COLL, c["id"], c)


def public(c: dict, own: list[dict]) -> dict:
    """own: this client's tickets, newest first."""
    got: dict[str, int] = {}
    for t in own:
        if t.get("payment") and t.get("currency"):
            got[t["currency"]] = got.get(t["currency"], 0) + t["payment"]["amount"]
    return {**{k: c.get(k) for k in ("id", *FIELDS, "kyc")}, "requests": len(own), "open": sum(t["status"] in rules.OPEN for t in own),
            "last": own[0].get("received_at") if own else None, "received": [rules.show(v, k) for k, v in got.items()]}
