"""Tests for tools/check_gmail_read_mcp.py — gates Gmail READ MCP tools only.

Covers the pure decision (should_block) and a live exit-code smoke through main
via subprocess, including the write-tool allow-through and the override.
"""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "tools"))
import check_gmail_read_mcp as h  # noqa: E402

HOOK = os.path.join(os.path.dirname(__file__), "..", "..", "tools", "check_gmail_read_mcp.py")

READ_TOOLS = [
    "mcp__claude_ai_Gmail__search_threads",
    "mcp__claude_ai_Gmail__get_message",
    "mcp__claude_ai_Gmail__get_thread",
    "mcp__claude_ai_Gmail__list_labels",   # gated 2026-10-22: gmail_fetch.py --list-labels
]
ALLOWED_TOOLS = [
    "mcp__claude_ai_Gmail__create_draft",
    "mcp__claude_ai_Gmail__label_message",
    "mcp__claude_ai_Gmail__list_drafts",
    "Bash",
    "Read",
    None,
]


def _run(payload: object, env_extra=None) -> int:
    env = dict(os.environ)
    if env_extra:
        env.update(env_extra)
    p = subprocess.run(
        [sys.executable, HOOK],
        input=json.dumps(payload) if payload is not None else "not json",
        capture_output=True, text=True, env=env,
    )
    return p.returncode


# --- pure decision ----------------------------------------------------------
def test_should_block_read_tools():
    for t in READ_TOOLS:
        assert h.should_block(t) is True


def test_should_not_block_allowed_tools():
    for t in ALLOWED_TOOLS:
        assert h.should_block(t) is False


# --- live exit codes --------------------------------------------------------
def test_read_tools_block_exit_2():
    for t in READ_TOOLS:
        assert _run({"tool_name": t, "tool_input": {}}) == 2, t


def test_allowed_tools_pass_exit_0():
    for t in ALLOWED_TOOLS:
        payload = {"tool_name": t, "tool_input": {}} if t is not None else {"tool_input": {}}
        assert _run(payload) == 0, t


def test_bad_json_fails_open():
    assert _run(None) == 0  # "not json" on stdin


def test_override_bypasses_block():
    assert _run(
        {"tool_name": "mcp__claude_ai_Gmail__search_threads", "tool_input": {}},
        env_extra={"GMAIL_MCP_OVERRIDE": "1"},
    ) == 0


def test_list_labels_block_names_the_matching_script_command():
    p = subprocess.run([sys.executable, HOOK], capture_output=True, text=True,
                       input=json.dumps({"tool_name": "mcp__claude_ai_Gmail__list_labels",
                                         "tool_input": {}}))
    assert p.returncode == 2 and "gmail_fetch.py --list-labels" in p.stderr
    assert "--search" not in p.stderr, "a label lookup should not be pointed at search"


def test_every_gated_tool_is_routed_to_the_hook_by_the_wired_matcher():
    """GATED_READ_TOOLS and the settings.json matcher are two lists of the same tools. A
    tool added to one only (list_labels, 2026-10-22) is gated in a test and never in use."""
    import re
    settings = json.load(open(os.path.join(os.path.dirname(HOOK), "..", ".claude", "settings.json")))
    matchers = [m["matcher"] for m in settings["hooks"]["PreToolUse"]
                if any("check_gmail_read_mcp" in c["command"] for c in m["hooks"])]
    assert matchers, "the hook is not wired"
    unrouted = {t for t in h.GATED_READ_TOOLS if not any(re.fullmatch(m, t) for m in matchers)}
    assert not unrouted, f"gated in the hook but never routed to it: {sorted(unrouted)}"


def test_a_calendar_call_routed_here_by_a_stale_session_is_blocked():
    """Hooks may be read at session start, so a session that started before the
    2026-10-28 split still sends calendar tools here. Neither override lets one through."""
    for t in ("create_event", "list_events", "some_future_tool"):
        payload = {"tool_name": "mcp__claude_ai_Google_Calendar__" + t, "tool_input": {}}
        assert _run(payload, {"CALENDAR_MCP_OVERRIDE": "1"}) == 2, t
        assert _run(payload, {"GMAIL_MCP_OVERRIDE": "1"}) == 2, t
    assert _run({"tool_name": "mcp__claude_ai_Google_Calendar", "tool_input": {}}) == 0


def test_the_stale_session_block_says_why_and_how_to_fix_it():
    p = subprocess.run([sys.executable, HOOK], capture_output=True, text=True,
                       input=json.dumps({"tool_name": "mcp__claude_ai_Google_Calendar__create_event",
                                         "tool_input": {}}))
    assert p.returncode == 2
    assert "check_calendar_mcp.py" in p.stderr and "Restart the session" in p.stderr


