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


# F7 (Fable r1): the hook reads <repo>/data/email-sources.yaml by default, so a test
# that does not name a config would judge the user's real opt-in level. Every hook
# subprocess here gets an absent config unless the test names one.
NO_CONFIG = os.path.join(os.path.dirname(__file__), "no-such-email-sources.yaml")


def _base_env() -> dict:
    return {**os.environ, h.CONFIG_ENV: NO_CONFIG}


def _run(payload: object, env_extra=None) -> int:
    env = _base_env()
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
    p = subprocess.run([sys.executable, HOOK], capture_output=True, text=True, env=_base_env(),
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
    p = subprocess.run([sys.executable, HOOK], capture_output=True, text=True, env=_base_env(),
                       input=json.dumps({"tool_name": "mcp__claude_ai_Google_Calendar__create_event",
                                         "tool_input": {}}))
    assert p.returncode == 2
    assert "check_calendar_mcp.py" in p.stderr and "Restart the session" in p.stderr


# --- opt-in levels for the voice corpus (F5; owner ruling S2-1, 2026-11-29) ---
# data/email-sources.yaml (template examples/data/email-sources.yaml) holds one key,
# gmail_connector_access, with three values. Both opt-in levels are off by default.
#   off            every Gmail read blocks, as before
#   sent-search    a search_threads call restricted to sent mail passes
#   read-threads   that search, plus get_thread (any thread becomes readable)
# The hook cannot see which skill called it, so the level is per user (Fable r1 F18).
SEARCH = "mcp__claude_ai_Gmail__search_threads"
THREAD = "mcp__claude_ai_Gmail__get_thread"
MESSAGE = "mcp__claude_ai_Gmail__get_message"
LABELS = "mcp__claude_ai_Gmail__list_labels"
SENT_ONLY = ["in:sent", "IN:SENT", "in:sent from:me", "in:sent newer_than:2y",
             "to:someone@example.com in:sent", "in:sent -label:receipts"]
NOT_SENT_ONLY = [
    "", "from:me", "in:inbox", "-in:sent", "in:sent OR in:inbox", "in:sent or in:inbox",
    "{in:sent in:inbox}", "in:sent in:inbox", "in:sent in:anywhere", "(in:sent) OR x",
    '"in:sent"', '"note in:sent here"', "label:sent", "in:sentx", "xin:sent",
    # F5 (Fable r1): caught by the OR branch alone; no other widening token present.
    "in:sent OR from:x@example.com", "in:sent OR newer_than:1y", "in:sent or to:x@example.com",
    # Fable r2 note: caught by the brace / parenthesis branch alone (spaces keep the
    # in:sent token bare, no OR, no other in: term). "-( in:sent )" negates sent mail.
    "-( in:sent )", "( in:sent ) from:x@example.com", "{ in:sent from:x@example.com }",
]
OFF, L1, L2 = "off", "sent-search", "read-threads"


def _config(tmp_path, text):
    p = tmp_path / "email-sources.yaml"
    p.write_text(text)
    return str(p)


def test_level_values_are_the_three_documented_strings():
    assert (h.LEVEL_OFF, h.LEVEL_SENT_SEARCH, h.LEVEL_READ_THREADS) == (OFF, L1, L2)


def test_access_level_reads_only_an_exact_value(tmp_path):
    for value, level in (("off", OFF), ("sent-search", L1), ("read-threads", L2)):
        assert h.read_access_level(_config(tmp_path, f"gmail_connector_access: {value}\n")) == level
    assert h.read_access_level(_config(tmp_path, "gmail_connector_access: read-threads  # both\n")) == L2
    for text in ("gmail_connector_access: true\n", "gmail_connector_access: Sent-Search\n",
                 "gmail_connector_access: yes\n", "# gmail_connector_access: read-threads\n",
                 "other_key: sent-search\n", "gmail_connector_sent_search: true\n", ""):
        assert h.read_access_level(_config(tmp_path, text)) == OFF, text


def test_access_level_missing_or_unreadable_file_is_off(tmp_path):
    assert h.read_access_level(str(tmp_path / "absent.yaml")) == OFF
    assert h.read_access_level(str(tmp_path)) == OFF  # a directory, not a file


def test_sent_only_query_rule():
    for q in SENT_ONLY:
        assert h.is_sent_only_search({"query": q}) is True, q
    for q in NOT_SENT_ONLY:
        assert h.is_sent_only_search({"query": q}) is False, q
    assert h.is_sent_only_search({}) is False
    assert h.is_sent_only_search({"query": "in:sent", "includeTrash": True}) is False
    assert h.is_sent_only_search({"query": ["in:sent"]}) is False
    assert h.is_sent_only_search("in:sent") is False


def test_off_allows_no_gmail_read():
    for t in READ_TOOLS:
        assert h.access_allowed(t, {"query": "in:sent"}, OFF) is False, t
        assert h.access_allowed(t, {"threadId": "x"}, OFF) is False, t


def test_level_one_allows_only_the_sent_search():
    for q in SENT_ONLY:
        assert h.access_allowed(SEARCH, {"query": q}, L1) is True, q
    for q in NOT_SENT_ONLY:
        assert h.access_allowed(SEARCH, {"query": q}, L1) is False, q
    for t in (THREAD, MESSAGE, LABELS):
        assert h.access_allowed(t, {"threadId": "x", "query": "in:sent"}, L1) is False, t


def test_level_two_adds_get_thread_and_nothing_else():
    assert h.access_allowed(THREAD, {"threadId": "x"}, L2) is True
    for q in SENT_ONLY:
        assert h.access_allowed(SEARCH, {"query": q}, L2) is True, q
    for q in NOT_SENT_ONLY:
        assert h.access_allowed(SEARCH, {"query": q}, L2) is False, q
    for t in (MESSAGE, LABELS):
        assert h.access_allowed(t, {"messageId": "x"}, L2) is False, t


def test_unknown_level_allows_nothing():
    for t in READ_TOOLS:
        assert h.access_allowed(t, {"query": "in:sent"}, "everything") is False, t


def _env(tmp_path, value):
    return {h.CONFIG_ENV: _config(tmp_path, f"gmail_connector_access: {value}\n")}


def test_live_off_blocks_every_read(tmp_path):
    for env in (_env(tmp_path, "off"), {h.CONFIG_ENV: str(tmp_path / "absent.yaml")}):
        for t in READ_TOOLS:
            assert _run({"tool_name": t, "tool_input": {"query": "in:sent"}}, env) == 2, t


def test_live_level_one(tmp_path):
    env = _env(tmp_path, "sent-search")
    assert _run({"tool_name": SEARCH, "tool_input": {"query": "in:sent newer_than:1y"}}, env) == 0
    assert _run({"tool_name": SEARCH, "tool_input": {"query": "in:inbox"}}, env) == 2
    for t in (THREAD, MESSAGE, LABELS):
        assert _run({"tool_name": t, "tool_input": {"threadId": "x"}}, env) == 2, t


def test_live_level_two(tmp_path):
    env = _env(tmp_path, "read-threads")
    assert _run({"tool_name": SEARCH, "tool_input": {"query": "in:sent"}}, env) == 0
    assert _run({"tool_name": THREAD, "tool_input": {"threadId": "x"}}, env) == 0
    assert _run({"tool_name": SEARCH, "tool_input": {"query": "in:inbox"}}, env) == 2
    for t in (MESSAGE, LABELS):
        assert _run({"tool_name": t, "tool_input": {"messageId": "x"}}, env) == 2, t


def test_block_messages_name_the_level_that_would_allow_the_call():
    for t, want in ((SEARCH, "sent-search"), (THREAD, "read-threads")):
        p = subprocess.run([sys.executable, HOOK], capture_output=True, text=True, env=_base_env(),
                           input=json.dumps({"tool_name": t, "tool_input": {"query": "x"}}))
        assert p.returncode == 2 and "gmail_connector_access" in p.stderr and want in p.stderr, t


def test_default_config_path_is_the_repos_data_file(monkeypatch):
    monkeypatch.delenv(h.CONFIG_ENV, raising=False)
    root = os.path.abspath(os.path.join(os.path.dirname(HOOK), ".."))
    assert h.config_path() == os.path.join(root, "data", "email-sources.yaml")


def test_no_hook_subprocess_reads_the_users_real_config(tmp_path, monkeypatch):
    """F7: with a real-looking repo config at read-threads, the default test env still
    blocks get_thread, because _run names an absent config."""
    assert not os.path.exists(NO_CONFIG)
    assert _run({"tool_name": THREAD, "tool_input": {}}) == 2
    assert _base_env()[h.CONFIG_ENV] == NO_CONFIG


def test_guardrail_page_states_what_sent_search_returns():
    """Fable r1 F1 (P0) class: a sent-mail search also returns snippets, senders and
    recipients of replies the user RECEIVED in those threads. The guardrail page's
    sent-search row must say so, and its table must name the hook's key and levels."""
    page = os.path.join(os.path.dirname(HOOK), "..", "docs", "guardrails", "check_gmail_read_mcp.md")
    text = open(page, encoding="utf-8").read()
    assert f"`{h.ACCESS_KEY}:`" in text
    rows = {}
    for line in text.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 2 and cells[0].startswith("`"):
            rows[cells[0].strip("`").split(" ")[0].rstrip("`")] = cells[1]
    for level in (h.LEVEL_OFF, h.LEVEL_SENT_SEARCH, h.LEVEL_READ_THREADS):
        assert level in rows, level
    sent = rows[h.LEVEL_SENT_SEARCH].lower()
    assert "received" in sent and "sender" in sent and "recipient" in sent
