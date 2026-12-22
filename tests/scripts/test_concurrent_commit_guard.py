"""The concurrent-session commit guard: a commit may carry only paths this session named.

WHY THIS FILE EXISTS
--------------------
More than one Claude Code session works in this tree at once. A broad stage
(`git add -A`, `git add .`, `git commit -a`) or a plain `git commit` over an index
another session already staged into puts that session's uncommitted work in a commit
whose message does not describe it. On a PUBLIC repo that work has carried a PII leak.

The guard runs from the tracked pre-commit hook. It reads the committing session's own
transcript and refuses a commit whose staged set holds a path no tool call of that
session ever named.

Every test builds a throwaway git repo and a throwaway transcript directory. Nothing
here reads the real repo's index or a real transcript.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from tools import concurrent_commit_guard as g  # noqa: E402

GUARD = REPO_ROOT / "tools" / "concurrent_commit_guard.py"
HOOK = REPO_ROOT / "tools" / "hooks" / "pre-commit"
SID = "00000000-aaaa-bbbb-cccc-000000000001"


# --------------------------------------------------------------------------- fixtures

def _git(repo, *args, env=None, check=True):
    e = {k: v for k, v in os.environ.items()
         if not k.startswith("GIT_") and k not in (g.SESSION_ENV, g.WAIVE_ENV)}
    e.update({"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
              "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"})
    e.update(env or {})
    r = subprocess.run(["git", *args], cwd=repo, env=e, capture_output=True, text=True)
    if check:
        assert r.returncode == 0, r.stderr
    return r


@pytest.fixture
def repo(tmp_path):
    """A repo with one commit and the tracked pre-commit hook installed in ITS hooks dir."""
    root = tmp_path / "repo"
    (root / "tools" / "hooks").mkdir(parents=True)
    _git(root, "init", "-q", "-b", "main")
    (root / "tools" / "concurrent_commit_guard.py").write_bytes(GUARD.read_bytes())
    (root / "tools" / "shell_tokens.py").write_bytes(
        (REPO_ROOT / "tools" / "shell_tokens.py").read_bytes())
    (root / "seed.txt").write_text("seed\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "seed", "--no-verify")
    hook = root / ".git" / "hooks" / "pre-commit"
    hook.write_bytes(HOOK.read_bytes())
    hook.chmod(0o755)
    return root


@pytest.fixture
def cfg(tmp_path):
    """A stand-in for the Claude config dir, holding one session's transcripts."""
    d = tmp_path / "cfg"
    (d / "projects" / "-placeholder-project" / SID / "subagents").mkdir(parents=True)
    return d


def _record(name, inp):
    return json.dumps({"type": "assistant", "sessionId": SID, "message": {
        "role": "assistant",
        "content": [{"type": "tool_use", "name": name, "input": inp}]}})


def _main_transcript(cfg):
    return cfg / "projects" / "-placeholder-project" / f"{SID}.jsonl"


def _write_main(cfg, *records):
    _main_transcript(cfg).write_text("\n".join(records) + "\n")


def _env(cfg, **extra):
    return {"CLAUDE_CONFIG_DIR": str(cfg), g.SESSION_ENV: SID, **extra}


def _committed(repo):
    out = _git(repo, "show", "--name-only", "--format=", "HEAD").stdout
    return sorted(x for x in out.splitlines() if x)


# ------------------------------------------------------- the failure the rule records

def test_broad_add_sweeping_another_sessions_file_is_refused(repo, cfg):
    """`git add -A` names no path, so the other session's file has no attribution."""
    (repo / "mine.py").write_text("x = 1\n")
    (repo / "theirs.py").write_text("y = 2\n")
    _write_main(cfg,
                _record("Write", {"file_path": str(repo / "mine.py"), "content": "x = 1\n"}),
                _record("Bash", {"command": "git add -A && git commit -m 'add mine'"}))
    _git(repo, "add", "-A")
    r = _git(repo, "commit", "-m", "add mine", env=_env(cfg), check=False)
    assert r.returncode != 0
    assert "theirs.py" in r.stderr
    assert "mine.py" not in r.stderr.replace("theirs.py", "")
    assert g.WAIVE_ENV in r.stderr, "the refusal must print the exact override"
    assert _committed(repo) == ["seed.txt", "tools/concurrent_commit_guard.py",
                                "tools/shell_tokens.py"]


def test_plain_commit_over_an_index_someone_else_staged_is_refused(repo, cfg):
    """Fire 6: a path-scoped `git add` followed by a plain `git commit` ships the
    whole index, including what another session staged before this one started."""
    (repo / "theirs.py").write_text("y = 2\n")
    _git(repo, "add", "theirs.py")                      # the other session
    (repo / "mine.py").write_text("x = 1\n")
    _write_main(cfg,
                _record("Edit", {"file_path": str(repo / "mine.py"),
                                 "old_string": "", "new_string": "x = 1\n"}),
                _record("Bash", {"command": "git add mine.py && git commit -m m"}))
    _git(repo, "add", "mine.py")
    r = _git(repo, "commit", "-m", "m", env=_env(cfg), check=False)
    assert r.returncode != 0
    assert "theirs.py" in r.stderr


# ------------------------------------------------------------------------- restraint

def test_explicit_pathspec_commit_passes_and_leaves_the_other_work_staged(repo, cfg):
    """The technique the rule prescribes. It must pass untouched, and the other
    session's staged file must not be in the commit."""
    (repo / "theirs.py").write_text("y = 2\n")
    _git(repo, "add", "theirs.py")
    (repo / "mine.py").write_text("x = 1\n")
    _git(repo, "add", "mine.py")
    _write_main(cfg, _record("Bash", {"command": "git commit -m 'mine' -- mine.py"}))
    r = _git(repo, "commit", "-m", "mine", "--", "mine.py", env=_env(cfg), check=False)
    assert r.returncode == 0, r.stderr
    assert _committed(repo) == ["mine.py"]
    assert "theirs.py" in _git(repo, "diff", "--cached", "--name-only").stdout


def test_ordinary_single_session_commit_of_edited_files_passes(repo, cfg):
    (repo / "docs").mkdir()
    (repo / "docs" / "note one.md").write_text("a\n")
    (repo / "mine.py").write_text("x = 1\n")
    _write_main(cfg,
                _record("Write", {"file_path": str(repo / "docs" / "note one.md"),
                                  "content": "a\n"}),
                _record("Write", {"file_path": "mine.py", "content": "x = 1\n"}))
    _git(repo, "add", "-A")
    r = _git(repo, "commit", "-m", "both mine", env=_env(cfg), check=False)
    assert r.returncode == 0, r.stderr
    assert _committed(repo) == ["docs/note one.md", "mine.py"]


def test_a_subagents_edit_counts_as_the_sessions_own(repo, cfg):
    """A session delegates edits; the parent commits them. Same session, same work."""
    (repo / "built.py").write_text("z = 3\n")
    _write_main(cfg, _record("Bash", {"command": "git add -A && git commit -m built"}))
    sub = _main_transcript(cfg).parent / SID / "subagents" / "agent-placeholder.jsonl"
    sub.write_text(_record("Write", {"file_path": str(repo / "built.py"),
                                     "content": "z = 3\n"}) + "\n")
    _git(repo, "add", "-A")
    r = _git(repo, "commit", "-m", "built", env=_env(cfg), check=False)
    assert r.returncode == 0, r.stderr


def test_commit_outside_any_claude_session_is_not_judged(repo, cfg):
    """No session id means a person at a terminal. There is no transcript to compare
    against, and the guard does not guess."""
    (repo / "by_hand.py").write_text("h = 1\n")
    _git(repo, "add", "-A")
    r = _git(repo, "commit", "-m", "by hand", env={"CLAUDE_CONFIG_DIR": str(cfg)},
             check=False)
    assert r.returncode == 0, r.stderr


# -------------------------------------------------------------------------- override

def test_waiver_with_a_reason_passes_and_is_recorded(repo, cfg):
    (repo / "theirs.py").write_text("y = 2\n")
    _write_main(cfg, _record("Bash", {"command": "git add -A"}))
    _git(repo, "add", "-A")
    r = _git(repo, "commit", "-m", "theirs, on purpose",
             env=_env(cfg, **{g.WAIVE_ENV: "peer asked me to land it"}), check=False)
    assert r.returncode == 0, r.stderr
    log = repo / ".git" / g.WAIVER_LOG
    rows = [json.loads(x) for x in log.read_text().splitlines()]
    assert rows[-1]["reason"] == "peer asked me to land it"
    assert rows[-1]["paths"] == ["theirs.py"]


def test_blank_waiver_is_not_a_waiver(repo, cfg):
    (repo / "theirs.py").write_text("y = 2\n")
    _write_main(cfg, _record("Bash", {"command": "git add -A"}))
    _git(repo, "add", "-A")
    r = _git(repo, "commit", "-m", "m", env=_env(cfg, **{g.WAIVE_ENV: "   "}),
             check=False)
    assert r.returncode != 0


# ------------------------------------------------------------- attribution, unit level

def test_reading_a_file_does_not_make_it_yours(tmp_path, cfg):
    _write_main(cfg, _record("Read", {"file_path": str(tmp_path / "theirs.py")}),
                _record("Grep", {"pattern": "y", "path": "theirs.py"}))
    named = g.session_claims(g.transcript_files(cfg, SID))
    assert g.unattributed(["theirs.py"], named, tmp_path) == ["theirs.py"]


def test_a_longer_or_differently_rooted_path_does_not_attribute(tmp_path, cfg):
    """`tools/a.py.bak` and `other/tools/a.py` are not `tools/a.py`."""
    _write_main(cfg, _record("Bash", {"command": "cp tools/a.py.bak /x/other/tools/a.py"}),
                _record("Write", {"file_path": "/elsewhere/tools/a.py", "content": ""}))
    named = g.session_claims(g.transcript_files(cfg, SID))
    assert g.unattributed(["tools/a.py"], named, tmp_path) == ["tools/a.py"]


def test_absolute_and_relative_spellings_in_a_command_both_attribute(tmp_path, cfg):
    _write_main(cfg, _record("Bash", {"command": f"printf x > '{tmp_path}/a b.md'; "
                                                 "git rm -q tools/old.py"}))
    named = g.session_claims(g.transcript_files(cfg, SID))
    assert g.unattributed(["a b.md", "tools/old.py"], named, tmp_path) == []


def test_malformed_transcript_lines_are_skipped_not_fatal(tmp_path, cfg):
    _main_transcript(cfg).write_text(
        '{"type":"assistant","message":{"content":[{"type":"tool_use"\n'
        + _record("Write", {"file_path": "ok.py", "content": ""}) + "\n\n")
    named = g.session_claims(g.transcript_files(cfg, SID))
    assert g.unattributed(["ok.py"], named, tmp_path) == []


# ------------------------------------------------- which transcripts belong to a session

def test_only_the_named_sessions_transcripts_are_read(cfg):
    """Another session's transcript in the same project is that session's evidence."""
    other = "00000000-aaaa-bbbb-cccc-000000000002"
    proj = _main_transcript(cfg).parent
    _write_main(cfg, _record("Write", {"file_path": "mine.py", "content": ""}))
    sub = proj / SID / "subagents" / "agent-placeholder.jsonl"
    sub.write_text("")
    (proj / f"{other}.jsonl").write_text("")
    (proj / "notes.txt").write_text("")
    assert g.transcript_files(cfg, SID) == [_main_transcript(cfg), sub]


def test_a_session_with_only_agent_transcripts_or_only_a_main_one(cfg):
    proj = _main_transcript(cfg).parent
    sub = proj / SID / "subagents" / "agent-placeholder.jsonl"
    sub.write_text("")
    assert g.transcript_files(cfg, SID) == [sub]
    sub.unlink()
    (proj / SID / "subagents").rmdir()
    (proj / SID).rmdir()
    _write_main(cfg)
    assert g.transcript_files(cfg, SID) == [_main_transcript(cfg)]


def test_no_session_id_or_no_projects_directory_yields_no_transcripts(tmp_path, cfg):
    """An empty id must not match every transcript in the project directory."""
    _write_main(cfg, _record("Write", {"file_path": "mine.py", "content": ""}))
    assert g.transcript_files(cfg, "") == []
    assert g.transcript_files(tmp_path / "no-such-config", SID) == []


# --------------------------------------------------- what counts as naming a path

def test_an_unreadable_transcript_does_not_hide_the_readable_ones(tmp_path, cfg):
    _write_main(cfg, _record("Write", {"file_path": "ok.py", "content": ""}))
    gone = tmp_path / "deleted-since-listing.jsonl"
    named = g.session_claims([gone, _main_transcript(cfg), gone])
    assert g.unattributed(["ok.py", "theirs.py"], named, tmp_path) == ["theirs.py"]