# --- opt-in: a sent-mail search through the connector (F5, swarm-112926b S2) --
# The user sets `gmail_connector_sent_search: true` in data/email-sources.yaml
# (template examples/data/email-sources.yaml). With it on, a search_threads call whose
# query is restricted to sent mail passes; every other Gmail read still blocks.
# The hook cannot see which skill called it, so the opt-in is per user (Fable r1 F18).
SEARCH = "mcp__claude_ai_Gmail__search_threads"
SENT_ONLY = ["in:sent", "IN:SENT", "in:sent from:me", "in:sent newer_than:2y",
             "to:someone@example.com in:sent", "in:sent -label:receipts"]
NOT_SENT_ONLY = [
    "", "from:me", "in:inbox", "-in:sent", "in:sent OR in:inbox", "in:sent or in:inbox",
    "{in:sent in:inbox}", "in:sent in:inbox", "in:sent in:anywhere", "(in:sent) OR x",
    '"in:sent"', '"note in:sent here"', "label:sent", "in:sentx", "xin:sent",
]


def _config(tmp_path, text):
    p = tmp_path / "email-sources.yaml"
    p.write_text(text)
    return str(p)


def test_opt_in_reads_only_a_literal_true(tmp_path):
    assert h.read_opt_in(_config(tmp_path, "gmail_connector_sent_search: true\n")) is True
    for text in ("gmail_connector_sent_search: false\n", "gmail_connector_sent_search: yes\n",
                 "# gmail_connector_sent_search: true\n", "other_key: true\n", ""):
        assert h.read_opt_in(_config(tmp_path, text)) is False, text


def test_opt_in_missing_or_unreadable_file_is_off(tmp_path):
    assert h.read_opt_in(str(tmp_path / "absent.yaml")) is False
    assert h.read_opt_in(str(tmp_path)) is False  # a directory, not a file


def test_sent_only_queries_pass_with_opt_in():
    for q in SENT_ONLY:
        assert h.sent_search_allowed(SEARCH, {"query": q}, True) is True, q


def test_other_queries_block_even_with_opt_in():
    for q in NOT_SENT_ONLY:
        assert h.sent_search_allowed(SEARCH, {"query": q}, True) is False, q
    assert h.sent_search_allowed(SEARCH, {}, True) is False
    assert h.sent_search_allowed(SEARCH, {"query": "in:sent", "includeTrash": True}, True) is False
    assert h.sent_search_allowed(SEARCH, {"query": ["in:sent"]}, True) is False


def test_opt_in_off_allows_nothing():
    for q in SENT_ONLY:
        assert h.sent_search_allowed(SEARCH, {"query": q}, False) is False, q


def test_opt_in_covers_only_the_search_tool():
    for t in READ_TOOLS:
        if t != SEARCH:
            assert h.sent_search_allowed(t, {"query": "in:sent"}, True) is False, t


def _env(tmp_path, text):
    return {h.CONFIG_ENV: _config(tmp_path, text)}


def test_live_opt_in_on_sent_search_passes(tmp_path):
    env = _env(tmp_path, "gmail_connector_sent_search: true\n")
    assert _run({"tool_name": SEARCH, "tool_input": {"query": "in:sent newer_than:1y"}}, env) == 0


def test_live_opt_in_on_other_reads_still_block(tmp_path):
    env = _env(tmp_path, "gmail_connector_sent_search: true\n")
    assert _run({"tool_name": SEARCH, "tool_input": {"query": "in:inbox"}}, env) == 2
    for t in READ_TOOLS:
        if t != SEARCH:
            assert _run({"tool_name": t, "tool_input": {"query": "in:sent"}}, env) == 2, t


def test_live_opt_in_off_sent_search_blocks(tmp_path):
    env = _env(tmp_path, "gmail_connector_sent_search: false\n")
    assert _run({"tool_name": SEARCH, "tool_input": {"query": "in:sent"}}, env) == 2
    env = {h.CONFIG_ENV: str(tmp_path / "absent.yaml")}
    assert _run({"tool_name": SEARCH, "tool_input": {"query": "in:sent"}}, env) == 2


def test_block_message_names_the_opt_in_for_a_search():
    p = subprocess.run([sys.executable, HOOK], capture_output=True, text=True,
                       input=json.dumps({"tool_name": SEARCH, "tool_input": {"query": "x"}}))
    assert p.returncode == 2 and "gmail_connector_sent_search" in p.stderr


def test_default_config_path_is_the_repos_data_file(monkeypatch):
    monkeypatch.delenv(h.CONFIG_ENV, raising=False)
    root = os.path.abspath(os.path.join(os.path.dirname(HOOK), ".."))
    assert h.config_path() == os.path.join(root, "data", "email-sources.yaml")
