"""mutation_check: review before mutation (RULING Q364 b), started_at in the run JSON, and no
whole-file scope for a helper that changed only in docstrings or comments.

mutation_check refuses to mutate itself, so its changes are measured by mutation_self.py and
by hand mutations recorded with design_checklist.py mutation-record.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "tools" / "mutation_check.py"
sys.path.insert(0, str(ROOT / "tools"))
import check_review_in_progress as crp  # noqa: E402
import mutation_check as mc  # noqa: E402

BRANCH = "feat-order"
LEDGER = Path("tools") / ".cross-model-ledger.jsonl"


@pytest.fixture(autouse=True)
def _no_ambient_run():
    with pytest.MonkeyPatch.context() as mp:
        for name in (mc.SWEEP_ENV, mc.IN_WORKTREE_CHILD_ENV, "CLAUDECODE"):
            mp.delenv(name, raising=False)
        yield


def _git(root: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(
        ["git", "-c", "user.email=t@example.com", "-c", "user.name=t", *args],
        cwd=root, env=env, check=True, capture_output=True, text=True).stdout.strip()


def _commit(root: Path, message: str) -> None:
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", message)


SUBJECT = "def double(n):\n    if n > 100:\n        return -1\n    return n * 2\n"
TESTS = ("import sys; sys.path.insert(0, r'{tools}')\n"
         "from subject import double\n"
         "def test_double(): assert double(3) == 6\n"
         "def test_cap(): assert double(101) == -1\n"
         "def test_edge(): assert double(100) == 200\n")


@pytest.fixture
def repo(tmp_path):
    """main (= origin/main) plus one unlanded commit on BRANCH, and an empty ledger."""
    root = tmp_path / "r"
    (root / "tools").mkdir(parents=True)
    (root / "tests" / "scripts").mkdir(parents=True)
    (root / ".gitignore").write_text("tools/.cross-model-ledger.jsonl\n.mutation-cache/\n"
                                     "__pycache__/\n.pytest_cache/\n")
    (root / "tools" / "subject.py").write_text(SUBJECT.replace("100", "50"))
    (root / "tests" / "scripts" / "test_subject.py").write_text(
        TESTS.format(tools=root / "tools"))
    _git(root, "init", "-q", "-b", "main")
    _commit(root, "base")
    _git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    _git(root, "checkout", "-qb", BRANCH)
    (root / "tools" / "subject.py").write_text(SUBJECT)
    _commit(root, "change")
    (root / LEDGER).write_text("")
    return root


def _review(root: Path, family: str = "openai", ledger_root: Path | None = None, **over) -> None:
    row = {"recorded": "2026-12-22T00:00:00+00:00", "target": "t", "report": "r.md",
           "paths": ["tools/subject.py"], "findings": [], "waived": False,
           "model": {"openai": "codex", "xai": "grok"}[family], "family": family,
           "rc": 0, "verified": True, "tree": _git(root, "rev-parse", "HEAD^{tree}"),
           "branch": BRANCH, "head": _git(root, "rev-parse", "HEAD"), **over}
    with open((ledger_root or root) / LEDGER, "a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")


def _run(root: Path, *flags: str) -> tuple[int, dict]:
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("GIT_", "MUTATION_"))}
    env.update(PYTHONIOENCODING="utf-8", MUTATION_REPO_ROOT=str(root),
               MUTATION_BACKUP_DIR=str(root.parent / "backups"))
    p = subprocess.run([sys.executable, str(TOOL), "tools/subject.py", "--json", *flags],
                       cwd=root, env=env, capture_output=True, text=True)
    assert p.stdout.strip(), p.stderr
    return p.returncode, json.loads(p.stdout)


# ---------------------------------------------------------------- the order refusal
def test_refuses_full_run_before_review_round(repo):
    before = (repo / "tools" / "subject.py").read_bytes()
    rc, out = _run(repo)
    assert rc == 1 and out["code"] == "review_round_required", out
    assert (repo / "tools" / "subject.py").read_bytes() == before
    assert not (repo.parent / "backups").exists()


def test_runs_after_the_review_round_and_records_started_at(repo):
    _review(repo)
    t0 = datetime.now().astimezone().replace(microsecond=0)
    rc, out = _run(repo)
    assert rc == 0 and out["status"] == "ok", out
    started = datetime.fromisoformat(out["started_at"])
    assert started.tzinfo is not None
    assert t0 <= started <= datetime.now().astimezone()


def _refusal(root: Path, monkeypatch, **over):
    monkeypatch.setattr(mc, "REPO_ROOT", root)
    args = SimpleNamespace(**{"target": "tools/subject.py", "tests": None, "list": False,
                              "isolation_only": False, "changed_lines_only": False,
                              "whole_file": False, **over})
    return mc.review_order_refusal(args, root)


def _amend_after_review(root):
    _review(root)
    (root / "tools" / "subject.py").write_text(SUBJECT + "\n\nX = 1\n")
    _commit(root, "unreviewed")


def _dirty_target(root):
    _review(root)
    (root / "tools" / "subject.py").write_text(SUBJECT + "\n\nX = 1\n")


def _dirty_test(root):
    _review(root)
    t = root / "tests" / "scripts" / "test_subject.py"
    t.write_text(t.read_text() + "\n")


def _dirty_elsewhere(root):
    _review(root)
    (root / "notes.txt").write_text("x\n")


def _tier2(root, *families):
    """A framework doc in the diff raises the push gate's requirement to two families."""
    (root / "framework").mkdir()
    (root / "framework" / "x.md").write_text("x\n")
    _commit(root, "doc")
    for fam in families:
        _review(root, fam)


