"""tools/land_branch.py: read-only landing check. Real temp git repos; gh, the push gate, the
audit record and the PII scan are stubs whose exit codes the test sets through env vars."""
from __future__ import annotations

import json
import re
import os
import shutil
import subprocess
import tempfile
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import land_branch as lb  # noqa: E402

FAKE_SHA = "ab" * 20     # a commit sha that is not in any object store


def sh(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True).stdout.strip()


AUDIT_STUB = ("import json, os, sys\n"
              "open(os.environ['LB_ARGV_LOG'], 'a').write(json.dumps(['audit', *sys.argv[1:]]) + '\\n')\n"
              "print(os.environ.get('LB_AUDIT_OUT', ''))\n"
              "sys.exit(int(os.environ.get('LB_AUDIT_RC', '0')))\n")
PII_STUB = """import json, os, sys
mode = os.environ.get('LB_PII_MODE', 'clean')
paths = sys.stdin.read().split()
open(os.environ['LB_ARGV_LOG'], 'a').write(json.dumps(['pii', *sys.argv[1:], *paths]) + '\\n')
r = {'scanned': 1, 'hits': [], 'ambiguous_unresolved': [], 'skipped': [], 'unreadable': []}
if mode == 'hit':
    r['hits'] = [{'file': 'x.py', 'tokens': ['Realname']}]
    print(json.dumps(r)); sys.exit(2)
if mode == 'ambiguous':
    r['ambiguous_unresolved'] = ['x.py:widget']
    print(json.dumps(r)); sys.exit(3)
if mode == 'private':
    r.update(scanned=0, skipped=[{'path': 'data/x.md', 'why': 'gitignored'}])
    print(json.dumps(r)); sys.exit(1)
if mode == 'unreadable':
    r.update(scanned=0, unreadable=[{'path': 'x.py', 'why': 'OSError'}], error='1 unreadable')
    print(json.dumps(r)); sys.exit(1)
if mode == 'garbage':
    print('not json'); sys.exit(0)
print(json.dumps(r)); sys.exit(0)
"""
SUITE_STUB = ("import json, os, sys\n"
              "if sys.argv[1:] == ['run', '--help']:  # the parser probe: accepts --wait (C2)\n"
              "    print('options:\\n  --wait WAIT'); sys.exit(0)\n"
              "open(os.environ['LB_ARGV_LOG'], 'a').write(json.dumps(['suite', *sys.argv[1:]]) + '\\n')\n"
              "sys.exit(int(os.environ.get('LB_SUITE_RC', '0')))\n")
HOOK_STUB = """#!/bin/bash
cat > "$LB_HOOK_LOG"
echo "waive=${CODEX_VERIFY_WAIVE:-unset}/${AUDIT_PII_WAIVE:-unset}/${PUSH_PII_OVERRIDE:-unset} remote=$1 url=$2" >> "$LB_HOOK_LOG"
if [ "${LB_GATE_RC:-0}" != 0 ]; then
  echo "prepush: checking"
  echo "BLOCKED: stub gate says no for refs/heads/x" >&2
  echo "  Fix: run the stub remedy" >&2
fi
exit "${LB_GATE_RC:-0}"
"""


TOOLS_DIR = Path(__file__).resolve().parents[2] / "tools"
# mutation_check.py + conftest_guard.py: design_checklist.record_test_inputs imports the
# pytest config names and the import parser from mutation_check (L28, 2026-11-29).
TRUSTED_CHECKLIST_FILES = ("design_checklist.py", "count_report.py", "inbox_lock.py", "vault_paths.py",
                           "mutation_check.py", "conftest_guard.py")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    sh(root, "init", "-q", "-b", "main")
    sh(root, "config", "user.email", "t@example.com")
    sh(root, "config", "user.name", "T")
    (root / "tools").mkdir()
    (root / "tools" / "audit_pii_record.py").write_text(AUDIT_STUB)
    (root / "tools" / "check_public_pii.py").write_text(PII_STUB)
    # Step 9 runs the MAIN checkout's design_checklist.py (Grok r2 F1): real copies here.
    for name in TRUSTED_CHECKLIST_FILES:
        shutil.copy2(TOOLS_DIR / name, root / "tools" / name)
    (root / "shared.json").write_text('{\n  "a": 1\n}\n')
    # The main checkout's tracked hook: step 5 judges every branch with it (2026-11-27).
    (root / "tools" / "hooks").mkdir()
    (root / "tools" / "hooks" / "pre-push").write_text(HOOK_STUB)
    (root / "tools" / "hooks" / "pre-push").chmod(0o755)
    sh(root, "add", "-A")
    sh(root, "commit", "-qm", "base")
    base = sh(root, "rev-parse", "HEAD")
    sh(root, "remote", "add", "origin", "git@github.com:owner/repo.git")
    sh(root, "update-ref", "refs/remotes/origin/main", base)
    hook = Path(sh(root, "rev-parse", "--path-format=absolute", "--git-path", "hooks")) / "pre-push"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(HOOK_STUB)
    hook.chmod(0o755)
    monkeypatch.setenv("LB_HOOK_LOG", str(tmp_path / "hook.log"))
    monkeypatch.setenv("LB_ARGV_LOG", str(tmp_path / "argv.log"))
    for k in ("LB_AUDIT_RC", "LB_AUDIT_OUT", "LB_PII_MODE", "LB_GATE_RC", "LB_SUITE_RC"):
        monkeypatch.delenv(k, raising=False)
    return {"root": root, "base": base, "tmp": tmp_path}


def branch(repo, name, files: dict, upstream: str | None = None):
    """A branch off base in its own worktree, with one commit writing `files`."""
    wt = repo["tmp"] / "wt" / name
    sh(repo["root"], "worktree", "add", "-q", "-b", name, str(wt), repo["base"])
    for rel, text in files.items():
        p = wt / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    sh(wt, "add", "-A")
    sh(wt, "commit", "-qm", name)
    if upstream:
        sh(wt, "branch", f"--set-upstream-to={upstream}", name)
    return wt, sh(wt, "rev-parse", "HEAD")


def record_mutation(repo, wt, name, target, survived=0):
    """A mutation-record row for `name`, through design_checklist's writer (item 7)."""
    import json as _json
    import design_checklist as dc
    run = repo["tmp"] / f"mc-{name}-{target.replace('/', '_')}.json"
    run.write_text(_json.dumps({"status": "ok", "target": target, "killed": 3, "survived": survived,
                                "allowlisted": 0, "survivors": [{}] * survived, "unfinished": 0,
                                "target_matched_head_at_start": True, "tests": [],
                                "isolation_failures": []}))
    return dc.mutation_record(wt, name, run, repo["root"])


def gh_for(heads: dict, commits: dict):
    def gh(path, root, paginate=False):
        if path.endswith("git/matching-refs/heads"):
            return [{"ref": f"refs/heads/{b}", "object": {"sha": s}} for b, s in heads.items()]
        sha = path.rsplit("/", 1)[1]
        if sha in commits:
            return commits[sha]
        raise RuntimeError("404")
    return gh


def gh_main_at(sha, parents=(), tree="0" * 40, extra_heads=None):
    heads = {"main": sha, **(extra_heads or {})}
    return gh_for(heads, {sha: {"parents": [{"sha": p} for p in parents],
                                "commit": {"tree": {"sha": tree}}}})


def gh_local_main(repo):
    return gh_main_at(repo["base"], [], sh(repo["root"], "rev-parse", f"{repo['base']}^{{tree}}"))


def gh_down(path, root, paginate=False):
    raise RuntimeError("gh: not authenticated")


def by_name(rep):
    return {r["branch"]: r for r in rep["branches"]}


# ---------------------------------------------------------------- pure helpers
def test_parse_worktrees_maps_branch_to_path():
    porcelain = ("worktree /a\nHEAD 1\nbranch refs/heads/main\n\n"
                 "worktree /b\nHEAD 2\ndetached\n\n"
                 "worktree /c\nHEAD 3\nbranch refs/heads/feat-x\n")
    assert lb.parse_worktrees(porcelain) == {"main": "/a", "feat-x": "/c"}


@pytest.mark.parametrize("url,slug", [
    ("git@github.com:owner/repo.git", "owner/repo"),
    ("https://github.com/owner/repo.git", "owner/repo"),
    ("https://github.com/owner/repo", "owner/repo"),
    ("git@gitlab.com:owner/repo.git", None),
])
def test_repo_slug(url, slug):
    assert lb.repo_slug(url) == slug


@pytest.mark.parametrize("up,is_main", [
    ("origin/main", True), ("main", True), ("upstream/main", True),
    ("origin/feat", False), ("origin/main-fix", False),
])
def test_upstream_is_main(up, is_main):
    assert lb.upstream_is_main(up) is is_main


# ---------------------------------------------------------------- GitHub main resolution
def test_rebuilds_github_main_from_local_parents(repo):
    _, side = branch(repo, "side", {"side.txt": "s\n"})
    tree = sh(repo["root"], "merge-tree", "--write-tree", repo["base"], side).splitlines()[0]
    m = lb.resolve_main_ref(repo["root"], lb.github_state(
        repo["root"], "owner/repo", gh_main_at(FAKE_SHA, [repo["base"], side], tree)))
    assert m["method"] == "rebuilt"
    assert m["github_main"] == FAKE_SHA
    assert sh(repo["root"], "rev-parse", f"{m['ref']}^{{tree}}") == tree
    assert sh(repo["root"], "rev-parse", f"{m['ref']}^1", f"{m['ref']}^2").split() == [repo["base"], side]
    assert any("stale" in w for w in m["warnings"])


def test_rebuild_falls_back_when_tree_differs(repo):
    _, side = branch(repo, "side", {"side.txt": "s\n"})
    m = lb.resolve_main_ref(repo["root"], lb.github_state(
        repo["root"], "owner/repo", gh_main_at(FAKE_SHA, [repo["base"], side], "1" * 40)))
    assert m["method"] == "fallback"
    assert m["ref"] == repo["base"]
    assert any("FALLING BACK" in w for w in m["warnings"])


def test_rebuild_falls_back_when_a_parent_is_missing(repo):
    m = lb.resolve_main_ref(repo["root"], lb.github_state(
        repo["root"], "owner/repo", gh_main_at(FAKE_SHA, [repo["base"], "cd" * 20], "1" * 40)))
    assert m["method"] == "fallback"
    assert any("parents missing" in w and "cdcdcdcd" in w for w in m["warnings"])


def test_uses_github_main_directly_when_it_is_local(repo):
    m = lb.resolve_main_ref(repo["root"], lb.github_state(repo["root"], "owner/repo",
                                                          gh_local_main(repo)))
    assert (m["method"], m["ref"], m["warnings"]) == ("local", repo["base"], [])


# ---------------------------------------------------------------- per-branch verdicts
def test_clean_branch_is_ready_with_explicit_refspec(repo):
    wt, tip = branch(repo, "feat", {"f.py": "x = 1\n"})
    rep = lb.check(repo["root"], ["feat"], gh=gh_local_main(repo))
    r = by_name(rep)["feat"]
    assert r["ready"], r["refusals"]
    assert rep["all_ready"]
    assert rep["push_commands"] == [f"cd {wt} && git push origin refs/heads/feat:refs/heads/feat"]


def test_upstream_main_is_refused(repo):
    branch(repo, "feat", {"f.py": "x = 1\n"}, upstream="origin/main")
    r = by_name(lb.check(repo["root"], ["feat"], gh=gh_local_main(repo)))["feat"]
    assert not r["ready"]
    assert any("upstream is origin/main" in x for x in r["refusals"])


def test_dirty_worktree_is_refused(repo):
    wt, _ = branch(repo, "feat", {"f.py": "x = 1\n"})
    (wt / "f.py").write_text("x = 2\n")
    r = by_name(lb.check(repo["root"], ["feat"], gh=gh_local_main(repo)))["feat"]
    (msg,) = [x for x in r["refusals"] if "uncommitted" in x]
    assert "f.py" in msg and "tip is not on GitHub" in msg


def test_dirty_worktree_says_when_pushed_tip_is_unaffected(repo):
    wt, tip = branch(repo, "feat", {"f.py": "x = 1\n"})
    (wt / "f.py").write_text("x = 2\n")
    gh = gh_for({"main": repo["base"], "feat": tip},
                {repo["base"]: {"parents": [], "commit": {"tree": {"sha": "0" * 40}}}})
    r = by_name(lb.check(repo["root"], ["feat"], gh=gh))["feat"]
    assert not r["ready"]
    assert any("already on GitHub at this sha" in x for x in r["refusals"])


def test_untracked_file_alone_does_not_refuse(repo):
    wt, _ = branch(repo, "feat", {"f.py": "x = 1\n"})
    (wt / "scratch.txt").write_text("notes\n")
    assert by_name(lb.check(repo["root"], ["feat"], gh=gh_local_main(repo)))["feat"]["ready"]


def test_branch_without_worktree_is_refused(repo):
    sh(repo["root"], "branch", "orphan", repo["base"])
    r = by_name(lb.check(repo["root"], ["orphan"], gh=gh_local_main(repo)))["orphan"]
    assert r["refusals"] == ["no worktree for this branch"]


def test_main_itself_is_refused(repo):
    r = by_name(lb.check(repo["root"], ["main"], gh=gh_local_main(repo)))["main"]
    assert not r["ready"]


def test_conflict_with_main_names_the_file(repo):
    _, side = branch(repo, "side", {"shared.json": '{\n  "a": 2\n}\n'})
    tree = sh(repo["root"], "merge-tree", "--write-tree", repo["base"], side).splitlines()[0]
    branch(repo, "feat", {"shared.json": '{\n  "a": 3\n}\n'})
    rep = lb.check(repo["root"], ["feat"], gh=gh_main_at(FAKE_SHA, [repo["base"], side], tree))
    assert rep["main"]["method"] == "rebuilt"
    r = by_name(rep)["feat"]
    assert not r["ready"]
    assert any("conflicts with main: shared.json" in x for x in r["refusals"])


def test_pairwise_conflict_named_and_ordered_last(repo):
    branch(repo, "a1", {"shared.json": '{\n  "a": 1,\n  "x": 1\n}\n'})
    branch(repo, "b1", {"shared.json": '{\n  "a": 1,\n  "y": 1\n}\n'})
    branch(repo, "c1", {"c.py": "c = 1\n"})
    rep = lb.check(repo["root"], ["a1", "b1", "c1"], gh=gh_local_main(repo))
    assert rep["conflicts"] == [{"a": "a1", "b": "b1", "files": ["shared.json"], "error": None}]
    assert rep["merge_order"]["first"] == ["c1"]
    assert [(p["a"], p["b"]) for p in rep["merge_order"]["pairs"]] == [("a1", "b1")]
    # A conflicting pair still gets push commands: each merges clean against main.
    assert len(rep["push_commands"]) == 3
    out = lb.render(rep)
    assert "a1 x b1: shared.json" in out


WAIVERS = ("CODEX_VERIFY_WAIVE", "AUDIT_PII_WAIVE", "PUSH_PII_OVERRIDE")


def test_waiver_list_is_exactly_the_three_gate_overrides():
    # A literal list, so dropping one from the tool cannot silently shrink the test (Grok r2 F2).
    assert tuple(lb.WAIVER_ENV) == WAIVERS


@pytest.mark.parametrize("var", WAIVERS)
def test_gate_receives_git_refs_line_and_no_waiver(repo, monkeypatch, var):
    _, tip = branch(repo, "feat", {"f.py": "x = 1\n"})
    monkeypatch.setenv(var, "should never reach the hook")
    r = by_name(lb.check(repo["root"], ["feat"], gh=gh_local_main(repo)))["feat"]
    log = Path(os.environ["LB_HOOK_LOG"]).read_text().splitlines()
    # Step 5 hands main's hook a one-branch merge-push of the tip onto main (2026-11-27).
    merge = r["steps"]["gate"]["merge"]
    assert log[0] == f"{merge} {merge} refs/heads/main {repo['base']}"
    assert "waive=unset/unset/unset" in log[1]
    assert "remote=origin url=git@github.com:owner/repo.git" in log[1]


def test_gate_judges_against_main_even_when_branch_exists_on_github(repo):
    """The branch's GitHub head no longer sets the gate's base: main does (2026-11-27)."""
    _, tip = branch(repo, "feat", {"f.py": "x = 1\n"})
    gh = gh_for({"main": repo["base"], "feat": repo["base"]},
                {repo["base"]: {"parents": [], "commit": {"tree": {"sha": "0" * 40}}}})
    r = by_name(lb.check(repo["root"], ["feat"], gh=gh))["feat"]
    first = Path(os.environ["LB_HOOK_LOG"]).read_text().splitlines()[0]
    merge = r["steps"]["gate"]["merge"]
    assert first == f"{merge} {merge} refs/heads/main {repo['base']}"
    assert r["github_tip"] == repo["base"]
    assert r["ready"], r["refusals"]
    assert "the push fast-forwards" in r["notes"][0]


def test_gate_failure_refuses(repo, monkeypatch):
    branch(repo, "feat", {"f.py": "x = 1\n"})
    monkeypatch.setenv("LB_GATE_RC", "1")
    r = by_name(lb.check(repo["root"], ["feat"], gh=gh_local_main(repo)))["feat"]
    assert "push gate rc 1: BLOCKED: stub gate says no for refs/heads/x" in r["refusals"]
    assert r["steps"]["gate"]["reason"] == "BLOCKED: stub gate says no for refs/heads/x"


def test_audit_failure_refuses(repo, monkeypatch):
    branch(repo, "feat", {"f.py": "x = 1\n"})
    monkeypatch.setenv("LB_AUDIT_RC", "1")
    r = by_name(lb.check(repo["root"], ["feat"], gh=gh_local_main(repo)))["feat"]
    assert "audit_pii_record check rc 1" in r["refusals"]


def test_an_audit_refusal_carries_the_tools_own_fix_instruction(repo, monkeypatch):
    """A record held only by a worktree's ledger copy fails check (2026-11-22); the
    refusal must say how to fix it, not only the exit code."""
    branch(repo, "feat", {"f.py": "x = 1\n"})
    monkeypatch.setenv("LB_AUDIT_RC", "1")
    monkeypatch.setenv("LB_AUDIT_OUT", json.dumps({
        "status": "ok", "recorded": False, "code": "recorded_only_in_worktree",
        "message": "re-record from the main checkout: X"}))
    r = by_name(lb.check(repo["root"], ["feat"], gh=gh_local_main(repo)))["feat"]
    assert "audit_pii_record check rc 1" in r["refusals"]
    assert "audit_pii_record: re-record from the main checkout: X" in r["refusals"]



def test_audit_message_is_found_past_trailing_non_object_lines(repo, monkeypatch):
    """The message comes from the last JSON object line. A later line that is not JSON,
    or is JSON but not an object, is skipped rather than ending the search or crashing."""
    branch(repo, "feat", {"f.py": "x = 1\n"})
    monkeypatch.setenv("LB_AUDIT_RC", "1")
    monkeypatch.setenv("LB_AUDIT_OUT", "\n".join([
        json.dumps({"code": "recorded_only_in_worktree", "message": "fix: Y"}),
        "[1]",
        "a trailing log line",
    ]))
    r = by_name(lb.check(repo["root"], ["feat"], gh=gh_local_main(repo)))["feat"]
    assert "audit_pii_record: fix: Y" in r["refusals"]

def test_pii_hit_refuses_and_is_listed(repo, monkeypatch):
    branch(repo, "feat", {"f.py": "x = 1\n"})
    monkeypatch.setenv("LB_PII_MODE", "hit")
    rep = lb.check(repo["root"], ["feat"], gh=gh_local_main(repo))
    r = by_name(rep)["feat"]
    assert "PII denylist hits: 1" in r["refusals"]
    assert "x.py: Realname" in lb.render(rep)


def test_ambiguous_pii_settled_by_clean_audit(repo, monkeypatch):
    branch(repo, "feat", {"f.py": "x = 1\n"})
    monkeypatch.setenv("LB_PII_MODE", "ambiguous")
    rep = lb.check(repo["root"], ["feat"], gh=gh_local_main(repo))
    assert by_name(rep)["feat"]["ready"]
    assert "ambiguous PII (settled by audit record): x.py:widget" in lb.render(rep)


def test_ambiguous_pii_without_audit_record_refuses(repo, monkeypatch):
    branch(repo, "feat", {"f.py": "x = 1\n"})
    monkeypatch.setenv("LB_PII_MODE", "ambiguous")
    monkeypatch.setenv("LB_AUDIT_RC", "1")
    r = by_name(lb.check(repo["root"], ["feat"], gh=gh_local_main(repo)))["feat"]
    assert any(x.startswith("ambiguous PII matches") for x in r["refusals"])


def test_pii_scan_is_given_only_added_or_modified_files(repo, monkeypatch, tmp_path):
    wt, tip = branch(repo, "feat", {"new.py": "n = 1\n", "shared.json": '{"a": 5}\n'})
    seen = {}

    def fake_scan(t, w, files):
        seen["files"] = files
        return {"rc": 0, "ok": True, "hits": [], "ambiguous": []}
    monkeypatch.setattr(lb, "pii_scan", fake_scan)
    lb.check(repo["root"], ["feat"], gh=gh_local_main(repo))
    assert sorted(seen["files"]) == ["new.py", "shared.json"]


def test_suite_skipped_with_notice_when_tool_absent(repo):
    branch(repo, "feat", {"f.py": "x = 1\n"})
    r = by_name(lb.check(repo["root"], ["feat"], want_suite=True, gh=gh_local_main(repo)))["feat"]
    assert r["ready"]
    assert r["steps"]["suite"]["rc"] is None and "suite step skipped" in r["steps"]["suite"]["note"]


def test_suite_failure_refuses_when_tool_present(repo, monkeypatch):
    branch(repo, "feat", {"f.py": "x = 1\n"})
    (repo["root"] / "tools" / "suite_record.py").write_text(SUITE_STUB)
    monkeypatch.setenv("LB_SUITE_RC", "1")
    r = by_name(lb.check(repo["root"], ["feat"], want_suite=True, gh=gh_local_main(repo)))["feat"]
    assert "suite_record check rc 1" in r["refusals"]


def test_github_unreadable_is_not_ready_and_loud(repo):
    branch(repo, "feat", {"f.py": "x = 1\n"})
    rep = lb.check(repo["root"], ["feat"], gh=gh_down)
    assert not rep["all_ready"]
    assert any("GitHub read failed" in w for w in rep["main"]["warnings"])
    assert "GitHub unreadable: base not confirmed" in by_name(rep)["feat"]["refusals"]
    assert "GitHub main: UNREADABLE" in lb.render(rep)
    # Grok r2 F1: with GitHub main unknown the checkers can never read as current.
    assert rep["checkers"]["current"] is False
    assert rep["checkers"]["warnings"][0].startswith("GitHub main unknown")
    assert "(NOT current main)" in lb.render(rep)


def test_check_changes_no_ref_and_no_worktree(repo):
    _, side = branch(repo, "side", {"side.txt": "s\n"})
    tree = sh(repo["root"], "merge-tree", "--write-tree", repo["base"], side).splitlines()[0]
    branch(repo, "a1", {"shared.json": '{"a": 1, "x": 1}\n'})
    branch(repo, "b1", {"shared.json": '{"a": 1, "y": 1}\n'})
    snap = lambda: (sh(repo["root"], "for-each-ref"), sh(repo["root"], "worktree", "list"),
                    sh(repo["root"], "status", "--porcelain"))
    before = snap()
    lb.check(repo["root"], ["a1", "b1", "side"],
             gh=gh_main_at(FAKE_SHA, [repo["base"], side], tree))
    assert snap() == before


# ---------------------------------------------------------------- CLI
def test_cli_usage_error_exits_2(repo, monkeypatch):
    monkeypatch.chdir(repo["root"])
    assert lb.main([]) == 2
    assert lb.main(["--bogus-flag"]) == 2


def test_cli_exit_codes_follow_readiness(repo, monkeypatch, capsys):
    branch(repo, "ok1", {"f.py": "x = 1\n"})
    describe_checkable(repo, "ok1")      # check mode reads the description (11-26 S4)
    branch(repo, "bad1", {"g.py": "x = 1\n"}, upstream="origin/main")
    monkeypatch.setattr(lb, "gh_json", gh_local_main(repo))
    monkeypatch.setattr(lb.check, "__defaults__", (False, gh_local_main(repo)))
    assert lb.main(["--repo-root", str(repo["root"]), "ok1"]) == 0
    assert lb.main(["--repo-root", str(repo["root"]), "ok1", "bad1", "--json"]) == 1
    rep = json.loads(capsys.readouterr().out.split("ALL READY")[-1].strip())
    assert by_name(rep)["bad1"]["ready"] is False


