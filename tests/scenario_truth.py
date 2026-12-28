"""Business scenarios between Walkover (the seller) and one customer, with the correct answer worked out.

Synthetic data only. Each scenario is a list of events; an event is what Walkover booked, what the customer booked
(either may be missing), and which kind of reconciling difference it is. From that the test knows, for any file
format the books are written in:
  - each ledger's opening and closing balance,
  - which Walkover entry must be paired with which customer entry,
  - how much must land in each bridge category (tds / not accounted / timing / opening), and that the rest is 0.

Amounts are paise. Walkover's books: invoice = debit, receipt = credit. Customer's books: our invoice = credit
(payable), payment = debit.
"""
from __future__ import annotations

import datetime as dt
import random
from dataclasses import dataclass, field
from typing import Optional

D = dt.date


@dataclass
class Book:
    """One booking in one party's books."""
    date: dt.date
    no: str                      # this party's own document number ("" = none)
    vtype: str                   # Sales / Receipt / Credit Note / Journal / Purchase / Payment / Debit Note ...
    narration: str
    dr: int = 0
    cr: int = 0
    ref: str = ""                # the other party's number quoted on the row (customer side: our invoice no)
    base: Optional[int] = None   # taxable value (Walkover invoices: printed as base + IGST lines in some formats)


@dataclass
class Event:
    name: str
    w: Optional[Book]
    c: Optional[Book]
    cat: str                     # matched | tds | not accounted | timing
    pair: bool = True            # W and C entries must end up in the same match


@dataclass
class Scenario:
    name: str
    title: str
    customer: str
    w_opening: int               # Walkover's books, Dr +
    c_opening: int               # customer's books, Dr + (a payable to Walkover is negative)
    events: list[Event] = field(default_factory=list)
    period: tuple = (D(2025, 4, 1), D(2026, 3, 31))

    # ---- the answer
    def w_books(self) -> list[Book]:
        return sorted([e.w for e in self.events if e.w], key=lambda b: b.date)

    def c_books(self) -> list[Book]:
        return sorted([e.c for e in self.events if e.c], key=lambda b: b.date)

    def w_closing(self) -> int:
        return self.w_opening + sum(b.dr - b.cr for b in self.w_books())

    def c_closing(self) -> int:
        return self.c_opening + sum(b.dr - b.cr for b in self.c_books())

    def expected(self) -> dict[str, int]:
        """Bridge totals by category, in Walkover's direction (what turns Walkover's closing into the customer's)."""
        out: dict[str, int] = {"opening": -self.c_opening - self.w_opening}
        for e in self.events:
            c_eff = -(e.c.dr - e.c.cr) if e.c else 0
            w_eff = (e.w.dr - e.w.cr) if e.w else 0
            out[e.cat] = out.get(e.cat, 0) + c_eff - w_eff
        return out


# ---------------------------------------------------------------------------------------------- building blocks
def gross(base: int) -> int:
    return base + round(base * 0.18)


def tds(base: int, pct: int = 2) -> int:
    return round(base * pct / 100 / 100) * 100          # to the rupee


def inv_w(no, d, base, narr="SMS credits") -> Book:
    return Book(d, no, "Sales", narr, dr=gross(base), base=base)


def rcpt_w(no, d, amt, narr="Bank receipt") -> Book:
    return Book(d, no, "Receipt", narr, cr=amt)


def inv_c(no, d, amt, ref="", narr="Walkover messaging") -> Book:
    return Book(d, no, "Purchase", narr, cr=amt, ref=ref)


def pay_c(no, d, amt, narr="Bank payment", ref="") -> Book:
    return Book(d, no, "Payment", narr, dr=amt, ref=ref)


def R(rupees: float) -> int:
    return round(rupees * 100)


