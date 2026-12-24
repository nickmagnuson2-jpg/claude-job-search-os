"""land_branch's landing records and early refusals (swarm 122226 S3): the push_line_built and
pushed rows, a dirty main checkout, the docs test on the merged tree, and the fetch line."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import land_branch as lb  # noqa: E402
import swarm_events as se  # noqa: E402
from test_land_branch import (  # noqa: E402,F401
    FAKE_SHA, branch, built_chain, by_name, gh_landed, gh_local_main, gh_main_at, held, mp,
    ready_branch, repo, run_mp, sh,
)

REPO = Path(__file__).resolve().parents[2]
DOCS_TEST = "tests/scripts/test_tools_documented.py"


# ---------------------------------------------------------------- push rows
def _events(mp, kind):
    return se.read(mp["root"], kind)


def pushed_at(mp, tip, when, subject="update by push"):
    """git's record that `tip` was pushed at `when` (GIT_COMMITTER_DATE sets the reflog time)."""
    env = {**os.environ, "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
           "GIT_COMMITTER_DATE": when.isoformat(timespec="seconds")}
    subprocess.run(["git", "-C", str(mp["root"]), "update-ref", "--create-reflog", "-m", subject,
                    "refs/remotes/origin/main", tip], check=True, env=env)


def _record_file(mp):
    f = mp["root"] / "data" / "workstreams" / "orchestration.md"
    f.parent.mkdir(parents=True)
    f.write_text("# Orchestration\n")
    return f


def _verify(mp, rep):
    return lb.verify_landed(mp["root"], f"{mp['base']}..{rep['chain_tip']}",
                            gh=gh_landed(rep["chain_tip"], {}))


def test_a_push_line_writes_one_built_row_and_no_shown_row(mp):
    rep = built_chain(mp, shown=False)
    assert rep["push_line"]
    assert _events(mp, "push_line_shown") == []
    (row,) = _events(mp, "push_line_built")
    assert row["line"] == rep["push_line"]
    assert (row["base"], row["tip"]) == (mp["base"], rep["chain_tip"])
    assert row["branches"] == [{"branch": b["branch"], "tip": b["tip"]} for b in rep["built"]]
    at = datetime.fromisoformat(row["at"])
    assert abs(datetime.now(timezone.utc) - at) < timedelta(minutes=5)


@pytest.mark.parametrize("why", ["no suite", "gate blocks", "held"])
def test_no_push_line_writes_no_built_row(mp, monkeypatch, why):
    if why == "held":
        branch(mp, "one", {"one.py": "x = 1\n"})          # no description
    else:
        ready_branch(mp, "one", {"one.py": "x = 1\n"})
    if why == "gate blocks":
        monkeypatch.setattr(lb, "base_gate", lambda *a, **k: {"ok": True, "rc": 0})
        monkeypatch.setenv("LB_PUSH_GATE_RC", "1")
    rep = run_mp(mp, ["one"], want_suite=why != "no suite")
    assert rep["push_line"] is None and rep["refusals"]
    assert _events(mp, "push_line_built") == []


@pytest.mark.parametrize("err", [se.EventError("bad row"), OSError("disk full")])
def test_a_built_row_that_cannot_be_written_means_no_push_line(mp, monkeypatch, err):
    ready_branch(mp, "one", {"one.py": "x = 1\n"})

    def refuse(*a, **k):
        raise err
    monkeypatch.setattr(se, "append", refuse)
    rep = run_mp(mp, ["one"])
    assert not rep["ok"] and rep["push_line"] is None and rep["commands"] == []
    assert rep["refusals"] == [f"no push line: its push_line_built row was not written: {err}"]


def test_refuses_landed_record_without_push_line_shown_row(mp):
    rep = built_chain(mp, shown=False)
    record = _record_file(mp)
    res = _verify(mp, rep)
    assert not res["ok"] and res["landed"] is True
    (problem,) = res["problems"]
    assert f"no push_line_shown row for {rep['chain_tip']}" in problem
    assert "not given out by --hand-over" in problem
    assert "The push itself LANDED" in problem
    assert "## merge-push landed 2 branch(es)" in problem and "Landing verified" in problem
    assert record.read_text() == "# Orchestration\n"
    assert _events(mp, "pushed") == []


