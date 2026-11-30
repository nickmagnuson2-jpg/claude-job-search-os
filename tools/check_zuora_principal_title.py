#!/usr/bin/env python3
"""
check_zuora_principal_title.py — PreToolUse hook (Write|Edit|MultiEdit|NotebookEdit|Bash).

Blocks a title rendering the USER has marked as wrong from landing in a new artifact. The
rule is the user's own and lives in the gitignored data/hook-config.json under `title_rule`:

  "title_rule": {
    "stale_patterns":  ["<regex>", ...],   # constructions that render the title wrongly
    "self_correcting": "<regex>",          # a line also naming the right title is exempt
    "message":         "<text>"            # what to say instead, shown under the hits
  }

With no config, no `title_rule`, or no pattern that compiles, the hook exits 0 before it
reads anything: a second user has no such rule, and the owner's rule (patterns, canonical
title, message) is his private data (second-user audit SU-7: the hard-coded rule blocked a
common product-leader title at another user's own employer and printed the owner's title,
employer and name). The file name predates the move to config; renaming it touches
.claude/settings.json and is a separate item.

WHY A HOOK
----------
The owner's rule fired twice as prose (a CV rendered the wrong title in 4 places and
survived a deep review; the always-loaded memory file carried the wrong variant). The
failure is a literal string, so a string check is the tier that converts (CLAUDE.md: "a
check a gate reads").

PROPERTY, NOT PRESENCE
----------------------
The check asserts a fact about the bytes about to be written: a configured stale
construction is present on a line that does not also name the right title.

EXEMPTIONS
----------
  (a) Self-correcting line: the same line matches `self_correcting`, so it documents the
      error instead of asserting it.
  (b) Frozen-record and meta paths: `memory/**`, `inbox/**`, `tests/**`, `.git/**`,
      data/networking.md (text of mail actually sent), data/job-todos.md, data/inbox.md,
      coaching/pressure-points.md (quoted interviewer objections), and this file.

BASH BRANCH
-----------
A heredoc or `>` redirect bypasses Write/Edit, so Bash commands are split into segments and
only a segment that WRITES somewhere is judged; write targets come from check_public_pii.py's
`extract_write_targets`. cp/mv/install/rsync and cat sources are read, because the bytes
they write are not in the command text.

Exit codes:
  0 — no rule configured (no config file, no title_rule, no or empty stale_patterns),
      clean, exempt path, self-correcting line, or an unreadable tool-call payload
  2 — a configured stale title in a new write; BLOCKED with the user's message. Also
      BLOCKED, naming the config, when the config exists but cannot be used: unreadable,
      not JSON, not an object, a title_rule that is not an object, a stale_patterns that
      is not a list, or a pattern that does not compile (never a silent pass)

JOBSEARCH_HOOK_CONFIG in the hook's own environment points at another config (tests).
"""
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hook_runtime import read_payload  # noqa: E402
# Hard import. The "degrade silently if a sibling is missing" fallback was removed on
# 2026-09-08 with the standalone-copy property: every hook now imports hook_runtime, so a
# copy that travels without its siblings cannot start at all and there is nothing left for
# a per-sibling guard to rescue. Hooks are invoked as $CLAUDE_PROJECT_DIR/tools/check_*.py
# and live beside their dependencies.
from check_public_pii import (  # noqa: E402
    _expand_vars, command_assignments, extract_write_targets, split_command_segments)
from shell_tokens import simple_commands  # noqa: E402

# The config sits in the MAIN checkout's data/ (gitignored). A linked worktree has no data/,
# so the path goes through vault_paths.main_checkout, or the rule would go silent in every
# worktree session where it used to block (Fable r1 F1 on this change).
from vault_paths import main_checkout  # noqa: E402

HOOK_CONFIG = str(main_checkout(Path(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))) / "data" / "hook-config.json")


