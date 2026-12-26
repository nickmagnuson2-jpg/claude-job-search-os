"""tools/check_hook_multi.py runs the Bash hooks in one process, with today's verdicts.

The table compares every Bash hook started on its own (the wiring until 2026-12) with one
start of the runner. The other tests start the runner on small hooks written here.
"""
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parents[2]
RUNNER = REPO / "tools" / "check_hook_multi.py"
sys.path.insert(0, str(REPO / "tools"))

import explain_block  # noqa: E402
import friction_surface  # noqa: E402
import heavy_grant  # noqa: E402
import run_metrics  # noqa: E402
import swarm_retro  # noqa: E402
from check_sealed_read import SEALED_HOME  # noqa: E402

SETTINGS = json.loads((REPO / ".claude" / "settings.json").read_text(encoding="utf-8"))
ENTRIES = [h for g in SETTINGS["hooks"]["PreToolUse"]
           if re.fullmatch(g.get("matcher") or ".*", "Bash") for h in g["hooks"]]
HOOKS = [str(REPO / p) for h in ENTRIES
         for p in re.findall(r"tools/check_\w+\.py", h["command"])
         if not p.endswith("/check_hook_multi.py")]


def start(script, *args, payload, cwd=REPO):
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(REPO), PYTHONIOENCODING="utf-8")
    env.pop("GUARD_EDIT_APPROVED", None)
    text = payload if isinstance(payload, str) else json.dumps(payload)
    return subprocess.run([sys.executable, str(script), *map(str, args)], input=text,
                          text=True, capture_output=True, env=env, cwd=cwd, timeout=120)


def bash(command):
    return {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": str(REPO),
            "tool_input": {"command": command, "description": "x"}}


CALLS = {
    "clean": "ls",
    "clean pipe": "git log --oneline -3 | head -2",
    "bare python": "python tools/todo_write.py list",
    "glob rewrite": "rg x --include=*.py tools",
    "guard edit": "echo x > tools/check_bare_python.py",
    "network git": "git push origin main",
    "sealed read": f"cat ../{SEALED_HOME}/notes.md",
    "two blocks": "python tools/x.py; git push origin main",
    "heredoc": "cat > /tmp/x.md <<EOF\n$(date) `ls`\nEOF",
    "file form": 'python3 tools/friction_log.py append x "$(cat -- /tmp/reason.txt)"',
    "handoff": "echo x > output/analysis/a-handoff.md",
}


def assert_same(runner, hooks, payload):
    """The runner answers like one process per hook; returns the hooks that blocked."""
    old = {h: start(h, payload=payload) for h in hooks}
    new = start(runner, *hooks, payload=payload)
    blocks = {h: r.stderr for h, r in old.items() if r.returncode == 2}
    assert new.returncode == (2 if blocks else 0), new.stderr
    if blocks:
        assert new.stderr == "".join(
            f"[tools/{Path(h).name}]: {text}" for h, text in blocks.items())
    else:
        assert new.stdout == "".join(r.stdout for r in old.values())
    return [Path(h).name for h in blocks]


@pytest.mark.parametrize("name", CALLS)
def test_same_verdict_and_text_as_one_process_per_hook(name):
    assert_same(RUNNER, HOOKS, bash(CALLS[name]))