# ---------------------------------------------------------------- PR pages (gh is read-only)
def _decode(url):
    from urllib.parse import parse_qs, urlsplit
    u = urlsplit(url)
    return u.path, {k: v[0] for k, v in parse_qs(u.query).items()}


def test_ready_branch_gets_prefilled_compare_url(repo):
    branch(repo, "feat", {"f.py": "x = 1\n"})
    rep = lb.check(repo["root"], ["feat"], gh=gh_local_main(repo))
    (x,) = rep["landing"]
    path, q = _decode(x["compare_url"])
    assert x["compare_url"].startswith("https://github.com/owner/repo/compare/main...feat?")
    assert q["quick_pull"] == "1"
    assert q["title"] == "feat"                      # the branch's only commit subject
    assert "- feat" in q["body"] and lb.PR_FOOTER in q["body"]
    assert "gh pr create" not in lb.render(rep)
    assert x["compare_url"] in lb.render(rep)


def test_not_ready_branch_gets_no_push_command_or_url(repo):
    branch(repo, "feat", {"f.py": "x = 1\n"}, upstream="origin/main")
    rep = lb.check(repo["root"], ["feat"], gh=gh_local_main(repo))
    assert rep["landing"] == [] and rep["push_commands"] == []


def test_conflict_pair_urls_carry_merge_order_note(repo):
    branch(repo, "a1", {"shared.json": '{\n  "a": 1,\n  "x": 1\n}\n'})
    branch(repo, "b1", {"shared.json": '{\n  "a": 1,\n  "y": 1\n}\n'})
    rep = lb.check(repo["root"], ["a1", "b1"], gh=gh_local_main(repo))
    notes = {x["branch"]: _decode(x["compare_url"])[1]["body"] for x in rep["landing"]}
    assert "Merge before b1" in notes["a1"] and "shared.json" in notes["a1"]
    assert "Merge after a1" in notes["b1"]


def test_pushed_flag_true_only_when_github_head_equals_tip(repo):
    _, tip = branch(repo, "feat", {"f.py": "x = 1\n"})
    base_c = {repo["base"]: {"parents": [], "commit": {"tree": {"sha": "0" * 40}}}}
    same = lb.check(repo["root"], ["feat"], gh=gh_for({"main": repo["base"], "feat": tip}, base_c))
    assert same["landing"][0]["pushed"] is True
    assert "notes" not in by_name(same)["feat"]
    absent = lb.check(repo["root"], ["feat"], gh=gh_local_main(repo))
    assert absent["landing"][0]["pushed"] is False


# ---------------------------------------------------------------- error paths (mutation round 1)
def test_run_reports_127_when_the_command_cannot_start():
    rc, out, err = lb.run(["/nonexistent/land-branch-binary"])
    assert rc == 127 and out == "" and "Error" in err


def test_run_sets_utf8_io_and_strips_waivers(monkeypatch):
    monkeypatch.delenv("PYTHONIOENCODING", raising=False)
    monkeypatch.setenv("AUDIT_PII_WAIVE", "x")
    rc, out, _ = lb.run([sys.executable, "-c",
                         "import os; print(os.environ.get('PYTHONIOENCODING'), "
                         "os.environ.get('AUDIT_PII_WAIVE'), "
                         "os.environ.get('PYTHONDONTWRITEBYTECODE'))"])
    assert (rc, out.strip()) == (0, "utf-8 None 1")


def test_tail_keeps_last_lines():
    assert lb.tail("a\nb\nc\n", 2) == "b\nc"


def _fake_gh(tmp_path, monkeypatch, body: str, rc: int = 0):
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    (bindir / "gh").write_text(f"#!/bin/bash\necho \"$@\" > {tmp_path}/gh.args\n"
                               f"printf '%s' '{body}'\nexit {rc}\n")
    (bindir / "gh").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")


def test_gh_json_parses_and_joins_pages(tmp_path, monkeypatch):
    _fake_gh(tmp_path, monkeypatch, '[{"a": 1}][{"a": 2}]')
    assert lb.gh_json("repos/o/r/x", tmp_path, paginate=True) == [{"a": 1}, {"a": 2}]
    assert (tmp_path / "gh.args").read_text().split() == ["api", "--paginate", "repos/o/r/x"]


def test_gh_json_single_page_unchanged(tmp_path, monkeypatch):
    _fake_gh(tmp_path, monkeypatch, '{"s": "x][y"}')
    assert lb.gh_json("repos/o/r/c", tmp_path) == {"s": "x][y"}
    assert (tmp_path / "gh.args").read_text().split() == ["api", "repos/o/r/c"]


def test_gh_json_failure_raises(tmp_path, monkeypatch):
    _fake_gh(tmp_path, monkeypatch, "", rc=1)
    with pytest.raises(RuntimeError, match="rc=1"):
        lb.gh_json("repos/o/r/c", tmp_path)


def test_github_state_without_main_raises(repo):
    with pytest.raises(RuntimeError, match="no refs/heads/main"):
        lb.github_state(repo["root"], "owner/repo", gh_for({"feat": repo["base"]}, {}))


def test_unreadable_github_falls_back_loudly(repo):
    m = lb.resolve_main_ref(repo["root"], None)
    assert (m["method"], m["ref"], m["github_main"]) == ("fallback", repo["base"], None)
    assert m["warnings"] == ["GitHub unreadable: checking against LOCAL origin/main, "
                             "which may be stale"]


def test_commit_tree_failure_falls_back(repo, monkeypatch):
    _, side = branch(repo, "side", {"side.txt": "s\n"})
    tree = sh(repo["root"], "merge-tree", "--write-tree", repo["base"], side).splitlines()[0]
    real = lb.git
    monkeypatch.setattr(lb, "git", lambda a, c: (1, "", "boom") if a[0] == "commit-tree"
                        else real(a, c))
    m = lb.resolve_main_ref(repo["root"], lb.github_state(
        repo["root"], "owner/repo", gh_main_at(FAKE_SHA, [repo["base"], side], tree)))
    assert (m["method"], m["ref"]) == ("fallback", repo["base"])
    assert any("commit-tree failed: boom" in w for w in m["warnings"])


def test_merge_check_bad_ref_is_an_error_not_clean(repo):
    m = lb.merge_check(repo["root"], repo["base"], "no-such-ref")
    assert m["clean"] is False and m["files"] == [] and m["error"]


def test_missing_hook_and_tools_each_refuse(repo):
    wt, _ = branch(repo, "feat", {"f.py": "x = 1\n"})
    hook = Path(sh(repo["root"], "rev-parse", "--path-format=absolute", "--git-path", "hooks"))
    (hook / "pre-push").unlink()
    (repo["root"] / "tools" / "hooks" / "pre-push").unlink()
    (repo["root"] / "tools" / "audit_pii_record.py").unlink()
    (repo["root"] / "tools" / "check_public_pii.py").unlink()
    r = by_name(lb.check(repo["root"], ["feat"], gh=gh_local_main(repo)))["feat"]
    s = r["steps"]
    no_hook = f"no hook at {repo['root'] / 'tools'}/hooks/pre-push"
    assert s["gate"]["reason"] == no_hook and s["gate"]["rc"] is None
    assert s["audit"]["error"].startswith("missing ") and s["audit"]["ok"] is False
    assert s["pii"]["error"].startswith("missing ") and s["pii"]["ok"] is False
    assert f"push gate rc None: {no_hook}" in r["refusals"]
    assert any(x.startswith("PII scan rc None: missing ") for x in r["refusals"])


def test_changed_files_bad_base_is_empty(repo):
    assert lb.changed_files(repo["root"], "no-such-ref", repo["base"]) == []
    assert lb.commit_subjects(repo["root"], "no-such-ref", repo["base"]) == []


@pytest.mark.parametrize("mode,ok,key,value", [
    ("private", True, "note", "no public A/M files"),
    ("unreadable", False, "error", "1 unreadable"),
    ("garbage", False, "error", "scan output not JSON: not json"),
    ("clean", True, "note", None),
])
def test_pii_scan_result_shapes(repo, monkeypatch, mode, ok, key, value):
    wt, _ = branch(repo, "feat", {"f.py": "x = 1\n"})
    monkeypatch.setenv("LB_PII_MODE", mode)
    res = lb.pii_scan(repo["root"] / "tools", wt, ["f.py"])
    assert res["ok"] is ok
    assert res.get(key) == value


def test_pii_scan_with_no_files_is_ok_without_running():
    res = lb.pii_scan(Path("/nonexistent"), Path("/nonexistent"), [])
    assert res["ok"] is True and res["rc"] is None and res["note"] == "no A/M files"


def test_unreadable_pii_scan_refuses_with_rc(repo, monkeypatch):
    branch(repo, "feat", {"f.py": "x = 1\n"})
    monkeypatch.setenv("LB_PII_MODE", "unreadable")
    r = by_name(lb.check(repo["root"], ["feat"], gh=gh_local_main(repo)))["feat"]
    assert "PII scan rc 1: 1 unreadable" in r["refusals"]


def test_main_refusal_text(repo):
    r = by_name(lb.check(repo["root"], ["main"], gh=gh_local_main(repo)))["main"]
    assert r["refusals"] == ["refusing to land main itself"]


def test_unresolvable_branch_refuses(repo):
    wt, _ = branch(repo, "feat", {"f.py": "x = 1\n"})
    r = lb.check_branch(repo["root"], "ghost", {"ghost": str(wt)}, None, repo["base"], "", False)
    assert r["refusals"] == ["branch does not resolve"] and "tip" not in r


def test_git_status_failure_refuses(repo, monkeypatch):
    branch(repo, "feat", {"f.py": "x = 1\n"})
    real = lb.git
    monkeypatch.setattr(lb, "git", lambda a, c: (128, "", "status broke") if "status" in a[:2]
                        else real(a, c))
    r = by_name(lb.check(repo["root"], ["feat"], gh=gh_local_main(repo)))["feat"]
    assert "git status failed in worktree: status broke" in r["refusals"]


def test_upstream_recorded_or_none(repo):
    branch(repo, "a1", {"f.py": "x = 1\n"})
    branch(repo, "b1", {"g.py": "x = 1\n"}, upstream="origin/main")
    rep = by_name(lb.check(repo["root"], ["a1", "b1"], gh=gh_local_main(repo)))
    assert rep["a1"]["upstream"] is None and rep["b1"]["upstream"] == "origin/main"


def test_no_main_ref_refuses(repo):
    wt, _ = branch(repo, "feat", {"f.py": "x = 1\n"})
    r = lb.check_branch(repo["root"], "feat", {"feat": str(wt)}, None, None, "", False)
    assert "no main ref to check against" in r["refusals"]
    assert "merge_main" not in r["steps"]


def test_suite_step_absent_unless_asked(repo):
    branch(repo, "feat", {"f.py": "x = 1\n"})
    (repo["root"] / "tools" / "suite_record.py").write_text(SUITE_STUB)
    r = by_name(lb.check(repo["root"], ["feat"], gh=gh_local_main(repo)))["feat"]
    assert "suite" not in r["steps"]


def test_pr_body_without_conflict_has_no_merge_note(repo):
    branch(repo, "feat", {"f.py": "x = 1\n"})
    rep = lb.check(repo["root"], ["feat"], gh=gh_local_main(repo))
    assert "Merge note" not in _decode(rep["landing"][0]["compare_url"])[1]["body"]


def test_conflict_pair_listed_when_either_side_is_ready(repo):
    branch(repo, "a1", {"shared.json": '{\n  "a": 1,\n  "x": 1\n}\n'}, upstream="origin/main")
    branch(repo, "b1", {"shared.json": '{\n  "a": 1,\n  "y": 1\n}\n'}, upstream="origin/main")
    branch(repo, "c1", {"shared.json": '{\n  "a": 1,\n  "z": 1\n}\n'})
    rep = lb.check(repo["root"], ["a1", "b1", "c1"], gh=gh_local_main(repo))
    assert len(rep["conflicts"]) == 3
    assert [(p["a"], p["b"]) for p in rep["merge_order"]["pairs"]] == [("a1", "c1"), ("b1", "c1")]


def test_non_github_origin_is_a_loud_github_failure(repo):
    sh(repo["root"], "remote", "set-url", "origin", "git@gitlab.com:o/r.git")
    branch(repo, "feat", {"f.py": "x = 1\n"})
    rep = lb.check(repo["root"], ["feat"], gh=gh_local_main(repo))
    assert rep["main"]["warnings"][0].startswith("GitHub read failed: origin is not a GitHub URL")
    assert not rep["all_ready"]


# ---------------------------------------------------------------- the printed report, exactly
def test_render_exact():
    rep = {
        "main": {"github_main": "g" * 40, "local_origin_main": "l" * 40, "ref": "r" * 40,
                 "method": "rebuilt", "warnings": ["W1"]},
        "checkers": {"path": "/m/tools", "head": "c" * 40, "dirty": [], "current": False,
                     "warnings": ["C1"]},
        "branches": [
            {"branch": "ok1", "tip": "a" * 40, "ready": True, "refusals": [], "notes": ["N1"],
             "steps": {"merge_main": {"clean": True}, "gate": {"ok": True, "rc": 0},
                       "pii": {"ok": True, "rc": 3, "hits": [], "ambiguous": ["x.py:widget"]},
                       "audit": {"ok": True, "rc": 0},
                       "suite": {"ok": True, "rc": None, "note": "skipped note"}}},
            {"branch": "bad1", "tip": "b" * 40, "ready": False, "refusals": ["R1"],
             "steps": {"pii": {"ok": True, "rc": 2, "hits": ["y.py: Tok"],
                               "ambiguous": ["y.py:gadget"]}}},
        ],
        "conflicts": [{"a": "ok1", "b": "bad1", "files": ["m.json"]}],
        "merge_order": {"first": ["c1"], "pairs": [{"a": "ok1", "b": "bad1", "files": ["m.json"]}]},
        "landing": [{"push": "P1", "compare_url": "U1", "pushed": True},
                    {"push": "P2", "compare_url": "U2", "pushed": False}],
        "all_ready": False,
    }
    expected = "\n".join([
        f"GitHub main: {'g' * 40}",
        f"local origin/main: {'l' * 40}",
        f"checked against: {'r' * 40} (rebuilt)",
        f"checkers: /m/tools at {'c' * 40} (NOT current main)",
        "!!! W1",
        "!!! C1",
        "",
        "READY      ok1  aaaaaaaa  merge_main=ok gate=ok(rc 0) pii=ok(rc 3) audit=ok(rc 0) suite=ok",
        "           note: N1",
        "           ambiguous PII (settled by audit record): x.py:widget",
        "           suite: skipped note",
        "NOT READY  bad1  bbbbbbbb  pii=ok(rc 2)",
        "           - R1",
        "           PII hits: y.py: Tok",
        "           ambiguous PII (UNSETTLED): y.py:gadget",
        "",
        "Pairwise conflicts:",
        "  ok1 x bad1: m.json",
        "",
        "Merge order (on GitHub, no rebase):",
        "  1. c1",
        "  then ok1, then bad1 (conflict in m.json; resolve the second after the first lands)",
        "A hand-resolved conflict is not landed until the merged file is checked on GitHub main:",
        "  - m.json: parses as JSON (python3 -m json.tool) and keeps every key from both sides",
        "",
        "scope: branches named on the command line | population 2 | included 1 | excluded: not ready 1",
        "Push commands and PR pages, one per ready branch (gh is read-only by design, so open each page and click Create):",
        "  P1  [already on GitHub at this tip]",
        "    U1",
        "  P2",
        "    U2",
        "",
        "NOT ALL READY",
    ])
    assert lb.render(rep) == expected


def test_render_exact_no_conflicts_github_down():
    rep = {"main": {"github_main": None, "local_origin_main": "l" * 40, "ref": "l" * 40,
                    "method": "fallback", "warnings": []},
           "checkers": {"path": "/m/tools", "head": "l" * 40, "dirty": [], "current": True,
                        "warnings": []},
           "branches": [{"branch": "ok1", "tip": "a" * 40, "ready": True, "refusals": [],
                         "steps": {"pii": {"ok": True, "rc": 0, "hits": [], "ambiguous": []},
                                   "suite": {"ok": False, "rc": 1}}}],
           "conflicts": [], "merge_order": {"first": ["ok1"], "pairs": []},
           "landing": [], "all_ready": True}
    assert lb.render(rep) == "\n".join([
        "GitHub main: UNREADABLE", f"local origin/main: {'l' * 40}",
        f"checked against: {'l' * 40} (fallback)",
        f"checkers: /m/tools at {'l' * 40} (current)", "",
        "READY      ok1  aaaaaaaa  pii=ok(rc 0) suite=FAIL(rc 1)", "",
        "Pairwise conflicts: none", "",
        "Merge order (on GitHub, no rebase):", "  1. ok1", "",
        "scope: branches named on the command line | population 1 | included 1 | excluded: not ready 0",
        "Push commands and PR pages, one per ready branch (gh is read-only by design, so open each page and click Create):",
        "", "ALL READY"])


@pytest.mark.parametrize("files,line", [
    (["a.json"], "  - a.json: parses as JSON (python3 -m json.tool) and keeps every key from both sides"),
    (["b.py"], "  - b.py: keeps both sides' changes and its tests pass"),
])
def test_post_merge_check_lines(files, line):
    out = lb.post_merge_checks([{"a": "x", "b": "y", "files": files}])
    assert out[1] == line and len(out) == 2
    assert lb.post_merge_checks([]) == []


def test_cli_messages_and_script_entry(repo, tmp_path, capsys):
    assert lb.main([]) == 2
    assert "usage: land_branch.py" in capsys.readouterr().err
    plain = tmp_path / "plain"
    plain.mkdir()
    assert lb.main(["--repo-root", str(plain), "x"]) == 2
    assert f"not a git repository: {plain}" in capsys.readouterr().err
    p = subprocess.run([sys.executable, str(Path(lb.__file__)), "--repo-root", str(plain), "x"],
                       capture_output=True, text=True)
    assert p.returncode == 2 and "not a git repository" in p.stderr


def test_cli_prints_the_report(repo, monkeypatch, capsys):
    branch(repo, "ok1", {"f.py": "x = 1\n"})
    describe_checkable(repo, "ok1")
    monkeypatch.setattr(lb.check, "__defaults__", (False, gh_local_main(repo)))
    assert lb.main(["--repo-root", str(repo["root"]), "ok1"]) == 0
    assert capsys.readouterr().out.rstrip().endswith("ALL READY")


# ---------------------------------------------------------------- mutation round 2 survivors
@pytest.mark.parametrize("text,reason", [
    ("ok line\nBLOCKED: first why\nBLOCKED: second\n  Fix: x", "BLOCKED: first why"),
    ("\n  first plain line\nlast", "first plain line"),
    ("", "(no output)"),
])
def test_gate_reason(text, reason):
    assert lb.gate_reason(text) == reason


def test_passing_gate_has_no_reason(repo):
    branch(repo, "feat", {"f.py": "x = 1\n"})
    r = by_name(lb.check(repo["root"], ["feat"], gh=gh_local_main(repo)))["feat"]
    assert r["steps"]["gate"]["reason"] is None


def test_failed_merge_base_never_falls_through_to_head(repo):
    # With the merge-base empty, `..tip` would mean HEAD..tip and list the branch's files.
    _, tip = branch(repo, "feat", {"f.py": "x = 1\n"})
    assert lb.changed_files(repo["root"], "no-such-ref", tip) == []
    assert lb.commit_subjects(repo["root"], "no-such-ref", tip) == []
    assert lb.changed_files(repo["root"], repo["base"], tip) == ["f.py"]
    assert lb.commit_subjects(repo["root"], repo["base"], tip) == ["feat"]


@pytest.mark.parametrize("mode", ["clean", "private", "ambiguous"])
def test_ok_pii_scan_carries_no_error(repo, monkeypatch, mode):
    wt, _ = branch(repo, "feat", {"f.py": "x = 1\n"})
    monkeypatch.setenv("LB_PII_MODE", mode)
    res = lb.pii_scan(repo["root"] / "tools", wt, ["f.py"])
    assert res["ok"] is True and "error" not in res


def test_readable_github_adds_no_warning(repo):
    branch(repo, "feat", {"f.py": "x = 1\n"})
    rep = lb.check(repo["root"], ["feat"], gh=gh_local_main(repo))
    assert rep["main"]["warnings"] == []


# ---------------------------------------------------------------- cross-model round 1
def short_(sha):
    return sha[:8]


def test_branch_cannot_judge_itself_with_its_own_tools(repo, monkeypatch):
    """Codex r1 F1 (P0): a branch that rewrites its own audit, PII and suite tools must still
    be judged by the main checkout's copies."""
    forged_audit = "import sys\nsys.exit(0)\n"
    forged_pii = ("import json, sys\nsys.stdin.read()\nprint(json.dumps({'scanned': 1, "
                  "'hits': [], 'ambiguous_unresolved': []}))\n")
    branch(repo, "feat", {"tools/audit_pii_record.py": forged_audit,
                          "tools/check_public_pii.py": forged_pii,
                          "tools/suite_record.py": "import sys\nsys.exit(0)\n"})
    (repo["root"] / "tools" / "suite_record.py").write_text(SUITE_STUB)
    monkeypatch.setenv("LB_AUDIT_RC", "1")
    monkeypatch.setenv("LB_PII_MODE", "hit")
    monkeypatch.setenv("LB_SUITE_RC", "1")
    r = by_name(lb.check(repo["root"], ["feat"], want_suite=True, gh=gh_local_main(repo)))["feat"]
    assert not r["ready"]
    assert "audit_pii_record check rc 1" in r["refusals"]
    assert "PII denylist hits: 1" in r["refusals"]
    assert "suite_record check rc 1" in r["refusals"]
    trusted = str((repo["root"] / "tools").resolve())
    assert all(str(Path(r["steps"][k]["tool"]).resolve()).startswith(trusted)
               for k in ("audit", "suite"))


def test_trusted_tools_get_the_worktree_and_tip(repo):
    wt, tip = branch(repo, "feat", {"f.py": "x = 1\n"})
    (repo["root"] / "tools" / "suite_record.py").write_text(SUITE_STUB)
    lb.check(repo["root"], ["feat"], want_suite=True, gh=gh_local_main(repo))
    rows = [json.loads(x) for x in Path(os.environ["LB_ARGV_LOG"]).read_text().splitlines()]
    assert ["audit", "--repo-root", str(wt), "check", "--tip", tip] in rows
    assert ["pii", "--scan", "--stdin-paths", str(wt / "f.py")] in rows
    # Grok r2 F3 (C5): the check names the base it judged against, never local origin/main.
    assert ["suite", "check", "--tip", tip, "--base", repo["base"]] in rows


def test_trusted_tools_resolve_to_main_checkout_from_a_worktree(repo):
    wt, _ = branch(repo, "feat", {"f.py": "x = 1\n"})
    assert lb.trusted_tools(wt).resolve() == (repo["root"] / "tools").resolve()
    assert lb.trusted_tools(repo["tmp"]) is None      # never the candidate's own tools/


def test_unresolved_trusted_tools_refuse_every_checker(repo, monkeypatch):
    """Codex r2 F2: no fallback to the candidate's tools/ when the common dir is unknown."""
    branch(repo, "feat", {"f.py": "x = 1\n"})
    monkeypatch.setattr(lb, "trusted_tools", lambda root: None)
    rep = lb.check(repo["root"], ["feat"], want_suite=True, gh=gh_local_main(repo))
    r = by_name(rep)["feat"]
    assert [r["steps"][k]["error"] for k in ("audit", "pii", "suite")] == [lb.NO_TRUSTED] * 3
    assert "audit_pii_record check rc None" in r["refusals"]
    assert f"PII scan rc None: {lb.NO_TRUSTED}" in r["refusals"]
    assert "suite_record check rc None" in r["refusals"]
    c = rep["checkers"]
    assert (c["path"], c["current"], c["warnings"]) == (None, False, [lb.NO_TRUSTED])
    assert "checkers: UNRESOLVED at ? (NOT current main)" in lb.render(rep)


