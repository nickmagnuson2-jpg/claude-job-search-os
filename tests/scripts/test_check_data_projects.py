"""The hook that refuses a new strong claim in data/projects/*.md without its state.

Project files feed CVs, cover letters and prep. Both origin cases were a prototype written
down as finished work. Until 2026-12-27 the hook printed a warning to stderr and exited 0,
which reaches no session, so the write always went through.

Every case runs the hook as a process on a real file on disk: what counts is the file after
the edit compared with the file before it. Each allowed case differs in one way from a
refused one, so a hook that allows everything fails here.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
HOOK = REPO_ROOT / "tools" / "check_data_projects.py"
ALLOW, REFUSE = 0, 2

LIVE = "<!-- STATE: live (2026-12-01, the user in chat) -->"
PROTOTYPE = "<!-- STATE: prototype (2026-12-01, the user in chat) -->"

BASE = (
    "# Sample project\n\n"
    "## Description\n\n"
    "A short text.\n\n"
    "## Key Achievements\n\n"
    "- Built the sample widget <!-- ADDED 2026-01-01 -->\n"
    "- Counted the sample boxes\n"
)


@pytest.fixture
def project(tmp_path) -> Path:
    path = tmp_path / "data" / "projects" / "sample.md"
    path.parent.mkdir(parents=True)
    path.write_text(BASE, encoding="utf-8")
    return path


def run(payload, raw: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(HOOK)],
                          input=raw if raw is not None else json.dumps(payload),
                          capture_output=True, text=True,
                          env={"PYTHONIOENCODING": "utf-8", "PATH": "/usr/bin:/bin"})


def write(path, content: str, **extra) -> subprocess.CompletedProcess:
    return run({"tool_name": "Write", "tool_input": {"file_path": str(path), "content": content},
                **extra})


def edit(path, old: str, new: str, **extra) -> subprocess.CompletedProcess:
    return run({"tool_name": "Edit",
                "tool_input": {"file_path": str(path), "old_string": old, "new_string": new,
                               **extra}})


def add(path, line: str) -> subprocess.CompletedProcess:
    """An Edit that adds `line` after the last bullet: no heading is in the edit's text."""
    old = "- Counted the sample boxes\n"
    return edit(path, old, old + line + "\n")


# --- the origin cases ---------------------------------------------------------

def test_a_prototype_written_as_built_is_refused_when_an_edit_adds_it(project):
    r = add(project, "- Built an intake form for the sample desk")
    assert r.returncode == REFUSE
    assert "Built an intake form for the sample desk" in r.stderr
    assert "STATE:" in r.stderr


def test_a_prototype_written_as_shipped_is_refused_in_a_new_file(tmp_path):
    path = tmp_path / "data" / "projects" / "new.md"
    r = write(path, "# New\n\n## Impact\n\n- Shipped a sample planner to the floor team\n")
    assert r.returncode == REFUSE
    assert "Shipped a sample planner" in r.stderr


def test_noting_the_prototype_does_not_license_the_strong_verb(project):
    r = add(project, f"- Built an intake form for the sample desk {PROTOTYPE}")
    assert r.returncode == REFUSE
    assert "prototype" in r.stderr


# --- the state note -----------------------------------------------------------

@pytest.mark.parametrize("state,code", [
    ("live", ALLOW), ("delivered", ALLOW), ("Live", ALLOW),
    ("prototype", REFUSE), ("in-progress", REFUSE), ("done", REFUSE),
])
def test_only_a_finished_state_lets_the_verb_through(project, state, code):
    note = f"<!-- STATE: {state} (2026-12-01, the user in chat) -->"
    assert add(project, f"- Led the sample count {note}").returncode == code


