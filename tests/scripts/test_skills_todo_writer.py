"""No skill tells a session to write data/job-todos.md by hand.

A read of the whole file followed by a write of the whole file loses every row another
session added in between. tools/todo_write.py changes one row and checks the result, so
each step that makes or moves a to-do calls it (finding 2743.F6, next item d315d004747f).
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SKILLS = ROOT / ".claude" / "skills"

ADD = ('PYTHONIOENCODING=utf-8 python3 tools/todo_write.py add "$(cat -- <file:task>)" '
       '{priority} "$(cat -- <file:due>)" "$(cat -- <file:notes>)"')

# (skill, heading its to-do step starts at, heading or marker it ends at, priority in the command)
STEPS = [
    ("cold-outreach", "**3. Create follow-up to-do", "**4. The `data/outreach-log.md` row", "Med"),
    ("draft-email", "**Follow-up to-dos**", "**The `data/outreach-log.md` row", "Med"),
    ("follow-up", "**2. Update follow-up to-do", "**3. The `data/outreach-log.md` row", "Med"),
    ("research-industry", "### Step 7: Generate Follow-Up To-Dos", "### Step 8:",
     '"$(cat -- <file:priority>)"'),
]
IDS = [s[0] for s in STEPS]

BY_HAND = re.compile(
    r"Read `data/job-todos\.md`(?: first)?[,.] *(?:then )?add"
    r"|create it with the standard header"
    r"|Use the same format as existing entries in `data/job-todos\.md`", re.I)


def _text(skill: str) -> str:
    return (SKILLS / skill / "SKILL.md").read_text(encoding="utf-8")


def _step(skill: str, start: str, end: str) -> str:
    text = _text(skill)
    assert text.count(start) == 1, f"{skill}: {start!r}"
    rest = text.split(start)[1]
    assert end in rest, f"{skill}: {end!r}"
    return rest.split(end)[0]


@pytest.mark.parametrize("skill,start,end,priority", STEPS, ids=IDS)
def test_todo_step_calls_the_writer(skill, start, end, priority):
    step = _step(skill, start, end)
    assert ADD.format(priority=priority) in step
    assert not BY_HAND.search(step)


@pytest.mark.parametrize("skill", IDS)
def test_skill_may_run_the_writer_and_not_write_the_file(skill):
    allowed = next(ln for ln in _text(skill).splitlines() if ln.startswith("allowed-tools:"))
    assert "Write(data/job-todos.md)" not in allowed
    assert "Bash(PYTHONIOENCODING=utf-8 python3 tools/todo_write.py:*)" in allowed


@pytest.mark.parametrize("skill", IDS)
def test_no_line_of_the_skill_creates_the_todo_file_by_hand(skill):
    bad = [ln for ln in _text(skill).splitlines() if "job-todos.md" in ln and BY_HAND.search(ln)]
    assert bad == []


def test_follow_up_moves_or_closes_an_existing_todo_through_the_writer():
    step = _step("follow-up", STEPS[2][1], STEPS[2][2])
    assert ('tools/todo_write.py update "$(cat -- <file:fragment>)" '
            '--due "$(cat -- <file:due>)"') in step
    assert 'tools/todo_write.py done "$(cat -- <file:fragment>)"' in step


@pytest.mark.parametrize("line,by_hand", [
    ("Read `data/job-todos.md`, then add:", True),
    ("- Read `data/job-todos.md`, add:", True),
    ("Read `data/job-todos.md` first. Then add relevant to-dos such as:", True),
    ("- **`data/job-todos.md` doesn't exist:** Create it with the standard header", True),
    ("Use the same format as existing entries in `data/job-todos.md`:", True),
    ("Also read `data/job-pipeline.md`, `data/job-todos.md`", False),
    ("**2. Update follow-up to-do in `data/job-todos.md`:**", False),
])
def test_pattern_reads_the_known_spellings(line, by_hand):
    assert bool(BY_HAND.search(line)) is by_hand


# --- each printed command, run as printed on a scratch copy -----------------------------------
FILE_FORM = re.compile(r"<file:(\w+)>")
VALUES = {"task": "Follow up: Robin Tan @ Fernhill, $(touch ran) `touch ran`", "priority": "High",
          "due": "2027-01-04", "notes": "From a test, it's one row", "fragment": "Follow up: Sam Ortiz"}
START = """# To-dos

## Active

| Task | Priority | Due | Status | Notes |
|---|---|---|---|---|
| Follow up: Sam Ortiz @ Harbor Labs | Med | 2026-12-20 | Pending | first note |
| Other row | Low | 2026-12-21 | Pending | keep |

## Completed

| Task | Priority | Completed | Notes |
|---|---|---|---|
"""


def _commands(skill, start, end):
    """The bash blocks of the step, one command each."""
    return [b.strip() for b in re.findall(r"```bash\n(.*?)```", _step(skill, start, end), re.S)]


PRINTED = [(s[0], cmd) for s in STEPS for cmd in _commands(*s[:3])]


def test_every_step_prints_its_commands():
    verbs = [(skill, cmd.split("todo_write.py ")[1].split()[0]) for skill, cmd in PRINTED]
    assert verbs == [("cold-outreach", "add"), ("draft-email", "add"), ("follow-up", "update"),
                     ("follow-up", "done"), ("follow-up", "add"), ("research-industry", "add")]


@pytest.mark.parametrize("shell", ["bash", "zsh"])
@pytest.mark.parametrize("skill,cmd", PRINTED, ids=[f"{s}-{i}" for i, (s, _) in enumerate(PRINTED)])
def test_printed_command_changes_one_row(tmp_path, skill, cmd, shell):
    (tmp_path / "data").mkdir()
    todos = tmp_path / "data" / "job-todos.md"
    todos.write_text(START, encoding="utf-8")
    for name in FILE_FORM.findall(cmd):
        (tmp_path / f"{name}.txt").write_text(VALUES[name], encoding="utf-8")
    run = FILE_FORM.sub(r"\1.txt", cmd).replace(
        "python3 tools/todo_write.py", f"'{sys.executable}' '{ROOT}/tools/todo_write.py'")
    if subprocess.run(["which", shell], capture_output=True).returncode:
        pytest.skip(f"no {shell}")
    done = subprocess.run([shell, "-c", run], cwd=tmp_path, capture_output=True, text=True,
                          env={**os.environ})
    assert done.returncode == 0 and json.loads(done.stdout)["status"] == "ok", done.stdout + done.stderr
    text = todos.read_text(encoding="utf-8")
    active, completed = text.split("## Completed")
    assert "| Other row | Low | 2026-12-21 | Pending | keep |" in active
    assert not (tmp_path / "ran").exists()
    if " add " in cmd:
        level = "High" if "<file:priority>" in cmd else "Med"
        assert f"| {VALUES['task']} | {level} | 2027-01-04 | Pending | {VALUES['notes']} |" in active
        assert "| Follow up: Sam Ortiz @ Harbor Labs | Med | 2026-12-20 | Pending | first note |" in active
    elif " update " in cmd:
        row = next(ln for ln in active.splitlines() if "Sam Ortiz" in ln)
        assert "| 2027-01-04 | Pending |" in row and "first note" in row and VALUES["notes"] in row
    else:
        assert "Sam Ortiz" not in active and "Sam Ortiz" in completed
