"""calibration_review.py apply: a worksheet edit that was not applied is not `ok`.

2026-10-13. An edit whose LABEL is not one of the allowed labels was listed under
`skipped` while the command printed status ok and exited 0, so a typo in a label looked
applied. A missing worksheet did the same. Fixtures are synthetic: data/ is gitignored.
"""
import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "tools" / "calibration_review.py"

RECORDS = [
    {"entity": "Acme Widgets", "label": "unlabeled", "final_label": "unlabeled"},
    {"entity": "Northwind Systems", "label": "engaged", "final_label": "engaged"},
]


def _repo(tmp_path, worksheet=None):
    d = tmp_path / "data" / "calibration"
    d.mkdir(parents=True)
    (d / "company-outcomes.json").write_text(json.dumps(RECORDS), encoding="utf-8")
    if worksheet is not None:
        (d / "review-worksheet.md").write_text(worksheet, encoding="utf-8")
    return tmp_path


def _apply(root):
    r = subprocess.run([sys.executable, str(SCRIPT), "apply", "--repo-root", str(root)],
                       capture_output=True, text=True)
    return r.returncode, json.loads(r.stdout)


def _sheet(root):
    r = subprocess.run([sys.executable, str(SCRIPT), "worksheet", "--repo-root", str(root)],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return root / "data" / "calibration" / "review-worksheet.md"


def _records(root):
    return {r["entity"]: r for r in json.loads(
        (root / "data" / "calibration" / "company-outcomes.json").read_text(encoding="utf-8"))}


def _relabel(sheet, entity, label):
    """Set the LABEL line of one company's block in a generated worksheet."""
    text = sheet.read_text(encoding="utf-8")
    head, sep, tail = text.partition(entity)
    assert sep, f"{entity} not in the worksheet"
    before, marker, rest = tail.partition("LABEL:")
    assert marker
    line, nl, after = rest.partition("\n")
    sheet.write_text(head + sep + before + f"LABEL: {label}" + nl + after, encoding="utf-8")


def test_a_valid_edit_applies_at_exit_0(tmp_path):
    root = _repo(tmp_path)
    _relabel(_sheet(root), "Acme Widgets", "engaged")
    code, out = _apply(root)
    assert code == 0 and out["status"] == "ok" and out["skipped"] == []
    assert out["relabels"] == [{"entity": "Acme Widgets", "from": "unlabeled", "to": "engaged"}]
    assert _records(root)["Acme Widgets"]["final_label"] == "engaged"


def test_an_invalid_label_is_partial_and_exit_1(tmp_path):
    root = _repo(tmp_path)
    sheet = _sheet(root)
    _relabel(sheet, "Acme Widgets", "engagd")
    _relabel(sheet, "Northwind Systems", "rejected-early")
    code, out = _apply(root)
    assert code == 1 and out["status"] == "partial"
    assert [c["entity"] for c in out["skipped"]] == ["Acme Widgets"]
    recs = _records(root)
    assert recs["Acme Widgets"]["final_label"] == "unlabeled", "the bad label is not written"
    assert recs["Northwind Systems"]["final_label"] == "rejected-early", "the good edit still lands"


def test_a_missing_worksheet_is_an_error_and_exit_1(tmp_path):
    code, out = _apply(_repo(tmp_path))
    assert code == 1 and out["status"] == "error" and "review-worksheet" in out["error"]


def test_an_untouched_worksheet_changes_nothing_at_exit_0(tmp_path):
    root = _repo(tmp_path)
    _sheet(root)
    code, out = _apply(root)
    assert code == 0 and out["status"] == "ok" and out["relabels"] == []


def test_an_edit_for_a_company_not_in_the_ledger_is_partial_and_exit_1(tmp_path):
    """Removed or renamed after the worksheet was generated: the edit matched no record
    and the command used to print status ok."""
    root = _repo(tmp_path)
    sheet = _sheet(root)
    _relabel(sheet, "Acme Widgets", "engaged")
    ledger = root / "data" / "calibration" / "company-outcomes.json"
    ledger.write_text(json.dumps([r for r in RECORDS if r["entity"] != "Northwind Systems"]),
                      encoding="utf-8")
    code, out = _apply(root)
    assert code == 1 and out["status"] == "partial"
    assert out["skipped"] == [{"entity": "Northwind Systems",
                               "skipped": "no such company in the ledger"}]
    assert _records(root)["Acme Widgets"]["final_label"] == "engaged"


# --- the self-declined label: no owner name in the code (S1 2026-11-29) ----------------
# The label used to carry the owner's first name. New writes use "self-declined"; a record
# written with the old spelling still reads, and that spelling is built from the profile's
# first name at run time, never written in the code.

LEGACY = [
    {"entity": "Acme Widgets", "label": "robin-declined", "final_label": "robin-declined"},
    {"entity": "Northwind Systems", "label": "engaged", "final_label": "engaged"},
]


def _legacy_repo(tmp_path):
    root = _repo(tmp_path)
    (root / "data/calibration/company-outcomes.json").write_text(json.dumps(LEGACY))
    (root / "data/profile.md").write_text("# Profile\n\n- **Name:** Robin Quillfeather\n")
    return root


def test_the_worksheet_offers_self_declined_and_buckets_the_old_spelling(tmp_path):
    text = _sheet(_legacy_repo(tmp_path)).read_text(encoding="utf-8")
    assert "self-declined" in text and "robin-declined |" not in text
    head = text.split("### Acme Widgets")[0]
    assert "USER-DECLINED" in head.rsplit("## ", 1)[1]


def test_both_spellings_apply_and_the_new_one_is_stored(tmp_path):
    root = _legacy_repo(tmp_path)
    _relabel(_sheet(root), "Northwind Systems", "self-declined")
    code, out = _apply(root)
    assert code == 0 and out["skipped"] == [], out
    assert _records(root)["Northwind Systems"]["final_label"] == "self-declined"
    assert _records(root)["Acme Widgets"]["final_label"] == "robin-declined"   # untouched


def test_the_old_spelling_is_valid_only_with_the_matching_profile(tmp_path):
    root = _repo(tmp_path)          # no profile: no legacy spelling
    _relabel(_sheet(root), "Acme Widgets", "robin-declined")
    code, out = _apply(root)
    assert code == 1 and out["skipped"][0]["skipped"] == "invalid label 'robin-declined'"



def test_the_module_imports_as_part_of_the_tools_package():
    # mutation survivor (S1 7161c0a6): the sys.path line that lets it import scorer_eval
    r = subprocess.run([sys.executable, "-I", "-c",
                        f"import sys; sys.path.insert(0, {str(SCRIPT.parents[1])!r}); "
                        "import tools.calibration_review"], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