# ---------------------------------------------------------------------------------------------- scenarios
def s_standard() -> Scenario:
    """A typical quarter: our numbers quoted, net-of-TDS booking, UTR payments, credit note, one payment for two
    invoices, an invoice not booked, a penalty debit note, an advance in transit."""
    s = Scenario("standard", "Typical quarter", "Brightline Retail Pvt Ltd", R(59000), -R(59000))
    b1, b2, b3, b4, b5 = R(100000), R(200000), R(50000), R(100000), R(30000)
    s.events += [
        Event("inv gross", inv_w("250405-11", D(2025, 4, 5), b1), inv_c("PB/25-26/101", D(2025, 4, 7), gross(b1), "250405-11"), "matched"),
        Event("pay opening (UTR)", rcpt_w("RCPT/25-26/031", D(2025, 4, 11), R(59000), "NEFT UTR HDFCN52025041098765"),
              pay_c("BP/25-26/051", D(2025, 4, 10), R(59000), "NEFT UTR HDFCN52025041098765 Agst 250315-07"), "matched"),
        Event("inv net of TDS", inv_w("250412-14", D(2025, 4, 12), b2), inv_c("PB/25-26/108", D(2025, 4, 14), gross(b2) - tds(b2), "250412-14"), "tds"),
        Event("TDS journal", None, Book(D(2025, 4, 15), "JV/25-26/012", "Journal", "TDS u/s 194J on 250405-11", dr=tds(b1), ref="250405-11"), "tds", pair=False),
        Event("pay net (UTR)", rcpt_w("RCPT/25-26/038", D(2025, 4, 23), gross(b1) - tds(b1), "NEFT UTR HDFCN52025042212345"),
              pay_c("BP/25-26/060", D(2025, 4, 22), gross(b1) - tds(b1), "NEFT UTR HDFCN52025042212345"), "matched"),
        Event("inv 3", inv_w("250502-21", D(2025, 5, 2), b3), inv_c("PB/25-26/131", D(2025, 5, 5), gross(b3), "250502-21"), "matched"),
        Event("inv 4", inv_w("250503-22", D(2025, 5, 3), b4), inv_c("PB/25-26/132", D(2025, 5, 5), gross(b4), "250503-22"), "matched"),
        Event("credit note", Book(D(2025, 5, 15), "CN-250515-2", "Credit Note", "Discount on 250503-22", cr=R(11800), ref="250503-22"),
              Book(D(2025, 5, 18), "DN/25-26/007", "Debit Note", "Walkover credit note CN-250515-2", dr=R(11800), ref="CN-250515-2"), "matched"),
        Event("pay inv 2 (RTGS)", rcpt_w("RCPT/25-26/052", D(2025, 5, 21), gross(b2) - tds(b2), "RTGS UTR ICICR52025052000111"),
              pay_c("BP/25-26/071", D(2025, 5, 20), gross(b2) - tds(b2), "RTGS UTR ICICR52025052000111"), "matched"),
        Event("one payment, two receipts", rcpt_w("RCPT/25-26/060", D(2025, 5, 31), R(40000)),
              pay_c("BP/25-26/079", D(2025, 5, 30), gross(b3) + gross(b4) - R(11800)), "matched"),
        Event("…second receipt", rcpt_w("RCPT/25-26/061", D(2025, 5, 31), gross(b3) + gross(b4) - R(11800) - R(40000)), None, "matched", pair=False),
        Event("inv not booked", inv_w("250620-35", D(2025, 6, 20), b5), None, "not accounted", pair=False),
        Event("penalty DN", None, Book(D(2025, 6, 10), "DN/25-26/011", "Debit Note", "Late delivery penalty", dr=R(1500)), "not accounted", pair=False),
        Event("advance in transit", None, pay_c("BP/25-26/090", D(2025, 6, 29), R(50000), "NEFT UTR HDFCN52025062900333 advance"), "timing", pair=False),
    ]
    return s


