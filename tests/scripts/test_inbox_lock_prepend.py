"""inbox_lock: the inbox prepend, its CLI, and the lock and write details test_inbox_lock.py
does not reach.

Added 2026-12-03 (swarm-120326 L6). The sweep has no verdict for inbox_lock: 150 test files
import it, and their unmutated baseline passes the 900 s timeout. An own-suite run
(`--tests tests/scripts/test_inbox_lock.py`) killed 57 of 105 mutants. These tests target
the 48 survivors: splice_after_header, prepend_entries, the `prepend` CLI, log_contention,
the lock-file name, the in-process wait, non-lock flock errors, fd cleanup, and the
temp-file write (directory, flush and fsync before rename, mode, cleanup on failure).
"""
from __future__ import annotations

import errno
import io
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

TOOLS_DIR = Path(__file__).resolve().parents[2] / "tools"
sys.path.insert(0, str(TOOLS_DIR))

import inbox_lock  # noqa: E402
from inbox_lock import (  # noqa: E402
    DEFAULT_INBOX_HEADER,
    LockTimeout,
    atomic_update,
    file_lock,
    lock_path_for,
    prepend_entries,
    splice_after_header,
)

SCRIPT = TOOLS_DIR / "inbox_lock.py"


@pytest.fixture(autouse=True)
def lock_dir(tmp_path, monkeypatch):
    d = tmp_path / "locks"
    monkeypatch.setenv("JOBSEARCH_LOCK_DIR", str(d))
    return d


# --- splice_after_header ------------------------------------------------------------------

def test_an_empty_inbox_gets_the_default_header_then_the_block():
    expected = DEFAULT_INBOX_HEADER.rstrip("\n") + "\n\n## New\n\n"
    assert splice_after_header("", "## New") == expected
    assert splice_after_header("  \n", "\n## New\n") == expected


def test_the_block_goes_after_the_header_and_before_the_first_item():
    got = splice_after_header("# Inbox\n\n- existing item\n", "## New")
    assert got == "# Inbox\n\n## New\n\n- existing item\n"


def test_the_block_goes_after_a_multi_line_comment_preamble():
    content = "front matter\n# Inbox\n<!-- one\ntwo -->\n\n- old\n"
    got = splice_after_header(content, "## New")
    assert got == "front matter\n# Inbox\n<!-- one\ntwo -->\n\n## New\n\n- old\n"


def test_a_header_with_nothing_after_it():
    assert splice_after_header("# Inbox", "## New") == "# Inbox\n\n## New\n\n"


# --- prepend_entries ----------------------------------------------------------------------

def test_prepend_a_single_string(tmp_path):
    inbox = tmp_path / "inbox.md"
    inbox.write_text("# Inbox\n\n- old\n", encoding="utf-8")
    res = prepend_entries(inbox, "ab")
    assert res["status"] == "ok" and res["changed"] is True
    assert inbox.read_text(encoding="utf-8") == "# Inbox\n\nab\n\n- old\n"


def test_prepend_a_list_drops_blank_entries_and_joins_the_rest(tmp_path):
    inbox = tmp_path / "inbox.md"
    inbox.write_text("# Inbox\n\n- old\n", encoding="utf-8")
    prepend_entries(inbox, ["\n- one\n", "", "   ", "- two"])
    assert inbox.read_text(encoding="utf-8") == "# Inbox\n\n- one\n- two\n\n- old\n"


@pytest.mark.parametrize("entries", ["", "  \n", [], ["", " "]])
def test_nothing_to_prepend_is_a_noop_that_writes_nothing(tmp_path, entries):
    inbox = tmp_path / "inbox.md"
    assert prepend_entries(inbox, entries) == {"status": "noop", "attempts": 0,
                                               "path": str(inbox)}
    assert not inbox.exists()


def test_prepend_creates_a_missing_inbox(tmp_path):
    inbox = tmp_path / "inbox.md"
    res = prepend_entries(inbox, "## New")
    assert res["created"] is True and res["attempts"] == 1
    assert inbox.read_text(encoding="utf-8").startswith("# Inbox\n")


# --- the prepend CLI ----------------------------------------------------------------------

def _cli(capsys, *argv):
    code = inbox_lock._main(list(argv))
    return code, json.loads(capsys.readouterr().out)


def test_cli_prepends_a_block(tmp_path, capsys):
    inbox = tmp_path / "inbox.md"
    inbox.write_text("# Inbox\n\n- old\n", encoding="utf-8")
    code, out = _cli(capsys, "prepend", "--inbox", str(inbox), "--block", "## New",
                     "--timeout", "5")
    assert code == 0
    assert out == {"status": "ok", "inbox": str(inbox), "attempts": 1}
    assert inbox.read_text(encoding="utf-8") == "# Inbox\n\n## New\n\n- old\n"


