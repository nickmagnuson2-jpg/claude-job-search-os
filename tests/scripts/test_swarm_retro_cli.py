"""tools/swarm_retro.py: the CLI, the record's edge branches, and the evidence paths that the
retro-1204 landing round's mutation run (cfb29eee, own test file only) showed no test observed.
Helpers come from tests/scripts/test_swarm_retro.py."""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import swarm_retro as sr  # noqa: E402
import test_swarm_retro as T  # noqa: E402  fixtures and row builders

SINCE, UNTIL = T.SINCE, T.UNTIL


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setattr(sr, "TRANSCRIPT_ROOT", tmp_path)
    monkeypatch.setattr(sr, "_now", lambda: datetime(2026, 12, 4, 18, 0).astimezone())


# ------------------------------------------------------------------ small helpers
def test_to_utc_needs_an_offset():
    with pytest.raises(ValueError, match="has no UTC offset"):
        sr.to_utc("2026-12-04T01:00:00")
    assert sr.to_utc("2026-12-04T01:00:00Z").isoformat() == "2026-12-04T01:00:00+00:00"


def test_iter_jsonl_yields_objects_only_with_their_line_numbers(tmp_path):
    p = tmp_path / "x.jsonl"
    p.write_text('{"a": 1}\nnot json\n[1, 2]\n{"b": 2}\n')
    assert [(n, d) for n, _, d in sr._iter_jsonl(p)] == [(1, {"a": 1}), (4, {"b": 2})]


def test_heavy_kind_of_an_ordinary_command_is_empty():
    assert sr._heavy_kind("ls -la") == ""
    assert sr._heavy_kind(None) == ""


@pytest.mark.parametrize("text,want", [
    ("PreToolUse:Bash hook error: [python3 tools/check_x.py]: Traceback (most recent call last):\n  x",
     "hook-crash:check_x.py"),
    ("Permission to use Bash with command rm has been denied.", "harness:permission"),
    ("Command timed out after 2m 0.0s", "timeout"),
])
def test_classify_result_crash_harness_and_timeout(text, want):
    assert sr.classify_result(text, True) == want


def test_lane_labels_reads_started_rows_only(tmp_path):
    assert sr.lane_labels(tmp_path) == {}
    T._write(tmp_path / "journal.jsonl", [
        {"type": "started", "agentId": "a1", "label": "L1"}, {"type": "started", "agentId": "a2"},
        {"type": "finished", "agentId": "a3", "label": "x"}, {"type": "started", "label": "no id"}])
    assert sr.lane_labels(tmp_path) == {"a1": "L1", "a2": "a2"}


def test_text_of_each_content_shape():
    assert sr._text_of("plain") == "plain"
    assert sr._text_of([{"type": "text", "text": "a"}, {"type": "image"}, "x",
                        {"type": "text", "text": "b"}]) == "a b"
    assert sr._text_of(None) == ""
    assert sr._text_of({"text": "x"}) == ""


# ------------------------------------------------------------------ scan_source
def _scan(tmp_path, rows, **kw):
    p = T._write(tmp_path / "s.jsonl", rows)
    kw.setdefault("markers", ())
    return sr.scan_source(p, kw.pop("label", "org"), SINCE, UNTIL, kw.pop("top", True), **kw)


def test_task_stop_is_an_event(tmp_path):
    out = _scan(tmp_path, [T._asst("2026-12-04T01:10:00Z", "t1", "TaskStop", {"task_id": "b1"})])
    assert [(e["kind"], e["tool"]) for e in out["events"]] == [("task-stop", "TaskStop")]
    assert '"task_id": "b1"' in out["events"][0]["detail"]


def test_assistant_text_is_said_only_for_the_owner_outside_sidechains(tmp_path):
    text = {"type": "assistant", "timestamp": "2026-12-04T01:10:00Z",
            "message": {"content": [{"type": "text", "text": "the reply"}]}}
    side = {**text, "isSidechain": True}
    assert [x["text"] for x in _scan(tmp_path, [text, side], owner=True)["said"]] == ["the reply"]
    assert _scan(tmp_path, [text], owner=False)["said"] == []


def _note(tid, status=None):
    s = f"<status>{status}</status>" if status else ""
    return f"<task-notification><task-id>{tid}</task-id>{s}<summary>sum</summary></task-notification>"


