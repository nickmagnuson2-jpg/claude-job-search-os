"""
Tests for tools/doc_probe.py (S12, 2026-11-29).

Built from the recorded fires of feedback_a_typed_status_block_is_a_probe_you_failed_to_write
(identities removed): a typed count that was true when written and decayed (fire 2: "unfilled
on all 12" after the tags were filled; the MEMORY.md "21 files" line, 23 today), a typed queue
status that drifted (fire 13), a probe that errored and must never read as "no drift", and a
staged INSTALL.md that kept the pre-change test hash (fire 21). Every drift test asserts the
exact claim and measured value, so a mutant that compares the wrong pair still fails.
"""
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

import doc_probe  # noqa: E402
from doc_probe import check_install, pinned_claims, run, same  # noqa: E402

TOOL = Path(__file__).resolve().parents[2] / "tools" / "doc_probe.py"
PY = sys.executable


def probe(argv, claim, **extra):
    return "<!-- PROBE: " + json.dumps({"argv": argv, "claim": claim, **extra}) + " -->"


def echo_json(value):
    """A probe command that prints {"value": value}, with no shell involved."""
    return ["python3", "-c", f"import json; print(json.dumps({{'value': {value!r}}}))"]


def write(root: Path, rel: str, text: str) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


# --------------------------------------------------------------------------
# same()
# --------------------------------------------------------------------------

@pytest.mark.parametrize("claim,value", [(21, 21), ("21", 21), (21, "21"), ("1,495", 1495),
                                         (3.0, 3), ("ACTIVE", "ACTIVE"), ("x ", "x")])
def test_same_matches_equal_values(claim, value):
    assert same(claim, value)


@pytest.mark.parametrize("claim,value", [(21, 23), ("21", "23"), (0, 12), ("ACTIVE", "DONE"),
                                         (True, 1), (1, "1 file")])
def test_same_rejects_different_values(claim, value):
    assert not same(claim, value)


# --------------------------------------------------------------------------
# pinned_claims(): what counts as a pinned claim
# --------------------------------------------------------------------------

def test_registry_probe_without_claim_is_not_judged():
    text = '<!-- PROBE: ["python3", "tools/x.py", "--json"] -->'
    assert pinned_claims(text) == []


def test_two_pinned_claims_are_both_found_not_only_the_first():
    """workstream_state._parse_probe reads the first match only; doc_probe must read all."""
    text = "a\n" + probe(echo_json(1), 1) + "\nb\n" + probe(echo_json(2), 5) + "\n"
    found = pinned_claims(text)
    assert [(line, raw["claim"]) for line, _, raw in found] == [(2, 1), (4, 5)]


def test_declaration_quoted_in_inline_code_is_documentation():
    text = 'Pin it like `<!-- PROBE: {"argv": ["x"], "claim": 3} -->` next to the line.'
    assert pinned_claims(text) == []


def test_declaration_inside_a_code_fence_is_documentation():
    text = "```\n" + probe(echo_json(1), 9) + "\n```\nafter\n"
    assert pinned_claims(text) == []


def test_malformed_declaration_that_tried_to_pin_a_claim_is_kept_as_an_error_candidate():
    text = 'x\n<!-- PROBE: {"argv": ["python3"], "claim": 3, } -->\n'
    found = pinned_claims(text)
    assert len(found) == 1 and found[0][0] == 2 and found[0][2] == {}


# --------------------------------------------------------------------------
# check: the decay fires
# --------------------------------------------------------------------------

def test_fire2_typed_count_that_decayed_is_drift(tmp_path):
    """Fire 2: 'unfilled on all 12' typed when 0 tags were filled; now 12 are filled."""
    write(tmp_path, "sheet.md", "".join(f"TAG: H{i}\n" for i in range(12)))
    doc = write(tmp_path, "data/workstreams/w.md",
                "Tags unfilled on all 12.\n"
                + probe(["python3", str(Path(doc_probe.__file__).parent / "workstream_probe.py"),
                         "count-lines", str(tmp_path / "sheet.md"), "^TAG: [HAW]"], 0) + "\n")
    out = run("check", [str(doc)], tmp_path, None, 14)
    assert out["drift_count"] == 1 and out["error_count"] == 0
    row = out["drift"][0]
    assert (row["file"], row["line"], row["claim"], row["value"]) == \
        ("data/workstreams/w.md", 2, 0, 12)