def _landed(root):
    _git(root, "update-ref", "refs/remotes/origin/main", "HEAD")


def _no_remote_ref(root):
    _git(root, "update-ref", "-d", "refs/remotes/origin/main")


def _no_main_at_all(root):
    _no_remote_ref(root)
    _git(root, "branch", "-D", "main")


def _landed_locally(root):
    """Local main holds HEAD; origin/main is stale until the next push or fetch."""
    _git(root, "branch", "-f", "main", "HEAD")


ORDER = [
    # (name, setup, refused)
    ("no row", lambda r: None, True),
    ("reviewed tip", _review, False),
    ("a commit after the review", _amend_after_review, True),
    ("a failed review run", lambda r: _review(r, verified=False), True),
    ("a waiver", lambda r: _review(r, waived=True), True),
    ("a row with no tree", lambda r: _review(r, tree=None), True),
    ("uncommitted target", _dirty_target, True),
    ("uncommitted mapped test", _dirty_test, True),
    ("uncommitted unrelated file", _dirty_elsewhere, False),
    ("two families needed, one done", lambda r: _tier2(r, "openai"), True),
    ("two families needed, both done", lambda r: _tier2(r, "openai", "xai"), False),
    ("two families needed, one twice", lambda r: _tier2(r, "openai", "openai"), True),
    ("landed work", _landed, False),
    ("landed on local main, origin/main stale", _landed_locally, False),
    ("no ledger in this checkout", lambda r: (r / LEDGER).unlink(), False),
    ("no origin/main, local main used", _no_remote_ref, True),
    ("no main ref to compare with", _no_main_at_all, True),
]


@pytest.mark.parametrize("name,setup,refused", ORDER, ids=[c[0] for c in ORDER])
def test_order_table(repo, monkeypatch, name, setup, refused):
    setup(repo)
    got = _refusal(repo, monkeypatch)
    assert (got is not None) == refused, got
    if refused:
        assert got["code"] == "review_round_required" and got["message"]


def _reviewed_as_landed_work(root):
    """A verified row with HEAD's tree that names another branch and a commit on main."""
    _review(root, branch="other-work", head=_git(root, "rev-parse", "main"))


def _reviewed_without_a_main_ref(root):
    _review(root)
    _git(root, "update-ref", "-d", "refs/remotes/origin/main")
    _git(root, "branch", "-D", "main")


WHY = [
    ("no row", lambda r: None, "no review round covers the tree"),
    ("this tree, reviewed as other work", _reviewed_as_landed_work,
     "no review round covers the tree"),
    ("one family of two", lambda r: _tier2(r, "openai"), "is not complete"),
    ("no main ref, reviewed tip", _reviewed_without_a_main_ref, "neither origin/main nor main"),
    ("uncommitted target", _dirty_target, "uncommitted changes"),
]


@pytest.mark.parametrize("name,setup,why", WHY, ids=[c[0] for c in WHY])
def test_each_refusal_names_its_own_reason(repo, monkeypatch, name, setup, why):
    setup(repo)
    got = _refusal(repo, monkeypatch)
    assert got is not None and why in got["message"], got