def test_unreadable_checker_tools_status_is_never_current(repo, monkeypatch):
    """Codex r2 F1: a failed git status on the checkers' tools/ must not read as clean."""
    real = lb.git
    monkeypatch.setattr(lb, "git", lambda a, c: (128, "", "index locked")
                        if a[:2] == ["--no-optional-locks", "status"] and a[-1] == "tools"
                        else real(a, c))
    c = lb.checker_provenance(repo["root"] / "tools", {"github_main": repo["base"]})
    assert c["current"] is False and c["dirty"] == []
    assert c["warnings"] == [f"could not inspect {repo['root']}/tools for uncommitted changes "
                             "(git status rc 128): index locked"]


def test_diverged_github_branch_is_refused_as_non_fast_forward(repo):
    _, side = branch(repo, "side", {"side.txt": "s\n"})
    branch(repo, "feat", {"f.py": "x = 1\n"})
    base_c = {repo["base"]: {"parents": [], "commit": {"tree": {"sha": "0" * 40}}}}
    for remote in (side, FAKE_SHA):
        r = by_name(lb.check(repo["root"], ["feat"],
                             gh=gh_for({"main": repo["base"], "feat": remote}, base_c)))["feat"]
        assert not r["ready"]
        assert any("rejected as non-fast-forward" in x and short_(remote) in x
                   for x in r["refusals"]), r["refusals"]


def test_fallback_against_stale_main_refuses_every_branch(repo):
    _, side = branch(repo, "side", {"side.txt": "s\n"})
    branch(repo, "feat", {"f.py": "x = 1\n"})
    rep = lb.check(repo["root"], ["feat"],
                   gh=gh_main_at(FAKE_SHA, [repo["base"], side], "1" * 40))
    assert rep["main"]["method"] == "fallback"
    r = by_name(rep)["feat"]
    assert any(x.startswith(f"checked against local origin/main {short_(repo['base'])}, not "
                            f"GitHub main {short_(FAKE_SHA)}") for x in r["refusals"])
    assert not rep["all_ready"] and rep["landing"] == []


def test_github_main_present_locally_is_not_stale(repo):
    branch(repo, "feat", {"f.py": "x = 1\n"})
    rep = lb.check(repo["root"], ["feat"], gh=gh_local_main(repo))
    assert rep["main"]["method"] == "local"
    assert by_name(rep)["feat"]["ready"]


def test_upstream_main_refused_even_without_a_tracking_ref(repo):
    wt, _ = branch(repo, "feat", {"f.py": "x = 1\n"})
    sh(wt, "config", "branch.feat.remote", "nosuchremote")
    sh(wt, "config", "branch.feat.merge", "refs/heads/main")
    r = by_name(lb.check(repo["root"], ["feat"], gh=gh_local_main(repo)))["feat"]
    assert r["upstream"] == "nosuchremote/main"
    assert any(x.startswith("upstream is nosuchremote/main") for x in r["refusals"])


def test_upstream_without_remote_config_is_local(repo):
    wt, _ = branch(repo, "feat", {"f.py": "x = 1\n"})
    sh(wt, "config", "branch.feat.merge", "refs/heads/main")
    assert lb.configured_upstream(wt, "feat") == "./main"


def test_gate_gets_the_push_url_not_the_fetch_url(repo):
    branch(repo, "feat", {"f.py": "x = 1\n"})
    sh(repo["root"], "remote", "set-url", "--push", "origin", "git@github.com:owner/repo-push.git")
    lb.check(repo["root"], ["feat"], gh=gh_local_main(repo))
    assert "url=git@github.com:owner/repo-push.git" in Path(os.environ["LB_HOOK_LOG"]).read_text()


def test_merge_check_rc1_without_a_tree_line_is_an_error(repo, monkeypatch):
    monkeypatch.setattr(lb, "git", lambda a, c: (1, "fatal: something odd\n", ""))
    m = lb.merge_check(repo["root"], "a", "b")
    assert m["clean"] is False and m["error"] == "merge-tree rc 1"


def test_status_runs_without_optional_locks(repo, monkeypatch):
    branch(repo, "feat", {"f.py": "x = 1\n"})
    seen = []
    real = lb.git
    monkeypatch.setattr(lb, "git", lambda a, c: (seen.append(a), real(a, c))[1])
    lb.check(repo["root"], ["feat"], gh=gh_local_main(repo))
    assert ["--no-optional-locks", "status", "--porcelain", "--untracked-files=no"] in seen


# ---------------------------------------------------------------- checker provenance (b2, r2 bar)
def test_checkers_current_when_main_checkout_is_github_main(repo):
    branch(repo, "feat", {"f.py": "x = 1\n"})
    rep = lb.check(repo["root"], ["feat"], gh=gh_local_main(repo))
    c = rep["checkers"]
    assert (c["head"], c["current"], c["warnings"], c["dirty"]) == (repo["base"], True, [], [])
    body = _decode(rep["landing"][0]["compare_url"])[1]["body"]
    assert f"(checkers at {short_(repo['base'])})" in body
    assert "NOT current" not in lb.render(rep)


def test_checkers_behind_github_main_warn_and_say_so_in_pr_text(repo):
    _, side = branch(repo, "side", {"side.txt": "s\n"})
    tree = sh(repo["root"], "merge-tree", "--write-tree", repo["base"], side).splitlines()[0]
    branch(repo, "feat", {"f.py": "x = 1\n"})
    rep = lb.check(repo["root"], ["feat"], gh=gh_main_at(FAKE_SHA, [repo["base"], side], tree))
    c = rep["checkers"]
    assert c["current"] is False
    assert c["warnings"] == [
        f"checkers (audit, PII, suite) ran from {repo['root']} at {short_(repo['base'])}, not "
        f"GitHub main {short_(FAKE_SHA)}: those results come from that older or different copy"]
    out = lb.render(rep)
    assert f"!!! {c['warnings'][0]}" in out and "(NOT current main)" in out
    body = _decode(rep["landing"][0]["compare_url"])[1]["body"]
    assert f"checkers at {short_(repo['base'])}, NOT current main" in body


def test_checkers_with_uncommitted_tool_changes_warn(repo):
    branch(repo, "feat", {"f.py": "x = 1\n"})
    p = repo["root"] / "tools" / "audit_pii_record.py"
    p.write_text(p.read_text() + "# local edit\n")
    c = lb.check(repo["root"], ["feat"], gh=gh_local_main(repo))["checkers"]
    assert c["dirty"] == ["tools/audit_pii_record.py"] and c["current"] is False
    assert c["warnings"] == [f"checkers ran with uncommitted changes in {repo['root']}/tools: "
                             "tools/audit_pii_record.py"]


def test_checkers_outside_a_repo_are_never_current(tmp_path):
    c = lb.checker_provenance(tmp_path / "tools", {"github_main": "a" * 40, "ref": "b" * 40})
    assert c["head"] is None and c["current"] is False
    assert "at ?, not GitHub main aaaaaaaa" in c["warnings"][0]