def test_records_of_an_unexpected_shape_are_skipped_not_fatal(tmp_path, cfg):
    """Each line mentions "tool_use" and none of them is a well-formed tool call."""
    lines = [
        json.dumps(["tool_use"]),
        json.dumps({"tool_use": 1, "message": None}),
        json.dumps({"tool_use": 1, "message": {"content": None}}),
        json.dumps({"tool_use": 1, "message": {"content": 7}}),
        json.dumps({"message": {"content": ["tool_use", 7, None]}}),
        json.dumps({"message": {"content": [{"type": "tool_use", "name": "Write"}]}}),
        json.dumps({"message": {"content": [
            {"type": "tool_use", "name": "Write", "input": "theirs.py"}]}}),
        _record("Write", {"file_path": "ok.py", "content": ""}),
    ]
    _main_transcript(cfg).write_text("\n".join(lines) + "\n")
    named = g.session_claims(g.transcript_files(cfg, SID))
    assert g.unattributed(["ok.py", "theirs.py"], named, tmp_path) == ["theirs.py"]


def test_a_tool_result_that_quotes_a_write_call_does_not_attribute(tmp_path, cfg):
    """Only a tool_use block is a call this session made. A block of another type
    carrying the same fields (a quoted call inside a tool result) names nothing."""
    quoted = json.dumps({"tool_use": 1, "message": {"content": [
        {"type": "tool_result", "name": "Write", "input": {"file_path": "theirs.py"}},
        {"type": "text", "name": "Bash", "input": {"command": "git add theirs.py"}}]}})
    _main_transcript(cfg).write_text(quoted + "\n")
    named = g.session_claims(g.transcript_files(cfg, SID))
    assert g.unattributed(["theirs.py"], named, tmp_path) == ["theirs.py"]


def test_only_bash_commands_attribute_not_other_tools_with_a_command_field(tmp_path, cfg):
    _write_main(cfg,
                _record("mcp__placeholder__run", {"command": "cat theirs.py"}),
                _record("Bash", {"command": "git add mine.py"}))
    named = g.session_claims(g.transcript_files(cfg, SID))
    assert g.unattributed(["mine.py", "theirs.py"], named, tmp_path) == ["theirs.py"]


def test_empty_and_non_string_paths_and_commands_are_ignored(tmp_path, cfg):
    _write_main(cfg,
                _record("Write", {"file_path": "", "content": ""}),
                _record("Write", {"file_path": 7, "content": ""}),
                _record("Edit", {"file_path": None}),
                _record("Bash", {"command": None}),
                _record("Bash", {"command": ""}),
                _record("Bash", {"command": 7}),
                _record("NotebookEdit", {"notebook_path": "nb.ipynb"}),
                _record("Bash", {"command": "git add mine.py"}))
    named = g.session_claims(g.transcript_files(cfg, SID))
    assert named.edited == {"nb.ipynb"}
    assert named.commands == ["git add mine.py"]
    assert g.unattributed(["mine.py", "nb.ipynb", "theirs.py"], named, tmp_path) \
        == ["theirs.py"]


def test_an_edit_in_a_sibling_checkout_does_not_attribute_the_same_name_here(tmp_path):
    """`/x/rep0/a.py` and `/x/repo2/a.py` are not this repo's `a.py`. The first has a
    root of the same length, the second has this root as a prefix of its own."""
    root = Path(os.path.realpath(tmp_path)) / "repo"
    for other in ("rep0", "repo2"):
        claims = g.Claims(edited={str(root.parent / other / "a.py")})
        assert g.unattributed(["a.py"], claims, root) == ["a.py"], other
    assert g.unattributed(["a.py"], g.Claims(edited={str(root / "a.py")}), root) == []


# ------------------------------------------------ no transcript: the narrower guard

def test_no_transcript_and_a_live_peer_session_refuses(tmp_path):
    v = g.decide(["a.py"], session_id=SID, transcripts=[], peers=[4242], root=tmp_path)
    assert v.blocked and v.paths == ["a.py"]


def test_no_transcript_and_no_peer_session_passes(tmp_path):
    v = g.decide(["a.py"], session_id=SID, transcripts=[], peers=[], root=tmp_path)
    assert not v.blocked


def test_peer_detection_excludes_this_sessions_own_process_chain(tmp_path):
    """Rows are (pid, ppid, command name, cwd). 10 is this session; 11 is its shell."""
    rows = [(10, 1, "claude", str(tmp_path)),
            (11, 10, "zsh", str(tmp_path)),
            (12, 11, "claude", str(tmp_path)),          # spawned by this session
            (20, 1, "claude", str(tmp_path / "sub")),   # a peer, in a subdirectory
            (30, 1, "claude", "/somewhere/else"),       # a session in another project
            (40, 1, "vim", str(tmp_path))]
    assert g.peer_sessions(rows, own_pid=11, root=tmp_path) == [20]


def test_peer_detection_excludes_everything_this_session_spawned(tmp_path):
    """14 is a `claude -p` started from a different shell of this same session. It is
    under the session process (10) and not under the committing shell (11)."""
    here = str(tmp_path)
    rows = [(10, 1, "claude", here),
            (11, 10, "zsh", here),          # the shell running the commit
            (13, 10, "zsh", here),          # another shell of the same session
            (14, 13, "claude", here),
            (20, 1, "/usr/local/bin/claude", here)]
    assert g.peer_sessions(rows, own_pid=11, root=tmp_path) == [20]


def test_peer_detection_excludes_an_outer_session_that_launched_this_one(tmp_path):
    here = str(tmp_path)
    rows = [(5, 1, "claude", here),         # outer session
            (6, 5, "zsh", here),
            (10, 6, "claude", here),        # this session, started by the outer one
            (11, 10, "zsh", here),
            (20, 1, "claude", here)]
    assert g.peer_sessions(rows, own_pid=11, root=tmp_path) == [20]


def test_peer_detection_ends_on_a_process_table_that_loops(tmp_path):
    """macOS lists pid 0 as its own parent, so every ancestry walk reaches a loop."""
    here = str(tmp_path)
    rows = [(0, 0, "kernel_task", ""),
            (1, 0, "launchd", ""),
            (10, 1, "claude", here),
            (11, 10, "zsh", here),
            (20, 1, "claude", here),
            (21, 20, "claude", here)]       # spawned by the peer: also not ours
    assert g.peer_sessions(rows, own_pid=11, root=tmp_path) == [20, 21]


def test_a_commit_from_outside_any_claude_process_tree_sees_every_session_as_a_peer(
        tmp_path):
    rows = [(0, 0, "kernel_task", ""), (1, 0, "launchd", ""),
            (11, 1, "zsh", str(tmp_path)), (20, 1, "claude.exe", str(tmp_path))]
    assert g.peer_sessions(rows, own_pid=11, root=tmp_path) == [20]


class _FakeProcesses:
    """Stands in for subprocess.run inside the guard: canned `ps` and `lsof` output."""

    def __init__(self, ps_out, cwds, ps_error=None, lsof_error_for=()):
        self.ps_out, self.cwds = ps_out, cwds
        self.ps_error, self.lsof_error_for = ps_error, set(lsof_error_for)
        self.lsof_pids = []

    def __call__(self, cmd, **_kw):
        if cmd[0] == "ps":
            if self.ps_error:
                raise self.ps_error
            return subprocess.CompletedProcess(cmd, 0, stdout=self.ps_out, stderr="")
        assert cmd[0] == "lsof", cmd
        pid = int(cmd[cmd.index("-p") + 1])
        self.lsof_pids.append(pid)
        if pid in self.lsof_error_for:
            raise subprocess.TimeoutExpired(cmd, 10)
        out = f"p{pid}\nfcwd\nn{self.cwds[pid]}\n" if pid in self.cwds else ""
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")


def test_process_table_is_parsed_and_only_claude_rows_get_a_working_directory(
        monkeypatch):
    ps_out = ("    1     0 /sbin/launchd\n"
              "   10     1 claude\n"
              "   11    10 /bin/zsh\n"
              "   20     1 /Applications/Acme Tools/claude\n"
              "   30     1 claude\n"
              "   31     1 claude\n"
              "garbage line\n"
              "  PID  PPID COMM\n"
              "   40 notanumber vim\n"
              "   41     1\n"
              "\n")
    fake = _FakeProcesses(ps_out, {10: "/work/acme", 11: "/work/acme",
                                   20: "/work/acme/sub dir", 1: "/"},
                          lsof_error_for=[31])
    monkeypatch.setattr(g.subprocess, "run", fake)
    assert g.live_process_rows() == [
        (1, 0, "/sbin/launchd", ""),
        (10, 1, "claude", "/work/acme"),
        (11, 10, "/bin/zsh", ""),
        (20, 1, "/Applications/Acme Tools/claude", "/work/acme/sub dir"),
        (30, 1, "claude", ""),              # lsof printed nothing for it
        (31, 1, "claude", "")]              # lsof timed out
    assert fake.lsof_pids == [10, 20, 30, 31]


def test_a_failing_ps_yields_an_empty_process_table_not_a_crash(monkeypatch, tmp_path):
    monkeypatch.setattr(g.subprocess, "run",
                        _FakeProcesses("", {}, ps_error=OSError("no ps")))
    rows = g.live_process_rows()
    assert rows == []
    assert g.peer_sessions(rows, own_pid=11, root=tmp_path) == []


# ------------------------------------------------------------- the verdict, unit level

def test_nothing_staged_is_never_blocked_even_with_a_live_peer(tmp_path):
    v = g.decide([], session_id=SID, transcripts=[], peers=[4242], root=tmp_path)
    assert v.blocked is False and v.paths == [] and v.mode == "nothing-staged"


def test_no_session_id_is_never_blocked_even_with_a_live_peer(tmp_path):
    v = g.decide(["a.py"], session_id="", transcripts=[], peers=[4242], root=tmp_path)
    assert v.blocked is False and v.paths == [] and v.mode == "not-a-session"


# ------------------------------------------- the command itself: exit code and message

@pytest.fixture
def staged_repo(tmp_path, monkeypatch):
    """A repo with theirs.py and mine.py staged, and an environment with no session,
    no waiver and no live processes. Tests add what they need."""
    for k in [k for k in os.environ if k.startswith("GIT_")]:
        monkeypatch.delenv(k)
    monkeypatch.delenv(g.SESSION_ENV, raising=False)
    monkeypatch.delenv(g.WAIVE_ENV, raising=False)
    monkeypatch.setattr(g, "live_process_rows", lambda: [])
    root = tmp_path / "staged"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    (root / "theirs.py").write_text("y = 2\n")
    (root / "mine.py").write_text("x = 1\n")
    _git(root, "add", "-A")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)        # the guard must not depend on the caller's cwd
    return root


def _session(monkeypatch, cfg, *records):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(cfg))
    monkeypatch.setenv(g.SESSION_ENV, SID)
    if records:
        _write_main(cfg, *records)


def _peer_rows(root, pid=4242):
    return [(os.getpid(), 1, "python3", ""), (pid, 1, "claude", str(root))]


def test_main_passes_when_every_staged_path_was_named(staged_repo, cfg, monkeypatch,
                                                      capsys):
    _session(monkeypatch, cfg, _record("Bash", {"command": "git add mine.py theirs.py"}))
    assert g.main(["--repo-root", str(staged_repo)]) == 0
    assert capsys.readouterr().err == ""


def test_main_refusal_lists_the_paths_and_the_live_peer(staged_repo, cfg, monkeypatch,
                                                        capsys):
    _session(monkeypatch, cfg, _record("Bash", {"command": "git add -A"}))
    monkeypatch.setattr(g, "live_process_rows", lambda: _peer_rows(staged_repo))
    assert g.main(["--repo-root", str(staged_repo)]) == 1
    err = capsys.readouterr().err
    assert "BLOCKED" in err
    assert "2 staged path(s) were never named by this session" in err
    assert "    mine.py\n    theirs.py\n" in err
    assert "1 other live claude process(es)" in err and "(pid 4242)" in err
    assert "No other live claude process" not in err
    assert "transcript was not found" not in err


def test_main_refusal_says_so_when_no_peer_is_live(staged_repo, cfg, monkeypatch, capsys):
    _session(monkeypatch, cfg, _record("Bash", {"command": "git add mine.py"}))
    assert g.main(["--repo-root", str(staged_repo)]) == 1
    err = capsys.readouterr().err
    assert "1 staged path(s) were never named by this session" in err
    assert "    theirs.py\n" in err and "    mine.py" not in err
    assert "No other live claude process has this repo as working directory" in err
    assert "other live claude process(es)" not in err


