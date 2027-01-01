"""The emails a person checks and sends. Plain text, filled from the ticket; the body can be edited before it goes."""
from __future__ import annotations

from . import rules

KINDS = {"payment_link": "Payment link", "kyc_request": "KYC request", "invoice": "Invoice", "receipt": "Receipt", "reminder": "Payment reminder"}


def body(kind: str, t: dict, company: str, to_customer: bool) -> str:
    """to_customer: it is written to the customer. Otherwise to the salesperson, who passes it on, so it names the customer."""
    who, amount = t.get("customer") or t.get("company") or "", rules.show(t.get("amount"), t.get("currency") or "")
    hi = f"Hi {who}," if who and to_customer else "Hi,"
    if who and not to_customer:
        hi += f"\n\nThis is for {who}" + (f" ({t['company']})" if t.get("company") and t["company"] != who else "") + "."
    for_what = f" for {t['description']}" if t.get("description") else ""
    link, inv, rec = t.get("link") or "", t.get("invoice") or {}, t.get("receipt") or {}
    pay = f"\n\nYou can pay here:\n{link}" if link else ""
    if kind == "payment_link":
        after = f"Your invoice is {inv['number']}:\n{inv.get('url') or ''}".rstrip(":\n") if inv.get("number") else "We will share the invoice once the payment is received."
        mid = f"Please use the link below to pay {amount}{for_what}:\n{link}\n\n{after}"
    elif kind == "kyc_request":
        papers = ["GST registration certificate (if registered)", "PAN card of the business"] if t.get("country") == rules.IN else [
            "Company registration certificate (or a government photo ID, if you are not a company)", "VAT or tax registration number (if you have one)"]
        of = f" of {t['company']}" if t.get("company") and to_customer else ""
        mid = (f"Before we can share the payment link{for_what}, we need the KYC documents{of} for our records:\n" + "".join(f"- {p}\n" for p in [*papers, "Registered address"])
               + "\nPlease reply to this email with them attached. We only need them once.")
    elif kind == "receipt":
        mid = f"Thank you, we have received the payment of {amount}. Here is the receipt {rec.get('number') or ''} for invoice {inv.get('number') or ''}:\n{rec.get('url') or ''}"
    elif kind == "invoice" and t.get("payment") and rec.get("url"):
        mid = (f"Thank you, we have received the payment of {amount}{for_what}. Your invoice and receipt are here:\n\n"
               f"Invoice {inv.get('number') or ''}:\n{inv.get('url') or ''}\n\nReceipt {rec.get('number') or ''}:\n{rec['url']}")
    elif kind == "invoice" and t.get("payment"):
        mid = f"Thank you, we have received the payment. Here is invoice {inv.get('number') or ''} of {amount}{for_what}:\n{inv.get('url') or ''}"
    elif kind == "invoice":
        mid = f"Please find invoice {inv.get('number') or ''} of {amount}{for_what}:\n{inv.get('url') or ''}{pay}"
    else:
        ref = f"invoice {inv['number']}" if inv.get("number") else "the payment"
        mid = f"This is a reminder that {ref} of {amount}{for_what} is still unpaid.{pay}\n\nIf you have already paid, please share the payment reference."
    return f"{hi}\n\n{mid}\n\nRegards,\nAccounts team\n{company}"
