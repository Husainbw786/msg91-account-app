"""A pretend Giddh with four companies, answering in the shapes of https://giddh.com/api. For tests and local demos only."""
import base64
from urllib.parse import unquote

from app.billing import giddh

COMPANIES = {"demo-in": ("Demo India", "INR"), "demo-uk": ("Demo UK", "GBP"), "demo-uae": ("Demo Dubai", "AED"), "demo-usd": ("Demo Superhero", "USD")}
LINKS = {e: {"company": c, "income": "blog-inclusion", "income_name": "Blog Inclusion", "tax": "gst18" if e == "IN" else "", "tax_rate": 18 if e == "IN" else 0,
             "currency": COMPANIES[c][1], "accounts": {"Stripe": "stripe", "Razorpay": "razorpay", "PayPal": "paypal", "Bank transfer": "bank"}}
         for e, c in zip(("IN", "UK", "UAE", "INTL"), COMPANIES)}


def pdf(text: str) -> bytes:
    """A small real PDF, so that a browser can show it."""
    page = f"BT /F1 22 Tf 60 760 Td ({text}) Tj ET".encode()
    parts = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>", b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
             b"<</Length %d>>stream\n%s\nendstream" % (len(page), page), b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    out, at = b"%PDF-1.4\n", []
    for i, x in enumerate(parts, 1):
        at.append(len(out))
        out += b"%d 0 obj%s endobj\n" % (i, x)
    return out + b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % a for a in at) + b"trailer<</Size 6/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % len(out)


class FakeGiddh:
    def __init__(self):
        self.customers, self.vouchers, self.calls, self.added, self.receipts = {}, {}, [], [], []
        self.fail = {}                              # "invoice" / "pay" -> exception to raise; ("invoice", "after") does the work first
        self.ignore_tax = self.ignore_link = False

    def made(self, what):
        return [c for c in self.calls if c == what]

    def _step(self, what, work):
        self.calls.append(what)
        if (what, "after") in self.fail:
            work()
            raise self.fail[(what, "after")]
        if what in self.fail:
            raise self.fail[what]
        return work()

    def request(self, entity, method, path, params=None, body=None):
        p = [unquote(x) for x in path.strip("/").split("/")]
        p = p[1:] if p[0] in ("v2", "v4") else p
        if p[0] == "users":
            return [{"uniqueName": c, "name": n, "branchCount": 1} for c, (n, _) in COMPANIES.items()] if p[1] == "owner@demo.example" else []
        assert p[0] == "company"
        if p[1] not in COMPANIES:
            raise giddh.Refused("Please make sure company exist and you have appropriate permissions.", 404)
        co, rest = p[1], p[2:]
        name, cur = COMPANIES[co]
        if not rest:
            return {"uniqueName": co, "name": name, "baseCurrency": cur, "voucherVersion": 2, "subscription": {"invoicesRemaining": 1168}}
        if rest == ["flatten-accounts"]:
            row = lambda u, n, *g: {"uniqueName": u, "name": n, "parentGroups": [{"uniqueName": x} for x in g]}
            return {"totalPages": 1, "results": [row("blog-inclusion", "Blog Inclusion", "revenuefromoperations"), row("stripe", "Stripe", "currentassets", "bankaccounts"),
                                                 row("razorpay", "Razorpay", "currentassets", "bankaccounts"), row("paypal", "PayPal", "currentassets"), row("bank", "Bank", "bankaccounts"),
                                                 row("someone", "Some Customer", "currentassets", "sundrydebtors"), row("rent", "Rent", "indirectexpenses"),
                                                 row("taxonexport", "Tax On Export", "currentassets", "taxonexport"), *(row(u, n, "currentassets", "bankaccounts") for c, u, n in self.added if c == co)]}
        if rest == ["tax"]:
            return [{"uniqueName": "gst18", "name": "GST 18", "taxDetail": [{"date": "01-04-2026", "taxValue": 18}]}] if cur == "INR" else []
        if rest[:1] == ["accounts"] and len(rest) == 2:
            if (co, rest[1]) not in self.customers:
                raise giddh.Refused("Please make sure account exist", 404)
            return self.customers[(co, rest[1])]
        if rest[:2] == ["groups", "bankaccounts"]:
            self.added.append((co, body["uniqueName"], body["name"]))
            return {"uniqueName": body["uniqueName"]}
        if rest[0] == "groups":
            if (body.get("email") or "").endswith("@no-mail.example"):
                raise giddh.Refused(f"The email: {body['email']} is invalid.", 400)
            return self._step("customer", lambda: self.customers.setdefault((co, body["uniqueName"]), body))
        if rest[-2:] == ["vouchers", "generate"] and body["type"] == "receipt":
            return self._step("pay", lambda: self._pay(co, rest[1], body))
        if rest == ["download-file"]:
            what = body["uniqueName"].replace("r", "RCPT-") if body["voucherType"] == "receipt" else self.vouchers[(co, body["uniqueName"])]["number"]
            return {"data": base64.b64encode(pdf(what)).decode(), "attachments": []}
        if rest[-2:] == ["vouchers", "generate"]:
            return self._step("invoice", lambda: self._invoice(co, rest[1], body))
        if rest[0] == "accounts" and rest[-1] == "vouchers":
            return self.vouchers[(co, body["uniqueName"])]
        if rest == ["vouchers", "get-all"]:
            return {"items": [{"voucherNumber": v["number"], "uniqueName": v["uniqueName"], "account": {"uniqueName": v["acc"]}, "grandTotal": v["grandTotal"], "balanceDue": v["balanceTotal"],
                               "balanceStatus": v["status"]} for (c, _), v in self.vouchers.items() if c == co and v["date"] == body["from"]]}
        if rest[0] == "invoices":
            return "Voucher updated."                # as the real one: it says so and records nothing
        raise AssertionError(path)

    def _invoice(self, co, acc, body):
        cur = body["account"]["currency"]["code"]
        assert self.customers[(co, acc)]["currency"] == cur and (cur == COMPANIES[co][1]) == (body["exchangeRate"] == 1)
        n, e = len(self.vouchers) + 1, body["entries"][0]
        total = sum(x["amount"]["amountForAccount"] for x in e["transactions"])
        total = round(total * (1.18 if e["taxes"] and not self.ignore_tax else 1), 2)
        v = {"number": f"{co[5:].upper()}-{n}", "uniqueName": f"v{n}", "acc": acc, "date": body["date"], "grandTotal": {"amountForAccount": total}, "balanceTotal": {"amountForAccount": total},
             "status": "UNPAID", "viewInvoiceLink": f"https://giddh.example/{co}/v{n}", "sent": body}
        self.vouchers[(co, v["uniqueName"])] = v
        return v

    def _pay(self, co, acc, body):
        link, line = body["adjustments"][0], body["entries"][0]["transactions"][0]
        v = self.vouchers[(co, link["uniqueName"])]
        assert (v["acc"], v["number"]) == (acc, link["voucherNumber"]) and link["amount"] == line["amount"] and body["exchangeRate"] == v["sent"]["exchangeRate"]
        self.receipts.append(body)
        if not self.ignore_link:
            left = round(v["balanceTotal"]["amountForAccount"] - link["amount"]["amountForAccount"], 2)
            v.update(balanceTotal={"amountForAccount": left}, status="PAID" if left <= 0 else "PARTIAL-PAID", into=line["account"]["uniqueName"], paid_on=body["date"])
        return {"number": f"RCPT-{len(self.receipts)}", "uniqueName": f"r{len(self.receipts)}", "type": "receipt"}
