"""TDS reconciliation: one or more TDS sheets (Form 26AS / Annual Tax Statement, or working copies of it) against
the TDS receivable ledger.

  build_records   tables -> 26AS records, ledger entries, a name map, and the totals printed in the sheets
  match_parties   which sheets are copies of the same statement, the period covered, ledger entry -> deductor
  settle          balances every deductor, names every difference, proposes entries, runs the checks

Rules and maths only, in integer paise. An AI may propose a layout or who is who (recon/tdsreco_ai.py); it never
sees totals, never supplies a figure, and every proposal is checked here before it is used.
"""
from __future__ import annotations

import re
from typing import Any, Optional

from .tdsreco_read import FIELD_LABELS, TAN, UnreadableFile, find_tables, iso_date, paise, read_sheets

LATE = "Awaiting 26AS (later period)"
RANK = ["Matched", "Matched (grouped)", "Matched (booked in a later period)", "Partially matched",
        "In books, not in 26AS", "In 26AS, not in books", LATE]
ROLES = {"tax_statement": "26AS / TDS sheet", "books": "TDS receivable ledger", "name_map": "Name list", "ignore": "Not used"}
_SAID = {"tds": "tax_statement", "tax_statement": "tax_statement", "books": "books", "name_map": "name_map", "ignore": "ignore"}
MONEY = ("tax", "deposited", "debit", "credit", "amount")
_TOTAL = re.compile(r"^(grand |gross |sub ?-?)?totals?( tds| tax| amount)?[\s:.()₹]*$|^opening bal|^closing bal|^reckoning|"
                    r"^balance (b/?f|c/?f|c/?d|b/?d)|^(by|to) (opening|closing|balance)", re.I)
_TCS = re.compile(r"collector|\btcs\b|collected at source", re.I)


def inr(p: int) -> str:
    """Paise in Indian grouping: 123456789 -> ₹12,34,567.89"""
    whole, frac = divmod(abs(p), 100)
    s = str(whole)
    if len(s) > 3:
        head, s = s[:-3], s[-3:]
        while head:
            head, s = head[:-2], head[-2:] + "," + s
    return f"{'-' if p < 0 else ''}₹{s}.{frac:02d}"


# ================================================================================================ records
def _role_of(t: dict, ai: dict, scores: dict) -> tuple[str, str]:
    c = t["cols"]
    if t.get("set_role"):
        return t["set_role"], "you"
    money = any(k in c for k in MONEY)
    if not money and "party" in c and ("user" in c or "tan" in c):
        return "name_map", "layout"
    said = _SAID.get(t["role"].lower())
    if said and money:
        return said, "you"
    txt = " ".join([t["file"], t["sheet"], t["title"], *t["pre"]]).lower()
    hd = " ".join(h[1] for h in t["headers"]).lower()
    s = 0
    if re.search(r"26 ?as|\bais\b|\btis\b|traces|tax statement|form ?16", txt):
        s += 2
    if re.search(r"receivable|ledger|\bbooks|tally|zoho|busy", txt):
        s -= 3
    if "deductor" in hd:
        s += 3
    if "tan" in c:
        s += 1
    if re.search(r"customer|client|invoice|voucher", hd):
        s -= 3
    if "debit" in c or "credit" in c:
        s -= 4
    if "balance" in c or "doc" in c:
        s -= 1
    if "status" in c or "section" in c or "deposited" in c:
        s += 1
    if money:
        scores[t["id"]] = s
        if abs(s) >= 2:
            return ("tax_statement" if s > 0 else "books"), "layout"
    if ai.get(t["id"], {}).get("role") in ROLES:
        return ai[t["id"]]["role"], "AI"
    return (("tax_statement" if s >= 0 else "books") if money else "ignore"), "layout"


def _extract(t: dict, cols: dict, role: str) -> tuple[list, list, int]:
    child, recs, ctrl, total = t["child"], [], [], 0

    def money(at):
        if role == "books" and ("debit" in cols or "credit" in cols):
            return (paise(at.get(cols.get("debit"))) or 0) - (paise(at.get(cols.get("credit"))) or 0)
        for k in ("tax", "deposited", "amount"):
            v = paise(at.get(cols.get(k)))
            if v is not None:
                return v
        return None

    for r, cells in t["rows"]:
        at = dict(cells)

        def text(k, d=cols):
            v = at.get(d.get(k)) if d else None
            return "" if v is None else re.sub(r"\s+", " ", str(v)).strip()

        first, party = str(cells[0][1]), text("party")
        if _TOTAL.search(first) or _TOTAL.search(party):
            ctrl.append({"label": (first if _TOTAL.search(first) else party)[:40], "row": r, "net": money(at),
                         "nums": [(c, paise(v)) for c, v in cells[1:] if paise(v) is not None]})
            continue
        if child and recs and iso_date(at.get(child.get("date"))) and paise(at.get(child.get("tax"))) is not None:
            recs[-1]["txns"].append({"row": r, "date": iso_date(at[child["date"]]), "tax": paise(at[child["tax"]]),
                                     "gross": paise(at.get(child.get("gross"))) or 0, "status": text("status", child)})
            continue
        amt = money(at)
        if role == "name_map":
            if not party:
                continue
        else:
            if not any(k in cols and paise(at.get(cols[k])) is not None for k in MONEY):
                continue
            if not party and not text("tan"):
                if len(recs) > 1 and abs(amt - total) <= 100:          # an unlabelled total row
                    ctrl.append({"label": "Total (no label)", "row": r, "net": amt,
                                 "nums": [(cols.get("tax") or cols.get("debit") or cols.get("amount") or 0, amt)]})
                    continue
                party = "(blank name)"
            elif party and paise(party) is not None:
                continue
        tan, user = re.sub(r"\s", "", text("tan").upper()), text("user")
        recs.append({"row": r, "party": party or tan, "tan": tan if TAN.match(tan) else "",
                     "user": "" if re.search(r"not found|^n/?a$", user, re.I) else user, "date": iso_date(at.get(cols.get("date"))),
                     "tax": amt or 0, "gross": paise(at.get(cols.get("gross"))) or 0, "deposited": paise(at.get(cols.get("deposited"))),
                     "status": text("status"), "doc": text("doc"), "txns": []})
        total += recs[-1]["tax"]
    return recs, ctrl, total


