"""The TDS reconciliation workbook: the final receivable, the statement with live formulas, what to confirm, one sheet per result, proposed entries, flags,
every ledger row marked, and how each file was read. Written as plain XML so large results stay small in memory."""
from __future__ import annotations

import datetime as dt
import io
import re
import zipfile
from xml.sax.saxutils import escape

from .tdsreco import LATE, ROLES, inr
from .tdsreco_report import GROUPS, mismatches

TITLE, HEAD, AMT, DATE, BOLD, SUM, OK, AMBER, RED, GREY, WRAP, BLUE, NOTE = range(1, 14)
PLAIN = 20                                    # plain text, aligned to the top like the wrapped cells
_NEG = {AMT: 14, SUM: 17}                     # the same formats with a minus sign, by size (lakh / crore commas)


def _col(n: int) -> str:
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _style(p: int, s: int) -> int:
    return _NEG[s] + (2 if p <= -10 ** 9 else 1 if p <= -10 ** 7 else 0) if p < 0 and s in _NEG else s


def A(p):                                     # an amount cell, from paise
    return ("n", p / 100, _style(p, AMT))


def F(formula, p, s=AMT):                     # a formula with its value
    return ("f", formula, p / 100, _style(p, s))


def T(v, s=0):
    return ("t", v, s)


def D(iso):
    return ("n", (dt.date.fromisoformat(iso) - dt.date(1899, 12, 30)).days, DATE) if iso else None


def _tone(s: str) -> int:
    return OK if s.startswith("Matched") else AMBER if s.startswith("Partially") else BLUE if s.startswith("Awaiting") else AMBER if s.endswith("(to confirm)") else GREY if s.startswith(("Left out", "Opening")) else RED


REVIEW_NOTE = ("The checks prove arithmetic only: every rupee is counted once and the totals add up. They do not prove that a date, a party match, "
               "an invoice or the 26AS itself is right. That is the accountant's review.")


def review_items(R: dict) -> list[tuple]:
    """What an accountant still has to settle: (item, count or None, paise or None, what is needed). Also shown on the page."""
    X, J, fl = R["lines"], R["adjustments"], R["flags"]
    open_p = [r for r in R["reviews"]["parties"] if not r["decision"]]
    open_t = [r for r in R["reviews"]["timing"] if not r["decision"]]
    of = lambda *kinds: [f for f in fl if f["kind"] in kinds]        # noqa: E731
    out = [(f"Cutoff date: {f['detail']}", 1, None, "Check the period the 26AS covers") for f in of("Check the cutoff date")]
    out += [(f["detail"], 1, None, "Check the files, then start again if one is in the wrong field") for f in of("Check the upload fields")]
    x = R.get("cross")
    if x and x["differ"]:
        out.append(("Deductors that differ between the Government 26AS and the Giddh sheet", x["differ"], abs(x["gov"] - x["giddh"]),
                    "Find out why. The Government 26AS is used; the Giddh sheet is only compared"))
    out += [("Party matches to confirm", len(open_p), sum(r["booked"] for r in open_p), "Say whether the two names are the same party"),
            ("Potential timing differences to confirm", len(open_t), sum(r["gap"] for r in open_t), "Say whether the later entries include the earlier credit"),
            ("Credits proposed for booking", sum(a["type"] == "Book" for a in J), sum(a["amount"] for a in J if a["type"] == "Book"), "Confirm the invoice for each before posting"),
            ("Entries proposed for reversal", sum(a["type"] == "Reverse" for a in J), sum(a["amount"] for a in J if a["type"] == "Reverse"), "Check the invoice before correcting"),
            ("Booked, but not supported by 26AS", sum(a["type"] == "Hold" for a in J), sum(a["amount"] for a in J if a["type"] == "Hold"), "Follow up with the deductor"),
            ("Credits not final in 26AS", len(of("Credit not final")), sum(f["amount"] for f in of("Credit not final")), "The deductor must correct the challan or return"),
            ("Ledger entries waiting for the next 26AS", sum(1 for x in X if x["timing"]), sum(x["timing"] for x in X), "Check again when the next quarter is updated")]
    out = [r for r in out if r[1]]
    out.append(("Expected TDS: not determined", None, None, R["expected_tds"]["why"] + " " + R["expected_tds"]["note"]))
    return out