@pytest.mark.parametrize("note", [
    "<!-- STATE: live -->", "<!-- STATE: live () -->", "<!-- STATE: live (2026-12-01) -->",
    "<!-- STATE: live (2026-12-01, ) -->", "<!-- STATE: live (the user in chat) -->",
    "STATE: live (2026-12-01, the user in chat)", "<!-- live (2026-12-01, the user) -->",
])
def test_a_note_without_date_and_source_does_not_count(project, note):
    assert add(project, f"- Led the sample count {note}").returncode == REFUSE


def test_a_source_may_hold_brackets_and_stand_beside_another_comment(project):
    note = "<!-- STATE: live (2026-12-01, call note (part 2)) -->"
    assert add(project, f"- Led the count <!-- ADDED today --> {note}").returncode == ALLOW


def test_the_note_may_stand_on_a_continuation_line(project):
    assert add(project, f"- Led the sample count\n  over two rooms {LIVE}").returncode == ALLOW


def test_a_note_on_the_next_bullet_does_not_count_for_this_one(project):
    r = add(project, f"- Led the sample count\n- Sorted the shelf {LIVE}")
    assert r.returncode == REFUSE


def test_a_note_after_a_blank_line_does_not_count(project):
    assert add(project, f"- Led the sample count\n\n{LIVE}").returncode == REFUSE


def test_each_new_bullet_needs_its_own_note(project):
    r = add(project, f"- Led the sample count {LIVE}\n- Deployed the sample lamp")
    assert r.returncode == REFUSE
    assert "Deployed the sample lamp" in r.stderr
    assert "Led the sample count" not in r.stderr


# --- which lines are judged ----------------------------------------------------

@pytest.mark.parametrize("line", [
    "- Built the sample lamp", "* Led the sample lamp", "+ Shipped the sample lamp",
    "1. Launched the sample lamp", "2) Deployed the sample lamp", "  - built the sample lamp",
    "- **Built the sample lamp**", "- __Built__ the sample lamp", "- *Led* the sample lamp",
    "- Built and led the sample lamp",
])
def test_every_bullet_shape_is_judged(project, line):
    assert add(project, line).returncode == REFUSE


@pytest.mark.parametrize("line", [
    "- Co-led the sample lamp", "- Helped with what the team built", "- Builtin lamp sorted",
    "- Built-in lamp sorted", "- Prototyped the sample lamp","Built in the spring, the lamp stood in the hall.",
    "## Built the sample lamp", "<!-- - Built the sample lamp -->",
    "<!-- old text\n- Built the sample lamp\n-->",
])
def test_other_lines_are_left_alone(project, line):
    assert add(project, line).returncode == ALLOW


def test_a_bullet_under_any_heading_is_judged(project):
    r = edit(project, "A short text.\n", "A short text.\n\n- Built the sample lamp\n")
    assert r.returncode == REFUSE


# --- old lines stay as they are -------------------------------------------------

def test_adding_a_note_to_an_old_bullet_is_allowed(project):
    r = edit(project, "<!-- ADDED 2026-01-01 -->", f"<!-- ADDED 2026-01-01 --> {PROTOTYPE}")
    assert r.returncode == ALLOW, r.stderr


def test_a_full_rewrite_that_keeps_the_old_bullets_is_allowed(project):
    assert write(project, BASE + "- Sorted the shelf\n").returncode == ALLOW


def test_moving_or_bolding_an_old_bullet_is_allowed(project):
    text = "# Sample project\n\n## Impact\n\n* **Built  the sample widget**\n"
    assert write(project, text).returncode == ALLOW


def test_an_old_bullet_with_a_changed_claim_is_new(project):
    r = edit(project, "Built the sample widget", "Built the sample widget for 40 halls")
    assert r.returncode == REFUSE
    assert "for 40 halls" in r.stderr


def test_changing_an_old_verb_to_a_strong_one_is_refused(project):
    assert edit(project, "- Counted", "- Led the count of").returncode == REFUSE


def test_an_old_prototype_bullet_does_not_license_another(project):
    r = write(project, BASE + "- Built the sample widget box\n")
    assert r.returncode == REFUSE


# --- every form of the call -----------------------------------------------------