@pytest.mark.parametrize("setup,refused", [(_dirty_target, True), (_dirty_test, True),
                                           (_review, False)],
                         ids=["target edited", "inside test edited", "clean"])
def test_a_test_path_outside_the_repo_does_not_empty_the_check(repo, tmp_path, monkeypatch,
                                                               setup, refused):
    outside = tmp_path / "test_outside.py"
    outside.write_text("def test_x(): pass\n")
    setup(repo)
    got = _refusal(repo, monkeypatch,
                   tests=[str(outside), "tests/scripts/test_subject.py"])
    assert (got is not None) == refused, got
    if refused:
        assert "uncommitted changes" in got["message"]


def test_only_the_order_check_may_leave_out_a_test_path_outside_the_repo(tmp_path):
    args = SimpleNamespace(target="tools/subject.py", tests=[str(tmp_path / "test_outside.py")])
    with pytest.raises(ValueError):
        mc.run_inputs(args)
    assert mc.run_inputs(args, skip_outside=True) == {"tools/subject.py"}


EXEMPT = [("--list", {"list": True}), ("--isolation-only", {"isolation_only": True}),
          ("--changed-lines-only", {"changed_lines_only": True})]


@pytest.mark.parametrize("name,flags", EXEMPT, ids=[c[0] for c in EXEMPT])
def test_runs_that_are_not_full_runs_are_not_refused(repo, monkeypatch, name, flags):
    assert _refusal(repo, monkeypatch) is not None
    assert _refusal(repo, monkeypatch, **flags) is None


def test_whole_file_is_refused_and_the_sweep_is_not(repo, monkeypatch):
    assert _refusal(repo, monkeypatch, whole_file=True) is not None
    monkeypatch.setenv(mc.SWEEP_ENV, "1")
    assert _refusal(repo, monkeypatch) is None


def test_a_linked_worktree_reads_the_main_checkouts_ledger(repo, tmp_path, monkeypatch):
    wt = tmp_path / "wt"
    _git(repo, "checkout", "-q", "main")
    _git(repo, "worktree", "add", "-q", str(wt), BRANCH)
    assert _refusal(wt, monkeypatch) is not None
    _review(wt, ledger_root=repo)
    assert _refusal(wt, monkeypatch) is None


def test_the_order_is_checked_before_the_worktree_dispatch(repo, monkeypatch, capsys):
    monkeypatch.setattr(mc, "REPO_ROOT", repo)
    monkeypatch.setattr(mc, "run_in_worktree", lambda *a, **k: pytest.fail("dispatched"))
    monkeypatch.setattr(sys, "argv", ["mutation_check.py", "tools/subject.py", "--in-worktree"])
    assert mc.main() == 1
    assert json.loads(capsys.readouterr().out)["code"] == "review_round_required"


def test_a_reviewed_tip_is_dispatched_and_its_exit_code_returned(repo, monkeypatch):
    _review(repo)
    monkeypatch.setattr(mc, "REPO_ROOT", repo)
    monkeypatch.setattr(mc, "run_in_worktree", lambda *a, **k: 7)
    monkeypatch.setattr(sys, "argv", ["mutation_check.py", "tools/subject.py", "--in-worktree"])
    assert mc.main() == 7


@pytest.mark.parametrize("flags", [[], ["--in-worktree"]], ids=["in place", "in a worktree"])
@pytest.mark.parametrize("reviewed", [False, True], ids=["unreviewed", "reviewed"])
@pytest.mark.parametrize("target,code", [
    ("tools/subject.py", "self_mutation_refused"), ("../outside.py", "target_outside_repo")])
def test_a_target_never_mutated_keeps_its_own_refusal(repo, monkeypatch, capsys, target, code,
                                                      reviewed, flags):
    if reviewed:
        _review(repo)
    monkeypatch.setattr(mc, "run_in_worktree", lambda *a, **k: pytest.fail("dispatched"))
    (repo.parent / "outside.py").write_text("x = 1\n")
    monkeypatch.setattr(mc, "REPO_ROOT", repo)
    monkeypatch.setattr(mc, "SELF", (repo / "tools" / "subject.py").resolve())
    monkeypatch.setattr(sys, "argv", ["mutation_check.py", target, *flags])
    assert mc.main() == 1
    assert json.loads(capsys.readouterr().out)["code"] == code


