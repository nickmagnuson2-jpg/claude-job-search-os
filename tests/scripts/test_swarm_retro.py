"""tests for tools/swarm_retro.py: evidence parsing, the RETRO.md check, and the launch gate.

The record fixtures are built the way a real retro is: a transcript run through `evidence`, a
package inside a git repo run through `claims`, lesson rows that pass swarm_lessons_write.validate.
A hand-written counts.json is one of the attacks (red team retro-1204 P0 2)."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import swarm_retro as sr  # noqa: E402
import launch_swarm  # noqa: E402

SINCE = sr.to_utc("2026-12-03T17:00:00-08:00")
UNTIL = sr.to_utc("2026-12-04T09:00:00-08:00")
NOW = datetime(2026, 12, 4, 18, 0)          # local, after noon: yesterday's stem is stale
MORNING = datetime(2026, 12, 4, 7, 0)       # before noon: yesterday's stem is still the night


UUID = "0b0e5c2a-1111-4222-8333-444455556666"


@pytest.fixture(autouse=True)
def _transcripts_root(monkeypatch, tmp_path):
    """Org transcripts must sit under TRANSCRIPT_ROOT; the tests' live under tmp_path."""
    monkeypatch.setattr(sr, "TRANSCRIPT_ROOT", tmp_path)


def _org(d: Path, rows):
    """An org transcript as Claude Code writes one: <uuid>.jsonl whose records carry its id."""
    return _write(d / f"{UUID}.jsonl", [{**r, "sessionId": UUID} for r in rows])


@pytest.fixture(autouse=True)
def _clock(monkeypatch):
    """The recount runs only for a window that ended under RECOUNT_DAYS ago: pin the clock."""
    monkeypatch.setattr(sr, "_now", lambda: datetime(2026, 12, 4, 18, 0).astimezone())


def test_the_recount_stops_after_recount_days(tmp_path, monkeypatch):
    root, mem = _repo(tmp_path)
    ev = root / "output" / "ev" / "counts.json"
    d = json.loads(ev.read_text())
    d["tool_calls"] = 900
    ev.write_text(json.dumps(d))
    (root / "output" / "swarm-120326" / "RETRO.md").write_text(retro_text(root, timeline="900 calls"))
    assert sr.check("1203", root, mem)
    monkeypatch.setattr(sr, "_now", lambda: datetime(2027, 1, 30, 12, 0).astimezone())
    assert sr.check("1203", root, mem) == []


def _asst(ts, tid, name, inp, **kw):
    return {"type": "assistant", "timestamp": ts, **kw,
            "message": {"content": [{"type": "tool_use", "id": tid, "name": name, "input": inp}]}}


def _res(ts, tid, text, err=False, **kw):
    return {"type": "user", "timestamp": ts, **kw,
            "message": {"content": [{"type": "tool_result", "tool_use_id": tid,
                                     "content": text, "is_error": err}]}}


def _owner(ts, text):
    return {"type": "user", "timestamp": ts, "origin": {"kind": "human"}, "message": {"content": text}}


def _write(p: Path, rows):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    return p


# ------------------------------------------------------------------ classification
@pytest.mark.parametrize("text,err,want", [
    ("PreToolUse:Bash hook error: [python3 tools/check_x.py]: BLOCKED: no", True, "hook-block:check_x.py"),
    ("PreToolUse:Bash hook error: [command hook 27]: BLOCKED: this edits guard infrastructure (x).",
     True, "hook-block:this-edits-guard-infrastructure"),
    ("PreToolUse:Bash hook error: [command hook 39]: BLOCKED by check_lessons_write: memory", True,
     "hook-block:check_lessons_write"),
    ("Exit code 143\nterminated", True, "killed"),
    ("Exit code 1\nboom", True, "error"),
    ("==== 3 failed, 40 passed in 2.1s ====", False, "test-failed"),     # rc 0 pipeline (P1 3)
    ("==== 1 error in 0.3s ====", False, "test-failed"),
    ('{"status": "error", "message": "x"}', False, "tool-error"),
    ("==== 40 passed in 2.1s ====", False, ""),
    ("all good", False, ""),
])
def test_classify_result(text, err, want):
    assert sr.classify_result(text, err) == want


def test_test_failed_needs_a_pytest_call_and_tool_error_needs_leading_json():
    """A file read that quotes '3 failed ... in 2s' is not a failed run; nor is JSON inside prose."""
    line = "==== 3 failed, 40 passed in 2.1s ===="
    assert sr.classify_result(line, False, "python3 -m pytest -q tests/x.py") == "test-failed"
    assert sr.classify_result(line, False, "cat notes.md") == ""
    assert sr.classify_result("FAILED 3 tests\nExit code 1", False, "python3 -m pytest tests") == "test-failed"
    assert sr.classify_result("we saw 3 failed runs", False) == ""
    assert sr.classify_result('row: {"status": "error"}', False) == ""


# ------------------------------------------------------------------ evidence
def test_scan_source_counts_window_blocks_kills_and_owner(tmp_path):
    rows = [
        _asst("2026-12-04T00:00:00Z", "t0", "Bash", {"command": "ls"}),          # before window
        _res("2026-12-04T00:00:01Z", "t0", "Exit code 1\nx", True),
        _owner("2026-12-04T01:09:00Z", "launch it now"),
        {"type": "user", "timestamp": "2026-12-04T01:09:30Z",
         "message": {"content": "This session is being continued from a previous conversation"}},
        _asst("2026-12-04T01:10:00Z", "t1", "Bash", {"command": "python3 tools/mutation_check.py x",
                                                      "description": "mutate"}),
        _res("2026-12-04T01:25:00Z", "t1", "Exit code 144\n", True),
        _asst("2026-12-04T01:26:00Z", "t2", "Bash", {"command": "echo $X"}),
        _res("2026-12-04T01:26:01Z", "t2",
             "PreToolUse:Bash hook error: [command hook 20]: BLOCKED: zsh word-split mistake (x)", True),
        _asst("2026-12-04T01:27:00Z", "t3", "Bash", {"command": "pytest -q", "run_in_background": True}),
        _res("2026-12-04T01:27:01Z", "t3", "Command running in background with ID: bq1"),
    ]
    note = ("<task-notification>\n<task-id>bq1</task-id>\n<status>failed</status>\n"
            "<summary>Background command failed with exit code 143</summary>\n</task-notification>")
    rows += [{"type": "user", "timestamp": "2026-12-04T01:40:00Z", "message": {"content": note}},
             {"type": "queue-operation", "timestamp": "2026-12-04T01:40:00Z", "content": note}]
    p = _write(tmp_path / "org.jsonl", rows)
    out = sr.scan_source(p, "org", SINCE, UNTIL, True, markers=(), owner=True)
    src, kinds = out["source"], [e["kind"] for e in out["events"]]
    assert src["calls"] == 3                       # t0 was called before the window
    assert kinds.count("bg-failed") == 1           # two copies of one notification, counted once
    assert "killed" in kinds and "hook-block:zsh-word-split-mistake" in kinds
    assert src["owner_messages"] == 1              # run_metrics.is_typed: the summary is not typed
    assert [h["kind"] for h in src["heavy"]] == ["mutation", "suite"]
    assert src["long_calls"] and src["long_calls"][0]["seconds"] == 900


