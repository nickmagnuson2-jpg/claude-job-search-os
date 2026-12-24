"""The evidence sweep: a script counts, per open item, the failed calls of the tools it names.

RULING Q369 to Q374: learning_ledger.py is extended, a script does all counting, transcripts are
read for counts only, and the sealed directory and the credential files stay out of the counts.
"""
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))

import learning_ledger as ll  # noqa: E402

NOW = datetime(2026, 12, 23, 18, 0, tzinfo=timezone.utc)
SEALED = "example-sealed"
MARKERS = (("sibling", SEALED),)


def _ts(minutes_ago: float) -> str:
    return (NOW - timedelta(minutes=minutes_ago)).isoformat()


def _call(tid, command, ago=60.0, name="Bash"):
    return {"type": "assistant", "timestamp": _ts(ago),
            "message": {"content": [{"type": "tool_use", "id": tid, "name": name,
                                     "input": {"command": command}}]}}


def _result(tid, text="Exit code 1\nboom", ago=58.0, err=True):
    return {"type": "user", "timestamp": _ts(ago),
            "message": {"content": [{"type": "tool_result", "tool_use_id": tid,
                                     "content": text, "is_error": err}]}}


def _write(path: Path, rows) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return path


def _count(project: Path, tools=("widget.py",), days=7, markers=MARKERS):
    return ll.count_failures([project], set(tools), NOW - timedelta(days=days), NOW, markers=markers)


# ---------------------------------------------------------------- counting

def test_a_failed_call_of_a_named_tool_is_a_hit_with_its_time_and_citation(tmp_path):
    f = _write(tmp_path / "a.jsonl", [_call("t1", "python3 tools/widget.py run"), _result("t1")])
    got = _count(tmp_path)
    assert got["tools"]["widget.py"] == {
        "hits": 1, "sessions": 1, "first": _ts(58), "last": _ts(58), "minutes": 2.0,
        "citations": [f"{f}:2"]}
    assert got["scope"]["failed_results"] == 1
    assert got["scope"]["tool_results"] == 1
    assert got["scope"]["files"] == 1


@pytest.mark.parametrize("command,text,err,ago,why", [
    ("python3 tools/widget.py run", "all good", False, 58.0, "the call passed"),
    ("python3 tools/other.py run", "Exit code 1\nboom", True, 58.0, "another tool failed"),
    ("python3 tools/bigwidget.py run", "Exit code 1\nboom", True, 58.0, "a longer name"),
    ("python3 tools/widget.python run", "Exit code 1\nboom", True, 58.0, "a longer suffix"),
    ("ls", "Exit code 1\nwidget.py", True, 58.0, "only the output names the tool"),
    ("grep x tools/widget.py", "Exit code 1\n", True, 58.0, "the command only reads it"),
    ("python3 tools/widget.py run", "Exit code 1\nboom", True, 60 * 24 * 8, "before the window"),
])
def test_what_is_not_a_hit(tmp_path, command, text, err, ago, why):
    _write(tmp_path / "a.jsonl", [_call("t1", command, ago=ago + 2), _result("t1", text, ago, err)])
    assert _count(tmp_path)["tools"]["widget.py"]["hits"] == 0, why


@pytest.mark.parametrize("text", [
    "This command requires approval",
    "Permission to use Bash with command python3 tools/widget.py has been denied.",
    "The user doesn't want to proceed with this tool use. The tool use was rejected.",
    "[Request interrupted by user for tool use]",
    "The auto mode classifier gave no verdict",
    "<tool_use_error>Blocked: sleep</tool_use_error>",
])
def test_a_call_that_never_ran_is_no_failure_and_its_wait_is_no_cost(tmp_path, text):
    _write(tmp_path / "a.jsonl", [_call("t1", "python3 tools/widget.py", ago=500.0), _result("t1", text)])
    got = _count(tmp_path)
    assert (got["tools"]["widget.py"]["hits"], got["tools"]["widget.py"]["minutes"]) == (0, 0.0)
    assert (got["scope"]["tool_results"], got["scope"]["failed_results"]) == (1, 0)


BLOCK = "PreToolUse:Bash hook error: [python3 tools/check_x.py]: BLOCKED: no"


