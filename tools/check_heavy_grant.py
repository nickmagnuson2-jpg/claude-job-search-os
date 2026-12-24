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
    "mutation"), except with --help / -h, mutation_check.py --list and mutation_sweep.py
    --targets, which run no mutant and no test;
  - tools/suite_record.py whose subcommand is `run` (kind "suite"); `status`, `check` and the
    others read only and pass.
Found in every simple command of the line, inside `bash -c` / `sh -c` strings, `eval` and
`$(...)` / backticks. A `cd DIR` earlier on the line moves the directory the job runs in.

THE GATE (v2, Fable r2 F1): the hook enforces nothing unless the organizer's gate is on
(`heavy_grant.py gate on --hours H --by ORG`; read through heavy_grant.gate_active, the one
definition). Outside a swarm run the owner's own sessions are never blocked, including the
/standup step that runs mutation_sweep.py --targets.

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
from shell_tokens import simple_commands, tokenize  # noqa: E402
from check_network_git import SHELLS, _strip_prefix  # noqa: E402
from heavy_grant import fresh_grant, gate_active, toplevel  # noqa: E402
from outside_text import Raw, render_command  # noqa: E402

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
        return None if _has_option(args, READ_ONLY_OPT[name]) else "mutation"
    if name == SUITE:
        return "suite" if _subcommand(args) == "run" else None
    return None


# The option with which each mutation tool runs no mutant and no test: --list prints the count,
# --targets rebuilds the sweep's target list (Fable 3475.F1, 2026-12-23).
READ_ONLY_OPT = {"mutation_check.py": "--list", "mutation_sweep.py": "--targets"}
# Both tools' options that take the next word as their value; --tests and --only take several
# words, and argparse ends those at the next option.
MUTATION_VALUE_OPTS = {"--timeout", "--max-hours", "--wait", "--allow-source-only", "--base",
                       "--state-dir"}


def _has_option(args: list[str], option: str) -> bool:
    """True when `option` is an option word of its own: not the value of the option before it,
    and not after `--`, where every word is a plain argument."""
    if "--" in args:
        args = args[:args.index("--")]
    return any(a == option and (i == 0 or args[i - 1] not in MUTATION_VALUE_OPTS)
               for i, a in enumerate(args))


# suite_record's top-level options that take the next word as their value (Fable r2 F2:
# `suite_record.py --repo-root /wt run` read /wt as the subcommand and passed ungranted).
SUITE_VALUE_OPTS = {"--repo-root"}


def _subcommand(args: list[str]) -> str | None:
    skip = False
    for a in args:                       # bounded by the argument count
        if skip:
            skip = False
            continue
        if a in SUITE_VALUE_OPTS:
            skip = True
            continue
        if not a.startswith("-"):
            return a
    return None


def _repo_root_arg(args: list[str]) -> str | None:
    for i, a in enumerate(args):
        if a == "--repo-root" and i + 1 < len(args):
            return args[i + 1]
        if a.startswith("--repo-root="):
            return a.split("=", 1)[1]
    return None


# A `$` or backtick the shell reads as plain text (inside single quotes, or escaped) is held
# as a private-use character while the line's variables are resolved, then put back.
# simple_commands drops the quotes, so without this `cd '$VAR'` read as `cd $VAR`
# (orchestration.md, 2026-12-20). Not covered: a `$` spelled as a code in $'\x24'.
_HELD = {"$": "\ue000", "`": "\ue001"}
_HOLD = str.maketrans(_HELD)
_RESTORE = str.maketrans({v: k for k, v in _HELD.items()})


def _hold_literals(command: str) -> str:
    """`command` with every literal `$` and backtick held. The body of a `$( )` or backtick
    substitution is left as written: find_heavy reads it as its own command."""
    out, last = [], 0
    for t in tokenize(command):
        if t.kind != "word":
            continue
        ends = {start: (kind, end) for kind, start, end in t.spans if kind in ("sq", "sub")}
        i = t.start
        # an unfinished quote gives a word that ends past the text
        while i < min(t.end, len(command)):
            kind, end = ends.get(i, ("", i))
            if kind == "sq":
                q = i + 1 if command[i] == "'" else i + 2          # past ' or $'
                out += [command[last:q], command[q:end].translate(_HOLD)]
                i = last = end
            elif kind == "sub" and end > i:
                i = end
            elif command[i] == "\\":
                if command[i + 1:i + 2] in _HELD:
                    out += [command[last:i], _HELD[command[i + 1]]]
                    last = i + 2
                i += 2
            else:
                i += 1
    return "".join(out) + command[last:]


def _restore(text: str) -> str:
    return text.translate(_RESTORE)


def _outer_expands(text: str) -> bool:
    """True when the shell expands something in `text` before it hands it to `bash -c` or
    `eval`: a `$` or backtick that _hold_literals did not hold. In `bash -c "cd '$X'"` the
    outer shell puts in X's value and only then does the inner shell read the quotes, so
    those quotes do not make the `$` plain text."""
    return any(ch in text for ch in _HELD)


TOPLEVEL_SUB = re.compile(r"^\$\(\s*git\s+rev-parse\s+--show-toplevel\s*\)$")