def test_a_call_made_before_the_window_keeps_its_identity(tmp_path):
    """P2: a result inside the window of a call made before it still names its tool and command."""
    p = _write(tmp_path / "org.jsonl", [
        _asst("2026-12-04T00:50:00Z", "t0", "Bash", {"command": "python3 tools/mutation_check.py a",
                                                      "description": "long mutate"}),
        _res("2026-12-04T01:05:00Z", "t0", "Exit code 143\n", True)])
    out = sr.scan_source(p, "org", SINCE, UNTIL, True, markers=())
    ev = out["events"][0]
    assert ev["kind"] == "killed" and ev["tool"] == "Bash" and ev["heavy"] == "mutation"
    assert "long mutate" in ev["detail"] and out["source"]["results"] == 1


def test_an_offset_less_timestamp_does_not_crash(tmp_path):
    """P2: a transcript timestamp with no offset is read as UTC; a garbage one is skipped."""
    p = _write(tmp_path / "org.jsonl", [_asst("2026-12-04T01:10:00", "t1", "Bash", {"command": "ls"}),
                                        _asst("not a time", "t2", "Bash", {"command": "ls"})])
    assert sr.scan_source(p, "org", SINCE, UNTIL, True, markers=())["source"]["calls"] == 1


def test_sidechain_records_in_a_top_level_transcript_are_not_counted_twice(tmp_path):
    """Grok P0: the org transcript carries isSidechain copies of a subagent's calls."""
    call = _asst("2026-12-04T01:10:00Z", "s1", "Bash", {"command": "ls"}, isSidechain=True)
    res = _res("2026-12-04T01:10:01Z", "s1", "Exit code 1\nx", True, isSidechain=True)
    org = _write(tmp_path / "proj" / "org.jsonl", [call, res, _asst("2026-12-04T01:00:00Z", "o1", "Bash", {})])
    _write(tmp_path / "proj" / "org" / "subagents" / "agent-a1.jsonl", [call, res])
    col = sr.collect("1203", SINCE, UNTIL, [str(org)], None, False, markers=())
    assert col["summary"]["tool_calls"] == 2 and col["summary"]["events_by_kind"] == {"error": 1}
    by = {s["label"]: s["calls"] for s in col["sources"]}
    assert by["org"] == 1 and col["events"][0]["source"] != "org"     # the lane owns its call


def test_evidence_reads_headless_sessions_in_the_project_dir(tmp_path):
    """P1 2: sdk-cli review sessions are separate transcripts in the same folder."""
    proj = tmp_path / "proj"
    org = _write(proj / "org.jsonl", [_asst("2026-12-04T01:00:00Z", "o1", "Bash", {"command": "ls"})])
    _write(proj / "headless.jsonl", [
        {"type": "derived-from", "sessions": [{"id": "org"}]},
        _asst("2026-12-04T02:00:00Z", "h1", "Bash", {"command": "ls"}, entrypoint="sdk-cli"),
        _res("2026-12-04T02:00:01Z", "h1", "Exit code 2\nbad flag", True)])
    _write(proj / "personal.jsonl", [       # the owner's own interactive session: not read
        _asst("2026-12-04T02:00:00Z", "p1", "Bash", {"command": "open contract.pdf"}, entrypoint="cli")])
    on = sr.collect("1203", SINCE, UNTIL, [str(org)], proj, True, markers=())
    off = sr.collect("1203", SINCE, UNTIL, [str(org)], proj, False, markers=())
    assert on["summary"]["tool_calls"] == 2 and on["summary"]["sources"] == 2
    assert off["summary"]["tool_calls"] == 1


def test_every_text_field_is_redacted(tmp_path):
    """Fable F6: commands and tool output go through the sealed markers, not only owner text."""
    p = _write(tmp_path / "org.jsonl", [
        _asst("2026-12-04T01:10:00Z", "t1", "Bash", {"command": "cat secret-x"}),
        _res("2026-12-04T01:10:01Z", "t1", "Exit code 1\nsecret-x body", True),
        _owner("2026-12-04T01:11:00Z", "secret"),
        {"type": "assistant", "timestamp": "2026-12-04T01:12:00Z",
         "message": {"content": [{"type": "text", "text": "the reply"}]}}])
    out = sr.scan_source(p, "org", SINCE, UNTIL, True, markers=None, owner=True)
    for e in out["events"]:
        assert e["detail"] == sr._WITHHELD and e.get("result", sr._WITHHELD) == sr._WITHHELD
    assert out["said"][0]["text"] == sr._WITHHELD


def test_evidence_writes_files_and_dedupes_across_sources(tmp_path):
    note = ("<task-notification><task-id>b9</task-id><status>failed</status>"
            "<summary>s</summary></task-notification>")
    org = _org(tmp_path / "p", [
        _asst("2026-12-04T01:00:00Z", "o1", "Bash", {"command": "ls"}),
        {"type": "user", "timestamp": "2026-12-04T02:00:00Z", "message": {"content": note}}])
    wf = tmp_path / "wf_1"
    _write(wf / "journal.jsonl", [{"type": "started", "agentId": "a1", "label": "L1: lane"}])
    _write(wf / "agent-a1.jsonl", [
        _asst("2026-12-04T01:59:00Z", "x", "Bash", {"command": "sleep 1", "run_in_background": True}),
        _res("2026-12-04T01:59:01Z", "x", "running in background with ID: b9"),
        {"type": "user", "timestamp": "2026-12-04T02:00:00Z", "message": {"content": note}}])
    c = sr.evidence("1203", SINCE, UNTIL, [str(org)], [str(wf)], tmp_path, tmp_path / "ev",
                    with_run_metrics=False)
    assert c["events_by_kind"] == {"bg-failed": 1}
    ev = [json.loads(x) for x in (tmp_path / "ev" / "events.jsonl").read_text().splitlines()]
    assert ev[0]["source"].startswith("wf_1:L1")
    assert (tmp_path / "ev" / "timeline.md").read_text().startswith("# Swarm 1203")
    assert c["args"]["transcript"] == [str(org.resolve())]


