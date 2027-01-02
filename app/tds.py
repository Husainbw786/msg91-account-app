"""TDS reconciliations: the two uploads (Government 26AS and Giddh working sheet) against the entries booked in Giddh (recon/tdsbooks.py).
Records from before still open: those that compared only the two uploads, and those with a ledger as a third file (recon/tdsreco.py).

Kept like payment checks: a small document in the "checks" collection (kind "tds"), with the uploads and the result
as blobs, so no new table or setting is needed. The Excel workbook is rebuilt from the saved result on download.
"""
from __future__ import annotations

import datetime as dt
import re
import threading
import time
import traceback
import uuid
from functools import partial
from typing import Optional

from recon import tdsbooks, tdsreceivable, tdsreco
from recon.tdsreco_ai import assistant
from recon.tdsreco_excel import REVIEW_NOTE, build_workbook, review_items
from recon.tdsreco_read import UnreadableFile
from recon.tdsreco_report import report

from . import tds_giddh
from .store import get_json, get_store, put_json

COLL = "checks"
KIND = "tds"
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
LIMIT = 120                                    # seconds one reconciliation may take, and may wait for its turn
TOO_LONG = f"This took longer than {LIMIT} seconds, so it was stopped. Check that the files hold only the sheets needed, then upload them again."
BUSY = "The server was busy with other reconciliations. Upload the files again in a few minutes."
STOPPED = "This reconciliation was interrupted, most likely because the server restarted. Upload the files again."
_lock = threading.Lock()
_one_at_a_time = threading.Lock()              # the server has 256 MB: large statements are worked on one by one


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None).isoformat()


def create(name: str, created_by: str, files: list[tuple[bytes, dict]], rules: dict) -> dict:
    """files: [(content, {name, ext, role, url})]"""
    doc = {"id": str(uuid.uuid4()), "kind": KIND, "created_at": _now(), "updated_at": _now(), "created_by": created_by, "name": name,
           "status": "working", "error": None, "files": [f for _, f in files], "rules": rules, "setup": {}, "has_result": False, "summary": None}
    for i, (data, f) in enumerate(files):
        get_store().put_blob(f"tds/{doc['id']}/upload{i}{f['ext']}", data)
    save(doc)
    return doc


def get(tds_id: str) -> Optional[dict]:
    doc = get_store().get(COLL, tds_id)
    if not doc or doc.get("kind") != KIND:
        return None
    return _not_stuck(doc)


def _not_stuck(doc: dict) -> dict:
    """A run whose server went away would say "working" for ever: after both limits have passed it has failed."""
    if doc.get("status") == "working":
        age = (dt.datetime.fromisoformat(_now()) - dt.datetime.fromisoformat(doc["updated_at"])).total_seconds()
        if age > 2 * LIMIT + 30:
            return {**doc, "status": "failed", "error": STOPPED}
    return doc


def save(doc: dict) -> None:
    doc["updated_at"] = _now()
    get_store().put(COLL, doc["id"], doc)


def update(tds_id: str, **fields) -> dict:
    with _lock:
        doc = get(tds_id)
        if doc is None:
            raise KeyError(tds_id)
        doc.update(fields)
        save(doc)
        return doc


def public(doc: dict) -> dict:
    return {**{k: doc.get(k) for k in ("id", "name", "status", "created_at", "created_by", "error", "retry", "summary", "seconds")},
            "files": [{k: f.get(k) for k in ("name", "role", "url")} for f in doc.get("files") or []]}


def list_recent(limit: int = 200) -> list[dict]:
    docs = [_not_stuck(d) for d in get_store().list(COLL) if d.get("kind") == KIND]
    docs.sort(key=lambda d: d.get("created_at") or "", reverse=True)
    return [public(d) for d in docs[:limit]]


def two_sheets(files: list[dict]) -> bool:
    """The two upload fields of the page. Older records also have a ledger, or files without a field."""
    return sorted(f.get("role") or "" for f in files) == sorted(tdsreceivable.FIELDS)


def _work(files: list[dict], rules, setup) -> dict:
    """Rules only. AI is asked once, and only when a sheet could not be read at all (and a key is set)."""
    reconcile = partial(tdsbooks.reconcile, fetch=tds_giddh.fetch) if two_sheets(files) else tdsreco.reconcile
    res = reconcile(files, rules, setup, None)
    helper = assistant() if res["status"] == "needs_columns" else None
    if helper:
        try:
            return {**reconcile(files, rules, setup, helper), "ai": True}
        except (UnreadableFile, tds_giddh.NoBooks):
            raise
        except Exception:                      # no answer, or a slow one: the user picks the columns instead
            traceback.print_exc()
    return res


def _limited(fn, *args):
    """fn(*args), or TimeoutError after LIMIT seconds. A late answer is thrown away."""
    box: dict = {}

    def go():
        try:
            box["value"] = fn(*args)
        except BaseException as exc:           # handed to the waiting thread
            box["error"] = exc

    t = threading.Thread(target=go, daemon=True)
    t.start()
    t.join(LIMIT)
    if t.is_alive():
        raise TimeoutError(TOO_LONG)
    if "error" in box:
        raise box["error"]
    return box["value"]


