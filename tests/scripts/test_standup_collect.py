"""Tests for tools/standup_collect.py, the one call that runs every /standup Step 1 script.

It replaced a hand-typed zsh loop that passed "script.py --flag" as one argument and failed
every script five mornings out of a month. The tests pin the three things that loop got
wrong: each command is an argv list naming a real script, one failure never hides the
others, and stderr never reaches the JSON.
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))
import standup_collect as sc  # noqa: E402


def test_every_command_is_an_argv_list_naming_a_script_that_exists():
    cmds = sc.commands("2026-01-02")
    assert len(cmds) == 19          # a literal: a dropped source must fail here (S6 added decision_check, S12 doc_probe, L3 1202 ruling_action, Q298 example_only)
    for name, argv in cmds.items():
        assert isinstance(argv, list) and all(isinstance(a, str) and " " not in a for a in argv), name
        assert (REPO_ROOT / argv[0]).is_file(), f"{name}: {argv[0]} does not exist"


def test_the_target_date_reaches_every_dated_script():
    cmds = sc.commands("2026-01-02")
    for name in ("pipeline_staleness", "outreach_pending", "networking_followup",
                 "todos_summary", "conversations_metric", "source_check"):
        argv = cmds[name]
        assert argv[argv.index("--target-date") + 1] == "2026-01-02", name


def test_build_check_runs_over_the_repo_as_json():
    assert sc.commands("2026-01-02")["build_check"] == [
        "tools/build_check.py", "--repo-root", ".", "--json"]


def _fake_repo(tmp_path, scripts: dict) -> Path:
    (tmp_path / "tools").mkdir()
    for name, body in scripts.items():
        (tmp_path / "tools" / name).write_text(body, encoding="utf-8")
    return tmp_path


def test_a_failing_script_is_reported_and_the_others_still_run(tmp_path, monkeypatch):
    root = _fake_repo(tmp_path, {
        "good.py": "import json, sys; print(json.dumps({'args': sys.argv[1:]}))",
        "bad.py": "import sys; sys.stderr.write('boom on stderr'); sys.exit(3)",
        "plain.py": "print('not json')",
    })
    monkeypatch.setattr(sc, "commands", lambda d, read_only=False, root=None: {
        "good": ["tools/good.py", "--target-date", d],
        "bad": ["tools/bad.py"],
        "plain": ["tools/plain.py"],
    })
    out = sc.collect(root, "2026-01-02")
    assert out["failed"] == ["bad"] and out["ok"] == ["good", "plain"]
    r = out["results"]
    assert r["good"]["data"] == {"args": ["--target-date", "2026-01-02"]}
    assert "stderr" not in r["good"], "stderr is kept only for a failure"
    assert r["bad"]["rc"] == 3 and r["bad"]["stderr"] == "boom on stderr"
    assert r["plain"]["data"] is None and r["plain"]["text"] == "not json\n"


def test_stderr_never_corrupts_the_parsed_json(tmp_path, monkeypatch):
    root = _fake_repo(tmp_path, {
        "noisy.py": "import json, sys; sys.stderr.write('progress...\\n'); print(json.dumps({'n': 1}))",
    })
    monkeypatch.setattr(sc, "commands", lambda d, read_only=False, root=None: {"noisy": ["tools/noisy.py"]})
    out = sc.collect(root, "2026-01-02")
    assert out["results"]["noisy"]["data"] == {"n": 1}


def test_a_hung_script_times_out_instead_of_stalling_the_brief(tmp_path, monkeypatch):
    root = _fake_repo(tmp_path, {"slow.py": "import time; time.sleep(5)"})
    monkeypatch.setattr(sc, "TIMEOUT", 0.5)
    monkeypatch.setattr(sc, "commands", lambda d, read_only=False, root=None: {"slow": ["tools/slow.py"]})
    out = sc.collect(root, "2026-01-02")
    assert out["failed"] == ["slow"] and "timed out" in out["results"]["slow"]["stderr"]


def test_the_cli_exits_1_when_any_script_failed(tmp_path):
    root = _fake_repo(tmp_path, {})
    r = subprocess.run([sys.executable, str(REPO_ROOT / "tools" / "standup_collect.py"),
                        "--repo-root", str(root), "--target-date", "2026-01-02"],
                       capture_output=True, text=True, timeout=120)
    out = json.loads(r.stdout)
    assert r.returncode == 1 and out["failed"], "a repo with no scripts fails"
    assert len(out["failed"]) + len(out["skipped"]) == len(sc.commands("2026-01-02")), \
        "every source is either run (and fails, no script) or skipped (its input is absent)"


def test_a_script_that_cannot_start_is_reported_not_raised(tmp_path, monkeypatch):
    def cannot(*a, **k):
        raise PermissionError("not executable")
    monkeypatch.setattr(sc.subprocess, "run", cannot)
    r = sc.run_one(["tools/x.py"], tmp_path)
    assert r == {"rc": -1, "data": None, "text": "", "stderr": "could not start: not executable"}


def test_a_nonzero_exit_with_data_is_partial_not_failed(tmp_path, monkeypatch):
    """588.F5: workstream_state exits 1 when a probe errored but still prints its JSON.
    Calling that failed told /standup to drop a source it actually had."""
    root = _fake_repo(tmp_path, {
        "probes.py": "import json, sys; print(json.dumps({'error': 1})); sys.stderr.write('probe x failed'); sys.exit(1)",
        "dead.py": "import sys; sys.exit(1)",
    })
    monkeypatch.setattr(sc, "commands", lambda d, read_only=False, root=None: {"probes": ["tools/probes.py"], "dead": ["tools/dead.py"]})
    out = sc.collect(root, "2026-01-02")
    assert out["partial"] == ["probes"] and out["failed"] == ["dead"] and out["ok"] == []
    assert out["results"]["probes"]["data"] == {"error": 1}
    assert out["results"]["probes"]["stderr"] == "probe x failed"


def test_exit_0_with_no_output_is_a_failure(tmp_path, monkeypatch):
    """591.F3: a script that exits 0 and prints nothing has no usable output."""
    root = _fake_repo(tmp_path, {"silent.py": "pass"})
    monkeypatch.setattr(sc, "commands", lambda d, read_only=False, root=None: {"silent": ["tools/silent.py"]})
    assert sc.collect(root, "2026-01-02")["failed"] == ["silent"]


# --- read-only mode (S4): the morning page renders from it every 15 minutes -------------

def test_read_only_drops_the_two_writes_and_changes_nothing_else():
    rw, ro = sc.commands("2026-01-02"), sc.commands("2026-01-02", read_only=True)
    assert "--render" in rw["workstream_state"] and "--render" not in ro["workstream_state"]
    assert "--no-state" not in rw["sent_artifacts"] and "--no-state" in ro["sent_artifacts"]
    for name in rw:
        if name not in ("workstream_state", "sent_artifacts"):
            assert rw[name] == ro[name], name


def _snapshot(root: Path) -> dict:
    """Every file, __pycache__ included: a bytecode write is a write (S4 review F1)."""
    import hashlib
    out = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            out[str(p.relative_to(root))] = (hashlib.sha256(p.read_bytes()).hexdigest(),
                                             p.stat().st_mtime_ns)
    return out


def _copied_repo(tmp_path: Path) -> Path:
    """A copy of the real tools/ plus a workstream whose STATE-BLOCK a render rewrites."""
    import shutil
    root = tmp_path / "repo"
    shutil.copytree(REPO_ROOT / "tools", root / "tools",
                    ignore=shutil.ignore_patterns("__pycache__", ".sent-artifact-state.json"))
    ws_dir = root / "data" / "workstreams"
    ws_dir.mkdir(parents=True)
    probe = json.dumps([sys.executable, "-c", "print('{\"value\": 7}')"])
    (ws_dir / "example.md").write_text(
        f"# example\n\n| **Status** | ACTIVE |\n\n<!-- PROBE: {probe} -->\n", encoding="utf-8")
    for name in ("job-todos.md", "job-pipeline.md", "networking.md"):
        (root / "data" / name).write_text(f"# {name}\n", encoding="utf-8")
    return root


@pytest.mark.parametrize("read_only", [True, False])
def test_read_only_run_on_a_copied_repo_changes_no_file(tmp_path, monkeypatch, read_only):
    """The default mode is the control: it must change something here, or the read-only
    assertion would pass on a fixture nothing could write to."""
    monkeypatch.delenv("PYTHONDONTWRITEBYTECODE", raising=False)
    root = _copied_repo(tmp_path)
    before = _snapshot(root)
    out = sc.collect(root, "2026-01-02", read_only=read_only)
    assert out["read_only"] is read_only
    after = _snapshot(root)
    changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
    if read_only:
        assert changed == [], f"read-only mode wrote: {changed}"
    else:
        # The sent-check state write needs a Gmail token, which no fixture has; its
        # --no-state flag is pinned by the argv test above.
        assert "data/workstreams/example.md" in changed, changed
        assert any("__pycache__" in k for k in changed), "control: imports write bytecode"


def test_the_cli_passes_read_only_through(tmp_path):
    root = _fake_repo(tmp_path, {})
    r = subprocess.run([sys.executable, str(REPO_ROOT / "tools" / "standup_collect.py"),
                        "--repo-root", str(root), "--target-date", "2026-01-02", "--read-only"],
                       capture_output=True, text=True, timeout=120)
    assert json.loads(r.stdout)["read_only"] is True


def test_learning_ledger_is_a_source_reading_the_live_memory_tier(tmp_path):
    """S7: the ledger's due count reaches /standup and the page through the collector."""
    from hook_runtime import claude_project_dir
    argv = sc.commands("2026-01-02", root=tmp_path)["learning_ledger"]
    assert argv[:3] == ["tools/learning_ledger.py", "--memory-dir",
                        str(claude_project_dir(tmp_path) / "memory")]
    assert "--summary" in argv and "--json" in argv
    assert sc.commands("2026-01-02")["learning_ledger"][2] == str(
        claude_project_dir(sc.REPO_ROOT) / "memory")