def test_memory_md_shape_21_files_against_23_is_drift(tmp_path):
    doc = write(tmp_path, "MEMORY.md", "The registry holds 21 files.\n"
                + probe(echo_json(23), 21) + "\n")
    out = run("check", [str(doc)], tmp_path, None, 14)
    assert [(r["claim"], r["value"]) for r in out["drift"]] == [(21, 23)]


def test_fire13_field_lift_drift(tmp_path):
    cmd = ["python3", "-c", "import json; print(json.dumps({'queued': 0}))"]
    doc = write(tmp_path, "d.md", "72 queued.\n" + probe(cmd, 72, field="queued") + "\n")
    out = run("check", [str(doc)], tmp_path, None, 14)
    assert [(r["claim"], r["value"]) for r in out["drift"]] == [(72, 0)]


def test_matching_claim_is_ok_and_not_drift(tmp_path):
    doc = write(tmp_path, "d.md", "Seven.\n" + probe(echo_json(7), 7) + "\n")
    out = run("check", [str(doc)], tmp_path, None, 14)
    assert (out["ok_count"], out["drift_count"], out["error_count"]) == (1, 0, 0)


def test_only_the_drifting_one_of_two_claims_is_reported(tmp_path):
    doc = write(tmp_path, "d.md", probe(echo_json(1), 1) + "\n" + probe(echo_json(2), 5) + "\n")
    out = run("check", [str(doc)], tmp_path, None, 14)
    assert out["ok_count"] == 1
    assert [(r["line"], r["claim"], r["value"]) for r in out["drift"]] == [(2, 5, 2)]


def test_probe_that_fails_is_an_error_never_no_drift(tmp_path):
    cmd = ["python3", "-c", "import sys; print('{\"error\": \"x\"}'); sys.exit(2)"]
    doc = write(tmp_path, "d.md", probe(cmd, 0) + "\n")
    out = run("check", [str(doc)], tmp_path, None, 14)
    assert out["drift_count"] == 0 and out["ok_count"] == 0
    assert out["error_count"] == 1 and "exit 2" in out["errors"][0]["error"]


def test_malformed_pinned_declaration_is_an_error(tmp_path):
    doc = write(tmp_path, "d.md", 'x\n<!-- PROBE: {"argv": ["python3"], "claim": 3, } -->\n')
    out = run("check", [str(doc)], tmp_path, None, 14)
    assert out["error_count"] == 1
    assert out["errors"][0]["line"] == 2 and "malformed" in out["errors"][0]["error"]


def test_named_file_that_does_not_exist_is_an_error(tmp_path):
    out = run("check", ["nope.md"], tmp_path, None, 14)
    assert out["error_count"] == 1 and out["errors"][0]["error"] == "no such file"


# --------------------------------------------------------------------------
# install: fire 21
# --------------------------------------------------------------------------

def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def staging(tmp_path, body_for_row):
    d = tmp_path / "output" / "run" / "X-staging"
    f = write(d, "check_x.py", "print('staged')\n")
    t = write(d, "test_x.py", "def test(): pass\n")
    base = "b" * 64
    rows = body_for_row(f, t, base)
    install = write(d, "INSTALL.md", "| Staged file | Installs to | Base | Staged |\n|---|---|---|---|\n"
                    + rows)
    return d, f, t, install, base


def test_fire21_install_md_with_pre_change_test_hash_is_drift(tmp_path):
    d, f, t, install, base = staging(
        tmp_path, lambda f, t, base:
        f"| `check_x.py` | `tools/check_x.py` | `{base}` | `{sha(f)}` |\n"
        f"| `test_x.py` | `tests/test_x.py` | `{base}` | `{'a' * 64}` |\n")
    rows, unresolved = check_install(install, "INSTALL.md", tmp_path)
    kinds = {Path(r["staged"]).name: r["kind"] for r in rows}
    assert kinds == {"check_x.py": "ok", "test_x.py": "drift"}
    drift = next(r for r in rows if r["kind"] == "drift")
    assert drift["value"] == sha(t) and drift["claim"] == "a" * 64
    assert unresolved == 0


