"""tools/mutation_check.py positive control (S1, overnight run 2026-11-28).

Before any mutant runs, every test file is run once against a copy of the target that
raises on import (the planted control). A file that produces no failing test id under it
cannot see the target, so a count of mutants it "survived" measures nothing.

Origin: 2026-11-27 mutation B, 81 of 192 survivors came from a test file that loaded an
unmutated copy of the target through an absolute path. The tool's existing probe
(`files_that_run`) already showed that file never ran the target, and the run went on.

Every fixture builds its target and its test copies under tmp_path, and the tests locate
the tool relative to this file.
"""
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOL = REPO_ROOT / "tools" / "mutation_check.py"
sys.path.insert(0, str(REPO_ROOT / "tools"))
import mutation_check as mc  # noqa: E402

SUBJECT = "def classify(n):\n    if n > 0:\n        return 'pos'\n    return 'neg'\n"


def _run(args, cwd, env_extra=None):
    # The same stripped environment as test_mutation_check_run_controls._run.
    env = {k: v for k, v in os.environ.items()
           if k not in ("MUTATION_CHECK_ACTIVE", "MUTATION_SWEEP_ACTIVE", "CLAUDECODE")}
    env.update({"PYTHONIOENCODING": "utf-8", "MUTATION_REPO_ROOT": str(cwd)})
    env.update(env_extra or {})
    return subprocess.run([sys.executable, str(TOOL), *args], capture_output=True, text=True,
                          cwd=str(cwd), env=env)


def _target(tmp_path):
    (tmp_path / "tools").mkdir(parents=True, exist_ok=True)
    src = tmp_path / "tools" / "subject.py"
    src.write_text(SUBJECT, encoding="utf-8")
    return src


def _test_file(tmp_path, name, import_dir, extra=""):
    t = tmp_path / name
    t.write_text(textwrap.dedent(f"""
        import sys; sys.path.insert(0, r'{import_dir}')
        from subject import classify
        def test_pos(): assert classify(1) == 'pos'
        def test_neg(): assert classify(-1) == 'neg'
    """) + extra, encoding="utf-8")
    return t


def _elsewhere_copy(tmp_path):
    """An unmutated copy of the target in another directory: the 11-27 absolute-path shape."""
    d = tmp_path / "frozen"
    d.mkdir()
    (d / "subject.py").write_text(SUBJECT, encoding="utf-8")
    return d


def test_a_tests_file_that_loads_another_copy_is_refused_before_mutation(tmp_path):
    src = _target(tmp_path)
    t = _test_file(tmp_path, "test_inert.py", _elsewhere_copy(tmp_path))
    r = _run([str(src), "--tests", str(t), "--json"], tmp_path)
    assert r.returncode != 0, "a run whose tests never load the target must not exit 0"
    d = json.loads(r.stdout)
    assert d["status"] == "error" and d["code"] == "control_inert"
    assert d["inert_tests"] == [str(t)]
    assert str(t) in d["message"]
    assert d["control_kills_per_file"] == {str(t): 0}
    assert "killed" not in d and "survived" not in d, "no mutant may run after the refusal"
    assert src.read_text(encoding="utf-8") == SUBJECT, "the target was not restored"


def test_a_tests_file_whose_tests_all_skip_counts_zero_and_is_refused(tmp_path):
    # pytest exits 0 when every test skips, so the baseline is green; under the control
    # it collects and runs nothing that fails. Zero failing ids is a failed control,
    # never a pass (L9, 2026-11-27: a run that collected no tests).
    src = _target(tmp_path)
    t = tmp_path / "test_skips.py"
    t.write_text(textwrap.dedent(f"""
        import pytest
        pytestmark = pytest.mark.skip(reason="fixture: data absent")
        import sys; sys.path.insert(0, r'{tmp_path / "tools"}')
        def test_pos():
            from subject import classify
            assert classify(1) == 'pos'
    """), encoding="utf-8")
    r = _run([str(src), "--tests", str(t), "--json"], tmp_path)
    d = json.loads(r.stdout)
    assert r.returncode != 0 and d["code"] == "control_inert"
    assert d["control_kills_per_file"] == {str(t): 0}