def test_memory_freshness_is_a_source_reading_the_last_scan(tmp_path):
    """B4 (2026-11-22): the nightly memory_usage scan's one line reaches /standup. The
    collector only reads the file the scan wrote (--standup); it never runs the scan."""
    from hook_runtime import claude_project_dir
    argv = sc.commands("2026-01-02", root=tmp_path)["memory_freshness"]
    assert argv == ["tools/memory_usage.py", "--project-dir", str(claude_project_dir(tmp_path)),
                    "--standup"]
    assert sc.commands("2026-01-02", read_only=True)["memory_freshness"][-1] == "--standup"


def test_the_standup_skill_prints_memory_freshness_in_step_1_and_the_output_template():
    """Grok r1 F2: a source the brief's exact-format template omits has no reader."""
    skill = (REPO_ROOT / ".claude" / "skills" / "standup" / "SKILL.md").read_text()
    template = skill[skill.index("Learning lanes: [due_total] due across [N] lanes"):]
    assert "results.memory_freshness.text" in skill[:skill.index("Learning lanes: [due_total]")]
    assert "results.memory_freshness.text" in template.splitlines()[1]


# --- B4 (2026-11-29): a second user has none of the owner-only inputs --------------------

def _second_user_repo(tmp_path, monkeypatch):
    """A repo whose every script prints JSON, with none of the owner-only inputs: no
    data/source-checks.json, no Gmail token, no memory dir, no installed launchd job."""
    names = {argv[0].split("/", 1)[1] for argv in sc.commands("2026-01-02").values()}
    (tmp_path / "repo").mkdir()
    root = _fake_repo(tmp_path / "repo", {n: "import json; print(json.dumps({'ok': 1}))"
                                          for n in names})
    (root / "tools" / "launchd").mkdir()
    (root / "tools" / "launchd" / "com.example.jobsearch.nightly.plist").write_text("<plist/>")
    monkeypatch.setattr(sc, "LAUNCH_AGENTS", tmp_path / "LaunchAgents")
    monkeypatch.setattr(sc, "claude_project_dir", lambda r: tmp_path / "no-project")
    return root