def test_base_hash_before_staged_hash_is_not_read_as_drift(tmp_path):
    """Column order differs across INSTALL.md files; the base hash must not be judged."""
    _, f, t, install, base = staging(
        tmp_path, lambda f, t, base: f"| `check_x.py` | `tools/check_x.py` | `{base}` | `{sha(f)}` |\n")
    rows, _ = check_install(install, "INSTALL.md", tmp_path)
    assert [r["kind"] for r in rows] == ["ok"]


def test_later_round_table_with_current_hash_supersedes_an_older_row(tmp_path):
    _, f, t, install, base = staging(
        tmp_path, lambda f, t, base:
        f"| `check_x.py` | `tools/check_x.py` | `{base}` | `{'c' * 64}` |\n\n"
        f"Round 2:\n\n| File | Staged |\n|---|---|\n| `tools/check_x.py` | `{sha(f)}` |\n")
    rows, _ = check_install(install, "INSTALL.md", tmp_path)
    assert [r["kind"] for r in rows] == ["ok"]


def test_rows_naming_files_outside_the_staging_folder_are_counted_not_judged(tmp_path):
    write(tmp_path, "tools/check_x.py", "live\n")
    _, f, t, install, base = staging(
        tmp_path, lambda f, t, base: f"- tools/check_x.py sha256 {base}\n")
    rows, unresolved = check_install(install, "INSTALL.md", tmp_path)
    assert rows == [] and unresolved == 1


# --------------------------------------------------------------------------
# CLI: exit codes, and an empty sweep is not a pass
# --------------------------------------------------------------------------

def cli(*args, cwd):
    return subprocess.run([PY, str(TOOL), *args], capture_output=True, text=True, cwd=cwd)


def test_cli_exits_1_on_drift_and_prints_it(tmp_path):
    write(tmp_path, "d.md", "Seven.\n" + probe(echo_json(8), 7) + "\n")
    r = cli("check", "d.md", "--repo-root", str(tmp_path), cwd=tmp_path)
    assert r.returncode == 1
    assert "DRIFT d.md:2: typed 7, measured 8" in r.stdout


def test_cli_exits_0_when_every_claim_matches(tmp_path):
    write(tmp_path, "d.md", probe(echo_json(7), 7) + "\n")
    r = cli("check", "d.md", "--repo-root", str(tmp_path), "--json", cwd=tmp_path)
    assert r.returncode == 0
    data = json.loads(r.stdout)
    assert (data["ok_count"], data["drift_count"]) == (1, 0)
    assert data["scope"].startswith("scope: doc_probe check")


def test_cli_scanning_zero_files_exits_2(tmp_path):
    r = cli("all", "--repo-root", str(tmp_path), cwd=tmp_path)
    assert r.returncode == 2
    assert "empty sweep is not a pass" in r.stderr


def test_cli_files_with_no_claim_are_not_no_drift(tmp_path):
    """Fable r1 F2: files read but 0 claims re-measured used to exit 0 with "no drift: 0
    claim(s) re-measured and matched"; the standup collector then filed it as ok."""
    write(tmp_path, "d.md", "Plain prose, no pinned probe.\n")
    r = cli("check", "d.md", "--repo-root", str(tmp_path), cwd=tmp_path)
    assert r.returncode == 2, r.stdout
    assert "re-measured 0 claims" in r.stderr


def test_cli_all_refuses_explicit_paths(tmp_path):
    r = cli("all", "x.md", "--repo-root", str(tmp_path), cwd=tmp_path)
    assert r.returncode == 2