def test_cli_reads_the_block_from_stdin(tmp_path, capsys, monkeypatch):
    inbox = tmp_path / "inbox.md"
    monkeypatch.setattr(sys, "stdin", io.StringIO("## From stdin\n"))
    code, out = _cli(capsys, "prepend", "--inbox", str(inbox), "--stdin")
    assert code == 0 and out["status"] == "ok"
    assert "## From stdin" in inbox.read_text(encoding="utf-8")


@pytest.mark.parametrize("extra", [[], ["--block", "   "]])
def test_cli_refuses_an_empty_block(tmp_path, capsys, extra):
    inbox = tmp_path / "inbox.md"
    code, out = _cli(capsys, "prepend", "--inbox", str(inbox), *extra)
    assert code == 1
    assert out == {"status": "error", "message": "empty block; nothing written"}
    assert not inbox.exists()


def test_cli_refuses_an_inbox_whose_directory_is_missing(tmp_path, capsys):
    inbox = tmp_path / "absent" / "inbox.md"
    code, out = _cli(capsys, "prepend", "--inbox", str(inbox), "--block", "x")
    assert code == 1
    assert out["status"] == "error"
    assert out["message"] == f"inbox directory does not exist: {inbox.parent}"


def test_cli_reports_a_lock_timeout(tmp_path, capsys, monkeypatch):
    inbox = tmp_path / "inbox.md"

    def boom(*a, **k):
        raise LockTimeout("held elsewhere")
    monkeypatch.setattr(inbox_lock, "prepend_entries", boom)
    code, out = _cli(capsys, "prepend", "--inbox", str(inbox), "--block", "x")
    assert code == 1
    assert out == {"status": "error", "message": "LockTimeout: held elsewhere"}


def test_cli_runs_as_a_script(tmp_path, lock_dir):
    inbox = tmp_path / "inbox.md"
    r = subprocess.run([sys.executable, str(SCRIPT), "prepend", "--inbox", str(inbox),
                        "--block", "## New"], capture_output=True, text=True, timeout=60,
                       env={**os.environ, "JOBSEARCH_LOCK_DIR": str(lock_dir)})
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["status"] == "ok"
    r = subprocess.run([sys.executable, str(SCRIPT), "prepend", "--inbox", str(inbox)],
                       capture_output=True, text=True, timeout=60,
                       env={**os.environ, "JOBSEARCH_LOCK_DIR": str(lock_dir)})
    assert r.returncode == 1


# --- log_contention -----------------------------------------------------------------------

def test_log_contention_records_an_outside_wait_and_makes_its_directory(tmp_path, monkeypatch):
    log = tmp_path / "new" / "dir" / "acq.jsonl"
    monkeypatch.setattr(inbox_lock, "ACQUISITION_LOG", log)
    inbox_lock.log_contention("the-tree", 0.25)
    rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1
    assert rows[0]["target"] == "the-tree" and rows[0]["waited_ms"] == 250


# --- lock_path_for ------------------------------------------------------------------------

def test_the_lock_file_name_keeps_safe_characters_and_replaces_the_rest(tmp_path, lock_dir):
    name = lock_path_for(tmp_path / "my inbox?v2.md").name
    assert name.endswith("-my_inbox_v2.md.lock")
    assert len(name.split("-", 1)[0]) == 16


# --- file_lock ----------------------------------------------------------------------------

def test_a_second_thread_waits_for_the_in_process_lock_instead_of_failing(tmp_path):
    target = tmp_path / "t.md"
    held = threading.Event()
    result = {}

    def holder():
        with file_lock(target):
            held.set()
            time.sleep(0.3)

    t = threading.Thread(target=holder)
    t.start()
    try:
        assert held.wait(5), "the holder thread never acquired the lock"
        with file_lock(target, timeout=5):
            result["got"] = True
    finally:
        t.join()
    assert result == {"got": True}


def test_the_in_process_lock_is_released_for_other_threads(tmp_path):
    target = tmp_path / "t.md"
    with file_lock(target):
        pass
    result = {}

    def other():
        try:
            with file_lock(target, timeout=0.5):
                result["got"] = True
        except LockTimeout:
            result["got"] = False

    t = threading.Thread(target=other)
    t.start()
    t.join(5)
    assert result == {"got": True}