def test_notifications_without_status_or_completed_make_no_event(tmp_path):
    rows = [{"type": "user", "timestamp": "2026-12-04T01:10:00Z",
             "message": {"content": _note("b1") + _note("b2", "completed") + _note("b3", "killed")}}]
    out = _scan(tmp_path, rows)
    assert [(e["kind"], e["task"]) for e in out["events"]] == [("bg-killed", "b3")]


def test_owner_messages_shell_lines_and_empty_text(tmp_path):
    rows = [T._owner("2026-12-04T01:10:00Z", "go ahead"),
            T._owner("2026-12-04T01:11:00Z", "   "),
            {"type": "user", "timestamp": "2026-12-04T01:12:00Z",
             "message": {"content": "<bash-input>git status</bash-input>"}},
            {"type": "assistant", "timestamp": "2026-12-04T01:13:00Z",
             "message": {"content": "<bash-input>not the owner</bash-input>"}}]
    out = _scan(tmp_path, rows, owner=True)
    assert out["source"]["owner_messages"] == 1
    assert [(e["kind"], e["detail"]) for e in out["events"]] == [
        ("owner-message", "go ahead"), ("owner-shell", "<bash-input>git status</bash-input>")]
    assert _scan(tmp_path, rows, owner=False)["events"] == []


def test_user_records_without_list_content_or_with_text_blocks_are_not_results(tmp_path):
    rows = [{"type": "user", "timestamp": "2026-12-04T01:10:00Z", "message": {}},
            {"type": "user", "timestamp": "2026-12-04T01:11:00Z",
             "message": {"content": [{"type": "text", "text": "hi"}, "x"]}}]
    assert _scan(tmp_path, rows)["source"]["results"] == 0


def test_a_result_belongs_to_the_first_source_that_sees_it(tmp_path):
    seen = set()
    call = T._asst("2026-12-04T00:30:00Z", "t0", "Bash", {"command": "ls"})     # before the window
    res = T._res("2026-12-04T01:10:00Z", "t0", "Exit code 1\nx", True)
    a = T._write(tmp_path / "a.jsonl", [call, res, res])
    b = T._write(tmp_path / "b.jsonl", [res])
    first = sr.scan_source(a, "a", SINCE, UNTIL, False, (), seen)
    second = sr.scan_source(b, "b", SINCE, UNTIL, False, (), seen)
    assert first["source"]["results"] == 2 and second["source"]["results"] == 0
    assert "t0" in seen


def test_a_bash_pytest_result_is_test_failed_and_another_tool_is_not(tmp_path):
    out = "==== 1 failed, 2 passed in 1.0s ===="
    rows = [T._asst("2026-12-04T01:09:00Z", "t0", "Bash", {"command": "cat notes.md"}),
            T._res("2026-12-04T01:09:01Z", "t0", out),
            T._asst("2026-12-04T01:10:00Z", "t1", "Bash", {"command": "python3 -m pytest -q"}),
            T._res("2026-12-04T01:10:01Z", "t1", out),
            T._asst("2026-12-04T01:11:00Z", "t2", "Read", {"command": "python3 -m pytest -q"}),
            T._res("2026-12-04T01:11:01Z", "t2", out)]
    assert [(e["kind"], e["tool"]) for e in _scan(tmp_path, rows)["events"]] == [("test-failed", "Bash")]


def test_only_a_long_foreground_call_is_a_long_call_and_span_is_set(tmp_path):
    rows = [T._asst("2026-12-04T01:00:00Z", "t1", "Bash", {"command": "ls"}),
            T._res("2026-12-04T01:00:05Z", "t1", "ok"),
            T._asst("2026-12-04T01:01:00Z", "t2", "Bash", {"command": "x", "run_in_background": True}),
            T._res("2026-12-04T01:20:00Z", "t2", "ok"),
            T._asst("2026-12-04T01:21:00Z", "t3", "Bash", {"command": "y", "description": "slow"}),
            T._res("2026-12-04T01:41:00Z", "t3", "ok")]
    src = _scan(tmp_path, rows)["source"]
    assert [(c["seconds"], c["desc"], c["outcome"]) for c in src["long_calls"]] == [(1200, "slow", "ok")]
    assert src["span_min"] == 41.0