@pytest.mark.parametrize("since,until,needle", [
    ("2026-12-04T01:00:00Z", "2026-12-04T01:00:01Z", "window is under"),
    ("2026-12-01T00:00:00Z", "2026-12-01T05:00:00Z", "no org transcript record"),
])
def test_evidence_refuses_a_trivial_window_or_no_records(tmp_path, since, until, needle):
    """P0 3: a one-second window or a window with no records is not evidence."""
    org = _org(tmp_path / "p", [_asst("2026-12-04T01:00:00Z", "o1", "Bash", {})])
    with pytest.raises(ValueError, match=needle):
        sr.evidence("1203", sr.to_utc(since), sr.to_utc(until), [str(org)], [], tmp_path,
                    tmp_path / "ev", with_run_metrics=False)


# ------------------------------------------------------------------ the record
def _git(repo, *a):
    return subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True, check=True)


def short_sha(sha: str) -> str:
    """The shortest prefix of 8 or more that holds a letter: swarm_retro.extract_claims skips an
    all-digit token as a number, so a plain [:8] made a test fail for about 1 sha in 50."""
    n = 8
    while sha[:n].isdigit():
        n += 1
    return sha[:n]


def _repo(tmp_path, swarm_dir="swarm-120326", with_retro=True, rows=None, lessons=None, launched=True):
    """A repo with real evidence, real claims, two valid lesson rows of swarm 1203, a rule file,
    and (launched) a gate event for swarm 1203: a swarm owes a retro only once it has launched."""
    root = tmp_path / "repo"
    (root / "output" / swarm_dir).mkdir(parents=True)
    if launched:
        sr.record_launch(root, "120326", "workflow")
    (root / "tools").mkdir()
    (root / "tools" / "gate.py").write_text("x\n")
    _git(root, "init", "-q", "-b", "main")
    _git(root, "add", ".")
    _git(root, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "c")
    sha = short_sha(_git(root, "rev-parse", "HEAD").stdout.strip())
    pkg = root / "output" / "pkg" / "SUMMARY.md"
    pkg.parent.mkdir(parents=True)
    pkg.write_text(f"landed {sha}; see tools/gate.py\n")
    sr.claims("1203", [str(pkg)], root, "main", root / "output" / "ev")
    org = _org(tmp_path / "proj", [
        _asst("2026-12-04T01:00:00Z", "o1", "Bash", {"command": "ls"}),
        _res("2026-12-04T01:00:01Z", "o1", "Exit code 1\nx", True)])
    sr.evidence("1203", SINCE, UNTIL, [str(org)], [], root, root / "output" / "ev",
                with_run_metrics=False)
    les = root / "output" / "lessons-1203" / "lessons.jsonl"
    les.parent.mkdir(parents=True)
    base = {"at": "2026-12-04T09:00:00+00:00", "swarm": "1203", "session": "retro-1203-abc123",
            "kind": "mistake"}
    lessons = lessons if lessons is not None else [
        {**base, "lesson": "a lesson about a known rule", "rule": "feedback_known_rule.md"},
        {**base, "lesson": "a lesson for a rule not written yet", "new_rule": "feedback_new_rule.md"}]
    les.write_text("".join(json.dumps(r) + "\n" for r in lessons))
    mem = tmp_path / "mem"
    mem.mkdir(exist_ok=True)
    (mem / "feedback_known_rule.md").write_text("x")
    if with_retro:
        (root / "output" / swarm_dir / "RETRO.md").write_text(retro_text(root, rows))
    return root, mem


ROW_OK = ("| F1 | a thing broke (events 01:10 org) | 3 of 3 runs | tool-defect | feedback_known_rule.md "
          "| block it | gate | tools/gate.py | lessons-1203/lessons.jsonl:1 |")
ROW_GAP = ("| F2 | x | 1 of 1 | brief-gap | GAP | c | none | REOPEN when it fires a 2nd time -> gate "
           "tools/check_new.py | lessons-1203/lessons.jsonl:2 |")


def retro_text(root, rows=None, timeline="1 tool call in the window", promised=None):
    h = lambda f: hashlib.sha256((root / "output" / "ev" / f).read_bytes()).hexdigest()  # noqa: E731
    rows = rows if rows is not None else [ROW_OK, ROW_GAP]
    promised = promised if promised is not None else [
        "| What was said | Where | What is true | Holds |", "|---|---|---|---|",
        "| landed | SUMMARY.md | it is on main | Yes |"]
    return "\n".join([
        "# Retro", "", "Swarm: 1203", f"Evidence: `output/ev/counts.json` sha256:{h('counts.json')}",
        f"Claims: `output/ev/claims.json` sha256:{h('claims.json')}", "", "## Timeline", timeline, "",
        "## Promised vs true", *promised, "", "## Failures", "",
        "| " + " | ".join(sr.FAILURE_COLUMNS) + " |", "|" + "---|" * len(sr.FAILURE_COLUMNS),
        *rows, "", "## Corrections not built", "none", ""])


def test_a_complete_retro_passes(tmp_path):
    root, mem = _repo(tmp_path)
    assert sr.check("1203", root, mem) == []