def _hold_kernel_lock(target):
    import fcntl
    fd = os.open(str(lock_path_for(target)), os.O_RDWR | os.O_CREAT, 0o644)
    fcntl.flock(fd, fcntl.LOCK_EX)
    return fd


def test_a_contended_lock_sleeps_between_attempts_and_closes_its_fd(tmp_path, monkeypatch):
    target = tmp_path / "t.md"
    lock_path_for(target).parent.mkdir(parents=True, exist_ok=True)
    other = _hold_kernel_lock(target)
    opened, sleeps = [], []
    real_open = os.open

    def spy_open(*a, **k):
        fd = real_open(*a, **k)
        opened.append(fd)
        return fd
    monkeypatch.setattr(inbox_lock.os, "open", spy_open)
    monkeypatch.setattr(inbox_lock.time, "sleep", lambda s: sleeps.append(s))
    try:
        with pytest.raises(LockTimeout):
            with file_lock(target, timeout=0.2):
                pass
    finally:
        monkeypatch.undo()
        os.close(other)
    assert sleeps, "a contended lock must poll with a sleep, not spin"
    assert opened
    for fd in opened:
        with pytest.raises(OSError):
            os.fstat(fd)


def test_a_flock_error_that_is_not_contention_is_raised_at_once(tmp_path, monkeypatch):
    def bad_flock(fd, op):
        raise OSError(errno.EBADF, "bad file descriptor")
    monkeypatch.setattr(inbox_lock.fcntl, "flock", bad_flock)
    started = time.monotonic()
    with pytest.raises(OSError) as e:
        with file_lock(tmp_path / "t.md", timeout=2):
            pass
    assert not isinstance(e.value, LockTimeout)
    assert e.value.errno == errno.EBADF
    assert time.monotonic() - started < 1.5


def test_the_kernel_fd_is_closed_after_the_block(tmp_path):
    target = tmp_path / "t.md"
    with file_lock(target, timeout=0):
        fd = inbox_lock.held_fd(target)
    with pytest.raises(OSError):
        os.fstat(fd)


def test_leaving_the_block_releases_the_lock_even_when_a_child_holds_a_copy(tmp_path):
    """flock belongs to the open file description. A child given the fd (held_fd's
    pass_fds use) shares it; leaving the block must still unlock it, not just close the
    parent's copy."""
    import fcntl
    target = tmp_path / "t.md"
    with file_lock(target, timeout=0):
        fd = inbox_lock.held_fd(target)
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(3)"],
                                 pass_fds=[fd])
    try:
        probe = os.open(str(lock_path_for(target)), os.O_RDWR)
        try:
            fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)   # raises if still held
        finally:
            os.close(probe)
    finally:
        child.kill()
        child.wait()


# --- _write_atomic, through atomic_update -------------------------------------------------

def test_a_missing_directory_is_created(tmp_path):
    target = tmp_path / "new" / "dir" / "f.md"
    atomic_update(target, lambda c: "x")
    assert target.read_text(encoding="utf-8") == "x"


def test_the_text_is_flushed_and_fsynced_before_the_rename(tmp_path, monkeypatch):
    target = tmp_path / "f.md"
    seen = []
    real_fsync = os.fsync

    def spy_fsync(fd):
        seen.append(os.fstat(fd).st_size)
        real_fsync(fd)
    monkeypatch.setattr(inbox_lock.os, "fsync", spy_fsync)
    atomic_update(target, lambda c: "hello")
    assert seen == [5], "fsync must run once, after the buffer reached the file"


def test_an_existing_mode_is_kept_and_a_new_file_is_0644(tmp_path):
    kept = tmp_path / "kept.md"
    kept.write_text("a", encoding="utf-8")
    os.chmod(kept, 0o640)
    atomic_update(kept, lambda c: "b")
    assert kept.stat().st_mode & 0o777 == 0o640
    new = tmp_path / "new.md"
    atomic_update(new, lambda c: "b")
    assert new.stat().st_mode & 0o777 == 0o644


def test_a_failed_rename_leaves_no_temp_file(tmp_path, monkeypatch):
    target = tmp_path / "f.md"
    target.write_text("a", encoding="utf-8")

    def bad_replace(src, dst):
        raise OSError(errno.EXDEV, "cross-device")
    monkeypatch.setattr(inbox_lock.os, "replace", bad_replace)
    with pytest.raises(OSError):
        atomic_update(target, lambda c: "b")
    assert sorted(p.name for p in tmp_path.iterdir() if p.name != "locks") == ["f.md"]
    assert target.read_text(encoding="utf-8") == "a"
