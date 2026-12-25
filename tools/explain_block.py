#!/usr/bin/env python3
"""explain_block.py — find the last hook block in a Claude Code session and name its page.

Read-only. Used by the /explain skill. It reads a session transcript (JSONL), finds the
newest tool result that a hook blocked, and reports which hook it was and which
docs/guardrails/ page explains it. Claude then explains the block in plain terms from
that page: what it stopped, why the rule exists, and what to do instead.

A hook block appears in the transcript as a `type: user` record whose message holds a
`tool_result` with `is_error: true` and text of the form

    <Event>:<Tool> hook error: [<command>]: <the hook's message>

where <command> runs `tools/check_<name>.py`. Records of other types (for example
`api-request-blob`) repeat earlier results and are skipped.

The hook-to-page map lives here and only here (GUARDRAIL_PAGES). A page is named after
its hook: docs/guardrails/<hook>.md. tests/scripts/test_explain_block.py fails when a
mapped hook has no page, when a page has no map entry, or when a mapped hook has no
tools/<hook>.py.

Usage:
    PYTHONIOENCODING=utf-8 python3 tools/explain_block.py              # newest session
    PYTHONIOENCODING=utf-8 python3 tools/explain_block.py --transcript <path.jsonl>

Output is one JSON object on stdout:
    {"status": "block", "hook": ..., "event": ..., "tool": ..., "message": ...,
     "page": "docs/guardrails/<hook>.md" | null, "page_exists": bool, "index": "docs/hooks.md"}
    {"status": "no_block", "transcript": ...}
    {"status": "error", "error": ...}                                  (exit 2)

Limit: without --transcript it reads the most recently modified transcript in this
project's Claude Code folder. With two sessions open in the same project, that can be
the other session's; pass --transcript to choose.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
# Needed when this file is imported as tools.explain_block (not as a script): then tools/ is
# not on sys.path and `from hook_runtime import` fails. Kept by
# tests/scripts/test_shared_module_package_import.py.
sys.path.insert(0, str(REPO_ROOT / "tools"))

from friction_surface import drop_runner  # noqa: E402
from hook_runtime import claude_project_dir  # noqa: E402  shared transcript-folder rule


def literal_root() -> str:
    """The repo root as Claude Code names it: the literal path, not the resolved one.

    Claude Code names a project's transcript folder from the path as opened
    (hook_runtime.claude_project_dir), so a repo reached through a symlink has its folder
    under the symlinked name. Python cannot see that name from __file__: run as
    `python3 tools/explain_block.py`, it builds __file__ from getcwd(), which is the
    resolved path. In order: CLAUDE_PROJECT_DIR when set; else the script's path mapped back
    through the shell's $PWD when $PWD names the same directory as getcwd(); else the
    plain absolute path.
    """
    env_root = os.environ.get("CLAUDE_PROJECT_DIR")
    if env_root:
        return os.path.abspath(os.path.expanduser(env_root))
    here = os.path.abspath(__file__)
    cwd = os.getcwd()
    pwd = os.environ.get("PWD")
    if pwd and pwd != cwd and os.path.isabs(pwd) and os.path.realpath(pwd) == cwd:
        if here.startswith(cwd + os.sep):
            here = pwd + here[len(cwd):]
    return os.path.dirname(os.path.dirname(here))

GUARDRAILS_DIR = "docs/guardrails"
HOOKS_INDEX = "docs/hooks.md"

# Hooks with a page, and the /start step where a new user is likely to meet each one.
GUARDRAIL_PAGES: dict[str, str] = {
    "check_banned_phrase": "any document or draft",
    "check_new_toplevel_dir_protected": "any new file",
    "check_gmail_read_mcp": "email source",
    "check_email_via_skill": "outreach draft",
    "check_draft_voice": "outreach draft",
    "check_draft_pleasantry": "outreach draft",
    "check_draft_weekday": "outreach draft",
    "check_draft_artifact": "outreach draft",
    "check_todo_write_kwargs": "logging",
    "check_bare_python": "any step",
    "check_network_git": "any step",
}

# Pages under docs/guardrails/ that are not about one hook.
NON_HOOK_PAGES: dict[str, str] = {
    "new-guard": "how a repeated correction becomes a guard of your own",
}

_HEADER = re.compile(r"^(?P<event>[A-Za-z]+):(?P<tool>\S+) hook error: \[(?P<cmd>.*?)\]: ?(?P<msg>.*)\Z", re.S)
_HOOK_IN_CMD = re.compile(r"tools/(check_\w+)\.py")


def page_for(hook: str) -> str:
    return f"{GUARDRAILS_DIR}/{hook}.md"


def parse_block(text: str) -> dict | None:
    """Return {hook, event, tool, message} for a hook-block message, else None."""
    m = _HEADER.match(drop_runner(text.strip()))
    if not m:
        return None
    h = _HOOK_IN_CMD.search(m.group("cmd"))
    if not h:
        return None
    return {
        "hook": h.group(1),
        "event": m.group("event"),
        "tool": m.group("tool"),
        "message": m.group("msg").strip(),
    }


def _result_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(c.get("text", "") for c in content if isinstance(c, dict))
    return ""


def last_block(transcript: Path) -> dict | None:
    """The newest hook block in a transcript, or None."""
    found = None
    with open(transcript, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if not isinstance(rec, dict) or rec.get("type") != "user":
                continue
            msg = rec.get("message")
            content = msg.get("content") if isinstance(msg, dict) else None
            if not isinstance(content, list):
                continue
            for c in content:
                if not isinstance(c, dict) or c.get("type") != "tool_result" or c.get("is_error") is not True:
                    continue
                parsed = parse_block(_result_text(c.get("content")))
                if parsed:
                    found = parsed
    return found


def explain(transcript: Path) -> dict:
    block = last_block(transcript)
    if block is None:
        return {"status": "no_block", "transcript": str(transcript)}
    hook = block["hook"]
    page = page_for(hook) if hook in GUARDRAIL_PAGES else None
    return {
        "status": "block",
        **block,
        "page": page,
        "page_exists": bool(page) and (REPO_ROOT / page).is_file(),
        "index": HOOKS_INDEX,
    }


def newest_transcript(folder: Path) -> Path | None:
    files = [p for p in folder.glob("*.jsonl") if p.is_file()]
    return max(files, key=lambda p: p.stat().st_mtime) if files else None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--transcript", help="session JSONL to read (default: newest in this project)")
    args = ap.parse_args(argv)

    if args.transcript:
        path = Path(args.transcript).expanduser()
    else:
        path = newest_transcript(claude_project_dir(literal_root()))
    if path is None or not path.is_file():
        print(json.dumps({"status": "error", "error": f"no transcript at {path}"}))
        return 2
    print(json.dumps(explain(path), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