def build_records(tables: list[dict], ai: Optional[dict] = None) -> dict:
    """ai: {table id: {role, columns}} proposals, used only for tables or columns the rules could not settle."""
    ai, scores = ai or {}, {}
    out: dict = {"tax": [], "books": [], "map": [], "tables": [], "controls": []}
    for t in tables:
        guess = {k: c for k, c in (ai.get(t["id"], {}).get("columns") or {}).items() if k in FIELD_LABELS}
        t["cols_by"] = "you" if t.get("set_role") else "headings"
        if not t["cols"] and guess:
            t["cols"], t["cols_by"] = guess, "AI"
    roles = {t["id"]: _role_of(t, ai, scores) for t in tables}
    if not any(r == "books" for r, _ in roles.values()):       # take the sheet that looks least like a 26AS
        taxy = [t for t in tables if roles[t["id"]][0] == "tax_statement" and roles[t["id"]][1] != "you"]
        said = next((t for t in taxy if ai.get(t["id"], {}).get("role") == "books"), None)
        pick = said or (min(taxy, key=lambda t: scores.get(t["id"], 0)) if len(taxy) > 1 else None)
        if pick:
            roles[pick["id"]] = ("books", "AI" if said else "layout (least like a 26AS)")
    for t in tables:
        role, by = roles[t["id"]]
        cols, hd = t["cols"], " ".join(h[1] for h in t["headers"])
        if role != "ignore" and by != "you" and _TCS.search(f"{t['title']} {hd}") and not re.search("deduct", hd, re.I):
            role, by = "ignore", "layout (TCS, not TDS)"
        recs, ctrl, total = _extract(t, cols, role) if cols and role != "ignore" else ([], [], 0)
        if not recs:
            role = "ignore"
        where = f"{t['file']} / {t['sheet']}"
        opening = next((c for c in ctrl if re.search("opening", c["label"], re.I)), None)
        closing = next((c for c in ctrl if re.search("closing", c["label"], re.I)), None)
        printed = next((c for c in ctrl if re.search("total", c["label"], re.I)), None)
        info = {"id": t["id"], "file": t["file"], "sheet": t["sheet"], "section": t["title"], "role": role, "role_by": by,
                "cols": cols, "cols_by": t["cols_by"], "records": len(recs), "lines": sum(len(x["txns"]) for x in recs),
                "total": total, "hidden": t["hidden"], "opening": 0,
                "columns": [{"col": c, "label": h, "samples": _samples(t, c)} for c, h in _all_columns(t)]}
        out["tables"].append(info)
        if role == "ignore":
            continue
        if role == "name_map":
            out["map"] += [{k: x[k] for k in ("party", "tan", "user")} for x in recs]
            continue
        if role == "books" and opening:
            info["opening"] = opening["net"] or (opening["nums"][0][1] if opening["nums"] else 0)
        main = next((cols[k] for k in (("debit", "amount", "tax") if role == "books" else ("tax", "deposited", "amount")) if k in cols), None)
        if printed:
            nums = dict(reversed(printed["nums"]))
            if main in nums:
                minus = nums.get(cols.get("credit"), 0) if role == "books" and "credit" in cols else 0
                a, b = total, nums[main] - minus
                if abs(a - b) > 100 and role == "books":
                    a += info["opening"]                       # Tally prints totals that include the opening balance
                out["controls"].append({"check": "Rows read add up to the total printed in the sheet", "where": where, "a": a, "b": b})
        if closing and closing["nums"]:
            a = info["opening"] + total
            out["controls"].append({"check": "Opening balance + rows = closing balance printed in the sheet", "where": where,
                                    "a": a, "b": abs(closing["nums"][0][1]) * (-1 if a < 0 else 1)})
        if info["lines"]:
            out["controls"].append({"check": "Transaction lines add up to each deductor total", "where": where, "b": total,
                                    "a": sum(sum(y["tax"] for y in x["txns"]) if x["txns"] else x["tax"] for x in recs)})
        for x in recs:
            x.update(src=t["id"], file=t["file"], sheet=t["sheet"], name=x["party"])
            if role == "tax_statement":
                if not x["txns"] and x["date"]:
                    x["txns"] = [{k: x[k] for k in ("row", "date", "tax", "gross", "status")}]
                if x["user"]:
                    out["map"].append({k: x[k] for k in ("party", "tan", "user")})
            else:
                m = re.match(r"^(.*?)\s*[(\[]([^()\[\]]+)[)\]]\s*$", x["party"])     # "Acme Pvt Ltd (acme_sms)"
                if m and m[1] and not x["user"]:
                    x["user"], x["name"] = m[2].strip(), m[1].strip()
            out["books" if role == "books" else "tax"].append(x)
    return out