def s_tds_journals_10pct() -> Scenario:
    """Professional services: the customer books every invoice gross, then a 10% TDS journal quoting it, and pays
    the net amount quoting the invoice."""
    s = Scenario("tds10", "Gross booking + 10% TDS journals", "Northwind Consulting LLP", 0, 0)
    d = D(2025, 4, 10)
    for i, base in enumerate([R(250000), R(180000), R(320000), R(90000)]):
        no = f"25{d.month:02d}{d.day:02d}-{40 + i}"
        s.events += [
            Event(f"inv {no}", inv_w(no, d, base, "Consulting"), inv_c(f"PUR-{1001 + i}", d + dt.timedelta(days=2), gross(base), no), "matched"),
            Event(f"tds {no}", None, Book(d + dt.timedelta(days=3), f"JV-{2001 + i}", "Journal", f"TDS 194J @10% on {no}",
                                          dr=tds(base, 10), ref=no), "tds", pair=False),
            Event(f"pay {no}", rcpt_w(f"RCPT-{3001 + i}", d + dt.timedelta(days=20), gross(base) - tds(base, 10), f"NEFT against {no}"),
                  pay_c(f"PAY-{4001 + i}", d + dt.timedelta(days=19), gross(base) - tds(base, 10), f"NEFT against {no}", ref=no), "matched"),
        ]
        d += dt.timedelta(days=30)
    return s


def s_own_numbers() -> Scenario:
    """The customer books our invoices under its own numbers, 10-40 days late, net of 2% TDS, never quoting ours;
    one month has a small add-on invoice raised the same day under the same number."""
    s = Scenario("own_numbers", "Customer's own numbering, late, net", "Kestrel Apparel Pvt Ltd", 0, 0)
    d = D(2025, 4, 5)
    for i, base in enumerate([R(1959242.37), R(1986312.71), R(2521734.75), R(3117549.15), R(565720.34)]):
        no = f"25{d.month:02d}{d.day:02d}-{130 + i}"
        late = d + dt.timedelta(days=10 + 7 * i)
        main = inv_w(no, d, base, "Messaging Wallet")
        evs = [Event(f"inv {no}", main, None, "tds", pair=False)]
        total_gross, total_base = gross(base), base
        if i == 2:                                                   # add-on, same day, same number
            add = inv_w(no, d, R(16.10), "Voice add-on")
            evs.append(Event(f"add-on {no}", add, None, "tds", pair=False))
            total_gross += gross(R(16.10))
            total_base += R(16.10)
        net = total_gross - round(total_base * 0.02)
        evs.append(Event(f"booked {no}", None, inv_c(f"JRN/{500 + i}", late, net, "", "OTHER SUBSCRIPTION EXPENSES"), "tds", pair=False))
        pay = net - net % 100                                        # paid in whole rupees
        evs.append(Event(f"pay {no}", rcpt_w(f"RCPT-{600 + i}", late + dt.timedelta(days=25), pay),
                         pay_c(f"BNK-{700 + i}", late + dt.timedelta(days=24), pay), "matched"))
        s.events += evs
        d += dt.timedelta(days=31)
    return s


def s_opening_difference() -> Scenario:
    """Different opening balances (a prior-year TDS the customer deducted), the old invoice paid quoting its number."""
    s = Scenario("opening_diff", "Opening balance difference", "Orbit Foods Pvt Ltd", R(118000), -R(116000))
    b = R(80000)
    s.events += [
        Event("pay old invoice", rcpt_w("RCPT-0412", D(2025, 4, 12), R(116000), "NEFT Agst 250310-88"),
              pay_c("PMT-77", D(2025, 4, 11), R(116000), "NEFT Agst 250310-88", ref="250310-88"), "matched"),
        Event("inv", inv_w("250501-90", D(2025, 5, 1), b), inv_c("VB-1201", D(2025, 5, 3), gross(b), "250501-90"), "matched"),
        Event("pay", rcpt_w("RCPT-0530", D(2025, 5, 30), gross(b) - tds(b)), pay_c("PMT-91", D(2025, 5, 29), gross(b) - tds(b)), "matched"),
        Event("tds journal", None, Book(D(2025, 5, 29), "JV-31", "Journal", "TDS on 250501-90", dr=tds(b), ref="250501-90"), "tds", pair=False),
    ]
    return s