def test_module_loads_by_path_without_tools_on_sys_path(tmp_path):
    """The count_report import must not depend on the caller's sys.path (mutation r7)."""
    code = ("import importlib.util, sys; "
            f"spec = importlib.util.spec_from_file_location('lbx', {str(Path(lb.__file__))!r}); "
            "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); "
            "print(m.format_line('x', 1, 1, {}))")
    p = subprocess.run([sys.executable, "-I", "-c", code], cwd=tmp_path,
                       capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    assert p.stdout.strip() == "scope: x | population 1 | included 1 | excluded: none"


# ================================================================ --merge-push (2026-11-18)
# Nick's rulings: no PRs; allowlist conflicts resolved by allowlist_merge, any other conflict
# holds that branch; SSH fetch only (stale main prints the fetch command); full suite on the
# final merged tree, 0 failures. Brief: output/overnight-merge-back/111826-merge-push-build-brief.md
import merge_chain as mc  # noqa: E402

MP_HOOK = """#!/bin/bash
in="$(cat)"
printf '%s\\n' "$in" >> "$LB_HOOK_LOG"
case "$in" in
  *refs/heads/main*)
    root="$(git rev-parse --show-toplevel)"
    { echo "PUSHGATE root=$root url=$2 stdin=$in"
      cat "$root/tools/.cross-model-ledger.jsonl" 2>/dev/null
      cat "$root/tools/.audit-pii-ledger.jsonl" 2>/dev/null; } >> "$LB_PUSH_LOG"
    if [ "${LB_PUSH_GATE_RC:-0}" != 0 ]; then echo "BLOCKED: stub push gate says no" >&2; fi
    exit "${LB_PUSH_GATE_RC:-0}";;
esac
exit "${LB_GATE_RC:-0}"
"""
GOOD_BODY = "## Summary\n- does the thing\n\n" + lb.PR_FOOTER + "\n"


@pytest.fixture
def mp(repo, monkeypatch):
    """repo plus a tracked hook identical to the installed one, gitignored ledgers, a
    denylist, and a suite stub: a main checkout whose checkers are current."""
    root = repo["root"]
    (root / ".gitignore").write_text("tools/.*\noutput/\n")
    (root / "tools" / "hooks").mkdir(exist_ok=True)
    (root / "tools" / "hooks" / "pre-push").write_text(MP_HOOK)
    (root / "tools" / "hooks" / "pre-push").chmod(0o755)
    (root / "tools" / "suite_record.py").write_text(SUITE_STUB)
    sh(root, "add", "-A")
    sh(root, "commit", "-qm", "checkers")
    base = sh(root, "rev-parse", "HEAD")
    sh(root, "update-ref", "refs/remotes/origin/main", base)
    repo["base"] = base
    installed = Path(sh(root, "rev-parse", "--path-format=absolute", "--git-path", "hooks")) / "pre-push"
    installed.write_text(MP_HOOK)
    (root / "tools" / ".pii-denylist.txt").write_text("Realname\n")
    monkeypatch.setenv("LB_PUSH_LOG", str(repo["tmp"] / "push.log"))
    monkeypatch.delenv("LB_PUSH_GATE_RC", raising=False)
    return repo


def describe(repo, name, title=None, body=GOOD_BODY):
    d = repo["root"] / "output" / "landing-descriptions"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{name}.md").write_text(f"{title or 'Add ' + name}\n\n{body}")


def describe_checkable(repo, name):
    """A good description plus the denylist check_description reads (as the mp fixture has)."""
    describe(repo, name)
    (repo["root"] / "tools" / ".pii-denylist.txt").write_text("Realname\n")


def ready_branch(repo, name, files):
    wt, tip = branch(repo, name, files)
    describe(repo, name)
    return wt, tip


PF_OK = {"ok": True, "runs": [], "failing": [], "data_changed": [], "problem": None,
         "duration_s": 0.1}


def run_mp(repo, names, dry_run=True, **kw):
    kw.setdefault("busy", lambda: [])
    kw.setdefault("run_preflight", lambda main: PF_OK)   # the real one: tests below
    if dry_run:     # a dry run judges with the tools next to land_branch.py; use the stubs
        kw.setdefault("checkers", repo["root"] / "tools")
    kw.setdefault("gh", gh_local_main(repo))
    # Target (a): a dry run prints push commands only after the suite ran on the chain's
    # merged tree, so the helper runs the fixture's suite stub unless a test says otherwise.
    kw.setdefault("want_suite", True)
    return lb.merge_push(repo["root"], names, dry_run=dry_run, **kw)


def held(rep):
    return {h["branch"]: h["reasons"] for h in rep["held"]}


def test_mp_dry_run_builds_a_verified_chain_and_one_push_command(mp):
    _, t1 = ready_branch(mp, "one", {"one.py": "x = 1\n"})
    _, t2 = ready_branch(mp, "two", {"two.py": "y = 2\n"})
    rep = run_mp(mp, ["one", "two"])
    assert rep["ok"], rep
    assert [b["branch"] for b in rep["built"]] == ["one", "two"]
    chain = mc.walk(mp["root"], mp["base"], rep["chain_tip"])
    assert [m.p2 for m in chain] == [t1, t2]
    root = mp["root"]
    assert rep["commands"] == [
        f"! git -C {root} push origin {rep['chain_tip']}:refs/heads/main",
        lb.ff_main_command(root, rep["chain_tip"]),
        f"! PYTHONIOENCODING=utf-8 python3 {root}/tools/land_branch.py --verify-landed "
        f"{mp['base']}..{rep['chain_tip']}",
    ]
    assert sum("push origin" in c for c in rep["commands"]) == 1


def test_mp_merge_message_is_the_reviewed_description(mp):
    _, t1 = ready_branch(mp, "one", {"one.py": "x = 1\n"})
    describe(mp, "one", title="Add the one feature")
    rep = run_mp(mp, ["one"])
    msg = sh(mp["root"], "log", "-1", "--format=%B", rep["chain_tip"])
    assert msg.splitlines()[0] == "Add the one feature"
    assert "- does the thing" in msg
    assert f"Merge-push: one {t1}" in msg
    assert msg.rstrip().endswith(lb.PR_FOOTER)


def test_mp_push_gate_gets_main_refspec_line_and_push_url(mp):
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    rep = run_mp(mp, ["one"])
    log = Path(os.environ["LB_PUSH_LOG"]).read_text()
    tip = rep["chain_tip"]
    assert f"stdin={tip} {tip} refs/heads/main {mp['base']}" in log
    assert "url=git@github.com:owner/repo.git" in log
    assert rep["gate"]["ok"] is True


def test_mp_gate_block_refuses_with_reason(mp, monkeypatch):
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    # The CHAIN preview's block is under test; the per-branch step runs the same stub on a
    # one-branch merge since 2026-11-27, so it is held ok here.
    monkeypatch.setattr(lb, "base_gate", lambda *a, **k: {"ok": True, "rc": 0})
    monkeypatch.setenv("LB_PUSH_GATE_RC", "1")
    rep = run_mp(mp, ["one"])
    assert not rep["ok"]
    assert rep["commands"] == []
    assert any("BLOCKED: stub push gate says no" in r for r in rep["refusals"])


def test_mp_holds_branch_without_description_and_lands_rest(mp):
    branch(mp, "nodesc", {"n.py": "n = 1\n"})
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    rep = run_mp(mp, ["nodesc", "one"])
    assert rep["ok"]
    assert [b["branch"] for b in rep["built"]] == ["one"]
    assert any("no reviewed description" in r for r in held(rep)["nodesc"])


@pytest.mark.parametrize("title,body,why", [
    ("x" * 73, GOOD_BODY, "longer than 72"),
    (" Leading space", GOOD_BODY, "whitespace"),
    ("Has an em dash — here", GOOD_BODY, "em dash"),
    ("Fine title", "## Summary\n- no footer\n", "footer"),
    ("Fine title", lb.PR_FOOTER + "\n", "body"),
    ("Mentions Realname", GOOD_BODY, "denylist"),
])
def test_mp_description_checks_hold_the_branch(mp, title, body, why):
    branch(mp, "one", {"one.py": "x = 1\n"})
    describe(mp, "one", title=title, body=body)
    rep = run_mp(mp, ["one"])
    assert rep["built"] == []
    assert any(why in r for r in held(rep)["one"]), held(rep)


def test_mp_description_check_holds_when_no_denylist(mp):
    (mp["root"] / "tools" / ".pii-denylist.txt").unlink()
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    rep = run_mp(mp, ["one"])
    assert any("denylist" in r for r in held(rep)["one"])


def test_mp_not_ready_branch_is_held_with_its_refusals(mp):
    wt, _ = ready_branch(mp, "dirty", {"d.py": "d = 1\n"})
    (wt / "d.py").write_text("changed\n")
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    rep = run_mp(mp, ["dirty", "one"])
    assert [b["branch"] for b in rep["built"]] == ["one"]
    assert any("uncommitted changes" in r for r in held(rep)["dirty"])


def test_mp_real_conflict_holds_the_later_branch_only(mp):
    ready_branch(mp, "first", {"shared.json": '{\n  "a": 2\n}\n'})
    ready_branch(mp, "second", {"shared.json": '{\n  "a": 3\n}\n'})
    rep = run_mp(mp, ["first", "second"])
    assert rep["ok"]
    assert [b["branch"] for b in rep["built"]] == ["first"]
    assert any("shared.json" in r for r in held(rep)["second"])


def test_mp_allowlist_conflict_is_resolved_not_held(mp):
    a = mc.ALLOWLIST
    ready_branch(mp, "one", {a: '{\n  "k::one": "r1"\n}\n'})
    ready_branch(mp, "two", {a: '{\n  "k::two": "r2"\n}\n'})
    rep = run_mp(mp, ["one", "two"])
    assert rep["ok"], rep
    assert [b["resolved_allowlist"] for b in rep["built"]] == [False, True]
    text = sh(mp["root"], "show", f"{rep['chain_tip']}:{a}")
    assert json.loads(text) == {"k::one": "r1", "k::two": "r2"}
    assert rep["verify_resolved"] == [a]


def test_mp_allowlist_conflict_with_main_is_not_a_refusal(mp):
    a = mc.ALLOWLIST
    root = mp["root"]
    (root / a).write_text('{\n  "k::main": "rm"\n}\n')
    sh(root, "add", a)
    sh(root, "commit", "-qm", "main allowlist")
    old_base = mp["base"]
    # the branch forks BEFORE main added its key, so its own key conflicts with main's lines
    mp["base"] = old_base
    _, tip = ready_branch(mp, "one", {a: '{\n  "k::one": "r1"\n}\n'})
    new_main = sh(root, "rev-parse", "HEAD")
    sh(root, "update-ref", "refs/remotes/origin/main", new_main)
    mp["base"] = new_main
    rep = run_mp(mp, ["one"], gh=gh_main_at(new_main, [old_base], sh(root, "rev-parse", f"{new_main}^{{tree}}")))
    assert rep["ok"], rep
    assert json.loads(sh(root, "show", f"{rep['chain_tip']}:{a}")) == {"k::main": "rm", "k::one": "r1"}


def test_mp_refuses_when_github_main_is_not_local_and_prints_fetch(mp):
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    rep = run_mp(mp, ["one"], gh=gh_main_at(FAKE_SHA, [mp["base"], FAKE_SHA]))
    assert not rep["ok"]
    assert rep["commands"] == []
    assert rep["fetch_command"] == f"! git -C {mp['root']} fetch origin main"
    assert any("not in the local object store" in r for r in rep["refusals"])


def test_mp_refuses_when_another_push_is_running(mp):
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    rep = run_mp(mp, ["one"], busy=lambda: ["4242 00:03 ssh git@github.com git-receive-pack"])
    assert not rep["ok"]
    assert any("another push" in r and "4242" in r for r in rep["refusals"])


def test_busy_processes_matches_pushes_and_github_ssh_only():
    ps = ("  PID ELAPSED COMMAND\n"
          "  101 00:05 ssh git@github.com git-receive-pack 'o/r.git'\n"
          "  102 00:01 git push origin main\n"
          "  103 00:01 git -C /x fetch origin main\n"
          "  104 00:09 /Applications/Secretive.app/.../SecretAgent\n"
          "  105 00:01 vim notes-about-git-push.md\n"
          "  106 00:01 python3 land_branch.py --merge-push\n")
    got = lb.busy_processes(ps_output=ps)
    assert [ln.split()[0] for ln in got] == ["101", "102", "103"]


def test_mp_real_refuses_when_checkers_are_not_current(mp):
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    (mp["root"] / "tools" / "suite_record.py").write_text("# edited\n")
    rep = run_mp(mp, ["one"], dry_run=False)
    assert not rep["ok"]
    assert any("checkers" in r for r in rep["refusals"])


def test_mp_dry_run_does_not_need_current_checkers(mp):
    """A dry run judges with the tools next to land_branch.py, so a new gate can be tried
    before it lands; the main checkout's tools being behind is not a reason to refuse."""
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    (mp["root"] / "tools" / "suite_record.py").write_text("# edited\n")
    rep = run_mp(mp, ["one"], dry_run=True)
    assert not any("checkers" in r for r in rep["refusals"]), rep["refusals"]
    assert [b["branch"] for b in rep["built"]] == ["one"]


def test_mp_real_refuses_when_installed_hook_differs_from_tracked(mp):
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    installed = Path(sh(mp["root"], "rev-parse", "--path-format=absolute", "--git-path",
                        "hooks")) / "pre-push"
    installed.write_text(MP_HOOK + "# older copy\n")
    rep = run_mp(mp, ["one"], dry_run=False)
    assert not rep["ok"]
    assert any("install.sh" in r for r in rep["refusals"])


def _rows(path):
    return [json.loads(x) for x in Path(path).read_text().splitlines() if x.strip()]


def seed_branch_ledgers(wt, tip):
    tree_ = sh(wt, "rev-parse", f"{tip}^{{tree}}")
    review = {"report": "r.md", "model": "codex", "recorded": "2026-11-18T10:00:00+00:00",
              "tree": tree_, "paths": ["one.py"], "findings": []}
    audit = {"kind": "audit", "verdict": "clean", "tree": tree_, "tip": tip,
             "recorded": "2026-11-18T10:00:00+00:00"}
    (wt / "tools" / ".cross-model-ledger.jsonl").write_text(json.dumps(review) + "\n")
    (wt / "tools" / ".audit-pii-ledger.jsonl").write_text(json.dumps(audit) + "\n")
    return review, audit


def test_mp_dry_run_previews_with_backfill_but_writes_nothing(mp):
    wt, tip = ready_branch(mp, "one", {"one.py": "x = 1\n"})
    review, audit = seed_branch_ledgers(wt, tip)
    main_ledger = mp["root"] / "tools" / ".cross-model-ledger.jsonl"
    rep = run_mp(mp, ["one"])
    assert rep["ok"]
    assert not main_ledger.exists()
    assert not (mp["root"] / "tools" / ".audit-pii-ledger.jsonl").exists()
    log = Path(os.environ["LB_PUSH_LOG"]).read_text()
    assert review["tree"] in log and '"copied_from"' in log
    assert rep["backfill"] == {"cross": 1, "audit": 1, "written": False}


def test_mp_real_run_backfills_once_and_runs_suite_on_chain_tip(mp):
    wt, tip = ready_branch(mp, "one", {"one.py": "x = 1\n"})
    review, audit = seed_branch_ledgers(wt, tip)
    rep = run_mp(mp, ["one"], dry_run=False)
    assert rep["ok"], rep
    main_tools = mp["root"] / "tools"
    rows = _rows(main_tools / ".cross-model-ledger.jsonl")
    assert len(rows) == 1 and rows[0]["tree"] == review["tree"]
    assert rows[0]["copied_from"] == str(wt)
    arows = _rows(main_tools / ".audit-pii-ledger.jsonl")
    assert len(arows) == 1 and arows[0]["tree"] == audit["tree"]
    run_mp(mp, ["one"], dry_run=False)                       # idempotent
    assert len(_rows(main_tools / ".cross-model-ledger.jsonl")) == 1
    assert len(_rows(main_tools / ".audit-pii-ledger.jsonl")) == 1
    argv = [json.loads(x) for x in Path(os.environ["LB_ARGV_LOG"]).read_text().splitlines()]
    # --wait: the landing suite queues behind a builder's suite (suite_record's lock, C2).
    assert ["suite", "run", "--branch", rep["chain_tip"], "--base", mp["base"],
            "--wait", str(lb.SUITE_WAIT_S), "--repo-root", str(mp["root"])] in argv


def test_mp_suite_failure_refuses_and_shows_output(mp, monkeypatch):
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    monkeypatch.setenv("LB_SUITE_RC", "1")
    rep = run_mp(mp, ["one"], dry_run=False)
    assert not rep["ok"]
    assert rep["commands"] == []
    assert rep["suite"]["ok"] is False and "rc" in rep["suite"]
    assert any("suite" in r for r in rep["refusals"])


def test_mp_nothing_built_is_not_ok(mp):
    branch(mp, "nodesc", {"n.py": "n = 1\n"})
    rep = run_mp(mp, ["nodesc"])
    assert not rep["ok"] and rep["chain_tip"] is None and rep["commands"] == []


def test_render_merge_push_lists_built_held_and_commands(mp):
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    branch(mp, "nodesc", {"n.py": "n = 1\n"})
    rep = run_mp(mp, ["one", "nodesc"])
    text = lb.render_merge_push(rep)
    assert "BUILT  one" in text and "HELD   nodesc" in text
    assert text.count("push origin") == 1
    assert "DRY RUN" in text


def test_cli_merge_push_and_verify_landed_flags(mp, monkeypatch, capsys):
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    monkeypatch.setattr(lb, "gh_json", gh_local_main(mp))
    monkeypatch.setattr(lb, "busy_processes", lambda: [])
    real = lb.merge_push
    monkeypatch.setattr(lb, "merge_push", lambda *a, **k: real(
        *a, **{**k, "checkers": mp["root"] / "tools", "run_preflight": lambda m: PF_OK}))
    # --suite: since Target (a) (2026-11-29) a dry run prints a push only after the suite
    # ran on the merged tree; test_cli_dry_run_without_suite_prints_no_push_command covers
    # the dry run without it.
    rc = lb.main(["--repo-root", str(mp["root"]), "--merge-push", "--dry-run", "--suite", "one"])
    assert rc == 0
    assert "push origin" in capsys.readouterr().out
    assert lb.main(["--repo-root", str(mp["root"]), "--dry-run", "one"]) == 2


# ---------------------------------------------------------------- --verify-landed
def gh_landed(heads_main, behind: dict, allow_text=None):
    def gh(path, root, paginate=False):
        if "/compare/" in path:
            tip = path.split("/compare/")[1].split("...")[0]
            return {"behind_by": behind.get(tip, 0)}
        if "/contents/" in path and allow_text is not None:
            import base64
            return {"encoding": "base64",
                    "content": base64.b64encode(allow_text.encode()).decode()}
        raise RuntimeError("404 " + path)
    return gh


def built_chain(mp, allow=False):
    a = mc.ALLOWLIST
    files1 = {a: '{\n  "k::one": "r1"\n}\n'} if allow else {"one.py": "x = 1\n"}
    files2 = {a: '{\n  "k::two": "r2"\n}\n'} if allow else {"two.py": "y = 2\n"}
    ready_branch(mp, "one", files1)
    ready_branch(mp, "two", files2)
    return run_mp(mp, ["one", "two"])


def test_verify_landed_ok_appends_landing_record(mp):
    rep = built_chain(mp)
    wsdir = mp["root"] / "data" / "workstreams"
    wsdir.mkdir(parents=True)
    (wsdir / "orchestration.md").write_text("# Orchestration\n")
    res = lb.verify_landed(mp["root"], f"{mp['base']}..{rep['chain_tip']}",
                           gh=gh_landed(rep["chain_tip"], {}))
    assert res["ok"], res
    text = (wsdir / "orchestration.md").read_text()
    assert text.startswith("# Orchestration\n")
    assert "merge-push landed 2 branch(es)" in text
    assert "one" in text and "two" in text and rep["chain_tip"] in text


def test_verify_landed_not_landed_writes_nothing(mp):
    rep = built_chain(mp)
    wsdir = mp["root"] / "data" / "workstreams"
    wsdir.mkdir(parents=True)
    (wsdir / "orchestration.md").write_text("# Orchestration\n")
    tip2 = rep["built"][1]["tip"]
    res = lb.verify_landed(mp["root"], f"{mp['base']}..{rep['chain_tip']}",
                           gh=gh_landed(rep["chain_tip"], {tip2: 1}))
    assert not res["ok"]
    assert any(tip2[:8] in p for p in res["problems"])
    assert (wsdir / "orchestration.md").read_text() == "# Orchestration\n"


def test_verify_landed_checks_resolved_allowlist_on_github(mp):
    rep = built_chain(mp, allow=True)
    (mp["root"] / "data" / "workstreams").mkdir(parents=True)
    (mp["root"] / "data" / "workstreams" / "orchestration.md").write_text("")
    good = sh(mp["root"], "show", f"{rep['chain_tip']}:{mc.ALLOWLIST}") + "\n"
    rng = f"{mp['base']}..{rep['chain_tip']}"
    assert lb.verify_landed(mp["root"], rng, gh=gh_landed(None, {}, good))["ok"]
    bad = lb.verify_landed(mp["root"], rng, gh=gh_landed(None, {}, '{"k::one": "r1"}'))
    assert not bad["ok"] and any(mc.ALLOWLIST in p for p in bad["problems"])
    broken = lb.verify_landed(mp["root"], rng, gh=gh_landed(None, {}, '{"k::one": '))
    assert not broken["ok"]


def test_verify_landed_rejects_a_range_that_is_not_a_chain(mp):
    _, tip = branch(mp, "plain", {"p.py": "p = 1\n"})
    res = lb.verify_landed(mp["root"], f"{mp['base']}..{tip}", gh=gh_landed(None, {}))
    assert not res["ok"]


# ---------------------------------------------------------------- merge-push edge cases
def test_check_notes_an_allowlist_only_main_conflict(mp):
    a = mc.ALLOWLIST
    root = mp["root"]
    (root / a).write_text('{\n  "k::main": "rm"\n}\n')
    sh(root, "add", a)
    sh(root, "commit", "-qm", "main allowlist")
    _, tip = ready_branch(mp, "one", {a: '{\n  "k::one": "r1"\n}\n'})
    new_main = sh(root, "rev-parse", "HEAD")
    sh(root, "update-ref", "refs/remotes/origin/main", new_main)
    gh = gh_main_at(new_main, [mp["base"]], sh(root, "rev-parse", f"{new_main}^{{tree}}"))
    r = by_name(lb.check(root, ["one"], gh=gh, allowlist_ok=True))["one"]
    assert r["notes"] == [f"conflicts with main only in {a}; --merge-push resolves it by key"]
    plain = by_name(lb.check(root, ["one"], gh=gh))["one"]
    assert any("conflicts with main" in x for x in plain["refusals"])


def test_busy_processes_reads_ps_and_reports_a_ps_failure(monkeypatch):
    ps = "  PID ELAPSED COMMAND\n  101 00:05 git push origin main\n  102 00:01 vim x\n"
    monkeypatch.setattr(lb, "run", lambda cmd, **kw: (0, ps, ""))
    assert lb.busy_processes() == ["101 00:05 git push origin main"]
    monkeypatch.setattr(lb, "run", lambda cmd, **kw: (1, "", "boom"))
    assert lb.busy_processes() == ["? ps failed rc 1: cannot tell whether a push is running"]


@pytest.mark.parametrize("text,why", [
    ("", "description has no title line"),
    ("\n\n## Summary\n- x\n\n" + lb.PR_FOOTER + "\n", "description has no title line"),
    ("Title\nnot blank\n## Summary\n" + lb.PR_FOOTER + "\n", "line 2 of the description must be blank"),
    ("Title only", "line 2 of the description must be blank"),
])
def test_check_description_title_and_blank_line(mp, text, why):
    d = mp["root"] / lb.DESC_DIR
    d.mkdir(parents=True, exist_ok=True)
    (d / "one.md").write_text(text)
    desc, probs = lb.check_description(mp["root"], "one")
    assert desc is None and why in probs


def test_check_description_good_text_has_no_problems(mp):
    describe(mp, "one")
    desc, probs = lb.check_description(mp["root"], "one")
    assert probs == [] and desc == "Add one\n\n" + GOOD_BODY


def test_jsonl_skips_bad_lines_and_non_objects(tmp_path):
    p = tmp_path / "l.jsonl"
    p.write_text('{"a": 1}\nnot json\n[1, 2]\n"s"\n{"b": 2}\n')
    assert lb._jsonl(p) == [{"a": 1}, {"b": 2}]
    assert lb._jsonl(tmp_path / "missing.jsonl") == []


def test_backfill_dedups_across_worktrees_and_keeps_distinct_audit_rows(mp):
    wt1, tip1 = ready_branch(mp, "one", {"one.py": "x = 1\n"})
    wt2, _ = ready_branch(mp, "two", {"two.py": "y = 2\n"})
    review, audit = seed_branch_ledgers(wt1, tip1)
    audit2 = {**audit, "recorded": "2026-11-18T11:00:00+00:00"}
    for wt in (wt1, wt2):
        (wt / "tools" / ".cross-model-ledger.jsonl").write_text(json.dumps(review) + "\n")
        (wt / "tools" / ".audit-pii-ledger.jsonl").write_text(
            json.dumps(audit) + "\n" + json.dumps(audit2) + "\n"
            + json.dumps({**audit, "verdict": "findings", "recorded": "x"}) + "\n")
    cross, aud = lb.collect_backfill(mp["root"], [{"worktree": str(wt1)}, {"worktree": str(wt2)}])
    assert len(cross) == 1 and cross[0]["copied_from"] == str(wt1)
    assert [r["recorded"] for r in aud] == [audit["recorded"], audit2["recorded"]]


def test_mp_holds_a_branch_main_gate_blocks_per_branch(mp, monkeypatch):
    """Since 2026-11-27 the per-branch step judges like the chain, so a branch main's gate
    blocks is HELD before the chain is built, with the gate's own reason."""
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    monkeypatch.setenv("LB_PUSH_GATE_RC", "1")
    rep = run_mp(mp, ["one"])
    assert held(rep)["one"] == ["push gate rc 1: BLOCKED: stub push gate says no"]
    assert rep["refusals"] == ["nothing to land: every branch is held"]
    assert rep["commands"] == []


def test_write_backfill_with_no_audit_rows_creates_no_audit_ledger(mp):
    lb.write_backfill(mp["root"], [], [])
    assert not (mp["root"] / "tools" / ".audit-pii-ledger.jsonl").exists()


def test_preview_gate_reads_main_ledgers_without_copying_them_and_cleans_up(mp, monkeypatch, tmp_path):
    """S2d (2026-11-25): the preview worktree is a linked worktree of the same repo, so its
    gate reads main's ledgers through git's common dir (cross_model_gate.read_gate_ledger,
    audit_pii_record.has_clean_record); copying them in was a second path to the same rows.
    Only the backfill rows main lacks are written into the preview's own copy."""
    import cross_model_gate as gate
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    main_row = {"report": "main.md", "model": "codex", "tree": "f" * 40, "findings": []}
    (mp["root"] / "tools" / ".cross-model-ledger.jsonl").write_text(json.dumps(main_row) + "\n")
    seen = {}
    real_add = lb.git

    def spy(args, cwd):
        out = real_add(args, cwd)
        if args[:2] == ["worktree", "add"]:
            seen["main"] = gate.main_checkout_of(Path(args[-2]))
        return out
    monkeypatch.setattr(lb, "git", spy)
    scratch = tmp_path / "tmpdirs"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    rep = run_mp(mp, ["one"])
    assert rep["ok"], rep
    assert '"report": "main.md"' not in Path(os.environ["LB_PUSH_LOG"]).read_text()
    assert seen["main"] == Path(mp["root"]).resolve()
    assert list(scratch.iterdir()) == []
    assert "merge-push-preview" not in sh(mp["root"], "worktree", "list")


def test_preview_gate_marks_the_hook_run_as_a_preview(mp, monkeypatch):
    """standin-1205 r2 F1: the preview runs the real pre-push hook for a push that has not
    happened, so it sets cross_model_gate.PREVIEW_ENV and the gate records no sole push."""
    import cross_model_gate as gate
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    hook_envs = []
    real_run = lb.run

    def spy(cmd, cwd=None, stdin=None, timeout=600, extra_env=None):
        if cmd[:1] == ["bash"] and str(cmd[1]).endswith("hooks/pre-push"):
            hook_envs.append(dict(extra_env or {}))
        return real_run(cmd, cwd=cwd, stdin=stdin, timeout=timeout, extra_env=extra_env)
    monkeypatch.setattr(lb, "run", spy)
    run_mp(mp, ["one"])
    assert hook_envs and all(e.get(gate.PREVIEW_ENV) == "1" for e in hook_envs)


def test_preview_gate_reports_a_bad_base_and_a_missing_hook(mp, tmp_path):
    root = mp["root"]
    bad = lb.preview_gate(root, root, root / "tools", FAKE_SHA, mp["base"], "u", [], [])
    assert bad["ok"] is False and bad["rc"] is None
    assert bad["reason"].startswith("preview worktree:")
    nohook = tmp_path / "checkers"
    nohook.mkdir()
    got = lb.preview_gate(root, root, nohook, mp["base"], mp["base"], "u", [], [])
    assert got == {"rc": None, "ok": False, "reason": f"no hook at {nohook}/hooks/pre-push"}


# ================================================================ base gate per branch (2026-11-27)
# Nick's ruling (orchestration.md 09:27): the per-branch push-gate check judges each branch
# with the BASE's gate, the main checkout's tools/, never the branch's own copy. Before this a
# branch cut before a gate change (the Fable stand-in, bdec4567) was HELD by its own old gate
# while main's gate passed it, and a branch that edits tools/cross_model_gate.py judged itself.
GJ_HOOK = """#!/bin/bash
root="$(git rev-parse --show-toplevel)"
in="$(cat)"
echo "root=$root in=$in" >> "$LB_GJ_LOG"
set -- $in
echo "diff=$(git diff --name-only "$4..$2" 2>/dev/null | tr '\n' ',')" >> "$LB_GJ_LOG"
PYTHONIOENCODING=utf-8 python3 "$root/tools/cross_model_gate.py"
"""
GATE_PASS = "print('main gate: pass')\n"
GATE_MAIN_BLOCK = "import sys\nprint('BLOCKED: main gate says no', file=sys.stderr)\nsys.exit(1)\n"
GATE_OWN_PASS = "print('own gate: pass')\n"
GATE_OWN_BLOCK = "import sys\nprint('BLOCKED: own old gate says no', file=sys.stderr)\nsys.exit(1)\n"
GATE_NEEDS_WT_ROW = ("import pathlib, sys\n"
                     "led = pathlib.Path(__file__).resolve().parent / '.cross-model-ledger.jsonl'\n"
                     "if 'WT-ROW' not in (led.read_text() if led.is_file() else ''):\n"
                     "    print('BLOCKED: no review row', file=sys.stderr); sys.exit(1)\n")


@pytest.fixture
def gj(repo, monkeypatch):
    """repo whose main checkout has a real-shaped hook: it runs $root/tools/cross_model_gate.py,
    so WHICH tools/ the hook sees decides the verdict. The installed hook is the tracked one."""
    root = repo["root"]
    (root / ".gitignore").write_text("tools/.*\noutput/\n")
    (root / "tools" / "hooks").mkdir(exist_ok=True)
    (root / "tools" / "hooks" / "pre-push").write_text(GJ_HOOK)
    (root / "tools" / "hooks" / "pre-push").chmod(0o755)
    installed = Path(sh(root, "rev-parse", "--path-format=absolute", "--git-path", "hooks")) / "pre-push"
    installed.write_text(GJ_HOOK)
    monkeypatch.setenv("LB_GJ_LOG", str(repo["tmp"] / "gj.log"))
    return repo


def set_main_gate(repo, body):
    root = repo["root"]
    (root / "tools" / "cross_model_gate.py").write_text(body)
    sh(root, "add", "-A")
    sh(root, "commit", "-qm", "main gate")
    repo["base"] = sh(root, "rev-parse", "HEAD")
    sh(root, "update-ref", "refs/remotes/origin/main", repo["base"])


def test_a_branch_that_edits_the_gate_is_judged_by_mains_gate(gj):
    """audit-gate-1127's shape: the branch's own cross_model_gate.py would pass it."""
    set_main_gate(gj, GATE_MAIN_BLOCK)
    branch(gj, "feat", {"tools/cross_model_gate.py": GATE_OWN_PASS})
    r = by_name(lb.check(gj["root"], ["feat"], gh=gh_local_main(gj)))["feat"]
    assert "push gate rc 1: BLOCKED: main gate says no" in r["refusals"]
    assert not r["ready"]
    jw = r["steps"]["gate"]["judged_with"]
    assert jw == {"path": str(gj["root"] / "tools"), "commit": gj["base"]}


def test_a_branch_with_an_old_own_gate_passes_on_mains_gate_with_a_note(gj):
    """pipe-closedate's shape: cut before a gate change, so its own gate refuses it."""
    set_main_gate(gj, GATE_PASS)
    wt, _ = branch(gj, "feat", {"tools/cross_model_gate.py": GATE_OWN_BLOCK})
    record_mutation(gj, wt, "feat", "tools/cross_model_gate.py")
    r = by_name(lb.check(gj["root"], ["feat"], gh=gh_local_main(gj)))["feat"]
    assert r["ready"], r["refusals"]
    assert r["steps"]["gate"]["ok"] is True
    assert r["steps"]["own_gate"] == {"differs_from_main": ["tools/cross_model_gate.py"]}
    note = [n for n in r.get("notes", []) if "differs from main's" in n]
    assert len(note) == 1
    assert "tools/cross_model_gate.py" in note[0] and "--merge-push" in note[0]


def test_no_note_when_the_branchs_own_gate_also_passes(gj):
    set_main_gate(gj, GATE_PASS)
    branch(gj, "feat", {"f.py": "x = 1\n"})
    r = by_name(lb.check(gj["root"], ["feat"], gh=gh_local_main(gj)))["feat"]
    assert r["ready"], r["refusals"]
    assert r["steps"]["own_gate"] == {"differs_from_main": []}
    assert not [n for n in r.get("notes", []) if "differs from main's" in n]


def test_own_gate_differs_is_empty_without_a_main_ref(repo):
    """With no main ref there is nothing to compare against, so nothing differs. Mutation
    (2026-11-27): dropping the guard reported tools/hooks/pre-push as differing, because
    'None:<path>' does not resolve; returning None broke the list contract."""
    _, tip = branch(repo, "feat", {"f.py": "x = 1\n"})
    assert sh(repo["root"], "rev-parse", f"{tip}:tools/hooks/pre-push")   # present at tip
    assert lb.own_gate_differs(repo["root"], tip, None) == []
    assert lb.own_gate_differs(repo["root"], tip, "") == []


def test_no_branch_code_executes(gj, tmp_path):
    """Codex 1603.F1: step 5 ran the branch's own hook, so its gate code ran (and could write
    the main checkout) before the trusted steps. Its gate and hook are now only compared."""
    set_main_gate(gj, GATE_PASS)
    marker = tmp_path / "branch-code-ran"
    evil = f"import pathlib\npathlib.Path({str(marker)!r}).write_text('x')\n"
    branch(gj, "feat", {"tools/cross_model_gate.py": evil,
                        "tools/hooks/pre-push": f"#!/bin/bash\ntouch {marker}\n"})
    r = by_name(lb.check(gj["root"], ["feat"], gh=gh_local_main(gj)))["feat"]
    assert not marker.exists()
    assert r["steps"]["own_gate"]["differs_from_main"] == ["tools/cross_model_gate.py",
                                                          "tools/hooks/pre-push"]


def test_base_gate_reads_the_branchs_worktree_rows_without_writing_main(gj):
    """A review row held only in the worktree ledger counts, as merge-push's backfill makes
    it count, and the read-only check writes nothing into the main checkout."""
    set_main_gate(gj, GATE_NEEDS_WT_ROW)
    wt, _ = branch(gj, "feat", {"f.py": "x = 1\n"})
    row = {"report": "wt.md", "model": "codex", "tree": "t", "findings": [], "note": "WT-ROW"}
    (wt / "tools" / ".cross-model-ledger.jsonl").write_text(json.dumps(row) + "\n")
    r = by_name(lb.check(gj["root"], ["feat"], gh=gh_local_main(gj)))["feat"]
    assert r["steps"]["gate"]["ok"] is True, r["steps"]["gate"]
    assert not (gj["root"] / "tools" / ".cross-model-ledger.jsonl").exists()


def test_base_gate_judges_a_one_branch_merge_chain_onto_main(gj):
    """Fable 2.F1: the hook gets main's refspec and main..M, where M is a verified merge of
    the tip onto main, so the real gate takes its chain path (tree rows only), as the
    merge-push will. Its diff is the branch's change: main's later files are not in it."""
    set_main_gate(gj, GATE_PASS)
    _, tip = branch(gj, "feat", {"f.py": "x = 1\n"})
    (gj["root"] / "later.py").write_text("z = 3\n")
    sh(gj["root"], "add", "-A")
    sh(gj["root"], "commit", "-qm", "main moves on")
    gj["base"] = sh(gj["root"], "rev-parse", "HEAD")
    sh(gj["root"], "update-ref", "refs/remotes/origin/main", gj["base"])
    r = by_name(lb.check(gj["root"], ["feat"], gh=gh_local_main(gj)))["feat"]
    merge = r["steps"]["gate"]["merge"]
    chain = mc.walk(gj["root"], gj["base"], merge)
    assert [(m.p1, m.p2) for m in chain] == [(gj["base"], tip)]
    lines = Path(os.environ["LB_GJ_LOG"]).read_text().splitlines()
    i = next(k for k, ln in enumerate(lines) if "merge-push-preview" in ln)
    assert lines[i].endswith(f"in={merge} {merge} refs/heads/main {gj['base']}")
    assert lines[i + 1] == "diff=f.py,"


def test_base_gate_refuses_a_tip_that_cannot_merge_onto_main(gj):
    set_main_gate(gj, GATE_PASS)
    branch(gj, "feat", {"shared.json": '{\n  "a": 2\n}\n'})
    (gj["root"] / "shared.json").write_text('{\n  "a": 3\n}\n')
    sh(gj["root"], "add", "-A")
    sh(gj["root"], "commit", "-qm", "main edits the same line")
    gj["base"] = sh(gj["root"], "rev-parse", "HEAD")
    sh(gj["root"], "update-ref", "refs/remotes/origin/main", gj["base"])
    r = by_name(lb.check(gj["root"], ["feat"], gh=gh_local_main(gj)))["feat"]
    g = r["steps"]["gate"]
    assert g["ok"] is False and g["rc"] is None
    assert g["reason"].startswith("cannot build the merge onto main:")


def test_base_gate_cleans_up_when_copying_tools_fails(gj, monkeypatch, tmp_path):
    set_main_gate(gj, GATE_PASS)
    branch(gj, "feat", {"f.py": "x = 1\n"})
    scratch = tmp_path / "tmpdirs"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))

    def boom(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(lb.shutil, "copytree", boom)
    r = by_name(lb.check(gj["root"], ["feat"], gh=gh_local_main(gj)))["feat"]
    assert not r["ready"]
    assert r["steps"]["gate"]["ok"] is False and r["steps"]["gate"]["rc"] is None
    assert "disk full" in r["steps"]["gate"]["reason"]
    assert list(scratch.iterdir()) == []
    assert "merge-push-preview" not in sh(gj["root"], "worktree", "list")


def test_base_gate_refuses_without_trusted_tools(gj, monkeypatch):
    set_main_gate(gj, GATE_PASS)
    branch(gj, "feat", {"f.py": "x = 1\n"})
    monkeypatch.setattr(lb, "trusted_tools", lambda root: None)
    r = by_name(lb.check(gj["root"], ["feat"], gh=gh_local_main(gj)))["feat"]
    assert f"push gate rc None: {lb.NO_TRUSTED}" in r["refusals"]


def test_verify_landed_accepts_a_single_fast_forward(mp):
    wt, tip = branch(mp, "one", {"one.py": "x = 1\n"})
    wsdir = mp["root"] / "data" / "workstreams"
    wsdir.mkdir(parents=True)
    (wsdir / "orchestration.md").write_text("# Orchestration\n")
    res = lb.verify_landed(mp["root"], f"{mp['base']}..{tip}", gh=gh_landed(tip, {}))
    assert res["ok"], res
    text = (wsdir / "orchestration.md").read_text()
    assert "fast-forward landed one" in text and tip in text
    assert lb.verify_landed(mp["root"], f"{mp['base']}..{tip}",
                            gh=gh_landed(tip, {tip: 1}))["ok"] is False


def test_verify_landed_still_rejects_a_range_that_is_neither(mp):
    _, tip = branch(mp, "one", {"one.py": "x = 1\n"})
    res = lb.verify_landed(mp["root"], f"{tip}..{mp['base']}", gh=gh_landed(tip, {}))
    assert not res["ok"]
    assert any("not a merge-push chain" in p for p in res["problems"])


def test_verify_landed_fast_forward_refuses_a_range_with_merge_commits(mp):
    """Fable 2.F2: an ancestor range of merges that fails chain verification is not a
    fast-forward. Here: a merge whose message breaks no rule but whose second parent is
    main itself, so walk() refuses it, and it is still a merge commit."""
    _, tip = branch(mp, "one", {"one.py": "x = 1\n"})
    root = mp["root"]
    tree = sh(root, "rev-parse", f"{tip}^{{tree}}")
    bad = subprocess.run(["git", "commit-tree", tree, "-p", tip, "-p", mp["base"], "-m", "m"],
                         cwd=root, capture_output=True, text=True, check=True).stdout.strip()
    with pytest.raises(mc.ChainError):
        mc.walk(root, mp["base"], bad)
    res = lb.verify_landed(root, f"{mp['base']}..{bad}", gh=gh_landed(bad, {}))
    assert not res["ok"]
    assert any("not a merge-push chain" in x for x in res["problems"])


def test_verify_landed_refuses_an_empty_range(mp):
    res = lb.verify_landed(mp["root"], f"{mp['base']}..{mp['base']}", gh=gh_landed(None, {}))
    assert not res["ok"]
    assert any("not a merge-push chain" in p for p in res["problems"])


def test_sigterm_runs_cleanup(tmp_path):
    """A stopped land_branch (SIGTERM, as a task stop sends) must still run preview_gate's
    finally, or its throwaway worktree stays registered (2026-11-27: one was left at 09:43)."""
    marker = tmp_path / "cleaned"
    code = ("import os, signal, sys\n"
            f"sys.path.insert(0, {str(Path(lb.__file__).parent)!r})\n"
            "import land_branch as lb\n"
            "lb.install_term_handler()\n"
            "try:\n"
            "    os.kill(os.getpid(), signal.SIGTERM)\n"
            "    signal.pause()\n"
            "finally:\n"
            f"    open({str(marker)!r}, 'w').write('ok')\n")
    p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
    assert marker.read_text() == "ok", p.stderr
    assert p.returncode == 143


def test_main_installs_the_term_handler(repo, monkeypatch):
    calls = []
    monkeypatch.setattr(lb, "install_term_handler", lambda: calls.append(1))
    lb.main(["--repo-root", str(repo["root"]), "--verify-landed", "nope"])
    assert calls == [1]


def test_mp_refuses_without_trusted_tools(mp, monkeypatch):
    monkeypatch.setattr(lb, "trusted_tools", lambda root: None)
    rep = run_mp(mp, ["one"])
    assert rep["refusals"] == [lb.NO_TRUSTED] and not rep["ok"]


def test_mp_refuses_when_github_main_is_unreadable(mp):
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    rep = run_mp(mp, ["one"], gh=gh_down)
    assert not rep["ok"] and rep["base"] is None and rep["built"] == []
    assert any(r.startswith("GitHub main unreadable: ") for r in rep["refusals"]), rep["refusals"]


def test_mp_dry_run_refuses_a_stale_installed_hook_before_running_it(mp):
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    installed = Path(sh(mp["root"], "rev-parse", "--path-format=absolute", "--git-path",
                        "hooks")) / "pre-push"
    installed.write_text(MP_HOOK + "# older copy\n")
    hook_log = Path(os.environ["LB_HOOK_LOG"])
    hook_log.unlink(missing_ok=True)
    rep = run_mp(mp, ["one"])
    assert not rep["ok"] and rep["built"] == [] and "check" not in rep
    assert len(rep["refusals"]) == 1 and "install.sh" in rep["refusals"][0]
    assert not hook_log.exists()            # the stale hook never ran


def test_mp_dry_run_runs_no_suite_and_resolves_nothing_without_allowlist(mp):
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    rep = run_mp(mp, ["one"], want_suite=False)
    # Since Target (a) (2026-11-29) a dry run with no suite prints no push command.
    assert not rep["ok"] and rep["commands"] == [], rep
    assert rep["suite"] is None and rep["verify_resolved"] == []


def test_mp_holds_a_ready_branch_stacked_on_a_held_one(mp):
    root = mp["root"]
    _, held_tip = branch(mp, "held", {"secret.py": "s = 1\n"})     # no description
    wt = mp["tmp"] / "wt" / "stacked"
    sh(root, "worktree", "add", "-q", "-b", "stacked", str(wt), held_tip)
    (wt / "ready.py").write_text("r = 1\n")
    sh(wt, "add", "-A")
    sh(wt, "commit", "-qm", "stacked")
    describe(mp, "stacked")
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    rep = run_mp(mp, ["held", "stacked", "one"])
    assert [b["branch"] for b in rep["built"]] == ["one"]
    assert any("contains held branch(es) held" in r for r in held(rep)["stacked"]), held(rep)
    rc = subprocess.run(["git", "merge-base", "--is-ancestor", held_tip, rep["chain_tip"]],
                        cwd=root).returncode
    assert rc == 1                              # the held commit is not in the push


def test_mp_holds_a_branch_stacked_on_a_held_ref_with_no_worktree(mp):
    """grok F1, 2026-11-19: a branch held for "no worktree" has no tip in its check row.
    It is named by its ref, so a ready branch stacked on it is still held."""
    root = mp["root"]
    held_wt, held_tip = branch(mp, "held", {"secret.py": "s = 1\n"})
    wt = mp["tmp"] / "wt" / "stacked"
    sh(root, "worktree", "add", "-q", "-b", "stacked", str(wt), held_tip)
    (wt / "ready.py").write_text("r = 1\n")
    sh(wt, "add", "-A")
    sh(wt, "commit", "-qm", "stacked")
    describe(mp, "stacked")
    sh(root, "worktree", "remove", "--force", str(held_wt))     # the ref stays
    rep = run_mp(mp, ["held", "stacked"])
    assert "no worktree for this branch" in held(rep)["held"]
    assert held(rep)["stacked"] == ["contains held branch(es) held: landing it would land them"]
    assert rep["built"] == []


def _held_repo(mp):
    root = mp["root"]
    _, h = branch(mp, "held", {"secret.py": "s = 1\n"})
    _, other = branch(mp, "other", {"o.py": "o = 1\n"})
    stacked = sh(root, "commit-tree", sh(root, "rev-parse", f"{h}^{{tree}}"), "-p", h,
                 "-m", "on held")
    return root, h, other, stacked


def test_held_inside_names_a_held_branch_by_its_ref(mp):
    root, h, other, stacked = _held_repo(mp)
    assert lb.held_inside(root, [{"branch": "held", "tip": None}], mp["base"],
                          stacked) == ["held"]
    assert lb.held_inside(root, [{"branch": "held"}], mp["base"], other) == []
    # A recorded tip is used as given: no ref by that name is needed to find it.
    assert lb.held_inside(root, [{"branch": "gone", "tip": h}], mp["base"],
                          stacked) == ["gone"]


def test_held_inside_ignores_a_held_tip_already_in_base_and_an_unknown_ref(mp):
    root, h, other, stacked = _held_repo(mp)
    on_main = [{"branch": "landed", "tip": mp["base"]}]
    assert lb.held_inside(root, on_main, mp["base"], stacked) == []
    assert lb.held_inside(root, [{"branch": "no-such-branch"}], mp["base"], stacked) == []


def test_held_inside_reports_a_git_error_as_inside(mp, monkeypatch):
    root, h, other, stacked = _held_repo(mp)
    real = lb.git

    def fake(args, cwd):
        if args[:2] == ["merge-base", "--is-ancestor"] and args[3] == other:
            return 128, "", "fatal: bad object"
        return real(args, cwd)
    monkeypatch.setattr(lb, "git", fake)
    assert lb.held_inside(root, [{"branch": "held", "tip": h}], mp["base"], other) == [
        "held (ancestry unreadable, git rc 128)"]


def test_mp_nothing_built_says_so(mp):
    branch(mp, "nodesc", {"n.py": "n = 1\n"})
    rep = run_mp(mp, ["nodesc"])
    assert rep["refusals"] == ["nothing to land: every branch is held"]


def test_mp_refuses_a_built_chain_that_does_not_verify(mp, monkeypatch):
    ready_branch(mp, "one", {"one.py": "x = 1\n"})

    def broken(*a, **k):
        raise mc.ChainError("forced")
    monkeypatch.setattr(lb.mc, "walk", broken)
    rep = run_mp(mp, ["one"])
    assert rep["refusals"] == ["the built chain does not verify: forced"]
    assert rep["chain_tip"] is None and rep["gate"] is None


def _rep(**kw):
    rep = {"dry_run": False, "ok": False, "refusals": [], "held": [], "built": [],
           "base": None, "chain_tip": None, "gate": None, "suite": None,
           "backfill": {"cross": 0, "audit": 0, "written": False}, "commands": [],
           "fetch_command": None}
    rep.update(kw)
    return rep


def test_render_merge_push_ok_real_run_exact():
    rep = _rep(ok=True, base="b" * 40, chain_tip="c" * 40,
               built=[{"branch": "one", "tip": "1" * 40, "merge": "c" * 40,
                       "resolved_allowlist": True}],
               held=[{"branch": "two", "reasons": ["r1", "r2"]}],
               backfill={"cross": 2, "audit": 1, "written": True},
               gate={"ok": True, "rc": 0, "tail": "ignored"},
               suite={"ok": True, "rc": 0, "tail": "ignored"},
               commands=["! push", "! ff"], push_line="! push && ff",
               not_ready=[{"branch": "two", "first_refusal": "r1"}])
    assert lb.render_merge_push(rep) == "\n".join([
        "MERGE-PUSH",
        f"base: GitHub main {'b' * 40}",
        f"BUILT  one  {'1' * 8} -> merge {'c' * 8}  (allowlist resolved by key)",
        "HELD   two",
        "         - r1",
        "         - r2",
        "evidence copied to the main checkout: 2 review row(s), 1 audit row(s) (written)",
        "push gate preview: ok (rc 0)",
        f"full suite on {'c' * 8}: pass (rc 0)",
        "",
        "Not ready (first refusal each):",
        "  two: r1",
        "",
        "One push lands every BUILT branch. Run from the main checkout, as one line (each "
        "command runs only if the one before it succeeded):",
        "! push && ff",
    ])


def test_render_merge_push_failures_exact():
    blocked = _rep(dry_run=True, gate_tools="/t", chain_tip="c" * 40,
                   gate={"ok": False, "rc": 1, "tail": "line a\nline b"},
                   refusals=["push gate rc 1: no"])
    assert lb.render_merge_push(blocked) == "\n".join([
        "DRY RUN (judged with /t; nothing written)",
        "evidence copied to the main checkout: 0 review row(s), 0 audit row(s) (not written)",
        "push gate preview: BLOCKED (rc 1)",
        "  line a",
        "  line b",
        "full suite: not run (dry run; pass --suite to run it; no push command is printed "
        "without it)",
        "!!! push gate rc 1: no",
    ])
    suite_fail = _rep(chain_tip="c" * 40, gate={"ok": True, "rc": 0, "tail": "x"},
                      suite={"ok": False, "rc": 1, "tail": "FAILED t1"})
    assert lb.render_merge_push(suite_fail).splitlines()[-3:] == [
        "push gate preview: ok (rc 0)", f"full suite on {'c' * 8}: FAIL (rc 1)", "  FAILED t1"]
    stale = _rep(fetch_command="! git fetch", refusals=["stale"])
    assert lb.render_merge_push(stale).splitlines()[-4:] == [
        "!!! stale", "", "Run this first, then re-run:", "  ! git fetch"]
    assert "full suite" not in lb.render_merge_push(stale)


@pytest.mark.parametrize("rng", ["abc", "..abc", "abc.."])
def test_verify_landed_rejects_a_malformed_range(mp, rng):
    res = lb.verify_landed(mp["root"], rng, gh=gh_landed(None, {}))
    assert res["problems"] == [f"expected BASE..TIP, got {rng!r}"] and not res["ok"]


def test_verify_landed_names_a_non_chain(mp):
    # Neither a chain nor a fast-forward (2026-11-27): the base is a sibling, not an ancestor.
    _, side = branch(mp, "side", {"s.py": "s = 1\n"})
    _, tip = branch(mp, "plain", {"p.py": "p = 1\n"})
    res = lb.verify_landed(mp["root"], f"{side}..{tip}", gh=gh_landed(None, {}))
    assert len(res["problems"]) == 1 and res["problems"][0].startswith("not a merge-push chain:")


def test_verify_landed_needs_a_github_origin(mp):
    rep = built_chain(mp)
    sh(mp["root"], "remote", "set-url", "--push", "origin", "/srv/git/repo.git")
    res = lb.verify_landed(mp["root"], f"{mp['base']}..{rep['chain_tip']}", gh=gh_landed(None, {}))
    assert res["problems"] == ["origin is not a GitHub URL"]


def _orchestration(mp, text="# Orchestration\n"):
    wsdir = mp["root"] / "data" / "workstreams"
    wsdir.mkdir(parents=True, exist_ok=True)
    (wsdir / "orchestration.md").write_text(text)
    return wsdir / "orchestration.md"


def test_verify_landed_record_goes_through_workstream_write_in_the_same_format(mp, monkeypatch):
    """single-writer-1205: the landing record is written by workstream_write.add_section, and
    its bytes are the ones --verify-landed always wrote, blank line after the heading
    included (the org quotes them)."""
    import workstream_write as ww
    from datetime import datetime
    rep = built_chain(mp)
    rec = _orchestration(mp)
    monkeypatch.setattr(ww, "_now", lambda: datetime(2026, 12, 5, 9, 30))
    res = lb.verify_landed(mp["root"], f"{mp['base']}..{rep['chain_tip']}",
                           gh=gh_landed(rep["chain_tip"], {}))
    assert res["ok"], res
    lines = [f"- {b['branch']} at {b['tip']} via merge {b['merge']}" for b in res["branches"]]
    assert rec.read_text() == (
        "# Orchestration\n\n"
        "## 2026-12-05 09:30 by `date` | merge-push landed 2 branch(es) "
        "(land_branch.py --verify-landed)\n\n"
        f"- GitHub main contains {rep['chain_tip']} (pushed onto {mp['base']}); every merged "
        "tip compares behind_by 0 against GitHub main.\n" + "\n".join(lines) + "\n")


def test_verify_landed_waits_for_the_workstream_lock(mp, monkeypatch):
    """An unlocked append could land between another writer's read and its replace, and that
    replace would erase the record. The record now waits for the file's lock."""
    import threading
    import workstream_write as ww
    from inbox_lock import file_lock
    rep = built_chain(mp)
    rec = _orchestration(mp)
    monkeypatch.setattr(ww, "LOCK_TIMEOUT_S", 0.5)
    held, release = threading.Event(), threading.Event()

    def holder():
        with file_lock(rec, timeout=5):
            held.set()
            release.wait(30)

    th = threading.Thread(target=holder)
    th.start()
    try:
        assert held.wait(5)
        res = lb.verify_landed(mp["root"], f"{mp['base']}..{rep['chain_tip']}",
                               gh=gh_landed(rep["chain_tip"], {}))
    finally:
        release.set()
        th.join()
    assert not res["ok"]
    assert rec.read_text() == "# Orchestration\n"
    assert len(res["problems"]) == 1 and "lock_timeout" in res["problems"][0]


def test_verify_landed_refused_record_keeps_its_text(mp):
    """A record workstream_write refuses (here: orchestration is exempt past its cutover) is
    not written, and the problem carries the record and the add-section command."""
    rep = built_chain(mp)
    rec = _orchestration(mp)
    (rec.parent / "backlog-exempt.json").write_text(
        '{"cutover": "2020-01-01", "exempt": ["orchestration"]}')
    res = lb.verify_landed(mp["root"], f"{mp['base']}..{rep['chain_tip']}",
                           gh=gh_landed(rep["chain_tip"], {}))
    assert not res["ok"]
    assert rec.read_text() == "# Orchestration\n"
    (p,) = res["problems"]
    assert p.startswith("landing record not written: exempt_workstream")
    assert "The push itself LANDED" in p
    assert "tools/workstream_write.py add-section" in p
    assert "--title 'merge-push landed 2 branch(es) (land_branch.py --verify-landed)'" in p
    assert "First delete the partial section" not in p
    assert "--blank-line --body-file" in p
    assert re.search(r"\n- Landing verified \d{4}-\d{2}-\d{2} \d{2}:\d{2}; this section was "
                     r"written later, by hand\.$", p)


def test_verify_landed_unreadable_record_is_a_problem_not_a_crash(mp):
    rep = built_chain(mp)
    rec = _orchestration(mp)
    rec.write_bytes(b"# Orchestration\n\xff\xfe\n")
    res = lb.verify_landed(mp["root"], f"{mp['base']}..{rep['chain_tip']}",
                           gh=gh_landed(rep["chain_tip"], {}))
    assert not res["ok"]
    assert rec.read_bytes() == b"# Orchestration\n\xff\xfe\n"
    (p,) = res["problems"]
    assert p.startswith("landing record not written: UnicodeDecodeError")
    assert "The push itself LANDED" in p
    branch_lines = "\n".join(f"- {b['branch']} at {b['tip']} via merge {b['merge']}"
                             for b in res["branches"])
    assert re.search(re.escape(branch_lines) + r"\n- Landing verified [0-9: -]{16}; this "
                     r"section was written later, by hand\.$", p)
    assert rep["chain_tip"] in p


def test_verify_landed_stale_next_is_refused_with_the_record(mp, monkeypatch):
    """add_section's stale_next refusal (the org's newest next item older than today) reaches
    the landing record too; nothing is written and the record's lines are in the problem."""
    import workstream_write as ww
    from datetime import datetime
    rep = built_chain(mp)
    body = ("# Orchestration\n\n| Field | Value |\n|---|---|\n| **Status** | ACTIVE |\n\n"
            "```json next\n[{\"date\": \"2026-12-01\", \"action\": \"a long enough action "
            "text here\", \"done_when\": \"a long enough done-when text here\"}]\n```\n")
    rec = _orchestration(mp, body)
    monkeypatch.setattr(ww, "_now", lambda: datetime(2026, 12, 5, 9, 30).astimezone())
    assert ww.newest_next_date(body, datetime(2026, 12, 5).date()) == "2026-12-01"
    res = lb.verify_landed(mp["root"], f"{mp['base']}..{rep['chain_tip']}",
                           gh=gh_landed(rep["chain_tip"], {}))
    assert not res["ok"]
    assert rec.read_text() == body
    (p,) = res["problems"]
    assert p.startswith("landing record not written: stale_next")
    assert "The push itself LANDED" in p and rep["chain_tip"] in p


def test_verify_landed_short_write_says_partly_written(mp, monkeypatch):
    import workstream_write as ww
    rep = built_chain(mp)
    _orchestration(mp)

    def short(*a, **k):
        raise ww.WriteError("short_write", "wrote 3 of 9 bytes")
    monkeypatch.setattr(ww, "add_section", short)
    res = lb.verify_landed(mp["root"], f"{mp['base']}..{rep['chain_tip']}",
                           gh=gh_landed(rep["chain_tip"], {}))
    assert not res["ok"]
    assert res["problems"][0].startswith("landing record partly written: short_write")
    # 2507.F1: the lock is gone when short_write is raised, so another writer's section can
    # follow the partial one. The repair names the partial section by its heading title.
    assert "at the end of the file" not in res["problems"][0]
    assert ("First delete the partial section whose heading ends "
            "`| merge-push landed 2 branch(es) (land_branch.py --verify-landed)` "
            "(other sections may follow it).") in res["problems"][0]


def test_verify_landed_reports_each_failed_compare(mp):
    rep = built_chain(mp)
    res = lb.verify_landed(mp["root"], f"{mp['base']}..{rep['chain_tip']}", gh=gh_down)
    assert not res["ok"]
    assert len(res["problems"]) == 3
    assert all("compare failed: gh: not authenticated" in p for p in res["problems"])


def test_verify_landed_without_orchestration_file_is_not_ok(mp):
    rep = built_chain(mp)
    res = lb.verify_landed(mp["root"], f"{mp['base']}..{rep['chain_tip']}", gh=gh_landed(None, {}))
    assert not res["ok"]
    assert len(res["problems"]) == 1 and res["problems"][0].startswith("landing record not written")
    assert res["landed"] is True
    assert "The push itself LANDED" in res["problems"][0]
    assert "\n## merge-push landed 2 branch(es) (land_branch.py --verify-landed)\n\n- GitHub main" \
        in res["problems"][0]
    assert rep["chain_tip"] in res["problems"][0]
    assert res["problems"][0].endswith("this section was written later, by hand.")


def test_cli_dry_run_without_merge_push_says_why(mp, capsys):
    assert lb.main(["--repo-root", str(mp["root"]), "--dry-run", "one"]) == 2
    assert "--dry-run needs --merge-push" in capsys.readouterr().err


@pytest.mark.parametrize("ok,rc,want", [(True, 0, "LANDED; record appended to /r"),
                                        (False, 1, "NOT LANDED:\n  - p1")])
def test_cli_verify_landed(mp, monkeypatch, capsys, ok, rc, want):
    seen = []

    def fake(root, rng, gh=None):
        seen.append(rng)
        return {"ok": ok, "problems": [] if ok else ["p1"], "record": "/r"}
    monkeypatch.setattr(lb, "verify_landed", fake)
    assert lb.main(["--repo-root", str(mp["root"]), "--verify-landed", "a..b"]) == rc
    assert seen == ["a..b"]
    assert capsys.readouterr().out.strip() == want


def test_cli_verify_landed_record_refused_says_landed_and_exits_nonzero(mp, monkeypatch, capsys):
    """single-writer-1205: the push landed and only the record failed. The headline says so;
    the exit stays 1 so the missing record is noticed."""
    monkeypatch.setattr(lb, "verify_landed", lambda root, rng, gh=None: {
        "ok": False, "landed": True, "problems": ["landing record not written: x\n- l1\n- l2"]})
    assert lb.main(["--repo-root", str(mp["root"]), "--verify-landed", "a..b"]) == 1
    assert capsys.readouterr().out.strip() == (
        "LANDED; landing record failed:\n  - landing record not written: x\n    - l1\n    - l2")


def test_verify_landed_marks_landed_before_the_record_write(mp):
    rep = built_chain(mp)
    rec = _orchestration(mp)
    (rec.parent / "backlog-exempt.json").write_text(
        '{"cutover": "2020-01-01", "exempt": ["orchestration"]}')
    res = lb.verify_landed(mp["root"], f"{mp['base']}..{rep['chain_tip']}",
                           gh=gh_landed(rep["chain_tip"], {}))
    assert res["landed"] is True and not res["ok"]
    tip2 = rep["built"][1]["tip"]
    res = lb.verify_landed(mp["root"], f"{mp['base']}..{rep['chain_tip']}",
                           gh=gh_landed(rep["chain_tip"], {tip2: 1}))
    assert not res.get("landed")


# ---------------------------------------------------------------- git failures (grok 10.F3)
# merge_chain raises GitError, which is NOT a ChainError, when git fails. Every caller here
# must turn it into a hold, refusal or problem, never a crash and never "not a chain".
def _git_error(*a, **k):
    raise mc.GitError("rev-list failed (rc 128): forced")


def test_mp_holds_a_branch_whose_merge_hits_a_git_error(mp, monkeypatch):
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    # The chain's own build is under test: the per-branch step (which also builds a merge
    # since 2026-11-27) is held ok here; test_base_gate_* cover its build failure.
    monkeypatch.setattr(lb, "base_gate", lambda *a, **k: {"ok": True, "rc": 0})
    monkeypatch.setattr(lb.mc, "build", _git_error)
    rep = run_mp(mp, ["one"])
    assert rep["held"] == [{"branch": "one", "tip": rep["held"][0]["tip"],
                            "reasons": ["rev-list failed (rc 128): forced"]}]
    assert rep["refusals"] == ["nothing to land: every branch is held"]


def test_mp_refuses_when_walking_the_built_chain_hits_a_git_error(mp, monkeypatch):
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    monkeypatch.setattr(lb.mc, "walk", _git_error)
    rep = run_mp(mp, ["one"])
    assert rep["refusals"] == ["the built chain does not verify: rev-list failed (rc 128): forced"]
    assert rep["chain_tip"] is None and rep["gate"] is None


def test_verify_landed_reports_a_git_error_as_a_problem(mp, monkeypatch):
    _, tip = branch(mp, "plain", {"p.py": "p = 1\n"})
    monkeypatch.setattr(lb.mc, "walk", _git_error)
    res = lb.verify_landed(mp["root"], f"{mp['base']}..{tip}", gh=gh_landed(None, {}))
    assert res["ok"] is False
    assert res["problems"] == ["not a merge-push chain: rev-list failed (rc 128): forced"]


def test_check_refuses_when_the_allowlist_resolution_hits_a_git_error(mp, monkeypatch):
    a = mc.ALLOWLIST
    root = mp["root"]
    (root / a).write_text('{\n  "k::main": "rm"\n}\n')
    sh(root, "add", a)
    sh(root, "commit", "-qm", "main allowlist")
    ready_branch(mp, "one", {a: '{\n  "k::one": "r1"\n}\n'})
    new_main = sh(root, "rev-parse", "HEAD")
    sh(root, "update-ref", "refs/remotes/origin/main", new_main)
    gh = gh_main_at(new_main, [mp["base"]], sh(root, "rev-parse", f"{new_main}^{{tree}}"))
    monkeypatch.setattr(lb.mc, "expected_tree", _git_error)
    r = by_name(lb.check(root, ["one"], gh=gh, allowlist_ok=True))["one"]
    assert r["ready"] is False
    assert "notes" not in r
    assert any(x.startswith("conflicts with main: ") and "forced" in x for x in r["refusals"])
    assert r["steps"]["merge_main"]["error"] == "rev-list failed (rc 128): forced"


# ---- C2 review fixes (Grok 585ac8c5 F1, F4)

def test_mp_does_not_pass_wait_to_a_checker_that_lacks_it(mp, monkeypatch):
    # GitHub main's suite_record before C2 lands rejects --wait (argparse exit 2). The
    # detection itself is test_suite_supports_wait_reads_the_checkers_copy; this pins the wiring.
    monkeypatch.setattr(lb, "suite_supports_wait", lambda tool: False)
    wt, tip = ready_branch(mp, "one", {"one.py": "x = 1\n"})
    seed_branch_ledgers(wt, tip)
    rep = run_mp(mp, ["one"], dry_run=False)
    assert rep["ok"], rep
    argv = [json.loads(x) for x in Path(os.environ["LB_ARGV_LOG"]).read_text().splitlines()]
    suite = [a for a in argv if a[:2] == ["suite", "run"]]
    assert suite and all("--wait" not in a for a in suite)


def test_the_landing_wait_outlasts_a_full_builder_suite():
    import suite_record
    assert lb.SUITE_WAIT_S > suite_record.DEFAULT_TIMEOUT


# ================================================================ live-data preflight (S3, 2026-11-24)
# Two merge-push suites ran 846 s and 917 s on 11-24 before failing on a stale live workstream
# header. The preflight runs the live-data tests in the main checkout first, in seconds.
PF_CONFTEST = ("def pytest_configure(config):\n"
               "    config.addinivalue_line('markers', 'live_data: reads live data')\n")
PF_LIVE = ("import pathlib, pytest\n\n\n@pytest.mark.live_data\ndef test_live_reads_data():\n"
           "    assert pathlib.Path('data/notes.md').read_text() == 'ok\\n'\n\n\n"
           "def test_unmarked_not_selected():\n    raise AssertionError('-m live_data ran me')\n")
PF_BACKLOG = ("import pathlib\n\n\ndef test_every_live_workstream_has_a_valid_header():\n"
              "    for p in sorted(pathlib.Path('data/workstreams').glob('*.md')):\n"
              "        assert p.read_text().startswith('STATUS: active'), p.name\n")


@pytest.fixture
def pf_main(tmp_path):
    """A stand-in main checkout: the two preflight selections, and live data that passes."""
    m = tmp_path / "main"
    files = {"tests/conftest.py": PF_CONFTEST, "tests/test_live.py": PF_LIVE,
             "tests/scripts/test_workstream_backlog.py": PF_BACKLOG,
             "data/notes.md": "ok\n", "data/workstreams/a.md": "STATUS: active\n",
             "memory/lessons.md": "x\n"}
    for rel, text in files.items():
        (m / rel).parent.mkdir(parents=True, exist_ok=True)
        (m / rel).write_text(text)
    # A git checkout with tests/ committed: the preflight refuses dirt under tests/ (Grok F2).
    (m / ".gitignore").write_text("__pycache__/\ndata/\nmemory/\n")
    _pf_commit(m, init=True)
    return m


def _pf_commit(m, init=False):
    g = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    if init:
        subprocess.run(["git", "init", "-q", str(m)], check=True)
    subprocess.run([*g, "-C", str(m), "add", "-A"], check=True)
    subprocess.run([*g, "-C", str(m), "commit", "-q", "-m", "c"], check=True)


def test_preflight_selects_live_data_tests_and_the_backlog_file(pf_main):
    assert lb.PREFLIGHT_RUNS == (("-m", "live_data", "tests"),
                                 ("tests/scripts/test_workstream_backlog.py",))
    pf = lb.preflight(pf_main)
    assert pf["ok"], pf
    assert [(r["select"], r["rc"], r["collected"], r["passed"]) for r in pf["runs"]] == [
        ("-m live_data tests", 0, 1, 1),
        ("tests/scripts/test_workstream_backlog.py", 0, 1, 1)]
    assert pf["failing"] == [] and pf["data_changed"] == [] and pf["problem"] is None


def test_preflight_stops_on_a_stale_header_in_under_60_s(pf_main):
    (pf_main / "data" / "workstreams" / "b.md").write_text("STATUS: stale header\n")
    pf = lb.preflight(pf_main)
    assert not pf["ok"]
    assert pf["duration_s"] < 60
    assert pf["problem"] == "tests/scripts/test_workstream_backlog.py: pytest exit 1"
    assert pf["failing"] == [
        "tests.scripts.test_workstream_backlog::test_every_live_workstream_has_a_valid_header"]
    assert "b.md" in pf["tail"]
    msg = lb.preflight_refusal(pf)
    assert "the failure is on main, not this branch" in msg
    assert "test_every_live_workstream_has_a_valid_header" in msg


def test_preflight_stops_at_the_first_failing_run(pf_main):
    (pf_main / "data" / "notes.md").write_text("broken\n")
    (pf_main / "data" / "workstreams" / "b.md").write_text("stale\n")
    pf = lb.preflight(pf_main)
    assert [r["select"] for r in pf["runs"]] == ["-m live_data tests"]
    assert pf["failing"] == ["tests.test_live::test_live_reads_data"]


def test_preflight_runs_the_live_data_tests_a_linked_worktree_skips(pf_main):
    """In the main checkout (.git a directory, or none) a live_data test RUNS: collected 1,
    passed 1, skipped 0 (conftest only skips when .git is a file)."""
    pf = lb.preflight(pf_main)
    assert pf["runs"][0]["skipped"] == 0 and pf["runs"][0]["passed"] == 1


def test_preflight_zero_collected_and_no_report_are_failures(pf_main):
    pf = lb.preflight(pf_main, runs=(("-m", "no_such_marker", "tests"),))
    assert not pf["ok"] and pf["problem"] == "-m no_such_marker tests: pytest exit 5"
    pf = lb.preflight(pf_main, runs=(("tests/absent.py",),))
    assert not pf["ok"] and pf["problem"].startswith("tests/absent.py: pytest exit 4")


def test_preflight_timeout_is_a_failure(pf_main):
    (pf_main / "tests" / "scripts" / "test_workstream_backlog.py").write_text(
        "import time\n\ndef test_slow():\n    time.sleep(30)\n")
    _pf_commit(pf_main)
    pf = lb.preflight(pf_main, runs=(("tests/scripts/test_workstream_backlog.py",),),
                      timeout=2)
    assert not pf["ok"] and pf["problem"].endswith("timeout after 2 s")


def test_preflight_ignores_caller_pytest_addopts(pf_main, monkeypatch):
    """The child gets suite_record's kept env, so PYTEST_ADDOPTS cannot deselect tests."""
    monkeypatch.setenv("PYTEST_ADDOPTS", "-k nothing_matches")
    pf = lb.preflight(pf_main)
    assert pf["ok"], pf


@pytest.mark.parametrize("target", ["data/written.md", "memory/lessons.md"])
def test_preflight_refuses_when_a_test_writes_live_data(pf_main, target):
    (pf_main / "tests" / "test_writer.py").write_text(
        "import pathlib, pytest\n\n\n@pytest.mark.live_data\ndef test_writes():\n"
        f"    pathlib.Path({target!r}).write_text('written by a test, longer\\n')\n")
    _pf_commit(pf_main)
    pf = lb.preflight(pf_main)
    assert not pf["ok"] and pf["problem"] is None
    assert pf["data_changed"] == [target]
    msg = lb.preflight_refusal(pf)
    assert target in msg and "a preflight test writes live data" in msg


def test_snapshot_changes_sees_add_remove_and_edit():
    a = {"x": (1, 1), "y": (1, 1)}
    assert lb.snapshot_changes(a, dict(a)) == []
    assert lb.snapshot_changes(a, {"x": (2, 1), "z": (1, 1)}) == ["x", "y", "z"]


def test_data_snapshot_covers_only_data_and_memory(pf_main):
    (pf_main / "output").mkdir()
    (pf_main / "output" / "o.md").write_text("o")
    assert sorted(lb.data_snapshot(pf_main)) == [
        "data/notes.md", "data/workstreams/a.md", "memory/lessons.md"]


def test_mp_failing_preflight_refuses_before_check_and_suite(mp, monkeypatch):
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    seen = []
    bad = {**PF_OK, "ok": False, "problem": "sel: pytest exit 1", "failing": ["t::x"],
           "tail": "E boom"}
    monkeypatch.setattr(lb, "check", lambda *a, **k: pytest.fail("check ran after a failed preflight"))
    rep = run_mp(mp, ["one"], dry_run=False, want_suite=True,
                 run_preflight=lambda main: seen.append(main) or bad)
    assert seen == [mp["root"]]                        # the main checkout, not a worktree
    assert not rep["ok"] and rep["built"] == [] and rep["suite"] is None
    assert rep["refusals"] == [lb.preflight_refusal(bad)]
    assert "the failure is on main, not this branch" in rep["refusals"][0]
    text = lb.render_merge_push(rep)
    assert "live-data preflight: FAIL (0 test(s) in 0.1 s, main checkout)" in text
    assert "  E boom" in text


def test_mp_passing_preflight_continues_and_is_reported(mp):
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    pf = {**PF_OK, "runs": [{"collected": 3}, {"collected": 4}]}
    rep = run_mp(mp, ["one"], run_preflight=lambda main: pf)
    assert rep["ok"], rep
    assert rep["preflight"] is pf
    assert lb.render_merge_push(rep).splitlines()[1] == (
        "live-data preflight: ok (7 test(s) in 0.1 s, main checkout)")


def test_mp_default_preflight_is_the_real_one(mp, monkeypatch):
    calls = []
    monkeypatch.setattr(lb, "preflight", lambda main: calls.append(main) or PF_OK)
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    rep = run_mp(mp, ["one"], run_preflight=None)
    assert rep["ok"], rep
    assert calls == [mp["root"]]


# Survivors of mutation r2 on 2026-11-24 (output/analysis/112426-s3-mutation-r2-land_branch.json),
# one test each.

def test_data_snapshot_skips_a_file_it_cannot_stat(pf_main):
    """data_snapshot `continue` (line 907): a dangling symlink lists as a file and stat fails."""
    (pf_main / "data" / "gone.md").symlink_to(pf_main / "data" / "nowhere.md")
    snap = lb.data_snapshot(pf_main)
    assert "data/gone.md" not in snap
    assert sorted(snap) == ["data/notes.md", "data/workstreams/a.md", "memory/lessons.md"]


def test_preflight_exit_0_without_a_report_is_a_failure(pf_main):
    """`elif counts is None` (line 946): pytest --version exits 0 and writes no JUnit report."""
    pf = lb.preflight(pf_main, runs=(("--version",),))
    assert not pf["ok"]
    assert pf["problem"] == "--version: pytest exit 0 wrote no readable report"


def test_preflight_zero_collected_under_a_forced_exit_0_is_a_failure(pf_main):
    """`elif counts["collected"] <= 0` (line 950): a hook can force exit 0 on an empty run, so
    the report's count decides, not the exit code (the same rule as suite_record)."""
    (pf_main / "tests" / "conftest.py").write_text(
        PF_CONFTEST + "\n\ndef pytest_sessionfinish(session, exitstatus):\n"
                      "    session.exitstatus = 0\n")
    _pf_commit(pf_main)
    pf = lb.preflight(pf_main, runs=(("-m", "no_such_marker", "tests"),))
    assert pf["runs"][0]["rc"] == 0 and pf["runs"][0]["collected"] == 0
    assert not pf["ok"] and pf["problem"] == "-m no_such_marker tests: collected 0 tests"


def test_preflight_removes_its_temp_dir(pf_main, tmp_path, monkeypatch):
    """shutil.rmtree in the finally (line 956): the JUnit reports must not pile up in TMPDIR."""
    parent = tmp_path / "tmpparent"
    parent.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(parent))
    assert lb.preflight(pf_main)["ok"]
    assert list(parent.iterdir()) == []