def load_rule() -> tuple[list[re.Pattern] | None, re.Pattern | None, str, list[str]]:
    """(stale, self_correcting, message, bad) from the user's config.

    stale is None when there is no rule to apply: no config file, no title_rule, no
    stale_patterns, or a list with no non-empty entry. `bad` names what the hook cannot
    read: a config that exists but is unreadable, not JSON or not an object; a title_rule
    that is not an object; a stale_patterns that is not a list; entries that do not
    compile or are not strings (Fable coverage round on e88715f1, F1/F2): a rule the user wrote but the hook cannot read BLOCKS
    judged writes with a message naming it, never a silent pass (ORG 85 ruling on Fable r2
    F1). The good patterns are joined into one alternation; when the join itself fails (an
    inline flag such as (?i), or a reused group name, is valid alone but not inside the
    join), each pattern is searched on its own instead of crashing every call."""
    path = os.environ.get("JOBSEARCH_HOOK_CONFIG") or HOOK_CONFIG
    try:
        with open(path, encoding="utf-8") as fh:
            cfg = json.load(fh)
    except FileNotFoundError:
        return None, None, "", []
    except (OSError, ValueError) as e:
        return [], None, "", [f"the config file {path} cannot be read as JSON ({type(e).__name__})"]
    if not isinstance(cfg, dict):
        return [], None, "", [f"the config file {path} is a JSON {type(cfg).__name__}, not an object"]
    rule = cfg.get("title_rule")
    if rule is None:
        return None, None, "", []
    if not isinstance(rule, dict):
        return [], None, "", [f"title_rule is a JSON {type(rule).__name__}, not an object"]
    raw = rule.get("stale_patterns")
    if raw is not None and not isinstance(raw, list):
        return [], None, "", [f"title_rule.stale_patterns is a JSON {type(raw).__name__}, not a list"]
    compiled: list[re.Pattern] = []
    sources: list[str] = []
    bad: list[str] = []
    for pat in raw if isinstance(raw, list) else []:
        if isinstance(pat, str) and not pat.strip():
            continue
        if not isinstance(pat, str):
            bad.append(repr(pat))
            continue
        try:
            compiled.append(re.compile(pat, re.IGNORECASE))
            sources.append(pat)
        except re.error:
            bad.append(pat)
    if not compiled and not bad:
        return None, None, "", []
    stale = compiled
    if len(sources) > 1:
        try:
            stale = [re.compile("|".join(f"(?:{q})" for q in sources), re.IGNORECASE)]
        except re.error:
            stale = compiled
    sc = rule.get("self_correcting")
    try:
        selfc = re.compile(sc, re.IGNORECASE) if isinstance(sc, str) and sc.strip() else None
    except re.error:
        selfc = None
    msg = rule.get("message")
    return stale, selfc, msg if isinstance(msg, str) else "", bad


STALE_TITLE, SELF_CORRECTING, MESSAGE, BAD_PATTERNS = load_rule()

# Frozen records + meta surfaces. Matched on path SEGMENTS (works for absolute and
# repo-relative paths alike) so a test fixture in a tmpdir resolves the same way.
EXEMPT_DIRS = ("memory/", "inbox/", "tests/", ".git/")
EXEMPT_FILES = (
    "data/networking.md",          # text of messages actually sent
    "data/job-todos.md",           # completed tasks
    "data/inbox.md",               # raw capture log
    "coaching/pressure-points.md", # quoted interviewer objections
    "tools/check_zuora_principal_title.py",
    "data/hook-config.json",       # the rule itself: always writable, so a bad pattern can be fixed
)


def _norm(path: str) -> str:
    return (path or "").replace("\\", "/")


def is_exempt(path: str) -> bool:
    """True when this file is a frozen record, a meta surface, or a fixture."""
    p = _norm(path)
    if not p:
        return False
    for d in EXEMPT_DIRS:
        if p.startswith(d) or ("/" + d) in p:
            return True
    for f in EXEMPT_FILES:
        if p == f or p.endswith("/" + f):
            return True
    if os.path.basename(p).startswith("test_"):
        return True
    return False