def _all_columns(t: dict) -> list:
    heads = dict(t["headers"])
    for _, cells in t["rows"][:30]:
        for c, _v in cells:
            heads.setdefault(c, "")
    return sorted(heads.items())[:40]


def _samples(t: dict, col: int) -> list[str]:
    got: list[str] = []
    for _, cells in t["rows"][:40]:
        v = next((str(v) for c, v in cells if c == col), None)
        if v and v not in got:
            got.append(v[:40])
        if len(got) == 3:
            break
    return got


# ================================================================================================ who is who
_DROP = {"PRIVATE", "PVT", "LIMITED", "LTD", "LLP", "THE", "AND", "MS", "P"}
_LONG = {"CO": "COMPANY", "ENGG": "ENGINEERING", "INTL": "INTERNATIONAL", "CORP": "CORPORATION", "TECHNOLOGY": "TECHNOLOGIES",
         "SOLUTION": "SOLUTIONS", "SERVICE": "SERVICES"}


def name_key(s: Any) -> str:
    """'M/s Vasy ERP Solutions Pvt. Ltd.' and 'Vasyerpsolutionspvtltd' -> the same key."""
    s = re.sub(r"^M/S\.?", "", str(s).upper()).replace("&", " AND ")
    s = re.sub(r"[^A-Z0-9]+", " ", re.sub(r"['’.]", "", s)).strip()
    k = "".join(_LONG.get(w, w) for w in s.split(" ") if w not in _DROP)
    return re.sub(r"(PRIVATE|PVT)?(LIMITED|LTD)$", "", k)


def _pairs(s: str) -> dict:
    m: dict = {}
    for i in range(len(s) - 1):
        m[s[i:i + 2]] = m.get(s[i:i + 2], 0) + 1
    return m


def _quarter_end(d: str) -> str:
    y, q = d[:4], (int(d[5:7]) + 2) // 3
    return f"{y}-" + ["03-31", "06-30", "09-30", "12-31"][q - 1]