@pytest.mark.parametrize("field", ["base", "tip"])
def test_a_shown_row_for_another_range_does_not_count(mp, field):
    rep = built_chain(mp)
    _record_file(mp)
    (row,) = _events(mp, "push_line_shown")
    se.events_path(mp["root"]).write_text(json.dumps({**row, field: FAKE_SHA}) + "\n")
    assert "no push_line_shown row" in _verify(mp, rep)["problems"][0]


def test_verify_landed_writes_the_pushed_row_with_the_wait(mp):
    rep = built_chain(mp)
    record = _record_file(mp)
    p = se.events_path(mp["root"])
    (row,) = _events(mp, "push_line_shown")
    shown = datetime.now(timezone.utc) - timedelta(hours=3)
    first = {**row, "at": shown.isoformat(timespec="seconds")}
    pushed_at(mp, rep["chain_tip"], shown + timedelta(hours=2))
    p.write_text(json.dumps(first) + "\n" + json.dumps(row) + "\n")     # shown twice: the first counts
    assert _verify(mp, rep)["ok"]
    (pushed,) = _events(mp, "pushed")
    assert (pushed["base"], pushed["tip"]) == (mp["base"], rep["chain_tip"])
    assert pushed["branches"] == row["branches"]
    assert pushed["shown_at"] == first["at"]
    assert pushed["wait_s"] == 2 * 3600          # to the push, not to this check
    assert "merge-push landed 2 branch(es)" in record.read_text()


def test_verifying_again_writes_no_second_pushed_row(mp):
    rep = built_chain(mp)
    _record_file(mp)
    _verify(mp, rep)
    _verify(mp, rep)
    assert len(_events(mp, "pushed")) == 1