def offending_lines(content: str) -> list[str]:
    """Lines that assert a configured stale title (self-correcting lines excluded)."""
    if not STALE_TITLE:
        return []
    hits = []
    for line in (content or "").splitlines():
        if (any(p.search(line) for p in STALE_TITLE)
                and not (SELF_CORRECTING and SELF_CORRECTING.search(line))):
            hits.append(line.strip())
    return hits


def judge(content: str, path: str) -> None:
    """Exit 2 if this content, bound for this path, carries a configured stale title, or
    if the rule has a pattern the hook cannot read (never a silent pass)."""
    if is_exempt(path):
        return
    if BAD_PATTERNS:
        names = "\n".join(f"    {b[:160]}" for b in BAD_PATTERNS[:4])
        print(
            f"BLOCKED (check_zuora_principal_title.py): your title rule cannot be read (a "
            f"pattern that does not compile, or a config of the wrong shape), so the rule "
            f"cannot be checked on this write to "
            f"{path or '<unknown path>'}.\n"
            "\n"
            f"{names}\n"
            "\n"
            "Fix it in data/hook-config.json (title_rule.stale_patterns) "
            "(that file is always writable).\n",
            file=sys.stderr,
        )
        sys.exit(2)
    hits = offending_lines(content)
    if not hits:
        return

    shown = "\n".join(f"    {h[:160]}" for h in hits[:4])
    tail = MESSAGE.strip() or "Your title rule (data/hook-config.json) marks this as wrong."
    print(
        f"BLOCKED (check_zuora_principal_title.py): a title your rule marks as wrong, in a "
        f"write to {path or '<unknown path>'}.\n"
        "\n"
        f"{shown}\n"
        "\n"
        f"{tail}\n"
        "\n"
        "The rule is yours: title_rule in data/hook-config.json.\n",
        file=sys.stderr,
    )
    sys.exit(2)


_COPIERS = frozenset({"cp", "mv", "install", "rsync", "gcp", "gmv"})
_MAX_SOURCE_BYTES = 2_000_000


