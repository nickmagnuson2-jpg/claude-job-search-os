"""tools/closeout.py: a worktree is removed only after its gitignored records are archived and the
reasons are on record. Every case runs on a throwaway repo with its own origin and backup."""
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import closeout  # noqa: E402
import learning_ledger  # noqa: E402

LEDGER = "tools/.cross-model-ledger.jsonl"
WHY = ["--why", "superseded", "--evidence", "ruling Q1"]
LESSON = ["--lesson", "1223:1"]
NOT_BACKED_UP = "not in the pushed backup"
DISPOSITION = learning_ledger.make_disposition("drop", "a reason long enough", "s6-abc123",
                                               "2026-12-23T10:00:00+00:00")


def git(cwd, *args):
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def commit(cwd, name):
    (cwd / name).write_text(name)
    git(cwd, "add", name)
    git(cwd, "commit", "-qm", name)
    return git(cwd, "rev-parse", "HEAD")


class Repo:
    def __init__(self, tmp):
        self.tmp, self.main = tmp, tmp / "main"
        git(tmp, "init", "-q", "--bare", "-b", "main", "origin.git")
        git(tmp, "init", "-q", "-b", "main", "main")
        for k, v in (("user.email", "t@example.com"), ("user.name", "t")):
            git(self.main, "config", k, v)
        git(self.main, "remote", "add", "origin", str(tmp / "origin.git"))
        (self.main / ".gitignore").write_text(
            "/output/\n/_archive/\n/tools/\n__pycache__/\n.env*\n.secrets*\n/.claude/\n/link\n/nested/\n")
        git(self.main, "add", ".gitignore")
        commit(self.main, "base")
        git(self.main, "push", "-q", "origin", "main")
        lessons = self.main / "output" / "lessons-1223" / "lessons.jsonl"
        lessons.parent.mkdir(parents=True)
        row = {"at": "2026-12-23T10:00:00+00:00", "swarm": "1223", "session": "s6-abc123",
               "kind": "mistake", "lesson": "a lesson that is long enough"}
        lessons.write_text("\n".join(map(json.dumps, (
            row, {**row, "kind": "bogus"}, {**row, "type": "dispose", "line": 1, "lesson_sha": "a" * 16,
                                        "disposition": DISPOSITION}))) + "\n")
        # The private backup: its own git folder over the main checkout.
        self.backup = tmp / "backup.git"
        git(tmp, "init", "-q", "--bare", str(self.backup))
        (self.main / "tools").mkdir()
        (self.main / "tools" / ".private-backup.conf").write_text(
            f'PRIVATE_GIT_DIR="{self.backup}"\n')
        self.wt = self.add("wt")

    def add(self, name, *how):
        wt = self.tmp / name
        git(self.main, "worktree", "add", "-q", *(how or ("-b", name)), str(wt))
        (wt / "tools").mkdir()
        (wt / LEDGER).write_text(name)
        return wt

    def push_backup(self):
        g = ["--git-dir", str(self.backup), "--work-tree", str(self.main),
             "-c", "user.email=t@example.com", "-c", "user.name=t"]
        git(self.main, *g, "add", "-f", "output/", str(closeout.ARCHIVE))
        git(self.main, *g, "commit", "-qm", "b")
        git(self.main, *g, "update-ref", "refs/remotes/origin/master", "HEAD")

    def window(self, *ends):
        with open(self.main / "output" / "swarm-events.jsonl", "a") as f:
            for stem, end in ends:
                f.write(json.dumps({"kind": "launch", "source": "launch", "stem": stem,
                                    "ends_at": end}) + "\n")


@pytest.fixture
def repo(tmp_path):
    return Repo(tmp_path.resolve())


def run(repo, capsys, *argv):
    code = closeout.main([str(a) for a in argv], root=repo.main)
    return code, json.loads(capsys.readouterr().out)