# ---- 11-24 P1s on the preflight (Grok F1/F2 on s3-preflight-1124, parked) ------------------
# F1: memory/canonical-sidecar/ and memory/global-claude-mirror/ are backup-data.sh's rsync
# targets; a backup overlapping the preflight made it refuse and blame a test.
# F2: the checkers-current rule statuses tools/ only, so a dirty tests/ in the main checkout
# could weaken the live check; the preflight now refuses it before pytest, naming the paths.

@pytest.mark.parametrize("tree", ["canonical-sidecar", "global-claude-mirror"])
def test_a_write_under_a_backup_tree_does_not_trip_the_guard(pf_main, tree):
    (pf_main / "memory" / tree).mkdir()
    (pf_main / "tests" / "test_backup.py").write_text(
        "import pathlib, pytest\n\n\n@pytest.mark.live_data\ndef test_backup_runs():\n"
        f"    pathlib.Path('memory/{tree}/copy.md').write_text('rsync copy\\n')\n"
        f"    pathlib.Path('memory/{tree}/sub').mkdir(exist_ok=True)\n"
        f"    pathlib.Path('memory/{tree}/sub/x.md').write_text('deeper\\n')\n")
    _pf_commit(pf_main)
    pf = lb.preflight(pf_main)
    assert pf["ok"], pf
    assert pf["data_changed"] == []