def run(tds_id: str) -> None:
    """Background thread: read, match, balance, save. Always ends as done, needs_columns or failed."""
    try:
        if not _one_at_a_time.acquire(timeout=LIMIT):
            raise TimeoutError(BUSY)
        try:
            began, doc = time.monotonic(), get(tds_id)
            files = []
            for i, f in enumerate(doc["files"]):
                data = get_store().get_blob(f"tds/{tds_id}/upload{i}{f['ext']}")
                if data is None:
                    raise UnreadableFile(f"{f['name']}: the uploaded file is no longer stored. Start a new reconciliation.")
                files.append({"name": f["name"], "role": f.get("role") or "", "data": data})
            res = _limited(_work, files, doc.get("rules"), doc.get("setup"))
            put_json(f"tds/{tds_id}/result.json", res)
            seconds = round(time.monotonic() - began, 1)
        finally:
            _one_at_a_time.release()
        summary = None
        if res["status"] == "done":
            t = res["totals"]
            summary = {"books": t["books"], "tax": t["tax"], "difference": t["difference"], "checks_ok": all(c["ok"] for c in res["checks"]),
                       "cutoff_ok": not any(f["kind"] == "Check the cutoff date" for f in res["flags"]), "final": t["adjusted"], "sheets_differ": (res["cross"] or {}).get("differ", 0),
                       "giddh": (res["cross"] or {}).get("giddh"),
                       "to_confirm": sum(1 for k in ("parties", "timing") for r in res["reviews"][k] if not r["decision"]),
                       "open": sum(c["parties"] for k, c in res["counts"].items() if not k.startswith("Matched"))}
        update(tds_id, status=res["status"], error=None, retry=False, has_result=True, summary=summary, seconds=seconds)
    except tds_giddh.NoBooks as exc:           # the files are fine and stay stored: "Try again" is enough
        update(tds_id, status="failed", error=str(exc), retry=True, summary=None)
    except (UnreadableFile, TimeoutError) as exc:
        update(tds_id, status="failed", error=str(exc), retry=False, summary=None)
    except Exception as exc:                   # surfaced to the user, with the cause
        update(tds_id, status="failed", error=f"The TDS reconciliation failed: {exc}")
        traceback.print_exc()


def decide(doc: dict, parties: list[dict], timing: dict, by: str) -> dict:
    """The rules with the user's answers added: same party or not, and what later entries cover. '' takes an answer back."""
    r = {**(doc.get("rules") or {})}
    key, now = tdsreco.name_key, dt.datetime.now(IST).strftime("%d %b %Y, %H:%M")
    same, diff = [list(x) for x in r.get("same_party") or []], [list(x) for x in r.get("not_same") or []]
    times, who = dict(r.get("timing") or {}), dict(r.get("decided") or {})

    def note(k, answer, before):
        if answer != before:
            who.pop(k, None)
            if answer:
                who[k] = f"{by}, {now}"

    for p in parties:
        nk, k = key(p["ledger"]), p["key"].strip().upper()
        before = "same" if any(key(a) == nk and b.strip().upper() == k for a, b in same) else "different" if any(key(a) == nk and b.upper() == k for a, b in diff) else ""
        same, diff = [x for x in same if key(x[0]) != nk], [x for x in diff if (key(x[0]), x[1].upper()) != (nk, k)]
        if p["decision"] == "same":
            same.append([p["ledger"], p["key"]])
        elif p["decision"] == "different":
            diff.append([p["ledger"], p["key"]])
        note(f"party:{nk}", p["decision"], before)
    for k, answer in timing.items():
        note(f"timing:{k}", answer, times.get(k, ""))
        times.pop(k, None)
        if answer:
            times[k] = answer
    return {**r, "same_party": same, "not_same": diff, "timing": times, "decided": who}


def view(doc: dict) -> dict:
    """What the page shows. Ledger rows stay on the server; the workbook has them."""
    out = {**public(doc), "rules": doc.get("rules") or {}, "result": None, "roles": tdsreco.ROLES, "fields": tdsreco.FIELD_LABELS}
    res = get_json(f"tds/{doc['id']}/result.json") if doc.get("has_result") else None
    if res and res.get("kind") == "receivable":
        out["result"] = {k: res[k] for k in ("kind", "status", "missing", "tables") if k in res}
        if res["status"] == "done":
            out["result"]["report"] = tdsreceivable.report(res)
    elif res:
        keep = ("kind", "status", "missing", "tables", "covered_to", "covered_by", "sources", "cross", "totals", "counts", "adjustments", "flags", "checks",
                "reviews", "expected_tds", "unplaced", "unknown_pairs")
        out["result"] = {k: res[k] for k in keep if k in res}
        cols = ("status", "party", "tan", "ledger", "tax", "in_period", "later", "matched", "timing", "only_books", "excess", "only_tax", "short", "confirm_books", "confirm_tax", "alias_books", "alias_tax", "note")
        if res["status"] == "done":
            books = res.get("kind") == "books"
            out["result"].update(review_items=review_items(res), review_note=REVIEW_NOTE, report=(tdsbooks.report if books else report)(res))
            if res.get("cross"):
                out["result"]["cross"] = {k: v for k, v in res["cross"].items() if k != "by"}
        out["result"]["lines"] = [{k: x[k] for k in cols} for x in res.get("lines", [])]
    return out


def workbook(doc: dict) -> tuple[bytes, str]:
    """The Excel download and its file name."""
    res = get_json(f"tds/{doc['id']}/result.json")
    if not res or res.get("status") != "done":
        raise FileNotFoundError("the result is no longer stored")
    if res.get("kind") == "receivable":
        return tdsreceivable.workbook(res), tdsreceivable.filename(res)
    if res.get("kind") == "books":
        return tdsbooks.workbook(res), tdsbooks.filename(res)
    fname = re.sub(r"[^A-Za-z0-9]+", "_", doc.get("name") or "").strip("_") or "result"
    return build_workbook(res), f"TDS_Reconciliation_{fname}.xlsx"