def refused(repo, capsys, wt, *args):
    """The reasons of a refused removal; the worktree must still be there."""
    code, out = run(repo, capsys, "remove", wt, *args)
    assert code == 1 and out["removed"] is False and wt.is_dir()
    return out["refused"]


def records(repo):
    return sorted((repo.main / closeout.ARCHIVE).glob("*/record.json"))


def only(reasons, text):
    assert len(reasons) == 1 and text in reasons[0], reasons


# --- the way through -------------------------------------------------------------------

def test_archives_first_and_removes_only_after_the_backup_is_pushed(repo, capsys):
    (repo.wt / "output" / "analysis").mkdir(parents=True)
    (repo.wt / "output" / "analysis" / "r.md").write_text("report")
    (repo.wt / "__pycache__").mkdir()
    (repo.wt / "__pycache__" / "x.pyc").write_text("cache")

    only(refused(repo, capsys, repo.wt, *LESSON), NOT_BACKED_UP)
    [rec] = records(repo)
    d = json.loads(rec.read_text())
    assert d["path"] == str(repo.wt) and d["branch"] == "wt" and d["landed"] is True
    assert d["tip"] == git(repo.wt, "rev-parse", "HEAD") and d["lesson"] == "1223:1"
    assert set(d["files"]) == {LEDGER, "output/analysis/r.md"}
    assert (rec.parent / "files" / LEDGER).read_text() == "wt"

    # Committed to the backup but never pushed: still refused.
    repo.push_backup()
    git(repo.main, "--git-dir", str(repo.backup), "update-ref", "-d", "refs/remotes/origin/master")
    only(refused(repo, capsys, repo.wt, *LESSON), NOT_BACKED_UP)

    git(repo.main, "--git-dir", str(repo.backup), "update-ref",
        "refs/remotes/origin/master", "HEAD")
    # A record that changed after the backup is not the one that was backed up.
    (repo.wt / LEDGER).write_text("one more row")
    only(refused(repo, capsys, repo.wt, *LESSON), NOT_BACKED_UP)
    assert (rec.parent / "files" / LEDGER).read_text() == "one more row"

    repo.push_backup()
    code, out = run(repo, capsys, "remove", repo.wt, *LESSON)
    assert code == 0 and out["removed"] is True and out["refused"] == []
    assert not repo.wt.exists() and rec.is_file()
    assert git(repo.main, "rev-parse", "wt") == d["tip"]          # the branch stays


def test_an_unlanded_branch_on_its_own_origin_branch_is_removed_with_its_reason(repo, capsys):
    commit(repo.wt, "work")
    git(repo.wt, "push", "-q", "origin", "wt")
    args = (*LESSON, *WHY)
    only(refused(repo, capsys, repo.wt, *args), NOT_BACKED_UP)
    d = json.loads(records(repo)[0].read_text())
    assert (d["landed"], d["landing_sha"], d["why"], d["evidence"]) == (
        False, None, "superseded", "ruling Q1")
    repo.push_backup()
    assert run(repo, capsys, "remove", repo.wt, *args)[0] == 0


@pytest.mark.parametrize("how", ["merge", "fast-forward"])
def test_the_record_names_the_commit_that_landed_it(repo, capsys, how):
    tip = commit(repo.wt, "work")
    if how == "merge":
        commit(repo.main, "other")
        git(repo.main, "merge", "-q", "--no-ff", "-m", "m", "wt")
    else:
        git(repo.main, "merge", "-q", "--ff-only", "wt")
    landing = git(repo.main, "rev-parse", "HEAD")
    commit(repo.main, "later")
    git(repo.main, "push", "-q", "origin", "main")
    only(refused(repo, capsys, repo.wt, *LESSON), NOT_BACKED_UP)
    d = json.loads(records(repo)[0].read_text())
    assert d["landing_sha"] == landing and (landing == tip) == (how == "fast-forward")


