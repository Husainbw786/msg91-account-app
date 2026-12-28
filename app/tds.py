"""TDS reconciliations: 26AS / TDS sheets against the TDS receivable ledger (recon/tdsreco.py).

Kept like payment checks: a small document in the "checks" collection (kind "tds"), with the uploads and the result
as blobs, so no new table or setting is needed. The Excel workbook is rebuilt from the saved result on download.
"""
from __future__ import annotations

import datetime as dt
import threading
import traceback
import uuid
from typing import Optional

from recon import tdsreco
from recon.tdsreco_ai import assistant
from recon.tdsreco_excel import build_workbook
from recon.tdsreco_read import UnreadableFile

from .store import get_json, get_store, put_json

COLL = "checks"
KIND = "tds"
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
    return doc if doc and doc.get("kind") == KIND else None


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
    return {**{k: doc.get(k) for k in ("id", "name", "status", "created_at", "created_by", "error", "summary")},
            "files": [{k: f.get(k) for k in ("name", "role", "url")} for f in doc.get("files") or []]}


def list_recent(limit: int = 200) -> list[dict]:
    docs = [d for d in get_store().list(COLL) if d.get("kind") == KIND]
    docs.sort(key=lambda d: d.get("created_at") or "", reverse=True)
    return [public(d) for d in docs[:limit]]


def run(tds_id: str) -> None:
    """Background thread: read, match, balance, save."""
    try:
        with _one_at_a_time:
            doc = get(tds_id)
            files = []
            for i, f in enumerate(doc["files"]):
                data = get_store().get_blob(f"tds/{tds_id}/upload{i}{f['ext']}")
                if data is None:
                    raise UnreadableFile(f"{f['name']}: the uploaded file is no longer stored. Start a new reconciliation.")
                files.append({"name": f["name"], "role": f.get("role") or "", "data": data})
            res = tdsreco.reconcile(files, doc.get("rules"), doc.get("setup"), assistant())
            put_json(f"tds/{tds_id}/result.json", res)
        summary = None
        if res["status"] == "done":
            t = res["totals"]
            summary = {"books": t["books"], "tax": t["tax"], "difference": t["difference"], "checks_ok": all(c["ok"] for c in res["checks"]),
                       "cutoff_ok": not any(f["kind"] == "Check the cutoff date" for f in res["flags"]),
                       "open": sum(c["parties"] for k, c in res["counts"].items() if not k.startswith("Matched"))}
        update(tds_id, status=res["status"], error=None, has_result=True, summary=summary)
    except UnreadableFile as exc:
        update(tds_id, status="failed", error=str(exc))
    except Exception as exc:                   # surfaced to the user, with the cause
        update(tds_id, status="failed", error=f"The TDS reconciliation failed: {exc}")
        traceback.print_exc()


def view(doc: dict) -> dict:
    """What the page shows. Ledger rows stay on the server; the workbook has them."""
    out = {**public(doc), "rules": doc.get("rules") or {}, "result": None, "roles": tdsreco.ROLES, "fields": tdsreco.FIELD_LABELS}
    res = get_json(f"tds/{doc['id']}/result.json") if doc.get("has_result") else None
    if res:
        keep = ("status", "missing", "tables", "covered_to", "covered_by", "sources", "totals", "counts", "adjustments", "flags", "checks",
                "ai_log", "unplaced", "unknown_pairs")
        out["result"] = {k: res[k] for k in keep if k in res}
        cols = ("status", "party", "tan", "ledger", "tax", "in_period", "later", "matched", "timing", "only_books", "excess", "only_tax", "short", "note")
        out["result"]["lines"] = [{k: x[k] for k in cols} for x in res.get("lines", [])]
    return out


def workbook(doc: dict) -> bytes:
    res = get_json(f"tds/{doc['id']}/result.json")
    if not res or res.get("status") != "done":
        raise FileNotFoundError("the result is no longer stored")
    return build_workbook(res)