def test_a_block_is_a_hit_of_the_hook_and_not_of_the_command_it_stopped(tmp_path):
    _write(tmp_path / "a.jsonl", [_call("t1", "python3 tools/widget.py"), _result("t1", BLOCK)])
    got = _count(tmp_path, tools=("widget.py", "check_x.py"))["tools"]
    assert (got["check_x.py"]["hits"], got["widget.py"]["hits"]) == (1, 0)


@pytest.mark.parametrize("command", [
    "python3 tools/widget.py", "PYTHONIOENCODING=utf-8 python3 -u tools/widget.py x",
    'cd /x && python3 "tools/widget.py"', "bash widget.py", "python3.12 /a/b/tools/widget.py",
    "python3 -X dev tools/widget.py", "python3 -W ignore tools/widget.py", "tools/widget.py x",
    "timeout 60 python3 tools/widget.py", "bash -c 'python3 tools/widget.py x'",
    'bash -lc "cd /x && python3 tools/widget.py"', "bash -x widget.py", "out=$(python3 tools/widget.py)",
    "echo $(python3 tools/widget.py)", "eval 'python3 tools/widget.py'",
    "for f in a b; do python3 tools/widget.py $f; done", "true | python3 tools/widget.py"])
def test_each_way_to_run_a_tool_is_a_hit(tmp_path, command):
    _write(tmp_path / "a.jsonl", [_call("t1", command), _result("t1")])
    assert _count(tmp_path)["tools"]["widget.py"]["hits"] == 1


@pytest.mark.parametrize("command", [
    'grep -rn "python3 tools/widget.py" docs/', "rg 'bash tools/widget.py' .", "echo python3 tools/widget.py",
    "python3 -c 'import x' tools/widget.py", "python3 -m pytest tools/widget.py", "bash", "bash -c", "eval",
    "bash other.sh tools/widget.py", "python3 other.py tools/widget.py", "X=1"])
def test_a_command_that_names_a_tool_and_does_not_run_it_is_no_hit(tmp_path, command):
    _write(tmp_path / "a.jsonl", [_call("t1", command), _result("t1")])
    got = _count(tmp_path)
    assert (got["tools"]["widget.py"]["hits"], got["scope"]["failed_results"]) == (0, 1)


def test_a_shell_script_is_a_hit_with_and_without_its_shell(tmp_path):
    _write(tmp_path / "a.jsonl", [_call("t1", "bash tools/gadget.sh x"), _result("t1"),
                                  _call("t2", "./tools/gadget.sh x"), _result("t2")])
    assert _count(tmp_path, ("gadget.sh",))["tools"]["gadget.sh"]["hits"] == 2


@pytest.mark.parametrize("deep,hits", [(6, 1), (7, 0)])
def test_a_command_nested_deeper_than_the_limit_is_not_read(tmp_path, deep, hits):
    command = "python3 tools/widget.py"
    for _ in range(deep):
        command = f"echo $({command})"
    _write(tmp_path / "a.jsonl", [_call("t1", command), _result("t1")])
    assert _count(tmp_path)["tools"]["widget.py"]["hits"] == hits


def test_a_result_copied_into_a_second_transcript_counts_once(tmp_path):
    rows = [_call("t1", "python3 tools/widget.py"), _result("t1")]
    _write(tmp_path / "a.jsonl", rows)
    _write(tmp_path / "a" / "subagents" / "b.jsonl", rows)
    _write(tmp_path / "c.jsonl", rows)
    got = _count(tmp_path)
    assert got["tools"]["widget.py"]["hits"] == 1
    assert (got["scope"]["files"], got["scope"]["top_level"]) == (3, 2)


def test_citations_stop_at_three_and_sessions_are_counted_apart(tmp_path):
    for s in ("a", "b"):
        rows = []
        for n in range(3):
            rows += [_call(f"{s}{n}", "python3 tools/widget.py"), _result(f"{s}{n}")]
        _write(tmp_path / f"{s}.jsonl", rows)
    got = _count(tmp_path)["tools"]["widget.py"]
    assert (got["hits"], got["sessions"], len(got["citations"])) == (6, 2, 3)