def test_a_worktree_with_no_ignored_files_still_gets_its_record(repo, capsys):
    (repo.wt / LEDGER).unlink()
    only(refused(repo, capsys, repo.wt, *LESSON), NOT_BACKED_UP)
    [rec] = records(repo)
    assert json.loads(rec.read_text())["files"] == {}


@pytest.mark.parametrize("args,code,text", [
    (["remove"], 2, "required: path"),
    (["remove", "elsewhere"], 1, "not a linked worktree"),
    ([], 0, '"worktrees"'),
])
def test_it_runs_as_a_script_and_returns_its_exit_code(repo, args, code, text):
    """A copy inside the throwaway checkout, so no run and no mutant reaches a real worktree.
    -I leaves the script's own folder off sys.path."""
    for f in (ROOT / "tools").glob("*.py"):
        shutil.copy(f, repo.main / "tools")
    r = subprocess.run([sys.executable, "-I", str(repo.main / "tools" / "closeout.py"), *args],
                       cwd=repo.tmp, capture_output=True, text=True)
    assert r.returncode == code and text in r.stdout + r.stderr, r.stderr


def test_the_archive_is_ignored_backed_up_and_outside_the_folder_other_tools_read():
    """Tools that walk output/ would read an archived copy as a live file."""
    top = closeout.ARCHIVE.parts[0]
    assert top != "output"
    assert f"/{top}/" in (ROOT / ".gitignore").read_text().splitlines()
    assert f'  "$WORK_TREE/{top}/"' in (ROOT / "tools" / "backup-data.sh").read_text().splitlines()


# --- the refusals ----------------------------------------------------------------------

@pytest.mark.parametrize("args,text", [
    ([], "why it did not land"),
    (["--why", "superseded"], "evidence"),
    (["--why", "superseded", "--evidence", "  "], "evidence"),
    (["--evidence", "ruling Q1"], "why it did not land"),
])
def test_refuses_without_why_not_landed(repo, capsys, args, text):
    commit(repo.wt, "work")
    git(repo.wt, "push", "-q", "origin", "wt")
    only(refused(repo, capsys, repo.wt, *LESSON, *args), text)
    assert records(repo) == []


def test_a_reason_outside_the_list_is_a_usage_error(repo):
    with pytest.raises(SystemExit) as e:
        closeout.main(["remove", str(repo.wt), "--why", "forgot"], root=repo.main)
    assert e.value.code == 2


@pytest.mark.parametrize("lesson", [
    None, "", "1223", "1223:x", "1223:0", "1223:9", "1299:1",
    "1223:2",       # a row that breaks the schema
    "1223:3",       # a valid disposition, not a lesson
])
def test_refuses_without_lesson(repo, capsys, lesson):
    only(refused(repo, capsys, repo.wt, *([] if lesson is None else ["--lesson", lesson])),
         "lesson")
    assert records(repo) == []


@pytest.mark.parametrize("detached", [False, True])
def test_refuses_removal_when_tip_not_on_main_or_origin(repo, capsys, detached):
    wt = repo.add("d", "--detach") if detached else repo.wt
    commit(wt, "work")
    only(refused(repo, capsys, wt, *LESSON, *WHY), "not on GitHub")


def test_refuses_worktree_removal_when_tip_not_on_origin(repo, capsys):
    """The branch was pushed, then got one more commit."""
    commit(repo.wt, "work")
    git(repo.wt, "push", "-q", "origin", "wt")
    commit(repo.wt, "more")
    only(refused(repo, capsys, repo.wt, *LESSON, *WHY), "not on GitHub")


@pytest.mark.parametrize("name,show", [
    ("new.txt", None), ("base", None), ("new.txt", "no"), ("new.txt", "normal"), ("base", "no")])
def test_refuses_uncommitted_files(repo, capsys, name, show):
    """git worktree remove obeys status.showUntrackedFiles too: with "no" it deletes the file."""
    if show:
        git(repo.main, "config", "status.showUntrackedFiles", show)
    (repo.wt / name).write_text("changed")
    only(refused(repo, capsys, repo.wt, *LESSON), "uncommitted")