@pytest.mark.parametrize("row,needle", [
    (ROW_OK.replace("tool-defect", "vibes"), "root cause"),
    (ROW_OK.replace("feedback_known_rule.md", "feedback_missing.md"), "not one existing memory"),
    (ROW_OK.replace("feedback_known_rule.md", "tools/"), "not one existing memory"),        # a dir
    (ROW_OK.replace("feedback_known_rule.md", "tools"), "not one existing memory"),
    (ROW_OK.replace("tools/gate.py", "nowhere/at_all.py"), "names no existing file"),
    (ROW_GAP.replace("REOPEN when it fires a 2nd time -> gate tools/check_new.py", "later"), "REOPEN"),
    (ROW_GAP.replace("a 2nd time", "again"), "REOPEN"),                                    # no number
    (ROW_OK.replace("| gate |", "| prose |"), "tier"),
    (ROW_OK.replace("lessons-1203/lessons.jsonl:1", "none"), "Ledger"),
    (ROW_OK.replace("lessons.jsonl:1", "lessons.jsonl:7"), "not a valid lesson row"),
    (ROW_OK.replace("lessons-1203/", "lessons-1202/"), "another swarm's file"),
    (ROW_OK.replace("lessons.jsonl:1", "lessons.jsonl:2"), "does not carry rule"),
    (ROW_GAP.replace("lessons.jsonl:2", "lessons.jsonl:1"), "a GAP needs a lesson row with --new-rule"),
    (ROW_OK.replace("3 of 3 runs", "3"), "Count"),
    (ROW_OK.replace("a thing broke", "<what>"), "placeholder"),
])
def test_each_row_defect_is_named(tmp_path, row, needle):
    root, mem = _repo(tmp_path, rows=[row])
    probs = sr.check("1203", root, mem)
    assert any(needle in p for p in probs), probs


def test_one_lesson_row_cannot_back_two_failures(tmp_path):
    root, mem = _repo(tmp_path, rows=[ROW_OK, ROW_OK.replace("F1", "F3")])
    assert any("already cited by F1" in p for p in sr.check("1203", root, mem))


def test_a_swarm_with_nothing_to_correct_can_pass(tmp_path):
    """Grok F7: an honest empty Failures section, with its reason, passes."""
    root, mem = _repo(tmp_path, rows=[])
    assert any("None found" in p for p in sr.check("1203", root, mem))
    text = retro_text(root, rows=[]).replace("## Corrections not built",
                                             "None found: every lane landed and no event was a failure.\n\n"
                                             "## Corrections not built")
    (root / "output" / "swarm-120326" / "RETRO.md").write_text(text)
    assert sr.check("1203", root, mem) == []


@pytest.mark.parametrize("tl,ok", [("Tool calls 2,076, tool results", True), ("2076 calls.", True),
                                   ("12,076 calls", False), ("2,0760", False), ("20760", False)])
def test_carries_count(tl, ok):
    assert sr.carries_count(tl, 2076) is ok


@pytest.mark.parametrize("kw,needle", [
    ({"timeline": ""}, "tool call count"),
    ({"promised": []}, "Promised vs true"),
    ({"promised": ["| a | b | c | d |", "|---|---|---|---|", "| x | y | z | maybe |"]}, "Promised vs true"),
])
def test_empty_timeline_or_promised_fails(tmp_path, kw, needle):
    root, mem = _repo(tmp_path)
    (root / "output" / "swarm-120326" / "RETRO.md").write_text(retro_text(root, **kw))
    assert any(needle in p for p in sr.check("1203", root, mem))


def test_template_has_no_annotation_check_rejects():
    """Grok F5: the template's header lines carry no '(checked: ...)' text that check rejects."""
    tpl = (ROOT / "framework" / "templates" / "swarm-retro.md").read_text()
    assert "(checked:" not in tpl
    for f in ("Swarm:", "Evidence: `", "Claims: `", "## Timeline", "## Promised vs true",
              "## Failures", "## Corrections not built"):
        assert f in tpl, f


def test_hand_written_evidence_is_refused(tmp_path):
    """P0 2 (the coordinator's 728-byte forgery): three keys and a matching hash are not evidence."""
    root, mem = _repo(tmp_path)
    ev = root / "output" / "ev" / "counts.json"
    ev.write_text(json.dumps({"tool": "swarm_retro", "kind": "evidence", "swarm": "1203"}))
    (root / "output" / "swarm-120326" / "RETRO.md").write_text(retro_text(root))
    probs = sr.check("1203", root, mem)
    assert any("no window or args" in p for p in probs), probs


def test_edited_counts_fail_the_recount(tmp_path):
    root, mem = _repo(tmp_path)
    ev = root / "output" / "ev" / "counts.json"
    d = json.loads(ev.read_text())
    d["tool_calls"] = 900
    ev.write_text(json.dumps(d))
    (root / "output" / "swarm-120326" / "RETRO.md").write_text(
        retro_text(root, timeline="900 tool calls"))
    assert any("does not match a recount" in p for p in sr.check("1203", root, mem))


def test_zero_source_or_short_window_evidence_is_refused(tmp_path):
    root, mem = _repo(tmp_path)
    ev = root / "output" / "ev" / "counts.json"
    d = json.loads(ev.read_text())
    d["window"] = ["2026-12-04T01:00:00+00:00", "2026-12-04T01:00:01+00:00"]
    d["org_sources"] = 0
    ev.write_text(json.dumps(d))
    (root / "output" / "swarm-120326" / "RETRO.md").write_text(retro_text(root))
    probs = sr.check("1203", root, mem)
    assert any("window is under" in p for p in probs) and any("no org transcript" in p for p in probs)


def test_evidence_for_another_date_is_refused(tmp_path):
    root, mem = _repo(tmp_path)
    ev = root / "output" / "ev" / "counts.json"
    d = json.loads(ev.read_text())
    d["window"] = ["2026-11-20T01:00:00+00:00", "2026-11-20T05:00:00+00:00"]
    ev.write_text(json.dumps(d))
    (root / "output" / "swarm-120326" / "RETRO.md").write_text(retro_text(root))
    assert any("not within a day" in p for p in sr.check("1203", root, mem))


def test_evidence_hash_mismatch_and_foreign_file_fail(tmp_path):
    root, mem = _repo(tmp_path)
    (root / "output" / "ev" / "counts.json").write_text(json.dumps({"tool": "other"}))
    probs = sr.check("1203", root, mem)
    assert any("does not match its recorded sha256" in p for p in probs)
    (root / "output" / "swarm-120326" / "RETRO.md").write_text(retro_text(root))
    assert any("is not swarm_retro evidence output" in p for p in sr.check("1203", root, mem))


