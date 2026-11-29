"""Tests for tools/explain_block.py: find the last hook block in a session transcript and
map it to its docs/guardrails/ page.

Fixtures are synthetic transcripts built in tmp_path, shaped like Claude Code's session
JSONL (a `type: user` record whose message content holds a `tool_result` with
`is_error: true` and the text `<Event>:<Tool> hook error: [<command>]: <message>`).
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))

import explain_block as eb  # noqa: E402

SCRIPT = REPO_ROOT / "tools" / "explain_block.py"
GUARDRAILS = REPO_ROOT / "docs" / "guardrails"


def _block_text(hook: str, event: str = "PreToolUse", tool: str = "Bash", msg: str = "BLOCKED: reason") -> str:
    return (
        f"{event}:{tool} hook error: [PYTHONIOENCODING=utf-8 python3 "
        f"$CLAUDE_PROJECT_DIR/tools/{hook}.py]: {msg}"
    )


def _result_record(text: str, is_error: bool = True, rtype: str = "user", as_list: bool = False) -> dict:
    content = [{"type": "text", "text": text}] if as_list else text
    return {
        "type": rtype,
        "message": {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "t1", "is_error": is_error, "content": content}],
        },
    }


def _write(tmp_path: Path, records: list[dict], name: str = "s.jsonl") -> Path:
    p = tmp_path / name
    with open(p, "w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r) + "\n")
        f.write("{not json\n")  # a torn last line is skipped, never fatal
    return p


# --- parsing -------------------------------------------------------------------------

def test_parse_block_names_hook_event_tool_and_message():
    got = eb.parse_block(_block_text("check_bare_python", "PreToolUse", "Bash", "BLOCKED: use python3"))
    assert got == {
        "hook": "check_bare_python",
        "event": "PreToolUse",
        "tool": "Bash",
        "message": "BLOCKED: use python3",
    }


def test_parse_block_handles_mcp_tool_names_with_underscores():
    got = eb.parse_block(_block_text("check_gmail_read_mcp", tool="mcp__claude_ai_Gmail__search_threads"))
    assert got["hook"] == "check_gmail_read_mcp"
    assert got["tool"] == "mcp__claude_ai_Gmail__search_threads"


def test_parse_block_returns_none_for_ordinary_error():
    assert eb.parse_block("Exit code 1\nzsh: command not found: foo") is None


def test_parse_block_returns_none_when_command_names_no_check_script():
    assert eb.parse_block("PreToolUse:Bash hook error: [echo hi]: BLOCKED") is None


# --- finding the last block -----------------------------------------------------------

def test_last_block_returns_the_newest_block(tmp_path):
    p = _write(tmp_path, [
        _result_record(_block_text("check_bare_python")),
        _result_record("ordinary output", is_error=False),
        _result_record(_block_text("check_draft_voice")),
        _result_record("Exit code 1", is_error=True),
    ])
    assert eb.last_block(p)["hook"] == "check_draft_voice"


def test_last_block_reads_list_shaped_content(tmp_path):
    p = _write(tmp_path, [_result_record(_block_text("check_email_via_skill"), as_list=True)])
    assert eb.last_block(p)["hook"] == "check_email_via_skill"


def test_last_block_ignores_non_user_records(tmp_path):
    # api-request-blob records repeat earlier tool results; they are not new blocks.
    p = _write(tmp_path, [
        _result_record(_block_text("check_bare_python")),
        _result_record(_block_text("check_draft_voice"), rtype="api-request-blob"),
    ])
    assert eb.last_block(p)["hook"] == "check_bare_python"


def test_last_block_ignores_successful_results_quoting_a_block(tmp_path):
    p = _write(tmp_path, [
        _result_record(_block_text("check_bare_python")),
        _result_record(_block_text("check_draft_voice"), is_error=False),
    ])
    assert eb.last_block(p)["hook"] == "check_bare_python"


def test_last_block_none_when_session_has_no_block(tmp_path):
    p = _write(tmp_path, [_result_record("Exit code 1", is_error=True)])
    assert eb.last_block(p) is None


# --- mapping to pages -----------------------------------------------------------------

def test_explain_links_the_page_for_a_mapped_hook(tmp_path):
    p = _write(tmp_path, [_result_record(_block_text("check_bare_python"))])
    out = eb.explain(p)
    assert out["status"] == "block"
    assert out["hook"] == "check_bare_python"
    assert out["page"] == "docs/guardrails/check_bare_python.md"
    assert out["page_exists"] is True


def test_explain_unmapped_hook_points_to_hooks_index(tmp_path):
    p = _write(tmp_path, [_result_record(_block_text("check_not_a_real_hook"))])
    out = eb.explain(p)
    assert out["status"] == "block"
    assert out["page"] is None
    assert out["index"] == "docs/hooks.md"


def test_explain_no_block(tmp_path):
    p = _write(tmp_path, [_result_record("fine", is_error=False)])
    assert eb.explain(p)["status"] == "no_block"


# --- the one definition: map and pages agree ------------------------------------------

def test_every_mapped_hook_has_a_page():
    missing = [h for h in eb.GUARDRAIL_PAGES if not (REPO_ROOT / eb.page_for(h)).is_file()]
    assert missing == []


def test_every_page_is_mapped():
    pages = {p.stem for p in GUARDRAILS.glob("*.md")}
    unmapped = pages - set(eb.GUARDRAIL_PAGES) - set(eb.NON_HOOK_PAGES)
    assert unmapped == set()


def test_every_mapped_hook_is_a_real_check_script():
    absent = [h for h in eb.GUARDRAIL_PAGES if not (REPO_ROOT / "tools" / f"{h}.py").is_file()]
    assert absent == []


def test_page_name_resolves_from_hook_name():
    assert eb.page_for("check_draft_voice") == "docs/guardrails/check_draft_voice.md"


# --- CLI ------------------------------------------------------------------------------

def test_cli_prints_json_for_explicit_transcript(tmp_path):
    p = _write(tmp_path, [_result_record(_block_text("check_bare_python"))])
    r = subprocess.run(
        [sys.executable, str(SCRIPT), "--transcript", str(p)],
        capture_output=True, text=True, env={"PYTHONIOENCODING": "utf-8", "PATH": "/usr/bin:/bin"},
    )
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["hook"] == "check_bare_python"
    assert out["page"] == "docs/guardrails/check_bare_python.md"


def test_cli_missing_transcript_exits_2(tmp_path):
    r = subprocess.run(
        [sys.executable, str(SCRIPT), "--transcript", str(tmp_path / "nope.jsonl")],
        capture_output=True, text=True, env={"PYTHONIOENCODING": "utf-8", "PATH": "/usr/bin:/bin"},
    )
    assert r.returncode == 2
    assert json.loads(r.stdout)["status"] == "error"


def test_newest_transcript_picks_latest_mtime(tmp_path):
    a = _write(tmp_path, [], name="a.jsonl")
    b = _write(tmp_path, [], name="b.jsonl")
    import os
    os.utime(a, (1, 1))
    os.utime(b, (2, 2))
    assert eb.newest_transcript(tmp_path) == b


def test_default_transcript_folder_follows_the_literal_repo_path(tmp_path):
    # Claude Code names a project's folder from the literal path, not the resolved one
    # (hook_runtime.claude_project_dir). Run through a symlink, the script must look in
    # the folder named after the symlinked path.
    link = tmp_path / "linked-repo"
    link.symlink_to(REPO_ROOT, target_is_directory=True)
    config = tmp_path / "claude-config"
    import os
    folder = config / "projects" / os.path.abspath(str(link)).replace("/", "-")
    folder.mkdir(parents=True)
    _write(folder, [_result_record(_block_text("check_bare_python"))], name="s.jsonl")
    r = subprocess.run(
        [sys.executable, str(link / "tools" / "explain_block.py")],
        capture_output=True, text=True,
        env={"PYTHONIOENCODING": "utf-8", "PATH": "/usr/bin:/bin", "CLAUDE_CONFIG_DIR": str(config)},
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert json.loads(r.stdout)["hook"] == "check_bare_python"


def test_default_folder_follows_the_literal_path_when_run_as_the_skill_runs_it(tmp_path):
    # /explain runs `python3 tools/explain_block.py` from the repo root. With the repo
    # opened through a symlink, Python makes __file__ absolute from getcwd(), which is the
    # resolved path; the literal path survives only in the shell's $PWD (Fable r2 F1).
    link = tmp_path / "linked-repo"
    link.symlink_to(REPO_ROOT, target_is_directory=True)
    config = tmp_path / "claude-config"
    import os
    folder = config / "projects" / os.path.abspath(str(link)).replace("/", "-")
    folder.mkdir(parents=True)
    _write(folder, [_result_record(_block_text("check_draft_weekday"))], name="s.jsonl")
    r = subprocess.run(
        [sys.executable, "tools/explain_block.py"],
        capture_output=True, text=True, cwd=str(link),
        env={"PYTHONIOENCODING": "utf-8", "PATH": "/usr/bin:/bin",
             "CLAUDE_CONFIG_DIR": str(config), "PWD": str(link)},
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert json.loads(r.stdout)["hook"] == "check_draft_weekday"


def test_claude_project_dir_env_wins_when_set(tmp_path):
    config = tmp_path / "claude-config"
    project = tmp_path / "some-project"
    project.mkdir()
    import os
    folder = config / "projects" / os.path.abspath(str(project)).replace("/", "-")
    folder.mkdir(parents=True)
    _write(folder, [_result_record(_block_text("check_network_git"))], name="s.jsonl")
    r = subprocess.run(
        [sys.executable, str(SCRIPT)],
        capture_output=True, text=True,
        env={"PYTHONIOENCODING": "utf-8", "PATH": "/usr/bin:/bin",
             "CLAUDE_CONFIG_DIR": str(config), "CLAUDE_PROJECT_DIR": str(project)},
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert json.loads(r.stdout)["hook"] == "check_network_git"


def test_torn_first_line_is_skipped(tmp_path):
    p = tmp_path / "s.jsonl"
    p.write_text("{torn\n" + json.dumps(_result_record(_block_text("check_bare_python"))) + "\n")
    assert eb.last_block(p)["hook"] == "check_bare_python"


def test_user_records_without_list_content_are_skipped(tmp_path):
    # A typed prompt is a user record whose content is a string; some records carry no
    # content at all. Neither is a tool result and neither may crash the reader.
    p = _write(tmp_path, [
        {"type": "user", "message": {"role": "user", "content": None}},
        {"type": "user", "message": "not a dict"},
        {"type": "user", "message": {"role": "user", "content": "please draft it"}},
        _result_record(_block_text("check_draft_voice")),
    ])
    assert eb.last_block(p)["hook"] == "check_draft_voice"


def test_error_result_with_no_text_content_is_not_a_block(tmp_path):
    rec = _result_record("x")
    rec["message"]["content"][0]["content"] = None
    p = _write(tmp_path, [rec])
    assert eb.last_block(p) is None


def test_main_returns_0_for_a_readable_transcript(tmp_path, capsys):
    p = _write(tmp_path, [_result_record(_block_text("check_bare_python"))])
    assert eb.main(["--transcript", str(p)]) == 0
    assert json.loads(capsys.readouterr().out)["hook"] == "check_bare_python"


def _folder_for(config, path):
    import os
    folder = config / "projects" / os.path.abspath(str(path)).replace("/", "-")
    folder.mkdir(parents=True)
    return folder


def test_stale_pwd_naming_another_directory_is_ignored(tmp_path):
    # $PWD that does not name the working directory (a stale value) must not be used.
    config = tmp_path / "claude-config"
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    _write(_folder_for(config, REPO_ROOT), [_result_record(_block_text("check_bare_python"))], name="s.jsonl")
    r = subprocess.run(
        [sys.executable, "tools/explain_block.py"],
        capture_output=True, text=True, cwd=str(REPO_ROOT),
        env={"PYTHONIOENCODING": "utf-8", "PATH": "/usr/bin:/bin",
             "CLAUDE_CONFIG_DIR": str(config), "PWD": str(elsewhere)},
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert json.loads(r.stdout)["hook"] == "check_bare_python"


def test_pwd_is_not_applied_to_a_script_outside_the_working_directory(tmp_path):
    # Working directory reached through a symlink, script run by its absolute path from
    # somewhere else: the script's own path is kept.
    other = tmp_path / "other"
    other.mkdir()
    link = tmp_path / "other-link"
    link.symlink_to(other, target_is_directory=True)
    config = tmp_path / "claude-config"
    _write(_folder_for(config, REPO_ROOT), [_result_record(_block_text("check_network_git"))], name="s.jsonl")
    r = subprocess.run(
        [sys.executable, str(SCRIPT)],
        capture_output=True, text=True, cwd=str(link),
        env={"PYTHONIOENCODING": "utf-8", "PATH": "/usr/bin:/bin",
             "CLAUDE_CONFIG_DIR": str(config), "PWD": str(link)},
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert json.loads(r.stdout)["hook"] == "check_network_git"


def test_newest_transcript_none_for_empty_dir(tmp_path):
    assert eb.newest_transcript(tmp_path) is None