def test_owner_only_sources_are_skipped_with_a_note_when_their_input_is_absent(tmp_path, monkeypatch):
    root = _second_user_repo(tmp_path, monkeypatch)
    out = sc.collect(root, "2026-01-02")
    assert set(out["skipped"]) == {"source_check", "sent_artifacts", "learning_ledger",
                                   "memory_freshness", "automation_health"}
    assert out["failed"] == [] and out["partial"] == []
    for name, note in out["skipped"].items():
        assert note and name not in out["results"] and name not in out["ok"]
    assert "pipeline_staleness" in out["ok"]


def test_the_cli_exits_0_when_sources_are_only_skipped(tmp_path, monkeypatch):
    root = _second_user_repo(tmp_path, monkeypatch)
    out = sc.collect(root, "2026-01-02")
    assert sc.exit_code(out) == 0
    out["failed"] = ["x"]
    assert sc.exit_code(out) == 1


def test_owner_only_sources_run_when_their_input_exists(tmp_path, monkeypatch):
    root = _second_user_repo(tmp_path, monkeypatch)
    (root / "data").mkdir()
    (root / "data" / "source-checks.json").write_text("{}")
    (root / "tools" / "gmail_token.json").write_text("{}")
    (tmp_path / "no-project" / "memory").mkdir(parents=True)
    (tmp_path / "LaunchAgents").mkdir()
    (tmp_path / "LaunchAgents" / "com.example.jobsearch.nightly.plist").write_text("<plist/>")
    out = sc.collect(root, "2026-01-02")
    assert out["skipped"] == {}
    assert {"source_check", "sent_artifacts", "learning_ledger", "memory_freshness",
            "automation_health"} <= set(out["ok"])


def test_a_launch_agent_from_another_repo_does_not_count_as_installed(tmp_path, monkeypatch):
    root = _second_user_repo(tmp_path, monkeypatch)
    (tmp_path / "LaunchAgents").mkdir()
    (tmp_path / "LaunchAgents" / "com.other.thing.plist").write_text("<plist/>")
    assert "automation_health" in sc.collect(root, "2026-01-02")["skipped"]


# --- codify-1223: calls of today and tomorrow with no prep file, above everything else ---

PIPE = ("# Pipeline\n\n## Active\n\n"
        "| Company | Role | Stage | Date Updated | Next Action | CV Used | Notes | URL |\n"
        "|---|---|---|---|---|---|---|---|\n")
TODO = ("# To-Dos\n\n## Active\n\n| Task | Priority | Due | Status | Notes |\n|---|---|---|---|---|\n")
NETW = ("# Networking\n\n## Contacts\n\n"
        "| Name | Company | Role | Relationship | Added | Last Interaction | Email |\n"
        "|---|---|---|---|---|---|---|\n")


def _calls_repo(tmp_path, pipe="", todo="", contacts="", log="", files=()):
    d = tmp_path / "data"
    d.mkdir()
    (d / "job-pipeline.md").write_text(PIPE + pipe, encoding="utf-8")
    (d / "job-todos.md").write_text(TODO + todo + "\n## Completed\n", encoding="utf-8")
    (d / "networking.md").write_text(NETW + contacts + "\n## Interaction Log\n\n" + log,
                                     encoding="utf-8")
    for f in files:
        p = tmp_path / f
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x", encoding="utf-8")
    return tmp_path


def _pipe_row(company, stage="Applied", action="—"):
    return f"| {company} | PM | {stage} | 2026-01-05 | {action} | — | — | — |\n"


def _todo_row(task, notes="", status="Pending"):
    return f"| {task} | High | 2026-01-08 | {status} | {notes} |\n"


def _listed(root, day="2026-01-08"):
    out = sc.calls_without_prep(root, day)
    assert out["unreadable"] == {}
    return [(c["who"], c["date"], c["time"]) for c in out["calls"]]