def match_parties(rec: dict, rules: dict) -> dict:
    tax, books, names, tol = rec["tax"], rec["books"], rec["map"], rules["tolerance"]
    ignored = {k for k in map(name_key, rules.get("ignore_parties") or []) if k}
    tan_of: dict = {}
    for x in tax + names:
        if x["tan"]:
            tan_of.setdefault(name_key(x["party"]), x["tan"])

    # 1. one line per deductor per sheet
    srcs: dict = {}
    repeated = []
    for x in tax:
        s = srcs.setdefault(x["src"], {"id": x["src"], "file": x["file"], "sheet": x["sheet"], "total": 0, "lines": 0,
                                       "from": None, "to": None, "p": {}})
        nk = name_key(x["party"])
        tan = x["tan"] or tan_of.get(nk, "")
        k = tan or nk or x["party"]
        p = s["p"].setdefault(k, {"key": k, "name": x["party"], "tan": tan, "tax": 0, "gross": 0, "deposited": 0, "txns": [], "rows": []})
        if not x["date"] and any(q[1] == x["tax"] for q in p["rows"]):
            repeated.append({"where": f"{x['file']} / {x['sheet']}", "party": x["party"], "amount": x["tax"],
                             "rows": [q[0] for q in p["rows"]] + [x["row"]]})
        p["tax"] += x["tax"]
        p["gross"] += x["gross"]
        p["deposited"] += x["tax"] if x["deposited"] is None else x["deposited"]
        p["rows"].append((x["row"], x["tax"]))
        for t in x["txns"]:
            p["txns"].append(t)
            s["from"], s["to"] = min(s["from"] or t["date"], t["date"]), max(s["to"] or t["date"], t["date"])
        s["total"] += x["tax"]
        s["lines"] += len(x["txns"])

    # 2. a second sheet is either a copy of the same statement (a cross-check) or more data (added)
    order = sorted(srcs.values(), key=lambda s: (-s["lines"], -s["total"]))
    base, copies = [], []
    for s in order:
        twin = None
        for m in base:
            if s["from"] and m["from"] and (s["from"] > m["to"] or s["to"] < m["from"]):
                continue
            same = sum(abs(p["tax"]) for k, p in s["p"].items() if k in m["p"] and abs(m["p"][k]["tax"] - p["tax"]) <= 100)
            if same >= 0.6 * sum(abs(p["tax"]) for p in s["p"].values()):
                twin = m
                break
        if twin:
            copies.append((s, twin))
        else:
            base.append(s)
    parties: dict = {}

    def put(p):
        q = parties.setdefault(p["key"], {"key": p["key"], "name": p["name"], "tan": p["tan"], "tax": 0, "gross": 0,
                                          "deposited": 0, "txns": [], "by_sheet": {}})
        for f in ("tax", "gross", "deposited"):
            q[f] += p[f]
        q["txns"] = q["txns"] + p["txns"]

    for s in base:
        for p in s["p"].values():
            put(p)
    diffs = []
    for s, twin in copies:
        for k in dict.fromkeys([*s["p"], *twin["p"]]):
            one, two = twin["p"].get(k), s["p"].get(k)
            a, b = (one or {}).get("tax", 0), (two or {}).get("tax", 0)
            if abs(a - b) > tol or not one or not two:
                diffs.append({"party": (one or two)["name"], "tan": (one or two)["tan"], "a_sheet": twin["file"], "a": a,
                              "b_sheet": s["file"], "b": b})
            if not one and k not in parties:
                put(two)                                       # only in the copy: kept, and shown as a difference
    for s in order:
        for k, p in s["p"].items():
            if k in parties:
                parties[k]["by_sheet"][s["id"]] = parties[k]["by_sheet"].get(s["id"], 0) + p["tax"]
    left_tax = {k: p for k, p in parties.items() if name_key(p["name"]) in ignored}
    for k in left_tax:
        del parties[k]

    # 3. the period the statement covers: quarters that hold a real share of its lines
    per_q: dict = {}
    for p in parties.values():
        for t in p["txns"]:
            per_q[_quarter_end(t["date"])] = per_q.get(_quarter_end(t["date"]), 0) + 1
    covered, by, cutoff_note = rules.get("covered_to"), "your setting", ""
    seen_to = max((q for q, n in per_q.items() if n >= 0.1 * max(per_q.values())), default=None)
    if not covered:
        covered, by = seen_to, "the dates of the 26AS lines"
    elif seen_to and _quarter_end(covered) != seen_to:
        after, every = sum(n for q, n in per_q.items() if q > seen_to), sum(per_q.values())
        cutoff_note = (f"The cutoff was set to {covered}, but the 26AS lines point to {seen_to}: {after} of {every} lines are after it. "
                       "A wrong cutoff still balances, but puts entries under the wrong reason.")
    if not covered:
        label = " ".join(f"{s['file']} {s['sheet']}" for s in order)
        q = re.search(r"(?<![A-Za-z0-9])Q([1-4])(?![0-9])", label, re.I)
        first = min((b["date"] for b in books if b["date"]), default=None)
        if q and first:
            fy = int(first[:4]) - (int(first[5:7]) < 4)
            covered = [f"{fy}-06-30", f"{fy}-09-30", f"{fy}-12-31", f"{fy + 1}-03-31"][int(q[1]) - 1]
            by = "the quarter in the file name"

    # 4. ledger entry -> deductor: TAN, username, exact name, then a very close name
    by_name: dict = {}
    for p in parties.values():
        by_name.setdefault(name_key(p["name"]), p["key"])
    by_user: dict = {}
    for m in names:
        k = m["tan"] if m["tan"] in parties else by_name.get(name_key(m["party"]))
        if m["user"]:
            u = by_user.setdefault(m["user"].lower(), {"keys": [], "official": m["party"], "tan": m["tan"]})
            if k and k not in u["keys"]:
                u["keys"].append(k)
        if k:
            by_name.setdefault(name_key(m["party"]), k)
    forced, unknown_pairs = {}, []
    for a, b in rules.get("same_party") or []:
        k = by_name.get(name_key(b)) or (b.strip().upper() if b.strip().upper() in parties else None)
        if k:
            forced[name_key(a)] = k
        else:
            unknown_pairs.append(f"{a} = {b}")
    grams = [(p["key"], _pairs(name_key(p["name"])), len(name_key(p["name"]))) for p in parties.values()]

    def alike(nk):
        g, n, res = _pairs(nk), len(nk), []
        for k, h, m in grams:
            if n >= 4 and m >= 4:
                res.append((2 * sum(min(v, h.get(x, 0)) for x, v in g.items()) / (n + m - 2), k))
        return sorted(res, key=lambda x: -x[0])

    entries, near = [], {}
    for i, b in enumerate(books, 1):
        nk, u = name_key(b["name"]), by_user.get(b["user"].lower()) if b["user"] else None
        e = {"id": f"L{i}", "row": b["row"], "file": b["file"], "sheet": b["sheet"], "date": b["date"], "name": b["name"], "user": b["user"],
             "amount": b["tax"], "doc": b["doc"], "tan": b["tan"] or (u or {}).get("tan") or tan_of.get(nk, ""),
             "official": (u or {}).get("official", ""), "key": None, "basis": "", "sure": 0, "skip": False}
        entries.append(e)

        def found(key, basis, sure):
            e.update(key=key, basis=basis, sure=sure)

        uk = u["keys"] if u else []
        if nk in ignored:
            e.update(basis="Left out by your setting", skip=True)
        elif nk in forced:
            found(forced[nk], "Your setting", 100)
        elif b["tan"] in parties:
            found(b["tan"], "TAN", 100)
        elif len(uk) == 1:
            same = by_name.get(nk) == uk[0]
            found(uk[0], "Username and name" if same else f"Username (name differs: {parties[uk[0]]['name']})", 100 if same else 95)
        elif nk in by_name:
            found(by_name[nk], "Name", 98)
        elif len(uk) > 1:
            found(uk[0], "Username (more than one deductor)", 80)
            e["options"] = uk
        else:
            if nk not in near:
                near[nk] = alike(nk)
            best = near[nk]
            if best and best[0][0] >= 0.92 and (len(best) == 1 or best[0][0] - best[1][0] > 0.05):
                found(best[0][1], f"Similar name ({round(best[0][0] * 100)}%)", round(best[0][0] * 100))
    _share_between_tans(entries, parties, late=lambda e: bool(covered and e["date"] and e["date"] > covered), tol=tol)
    used = {e["key"] for e in entries if e["key"]}
    free = [p for p in parties.values() if p["key"] not in used and p["tax"]]
    ask: dict = {}
    for e in entries:
        if e["key"] or e["skip"]:
            continue
        nk = name_key(e["name"])
        a = ask.setdefault(nk, {"id": f"B{len(ask) + 1}", "name": e["name"], "other_name": e["official"], "entries": [], "amounts": [], "near": []})
        a["entries"].append(e["id"])
        a["amounts"].append(e["amount"])
        for k in [k for s, k in near.get(nk, [])[:4] if s > 0.35] + [p["key"] for p in free if abs(p["tax"] - e["amount"]) <= tol]:
            if k not in a["near"] and len(a["near"]) < 12:
                a["near"].append(k)
    return {"parties": parties, "entries": entries, "ask": list(ask.values()), "free": [(p["key"], p["name"], p["tax"]) for p in free],
            "sheet_diffs": diffs, "repeated": repeated, "covered_to": covered, "covered_by": by if covered else "",
            "unknown_pairs": unknown_pairs, "cutoff_note": cutoff_note, "left_tax": sum(p["tax"] for p in left_tax.values()),
            "sources": [{**{k: s[k] for k in ("id", "file", "sheet", "total", "lines", "from", "to")}, "parties": len(s["p"]),
                         "copy": any(c is s for c, _ in copies)} for s in order]}