def test_claims_refuses_dev_null_empty_or_outside_packages(tmp_path):
    """P0 3: claims --package /dev/null passed."""
    root, _ = _repo(tmp_path, with_retro=False)
    empty = root / "output" / "empty.md"
    empty.write_text("")
    outside = tmp_path / "outside.md"
    outside.write_text("tools/gate.py")
    nothing = root / "output" / "nothing.md"
    nothing.write_text("no claims here")
    for pkg, needle in (("/dev/null", "not a regular file"), (str(empty), "is empty"),
                        (str(outside), "not inside"), (str(nothing), "nothing to check")):
        with pytest.raises(ValueError, match=needle):
            sr.claims("1203", [pkg], root, "main", tmp_path / "c")


def test_claims_whose_package_changed_fail_check(tmp_path):
    root, mem = _repo(tmp_path)
    (root / "output" / "pkg" / "SUMMARY.md").write_text("rewritten tools/gate.py\n")
    assert any("changed since claims ran" in p for p in sr.check("1203", root, mem))


def test_claims_reads_any_top_level_path(tmp_path):
    """Codex F3: a path under any top-level entry of the repo is a claim, not only six dirs."""
    root, _ = _repo(tmp_path, with_retro=False)
    (root / "coaching").mkdir()
    (root / "coaching" / "a.md").write_text("x")
    pkg = root / "output" / "pkg" / "S2.md"
    pkg.write_text("see coaching/a.md and coaching/gone.md")
    res = sr.claims("1203", [str(pkg)], root, "main", tmp_path / "c")
    assert {r["path"]: r["exists"] for r in res["paths"]} == {"coaching/a.md": True, "coaching/gone.md": False}


# ------------------------------------------------------------------ which swarms are due
def test_old_swarms_and_briefless_overnight_folders_are_exempt(tmp_path):
    root = tmp_path / "repo"
    (root / "output" / "swarm-120226").mkdir(parents=True)     # before RETRO_REQUIRED_FROM
    sr.record_launch(root, "120226", "workflow")                # launched, but too old to owe one
    (root / "output" / "overnight-120426" / "retro").mkdir(parents=True)  # working files, no brief
    assert sr.due(root, tmp_path) == {}
    (root / "output" / "overnight-120426" / "brief.md").write_text("x")
    assert sr.due(root, tmp_path) == {}                         # a brief, never launched: not due yet
    sr.record_launch(root, "120426", "workflow")
    assert list(sr.due(root, tmp_path)) == ["1204"]


@pytest.mark.parametrize("folder,sid,stem", [
    ("swarm-120526-night", "1205", "120526"), ("Swarm-120526", "1205", "120526"),
    ("swarm-1205", "1205", "120526"), ("swarm-120526b", "1205b", "120526b"),
])
def test_suffixed_cased_and_short_swarm_folders_are_due(tmp_path, folder, sid, stem):
    """P0 4: a swarm folder with a suffix, a capital or a 4-digit date is still a swarm."""
    root = tmp_path / "repo"
    (root / "output" / folder).mkdir(parents=True)
    sr.record_launch(root, stem, "workflow")
    assert list(sr.due(root, tmp_path, today=datetime(2026, 12, 6).date())) == [sid]


def test_a_launch_that_left_no_folder_is_due_from_the_ledger(tmp_path):
    """P0 4: the hook records every passing launch; due reads the ledger."""
    root = tmp_path / "repo"
    (root / "output").mkdir(parents=True)
    sr.record_launch(root, "120526", "workflow")
    assert list(sr.due(root, tmp_path)) == ["1205"]


# ------------------------------------------------------------------ the launch gate
def test_gate_refuses_while_an_earlier_retro_is_missing(tmp_path):
    root, mem = _repo(tmp_path, with_retro=False)
    probs = sr.gate_problems("120426", root, mem, NOW, lessons=False)
    assert len(probs) == 1 and "swarm 1203 has no passing retro" in probs[0]
    (root / "output" / "swarm-120326" / "RETRO.md").write_text(retro_text(root))
    assert sr.gate_problems("120426", root, mem, NOW, lessons=False) == []


@pytest.mark.parametrize("stem,needle", [
    ("120326", "carries 2026-12-03"),            # reuse of the swarm that owes the retro
    ("010126", "carries 2026-01-01"),            # an older date
    ("139926", "no valid MMDDYY"),               # an impossible date
    ("1204", "no valid MMDDYY"),
    ("swarm", "no valid MMDDYY"),
])
def test_gate_refuses_a_stale_or_impossible_name_and_excuses_nothing(tmp_path, stem, needle):
    """P0 1: the name's date no longer decides which swarm is excused."""
    root, mem = _repo(tmp_path, with_retro=False)
    probs = sr.gate_problems(stem, root, mem, NOW, lessons=False)
    assert any(needle in p for p in probs), probs
    assert any("swarm 1203 has no passing retro" in p for p in probs), probs


def test_gate_accepts_yesterdays_stem_only_before_noon(tmp_path):
    root, mem = _repo(tmp_path, with_retro=False)
    assert sr.gate_problems("120326", root, mem, MORNING, lessons=False) == []
    assert sr.gate_problems("120326", root, mem, NOW, lessons=False)


def test_gate_case_and_space_are_normalized(tmp_path):
    root, mem = _repo(tmp_path)
    assert sr.gate_problems(" 120426B ", root, mem, NOW, lessons=False) == []


def test_gate_cli_records_only_a_passing_launch(tmp_path, monkeypatch, capsys):
    root, mem = _repo(tmp_path, with_retro=False)
    monkeypatch.setattr(sr, "_now", lambda: NOW.astimezone())
    monkeypatch.setattr(launch_swarm, "lesson_problems", lambda b, r: [])
    args = ["gate", "--stem", "120426", "--record", "--root", str(root), "--memory-dir", str(mem)]
    assert sr.main(args) == 1 and [r["stem"] for r in sr.read_launches(root)] == ["120326"]
    assert json.loads(capsys.readouterr().out)["status"] == "refused"
    (root / "output" / "swarm-120326" / "RETRO.md").write_text(retro_text(root))
    assert sr.main(args) == 0
    assert [r["stem"] for r in sr.read_launches(root)] == ["120326", "120426"]


def test_gate_runs_lesson_problems(tmp_path, monkeypatch):
    root, mem = _repo(tmp_path)
    seen = []
    monkeypatch.setattr(launch_swarm, "lesson_problems", lambda b, r: seen.append(b) or ["95 rows open"])
    assert sr.gate_problems("120426", root, mem, NOW) == ["95 rows open"]
    assert seen[0].parent.name == "swarm-120426"