@pytest.mark.parametrize("bad", [
    '{"tool_use',
    {"type": "user", "timestamp": _ts(59), "note": "tool_use"},
    {**_result("t1"), "timestamp": None},
    {"type": "user", "timestamp": _ts(59), "message": {"content": 'a "tool_use" word'}},
    {"type": "user", "timestamp": _ts(59), "message": {"content": ["tool_use", {"type": "text"}]}},
])
def test_a_record_that_is_no_tool_result_is_passed_over(tmp_path, bad):
    line = bad if isinstance(bad, str) else json.dumps(bad)
    f = _write(tmp_path / "a.jsonl", [_call("t1", "python3 tools/widget.py"), _result("t1")])
    f.write_text(line + "\n" + f.read_text())
    got = _count(tmp_path)
    assert (got["tools"]["widget.py"]["hits"], got["scope"]["tool_results"]) == (1, 1)


def test_a_line_with_no_tool_record_is_never_parsed(tmp_path, monkeypatch):
    """Transcripts are large: only a line that can hold a tool record costs a parse."""
    _write(tmp_path / "a.jsonl", [{"type": "user", "message": {"content": "words"}},
                                  _call("t1", "python3 tools/widget.py"), _result("t1")])
    parsed, real = [], json.loads
    monkeypatch.setattr(ll.json, "loads", lambda raw: parsed.append(raw) or real(raw))
    assert _count(tmp_path)["tools"]["widget.py"]["hits"] == 1
    assert len(parsed) == 2


def test_a_transcript_removed_during_the_sweep_is_passed_over(tmp_path):
    (tmp_path / "a.jsonl").symlink_to(tmp_path / "gone")
    _write(tmp_path / "b.jsonl", [_call("t1", "python3 tools/widget.py"), _result("t1")])
    _write(tmp_path / "b" / "subagents" / "c.jsonl", [_call("t2", "python3 tools/widget.py"), _result("t2")])
    got = _count(tmp_path)
    assert got["tools"]["widget.py"]["hits"] == 2
    assert (got["scope"]["files"], got["scope"]["top_level"]) == (2, 1)


# ---------------------------------------------------------------- Q373: what is never counted

# One row per credential stem of .gitignore, and copies with another ending.
CREDENTIAL_FILES = [".env", ".env.local", ".env-old", "gmail_credentials.json", "gmail_token.json",
                    "calendar_token.json", "calendar_write_token.json", "gmail_credentials 2.json",
                    "gmail_token.json.tmp", "calendar_token 2.json", "calendar_write_token.bak"]


@pytest.mark.parametrize("name", [f"{SEALED}/a.jsonl", f"x/{SEALED}/deep/a.jsonl", ".env.jsonl",
                                  "gmail_credentials.jsonl", "gmail_token.jsonl",
                                  "calendar_token.jsonl", "calendar_write_token.jsonl"])
def test_a_planted_term_in_an_excluded_file_counts_zero(tmp_path, name):
    _write(tmp_path / name, [_call("t1", "python3 tools/widget.py"), _result("t1")])
    got = _count(tmp_path)
    assert got["tools"]["widget.py"]["hits"] == 0
    assert got["scope"]["files"] == 0


def _one_line(*results):
    """The results of parallel calls as Claude Code writes them: several blocks on one line."""
    return {**results[0], "message": {"content": [b for r in results for b in r["message"]["content"]]}}


@pytest.mark.parametrize("command,text,err", [
    (f"cat ../{SEALED}/note.md", "Exit code 1\nboom", True),
    (f"cat ../{SEALED}/note.md", "words", False),
    ("ls ..", f"{SEALED}", False),
    ("cat .env", "words", False),
])
def test_a_failure_on_one_line_with_a_sealed_call_or_result_is_not_counted_or_cited(tmp_path, command, text, err):
    """A citation names the whole line, so the whole line decides (3491.F1)."""
    _write(tmp_path / "a.jsonl", [
        _call("t1", "python3 tools/widget.py"), _call("t2", command),
        _one_line(_result("t1"), _result("t2", text, err=err)),
        _call("t3", "python3 tools/widget.py"), _result("t3")])
    got = _count(tmp_path)
    assert (got["tools"]["widget.py"]["hits"], got["tools"]["widget.py"]["citations"]) == (
        1, [f"{tmp_path / 'a.jsonl'}:5"])
    assert (got["scope"]["failed_results"], got["scope"]["excluded"]) == (1, 1 + err)


