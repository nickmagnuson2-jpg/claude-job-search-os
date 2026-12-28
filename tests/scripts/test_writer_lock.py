"""Each writer holds its file's lock from the read to the write, so no change is lost.

2026-12-28, measured on main: 30 `pipe_write.py add` calls, 6 at once: 28 answered ok and 24
rows were in the file. One row per writer: add a writer that reads a whole file and replaces it.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[2] / "tools"
sys.path.insert(0, str(TOOLS))
import inbox_lock  # noqa: E402

HEAD = "| Company | Role | Stage | Date Updated | Next Action | CV Used | Notes | URL |\n" + "| --- " * 8 + "|\n"
PIPELINE = f"# Pipeline\n\n## Active\n\n{HEAD}| Acme | PM | Applied | 2026-01-02 | - | - | - | - |\n\n## Archived\n\n{HEAD}\n"
PERSONAL = ("# Personal\n\n## Active\n\n| Task | Priority | Due | Status | Notes |\n| --- | --- | --- | --- | --- |\n"
            "| old task | Low | - | Pending | - |\n\n## Done\n\n| Task | Completed | Notes |\n| --- | --- | --- |\n\n")
FINISHED = PERSONAL.replace("Pending", "Done")
RULE = ("---\nname: feedback_sample\ndescription: a sample\nmetadata:\n  type: feedback\n  occurrences: 0\n"
        "  promoted: no\n  reopen_gate: \"3rd fire: build it\"\n  reopen_at: 3\n---\n\nbody\n")
UNCOUNTED = "---\nname: feedback_sample\ndescription: a sample\nmetadata:\n  type: feedback\n---\n\nbody\n"
PIPE, MINE = "data/job-pipeline.md", "data/personal-todos.md"
MEMORY, INBOX = "mem/feedback_sample.md", "vault/data/inbox.md"


def remember(kind, **dest):
    return ["remember_apply.py", "--repo-root", ".", "--note", "NEWTEXT", "--destinations",
            json.dumps([{"type": kind, **dest}])]


def memory(*args):
    return ["memory_write.py", "--memory-dir", "mem", args[0], "feedback_sample.md", *args[1:]]


# id: (arguments, the file, its text before, what the file holds after)
WRITERS = {
    "pipe add": (["pipe_write.py", "--repo-root", ".", "add", "Newco", "PM"], PIPE, PIPELINE, "| Newco |"),
    "pipe update": (["pipe_write.py", "--repo-root", ".", "update", "Acme", "Interviewing"], PIPE, PIPELINE, "| Interviewing |"),
    "pipe remove": (["pipe_write.py", "--repo-root", ".", "remove", "Acme"], PIPE, PIPELINE, "| Withdrawn |"),
    "pipe note": (["pipe_write.py", "--repo-root", ".", "note", "Acme", "--append", "NEWTEXT"], PIPE, PIPELINE, "NEWTEXT"),
    "personal add": (["personal_todo_write.py", "--file", MINE, "add", "NEWTEXT"], MINE, PERSONAL, "NEWTEXT"),
    "personal done": (["personal_todo_write.py", "--file", MINE, "done", "old task"], MINE, PERSONAL, "| old task | 2"),
    "personal clear": (["personal_todo_write.py", "--file", MINE, "clear"], MINE, FINISHED, "| old task | 2"),
    "memory bump": (memory("bump", "--fire", "sample 2026-01-02"), MEMORY, RULE, "- Fire 1 "),
    "memory set": (memory("set", "last_cited=2026-01-02"), MEMORY, RULE, "last_cited: '2026-01-02'"),
    "memory start-count": (memory("start-count", "--promoted", "no", "--reopen-gate", "3rd fire: build it",
                                  "--reopen-at", "3"), MEMORY, UNCOUNTED, "occurrences: 0"),
    "remember personal": (remember("personal_capture"), INBOX, "# Inbox\n\n", "NEWTEXT"),
    # Through a caller that runs the writer as its child, while it holds a lock of its own.
    "remember to pipe": (remember("pipeline_note", entity="Acme"), PIPE, PIPELINE, "NEWTEXT"),
    "act to pipe": (["act_apply.py", "--repo-root", ".", "pipeline-add", "Newco", "--role", "PM"], PIPE, PIPELINE, "| Newco |"),
}


@pytest.fixture
def start(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBSEARCH_LOCK_DIR", str(tmp_path / "locks"))
    monkeypatch.chdir(tmp_path)

    def run(args, **env):
        return subprocess.Popen(
            [sys.executable, str(TOOLS / args[0]), *args[1:]], cwd=tmp_path, text=True, encoding="utf-8",
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env={**os.environ, "PYTHONIOENCODING": "utf-8", "CLAUDECODE": "1",
                 "PERSONAL_VAULT_ROOT": str(tmp_path / "vault"), "JOBSEARCH_LOCK_TIMEOUT": "30", **env})
    return run


def seed(tmp_path, rel, text):
    f = tmp_path / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding="utf-8")
    return f


@pytest.mark.parametrize("name", WRITERS)
def test_a_writer_waits_and_keeps_the_change_made_before_it(tmp_path, start, name):
    args, rel, before, after = WRITERS[name]
    f = seed(tmp_path, rel, before)
    with inbox_lock.file_lock(f):
        p = start(args)
        with pytest.raises(subprocess.TimeoutExpired):
            p.wait(1.5)
        assert f.read_text(encoding="utf-8") == before
        f.write_text(before + "OTHER WRITER\n", encoding="utf-8")
    out, err = p.communicate(timeout=25)
    assert p.returncode == 0, out + err
    text = f.read_text(encoding="utf-8")
    assert after in text and "OTHER WRITER" in text


@pytest.mark.parametrize("name", WRITERS)
def test_a_writer_that_gets_no_lock_writes_nothing_and_says_so(tmp_path, start, name):
    args, rel, before, _ = WRITERS[name]
    f = seed(tmp_path, rel, before)
    began = time.monotonic()
    with inbox_lock.file_lock(f):
        p = start(args, JOBSEARCH_LOCK_TIMEOUT="0.2")
        out, err = p.communicate(timeout=20)
    assert time.monotonic() - began < 15
    assert p.returncode != 0 and "Traceback" not in err
    assert "locked" in out + err and "nothing was written" in out + err
    assert json.loads(out)
    if name == "remember personal":        # the vault's place never reaches the transcript
        assert str(tmp_path) not in out + err
    assert f.read_text(encoding="utf-8") == before


@pytest.mark.parametrize("name,said_ok", [("pipe add", '"status": "ok"'), ("memory bump", '"bumped"')])
def test_every_call_that_says_ok_is_in_the_file(tmp_path, start, name, said_ok):
    args, rel, before, _ = WRITERS[name]
    for _ in range(4):                     # one round can pass by luck without the lock
        f = seed(tmp_path, rel, before)
        calls = [start([a.replace("Newco", f"Newco{i}").replace("sample 2026", f"call{i} 2026") for a in args])
                 for i in range(8)]
        outs = [p.communicate(timeout=60)[0] for p in calls]
        assert [said_ok in o for o in outs] == [True] * 8, outs
        text = f.read_text(encoding="utf-8")
        assert [i for i in range(8) if f"Newco{i} |" in text or f"call{i} 2026" in text] == list(range(8))


def test_a_dry_run_does_not_wait_for_the_lock(tmp_path, start):
    f = seed(tmp_path, PIPE, PIPELINE)
    with inbox_lock.file_lock(f):
        p = start(["pipe_write.py", "--repo-root", ".", "--dry-run", "add", "Newco", "PM"],
                  JOBSEARCH_LOCK_TIMEOUT="0.2")
        out, err = p.communicate(timeout=20)
    assert p.returncode == 0, out + err
    assert f.read_text(encoding="utf-8") == PIPELINE


def test_an_unknown_personal_command_is_an_error_and_changes_nothing(tmp_path, start):
    f = seed(tmp_path, MINE, FINISHED)     # a finished row, which `clear` would move
    p = start(["personal_todo_write.py", "--file", MINE, "tidy"])
    out, err = p.communicate(timeout=20)
    assert p.returncode == 1 and "Unknown command: tidy" in json.loads(out)["message"], out + err
    assert f.read_text(encoding="utf-8") == FINISHED


def test_a_past_gate_bump_writes_twice_under_one_lock(tmp_path, start):
    """cmd_bump records the fire and then the date; the second write must not wait for the first."""
    f = seed(tmp_path, MEMORY, RULE)
    p = start(memory("bump", "--fire", "2026-01-02 sample", "--gate", "past"), JOBSEARCH_LOCK_TIMEOUT="1")
    out, err = p.communicate(timeout=20)
    assert p.returncode == 0, out + err
    assert "- Fire 1 " in f.read_text(encoding="utf-8") and "past_gate" in f.read_text(encoding="utf-8")


def test_a_failed_pipeline_write_is_a_json_error(tmp_path, start):
    f = seed(tmp_path, PIPE, PIPELINE)
    f.with_name(f.name + ".tmp").mkdir()   # the writer's temporary file cannot be made
    p = start(["pipe_write.py", "--repo-root", ".", "add", "Newco", "PM"])
    out, err = p.communicate(timeout=20)
    assert p.returncode == 1 and "Traceback" not in err
    assert json.loads(out)["code"] == "write_failed"
    assert f.read_text(encoding="utf-8") == PIPELINE