def test_launch_problems_for_brief_check(tmp_path):
    root, mem = _repo(tmp_path, with_retro=False)
    assert sr.launch_problems(("2026-12-04", ""), root, mem, NOW)
    assert sr.launch_problems(("2026-12-03", ""), root, mem, MORNING) == []   # its own launch
    assert sr.launch_problems(("2026-12-03", ""), root, mem, NOW)             # stale: excuses nothing
    assert sr.launch_problems(None, root, mem, NOW)                            # undated brief
    (root / "output" / "swarm-120326" / "RETRO.md").write_text(retro_text(root))
    assert sr.launch_problems(("2026-12-04", ""), root, mem, NOW) == []


def test_launch_swarm_brief_check_carries_the_retro_problem(tmp_path, monkeypatch):
    root, mem = _repo(tmp_path, with_retro=False)
    monkeypatch.setattr(sr, "default_memory_dir", lambda: mem)
    brief = root / "output" / "overnight-120526" / "brief.md"
    brief.parent.mkdir(parents=True)
    brief.write_text("# brief\n")
    assert any("swarm 1203 has no passing retro" in p for p in launch_swarm.retro_problems(brief, root))
    probs = launch_swarm.brief_check(brief, "org", ledger_root=root)
    assert any("swarm 1203 has no passing retro" in p for p in probs), probs


def test_brief_check_with_a_passing_retro_carries_no_retro_problem(tmp_path, monkeypatch):
    """Grok F9: the passing case through brief_check."""
    root, mem = _repo(tmp_path)
    monkeypatch.setattr(sr, "default_memory_dir", lambda: mem)
    monkeypatch.setattr(sr, "_now", lambda: datetime(2026, 12, 5, 18, 0).astimezone())
    brief = root / "output" / "overnight-120526" / "brief.md"
    brief.parent.mkdir(parents=True)
    brief.write_text("# brief\n")
    assert launch_swarm.retro_problems(brief, root) == []
    assert not any("passing retro" in p for p in launch_swarm.brief_check(brief, "org", ledger_root=root))


# ------------------------------------------------------------------ Codex fix-round findings
@pytest.mark.parametrize("where,name,rows,needle", [
    ("repo", UUID, [{"sessionId": UUID}], "not under"),                  # a JSONL under output/
    ("root", "org", [{"sessionId": "org"}], "not named <session uuid>"),
    ("root", UUID, [{"sessionId": "0b0e5c2a-9999-4222-8333-444455556666"}], "only its own sessionId"),
    ("root", UUID, [{}], "only its own sessionId"),
])
def test_a_forged_org_transcript_is_refused(tmp_path, monkeypatch, where, name, rows, needle):
    """F1 P0: evidence built from a hand-written JSONL recounted as itself."""
    monkeypatch.setattr(sr, "TRANSCRIPT_ROOT", tmp_path / "claude")
    d = (tmp_path / "repo" / "output") if where == "repo" else (tmp_path / "claude" / "proj")
    f = _write(d / f"{name}.jsonl", [{**r, **_asst("2026-12-04T01:00:00Z", "o1", "Bash", {})} for r in rows])
    with pytest.raises(ValueError, match=needle):
        sr.evidence("1203", SINCE, UNTIL, [str(f)], [], tmp_path, tmp_path / "ev", with_run_metrics=False)


def test_check_refuses_evidence_whose_transcript_is_not_a_session(tmp_path, monkeypatch):
    root, mem = _repo(tmp_path)
    assert sr.check("1203", root, mem) == []
    monkeypatch.setattr(sr, "TRANSCRIPT_ROOT", tmp_path / "elsewhere")
    assert any("not under" in p for p in sr.check("1203", root, mem))


def test_discovered_labels_are_redacted(tmp_path):
    """F2: agent descriptions and lane labels go through the sealed markers."""
    org = _org(tmp_path / "p", [_asst("2026-12-04T01:00:00Z", "o1", "Bash", {})])
    sub = org.with_suffix("") / "subagents"
    _write(sub / "agent-a1.jsonl", [_asst("2026-12-04T01:00:00Z", "a", "Bash", {})])
    (sub / "agent-a1.meta.json").write_text(json.dumps({"description": "secret lane"}))
    wf = sub / "workflows" / "wf_1"
    _write(wf / "journal.jsonl", [{"type": "started", "agentId": "b1", "label": "secret label"}])
    _write(wf / "agent-b1.jsonl", [_asst("2026-12-04T01:00:00Z", "b", "Bash", {})])
    labels = [lab for _, lab, _, _ in sr.discover([org], None, SINCE, False, markers=None)]
    assert len(labels) == 3 and not any("secret" in x for x in labels), labels


def test_where_accepts_a_root_level_file(tmp_path):
    """F3: README.md at the repo root is an existing file."""
    (tmp_path / "README.md").write_text("x")
    assert sr._where_ok("README.md", tmp_path) and sr._where_ok("see README.md.", tmp_path)
    assert not sr._where_ok("nowhere.md", tmp_path) and not sr._where_ok("../README.md", tmp_path / "x")


# ------------------------------------------------------------------ Grok fix-round findings
def test_sidechain_copies_count_when_the_subagent_transcript_is_missing(tmp_path):
    """F4: skipping sidechain records outright lost the calls of a subagent with no file."""
    call = _asst("2026-12-04T01:10:00Z", "s1", "Bash", {"command": "ls"}, isSidechain=True)
    org = _write(tmp_path / "proj" / "org.jsonl", [call, _asst("2026-12-04T01:00:00Z", "o1", "Bash", {})])
    col = sr.collect("1203", SINCE, UNTIL, [str(org)], None, False, markers=())
    assert col["summary"]["tool_calls"] == 2


@pytest.mark.parametrize("cell,ok", [("Yes", True), ("No", True), ("Yes, misleading", True),
                                     ("Not tested", True), ("Partly", True), ("None", False),
                                     ("Not really", False), ("Nope", False), ("Yesterday", False)])