def test_two_failures_on_one_clean_line_are_two_hits(tmp_path):
    _write(tmp_path / "a.jsonl", [_call("t1", "python3 tools/widget.py"), _call("t2", "python3 tools/widget.py"),
                                  _one_line(_result("t1"), _result("t2"))])
    got = _count(tmp_path)
    assert (got["tools"]["widget.py"]["hits"], got["scope"]["excluded"]) == (2, 0)


def test_the_copy_of_a_result_outside_its_message_is_checked_too(tmp_path):
    line = {**_result("t1"), "toolUseResult": {"stdout": f"../{SEALED}/note.md"}}
    _write(tmp_path / "a.jsonl", [_call("t1", "python3 tools/widget.py"), line])
    got = _count(tmp_path)
    assert (got["tools"]["widget.py"]["hits"], got["scope"]["excluded"]) == (0, 1)


@pytest.mark.parametrize("extra", [f"../{SEALED}/note.md", "app/.env.local", "x\n.env", "x\r.env",
                                   "x\f.env", "x\\n.env",
                                   *(f"tools/{x}" for x in CREDENTIAL_FILES)])
@pytest.mark.parametrize("where", ["command", "result"])
def test_a_call_or_result_that_touches_an_excluded_path_counts_zero(tmp_path, extra, where):
    command = "python3 tools/widget.py" + (f" {extra}" if where == "command" else "")
    text = "Exit code 1\nboom" + (f" {extra}" if where == "result" else "")
    _write(tmp_path / "a.jsonl", [_call("t1", command), _result("t1", text)])
    got = _count(tmp_path)
    assert got["tools"]["widget.py"]["hits"] == 0
    assert got["scope"]["excluded"] == 1


@pytest.mark.parametrize("word", ["os.environ", "my.environment", ".environment", "venv/bin/python",
                                  "tools/calendar_fetch.py", "tools/gmail_fetch.py"])
def test_a_word_that_only_looks_like_an_env_file_still_counts(tmp_path, word):
    _write(tmp_path / "a.jsonl", [_call("t1", f"python3 tools/widget.py {word}"), _result("t1")])
    assert _count(tmp_path)["tools"]["widget.py"]["hits"] == 1


def test_the_sweep_refuses_when_the_sealed_markers_cannot_be_loaded(tmp_path, monkeypatch):
    import swarm_retro
    monkeypatch.setattr(swarm_retro, "load_markers", lambda: None)
    with pytest.raises(ll.SweepError, match="sealed markers"):
        _count(tmp_path, markers=None)


# ---------------------------------------------------------------- items

def _workstream(root: Path, name: str, items: list) -> Path:
    p = root / "data" / "workstreams" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("# Workstream: x\n\n| Field | Value |\n|---|---|\n| **Status** | OPEN |\n\n"
                 "```json next\n" + json.dumps(items, indent=2) + "\n```\n", encoding="utf-8")
    return p


ITEM = {"date": "2026-12-20", "action": "Fix tools/widget.py and gate.sh, see widget.py again",
        "done_when": "a test for the refusal passes on main"}
PLAIN = {"date": "2026-12-20", "action": "Write the plan for the next batch of work", "done_when": "the plan is written and agreed"}


def test_every_open_item_gets_a_row_and_an_unreadable_file_is_named(tmp_path):
    import workstream_write as ww
    _workstream(tmp_path, "good.md", [ITEM, PLAIN])
    (tmp_path / "data" / "workstreams" / "bad.md").write_text("# no block\n")
    items, unread = ll.sweep_items(tmp_path, [])
    assert [(i["id"], i["tools"]) for i in items] == [
        (ww.item_id(ITEM), ["gate.sh", "widget.py"]), (ww.item_id(PLAIN), [])]
    assert items[0]["source"] == "data/workstreams/good.md"
    assert [u["file"] for u in unread] == ["data/workstreams/bad.md"]


def test_a_due_ledger_record_is_an_item_and_a_record_not_due_is_none(tmp_path):
    rec = {"lane": "friction", "ref": "widget.py:2026-12-01", "what": "refused", "due": True}
    items, _ = ll.sweep_items(tmp_path, [rec, {**rec, "ref": "other.py:2026-12-01", "due": False}])
    assert [(i["source"], i["tools"]) for i in items] == [("friction", ["widget.py"])]
    assert re.fullmatch(r"[0-9a-f]{12}", items[0]["id"])
    assert items[0]["id"] == ll.sweep_id("friction", "widget.py:2026-12-01", "refused")
    assert items[0]["id"] != ll.sweep_id("friction", "widget.py:2026-12-01", "refused again")