def _pick(T: int, inn: list, lat: list, tol: int) -> Optional[list]:
    """The entries that make up a 26AS credit of T: all in-period ones, all of them, or the smallest set, in-period first."""
    total = lambda es: sum(e["amount"] for e in es)                      # noqa: E731
    best = next((a for a in (inn, inn + lat) if a and abs(total(a) - T) <= tol), None)
    if best is not None:
        return best
    pool, low = (inn + lat)[:12], None
    for m in range(1, 1 << len(pool)):
        pick = [i for i in range(len(pool)) if m >> i & 1]
        s = sum(pool[i]["amount"] for i in pick)
        if abs(s - T) <= tol:
            n_late = sum(i >= len(inn) for i in pick)
            cost = n_late * 10000 + (len(inn) - len(pick) + n_late) * 100 + abs(s - T) / 1000 + len(pick) / 100
            if low is None or cost < low:
                low, best = cost, [pool[i] for i in pick]
    return best


def _share_between_tans(entries: list, parties: dict, late: Any, tol: int) -> None:
    """One company can deduct under several TANs (branches), while the ledger has one name. Give each TAN the entries
    that make up its credit; what is left goes to the TAN still open with the nearest amount."""
    same: dict = {}
    for p in parties.values():
        same.setdefault(name_key(p["name"]), []).append(p["key"])
    groups: dict = {}
    for e in entries:
        if e["key"] and e["basis"] not in ("TAN", "Your setting"):
            opts = sorted({s for k in e.get("options") or [e["key"]] for s in same[name_key(parties[k]["name"])]})
            if len(opts) > 1:
                groups.setdefault(tuple(opts), []).append(e)
    for opts, es in groups.items():
        rest, open_ = list(es), sorted((parties[k] for k in opts if parties[k]["tax"]), key=lambda p: -abs(p["tax"]))
        if not open_:
            continue
        biggest = open_[0]["key"]

        def give(e, key, sure):
            e.update(key=key, basis=e["basis"] + "; TAN chosen by amount", sure=min(e["sure"], sure))

        for p in list(open_):
            got = _pick(p["tax"], [e for e in rest if not late(e)], [e for e in rest if late(e)], tol)
            for e in got or []:
                give(e, p["key"], 90)
                rest.remove(e)
            if got:
                open_.remove(p)
        for e in rest:
            give(e, min(open_, key=lambda p: abs(p["tax"] - e["amount"]))["key"] if open_ else biggest, 80)


# ================================================================================================ balance
def _digits(n: int) -> str:
    return "".join(sorted(str(abs(n)).rstrip("0")))


