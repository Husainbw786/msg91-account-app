"""An advance the customer had at the start covers invoices it later paid short (recon/simple.py). Fictional data."""
import datetime as dt

import pytest
from openpyxl import load_workbook

from recon.classify import classify
from recon.parser import parse_file
from recon.simple import ADJUSTED, summary, write_excel

INV = [("05-04-2025", "250405-11", 118000), ("05-05-2025", "250505-12", 236000), ("05-06-2025", "250605-13", 354000)]
NET = {"250405-11": 116000, "250505-12": 232000, "250605-13": 348000}          # after 2% TDS


def _run(tmp_path, paid, w_adv, c_adv, w_extra=(), c_extra=()):
    """paid: {invoice: amount}. Openings: an advance is a credit in Walkover's books and a debit in the customer's."""
    def write(name, head, rows):
        rows = sorted(rows, key=lambda r: dt.datetime.strptime(r[0], "%d-%m-%Y"))
        with open(tmp_path / name, "w") as f:
            f.write("Date,Particulars,Vch Type,Vch No.,Debit,Credit\n" + head
                    + "".join(",".join(str(x) for x in r) + "\n" for r in rows))
        return str(tmp_path / name)
    day = lambda d: d.replace("05-", "25-", 1)
    w = write("w.csv", f"01-04-2025,Opening Balance,,,{'' if w_adv >= 0 else -w_adv},{w_adv if w_adv > 0 else ''}\n",
              [(d, "SMS", "Sales", n, a, "") for d, n, a in INV]
              + [(day(d), "Bank", "Receipt", f"R{n[-2:]}", "", paid[n]) for d, n, _ in INV if n in paid] + list(w_extra))
    c = write("c.csv", f"01-04-2025,Opening Balance,,,{c_adv if c_adv > 0 else ''},{'' if c_adv >= 0 else -c_adv}\n",
              [(d, "Walkover", "Purchase", n, "", NET[n]) for d, n, _ in INV]
              + [(day(d), "Bank", "Payment", f"P{n[-2:]}", paid[n], "") for d, n, _ in INV if n in paid] + list(c_extra))
    W, C = parse_file(w, "W"), parse_file(c, "C")
    classify(W.entries), classify(C.entries)
    assert (W.opening, C.opening) == (-w_adv * 100, c_adv * 100)
    s = summary(W, C, "Acme")
    assert s["unexplained"] == 0
    for i in s["invoices"]:                                    # every row adds up
        assert abs(i["after_tds"] - i["received"] - i["from_advance"] - i["remaining"]) <= 2
    return s, {i["invoice"]: (i["from_advance"], i["remaining"], i["status"]) for i in s["invoices"]}


def test_short_payments_are_taken_from_the_advance(tmp_path):
    s, by = _run(tmp_path, {"250405-11": 106000, "250505-12": 217000}, 30000, 30000)
    assert by == {"250405-11": (10000, 0, ADJUSTED), "250505-12": (15000, 0, ADJUSTED),
                  "250605-13": (0, 348000, "Not paid")}        # never paid at all: the advance does not settle it
    assert [i["invoice"] for i in s["pending"]] == ["250605-13"] and s["totals"]["remaining"] == 348000
    assert (s["advance"]["used"], s["advance"]["left"]) == (25000, 5000)
    assert "250405-11 (10,000.00)" in s["advance_note"] and "confirm it with Acme" in s["advance_note"]


def test_oldest_first_and_what_the_advance_does_not_cover_stays_due(tmp_path):
    _, by = _run(tmp_path, {"250405-11": 106000, "250505-12": 217000, "250605-13": 348000}, 18000, 18000)
    assert by["250405-11"] == (10000, 0, ADJUSTED)
    assert by["250505-12"] == (8000, 7000, "Short paid")
    assert by["250605-13"] == (0, 0, "Paid")


@pytest.mark.parametrize("w_adv,c_adv", [(50000, 12000), (12000, 50000)])
def test_books_that_disagree_use_the_smaller_advance(tmp_path, w_adv, c_adv):
    s, by = _run(tmp_path, {"250405-11": 106000, "250505-12": 217000}, w_adv, c_adv)
    assert s["advance"]["used"] == 12000 and by["250505-12"] == (2000, 13000, "Short paid")
    assert "different advances" in s["advance_note"]