# ---------------------------------------------------------------- the file

def _sweep(tmp_path, items=(ITEM, PLAIN), rows=None):
    root, project = tmp_path / "repo", tmp_path / "proj"
    _workstream(root, "good.md", list(items))
    _write(project / "a.jsonl", rows if rows is not None else
           [_call("t1", "python3 tools/widget.py"), _result("t1")])
    return root, ll.write_sweep(root, [project], [], now=NOW, markers=MARKERS)


def test_the_file_holds_hits_denominators_time_and_citations(tmp_path):
    root, path = _sweep(tmp_path)
    assert path.parent == root / ll.SWEEP_DIR_REL
    d = ll.read_sweep(path)
    assert (d["tool"], d["kind"]) == ("learning_ledger", "evidence-sweep")
    row, plain = d["rows"]
    assert (row["hits"], row["hits_of"], row["minutes"]) == (1, 1, 2.0)
    assert row["by_tool"]["widget.py"]["sessions"] == 1
    assert (d["scope"]["files"], d["threshold"]["rows"], d["threshold"]["rows_measured"]) == (1, 2, 1)
    assert len(row["citations"]) == 1
    assert row["read_excerpts"] is False
    # An item that names no tool was not measured: null, never 0.
    assert (plain["hits"], plain["minutes"]) == (None, None)
    assert "names no tool" in plain["note"]


def test_a_second_sweep_never_overwrites_the_first(tmp_path):
    root, first = _sweep(tmp_path)
    before = first.read_bytes()
    second = ll.write_sweep(root, [tmp_path / "proj"], [], now=NOW, markers=MARKERS)
    assert second != first
    assert first.read_bytes() == before


def test_a_sweep_refuses_when_every_name_of_its_second_is_taken(tmp_path):
    root, first = _sweep(tmp_path)
    taken = [first] + [ll.write_sweep(root, [tmp_path / "proj"], [], now=NOW, markers=MARKERS)
                       for _ in range(8)]
    before = {p: p.read_bytes() for p in taken}
    assert len(before) == 9
    with pytest.raises(ll.SweepError, match="run the sweep again"):
        ll.write_sweep(root, [tmp_path / "proj"], [], now=NOW, markers=MARKERS)
    assert {p: p.read_bytes() for p in first.parent.iterdir()} == before


@pytest.mark.parametrize("hits,minutes_each,want", [
    (ll.SWEEP_MIN_HITS - 1, 0.1, False), (ll.SWEEP_MIN_HITS, 0.1, True),
    (1, ll.SWEEP_MIN_MINUTES - 1, False), (1, ll.SWEEP_MIN_MINUTES, True)])
def test_a_model_is_asked_to_read_only_from_the_threshold_on(tmp_path, hits, minutes_each, want):
    rows = []
    for n in range(hits):
        rows += [_call(f"t{n}", "python3 tools/widget.py", ago=100.0),
                 _result(f"t{n}", ago=100.0 - minutes_each)]
    _, path = _sweep(tmp_path, rows=rows)
    d = ll.read_sweep(path)
    assert d["rows"][0]["read_excerpts"] is want
    assert d["threshold"]["rows_over_hits"] == (hits >= ll.SWEEP_MIN_HITS)
    assert d["threshold"]["rows_over_minutes"] == (minutes_each >= ll.SWEEP_MIN_MINUTES)


@pytest.mark.parametrize("text", ["", "[]", "{}", '{"tool": "learning_ledger", "kind": "flow"}',
                                  '{"tool": "other", "kind": "evidence-sweep", "made_at": "2026-12-24T00:00:00+00:00", "rows": []}',
                                  '{"tool": "learning_ledger", "kind": "evidence-sweep"}'])
def test_a_file_that_is_no_sweep_is_refused(tmp_path, text):
    p = tmp_path / "x.json"
    p.write_text(text)
    with pytest.raises(ll.SweepError):
        ll.read_sweep(p)