def test_a_missing_target_is_refused_before_the_dispatch(repo, monkeypatch, capsys):
    monkeypatch.setattr(mc, "REPO_ROOT", repo)
    monkeypatch.setattr(mc, "run_in_worktree", lambda *a, **k: pytest.fail("dispatched"))
    monkeypatch.setattr(sys, "argv", ["mutation_check.py", "tools/gone.py", "--in-worktree"])
    assert mc.main() == 1
    assert "no such file" in json.loads(capsys.readouterr().out)["message"]


def test_an_isolation_only_run_of_this_tool_is_dispatched(repo, monkeypatch):
    """--isolation-only writes no mutant, so mutation_check.py itself is a target then."""
    monkeypatch.setattr(mc, "REPO_ROOT", repo)
    monkeypatch.setattr(mc, "SELF", (repo / "tools" / "subject.py").resolve())
    monkeypatch.setattr(mc, "run_in_worktree", lambda *a, **k: 7)
    monkeypatch.setattr(sys, "argv", ["mutation_check.py", "tools/subject.py", "--in-worktree",
                                      "--isolation-only"])
    assert mc.main() == 7


def test_the_worktree_child_is_not_asked_again(repo, monkeypatch):
    monkeypatch.setenv(mc.IN_WORKTREE_CHILD_ENV, str(repo))
    assert _refusal(repo, monkeypatch) is None


@pytest.mark.parametrize("module", ["cross_model_gate", "review_rounds"])
def test_a_checkout_without_the_gate_is_not_refused(repo, monkeypatch, module):
    monkeypatch.setitem(sys.modules, module, None)      # import raises ModuleNotFoundError
    assert _refusal(repo, monkeypatch) is None


def test_a_gate_that_cannot_load_its_own_imports_is_an_error(repo, monkeypatch):
    monkeypatch.delitem(sys.modules, "review_rounds", raising=False)
    monkeypatch.setitem(sys.modules, "decision_write", None)
    with pytest.raises(ModuleNotFoundError):
        _refusal(repo, monkeypatch)


# ---------------------------------------------------------------- text-only helper changes
HELPER = '"""Module doc."""\n# a comment\nLIMIT = 3\n\n\n' \
         'def f(x):\n    """Doc of f."""\n    return x + LIMIT\n\n\n' \
         'class C:\n    """Doc of C."""\n\n    async def g(self):\n        """Doc of g."""\n'

HELPERS = [
    # (name, new helper source or None for deleted, extra test line, widens)
    ("module docstring", HELPER.replace("Module doc.", "New."), "", False),
    ("function docstring", HELPER.replace("Doc of f.", "New."), "", False),
    ("class docstring", HELPER.replace("Doc of C.", "New."), "", False),
    ("async docstring", HELPER.replace("Doc of g.", "New."), "", False),
    ("comment", HELPER.replace("# a comment", "# another\n# and more"), "", False),
    ("docstring removed", HELPER.replace('    """Doc of f."""\n', ""), "", False),
    ("blank lines", HELPER.replace("LIMIT = 3\n", "LIMIT = 3\n\n"), "", False),
    ("constant", HELPER.replace("LIMIT = 3", "LIMIT = 4"), "", True),
    ("function body", HELPER.replace("x + LIMIT", "x - LIMIT"), "", True),
    ("docstring and code", HELPER.replace("Doc of f.", "New.").replace("= 3", "= 4"), "", True),
    ("a string that is not a docstring", HELPER + '\n\nNAME = "a"\n', "", True),
    ("does not parse", HELPER + "\ndef (\n", "", True),
    ("deleted", None, "", True),
]