def settle(rec: dict, m: dict, rules: dict, proposals: Optional[list] = None) -> dict:
    parties, entries, tol, upto = m["parties"], m["entries"], rules["tolerance"], m["covered_to"]
    late = lambda e: bool(upto and e["date"] and e["date"] > upto)      # noqa: E731
    total = lambda es: sum(e["amount"] for e in es)                      # noqa: E731

    ai_log = []
    for p in proposals or []:                                            # AI proposals: used only when they hold up
        a, d = next((x for x in m["ask"] if x["id"] == p.get("id")), None), parties.get(p.get("deductor"))
        if not a or not d:
            continue
        try:
            sure = min(1.0, max(0.0, float(p.get("confidence") or 0)))
        except (TypeError, ValueError):
            continue
        mine = [e for e in entries if e["id"] in a["entries"]]
        ok = sure >= 0.85 or (sure >= 0.6 and any(abs(e["amount"] - d["tax"]) <= tol for e in mine))
        why = str(p.get("reason") or "")[:160]
        ai_log.append({"ledger": a["name"], "deductor": d["name"], "confidence": round(sure * 100), "reason": why, "used": ok})
        if ok:
            for e in mine:
                e.update(key=d["key"], basis=f"AI: {why[:120]}", sure=round(sure * 100), ai=True)

    groups: dict = {k: (p, []) for k, p in parties.items()}
    for e in entries:
        if not e["skip"]:
            groups.setdefault(e["key"] or "X" + name_key(e["name"]), (None, []))[1].append(e)
    adj, flags, lines = [], [], []

    def journal(kind, x, amount, why, action):
        adj.append({"type": kind, "party": x["party"], "tan": x["tan"], "amount": amount, "why": why, "action": action})

    def mark(es, status, p):
        for e in es:
            e.update(status=status, to=p["name"] if p else "", to_tan=p["tan"] if p else "")

    for p, es in groups.values():
        T, inn, lat = p["tax"] if p else 0, [e for e in es if not late(e)], [e for e in es if late(e)]
        if not es and not T:
            continue
        x = {"party": p["name"] if p else es[0]["official"] or es[0]["name"], "tan": p["tan"] if p else es[0]["tan"],
             "ledger": "; ".join(dict.fromkeys(e["name"] + (f" ({e['user']})" if e["user"] else "") for e in es)),
             "by_sheet": p["by_sheet"] if p else {}, "gross": p["gross"] if p else 0, "tax": T, "in_period": total(inn), "later": total(lat),
             "matched": 0, "timing": 0, "only_books": 0, "excess": 0, "only_tax": 0, "short": 0, "rounding": 0,
             "basis": "; ".join(dict.fromkeys(e["basis"] for e in es if e["basis"])), "sure": min((e["sure"] for e in es), default=None), "note": ""}
        if not es:
            x.update(status="In 26AS, not in books", only_tax=T,
                     note="Tax credit is available but not booked." if T > 0 else "The deductor reversed this credit in 26AS.")
            journal("Book", x, T, "Credit is in 26AS and not in the ledger",
                    "Confirm the invoice, then post" if T > 0 else "Reversal by deductor. Confirm, then post")
        elif not T:
            x.update(only_books=total(inn), timing=total(lat), status="In books, not in 26AS" if inn else LATE,
                     note="Ask the deductor for the challan, TDS return and Form 16A. Check that your PAN was quoted." if inn
                     else "Dated after the period the 26AS covers. Check again when the next quarter is updated.")
            mark(inn, "In books, not in 26AS", p)
            mark(lat, LATE, p)
            if inn:
                journal("Hold", x, x["only_books"], "Booked, but the deductor has not reported it", "No entry yet. Follow up with the deductor")
        else:
            _settle_one(x, T, es, inn, lat, p, tol, total, late, mark, journal, flags)
        if any(e.get("ai") for e in es):
            x["note"] = ("AI matched the names, please confirm. " + x["note"]).strip()
        x["entries"] = [e["id"] for e in es]
        lines.append(x)

    _flags(parties, entries, m, flags, tol, upto)
    s = lambda k: sum(x[k] for x in lines)                               # noqa: E731
    opening = sum(t["opening"] for t in rec["tables"] if t["role"] == "books")
    t = {"opening": opening, "left_out": sum(e["amount"] for e in entries if e["skip"]), "books": opening + total(entries),
         **{k: s(k) for k in ("timing", "only_books", "excess", "only_tax", "short", "rounding", "matched")},
         "tax": sum(p["tax"] for p in parties.values()), "left_tax": m["left_tax"]}
    t["reconciled"] = t["books"] - t["opening"] - t["left_out"] - t["timing"] - t["only_books"] - t["excess"] + t["only_tax"] + t["short"] - t["rounding"]
    t["difference"] = t["reconciled"] - t["tax"]
    for k in ("Book", "Reverse", "Hold"):
        t[k.lower()] = sum(a["amount"] for a in adj if a["type"] == k)
    t["adjusted"] = t["books"] + t["book"] - t["reverse"]
    checks = list(rec["controls"])
    twin = next((q for q in m["sources"] if q["copy"]), None)
    if twin:
        checks.append({"check": "TDS sheets agree with each other", "where": " and ".join(q["file"] for q in m["sources"]),
                       "a": m["sources"][0]["total"], "b": twin["total"]})
    checks += [
        {"check": "Every ledger rupee is classified once", "where": "All ledger rows", "b": t["books"],
         "a": t["matched"] + t["rounding"] + t["timing"] + t["only_books"] + t["excess"] + t["left_out"] + t["opening"]},
        {"check": "Every 26AS rupee is classified once", "where": "All deductors", "a": t["matched"] + t["only_tax"] + t["short"], "b": t["tax"]},
        {"check": "Reconciled balance equals 26AS", "where": "Reconciliation", "a": t["reconciled"], "b": t["tax"]},
        {"check": "Adjusted ledger less open items equals 26AS", "where": "After proposed entries", "b": t["tax"],
         "a": t["adjusted"] - t["opening"] - t["left_out"] - t["timing"] - t["hold"] - t["rounding"]}]
    for c in checks:
        c["ok"] = abs(c["a"] - c["b"]) <= (100 if re.search("printed|each deductor", c["check"]) else 0)
    lines.sort(key=lambda x: (RANK.index(x["status"]), -abs(x["tax"] or x["later"])))
    counts: dict = {}
    for x in lines:
        c = counts.setdefault(x["status"], {"parties": 0, "books": 0, "tax": 0})
        c["parties"] += 1
        c["books"] += x["in_period"] + x["later"]
        c["tax"] += x["tax"]
    return {"totals": t, "counts": counts, "lines": lines, "entries": entries, "adjustments": adj, "flags": flags, "checks": checks, "ai_log": ai_log}


