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
         a design page: a redirect, a heredoc, sed -i, tee, cp/mv onto it, perl/ruby -i, an
         inline interpreter script that names a page and writes. Then this hook's policy over
         the walk's structured operations (write_ops; redesign 2026-12-17, owner ruling
         "Redesign guard now", after 7.F1 and 7.F2 repeated fixed P0s because this hook
         parsed command text itself):
           copy  a page file, by source name, landing in a scratch folder, in any copier
                 option form the walk parses (-t DIR, --target-directory=DIR), and into `.`
                 or a folder after a cd the walk cannot follow; a folder's contents or a
                 glob that could hold a page copied into a scratch folder; a folder on disk
                 holding a page that the copy lands in scope; a scratch folder landing in a
                 run folder. cp, mv, install, rsync, ln, ditto.
           run   a script FILE under a tools/ folder, or a tools.X module: the walk does not
                 read it (reviewed code). Only tools/design_write.py (the writer) and
                 tools/codex_verify.py (reads a page for review) may take a design page as an
                 argument, as a word or as --name=value. Any other tools/ script given one is
                 blocked, run by an interpreter, a shell, `source` / `.`, directly, or as
                 `python3 -m tools.x`. Another module given a page as its last of two or more
                 operands (python3 -m json.tool IN OUT) is blocked.
           script  inline code that names a page and a scratch folder and copies into the
                 folder (24.F10).
         Commands inside a shell's own code (`bash -c CODE`, `bash <<EOF`) are judged the
         same way. This hook parses no command text of its own.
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

import fnmatch
import glob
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
# Or a page name as its own literal AND a scratch folder named elsewhere in the text (Fable
# g2 24.F10: shutil.copy('/tmp/DESIGN-x.json', '<run>/s3-scratch/') names neither together).
PAGE_LITERAL = re.compile(r"""(?:^|['"/])DESIGN[\w.\-]*\.(?:json|md)['"]""", re.I | re.M)
SCRATCH_NAMED = re.compile(rf"(?<![\w-]){SECTION_DIR}(?![\w-])", re.I)
# tools/ scripts that may take a page argument: the writer, and codex_verify, which reads a
# page for review (--page) and never writes it (Fable r1 A-F1).
PAGE_TOOLS = {WRITER, "codex_verify.py"}
PAGE_NAME = re.compile(r"^DESIGN[^/]*\.(?:json|md)$", re.I)
SCRATCH_DIR = re.compile(rf"(?:^|/)output/[^/]+/{SECTION_DIR}/?$", re.I)
SWARM_DIR = re.compile(r"(?:^|/)output/[^/]+/?$", re.I)   # 24.F8: case-insensitive disk
OUTPUT_DIR = re.compile(r"(?:^|/)output(?:/|$)", re.I)
# Names a glob source is tried against: a glob that could expand to a page (Fable g1 W F6).
_PAGE_SAMPLES = ("DESIGN.md", "DESIGN.json", "DESIGN-x.md", "DESIGN-x.json",
                 "DESIGN-DP-x-S3-1.json", "DESIGN-DP-x-S3-1.md")
# A source tree on disk is searched this deep, and over at most this many folders.
_TREE_DEPTH, _TREE_DIRS = 3, 400


def in_scope(path: str, cwd: str = "") -> bool:
    """A design page: DESIGN*.json or DESIGN*.md directly in an <id>-scratch run folder."""
    p = cm.norm(path or "", cwd)
    return bool(p) and bool(SCOPE.search(p)) and not FIXTURES.search(p)


def names_scope(text: str) -> bool:
    text = text or ""
    return NAMES.search(text) is not None or (
        PAGE_LITERAL.search(text) is not None and SCRATCH_NAMED.search(text) is not None)


def _no_folder(_path: str) -> bool:
    """No folder is guarded as a whole: a copy into a scratch folder is judged by the names
    of what lands there (_op_reasons), not by the folder. Passed to the walk so its memory
    folder rule does not apply here (6.F8)."""
    return False


def _scratch_folder(path: str) -> bool:
    """A script whose write target IS a scratch folder (a copy into it) may land a page
    there; the walk asks only for scripts that name a page (24.F10)."""
    return bool(SCRATCH_DIR.search(path)) and not FIXTURES.search(path)


def _resolved(path: str, op) -> list:
    """Where a path in an operation may be: every dir the walk says it could run in."""
    return [cm.norm(path, d) for d in op.dirs]