def test_a_call_tomorrow_with_no_prep_file_is_listed_with_its_time_and_a_prepared_one_is_not(tmp_path):
    root = _calls_repo(tmp_path, pipe=(
        _pipe_row("Acme", action="Interview with Sam Fri 1/9 2:30 PM PT")
        + _pipe_row("Beta Labs", action="Call Fri 1/9 11:00 AM PT")),
        files=["output/beta-labs/010826-prep.md"])
    out = sc.calls_without_prep(root, "2026-01-08")
    assert [(c["who"], c["date"], c["day"], c["time"], c["newest_prep"]) for c in out["calls"]] == [
        ("Acme", "2026-01-09", "tomorrow", "2:30 PM PT", None)]
    assert out["calls"][0]["source"] == "data/job-pipeline.md"
    assert [c["who"] for c in out["prepared"]] == ["Beta Labs"]


def test_today_and_tomorrow_only_soonest_first(tmp_path):
    root = _calls_repo(tmp_path, pipe=(
        _pipe_row("Later", action="Call Sat 1/10 9:00 AM PT")
        + _pipe_row("Yesterday", action="Call Wed 1/7 9:00 AM PT")
        + _pipe_row("Untimed", action="Call 1/8")
        + _pipe_row("Tomorrow", action="Call Fri 1/9 9:00 AM PT")
        + _pipe_row("Noon", action="Call Thu 1/8 12:15 PM PT")
        + _pipe_row("Afternoon", action="Call Thu 1/8 1pm")
        + _pipe_row("Midnight", action="Call Thu 1/8 12:05 AM")
        + _pipe_row("Morning", stage="Screen set 2026-01-08 9:30-10:00 AM PT")))
    assert _listed(root) == [
        ("Midnight", "2026-01-08", "12:05 AM"), ("Morning", "2026-01-08", "9:30-10:00 AM PT"),
        ("Noon", "2026-01-08", "12:15 PM PT"), ("Afternoon", "2026-01-08", "1pm"),
        ("Untimed", "2026-01-08", None), ("Tomorrow", "2026-01-09", "9:00 AM PT")]


def test_calls_written_only_in_a_todo_or_a_follow_up_are_found(tmp_path):
    """A call booked through an intro never gets a pipeline row; the collector reads both other files."""
    root = _calls_repo(
        tmp_path,
        todo=(_todo_row("Sam Example (Gamma) call, Fri 1/9 12:30 PM PT")
              + _todo_row("Debrief after the Delta round", "Call Fri 1/9 3:30-3:45 PM PT, video")
              + _todo_row("Old call Fri 1/9 8:00 AM", status="Done")),
        contacts="| Lee Sample | Echo | PM | peer | 2026-01-01 | 2026-01-06 | — |\n",
        log="### Lee Sample — Echo\n\n#### 2026-01-06 | email | booked\n"
            "**Follow-up:** Call Thu 1/8 4:00 PM PT\n")
    out = sc.calls_without_prep(root, "2026-01-08")
    assert [(c["who"], c["time"], c["source"]) for c in out["calls"]] == [
        ("Lee Sample (Echo)", "4:00 PM PT", "data/networking.md"),
        ("Sam Example (Gamma) call, Fri 1/9 12:30 PM PT", "12:30 PM PT", "data/job-todos.md"),
        ("Debrief after the Delta round", "3:30-3:45 PM PT", "data/job-todos.md")]


def test_one_call_in_two_files_is_one_line(tmp_path):
    root = _calls_repo(tmp_path, pipe=_pipe_row("Acme", action="Call Fri 1/9 2:30 PM PT"),
                       todo=_todo_row("Acme intro call Fri 1/9 2:30 PM PT")
                       + _todo_row("Acme call Fri 1/9"))
    assert _listed(root) == [("Acme", "2026-01-09", "2:30 PM PT")]


def test_a_later_file_adds_the_time_to_a_call_named_without_one(tmp_path):
    root = _calls_repo(tmp_path, pipe=_pipe_row("Acme", action="Call Fri 1/9"),
                       todo=_todo_row("Acme call Fri 1/9 2:30 PM PT"))
    assert _listed(root) == [("Acme", "2026-01-09", "2:30 PM PT")]


def test_two_calls_with_one_company_at_two_times_are_two_lines(tmp_path):
    root = _calls_repo(tmp_path, pipe=_pipe_row("Acme", action="Call Fri 1/9 2:30 PM PT"),
                       todo=_todo_row("Acme panel Fri 1/9 4:00 PM PT"))
    assert [t for _, _, t in _listed(root)] == ["2:30 PM PT", "4:00 PM PT"]


@pytest.mark.parametrize("text", [
    "Thank-you for the call; nudge 1/9",                 # the date belongs to the nudge
    "No reply about the call by Fri 1/9: one nudge",     # a deadline, not a call
    "Interview went well, nudge 1/9",                    # the same clause: the date is the action's
    "Call with Sam, follow up 1/9",
    "Intro call done 1/8",                               # already held
    "Asked for a 15 min call, sent 1/8",
    "Debrief 1/9",                                       # writing a debrief is not a call
    "Run /prep-interview Acme 1/9",                      # the skill's name is not an interview
    "Ship the deck 1/9 2:00 PM",                         # a time, no call
    "Spec in data/notes/interview.md, 1/9",              # a file's name
    "Read the notes 1/9 [ws:interview-x]",               # a workstream's name
    "Sam cancelled the 1/9 call",
    'Rebook the call [rev 2026-01-07: task was "Call Fri 1/9 9:00 AM"]',  # its old time
    "Log the call from 2026-01-08 10:00am",
    "Send notes from the round 1/9",                     # "round" and "chat" need a clock time
    "Prepare the chat 1/9",
    "You may 9 times out of ten skip the call",          # not the month
    "Interview with Janet 9 slides",                     # a name that starts like a month
    "Call happened 1/9 2pm",                             # over, or a deadline
    "Call was Fri 1/9 2:00 PM PT",
    "Interview case due 1/9 2pm",
])
def test_a_date_that_is_not_a_call_is_not_listed(tmp_path, text):
    assert _listed(_calls_repo(tmp_path, pipe=_pipe_row("Acme", action=text))) == []