# Ways a mapped test can reach a helper's docstrings, comments or source.
READERS = [
    ("__doc__", "assert helper_mod.f.__doc__"),
    ("getdoc", "import inspect; assert inspect.getdoc(helper_mod.f)"),
    ("getsource", "import inspect; assert inspect.getsource(helper_mod)"),
    ("getsourcelines", "import inspect; assert inspect.getsourcelines(helper_mod.f)"),
    ("getcomments", "import inspect; inspect.getcomments(helper_mod.f)"),
    ("getfile", "import inspect; assert open(inspect.getfile(helper_mod)).read()"),
    ("module __file__", "from pathlib import Path; assert Path(helper_mod.__file__).read_text()"),
    ("getattr __file__", "assert open(getattr(helper_mod, '__file__')).read()"),
    ("__spec__", "assert open(helper_mod.__spec__.origin).read()"),
    ("find_spec", "import importlib.util as u; assert u.find_spec('helper_mod')"),
    ("co_filename", "assert open(helper_mod.f.__code__.co_filename).read()"),
    ("linecache", "import linecache as c; c.getlines(c.__name__)"),
    ("the file by name", "from pathlib import Path; "
     "assert (Path(r'{tools}') / 'helper_mod.py').read_text()"),
    ("the stem and a suffix", "from pathlib import Path; "
     "assert all((Path(r'{tools}') / (n + '.py')).read_text() for n in ['helper_mod'])"),
    ("glob", "from pathlib import Path; "
     "assert [p.read_text() for p in Path(r'{tools}').glob('*.py')]"),
    ("iterdir", "from pathlib import Path; assert list(Path(r'{tools}').iterdir())"),
    ("os.listdir", "import os; assert os.listdir(r'{tools}')"),
    ("git ls-files", "cmd = ['git', 'ls-files']; assert cmd"),
    ("--help", "cmd = ['--help']; assert cmd"),
]


@pytest.mark.parametrize("name,new,extra,widens", HELPERS, ids=[c[0] for c in HELPERS])
def test_helper_change_table(repo, name, new, extra, widens):
    helper = repo / "tools" / "helper_mod.py"
    helper.write_text(HELPER)
    t = repo / "tests" / "scripts" / "test_subject.py"
    t.write_text(t.read_text() + "import helper_mod\n" + extra)
    _commit(repo, "helper")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    helper.unlink() if new is None else helper.write_text(new)
    args = SimpleNamespace(whole_file=False, base=None, changed_lines_only=False)
    s = mc.resolve_scope(args, repo / "tools" / "subject.py", repo, [t])
    if widens:
        assert s["mode"] == "whole_file" and "imported helper changed" in s["reason"], s
    else:
        assert s["mode"] == "diff", s
        assert s["helpers_text_only"] == ["tools/helper_mod.py"], s
        assert not s.get("pending_tests"), s


@pytest.mark.parametrize("name,line", READERS, ids=[c[0] for c in READERS])
def test_a_test_that_can_read_the_helper_text_adds_its_lines(repo, name, line):
    helper = repo / "tools" / "helper_mod.py"
    helper.write_text(HELPER)
    t = repo / "tests" / "scripts" / "test_subject.py"
    reader = repo / "tests" / "scripts" / "test_reader.py"
    t.write_text(t.read_text() + "import helper_mod\n")
    reader.write_text("import helper_mod\ndef test_text(): "
                      + line.replace("{tools}", str(repo / "tools")) + "\n")
    _commit(repo, "helper")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    helper.write_text(HELPER.replace("# a comment", "# another"))
    args = SimpleNamespace(whole_file=False, base=None, changed_lines_only=False)
    s = mc.resolve_scope(args, repo / "tools" / "subject.py", repo, [t, reader])
    assert s["mode"] == "diff" and s["helpers_text_only"] == ["tools/helper_mod.py"], s
    assert s["pending_tests"] == ["tests/scripts/test_reader.py"], s
    assert s["pending_test_names"] == {"tests/scripts/test_reader.py": None}, s
    args.changed_lines_only = True
    s = mc.resolve_scope(args, repo / "tools" / "subject.py", repo, [t, reader])
    assert any("test_reader.py" in w for w in s["widen_skipped"]), s


@pytest.mark.parametrize("line,reads", [
    ("d.glob('*.tmp')", False), ('d.rglob(f"{x}.v*.json")', False), ("ast.walk(tree)", False),
    ("d.glob('*.py')", True), ("d.glob('*')", True), ("d.rglob(pat)", True),
    ("Path(__file__).parent", False), ("helper_modx.py", False), ("import helper_mod", False),
    ("os.walk(d)", True), ("('git', 'grep', 'x')", True)])
def test_what_counts_as_reading_a_helper(line, reads):
    assert mc._may_read_text(line, "helper_mod") is reads


def _scope_after_a_comment_edit(repo, tests):
    helper = repo / "tools" / "helper_mod.py"
    helper.write_text(HELPER.replace("# a comment", "# another"))
    args = SimpleNamespace(whole_file=False, base=None, changed_lines_only=False)
    return mc.resolve_scope(args, repo / "tools" / "subject.py", repo, tests)