# ------------------------------------------------------------------ ledgers, transcripts, discovery
def test_ledger_rows_counts_only_rows_inside_the_window(tmp_path):
    (tmp_path / "tools").mkdir()
    T._write(tmp_path / "tools" / ".cross-model-ledger.jsonl", [
        {"recorded": "2026-12-04T02:00:00+00:00", "family": "openai",
         "findings": [{"severity": "P0", "disposition": "fixed"}, {"severity": "P1"}]},
        {"recorded": "2026-12-04T03:00:00+00:00", "model": "grok", "findings": [{"severity": "P1"}]},
        {"recorded": "2026-12-01T00:00:00+00:00", "family": "openai", "findings": [{"severity": "P0"}]},
        {"recorded": "", "family": "x"}])
    T._write(tmp_path / "tools" / ".suite-ledger.jsonl", [
        {"recorded_at": "2026-12-04T02:00:00+00:00", "verdict": "PASS"},
        {"recorded_at": "2026-12-05T02:00:00+00:00", "verdict": "FAIL"}, {"verdict": "PASS"}])
    assert sr.ledger_rows(tmp_path, SINCE, UNTIL) == {
        "cross_model": {"rows": 2, "by_family": {"openai": 1, "grok": 1},
                        "findings": {"P0": 1, "P1": 2}, "undisposed": {"P1": 2}},
        "suite": {"rows": 1, "by_verdict": {"PASS": 1}}}
    empty = tmp_path / "empty"
    empty.mkdir()
    assert sr.ledger_rows(empty, SINCE, UNTIL) == {
        "cross_model": {"rows": 0, "by_family": {}, "findings": {}, "undisposed": {}},
        "suite": {"rows": 0, "by_verdict": {}}}


def test_transcript_problems_names_one_problem_per_path(tmp_path, monkeypatch):
    monkeypatch.setattr(sr, "TRANSCRIPT_ROOT", tmp_path / "root")
    (tmp_path / "root").mkdir()
    outside = tmp_path / f"{T.UUID}.jsonl"
    outside.write_text("")
    badname = tmp_path / "root" / "org.jsonl"
    badname.write_text("")
    assert sr.transcript_problems([str(outside)]) == [
        f"transcript {outside} is not under {(tmp_path / 'root').resolve()} (a Claude Code session transcript)"]
    assert sr.transcript_problems([str(badname)]) == [
        f"transcript {badname} is not named <session uuid>.jsonl"]


def test_discover_reads_each_path_once_and_agents_and_headless_subagents(tmp_path):
    proj = tmp_path / "proj"
    org = T._write(proj / "org.jsonl", [T._asst("2026-12-04T01:00:00Z", "o1", "Bash", {})])
    adir = tmp_path / "agents"
    T._write(adir / "agent-x1.jsonl", [T._asst("2026-12-04T01:00:00Z", "a1", "Bash", {})])
    head = T._write(proj / "h.jsonl", [{"entrypoint": "sdk-cli"}])
    T._write(proj / "h" / "subagents" / "agent-s1.jsonl", [T._asst("2026-12-04T01:00:00Z", "s1", "Bash", {})])
    found = sr.discover([str(org), str(org)], proj, SINCE, True, agents=[str(adir)], markers=())
    labels = [f[1] for f in found]
    assert labels.count("org") == 1
    assert "agent:agent-x1" in labels
    assert f"session:{head.stem[:8]}" in labels and f"session:{head.stem[:8]}/agent:agent-s1" in labels
    assert len(found) == len({f[0] for f in found})


def _lines(tmp_path, rows):
    p = tmp_path / "h.jsonl"
    p.write_text("".join((r if isinstance(r, str) else json.dumps(r)) + "\n" for r in rows))
    return p