def s_part_payments() -> Scenario:
    """One invoice paid in two parts; one payment covering three invoices; payments without references."""
    s = Scenario("part_payments", "Part payments and combined payments", "Meridian Logistics Ltd", 0, 0)
    bases = [R(300000), R(40000), R(25000), R(15000)]
    nos = ["250405-201", "250410-202", "250411-203", "250412-204"]
    days = [D(2025, 4, 5), D(2025, 4, 10), D(2025, 4, 11), D(2025, 4, 12)]
    for no, d, b in zip(nos, days, bases):
        s.events.append(Event(f"inv {no}", inv_w(no, d, b), inv_c(f"P-{no[-3:]}", d + dt.timedelta(days=1), gross(b), no), "matched"))
    g0 = gross(bases[0])
    s.events += [
        Event("part 1", rcpt_w("RCPT-A1", D(2025, 4, 20), R(200000)), pay_c("PAY-A", D(2025, 4, 25), g0), "matched"),
        Event("part 2", rcpt_w("RCPT-A2", D(2025, 4, 28), g0 - R(200000)), None, "matched", pair=False),
        Event("combined", rcpt_w("RCPT-B", D(2025, 5, 2), gross(bases[1]) + gross(bases[2]) + gross(bases[3])),
              pay_c("PAY-B1", D(2025, 5, 1), gross(bases[1])), "matched"),
        Event("combined 2", None, pay_c("PAY-B2", D(2025, 5, 1), gross(bases[2])), "matched", pair=False),
        Event("combined 3", None, pay_c("PAY-B3", D(2025, 5, 1), gross(bases[3])), "matched", pair=False),
    ]
    return s


def s_cancel_rebill() -> Scenario:
    """Walkover cancels an invoice with a credit note and re-bills; the customer booked only the final invoice."""
    s = Scenario("cancel_rebill", "Cancel and re-bill", "Zenith Health Pvt Ltd", 0, 0)
    s.events += [
        Event("wrong invoice", inv_w("250501-7", D(2025, 5, 1), R(100000)), None, "matched", pair=False),
        Event("cancel", Book(D(2025, 5, 3), "CN-250503-1", "Credit Note", "Cancellation of 250501-7", cr=gross(R(100000)), ref="250501-7"),
              None, "matched", pair=False),
        Event("re-bill", inv_w("250503-9", D(2025, 5, 3), R(85000)), inv_c("PI-88", D(2025, 5, 6), gross(R(85000)), "250503-9"), "matched"),
        Event("pay", rcpt_w("RCPT-551", D(2025, 6, 2), gross(R(85000))), pay_c("PY-21", D(2025, 6, 1), gross(R(85000))), "matched"),
    ]
    return s


def s_volume(seed: int = 7) -> Scenario:
    """A year of monthly invoices and payments (net of 2% TDS, some with UTRs), plus a few open items."""
    rnd = random.Random(seed)
    s = Scenario("volume", "A full year, 48 invoices", "Atlas Fintech Pvt Ltd", R(25000), -R(25000))
    s.events.append(Event("pay opening", rcpt_w("RCPT-OB", D(2025, 4, 3), R(25000)), pay_c("PV-OB", D(2025, 4, 2), R(25000)), "matched"))
    k = 1
    for m in range(12):
        for j in range(4):
            d = D(2025 if m < 9 else 2026, (m + 3) % 12 + 1, 3 + 6 * j)
            base = R(rnd.randrange(5000, 900000))
            no = f"{d:%y%m%d}-{k}"
            net = gross(base) - tds(base)
            if m == 11 and j == 3:                                   # last invoice: not booked yet
                s.events.append(Event(f"inv {no}", inv_w(no, d, base), None, "not accounted", pair=False))
                continue
            s.events.append(Event(f"inv {no}", inv_w(no, d, base), inv_c(f"VB{k:04d}", d + dt.timedelta(days=rnd.randrange(0, 5)), net, no), "tds"))
            if m < 11:
                utr = f"UTIBR5{rnd.randrange(10**10, 10**11)}" if k % 3 else ""
                pd = d + dt.timedelta(days=rnd.randrange(15, 40))
                s.events.append(Event(f"pay {no}", rcpt_w(f"RCPT-{k:04d}", pd, net, f"NEFT {utr}".strip()),
                                      pay_c(f"PV-{k + 1:04d}", pd - dt.timedelta(days=rnd.randrange(0, 3)), net, f"NEFT {utr}".strip()), "matched"))
            k += 1
    return s