def test_a_new_test_file_that_reads_the_text_is_listed_once(repo):
    (repo / "tools" / "helper_mod.py").write_text(HELPER)
    _commit(repo, "helper")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    reader = repo / "tests" / "scripts" / "test_reader.py"
    reader.write_text("import helper_mod\ndef test_text(): assert helper_mod.__doc__\n")
    s = _scope_after_a_comment_edit(repo, [reader])
    assert s["pending_tests"] == ["tests/scripts/test_reader.py"], s


def test_a_text_reader_outside_the_repo_is_not_listed(repo):
    (repo / "tools" / "helper_mod.py").write_text(HELPER)
    _commit(repo, "helper")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    outside = repo.parent / "test_outside.py"
    outside.write_text("import helper_mod\ndef test_text(): assert helper_mod.__doc__\n")
    s = _scope_after_a_comment_edit(repo, [outside])
    assert s["helpers_text_only"] == ["tools/helper_mod.py"] and not s.get("pending_tests"), s


def test_a_diff_with_no_helper_change_has_no_text_only_key(repo):
    args = SimpleNamespace(whole_file=False, base=None, changed_lines_only=False)
    s = mc.resolve_scope(args, repo / "tools" / "subject.py", repo,
                         [repo / "tests" / "scripts" / "test_subject.py"])
    assert s["mode"] == "diff" and "helpers_text_only" not in s, s
    assert "helpers_text_only" not in s["reason"]


def test_the_lines_a_text_reader_executes_are_measured(repo):
    """The committed target has no diff, so every mutant in scope comes from the reader."""
    helper = repo / "tools" / "helper_mod.py"
    helper.write_text(HELPER)
    (repo / "tests" / "scripts" / "test_reader.py").write_text(
        f"import sys; sys.path.insert(0, r'{repo / 'tools'}')\n"
        "import helper_mod\nfrom subject import double\n"
        "def test_text(): assert open(helper_mod.__file__).read() and double(101) == -1\n")
    _commit(repo, "helper")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    helper.write_text(HELPER.replace("# a comment", "# another"))
    _commit(repo, "comment")
    _review(repo)
    rc, out = _run(repo)
    assert out["scope"]["mode"] == "diff", out
    assert {2, 3} <= set(out["scope"]["test_lines"]) and 4 not in out["scope"]["test_lines"], out
    assert out["scope"]["mutants_in_scope"] > 0


def test_the_run_json_lists_a_text_only_helper(repo):
    helper = repo / "tools" / "helper_mod.py"
    helper.write_text(HELPER)
    t = repo / "tests" / "scripts" / "test_subject.py"
    t.write_text(t.read_text() + "import helper_mod\n")
    _commit(repo, "helper")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    helper.write_text(HELPER.replace("Doc of f.", "New."))
    _commit(repo, "doc")
    rc, out = _run(repo, "--list")
    assert rc == 0 and out["scope"]["mode"] == "diff", out
    assert out["scope"]["helpers_text_only"] == ["tools/helper_mod.py"]


# ---------------------------------------------------------------- a live review or sweep
# Two shapes of a running reviewer, as ps lists them.
REVIEW = ["python3", "tools/codex_verify.py", "--model", "codex", "--target", "t"]
SWEEP = ["/usr/bin/python3", "/x/tools/codex_verify.py", "--sweep"]
HERE, ELSEWHERE, UNREADABLE = "here", "elsewhere", None
UNKNOWN = "review_state_unknown"
LIVE = "review_in_progress"

# name, processes ((argv, checkout, alive) each; None = ps failed), flags, expected code
LIVE_CASES = [
    ("no reviewer", [], {}, None),
    ("review here", [(REVIEW, HERE, True)], {}, LIVE),
    ("sweep here", [(SWEEP, HERE, True)], {}, LIVE),
    ("review elsewhere", [(REVIEW, ELSEWHERE, True)], {}, None),
    ("the second of two is here", [(REVIEW, ELSEWHERE, True), (SWEEP, HERE, True)], {}, LIVE),
    ("changed lines only", [(REVIEW, HERE, True)], {"changed_lines_only": True}, LIVE),
    ("isolation only", [(SWEEP, HERE, True)], {"isolation_only": True}, LIVE),
    ("list beside a review", [(REVIEW, HERE, True)], {"list": True}, None),
    ("list beside a sweep", [(SWEEP, HERE, True)], {"list": True}, LIVE),
    ("list, a review then a sweep", [(REVIEW, HERE, True), (SWEEP, HERE, True)],
     {"list": True}, LIVE),
    ("ps failed", None, {}, UNKNOWN),
    ("checkout unreadable, alive", [(REVIEW, UNREADABLE, True)], {}, UNKNOWN),
    ("checkout unreadable, ended", [(REVIEW, UNREADABLE, False)], {}, None),
    ("unreadable, then one here", [(REVIEW, UNREADABLE, True), (REVIEW, HERE, True)], {}, LIVE),
    ("list, a review unreadable", [(REVIEW, UNREADABLE, True)], {"list": True}, None),
    ("list, a sweep unreadable", [(SWEEP, UNREADABLE, True)], {"list": True}, UNKNOWN),
]