def test_promised_verdict_is_a_whole_word(tmp_path, cell, ok):
    """F3: 'None' and 'Not really' started with 'No' and were accepted."""
    root, mem = _repo(tmp_path)
    promised = ["| a | b | c | d |", "|---|---|---|---|", f"| x | y | z | {cell} |"]
    (root / "output" / "swarm-120326" / "RETRO.md").write_text(retro_text(root, promised=promised))
    assert (not any("Promised vs true" in p for p in sr.check("1203", root, mem))) is ok


def _one_section(monkeypatch):
    """launch_swarm.main with one parsed section S1 and no window or cron side effects."""
    sec = launch_swarm.Section(id="S1", title="t", moves="speed", owns=None, log_file="log.md",
                               done_when=None, body="- **Branch:** b-1\n- **Rulings:** Q1\n",
                               workarounds="w")
    monkeypatch.setattr(launch_swarm, "parse_brief", lambda t: type("B", (), {"sections": [sec], "headings": []})())
    monkeypatch.setattr(launch_swarm, "write_org_cron", lambda *a, **k: "cron")
    monkeypatch.setattr(launch_swarm, "open_window", lambda cmd: None)
    monkeypatch.setattr(launch_swarm.time, "sleep", lambda s: None)


def test_launch_swarm_records_a_real_launch_in_the_ledger(tmp_path, monkeypatch):
    """F2: launch_swarm launches reach the ledger due reads, so a renamed folder is still due."""
    brief = tmp_path / "output" / "overnight-120526" / "brief.md"
    brief.parent.mkdir(parents=True)
    brief.write_text("# brief\n")
    monkeypatch.setattr(launch_swarm, "brief_check", lambda *a, **k: [])
    monkeypatch.setattr(launch_swarm, "review_warnings", lambda *a, **k: [])
    _one_section(monkeypatch)
    argv = [str(brief), "--org", "org", "--repo", str(tmp_path)]
    assert launch_swarm.main(argv + ["--dry-run"]) == 0 and sr.read_launches(tmp_path) == []
    assert launch_swarm.main(argv) == 0
    assert [(r["kind"], r["stem"]) for r in sr.read_launches(tmp_path)] == [("launch", "120526")]
    import shutil
    shutil.rmtree(brief.parent)                      # the folder is gone; the swarm is still due
    assert "1205" in sr.due(tmp_path, tmp_path)


def test_gate_records_the_normalized_stem(tmp_path, monkeypatch):
    """Fable fix-round F10: '120426B' was recorded as typed and never read back as due."""
    root, mem = _repo(tmp_path)
    monkeypatch.setattr(sr, "_now", lambda: NOW.astimezone())
    monkeypatch.setattr(launch_swarm, "lesson_problems", lambda b, r: [])
    assert sr.main(["gate", "--stem", " 120426B ", "--record", "--root", str(root), "--memory-dir", str(mem)]) == 0
    assert [r["stem"] for r in sr.read_launches(root)][-1] == "120426b"
    assert "1204b" in sr.due(root, mem)


def test_run_metrics_keeps_the_project_wide_totals(tmp_path, monkeypatch):
    """_run_metrics reads run_metrics.build_report over the org transcript's folder, keeps the
    sessions count, every *_total field of RUN_FIELDS, branches and catcher classes, and labels
    the result project-wide; an error is reported, not raised; no org transcript gives None."""
    import run_metrics as rm
    seen = {}
    full = {k: f"v-{k}" for k in rm.RUN_FIELDS}

    def fake(folder, repo, since, until, orgs, run_id):
        seen.update(folder=folder, since=since, until=until, orgs=orgs, run_id=run_id)
        return full
    monkeypatch.setattr(rm, "build_report", fake)
    org = tmp_path / "proj" / "s.jsonl"
    got = sr._run_metrics([str(org)], tmp_path, SINCE, UNTIL, "1204")
    totals = [k for k in rm.RUN_FIELDS if k.endswith("_total")]
    assert totals and set(got) == {"scope", "sessions_count", "branches",
                                   "candidates_by_catcher_class", *totals}
    assert got["scope"] == "project-wide"
    assert all(got[k] == full[k] for k in got if k != "scope")
    assert seen == {"folder": org.parent, "since": SINCE.isoformat(), "until": UNTIL.isoformat(),
                    "orgs": set(), "run_id": "swarm-1204"}
    assert sr._run_metrics([], tmp_path, SINCE, UNTIL, "1204") is None

    def boom(*a, **k):
        raise RuntimeError("no folder")
    monkeypatch.setattr(rm, "build_report", boom)
    assert sr._run_metrics([str(org)], tmp_path, SINCE, UNTIL, "1204") == {"error": "RuntimeError: no folder"}


# ------------------------------------------------------------------ landing round, ab8e012e reviews
def _claims_doc(**kw):
    d = {"ref": "main", "ref_sha": "a" * 40,
         "shas": [{"sha": "deadbeef", "object": "missing"},
                  {"sha": "abc12345", "object": "commit", "reachable_from_main": False},
                  {"sha": "fed54321", "object": "commit", "reachable_from_main": True}],
         "paths": [{"path": "tools/gone.py", "exists": False}, {"path": "tools/here.py", "exists": True}]}
    d.update(kw)
    return d


def test_a_missing_claim_must_be_named_in_the_retro():
    """Codex ab8e012e F1: a claims run that found a missing sha or path passed check silently.
    Off-ref commits are ordinary (READY tips) and need no mention; the Claims line does not count."""
    text = "Claims: `deadbeef tools/gone.py` sha256:x\n## Failures\n| F1 | ... |\n"
    probs = sr.unnamed_claim_problems(_claims_doc(), text)
    assert probs == ["claims found deadbeef missing; name it in the retro",
                     "claims found tools/gone.py missing; name it in the retro"]
    named = text + "Where the morning package points: deadbeef and tools/gone.py are wrong.\n"
    assert sr.unnamed_claim_problems(_claims_doc(), named) == []
    clean = _claims_doc(shas=[{"sha": "abc12345", "object": "commit", "reachable_from_main": False}],
                        paths=[])
    assert sr.unnamed_claim_problems(clean, "") == []
    assert sr.unnamed_claim_problems(_claims_doc(ref_sha="", shas=[], paths=[]), "") == [
        "claims ref 'main' did not resolve; rerun claims"]
    assert sr.unnamed_claim_problems(_claims_doc(ref=None, ref_sha=None, shas=[], paths=[]), "") == [
        "claims ref 'main' did not resolve; rerun claims"]


