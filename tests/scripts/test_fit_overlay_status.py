"""115.F3: a fit-spec that cannot be used must not switch the fit overlay off in silence.

load_fit_spec returned {} for a missing file AND for an import, read or parse failure,
and for a top level that is not a mapping. The nightly scan then ranked every role
without the overlay and reported nothing. Missing stays a valid state (a fresh clone has
no calibration file); everything else is reported as `unusable: ...` in the scoring
context, the scan summary, the role queue, and role_queue_read's output for /standup.
"""
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from tools.career_scanner import scorer  # noqa: E402


def _root(tmp_path, spec_text=None, spec_bytes=None):
    root = tmp_path / "repo"
    (root / "data" / "calibration").mkdir(parents=True)
    path = root / "data" / "calibration" / "fit-spec.yaml"
    if spec_text is not None:
        path.write_text(spec_text, encoding="utf-8")
    if spec_bytes is not None:
        path.write_bytes(spec_bytes)
    return root


GOOD = "positive_title_patterns: [deployment strateg]\nweights: {in_lane_title: 2.0}\n"


# --- the loader ------------------------------------------------------------------------

def test_a_missing_spec_is_absent_not_unusable(tmp_path):
    spec, status = scorer.load_fit_spec_with_status(_root(tmp_path))
    assert spec == {} and status == "absent"


def test_a_good_spec_is_loaded(tmp_path):
    spec, status = scorer.load_fit_spec_with_status(_root(tmp_path, GOOD))
    assert status == "loaded"
    assert spec["positive_title_patterns"] == ["deployment strateg"]


def test_a_parse_error_is_unusable_and_names_the_error(tmp_path):
    spec, status = scorer.load_fit_spec_with_status(_root(tmp_path, "a: [unclosed\n"))
    assert spec == {}
    assert status.startswith("unusable: ScannerError: ") or status.startswith("unusable: ParserError: ")
    assert "\n" not in status


def test_bad_bytes_are_unusable(tmp_path):
    spec, status = scorer.load_fit_spec_with_status(_root(tmp_path, spec_bytes=b"a: \xff\xfe\n"))
    assert spec == {} and status.startswith("unusable: ")


def test_a_list_top_level_is_unusable(tmp_path):
    spec, status = scorer.load_fit_spec_with_status(_root(tmp_path, "- a\n- b\n"))
    assert spec == {}
    assert status == "unusable: top level is list, not a mapping"


def test_an_empty_file_is_unusable(tmp_path):
    spec, status = scorer.load_fit_spec_with_status(_root(tmp_path, ""))
    assert spec == {}
    assert status == "unusable: top level is NoneType, not a mapping"


def test_a_spec_that_is_a_directory_is_unusable(tmp_path):
    root = _root(tmp_path)
    (root / "data" / "calibration" / "fit-spec.yaml").mkdir()
    spec, status = scorer.load_fit_spec_with_status(root)
    assert spec == {} and status.startswith("unusable: ")


def test_a_dangling_spec_symlink_is_unusable_not_absent(tmp_path):
    """Path.exists() is False for a dangling link, which read as `absent`, a valid state
    (Grok/Fable r1 P1). A link someone put there is a spec that cannot be used."""
    root = _root(tmp_path)
    (root / "data" / "calibration" / "fit-spec.yaml").symlink_to(tmp_path / "gone.yaml")
    spec, status = scorer.load_fit_spec_with_status(root)
    assert spec == {} and status.startswith("unusable: ")


@pytest.mark.skipif(sys.platform == "win32" or getattr(__import__("os"), "geteuid", lambda: 1)() == 0,
                    reason="chmod 000 does not block root or Windows")
def test_a_spec_whose_folder_cannot_be_searched_is_unusable(tmp_path):
    root = _root(tmp_path, GOOD)
    cal = root / "data" / "calibration"
    cal.chmod(0)
    try:
        spec, status = scorer.load_fit_spec_with_status(root)
    finally:
        cal.chmod(0o700)
    assert spec == {} and status == "unusable: PermissionError"


def test_missing_pyyaml_is_unusable(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "yaml", None)     # `import yaml` raises ImportError
    spec, status = scorer.load_fit_spec_with_status(_root(tmp_path, GOOD))
    assert spec == {} and status.startswith("unusable: ModuleNotFoundError")


def test_an_error_with_no_message_names_its_type_only(tmp_path, monkeypatch):
    import yaml

    def boom(_text):
        raise ValueError()
    monkeypatch.setattr(yaml, "safe_load", boom)
    assert scorer.load_fit_spec_with_status(_root(tmp_path, GOOD)) == ({}, "unusable: ValueError")