def test_one_inert_explicit_file_among_good_ones_is_refused_and_named_alone(tmp_path):
    src = _target(tmp_path)
    good = _test_file(tmp_path, "test_good.py", tmp_path / "tools")
    bad = _test_file(tmp_path, "test_inert.py", _elsewhere_copy(tmp_path))
    r = _run([str(src), "--tests", str(good), str(bad), "--json"], tmp_path)
    d = json.loads(r.stdout)
    assert r.returncode != 0 and d["code"] == "control_inert"
    assert d["inert_tests"] == [str(bad)]
    assert d["control_kills_per_file"][str(good)] >= 1
    assert d["control_kills_per_file"][str(bad)] == 0


def test_a_normal_run_records_control_kills_for_every_file(tmp_path):
    src = _target(tmp_path)
    t = _test_file(tmp_path, "test_good.py", tmp_path / "tools")
    r = _run([str(src), "--tests", str(t), "--json"], tmp_path)
    d = json.loads(r.stdout)
    assert d["status"] == "ok", r.stdout + r.stderr
    assert d["control_kills_per_file"] == {str(t): d["control_kills_per_file"][str(t)]}
    assert d["control_kills_per_file"][str(t)] >= 1
    assert d["killed"] >= 1


def test_control_kills_count_failing_ids_not_the_exit_code():
    # The exit code of "no tests ran" (5) or a usage error (4) is non-zero; neither is a kill.
    assert mc.control_kills("no tests ran in 0.01s\n") == 0
    assert mc.control_kills("ERROR: file or directory not found: /gone/test_x.py\n") == 0
    out = ("FAILED test_a.py::test_one - RuntimeError: x\n"
           "ERROR test_a.py - RuntimeError: x\n")
    assert mc.control_kills(out) == 2


def test_dropped_env_names_lists_variables_pointing_into_the_main_checkout(tmp_path, monkeypatch):
    main = tmp_path / "main"
    main.mkdir()
    monkeypatch.setattr(mc, "_main_checkout", lambda root: main)
    environ = {"FACTS_REPO_ROOT": str(main), "SEAL_X": str(main / "tools"),
               "HOME_ELSEWHERE": str(tmp_path / "other"), "PLAIN": "1"}
    assert mc.dropped_env_names(environ, tmp_path) == ["FACTS_REPO_ROOT", "SEAL_X"]
    kept = mc._test_env_base(environ, tmp_path)
    assert set(kept) == {"HOME_ELSEWHERE", "PLAIN"}


def test_dropped_env_names_is_empty_outside_a_linked_worktree(tmp_path, monkeypatch):
    monkeypatch.setattr(mc, "_main_checkout", lambda root: None)
    assert mc.dropped_env_names({"X": str(tmp_path)}, tmp_path) == []


def test_baseline_red_names_the_dropped_env_vars(tmp_path):
    src = _target(tmp_path)
    t = tmp_path / "test_red.py"
    t.write_text("def test_red():\n    assert False\n", encoding="utf-8")
    r = _run([str(src), "--tests", str(t), "--json"], tmp_path)
    d = json.loads(r.stdout)
    assert d["code"] == "baseline_red"
    assert d["dropped_env"] == []   # tmp_path is not a linked worktree


# ── Codex r1 (2026-11-27, report 112726-codex-S1-mut-control-r1.md) ─────────────

def test_a_failure_without_execution_is_not_a_control_kill(tmp_path):
    # F1: the file loads another copy for behavior and also reads the target's source.
    # The planted text makes that source test fail, but the target never ran, so the
    # failure is not a control kill and the run is refused.
    src = _target(tmp_path)
    t = _test_file(tmp_path, "test_reads_source.py", _elsewhere_copy(tmp_path), extra=(
        f"def test_source_clean():\n"
        f"    from pathlib import Path\n"
        f"    assert 'positive control' not in Path(r'{src}').read_text()\n"))
    r = _run([str(src), "--tests", str(t), "--json"], tmp_path)
    d = json.loads(r.stdout)
    assert r.returncode != 0 and d["code"] == "control_inert"
    assert d["control_kills_per_file"] == {str(t): 0}
    assert d["inert_tests"] == [str(t)]