def test_same_verdict_and_text_on_a_bad_draft(tmp_path):
    """The draft hooks read tools/.pending-draft.txt beside them, so they run on a copy."""
    tools = tmp_path / "tools"
    tools.mkdir()
    for path in (REPO / "tools").glob("*.py"):
        shutil.copy(path, tools)
    # The pleasantry check runs for a user who opted in, and blocks near a weekend or holiday.
    (tmp_path / "framework").mkdir()
    (tmp_path / "framework" / "voice-reference.md").write_text(
        "## Voice Gate\n\npleasantry-check: on\n", encoding="utf-8")
    pleasantry = tools / "check_draft_pleasantry.py"
    code = pleasantry.read_text(encoding="utf-8")
    assert code.count("date.today()") == 1
    pleasantry.write_text(code.replace("date.today()", "date(2026, 12, 25)"), encoding="utf-8")
    day = date.today() + timedelta(days=10)
    wrong = (day + timedelta(days=1)).strftime("%A")
    (tools / ".pending-draft.txt").write_text(
        "TO: casey@acme.example\nSUBJECT: Quick note\nATTACH: /tmp/planner.pdf\nBODY:\nHi Casey,\n"
        f"Resume attached. Free {wrong}, {day:%b} {day.day}.\n"
        "Best,\nNick\n", encoding="utf-8")
    hooks = [str(tools / Path(h).name) for h in HOOKS if "check_draft_" in h]
    blockers = assert_same(tools / RUNNER.name, hooks, bash("python3 tools/open_draft.py"))
    assert set(blockers) == {"check_draft_voice.py", "check_draft_pleasantry.py",
                             "check_draft_weekday.py", "check_draft_artifact.py"}