def at(**delta):
    return (datetime.now(timezone.utc) + timedelta(**delta)).isoformat()


@pytest.mark.parametrize("ends,is_open", [
    ([("122326", at(days=1))], True),
    ([("122326", at(days=-1))], False),
    ([("122326", at(days=1)), ("122326", at(days=-1))], False),     # the newest end holds
    ([("122326", at(days=-1)), ("122326", at(days=1))], True),
    ([("122326", at(days=1)), ("122426", at(days=-1))], True),      # any open swarm
    ([("122326", at(days=1)), ("122326", None)], True),              # no end changes nothing
    ([("122326", "soon")], True),                                     # unreadable: not closed
])
def test_refuses_while_a_swarm_window_is_open(repo, capsys, ends, is_open):
    repo.window(*ends)
    only(refused(repo, capsys, repo.wt, *LESSON), "window" if is_open else NOT_BACKED_UP)


@pytest.mark.parametrize("name", [
    ".env", ".env.local", "output/.ENV", ".secrets", ".secrets.d/key",
    # The OAuth files .gitignore names by stem: a temp file and a Finder copy hold the token too.
    "tools/gmail_token.json", "tools/gmail_token.json.tmp", "tools/gmail_token 2.json",
    "tools/gmail_credentials.json", "tools/calendar_token.json",
    "tools/calendar_write_token.json", "output/saved/gmail_token.json",
    "tools/linkedin-scanner/src/cache/login.png", "output/saved/session_cookie.pkl",
    ".claude/settings.local.json",
    # Caches are not archived, but the removal deletes what is in them.
    "__pycache__/.env.local", "output/.pytest_cache/.secrets",
    "tools/.mutation-cache/gmail_token.json"])
def test_refuses_a_secrets_file_and_never_reads_it(repo, capsys, name):
    p = repo.wt / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("never-shown")
    p.chmod(0)              # reading it would raise PermissionError
    try:
        code = closeout.main(["remove", str(repo.wt), *LESSON], root=repo.main)
        text = capsys.readouterr().out
        assert code == 1 and "never-shown" not in text
        only(json.loads(text)["refused"], name)
        assert not (repo.main / closeout.ARCHIVE).exists()
    finally:
        p.chmod(0o600)


# Rules a credential word points at, read and found to hold none.
NO_CREDENTIAL = {
    "tools/.gmail_state*",      # Gmail ids
    # Lists of names and words that the privacy checks read.
    "tools/.pii-denylist-retired.txt", "tools/.pii-denylist-targetwords.txt",
    "tools/.sealed-meetings*", "tools/.*-classifier.txt",
    "/.mutation-cache/",        # test verdicts, keyed by content
}


def credential_rules(text):
    """The rules whose own name or the comment above them has a credential word: a folder rule
    such as a scanner's cache says only in its comment that it holds a session cookie."""
    found, comment, previous = [], "", ""
    for line in text.splitlines():
        if line.startswith("#"):
            comment = (comment if previous.startswith("#") else "") + line
        elif not line:
            comment = ""
        elif re.search(r"token|credential|secret|cookie|passw|key|env|oauth|\bpin\b",
                       line + comment, re.I):
            found.append(line)
        previous = line
    return found


def test_every_credential_rule_in_gitignore_is_a_secrets_name():
    found = credential_rules((ROOT / ".gitignore").read_text())
    assert {".env", "tools/gmail_token*", "tools/calendar_token*", ".claude/settings.local.json",
            "tools/linkedin-scanner/src/cache/"} <= set(found)
    assert NO_CREDENTIAL <= set(found), "a reviewed rule is gone from .gitignore"
    assert [f for f in found if f not in NO_CREDENTIAL and not any(
        p.lower().startswith(closeout.SECRETS) for p in Path(f).parts)] == []