@pytest.mark.parametrize("rows,want", [
    (["garbage", {"entrypoint": "sdk-cli"}], True),
    ([{"type": "x"}, {"type": "derived-from", "sessions": [{"id": "ORG"}]}], True),
    ([{"type": "derived-from", "sessions": [{"id": "other"}, "x"]}, {"entrypoint": "cli"}], False),
    ([{"type": "derived-from", "sessions": [{"id": "other"}]}, {"entrypoint": "sdk-cli"}], True),
    ([{"entrypoint": "cli"}, {"entrypoint": "sdk-cli"}], False),
    ([{"type": "x"}] * 40 + [{"entrypoint": "sdk-cli"}], False),
    ([{"type": "x"}], False),
])
def test_is_headless_of(tmp_path, rows, want):
    assert sr.is_headless_of(_lines(tmp_path, rows), {"ORG"}) is want


def test_is_headless_of_a_missing_file_is_false(tmp_path):
    assert sr.is_headless_of(tmp_path / "gone.jsonl", {"ORG"}) is False


def test_a_notification_seen_by_the_lane_first_stays_the_lanes(tmp_path):
    note = _note("b9", "failed")
    org = T._write(tmp_path / "proj" / "org.jsonl", [
        T._asst("2026-12-04T01:00:00Z", "o1", "Bash", {}),
        {"type": "user", "timestamp": "2026-12-04T02:05:00Z", "message": {"content": note}}])
    T._write(tmp_path / "proj" / "org" / "subagents" / "agent-a1.jsonl", [
        {"type": "user", "timestamp": "2026-12-04T02:00:00Z", "message": {"content": note}}])
    col = sr.collect("1203", SINCE, UNTIL, [str(org)], None, False, markers=())
    assert [(e["kind"], e["source"]) for e in col["events"]] == [("bg-failed", "agent:agent-a1")]


def test_evidence_writes_said_and_a_timeline_with_rows_and_events(tmp_path):
    org = T._org(tmp_path / "p", [
        T._asst("2026-12-04T01:00:00Z", "o1", "Bash", {"command": "ls", "description": "list"}),
        T._res("2026-12-04T01:00:01Z", "o1", "Exit code 1\nx", True),
        {"type": "assistant", "timestamp": "2026-12-04T01:05:00Z",
         "message": {"content": [{"type": "text", "text": "told the owner"}]}}])
    c = sr.evidence("1203", SINCE, UNTIL, [str(org)], [], tmp_path, tmp_path / "ev",
                    with_run_metrics=False)
    assert c["sealed_markers_loaded"] is (sr.load_markers() is not None)
    said = [json.loads(x) for x in (tmp_path / "ev" / "said.jsonl").read_text().splitlines()]
    assert len(said) == 1 and said[0]["ts"].startswith("2026-12-04T01:05")
    tl = (tmp_path / "ev" / "timeline.md").read_text()
    assert "| org | 12-03 17:00 | 12-03 17:05 | 5.0 | 1 | 1 | 0 | 0 | 0 | 0 |" in tl
    assert "- 12-03 17:00 [org] error: " in tl
    assert sr._pst("2026-12-04T01:00:00Z") == "12-03 17:00"


# ------------------------------------------------------------------ claims
def test_extract_claims_takes_mixed_hex_only():
    shas, paths = sr.extract_claims("abc12345 12345678 abcdefab tools/x.py tools/ other/y.py", {"tools"})
    assert shas == {"abc12345"} and paths == {"tools/x.py"}


def test_package_problems_when_the_path_cannot_be_resolved(tmp_path, monkeypatch):
    def boom(self, *a, **k):
        raise OSError("loop")
    monkeypatch.setattr(pathlib.Path, "resolve", boom)
    assert sr.package_problems(Path("x.md"), tmp_path) == ["package x.md cannot be read"]