def test_load_fit_spec_keeps_its_return_shape(tmp_path):
    """The old name still returns the bare dict, for its existing callers."""
    assert scorer.load_fit_spec(_root(tmp_path, GOOD))["weights"] == {"in_lane_title": 2.0}
    assert scorer.load_fit_spec(_root(tmp_path / "x", "- a\n")) == {}


def test_the_scoring_context_carries_the_status(tmp_path):
    ctx = scorer.load_scoring_context(_root(tmp_path, "- a\n"))
    assert ctx["fit_spec"] == {}
    assert ctx["fit_overlay"] == "unusable: top level is list, not a mapping"
    assert scorer.load_scoring_context(_root(tmp_path / "y"))["fit_overlay"] == "absent"


# --- the scan and the queue ------------------------------------------------------------

def _scan(root, monkeypatch, targets=None):
    from tools.career_scanner import scanner as sc
    monkeypatch.setattr(sc, "load_targets",
                        lambda r: targets if targets is not None
                        else [{"name": "Acme", "ats": "ashby", "slug": "acme"}])
    monkeypatch.setattr(sc, "fetch_company_roles",
                        lambda target, errors=None, cuts=None: [])
    monkeypatch.setattr(sc.time, "sleep", lambda *_: None)
    import tools.career_scanner.dedup as dd
    monkeypatch.setattr(dd, "load_pipeline_entries", lambda r: [])
    return sc.scan_all_targets(root)


def test_an_unusable_spec_reaches_the_summary_the_queue_and_the_reader(tmp_path, monkeypatch,
                                                                       capsys):
    from tools.role_queue_read import read_queue
    root = _root(tmp_path, "- a\n")
    summary = _scan(root, monkeypatch)
    want = "unusable: top level is list, not a mapping"
    assert summary["fit_overlay"] == want
    assert "fit overlay OFF" in capsys.readouterr().err
    out = read_queue(root)
    assert out["fit_overlay"] == want
    assert out["fit_overlay_warning"] == (
        "fit overlay OFF for this scan (data/calibration/fit-spec.yaml " + want + ")")


def test_the_no_targets_path_also_carries_the_status(tmp_path, monkeypatch):
    from tools.role_queue_read import read_queue
    root = _root(tmp_path, "a: [unclosed\n")
    summary = _scan(root, monkeypatch, targets=[])
    assert summary["fit_overlay"].startswith("unusable: ")
    assert read_queue(root)["fit_overlay_warning"].startswith("fit overlay OFF")


@pytest.mark.parametrize("spec_text,status", [(GOOD, "loaded"), (None, "absent")])
def test_a_usable_or_absent_spec_raises_no_warning(tmp_path, monkeypatch, capsys,
                                                   spec_text, status):
    from tools.role_queue_read import read_queue
    root = _root(tmp_path, spec_text)
    assert _scan(root, monkeypatch)["fit_overlay"] == status
    # No WARNING line at all: a scan with a usable or absent spec must not print one, not
    # even an empty one (mutation survivor scanner.py:418 IF_TRUE printed "WARNING: None").
    assert "WARNING" not in capsys.readouterr().err
    out = read_queue(root)
    assert out["fit_overlay"] == status and out["fit_overlay_warning"] is None


def test_a_queue_written_before_the_key_reads_as_unknown_not_warned(tmp_path):
    """An older queue has no fit_overlay key: None, and no warning invented."""
    import json
    from tools.career_scanner.scanner import role_queue_path
    from tools.role_queue_read import read_queue
    p = role_queue_path(tmp_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"scanned_at": "2026-11-28T00:00:00+00:00", "new": [],
                             "fetch_failures": 0}),
                 encoding="utf-8")
    out = read_queue(tmp_path)
    assert out["fit_overlay"] is None and out["fit_overlay_warning"] is None


@pytest.mark.parametrize("status", [None, 123, ["unusable: x"], "loaded", "absent", ""])
def test_only_an_unusable_status_string_warns(status):
    """scorer.fit_overlay_warning is the one warning text; a non-string status (an old or
    hand-edited queue) is no warning, never a crash."""
    assert scorer.fit_overlay_warning(status) is None


def test_an_unusable_status_warns_with_the_spec_path():
    assert scorer.fit_overlay_warning("unusable: ParserError") == (
        "fit overlay OFF for this scan (data/calibration/fit-spec.yaml unusable: ParserError)")
