#!/usr/bin/env python3
"""
check_gmail_read_mcp.py — PreToolUse hook for Claude Code.

Blocks the Gmail *read* MCP tools and points at the script read-path instead:
  tools/gmail_fetch.py --search "<gmail query>" [--all-mail] [--body]

Why (tier escalation):
  Preferring gmail_fetch.py --search over the Gmail MCP connector for READS is a
  documented rule (memory/feedback_prefer_gmail_fetch_script_over_mcp.md). It has
  fired 4+ times at the behavioral tier — most recently 2026-07-24 with no
  external forcing function (Claude just reached for mcp__claude_ai_Gmail__
  search_threads; Nick: "I told you only to use the Python script"). Behavioral
  self-policing failed repeatedly, so the rule moves to the enforcement tier.

Why BLOCK (exit 2), not WARN (exit 0):
  Per tools/HOOK_AUTHORING.md, a PreToolUse exit-0+stderr "warn" is NOT surfaced
  by Claude Code — it is invisible and would be a no-op. (The parked design in
  the memory file said "WARN exit 0"; that was corrected 2026-07-24 after this
  was confirmed building check_draft_pleasantry.py.) The block is SCOPED to the
  three read tools only; every Gmail write/label/draft tool passes through
  untouched, because the script genuinely cannot do those.

The script advantage: reuses the existing OAuth token (no interactive reauth),
full Gmail search syntax, read-only. The MCP read tools can silently go stale
mid-session and cost a turn discovering it.

Exit codes:
  0 — not a gated tool / fail-open on bad input
  2 — a Gmail read MCP tool was invoked (blocks; points at the script)

Override (rare — a read the script genuinely can't express):
  set GMAIL_MCP_OVERRIDE=1 in the hook process env.

Opt-in levels for a new user's voice corpus (F5; owner ruling S2-1, 2026-11-29):
  A user who has the Gmail connector but no OAuth setup can set one key in
  data/email-sources.yaml (gitignored; template examples/data/email-sources.yaml):
    gmail_connector_access: off           every Gmail read blocks (the default)
    gmail_connector_access: sent-search   a search_threads call restricted to sent
                                          mail passes; the user pastes the bodies
    gmail_connector_access: read-threads  that search, plus get_thread, so no
                                          pasting; any thread becomes readable
  get_message, list_labels and every other search block at every level. The hook
  cannot see which skill made the call, so the level is per user, not per skill.
  No file, or any value but the three above, is off.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hook_runtime import read_payload  # noqa: E402

# Gmail MCP tools that READ content — the script (gmail_fetch.py --search)
# fully replaces these. Full connector-qualified names.
GATED_READ_TOOLS = {
    "mcp__claude_ai_Gmail__search_threads",
    "mcp__claude_ai_Gmail__get_message",
    "mcp__claude_ai_Gmail__get_thread",
    # list_labels is a read too: the 5th fire (2026-09-28) used it while ungated.
    "mcp__claude_ai_Gmail__list_labels",
}


def read_tool_call():
    """Read the PreToolUse JSON from stdin and return (tool_name, tool_input), or
    (None, {}) if stdin is unreadable (caller fails open)."""
    p = read_payload()
    if not p.ok or not isinstance(p.data, dict):
        return None, {}
    return p.data.get("tool_name"), p.data.get("tool_input") or {}


def should_block(tool_name: "str | None") -> bool:
    """Pure decision: block only the gated Gmail READ tools."""
    return tool_name in GATED_READ_TOOLS


# The one definition of the opt-in: this key and its three values, read by
# read_access_level() only, decided by access_allowed() only.
ACCESS_KEY = "gmail_connector_access"
LEVEL_OFF = "off"
LEVEL_SENT_SEARCH = "sent-search"
LEVEL_READ_THREADS = "read-threads"
CONFIG_ENV = "JOBSEARCH_EMAIL_SOURCES_CONFIG"
SEARCH_TOOL = "mcp__claude_ai_Gmail__search_threads"
THREAD_TOOL = "mcp__claude_ai_Gmail__get_thread"
_ACCESS_LINE = re.compile(
    r"^" + ACCESS_KEY + r":\s*(" + LEVEL_OFF + "|" + LEVEL_SENT_SEARCH + "|"
    + LEVEL_READ_THREADS + r")\s*(#.*)?$")
# Any of these lets a query reach past sent mail: OR / braces widen it, quotes and
# parentheses can hide the in:sent term inside a phrase or group.
_WIDENING = re.compile(r'(?i)(^|\s)or(\s|$)|[{}()"]')


def config_path() -> str:
    """$JOBSEARCH_EMAIL_SOURCES_CONFIG, else <repo>/data/email-sources.yaml."""
    env = os.environ.get(CONFIG_ENV)
    if env:
        return env
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, "data", "email-sources.yaml")


def read_access_level(path: str) -> str:
    """The first `gmail_connector_access: <level>` line with one of the three exact
    values. A missing or unreadable file, or any other value, is LEVEL_OFF."""
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except (OSError, UnicodeDecodeError):
        return LEVEL_OFF
    for line in lines:
        m = _ACCESS_LINE.match(line.strip())
        if m:
            return m.group(1)
    return LEVEL_OFF


def is_sent_only_search(tool_input) -> bool:
    """A search_threads input restricted to sent mail: a bare `in:sent` term, no other
    `in:` term, no `-in:sent`, nothing that widens the query (OR, braces, parentheses,
    quotes) and no includeTrash."""
    if not isinstance(tool_input, dict):
        return False
    query = tool_input.get("query")
    if not isinstance(query, str) or tool_input.get("includeTrash") is True:
        return False
    if _WIDENING.search(query):
        return False
    in_terms = [t for t in query.lower().split() if "in:" in t]
    return bool(in_terms) and all(t == "in:sent" for t in in_terms)


def access_allowed(tool_name, tool_input, level: str) -> bool:
    """Pure decision for a gated read under the user's level."""
    if level not in (LEVEL_SENT_SEARCH, LEVEL_READ_THREADS):
        return False
    if tool_name == SEARCH_TOOL:
        return is_sent_only_search(tool_input)
    return level == LEVEL_READ_THREADS and tool_name == THREAD_TOOL