def test_claims_rows_summary_and_markdown(tmp_path):
    root, _ = T._repo(tmp_path, with_retro=False)
    head = T._git(root, "rev-parse", "HEAD").stdout.strip()
    tree = T._git(root, "rev-parse", "HEAD^{tree}").stdout.strip()
    T._git(root, "checkout", "-qb", "side")
    (root / "tools" / "side.py").write_text("y\n")
    T._git(root, "add", "tools/side.py")
    T._git(root, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "side")
    side = T._git(root, "rev-parse", "HEAD").stdout.strip()
    T._git(root, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "side2", "--allow-empty")
    side2 = T._git(root, "rev-parse", "HEAD").stdout.strip()
    T._git(root, "checkout", "-q", "main")
    pkg = root / "output" / "pkg" / "P.md"
    head, side, side2, tree = (T.short_sha(x) for x in (head, side, side2, tree))
    pkg.write_text(f"{head} {side} {side2} {tree} dead1234 tools/gate.py tools/gone.py\n")
    res = sr.claims("1203", [str(pkg)], root, "main", tmp_path / "c")
    rows = {r["sha"]: (r["object"], r["reachable_from_main"], r["in"]) for r in res["shas"]}
    assert rows == {head: ("commit", True, ["P.md"]), side: ("commit", False, ["P.md"]),
                    side2: ("commit", False, ["P.md"]),
                    tree: ("tree", None, ["P.md"]), "dead1234": ("missing", None, ["P.md"])}
    assert res["summary"] == {"shas": 5, "sha_missing": 1, "commits": 3, "commits_on_ref": 1,
                              "paths": 2, "paths_missing": 1}
    md = (tmp_path / "c" / "claims.md").read_text()
    assert md.startswith("# Swarm 1203 package claims checked") and f"| {side} | commit | False | P.md |" in md


@pytest.mark.parametrize("d,want", [
    ({}, ["claims names no package"]),
    ({"packages": "x"}, ["claims names no package"]),
])
def test_claims_problems_with_no_package(d, want):
    assert sr.claims_problems(d) == want


def test_claims_problems_missing_package_and_no_claims(tmp_path):
    pkg = tmp_path / "p.md"
    pkg.write_text("x")
    gone = tmp_path / "gone.md"
    good = {"packages": [{"path": str(pkg), "sha256": sr._sha256(pkg)}], "summary": {"shas": 1}}
    assert sr.claims_problems(good) == []
    assert sr.claims_problems({**good, "summary": {"paths": 2}}) == []
    assert sr.claims_problems({**good, "summary": {}}) == ["claims found no sha and no path"]
    assert sr.claims_problems({"packages": [{"path": str(gone)}], "summary": {"shas": 1}}) == [
        f"claims package {gone} is missing or empty"]


# ------------------------------------------------------------------ dates and folders
def test_now_and_today_are_the_local_clock(monkeypatch):
    monkeypatch.undo()
    assert sr._now().tzinfo is not None
    assert sr._today() == sr._now().date()


def test_folder_key_of_a_future_mmdd_is_last_year():
    assert sr._folder_key("swarm-1231", date(2026, 1, 5)) == ("2025-12-31", "")
    assert sr._folder_key("swarm-0104", date(2026, 1, 5)) == ("2026-01-04", "")


def test_swarm_folders_finds_every_swarm_folder_spelling_and_skips_the_rest(tmp_path):
    """The folder scan reads names through swarm_events.folder_key (Grok 2586.F1): a suffixed or
    capital swarm folder is found; an overnight folder without brief.md, a non-swarm folder and
    a file are not."""
    out = tmp_path / "output"
    night = out / "Swarm-120526-night"
    kept = out / "overnight-120326"
    for d in (night, kept, out / "overnight-120426", out / "plain"):
        d.mkdir(parents=True)
    (kept / "brief.md").write_text("# brief\n")
    (out / "swarm-120226.txt").write_text("a file")
    assert sr.swarm_folders(tmp_path, date(2026, 12, 7)) == {
        ("2026-12-05", ""): [night], ("2026-12-03", ""): [kept]}


def test_swarm_folders_skips_files_bad_ledger_stems_and_a_missing_output(tmp_path):
    assert sr.swarm_folders(tmp_path, date(2026, 12, 4)) == {}
    (tmp_path / "output").mkdir()
    (tmp_path / "output" / "swarm-120326").write_text("a file, not a folder")
    T._write(tmp_path / sr.LAUNCH_LEDGER, [{"stem": "bad"}, {"stem": "120426"}])
    assert sr.swarm_folders(tmp_path, date(2026, 12, 4)) == {("2026-12-04", ""): []}


def test_record_launch_returns_the_row(tmp_path):
    row = sr.record_launch(tmp_path, "120426", "workflow")
    assert row["stem"] == "120426" and row["via"] == "workflow" and sr.read_launches(tmp_path) == [row]