@pytest.mark.parametrize("text, clock", [
    ("Round 2 Fri 1/9 10:00 AM PT", "10:00 AM PT"),
    ("Coffee with Sam Fri 1/9 10am", "10am"),
    ("Intro chat 1/9 11:30 AM", "11:30 AM"),
    ("Fri 1/9 11:00-11:30am PT Zoom with Sam", "11:00-11:30am PT"),
    ("Next: video with Sam, Fri 1/9 8:00 AM PT", "8:00 AM PT"),
    ("Call with Sam Fri Jan 9 at 2:30 PM PT", "2:30 PM PT"),
    ("Interview January 9, 2pm", "2pm"),
    ("Interview Jan 9th 2pm", "2pm"),
    ("interview jan 9, 2pm", "2pm"),
    ("Interview 1/9 at 2 p.m. with Sam", "2 pm"),
    ("Interview at 2:30 P.M. on 1/9", "2:30 Pm"),
    ("Interview 1/9 at noon", "12pm"),
    ("Call confirmed 1/9 2pm", "2pm"),
    ("Call scheduled 1/9", None),
])
def test_other_words_for_a_call_and_a_written_month_are_read(tmp_path, text, clock):
    assert _listed(_calls_repo(tmp_path, pipe=_pipe_row("Acme", action=text))) == [
        ("Acme", "2026-01-09", clock)]


@pytest.mark.parametrize("text, shown", [
    ("Interview Friday 2pm", None),
    ("Round 2 thu at 11:00-11:30 AM PT", None),
    ("Slides for the 3pm call", None),
    ("Interview TODAY 3:10pm PT", None),
    ("Call 9 Jan 2pm", None),
    ("Interview with Sam; Friday 2pm", "Friday 2pm"),
    ("Sent notes 1/5, interview Friday 2pm", None),      # the date is the notes'
    ("Interview Friday 2pm (confirmed 1/5)", None),      # the date is the confirmation's
    ("Notes sent 1/5, call tomorrow (2pm)", None),
    ("Sent notes 1/5, interview 2pm Friday", None),
    ("Sent notes 1/5, interview 2pm on Friday", None),
    ("Interview Friday 2 p.m.", "Interview Friday 2 pm"),
    ("Interview Friday at noon", "Interview Friday at 12pm"),
    ("Call 13/1 2pm", None),                             # no such month
    ("Reply sent 1/5; call tomorrow at 2pm", "call tomorrow at 2pm"),
])
def test_a_call_with_a_clock_time_and_no_readable_date_is_shown_as_not_understood(tmp_path, text, shown):
    """One line per such text, whatever the spelling, so a missed date is never silent."""
    out = sc.calls_without_prep(_calls_repo(tmp_path, pipe=_pipe_row("Acme", action=text)), "2026-01-08")
    assert out["undated"] == [{"who": "Acme", "source": "data/job-pipeline.md", "text": shown or text}]
    assert out["calls"] == [] and out["prepared"] == [] and out["unreadable"] == {}


def test_undated_calls_are_read_from_all_three_files_with_a_prep_file_or_not(tmp_path):
    out = sc.calls_without_prep(_calls_repo(
        tmp_path, pipe=_pipe_row("Acme", stage="Screen Friday 9am"),
        todo=_todo_row("Beta call Friday 10am") + _todo_row("Gamma", "Call moved to Friday 11am"),
        contacts="| Lee Sample | Echo | PM | peer | 2026-01-01 | 2026-01-06 | — |\n",
        log="### Lee Sample — Echo\n\n#### 2026-01-06 | email | booked\n"
            "**Follow-up:** Call Friday noon or 1pm\n", files=["output/acme/010826-prep.md"]), "2026-01-08")
    assert [(u["who"], u["text"]) for u in out["undated"]] == [
        ("Acme", "Screen Friday 9am"), ("Beta call Friday 10am", "Beta call Friday 10am"),
        ("Gamma", "Call moved to Friday 11am"), ("Lee Sample (Echo)", "Call Friday 12pm or 1pm")]


@pytest.mark.parametrize("text", [
    "Call Fri 1/2 2pm",                                  # a readable date outside the two days
    "Call 1/2 (Fri) 2pm",
    "Call Fri 2pm, 1/2",
    "Call Fri 2pm on 1/2",
    "1/2 interview at 2pm",
    "Call 2pm Fri 1/2",
    "Call 1/2, 2pm Friday",
    "Friday 2pm call cancelled",
    "Ship the deck Friday 2pm",                          # a time, no call
    "Interview Friday",                                  # no clock time
])
def test_a_text_with_a_readable_date_or_without_a_timed_call_is_not_shown_as_undated(tmp_path, text):
    out = sc.calls_without_prep(_calls_repo(tmp_path, pipe=_pipe_row("Acme", action=text)), "2026-01-08")
    assert out["undated"] == [] and out["calls"] == []


def test_a_deadline_in_front_does_not_hide_the_call_in_the_same_text(tmp_path):
    root = _calls_repo(tmp_path, pipe=_pipe_row(
        "Acme", action="Resume sent 1/8, reply by 1/8; screen Fri 1/9 10am PT"))
    assert _listed(root) == [("Acme", "2026-01-09", "10am PT")]


