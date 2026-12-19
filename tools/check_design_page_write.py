#!/usr/bin/env python3
"""check_design_page_write.py -- PreToolUse hook (Write|Edit|MultiEdit|NotebookEdit, and Bash).

BLOCKS any writer other than tools/design_write.py of a design page: a DESIGN*.json or
DESIGN*.md file directly in an output/<swarm>/<section id>-scratch/ folder, for any section
id (S, L or org; 3125.F8). Reads are never blocked, so the hand-written DESIGN*.md pages from
before design_write stay readable as history; they are no longer writable by hand (3123.F11).
Built 2026-12-16 on branch design-page-1216, phase 1 of the design-page spec
(output/swarm-121326/design-research/SPEC.md), with the owner's guard-edit approval
(orchestration.md, 2026-12-16 20:48).

WHY. A design page is the spec for a capped or repeat-P0 fix, and its review is keyed to the
sha256 of the page JSON. design_write is what makes that hash mean something: it validates
every write, keeps IDs stable, re-runs the searches, and returns any edited page to draft.
A hand edit skips all of it and leaves the rendered .md disagreeing with the JSON.

WHAT IT CHECKS (enforcement tier: a check a gate reads; a tripwire against the agent, like
check_memory_frontmatter_write, not a boundary):
  Write / Edit / MultiEdit / NotebookEdit   the target path is a design page: blocked.
  Bash   every write the shared walk (check_memory_frontmatter_write.bash_actions) finds to
         a design page: a redirect, a heredoc, sed -i, tee, cp/mv onto it, an inline
         interpreter script that names a page and writes. A script FILE under this repo's
         tools/ is not read by that walk; here only tools/design_write.py (the writer) and
         tools/codex_verify.py (reads a page for review) may take a design page as an
         argument, as a word or as --name=value. Any other script under a tools/ folder that
         is given one is blocked, whether run by an interpreter, a shell, or directly.
  A path under a tests/ folder is not judged (HOOK_AUTHORING: a content hook must not
  judge its own fixtures).

ADVERSARY. The agent. It can edit this file or its settings entry (both guarded by
check_guard_edit_approval), or reach the file by a route the walk cannot see (a path built
from parts at run time). Not seen: writes through a tool under tools/ that takes no page
path argument.
Fail policy: an unreadable payload exits 0 (open); a payload cut off at the intake cap
exits 2 when its raw text names a design page; a Bash command the walk cannot parse exits 2.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hook_runtime import read_payload  # noqa: E402
import check_memory_frontmatter_write as cm  # noqa: E402  (shared Bash write walk)

NAME = "check_design_page_write"
WRITER = "design_write.py"
# Backticked `design_write.py <op>` so tests/scripts/test_writer_coverage.py checks each
# operation this route names still exists in the writer.
ROUTE = ("route: tools/design_write.py is the only writer of design pages: "
         "`design_write.py new`, `design_write.py set-rows`, `design_write.py run-search`, "
         "`design_write.py refresh`, `design_write.py add-item`, `design_write.py supersede`, "
         "`design_write.py finalize`, `design_write.py render`; a page whose JSON says "
         "\"schema\": 1: run `design_write.py migrate` on it; a hand-written page with no JSON is "
         "read-only history")
# Case-insensitive: on a case-insensitive disk design.md IS DESIGN.md.
# The folder is <section id>-scratch with design_write's section grammar (SECTION_RE: S3,
# L2, S12b, org, org-x), so another *-scratch folder is not judged (Codex r1 C-F3).
SECTION_DIR = r"(?:[sl]\d+[a-z]?|org[a-z0-9-]*)-scratch"
SCOPE = re.compile(rf"(?:^|/)output/[^/]+/{SECTION_DIR}/DESIGN[^/]*\.(?:json|md)$", re.I)
FIXTURES = re.compile(r"(?:^|/)tests/")
# Script text names a page only by its scratch folder and file name together. A bare
# "DESIGN.md" matched another project's tool that mentions its own root DESIGN.md (restraint
# replay 2026-12-16: 38 false blocks of 47). A relative name after a cd is still resolved by
# the shared walk's literal check.
NAMES = re.compile(rf"(?<![\w-]){SECTION_DIR}/DESIGN[\w.\-]*\.(?:json|md)\b", re.I)
# tools/ scripts that may take a page argument: the writer, and codex_verify, which reads a
# page for review (--page) and never writes it (Fable r1 A-F1).
PAGE_TOOLS = {WRITER, "codex_verify.py"}
SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}
# Interpreter options that take the next word as their value (Fable r1 C-F4).
VALUE_OPTS = {"-X", "-W", "-Q", "-I", "-e", "-E", "-r", "--require", "--eval", "--import"}
COPIERS = {"cp", "mv", "install", "ln", "rsync", "ditto"}
IN_PLACE = {"perl", "ruby"}
PAGE_NAME = re.compile(r"^DESIGN[^/]*\.(?:json|md)$", re.I)
SCRATCH_DIR = re.compile(rf"(?:^|/)output/[^/]+/{SECTION_DIR}/?$", re.I)
SWARM_DIR = re.compile(r"(?:^|/)output/[^/]+/?$")


def in_scope(path: str, cwd: str = "") -> bool:
    """A design page: DESIGN*.json or DESIGN*.md directly in an <id>-scratch run folder."""
    p = cm._norm(path or "", cwd)
    return bool(p) and bool(SCOPE.search(p)) and not FIXTURES.search(p)


def names_scope(text: str) -> bool:
    return NAMES.search(text or "") is not None


def _operands(word: str) -> list:
    """A word, and for --name=value also its value (Codex r1 C-F2)."""
    return [word] + ([word.split("=", 1)[1]] if word.startswith("-") and "=" in word else [])


def _cwds(command: str, cwd: str):
    """(simple command words, the cwd it runs in): a literal `cd DIR` moves the cwd for the
    commands after it; a `cd` to anything not literal makes it unknown (None) (Fable r1 C-F7)."""
    env = cm.command_assignments(command)
    for sc in cm.simple_commands(command):
        words = list(sc.words)
        words = words[cm._program_index(words):]
        if words[:1] == ["cd"]:
            dest = words[1] if len(words) > 1 else ""
            if cwd is not None and dest and "$" not in dest and "`" not in dest:
                cwd = os.path.normpath(os.path.join(cwd, os.path.expanduser(dest)))
            else:
                cwd = None
        yield words, cwd, env           # a cd itself is no copier, interpreter or tools script


def _judge(path: str, cwd) -> bool:
    """A path argument is a page: in scope from the known cwd, or, after a cd this hook could
    not follow, any relative word naming a DESIGN page file (fail closed)."""
    if cwd is None and not path.startswith("/"):
        return bool(PAGE_NAME.match(os.path.basename(path)))
    return in_scope(path, cwd or "")


def placed_pages(command: str, cwd: str) -> list:
    """Shapes the shared walk does not see (Fable r1 C-F2, C-F5): a copy or move whose
    destination is a scratch folder and whose source is a page file (or whose destination is
    a run folder and whose source is a scratch folder), and an in-place perl/ruby edit."""
    out = []
    for words, here, env in _cwds(command, cwd):
        if not words:
            continue
        prog = os.path.basename(words[0])
        args = [x for w in words[1:] for x in cm._expand(w, env)]
        pos = [a for a in args if not a.startswith("-")]
        if prog in COPIERS and len(pos) >= 2:
            dest = cm._norm(pos[-1], here or "") if here is not None else pos[-1]
            srcs = [os.path.basename(a.rstrip("/")) for a in pos[:-1]]
            if SCRATCH_DIR.search(dest) and any(PAGE_NAME.match(x) for x in srcs):
                out.append(f"{prog}: a page file copied or moved into a scratch folder")
            elif SWARM_DIR.search(dest) and any(re.fullmatch(SECTION_DIR, x, re.I) for x in srcs):
                out.append(f"{prog}: a scratch folder copied or moved into a run folder")
        if prog in IN_PLACE and any(re.match(r"^-[a-zA-Z]*i", a) for a in args) and any(
                _judge(a, here) for a in pos):
            out.append(f"{prog}: an in-place edit of a design page")
    return out


def other_tool_writers(command: str, cwd: str) -> list:
    """A script under a tools/ folder, other than PAGE_TOOLS, given a design page as an
    argument: run by an interpreter, by a shell (bash tools/x.sh; Codex r1 C-F1) or directly
    (./tools/x.sh)."""
    out = []
    for words, here, env in _cwds(command, cwd):
        if not words:
            continue
        prog = os.path.basename(words[0])
        i, module = 0, False
        if cm._is_interpreter(prog) or prog in SHELLS:
            i = None
            n = 1
            while n < len(words):
                w = words[n]
                if w == "-m":
                    i, module = n + 1, True
                    break
                if w in VALUE_OPTS:
                    n += 2
                    continue
                if not w.startswith("-"):
                    i = n
                    break
                n += 1
        if i is None or i >= len(words):
            continue
        rest = [x for w in words[i + 1:] for o in _operands(w) for x in cm._expand(o, env)]
        if module:
            # python3 -m json.tool IN OUT: a module given a page as its last positional of
            # two or more is writing it (Fable r1 C-F4).
            pos = [a for a in rest if not a.startswith("-")]
            if len(pos) >= 2 and _judge(pos[-1], here):
                out.append(f"-m {words[i]}: a module given a design page as its output")
        script = Path(words[i])         # a module name has no tools/ folder: skipped below
        if "tools" not in script.parts[:-1] or script.name in PAGE_TOOLS:
            continue
        if any(_judge(x, here) for x in rest):
            out.append(f"{script.name}: a tools/ script other than {WRITER} given a "
                       "design page")
    return out


def _stdin_is_data(command: str) -> bool:
    """Every interpreter in the command runs a PAGE_TOOLS script file (no -c, -e or `-`), so a
    heredoc there is the tool's --json - input, not code. The shared walk judges a heredoc
    as script text even beside a script file, which refused the writer's own stdin form
    whenever a row's text spelled a write call (Fable r1 C-F3)."""
    seen = False
    for words, _here, _env in _cwds(command, ""):
        prog = os.path.basename(words[0]) if words else ""
        if not (cm._is_interpreter(prog) or prog in SHELLS):
            continue
        args = words[1:]
        script = next((w for w in args if not w.startswith("-")), None)
        if "-c" in args or "-e" in args or "-" in args[:args.index(script) if script in args
                                                         else len(args)] or not script:
            return False
        if Path(script).name not in PAGE_TOOLS or "tools" not in Path(script).parts[:-1]:
            return False
        seen = True
    return seen