# ------------------------------------------------------------------ the record
def test_artifact_names_each_defect(tmp_path):
    (tmp_path / "x.json").write_text("not json")
    h = sr._sha256(tmp_path / "x.json")
    assert sr._artifact("Swarm: 1203\n", "Evidence", "evidence", "1203", tmp_path) == (
        ["no 'Evidence: `<path>` sha256:<hex>' line"], None)
    assert sr._artifact("Evidence: x.json\n", "Evidence", "evidence", "1203", tmp_path) == (
        ["Evidence line is not '`<path>` sha256:<64 hex>': x.json"], None)
    assert sr._artifact(f"Evidence: `gone.json` sha256:{h}\n", "Evidence", "evidence", "1203", tmp_path) == (
        ["Evidence file gone.json does not exist"], None)
    assert sr._artifact(f"Evidence: `x.json` sha256:{h}\n", "Evidence", "evidence", "1203", tmp_path) == (
        ["Evidence file x.json is not JSON written by swarm_retro.py"], None)


def _ev(root):
    return json.loads((root / "output" / "ev" / "counts.json").read_text())


def test_evidence_problems_returns_early_and_names_missing_transcripts(tmp_path):
    root, _ = T._repo(tmp_path, with_retro=False)
    d = _ev(root)
    key = ("2026-12-03", "")
    short = {**d, "window": ["2026-12-04T01:00:00+00:00", "2026-12-04T01:10:00+00:00"]}
    assert sr.evidence_problems(short, key) == ["evidence window is under 60 minutes"]
    gone = {**d, "args": {**d["args"], "transcript": [str(tmp_path / "gone.jsonl")]}}
    assert sr.evidence_problems(gone, key) == [
        f"evidence transcript(s) no longer on disk: {[str(tmp_path / 'gone.jsonl')]}"]
    both = {**short, "args": gone["args"]}
    assert sr.evidence_problems(both, key) == ["evidence window is under 60 minutes"]   # no recount after a problem
    assert sr.evidence_problems(gone, key, recount=False) == []
    none = {**d, "args": {**d["args"], "transcript": []}}
    assert sr.evidence_problems(none, key) == ["evidence transcript(s) no longer on disk: none named"]
    edited = {**d, "tool_calls": 900}
    assert sr.evidence_problems(edited, key) == [
        "evidence does not match a recount of its own transcripts and window: {'tool_calls': (900, 1)}"]


def test_rule_ok_each_form(tmp_path):
    (tmp_path / "mem").mkdir()
    (tmp_path / "mem" / "feedback_a.md").write_text("x")
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "g.py").write_text("x")
    (tmp_path / "CLAUDE.md").write_text("x")
    (tmp_path / "README.md").write_text("x")
    mem = tmp_path / "mem"
    assert sr._rule_ok("`feedback_a.md`", tmp_path, mem) == "memory"
    assert sr._rule_ok("feedback_b.md", tmp_path, mem) is None
    assert sr._rule_ok("tools/g.py", tmp_path, mem) == "repo"
    assert sr._rule_ok("CLAUDE.md", tmp_path, mem) == "repo"
    for bad in ("README.md", "/etc/hosts", "tools/../tools/g.py", "tools/", "tools/none.py", "tools"):
        assert sr._rule_ok(bad, tmp_path, mem) is None, bad


def test_where_ok_each_form(tmp_path):
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "g.py").write_text("x")
    (tmp_path / "x.py").write_text("x")
    (tmp_path / "tools" / "Makefile").write_text("x")
    assert sr._where_ok("built in tools/g.py now", tmp_path) is True
    assert sr._where_ok("see tools/Makefile", tmp_path) is True
    assert sr._where_ok("x.py", tmp_path) is True
    assert sr._where_ok("nothing built", tmp_path) is False
    assert sr._where_ok("tools/../x.py", tmp_path) is False
    assert sr._where_ok(f"{tmp_path / 'x.py'}", tmp_path) is False


def test_lesson_refuses_missing_files_events_and_invalid_rows(tmp_path):
    root, _ = T._repo(tmp_path, with_retro=False)
    assert sr._lesson(root, "1201", 1) is None
    import swarm_lessons_write as sw
    assert sw.dispose(root, "1203", 2, "retro-1203-abc123", "drop", "not worth a rule here")["action"] == "disposed"
    f = root / "output" / "lessons-1203" / "lessons.jsonl"
    with f.open("a") as fh:
        fh.write(json.dumps({"swarm": "1203", "lesson": "no schema"}) + "\n")
    assert sr._lesson(root, "1203", 1)["rule"] == "feedback_known_rule.md"
    assert sr._lesson(root, "1203", 3) is None and sr._lesson(root, "1203", 4) is None