def build_workbook(R: dict) -> bytes:
    t, X, E, J, src = R["totals"], R["lines"], R["entries"], R["adjustments"], R["sources"]
    sheets: list = []

    def grid(name, cols, rows, sums=()):
        body = [[T(c[0], HEAD) for c in cols], *rows]
        if rows and sums:
            last = []
            for i in range(len(cols)):
                if i in sums:
                    c = _col(i + 1)
                    val = sum((r[i][1] if r[i][0] == "n" else r[i][2]) for r in rows if r[i])
                    last.append(F(f"SUM({c}2:{c}{len(rows) + 1})", round(val * 100), SUM))
                else:
                    last.append(T("Total" if i == 0 else "", BOLD))
            body.append(last)
        if not rows:
            body.append([T("None", NOTE)])
        sheets.append((name, [c[1] for c in cols], body, f"A1:{_col(len(cols))}{len(rows) + 1}" if rows else None, 1))

    # ---- every party, every bucket
    many, n = len(src) > 1, len(X) + 1
    pc = [("Status", 38), ("Deductor", 44), ("TAN", 13), ("Name in ledger", 44)]
    if many:
        pc += [(f"TDS sheet {i}: {s['file']}", 18) for i, s in enumerate(src, 1)]
    c0 = len(pc)
    amounts = [("tax", "26AS TDS used"), ("in_period", "Booked in period"), ("later", "Booked later"), ("diff", "Books less 26AS"), ("matched", "Matched"), ("timing", "Awaiting next 26AS"),
               ("only_books", "Booked, not in 26AS"), ("excess", "Booked in excess"), ("confirm_books", "Later entries, timing to confirm"), ("alias_books", "Ledger, party to confirm"),
               ("only_tax", "In 26AS, not booked"), ("short", "Booked short"), ("confirm_tax", "26AS credit, timing to confirm"), ("alias_tax", "26AS credit, party to confirm"),
               ("rounding", "Rounding"), ("open", "Unexplained")]
    at = {k: _col(c0 + i + 1) for i, (k, _) in enumerate(amounts)}
    less, more = ("timing", "only_books", "excess", "confirm_books", "alias_books", "rounding"), ("only_tax", "short", "confirm_tax", "alias_tax")
    pc += [(h, 17) for _, h in amounts] + [("How it was matched", 34), ("Confidence %", 11), ("Remark", 70)]
    rows = []
    for r, x in enumerate(X, 2):
        g = {k: f"{c}{r}" for k, c in at.items()}
        cells = {k: A(x[k]) for k, _ in amounts if k in x}
        cells["diff"] = F(f"{g['in_period']}+{g['later']}-{g['tax']}", x["in_period"] + x["later"] - x["tax"])
        cells["open"] = F(f"ROUND({g['diff']}" + "".join(f"-{g[k]}" for k in less) + "".join(f"+{g[k]}" for k in more) + ",2)", 0)
        rows.append([T(x["status"], _tone(x["status"])), T(x["party"]), T(x["tan"]), T(x["ledger"]), *([A(x["by_sheet"].get(s["id"], 0)) for s in src] if many else []),
                     *(cells[k] for k, _ in amounts), T(x["basis"], WRAP), None if x["sure"] is None else ("n", x["sure"], 0), T(x["note"], WRAP)])
    grid("Party Reco", pc, rows, range(4, c0 + len(amounts)))
    lc = [("Ledger row", 10), ("Date", 12), ("Name in ledger", 48), ("Username / code", 28), ("Amount", 16), ("Status", 38), ("Matched deductor", 44), ("TAN", 13),
          ("How it was matched", 40), ("Confidence %", 12)]

    def ledger_row(e, amount=None, status=None, tone=None):
        st = status or e.get("status") or e["basis"]
        return [("n", e["row"], 0), D(e["date"]), T(e["name"]), T(e["user"]), A(e["amount"] if amount is None else amount), T(st, tone or _tone(st)),
                T(e.get("to") or ""), T(e.get("to_tan") or "")]

    grid("Ledger Marked", lc, [ledger_row(e) + [T(e["basis"], WRAP), ("n", e["sure"], 0) if e["sure"] else None] for e in E], [4])

    # ---- the statement, with arithmetic validation and accounting review kept apart
    S = lambda k: f"SUM('Party Reco'!{at[k]}2:{at[k]}{n})"           # noqa: E731
    cover = R["covered_to"]
    period = (f"26AS period covered: up to {'-'.join(reversed(cover.split('-')))} (from {R['covered_by']})" if cover else "26AS period covered: not dated, so all entries are compared")
    st: list = [[T("TDS Reconciliation Statement", TITLE)], [T(period, NOTE)], [], [T("Particulars", HEAD), T("Parties", HEAD), T("Amount (₹)", HEAD)]]

    def line(label, count, cell, bold=False):
        st.append([T(label, BOLD if bold else 0), None if count is None else ("n", count, 0), cell])
        return len(st)

    cnt = lambda k: sum(1 for x in X if x[k])                        # noqa: E731
    r1 = line("Balance as per TDS Receivable ledger", None, F(f"SUM('Ledger Marked'!E2:E{len(E) + 1})+{t['opening'] / 100}", t["books"], SUM), True)
    for label, k in (("Less: ledger entries waiting for the next 26AS", "timing"), ("Less: later entries that may include an earlier credit (to confirm)", "confirm_books"),
                     ("Less: ledger entries whose party is to be confirmed", "alias_books"), ("Less: booked, but the deductor has not reported it", "only_books"),
                     ("Less: booked in excess of 26AS", "excess")):
        line(label, cnt(k), F("-" + S(k), -t[k]))
    for label, k in (("Add: in 26AS, not booked", "only_tax"), ("Add: booked short of 26AS", "short"), ("Add: 26AS credits that a later entry may include (to confirm)", "confirm_tax"),
                     ("Add: 26AS credits whose party is to be confirmed", "alias_tax")):
        line(label, cnt(k), F(S(k), t[k]))
    line("Rounding differences", cnt("rounding"), F("-" + S("rounding"), -t["rounding"]))
    if t["opening"]:
        line("Less: opening balance brought forward (earlier years)", None, A(-t["opening"]))
    if t["left_out"]:
        line("Less: ledger parties left out by your setting", None, A(-t["left_out"]))
    r3 = line("Reconciled balance", None, F(f"SUM(C{r1}:C{len(st)})", t["reconciled"], SUM), True)
    r4 = line("Balance as per 26AS" + (" (without the parties left out)" if t["left_tax"] else ""), cnt("tax"), F(S("tax"), t["tax"], SUM), True)
    st.append([T("Difference", BOLD), None, ("f", f"ROUND(C{r3}-C{r4},2)", t["difference"] / 100, RED if t["difference"] else SUM)])
    st += [[], [T(h, HEAD) for h in ("Result by status", "Lines", "26AS TDS (₹)", "Ledger (₹)")]]
    st += [[T(k, _tone(k)), ("n", c["parties"], 0), A(c["tax"]), A(c["books"])] for k, c in R["counts"].items()]
    x = R.get("cross")
    if x:
        st += [[], [T("Cross-check of the two TDS sheets", TITLE)], [T("Only the Government 26AS is used in the reconciliation. The Giddh sheet is compared with it and never added.", NOTE)],
               [T(h, HEAD) for h in ("Sheet", "Deductors", "TDS (₹)", "", "File")],
               [T("Government 26AS"), ("n", x["gov_parties"], 0), A(x["gov"]), None, T(x["gov_file"], WRAP)], [T("Giddh TDS working sheet"), ("n", x["giddh_parties"], 0), A(x["giddh"]), None, T(x["giddh_file"], WRAP)]]
        st.append([T("Difference", BOLD), None, F(f"C{len(st) - 1}-C{len(st)}", x["gov"] - x["giddh"], SUM), None,
                   T(f"{x['differ']} deductor(s) differ. See Duplicates and Flags." if x["differ"] else "Every deductor agrees.", AMBER if x["differ"] else OK)])
    good = all(c["ok"] for c in R["checks"])
    st += [[], [T("A. Arithmetic validation: " + ("passed" if good else "FAILED"), TITLE)], [T("Do the figures add up? " + REVIEW_NOTE, NOTE)],
           [T(h, HEAD) for h in ("Check", "Result", "Figure A (₹)", "Figure B (₹)", "Where")]]
    st += [[T(c["check"], WRAP), T("Pass" if c["ok"] else "FAIL", OK if c["ok"] else RED), A(c["a"]), A(c["b"]), T(c["where"], WRAP)] for c in R["checks"]]
    st += [[], [T("B. Accounting review: needed", TITLE)], [T("Is it right? Only an accountant can answer these. They are not covered by the checks above.", NOTE)],
           [T(h, HEAD) for h in ("Item", "Count", "Amount (₹)", "", "What is needed")]]
    st += [[T(a, WRAP), ("n", c, 0) if c is not None else None, A(p) if p is not None else None, None, T(w, WRAP)] for a, c, p, w in review_items(R)]
    sheets.insert(0, ("Reconciliation", [62, 11, 20, 20, 80], st, None, 0))

    # ---- what the user has to confirm
    say = {"same": "Same party", "different": "Different party", "includes": "Includes the earlier credit", "separate": "Later period only", "": "NOT DECIDED"}
    mark = lambda d: T(say[d], OK if d else AMBER)                   # noqa: E731
    shape = {"equal": "A later entry has the same amount", "larger": "The later entries are larger", "smaller": "The later entries are smaller"}
    conf = [[T("Party match"), mark(r["decision"]), T(r["ledger"] + (f" ({', '.join(r['users'])})" if r["users"] else "")), A(r["booked"]), T(r["deductor"]), T(r["tan"]), A(r["tax"]),
             T(r["why"] + (". One entry has the same amount as the credit." if r["same_amount"] else "."), WRAP), T("The ledger entries are set against this deductor's credit", WRAP),
             T("The credit is proposed for booking, and the ledger entries stay without a 26AS credit", WRAP), T(r["decided"])] for r in R["reviews"]["parties"]]
    conf += [[T("Timing"), mark(r["decision"]), T(r["ledger"], WRAP), A(r["later"]), T(r["deductor"]), T(r["tan"]), A(r["gap"]),
              T(shape[r["shape"]] + ": " + "; ".join(f"row {a}, {'-'.join(reversed(b.split('-')))}, {inr(c)}" for a, b, c in r["later_rows"]), WRAP),
              T("The credit is matched, and what is left of the later entries waits for the next 26AS", WRAP), T("The credit is proposed for booking, and the later entries wait for the next 26AS", WRAP),
              T(r["decided"])] for r in R["reviews"]["timing"]]
    grid("To Confirm", [("Type", 13), ("Decision", 26), ("Name in ledger", 44), ("Ledger amount", 16), ("Deductor in 26AS", 44), ("TAN", 13), ("26AS credit in question", 18), ("Why it is asked", 52),
                        ("If yes (same party / includes the credit)", 42), ("If no", 42), ("Decided by", 26)], conf)
    sheets.insert(1, sheets.pop())
    grid("Party Mismatches", [("Reason", 28), ("Party", 46), ("TAN", 14), ("Name in ledger", 44), ("Government 26AS", 17), ("Giddh sheet", 17), ("Ledger", 17), ("Ledger less Government", 19), ("Remark", 90)],
         [[T(GROUPS[r["group"]], AMBER if r["group"] in ("timing", "name", "sheets") else RED), T(r["party"]), T(r["tan"]), T(r["ledger"]), A(r["gov"]), A(r["giddh"]) if R.get("cross") else None, A(r["booked"]),
           F(f"G{i}-E{i}", r["diff"]), T(r["note"], WRAP)] for i, r in enumerate(mismatches(R), 2)], range(4, 8))
    sheets.insert(2, sheets.pop())

    def part(name, keep, amounts):
        grid(name, [("Status", 38), ("Deductor", 44), ("TAN", 13), ("Name in ledger", 44), *((a, 17) for a, _ in amounts), ("How it was matched", 34), ("Remark", 80)],
             [[T(x["status"], _tone(x["status"])), T(x["party"]), T(x["tan"]), T(x["ledger"]), *(A(f(x)) for _, f in amounts), T(x["basis"], WRAP), T(x["note"], WRAP)]
              for x in X if keep(x)], range(4, 4 + len(amounts)))

    f = lambda k: (lambda x: x[k])                                   # noqa: E731
    booked, wait = ("Booked", lambda x: x["in_period"] + x["later"]), ("Awaiting next 26AS", f("timing"))
    part("Matched", lambda x: x["status"].startswith("Matched"), [("26AS TDS", f("tax")), booked, ("Matched", f("matched")), wait])
    part("Partially Matched", lambda x: x["status"].startswith("Partially"),
         [("26AS TDS", f("tax")), booked, ("Matched", f("matched")), wait, ("Booked in excess", f("excess")), ("Booked short", f("short"))])
    part("In 26AS not in Books", f("only_tax"), [("Amount paid / credited", f("gross")), ("26AS TDS", f("tax")), ("Not booked", f("only_tax"))])
    part("In Books not in 26AS", f("only_books"), [("Booked in period", f("only_books")), wait])
    # one later entry can be partly used by a confirmed credit, so the split is shown per party
    whole = {e["id"] for e in E if e.get("status") == LATE}
    left = [(x, x["timing"] - sum(e["amount"] for e in E if e["id"] in whole and e["id"] in x["entries"])) for x in X]
    by_id = {e["id"]: e for e in E}
    grid("Awaiting 26AS", lc[:8], [ledger_row(e) for e in E if e["id"] in whole]
         + [ledger_row(by_id[x["entries"][-1]], v, "Balance of a confirmed later entry", AMBER) for x, v in left if v], [4])
    adj = []
    for a in J:
        hold, rev = a["type"] == "Hold", a["type"] == "Reverse" or a["amount"] < 0
        dr, cr = ("No entry", "No entry") if hold else (a["party"], "TDS Receivable") if rev else ("TDS Receivable", a["party"])
        adj.append([T(a["type"], OK if a["type"] == "Book" else BLUE if hold else AMBER), T(a["party"]), T(a["tan"]), T(dr), T(cr), A(a["amount"]), T(a["why"], WRAP), T(a["action"], WRAP)])
    grid("Adjustments", [("Type", 11), ("Deductor", 44), ("TAN", 13), ("Debit", 36), ("Credit", 36), ("Amount", 16), ("Reason", 56), ("What to do", 48)], adj)
    fl = [[T(q["kind"], BLUE if re.search("Reversed|after the covered", q["kind"]) else AMBER), T(q["party"]), T(q["tan"]), A(q["amount"]), T(q["detail"], WRAP)] for q in R["flags"]]
    if not any(re.search("Duplicate|Repeated", q["kind"]) for q in R["flags"]):
        fl.insert(0, [T("Duplicates", OK), T("No duplicate ledger entries or deductor rows found"), T(""), A(0), T("")])
    grid("Duplicates and Flags", [("Flag", 32), ("Party", 44), ("TAN", 13), ("Amount", 16), ("Detail", 90)], fl)

    head = lambda *h: [T(v, HEAD) for v in h]                        # noqa: E731
    label = lambda q: "; ".join(f"{k} = " + next((c["label"] for c in q["columns"] if c["col"] == n and c["label"]), f"column {_col(n)}") for k, n in q["cols"].items())     # noqa: E731
    info = [[T("How each sheet was read", TITLE)], head("File", "Sheet", "Used as", "Decided by", "Rows", "Total (₹)", "Columns")]
    info += [[T(q["file"], WRAP), T(q["sheet"]), T(ROLES[q["role"]]), T(q["role_by"], WRAP), T(f"{q['records']}" + (f" + {q['lines']} lines" if q["lines"] else "")),
              A(q["total"]) if q["role"] in ("tax_statement", "books") else None,
              T(label(q) + (f". {q['hidden']} hidden rows were included." if q["hidden"] else ""), WRAP)] for q in R["tables"]]
    info += [[], [T("TDS sheets compared", TITLE)], head("File", "Sheet", "Use", "", "Deductors", "Total (₹)", "Dates")]
    info += [[T(s["file"], WRAP), T(s["sheet"]), T("Compared only, not added" if s.get("slot") == "giddh" else "Same statement, used as a cross-check" if s["copy"] else "Used", WRAP), None, ("n", s["parties"], 0), A(s["total"]),
              T(f"{s['from']} to {s['to']}" if s["from"] else "No dates")] for s in src]
    ru = R["rules"]
    info += [[], [T("Settings used", TITLE)], [T("Ignore differences up to (₹)"), ("n", ru["tolerance"] / 100, 0)],
             [T("Left out"), T(", ".join(ru["ignore_parties"]) or "None", WRAP)],
             [T("Same party, two names"), T("; ".join(f"{a} = {b}" for a, b in ru["same_party"]) or "None", WRAP)],
             [T("Confirmed as different parties"), T("; ".join(f"{a} / {b}" for a, b in ru["not_same"]) or "None", WRAP)]]
    sheets.append(("How It Was Read", [40, 30, 24, 18, 18, 18, 90], info, None, 0))
    sheets.insert(0, _final_sheet(R, period))
    return _write(sheets)