def test_the_backup_trees_are_left_out_of_the_snapshot_and_nothing_else(pf_main):
    for rel in ("memory/canonical-sidecar/a.md", "memory/global-claude-mirror/b/c.md",
                "memory/canonical-sidecar-not/d.md", "memory/other/e.md",
                "data/canonical-sidecar/f.md"):
        (pf_main / rel).parent.mkdir(parents=True, exist_ok=True)
        (pf_main / rel).write_text("x")
    assert sorted(lb.data_snapshot(pf_main)) == [
        "data/canonical-sidecar/f.md", "data/notes.md", "data/workstreams/a.md",
        "memory/canonical-sidecar-not/d.md", "memory/lessons" + ".md", "memory/other/e.md"]


@pytest.mark.parametrize("dirt", ["modified", "untracked", "deleted"])
def test_a_dirty_tests_dir_in_main_refuses_before_pytest_runs(pf_main, dirt):
    if dirt == "modified":
        rel = "tests/test_live.py"
        (pf_main / rel).write_text(PF_LIVE + "\n# edited\n")
    elif dirt == "untracked":
        rel = "tests/test_new.py"
        (pf_main / rel).write_text("def test_x():\n    pass\n")
    else:
        rel = "tests/scripts/test_workstream_backlog.py"
        (pf_main / rel).unlink()
    pf = lb.preflight(pf_main)
    assert not pf["ok"]
    assert pf["runs"] == []                        # no pytest ran
    assert pf["dirty_tests"] == [rel]
    msg = lb.preflight_refusal(pf)
    assert rel in msg and "uncommitted changes under tests/" in msg
    assert "working-tree dirt" in msg and "the failure is on main" not in msg


def test_dirt_outside_tests_does_not_refuse(pf_main):
    (pf_main / "README.md").write_text("edited\n")
    pf = lb.preflight(pf_main)
    assert pf["ok"], pf
    assert pf["dirty_tests"] == []


def test_an_unreadable_git_status_refuses(pf_main):
    import shutil as _sh
    _sh.rmtree(pf_main / ".git")
    pf = lb.preflight(pf_main)
    assert not pf["ok"] and pf["runs"] == []
    assert "git status" in pf["problem"]


def test_a_renamed_test_file_is_named_by_its_real_paths(pf_main):
    """Codex 11-25 F2 on s5 (P2, b7: fix on s5b): with -z a rename record carries the old
    path as a second field, which the parser read as another record."""
    subprocess.run(["git", "-C", str(pf_main), "mv", "tests/test_live.py",
                    "tests/test_live_renamed.py"], check=True)
    pf = lb.preflight(pf_main)
    assert not pf["ok"] and pf["runs"] == []
    assert pf["dirty_tests"] == ["tests/test_live.py", "tests/test_live_renamed.py"]


def test_an_unreadable_git_status_gets_its_own_refusal_text(pf_main):
    """Grok 11-25 F1 on s5 (P2, b7: fix on s5b): it fell into the 'live-data preflight failed
    ... the failure is on main' text and pointed at a tail never written."""
    import shutil as _sh
    _sh.rmtree(pf_main / ".git")
    msg = lb.preflight_refusal(lb.preflight(pf_main))
    assert "git status" in msg and "could not read" in msg
    assert "the failure is on main" not in msg and "preflight.tail" not in msg


# ---- 11-26 S4: busy argv, check-mode descriptions, --wait probe -----------------------

def test_busy_processes_ignores_git_push_quoted_inside_another_programs_arguments():
    """11-25: a review prompt that quoted "git push" tripped busy() and refused a landing.
    A process is busy only when it IS git push/fetch/pull or ssh to GitHub."""
    ps = ("  PID ELAPSED COMMAND\n"
          "  201 00:05 codex exec --sandbox read-only review the diff, then git push origin main is the next step\n"
          "  202 00:01 python3 tools/codex_verify.py --prompt run git fetch origin first\n"
          "  203 00:01 zsh -c echo git pull\n"
          "  204 00:01 /opt/homebrew/bin/git --git-dir /x/.git -c a=b push origin main\n"
          "  205 00:01 /usr/bin/ssh -o SendEnv=GIT_PROTOCOL git@github.com git-upload-pack 'o/r.git'\n"
          "  206 00:01 grep ssh git@github.com\n"
          "  207 00:01 git log --grep push\n")
    got = lb.busy_processes(ps_output=ps)
    assert [ln.split()[0] for ln in got] == ["204", "205"]


def test_check_mode_runs_check_description(mp):
    """2 of 10 titles over 72 chars were found only at push (11-25). check() in CLI check
    mode holds a branch whose description fails, with the description's own problems."""
    branch(mp, "one", {"one.py": "x = 1\n"})
    describe(mp, "one", title="T" * 73)
    r = by_name(lb.check(mp["root"], ["one"], gh=gh_local_main(mp), descriptions=True))["one"]
    assert not r["ready"]
    assert r["steps"]["description"]["ok"] is False
    assert any("72" in p for p in r["refusals"]), r["refusals"]
    describe(mp, "one")
    r = by_name(lb.check(mp["root"], ["one"], gh=gh_local_main(mp), descriptions=True))["one"]
    assert r["steps"]["description"] == {"ok": True, "problems": []}


def test_cli_check_mode_asks_for_descriptions(monkeypatch, tmp_path):
    seen = {}

    def fake_check(root, branches, want_suite=False, **kw):
        seen.update(kw)
        return {"all_ready": True, "branches": []}
    monkeypatch.setattr(lb, "check", fake_check)
    monkeypatch.setattr(lb, "render", lambda rep: "")
    assert lb.main(["one", "--json", "--repo-root", str(Path(__file__).resolve().parents[2])]) == 0
    assert seen.get("descriptions") is True


def test_merge_push_does_not_check_descriptions_twice(mp, monkeypatch):
    seen = []
    real = lb.check

    def spy(*a, **kw):
        seen.append(kw.get("descriptions", False))
        return real(*a, **kw)
    monkeypatch.setattr(lb, "check", spy)
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    run_mp(mp, ["one"])
    assert seen == [False]


def test_suite_supports_wait_asks_the_parser_not_the_text(tmp_path):
    """1294.F2 / 1306.F3 / 1322.F2: a file that names "--wait" only in a comment or a
    string must read as unsupported; only a parser that accepts it counts."""
    parser = ("import argparse, sys\n"
              "ap = argparse.ArgumentParser()\nsub = ap.add_subparsers(dest='c')\n"
              "run = sub.add_parser('run')\n{extra}\nap.parse_args()\n")
    real = tmp_path / "real.py"
    real.write_text(parser.format(extra="run.add_argument('--wait', type=float)"))
    comment = tmp_path / "comment.py"
    comment.write_text('# accepts "--wait" one day\n' + parser.format(extra="x = '\"--wait\"'"))
    broken = tmp_path / "broken.py"
    broken.write_text("raise SystemExit(3)  # \"--wait\"\n")
    assert lb.suite_supports_wait(real) is True
    assert lb.suite_supports_wait(comment) is False
    assert lb.suite_supports_wait(broken) is False
    assert lb.suite_supports_wait(tmp_path / "missing.py") is False


# ---- 11-26 S4: tests that kill the 6 changed-lines mutation survivors at 315bfb53 -------

@pytest.mark.parametrize("command", ["", "   "])
def test_an_empty_command_line_is_not_busy(command):
    """Survivors :718 (guard skipped -> IndexError) and :719 (None for False)."""
    assert lb._is_busy_command(command) is False


def test_ssh_is_busy_only_when_it_goes_to_github():
    """Survivor :722 (the ssh host comparison negated)."""
    assert lb._is_busy_command("/usr/bin/ssh git@github.com git-receive-pack 'x.git'") is True
    assert lb._is_busy_command("ssh -T git@github.com:owner/x.git") is True
    assert lb._is_busy_command("ssh user@build.example.com uptime") is False


@pytest.mark.parametrize("command", [
    "ssh -l git github.com git-receive-pack owner/repo.git",
    "ssh github.com -l git git-receive-pack owner/repo.git",
    "ssh github.com git-upload-pack 'owner/repo.git'",          # User git from ssh config
    "ssh -p 443 git@ssh.github.com git-receive-pack 'x.git'",
])
def test_ssh_to_github_is_busy_whichever_way_the_user_and_host_are_given(command):
    """Codex 11-26 s5c F1 (P0): only the combined git@github.com token was recognised, so
    `ssh -l git github.com ...` (no git push parent, e.g. under ls-remote) did not count."""
    assert lb._is_busy_command(command) is True


@pytest.mark.parametrize("command", [
    "ssh -o HostName=github.com gh git-receive-pack 'x.git'",
    "ssh -oHostName=github.com gh git-receive-pack 'x.git'",
    "ssh -o hostname=GitHub.com gh git-upload-pack 'x.git'",
    "ssh -oHostName=ssh.github.com -oPort=443 -oUser=git gh git-receive-pack 'x.git'",
    "ssh -o HostName github.com gh git-receive-pack 'x.git'",   # ps-joined "HostName github.com"
    "ssh -oUser=git github.com git-receive-pack 'x.git'",
    "ssh -lgit -p443 ssh.github.com git-receive-pack 'x.git'",
    "ssh git@GitHub.com git-receive-pack 'x.git'",
    "ssh ssh://git@github.com:22/owner/x.git",
    "ssh ssh://github.com/owner/x.git",
])
def test_ssh_to_github_is_busy_when_the_host_comes_from_an_option_or_any_case(command):
    """Codex 11-26 s5c narrow F1 (P0): `-o HostName=github.com` with an alias destination
    did not count; dc 14:11 ruled the class (host as ssh reads it: user@host, -l,
    -o/-oHostName, -oUser; -p and -oPort ignored)."""
    assert lb._is_busy_command(command) is True


@pytest.mark.parametrize("command", [
    "ssh -o HostName=build.example.com gh uptime",
    "ssh -oPort=22 -oUser=github.com build.example.com uptime",
    "ssh -p 443 build.example.com uptime",
])
def test_ssh_with_options_to_another_host_is_not_busy(command):
    """The option forms do not make every ssh busy: a User or Port value equal to a GitHub
    host name is not a host."""
    assert lb._is_busy_command(command) is False


@pytest.mark.parametrize("command", ["xargs push origin", "/usr/bin/make fetch",
                                     "python3 pull"])
def test_a_program_other_than_git_is_not_busy_even_with_push_as_its_next_word(command):
    """Survivors :723 (the non-git return skipped) and :724 (None for False)."""
    assert lb._is_busy_command(command) is False


