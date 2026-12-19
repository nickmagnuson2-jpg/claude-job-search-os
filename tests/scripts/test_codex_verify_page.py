"""codex_verify --page: the design-page hash is computed HERE, at dispatch, never passed in.

The page JSON is hashed before the model runs and again after it returns; the ledger row
carries the hash only when both match (3124.F1, 3125.F12). design_write status counts a
review only when that recorded hash equals the page's current hash.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "tools"))

from tools import codex_verify as cv  # noqa: E402
from tools import cross_model_gate as gate  # noqa: E402
import validated_write as vw  # noqa: E402

PAGE = {"page_id": "DP-x-S3-1", "version": 4, "state": "final", "header": {"section": "S3"}}


def page_file(tmp_path, data=None):
    p = tmp_path / "output" / "swarm-x" / "s3-scratch" / "DESIGN-DP-x-S3-1.json"
    p.parent.mkdir(parents=True)
    p.write_text(json.dumps(data or PAGE, indent=2), encoding="utf-8")
    return p


def fake_model(report, during=None):
    def run(cmd, **kw):
        if during:
            during()
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text("## FINDINGS (machine-readable)\n[]", encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, "done", "")
    return run


def stub(monkeypatch, report, during=None):
    real = subprocess.run
    model = fake_model(report, during)
    monkeypatch.setattr(cv.subprocess, "run",
                        lambda cmd, **kw: real(cmd, **kw)
                        if isinstance(cmd, str) or kw.get("shell") or cmd[0] == "git"
                        else model(cmd, **kw))
    monkeypatch.setattr(cv, "gather_env_facts", lambda root: "FACTS")


def test_a_page_run_records_the_hash_of_the_page_it_sent(tmp_path, monkeypatch):
    page = page_file(tmp_path)
    report = tmp_path / "out" / "r.md"
    stub(monkeypatch, report)
    out = cv.run(tmp_path, "review the page", [], "", report, None, False, page=page)
    assert out["status"] == "ok" and out["page_hash"] == vw.canonical_hash(PAGE)
    assert "page_note" not in out
    row = gate.read_ledger(tmp_path)[-1]
    assert row["page"] == str(page)
    assert row["page_hash"] == vw.file_hash(page) == vw.canonical_hash(PAGE)


def test_a_page_edited_while_the_model_ran_records_no_hash(tmp_path, monkeypatch):
    page = page_file(tmp_path)
    report = tmp_path / "out" / "r.md"
    stub(monkeypatch, report, during=lambda: page.write_text(
        json.dumps(dict(PAGE, version=5)), encoding="utf-8"))
    out = cv.run(tmp_path, "review the page", [], "", report, None, False, page=page)
    row = gate.read_ledger(tmp_path)[-1]
    assert row["page"] == str(page)
    assert row["page_hash"] is None
    assert out["page_hash"] is None and "changed" in out["page_note"]


def test_a_page_deleted_while_the_model_ran_records_no_hash(tmp_path, monkeypatch):
    page = page_file(tmp_path)
    report = tmp_path / "out" / "r.md"
    stub(monkeypatch, report, during=page.unlink)
    cv.run(tmp_path, "review the page", [], "", report, None, False, page=page)
    assert gate.read_ledger(tmp_path)[-1]["page_hash"] is None


def test_a_run_without_a_page_carries_no_page_fields(tmp_path, monkeypatch):
    report = tmp_path / "out" / "r.md"
    stub(monkeypatch, report)
    out = cv.run(tmp_path, "t", [], "", report, None, False)
    row = gate.read_ledger(tmp_path)[-1]
    assert "page" not in row and "page_hash" not in row and "page_hash" not in out


@pytest.mark.parametrize("body", ["{not json", "[1, 2]"])
def test_a_page_that_is_not_a_json_object_is_refused_before_dispatch(tmp_path, monkeypatch, body):
    page = tmp_path / "DESIGN-DP-x-S3-1.json"
    page.write_text(body, encoding="utf-8")

    def explode(*a, **k):
        raise AssertionError("nothing may be dispatched")
    monkeypatch.setattr(cv.subprocess, "run", explode)
    monkeypatch.setattr(cv, "gather_env_facts", lambda root: "FACTS")
    with pytest.raises(SystemExit) as e:
        cv.run(tmp_path, "t", [], "", tmp_path / "r.md", None, False, page=page)
    assert "--page" in str(e.value)
    assert not gate.read_ledger(tmp_path)


def test_a_missing_page_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(cv, "gather_env_facts", lambda root: "FACTS")
    with pytest.raises(SystemExit) as e:
        cv.run(tmp_path, "t", [], "", tmp_path / "r.md", None, True, page=tmp_path / "none.json")
    assert "--page" in str(e.value)


def test_the_prompt_carries_the_page_text_and_its_hash(tmp_path, monkeypatch, capsys):
    page = page_file(tmp_path)
    monkeypatch.setattr(cv, "gather_env_facts", lambda root: "FACTS")
    cv.run(tmp_path, "t", [], "", tmp_path / "r.md", None, True, page=page)
    prompt = capsys.readouterr().out
    assert page.read_text(encoding="utf-8") in prompt
    assert vw.canonical_hash(PAGE) in prompt
    assert str(page) in prompt


def test_a_pii_gated_model_does_not_review_a_page(tmp_path, monkeypatch):
    page = page_file(tmp_path)
    monkeypatch.setattr(cv, "gather_env_facts", lambda root: "FACTS")
    gated = next(m for m, s in cv.MODELS.items() if s.pii_gate)

    def explode(*a, **k):
        raise AssertionError("nothing may be dispatched")
    monkeypatch.setattr(cv.subprocess, "run", explode)
    with pytest.raises(SystemExit) as e:
        cv.run(tmp_path, "t", [], "", tmp_path / "r.md", None, False, model=gated, page=page)
    assert "page" in str(e.value)


def test_the_cli_passes_the_page(tmp_path):
    page = page_file(tmp_path)
    r = subprocess.run([sys.executable, str(REPO_ROOT / "tools" / "codex_verify.py"),
                        "--target", "t", "--print-only", "--repo-root", str(tmp_path),
                        "--page", str(page)], capture_output=True, text=True,
                       env={"PYTHONIOENCODING": "utf-8", "PATH": "/usr/bin:/bin"})
    assert r.returncode == 0, r.stderr
    assert vw.canonical_hash(PAGE) in r.stdout


def test_a_whitespace_only_rewrite_mid_run_keeps_the_hash(tmp_path, monkeypatch):
    """The page hash is of the canonical JSON (SPEC), so reformatting is not a change."""
    page = page_file(tmp_path)
    report = tmp_path / "out" / "r.md"
    stub(monkeypatch, report, during=lambda: page.write_text(json.dumps(PAGE), encoding="utf-8"))
    cv.run(tmp_path, "review the page", [], "", report, None, False, page=page)
    assert gate.read_ledger(tmp_path)[-1]["page_hash"] == vw.canonical_hash(PAGE)


def test_a_relative_page_is_recorded_by_its_absolute_path(tmp_path, monkeypatch):
    """Codex r2 A-F2: design_write status matches a row by the page's exact path, so the
    row must not depend on the cwd codex_verify ran in."""
    page = page_file(tmp_path)
    report = tmp_path / "out" / "r.md"
    stub(monkeypatch, report)
    monkeypatch.chdir(tmp_path)
    cv.run(tmp_path, "review the page", [], "", report, None, False,
           page=Path(os.path.relpath(page, tmp_path)))
    assert gate.read_ledger(tmp_path)[-1]["page"] == str(page.resolve())


# ------------------------------------------------------------------ RULING Q278 a
# A page review asks for the CLASS of input that gets through, not one example, and a finding
# that gives only an example is recorded as such.

def fake_report(report, findings):
    def run(cmd, **kw):
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text("## FINDINGS (machine-readable)\n" + json.dumps(findings),
                          encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, "done", "")
    return run


def stub_findings(monkeypatch, report, findings):
    real = subprocess.run
    model = fake_report(report, findings)
    monkeypatch.setattr(cv.subprocess, "run",
                        lambda cmd, **kw: real(cmd, **kw)
                        if isinstance(cmd, str) or kw.get("shell") or cmd[0] == "git"
                        else model(cmd, **kw))
    monkeypatch.setattr(cv, "gather_env_facts", lambda root: "FACTS")


def test_the_page_prompt_asks_for_the_class_of_input_that_gets_through(tmp_path, monkeypatch,
                                                                         capsys):
    page = page_file(tmp_path)
    monkeypatch.setattr(cv, "gather_env_facts", lambda root: "FACTS")
    cv.run(tmp_path, "t", [], "", tmp_path / "r.md", None, True, page=page)
    prompt = capsys.readouterr().out
    assert '"input_class"' in prompt
    assert "class of input" in prompt.lower()
    assert cv.NOT_A_CHECK in prompt
    assert "adds_check" in prompt and "refuse" in prompt
    # Fable F6: the prompt says who reads the mark, and only what is true.
    assert "design_write.py status" in prompt and "is told" not in prompt
    # 4.F1: the page vocabulary is the string "yes", never a boolean "true".
    assert 'adds_check answer is "yes"' in prompt and "answer is true" not in prompt
    # 4.F2: the prompt calls the mark what it measures.
    assert "class not stated" in prompt
    # 5.F1: a page that adds no check answers "no" and is valid; rule 2 asks for "yes" only
    # when the page adds or changes a check.
    assert 'when it does, the header\'s adds_check answer is "yes"' in prompt


def test_a_review_without_a_page_does_not_ask_for_the_class(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cv, "gather_env_facts", lambda root: "FACTS")
    cv.run(tmp_path, "t", [], "", tmp_path / "r.md", None, True)
    assert '"input_class"' not in capsys.readouterr().out


F = {"severity": "P0", "location": "x.py:1", "summary": "s"}


@pytest.mark.parametrize("given,cls,example_only", [
    ({"input_class": "any ${...} whose body is not a plain name"},
     "any ${...} whose body is not a plain name", False),
    ({"input_class": "  not a check finding  "}, "not a check finding", False),
    ({}, None, True),
    ({"input_class": ""}, None, True),
    ({"input_class": "   "}, None, True),
    ({"input_class": ["a", "b"]}, None, True),
    ({"input_class": None}, None, True),
])
def test_a_page_review_records_each_findings_input_class(tmp_path, monkeypatch, given, cls,
                                                         example_only):
    page = page_file(tmp_path)
    report = tmp_path / "out" / "r.md"
    stub_findings(monkeypatch, report, [dict(F, id="F1", **given)])
    cv.run(tmp_path, "review the page", [], "", report, None, False, page=page)
    f = gate.read_ledger(tmp_path)[-1]["findings"][0]
    assert f["input_class"] == cls
    assert f["example_only"] is example_only


def test_a_review_without_a_page_records_no_class_fields(tmp_path, monkeypatch):
    report = tmp_path / "out" / "r.md"
    stub_findings(monkeypatch, report, [dict(F, id="F1", input_class="x")])
    cv.run(tmp_path, "t", [], "", report, None, False)
    f = gate.read_ledger(tmp_path)[-1]["findings"][0]
    assert "input_class" not in f and "example_only" not in f