def _settle_one(x, T, es, inn, lat, p, tol, total, late, mark, journal, flags) -> None:
    """One deductor with both a 26AS credit and ledger entries."""
    best = _pick(T, inn, lat, tol)
    if best:
        rest = [e for e in es if e not in best]
        left, wait = [e for e in rest if not late(e)], [e for e in rest if late(e)]
        x.update(matched=T, rounding=total(best) - T, excess=total(left), timing=total(wait))
        status = "Matched (booked in a later period)" if any(late(e) for e in best) else "Matched (grouped)" if len(best) > 1 else "Matched"
        mark(best, status, p)
        mark(wait, LATE, p)
        x["status"] = "Partially matched" if left else status
        note = [f"{len(best)} ledger entries add up to one 26AS credit." if len(best) > 1 else
                "Same amount, but the ledger entry is dated after the quarter it belongs to." if late(best[0]) else ""]
        if x["timing"]:
            note.append(f"{inr(x['timing'])} of later entries waits for the next 26AS.")
        for e in left:
            twin = any(b["amount"] == e["amount"] for b in best)
            mark([e], "Possible duplicate" if twin else "Excess in books", p)
            note.append(f"Extra entry of {inr(e['amount'])} " + ("looks like a duplicate." if twin else "has no 26AS credit."))
            if twin:
                journal("Reverse", x, e["amount"], f"Same party and amount booked twice (row {e['row']})", "Confirm the duplicate, then reverse")
            else:
                journal("Hold", x, e["amount"], "Booked over the 26AS amount", "Check the invoice and ask the deductor")
        x["note"] = " ".join(n for n in note if n)
        return
    x["status"] = "Partially matched"
    if not inn:
        mark(lat, "Partially matched (later entry)", p)
        if x["later"] >= T:
            x.update(matched=T, timing=x["later"] - T)
            only = "only entry is" if len(lat) == 1 else "entries are"
            flags.append({"kind": "Timing assumed, please confirm", "party": x["party"], "tan": x["tan"], "amount": T,
                          "detail": f"Booked {inr(x['later'])} after the covered period, against a 26AS credit of {inr(T)}. Assumed to include that credit. "
                                    f"If the entry is only for the later period, {inr(T)} is still to be booked."})
            x["note"] = (f"The {only} dated after the covered period and larger than the 26AS credit. It looks cumulative: {inr(T)} is matched "
                         f"and {inr(x['timing'])} waits for the next 26AS. Please confirm.")
        else:
            x.update(matched=x["later"], short=T - x["later"])
            x["note"] = f"Booked in a later period and {inr(x['short'])} less than 26AS."
            journal("Book", x, x["short"], f"Booked {inr(x['later'])}, 26AS shows {inr(T)}", "Confirm the invoice, then post")
        return
    d = x["in_period"] - T
    zero = next((e for e in inn if any(abs(e["amount"] - (e["amount"] - d) * k) <= tol or abs(e["amount"] * k - (e["amount"] - d)) <= tol
                                       for k in (10, 100))), None)
    swap = next((e for e in inn if d % 900 == 0 and e["amount"] != d and _digits(e["amount"]) == _digits(e["amount"] - d)), None)
    slip, e = "", zero or swap
    if e:
        slip = (f" Row {e['row']} shows {inr(e['amount'])} where {inr(e['amount'] - d)} would agree, so "
                + ("a zero too many or too few is likely." if zero else "the digits look swapped."))
        flags.append({"kind": "Likely keying error", "party": x["party"], "tan": x["tan"], "amount": abs(d), "detail": slip.strip()})
    x.update(matched=T if d > 0 else x["in_period"], timing=x["later"])
    mark(inn, "Partially matched", p)
    mark(lat, LATE, p)
    if d > 0:
        x["excess"] = d
        x["note"] = f"Books are {inr(d)} more than 26AS." + (slip or " Short reporting by the deductor or a wrong booking.")
        if slip:
            journal("Reverse", x, d, f"Likely keying error: booked {inr(x['in_period'])}, 26AS shows {inr(T)}", "Check the invoice, then correct")
        else:
            journal("Hold", x, d, "Booked more than the deductor reported", "Check the invoice and ask the deductor")
    else:
        x["short"] = -d
        x["note"] = f"Books are {inr(-d)} less than 26AS." + slip + (" A later entry may include it, so check before posting." if lat else "")
        journal("Book", x, -d, f"Booked {inr(x['in_period'])}, 26AS shows {inr(T)}",
                "Check later entries first, then post" if lat else "Confirm the invoice, then post")