def test_same_verdict_and_text_on_a_heavy_job_without_a_grant(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBSEARCH_LOCK_DIR", str(tmp_path / "locks"))
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    heavy_grant.gate_on(repo, until=datetime.now().astimezone() + timedelta(hours=1), by="org")
    call = {**bash("python3 tools/suite_record.py run --branch b"), "cwd": str(repo)}
    assert assert_same(RUNNER, HOOKS, call) == ["check_heavy_grant.py"]


def test_same_verdict_and_text_on_an_unreadable_review(tmp_path, monkeypatch):
    (tmp_path / "a.json").write_text("{", encoding="utf-8")
    monkeypatch.setenv("EIC_REVIEW_DIR", str(tmp_path))
    call = bash("cp /tmp/post.md output/example/post-published.md")
    assert assert_same(RUNNER, HOOKS, call) == ["check_eic_review.py"]


def test_the_table_holds_blocks_and_a_rewrite():
    """Without this the table could compare only calls that every hook passes."""
    codes = {n: start(RUNNER, *HOOKS, payload=bash(c)) for n, c in CALLS.items()}
    assert sum(r.returncode == 2 for r in codes.values()) >= 7
    assert codes["two blocks"].stderr.count("[tools/check_") == 2
    assert "updatedInput" in codes["glob rewrite"].stdout


@pytest.fixture
def hook(tmp_path):
    def write(name, body):
        path = tmp_path / f"check_{name}.py"
        path.write_text(body, encoding="utf-8")
        return path
    return write


BLOCK = "import sys\nprint('no: {0}', file=sys.stderr)\nsys.exit(2)\n"
BROKEN = {"raises": "raise RuntimeError('boom')\n", "syntax": "def (\n",
          "exits 1": "import sys\nsys.exit('boom')\n"}


@pytest.mark.parametrize("kind", BROKEN)
def test_a_broken_hook_is_reported_and_does_not_block(hook, kind):
    bad = hook("bad", BROKEN[kind])
    r = start(RUNNER, bad, payload=bash("ls"))
    assert r.returncode == 0
    assert "check_bad.py" in json.loads(r.stdout)["systemMessage"]


@pytest.mark.parametrize("kind", BROKEN)
def test_a_broken_hook_does_not_stop_the_others(hook, kind):
    hooks = [hook("one", BLOCK.format("one")), hook("bad", BROKEN[kind]),
             hook("two", BLOCK.format("two"))]
    r = start(RUNNER, *hooks, payload=bash("ls"))
    assert r.returncode == 2
    assert "[tools/check_one.py]: no: one\n" in r.stderr
    assert "[tools/check_two.py]: no: two\n" in r.stderr


def test_a_rewrite_survives_a_broken_hook(hook):
    out = {"hookSpecificOutput": {"updatedInput": {"command": "x"}}}
    r = start(RUNNER, hook("bad", BROKEN["raises"]),
              hook("json", f"print({json.dumps(json.dumps(out))})\n"), payload=bash("ls"))
    answer = json.loads(r.stdout)
    assert answer["hookSpecificOutput"] == out["hookSpecificOutput"]
    assert "check_bad.py" in answer["systemMessage"]


def test_a_missing_hook_file_blocks(hook, tmp_path):
    """Exit 2, as python itself gives for a missing script, so it blocks without "onFailure" too."""
    r = start(RUNNER, hook("ok", ""), tmp_path / "check_gone.py", payload=bash("ls"))
    assert r.returncode == 2
    assert "check_gone.py" in r.stderr


def test_a_cut_off_payload_blocks(hook):
    r = start(RUNNER, hook("ok", ""), payload=bash("x" * (1024 * 1024 + 1)))
    assert r.returncode == 2
    assert "BLOCKED" in r.stderr


def test_each_hook_starts_fresh(hook, tmp_path):
    body = ("import json, sys\nassert __name__ == '__main__' and 'seen' not in globals()\n"
            "seen = json.load(sys.stdin)\n"
            f"open({str(tmp_path / 'log')!r}, 'a').write("
            "json.dumps([sys.argv, __file__, seen]) + '\\n')\n")
    hooks = [str(hook("a", body)), str(hook("b", body))]
    payload = bash("echo \u00e9")
    r = start(RUNNER, *hooks, payload=payload)
    assert (r.returncode, r.stdout) == (0, "")
    seen = [json.loads(x) for x in (tmp_path / "log").read_text().splitlines()]
    assert seen == [[[h], h, payload] for h in hooks]


def test_settings_block_when_the_runner_fails():
    runner = [h for h in ENTRIES if "tools/check_hook_multi.py" in h["command"]]
    assert len(runner) == 1 and len(ENTRIES) == 1
    assert runner[0]["onFailure"] == "block"


def readings(text):
    """What each reader of transcripts takes from one hook error."""
    session = SimpleNamespace(hook_errors=[(0, text)], human=[],
                              received=[], sent=[], session_id="x")
    return {"friction": friction_surface.derive_surface("Bash", "ls", text),
            "explain": (explain_block.parse_block(text) or {}).get("hook"),
            "retro": swarm_retro.classify_result(text, True),
            "metrics": run_metrics.failures(session, {}, set())[0]["catcher"]}


HEADER = "PreToolUse:Bash hook error: [PYTHONIOENCODING=utf-8 python3 {}]: "
PATH = "$CLAUDE_PROJECT_DIR/tools/{}.py"
MULTI = f"PreToolUse:Bash hook error: [{ENTRIES[0]['command']}]: "   # the real, long header


def test_the_readers_book_a_block_on_the_hook_that_blocked():
    new = MULTI + "[tools/check_b.py]: BLOCKED: no\n"
    old = HEADER.format(PATH.format("check_b")) + "BLOCKED: no\n"
    assert readings(new) == readings(old) == {
        "friction": "block:check_b.py", "explain": "check_b",
        "retro": "hook-block:check_b.py", "metrics": "hook:check_b.py"}


def test_the_readers_keep_the_reason_and_not_the_list_of_hooks():
    text = MULTI + "[tools/check_b.py]: BLOCKED: the reason\n"
    session = SimpleNamespace(hook_errors=[(0, text)], human=[], received=[], sent=[], session_id="x")
    kept = "PreToolUse:Bash hook error: [tools/check_b.py]: BLOCKED: the reason"
    assert friction_surface.derive_nature(text) == "[auto] " + kept
    assert run_metrics.failures(session, {}, set())[0]["excerpt"] == kept


def test_an_older_error_that_quotes_the_runner_is_unchanged():
    old = (HEADER.format(PATH.format("check_b"))
           + "BLOCKED: [tools/check_hook_multi.py]: [tools/check_a.py]: x")
    assert friction_surface.drop_runner(old) == old


def test_the_readers_book_a_failure_of_the_runner_on_the_runner():
    text = MULTI + 'failed; blocking because onFailure is "block"\nTraceback'
    assert readings(text) == {
        "friction": "check_hook_multi.py", "explain": "check_hook_multi",
        "retro": "hook-crash:check_hook_multi.py", "metrics": "hook:check_hook_multi.py"}
