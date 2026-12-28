"""todo_write.py commands that run at the same time do not lose each other's rows.

Each command reads the whole file and replaces it. Two adds at the same moment both read the
same rows, so one row was gone although its add had answered ok (finding 3806.F1).
"""
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parents[2] / "tools" / "todo_write.py"
sys.path.insert(0, str(TOOL.parent))
import todo_write as tw  # noqa: E402
from inbox_lock import file_lock  # noqa: E402


@pytest.fixture(autouse=True)
def lock_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBSEARCH_LOCK_DIR", str(tmp_path / "locks"))


def _argv(root, *args):
    return [sys.executable, str(TOOL), "--repo-root", str(root), *args]


def _run(root, *args):
    return subprocess.run(_argv(root, *args), capture_output=True, text=True, timeout=60,
                          env={**os.environ, "PYTHONIOENCODING": "utf-8"})


def _main(monkeypatch, capsys, root, *args):
    """main() in this process: (exit code, its JSON answer)."""
    monkeypatch.setattr(sys, "argv", ["todo_write.py", "--repo-root", str(root), *args])
    code = 0
    try:
        tw.main()
    except SystemExit as exc:
        code = exc.code
    return code, json.loads(capsys.readouterr().out)


@pytest.fixture
def root(tmp_path):
    folder = tmp_path / "repo"
    (folder / "data").mkdir(parents=True)
    assert _run(folder, "add", "Water the plants").returncode == 0
    return folder


@pytest.fixture
def held(root):
    """The lock of this root's to-do file, held by another thread."""
    taken, leave = threading.Event(), threading.Event()

    def hold():
        with file_lock(root / tw.TODOS_FILE):
            taken.set()
            leave.wait(60)

    holder = threading.Thread(target=hold)
    holder.start()
    assert taken.wait(10)
    yield
    leave.set()
    holder.join()


def test_adds_at_the_same_time_all_keep_their_row(root):
    tasks = [f"Sort box number {i}" for i in range(8)]
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    running = [subprocess.Popen(_argv(root, "add", t), env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True) for t in tasks]
    answers = [p.communicate(timeout=60) + (p.returncode,) for p in running]
    text = (root / tw.TODOS_FILE).read_text(encoding="utf-8")
    assert [a[2] for a in answers] == [0] * len(tasks), answers
    assert [t for t in tasks if f"| {t} |" not in text] == []


@pytest.mark.parametrize("args", [
    ("add", "Sort the box"),
    ("done", "Water the plants"),
    ("withdraw", "Water the plants"),
    ("update", "Water the plants", "--priority", "High"),
], ids=lambda a: a[0])
def test_a_lock_that_stays_taken_is_an_error_and_writes_nothing(root, held, monkeypatch, capsys, args):
    monkeypatch.setattr(tw, "LOCK_TIMEOUT", 0.1)
    before = (root / tw.TODOS_FILE).read_bytes()
    code, answer = _main(monkeypatch, capsys, root, *args)
    assert (code, answer["status"], answer["reason"]) == (1, "error", "not_locked")
    assert "nothing was written" in answer["message"]
    assert (root / tw.TODOS_FILE).read_bytes() == before


@pytest.mark.parametrize("cmd", ["list", "audit"])
def test_a_command_that_only_reads_does_not_wait(root, held, monkeypatch, capsys, cmd):
    monkeypatch.setattr(tw, "LOCK_TIMEOUT", 0.1)
    code, answer = _main(monkeypatch, capsys, root, cmd)
    assert (code, answer["status"]) == (0, "ok")


def test_the_lock_belongs_to_the_file_under_repo_root(root, held, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(tw, "LOCK_TIMEOUT", 0.1)
    code, answer = _main(monkeypatch, capsys, tmp_path / "other", "add", "Sort the box")
    assert (code, answer["status"]) == (0, "ok")