def _flags(parties, entries, m, flags, tol, upto) -> None:
    if m["cutoff_note"]:
        flags.insert(0, {"kind": "Check the cutoff date", "party": "", "tan": "", "amount": 0, "detail": m["cutoff_note"]})
    seen: dict = {}
    for e in entries:
        seen.setdefault((e["key"] or e["name"], e["user"], e["date"], e["amount"], e["doc"]), []).append(e)
    for es in seen.values():
        if len(es) > 1:
            flags.append({"kind": "Duplicate ledger entry", "party": es[0]["name"], "tan": es[0]["tan"], "amount": es[0]["amount"] * (len(es) - 1),
                          "detail": "Same party, date and amount in ledger rows " + ", ".join(str(e["row"]) for e in es)})
    for d in m["repeated"]:
        flags.append({"kind": "Repeated deductor row", "party": d["party"], "tan": "", "amount": d["amount"],
                      "detail": f"{d['where']}, rows {', '.join(map(str, d['rows']))}. Both are counted."})
    for d in m["sheet_diffs"]:
        flags.append({"kind": "TDS sheets disagree", "party": d["party"], "tan": d["tan"], "amount": d["a"] - d["b"],
                      "detail": f"{d['a_sheet']} shows {inr(d['a'])}, {d['b_sheet']} shows {inr(d['b'])}"})
    for p in parties.values():
        add = lambda kind, amount, detail: flags.append({"kind": kind, "party": p["name"], "tan": p["tan"], "amount": amount, "detail": detail})  # noqa: E731,B023
        weak: dict = {}
        for t in p["txns"]:
            if t["status"] and not re.fullmatch(r"final|f|matched", t["status"], re.I):
                weak[t["status"]] = weak.get(t["status"], 0) + t["tax"]
        for st, v in weak.items():
            if v:
                add("Credit not final", v, f"26AS booking status is {st}. The deductor must correct the challan or return before you rely on it.")
        back = [t["tax"] for t in p["txns"] if t["tax"] < 0]
        if back:
            add("Reversed by deductor", sum(back), f"{len(back)} reversal line(s) in 26AS. The net amount is used.")
        after = sum(t["tax"] for t in p["txns"] if upto and t["date"] > upto)
        if after:
            add("26AS lines after the covered period", after, f"Dated after {upto}. Included in the 26AS total.")
        if p["deposited"] < p["tax"] - tol:
            add("Deducted but not deposited", p["tax"] - p["deposited"], "Tax deducted is more than tax deposited.")


# ================================================================================================ entry point
def reconcile(files: list[dict], rules: Optional[dict] = None, setup: Optional[dict] = None, assist: Any = None) -> dict:
    """files: [{name, data (bytes), role ('', 'tds', 'books')}].  setup: {table id: {role, cols}} chosen by the user.
    assist: optional object with layouts(tables) and names(ask, free), see recon/tdsreco_ai.py.
    Returns a JSON-ready dict; status 'needs_columns' when the 26AS or the ledger could not be recognised."""
    rules = {"tolerance": 100, "covered_to": None, "ignore_parties": [], "same_party": [], **(rules or {})}
    read = []
    for f in files:
        try:
            read.append({"file": f["name"], "role": f.get("role") or "", "sheets": read_sheets(f["data"])})
        except UnreadableFile as exc:
            raise UnreadableFile(f"{f['name']}: {exc}") from exc
    tables = find_tables(read)
    for t in tables:
        s = (setup or {}).get(t["id"])
        if s:
            t["set_role"], t["cols"] = s["role"], {k: int(c) for k, c in s["cols"].items()}
            if not t["unknown"]:
                t["child"] = t["child"] if s["role"] == "tax_statement" else None
    doubtful = [t for t in tables if t["unknown"] and not t.get("set_role")]
    rec = build_records(tables, assist.layouts(doubtful) if assist and doubtful else None)
    out = {"rules": rules, "tables": rec["tables"]}
    missing = [w for k, w in (("tax", "a 26AS / TDS sheet"), ("books", "the TDS receivable ledger")) if not rec[k]]
    if missing:
        return {**out, "status": "needs_columns", "missing": missing}
    m = match_parties(rec, rules)
    if not m["parties"]:
        return {**out, "status": "needs_columns", "missing": ["a 26AS / TDS sheet"]}
    res = settle(rec, m, rules, assist.names(m["ask"], m["free"]) if assist and m["ask"] and m["free"] else None)
    placed = {e["id"] for e in res["entries"] if e["key"]}
    unplaced = [{"name": a["name"], "amount": sum(a["amounts"]), "near": [m["parties"][k]["name"] for k in a["near"][:5]]}
                for a in m["ask"] if not placed & set(a["entries"])]
    return {**out, "status": "done", "covered_to": m["covered_to"], "covered_by": m["covered_by"], "sources": m["sources"],
            "unknown_pairs": m["unknown_pairs"], "unplaced": unplaced, **res}