def test_a_moved_call_is_listed_at_its_new_time_only(tmp_path):
    root = _calls_repo(tmp_path, pipe=_pipe_row(
        "Acme", action="Thu 1/8 9 AM cancelled; call Fri 1/9 2:00 PM PT (moved from Thu 1/8 12:30)"))
    assert _listed(root) == [("Acme", "2026-01-09", "2:00 PM PT")]


@pytest.mark.parametrize("clock, order", [
    ("11:45 AM-12:00 PM PT", 705), ("11:45-12:15 PM", 705), ("1:00-1:20 PM PT", 780),
    ("9-10 AM", 540), ("7:00-7:30 PM", 1140), ("6-6:30 AM", 360), ("2:30", 870), ("9:30", 570), ("12:00 PM", 720)])
def test_a_clock_time_is_read_whole_and_sorts_by_its_start(clock, order):
    day = sc.date(2026, 1, 9)
    assert sc._calls_in(f"Call Fri 1/9 {clock}, video", [day]) == [
        {"date": day, "time": clock, "minutes": order}]


def test_a_closed_pipeline_row_is_not_listed(tmp_path):
    root = _calls_repo(tmp_path, pipe=_pipe_row("Acme", stage="Rejected",
                                                action="Call Fri 1/9 2:30 PM PT"))
    assert _listed(root) == []


@pytest.mark.parametrize("files, listed", [
    (["output/acme/010626-prep.md"], False),
    (["output/acme/010626-prep.md", "coaching/progress/2026-01-05-0900-acme-sam.md"], False),
    # the prep of an earlier round: a call was held on or after the day it is dated
    (["output/acme/010626-prep.md", "coaching/progress/2026-01-06-0900-acme-sam.md"], True),
    # an outcome note is not a call
    (["output/acme/010626-prep.md", "coaching/progress/2026-01-07-acme-outcome.md"], False),
    # another company whose name starts the same
    (["output/acme/010626-prep.md", "coaching/progress/2026-01-07-0900-acmeco-sam.md"], False),
    # two old files: the newest one is named
    (["output/acme/010626-prep.md", "output/acme/010226-prep.md",
      "coaching/progress/2026-01-07-0900-acme-sam.md"], True),
    (["output/acme/010926-prep.md"], False),             # the day of the call
    (["output/acme/122625-prep.md"], False),             # 14 days before the call
    (["output/acme/122525-prep.md"], True),              # 15: another process
    (["output/acme/prep-notes.md"], True),               # no date: cannot be this call's
    (["output/acme/139926-prep.md"], True),              # an impossible date
])
def test_only_a_prep_file_for_this_call_counts(tmp_path, files, listed):
    root = _calls_repo(tmp_path, pipe=_pipe_row("Acme", action="Call Fri 1/9 2:30 PM PT"),
                       files=files)
    out = sc.calls_without_prep(root, "2026-01-08")
    assert bool(out["calls"]) is listed
    if listed:
        assert out["calls"][0]["newest_prep"] == files[0], "an old prep file is named"


@pytest.mark.parametrize("files, listed", [
    (["output/acme/010926-prep.md"], [("2026-01-08", None)]),       # tomorrow's file only
    (["output/acme/010826-prep.md", "output/acme/010926-prep.md"], []),
    (["output/acme/011226-prep.md"], [("2026-01-08", None), ("2026-01-09", None)]),
    (["output/acme/122025-prep.md", "output/acme/010926-prep.md"],
     [("2026-01-08", "output/acme/122025-prep.md")]),
])
def test_a_prep_file_dated_after_a_call_is_for_a_later_call(tmp_path, files, listed):
    """A prep file is often dated with the day of its call, so tomorrow's file already exists today."""
    root = _calls_repo(tmp_path, pipe=_pipe_row(
        "Acme", action="Call Thu 1/8 9:00 AM PT; panel Fri 1/9 2:30 PM PT"), files=files)
    out = sc.calls_without_prep(root, "2026-01-08")
    assert [(c["date"], c["newest_prep"]) for c in out["calls"]] == listed
    own = {"2026-01-08": "output/acme/010826-prep.md", "2026-01-09": "output/acme/010926-prep.md"}
    assert all(c["newest_prep"] == own[c["date"]] for c in out["prepared"])
    assert len(out["calls"]) + len(out["prepared"]) == 2


def test_a_todo_finds_the_prep_file_through_a_known_company_or_contact(tmp_path):
    root = _calls_repo(
        tmp_path, pipe=_pipe_row("Beta Labs (formerly Zeta)"),
        todo=(_todo_row("Zeta call Fri 1/9 9:00 AM") + _todo_row("Lee Sample call Fri 1/9 10:00 AM")
              + _todo_row("Nobody Known call Fri 1/9 11:00 AM")),
        contacts="| Lee Sample | Echo | PM | peer | 2026-01-01 | 2026-01-06 | — |\n",
        files=["output/beta-labs/010826-prep.md", "output/echo/010826-prep.md"])
    assert [t for _, _, t in _listed(root)] == ["11:00 AM"]


LEE = "| Lee Sample | Echo | PM | peer | 2026-01-01 | 2026-01-06 | — |\n"


