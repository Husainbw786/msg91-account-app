"""EXTRACTION=auto: the rules read every file first, and AI only the files whose reading is in doubt
(recon/autoread.py). A simulated AI stands in for the real one; nothing is sent anywhere."""
import copy
import warnings

import pytest

import format_matrix as M
from recon import autoread
from recon.ai import AIStats
from recon.classify import OPENING
from recon.pipeline import extract
from recon.profiles import ProfileStore
from scenario_formats import FORMATS
from scenario_truth import SCENARIOS

warnings.filterwarnings("ignore")
FMT = "tally_xlsx"


@pytest.fixture(autouse=True)
def _auto(monkeypatch):
    monkeypatch.setenv("EXTRACTION", "auto")


def _file(tmp_path, side="C", fmt=FMT):
    return FORMATS[fmt][0](SCENARIOS[0](), side, tmp_path)


def _ai(path, fmt=FMT):
    ai = M.OracleAI(FORMATS[fmt][1], False)
    ai.path = str(path)
    return ai


def _store(tmp_path):
    return ProfileStore(tmp_path / "profiles.json")


class WrongAI(M.OracleAI):
    """Leaves out the Credit column, so its reading does not add up to the file's totals."""

    def json(self, task, system, user, schema, effort="medium", max_tokens=0):
        spec = M.OracleAI.json(self, task, system, user, schema, effort, max_tokens)
        if spec:
            t = spec["tables"][0]
            t["columns"] = [c for c in t["columns"] if c["field"] != "credit"]
        return spec


class BrokenAI:
    calls = 0

    def json(self, *a, **k):
        self.calls += 1
        raise RuntimeError("AI service unreachable")


def _doubt_the_rules(monkeypatch, confidence="red"):
    """Make the rules' reading look unproven, as for a layout the rules do not know."""
    real = autoread.parse_file

    def unproven(*a, **k):
        led = real(*a, **k)
        led.confidence = confidence
        return led
    monkeypatch.setattr(autoread, "parse_file", unproven)


# ------------------------------------------------------------------------------------------------ no AI needed
def test_a_proven_file_is_read_by_rules_without_any_ai_call(tmp_path):
    p = _file(tmp_path)
    ai, stats = _ai(p), AIStats()
    led = extract(p, "C", "Acme", _store(tmp_path), ai, stats)
    assert ai.calls == 0 and stats.calls == 0
    assert led.confidence == "green" and led.meta["extraction"] == "rules"
    assert "AI was not needed" in led.notes[0]


def test_columns_set_by_the_user_are_followed_without_ai(tmp_path, monkeypatch):
    _doubt_the_rules(monkeypatch)
    p = _file(tmp_path)
    first = extract(p, "C", "Acme", None, None, AIStats())
    overrides = {"0": {r: c for r, c in first.tables[0].roles.items()}}
    ai = _ai(p)
    led = extract(p, "C", "Acme", None, ai, AIStats(), first.sheet, overrides)
    assert ai.calls == 0 and led.meta["extraction"] == "rules"


# ------------------------------------------------------------------------------------------------ AI when in doubt
def test_an_unproven_file_is_read_with_ai_and_its_layout_is_reused_without_ai(tmp_path, monkeypatch):
    _doubt_the_rules(monkeypatch)
    p, store = _file(tmp_path), _store(tmp_path)
    ai = _ai(p)
    led = extract(p, "C", "Acme", store, ai, AIStats())
    assert ai.calls >= 1
    assert led.confidence == "green" and led.meta["extraction"] == "ai"
    assert "not proven" in led.meta["extraction_why"]
    assert store.data["ai_layouts"], "the proven AI layout is saved"
    # the next file of the same layout (another period, other amounts) is read with that layout: no AI call
    (tmp_path / "next").mkdir()
    other = FORMATS[FMT][0](SCENARIOS[2](), "C", tmp_path / "next")
    ai2 = _ai(other)
    led2 = extract(other, "C", "Acme", store, ai2, AIStats())
    assert ai2.calls == 0
    assert led2.confidence == "green" and led2.meta["extraction"] == "ai-layout"
    assert len(led2.entries) == len(extract(other, "C", "Acme", None, None, AIStats()).entries)


