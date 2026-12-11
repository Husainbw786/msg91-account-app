"""Background work for a run: extraction (rules first, AI when needed; see recon/autoread.py), then the
maths-only reconciliation.

Runs in a worker thread (FastAPI background task).
"""
from __future__ import annotations

import threading
import traceback
import warnings

from recon.ai import AIStats, default_backend
from recon.ledger_io import ledger_from_dict, ledger_to_dict
from recon.parser import sheet_names
from recon.pipeline import ExtractionUnavailable, detect_swap, extract, extraction_mode, reconcile_ledgers
from recon.profiles import ProfileStore
from recon.report import write_report

from . import runs
from .serialize import ledger_preview, result_json
from .store import get_store

warnings.filterwarnings("ignore")
_profile_lock = threading.Lock()


def _load_profiles() -> ProfileStore:
    ps = ProfileStore.__new__(ProfileStore)
    ps.path = None
    ps.data = get_store().get("profiles", "all") or {"formats": {}, "counterparties": {}}
    ps.data.setdefault("formats", {})
    ps.data.setdefault("counterparties", {})
    return ps


def _save_profiles(ps: ProfileStore) -> None:
    get_store().put("profiles", "all", ps.data)


def parse_run(run_id: str, sides: tuple[str, ...] = ("W", "C")) -> None:
    """Extraction. Saves the extracted ledgers for review and for reconcile."""
    try:
        run = runs.get(run_id)
        preview = runs.get_part(run_id, "preview") or {}
        stats = AIStats()
        ai = default_backend(stats) if extraction_mode() != "rules" else None
        with _profile_lock:
            store = _load_profiles()
            for side in sides:
                key = "w" if side == "W" else "c"
                path = runs.upload_path(run, key)
                led = extract(path, side, run["counterparty"], store, ai, stats, run.get(f"{key}_sheet"),
                              run.get(f"{key}_overrides"))
                preview[side] = ledger_preview(led, sheet_names(path))
                preview[side]["extraction"] = (led.meta or {}).get("extraction", "ai")
                preview[side]["extraction_why"] = (led.meta or {}).get("extraction_why", "")
                runs.put_part(run_id, f"{key}_ledger", ledger_to_dict(led))
                run[f"{key}_sheet"] = led.sheet
            _save_profiles(store)
        preview["ai"] = {"calls": stats.calls, "accepted": stats.accepted, "rejected": stats.rejected,
                         "failures": stats.failures, "log": stats.log[:60]}
        runs.put_part(run_id, "preview", preview)
        runs.update(run_id, status="parsed", error=None, w_sheet=run.get("w_sheet"), c_sheet=run.get("c_sheet"),
                    has_preview=True, has_result=False, has_report=False, residual=None, c_closing=None)
    except ExtractionUnavailable as exc:
        runs.update(run_id, status="failed", error=str(exc))
    except Exception as exc:  # surfaced to the user, with the cause
        runs.update(run_id, status="failed", error=f"Could not read the files: {exc}")
        traceback.print_exc()


def reconcile_run(run_id: str) -> None:
    """Pure maths on the saved extractions. No AI call happens here."""
    try:
        run = runs.get(run_id)
        wd, cd = runs.get_part(run_id, "w_ledger"), runs.get_part(run_id, "c_ledger")
        if not wd or not cd:
            raise ValueError("the ledgers have not been extracted yet")
        W, C = ledger_from_dict(wd), ledger_from_dict(cd)
        found = detect_swap(W, C)
        if found:
            # uploaded in each other's places: exchange the uploads and read both again in their real roles, so
            # step 1, the result and the report all show each file in its right place
            _exchange_uploads(run_id)
            parse_run(run_id)
            run = runs.get(run_id)
            if run.get("status") == "failed":
                raise ValueError(run.get("error") or "the files could not be read again in their right places")
            runs.update(run_id, status="reconciling", swapped=found)
            W, C = ledger_from_dict(runs.get_part(run_id, "w_ledger")), ledger_from_dict(runs.get_part(run_id, "c_ledger"))
        with _profile_lock:
            store = _load_profiles()
            out = reconcile_ledgers(W, C, run["counterparty"], store, check_swap=False, swapped_already=found)
            _save_profiles(store)
        w_file, c_file = run.get("w_filename"), run.get("c_filename")
        result = result_json(out.res, out.bridge, out.tds, run["counterparty"], w_file, c_file)
        if found:
            result["swapped"] = {"walkover_file": w_file, "counterparty_file": c_file, **found}
        from recon.simple import summary
        result["simple"] = summary(out.W, out.C, run["counterparty"], w_file, c_file)
        runs.put_part(run_id, "result", result)
        runs.update(run_id, status="done", error=None, has_result=True, has_report=True,
                    residual=result["bridge"]["residual"], c_closing=result["bridge"]["c_closing"],
                    w_closing=result["bridge"]["w_closing"])
    except Exception as exc:
        runs.update(run_id, status="failed", error=f"Reconciliation failed: {exc}")
        traceback.print_exc()