# Calendar tools are gated by tools/check_calendar_mcp.py (Touch ID for writes, 2026-10-28).
# A session that started before that split may still route them here, from the matcher it
# read at startup, so this hook refuses them rather than letting them through ungated.
STALE_CALENDAR_PREFIX = "mcp__claude_ai_Google_Calendar__"


def main():
    tool_name, tool_input = read_tool_call()
    if isinstance(tool_name, str) and tool_name.startswith(STALE_CALENDAR_PREFIX):
        print("BLOCKED: Google Calendar tools are gated by tools/check_calendar_mcp.py, which "
              "this session has not loaded. Restart the session to pick up the hook.",
              file=sys.stderr)
        sys.exit(2)

    if os.environ.get("GMAIL_MCP_OVERRIDE") == "1":
        sys.exit(0)

    if not should_block(tool_name):
        sys.exit(0)  # write/label/draft tools + unknowns + bad input: allow

    if access_allowed(tool_name, tool_input, read_access_level(config_path())):
        sys.exit(0)  # the user's opt-in level (data/email-sources.yaml)

    short = tool_name.split("__")[-1]
    msg = (
        f"BLOCKED: {short} is a Gmail READ tool. Use the script read-path instead:\n\n"
        + ("  PYTHONIOENCODING=utf-8 python3 tools/gmail_fetch.py --list-labels\n\n"
           if short == "list_labels" else
           "  PYTHONIOENCODING=utf-8 python3 tools/gmail_fetch.py --search \"$(cat -- <file:query>)\" --all-mail --body\n"
            "  (Each <file:NAME> is a path: write the text to a file, then use the path outside_text.py value-path prints for it.)\n\n") +
        "  The script reuses the OAuth token (no interactive reauth), supports full\n"
        "  Gmail search syntax, and is read-only. The Gmail MCP read tools can silently\n"
        "  go stale mid-session.\n\n"
        "  Reserve the Gmail MCP for actions the script CAN'T do (drafting/sending,\n"
        "  labels). Rule: memory/feedback_prefer_gmail_fetch_script_over_mcp.md (4th fire).\n"
        "  Override (rare, a read the script can't express): GMAIL_MCP_OVERRIDE=1."
        + ("\n\n  Building a voice corpus without OAuth: the USER (never Claude) may set, in\n"
           "  data/email-sources.yaml,\n"
           f"  `{ACCESS_KEY}: {LEVEL_SENT_SEARCH}` (a search with `in:sent` and nothing that\n"
           "  widens it passes) or "
           f"`{ACCESS_KEY}: {LEVEL_READ_THREADS}` (that search plus\n"
           "  get_thread; any thread becomes readable). Template: examples/data/email-sources.yaml."
           if tool_name in (SEARCH_TOOL, THREAD_TOOL) else "")
    )
    print(msg, file=sys.stderr)
    sys.exit(2)


if __name__ == "__main__":
    main()
