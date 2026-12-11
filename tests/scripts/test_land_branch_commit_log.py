"""tools/land_branch.py commit-log refusal (owner request, 2026-12-11): a branch cannot land
while any of its non-merge commits is named by no data/workstreams/*.md file in the MAIN
checkout. Real temp git repos; the workstream files are written by hand here because the
check reads them, it never writes them."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import land_branch as lb  # noqa: E402


def sh(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True).stdout.strip()


def commit(cwd, name, msg):
    (Path(cwd) / name).write_text(msg + "\n")
    sh(cwd, "add", "-A")
    sh(cwd, "commit", "-qm", msg)
    return sh(cwd, "rev-parse", "HEAD")


@pytest.fixture
def g(tmp_path):
    """main checkout with base on main, then branch `feat` with commits A and B, and a
    commit on main after the fork (outside the branch's range)."""
    root = tmp_path / "main"
    root.mkdir()
    sh(root, "init", "-q", "-b", "main")
    sh(root, "config", "user.email", "t@example.com")
    sh(root, "config", "user.name", "T")
    base = commit(root, "base.txt", "base")
    sh(root, "checkout", "-q", "-b", "feat")
    a = commit(root, "a.txt", "feat: add a")
    b = commit(root, "b.txt", "feat: add b")
    sh(root, "checkout", "-q", "main")
    later = commit(root, "later.txt", "main moves on")
    return {"root": root, "base": base, "a": a, "b": b, "later": later, "tip": b}


def log(root, text, name="orchestration.md"):
    ws = Path(root) / "data" / "workstreams"
    ws.mkdir(parents=True, exist_ok=True)
    (ws / name).write_text(text, encoding="utf-8")


def run_check(g, tip=None):
    return lb.commit_log_check(g["root"], g["root"], "main", tip or g["tip"])


# --------------------------------------------------------------- the table

@pytest.mark.parametrize("case,text,ok", [
    ("8-char mentions", "commits {a8} and {b8}\n", True),
    ("7-char mentions", "commits {a7}, {b7}.\n", True),
    ("full 40-char mentions", "{a40}\n{b40}\n", True),
    ("backticks and parens are boundaries", "`{a8}` ({b8})\n", True),
    ("one sha unlogged", "commit {a8}\n", False),
    ("nothing logged", "no shas here\n", False),
    ("sha8 inside a longer hex string", "{a8}ff00 {b8}ff00\n", False),
    ("sha8 after a hex prefix", "ff{a8} 0{b8}\n", False),
    ("sha8 glued to a letter", "x{a8} {b8}g\n", False),
    ("underscore italics are a boundary", "_{a8}_ and _{b8}_\n", True),
    ("6 chars is not a mention", "{a6} {b6}\n", False),
    ("diverging longer prefix", "{a8}{wrong} {b8}{wrong}\n", False),
    ("upper case mention", "{A8} {B8}\n", True),
])
def test_mention_table(g, case, text, ok):
    a, b = g["a"], g["b"]
    # a 10-char run that starts with the sha8 but whose 9th char differs from both shas
    wrong = next(c for c in "0123456789abcdef" if c not in (a[8], b[8])) + "0"
    fmt = dict(a8=a[:8], b8=b[:8], a7=a[:7], b7=b[:7], a40=a, b40=b, a6=a[:6], b6=b[:6],
               A8=a[:8].upper(), B8=b[:8].upper(), wrong=wrong)
    log(g["root"], text.format(**fmt))
    r = run_check(g)
    assert r["ok"] is ok, (case, r)


def test_unlogged_refusal_names_each_sha_its_subject_and_the_fix(g):
    log(g["root"], f"only {g['a'][:8]}\n")
    r = run_check(g)
    assert not r["ok"]
    assert [u["sha"] for u in r["unlogged"]] == [g["b"][:8]]
    assert r["unlogged"][0]["subject"] == "feat: add b"
    p = r["problem"]
    assert f"{g['b'][:8]} feat: add b" in p
    assert g["a"][:8] not in p
    assert "tools/workstream_write.py add-section" in p and "add-next" in p
    assert "workstream that owns the branch" in p


def test_both_unlogged_are_both_named(g):
    log(g["root"], "nothing\n")
    r = run_check(g)
    assert {u["sha"] for u in r["unlogged"]} == {g["a"][:8], g["b"][:8]}
    assert "2 commit(s)" in r["problem"]


def test_a_main_commit_after_the_fork_is_not_checked(g):
    log(g["root"], f"{g['a'][:8]} {g['b'][:8]}\n")
    r = run_check(g)
    assert r["ok"], r
    assert g["later"][:8] not in str(r)
    assert r["checked"] == 2


def test_merge_commit_is_exempt(g):
    root = g["root"]
    sh(root, "checkout", "-q", "-b", "side", g["base"])
    s = commit(root, "s.txt", "side: add s")
    sh(root, "checkout", "-q", "feat")
    sh(root, "merge", "-q", "--no-ff", "-m", "merge side into feat", "side")
    m = sh(root, "rev-parse", "HEAD")
    log(root, f"{g['a'][:8]} {g['b'][:8]} {s[:8]}\n")
    r = lb.commit_log_check(root, root, "main", m)
    assert r["ok"], r
    assert r["checked"] == 3
    # the side commit the merge brings in is still checked
    log(root, f"{g['a'][:8]} {g['b'][:8]}\n")
    r = lb.commit_log_check(root, root, "main", m)
    assert [u["sha"] for u in r["unlogged"]] == [s[:8]]


def test_any_workstream_file_counts_and_only_md_files(g):
    log(g["root"], f"{g['a'][:8]}\n", name="one.md")
    log(g["root"], f"{g['b'][:8]}\n", name="two.md")
    assert run_check(g)["ok"]
    (g["root"] / "data" / "workstreams" / "two.md").unlink()
    log(g["root"], f"{g['b'][:8]}\n", name="two.txt")
    assert not run_check(g)["ok"]


def test_a_file_outside_workstreams_does_not_count(g):
    log(g["root"], f"{g['a'][:8]}\n")
    (g["root"] / "data" / "other.md").write_text(f"{g['b'][:8]}\n")
    assert not run_check(g)["ok"]


def test_no_workstreams_dir_skips_with_a_stated_note(g):
    r = run_check(g)
    assert r["ok"] is True and r["skipped"] is True and r["data_dir"] is False
    assert "data/workstreams" in r["note"] and "skipped" in r["note"]


def test_data_dir_without_workstreams_is_reported_for_the_caller(g):
    (g["root"] / "data").mkdir()
    r = run_check(g)
    assert r["skipped"] is True and r["data_dir"] is True


def test_empty_workstreams_dir_refuses_every_commit(g):
    (g["root"] / "data" / "workstreams").mkdir(parents=True)
    r = run_check(g)
    assert not r["ok"] and not r.get("skipped")
    assert len(r["unlogged"]) == 2


def test_no_main_checkout_refuses(g):
    r = lb.commit_log_check(None, g["root"], "main", g["tip"])
    assert not r["ok"]
    assert lb.NO_TRUSTED in r["problem"]


def test_unlistable_range_refuses(g):
    log(g["root"], "x\n")
    r = lb.commit_log_check(g["root"], g["root"], "no-such-ref", g["tip"])
    assert not r["ok"]
    assert "could not list" in r["problem"]


def test_unreadable_workstream_file_refuses(g):
    log(g["root"], f"{g['a'][:8]} {g['b'][:8]}\n")
    (g["root"] / "data" / "workstreams" / "dir.md").mkdir()   # a .md that cannot be read
    r = run_check(g)
    assert not r["ok"]
    assert "could not read" in r["problem"]


def test_a_tip_equal_to_main_checks_nothing(g):
    log(g["root"], "x\n")
    r = lb.commit_log_check(g["root"], g["root"], "main", g["later"])
    assert r["ok"] and r["checked"] == 0


def test_an_archived_workstream_still_logs_its_commits(g):
    """fable r1 F2: `workstream_write.py archive` moves a file to a subfolder."""
    log(g["root"], "live, no shas\n")
    arch = g["root"] / "data" / "workstreams" / "archive"
    arch.mkdir()
    (arch / "done.md").write_text(f"{g['a'][:8]} {g['b'][:8]}\n", encoding="utf-8")
    assert run_check(g)["ok"]


def test_the_candidate_worktrees_log_is_not_read(g, tmp_path):
    """fable r1 F6: main and root differ; only main's data/workstreams counts."""
    log(g["root"], "main logs nothing\n")
    wt = tmp_path / "wt"
    sh(g["root"], "worktree", "add", "-q", str(wt), "feat")
    ws = wt / "data" / "workstreams"
    ws.mkdir(parents=True)
    (ws / "x.md").write_text(f"{g['a'][:8]} {g['b'][:8]}\n", encoding="utf-8")
    r = lb.commit_log_check(g["root"], wt, "main", g["tip"])
    assert not r["ok"] and len(r["unlogged"]) == 2
    r = lb.commit_log_check(wt, wt, "main", g["tip"])     # the same text, read as main
    assert r["ok"]


def test_branch_commits_is_the_one_range_rule(g):
    """fable r1 F4: commit_subjects and the gate list the same commits."""
    commits, _ = lb.branch_commits(g["root"], "main", g["tip"])
    assert commits == [(g["b"], "feat: add b"), (g["a"], "feat: add a")]
    assert lb.commit_subjects(g["root"], "main", g["tip"]) == ["feat: add b", "feat: add a"]
    assert lb.branch_commits(g["root"], "no-such-ref", g["tip"])[0] is None


@pytest.mark.parametrize("subject", ["sep line", "form\x0cfeed", "vert\x0btab",
                                     "next\x85line", "tab\tin subject"])
def test_a_subject_with_a_line_separator_does_not_crash(g, subject):
    """fable r2 F1: records are NUL-separated, so str.splitlines cannot split one."""
    root = g["root"]
    sh(root, "checkout", "-q", "feat")
    (root / "c.txt").write_text("c\n")
    sh(root, "add", "-A")
    sh(root, "commit", "-qm", subject)
    c = sh(root, "rev-parse", "HEAD")
    log(root, f"{g['a'][:8]} {g['b'][:8]}\n")
    r = lb.commit_log_check(root, root, "main", c)
    assert [u["sha"] for u in r["unlogged"]] == [c[:8]]
    assert r["unlogged"][0]["subject"] == subject


def test_show_signature_config_does_not_break_the_listing(g):
    """fable r2 F1: log.showSignature would add gpg lines to every record."""
    sh(g["root"], "config", "log.showSignature", "true")
    log(g["root"], f"{g['a'][:8]} {g['b'][:8]}\n")
    r = run_check(g)
    assert r["ok"] and r["checked"] == 2, r


def test_the_fix_names_create_for_a_branch_no_workstream_owns(g):
    """fable r2 F5: add-section refuses a file that does not exist."""
    log(g["root"], "x\n")
    assert "`tools/workstream_write.py create`" in run_check(g)["problem"]