def _final_sheet(R: dict, period: str) -> tuple:
    """The first tab: one consolidated receivable per party, and what it is made of."""
    t, X = R["totals"], R["lines"]
    open_n = [sum(1 for r in R["reviews"][k] if not r["decision"]) for k in ("parties", "timing")]
    cols = [("Status", 38), ("Deductor", 46), ("TAN", 14), ("Name in ledger", 44), ("Per ledger", 17), ("Add: to book", 17), ("Less: to reverse", 17), ("Final receivable", 18),
            ("Supported by 26AS", 18), ("Waiting for next 26AS", 18), ("To be confirmed", 18), ("On hold, no 26AS support", 18), ("Per 26AS", 17), ("26AS credit to confirm, not included", 20), ("What to do", 80)]
    data = []
    for x in X:
        data.append((x["status"], x["party"], x["tan"], x["ledger"], x["in_period"] + x["later"], x["book"], x["reverse"], x["matched"] + x["rounding"] + x["book"], x["timing"],
                     x["confirm_books"] + x["alias_books"], x["hold"], x["tax"], x["confirm_tax"] + x["alias_tax"], x["note"]))
    if t["opening"]:
        data.append(("Opening balance", "Opening balance brought forward (earlier years)", "", "", t["opening"], 0, 0, 0, 0, 0, t["opening"], 0, 0, "Earlier years. Not compared with this 26AS."))
    if t["left_out"]:
        data.append(("Left out", "Parties left out by your setting", "", "", t["left_out"], 0, 0, 0, 0, 0, t["left_out"], 0, 0, "Not reconciled."))
    top = 23                                                          # heading row of the party table
    first, last = top + 1, top + len(data)
    rng = lambda c: f"SUM({c}{first}:{c}{last})"                     # noqa: E731
    tot = [sum(d[i] for d in data) for i in range(4, 13)]
    books, book, rev, sup, wait, conf, hold, tax, later = tot
    final = books + book - rev
    prov = any(open_n)
    good = all(c["ok"] for c in R["checks"])
    status = (f"PROVISIONAL. Still to be confirmed by an accountant: {open_n[0]} party match(es) and {open_n[1]} potential timing difference(s). See the To Confirm sheet." if prov
              else "No open confirmations. An accountant must still approve the proposed entries.")
    rows = [[T("Final Reconciled TDS Receivable", TITLE)], [T(period, NOTE)], [T(status, AMBER if prov else BLUE)], [],
            [T("Summary", HEAD), T("", HEAD), T("", HEAD), T("", HEAD), T("Amount (₹)", HEAD)]]
    line = lambda label, cell, bold=0: rows.append([T(label, BOLD if bold else 0), None, None, None, cell])     # noqa: E731
    line("Balance as per TDS Receivable ledger", F(rng("E"), books, SUM), 1)
    line("Add: credits in 26AS proposed for booking", F(rng("F"), book))
    line("Less: entries proposed for reversal", F("-" + rng("G"), -rev))
    line("Final reconciled TDS receivable" + (" (provisional)" if prov else ""), F("SUM(E6:E8)", final, SUM), 1)
    line("   of which supported by 26AS", F(rng("I"), sup))
    line("   of which waiting for the next 26AS", F(rng("J"), wait))
    line("   of which to be confirmed (party or timing)", F(rng("K"), conf))
    line("   of which on hold: no 26AS support, earlier years or left out", F(rng("L"), hold))
    line("26AS credits not included until confirmed", F(rng("N"), later))
    line("Total TDS as per Government 26AS", F(rng("M"), tax, SUM), 1)
    if R.get("cross"):
        line("Total TDS as per Giddh working sheet (compared only, not added)", A(R["cross"]["giddh"]))
    rows += [[], [T("Arithmetic validation", BOLD), None, None, None, T("Passed" if good else "FAILED", OK if good else RED), T("The figures add up. This does not prove that dates, parties or invoices are right.", NOTE)],
             [T("Accounting review", BOLD), None, None, None, T("Needed", AMBER), T("See section B of the Reconciliation sheet for the open items.", NOTE)],
             [T("Expected TDS", BOLD), None, None, None, T("Not determined", AMBER), T(R["expected_tds"]["why"] + " Whether each deductor cut the right TDS has not been checked.", NOTE)], []]
    while len(rows) < top - 1:
        rows.append([])
    rows.append([T(c[0], HEAD) for c in cols])
    for r, d in enumerate(data, first):
        rows.append([T(d[0], _tone(d[0])), T(d[1]), T(d[2]), T(d[3]), A(d[4]), A(d[5]), A(d[6]), F(f"E{r}+F{r}-G{r}", d[4] + d[5] - d[6]), *(A(v) for v in d[7:13]), T(d[13], WRAP)])
    rows.append([T("Total", BOLD), T("", BOLD), T("", BOLD), T("", BOLD), *(F(rng(c), v, SUM) for c, v in zip("EFGHIJKLMN", (books, book, rev, final, sup, wait, conf, hold, tax, later))), T("", BOLD)])
    return ("Final Reconciled Receivable", [c[1] for c in cols], rows, f"A{top}:{_col(len(cols))}{last}", top)


