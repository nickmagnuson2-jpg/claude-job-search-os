"""A ledger row counts only what its reviewer was shown (review-truth-1227).

Its own file, so a mutation run of these lines does not run all of test_codex_verify.py.
"""
import hashlib
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
# Never `from tools import land_branch`: that second copy would register its push kinds again.
import land_branch  # noqa: E402
from test_codex_verify import (  # noqa: E402,F401  (sends and sweeping are fixtures)
    _REAL_RUN, _branch_repo, _model_only_fake, _sweep, _sweep_row, _write_rows,
    cv, gate, sends, sweeping)


def test_the_prompt_shows_the_changed_tool_before_a_long_test_diff(tmp_path):
    git = _branch_repo(tmp_path)
    for name, lines in (("tests/test_a.py", 900), ("tools/z.py", 3), ("docs/d.md", 3)):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text(f"{name}\n" * lines)
    git("add", ".")
    git("commit", "-qm", "a tool and its tests")
    git("update-ref", "refs/remotes/origin/main", "main")
    got = cv.gather_diff(tmp_path, ["tests/test_a.py", "tools/z.py", "docs/d.md"])
    order = [x.split(" b/")[1] for x in got.splitlines() if x.startswith("diff --git")]
    assert order == ["docs/d.md", "tools/z.py", "tests/test_a.py"]
    assert got.count("+tools/z.py") == 3 and got.count("+tests/test_a.py") == 900


# Every --paths entry on a ledger row reached the reviewer (review-truth-1227): a diff over the
# cap was cut, and the files behind the cut still counted as reviewed at the push gate.
def _sized_repo(tmp_path, sizes):
    """Branch feat-x with one new file per (name, lines of its diff), and nothing else changed."""
    git = _branch_repo(tmp_path)
    git("update-ref", "refs/remotes/origin/main", "feat-x")
    for name, lines in sizes:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("x\n" * (lines - 6))      # a new file's diff has 6 more
    git("add", ".")
    git("commit", "-qm", "files of a known size")
    return git


CAP = cv.MAX_DIFF_LINES


@pytest.mark.parametrize("sizes,groups", [
    ([("a1.py", 100), ("b1.py", CAP - 100)], None),
    ([("a1.py", 100), ("b1.py", CAP - 99)], [["a1.py"], ["b1.py"]]),
    ([("a1.py", CAP + 1)], None),
    ([("a1.py", CAP * 3), ("b1.py", 10), ("c1.py", 10)], [["a1.py"], ["b1.py", "c1.py"]]),
    ([("a1.py", 500), ("b1.py", 300), ("c1.py", 300)], [["a1.py", "b1.py"], ["c1.py"]]),
    ([("tests/t1.py", 500), ("tools/z1.py", 400)], [["tools/z1.py"], ["tests/t1.py"]]),
    ([("with space.py", 500), ("z1.py", 400)], [["with space.py"], ["z1.py"]]),
], ids=["at the cap", "one line over", "one long file alone", "a long file and two short",
        "a full group", "tests last", "a name with a space"])
def test_a_diff_over_the_cap_is_refused_with_groups_that_fit(tmp_path, sizes, groups):
    _sized_repo(tmp_path, sizes)
    names = [n for n, _ in sizes]
    msg = cv.refuse_long_diff(tmp_path, names, "grok")
    if groups is None:
        assert msg == ""
        got = cv.gather_diff(tmp_path, names)
        assert len(got.splitlines()) == sum(n for _, n in sizes)
        return
    assert msg.startswith(f"REFUSING TO DISPATCH: the diff of these paths has "
                          f"{sum(n for _, n in sizes)} lines in {len(sizes)} files, over the {CAP} ")
    assert _groups(msg) == groups
    assert msg.count('codex_verify.py --target "$(cat -- <file:target>)" --model grok --paths ') == len(groups)
    assert "git ignores them" not in msg
    for g in groups:                                # every printed group is accepted as it is
        assert cv.refuse_long_diff(tmp_path, g, "grok") == ""


def _groups(msg):
    return [shlex.split(x.split("--paths", 1)[1]) for x in msg.splitlines() if "--paths" in x]


def test_a_folder_over_the_cap_is_split_and_an_ignored_path_is_named(tmp_path):
    _sized_repo(tmp_path, [("lib/a1.py", 500), ("lib/b1.py", 500)])
    (tmp_path / "output").mkdir()
    (tmp_path / "output" / "n.md").write_text("x")
    msg = cv.refuse_long_diff(tmp_path, ["lib", "output/n.md"], "codex")
    assert _groups(msg) == [["lib/a1.py"], ["lib/b1.py"]]
    assert "git ignores them: ['output/n.md']" in msg


def test_a_name_that_starts_with_a_dash_is_printed_as_a_path(tmp_path):
    _sized_repo(tmp_path, [("-a.py", 500), ("b1.py", 500)])
    msg = cv.refuse_long_diff(tmp_path, ["./-a.py", "b1.py"], "codex")
    assert _groups(msg) == [["./-a.py"], ["b1.py"]]