def _read(path: str, cwd: str) -> str:
    """A source file's text, or "" if it is missing, unreadable, too large, or itself
    exempt. An exempt file (data/, memory/...) holds the phrase legitimately, so a
    byte copy of it states nothing new: the replay of this change found 5 backups and
    transcript copies that would otherwise have been blocked."""
    if is_exempt(path):
        return ""
    full = os.path.join(cwd, os.path.expanduser(path))
    try:
        if not os.path.isfile(full) or os.path.getsize(full) > _MAX_SOURCE_BYTES:
            return ""
        with open(full, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


def _expand(word: str, env: dict) -> list[str]:
    """A word's possible values given the command's assignments (`cp "$src" ...`:
    Codex and Grok reviews of 663a887). Unresolvable stays as written."""
    return (_expand_vars(word, env) or [word]) if "$" in word else [word]


def copied_content(segment: str, cwd: str, env: dict | None = None) -> list[tuple[str, str]]:
    """(destination, source text) for every file a copy in this segment writes.

    cp/mv/install/rsync write their SOURCE's bytes, which are not in the command
    text, so judging the command alone passed `cp stale.md output/new-cv.md` (Codex
    review of the hook wiring, run 15, F3). Handles `-t DIR` and a directory
    destination (DIR/<source name>, so the exemption check sees the real path).
    """
    out: list[tuple[str, str]] = []
    env = env or {}
    for cmd in simple_commands(segment):
        pairs = list(zip(cmd.words, cmd.quoted))
        while pairs and re.match(r"[A-Za-z_][A-Za-z0-9_]*=", pairs[0][0]):
            pairs.pop(0)                     # leading VAR=value assignments
        # An UNQUOTED variable splits into several operands (`cp $files dest`:
        # Codex review of 7f43845, F3); a quoted one stays one.
        words = [part for w, quoted in pairs for v in _expand(w, env)
                 for part in (v.split() if not quoted and "$" in w else [v])]
        if not words or os.path.basename(words[0]) not in _COPIERS:
            continue
        # rsync's -t preserves times; only cp/mv/install name a target directory
        # with it (Grok review of 663a887, F5).
        takes_target_dir = os.path.basename(words[0]) != "rsync"
        target_dir = None
        operands: list[str] = []
        rest = words[1:]
        k = 0
        while k < len(rest):
            a = rest[k]
            if takes_target_dir and a in ("-t", "--target-directory") and k + 1 < len(rest):
                target_dir = rest[k + 1]
                k += 2
                continue
            if a.startswith("--target-directory="):
                target_dir = a.split("=", 1)[1]
            elif not a.startswith("-"):
                operands.append(a)
            k += 1
        if target_dir is None:
            if len(operands) < 2:
                continue
            target_dir, operands = operands[-1], operands[:-1]
            full = os.path.join(cwd, os.path.expanduser(target_dir))
            if not (target_dir.endswith("/") or os.path.isdir(full)):
                out += [(target_dir, _read(src, cwd)) for src in operands]
                continue
        out += [(os.path.join(target_dir, os.path.basename(src)), _read(src, cwd))
                for src in operands]
    return out


def catted_content(segment: str, cwd: str, env: dict | None = None) -> str:
    """Text of the files `cat` reads in this segment: its file arguments and a
    `< file` redirect, after leading assignments (`cat a.md > out.md`,
    `cat < a.md > out.md`, `LC_ALL=C cat a.md > out.md`: Grok review of 663a887)."""
    env = env or {}
    texts = []
    for cmd in simple_commands(segment):
        pairs = list(zip(cmd.words, cmd.quoted))
        while pairs and re.match(r"[A-Za-z_][A-Za-z0-9_]*=", pairs[0][0]):
            pairs.pop(0)                     # leading VAR=value assignments
        if not pairs or os.path.basename(pairs[0][0]) != "cat":
            continue
        # An unquoted variable splits into several files (`cat $files > out`: Codex
        # review of 197a070, F2), as in copied_content.
        sources = [part for w, quoted in pairs[1:] if not w.startswith("-")
                   for v in _expand(w, env)
                   for part in (v.split() if not quoted and "$" in w else [v])]
        sources += [v for r in cmd.redirections if r.op.lstrip("0123456789") == "<"
                    for v in _expand(r.target, env)]
        texts += [_read(src, cwd) for src in sources]
    return "\n".join(texts)


def main() -> None:
    if STALE_TITLE is None:
        return                      # no rule configured: nothing to judge (SU-7)
    p = read_payload()
    if not p.ok:
        return
    data = p.data

    tool_name = data.get("tool_name", "")
    tool_input = data.get("tool_input", {}) or {}

    if tool_name == "Write":
        judge(tool_input.get("content", ""), tool_input.get("file_path", ""))
    elif tool_name == "Edit":
        judge(tool_input.get("new_string", ""), tool_input.get("file_path", ""))
    elif tool_name == "MultiEdit":
        edits = tool_input.get("edits") or []
        content = "\n".join(
            e.get("new_string", "") for e in edits if isinstance(e, dict)
        )
        judge(content, tool_input.get("file_path", ""))
    elif tool_name == "NotebookEdit":
        judge(tool_input.get("new_source", ""), tool_input.get("notebook_path", ""))
    elif tool_name == "Bash":
        command = tool_input.get("command", "")
        if not command:
            return
        cwd = data.get("cwd") if isinstance(data.get("cwd"), str) else os.getcwd()
        # Assignments anywhere in the call reach every segment (`src=x; cp "$src" d`).
        env = command_assignments(command)
        for segment in split_command_segments(command):
            # env: a redirect to "$dest" set earlier in the call (Grok review of
            # 7f43845, F1) was dropped as unresolvable, so judge never ran.
            targets = extract_write_targets(segment, env)
            content = segment + "\n" + catted_content(segment, cwd, env)
            for target in targets:
                judge(content, target)
            for target, text in copied_content(segment, cwd, env):
                judge(text, target)
    return


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as e:  # pragma: no cover - fail open, never break a session
        print(
            f"check_zuora_principal_title.py error (allowing through): {e}",
            file=sys.stderr,
        )