def _is_page(path: str, op) -> bool:
    """A path in an operation is a page from some dir the command may run in. After a cd
    the walk could not follow, a relative path is a page when its NAME is (fail closed)."""
    if op.unknown and not os.path.isabs(path) and not path.startswith("~"):
        return bool(PAGE_NAME.match(os.path.basename(path)))
    return any(in_scope(q) for q in _resolved(path, op))


def _looks_like_folder(path: str) -> bool:
    """A copy destination written as a folder: a trailing /, `.`/`..`, or a scratch folder's
    name. After a cd the walk cannot follow, a page copied there lands by its own name."""
    base = os.path.basename(path.rstrip("/"))
    return path.endswith("/") or base in (".", "..", "") or bool(
        re.fullmatch(SECTION_DIR, base, re.I))


def _braces(word: str) -> list:
    """`a{b,c}d` as the shell expands it, one group at a time (Fable g2 W F2: a page pair
    `DESIGN-x.{json,md}` was neither a page name nor a glob)."""
    m = re.search(r"\{([^{}]*,[^{}]*)\}", word)
    if not m:
        return [word]
    return [x for alt in m.group(1).split(",")
            for x in _braces(word[:m.start()] + alt + word[m.end():])]


def _landing_names(src: str, op) -> list | None:
    """The names a folder's contents (`dir/`, `dir/.`, `.`) or a glob source lands under,
    read from disk now (the hook runs just before the command); None when the disk cannot
    say (a lost cd, a missing folder, a glob that matches nothing)."""
    if op.unknown and not os.path.isabs(src) and not src.startswith("~"):
        return None
    # Read where the copy runs, as tree copies are (Fable g3 W F1: the starting folder's
    # own files answered for a glob run after `cd STAGE`).
    for q in [cm.norm(src, op.here or "")]:
        try:
            names = (os.listdir(q) if not any(c in os.path.basename(src) for c in "*?[")
                     else [os.path.basename(m) for m in glob.glob(q)])
        except OSError:
            continue
        if names:
            return names
    return None


def _contents_may_hold_page(src: str, op) -> bool:
    """A source whose landing names are not its own: a folder's contents (`dir/`, `dir/.`,
    `.`) or a glob (Fable g1 W F6, 24.F3). Judged by the names on disk; when the disk
    cannot say, by whether a glob could match a page name, and a folder's contents fail
    closed."""
    base = os.path.basename(src)
    contents = src.endswith("/") or base in (".", "")
    if not contents and not any(c in base for c in "*?["):
        return False
    names = _landing_names(src, op)
    if names is not None:
        return any(PAGE_NAME.match(n) for n in names)
    return contents or any(fnmatch.fnmatch(n.lower(), base.lower()) for n in _PAGE_SAMPLES)


def _tree_pages(root: str):
    """(relative folder, file name) of every page-named file under `root`, to _TREE_DEPTH
    levels and _TREE_DIRS folders."""
    for seen, (here, subdirs, files) in enumerate(os.walk(root), 1):
        rel = os.path.relpath(here, root)
        if seen >= _TREE_DIRS or rel.count(os.sep) >= _TREE_DEPTH:
            subdirs[:] = []
        yield from ((rel, f) for f in files if PAGE_NAME.match(f))


def _tree_lands_page(op, src: str) -> bool:
    """A source folder on disk holding a page in a scratch folder, copied to an output/
    folder where that page lands in scope (`cp -r /backup/swarm-x output/`). Only a
    destination under an output/ folder: a whole checkout copied to a scratch area holds
    pages too (restraint replay 2026-12-17: 30 false blocks without this). The source is
    searched where the walk says the copy runs (Codex g2 W F1: the first folder the
    command named was searched, not the last cd)."""
    # The folder the copy runs in, as the walk followed it: a fail-closed search of every
    # folder the command named reached the checkout root from `cd STAGE && rsync -a ./ X`
    # (restraint replay 2026-12-17). A link lands no copy of a page (ln is judged by name).
    lost = op.unknown and not os.path.isabs(src) and not src.startswith("~")
    q = cm.norm(src, op.here or "")
    # A glob of folders lands each one by its own name (Fable g3 W F4: `cp -r
    # /backup/swarm-x/* output/swarm-x/` lands s3-scratch/ and its pages).
    roots = [] if lost or op.prog == "ln" else [m for m in glob.glob(q) if os.path.isdir(m)]
    to_output = any(OUTPUT_DIR.search(d) for d in _resolved(op.dest, op))
    # `src/`: rsync and BSD cp land the contents, GNU cp the folder (Fable g2 W F5), so
    # both. `src` lands as dest/src in a folder, or AS dest when dest is a new name.
    into = op.into_dir or op.dest.endswith("/") or len(roots) > 1 or any(
        os.path.isdir(d) for d in _resolved(op.dest, op))

    def bases(root: str) -> list:
        name = os.path.basename(root.rstrip("/"))
        return ([op.dest, os.path.join(op.dest, name)] if src.endswith(("/", "/.")) else
                [os.path.join(op.dest, name)] if into else [op.dest])
    return to_output and any(
        _is_page(os.path.normpath(os.path.join(b, rel, f)), op)
        for root in roots for rel, f in _tree_pages(root) for b in bases(root))