# A change that is not plain text lines must stay reviewable, alone and in a group.
def _rename(root, git):
    git("mv", "old1.py", "new1.py")
    return ["old1.py", "new1.py"]


def _rename_and_edit(root, git):
    git("mv", "old1.py", "new1.py")
    (root / "new1.py").write_text("y\n" * 900)
    git("add", ".")
    return ["old1.py", "new1.py"]


def _delete(root, git):
    git("rm", "-q", "old1.py")
    return ["old1.py"]


def _binary(root, git):
    (root / "pic.bin").write_bytes(bytes(range(256)) * 50)
    git("add", ".")
    return ["pic.bin"]


def _mode(root, git):
    (root / "old1.py").chmod(0o755)
    git("add", ".")
    return ["old1.py"]


@pytest.mark.parametrize("change,shown", [
    (_rename, "rename from old1.py"), (_rename_and_edit, "+y"), (_delete, "deleted file mode"),
    (_binary, "Binary files"), (_mode, "new mode 100755"),
], ids=["rename", "rename and rewrite", "deletion", "binary", "mode change"])
def test_a_change_without_plain_lines_can_be_reviewed(tmp_path, change, shown):
    git = _sized_repo(tmp_path, [("old1.py", 900), ("other1.py", 900)])
    git("update-ref", "refs/remotes/origin/main", "feat-x")
    names = change(tmp_path, git)
    (tmp_path / "other1.py").write_text("z\n" * 700)
    git("commit", "-qam", "the change")
    msg = cv.refuse_long_diff(tmp_path, [*names, "other1.py"], "codex")
    groups = _groups(msg)
    assert sorted(sum(groups, [])) == sorted([*names, "other1.py"])
    for g in groups:
        assert cv.refuse_unknown_paths(tmp_path, g) == ""
        assert cv.refuse_long_diff(tmp_path, g, "codex") == ""
    assert shown in cv.gather_diff(tmp_path, names)


def test_a_file_list_git_cannot_give_is_a_refusal(tmp_path, monkeypatch):
    _sized_repo(tmp_path, [("a1.py", 500), ("b1.py", 500)])
    for answer in (None, subprocess.CompletedProcess([], 128, "", "boom")):
        monkeypatch.setattr(cv, "_git", lambda *a, answer=answer: answer)
        assert "could not list" in cv.refuse_long_diff(tmp_path, ["a1.py", "b1.py"], "codex")


@pytest.mark.parametrize("extra,rc", [([], 5), (["--print-only"], 5), (["--mode", "diverge"], 0)],
                         ids=["send", "print only", "diverge shows no diff"])
def test_main_refuses_a_long_diff_before_dispatch(tmp_path, sends, capsys, extra, rc):
    _sized_repo(tmp_path, [("a1.py", 500), ("b1.py", 500)])
    _write_rows(cv.sweep_ledger(tmp_path), [_sweep_row(tmp_path)])
    assert cv.main(["--target", "t", "--repo-root", str(tmp_path), "--model", "fable", *extra,
                    "--paths", "a1.py", "b1.py"]) == rc
    err = capsys.readouterr().err
    assert len(sends) == (0 if rc else 1)
    assert ("--model fable" in err and "--paths a1.py" in err) is bool(rc)


@pytest.mark.parametrize("sent,mode,blocked", [
    ([["tools/a1.py"], ["tools/b1.py"]], "verify", False),
    ([["tools/a1.py"]], "verify", True),
    ([["tools/b1.py"], ["tools/b1.py"]], "verify", True),
    ([["tools/a1.py", "tools/b1.py"]], "diverge", True),
], ids=["both groups", "one group missing", "one group twice", "diverge covers nothing"])
def test_the_groups_of_one_tree_are_one_round_and_clear_the_push(
        tmp_path, monkeypatch, sent, mode, blocked):
    """The real gate and land_branch's real round count, both unchanged."""
    git = _sized_repo(tmp_path, [("tools/a1.py", 500), ("tools/b1.py", 500)])
    for i, group in enumerate(sent):
        report = tmp_path / "output" / f"r{i}.md"
        monkeypatch.setattr(cv.subprocess, "run", _model_only_fake(report, _REAL_RUN))
        assert cv.run(tmp_path, "t", group, "", report, None, False, mode=mode)["status"] == "ok"
    monkeypatch.setattr(cv.subprocess, "run", _REAL_RUN)
    tip = git("rev-parse", "HEAD")
    push = [("tools/a1.py", 494, 0), ("tools/b1.py", 494, 0)]
    verdict = gate.check(tmp_path, push, since=0, tip=tip)
    assert (verdict.qualified, verdict.need_models, verdict.blocked) == (True, 1, blocked)
    rounds = land_branch.review_round_check(None, tmp_path, "feat-x", tip)
    assert (rounds["ok"], rounds["rounds"]) == (True, 1)