# ------------------------------------------------------------------------------------------------ xlsx parts
_NS = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
_RN = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PK = "http://schemas.openxmlformats.org/package/2006"
_XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'


def _esc(s) -> str:
    return escape(re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(s))[:32000], {'"': "&quot;"})


def _cell(c, ref: str) -> str:
    if c is None:
        return ""
    if c[0] == "t" and not c[1] and not c[-1]:
        return ""
    s = f' s="{c[-1] or PLAIN}"'
    if c[0] == "f":
        return f'<c r="{ref}"{s}><f>{_esc(c[1])}</f><v>{c[2]}</v></c>'
    if c[0] == "n":
        return f'<c r="{ref}"{s}><v>{c[1]}</v></c>'
    return f'<c r="{ref}"{s} t="inlineStr"><is><t xml:space="preserve">{_esc(c[1])}</t></is></c>' if c[1] else f'<c r="{ref}"{s}/>'


def _styles() -> str:
    font = lambda x, c, z=10: f'<font>{x}<sz val="{z}"/><color rgb="FF{c}"/><name val="Arial"/></font>'          # noqa: E731
    fonts = [font("", "1F2933"), font("<b/>", "1F2933", 15), font("<b/>", "FFFFFF"), font("<b/>", "1F2933"), font("<i/>", "5F6B7A")]
    fills = ['<fill><patternFill patternType="none"/></fill>', '<fill><patternFill patternType="gray125"/></fill>'] + [
        f'<fill><patternFill patternType="solid"><fgColor rgb="FF{c}"/></patternFill></fill>' for c in ("1F3A5F", "DCEFE1", "FCEBC8", "F8D9D6", "E7EAEE", "DAE7F6")]
    lakh, crore = r"##\,##\,##0.00", r"##\,##\,##\,##0.00"
    fmts = [f"[>=10000000]{crore};[>=100000]{lakh};#,##0.00", r"dd\-mmm\-yyyy", r"#,##0.00;\-#,##0.00", rf"#,##0.00;\-{lakh}", rf"#,##0.00;\-{crore}"]
    xf = lambda fo=0, fi=0, nf=0, bo=0, wrap=0: (f'<xf numFmtId="{nf}" fontId="{fo}" fillId="{fi}" borderId="{bo}" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" '      # noqa: E731
                                                 f'applyBorder="1" applyAlignment="1"><alignment vertical="top"{" wrapText=" + chr(34) + "1" + chr(34) if wrap else ""}/></xf>')
    xfs = [xf(), xf(1), xf(2, 2, wrap=1), xf(nf=164), xf(nf=165), xf(3), xf(3, nf=164, bo=1), xf(fi=3), xf(fi=4), xf(fi=5), xf(fi=6), xf(wrap=1), xf(fi=7), xf(4),
           xf(nf=166), xf(nf=167), xf(nf=168), xf(3, nf=166, bo=1), xf(3, nf=167, bo=1), xf(3, nf=168, bo=1), xf()]
    return (f'{_XML}<styleSheet {_NS}><numFmts count="{len(fmts)}">' + "".join(f'<numFmt numFmtId="{164 + i}" formatCode="{_esc(f)}"/>' for i, f in enumerate(fmts))
            + f'</numFmts><fonts count="{len(fonts)}">{"".join(fonts)}</fonts><fills count="{len(fills)}">{"".join(fills)}</fills><borders count="2"><border/><border><left/><right/>'
              '<top style="thin"><color rgb="FF5F6B7A"/></top><bottom/></border></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
              f'<cellXfs count="{len(xfs)}">{"".join(xfs)}</cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')