@pytest.mark.parametrize("text,found", [
    ("# session token\ntools/new/\n", ["tools/new/"]),
    ("# the PIN\n# of a phone\ntools/new/\ntools/other/\n", ["tools/new/", "tools/other/"]),
    ("tools/api_key.txt\n", ["tools/api_key.txt"]),
    ("# session token\n\ntools/new/\n", []),
    ("# session token\na.key\n# reports\ntools/new/\n", ["a.key"]),
])
def test_a_credential_word_in_the_name_or_the_comment_marks_a_rule(text, found):
    assert credential_rules(text) == found


@pytest.mark.parametrize("target", ["folder", "file", "gone"])
def test_a_symlink_is_archived_as_a_link_and_not_followed(repo, capsys, target):
    private = repo.tmp / "private"
    private.mkdir()
    (private / "file").write_text("private words")
    to = private if target == "folder" else private / target
    (repo.wt / "link").symlink_to(to)
    only(refused(repo, capsys, repo.wt, *LESSON), NOT_BACKED_UP)
    [rec] = records(repo)
    copy = rec.parent / "files" / "link"
    assert copy.is_symlink() and os.readlink(copy) == str(to)
    assert json.loads(rec.read_text())["files"]["link"] == f"link to {to}"


def test_a_copy_that_differs_from_its_source_stops_the_run(repo, monkeypatch):
    """A short copy (a full disk, a file that is still written) must not pass as the archive."""
    monkeypatch.setattr(closeout.shutil, "copy2", lambda src, dst, **k: dst.write_text("w"))
    with pytest.raises(OSError, match=LEDGER):
        closeout.main(["remove", str(repo.wt), *LESSON], root=repo.main)
    assert records(repo) == [] and (repo.wt / LEDGER).read_text() == "wt"


def test_an_archive_path_that_is_a_link_is_never_written_through(repo, capsys):
    refused(repo, capsys, repo.wt, *LESSON)
    dest = records(repo)[0].parent
    elsewhere = repo.tmp / "elsewhere"
    elsewhere.mkdir()
    dest.with_name(dest.name + ".partial").symlink_to(elsewhere)
    with pytest.raises(OSError):
        closeout.main(["remove", str(repo.wt), *LESSON], root=repo.main)
    assert list(elsewhere.iterdir()) == [] and repo.wt.is_dir()


@pytest.mark.parametrize("name", ["nested", "__pycache__/nested"])
def test_refuses_a_nested_git_repo_among_the_ignored_files(repo, capsys, name):
    """One under output/ stopped the private backup from 2026-12-09 to 2026-12-20."""
    git(repo.wt, "init", "-q", name)
    commit_in = repo.wt / name
    (commit_in / "f").write_text("x")
    only(refused(repo, capsys, repo.wt, *LESSON), "nested")
    assert records(repo) == []


def test_refuses_when_a_folder_cannot_be_listed(repo, capsys):
    d = repo.wt / "output" / "shut"
    d.mkdir(parents=True)
    (d / "f").write_text("x")
    d.chmod(0)
    try:
        only(refused(repo, capsys, repo.wt, *LESSON), "could not list")
    finally:
        d.chmod(0o700)


def test_a_failed_git_removal_is_reported(repo, capsys):
    git(repo.main, "worktree", "lock", str(repo.wt))
    refused(repo, capsys, repo.wt, *LESSON)
    repo.push_backup()
    only(refused(repo, capsys, repo.wt, *LESSON), "git worktree remove")


# --- the second look, right before the removal ------------------------------------------

def between(monkeypatch, act):
    """Run `act` after the archive is found in the backup and before the second look."""
    real = closeout.backed_up

    def backed_up(*a):
        found = real(*a)
        act()
        return found
    monkeypatch.setattr(closeout, "backed_up", backed_up)


@pytest.fixture
def ready(repo, capsys):
    """Archived and backed up: the next run removes the worktree."""
    only(refused(repo, capsys, repo.wt, *LESSON), NOT_BACKED_UP)
    repo.push_backup()
    return repo