@pytest.fixture
def processes(tmp_path, monkeypatch):
    """processes(root, rows): the process table check_review_in_progress reports."""
    def install(root, rows):
        where = {HERE: root.resolve(), ELSEWHERE: tmp_path / "other", UNREADABLE: None}
        table = None if rows is None else [(100 + i, r[0]) for i, r in enumerate(rows)]
        monkeypatch.setattr(crp, "review_processes", lambda: table)
        monkeypatch.setattr(crp, "review_checkout", lambda pid, argv: where[rows[pid - 100][1]])
        monkeypatch.setattr(mc, "_pid_alive", lambda pid: rows[pid - 100][2])
        monkeypatch.setattr(mc, "REVIEW_READ_PAUSE", 0)
    return install


def _live_args(**over):
    return SimpleNamespace(**{"list": False, "isolation_only": False,
                              "changed_lines_only": False, **over})


@pytest.mark.parametrize("name,rows,flags,code", LIVE_CASES, ids=[c[0] for c in LIVE_CASES])
def test_live_review_refusal(repo, processes, name, rows, flags, code):
    processes(repo, rows)
    got = mc.live_review_refusal(_live_args(**flags), repo)
    assert (got and got["code"]) == code, got


@pytest.mark.parametrize("argv,word", [(REVIEW, "review"), (SWEEP, "sweep")])
def test_the_refusal_names_what_runs_its_pid_and_the_checkout(repo, processes, argv, word):
    processes(repo, [(argv, HERE, True)])
    message = mc.live_review_refusal(_live_args(), repo)["message"]
    assert message.startswith(f"a {word} (codex_verify.py, pid 100) is reading {repo.resolve()}")


@pytest.mark.parametrize("rows,words", [
    (None, "the process table could not be read"),
    ([(REVIEW, UNREADABLE, True)], "the checkout of a live review (pid 100) could not be read"),
    ([(SWEEP, UNREADABLE, True)], "the checkout of a live sweep (pid 100) could not be read"),
], ids=["ps", "review", "sweep"])
def test_an_unknown_state_names_what_could_not_be_read(repo, processes, rows, words):
    processes(repo, rows)
    assert mc.live_review_refusal(_live_args(), repo)["message"].startswith(words + ",")


def test_an_unreadable_state_is_read_again_before_it_refuses(repo, processes, monkeypatch):
    """With a pause before each repeated read and none before the first."""
    processes(repo, [])
    reads, pauses = [], []
    monkeypatch.setattr(mc.time, "sleep", lambda s: pauses.append((len(reads), s)))
    monkeypatch.setattr(crp, "review_processes",
                        lambda: reads.append(1) or (None if len(reads) < mc.REVIEW_READS else []))
    assert mc.live_review_refusal(_live_args(), repo) is None
    assert len(reads) == mc.REVIEW_READS > 1
    assert pauses == [(n, mc.REVIEW_READ_PAUSE) for n in range(1, mc.REVIEW_READS)]


@pytest.mark.parametrize("missing,refuses", [("check_review_in_progress", False),
                                             ("hook_runtime", True)])
def test_only_a_copy_without_the_guard_goes_unchecked(repo, monkeypatch, missing, refuses):
    monkeypatch.delitem(sys.modules, "check_review_in_progress")
    monkeypatch.setitem(sys.modules, missing, None)
    if refuses:
        with pytest.raises(ModuleNotFoundError):
            mc.live_review_refusal(_live_args(), repo)
    else:
        assert mc.live_review_refusal(_live_args(), repo) is None


@pytest.mark.parametrize("error,alive", [(None, True), (ProcessLookupError, False),
                                         (PermissionError, True)])