def judge(p) -> list:
    """Every reason to block this call; [] to allow."""
    tool, ti = p.tool_name, p.tool_input
    reasons: list = []
    if tool == "Bash":
        try:
            data = _stdin_is_data(p.command)
            reasons = [f"{Path(a.target).name}: {a.shape.removeprefix('blocked:')}"
                       for a in cm.bash_actions(p.command, p.cwd, in_scope, names_scope)
                       if not (data and a.target == "(script)")]
            reasons += other_tool_writers(p.command, p.cwd)
            reasons += placed_pages(p.command, p.cwd)
        except Exception as e:
            # Fail CLOSED, as check_memory_frontmatter_write does: an uncaught error exits 1,
            # which Claude Code treats as allow.
            reasons = [f"(command): it could not be parsed ({type(e).__name__}), so a write "
                       "to a design page cannot be ruled out"]
    elif tool in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        target = ti.get("file_path") or ti.get("notebook_path") or ""
        if in_scope(target, p.cwd):
            reasons = [f"{Path(target).name}: a {tool} of a design page"]
    return reasons


def main() -> None:
    p = read_payload()
    if not p.ok:
        if p.truncated and names_scope(p.raw):
            sys.stderr.write(f"BLOCKED by {NAME}: the payload was cut off at the intake cap, "
                             "so a write to a design page could not be ruled out\n")
            sys.exit(2)
        sys.exit(0)          # unreadable payload: fail open (policy)
    reasons = judge(p)
    if reasons:
        sys.stderr.write(f"BLOCKED by {NAME}: design pages\n"
                         + "".join(f"  - {r}\n" for r in reasons) + f"  {ROUTE}\n")
        sys.exit(2)


if __name__ == "__main__":
    main()