def test_main_without_a_transcript_refuses_on_a_live_peer_and_names_it(
        staged_repo, cfg, monkeypatch, capsys):
    """The message must name the process that caused the refusal, so the process table
    is the one the verdict was reached on. The second read here returns nothing."""
    _session(monkeypatch, cfg)
    reads = iter([_peer_rows(staged_repo), []])
    monkeypatch.setattr(g, "live_process_rows", lambda: next(reads, []))
    assert g.main(["--repo-root", str(staged_repo)]) == 1
    err = capsys.readouterr().err
    assert "transcript was not found" in err
    assert "never named by this session" not in err
    assert "(pid 4242)" in err
    assert "    mine.py\n    theirs.py\n" in err


def test_main_without_a_transcript_and_without_a_peer_passes(staged_repo, cfg,
                                                             monkeypatch, capsys):
    _session(monkeypatch, cfg)
    assert g.main(["--repo-root", str(staged_repo)]) == 0
    assert capsys.readouterr().err == ""


def test_main_waiver_passes_reports_and_records_under_the_repo(staged_repo, cfg,
                                                               monkeypatch, capsys):
    """Run from another directory: the record belongs in this repo's git dir."""
    _session(monkeypatch, cfg, _record("Bash", {"command": "git add mine.py"}))
    monkeypatch.setenv(g.WAIVE_ENV, "  Pat Zorp asked me to land it  ")
    assert g.main(["--repo-root", str(staged_repo)]) == 0
    err = capsys.readouterr().err
    log = staged_repo.resolve() / ".git" / g.WAIVER_LOG
    assert "WAIVED: Pat Zorp asked me to land it\n" in err
    assert f"1 path(s) recorded in {log}" in err
    assert "BLOCKED" not in err
    rows = [json.loads(x) for x in log.read_text().splitlines()]
    assert len(rows) == 1
    assert rows[0]["reason"] == "Pat Zorp asked me to land it"
    assert rows[0]["paths"] == ["theirs.py"]
    assert rows[0]["mode"] == "attribution"
    assert rows[0]["session"] == SID
    assert rows[0]["ts"]


def test_waiver_in_a_linked_worktree_is_recorded_where_git_says(staged_repo):
    """In a linked worktree git answers with an absolute path outside the worktree."""
    _git(staged_repo, "commit", "-q", "-m", "seed", "--no-verify")
    wt = staged_repo.parent / "linked"
    _git(staged_repo, "worktree", "add", "-q", str(wt))
    log = g.record_waiver(wt, ["a.py"], "why", "attribution")
    assert log.is_absolute() and log.is_file()
    assert log.name == g.WAIVER_LOG and wt.resolve() not in log.resolve().parents
    assert json.loads(log.read_text())["paths"] == ["a.py"]


def test_main_refuses_when_git_cannot_be_read(tmp_path, cfg, monkeypatch, capsys,
                                              staged_repo):
    """A guard that cannot run must refuse and say why, not pass in silence."""
    not_a_repo = tmp_path / "plain-directory"
    not_a_repo.mkdir()
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    _session(monkeypatch, cfg)
    with pytest.raises(RuntimeError, match="git diff --cached"):
        g.staged_paths(not_a_repo)
    assert g.main(["--repo-root", str(not_a_repo)]) == 1
    err = capsys.readouterr().err
    assert "BLOCKED: concurrent-session commit guard could not run" in err
    assert "git diff --cached" in err
    assert f"{g.WAIVE_ENV}='<why>' git commit" in err


def test_main_error_with_a_waiver_passes_and_says_it_errored(tmp_path, cfg, monkeypatch,
                                                             capsys, staged_repo):
    not_a_repo = tmp_path / "plain-directory"
    not_a_repo.mkdir()
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    monkeypatch.setenv(g.WAIVE_ENV, "index is being repaired")
    assert g.main(["--repo-root", str(not_a_repo)]) == 0
    err = capsys.readouterr().err
    assert "errored" in err and "git diff --cached" in err
    assert "waived: index is being repaired" in err
    assert "BLOCKED" not in err


# ------------------------------------------------------------------------ the wiring

def test_tracked_pre_commit_hook_calls_the_guard():
    body = HOOK.read_text(encoding="utf-8")
    assert "concurrent_commit_guard.py" in body
    assert os.access(HOOK, os.X_OK), "git ignores a hook that is not executable"


def test_installer_check_reports_the_pre_commit_hook(tmp_path):
    """install.sh --check must cover pre-commit. Run against a throwaway repo: it
    reports MISSING before install and ok after, and never touches the real hooks dir."""
    root = tmp_path / "r"
    (root / "tools").mkdir(parents=True)
    _git(root, "init", "-q")
    subprocess.run(["cp", "-R", str(REPO_ROOT / "tools" / "hooks"), str(root / "tools")],
                   check=True)
    inst = str(root / "tools" / "hooks" / "install.sh")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    before = subprocess.run(["bash", inst, "--check"], cwd=root, env=env,
                            capture_output=True, text=True)
    assert before.returncode == 1 and "MISSING: pre-commit" in before.stdout
    subprocess.run(["bash", inst], cwd=root, env=env, check=True, capture_output=True)
    after = subprocess.run(["bash", inst, "--check"], cwd=root, env=env,
                           capture_output=True, text=True)
    assert after.returncode == 0 and "ok: pre-commit" in after.stdout


# ------------------------------------------- the commit's own command line, 2026-10-13
# The transcript is not written promptly. A session's file on disk held nothing from
# its last several hours of tool calls, and `git commit -- <paths>` was refused twice
# for paths the session had created minutes earlier. The older pathspec test above
# wrote the commit command into the transcript first, which is what hid this.

def test_explicit_pathspec_passes_when_the_transcript_never_heard_of_the_file(repo, cfg):
    (repo / "theirs.py").write_text("y = 2\n")
    _git(repo, "add", "theirs.py")
    (repo / "mine.py").write_text("x = 1\n")
    _git(repo, "add", "mine.py")
    _write_main(cfg, _record("Bash", {"command": "ls"}))        # a stale transcript
    r = _git(repo, "commit", "-m", "mine", "--", "mine.py", env=_env(cfg), check=False)
    assert r.returncode == 0, r.stderr
    assert _committed(repo) == ["mine.py"]


def test_explicit_pathspec_passes_with_no_transcript_at_all(repo, cfg):
    (repo / "mine.py").write_text("x = 1\n")
    _git(repo, "add", "mine.py")
    r = _git(repo, "commit", "-m", "mine", "--", "mine.py", env=_env(cfg), check=False)
    assert r.returncode == 0, r.stderr


def test_a_broad_commit_is_still_refused_when_the_transcript_is_stale(repo, cfg):
    """`git commit -m` names no path on its command line, so nothing changes for it."""
    (repo / "mine.py").write_text("x = 1\n")
    (repo / "theirs.py").write_text("y = 2\n")
    _write_main(cfg, _record("Bash", {"command": "ls"}))
    _git(repo, "add", "-A")
    r = _git(repo, "commit", "-m", "both", env=_env(cfg), check=False)
    assert r.returncode != 0
    assert "mine.py" in r.stderr and "theirs.py" in r.stderr
    assert "not after `--` on this commit's own command line" in r.stderr


def test_a_pathspec_names_only_what_it_names(tmp_path, cfg):
    v = g.decide(["mine.py", "theirs.py"], session_id=SID, transcripts=[], peers=[7],
                 root=tmp_path, commit_command="mine.py")
    assert (v.blocked, v.mode) == (True, "no-transcript")
    _write_main(cfg, _record("Bash", {"command": "ls"}))
    v = g.decide(["mine.py", "theirs.py"], session_id=SID,
                 transcripts=[_main_transcript(cfg)], peers=[], root=tmp_path,
                 commit_command="mine.py")
    assert (v.blocked, v.paths, v.mode) == (True, ["theirs.py"], "attribution")
    v = g.decide(["mine.py"], session_id=SID, transcripts=[], peers=[7], root=tmp_path,
                 commit_command="mine.py")
    assert (v.blocked, v.mode) == (False, "attribution")
    v = g.decide(["mine.py"], session_id=SID, transcripts=[], peers=[7], root=tmp_path)
    assert v.blocked is True, "no command line and no transcript: the peer check decides"


class _Ps:
    """A process table for invoking_commit_command: {pid: (ppid, args)}."""
    def __init__(self, table):
        self.table, self.asked = table, []

    def __call__(self, argv, **kw):
        pid = int(argv[-1])
        self.asked.append(pid)
        row = self.table.get(pid)
        out = f"{row[0]:>5} {row[1]}\n" if row else ""
        return subprocess.CompletedProcess(argv, 0 if row else 1, stdout=out, stderr="")


def test_the_commit_command_is_found_above_the_hook_script():
    ps = _Ps({30: (20, "python3 tools/concurrent_commit_guard.py --repo-root /r"),
              20: (10, "/bin/bash .git/hooks/pre-commit"),
              10: (5, "/usr/bin/git commit -q -F msg.txt -- tools/a.py docs/b.md"),
              5: (1, "zsh")})
    assert g.invoking_commit_command(30, run=ps) == (
        "/usr/bin/git commit -q -F msg.txt -- tools/a.py docs/b.md")
    assert ps.asked == [30, 20, 10], "it stops at the commit and reads no further up"


def test_a_git_process_that_is_not_a_commit_is_not_the_commit():
    ps = _Ps({30: (20, "bash hook"), 20: (10, "git rebase main"),
              10: (5, "git commit -m x -- a.py"), 5: (1, "zsh")})
    assert g.invoking_commit_command(30, run=ps) == "git commit -m x -- a.py"
    ps = _Ps({30: (20, "bash hook"), 20: (1, "mygit commit -- a.py"), 1: (0, "launchd")})
    assert g.invoking_commit_command(30, run=ps) == ""


def test_no_commit_in_the_chain_or_an_unreadable_table_yields_nothing():
    assert g.invoking_commit_command(30, run=_Ps({30: (1, "bash"), 1: (0, "launchd")})) == ""
    assert g.invoking_commit_command(30, run=_Ps({})) == ""
    loop = _Ps({30: (30, "bash")})
    assert g.invoking_commit_command(30, run=loop) == "" and len(loop.asked) == 8

    def boom(argv, **kw):
        raise OSError("no ps")
    assert g.invoking_commit_command(30, run=boom) == ""

    def garbage(argv, **kw):
        return subprocess.CompletedProcess(argv, 0, stdout="not-a-pid args\n", stderr="")
    assert g.invoking_commit_command(30, run=garbage) == ""


# --- Cross-model review 307: a file named in the MESSAGE is not a pathspec ---

def test_a_commit_message_that_names_a_file_does_not_attribute_it(repo, cfg):
    """`git add -A; git commit -m "update mine.py and theirs.py"` passed for one
    afternoon: the whole command line was searched, message included."""
    (repo / "mine.py").write_text("x = 1\n")
    (repo / "theirs.py").write_text("y = 2\n")
    _write_main(cfg, _record("Bash", {"command": "ls"}))
    _git(repo, "add", "-A")
    r = _git(repo, "commit", "-m", "update mine.py and theirs.py", env=_env(cfg), check=False)
    assert r.returncode != 0
    assert "mine.py" in r.stderr and "theirs.py" in r.stderr


def test_a_broad_pathspec_does_not_attribute_a_file_the_message_names(repo, cfg):
    """`git commit -m "... theirs.py" -- .` has a pathspec index, and the only word
    after `--` is the dot."""
    (repo / "seed.txt").write_text("changed by another session\n")
    _write_main(cfg, _record("Bash", {"command": "ls"}))
    r = _git(repo, "commit", "-m", "touch seed.txt", "--", ".", env=_env(cfg), check=False)
    assert r.returncode != 0 and "seed.txt" in r.stderr


@pytest.mark.parametrize("command,index,expected", [
    ("git commit -m msg -- a.py docs/b.md", ".git/next-index-123.lock", "a.py docs/b.md"),
    ("/usr/bin/git commit -q -F m.txt -- a.py", "/r/.git/next-index-9.lock", "a.py"),
    # the message is before the separator and is dropped, even when it holds one
    ("git commit -m update a.py -- theirs.py -- mine.py", ".git/next-index-1.lock", "mine.py"),
    # not a pathspec commit: the plain index, the -a / -i lock, or nothing exported
    ("git commit -m msg -- a.py", ".git/index", ""),
    ("git commit -a -m msg -- a.py", ".git/index.lock", ""),
    ("git commit -m msg -- a.py", "", ""),
    ("git commit -m msg -- a.py", ".git/my-next-index-1.lock", ""),
    # a pathspec index and no separator: nothing can be told apart from the message
    ("git commit -m update a.py a.py", ".git/next-index-1.lock", ""),
    ("git commit -m msg --", ".git/next-index-1.lock", ""),
    ("", ".git/next-index-1.lock", ""),
])
def test_commit_pathspecs(command, index, expected):
    assert g.commit_pathspecs(command, index) == expected