def _cd(cwd: Path | None, words: list[str]) -> Path | None:
    """The directory after `cd`, or None when it cannot be known before the line runs
    (Fable r2 F6: `cd $(...)` and `cd $HOME/x` were kept as literal text)."""
    target = next((w for w in words[1:] if not w.startswith("-")), None)
    if target is None:
        return Path.home()
    if TOPLEVEL_SUB.match(target.strip()):
        return cwd                       # the checkout's own top level: same worktree
    target = os.path.expandvars(os.path.expanduser(target))
    if "$" in target or "`" in target:
        return None
    p = Path(_restore(target))
    if p.is_absolute():
        return p
    return None if cwd is None else cwd / p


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
               env: dict | None = None, hold: bool = True) -> list[tuple[str, Path, str]]:
    """Every heavy job in `command`: (kind, directory it runs in, text for the message).
    hold False: an outer shell already expanded this text (_outer_expands), so a `$` inside
    its quotes is still read as a variable."""
    if depth > MAX_DEPTH:
        return [("mutation", cwd, "(command nested too deep to check)")]
    # hold False: a name's value is part of the text the outer shell already expanded
    env = {k: v if hold else _restore(v) for k, v in (env or {}).items()}
    out = []
    for sc in simple_commands(_hold_literals(command) if hold else command):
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
                out += find_heavy(sub, cwd, depth + 1, env, hold)
            continue
        words = [_expand(w, env) for w in _strip_prefix(sc.words)]
        if words:
            head = os.path.basename(words[0])
            if head == "cd":
                cwd = _cd(cwd, words)
            elif head in SHELLS:
                for j, w in enumerate(words[1:-1], start=1):
                    if re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", w):
                        # the inner shell reads this text itself, so it expands there
                        out += find_heavy(_restore(words[j + 1]), cwd, depth + 1, env,
                                          not _outer_expands(words[j + 1]))
                        break
            elif head == "eval":
                text = " ".join(words[1:])
                out += find_heavy(_restore(text), cwd, depth + 1, env,
                                  not _outer_expands(text))
            else:
                kind = heavy_kind(words)
                if kind:
                    where = cwd
                    root = _repo_root_arg(words) if kind == "suite" else None
                    if root:
                        where = _cd(cwd, ["cd", root])
                    out.append((kind, where, _restore(" ".join(words[:6]))))
        for sub in sc.subs:
            out += find_heavy(sub, cwd, depth + 1, env, hold)
    return out


def ungranted(command: str, cwd: Path) -> list[tuple[str, Path | str, str]]:
    """The heavy jobs in `command` with no fresh grant for their kind and worktree. A job
    whose directory cannot be resolved needs a fresh grant of its kind in ANY worktree of
    this repository (heavy_grant.fresh_grant any_worktree; Fable r2 F6)."""
    out = []
    for k, w, t in find_heavy(command, cwd):
        try:
            if w is None:
                granted = fresh_grant(k, cwd, any_worktree=True) is not None
            else:
                granted = fresh_grant(k, w) is not None
        except Exception:                 # no repo, unreadable file: no grant can be shown
            granted = False
        if not granted:
            out.append((k, "<a directory set at run time>" if w is None else toplevel(w), t))
    return out


def _gate_on(cwd: Path) -> bool:
    """The organizer's gate (heavy_grant.gate_active, the one definition). Outside a git
    checkout there is no gate to read, so nothing is enforced."""
    try:
        return gate_active(cwd)
    except Exception:
        return False


def main() -> None:
    p = read_payload()
    if not p.ok:
        sys.exit(0)             # policy: fail open on an unreadable payload
    if p.tool_name != "Bash":
        sys.exit(0)
    cwd = Path(p.cwd or os.getcwd())
    if not _gate_on(cwd):
        sys.exit(0)             # no swarm run in progress: the owner's own sessions pass
    misses = ungranted(p.command or "", cwd)
    if not misses:
        sys.exit(0)
    kind, top, text = misses[0]
    print(
        f"BLOCKED: heavy job with no grant from the organizer: `{render_command([text])}` "
        f"({kind}, in {top}).\n\n"
        "A mutation run or a full suite starts only on the organizer's live GO, recorded as "
        "a grant (owner-approved 2026-11-29; two recurring swarm failures: a heavy job "
        "started without the org's GO).\n\n"
        "Instead: message the organizer \"ready for a <kind> slot in <worktree>\" and wait. "
        "The organizer reads memory and load, then writes the grant:\n"
        # Raw: only the option names, fixed words of this hook. kind, top and the three
        # <placeholders> (blanks the organizer fills) are quoted, so the line stays one
        # readable command even before it is filled.
        "  " + render_command(["PYTHONIOENCODING=utf-8", "python3", "tools/heavy_grant.py",
                               "grant", Raw("--kind"), kind, Raw("--worktree"), top,
                               Raw("--mem-free"), "<pct>", Raw("--load1"), "<n>",
                               Raw("--by"), "<org>"]) + "\n"
        "Then run the same command again. `heavy_grant.py check --kind <kind> --worktree "
        "<path>` shows whether a grant is in force. Do not respell the command to get past "
        "this hook.\n",
        file=sys.stderr)
    sys.exit(2)


if __name__ == "__main__":
    main()