@pytest.mark.parametrize("c_adv", [0, -20000])
def test_an_advance_only_walkover_shows_is_not_used(tmp_path, c_adv):
    s, by = _run(tmp_path, {"250405-11": 106000}, 30000, c_adv)
    assert by["250405-11"] == (0, 10000, "Short paid")
    assert s["advance"]["used"] == 0 and "do not confirm" in s["advance_note"]


def test_an_advance_paid_back_is_not_used(tmp_path):
    s, by = _run(tmp_path, {"250405-11": 106000}, 30000, 30000,
                 [("20-04-2025", "Refund of advance", "Payment", "PAY1", 30000, "")],
                 [("20-04-2025", "Refund of advance", "Receipt", "RC1", "", 30000)])
    assert by["250405-11"] == (0, 10000, "Short paid") and s["advance"]["used"] == 0


@pytest.mark.parametrize("w_adv", [0, -30000])
def test_no_advance_changes_nothing(tmp_path, w_adv):
    s, by = _run(tmp_path, {"250405-11": 106000}, w_adv, w_adv)
    assert s["advance"] is None and s["advance_note"] == "" and not any(x[0] for x in by.values())


def test_excel_shows_the_advance_only_when_it_was_used(tmp_path):
    def sheets(s):
        write_excel(s, str(tmp_path / "o.xlsx"))
        wb = load_workbook(tmp_path / "o.xlsx")
        return [[[c.value for c in r] for r in ws.iter_rows()] for ws in wb]
    s, _ = _run(tmp_path, {"250405-11": 106000, "250505-12": 217000}, 30000, 30000)
    main, every = sheets(s)
    assert every[2][8:] == ["From advance", "Remaining", "Status"]
    assert every[3][7:] == [106000, 10000, 0, ADJUSTED]
    assert any(r[0] == s["advance_note"] for r in main)
    s, _ = _run(tmp_path, {"250405-11": 116000}, 0, 0)
    assert "From advance" not in str(sheets(s))


# ------------------------------------------------------------------------------------- the payment check, same rule
def _both(tmp_path, paid, adv, **k):
    """The same ledgers through both pages: {invoice: (from advance, remaining, settled by it)} must be equal."""
    from recon import paycheck
    _, two = _run(tmp_path, paid, adv, adv, **k)
    chk = paycheck.analyse(str(tmp_path / "w.csv"))
    assert chk.mapped_by == "ledger"
    one = {x.invoice_no: (x.from_advance / 100, x.remaining / 100, x.status == "advance") for x in chk.rows}
    assert one == {n: (a, r, st == ADJUSTED) for n, (a, r, st) in two.items() if n != "Opening balance"}
    return chk


@pytest.mark.parametrize("adv", [0, 6000, 18000, 30000])
def test_payment_check_uses_the_advance_like_the_two_party_page(tmp_path, adv):
    chk = _both(tmp_path, {"250405-11": 106000, "250505-12": 217000}, adv)
    assert sum(x.from_advance for x in chk.rows) == min(adv, 25000) * 100
    assert (chk.advance is None) == (adv == 0)
    if adv:
        assert any("confirm the advance" in n for n in chk.notes)


def test_payment_check_does_not_use_an_advance_paid_back(tmp_path):
    chk = _both(tmp_path, {"250405-11": 106000}, 30000,
                w_extra=[("20-04-2025", "Refund of advance", "Payment", "PAY1", 30000, "")],
                c_extra=[("20-04-2025", "Refund of advance", "Receipt", "RC1", "", 30000)])
    assert chk.advance["used"] == 0 and any("30,000.00 paid back" in n for n in chk.notes)


def test_payment_check_excel_says_the_advance_settled_it(tmp_path):
    from recon import paycheck
    chk = _both(tmp_path, {"250405-11": 106000, "250505-12": 217000, "250605-13": 348000}, 30000)
    d = paycheck.as_dict(chk)
    assert d["summary"]["all_clear"] and (d["summary"]["advance"], d["summary"]["advance_used"]) == (2, 2500000)
    paycheck.write_output(str(tmp_path / "w.csv"), ".csv", d, str(tmp_path / "o.xlsx"))
    cells = [str(c.value) for r in load_workbook(tmp_path / "o.xlsx").active.iter_rows() for c in r]
    assert sum(c.startswith("Adjusted against advance") for c in cells) == 2