CHANGED = "changed after it was archived: "


@pytest.mark.parametrize("act,text", [
    (lambda r: (r.wt / "output").mkdir() or (r.wt / "output" / "new.md").write_text("x"),
     CHANGED + "output/new.md"),
    (lambda r: (r.wt / LEDGER).write_text("vt"), CHANGED + LEDGER),         # the same size
    (lambda r: (r.wt / LEDGER).unlink(), CHANGED + LEDGER),
    (lambda r: (r.wt / LEDGER).unlink() or (r.wt / LEDGER).symlink_to("wt"), CHANGED + LEDGER),
    (lambda r: (r.wt / "new.txt").write_text("x"), "uncommitted files: ?? new.txt"),
    (lambda r: (r.wt / "base").write_text("x"), "uncommitted files:  M base"),
    (lambda r: commit(r.wt, "work"), "not on GitHub"),
    (lambda r: commit(r.wt, "work") and git(r.wt, "push", "-q", "origin", "wt"),
     CHANGED + "its tip or branch"),
    (lambda r: git(r.wt, "switch", "-qc", "other"), CHANGED + "its tip or branch"),
    (lambda r: (r.wt / ".env").write_text("x"), "secrets file, which is never copied: .env"),
    (lambda r: r.window(("122326", at(days=1))), "window"),
], ids=["new ignored file", "ignored file rewritten", "ignored file gone", "ignored file a link",
        "new file", "tracked file", "commit", "pushed commit", "other branch", "secrets file",
        "swarm window"])
def test_refuses_a_worktree_that_changed_since_its_archive(ready, capsys, monkeypatch, act, text):
    between(monkeypatch, lambda: act(ready))
    only(refused(ready, capsys, ready.wt, *LESSON), text)


def test_a_worktree_removed_by_someone_else_is_not_reported_as_removed(ready, capsys, monkeypatch):
    between(monkeypatch, lambda: git(ready.main, "worktree", "remove", str(ready.wt)))
    code, out = run(ready, capsys, "remove", ready.wt, *LESSON)
    assert code == 1 and out["removed"] is False
    only(out["refused"], "no longer a linked worktree")