def _operands_of(args) -> list:
    """A module's operands: not an option, not the value the walk split from --name=value,
    and not a --name option's value when that value is not path-shaped (Fable g3 W F5:
    `json.tool --indent 2 PAGE` is a read, not IN OUT)."""
    out, skip = [], False
    for a in args:
        if skip:
            skip = False
            if "/" not in a and "." not in a:
                continue
        if a.startswith("-"):
            skip = a.startswith("--")
            continue
        out.append(a)
    return out


def _op_reasons(op) -> list:
    """Policy over the walk's operations, which the walk itself cannot decide.
    copy  what lands in a scratch folder: a page file by source name; a folder's contents
          or a glob that could hold a page; a folder on disk holding a page that lands in
          scope; a scratch folder landing in a run folder. The walk's own copier check is by
          destination only. Covers ln and ditto.
    run   a script under a tools/ folder, or a tools.X module, other than PAGE_TOOLS given a
          page: a tools/ script is reviewed code the walk does not read, so whether it writes
          the page is policy (the only writer is design_write). Any way of running it: an
          interpreter, a shell, `source` / `.`, directly, or `python3 -m tools.x`.
          Another module (python3 -m X IN OUT) given a page as its last of two or more
          operands: the walk does not know what a module writes; json.tool writes OUT."""
    out = []
    if op.kind == "copy":
        names = [n for s in op.sources for n in _braces(os.path.basename(s.rstrip("/")))]
        lost = op.unknown and not os.path.isabs(op.dest) and not op.dest.startswith("~")
        dests = [op.dest] if lost else _resolved(op.dest, op)
        # Fable g2 W F1: -t alone is not "into a scratch folder"; it only says the sources
        # land inside the destination.
        to_scratch = any(SCRATCH_DIR.search(d) for d in dests) or (
            lost and (op.into_dir or _looks_like_folder(op.dest)))
        joined = op.into_dir or to_scratch
        lands = [os.path.join(op.dest, n) for n in names] if joined else [op.dest]
        if any(_is_page(x, op) for x in lands):
            out.append(f"{op.prog}: a page file copied or moved into a scratch folder")
        elif to_scratch and any(_contents_may_hold_page(s, op) for s in op.sources):
            out.append(f"{op.prog}: a folder's contents or a glob that may hold a page "
                       "copied into a scratch folder")
        elif any(SWARM_DIR.search(d) for d in dests) and any(
                re.fullmatch(SECTION_DIR, n, re.I) for n in names):
            out.append(f"{op.prog}: a scratch folder copied or moved into a run folder")
        elif any(_tree_lands_page(op, s) for s in op.sources):
            out.append(f"{op.prog}: a folder holding a design page copied into scope")
    elif op.kind == "run":
        # The script as the walk resolves it (Fable g3 W F2: `cd tools && python3 x.py PAGE`
        # named no tools/ folder).
        script = Path(cm.norm(op.script, op.here or "")) if op.script else Path("")
        mod = op.module.split(".")
        tools_mod = len(mod) > 1 and mod[0] == "tools"
        name = mod[-1] + ".py" if tools_mod else script.name
        if op.module and not tools_mod:
            if len(_operands_of(op.args)) >= 2 and _is_page(_operands_of(op.args)[-1], op):
                out.append(f"-m {op.module}: a module given a design page as its output")
        elif (tools_mod or "tools" in script.parts[:-1]) and name not in PAGE_TOOLS and any(
                _is_page(a, op) for a in op.args):
            out.append(f"{name}: a tools/ script other than {WRITER} given a design page")
    return out


def judge(p) -> list:
    """Every reason to block this call; [] to allow."""
    tool, ti = p.tool_name, p.tool_input
    reasons: list = []
    if tool == "Bash":
        try:
            reasons = [f"{Path(a.target).name}: {a.shape.removeprefix('blocked:')}"
                       for a in cm.bash_actions(p.command, p.cwd, in_scope, names_scope,
                                                folder=_scratch_folder, into=_no_folder,
                                                scope_name=PAGE_NAME)]
            reasons += [r for op in cm.write_ops(p.command, p.cwd) for r in _op_reasons(op)]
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