def test_a_file_that_runs_the_target_but_expects_it_to_fail_is_not_refused(tmp_path):
    # F2: a negative-path subprocess test passes under the planted raise. The target ran
    # (marker), so the file is not inert; it is listed as unkilled, not refused.
    src = _target(tmp_path)
    src.write_text(SUBJECT + "if __name__ == '__main__':\n    import sys\n"
                   "    sys.exit(0 if sys.argv[1:] == ['ok'] else 3)\n", encoding="utf-8")
    t = tmp_path / "test_cli.py"
    t.write_text(textwrap.dedent(f"""
        import subprocess, sys
        def test_rejects_bad():
            assert subprocess.run([sys.executable, r'{src}', 'bad']).returncode != 0
    """), encoding="utf-8")
    r = _run([str(src), "--tests", str(t), "--json", "--max-hours", "0", "--accept-estimate"], tmp_path)
    d = json.loads(r.stdout)
    assert d.get("code") != "control_inert", r.stdout + r.stderr
    assert d["control_kills_per_file"] == {str(t): 0}
    assert d["control_unkilled"] == [str(t)]


# ── Hand-mutation survivors (S1, 2026-11-27, output/analysis/112726-s1-hand-mutation.md) ──

def test_refusal_happens_before_any_mutant_runs(tmp_path):
    # M9: the refusal must stop the run before mutation, not print it after every mutant
    # ran. The good file counts its own collections: one for the baseline, one for the
    # probe, and any more would be mutant runs.
    src = _target(tmp_path)
    counter = tmp_path / "collections.txt"
    good = _test_file(tmp_path, "test_good.py", tmp_path / "tools", extra=(
        f"with open(r'{counter}', 'a') as _fh:\n    _fh.write('x')\n"))
    bad = _test_file(tmp_path, "test_inert.py", _elsewhere_copy(tmp_path))
    r = _run([str(src), "--tests", str(good), str(bad), "--json"], tmp_path)
    assert json.loads(r.stdout)["code"] == "control_inert"
    # Under the probe the planted raise stops the good file in collection, after its
    # import line, so the counter line is never reached there: 1 = the baseline only.
    assert counter.read_text() == "x", "mutants ran before the refusal"


def _mapped(tmp_path, name, import_dir):
    d = tmp_path / "tests" / "scripts"
    d.mkdir(parents=True, exist_ok=True)
    return _test_file(d, name, import_dir)


def test_auto_mapped_tests_that_all_never_run_the_target_are_refused(tmp_path):
    # M8 (Fable 3.F3): with no --tests, the run refuses when no mapped file ran it.
    src = _target(tmp_path)
    t = _mapped(tmp_path, "test_subject.py", _elsewhere_copy(tmp_path))
    r = _run([str(src), "--json", "--whole-file"], tmp_path)
    d = json.loads(r.stdout)
    assert r.returncode != 0 and d["code"] == "control_inert", r.stdout + r.stderr
    assert d["inert_tests"] == [str(t)]


def test_auto_mapped_tests_with_one_live_file_are_not_refused(tmp_path):
    src = _target(tmp_path)
    good = _mapped(tmp_path, "test_subject.py", tmp_path / "tools")
    bad = _mapped(tmp_path, "test_subject_inert.py", _elsewhere_copy(tmp_path))
    r = _run([str(src), "--json", "--whole-file", "--max-hours", "0", "--accept-estimate"], tmp_path)
    d = json.loads(r.stdout)
    assert d.get("code") != "control_inert", r.stdout + r.stderr
    assert d["control_kills_per_file"][str(good)] >= 1
    assert d["control_kills_per_file"][str(bad)] == 0


def test_baseline_red_in_a_linked_worktree_names_the_dropped_variable(tmp_path):
    # M14 (Fable 3.F4): the call on the baseline_red path, not only the helper.
    main = tmp_path / "main"
    main.mkdir()
    git = ["git", "-c", "user.email=t@example.com", "-c", "user.name=t"]
    subprocess.run([*git, "init", "-q", str(main)], check=True)
    (main / "README").write_text("x\n", encoding="utf-8")
    subprocess.run([*git, "-C", str(main), "add", "README"], check=True)
    subprocess.run([*git, "-C", str(main), "commit", "-qm", "init"], check=True)
    wt = tmp_path / "wt"
    subprocess.run([*git, "-C", str(main), "worktree", "add", "-q", "--detach", str(wt)],
                   check=True)
    src = _target(wt)
    t = wt / "test_red.py"
    # The child records whether the variable reached it, so the test checks that it was
    # really dropped and not only reported as dropped (Codex tests-r1 F1).
    t.write_text("import os\n"
                 "def test_red():\n"
                 "    assert 'S1_FIXTURE_HOME' not in os.environ, 'S1-LEAKED'\n"
                 "    assert False, 'S1-INTENDED-RED'\n", encoding="utf-8")
    r = _run([str(src), "--tests", str(t), "--json"], wt,
             env_extra={"S1_FIXTURE_HOME": str(main / "sub")})
    d = json.loads(r.stdout)
    assert d["code"] == "baseline_red"
    assert "S1-INTENDED-RED" in d["output_tail"] and "S1-LEAKED" not in d["output_tail"]
    assert "S1_FIXTURE_HOME" in d["dropped_env"]
    assert "S1_FIXTURE_HOME" in r.stderr