# hooks.md 0390b1b15366: a gitignored file has no diff, so the prompt names it and its bytes.
def _ignored_repo(tmp_path):
    _branch_repo(tmp_path)
    (tmp_path / "output" / "sub").mkdir(parents=True)
    (tmp_path / "output" / "new.py").write_bytes(b"the staged copy\n")
    (tmp_path / "output" / "old.py").write_bytes(b"an older copy\n")
    return tmp_path


@pytest.mark.parametrize("paths,named", [
    (["output/new.py"], ["output/new.py"]),
    (["output/new.py", "output/old.py"], ["output/new.py", "output/old.py"]),
    (["a.py", "output/new.py"], ["output/new.py"]),
    (["a.py"], []),
    ([], []),
    (["output/gone.py"], []),
], ids=["one", "two", "beside a tracked file", "tracked only", "none", "not on disk"])
def test_the_prompt_names_each_ignored_file_with_its_hash(tmp_path, capsys, paths, named):
    root = _ignored_repo(tmp_path)
    (root / "a.py").write_text("changed = 1\n")
    assert cv.main(["--target", "t", "--repo-root", str(root), "--print-only",
                    "--paths", *paths]) == 0
    out = capsys.readouterr().out
    assert (cv.IGNORED_HEADER in out) is bool(named)
    listed = re.findall(r"(?m)^  (\S+)  sha256 ([0-9a-f]{64})$", out)
    assert listed == [(n, hashlib.sha256((root / n).read_bytes()).hexdigest()) for n in named]


def test_an_ignored_folder_is_named_without_a_hash(tmp_path):
    root = _ignored_repo(tmp_path)
    p = cv.build_prompt(root, "t", "", root / "r.md", None, paths=["output/sub"])
    assert "  output/sub  (a folder" in p


def test_diverge_mode_does_not_name_ignored_files(tmp_path):
    root = _ignored_repo(tmp_path)
    p = cv.build_prompt(root, "t", "", root / "r.md", None, mode="diverge", paths=["output/new.py"])
    assert "output/new.py" not in p


# fddd3226bbe5: a mutation run in its baseline phase has changed no file yet, so neither the
# backup check nor a clean git status sees it. Its lock does.
@pytest.mark.parametrize("alive", [True, False])
def test_a_live_mutation_run_with_unchanged_files_stops_a_review_and_a_sweep(
        sweeping, monkeypatch, capsys, alive):
    root, _git_ = sweeping
    ran = []
    monkeypatch.setattr(cv, "_mutation_run_alive", lambda r: alive)
    monkeypatch.setattr(cv, "_sweep_pytest", lambda r, tests: ran.append(tests) or
                        {"rc": 1, "seconds": {}})
    msg = cv.refuse_under_active_mutation(root, ["tools/widget.py"])
    assert msg.startswith("REFUSING TO DISPATCH") is alive
    assert _sweep(root) == (cv.SWEEP_RC if alive else 1)
    assert bool(ran) is not alive
    assert cv.sweep_ledger(root).exists() is not alive
    assert ("mutation run" in capsys.readouterr().err) is alive


def test_a_sweep_beside_a_real_held_run_lock_is_refused(sweeping, monkeypatch, tmp_path_factory):
    import fcntl
    import mutation_check as mc
    root, _git_ = sweeping
    lock = tmp_path_factory.mktemp("locks") / "run.lock"
    monkeypatch.setattr(mc, "_run_lock_path", lambda r: lock)
    monkeypatch.setattr(cv, "_sweep_pytest", lambda r, tests: pytest.fail("a test was started"))
    with lock.open("w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        assert _sweep(root) == cv.SWEEP_RC


def test_a_live_run_names_its_backup_even_when_the_source_is_restored(monkeypatch, tmp_path, capsys):
    """Between two mutants the source equals its backup; the backup is still a live run's."""
    import conftest_guard
    monkeypatch.setenv("MUTATION_BACKUP_DIR", str(tmp_path / "store"))
    src = tmp_path / "repo" / "tools" / "x.py"
    src.parent.mkdir(parents=True)
    src.write_text("original\n")
    backup = conftest_guard.backup_path(src)
    backup.parent.mkdir(parents=True)
    backup.write_text("original\n")
    monkeypatch.setattr(cv, "_mutation_run_alive", lambda root: True)
    msg = cv.refuse_under_active_mutation(tmp_path / "repo", ["tools/x.py"])
    assert backup.name in msg and "none yet" not in msg
    assert "stale" not in capsys.readouterr().err


def test_a_prompt_without_ignored_files_has_no_empty_part(tmp_path):
    root = _ignored_repo(tmp_path)
    (root / "a.py").write_text("changed = 1\n")
    p = cv.build_prompt(root, "t", "", root / "r.md", None, paths=["a.py"])
    assert cv.DIFF_HEADER in p and "\n\n\n" not in p