def test_default_doc_set_reads_workstreams_and_memory_md(tmp_path):
    write(tmp_path, "data/workstreams/w.md", probe(echo_json(1), 2) + "\n")
    mem = tmp_path / "mem"
    write(mem, "MEMORY.md", probe(echo_json(3), 4) + "\n")
    out = run("check", [], tmp_path, mem, 14)
    assert out["files_scanned"]["check"] == 2
    assert sorted((r["claim"], r["value"]) for r in out["drift"]) == [(2, 1), (4, 3)]


# --------------------------------------------------------------------------
# job 3 mutation gaps (279926e8): install mode, staged-file resolution, the text printer
# --------------------------------------------------------------------------
import os  # noqa: E402
import time  # noqa: E402

from doc_probe import check_doc, resolve_staged  # noqa: E402


@pytest.mark.parametrize("value", [None, [1], {"a": 1}])
def test_same_compares_non_numeric_non_string_values_as_text(value):
    assert same(value, value)


def test_malformed_declaration_without_a_claim_is_not_a_pinned_claim():
    assert pinned_claims('x\n<!-- PROBE: {"argv": ["python3"], } -->\n') == []


def test_an_undecodable_doc_is_an_error_row(tmp_path):
    p = tmp_path / "d.md"
    p.write_bytes(b"\xff\xfe\x00bad")
    rows = check_doc(p, "d.md", tmp_path, 5, 1000)
    assert len(rows) == 1 and rows[0]["kind"] == "error" and rows[0]["line"] == 0
    assert rows[0]["error"].startswith("unreadable")


def test_an_undecodable_install_md_is_an_error_row(tmp_path):
    p = tmp_path / "INSTALL.md"
    p.write_bytes(b"\xff\xfe\x00bad")
    rows, unresolved = check_install(p, "INSTALL.md", tmp_path)
    assert unresolved == 0 and len(rows) == 1 and rows[0]["kind"] == "error"
    assert rows[0]["error"].startswith("unreadable")


def test_a_doc_outside_the_repo_root_is_named_by_its_full_path(tmp_path):
    repo, other = tmp_path / "repo", tmp_path / "other"
    repo.mkdir()
    doc = write(other, "d.md", probe(echo_json(8), 7) + "\n")
    out = run("check", [str(doc)], repo, None, 14)
    assert [r["file"] for r in out["drift"]] == [str(doc)]


# resolve_staged: which file a row names

def test_an_option_token_never_names_a_staged_file(tmp_path):
    d = tmp_path / "s"
    write(d, "-x", "staged\n")
    assert resolve_staged("-x", d, tmp_path) is None


def test_a_repo_relative_path_into_the_staging_folder_resolves(tmp_path):
    d = tmp_path / "output" / "run" / "X-staging"
    f = write(d, "check_x.py", "staged\n")
    assert resolve_staged("output/run/X-staging/check_x.py", d, tmp_path) == tmp_path / "output/run/X-staging/check_x.py"
    assert resolve_staged("output/run/X-staging/check_x.py", d, tmp_path).read_text() == f.read_text()


def test_a_bare_name_in_a_staging_subfolder_resolves_when_unique(tmp_path):
    d = tmp_path / "s"
    f = write(d, "sub/check_y.py", "staged\n")
    assert resolve_staged("check_y.py", d, tmp_path) == f


def test_a_bare_name_at_the_top_wins_when_a_subfolder_holds_a_second_copy(tmp_path):
    d = tmp_path / "s"
    top = write(d, "check_x.py", "top\n")
    write(d, "sub/check_x.py", "sub\n")
    assert resolve_staged("check_x.py", d, tmp_path) == top


# run(): which sets each mode scans

def recent_install(root: Path, rel="output/run/X-staging") -> Path:
    d = root / rel
    f = write(d, "check_x.py", "staged\n")
    return write(d, "INSTALL.md", f"| `check_x.py` | `{sha(f)}` |\n")


def test_install_mode_scans_recent_install_md_and_not_the_docs(tmp_path):
    recent_install(tmp_path)
    write(tmp_path, "data/workstreams/w.md", probe(echo_json(1), 2) + "\n")
    out = run("install", [], tmp_path, None, 14)
    assert out["files_scanned"] == {"check": 0, "install": 1}
    assert (out["ok_count"], out["drift_count"]) == (1, 0)