# ---------------------------------------- a merge's incoming files (added 2026-11-02)

def _merge_in_progress(repo, cfg):
    """main gains upstream.py and a change to shared.py; branch `work` edits shared.py
    too, so `git merge main` stops on a conflict that this session resolves."""
    (repo / "shared.py").write_text("a = 1\n")
    _git(repo, "add", "shared.py")
    _git(repo, "commit", "-q", "-m", "shared", "--no-verify")
    _git(repo, "checkout", "-q", "-b", "work")
    (repo / "shared.py").write_text("a = 2\n")
    _git(repo, "commit", "-q", "-am", "work", "--no-verify")
    _git(repo, "checkout", "-q", "main")
    (repo / "shared.py").write_text("a = 3\n")
    (repo / "upstream.py").write_text("u = 1\n")
    _git(repo, "add", "shared.py", "upstream.py")
    _git(repo, "commit", "-q", "-m", "main moves", "--no-verify")
    _git(repo, "checkout", "-q", "work")
    _git(repo, "merge", "main", check=False)          # conflict in shared.py
    (repo / "shared.py").write_text("a = 3\n")
    _write_main(cfg,
                _record("Bash", {"command": "git merge main"}),
                _record("Write", {"file_path": str(repo / "shared.py"), "content": "a = 3\n"}),
                _record("Bash", {"command": "git commit --no-edit"}))
    _git(repo, "add", "shared.py")


def test_a_merges_unchanged_incoming_file_needs_no_naming(repo, cfg):
    """The 2026-11-02 refusal: main's own files arriving in a merge were 'never named'."""
    _merge_in_progress(repo, cfg)
    r = _git(repo, "commit", "--no-edit", env=_env(cfg), check=False)
    assert r.returncode == 0, r.stderr
    assert _git(repo, "rev-parse", "HEAD^2").returncode == 0, "a merge commit was made"


def test_an_incoming_file_edited_after_the_merge_still_needs_naming(repo, cfg):
    _merge_in_progress(repo, cfg)
    (repo / "upstream.py").write_text("u = 2\n")      # no longer main's version
    _git(repo, "add", "upstream.py")
    r = _git(repo, "commit", "--no-edit", env=_env(cfg), check=False)
    assert r.returncode != 0
    assert "upstream.py" in r.stderr


def test_another_sessions_file_staged_during_a_merge_is_still_refused(repo, cfg):
    _merge_in_progress(repo, cfg)
    (repo / "theirs.py").write_text("y = 2\n")
    _git(repo, "add", "theirs.py")
    r = _git(repo, "commit", "--no-edit", env=_env(cfg), check=False)
    assert r.returncode != 0
    assert "theirs.py" in r.stderr and "upstream.py" not in r.stderr


def test_a_mode_change_on_an_incoming_file_still_needs_naming(repo, cfg):
    _merge_in_progress(repo, cfg)
    _git(repo, "update-index", "--chmod=+x", "upstream.py")
    r = _git(repo, "commit", "--no-edit", env=_env(cfg), check=False)
    assert r.returncode != 0
    assert "upstream.py" in r.stderr


def test_matching_another_branch_counts_for_nothing_outside_a_merge(repo, cfg):
    """Without MERGE_HEAD, a file identical to some other branch is not exempt."""
    _git(repo, "checkout", "-q", "-b", "other")
    (repo / "upstream.py").write_text("u = 1\n")
    _git(repo, "add", "upstream.py")
    _git(repo, "commit", "-q", "-m", "other", "--no-verify")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "checkout", "-q", "other", "--", "upstream.py")
    _write_main(cfg, _record("Bash", {"command": "git commit -m x"}))
    r = _git(repo, "commit", "-m", "x", env=_env(cfg), check=False)
    assert r.returncode != 0
    assert "upstream.py" in r.stderr


def test_merged_unchanged_is_empty_on_a_git_error(repo, monkeypatch):
    """Fails closed: an error can only make the guard refuse more."""
    _git(repo, "checkout", "-q", "-b", "side")
    (repo / "side.py").write_text("s\n")
    _git(repo, "add", "side.py")
    _git(repo, "commit", "-q", "-m", "side", "--no-verify")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "--no-commit", "--no-ff", "side", check=False)
    assert g.merged_unchanged(repo, ["side.py"]) == {"side.py"}
    real = g._git

    def broken(root, *args):
        if args and args[-1:] != ("MERGE_HEAD",) and "ls-tree" in args:
            raise RuntimeError("git ls-tree: boom")
        return real(root, *args)
    monkeypatch.setattr(g, "_git", broken)
    assert g.merged_unchanged(repo, ["side.py"]) == set()
    assert g.merged_unchanged(repo.parent / "not-a-repo", ["side.py"]) == set()


def test_merged_unchanged_checks_every_head_of_an_octopus_merge(repo):
    for name, body in (("one", "1\n"), ("two", "2\n")):
        _git(repo, "checkout", "-q", "-b", name, "main")
        (repo / f"{name}.py").write_text(body)
        _git(repo, "add", f"{name}.py")
        _git(repo, "commit", "-q", "-m", name, "--no-verify")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "--no-commit", "one", "two", check=False)
    (repo / "seed.txt").write_text("changed\n")       # staged, in neither head
    _git(repo, "add", "seed.txt")
    assert g.merged_unchanged(repo, ["one.py", "two.py", "seed.txt"]) == {
        "one.py", "two.py"}


def test_merged_unchanged_handles_more_paths_than_one_chunk(repo):
    _git(repo, "checkout", "-q", "-b", "many")
    for i in range(520):
        (repo / f"f{i:03}.txt").write_text(f"{i}\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "many", "--no-verify")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "--no-commit", "--no-ff", "many", check=False)
    staged = [f"f{i:03}.txt" for i in range(520)]
    assert g.merged_unchanged(repo, staged) == set(staged)


def test_a_peers_restore_from_main_on_a_path_this_branch_changed_is_refused(repo, cfg):
    """Review F1 (Codex and Fable, P0): equality with a merge head is not provenance.
    work changed f.py and deleted del.py; main touched neither. A peer staging main's
    versions would revert work's change and resurrect the deletion under this merge."""
    (repo / "f.py").write_text("base\n")
    (repo / "del.py").write_text("d\n")
    _git(repo, "add", "f.py", "del.py")
    _git(repo, "commit", "-q", "-m", "base", "--no-verify")
    _git(repo, "checkout", "-q", "-b", "work")
    (repo / "f.py").write_text("work-change\n")
    _git(repo, "rm", "-q", "del.py")
    _git(repo, "commit", "-q", "-am", "work", "--no-verify")
    _git(repo, "checkout", "-q", "main")
    (repo / "upstream.py").write_text("u\n")
    _git(repo, "add", "upstream.py")
    _git(repo, "commit", "-q", "-m", "main moves", "--no-verify")
    _git(repo, "checkout", "-q", "work")
    _git(repo, "merge", "--no-commit", "--no-ff", "main")
    _git(repo, "checkout", "main", "--", "f.py", "del.py")     # the peer
    _write_main(cfg, _record("Bash", {"command": "git merge --no-commit --no-ff main"}),
                _record("Bash", {"command": "git commit --no-edit"}))
    r = _git(repo, "commit", "--no-edit", env=_env(cfg), check=False)
    assert r.returncode != 0
    assert "f.py" in r.stderr and "del.py" in r.stderr
    assert "upstream.py" not in r.stderr


def test_a_peers_staging_of_main_on_a_conflicted_path_is_refused(repo, cfg):
    """Review F5: the other session stages the merge head's version of the conflict."""
    _merge_in_progress(repo, cfg)
    _git(repo, "checkout", "main", "--", "shared.py")          # the peer, not this session
    _write_main(cfg, _record("Bash", {"command": "git merge main"}),
                _record("Bash", {"command": "git commit --no-edit"}))
    r = _git(repo, "commit", "--no-edit", env=_env(cfg), check=False)
    assert r.returncode != 0
    assert "shared.py" in r.stderr and "upstream.py" not in r.stderr


def test_a_merge_this_session_never_ran_gives_no_exemption(repo, cfg):
    """Review F2: an unrelated commit must not silently complete another session's merge."""
    _merge_in_progress(repo, cfg)
    _write_main(cfg,
                _record("Write", {"file_path": str(repo / "shared.py"), "content": "a = 3\n"}),
                _record("Bash", {"command": "git commit --no-edit"}))
    r = _git(repo, "commit", "--no-edit", env=_env(cfg), check=False)
    assert r.returncode != 0
    assert "upstream.py" in r.stderr


@pytest.mark.parametrize("cmd,ran", [
    ("git merge main", True), ("git pull --ff-only", True),
    ("cd x && git -C y merge --no-commit main", True),
    ("git merge-base HEAD main", False), ("git merge-tree --write-tree a b", False),
    ("echo merge && git status", False), ("git log --merges", False),
    ("git config pull.rebase false", False), ("git fetch origin pull/7/head", False),
    ("git log --grep=merge", False), ("git diff -- docs/merge.md", False),
    ('git commit -m "merge: tidy"', False), ("git log --oneline merge", False),
    ("GIT_EDITOR=true git -c core.x=1 merge main", True),
    ("x=$(git merge --no-commit main)", True), ("/usr/bin/git merge main", True),
    ("git --no-pager merge main", True), ("git -p pull", True),
    ("git --git-dir .git --work-tree . merge main", True),
    ("git --exec-path pull", False), ("git --exec-path x pull", False),
    ("git --version merge", False),
])
def test_only_a_git_merge_or_pull_command_counts_as_running_a_merge(cmd, ran):
    assert g.ran_merge([cmd]) is ran


def test_an_unmerged_paths_stages_are_not_read_as_its_index_entry():
    """Review F4: ls-files -s lists stages 1-3 for a conflicted path; none is resolved."""
    blob = "a" * 40
    nul = "\x00"
    out = nul.join([f"100644 {blob} {n}\tc.py" for n in (1, 2, 3)]
                   + [f"100644 {blob} 0\tok.py", ""])
    assert g._entries(out, 1) == {"ok.py": ("100644", blob)}


def test_a_criss_cross_history_gives_no_exemption(repo):
    """Review 2 (Fable F1): several best common ancestors leave no single base."""
    _git(repo, "checkout", "-q", "-b", "a")
    (repo / "a.txt").write_text("a\n"); _git(repo, "add", "a.txt")
    _git(repo, "commit", "-q", "-m", "a", "--no-verify")
    _git(repo, "checkout", "-q", "-b", "b", "main")
    (repo / "b.txt").write_text("b\n"); _git(repo, "add", "b.txt")
    _git(repo, "commit", "-q", "-m", "b", "--no-verify")
    _git(repo, "merge", "-q", "--no-edit", "--no-verify", "a")      # b gets a
    _git(repo, "checkout", "-q", "a")
    _git(repo, "merge", "-q", "--no-edit", "--no-verify", "b~1")    # a gets old b
    (repo / "new.txt").write_text("n\n"); _git(repo, "add", "new.txt")
    _git(repo, "commit", "-q", "-m", "a2", "--no-verify")
    _git(repo, "checkout", "-q", "b")
    (repo / "up.txt").write_text("u\n"); _git(repo, "add", "up.txt")
    _git(repo, "commit", "-q", "-m", "b2", "--no-verify")
    _git(repo, "checkout", "-q", "a")
    assert len(_git(repo, "merge-base", "--all", "HEAD", "b").stdout.split()) == 2
    _git(repo, "merge", "--no-commit", "--no-ff", "b", check=False)
    assert g.merged_unchanged(repo, ["up.txt"]) == set()


def test_ran_merge_is_false_when_the_tokenizer_cannot_load(monkeypatch):
    import builtins
    real = builtins.__import__

    def no_tokens(name, *a, **k):
        if name == "shell_tokens":
            raise ImportError(name)
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", no_tokens)
    monkeypatch.delitem(sys.modules, "shell_tokens", raising=False)
    assert g.ran_merge(["git merge main"]) is False


def test_an_incoming_rename_is_still_refused_through_its_deletion(repo, cfg):
    """Review 3/4 (Fable F1): a rename's target is never exempt (it can carry this
    branch's edit), and the old path's deletion is never exempt either."""
    (repo / "old.py").write_text("v1\n" * 20)
    _git(repo, "add", "old.py")
    _git(repo, "commit", "-q", "-m", "old", "--no-verify")
    _git(repo, "checkout", "-q", "-b", "work")
    (repo / "old.py").write_text("v1\n" * 19 + "work edit\n")
    _git(repo, "commit", "-q", "-am", "work edits old", "--no-verify")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "mv", "old.py", "new.py")
    _git(repo, "commit", "-q", "-m", "main renames", "--no-verify")
    _git(repo, "checkout", "-q", "work")
    _git(repo, "merge", "--no-commit", "--no-ff", "main", check=False)
    _git(repo, "checkout", "main", "--", "new.py")            # the peer
    _write_main(cfg, _record("Bash", {"command": "git merge --no-commit --no-ff main"}),
                _record("Bash", {"command": "git commit --no-edit"}))
    r = _git(repo, "commit", "--no-edit", env=_env(cfg), check=False)
    assert r.returncode != 0
    assert "old.py" in r.stderr and "new.py" in r.stderr