def test_a_multiedit_is_judged_on_its_result(project):
    edits = [{"old_string": "A short text.", "new_string": "Another text."},
             {"old_string": "- Counted the sample boxes", "new_string": "- Led the count"}]
    payload = {"tool_name": "MultiEdit", "tool_input": {"file_path": str(project), "edits": edits}}
    assert run(payload).returncode == REFUSE
    edits[1]["new_string"] += f" {LIVE}"
    assert run(payload).returncode == ALLOW


def test_replace_all_is_judged_on_its_result(project):
    r = edit(project, "Counted", "Led", replace_all=True)
    assert r.returncode == REFUSE


def test_an_edit_that_creates_the_file_is_judged(tmp_path):
    path = tmp_path / "data" / "projects" / "new.md"
    assert edit(path, "", "- Built the sample lamp\n").returncode == REFUSE
    assert edit(path, "", f"- Built the sample lamp {LIVE}\n").returncode == ALLOW


def test_a_relative_path_is_read_from_the_cwd_of_the_call(project):
    root = project.parents[2]
    assert write("data/projects/sample.md", BASE, cwd=str(root)).returncode == ALLOW
    assert write("data/projects/sample.md", BASE, cwd=str(root / "data")).returncode == REFUSE


@pytest.mark.parametrize("path", [
    "/repo/data/profile.md", "/repo/data/projects/notes.txt", "/repo/data/projects/a/deep.md",
    "/repo/output/acme/090226-cv.md", "/repo/tests/fixtures/data/projects/sample.md",
])
def test_other_files_are_left_alone(path):
    assert write(path, "- Built the sample lamp\n").returncode == ALLOW


def test_a_windows_path_is_judged():
    path = r"C:\repo\data\projects\sample.md"
    assert write(path, "- Built the sample lamp\n").returncode == REFUSE


# --- unreadable calls -------------------------------------------------------------

@pytest.mark.parametrize("raw", ["", "{not json", "null", "[]", '"text"', "7", "{}",
                                 '{"tool_input": null}'])
def test_a_call_that_is_not_a_write_passes_in_silence(raw):
    r = run(None, raw=raw)
    assert (r.returncode, r.stderr) == (ALLOW, "")


@pytest.mark.parametrize("content", [None, 7, ["- Built a lamp"]])
def test_a_write_without_text_passes(project, content):
    r = run({"tool_name": "Write", "tool_input": {"file_path": str(project), "content": content}})
    assert r.returncode == ALLOW
    assert "Traceback" not in r.stderr


def test_an_old_file_that_is_not_utf8_is_still_compared(project):
    project.write_bytes(BASE.encode() + b"\n\xff\xfe\n")
    assert add(project, "- Built the sample lamp").returncode == REFUSE


def _too_long(path: str) -> str:
    return json.dumps({"tool_name": "Write",
                       "tool_input": {"file_path": path, "content": "x" * (1024 * 1024 + 10)}})


def test_a_call_cut_off_at_the_read_limit_is_refused_for_a_project_file():
    r = run(None, raw=_too_long("/repo/data/projects/sample.md"))
    assert r.returncode == REFUSE
    assert "cut off" in r.stderr


def test_a_call_cut_off_at_the_read_limit_passes_for_another_file():
    assert run(None, raw=_too_long("/repo/output/acme/page.md")).returncode == ALLOW


def test_a_call_cut_off_before_its_path_is_refused():
    raw = json.dumps({"tool_input": {"content": "x" * (1024 * 1024 + 10),
                                     "file_path": "/repo/output/acme/page.md"}})
    assert run(None, raw=raw).returncode == REFUSE


# --- the message ------------------------------------------------------------------

def test_the_message_says_what_to_do(project):
    err = add(project, "- Built the sample lamp").stderr
    assert "BLOCKED" in err and str(project) in err
    assert "<!-- STATE: live|delivered (YYYY-MM-DD, source) -->" in err
    assert "ask" in err.lower()