@pytest.mark.parametrize("text, dropped", [
    # a thing to do after a call: the date is that call's, and that call has a line of its own
    ("Update Sam after the Fri 1/9 Lee call", True),
    ("Thank Sam after the 1/9 Lee call with how it went", True),
    ("Follow up with Lee after the call 1/9", True),
    ("Sam replies after Echo screens end Fri 1/9", True),
    ("Send the memo after our Echo interview on Fri 1/9", True),
    ("Follow up after the call 1/9", False),              # whose call is not said
    ("Update Sam after the Fri 1/9 Leeds call", False),   # another name
    # a call to come
    ("Follow up: Lee, Call Fri 1/9 1:30 PM", False),
    ("Panel after the Echo screen Fri 1/9", False),       # its own call word is in front
    ("Reply after the Echo screen, then call Fri 1/9", False),
    ("Ask Lee after lunch Fri 1/9 about the call", False),   # "after" names no call
    ("Slides after the Echo screen Fri 1/9 2:00 PM", False),  # a clock time is a call's
    ("Send questions before the Lee call (Fri 1/9 1 PM PT)", False),
])
def test_a_call_after_the_word_after_goes_only_when_it_has_its_own_line(tmp_path, text, dropped):
    for sub, own, extra in (("with", "1/9", dropped), ("other-day", "1/8", False), ("without", None, False)):
        (tmp_path / sub).mkdir()
        root = _calls_repo(tmp_path / sub, pipe=_pipe_row("Acme", action=text), contacts=LEE,
                           todo=_todo_row(f"Echo panel {own} 11:00 AM") if own else "")
        assert ("Acme" in [w for w, _, _ in _listed(root)]) is not extra, sub


def test_two_references_to_one_call_without_a_line_of_its_own_are_one_line(tmp_path):
    root = _calls_repo(tmp_path, pipe=_pipe_row("Acme", action="Follow up after the call 1/9"),
                       todo=_todo_row("Acme: thank Sam after the call 1/9"))
    assert _listed(root) == [("Acme", "2026-01-09", None)]


@pytest.mark.parametrize("text, own, listed", [
    ("Thank Lee after the 1/9 Max call", "Echo", True),       # Max's call, and only Lee's has a line
    ("Thank Lee after the 1/9 Max call", "Foxtrot", False),
    ("Thank Max after the 1/9 Lee call", "Foxtrot", True),
    ("Thank Max after the 1/9 call", "Foxtrot", False),       # no name after "after"
    ("Ask Lee after lunch, thank Lee after the 1/9 Max call", "Echo", True),   # the last "after"
])
def test_the_name_after_the_word_after_says_whose_call_it_is(tmp_path, text, own, listed):
    root = _calls_repo(tmp_path, pipe=_pipe_row("Acme", action=text),
                       contacts=LEE + LEE.replace("Lee Sample", "Max Example").replace("Echo", "Foxtrot"),
                       todo=_todo_row(f"{own} panel 1/9 11:00 AM"))
    assert ("Acme" in [w for w, _, _ in _listed(root)]) is listed


def test_a_timed_call_in_front_of_the_word_after_keeps_its_line(tmp_path):
    root = _calls_repo(tmp_path, pipe=_pipe_row(
        "Acme", action="Screen Fri 1/9 9:00 AM; coffee 2pm after the screen 1/9"))
    assert [c for _, _, c in _listed(root)] == ["9:00 AM", "2pm"]


def test_a_shorter_name_never_borrows_the_prep_file_of_a_longer_one(tmp_path):
    root = _calls_repo(tmp_path, pipe=_pipe_row("Acme Widgets"),
                       todo=_todo_row("Acme Widg call Fri 1/9 9:00 AM"),
                       files=["output/acme-widgets/010826-prep.md"])
    assert len(_listed(root)) == 1


@pytest.mark.parametrize("due, notes, shown", [
    ("2026-01-08", "", True),
    ("2026-01-01", "", True),                            # 7 days ago
    ("2025-12-31", "", False),                           # 8
    ("2026-01-20", "Booked 12/1", True),           # the due date counts first
    ("—", "", True),                                     # nothing tells its age
    ("—", "Booked 2026-01-01", True),
    ("—", "Booked 2025-12-31", False),
    ("—", "Booked 2025-12-20, moved 1/5", True),         # the newest date
    ("—", "Booked 2025-12-20, deck due 1/20", False),    # a date to come is not when it was written
])
def test_an_undated_call_in_an_old_todo_is_not_shown_every_morning(tmp_path, due, notes, shown):
    """A day's name reaches a week at most, so "today" in a to-do of last month is over."""
    root = _calls_repo(tmp_path, todo=_todo_row("Beta call today 2pm", notes).replace("2026-01-08", due))
    out = sc.calls_without_prep(root, "2026-01-08")
    assert [u["who"] for u in out["undated"]] == ["Beta call today 2pm"] * shown


@pytest.mark.parametrize("entry, shown", [
    ("2026-01-08", True), ("2026-01-01", True), ("2025-12-31", False)])
def test_an_undated_call_in_an_old_contact_entry_is_not_shown_every_morning(tmp_path, entry, shown):
    root = _calls_repo(tmp_path, contacts=LEE, log=f"### Lee Sample — Echo\n\n#### {entry} | email | booked\n"
                                                   "**Follow-up:** Call Friday 11am\n")
    out = sc.calls_without_prep(root, "2026-01-08")
    assert [u["who"] for u in out["undated"]] == ["Lee Sample (Echo)"] * shown