def test_a_rename_delete_conflicts_target_is_not_exempt(repo, cfg):
    """Review 4 (Fable F1): this branch deleted old.py, main renamed it to new.py. No
    deletion is staged, so only the rename rule stops a peer's staged new.py."""
    (repo / "old.py").write_text("v1\n" * 20)
    _git(repo, "add", "old.py")
    _git(repo, "commit", "-q", "-m", "old", "--no-verify")
    _git(repo, "checkout", "-q", "-b", "work")
    _git(repo, "rm", "-q", "old.py")
    _git(repo, "commit", "-q", "-m", "work deletes old", "--no-verify")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "mv", "old.py", "new.py")
    _git(repo, "commit", "-q", "-m", "main renames", "--no-verify")
    _git(repo, "checkout", "-q", "work")
    _git(repo, "merge", "--no-commit", "--no-ff", "main", check=False)
    _git(repo, "checkout", "main", "--", "new.py")            # the peer
    assert g.merged_unchanged(repo, ["new.py"]) == set()


def test_rename_detection_ignores_a_low_rename_limit(repo, cfg):
    """Review 5 (Fable F1): with diff.renameLimit tiny, a plain `diff -M` lists the
    rename target as Added; the guard must still see the rename."""
    _git(repo, "config", "diff.renameLimit", "1")
    for i in range(3):
        (repo / f"o{i}.py").write_text(f"{i}\n" * 30)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "olds", "--no-verify")
    _git(repo, "checkout", "-q", "-b", "work")
    _git(repo, "rm", "-q", "o0.py")
    _git(repo, "commit", "-q", "-m", "work deletes o0", "--no-verify")
    _git(repo, "checkout", "-q", "main")
    for i in range(3):
        (repo / f"o{i}.py").write_text(f"{i}\n" * 29 + "tweak\n")
        _git(repo, "mv", f"o{i}.py", f"n{i}.py")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "main renames and tweaks", "--no-verify")
    _git(repo, "checkout", "-q", "work")
    _git(repo, "merge", "--no-commit", "--no-ff", "main", check=False)
    _git(repo, "checkout", "main", "--", "n0.py")            # the peer
    assert g.merged_unchanged(repo, ["n0.py"]) == set()


# ------------------------- cherry-pick / rebase replay, owner `!` commands (2026-11-30)
#
# The owner's 2026-11-30 refusal: `git cherry-pick --continue` was refused for the 4 files of
# the picked commit, 3 of them taken from it unchanged, and the 4th (conflicted) was
# named by the owner's own `!` command, which the guard never read. Rulings: (1) a replay's
# unchanged files count as named; (2) a conflicted path, or one where HEAD differs from
# the picked commit's parent, stays refused unless named; (3) an owner `!` command is
# attributed exactly like a Bash call.

def _owner_bang(cmd):
    """An owner `!` command as Claude Code records it: a user record whose content is a
    string holding exactly <bash-input>CMD</bash-input>."""
    return json.dumps({"type": "user", "sessionId": SID, "message": {
        "role": "user", "content": f"<bash-input>{cmd}</bash-input>"}})