@pytest.fixture
def live():
    """Start a process that holds a folder or files until the test ends."""
    started = []

    def start(cwd, *opened):
        code = ("import sys\nf = [open(a) for a in sys.argv[1:]]\n"
                "print(1, flush=True)\nsys.stdin.read()")
        p = subprocess.Popen([sys.executable, "-c", code, *map(str, opened)], cwd=cwd,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        started.append(p)
        assert p.stdout.readline() == b"1\n"
    yield start
    for p in started:
        p.communicate()


HOLDS = {
    "working folder": lambda r: (r.wt,),
    "working folder below": lambda r: (r.wt / "tools",),
    "open file": lambda r: (r.tmp, r.wt / LEDGER),
}


@pytest.mark.parametrize("hold", HOLDS)
@pytest.mark.parametrize("when", ["before the archive", "after the archive"])
def test_refuses_a_worktree_a_live_process_uses_and_removes_the_next(ready, capsys, monkeypatch,
                                                                     live, hold, when):
    other = ready.add("wt-2")           # its name begins with the name of the one in use
    only(refused(ready, capsys, other, *LESSON), NOT_BACKED_UP)
    ready.push_backup()
    with monkeypatch.context() as m:
        if when == "after the archive":
            between(m, lambda: live(*HOLDS[hold](ready)))
        else:
            live(*HOLDS[hold](ready))
        only(refused(ready, capsys, ready.wt, *LESSON), f"live process uses it: {ready.wt}")
    assert run(ready, capsys, "remove", other, *LESSON)[0] == 0 and not other.exists()


def test_a_path_typed_in_another_case_is_still_found_in_use(repo, capsys, live):
    """git keeps the path as it was typed, lsof prints it as it is on the disk."""
    (repo.tmp / "Dir").mkdir()
    (repo.tmp / "dir").mkdir(exist_ok=True)
    wt = repo.add("dir/a b", "--detach")
    live(wt)
    only(refused(repo, capsys, wt, *LESSON), "live process")


@pytest.mark.parametrize("script", [
    None,                       # not found
    "exit 1",                   # an error and no output
    "echo p1; echo n/",         # an answer without closeout.py itself
    '"$REAL" "$@"; exit 1',     # an answer that lsof itself calls incomplete
])
def test_refuses_when_lsof_gives_no_whole_answer(repo, capsys, monkeypatch, script):
    monkeypatch.setenv("REAL", shutil.which("lsof"))
    only_here = repo.tmp / "bin"
    only_here.mkdir()
    for tool in ("git", "bash"):
        (only_here / tool).symlink_to(shutil.which(tool))
    if script:
        (only_here / "lsof").write_text(f"#!/bin/sh\n{script}\n")
        (only_here / "lsof").chmod(0o755)
    monkeypatch.setenv("PATH", str(only_here))
    only(refused(repo, capsys, repo.wt, *LESSON), "lsof")
    assert records(repo) == []


def test_the_dry_run_names_a_worktree_in_use_and_asks_lsof_once(repo, capsys, monkeypatch, live):
    repo.add("free")
    live(repo.wt)
    calls, real = [], closeout.open_paths
    monkeypatch.setattr(closeout, "open_paths", lambda: calls.append(1) or real())
    out = run(repo, capsys)[1]
    got = {Path(v["path"]).name: v["refused"] for v in out["worktrees"]}
    only(got["wt"], "live process")
    assert got["free"] == [] and calls == [1]


@pytest.mark.parametrize("which", ["main", "tmp"])
def test_refuses_a_path_that_is_not_a_linked_worktree(repo, capsys, which):
    only(refused(repo, capsys, getattr(repo, which), *LESSON), "not a linked worktree")


# --- the dry run -----------------------------------------------------------------------

def test_the_dry_run_gives_one_verdict_per_linked_worktree_and_writes_nothing(repo, capsys):
    unlanded = repo.add("unlanded")
    commit(unlanded, "work")
    gone = repo.add("gone")
    subprocess.run(["rm", "-r", str(gone)], check=True)
    before = sorted(str(p) for p in repo.main.rglob("*") if ".git" not in p.parts)
    code = closeout.main([], root=repo.main)
    text = capsys.readouterr()
    out = json.loads(text.out)
    assert code == 0 and "population 3 | included 1 | excluded: refused 2" in text.err
    got = {Path(v["path"]).name: v for v in out["worktrees"]}
    assert set(got) == {"wt", "unlanded", "gone"}
    assert got["wt"]["refused"] == [] and got["wt"]["landed"] is True
    only(got["unlanded"]["refused"], "not on GitHub")
    assert got["unlanded"]["landed"] is False
    only(got["gone"]["refused"], "folder is missing")
    assert out["refused_for_all"] == []
    assert sorted(str(p) for p in repo.main.rglob("*") if ".git" not in p.parts) == before
    assert repo.wt.is_dir() and unlanded.is_dir()


def test_worktrees_with_one_folder_name_and_tip_get_their_own_archive(repo, capsys):
    (repo.tmp / "a").mkdir()
    other = repo.add("a/wt", "--detach")
    for wt in (repo.wt, other):
        refused(repo, capsys, wt, *LESSON)
    assert {json.loads(r.read_text())["path"] for r in records(repo)} == {str(repo.wt), str(other)}


def test_the_disposition_row_used_above_is_a_valid_one(repo):
    """Otherwise the 1223:3 case is refused as broken, not as a disposition."""
    rows = dict(closeout.lessons.read_rows(closeout.lessons.path_for(repo.main, "1223")))
    assert closeout.lessons.is_event(rows[3]) and closeout.lessons.validate(rows[3]) == []