def test_check_runs_the_unnamed_claim_rule(tmp_path, monkeypatch):
    root, mem = _repo(tmp_path)
    assert sr.check("1203", root, mem) == []
    monkeypatch.setattr(sr, "unnamed_claim_problems", lambda d, t: ["claims found x missing"])
    assert any(p.endswith("claims found x missing") for p in sr.check("1203", root, mem))


def _linked_worktree(tmp_path):
    """A main checkout with a .git dir and a linked worktree whose .git file points into it."""
    main = tmp_path / "main"
    (main / ".git" / "worktrees" / "wt").mkdir(parents=True)
    wt = tmp_path / "wt"
    wt.mkdir()
    (wt / ".git").write_text(f"gitdir: {main / '.git' / 'worktrees' / 'wt'}\n")
    return main, wt


def test_brief_check_from_a_worktree_reads_the_main_checkouts_output(tmp_path, monkeypatch):
    """Grok ab8e012e F1: a brief in a linked worktree scanned the worktree's output/, saw no swarm
    owing a retro, and passed. The retro scan and the launch ledger use the main checkout."""
    main, wt = _linked_worktree(tmp_path)
    seen = []
    monkeypatch.setattr(sr, "launch_problems", lambda key, root: seen.append(Path(root)) or [])
    brief = wt / "output" / "overnight-120526" / "brief.md"
    brief.parent.mkdir(parents=True)
    brief.write_text("# brief\n")
    assert launch_swarm.retro_problems(brief, wt) == [] and seen == [main]
    monkeypatch.setattr(launch_swarm, "brief_check", lambda *a, **k: [])
    monkeypatch.setattr(launch_swarm, "review_warnings", lambda *a, **k: [])
    _one_section(monkeypatch)
    assert launch_swarm.main([str(brief), "--org", "org", "--repo", str(wt)]) == 0
    assert [r["stem"] for r in sr.read_launches(main)] == ["120526"]
    import swarm_events
    assert (main / swarm_events.EVENTS).is_file() and not (wt / swarm_events.EVENTS).exists()


def test_a_relative_out_lands_in_the_main_checkout(tmp_path, monkeypatch):
    """Grok ab8e012e F1, other half: evidence and claims wrote a relative --out under the cwd (a
    worktree) while check reads the main checkout."""
    main, wt = _linked_worktree(tmp_path)
    monkeypatch.setattr(sr, "REPO_ROOT", wt)
    monkeypatch.chdir(wt)
    got = {}
    monkeypatch.setattr(sr, "claims", lambda swarm, pk, repo, ref, out: got.setdefault("out", out) and {
        "summary": {}})
    assert sr.main(["claims", "--swarm", "1203", "--package", "p.md", "--repo", str(main),
                    "--out", "output/x"]) == 0
    assert got["out"] == main.resolve() / "output" / "x"
    got.clear()
    absolute = tmp_path / "abs"
    sr.main(["claims", "--swarm", "1203", "--package", "p.md", "--repo", str(main), "--out", str(absolute)])
    assert got["out"] == absolute


# ------------------------------------------------------------------ owner messages typed while busy
# Brief output/swarm-121026/brief.md S1: one definition, run_metrics.is_owner_message. The rows
# are test_run_metrics.OWNER_ROWS, so both tools are held to the same table.
from test_run_metrics import OWNER_ROWS, queued_cmd  # noqa: E402

import run_metrics as rm  # noqa: E402


@pytest.mark.parametrize("rid,build,want", OWNER_ROWS, ids=[r[0] for r in OWNER_ROWS])
def test_owner_message_rows_count_in_scan_source(tmp_path, rid, build, want):
    records = build("2026-12-04T01:09:00Z")
    for r in records:
        assert sr.is_owner_message(r) is rm.is_owner_message(r)
    p = _write(tmp_path / "org.jsonl", [_asst("2026-12-04T01:08:00Z", "t1", "Bash", {"command": "ls"})] + records)
    out = sr.scan_source(p, "org", SINCE, UNTIL, True, markers=(), owner=True)
    assert out["source"]["owner_messages"] == want
    assert [e["kind"] for e in out["events"]].count("owner-message") == want


def test_a_queued_owner_message_event_carries_its_prompt_text(tmp_path):
    p = _write(tmp_path / "org.jsonl", [queued_cmd("2026-12-04T01:09:00Z", "placeholder queued note")])
    out = sr.scan_source(p, "org", SINCE, UNTIL, True, markers=(), owner=True)
    assert [e["detail"] for e in out["events"] if e["kind"] == "owner-message"] == ["placeholder queued note"]


def test_a_queued_owner_message_text_is_redacted_without_markers(tmp_path):
    p = _write(tmp_path / "org.jsonl", [queued_cmd("2026-12-04T01:09:00Z", "placeholder queued note")])
    out = sr.scan_source(p, "org", SINCE, UNTIL, True, markers=None, owner=True)
    assert [e["detail"] for e in out["events"]] == [sr._WITHHELD]


def test_a_queued_message_is_not_an_owner_message_outside_the_org_transcript(tmp_path):
    p = _write(tmp_path / "w.jsonl", [queued_cmd("2026-12-04T01:09:00Z", "placeholder queued note")])
    assert sr.scan_source(p, "w", SINCE, UNTIL, True, markers=(), owner=False)["source"]["owner_messages"] == 0


def test_evidence_counts_a_typed_and_a_queued_owner_message_and_names_the_rule(tmp_path):
    org = _org(tmp_path / "p", [
        _asst("2026-12-04T01:00:00Z", "o1", "Bash", {"command": "ls"}),
        _owner("2026-12-04T01:05:00Z", "placeholder typed note"),
        {"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-12-04T01:06:00Z",
         "content": "placeholder queued note"},
        queued_cmd("2026-12-04T01:06:01Z", "placeholder queued note")])
    c = sr.evidence("1203", SINCE, UNTIL, [str(org)], [], tmp_path, tmp_path / "ev", with_run_metrics=False)
    assert c["owner_messages"] == 2
    assert "run_metrics.is_owner_message" in c["how"] and "is_typed" not in c["how"]
    timeline = (tmp_path / "ev" / "timeline.md").read_text()
    assert "Owner messages (run_metrics.is_owner_message, org transcript): 2" in timeline
    assert "is_typed" not in timeline