def test_an_install_md_older_than_the_window_is_not_scanned(tmp_path):
    old = recent_install(tmp_path)
    t = time.time() - 30 * 86400
    os.utime(old, (t, t))
    out = run("install", [], tmp_path, None, 14)
    assert out["files_scanned"]["install"] == 0


def test_check_mode_does_not_scan_install_md(tmp_path):
    recent_install(tmp_path)
    doc = write(tmp_path, "d.md", probe(echo_json(7), 7) + "\n")
    out = run("check", [str(doc)], tmp_path, None, 14)
    assert out["files_scanned"] == {"check": 1, "install": 0}


def test_install_mode_with_an_explicit_path_scans_only_that_file(tmp_path):
    explicit = recent_install(tmp_path, "elsewhere/X-staging")
    out = run("install", [str(explicit)], tmp_path, None, 14)
    assert out["files_scanned"]["install"] == 1 and out["ok_count"] == 1


def test_a_named_install_md_that_does_not_exist_is_one_error_and_not_scanned(tmp_path):
    out = run("install", ["missing/INSTALL.md"], tmp_path, None, 14)
    assert out["files_scanned"]["install"] == 0
    assert [(r["file"], r["line"], r["error"]) for r in out["errors"]] == [
        ("missing/INSTALL.md", 0, "no such file")]


def test_judged_excludes_file_level_errors_but_counts_claims(tmp_path):
    doc = write(tmp_path, "d.md", probe(echo_json(8), 7) + "\n")
    out = run("check", [str(doc), "missing.md"], tmp_path, None, 14)
    assert out["drift_count"] == 1 and out["error_count"] == 1
    assert out["judged"] == 1


# the text printer and main()

def test_cli_text_output_for_a_clean_run(tmp_path):
    write(tmp_path, "d.md", probe(echo_json(7), 7) + "\n")
    r = cli("check", "d.md", "--repo-root", str(tmp_path), cwd=tmp_path)
    assert r.returncode == 0
    lines = r.stdout.splitlines()
    assert lines[0].startswith("scope: doc_probe check")
    assert lines[-1] == "no drift: 1 claim(s) re-measured and matched"


def test_cli_text_output_prints_errors_and_no_no_drift_line(tmp_path):
    write(tmp_path, "d.md", probe(echo_json(8), 7) + "\n")
    r = cli("check", "d.md", "missing.md", "--repo-root", str(tmp_path), cwd=tmp_path)
    assert r.returncode == 1
    assert "ERROR missing.md:0: no such file" in r.stdout
    assert "no drift" not in r.stdout


def test_cli_all_with_paths_says_why_it_refused(tmp_path):
    r = cli("all", "x.md", "--repo-root", str(tmp_path), cwd=tmp_path)
    assert r.returncode == 2
    assert "`all` scans the default sets" in r.stderr


def test_when_every_row_for_a_file_is_stale_the_newest_row_is_reported(tmp_path):
    d = tmp_path / "s"
    write(d, "check_x.py", "staged\n")
    install = write(d, "INSTALL.md", f"| `check_x.py` | `{'c' * 64}` |\n| `check_x.py` | `{'d' * 64}` |\n")
    rows, _ = check_install(install, "INSTALL.md", tmp_path)
    assert [(r["kind"], r["line"], r["claim"]) for r in rows] == [("drift", 2, "d" * 64)]


def test_cli_runs_when_python_runs_isolated(tmp_path):
    """`python3 -I` leaves tools/ off sys.path; doc_probe's own insert imports its siblings."""
    write(tmp_path, "d.md", "Seven.\n" + probe(echo_json(8), 7) + "\n")
    r = subprocess.run([PY, "-I", str(TOOL), "check", "d.md", "--repo-root", str(tmp_path)],
                       capture_output=True, text=True, cwd="/")
    assert r.returncode == 1, r.stderr
    assert "DRIFT d.md:2: typed 7, measured 8" in r.stdout