def _problems(tmp_path, text):
    root, mem = T._repo(tmp_path, with_retro=False)
    return sr.check_text(text, "1203", root, mem, ("2026-12-03", ""))


def test_check_text_without_swarm_evidence_claims_or_headings(tmp_path):
    probs = _problems(tmp_path, "# Retro\n")
    assert probs[:3] == ["no 'Swarm: 1203' line", "no 'Evidence: `<path>` sha256:<hex>' line",
                         "no 'Claims: `<path>` sha256:<hex>' line"]
    for h in ("Timeline", "Promised vs true", "Failures", "Corrections not built"):
        assert f"missing heading '## {h}'" in probs
    assert probs[-1] == "'## Failures' has no table"


def _with_failures(root, failures: list[str]) -> str:
    text = T.retro_text(root)
    head, _, _ = text.partition("## Failures")
    return head + "## Failures\n\n" + "\n".join(failures) + "\n\n## Corrections not built\nnone\n"


def test_check_text_a_wrong_header_stops_the_rows(tmp_path):
    root, mem = T._repo(tmp_path, with_retro=False)
    text = _with_failures(root, ["| ID | What |", "|---|---|", "| F1 | <x> |"])
    assert sr.check_text(text, "1203", root, mem, ("2026-12-03", "")) == [
        f"'## Failures' header must be | {' | '.join(sr.FAILURE_COLUMNS)} |"]


def test_check_text_a_short_row_is_named_and_skipped(tmp_path):
    root, mem = T._repo(tmp_path, with_retro=False)
    head = ["| " + " | ".join(sr.FAILURE_COLUMNS) + " |", "|" + "---|" * len(sr.FAILURE_COLUMNS)]
    text = _with_failures(root, head + ["| F9 | <x> | 3 |"])
    assert sr.check_text(text, "1203", root, mem, ("2026-12-03", "")) == [
        "failure row has 3 cells, not 9: | F9 | <x> | 3 |"]


def test_check_text_another_swarms_ledger_gives_one_problem(tmp_path):
    root, mem = T._repo(tmp_path, with_retro=False)
    row = T.ROW_OK.replace("lessons-1203/", "lessons-1202/")
    probs = sr.check_text(T.retro_text(root, [row]), "1203", root, mem, ("2026-12-03", ""))
    assert probs == ["F1: lessons-1202 is another swarm's file; cite lessons-1203"]


def test_check_of_an_unknown_swarm_and_by_stem(tmp_path):
    root, mem = T._repo(tmp_path)
    assert sr.check("0101", root, mem) == [f"no swarm 0101 under output/ or in {sr.LAUNCH_LEDGER}"]
    assert sr.check("120326", root, mem) == []


def test_default_memory_dir_is_memory_writes(monkeypatch, tmp_path):
    import memory_write
    monkeypatch.setattr(memory_write, "default_memory_dir", lambda: tmp_path / "live")
    assert sr.default_memory_dir() == tmp_path / "live"


def test_gate_problems_with_no_stem_or_without_the_name_rule(tmp_path):
    root, mem = T._repo(tmp_path)
    now = datetime(2026, 12, 4, 18, 0)
    assert sr.gate_problems(None, root, mem, now, lessons=False) == []
    assert sr.gate_problems("120126", root, mem, now, lessons=False, name_rule=False) == []
    assert sr.gate_problems("bad", root, mem, now, lessons=False, name_rule=False) == []
    assert sr.gate_problems("120126", root, mem, now, lessons=False) == [
        "swarm name carries 2026-12-01; a swarm started now is named with today's date (120426)"]


# ------------------------------------------------------------------ the CLI
def _main(capsys, argv):
    rc = sr.main(argv)
    return rc, json.loads(capsys.readouterr().out)