# ---------------------------------------------------------------- the CLI

def test_the_sweep_command_writes_the_file_and_prints_its_path_and_hash(tmp_path, monkeypatch, capsys):
    import hashlib
    import swarm_retro
    monkeypatch.setattr(swarm_retro, "load_markers", lambda: MARKERS)
    root, project = tmp_path / "repo", tmp_path / "proj"
    _workstream(root, "good.md", [ITEM])
    _write(project / "a.jsonl", [])
    mem = tmp_path / "mem"
    mem.mkdir()
    assert ll.main(["sweep", "--repo-root", str(root), "--memory-dir", str(mem),
                    "--project-dir", str(project)]) == 0
    out = json.loads(capsys.readouterr().out)
    p = Path(out["file"])
    assert out["sha256"] == hashlib.sha256(p.read_bytes()).hexdigest()
    assert out["rows"] == 1
    # Each printed count has its denominator and the way it was obtained beside it.
    assert (out["unread"], out["unread_of"]) == (0, 1)
    assert out["how"] == ll.SWEEP_HOW
    assert all(f"{name}: " in out["how"] or f"{name} and " in out["how"] or f" and {name}: " in out["how"]
               for name in ("rows", "rows_measured", "files", "failed_results", "excluded", "unread"))


def test_by_default_the_sweep_reads_every_transcript_folder_of_the_repo(tmp_path, monkeypatch, capsys):
    """A session in a worktree writes to a folder of its own (review finding 3479.F1). The list of
    folders is ask_capture's; a result copied into two folders counts once."""
    import ask_capture
    import swarm_retro
    monkeypatch.setattr(swarm_retro, "load_markers", lambda: MARKERS)
    root, main, tree = tmp_path / "repo", tmp_path / "p" / "main", tmp_path / "p" / "tree"
    _workstream(root, "good.md", [ITEM])
    now = datetime.now(timezone.utc)
    ago = (now - NOW).total_seconds() / -60 + 5   # _ts counts back from NOW
    first = [_call("t1", "python3 tools/widget.py", ago), _result("t1", ago=ago)]
    _write(main / "a.jsonl", first)
    _write(tree / "b.jsonl", [*first, _call("t2", "python3 tools/widget.py", ago), _result("t2", ago=ago)])
    asked = []
    monkeypatch.setattr(ask_capture, "default_transcript_dirs", lambda r: asked.append(r) or [main, tree])
    assert ll.main(["sweep", "--repo-root", str(root), "--memory-dir", str(tmp_path)]) == 0
    d = ll.read_sweep(Path(json.loads(capsys.readouterr().out)["file"]))
    assert asked == [root.resolve()]
    assert d["project_dirs"] == [str(main), str(tree)]
    assert (d["rows"][0]["hits"], d["scope"]["files"]) == (2, 2)


def test_a_repo_with_no_transcript_folder_is_an_error(tmp_path, monkeypatch, capsys):
    import ask_capture
    import swarm_retro
    monkeypatch.setattr(swarm_retro, "load_markers", lambda: MARKERS)
    root = tmp_path / "repo"
    _workstream(root, "good.md", [ITEM])
    monkeypatch.setattr(ask_capture, "default_transcript_dirs", lambda r: [])
    assert ll.main(["sweep", "--repo-root", str(root), "--memory-dir", str(tmp_path)]) == 1
    assert "no transcript folder" in capsys.readouterr().out
    assert not (root / ll.SWEEP_DIR_REL).exists()


def test_a_missing_project_dir_is_an_error_and_not_a_zero_count(tmp_path, capsys):
    root = tmp_path / "repo"
    _workstream(root, "good.md", [ITEM])
    rc = ll.main(["sweep", "--repo-root", str(root), "--memory-dir", str(tmp_path),
                  "--project-dir", str(tmp_path / "nowhere")])
    assert rc == 1
    assert "nowhere" in capsys.readouterr().out
    assert not (root / ll.SWEEP_DIR_REL).exists()


def test_only_the_sweep_word_starts_a_sweep(monkeypatch):
    monkeypatch.setattr(ll, "sweep_main", lambda argv: pytest.fail("a sweep started"))
    with pytest.raises(SystemExit) as e:
        ll.main(["--help"])
    assert e.value.code == 0