def _absolute(ref: str) -> str:
    """A1:H20 -> $A$1:$H$20. Kept out of the f-string that uses it: before Python 3.12 an f-string expression cannot
    hold a backslash, and the whole app then fails to start."""
    return re.sub(r"([A-Z]+)([0-9]+)", r"$\1$\2", ref)


def _write(sheets: list) -> bytes:
    ct = "application/vnd.openxmlformats-officedocument.spreadsheetml."
    ids = range(1, len(sheets) + 1)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", f'{_XML}<Types xmlns="{_PK}/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   f'<Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="{ct}sheet.main+xml"/>'
                   f'<Override PartName="/xl/styles.xml" ContentType="{ct}styles+xml"/>'
                   + "".join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="{ct}worksheet+xml"/>' for i in ids) + "</Types>")
        z.writestr("_rels/.rels", f'{_XML}<Relationships xmlns="{_PK}/relationships"><Relationship Id="rId1" Type="{_RN}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        names = "".join(f'<definedName name="_xlnm._FilterDatabase" localSheetId="{i}" hidden="1">\'{_esc(s[0])}\'!{_absolute(s[3])}</definedName>'
                        for i, s in enumerate(sheets) if s[3])
        z.writestr("xl/workbook.xml", f'{_XML}<workbook {_NS} xmlns:r="{_RN}"><sheets>' + "".join(f'<sheet name="{_esc(s[0])}" sheetId="{i}" r:id="rId{i}"/>' for i, s in zip(ids, sheets))
                   + "</sheets>" + (f"<definedNames>{names}</definedNames>" if names else "") + '<calcPr calcId="191029" fullCalcOnLoad="1"/></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", f'{_XML}<Relationships xmlns="{_PK}/relationships">'
                   + "".join(f'<Relationship Id="rId{i}" Type="{_RN}/worksheet" Target="worksheets/sheet{i}.xml"/>' for i in ids)
                   + f'<Relationship Id="rId{len(sheets) + 1}" Type="{_RN}/styles" Target="styles.xml"/></Relationships>')
        z.writestr("xl/styles.xml", _styles())
        for i, (_name, widths, rows, flt, top) in zip(ids, sheets):
            pane = '<pane xSplit="2" ySplit="1" topLeftCell="C2" activePane="bottomRight" state="frozen"/>' if top == 1 else ""
            cols = "".join(f'<col min="{k}" max="{k}" width="{w}" customWidth="1"/>' for k, w in enumerate(widths, 1))
            body = "".join(f'<row r="{r}">{"".join(_cell(c, f"{_col(k)}{r}") for k, c in enumerate(row, 1))}</row>' for r, row in enumerate(rows, 1))
            z.writestr(f"xl/worksheets/sheet{i}.xml", f'{_XML}<worksheet {_NS}><sheetPr><pageSetUpPr fitToPage="1"/></sheetPr><sheetViews><sheetView showGridLines="0" workbookViewId="0"'
                       f'{" tabSelected=" + chr(34) + "1" + chr(34) if i == 1 else ""}>{pane}</sheetView></sheetViews><cols>{cols}</cols><sheetData>{body}</sheetData>'
                       + (f'<autoFilter ref="{flt}"/>' if flt else "") + '<pageSetup paperSize="9" orientation="landscape" fitToWidth="1" fitToHeight="0"/></worksheet>')
    return buf.getvalue()
