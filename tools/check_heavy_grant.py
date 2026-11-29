#!/usr/bin/env python3
"""check_heavy_grant.py -- PreToolUse hook for Bash. BLOCKS a heavy job (a mutation run or a
full suite) that has no fresh grant from the organizer for its worktree.

WHY (owner-approved 2026-11-29, swarm 112926b S8): "a heavy job started without the org's
GO" recurred with no rule that could stop it. On 2026-11-28 "may cut in" was read as a grant
and a mutation rerun started unasked (ORG-c9 More 3; S1 Added 16:01 item 32), and a 15-20
minute CPU-bound measurement ran with no grant (S22 item 5). The slot rule was prose in every
brief and every session had read it.

WHAT COUNTS AS HEAVY, at command position (the same parser as check_network_git, imported):
  - tools/mutation_check.py or tools/mutation_sweep.py, run by any python or directly (kind
    "mutation"), except with --help / -h;
  - tools/suite_record.py whose subcommand is `run` (kind "suite"); `status`, `check` and the
    others read only and pass.
Found in every simple command of the line, inside `bash -c` / `sh -c` strings, `eval` and
`$(...)` / backticks. A `cd DIR` earlier on the line moves the directory the job runs in.

THE GRANT is a row written by tools/heavy_grant.py (the only writer; the format and "fresh"
are defined there and imported here as `fresh_grant`). It names the kind and the worktree's
top level; the worktree here is the top level of the directory the command runs in (the
payload's cwd, moved by `cd`, or `suite_record.py run --repo-root DIR`).

Not covered (named, not hidden): a command built at runtime (`$cmd`), xargs / find -exec,
a script file that runs the job, a `python -m` module run, and a job started by another
program (land_branch's merge-push runs suite_record itself; the organizer runs that).

BLOCK tier (exit 2): a PreToolUse warning on exit 0 never reaches the model. Fails open
(exit 0) on an unreadable payload, like the other Bash hooks.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hook_runtime import read_payload  # noqa: E402
from shell_tokens import simple_commands  # noqa: E402
from check_network_git import SHELLS, _strip_prefix  # noqa: E402
from heavy_grant import fresh_grant, toplevel  # noqa: E402

MUTATION = {"mutation_check.py", "mutation_sweep.py"}
SUITE = "suite_record.py"
PYTHON_RE = re.compile(r"^python(?:\d+(?:\.\d+)?)?$")
# python's own options that take the next word as their value
PY_VALUE_OPTS = {"-W", "-X", "--check-hash-based-pycs"}
MAX_DEPTH = 6


def _script(words: list[str]) -> tuple[str, list[str]] | None:
    """(script path, its arguments) when `words` runs a .py script, else None."""
    head = os.path.basename(words[0])
    if head.endswith(".py"):
        return words[0], words[1:]
    if not PYTHON_RE.match(head):
        return None
    for i in range(1, len(words)):       # bounded by the word count
        w = words[i]
        if w in ("-c", "-m"):
            return None                  # inline code or a module: not covered (named above)
        if w.startswith("-") and w != "-":
            continue
        if i > 1 and words[i - 1] in PY_VALUE_OPTS:
            continue                     # the value of -W / -X
        return w, words[i + 1:]
    return None


def heavy_kind(words: list[str]) -> str | None:
    """'mutation' or 'suite' when `words` (prefix already stripped) start a heavy job."""
    found = _script(words) if words else None
    if not found:
        return None
    path, args = found
    name = os.path.basename(path)
    if "--help" in args or "-h" in args:
        return None
    if name in MUTATION:
        return "mutation"
    if name == SUITE:
        sub = next((a for a in args if not a.startswith("-")), None)
        return "suite" if sub == "run" else None
    return None


def _repo_root_arg(args: list[str]) -> str | None:
    for i, a in enumerate(args):
        if a == "--repo-root" and i + 1 < len(args):
            return args[i + 1]
        if a.startswith("--repo-root="):
            return a.split("=", 1)[1]
    return None


def _cd(cwd: Path, words: list[str]) -> Path:
    target = next((w for w in words[1:] if not w.startswith("-")), None)
    if target is None:
        return Path.home()
    p = Path(os.path.expanduser(target))
    return p if p.is_absolute() else cwd / p


ASSIGN_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", re.S)
VAR_RE = re.compile(r"^\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*))(.*)$", re.S)


def _expand(word: str, env: dict) -> str:
    """`$NAME...` / `${NAME}...` with NAME assigned earlier on this line; else unchanged.
    The restraint replay (2026-11-29) found 6 mutation runs written as
    `TOOL=<path>/mutation_check.py; python3 $TOOL ...`."""
    m = VAR_RE.match(word)
    if not m:
        return word
    name = m.group(1) or m.group(2)
    return env[name] + m.group(3) if name in env else word


def find_heavy(command: str, cwd: Path, depth: int = 0,
               env: dict | None = None) -> list[tuple[str, Path, str]]:
    """Every heavy job in `command`: (kind, directory it runs in, text for the message)."""
    if depth > MAX_DEPTH:
        return [("mutation", cwd, "(command nested too deep to check)")]
    env = dict(env or {})
    out = []
    for sc in simple_commands(command):
        if sc.words and all(ASSIGN_RE.match(w) for w in sc.words):
            for w in sc.words:                 # `TOOL=...` alone: remembered for later
                k, v = ASSIGN_RE.match(w).groups()
                if "$(" in v or "`" in v:
                    # a substitution's value is unknown until it runs; remembering the
                    # text made `C=$(eval echo $C)` expand into itself (replay, 2 rows)
                    env.pop(k, None)
                else:
                    env[k] = os.path.expanduser(_expand(v, env))
            # `out=$(python3 tools/mutation_check.py ...)` runs the job inside the value:
            # its substitutions are still judged (a first version skipped them; the
            # restraint replay found 20 such runs).
            for sub in sc.subs:
                out += find_heavy(sub, cwd, depth + 1, env)
            continue
        words = [_expand(w, env) for w in _strip_prefix(sc.words)]
        if words:
            head = os.path.basename(words[0])
            if head == "cd":
                cwd = _cd(cwd, words)
            elif head in SHELLS:
                for j, w in enumerate(words[1:-1], start=1):
                    if re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", w):
                        out += find_heavy(words[j + 1], cwd, depth + 1, env)
                        break
            elif head == "eval":
                out += find_heavy(" ".join(words[1:]), cwd, depth + 1, env)
            else:
                kind = heavy_kind(words)
                if kind:
                    where = cwd
                    root = _repo_root_arg(words) if kind == "suite" else None
                    if root:
                        p = Path(os.path.expanduser(root))
                        where = p if p.is_absolute() else cwd / p
                    out.append((kind, where, " ".join(words[:6])))
        for sub in sc.subs:
            out += find_heavy(sub, cwd, depth + 1, env)
    return out


def ungranted(command: str, cwd: Path) -> list[tuple[str, Path, str]]:
    """The heavy jobs in `command` with no fresh grant for their kind and worktree."""
    out = []
    for k, w, t in find_heavy(command, cwd):
        try:
            granted = fresh_grant(k, w) is not None
        except Exception:                 # no repo, unreadable file: no grant can be shown
            granted = False
        if not granted:
            out.append((k, toplevel(w), t))
    return out


def main() -> None:
    p = read_payload()
    if not p.ok:
        sys.exit(0)             # policy: fail open on an unreadable payload
    if p.tool_name != "Bash":
        sys.exit(0)
    cwd = Path(p.cwd or os.getcwd())
    misses = ungranted(p.command or "", cwd)
    if not misses:
        sys.exit(0)
    kind, top, text = misses[0]
    print(
        f"BLOCKED: heavy job with no grant from the organizer: `{text}` ({kind}, in {top}).\n\n"
        "A mutation run or a full suite starts only on the organizer's live GO, recorded as "
        "a grant (owner-approved 2026-11-29; two recurring swarm failures: a heavy job "
        "started without the org's GO).\n\n"
        "Instead: message the organizer \"ready for a <kind> slot in <worktree>\" and wait. "
        "The organizer reads memory and load, then writes the grant:\n"
        f"  PYTHONIOENCODING=utf-8 python3 tools/heavy_grant.py grant --kind {kind} "
        f"--worktree {top} --mem-free <pct> --load1 <n> --by <org>\n"
        "Then run the same command again. `heavy_grant.py check --kind <kind> --worktree "
        "<path>` shows whether a grant is in force. Do not respell the command to get past "
        "this hook.\n",
        file=sys.stderr)
    sys.exit(2)


if __name__ == "__main__":
    main()