def _files(run: dict, out) -> tuple:
    """The uploaded file names in their real roles (only differs from the run's when the ledgers were swapped in the
    maths alone, without being read again)."""
    w, c = run.get("w_filename"), run.get("c_filename")
    return (c, w) if out.swapped and not run.get("swapped") else (w, c)


def _exchange_uploads(run_id: str) -> None:
    """Put two files uploaded in each other's places right: the stored uploads and every per-slot setting."""
    store = get_store()
    run = runs.get(run_id)
    w_ext, c_ext = run.get("w_ext") or ".xlsx", run.get("c_ext") or ".xlsx"
    w_data = store.get_blob(f"runs/{run_id}/w_upload{w_ext}")
    c_data = store.get_blob(f"runs/{run_id}/c_upload{c_ext}")
    if w_data is None or c_data is None:
        raise FileNotFoundError("the uploaded files are no longer stored")
    store.put_blob(f"runs/{run_id}/w_upload{c_ext}", c_data)
    store.put_blob(f"runs/{run_id}/c_upload{w_ext}", w_data)
    for side, ext in (("w", w_ext), ("c", c_ext)):       # drop the local copies so the swapped files are fetched
        p = runs.scratch_path(run_id, f"{side}_upload{ext}")
        p.unlink(missing_ok=True)
    fields = {}
    for k in ("filename", "ext", "url", "sheet", "overrides"):
        fields[f"w_{k}"], fields[f"c_{k}"] = run.get(f"c_{k}"), run.get(f"w_{k}")
    for side in ("w", "c"):
        # a PDF's or CSV's "sheet" is named after the stored file (w_upload / c_upload), which changes with the
        # slot: let the reader find it again. An Excel sheet name belongs to the file and moves with it.
        if (fields[f"{side}_ext"] or "").lower() not in (".xlsx", ".xlsm", ".xls"):
            fields[f"{side}_sheet"] = None
    runs.update(run_id, **fields)


def build_report(run: dict, detailed: bool = False) -> bytes:
    """The Excel report, rebuilt from the saved extractions (so the same every time; nothing is stored).
    Default: the simple two-sheet reconciliation a person reads (recon/simple.py). detailed: the full engine
    workbook (tiers, bridge details, every entry), for checking how a figure was reached."""
    wd, cd = runs.get_part(run["id"], "w_ledger"), runs.get_part(run["id"], "c_ledger")
    if not wd or not cd:
        raise FileNotFoundError("the extracted ledgers are no longer stored")
    out = reconcile_ledgers(ledger_from_dict(wd), ledger_from_dict(cd), run["counterparty"])
    w_file, c_file = _files(run, out)
    if detailed:
        path = runs.scratch_path(run["id"], "report_detailed.xlsx")
        write_report(out.res, out.bridge, str(path), "Walkover", run["counterparty"], out.tds,
                     w_file=w_file, c_file=c_file)
    else:
        from recon.simple import summary, write_excel
        path = runs.scratch_path(run["id"], "report.xlsx")
        write_excel(summary(out.W, out.C, run["counterparty"], w_file, c_file), str(path))
    return path.read_bytes()