def test_pid_alive(monkeypatch, error, alive):
    def kill(pid, sig):
        assert (pid, sig) == (7, 0)
        if error:
            raise error
    monkeypatch.setattr(mc.os, "kill", kill)
    assert mc._pid_alive(7) is alive


@pytest.fixture
def reviewer(tmp_path):
    """reviewer(cwd, *args): a real process named codex_verify.py, for the real ps and lsof."""
    fake = tmp_path / "bin" / "codex_verify.py"
    fake.parent.mkdir()
    fake.write_text("print('up', flush=True)\nimport time\ntime.sleep(120)\n")
    procs = []

    def start(cwd, *args):
        p = subprocess.Popen([sys.executable, str(fake), *args], cwd=cwd,
                             stdout=subprocess.PIPE, text=True)
        procs.append(p)
        assert p.stdout.readline() == "up\n"
        return p

    yield start
    for p in procs:
        p.kill()
        p.wait()
        p.stdout.close()


@pytest.mark.parametrize("args", [["--model", "codex"], ["--sweep"]], ids=["review", "sweep"])
def test_refuses_beside_a_live_review(repo, reviewer, args):
    """The command itself, against a real process: refused before any backup or mutant, and
    let through once the reviewer has ended."""
    _review(repo)
    before = (repo / "tools" / "subject.py").read_bytes()
    p = reviewer(repo, *args)
    rc, out = _run(repo)
    assert rc == 1 and out["code"] == LIVE and f"pid {p.pid}" in out["message"], out
    assert (repo / "tools" / "subject.py").read_bytes() == before
    assert not (repo.parent / "backups").exists()
    p.kill()
    p.wait()
    rc, out = _run(repo)
    assert rc == 0 and out["status"] == "ok", out


def test_a_review_of_another_worktree_does_not_refuse(repo, reviewer, tmp_path):
    _review(repo)
    wt = tmp_path / "wt"
    _git(repo, "worktree", "add", "-q", "-b", "other", str(wt))
    reviewer(wt)
    reviewer(tmp_path, "--repo-root", str(wt))
    rc, out = _run(repo)
    assert rc == 0 and out["status"] == "ok", out


def test_a_review_that_starts_during_the_wait_for_the_lock_refuses(repo, processes, monkeypatch,
                                                                  capsys):
    _review(repo)
    processes(repo, [])

    def lock(wait=0.0):
        processes(repo, [(REVIEW, HERE, True)])
        return True, ""

    # Its own store: without the second check the run writes a backup before arm_restore.
    monkeypatch.setenv("MUTATION_BACKUP_DIR", str(repo.parent / "backups"))
    monkeypatch.setattr(mc, "acquire_run_lock", lock)
    monkeypatch.setattr(mc, "REPO_ROOT", repo)
    monkeypatch.setattr(mc, "arm_restore", lambda *a, **k: pytest.fail("the run started"))
    monkeypatch.setattr(sys, "argv", ["mutation_check.py", "tools/subject.py"])
    assert mc.main() == 1
    assert json.loads(capsys.readouterr().out)["code"] == LIVE


def test_an_in_worktree_run_is_dispatched_beside_a_review(repo, processes, monkeypatch):
    """It leaves the caller's files alone; its child asks for its own tree."""
    _review(repo)
    processes(repo, [(REVIEW, HERE, True)])
    monkeypatch.setattr(mc, "REPO_ROOT", repo)
    monkeypatch.setattr(mc, "run_in_worktree", lambda *a, **k: 7)
    monkeypatch.setattr(sys, "argv", ["mutation_check.py", "tools/subject.py", "--in-worktree"])
    assert mc.main() == 7


def test_a_tool_refused_under_the_sweep_is_retried_and_never_counted_clean(repo, processes):
    import mutation_sweep
    processes(repo, [(REVIEW, HERE, True)])
    row = {"tool": "tools/subject.py", "status": "error", "rc": 1,
           **mc.live_review_refusal(_live_args(), repo)}
    clean = {"tool": "tools/subject.py", "status": "ok", "rc": 0, "survived": 0}
    assert mutation_sweep.completed_tools([clean]) == {"tools/subject.py"}
    assert mutation_sweep.completed_tools([clean, row]) == set()
    assert mutation_sweep.unmeasured_tools([clean, row]) == ["tools/subject.py"]