def _pick_stopped_on_conflict(repo):
    """`pick` changes one.py and two.py, adds three.py and changes cv.py. `work`, cut
    from the same base, changed cv.py too, so `git cherry-pick pick` stops on cv.py.
    The conflict is resolved to the picked version (the owner's --theirs), not by this
    session. Returns the picked commit's sha."""
    for name in ("one.py", "two.py", "cv.py"):
        (repo / name).write_text(f"{name} base\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base", "--no-verify")
    _git(repo, "checkout", "-q", "-b", "side")
    for name in ("one.py", "two.py", "three.py", "cv.py"):
        (repo / name).write_text(f"{name} picked\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "pick", "--no-verify")
    sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
    _git(repo, "checkout", "-q", "-b", "work", "main")
    (repo / "cv.py").write_text("cv.py work edit\n")
    _git(repo, "commit", "-q", "-am", "work edits cv", "--no-verify")
    r = _git(repo, "cherry-pick", sha, check=False)
    assert r.returncode != 0 and (repo / ".git" / "CHERRY_PICK_HEAD").exists()
    _git(repo, "checkout", "--theirs", "--", "cv.py")
    _git(repo, "add", "cv.py")
    return sha


def _continue(repo, cfg):
    return _git(repo, "cherry-pick", "--continue", env=_env(cfg, GIT_EDITOR="true"),
                check=False)


def test_a_cherry_picks_unchanged_files_pass_and_its_conflicted_file_is_refused(repo, cfg):
    """The original case: 3 files exempt, the conflicted one refused until named."""
    sha = _pick_stopped_on_conflict(repo)
    _write_main(cfg, _record("Bash", {"command": f"git cherry-pick {sha}"}),
                _record("Bash", {"command": "git cherry-pick --continue"}))
    r = _continue(repo, cfg)
    assert r.returncode != 0
    assert "cv.py" in r.stderr
    for name in ("one.py", "two.py", "three.py"):
        assert name not in r.stderr, name


def test_owner_bang_continue_from_a_session_that_never_ran_the_pick(repo, cfg):
    """(b), the real case: the pick was started in ANOTHER session; the owner runs a
    resolve line with `!` from the org's session, whose transcript has no cherry-pick
    of this commit. Binding (B), a deliberate --continue, exempts the 3 untouched
    files; the conflicted cv.py passes because the same `!` line names it."""
    _pick_stopped_on_conflict(repo)
    line = ("(cd repo && git checkout --theirs -- cv.py && git add cv.py && "
            "GIT_EDITOR=true git cherry-pick --continue)")
    _write_main(cfg, _owner_bang(line))
    r = _continue(repo, cfg)
    assert r.returncode == 0, r.stderr
    assert _committed(repo) == ["cv.py", "one.py", "three.py", "two.py"]


def test_an_owner_bang_continue_that_does_not_name_the_conflict_refuses_only_it(repo, cfg):
    _pick_stopped_on_conflict(repo)
    _write_main(cfg, _owner_bang("GIT_EDITOR=true git cherry-pick --continue"))
    r = _continue(repo, cfg)
    assert r.returncode != 0
    assert "cv.py" in r.stderr
    for name in ("one.py", "two.py", "three.py"):
        assert name not in r.stderr, name


def test_a_peers_stopped_pick_is_refused_to_another_sessions_plain_commit(repo, cfg):
    """(a), Fable r1 F1: a peer's pick is left stopped here. This session once ran an
    unrelated rebase and an unrelated cherry-pick; its `git commit -a` must not carry
    the peer's picked files under its own message."""
    _pick_stopped_on_conflict(repo)                        # the peer's pick
    _write_main(cfg, _record("Bash", {"command": "git rebase main"}),
                _record("Bash", {"command": "git cherry-pick main"}),
                _record("Bash", {"command": "git commit -a -m mine"}))
    r = _git(repo, "commit", "-a", "-m", "mine", env=_env(cfg), check=False)
    assert r.returncode != 0
    for name in ("one.py", "two.py", "three.py", "cv.py"):
        assert name in r.stderr, name


def test_a_plain_commit_after_this_sessions_own_pick_of_the_commit_passes(repo, cfg):
    """Binding (A): this session ran `git cherry-pick <sha>`, then finished with a plain
    `git commit` instead of --continue."""
    sha = _pick_stopped_on_conflict(repo)
    _write_main(cfg, _record("Bash", {"command": f"git cherry-pick {sha}"}),
                _record("Bash", {"command": "git commit --no-edit"}))
    r = _git(repo, "commit", "--no-edit", env=_env(cfg), check=False)
    assert r.returncode != 0
    assert "cv.py" in r.stderr
    for name in ("one.py", "two.py", "three.py"):
        assert name not in r.stderr, name


@pytest.mark.parametrize("cmd,named", [
    ("git cherry-pick {sha}", True), ("git cherry-pick {short}", True),
    ("git -C elsewhere cherry-pick -x {short}", True),
    ("git cherry-pick {base}..{short}", True), ("git cherry-pick -m 1 {sha}", True),
    ("x=$(git cherry-pick {sha})", True), ("git cherry-pick -n {short}", True),
    ("git cherry-pick -s {short}", True), ("git cherry-pick --signoff {sha}", True),
    # Fable r2 F1: a ref names whatever it points at NOW, not what was picked then
    ("git cherry-pick side", False), ("git cherry-pick main..side", False),
    ("git cherry-pick {base}..side", False), ("git cherry-pick side~0", False),
    ("git cherry-pick {short6}", False),
    ("git cherry-pick main", False), ("git cherry-pick --continue", False),
    ("git cherry-pick --abort", False), ("git rebase side", False),
    ("git log {sha}", False), ("git show side", False),
    ("git cherry-pick nosuchref", False), ("echo git cherry-pick {sha}", False),
    ('git commit -m "git cherry-pick {sha}"', False),
])
def test_named_pick_reads_only_a_cherry_pick_of_the_picked_commit(repo, cmd, named):
    sha = _pick_stopped_on_conflict(repo)
    base = _git(repo, "rev-parse", "main").stdout.strip()[:10]
    c = cmd.format(sha=sha, short=sha[:8], short6=sha[:6], base=base)
    assert g.named_pick([c], repo, sha) is named


def test_a_branch_with_a_hex_name_is_a_ref_not_an_object_name(repo):
    """git resolves a ref before an object prefix; `deadbeef1` as a branch must not bind."""
    sha = _pick_stopped_on_conflict(repo)
    _git(repo, "branch", "deadbeef1", sha)
    assert g.named_pick(["git cherry-pick deadbeef1"], repo, sha) is False
    assert g.named_pick([f"git cherry-pick {sha[:9]}"], repo, sha) is True      # control


def test_a_ref_that_moved_onto_a_peers_pick_does_not_bind(repo, cfg):
    """Fable r2 F1: this session ran `git cherry-pick feat` when feat was W; feat then
    moved to X and a peer's pick of X stopped here. The old command named W."""
    (repo / "cv.py").write_text("base\n")
    _git(repo, "add", "cv.py")
    _git(repo, "commit", "-q", "-m", "base", "--no-verify")
    _git(repo, "checkout", "-q", "-b", "feat")
    (repo / "w.py").write_text("w\n")
    _git(repo, "add", "w.py")
    _git(repo, "commit", "-q", "-m", "W", "--no-verify")
    (repo / "x.py").write_text("x\n")
    (repo / "cv.py").write_text("feat\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "X", "--no-verify")
    _git(repo, "checkout", "-q", "-b", "work", "main")
    (repo / "cv.py").write_text("work\n")
    _git(repo, "commit", "-q", "-am", "work", "--no-verify")
    assert _git(repo, "cherry-pick", "feat", check=False).returncode != 0   # the peer
    x = _git(repo, "rev-parse", "feat").stdout.strip()
    assert g.replay_unchanged(repo, ["x.py"]) == {"x.py"}                   # control
    _write_main(cfg, _record("Bash", {"command": "git cherry-pick feat"}),
                _record("Bash", {"command": "git commit -a -m mine"}))
    assert g.named_pick(["git cherry-pick feat"], repo, x) is False
    r = _git(repo, "commit", "-a", "-m", "mine", env=_env(cfg), check=False)
    assert r.returncode != 0 and "x.py" in r.stderr


def test_named_pick_is_false_with_nothing_picked_or_no_tokenizer(repo, monkeypatch):
    sha = _pick_stopped_on_conflict(repo)
    assert g.named_pick([f"git cherry-pick {sha}"], repo, sha) is True    # control
    assert g.named_pick([f"git cherry-pick {sha}"], repo, "") is False
    import builtins
    real = builtins.__import__

    def no_tokens(name, *a, **k):
        if name == "shell_tokens":
            raise ImportError(name)
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", no_tokens)
    monkeypatch.delitem(sys.modules, "shell_tokens", raising=False)
    assert g.named_pick([f"git cherry-pick {sha}"], repo, sha) is False


def _rebase_stopped_on_conflict(repo):
    """topic changes one.py and cv.py; main changed cv.py, so `git rebase main` stops."""
    for name in ("one.py", "cv.py"):
        (repo / name).write_text(f"{name} base\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base", "--no-verify")
    _git(repo, "checkout", "-q", "-b", "topic")
    for name in ("one.py", "cv.py"):
        (repo / name).write_text(f"{name} topic\n")
    _git(repo, "commit", "-q", "-am", "topic", "--no-verify")
    _git(repo, "checkout", "-q", "main")
    (repo / "cv.py").write_text("cv.py main edit\n")
    _git(repo, "commit", "-q", "-am", "main edits cv", "--no-verify")
    _git(repo, "checkout", "-q", "topic")
    assert _git(repo, "rebase", "main", check=False).returncode != 0
    assert _git(repo, "rev-parse", "-q", "--verify", "REBASE_HEAD").returncode == 0
    assert not (repo / ".git" / "CHERRY_PICK_HEAD").exists()
    _git(repo, "checkout", "--theirs", "--", "cv.py")
    _git(repo, "add", "cv.py")


def test_a_stopped_rebase_is_read_through_rebase_head(repo):
    _rebase_stopped_on_conflict(repo)
    assert g.replay_unchanged(repo, ["one.py", "cv.py"]) == {"one.py"}


def test_a_plain_commit_during_a_stopped_rebase_gets_no_exemption(repo, cfg):
    """`git rebase --continue` runs no pre-commit hook on git 2.53, so a commit judged
    during a rebase is a `git commit`: no (B), and (A) reads cherry-picks only."""
    _rebase_stopped_on_conflict(repo)
    _write_main(cfg, _record("Bash", {"command": "git rebase main"}),
                _record("Bash", {"command": "git commit -m topic"}))
    r = _git(repo, "commit", "-m", "topic", env=_env(cfg), check=False)
    assert r.returncode != 0
    assert "one.py" in r.stderr and "cv.py" in r.stderr


def test_a_rebase_continue_exempts_the_rebase_replays_unchanged_files(repo, tmp_path, cfg):
    """(B) for a rebase, through decide: the replay set from REBASE_HEAD is kept when
    the commit came from `git rebase --continue`."""
    _rebase_stopped_on_conflict(repo)
    t = _main_transcript(cfg)
    t.write_text(_owner_bang("git checkout --theirs -- cv.py") + "\n")
    replayed = g.replay_unchanged(repo, ["one.py", "cv.py"])
    picked = g.replay_head(repo)
    kw = dict(session_id=SID, transcripts=[t], peers=[], root=repo,
              replayed=replayed, picked=picked)
    assert g.decide(["one.py", "cv.py"], **kw).paths == ["one.py"]
    assert not g.decide(["one.py", "cv.py"], replay_continue=True, **kw).blocked


def test_replay_unchanged_lists_exactly_the_files_taken_unchanged(repo):
    _pick_stopped_on_conflict(repo)
    assert g.replay_unchanged(repo, ["one.py", "two.py", "three.py", "cv.py"]) == {
        "one.py", "two.py", "three.py"}


def test_replay_unchanged_is_empty_outside_a_replay(repo):
    _git(repo, "checkout", "-q", "-b", "other")
    (repo / "x.py").write_text("x\n")
    _git(repo, "add", "x.py")
    _git(repo, "commit", "-q", "-m", "x", "--no-verify")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "checkout", "other", "--", "x.py")
    assert g.replay_unchanged(repo, ["x.py"]) == set()


def test_a_merge_commit_picked_with_m_gives_no_exemption(repo):
    """The picked commit has two parents: there is no single parent to compare with.
    Positive control: one.py is staged at M's version while HEAD still holds M^1's, so
    only the parent-count rule keeps it out."""
    (repo / "cv.py").write_text("base\n")
    _git(repo, "add", "cv.py")
    _git(repo, "commit", "-q", "-m", "base", "--no-verify")
    _git(repo, "checkout", "-q", "-b", "feat")
    (repo / "one.py").write_text("feat\n")
    (repo / "cv.py").write_text("feat\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "feat", "--no-verify")
    _git(repo, "checkout", "-q", "-b", "integ", "main")
    (repo / "i.py").write_text("i\n")
    _git(repo, "add", "i.py")
    _git(repo, "commit", "-q", "-m", "integ", "--no-verify")
    _git(repo, "merge", "-q", "--no-ff", "--no-edit", "--no-verify", "feat")
    m = _git(repo, "rev-parse", "HEAD").stdout.strip()
    _git(repo, "checkout", "-q", "-b", "work", "main")
    (repo / "cv.py").write_text("work\n")
    _git(repo, "commit", "-q", "-am", "work", "--no-verify")
    assert _git(repo, "cherry-pick", "-m", "1", m, check=False).returncode != 0
    assert _git(repo, "rev-parse", "CHERRY_PICK_HEAD").stdout.strip() == m
    assert _git(repo, "ls-files", "-s", "one.py").stdout.split()[1] == \
        _git(repo, "rev-parse", f"{m}:one.py").stdout.strip()
    assert g.replay_unchanged(repo, ["one.py"]) == set()


def test_a_picked_root_commit_gives_no_exemption(repo):
    root_sha = _git(repo, "rev-list", "--max-parents=0", "HEAD").stdout.strip()
    _git(repo, "update-ref", "CHERRY_PICK_HEAD", root_sha)
    assert g.replay_unchanged(repo, ["seed.txt"]) == set()


def test_two_different_replay_records_give_no_exemption(repo):
    """A rebase stopped on cv.py: REBASE_HEAD and stopped-sha name the replayed commit.
    A CHERRY_PICK_HEAD naming another commit leaves no single answer."""
    for name in ("one.py", "cv.py"):
        (repo / name).write_text(f"{name} base\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base", "--no-verify")
    _git(repo, "checkout", "-q", "-b", "topic")
    for name in ("one.py", "cv.py"):
        (repo / name).write_text(f"{name} topic\n")
    _git(repo, "commit", "-q", "-am", "topic", "--no-verify")
    _git(repo, "checkout", "-q", "main")
    (repo / "cv.py").write_text("cv.py main\n")
    _git(repo, "commit", "-q", "-am", "main", "--no-verify")
    _git(repo, "checkout", "-q", "topic")
    assert _git(repo, "rebase", "main", check=False).returncode != 0
    assert g.replay_unchanged(repo, ["one.py"]) == {"one.py"}      # control
    _git(repo, "update-ref", "CHERRY_PICK_HEAD", "main")
    assert g.replay_unchanged(repo, ["one.py"]) == set()


def test_a_leftover_rebase_head_does_not_cancel_a_live_cherry_pick(repo):
    _pick_stopped_on_conflict(repo)
    _git(repo, "update-ref", "REBASE_HEAD", "main")       # no rebase in progress
    assert g.replay_unchanged(repo, ["one.py"]) == {"one.py"}


def test_replay_unchanged_is_empty_on_a_git_error(repo, monkeypatch):
    _pick_stopped_on_conflict(repo)
    assert g.replay_unchanged(repo, ["one.py"]) == {"one.py"}      # control
    real = g._git

    def broken(root, *args):
        if "ls-tree" in args:
            raise RuntimeError("git ls-tree: boom")
        return real(root, *args)
    monkeypatch.setattr(g, "_git", broken)
    assert g.replay_unchanged(repo, ["one.py"]) == set()
    monkeypatch.setattr(g, "_git", real)
    assert g.replay_unchanged(repo.parent / "not-a-repo", ["one.py"]) == set()


def test_a_replay_path_where_head_differs_from_the_parent_is_not_exempt(repo):
    """Ruling 2: a pick must not overwrite this branch's edit. This branch changed
    cv.py, so HEAD's entry differs from the picked commit's parent's, and the index
    holds the picked version: equal to the picked commit, and still not exempt."""
    _pick_stopped_on_conflict(repo)
    assert "cv.py" not in g.replay_unchanged(repo, ["cv.py"])


def test_a_replay_file_edited_after_the_pick_is_not_exempt(repo):
    _pick_stopped_on_conflict(repo)
    (repo / "one.py").write_text("edited after the pick\n")
    _git(repo, "add", "one.py")
    assert g.replay_unchanged(repo, ["one.py", "two.py"]) == {"two.py"}


def test_a_replay_deletion_mode_change_or_rename_target_is_not_exempt(repo):
    (repo / "gone.py").write_text("g\n")
    (repo / "old.py").write_text("v1\n" * 20)
    (repo / "run.sh").write_text("echo\n")
    (repo / "cv.py").write_text("base\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base", "--no-verify")
    _git(repo, "checkout", "-q", "-b", "side")
    _git(repo, "rm", "-q", "gone.py")
    _git(repo, "mv", "old.py", "new.py")
    (repo / "run.sh").chmod(0o755)
    (repo / "cv.py").write_text("side\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "pick", "--no-verify")
    sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
    assert _git(repo, "ls-tree", sha, "run.sh").stdout.startswith("100755")
    _git(repo, "checkout", "-q", "-b", "work", "main")
    (repo / "cv.py").write_text("work\n")
    _git(repo, "commit", "-q", "-am", "work", "--no-verify")
    assert _git(repo, "cherry-pick", sha, check=False).returncode != 0
    staged = ["gone.py", "old.py", "new.py", "run.sh"]
    assert g.replay_unchanged(repo, staged) == set()


def test_decide_drops_the_replay_set_unless_a_binding_holds(tmp_path, cfg):
    t = _main_transcript(cfg)
    t.write_text(_record("Bash", {"command": "git cherry-pick abc"}) + "\n")
    kw = dict(session_id=SID, transcripts=[t], peers=[], root=tmp_path,
              replayed={"a.py"})
    v = g.decide(["a.py"], **kw)
    assert v.blocked and v.paths == ["a.py"]       # ran a pick, but not of this commit
    assert not g.decide(["a.py"], replay_continue=True, **kw).blocked


def test_a_replay_continue_cannot_pass_a_path_outside_the_replay_set(tmp_path, cfg):
    t = _main_transcript(cfg)
    t.write_text(_record("Bash", {"command": "git status"}) + "\n")
    v = g.decide(["a.py", "b.py"], session_id=SID, transcripts=[t], peers=[],
                 root=tmp_path, replayed={"a.py"}, replay_continue=True)
    assert v.blocked and v.paths == ["b.py"]


@pytest.mark.parametrize("chain,expected", [
    ({30: (20, "/bin/sh .git/hooks/pre-commit"),
      20: (10, "/usr/libexec/git-core/git commit --no-edit --cleanup=strip"),
      10: (5, "git cherry-pick --continue"), 5: (1, "zsh")}, True),
    ({30: (20, "/bin/sh .git/hooks/pre-commit"), 20: (10, "git commit --no-edit"),
      10: (5, "/usr/bin/git rebase --continue"), 5: (1, "zsh")}, True),
    ({30: (20, "/bin/sh .git/hooks/pre-commit"),
      20: (10, "git -C /r cherry-pick --continue"), 10: (1, "zsh")}, True),
    ({30: (20, "/bin/sh .git/hooks/pre-commit"), 20: (10, "git commit -a -m x"),
      10: (1, "zsh")}, False),
    ({30: (20, "/bin/sh .git/hooks/pre-commit"), 20: (10, "git cherry-pick --abort"),
      10: (1, "zsh")}, False),
    ({30: (20, "/bin/sh .git/hooks/pre-commit"), 20: (10, "git merge --continue"),
      10: (1, "zsh")}, False),
    ({30: (20, "/bin/sh .git/hooks/pre-commit"), 20: (10, "mygit cherry-pick --continue"),
      10: (1, "zsh")}, False),
    ({30: (20, "/bin/sh .git/hooks/pre-commit"),
      20: (10, "echo git cherry-pick --continue"), 10: (1, "zsh")}, False),
    ({}, False),
])
def test_invoking_replay_continue_reads_the_process_chain(chain, expected):
    assert g.invoking_replay_continue(30, run=_Ps(chain)) is expected


def test_invoking_replay_continue_is_false_when_ps_fails():
    def boom(argv, **kw):
        raise OSError("no ps")
    assert g.invoking_replay_continue(30, run=boom) is False


def test_a_real_cherry_pick_continue_is_seen_from_the_hook(repo, cfg):
    """The process chain measured on git 2.53: hook <- git commit <- git cherry-pick
    --continue. Without (B) this commit would be refused: the session ran no pick."""
    _pick_stopped_on_conflict(repo)
    _write_main(cfg, _record("Bash", {"command": "git checkout --theirs -- cv.py"}))
    r = _continue(repo, cfg)
    assert r.returncode == 0, r.stderr


# ------------------------------------------------------- owner `!` commands (ruling 3)

def _claims_of(tmp_path, *records):
    f = tmp_path / "t.jsonl"
    f.write_text("\n".join(records) + "\n")
    return g.session_claims([f])


def test_an_owner_bang_command_is_read_as_a_command(tmp_path):
    c = _claims_of(tmp_path, _owner_bang("git add tools/x.py"))
    assert c.commands == ["git add tools/x.py"]


def test_an_owner_bang_command_in_a_text_block_is_read_as_a_command(tmp_path):
    rec = json.dumps({"type": "user", "message": {"role": "user", "content": [
        {"type": "text", "text": "<bash-input>git add tools/x.py</bash-input>"}]}})
    assert _claims_of(tmp_path, rec).commands == ["git add tools/x.py"]


def test_a_subagent_records_bash_input_is_not_an_owner_command(tmp_path):
    """Fable r1 F2: a subagent transcript opens with a user record holding the prompt
    the assistant wrote; Claude Code marks every subagent record isSidechain."""
    rec = json.dumps({"type": "user", "isSidechain": True, "message": {
        "role": "user", "content": "<bash-input>git add tools/x.py</bash-input>"}})
    assert _claims_of(tmp_path, rec).commands == []
    rec = json.dumps({"type": "user", "isSidechain": False, "message": {
        "role": "user", "content": "<bash-input>git add tools/x.py</bash-input>"}})
    assert _claims_of(tmp_path, rec).commands == ["git add tools/x.py"]


def test_an_owner_bang_command_attributes_its_paths_like_a_bash_call(tmp_path):
    f = tmp_path / "t.jsonl"
    f.write_text(_owner_bang("git checkout --theirs -- tools/x.py") + "\n")
    v = g.decide(["tools/x.py"], session_id=SID, transcripts=[f], peers=[],
                 root=tmp_path)
    assert not v.blocked


@pytest.mark.parametrize("rec", [
    # a tool_result that quotes the tags (output of a command this session ran)
    {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "x",
         "content": "<bash-input>git add tools/x.py</bash-input>"}]}},
    {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "x", "content": [
            {"type": "text", "text": "<bash-input>git add tools/x.py</bash-input>"}]}]}},
    # assistant text holding the tags
    {"type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "text", "text": "<bash-input>git add tools/x.py</bash-input>"}]}},
    {"type": "assistant", "message": {
        "role": "assistant", "content": "<bash-input>git add tools/x.py</bash-input>"}},
    # a peer's cross-session message, or a prompt, that quotes the tags mid-text
    {"type": "user", "message": {"role": "user", "content": (
        "Another Claude session sent a message: "
        "<bash-input>git add tools/x.py</bash-input>")}},
    {"type": "user", "message": {"role": "user", "content": [
        {"type": "text", "text": "see <bash-input>git add tools/x.py</bash-input>"}]}},
    # a copy of the API request, not the owner's input record
    {"type": "api-request-blob", "message": {"role": "user", "content": [
        {"type": "text", "text": "<bash-input>git add tools/x.py</bash-input>"}]}},
])
def test_bash_input_outside_an_owner_input_record_does_not_count(tmp_path, rec):
    c = _claims_of(tmp_path, json.dumps(rec))
    assert c.commands == [] and c.edited == set()