def test_a_missing_suite_tool_is_unsupported_without_running_anything(tmp_path, monkeypatch):
    """Survivor :92: with the missing-file return skipped, the subprocess failed on the
    missing file and still read as unsupported. Nothing may run for a missing tool."""
    def ran(*a, **k):
        raise AssertionError(f"ran a subprocess for a missing tool: {a}")
    monkeypatch.setattr(lb.subprocess, "run", ran)
    assert lb.suite_supports_wait(tmp_path / "missing.py") is False


# ---------------------------------------------------------------- item 7: mutation record (S1, 2026-11-28)
def test_a_branch_changing_tools_python_without_a_mutation_record_is_refused(repo):
    branch(repo, "feat", {"tools/x.py": "X = 1\n"})
    r = by_name(lb.check(repo["root"], ["feat"], gh=gh_local_main(repo)))["feat"]
    assert not r["ready"]
    assert any(x.startswith("item 7: no mutation record for feat") for x in r["refusals"]), r["refusals"]
    assert r["steps"]["mutation_record"]["ok"] is False


def test_a_branch_with_a_clean_mutation_record_is_ready(repo):
    wt, _ = branch(repo, "feat", {"tools/x.py": "X = 1\n"})
    record_mutation(repo, wt, "feat", "tools/x.py")
    r = by_name(lb.check(repo["root"], ["feat"], gh=gh_local_main(repo)))["feat"]
    assert r["ready"], r["refusals"]
    assert r["steps"]["mutation_record"] == {"ok": True, "problems": [], "notes": [], "records": 1}


def test_a_mutation_record_with_a_survivor_is_refused(repo):
    wt, _ = branch(repo, "feat", {"tools/x.py": "X = 1\n"})
    record_mutation(repo, wt, "feat", "tools/x.py", survived=1)
    r = by_name(lb.check(repo["root"], ["feat"], gh=gh_local_main(repo)))["feat"]
    assert not r["ready"] and any("unexplained" in x for x in r["refusals"])


def test_a_mutation_record_from_before_a_target_change_is_refused(repo):
    wt, _ = branch(repo, "feat", {"tools/x.py": "X = 1\n"})
    record_mutation(repo, wt, "feat", "tools/x.py")
    (wt / "tools" / "x.py").write_text("X = 2\n")
    sh(wt, "commit", "-qam", "fix")
    r = by_name(lb.check(repo["root"], ["feat"], gh=gh_local_main(repo)))["feat"]
    assert not r["ready"] and any("changed since the record" in x for x in r["refusals"])


def test_the_record_is_read_from_the_main_checkout_not_the_worktree(repo):
    import design_checklist as dc
    wt, _ = branch(repo, "feat", {"tools/x.py": "X = 1\n"})
    record_mutation(repo, wt, "feat", "tools/x.py")
    # a copy only in the worktree's own output/ does not count
    src = dc.records_path(repo["root"], "feat")
    dst = dc.records_path(wt, "feat")
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(src.read_text())
    src.unlink()
    r = by_name(lb.check(repo["root"], ["feat"], gh=gh_local_main(repo)))["feat"]
    assert not r["ready"] and any("no mutation record" in x for x in r["refusals"])


def test_step_9_runs_mains_checklist_not_the_copy_beside_land_branch(repo, monkeypatch):
    """Grok r2 F1 (P0): the design_checklist beside the running land_branch.py is the
    branch's own copy when run from its worktree. Rig that copy to pass everything: step 9
    must still refuse, because it runs the MAIN checkout's file."""
    import design_checklist as beside
    monkeypatch.setattr(beside, "landing_mutation_problems",
                        lambda *a, **k: {"ok": True, "problems": [], "notes": [], "records": 1})
    branch(repo, "feat", {"tools/x.py": "X = 1\n"})
    r = by_name(lb.check(repo["root"], ["feat"], gh=gh_local_main(repo)))["feat"]
    assert not r["ready"]
    assert any(x.startswith("item 7: no mutation record for feat") for x in r["refusals"]), r["refusals"]


def test_step_9_notes_when_main_has_no_checklist(repo):
    (repo["root"] / "tools" / "design_checklist.py").unlink()
    branch(repo, "feat", {"tools/x.py": "X = 1\n"})
    r = by_name(lb.check(repo["root"], ["feat"], gh=gh_local_main(repo)))["feat"]
    assert r["steps"]["mutation_record"]["ok"] is None
    assert any("main has no tools/design_checklist.py" in n for n in r.get("notes", []))
    assert not any(x.startswith("item 7") for x in r["refusals"])


def test_step_9_refuses_when_mains_checklist_fails_to_run(repo):
    (repo["root"] / "tools" / "design_checklist.py").write_text("raise SystemExit(5)\n")
    branch(repo, "feat", {"tools/x.py": "X = 1\n"})
    r = by_name(lb.check(repo["root"], ["feat"], gh=gh_local_main(repo)))["feat"]
    assert not r["ready"]
    assert any("item 7 not checked" in x and "rc 5" in x for x in r["refusals"]), r["refusals"]


def test_run_passes_extra_env_to_the_child():
    """standin-1205 mutation survivor: extra_env reaches the process run() starts."""
    rc, out, _ = lb.run([sys.executable, "-c", "import os;print(os.environ.get('CMG_X',''))"],
                        extra_env={"CMG_X": "1"})
    assert rc == 0 and out.strip() == "1"



# --- Target (a) (owner RULING 2026-11-29 14:28, swarm 112926b S8) --------------------------
# Main went red on 2026-11-29 after a chain was pushed from a dry run made without --suite:
# the dry run printed push commands for a merged tree no suite had run on.

def test_mp_dry_run_without_suite_prints_no_push_command(mp):
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    rep = run_mp(mp, ["one"], want_suite=False)
    assert rep["commands"] == [], rep["commands"]
    assert not rep["ok"]
    # The chain is still built; the push-gate preview now runs only after a suite (org,
    # 2026-12-02), since the pre-push gate needs the suite's PASS row for the chain tree.
    assert rep["chain_tip"] and rep["gate"] is None
    assert any("--suite" in r and "merged tree" in r for r in rep["refusals"]), rep["refusals"]
    text = lb.render_merge_push(rep)
    assert "push origin" not in text and "One push lands" not in text


def test_mp_dry_run_with_suite_prints_push_commands(mp):
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    rep = run_mp(mp, ["one"], want_suite=True)
    assert rep["ok"] and rep["suite"]["ok"] is True
    assert sum("push origin" in c for c in rep["commands"]) == 1


def test_cli_dry_run_without_suite_prints_no_push_command(mp, monkeypatch, capsys):
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    seen = {}
    real = lb.merge_push

    def fake(root, branches, **kw):
        seen.update(kw)
        return real(mp["root"], branches, dry_run=kw["dry_run"], want_suite=kw["want_suite"],
                    busy=lambda: [], run_preflight=lambda m: PF_OK,
                    checkers=mp["root"] / "tools", gh=gh_local_main(mp))

    monkeypatch.setattr(lb, "merge_push", fake)
    lb.main(["one", "--merge-push", "--dry-run", "--json"])
    out = json.loads(capsys.readouterr().out)
    assert seen["want_suite"] is False and out["commands"] == []


# ---- suite-reuse-1202: merge-push passes --reuse to a checker that accepts it -----------

SUITE_STUB_REUSE = ("import json, os, sys\n"
                    "if sys.argv[1:] == ['run', '--help']:\n"
                    "    print('options:\\n  --wait WAIT\\n  --reuse'); sys.exit(0)\n"
                    "open(os.environ['LB_ARGV_LOG'], 'a').write(json.dumps(['suite', *sys.argv[1:]]) + '\\n')\n"
                    "print(json.dumps({'status': 'ok', 'reused': os.environ.get('LB_REUSED') == '1'}))\n"
                    "sys.exit(int(os.environ.get('LB_SUITE_RC', '0')))\n")


def _install_reuse_stub(mp):
    (mp["root"] / "tools" / "suite_record.py").write_text(SUITE_STUB_REUSE)
    sh(mp["root"], "commit", "-qam", "checkers accept --reuse")
    sh(mp["root"], "update-ref", "refs/remotes/origin/main", sh(mp["root"], "rev-parse", "HEAD"))
    mp["base"] = sh(mp["root"], "rev-parse", "HEAD")


@pytest.mark.parametrize("reused", ["1", "0"])
def test_mp_passes_reuse_and_reports_it(mp, monkeypatch, reused):
    _install_reuse_stub(mp)
    monkeypatch.setenv("LB_REUSED", reused)
    wt, tip = ready_branch(mp, "one", {"one.py": "x = 1\n"})
    seed_branch_ledgers(wt, tip)
    rep = run_mp(mp, ["one"], dry_run=False)
    assert rep["ok"], rep
    argv = [json.loads(x) for x in Path(os.environ["LB_ARGV_LOG"]).read_text().splitlines()]
    suite = [a for a in argv if a[:2] == ["suite", "run"]]
    assert suite and all("--reuse" in a for a in suite)
    assert rep["suite"]["reused"] is (reused == "1")


def test_mp_does_not_pass_reuse_to_a_checker_that_lacks_it(mp):
    wt, tip = ready_branch(mp, "one", {"one.py": "x = 1\n"})     # SUITE_STUB: --wait only
    seed_branch_ledgers(wt, tip)
    rep = run_mp(mp, ["one"], dry_run=False)
    assert rep["ok"], rep
    argv = [json.loads(x) for x in Path(os.environ["LB_ARGV_LOG"]).read_text().splitlines()]
    suite = [a for a in argv if a[:2] == ["suite", "run"]]
    assert suite and all("--reuse" not in a for a in suite)
    assert rep["suite"]["reused"] is False


def test_a_failed_suite_is_never_reported_reused(mp, monkeypatch):
    _install_reuse_stub(mp)
    monkeypatch.setenv("LB_REUSED", "1")
    monkeypatch.setenv("LB_SUITE_RC", "1")
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    rep = run_mp(mp, ["one"], dry_run=False)
    assert not rep["ok"] and rep["suite"]["reused"] is False


def test_suite_supports_reuse_asks_the_parser(tmp_path):
    parser = ("import argparse\n"
              "ap = argparse.ArgumentParser()\nsub = ap.add_subparsers(dest='c')\n"
              "run = sub.add_parser('run')\n{extra}\nap.parse_args()\n")
    real = tmp_path / "real.py"
    real.write_text(parser.format(extra="run.add_argument('--reuse', action='store_true')"))
    other = tmp_path / "other.py"
    other.write_text('# "--reuse" one day\n' + parser.format(extra="run.add_argument('--wait')"))
    assert lb.suite_supports_reuse(real) is True
    assert lb.suite_supports_reuse(other) is False
    assert lb.suite_supports_wait(other) is True and lb.suite_supports_wait(real) is False
    assert lb.suite_supports_reuse(tmp_path / "missing.py") is False


def test_the_real_suite_record_accepts_reuse():
    assert lb.suite_supports_reuse(Path(lb.__file__).resolve().parent / "suite_record.py")


@pytest.mark.parametrize("out,want", [
    ('{"status": "ok", "reused": true}\n', True),
    ('noise\n{"status": "ok", "reused": true}\n', True),
    ('{"status": "ok", "reused": false}\n', False),
    ('{"status": "ok", "recorded": true}\n', False),
    ('{"reused": "true"}\n', False),
    ('[1]\n', False),
    ('not json\n', False),
    ('', False),
])
def test_suite_reused_reads_the_last_json_line(out, want):
    assert lb.suite_reused(out) is want


def test_land_branch_never_builds_the_reuse_key():
    """One definition (brief L1): the key is suite_record.reuse_key; land_branch only passes
    --reuse to the main checkout's suite_record and must not compute or read a key itself."""
    import ast
    src = Path(lb.__file__).read_text(encoding="utf-8")
    called = {n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", None)
              for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Call)}
    assert not called & {"reuse_key", "find_pass", "has_pass", "is_pass_row", "merged_tree"}
    assert '"--reuse"' in src


# ---- org 2026-12-02: L5's pre-push gate refuses a tree with no suite PASS row, so merge_push
# must run the push-gate preview AFTER the suite run writes that row, not before it.

PASS_ROW_HOOK = """#!/bin/bash
in="$(cat)"
case "$in" in
  *refs/heads/main*)
    tip="${in%% *}"
    tree="$(git rev-parse "$tip^{tree}")"
    ledger="$(git rev-parse --path-format=absolute --git-common-dir)/../tools/.suite-ledger.jsonl"
    if ! grep -q "$tree" "$ledger" 2>/dev/null; then
      echo "BLOCKED: no suite PASS row for tree $tree" >&2; exit 1
    fi
    echo "PREVIEW_SAW_ROW $tree" >> "$LB_PUSH_LOG"
    exit 0;;
esac
exit 0
"""
SUITE_STUB_WRITES_ROW = (
    "import json, os, subprocess, sys\n"
    "if sys.argv[1:] == ['run', '--help']:\n"
    "    print('options:\\n  --wait WAIT'); sys.exit(0)\n"
    "a = sys.argv[1:]\n"
    "open(os.environ['LB_ARGV_LOG'], 'a').write(json.dumps(['suite', *a]) + '\\n')\n"
    "rc = int(os.environ.get('LB_SUITE_RC', '0'))\n"
    "if rc == 0 and os.environ.get('LB_SUITE_NO_ROW') != '1':\n"
    "    root = a[a.index('--repo-root') + 1]\n"
    "    tip = a[a.index('--branch') + 1]\n"
    "    tree = subprocess.run(['git', '-C', root, 'rev-parse', tip + '^{tree}'],\n"
    "                          capture_output=True, text=True).stdout.strip()\n"
    "    open(os.path.join(root, 'tools', '.suite-ledger.jsonl'), 'a').write(\n"
    "        json.dumps({'kind': 'suite', 'verdict': 'pass', 'tree': tree}) + '\\n')\n"
    "print(json.dumps({'status': 'ok' if rc == 0 else 'error'}))\n"
    "sys.exit(rc)\n")


def _install_pass_row_gate(mp):
    root = mp["root"]
    (root / "tools" / "hooks" / "pre-push").write_text(PASS_ROW_HOOK)
    (root / "tools" / "suite_record.py").write_text(SUITE_STUB_WRITES_ROW)
    sh(root, "commit", "-qam", "checkers: PASS-row push gate")
    sh(root, "update-ref", "refs/remotes/origin/main", sh(root, "rev-parse", "HEAD"))
    mp["base"] = sh(root, "rev-parse", "HEAD")
    installed = Path(sh(root, "rev-parse", "--path-format=absolute", "--git-path",
                        "hooks")) / "pre-push"
    installed.write_text(PASS_ROW_HOOK)


def _two_built_branches(mp):
    """Two READY branches, each with the builder's PASS row for its own one-branch merge onto
    main (rule 10), so check()'s per-branch gate clears both. The two-branch chain's tree is
    new: no row exists for it until merge_push's own suite run writes one."""
    root = mp["root"]
    for name in ("one", "two"):
        wt, tip = ready_branch(mp, name, {f"{name}.py": f"{name} = 1\n"})
        seed_branch_ledgers(wt, tip)
        tree = sh(root, "merge-tree", "--write-tree", mp["base"], tip).splitlines()[0]
        with (root / "tools" / ".suite-ledger.jsonl").open("a") as fh:
            fh.write(json.dumps({"kind": "suite", "verdict": "pass", "tree": tree}) + "\n")


def test_mp_previews_the_push_gate_after_the_suite_writes_its_row(mp):
    _install_pass_row_gate(mp)
    _two_built_branches(mp)
    rep = run_mp(mp, ["one", "two"], dry_run=False)
    assert rep["ok"], rep["refusals"]
    assert [b["branch"] for b in rep["built"]] == ["one", "two"]
    assert rep["gate"]["ok"] and rep["suite"]["ok"]
    tree = sh(mp["root"], "rev-parse", rep["chain_tip"] + "^{tree}")
    assert f"PREVIEW_SAW_ROW {tree}" in Path(os.environ["LB_PUSH_LOG"]).read_text()


def test_a_suite_failure_refuses_before_the_preview_runs(mp, monkeypatch):
    _install_pass_row_gate(mp)
    _two_built_branches(mp)
    monkeypatch.setenv("LB_SUITE_RC", "1")
    rep = run_mp(mp, ["one", "two"], dry_run=False)
    assert not rep["ok"] and rep["suite"]["ok"] is False
    assert rep["gate"] is None                           # never previewed: the suite refused
    assert any("full suite" in r for r in rep["refusals"])


def test_a_gate_refusal_after_a_passing_suite_still_refuses(mp, monkeypatch):
    _install_pass_row_gate(mp)
    _two_built_branches(mp)
    monkeypatch.setenv("LB_SUITE_NO_ROW", "1")           # suite passes, writes no row
    rep = run_mp(mp, ["one", "two"], dry_run=False)
    assert not rep["ok"] and rep["commands"] == []
    assert rep["suite"]["ok"] is True and rep["gate"]["ok"] is False
    assert any(r.startswith("push gate rc 1") for r in rep["refusals"])


# ---- org 2026-12-02: the landing-order constraint, executable. merge_push driven through a
# copy of L5's real pre-push hook (wiring-1202 f1b8f04c: gate 3 refuses a pushed tip with no
# suite PASS row, via the real `suite_record.py check`), with the real suite_record and gate.

REAL_GATE_HOOK = Path(__file__).resolve().parents[1] / "fixtures" / "land_branch" / \
    "pre-push-pass-row-gate"
STUBBED = {"audit_pii_record.py", "check_public_pii.py"}     # mp's stubs stay


def _real_gate_checkout(mp):
    """mp, with the real tools (bar mp's audit and PII stubs), L5's hook installed and
    tracked, and one passing test so suite_record's pytest collects something."""
    root = mp["root"]
    for f in TOOLS_DIR.glob("*.py"):
        if f.name not in STUBBED:
            shutil.copy2(f, root / "tools" / f.name)
    hook = REAL_GATE_HOOK.read_text()
    (root / "tools" / "hooks" / "pre-push").write_text(hook)
    (root / "tests").mkdir(exist_ok=True)
    (root / "tests" / "test_ok.py").write_text("def test_ok():\n    assert True\n")
    with (root / ".gitignore").open("a") as fh:
        fh.write("__pycache__/\n.pytest_cache/\n")
    sh(root, "add", "-A")
    sh(root, "commit", "-qm", "real checkers + PASS-row gate")
    mp["base"] = sh(root, "rev-parse", "HEAD")
    sh(root, "update-ref", "refs/remotes/origin/main", mp["base"])
    installed = Path(sh(root, "rev-parse", "--path-format=absolute", "--git-path",
                        "hooks")) / "pre-push"
    installed.write_text(hook)
    installed.chmod(0o755)
    for name in (".cross-model-ledger.jsonl", ".audit-pii-ledger.jsonl"):
        (root / "tools" / name).touch()                 # the real gate reads main's ledgers


def _builder_suite(mp, name):
    """Rule 10: the builder records a PASS row for its branch merged onto main."""
    r = subprocess.run([sys.executable, str(mp["root"] / "tools" / "suite_record.py"),
                        "--repo-root", str(mp["root"]), "run", "--branch", name,
                        "--base", "main"], capture_output=True, text=True, timeout=600,
                       env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]