def test_a_pushed_row_that_cannot_be_written_refuses_the_record(mp, monkeypatch):
    rep = built_chain(mp)
    record = _record_file(mp)

    def refuse(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(se, "append", refuse)
    res = _verify(mp, rep)
    assert not res["ok"] and res["landed"] is True
    assert "the pushed row failed: disk full" in res["problems"][0]
    assert record.read_text() == "# Orchestration\n"


def test_a_single_fast_forward_needs_no_shown_row_and_records_no_wait(mp):
    _, tip = branch(mp, "one", {"one.py": "x = 1\n"})
    _record_file(mp)
    res = lb.verify_landed(mp["root"], f"{mp['base']}..{tip}", gh=gh_landed(tip, {}))
    assert res["ok"], res
    (pushed,) = _events(mp, "pushed")
    assert pushed["branches"] == [{"branch": "one", "tip": tip}]
    assert "shown_at" not in pushed and "wait_s" not in pushed


def test_push_kinds_are_defined_once_and_registered():
    assert set(lb.PUSH_KINDS) == {"push_line_built", "push_line_shown", "pushed"}
    for kind in lb.PUSH_KINDS:
        assert se.KINDS[kind] is lb.PUSH_KINDS[kind]
        assert f'"{kind}": {{' not in (REPO / "tools" / "swarm_events.py").read_text()


# ---------------------------------------------------------------- dirty main checkout
def _suites_must_not_start(monkeypatch):
    monkeypatch.setattr(lb, "start_branch_suites",
                        lambda *a, **k: pytest.fail("a suite started"))


def _dirty_modified(root):
    (root / "shared.json").write_text('{\n  "a": 9\n}\n')


def _dirty_staged(root):
    _dirty_modified(root)
    sh(root, "add", "shared.json")


def _dirty_deleted(root):
    (root / "shared.json").unlink()


def _untracked_foo_dir(root):
    (root / "foo" / "sub").mkdir(parents=True)
    (root / "foo" / "sub" / "mine.txt").write_text("mine\n")


# (id, what is dirty in the main checkout, the branch's files, the named file)
BLOCKED = [
    ("modified", _dirty_modified, {"shared.json": '{\n  "a": 2\n}\n'}, "shared.json"),
    ("staged", _dirty_staged, {"shared.json": '{\n  "a": 2\n}\n'}, "shared.json"),
    ("deleted", _dirty_deleted, {"shared.json": '{\n  "a": 2\n}\n'}, "shared.json"),
    ("untracked, added by the branch", lambda r: (r / "new file.py").write_text("mine\n"),
     {"new file.py": "x = 1\n"}, "new file.py"),
    ("untracked file where the branch adds a directory",
     lambda r: (r / "foo").write_text("mine\n"), {"foo/bar.py": "x = 1\n"}, "foo"),
    ("untracked directory where the branch adds a file", _untracked_foo_dir,
     {"foo": "x\n"}, "foo/sub/mine.txt"),
]


@pytest.mark.parametrize("dirt,files,name", [b[1:] for b in BLOCKED], ids=[b[0] for b in BLOCKED])
def test_a_dirty_file_the_landing_changes_is_refused_before_any_suite(mp, monkeypatch, dirt,
                                                                     files, name):
    _suites_must_not_start(monkeypatch)
    ready_branch(mp, "other", {"other.py": "y = 1\n"})
    ready_branch(mp, "one", files)
    dirt(mp["root"])
    rep = run_mp(mp, ["other", "one"])
    (refusal,) = rep["refusals"]
    assert refusal.startswith("the main checkout has uncommitted changes to files this landing "
                              "changes") and f": {name}. Commit or move them" in refusal
    assert rep["push_line"] is None and rep["built"] == []


def test_a_file_the_branch_deletes_or_renames_counts(mp, monkeypatch):
    _suites_must_not_start(monkeypatch)
    wt, _ = ready_branch(mp, "one", {"one.py": "x = 1\n"})
    sh(wt, "mv", "shared.json", "renamed.json")
    sh(wt, "commit", "-qm", "rename")
    _dirty_modified(mp["root"])
    assert ": shared.json. " in run_mp(mp, ["one"])["refusals"][0]


def test_dirt_the_landing_does_not_change_is_allowed(mp):
    ready_branch(mp, "one", {"one.py": "x = 1\n", "foo/bar.py": "x = 1\n"})
    _dirty_modified(mp["root"])
    (mp["root"] / "foo").mkdir()
    for name in ("notes.txt", "foo/other.txt", "foo.txt", "foo-bar", "one"):
        (mp["root"] / name).write_text("mine\n")
    rep = run_mp(mp, ["one"])
    assert rep["ok"], rep["refusals"]


def test_a_dirty_file_main_itself_changed_on_github_counts(mp):
    """The main checkout is behind GitHub main: the fast-forward also brings those commits."""
    root = mp["root"]
    old = mp["base"]
    _, newer = branch(mp, "landed", {"shared.json": '{\n  "a": 2\n}\n'})
    _, tip = branch(mp, "one", {"one.py": "x = 1\n"})
    _dirty_modified(root)
    assert lb.ff_blockers(root, old, [tip]) == ([], None)
    assert lb.ff_blockers(root, newer, [tip]) == (["shared.json"], None)


def test_a_dirty_file_main_changed_after_the_branch_was_cut_is_allowed(mp):
    """The main checkout already has main's later commit, so the landing leaves that file alone."""
    root = mp["root"]
    _, tip = branch(mp, "one", {"one.py": "x = 1\n"})
    (root / "shared.json").write_text('{\n  "a": 5\n}\n')
    sh(root, "commit", "-qam", "main moved")
    _dirty_modified(root)
    assert lb.ff_blockers(root, sh(root, "rev-parse", "HEAD"), [tip]) == ([], None)


def test_main_not_checked_out_there_has_no_blockers(mp):
    _, tip = branch(mp, "one", {"shared.json": '{\n  "a": 2\n}\n'})
    _dirty_modified(mp["root"])
    assert lb.ff_blockers(mp["root"], mp["base"], [tip]) == (["shared.json"], None)
    sh(mp["root"], "checkout", "-q", "-b", "elsewhere")
    assert lb.ff_blockers(mp["root"], mp["base"], [tip]) == ([], None)


@pytest.mark.parametrize("verb", ["status", "diff"])
def test_an_unreadable_git_answer_refuses(mp, monkeypatch, verb):
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    real = lb.git

    def broken(args, cwd):
        if verb in args[:2] and Path(cwd) == mp["root"] and "-z" in args:
            return 128, "", "fatal: broken"
        return real(args, cwd)
    monkeypatch.setattr(lb, "git", broken)
    (refusal,) = run_mp(mp, ["one"])["refusals"]
    assert refusal.startswith("could not check the main checkout for uncommitted changes")
    assert "fatal: broken" in refusal


# ---------------------------------------------------------------- the docs test
@pytest.fixture
def docs(mp):
    """mp, whose main holds the real docs test and enough documented tools to satisfy it."""
    root = mp["root"]
    (root / DOCS_TEST).parent.mkdir(parents=True)
    shutil.copyfile(REPO / DOCS_TEST, root / DOCS_TEST)
    names = [p.name for p in (root / "tools").glob("*.py")]
    for i in range(101):
        (root / "tools" / f"filler{i}.py").write_text("")
        names.append(f"filler{i}.py")
    (root / "docs").mkdir()
    (root / "docs" / "tools-reference.md").write_text("".join(f"`{n}`\n" for n in names))
    (root / "docs" / "hooks.md").write_text("hooks\n")
    (root / "tests" / "scripts" / "tools_doc_allowlist.json").write_text("{}\n")
    sh(root, "add", "-A")
    sh(root, "commit", "-qm", "docs")
    mp["base"] = sh(root, "rev-parse", "HEAD")
    sh(root, "update-ref", "refs/remotes/origin/main", mp["base"])
    return mp


def _docs_plus(docs, line):
    return (docs["root"] / "docs" / "tools-reference.md").read_text() + line


def test_an_undocumented_tool_holds_the_branch_before_any_suite(docs, monkeypatch):
    started = []
    monkeypatch.setattr(lb, "start_branch_suites",
                        lambda main, tool, base, todo, *a, **k: started.extend(todo) or {})
    # A tools/ change also needs a mutation record; that step has its own tests.
    monkeypatch.setattr(lb, "mutation_record_check", lambda *a, **k: {"problems": [], "notes": []})
    ready_branch(docs, "bad", {"tools/brand_new.py": "x = 1\n"})
    ready_branch(docs, "good", {"tools/other_new.py": "x = 1\n",
                                "docs/tools-reference.md": _docs_plus(docs, "`other_new.py`\n")})
    rep = run_mp(docs, ["bad", "good"])
    (reason,) = held(rep)["bad"]
    assert reason.startswith(f"{DOCS_TEST} fails on the merged tree: ")
    assert "brand_new.py: named in neither" in reason
    assert started == ["good"]
    assert rep["ok"] and [b["branch"] for b in rep["built"]] == ["good"]


def test_check_mode_runs_the_docs_test_and_leaves_no_worktree(docs):
    branch(docs, "bad", {"tools/brand_new.py": "x = 1\n"})
    r = by_name(lb.check(docs["root"], ["bad"], gh=gh_local_main(docs)))["bad"]
    assert not r["ready"] and r["steps"]["docs_test"]["ok"] is False
    assert "docs-test." not in sh(docs["root"], "worktree", "list")


def test_the_merged_tree_is_judged_not_the_branch_tip(docs):
    """main documents the tool after the branch was cut: the merge passes."""
    root = docs["root"]
    branch(docs, "one", {"tools/brand_new.py": "x = 1\n"})
    (root / "docs" / "hooks.md").write_text("hooks\n`brand_new.py`\n")
    (root / "tests" / "scripts" / "tools_doc_allowlist.json").write_text("{}\n")
    sh(root, "commit", "-qam", "doc line")
    docs["base"] = sh(root, "rev-parse", "HEAD")
    sh(root, "update-ref", "refs/remotes/origin/main", docs["base"])
    r = by_name(lb.check(root, ["one"], gh=gh_local_main(docs)))["one"]
    assert r["steps"]["docs_test"] == {"ok": True}, r["refusals"]


HOSTILE = "import pathlib\npathlib.Path({!r}).write_text('ran')\n"


@pytest.mark.parametrize("rel", ["tests/conftest.py", "conftest.py", "tests/scripts/conftest.py",
                                 DOCS_TEST, "json.py", "tests/scripts/json.py",
                                 "tests/scripts/pytest.py", "tests/__init__.py",
                                 "tests/scripts/__init__.py", "__init__.py"])
def test_no_branch_code_runs(docs, tmp_path, rel):
    """The branch cannot judge itself: its conftest, its docs test and its shadow modules are
    not executed, and its undocumented tool is still found."""
    ran = tmp_path / "ran"
    branch(docs, "bad", {rel: HOSTILE.format(str(ran)), "tools/brand_new.py": "x = 1\n"})
    r = by_name(lb.check(docs["root"], ["bad"], gh=gh_local_main(docs)))["bad"]
    assert not ran.exists()
    assert any("brand_new.py: named in neither" in x for x in r["refusals"])


def test_a_branch_that_makes_the_docs_test_a_symlink_changes_nothing_outside(docs, tmp_path):
    """The copy of main's test is not written through the link."""
    victim = tmp_path / "victim.txt"
    victim.write_text("mine\n")
    wt, _ = branch(docs, "bad", {"tools/brand_new.py": "x = 1\n"})
    (Path(wt) / DOCS_TEST).unlink()
    (Path(wt) / DOCS_TEST).symlink_to(victim)
    sh(wt, "commit", "-qam", "link")
    r = by_name(lb.check(docs["root"], ["bad"], gh=gh_local_main(docs)))["bad"]
    assert any("brand_new.py: named in neither" in x for x in r["refusals"])
    assert victim.read_text() == "mine\n"


def test_a_branch_ini_file_cannot_deselect_the_test(docs):
    branch(docs, "bad", {"pytest.ini": "[pytest]\naddopts = -k nothing\n",
                         "tools/brand_new.py": "x = 1\n"})
    r = by_name(lb.check(docs["root"], ["bad"], gh=gh_local_main(docs)))["bad"]
    assert any("brand_new.py: named in neither" in x for x in r["refusals"])


def test_the_docs_test_is_skipped_only_without_a_test_or_a_merge(docs, tmp_path):
    root = docs["root"]
    skipped = {"ok": True, "skipped": True}
    assert lb.docs_test_check(None, root, docs["base"]) == skipped
    assert lb.docs_test_check(root, root, None) == skipped
    assert lb.docs_test_check(tmp_path / "bare", root, docs["base"]) == skipped
    assert lb.docs_test_check(root, root, docs["base"]) == {"ok": True}


def test_a_docs_test_that_cannot_run_is_a_refusal(docs, monkeypatch):
    root = docs["root"]
    bad = lb.docs_test_check(root, root, FAKE_SHA)
    assert bad["ok"] is False and "could not run on the merged tree" in bad["problem"]

    def boom(*a, **k):
        raise subprocess.TimeoutExpired("pytest", 1)
    real = subprocess.run
    monkeypatch.setattr(subprocess, "run",
                        lambda cmd, *a, **k: boom() if "pytest" in cmd else real(cmd, *a, **k))
    bad = lb.docs_test_check(root, root, docs["base"])
    assert bad["ok"] is False and "could not run on the merged tree" in bad["problem"]


# ---------------------------------------------------------------- the fetch line
def test_the_fetch_line_goes_through_render_command(mp, monkeypatch):
    """A checkout path with a space or a command substitution is quoted in the printed line."""
    calls = []
    real = lb.render_command
    monkeypatch.setattr(lb, "render_command", lambda parts: calls.append(list(parts)) or real(parts))
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    side = sh(mp["root"], "commit-tree", f"{mp['base']}^{{tree}}", "-p", mp["base"], "-m", "s")
    tree = sh(mp["root"], "rev-parse", f"{mp['base']}^{{tree}}")
    rep = run_mp(mp, ["one"], gh=gh_main_at(FAKE_SHA, [mp["base"], side], tree))
    (parts,) = [c for c in calls if "fetch" in c]
    assert mp["root"] in parts
    assert rep["fetch_command"] == "! " + real(parts)