def s_no_references() -> Scenario:
    """A manual ledger with no numbers at all: invoices and payments pair by amount and date only."""
    s = Scenario("no_refs", "No references on the customer's side", "Lotus Interiors", 0, 0)
    for i, (d, b) in enumerate([(D(2025, 4, 8), R(42000)), (D(2025, 5, 9), R(51000)), (D(2025, 6, 10), R(38500))]):
        no = f"{d:%y%m%d}-{300 + i}"
        s.events += [
            Event(f"inv {no}", inv_w(no, d, b), inv_c("", d + dt.timedelta(days=2), gross(b), "", "Walkover bill"), "matched"),
            Event(f"pay {no}", rcpt_w(f"RCPT-9{i}", d + dt.timedelta(days=21), gross(b)), pay_c("", d + dt.timedelta(days=20), gross(b), "Paid by cheque"), "matched"),
        ]
    return s


def s_tds_on_own_entry() -> Scenario:
    """An ERP customer (seen in a real file): books each bill gross a few weeks late quoting our number, then a TDS
    journal that quotes ITS OWN entry number of that bill, pays the net; one opening difference; a 0.30 write-off."""
    s = Scenario("tds_own_entry", "TDS journal on the customer's own entry", "Credence Retail Ltd", R(17213), -R(17593))
    s.events.append(Event("pay opening", rcpt_w("RCPT-250404-133", D(2025, 4, 4), R(17593), "NEFT-UTIBN62025040470058480"),
                          pay_c("PV0000005-04-25", D(2025, 4, 4), R(17593), "Messaging Feb 25"), "matched"))
    d = D(2025, 4, 4)
    for i, base in enumerate([R(18995.76), R(24412.71), R(18376.27), R(455614.41), R(1333209.86)]):
        no = f"{d:%y%m%d}-{113 + i * 11}"
        booked = d + dt.timedelta(days=25)
        own = f"CKW-SER-{406 + i:05d}-{booked:%m-%y}"
        t = round(base * 0.02 / 100) * 100
        s.events += [
            Event(f"inv {no}", inv_w(no, d, base, "Messaging Wallet"),
                  Book(booked, own, "Purchase Service", "Being messaging service expense accounted", cr=gross(base), ref=no), "matched"),
            Event(f"tds {no}", None, Book(booked, f"CKW-NTDS-{74 + i:05d}", "TDS Journal",
                                          f"Auto generated from Entry No. {own}", dr=t, ref=no), "tds", pair=False),
            Event(f"pay {no}", rcpt_w(f"RCPT-{no}", booked + dt.timedelta(days=4), gross(base) - t),
                  pay_c(f"PV{1049 + i:07d}", booked + dt.timedelta(days=4), gross(base) - t, "Messaging service"), "matched"),
        ]
        d = D(d.year + (d.month // 12), d.month % 12 + 1, 4)
    s.events.append(Event("write-off", None, Book(D(2025, 12, 31), "DN-CKW0136-12-25", "Debit Journal", "Write off", dr=30),
                          "rounding", pair=False))
    s.events.append(Event("26AS", Book(D(2025, 12, 31), "JV-251231-120", "Journal", "26AS Q3 Recording", cr=R(2665.70)),
                          None, "tds", pair=False))
    return s


SCENARIOS = [s_standard, s_tds_journals_10pct, s_own_numbers, s_opening_difference, s_part_payments, s_cancel_rebill,
             s_volume, s_no_references, s_tds_on_own_entry]


# ---------------------------------------------------------------------------------------------- more situations (Dec 2026)
def s_identical_amounts():
    s = Scenario("identical", "Same amount, same day, several times", "Quartz Labs", 0, 0)
    b = R(10000)
    for i in range(4):
        no = f"250501-{20 + i}"
        s.events.append(Event(f"inv {no}", inv_w(no, D(2025, 5, 1), b), inv_c(f"QB-{i}", D(2025, 5, 3), gross(b), no), "matched"))
    for i in range(4):
        s.events.append(Event(f"pay {i}", rcpt_w(f"RCPT-Q{i}", D(2025, 5, 20), gross(b)), pay_c(f"QP-{i}", D(2025, 5, 19), gross(b)),
                              "matched", pair=False))   # identical payments: any pairing is right
    return s


def s_amount_dispute():
    s = Scenario("dispute", "Customer books a different amount", "Ruby Foods", 0, 0)
    s.events += [Event("inv", inv_w("250601-5", D(2025, 6, 1), R(100000)), inv_c("RF-1", D(2025, 6, 3), R(115000), "250601-5"), "amount"),
                 Event("pay", rcpt_w("RCPT-RF1", D(2025, 6, 30), R(115000)), pay_c("RFP-1", D(2025, 6, 29), R(115000)), "matched")]
    return s


def s_tds_194q():
    s = Scenario("tds_194q", "0.1% TDS on gross (194Q)", "Granite Wholesale", 0, 0)
    for i, b in enumerate([R(500000), R(750000), R(420000)]):
        no = f"25070{i + 1}-{60 + i}"; g = gross(b); t = round(g * 0.001 / 100) * 100
        d = D(2025, 7, i + 1)
        s.events += [Event(f"inv {no}", inv_w(no, d, b), inv_c(f"GW-{i}", d + dt.timedelta(days=2), g - t, no), "tds"),
                     Event(f"pay {no}", rcpt_w(f"RCPT-G{i}", d + dt.timedelta(days=30), g - t), pay_c(f"GWP-{i}", d + dt.timedelta(days=29), g - t), "matched")]
    return s


def s_duplicate_booking():
    s = Scenario("duplicate", "Customer booked an invoice twice", "Cobalt Retail", 0, 0)
    b = R(50000)
    s.events += [Event("inv", inv_w("250805-7", D(2025, 8, 5), b), inv_c("CR-1", D(2025, 8, 7), gross(b), "250805-7"), "matched"),
                 Event("dup", None, inv_c("CR-2", D(2025, 8, 9), gross(b), "250805-7"), "not accounted", pair=False),
                 Event("pay", rcpt_w("RCPT-C1", D(2025, 9, 1), gross(b)), pay_c("CRP-1", D(2025, 8, 31), gross(b)), "matched")]
    return s


def s_bounced_payment():
    s = Scenario("bounced", "A payment bounced and was reversed", "Amber Textiles", 0, 0)
    b = R(50000)
    s.events += [Event("inv", inv_w("250901-8", D(2025, 9, 1), b), inv_c("AT-1", D(2025, 9, 2), gross(b), "250901-8"), "matched"),
                 Event("pay", rcpt_w("RCPT-A1", D(2025, 9, 20), gross(b), "Cheque 004512"), pay_c("ATP-1", D(2025, 9, 20), gross(b), "Cheque 004512"), "matched"),
                 Event("bounce", Book(D(2025, 9, 25), "RCPT-A1-R", "Receipt", "Cheque 004512 returned unpaid", dr=gross(b)),
                       Book(D(2025, 9, 25), "ATP-1-R", "Payment", "Cheque 004512 returned unpaid", cr=gross(b)), "matched"),
                 Event("repay", rcpt_w("RCPT-A2", D(2025, 10, 5), gross(b), "NEFT UTR AXIS5202510050011"), pay_c("ATP-2", D(2025, 10, 5), gross(b), "NEFT UTR AXIS5202510050011"), "matched")]
    return s


def s_prior_year_invoice():
    s = Scenario("prior_year", "Last year's invoice booked by the customer this year", "Coral Media", R(118000), 0)
    s.events += [Event("prior inv", None, inv_c("CM-77", D(2025, 4, 5), R(118000), "250328-90"), "opening", pair=False),
                 Event("pay prior", rcpt_w("RCPT-CM1", D(2025, 4, 25), R(118000)), pay_c("CMP-1", D(2025, 4, 24), R(118000)), "matched"),
                 Event("inv", inv_w("250510-91", D(2025, 5, 10), R(40000)), inv_c("CM-81", D(2025, 5, 12), gross(R(40000)), "250510-91"), "matched")]
    return s


def s_gst_excluded():
    s = Scenario("gst_excluded", "Customer booked the value before GST", "Opal Health", 0, 0)
    s.events += [Event("inv", inv_w("251001-3", D(2025, 10, 1), R(200000)), inv_c("OH-1", D(2025, 10, 4), R(200000), "251001-3"), "amount"),
                 Event("pay", rcpt_w("RCPT-OH1", D(2025, 10, 30), R(200000)), pay_c("OHP-1", D(2025, 10, 29), R(200000)), "matched")]
    return s


def s_cn_unbooked():
    s = Scenario("cn_unbooked", "Walkover's credit note not booked by the customer", "Ivory Apps", 0, 0)
    s.events += [Event("inv", inv_w("251101-4", D(2025, 11, 1), R(100000)), inv_c("IA-1", D(2025, 11, 2), gross(R(100000)), "251101-4"), "matched"),
                 Event("cn", Book(D(2025, 11, 20), "CN-251120-1", "Credit Note", "Discount on 251101-4", cr=R(11800), ref="251101-4"), None, "not accounted", pair=False),
                 Event("pay", rcpt_w("RCPT-IA1", D(2025, 12, 1), R(106200)), pay_c("IAP-1", D(2025, 11, 30), R(106200)), "matched")]
    return s


def s_mixed_rates():
    s = Scenario("mixed_rates", "Some invoices less 2% TDS, some less 10%", "Topaz Consulting", 0, 0)
    for i, (b, pct) in enumerate([(R(100000), 2), (R(200000), 10), (R(150000), 2), (R(80000), 10)]):
        no = f"2512{i + 1:02d}-{70 + i}"; d = D(2025, 12, i + 1); g = gross(b); t = tds(b, pct)
        s.events += [Event(f"inv {no}", inv_w(no, d, b), inv_c(f"TC-{i}", d + dt.timedelta(days=1), g - t, no), "tds"),
                     Event(f"pay {no}", rcpt_w(f"RCPT-T{i}", d + dt.timedelta(days=25), g - t), pay_c(f"TCP-{i}", d + dt.timedelta(days=24), g - t), "matched")]
    return s


def s_partial_period():
    """The customer sent only its last quarter; Walkover's ledger is the whole year. Everything before the customer's
    first entry sits in the customer's opening balance."""
    s = Scenario("partial_period", "Customer's ledger covers only the last quarter", "Jade Logistics", 0, 0)
    bal_before = 0
    for m in range(4, 13):
        no = f"25{m:02d}05-{m}"; b = R(30000 + m * 1000); g = gross(b)
        s.events.append(Event(f"inv {no}", inv_w(no, D(2025, m, 5), b), None, "opening", pair=False))
        bal_before += g
        if m < 12:
            s.events.append(Event(f"pay {no}", rcpt_w(f"RCPT-J{m}", D(2025, m + 1, 2), g), None, "opening", pair=False))
            bal_before -= g
    s.c_opening = -bal_before                     # the customer's ledger opens on 1 Jan with what it still owed
    s.events.append(Event("pay dec", rcpt_w("RCPT-J12", D(2026, 1, 3), gross(R(42000))), pay_c("JLP-12", D(2026, 1, 2), gross(R(42000))), "matched"))
    for m in (1, 2, 3):
        no = f"26{m:02d}05-{m}"; b = R(50000 + m * 1000)
        s.events.append(Event(f"inv {no}", inv_w(no, D(2026, m, 5), b), inv_c(f"JL-{m}", D(2026, m, 6), gross(b), no), "matched"))
    s.period = (D(2026, 1, 1), D(2026, 3, 31))
    return s



SCENARIOS += [s_identical_amounts, s_amount_dispute, s_tds_194q, s_duplicate_booking, s_bounced_payment,
              s_prior_year_invoice, s_gst_excluded, s_cn_unbooked, s_mixed_rates, s_partial_period]
