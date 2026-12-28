"""A reader whose own data file is missing, empty, unreadable or without a table says so by name and exits 1.

Before, pipe_read, pipeline_staleness, networking_read, note_divergence and todos_summary read
such a file as "", so a run from a folder without data (every linked worktree) reported zero
stalled rows, zero contacts, no overdue to-dos and "No divergence" with exit 0.

A file that does not exist yet is a new user's normal state: the message is the plain
"no file yet: NAME". Every caller goes on without that one source (last two tests).
"""
import json
import sys
from pathlib import Path

import pytest
from conftest import run_script_raw, write_fixture

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))
import attention  # noqa: E402
import standup_collect  # noqa: E402

PIPELINE = "data/job-pipeline.md"
NETWORKING = "data/networking.md"
TODOS = "data/job-todos.md"
GOOD = {
    PIPELINE: """\
        # Job Pipeline

        ## Active
        | Company | Role | Stage | Date Updated | Next Action | CV Used | Notes | URL |
        |---------|------|-------|--------------|-------------|---------|-------|-----|
        | Acme | Engineer | Applied | 2026-02-18 | Follow up | — | — | — |
    """,
    NETWORKING: """\
        # Networking

        ## Contacts
        | Name | Company | Role | Relationship | Added | Last Interaction | Email |
        |------|---------|------|--------------|-------|------------------|-------|
        | Sam Example | Acme | EM | peer | 2026-01-01 | 2026-02-08 | — |
    """,
    TODOS: """\
        # To-dos

        ## Active
        | Task | Priority | Due | Status | Notes |
        |------|----------|-----|--------|-------|
        | Call Acme | High | 2026-02-20 | Pending | — |
    """,
}
# (tool, its own file, the second file it reads or None)
TOOLS = [
    ("pipe_read.py", PIPELINE, None),
    ("pipeline_staleness.py", PIPELINE, None),
    ("note_divergence.py", PIPELINE, None),
    ("networking_read.py", NETWORKING, PIPELINE),
    ("todos_summary.py", TODOS, PIPELINE),
]
WITH_SECOND = [t for t in TOOLS if t[2]]


def _missing(root, rel):
    pass


def _empty(root, rel):
    write_fixture(root, rel, "")


def _blank(root, rel):
    write_fixture(root, rel, " \n\n")


def _bad_bytes(root, rel):
    write_fixture(root, rel, "").write_bytes(b"\xff\xfe\x00bad")


def _folder(root, rel):
    (root / rel).mkdir(parents=True)


def _title_only(root, rel):
    write_fixture(root, rel, "# Title\n\n## Active\n\nA line of prose | with a bar.\n")


def _indented(root, rel):
    """A whole table behind two spaces: every parser skips such lines, so it must not count as a table."""
    path = write_fixture(root, rel, GOOD[rel])
    path.write_text(path.read_text(encoding="utf-8").replace("\n|", "\n  |"), encoding="utf-8")


BROKEN = [(_empty, "empty_file"), (_blank, "empty_file"), (_title_only, "no_table"),
          (_indented, "no_table"), (_bad_bytes, "unreadable_file"), (_folder, "unreadable_file")]


def run(tool, root):
    return run_script_raw(tool, "--repo-root", root, "--target-date", "2026-02-28")


def assert_error(r, code, rel):
    assert r.returncode == 1, r.stdout + r.stderr
    d = json.loads(r.stdout)          # one JSON object, no traceback
    assert (d["status"], d["code"]) == ("error", code)
    assert rel in d["message"]
    assert r.stderr == ""
    return d


@pytest.mark.parametrize("tool,own,second", TOOLS)
@pytest.mark.parametrize("make,code", [(_missing, "no_file"), *BROKEN])
def test_the_tools_own_file(tmp_path, tool, own, second, make, code):
    if second:
        write_fixture(tmp_path, second, GOOD[second])
    make(tmp_path, own)
    d = assert_error(run(tool, tmp_path), code, own)
    if code == "no_file":
        assert d["message"] == f"no file yet: {own}"


@pytest.mark.parametrize("tool,own,second", WITH_SECOND)
@pytest.mark.parametrize("make,code", BROKEN)
def test_a_second_file_that_exists_but_cannot_be_read(tmp_path, tool, own, second, make, code):
    write_fixture(tmp_path, own, GOOD[own])
    make(tmp_path, second)
    assert_error(run(tool, tmp_path), code, second)


@pytest.mark.parametrize("tool,own,second", WITH_SECOND)
def test_an_absent_second_file_is_named_and_the_rest_is_shown(tmp_path, tool, own, second):
    write_fixture(tmp_path, own, GOOD[own])
    r = run(tool, tmp_path)
    assert r.returncode == 0, r.stdout
    assert json.loads(r.stdout)["missing_inputs"] == [second]
    write_fixture(tmp_path, second, GOOD[second])
    assert json.loads(run(tool, tmp_path).stdout)["missing_inputs"] == []


@pytest.mark.parametrize("tool,own,second", TOOLS)
def test_a_good_file_still_reads(tmp_path, tool, own, second):
    write_fixture(tmp_path, own, GOOD[own])
    r = run(tool, tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "no file yet" not in r.stdout


@pytest.mark.parametrize("tool,own,second", TOOLS)
def test_a_table_without_rows_is_a_real_zero(tmp_path, tool, own, second):
    """What a new user has right after the first entry is archived: header and separator only."""
    path = write_fixture(tmp_path, own, GOOD[own])
    path.write_text("\n".join(path.read_text(encoding="utf-8").splitlines()[:-1]) + "\n", encoding="utf-8")
    r = run(tool, tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "no_table" not in r.stdout


def test_standup_goes_on_and_names_the_missing_files(tmp_path, monkeypatch):
    """A new user's folder: the two sources are partial, with their message, and never failed."""
    names = ("pipeline_staleness", "todos_summary")
    cmds = {n: [str(REPO / a[0]), *a[1:]] for n, a in standup_collect.commands("2026-02-28").items()
            if n in names}
    monkeypatch.setattr(standup_collect, "commands", lambda *a, **k: cmds)
    out = standup_collect.collect(tmp_path, "2026-02-28")
    assert set(out["partial"]) == set(names) and out["failed"] == []
    assert standup_collect.exit_code(out) == 0
    got = {n: out["results"][n]["data"]["message"] for n in names}
    assert got == {"pipeline_staleness": f"no file yet: {PIPELINE}",
                   "todos_summary": f"no file yet: {TODOS}"}


def test_attention_skips_an_empty_pipeline_by_name(tmp_path):
    from datetime import date
    write_fixture(tmp_path, PIPELINE, "")
    q = attention.queue_pipeline(tmp_path, *([date(2026, 2, 28)]
                                 if attention.queue_pipeline.__code__.co_argcount == 2 else []))
    assert q["status"] == "SKIPPED" and q["count"] is None
    assert PIPELINE in q["reason"]