def test_a_rebase_head_left_behind_by_a_finished_rebase_gives_no_exemption(repo, cfg):
    """git leaves REBASE_HEAD after a rebase that stopped on a conflict finishes (3 such
    worktrees on this machine, 2026-11-30). Only a rebase in progress (rebase-merge or
    rebase-apply present) is a replay."""
    (repo / "c.py").write_text("base\n")
    _git(repo, "add", "c.py")
    _git(repo, "commit", "-q", "-m", "base", "--no-verify")
    _git(repo, "checkout", "-q", "-b", "topic")
    (repo / "c.py").write_text("topic\n")
    (repo / "one.py").write_text("one\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "topic", "--no-verify")
    _git(repo, "checkout", "-q", "main")
    (repo / "c.py").write_text("main\n")
    _git(repo, "commit", "-q", "-am", "main", "--no-verify")
    _git(repo, "checkout", "-q", "topic")
    assert _git(repo, "rebase", "main", check=False).returncode != 0
    (repo / "c.py").write_text("topic\n")
    _git(repo, "add", "c.py")
    _git(repo, "rebase", "--continue", env={"GIT_EDITOR": "true"})
    assert _git(repo, "rev-parse", "-q", "--verify", "REBASE_HEAD").returncode == 0
    _git(repo, "reset", "-q", "--hard", "main")
    _git(repo, "checkout", "REBASE_HEAD", "--", "one.py")          # the peer
    assert g.replay_unchanged(repo, ["one.py"]) == set()
    _write_main(cfg, _record("Bash", {"command": "git rebase main"}),
                _record("Bash", {"command": "git commit -m x"}))
    r = _git(repo, "commit", "-m", "x", env=_env(cfg), check=False)
    assert r.returncode != 0 and "one.py" in r.stderr


# ------------------------------- mutation survivors of run 1 on 74180099 (2026-11-30)

@pytest.mark.parametrize("content", [None, 7, {"text": "<bash-input>x</bash-input>"}])
def test_a_user_record_with_content_of_another_type_names_nothing(tmp_path, content):
    """A user record whose content is neither a string nor a list adds no command and
    does not crash the reading of the rest."""
    rec = json.dumps({"type": "user", "message": {"role": "user", "content": content}})
    assert g.owner_commands(json.loads(rec), json.loads(rec)["message"], content) == []
    c = _claims_of(tmp_path, rec, _owner_bang("git add tools/x.py"))
    assert c.commands == ["git add tools/x.py"]


def test_an_empty_pick_record_beside_a_stopped_rebase_is_ignored(repo):
    """An empty CHERRY_PICK_HEAD file names nothing; the rebase's own record still
    decides the replayed commit."""
    _rebase_stopped_on_conflict(repo)
    (repo / ".git" / "CHERRY_PICK_HEAD").write_text("")
    assert g.replay_unchanged(repo, ["one.py"]) == {"one.py"}


@pytest.mark.parametrize("words", [["git"], ["git", "--no-pager"], ["git", "-p", "-c", "a=b"]])
def test_git_with_only_global_options_has_no_subcommand(words):
    assert g._git_invocation(words) == ("", [])
    assert g._git_subcommand(words) == ""


def test_object_name_is_empty_for_a_word_that_is_not_an_object_name(repo):
    sha = _pick_stopped_on_conflict(repo)
    assert g._object_name(repo, "side") == ""
    assert g._object_name(repo, sha[:6]) == ""
    assert g._object_name(repo, sha[:7]) == sha                  # control


@pytest.mark.parametrize("cmd", ["git cherry-pick -X {sha}", "git cherry-pick -m {sha}",
                                 "git cherry-pick --strategy {sha} main"])
def test_an_options_value_is_never_read_as_the_picked_commit(repo, cmd):
    sha = _pick_stopped_on_conflict(repo)
    assert g.named_pick([cmd.format(sha=sha)], repo, sha) is False
    assert g.named_pick([f"git cherry-pick -X ours {sha}"], repo, sha) is True   # control


def test_a_process_chain_longer_than_the_walk_returns_false():
    chain = {p: (p - 1, "zsh") for p in range(2, 40)}
    assert g.invoking_replay_continue(30, run=_Ps(chain)) is False


def test_picked_or_empty_is_an_empty_string_on_a_git_error(tmp_path):
    assert g._picked_or_empty(tmp_path / "not-a-repo") == ""
# ------------------------------------------------------------ stale-review note (S12)
# Rule feedback_a_commit_stales_every_review_on_the_push_range (13 fires): a commit that
# changes a reviewed file voids that review, and the writer learned it at push time, then
# re-reviewed one path per round. The note names every staled path and every other path
# the push gate still needs, at commit time, and never changes the exit code. Each test
# runs the real cross_model_gate (beside the guard) on a throwaway repo and ledger.

A, B, C = "framework/a.md", "framework/b.md", "framework/c.md"   # tier 2: two families


@pytest.fixture
def gate(monkeypatch):
    """The gate module the note loads, with the Fable windows closed, so a row of one
    outside family does not cover a tier-2 path by itself."""
    gm = g._load_gate()
    assert gm is not None
    import datetime
    monkeypatch.setattr(gm, "FABLE_SOLE_UNTIL", datetime.date(2000, 1, 1))
    monkeypatch.setattr(gm, "FABLE_STANDIN_UNTIL", datetime.date(2000, 1, 1))
    return gm


@pytest.fixture
def reviewed(tmp_path, gate):
    """main holds a and b; branch `work` changes both and is reviewed at its tip by two
    outside families (openai, xai)."""
    root = tmp_path / "rv"
    (root / "framework").mkdir(parents=True)
    (root / "tools").mkdir()
    _git(root, "init", "-q", "-b", "main")
    for p in (A, B):
        (root / p).write_text("v0\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base", "--no-verify")
    _git(root, "checkout", "-q", "-b", "work")
    for p in (A, B):
        (root / p).write_text("v1\n")
    _git(root, "commit", "-q", "-am", "work", "--no-verify")
    _review(root, [A, B], ["openai", "xai"])
    return root


def _review(root, paths, families, tree=None):
    tree = tree or _git(root, "rev-parse", "HEAD^{tree}").stdout.strip()
    with open(root / "tools" / ".cross-model-ledger.jsonl", "a", encoding="utf-8") as fh:
        for fam in families:
            fh.write(json.dumps({"tree": tree, "paths": paths, "family": fam,
                                 "model": fam, "verified": True,
                                 "recorded": "2026-11-29T12:00:00+00:00"}) + "\n")


def _stage(root, path, text):
    (root / path).parent.mkdir(parents=True, exist_ok=True)
    (root / path).write_text(text)
    _git(root, "add", "--", path)


def test_note_names_the_reviewed_file_a_fix_commit_changes(reviewed):
    _stage(reviewed, A, "v2\n")
    note = g.stale_review_note(reviewed)
    assert "stales the review of 1 path(s)" in note, note
    assert f"    {A}" in note and B not in note
    assert "openai, xai" in note
    assert f"--paths {A} ..." in note


def test_note_lists_every_path_the_gate_needs_so_one_round_covers_them(reviewed):
    """Fires 4, 10a, 11: the re-review named only the staled file, and the next push
    refused the new one. One command for all of them."""
    _stage(reviewed, A, "v2\n")
    _stage(reviewed, C, "new\n")
    note = g.stale_review_note(reviewed)
    assert "also needs 1 path(s)" in note and f"    {C}" in note, note
    assert f"--paths {A} {C} ..." in note


def test_a_merge_of_main_judges_the_range_from_main_not_from_the_old_base(reviewed):
    """main moves on (z.md); the merge commit also edits a.md. a.md is staled; z.md came
    from main, is outside the push range, and is not listed."""
    _git(reviewed, "checkout", "-q", "main")
    _stage(reviewed, "framework/z.md", "main\n")
    _git(reviewed, "commit", "-q", "-m", "main moves", "--no-verify")
    _git(reviewed, "checkout", "-q", "work")
    _git(reviewed, "merge", "-q", "--no-commit", "--no-ff", "main")
    _stage(reviewed, A, "v2\n")
    note = g.stale_review_note(reviewed)
    assert f"    {A}" in note, note
    assert "z.md" not in note


def test_no_ledger_no_note(reviewed):
    (reviewed / "tools" / ".cross-model-ledger.jsonl").unlink()
    _stage(reviewed, A, "v2\n")
    assert g.stale_review_note(reviewed) == ""


def test_a_commit_that_leaves_every_reviewed_blob_alone_stales_nothing(reviewed):
    """The review's tree differs from the new tree, but a.md and b.md are unchanged, so
    blob coverage still holds. Keying on the tree alone would report both."""
    _stage(reviewed, "notes.txt", "unrelated\n")
    assert g.stale_review_note(reviewed) == ""


def test_a_new_tree_that_is_itself_reviewed_stales_nothing(reviewed):
    _stage(reviewed, A, "v2\n")
    new = _git(reviewed, "write-tree").stdout.strip()
    _review(reviewed, [A, B], ["openai", "xai"], tree=new)
    assert g.stale_review_note(reviewed) == ""


def test_a_range_the_gate_does_not_require_has_no_note(tmp_path, gate):
    root = tmp_path / "small"
    (root / "tools").mkdir(parents=True)
    _git(root, "init", "-q", "-b", "main")
    (root / "tools" / "x.py").write_text("a = 1\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base", "--no-verify")
    _git(root, "checkout", "-q", "-b", "work")
    (root / "tools" / "x.py").write_text("a = 2\n")
    _git(root, "commit", "-q", "-am", "small", "--no-verify")
    _review(root, ["tools/x.py"], ["openai"])
    _stage(root, "tools/x.py", "a = 3\n")
    assert g.stale_review_note(root) == ""


def test_coverage_HEAD_never_had_is_not_reported_as_staled(tmp_path, gate):
    """One outside family on a tier-2 path is not coverage, before or after."""
    root = tmp_path / "one"
    (root / "framework").mkdir(parents=True)
    (root / "tools").mkdir()
    _git(root, "init", "-q", "-b", "main")
    (root / A).write_text("v0\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base", "--no-verify")
    _git(root, "checkout", "-q", "-b", "work")
    (root / A).write_text("v1\n")
    _git(root, "commit", "-q", "-am", "work", "--no-verify")
    _review(root, [A], ["openai"])
    _stage(root, A, "v2\n")
    assert g.stale_review_note(root) == ""


def test_an_error_gives_one_line_and_never_raises(reviewed, gate, monkeypatch):
    def boom(_root):
        raise OSError("ledger unreadable")
    monkeypatch.setattr(gate, "read_gate_ledger", boom)
    _stage(reviewed, A, "v2\n")
    note = g.stale_review_note(reviewed)
    assert note == "(stale-review note skipped: ledger unreadable)\n", note


def test_a_repo_with_no_main_has_no_push_range_and_no_note(reviewed):
    _stage(reviewed, A, "v2\n")
    _git(reviewed, "branch", "-q", "-m", "main", "trunk")      # no main, no origin/main
    assert g.stale_review_note(reviewed) == ""


def test_main_passes_when_the_note_errors(reviewed, gate, monkeypatch, capsys):
    monkeypatch.delenv(g.SESSION_ENV, raising=False)
    monkeypatch.setattr(gate, "read_gate_ledger", lambda _r: 1 / 0)
    _stage(reviewed, A, "v2\n")
    assert g.main(["--repo-root", str(reviewed)]) == 0
    assert "stale-review note skipped" in capsys.readouterr().err


def test_a_checkout_without_the_gate_is_silent(monkeypatch, reviewed):
    monkeypatch.setattr(g, "_load_gate", lambda: None)
    _stage(reviewed, A, "v2\n")
    assert g.stale_review_note(reviewed) == ""


def test_main_prints_the_note_and_still_passes(reviewed, monkeypatch, capsys):
    monkeypatch.delenv(g.SESSION_ENV, raising=False)           # not a session: passes
    _stage(reviewed, A, "v2\n")
    assert g.main(["--repo-root", str(reviewed)]) == 0
    assert "stales the review of 1 path(s)" in capsys.readouterr().err


def test_note_coverage_agrees_with_the_push_gate(reviewed, gate):
    """coverage_at repeats check()'s exact-tree branch; this keeps them in step."""
    base = _git(reviewed, "merge-base", "main", "HEAD").stdout.strip()
    changes = g._numstat(reviewed, base, "HEAD")
    rows = gate.read_gate_ledger(reviewed)[0]
    for families, blocked in ((["openai", "xai"], False), (["openai"], True)):
        (reviewed / "tools" / ".cross-model-ledger.jsonl").unlink()
        _review(reviewed, [A, B], families)
        rows = gate.read_gate_ledger(reviewed)[0]
        cov = g.coverage_at(gate, reviewed, rows, "HEAD", {A, B})
        covered = all(gate.families_cover(cov.get(p, set()), 2, [], p, []) for p in (A, B))
        assert gate.check(reviewed, changes, 0, tip="HEAD").blocked is blocked
        assert covered is not blocked


# --- job 5 mutation gaps (279926e8): the stale-review note ------------------------------

def test_a_checkout_with_no_gate_file_loads_no_gate(monkeypatch):
    """_load_gate must not try the import when cross_model_gate.py is absent beside it."""
    real = os.path.isfile
    monkeypatch.setattr(g.os.path, "isfile",
                        lambda p: False if p.endswith("cross_model_gate.py") else real(p))
    monkeypatch.setitem(sys.modules, "cross_model_gate", None)   # an import would raise
    assert g._load_gate() is None


def test_push_base_with_incomparable_bases_falls_back_to_the_first(tmp_path):
    """main merged two side branches; HEAD sits on one, MERGE_HEAD on the other. Neither
    base contains the other, so the first (HEAD's) is the push base."""
    root = tmp_path / "cc"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    (root / "f").write_text("0\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "root", "--no-verify")
    for side in ("a", "b"):
        _git(root, "checkout", "-q", "-b", side, "main")
        (root / side).write_text(side + "\n")
        _git(root, "add", "-A")
        _git(root, "commit", "-q", "-m", side, "--no-verify")
    _git(root, "checkout", "-q", "main")
    _git(root, "merge", "-q", "--no-ff", "-m", "merge a b", "a", "b")
    tip_a = _git(root, "rev-parse", "a").stdout.strip()
    tip_b = _git(root, "rev-parse", "b").stdout.strip()
    _git(root, "checkout", "-q", "a")
    merge_head = root / _git(root, "rev-parse", "--git-path", "MERGE_HEAD").stdout.strip()
    merge_head.write_text(tip_b + "\n")
    assert g._push_base(root) == tip_a


def test_coverage_at_reports_only_the_required_paths(reviewed, gate):
    rows = gate.read_gate_ledger(reviewed)[0]
    cov = g.coverage_at(gate, reviewed, rows, "HEAD", {A})
    assert set(cov) == {A}


def test_a_note_with_nothing_else_needed_has_no_also_line_and_asks_for_one_round(reviewed):
    _stage(reviewed, A, "v2\n")
    note = g.stale_review_note(reviewed)
    assert "also needs" not in note, note
    assert "Re-review all of them in one round before the push:" in note


def test_a_waived_commit_still_prints_the_note(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv(g.WAIVE_ENV, "test reason")
    monkeypatch.setattr(g, "staged_paths", lambda root: ["x"])
    monkeypatch.setattr(g, "decide", lambda *a, **k: g.Verdict(True, ["x"], "attribution"))
    monkeypatch.setattr(g, "record_waiver", lambda *a: tmp_path / "log")
    monkeypatch.setattr(g, "stale_review_note", lambda root: "NOTE-SENTINEL\n")
    monkeypatch.setattr(g, "merged_unchanged", lambda root, staged: [])
    monkeypatch.setattr(g, "invoking_commit_command", lambda pid: "")
    monkeypatch.setattr(g, "commit_pathspecs", lambda cmd, idx: None)
    monkeypatch.delenv(g.SESSION_ENV, raising=False)
    assert g.main(["--repo-root", str(tmp_path)]) == 0
    err = capsys.readouterr().err
    assert "WAIVED: test reason" in err and "NOTE-SENTINEL" in err


def test_the_note_loads_the_gate_when_python_runs_isolated(reviewed):
    """`python3 -I` leaves the script's directory off sys.path; _load_gate adds it, or the
    import fails and the note is skipped (orchestration.md precedent, the -I entry test)."""
    _stage(reviewed, A, "v2\n")
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("GIT_") and k not in (g.SESSION_ENV, g.WAIVE_ENV)}
    r = subprocess.run([sys.executable, "-I", str(Path(g.__file__)), "--repo-root", str(reviewed)],
                       cwd="/", env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "note skipped" not in r.stderr, r.stderr
    assert "stales the review of 1 path(s)" in r.stderr, r.stderr


# ------------------------------------------------------------ open-branch overlap note
# D4 (orchestration.md 2026-11-17): a branch was cut by hand to change a file another open
# branch had already changed, and nobody was told. The note says so at the first commit of
# that file. It never changes a verdict or an exit code.

@pytest.fixture
def overlapping(repo):
    """Branch `first-try` already changes seed.txt; `second-try` is about to commit it."""
    _git(repo, "checkout", "-q", "-b", "first-try")
    (repo / "seed.txt").write_text("first\n")
    _git(repo, "commit", "-q", "-am", "first", "--no-verify")
    _git(repo, "checkout", "-q", "-b", "second-try", "main")
    (repo / "seed.txt").write_text("second\n")
    _git(repo, "add", "seed.txt")
    return repo


def _break_prior_art(monkeypatch, how):
    import prior_art
    if how == "raises":
        monkeypatch.setattr(prior_art, "commit_note", lambda *a: 1 / 0)
    elif how == "missing":
        real = os.path.isfile
        monkeypatch.setattr(g.os.path, "isfile",
                            lambda p: False if str(p).endswith("prior_art.py") else real(p))
    elif how == "does not import":
        monkeypatch.setitem(sys.modules, "prior_art", None)
    elif how == "times out":
        monkeypatch.setattr(g, "OVERLAP_SECONDS", 0)


@pytest.mark.parametrize("how", ["works", "raises", "missing", "does not import",
                                 "times out"])
@pytest.mark.parametrize("outcome, code", [("allowed", 0), ("waived", 0), ("blocked", 1)])
def test_the_overlap_note_never_changes_the_exit_code(overlapping, cfg, monkeypatch, capsys,
                                                      outcome, code, how):
    named = "git add seed.txt" if outcome == "allowed" else "git add -A"
    _session(monkeypatch, cfg, _record("Bash", {"command": named}))
    if outcome == "waived":
        monkeypatch.setenv(g.WAIVE_ENV, "landing it on purpose")
    _break_prior_art(monkeypatch, how)
    assert g.main(["--repo-root", str(overlapping)]) == code
    err = capsys.readouterr().err
    assert ("BLOCKED" in err) is (outcome == "blocked")
    assert ("WAIVED" in err) is (outcome == "waived")
    if outcome == "blocked":
        assert "first-try" not in err and "open-branch overlap" not in err
    elif how == "works":
        assert "    first-try: seed.txt\n" in err
        assert "not checked" not in err
    else:
        lines = [ln for ln in err.splitlines() if "open-branch overlap not checked" in ln]
        assert len(lines) == 1 and len(lines[0]) <= 200
        assert "first-try" not in err


def test_no_overlap_prints_nothing(overlapping, capsys, monkeypatch):
    monkeypatch.delenv(g.SESSION_ENV, raising=False)
    _git(overlapping, "branch", "-q", "-D", "first-try")
    assert g.main(["--repo-root", str(overlapping)]) == 0
    assert capsys.readouterr().err == ""


def test_a_merge_in_progress_gets_no_overlap_note(overlapping):
    """The staged set of a merge is the other side's files, not work being started."""
    assert "first-try" in g.overlap_note(overlapping, ["seed.txt"])
    head = overlapping / _git(overlapping, "rev-parse", "--git-path",
                              "MERGE_HEAD").stdout.strip()
    head.write_text(_git(overlapping, "rev-parse", "main").stdout)
    assert g.overlap_note(overlapping, ["seed.txt"]) == ""


def test_a_closed_stderr_does_not_block_the_commit(overlapping, monkeypatch):
    monkeypatch.delenv(g.SESSION_ENV, raising=False)

    class Closed:
        def write(self, text):
            if text:
                raise BrokenPipeError("closed")

        def flush(self):
            pass
    monkeypatch.setattr(g.sys, "stderr", Closed())
    assert g.main(["--repo-root", str(overlapping)]) == 0


def test_a_real_commit_in_a_linked_worktree_prints_the_note(overlapping, tmp_path):
    """Through git and the tracked hook, with the environment git gives a hook."""
    for name in ("prior_art.py", "vault_paths.py", "count_report.py", "outside_text.py"):
        (overlapping / "tools" / name).write_bytes((REPO_ROOT / "tools" / name).read_bytes())
    _git(overlapping, "checkout", "-q", "main", "--", "seed.txt")
    _git(overlapping, "add", "tools")
    _git(overlapping, "commit", "-q", "-m", "tools", "--no-verify")
    wt = tmp_path / "linked"
    _git(overlapping, "worktree", "add", "-q", "-b", "third-try", str(wt))
    (wt / "seed.txt").write_text("third\n")
    r = _git(wt, "commit", "-m", "third", "--", "seed.txt")
    assert "    first-try: seed.txt\n" in r.stderr, r.stderr
    assert _committed(wt) == ["seed.txt"]


def test_the_overlap_note_works_when_python_runs_isolated(overlapping):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("GIT_") and k not in (g.SESSION_ENV, g.WAIVE_ENV)}
    r = subprocess.run([sys.executable, "-I", str(GUARD), "--repo-root", str(overlapping)],
                       cwd="/", env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "    first-try: seed.txt\n" in r.stderr, r.stderr


def test_the_overlap_note_finds_prior_art_without_the_stale_review_note(overlapping):
    """main() prints the stale-review note first, and that one adds tools/ to sys.path only
    when the checkout has a cross_model_gate.py, so the overlap note adds it itself."""
    code = ("import runpy, sys; from pathlib import Path; "
            "note = runpy.run_path(sys.argv[1])['overlap_note']; "
            "print(note(Path(sys.argv[2]), ['seed.txt']))")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    r = subprocess.run([sys.executable, "-I", "-c", code, str(GUARD), str(overlapping)],
                       cwd="/", env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "    first-try: seed.txt\n" in r.stdout, r.stdout