def test_cli_evidence_takes_every_flag(tmp_path, capsys):
    org = T._org(tmp_path / "proj", [T._asst("2026-12-04T01:00:00Z", "o1", "Bash", {"command": "ls"})])
    wf, ag = tmp_path / "wf", tmp_path / "ag"
    wf.mkdir()
    ag.mkdir()
    out = tmp_path / "ev"
    rc, got = _main(capsys, ["evidence", "--swarm", "1203", "--since", "2026-12-03T17:00:00-08:00",
                             "--until", "2026-12-04T09:00:00-08:00", "--transcript", str(org),
                             "--workflow", str(wf), "--agents", str(ag), "--project-dir", str(tmp_path / "proj"),
                             "--no-discover", "--repo", str(tmp_path), "--out", str(out), "--no-run-metrics"])
    assert rc == 0 and got == {"status": "ok", "out": str(out), "sources": 1, "tool_calls": 1,
                               "events_by_kind": {}}
    c = json.loads((out / "counts.json").read_text())
    assert c["args"]["workflow"] == [str(wf)] and c["args"]["agents"] == [str(ag)]
    assert c["args"]["discover"] is False and c["run_metrics"] is None
    assert c["args"]["project_dir"] == str(tmp_path / "proj")


def test_cli_evidence_error_is_json_and_rc_2(tmp_path, capsys):
    org = T._org(tmp_path / "proj", [T._asst("2026-12-04T01:00:00Z", "o1", "Bash", {})])
    rc, got = _main(capsys, ["evidence", "--swarm", "1203", "--since", "2026-12-04T01:00:00Z",
                             "--until", "2026-12-04T01:00:01Z", "--transcript", str(org),
                             "--out", str(tmp_path / "ev"), "--no-run-metrics"])
    assert rc == 2 and got == {"status": "error", "message": "window is under 60 minutes"}


def test_cli_claims_prints_its_summary(tmp_path, capsys):
    root, _ = T._repo(tmp_path, with_retro=False)
    out = tmp_path / "c"
    rc, got = _main(capsys, ["claims", "--swarm", "1203", "--package",
                             str(root / "output" / "pkg" / "SUMMARY.md"), "--repo", str(root), "--out", str(out)])
    assert rc == 0 and got["status"] == "ok" and got["out"] == str(out)
    assert got["summary"]["shas"] == 1 and got["summary"]["paths"] == 1


def test_cli_check_and_due(tmp_path, capsys):
    root, mem = T._repo(tmp_path)
    assert _main(capsys, ["check", "--swarm", "1203", "--root", str(root), "--memory-dir", str(mem)]) == (
        0, {"status": "ok", "swarm": "1203", "problems": []})
    assert _main(capsys, ["due", "--root", str(root), "--memory-dir", str(mem)]) == (
        0, {"status": "ok", "due": {}})
    (root / "output" / "swarm-120326" / "RETRO.md").unlink()
    assert [r["stem"] for r in sr.read_launches(root)] == ["120326"]   # _repo's launch row: it owes one
    rc, got = _main(capsys, ["check", "--swarm", "1203", "--root", str(root), "--memory-dir", str(mem)])
    assert rc == 1 and got["status"] == "problems" and len(got["problems"]) == 1
    rc, got = _main(capsys, ["due", "--root", str(root), "--memory-dir", str(mem)])
    assert rc == 1 and got["status"] == "due" and list(got["due"]) == ["1203"]


def test_the_script_runs_as_a_command(tmp_path):
    (tmp_path / "output").mkdir()
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "swarm_retro.py"), "due", "--root", str(tmp_path),
                        "--memory-dir", str(tmp_path)], capture_output=True, text=True, timeout=60,
                       env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    assert r.returncode == 0 and json.loads(r.stdout) == {"status": "ok", "due": {}}, r.stderr


def test_imports_as_a_package_member_from_the_repo_root():
    """`import tools.swarm_retro` from the root finds its siblings: the module puts its own folder
    on sys.path (the mutation survivor at the sys.path line)."""
    r = subprocess.run([sys.executable, "-c", "import tools.swarm_retro as m; print(m.LAUNCH_LEDGER)"],
                       cwd=ROOT, capture_output=True, text=True, timeout=60,
                       env={k: v for k, v in os.environ.items() if k != "PYTHONPATH"})
    assert r.returncode == 0 and r.stdout.strip() == "output/swarm-launches.jsonl", r.stderr