def _old_order_land_branch():
    """land_branch as it was before this change (gate preview BEFORE the suite), loaded
    from the commit this branch started from, under its own module name."""
    import importlib.util
    src = subprocess.run(["git", "-C", str(TOOLS_DIR.parent), "show",
                          "91cd3f54:tools/land_branch.py"], capture_output=True, text=True,
                         check=True).stdout
    path = Path(tempfile.mkdtemp()) / "land_branch_old.py"
    path.write_text(src)
    spec = importlib.util.spec_from_file_location("land_branch_old", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("order", ["new", "old"])
def test_two_branches_land_through_the_real_pass_row_gate_only_in_the_new_order(mp, order):
    _real_gate_checkout(mp)
    for name in ("one", "two"):
        wt, tip = ready_branch(mp, name, {f"notes/{name}.md": f"{name}\n"})
        seed_branch_ledgers(wt, tip)
        _builder_suite(mp, name)
    mod = lb if order == "new" else _old_order_land_branch()
    rep = mod.merge_push(mp["root"], ["one", "two"], dry_run=False, busy=lambda: [],
                         run_preflight=lambda main: PF_OK, gh=gh_local_main(mp),
                         want_suite=True)
    if order == "new":
        assert rep["ok"], (rep["refusals"], rep["held"])
        assert [b["branch"] for b in rep["built"]] == ["one", "two"]
        assert rep["suite"]["ok"] and rep["gate"]["ok"]
    else:
        assert not rep["ok"]
        assert any("push gate" in r for r in rep["refusals"]), rep["refusals"]
        assert "no suite PASS row" in json.dumps(rep["gate"])


# ---- ready-by-morning C2 (design 120426, R6 + R9): the round cap and the push line ----------
# A round is one distinct `tree` among the cross-model ledger's review rows whose `branch` is
# the branch (codex_verify records it from 2026-12-04). Rows with no branch are not counted.

def _ledger(path: Path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        for r in rows:
            fh.write((r if isinstance(r, str) else json.dumps(r)) + "\n")


def _row(tree, branch="feat", **kw):
    r = {"model": "codex", "family": "openai", "tree": tree, "findings": [], "waived": False}
    if branch is not None:
        r["branch"] = branch
    return {**r, **kw}


T = ["%040x" % (i + 1) for i in range(6)]

ROUND_CASES = [
    # (id, rows in main's ledger, rows in the worktree's ledger, rounds, refused)
    ("three trees: at the cap", [_row(T[0]), _row(T[1]), _row(T[2])], [], 3, False),
    ("four trees: over the cap", [_row(t) for t in T[:4]], [], 4, True),
    ("two models on one tree are one round",
     [_row(T[0]), _row(T[0], model="grok"), _row(T[1]), _row(T[2])], [], 3, False),
    ("a row with no branch is not counted", [_row(t) for t in T[:3]] + [_row(T[3], None)], [],
     3, False),
    ("another branch's rows are not counted",
     [_row(t) for t in T[:3]] + [_row(T[3], "other")], [], 3, False),
    ("a row with tree null is not a round", [_row(t) for t in T[:3]] + [_row(None)], [], 3, False),
    ("a waiver row is not a review", [_row(t) for t in T[:3]] + [_row(T[3], waived=True)], [],
     3, False),
    ("malformed lines are skipped", [_row(t) for t in T[:3]] + ["{not json", "[1]"], [], 3, False),
    ("main and worktree ledgers together", [_row(T[0]), _row(T[1])], [_row(T[2]), _row(T[3])],
     4, True),
    ("a row in both ledgers counts once", [_row(t) for t in T[:3]], [_row(T[2]), _row(T[1])],
     3, False),
    ("no rows at all", [], [], 0, False),
    ("five trees", [_row(t) for t in T[:5]], [], 5, True),
]


@pytest.mark.parametrize("main_rows,wt_rows,rounds,refused",
                         [c[1:] for c in ROUND_CASES], ids=[c[0] for c in ROUND_CASES])
def test_review_rounds_are_distinct_trees_for_the_branch(repo, main_rows, wt_rows, rounds,
                                                         refused):
    wt, _ = branch(repo, "feat", {"f.py": "x = 1\n"})
    _ledger(repo["root"] / "tools" / lb.CROSS_LEDGER, main_rows)
    _ledger(wt / "tools" / lb.CROSS_LEDGER, wt_rows)
    r = by_name(lb.check(repo["root"], ["feat"], gh=gh_local_main(repo)))["feat"]
    step = r["steps"]["review_rounds"]
    assert step["rounds"] == rounds and step["cap"] == 3 and step["ok"] is (not refused)
    cap_refusals = [x for x in r["refusals"] if "review rounds" in x]
    assert bool(cap_refusals) is refused
    assert r["ready"] is (not refused), r["refusals"]


def test_the_round_cap_refusal_names_the_cap_and_the_design_question(repo):
    wt, _ = branch(repo, "feat", {"f.py": "x = 1\n"})
    _ledger(repo["root"] / "tools" / lb.CROSS_LEDGER, [_row(t) for t in T[:4]])
    r = by_name(lb.check(repo["root"], ["feat"], gh=gh_local_main(repo)))["feat"]
    [msg] = [x for x in r["refusals"] if "review rounds" in x]
    assert "4 review rounds" in msg and "cap of 3" in msg
    assert "decision_write.py add" in msg and "one design question" in msg


def test_review_rounds_helper_reads_only_existing_files(tmp_path):
    assert lb.review_rounds([tmp_path / "missing.jsonl"], "feat") == []
    p = tmp_path / "l.jsonl"
    _ledger(p, [_row(T[1]), _row(T[0]), _row(T[1], model="grok")])
    assert lb.review_rounds([p, tmp_path / "missing.jsonl"], "feat") == sorted([T[0], T[1]])


def test_render_shows_the_round_cap_refusal(repo):
    branch(repo, "feat", {"f.py": "x = 1\n"})
    _ledger(repo["root"] / "tools" / lb.CROSS_LEDGER, [_row(t) for t in T[:4]])
    text = lb.render(lb.check(repo["root"], ["feat"], gh=gh_local_main(repo)))
    assert "review_rounds=FAIL" in text and "cap of 3" in text


def test_mp_holds_a_branch_over_the_round_cap(mp):
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    ready_branch(mp, "feat", {"f.py": "x = 1\n"})
    _ledger(mp["root"] / "tools" / lb.CROSS_LEDGER, [_row(t) for t in T[:4]])
    rep = run_mp(mp, ["one", "feat"])
    assert rep["ok"] and [b["branch"] for b in rep["built"]] == ["one"]
    assert any("cap of 3" in x for x in held(rep)["feat"])


def _joined(commands):
    return "! " + " && ".join(c[2:] for c in commands)


def test_mp_push_line_joins_the_commands_into_one_line(mp):
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    rep = run_mp(mp, ["one"])
    assert rep["ok"]
    line = rep["push_line"]
    assert line == _joined(rep["commands"])
    assert "\n" not in line and line.count(" && ") == len(rep["commands"]) - 1 == 2
    assert line.startswith(f"! git -C {mp['root']} push origin {rep['chain_tip']}:refs/heads/main")
    assert line.count("!") == 1
    text = lb.render_merge_push(rep)
    assert line in text.splitlines()


@pytest.mark.parametrize("kw", [{"want_suite": False}, {"busy": lambda: ["git push x"]}])
def test_mp_refused_run_has_no_push_line(mp, kw):
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    rep = run_mp(mp, ["one"], **kw)
    assert not rep["ok"] and rep["push_line"] is None
    assert "push line" not in lb.render_merge_push(rep).lower()


def test_mp_lists_each_refused_branch_with_its_first_refusal(mp):
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    branch(mp, "nodesc", {"n.py": "n = 1\n"})
    ready_branch(mp, "feat", {"f.py": "x = 1\n"})
    _ledger(mp["root"] / "tools" / lb.CROSS_LEDGER, [_row(t) for t in T[:4]])
    rep = run_mp(mp, ["one", "nodesc", "feat"])
    h = held(rep)
    assert rep["not_ready"] == [{"branch": b, "first_refusal": h[b][0]}
                                for b in ("nodesc", "feat")]
    text = lb.render_merge_push(rep)
    assert "Not ready (first refusal each):" in text
    for b in ("nodesc", "feat"):
        assert f"  {b}: {h[b][0]}" in text.splitlines()


def _cli_mp(mp, monkeypatch):
    monkeypatch.setattr(lb, "gh_json", gh_local_main(mp))
    monkeypatch.setattr(lb, "busy_processes", lambda: [])
    real = lb.merge_push
    monkeypatch.setattr(lb, "merge_push", lambda *a, **k: real(
        *a, **{**k, "checkers": mp["root"] / "tools", "run_preflight": lambda m: PF_OK}))


@pytest.mark.parametrize("as_json", [True, False])
def test_cli_push_line_file_gets_the_line(mp, monkeypatch, capsys, as_json):
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    _cli_mp(mp, monkeypatch)
    out_file = mp["tmp"] / "overnight-120426" / "push-line.txt"
    argv = ["--repo-root", str(mp["root"]), "--merge-push", "--dry-run", "--suite",
            "--push-line-file", str(out_file), "one"] + (["--json"] if as_json else [])
    assert lb.main(argv) == 0
    out = capsys.readouterr().out
    line = out_file.read_text(encoding="utf-8")
    assert line.endswith("\n") and line.count("\n") == 1 and " && " in line
    if as_json:
        assert json.loads(out)["push_line"] == line.rstrip("\n")
    else:
        assert line.rstrip("\n") in out.splitlines()


def test_cli_refused_run_leaves_no_push_line_file(mp, monkeypatch, capsys):
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    _cli_mp(mp, monkeypatch)
    out_file = mp["tmp"] / "push-line.txt"
    out_file.write_text("! git push stale\n", encoding="utf-8")   # yesterday's line
    rc = lb.main(["--repo-root", str(mp["root"]), "--merge-push", "--dry-run",
                  "--push-line-file", str(out_file), "one"])   # no --suite: refused
    assert rc == 1 and not out_file.exists()


@pytest.mark.parametrize("argv", [
    ["--push-line-file", "x.txt", "one"],
    ["--merge-push", "--push-line-file", "x.txt", "one"],
])
def test_cli_push_line_file_needs_a_merge_push_dry_run(mp, argv, capsys):
    assert lb.main(["--repo-root", str(mp["root"]), *argv]) == 2
    assert "--push-line-file needs --merge-push --dry-run" in capsys.readouterr().err


# ---------------------------------------------------------------- C5: per-branch suites
# land_branch --merge-push --dry-run --suite runs every branch's missing per-branch suite itself,
# at most min(capacity_probe slots, --jobs) at once, and holds a branch whose merged tree has
# no PASS row before the chain is built (design 120426 C5, swarm 120426c S1).

BRANCH_SUITE_STUB = r'''import json, os, sys, time
a = sys.argv[1:]
if a == ["run", "--help"]:
    print("options:\n  --wait WAIT"); sys.exit(0)
log = os.environ["LB_ARGV_LOG"]
open(log, "a").write(json.dumps(["suite", *a]) + "\n")
tips = json.loads(os.environ.get("LB_TIPS", "{}"))          # tip -> branch name
passed = os.environ["LB_PASS_FILE"]
def has_pass(b):
    return os.path.exists(passed) and b in open(passed).read().split()
if a[0] == "check":
    b = tips.get(a[a.index("--tip") + 1], "?")
    sys.exit(0 if has_pass(b) else 1)
if a[0] == "status":
    b = a[a.index("--branch") + 1]
    sys.exit(1 if b in os.environ.get("LB_HELD", "").split(",") else 0)
b = a[a.index("--branch") + 1]
if b not in tips.values():                  # the chain run: --branch is the chain tip sha
    print(json.dumps({"status": "ok"})); sys.exit(0)
gf = os.environ.get("LB_GRANTS_FILE")
granted = bool(gf and os.path.exists(gf) and b in open(gf).read())
open(os.environ["LB_TIMES"], "a").write(json.dumps(
    {"b": b, "ev": "start", "t": time.time(), "pid": os.getpid(), "granted": granted}) + "\n")
time.sleep(float(os.environ.get("LB_SLEEP", "0.6")))
open(os.environ["LB_TIMES"], "a").write(json.dumps({"b": b, "ev": "end", "t": time.time()}) + "\n")
if b in os.environ.get("LB_FAIL", "").split(","):
    print(json.dumps({"status": "error", "code": "tests_failed"})); sys.exit(1)
if b not in os.environ.get("LB_NO_ROW", "").split(","):
    open(passed, "a").write(b + "\n")
print(json.dumps({"status": "ok", "recorded": True})); sys.exit(0)
'''


@pytest.fixture
def bs(tmp_path, monkeypatch):
    """A tools dir with the per-branch stub, and the env it reads."""
    tools = tmp_path / "bs-tools"
    tools.mkdir()
    (tools / "suite_record.py").write_text(BRANCH_SUITE_STUB)
    monkeypatch.setenv("LB_ARGV_LOG", str(tmp_path / "bs-argv.log"))
    monkeypatch.setenv("LB_PASS_FILE", str(tmp_path / "passed.txt"))
    monkeypatch.setenv("LB_TIMES", str(tmp_path / "times.jsonl"))
    for k in ("LB_HELD", "LB_FAIL", "LB_NO_ROW", "LB_GRANTS_FILE", "LB_SLEEP"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(lb, "SUITE_POLL_S", 0.05)
    # No real heavy-job gate in these tests unless a row turns it on.
    import heavy_grant as hg
    monkeypatch.setattr(hg, "gate_active", lambda path, now=None: False)
    wt = tmp_path / "wt"
    wt.mkdir()
    return {"tools": tools, "tmp": tmp_path, "wt": wt}


def _todo(bs, names, monkeypatch):
    tips = {f"{i:040x}": n for i, n in enumerate(names, 1)}
    monkeypatch.setenv("LB_TIPS", json.dumps(tips))
    return {n: (t, str(bs["wt"])) for t, n in tips.items()}


def _times(bs):
    f = bs["tmp"] / "times.jsonl"
    return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []


def _max_overlap(rows):
    ev = sorted((r["t"], 1 if r["ev"] == "start" else -1) for r in rows)
    cur = best = 0
    for _, d in ev:
        cur += d
        best = max(best, cur)
    return best


def _argv(bs):
    f = bs["tmp"] / "bs-argv.log"
    return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []


def _run_bs(bs, todo, slots=2, jobs=3, **kw):
    return lb.start_branch_suites(bs["tmp"], bs["tools"] / "suite_record.py", "b" * 40, todo,
                                  jobs, reading={"slots": slots, "mem_free_pct": 60,
                                                 "load1": 1.0}, **kw)


# (slots, jobs, expected peak): the peak is min(slots, jobs), never a literal 3 (2515.F1).
@pytest.mark.parametrize("slots,jobs,peak", [(2, 3, 2), (1, 3, 1), (2, 1, 1), (3, 3, 3)])
def test_branch_suites_run_at_once_up_to_the_slot_count(bs, monkeypatch, slots, jobs, peak):
    todo = _todo(bs, ["a", "b", "c"], monkeypatch)
    res = _run_bs(bs, todo, slots=slots, jobs=jobs)
    assert {b: r["state"] for b, r in res.items()} == dict.fromkeys("abc", "started")
    assert all(r["hold"] is None and r["rc"] == 0 for r in res.values())
    rows = _times(bs)
    assert sorted(r["b"] for r in rows if r["ev"] == "start") == ["a", "b", "c"]
    assert _max_overlap(rows) == peak


# One row per outcome of a branch: (env, expected state, held?, started?)
@pytest.mark.parametrize("env,state,held,started", [
    ({}, "started", False, True),
    ({"LB_FAIL": "a"}, "failed", True, True),
    ({"LB_NO_ROW": "a"}, "started", True, True),      # exit 0 but no PASS row
    ({"LB_HELD": "a"}, "held", True, False),          # its lock is held: never started
])
def test_branch_suite_outcome_table(bs, monkeypatch, env, state, held, started):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    todo = _todo(bs, ["a"], monkeypatch)
    r = _run_bs(bs, todo)["a"]
    assert r["state"] == state
    assert bool(r["hold"]) is held
    assert any(x["b"] == "a" for x in _times(bs)) is started


def test_branch_with_a_pass_row_starts_no_suite(bs, monkeypatch):
    (bs["tmp"] / "passed.txt").write_text("a\n")
    todo = _todo(bs, ["a", "b"], monkeypatch)
    res = _run_bs(bs, todo)
    assert res["a"]["state"] == "skipped" and res["a"]["hold"] is None
    assert res["b"]["state"] == "started"
    assert [x["b"] for x in _times(bs) if x["ev"] == "start"] == ["b"]


def test_no_slots_starts_nothing_and_holds_each(bs, monkeypatch):
    todo = _todo(bs, ["a", "b"], monkeypatch)
    res = _run_bs(bs, todo, slots=0)
    assert {r["state"] for r in res.values()} == {"held"}
    assert all("capacity_probe gives 0 slot(s)" in r["hold"] for r in res.values())
    assert _times(bs) == []


def test_branch_suite_argv_is_the_chain_argv_on_the_given_base(bs, monkeypatch):
    todo = _todo(bs, ["a"], monkeypatch)
    _run_bs(bs, todo)
    tool = bs["tools"] / "suite_record.py"
    runs = [x for x in _argv(bs) if x[:2] == ["suite", "run"]]
    assert runs == [["suite", *lb.suite_run_argv(tool, "a", "b" * 40, bs["tmp"])[2:]]]
    checks = [x for x in _argv(bs) if x[:2] == ["suite", "check"]]
    assert checks and all(x[-2:] == ["--base", "b" * 40] for x in checks)
    status = [x for x in _argv(bs) if x[:2] == ["suite", "status"]]
    assert status == [["suite", "status", "--branch", "a", "--repo-root", str(bs["tmp"])]]


@pytest.mark.parametrize("gate", [True, False])
def test_heavy_gate_on_writes_a_grant_before_each_start(bs, monkeypatch, gate):
    import heavy_grant as hg
    rows = []
    monkeypatch.setattr(hg, "gate_active", lambda path, now=None: gate)
    gfile = bs["tmp"] / "grants.txt"
    monkeypatch.setenv("LB_GRANTS_FILE", str(gfile))

    def grant(kind, wt, **kw):
        rows.append((kind, wt, kw))
        with gfile.open("a") as f:
            f.write(kw["note"] + "\n")
        return {}
    monkeypatch.setattr(hg, "grant", grant)
    todo = _todo(bs, ["a", "b"], monkeypatch)
    _run_bs(bs, todo)
    starts = [x for x in _times(bs) if x["ev"] == "start"]
    assert len(starts) == 2
    assert all(s["granted"] is gate for s in starts)
    assert len(rows) == (2 if gate else 0)
    assert all(k == "suite" and w == str(bs["wt"]) and kw["mem_free_pct"] == 60
               and kw["load1"] == 1.0 for k, w, kw in rows)


def test_a_grant_that_cannot_be_written_starts_nothing(bs, monkeypatch):
    import heavy_grant as hg
    monkeypatch.setattr(hg, "gate_active", lambda path, now=None: True)

    def refuse(*a, **k):
        raise hg.GrantError("bad_reading", "no")
    monkeypatch.setattr(hg, "grant", refuse)
    r = _run_bs(bs, _todo(bs, ["a"], monkeypatch))["a"]
    assert r["state"] == "held" and "grant was not written" in r["hold"]
    assert _times(bs) == []


def test_interrupt_stops_every_child_and_records_it(bs, monkeypatch):
    monkeypatch.setenv("LB_SLEEP", "30")
    todo = _todo(bs, ["a", "b"], monkeypatch)
    real_sleep = time_sleep = lb.time.sleep
    calls = []

    def interrupt(s):
        calls.append(s)
        if len(calls) == 11:          # one interrupt, as Ctrl-C sends
            raise KeyboardInterrupt
        real_sleep(0.05)
    monkeypatch.setattr(lb.time, "sleep", interrupt)
    out = {}
    with pytest.raises(KeyboardInterrupt):
        _run_bs(bs, todo, out=out)
    assert {b: (r["state"], r["code"]) for b, r in out.items()} == \
        {"a": ("failed", "interrupted"), "b": ("failed", "interrupted")}
    starts = [x for x in _times(bs) if x["ev"] == "start"]
    assert len(starts) == 2 and not [x for x in _times(bs) if x["ev"] == "end"]
    for s in starts:                  # the child is gone, so its suite lock is released
        with pytest.raises(ProcessLookupError):
            os.kill(s["pid"], 0)
    del time_sleep


def test_no_second_reuse_key_is_built():
    """One definition: suite_record.reuse_key is the only key; land_branch never calls it or
    builds its own."""
    src = (Path(lb.__file__)).read_text()
    code = "\n".join(ln.split("#", 1)[0] for ln in src.splitlines())
    assert not re.search(r"reuse_key\s*\(", code)
    assert code.count("def start_branch_suites(") == 1


# ---- the merge-push integration: a branch whose per-branch suite fails is never chained

def _install_branch_stub(mp, monkeypatch):
    (mp["root"] / "tools" / "suite_record.py").write_text(BRANCH_SUITE_STUB)
    sh(mp["root"], "commit", "-qam", "checkers: per-branch stub")
    sh(mp["root"], "update-ref", "refs/remotes/origin/main", sh(mp["root"], "rev-parse", "HEAD"))
    mp["base"] = sh(mp["root"], "rev-parse", "HEAD")
    monkeypatch.setenv("LB_PASS_FILE", str(mp["tmp"] / "passed.txt"))
    monkeypatch.setenv("LB_TIMES", str(mp["tmp"] / "times.jsonl"))
    monkeypatch.setenv("LB_SLEEP", "0.1")
    monkeypatch.setattr(lb, "SUITE_POLL_S", 0.05)
    monkeypatch.setattr(lb, "capacity_reading",
                        lambda: {"slots": 2, "mem_free_pct": 60, "load1": 1.0})
    import heavy_grant as hg
    monkeypatch.setattr(hg, "gate_active", lambda path, now=None: False)


@pytest.mark.parametrize("failing", ["one", "two"])
def test_mp_branch_whose_own_suite_fails_is_held_even_when_the_chain_passes(
        mp, monkeypatch, failing):
    _install_branch_stub(mp, monkeypatch)
    _, t1 = ready_branch(mp, "one", {"one.py": "x = 1\n"})
    _, t2 = ready_branch(mp, "two", {"two.py": "y = 2\n"})
    monkeypatch.setenv("LB_TIPS", json.dumps({t1: "one", t2: "two"}))
    monkeypatch.setenv("LB_FAIL", failing)
    rep = run_mp(mp, ["one", "two"])
    other = "two" if failing == "one" else "one"
    assert rep["ok"], rep                                   # the chain suite passed
    assert [b["branch"] for b in rep["built"]] == [other]
    assert rep["branch_suites"][failing]["state"] == "failed"
    assert rep["branch_suites"][other]["state"] == "started"
    tip = t1 if failing == "one" else t2
    assert tip not in rep["push_line"] and not any(tip in c for c in rep["commands"])
    reasons = held(rep)[failing]
    assert "has no PASS row" in reasons[0]
    if failing == "one":            # first in merge order: says the rest chained without it
        assert reasons[1] == "held before the chain was built: two chained without it"
    else:
        assert len(reasons) == 1
    assert rep["not_ready"] == [{"branch": failing, "first_refusal": reasons[0]}]
    text = lb.render_merge_push(rep)
    assert f"SUITE  {failing}  failed (rc 1)" in text and f"HELD   {failing}" in text


def test_mp_per_branch_suites_overlap_then_chain(mp, monkeypatch):
    _install_branch_stub(mp, monkeypatch)
    tips = {}
    for n in ("one", "two", "three"):
        tips[ready_branch(mp, n, {f"{n}.py": "x = 1\n"})[1]] = n
    monkeypatch.setenv("LB_TIPS", json.dumps(tips))
    monkeypatch.setenv("LB_SLEEP", "0.6")
    rep = run_mp(mp, ["one", "two", "three"])
    assert rep["ok"], rep
    assert [b["branch"] for b in rep["built"]] == ["one", "two", "three"]
    assert _max_overlap([json.loads(x) for x in
                         (mp["tmp"] / "times.jsonl").read_text().splitlines()]) == 2
    argv = [json.loads(x) for x in Path(os.environ["LB_ARGV_LOG"]).read_text().splitlines()]
    runs = [a for a in argv if a[:2] == ["suite", "run"]]
    # three per-branch runs on GitHub main's sha, then the chain run last
    assert [a[a.index("--branch") + 1] for a in runs[:3]].count("one") == 1
    assert all(a[a.index("--base") + 1] == mp["base"] for a in runs)
    assert runs[-1][runs[-1].index("--branch") + 1] == rep["chain_tip"]


def test_mp_real_run_and_no_suite_runs_start_no_branch_suite(mp, monkeypatch):
    _install_branch_stub(mp, monkeypatch)
    _, t1 = ready_branch(mp, "one", {"one.py": "x = 1\n"})
    monkeypatch.setenv("LB_TIPS", json.dumps({t1: "one"}))
    rep = run_mp(mp, ["one"], want_suite=False)
    assert rep["branch_suites"] == {}
    assert not (mp["tmp"] / "times.jsonl").exists()


@pytest.mark.parametrize("argv,rc", [(["--jobs", "0"], 2), (["--jobs", "-1"], 2),
                                     (["--jobs", "x"], 2)])
def test_cli_jobs_must_be_a_positive_int(mp, capsys, argv, rc):
    assert lb.main(["one", "--merge-push", "--dry-run", "--suite", *argv,
                    "--repo-root", str(mp["root"])]) == rc


@pytest.mark.parametrize("argv,jobs", [([], lb.DEFAULT_JOBS), (["--jobs", "1"], 1),
                                       (["--jobs", "5"], 5)])
def test_cli_passes_jobs_to_merge_push(mp, monkeypatch, capsys, argv, jobs):
    seen = {}

    def fake(root, branches, **kw):
        seen.update(kw)
        return {"ok": False, "push_line": None, "dry_run": True, "built": [], "held": [],
                "refusals": ["x"], "backfill": {"cross": 0, "audit": 0, "written": False},
                "chain_tip": None, "not_ready": []}
    monkeypatch.setattr(lb, "merge_push", fake)
    lb.main(["one", "--merge-push", "--dry-run", "--suite", *argv, "--json",
             "--repo-root", str(mp["root"])])
    assert seen["jobs"] == jobs


# ---- the push line's main step, run for real (org note 3): one line, bash and zsh

def _ff_repo(tmp_path):
    root = tmp_path / "ff"
    root.mkdir(parents=True)
    sh(root, "init", "-q", "-b", "main")
    sh(root, "config", "user.email", "t@example.com")
    sh(root, "config", "user.name", "T")
    (root / "a").write_text("1\n")
    sh(root, "add", "-A")
    sh(root, "commit", "-qm", "a")
    old = sh(root, "rev-parse", "HEAD")
    (root / "a").write_text("2\n")
    sh(root, "commit", "-qam", "b")
    tip = sh(root, "rev-parse", "HEAD")
    sh(root, "reset", "-q", "--hard", old)       # main at old; tip is a fast-forward of it
    return root, old, tip


SHELLS = [s for s in ("zsh", "bash") if shutil.which(s)]


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("state", ["on-main", "other-branch", "detached"])
def test_ff_main_command_moves_main_only(tmp_path, shell, state):
    root, old, tip = _ff_repo(tmp_path / state)
    if state == "other-branch":
        sh(root, "checkout", "-q", "-b", "work")
    elif state == "detached":
        sh(root, "checkout", "-q", "--detach")
    head_before = sh(root, "rev-parse", "HEAD")
    line = lb.ff_main_command(root, tip)
    assert line.startswith("! ") and "\n" not in line
    p = subprocess.run([shell, "-c", line.removeprefix("! ")], capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    assert sh(root, "rev-parse", "refs/heads/main") == tip
    if state == "on-main":
        assert sh(root, "rev-parse", "HEAD") == tip
        assert sh(root, "status", "--porcelain") == ""          # the work tree moved too
    else:
        assert sh(root, "rev-parse", "HEAD") == head_before     # nothing else moved
    if state == "other-branch":
        assert sh(root, "rev-parse", "refs/heads/work") == old


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("state", ["on-main", "other-branch"])
def test_ff_main_command_refuses_a_non_fast_forward(tmp_path, shell, state):
    root, old, tip = _ff_repo(tmp_path / state)
    (root / "c").write_text("x\n")
    sh(root, "add", "-A")
    sh(root, "commit", "-qm", "diverge")
    diverged = sh(root, "rev-parse", "HEAD")
    if state == "other-branch":
        sh(root, "checkout", "-q", "-b", "work")
    p = subprocess.run([shell, "-c", lb.ff_main_command(root, tip).removeprefix("! ")],
                       capture_output=True, text=True)
    assert p.returncode != 0
    assert sh(root, "rev-parse", "refs/heads/main") == diverged


def test_push_line_runs_as_one_line_in_zsh_after_the_bang(mp):
    ready_branch(mp, "one", {"one.py": "x = 1\n"})
    rep = run_mp(mp, ["one"])
    assert rep["ok"]
    ff = lb.ff_main_command(mp["root"], rep["chain_tip"])
    assert rep["commands"][1] == ff
    assert f" && {ff.removeprefix('! ')} && " in rep["push_line"]
    if shutil.which("zsh"):          # parses as one zsh line (no execution)
        p = subprocess.run(["zsh", "-n", "-c", rep["push_line"].removeprefix("! ")],
                           capture_output=True, text=True)
        assert p.returncode == 0, p.stderr