# --allow-source-only (org 2f ruling (b), 2026-11-27 20:05). A file that never runs the
# target can still kill a mutant by READING its source (files_that_run's docstring); naming
# it is an explicit claim, recorded in its own field, and the refusal stays the default.

def _reads_source(tmp_path, src):
    t = tmp_path / "test_reads_source.py"
    t.write_text(f"def test_neg_written():\n    assert \"return 'neg'\" in open(r'{src}').read()\n",
                 encoding="utf-8")
    return t


def test_an_inert_file_named_as_source_only_is_run_and_recorded(tmp_path):
    src = _target(tmp_path)
    good = _test_file(tmp_path, "test_good.py", tmp_path / "tools")
    reads = _reads_source(tmp_path, src)
    r = _run([str(src), "--tests", str(good), str(reads), "--allow-source-only", str(reads),
              "--json"], tmp_path)
    d = json.loads(r.stdout)
    assert d.get("code") != "control_inert", r.stdout + r.stderr
    assert d["source_only_tests"] == [str(reads)]
    assert d["killed"] >= 1
    assert src.read_text(encoding="utf-8") == SUBJECT


def test_an_inert_file_not_named_is_still_refused_beside_a_named_one(tmp_path):
    src = _target(tmp_path)
    reads = _reads_source(tmp_path, src)
    bad = _test_file(tmp_path, "test_inert.py", _elsewhere_copy(tmp_path))
    r = _run([str(src), "--tests", str(reads), str(bad), "--allow-source-only", str(reads),
              "--json"], tmp_path)
    d = json.loads(r.stdout)
    assert r.returncode != 0 and d["code"] == "control_inert"
    assert d["inert_tests"] == [str(bad)]
    assert d["source_only_tests"] == [str(reads)]


def test_a_source_only_file_outside_tests_is_refused(tmp_path):
    src = _target(tmp_path)
    good = _test_file(tmp_path, "test_good.py", tmp_path / "tools")
    other = _reads_source(tmp_path, src)
    r = _run([str(src), "--tests", str(good), "--allow-source-only", str(other), "--json"],
             tmp_path)
    assert r.returncode != 0
    d = json.loads(r.stdout)
    assert d["code"] == "source_only_not_in_tests" and d["files"] == [str(other)]
    assert "killed" not in d


def test_source_only_without_explicit_tests_is_refused(tmp_path):
    # Fable S1 source-only r1 F1: auto-mapped, the exempted file stayed in the denominator of
    # "every mapped file is inert", so naming one disabled the refusal. The 11-27 shape: the
    # only executing-looking file loads another copy, the other only reads the source.
    src = _target(tmp_path)
    _mapped(tmp_path, "test_subject.py", _elsewhere_copy(tmp_path))
    reads = tmp_path / "tests" / "scripts" / "test_subject_reads.py"
    reads.write_text(f"def test_neg():\n    assert \"return 'neg'\" in open(r'{src}').read()\n",
                     encoding="utf-8")
    r = _run([str(src), "--json", "--whole-file", "--allow-source-only", str(reads)], tmp_path)
    d = json.loads(r.stdout)
    assert r.returncode != 0 and d["code"] == "source_only_needs_tests", r.stdout + r.stderr
    assert "killed" not in d
    assert src.read_text(encoding="utf-8") == SUBJECT


def test_a_file_named_twice_as_source_only_is_recorded_once(tmp_path):
    # Fable S1 source-only r1 F3.
    src = _target(tmp_path)
    good = _test_file(tmp_path, "test_good.py", tmp_path / "tools")
    reads = _reads_source(tmp_path, src)
    r = _run([str(src), "--tests", str(good), str(reads), "--allow-source-only", str(reads),
              "--allow-source-only", str(tmp_path / "." / reads.name), "--json",
              "--max-hours", "0", "--accept-estimate"], tmp_path)
    d = json.loads(r.stdout)
    assert d["source_only_tests"] == [str(reads)], r.stdout + r.stderr