def test_no_table_found_by_the_rules_is_read_with_ai(tmp_path, monkeypatch):
    def nothing(*a, **k):
        raise ValueError("No ledger table found")
    monkeypatch.setattr(autoread, "parse_file", nothing)
    p = _file(tmp_path)
    led = extract(p, "C", "Acme", None, _ai(p), AIStats())
    assert led.meta["extraction"] == "ai" and led.confidence == "green"
    assert "no ledger table" in led.meta["extraction_why"]


def test_a_worse_ai_reading_is_not_used_and_not_asked_again(tmp_path, monkeypatch):
    _doubt_the_rules(monkeypatch, "amber")
    p, store = _file(tmp_path), _store(tmp_path)
    ai = WrongAI(FORMATS[FMT][1], False)
    ai.path = str(p)
    led = extract(p, "C", "Acme", store, ai, AIStats())
    assert ai.calls >= 1
    assert led.meta["extraction"] == "rules" and "no better" in led.notes[0]
    ai2 = WrongAI(FORMATS[FMT][1], False)
    ai2.path = str(p)
    again = extract(p, "C", "Acme", store, ai2, AIStats())
    assert ai2.calls == 0 and "not asked again" in again.notes[0]


def test_ai_failing_keeps_the_rules_reading(tmp_path, monkeypatch):
    _doubt_the_rules(monkeypatch, "amber")
    p = _file(tmp_path)
    stats = AIStats()
    led = extract(p, "C", "Acme", None, BrokenAI(), stats)
    assert led.meta["extraction"] == "rules" and led.confidence == "amber"
    assert any("could not read" in line for line in stats.log)


def test_no_ai_on_the_server_keeps_the_rules_reading_and_says_so(tmp_path, monkeypatch):
    _doubt_the_rules(monkeypatch, "amber")
    led = extract(_file(tmp_path), "C", "Acme", None, None, AIStats())
    assert led.meta["extraction"] == "rules" and "not available" in led.notes[0]


# ------------------------------------------------------------------------------------------------ the doubts
def test_doubts_name_each_reason(tmp_path):
    led = extract(_file(tmp_path), "C", "Acme", None, None, AIStats())
    assert autoread.doubts(led, "C") == []
    odd = copy.deepcopy(led)
    odd.entries[1].kind = OPENING
    assert any("opening balance row" in why for _, why in autoread.doubts(odd, "C"))
    odd = copy.deepcopy(led)
    for e in odd.entries:
        e.kind_why = "default"
    assert [k for k, _ in autoread.doubts(odd, "C")] == [autoread.LABELS]
    odd = copy.deepcopy(led)
    odd.tables[0].meta["date_basis"] = "default"
    assert any("day-first or month-first" in why for _, why in autoread.doubts(odd, "C"))
    assert autoread.doubts(None, "C")[0][0] == autoread.READING


def test_only_the_labels_in_doubt_ai_labels_the_rows_and_the_reading_stays(tmp_path, monkeypatch):
    real = autoread.parse_file

    def unlabelled(*a, **k):
        led = real(*a, **k)
        for e in led.entries:
            e.kind_why = "default"
        return led
    monkeypatch.setattr(autoread, "parse_file", unlabelled)
    monkeypatch.setattr(autoread, "classify", lambda entries, acct="": {"invoice_side": "dr"})
    p = _file(tmp_path)

    class LabelAI:
        calls, tasks = 0, []

        def json(self, task, *a, **k):
            self.calls += 1
            self.tasks.append(task)
            return {"rows": []}
    ai = LabelAI()
    led = extract(p, "C", "Acme", None, ai, AIStats())
    assert ai.tasks and set(ai.tasks) == {"extract-types"}            # rows labelled; the layout was not re-read
    assert led.meta["extraction"] == "rules+ai-labels" and led.confidence == "green"