@pytest.mark.parametrize("action, files, listed", [
    ("Call Fri 1/9 9:00 AM PT; panel Fri 1/9 2:30 PM PT", ["010826-prep.md"], ["2:30 PM PT"]),
    ("Call Fri 1/9 9:00 AM PT; panel Fri 1/9 2:30 PM PT", ["010826-prep.md", "010926-prep-lee.md"], []),
    ("Call Fri 1/9 9:00 AM PT; panel Fri 1/9 2:30 PM PT", [], ["9:00 AM PT", "2:30 PM PT"]),
    ("Call Thu 1/8 9:00 AM PT; panel Fri 1/9 2:30 PM PT", ["010726-prep.md"], []),   # two days
])
def test_one_prep_file_counts_for_one_call_of_a_company_on_a_day(tmp_path, action, files, listed):
    root = _calls_repo(tmp_path, pipe=_pipe_row("Acme", action=action),
                       files=["output/acme/" + f for f in files])
    out = sc.calls_without_prep(root, "2026-01-08")
    assert [c["time"] for c in out["calls"]] == listed
    assert all(c["newest_prep"] == ("output/acme/" + files[0] if files else None) for c in out["calls"])


def test_one_prep_file_counts_for_each_company_on_the_same_day(tmp_path):
    root = _calls_repo(tmp_path, pipe=(_pipe_row("Acme", action="Call Fri 1/9 9:00 AM")
                                       + _pipe_row("Beta", action="Call Fri 1/9 2:00 PM")),
                       files=["output/acme/010826-prep.md", "output/beta/010826-prep.md"])
    assert _listed(root) == []


@pytest.mark.parametrize("name", ["job-pipeline.md", "job-todos.md", "networking.md"])
@pytest.mark.parametrize("fault", ["missing", "not-utf8", "no-table"])
def test_a_source_that_cannot_be_read_is_named_and_the_others_still_count(tmp_path, name, fault):
    call = "call Fri 1/9 2:30 PM PT"
    root = _calls_repo(tmp_path, pipe=_pipe_row("Acme", action=call), todo=_todo_row(f"Gamma {call}"))
    path = root / "data" / name
    if fault == "missing":
        path.unlink()
    else:
        path.write_bytes(b"\xff\xfe bad" if fault == "not-utf8" else b"# only a title\n")
    out = sc.calls_without_prep(root, "2026-01-08")
    assert list(out["unreadable"]) == [f"data/{name}"] and out["unreadable"][f"data/{name}"]
    assert len(out["calls"]) == {"job-pipeline.md": 1, "job-todos.md": 1, "networking.md": 2}[name]


def test_the_undated_check_answers_true_or_false():
    assert [sc._undated_clock(text, []) for text in ("Call 2pm", "Call with Sam")] == [True, False]


def test_a_pipeline_table_with_changed_columns_is_named_as_unreadable(tmp_path):
    root = _calls_repo(tmp_path, pipe=_pipe_row("Acme", action="Call Fri 1/9 2pm"))
    path = root / "data" / "job-pipeline.md"
    path.write_text(path.read_text(encoding="utf-8").replace("| Next Action |", "| Next Step |"),
                    encoding="utf-8")
    assert list(sc.calls_without_prep(root, "2026-01-08")["unreadable"]) == ["data/job-pipeline.md"]


def test_the_collector_puts_the_list_in_its_output_and_a_crash_is_named(tmp_path, monkeypatch):
    root = _calls_repo(tmp_path, pipe=_pipe_row("Acme", action="Call Fri 1/9 2:30 PM PT"))
    (root / "tools").mkdir()
    (root / "tools" / "a.py").write_text("print('{}')", encoding="utf-8")
    monkeypatch.setattr(sc, "commands", lambda d, read_only=False, root=None: {"a": ["tools/a.py"]})
    out = sc.collect(root, "2026-01-08")
    assert [c["who"] for c in out["calls_without_prep"]["calls"]] == ["Acme"]
    assert list(out)[0] == "calls_without_prep", "first in the output, first in the brief"

    def boom(*a):
        raise RuntimeError("broken")
    monkeypatch.setattr(sc, "calls_without_prep", boom)
    out = sc.collect(root, "2026-01-08")
    assert out["calls_without_prep"] == {
        "calls": [], "prepared": [], "undated": [], "unreadable": {"calls_without_prep": "RuntimeError: broken"}}
    assert out["ok"] == ["a"]


def test_the_standup_skill_shows_the_list_above_everything_else():
    skill = (REPO_ROOT / ".claude" / "skills" / "standup" / "SKILL.md").read_text(encoding="utf-8")
    template = skill[skill.index("Output the brief in this exact format:"):]
    first = template[template.index("```markdown\n") + len("```markdown\n"):].splitlines()[0]
    assert "calls_without_prep" in first
    assert template.index("calls_without_prep") < template.index("## Morning Brief")
    assert "calls_without_prep.undated" in template[:template.index("## Morning Brief")]


def test_the_example_only_line_comes_from_finding_write():
    """RULING Q298 b: /standup prints one line on open example_only findings. The command runs
    as the collector builds it, so a wrong --repo-root position fails here."""
    argv = sc.commands("2026-01-02")["example_only"]
    assert argv[0] == "tools/finding_write.py" and argv[-1] == "example-only"
    r = subprocess.run([sys.executable, *argv], cwd=REPO_ROOT, capture_output=True, text=True)
    assert r.returncode == 0 and "open_count" in json.loads(r.stdout), r.stderr
    text = (REPO_ROOT / ".claude" / "skills" / "standup" / "SKILL.md").read_text(encoding="utf-8")
    assert "results.example_only.data" in text
