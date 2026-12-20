#!/usr/bin/env python3
"""check_memory_frontmatter_write.py -- PreToolUse hook (Write|Edit|MultiEdit, and Bash).

BLOCKS a write to a memory rule file (the live memory tier of this repo's main checkout)
that would leave its frontmatter invalid or change its state outside the sanctioned
writers. Built 2026-11-22 as B2 of the learning-loop build (org job-search-68).
WIRING: this hook runs only once .claude/settings.json registers it (PreToolUse,
Write|Edit|MultiEdit|Bash); tests/scripts/test_b2_hooks_registered.py checks that.

WHY. The state matrix (output/memory-hygiene/112226-state-matrix.md) gives every memory
state one typed field and one validating writer, memory_frontmatter.write(). A replay of
every session transcript (output/memory-hygiene/112226-b2-replay-corpus.jsonl) found the
fields written five ways, none validated: Write and Edit, heredoc creates and appends,
`sed -i`, and inline Python. Files whose frontmatter no strict reader can parse were
written exactly that way.

WHAT IT CHECKS (policy; the reader and validator are memory_frontmatter.check_text):
  Write / Edit / MultiEdit   the file as it would be after the call (an Edit is applied to
                             the current text) must pass check_text(new, current). An
                             existing file's `occurrences` may not change here: a fire is
                             recorded with `memory_write.py bump`, the only path that
                             changes a count (memory_frontmatter.record_fire). A create may
                             set the initial value.
  Bash                       per write target in a memory rule file:
    heredoc / echo / printf create (`>`)  validated like a Write.
    append (`>>`)                         allowed unless the text opens a frontmatter block
                                          or sets a state key on a line of its own.
    anything else                         blocked: `sed -i`, `tee`, `dd`, `truncate`,
                                          perl/ruby -i, a redirect from a program,
                                          cp/mv/install/rsync/ditto/scp/ln INTO the folder, and an
                                          interpreter (python, node, perl, ruby) whose
                                          script names a memory rule file and contains a
                                          write call. A shell's own code (`bash -c CODE`,
                                          `bash <<EOF`) is walked the same way.
                                          Route: memory_write.py set / bump, or Edit.
  A script FILE under this repo's tools/ is reviewed code and is not judged here.

SCOPE. `*.md` directly in the live memory folder, except MEMORY.md, index-*, archive-*
and promotion-backlog*, which carry no rule frontmatter. Reads and copies OUT of
the folder are never blocked. tests/ fixtures and other folders are out of scope.

ADVERSARY. The agent. It can edit this file or its settings entry (both behind
check_guard_edit_approval), assemble a path the parser cannot see, or run a script
elsewhere that writes the file. This is a TRIPWIRE for the accidental case, not a
boundary. Measured on the replay: see the B2 entries in data/workstreams/memory-hygiene.md.

Fail policy: an unreadable payload exits 0 (open). A payload truncated at the intake cap
exits 2 when its raw text names a memory rule path, because the guard could not see it.
"""
from __future__ import annotations

import os
import re
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hook_runtime import read_payload, claude_project_dir  # noqa: E402
from vault_paths import main_checkout  # noqa: E402
from shell_tokens import SimpleCommand, simple_commands, tokenize  # noqa: E402
from check_public_pii import (extract_write_targets, command_assignments,  # noqa: E402
                              _expand_vars, _command_positions, _WRAPPERS)
import memory_frontmatter as mf  # noqa: E402
from shell_writes import _UNKNOWN, _PyWrites, is_repo_tools_dir  # noqa: E402

TOOLS_DIR = Path(os.path.dirname(os.path.abspath(__file__)))
# MEMORY_HOOK_REPO: tests and the staged copy only (the installed hook lives in tools/).
REPO_ROOT = Path(os.environ.get("MEMORY_HOOK_REPO") or main_checkout(TOOLS_DIR.parent))
HOME = os.path.expanduser("~")

NAME = "check_memory_frontmatter_write"
ROUTE = ("route: `memory_write.py set <file> key=value` for a state field, "
         "`memory_write.py bump <file> --fire \"$(cat -- <file:fire>)\"` for a fire "
         "(what happened, with its date), or the Edit/Write tool for prose. Each <file:NAME> is a path: write the text to a file, then use the path outside_text.py value-path prints for it.")

STATE_KEYS = ("promoted", "occurrences", "reopen_gate", "reopen_at", "exit_path", "terminal",
              "last_cited", "promoted_date", "exit1_gate", "exit1_evidence", "skill_file",
              "skill_step", "detector_signature")
_STATE_LINE = re.compile(r"^\s*(" + "|".join(STATE_KEYS) + r")\s*:", re.M)
_NOT_RULE_FILE = re.compile(r"^(MEMORY\.md|index-.*|archive-.*|promotion-backlog.*)$")
INTERPRETERS = frozenset({"python", "python3", "node", "perl", "ruby"})
_INTERP_VERSIONED = re.compile(r"^python3\.\d+$")
# Writes whose destination a regex cannot see: always treated as touching the file.
_OPAQUE_WRITE = re.compile(r"os\.replace|os\.rename|shutil\.(copy|move)|\.rename\(|"
                           r"writeFileSync|writeFile\(|appendFileSync")
_OPEN_FOR_WRITE = re.compile(r"open\(\s*([^,()]*(?:\([^()]*\))?[^,()]*)\s*,\s*['\"][wax+]")
# Receivers: Path('literal'); a Path built from a name, `pathlib.Path(p)` (replay hJAMpo,
# a bump helper writing each rule file it is passed), which is opaque; or a name.
_WRITE_METHOD = re.compile(r"((?:Path\(\s*['\"][^'\"]*['\"]\s*\))|[\w.]*Path\([^()'\"]*\)|[\w.\[\]]+)"
                           r"\.write_(?:text|bytes)\(")
_PERL_OPEN_OUT = re.compile(r"""\bopen\s*\(?\s*(?:my\s+)?[$\w]+\s*,\s*['"]\s*(?:\+?>{1,2}|\+<)""")
_NAME_ASSIGN = re.compile(r"^[ \t]*([A-Za-z_]\w*)[ \t]*=[ \t]*(['\"])([^'\"\n]+)\2[ \t]*$", re.M)
_LITERAL = re.compile(r"\s*(?:Path\(\s*)?(['\"])([^'\"]+)\1\s*\)?\s*")
_BARE_WRITE = re.compile(r"(?<!sys\.stdout)(?<!sys\.stderr)\.write\(")   # a handle's write
_COMPOUND_PREFIX = frozenset({"do", "then", "else", "elif", "!", "{", "time"})


def memory_dir() -> Path:
    override = os.environ.get("MEMORY_HOOK_DIR")          # tests only
    return Path(override) if override else claude_project_dir(REPO_ROOT) / "memory"


def _norm(path: str, cwd: str = "") -> str:
    p = path.replace("\\", "/")
    if p.startswith("~/"):
        p = HOME + p[1:]
    else:                            # `$HOME/...` arrives already expanded by _expand_vars
        p = os.path.join(cwd, p)     # an absolute p, or an empty cwd, leaves p as it is
    return os.path.normpath(p) if p else p


# A destination that starts in a fresh temp folder: `$(mktemp -d)/x`, `` `mktemp -d`/x ``.
_TEMP_DEST = re.compile(r"""^["']?(?:\$\(\s*mktemp\b[^)]*\)|`\s*mktemp\b[^`]*`)""")


def _is_memory_dir_or_ancestor(path: str) -> bool:
    """The path is the memory folder or any folder above it (a tree copy into an ancestor
    lands the tree's memory/ subtree in the folder; Fable r4 F1), by file identity."""
    if not path:
        return False
    m = memory_dir()
    for c in (m, *m.parents):
        try:
            if os.path.samefile(path, c):
                return True
        except OSError:
            if os.path.realpath(path) == os.path.realpath(str(c)):
                return True
    return False


def in_scope(path: str, cwd: str = "") -> bool:
    """A memory rule file: an .md directly in the live memory folder, not an index."""
    p = Path(_norm(path, cwd))      # "" normalises to "", whose parent is "."
    return (p.parent == memory_dir() and p.suffix == ".md"
            and not _NOT_RULE_FILE.match(p.name))


def _names_scope(text: str) -> bool:
    """The text names a memory rule file by path (absolute, ~ or $HOME form)."""
    md = str(memory_dir())
    tail = md[len(HOME):] if md.startswith(HOME) else md
    pat = (re.escape(md) + r"/([\w.\-]+\.md)|(?:~|\$HOME|\$\{HOME\})"
           + re.escape(tail) + r"/([\w.\-]+\.md)")
    return any(not _NOT_RULE_FILE.match(m.group(1) or m.group(2))
               for m in re.finditer(pat, text))


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _occurrences(text: str | None):
    if text is None:
        return None
    fields, defect = mf.read(text)
    return None if defect else fields.get("occurrences")


def judge_text(path: Path, new: str) -> list[str]:
    """Reasons the file must not become `new`; [] when it may."""
    old = _read(path)
    reasons = []
    # The count's TYPE (a create's `occurrences: two`, Grok confirmation F2) is checked by
    # learning_state.validate_fields through mf.check_text below: one definition (67539428).
    before, after = _occurrences(old), _occurrences(new)
    if before is not None and after != before:
        reasons.append(f"occurrences: {before} -> {after} is a count change; record "
                       f"a fire with `memory_write.py bump {path.name} --fire \"$(cat -- <file:fire>)\"`")
    reasons += mf.check_text(new, old, memory_dir=memory_dir(), repo_root=REPO_ROOT)
    return reasons


def apply_edits(text: str, edits: list) -> str | None:
    """The text after Edit/MultiEdit replacements; None when an old_string is absent (the
    tool refuses that call itself, so there is nothing for this hook to judge)."""
    for e in edits:
        old, new = e.get("old_string", ""), e.get("new_string", "")
        if not old or old not in text:
            return None
        text = text.replace(old, new) if e.get("replace_all") else text.replace(old, new, 1)
    return text


@dataclass
class Action:
    target: str
    shape: str            # create | append | blocked:<why>
    content: str = ""


def _bound_once(name: str, inline: str) -> bool:
    """`name` is bound exactly once in the script: a plain `=`, a `for name in`, or an
    `as name`. A later rebinding by any expression makes the earlier literal unsafe to
    trust (Codex combined-r2 F1: `out = str(Path(rule))` after `out = '/tmp/x'`)."""
    n = re.escape(name)
    return len(re.findall(rf"^[ \t]*{n}[ \t]*=(?!=)|\bfor[ \t]+{n}[ \t]+in\b|\bas[ \t]+{n}\b",
                          inline, re.M)) == 1


def _python_writes(inline: str, cwd: str, scope, names_scope, folder=None) -> bool | None:
    """D5 (Nick 2026-11-29, N2): a Python script's write targets from the analysis the guard
    hook uses (shell_writes._PyWrites, one definition). True when a target may be a file
    `scope` accepts; None when the analysis cannot read the script (not Python, a syntax
    error, an import or a dynamic form it does not follow), so the caller keeps its own
    verdict. A target with an unknown part is in scope (fail closed, ORG f6 (B)).
    `folder(path)` says a write whose target is that folder may land a guarded file in it;
    the default is the memory folder or any folder above it (6.F8, 2026-12-17: the memory
    rule applied to every caller of the walk)."""
    import ast
    folder = folder or _is_memory_dir_or_ancestor
    try:
        w = _PyWrites(ast.parse(inline), [], fold_temp_dirs=True)
        targets = w.targets(cwd)
    except (SyntaxError, ValueError, RecursionError):
        return None
    if targets is None:
        return None
    if not targets and _BARE_WRITE.search(inline):
        # A write through a handle the script never opens (`fh.write(t)`): the analysis
        # sees no target, the regex rule below counts it as opaque. Keep that verdict.
        return None
    if w.strict and any(_UNKNOWN in t for t in targets):
        return True                                   # chdir or argparse: every target known

    # A copy, move or tree copy whose destination IS the folder or an ANCESTOR of it lands
    # rule files in the folder (Fable r3 F1 and r4 F1, F2, P0: main's regex rule blocked
    # these). A known target is judged by file identity against the folder and each of its
    # parents. An unknown target FAILS CLOSED (ORG f6 ruling (B), 2026-11-29): two rounds in a
    # row found a new spelling of one hole, so no name list decides it. D5's relief survives
    # only where the target is known: a literal path, or a plain mkdtemp()/TemporaryDirectory()
    # (shell_writes folds that to a fresh directory under the system temp dir).
    def may_be(t: str, d: str) -> bool:
        if _UNKNOWN not in t:
            n = _norm(t, d)
            return scope(n) or names_scope(t) or folder(n)
        return True
    return any(may_be(t, d) for i, t in enumerate(targets) for d in w.dirs_for(i, cwd))


def _resolves_into_scope(inline: str, cwd: str, scope) -> bool:
    """A Python script with a write target the shared analysis resolves COMPLETELY to a file
    `scope` accepts, whatever the text names (D5, 2026-11-29: `m='<memory dir>'` then
    open(f'{m}/feedback_x.md', 'w') named no rule path the pre-check reads, and passed on
    main). Only fully known targets count, so a script writing elsewhere is not examined
    further and nothing new blocks on an unknown part."""
    import ast
    try:
        w = _PyWrites(ast.parse(inline), [], fold_temp_dirs=True)
        targets = w.targets(cwd)
    except (SyntaxError, ValueError, RecursionError):
        return False
    # A copy of a rule-named file INTO the folder (or an ancestor): the destination is a
    # folder, so the source's name decides (Fable 124114357f F4; RULING Q330 a).
    rule_named = any(_SCOPE_NAME.match(os.path.basename(q)) for q in _QUOTED.findall(inline))
    return any(_UNKNOWN not in t and (scope(_norm(t, d)) or (
        rule_named and _is_memory_dir_or_ancestor(_norm(t, d))))
        for i, t in enumerate(targets or []) for d in w.dirs_for(i, cwd))


def script_writes(inline: str, cwd: str, scope, names_scope, folder=None,
                  python: bool = True) -> bool:
    """True when an interpreter script may write a file `scope` accepts. A Python script the
    shared analysis can read is judged by its resolved targets (_python_writes, D5). Any
    other script keeps the regex rule below: a write whose
    target is a string literal is judged by that literal; a write through a variable, a
    rename or a copy cannot be resolved here and counts as a write to the file (the script
    already names it). A script that only reads the file and writes a literal path
    elsewhere is allowed. `python` False (node, perl, ruby) skips the Python analysis: a
    one-line JS call also parses as Python, and finds no write there (g1, once -e code
    was walked as its own text)."""
    resolved = _python_writes(inline, cwd, scope, names_scope, folder) if python else None
    if resolved is not None:
        return resolved
    if _OPAQUE_WRITE.search(inline):
        return True
    # Perl: `open(F, '>', PATH)`, `open my $fh, '>>', PATH`, `open(F, ">PATH")`, then
    # print/syswrite on the handle (Codex 1241148a5b F1, P0). Judged by the quoted
    # path in the statement; a path held in a variable cannot be read, so it counts.
    for m in _PERL_OPEN_OUT.finditer(inline):
        stmt = inline[m.start():].split(";", 1)[0]
        paths = [q.lstrip("+<>= \t") for q in _QUOTED.findall(stmt)]
        paths = [q for q in paths if q]
        if not paths or any("$" in q for q in paths) or any(
                scope(_norm(q, cwd)) or names_scope(q) for q in paths):
            return True
    targets = _OPEN_FOR_WRITE.findall(inline) + _WRITE_METHOD.findall(inline)
    if not targets:
        return bool(_BARE_WRITE.search(inline))
    # A name bound once to a string literal is judged by that literal (Grok r1 F3: a copy
    # out through `out = '/tmp/x'` was blocked). A name bound more than once, or not to a
    # literal, stays opaque.
    binds: dict[str, list[str]] = {}
    for m in _NAME_ASSIGN.finditer(inline):
        binds.setdefault(m.group(1), []).append(m.group(3))
    paths = []
    for t in targets:
        # `Path(out)` / `pathlib.Path(out)`: judged by `out` (Codex combined F2).
        wrapped = re.fullmatch(r"\s*[\w.]*Path\(\s*([A-Za-z_]\w*)\s*\)\s*", t)
        t = wrapped.group(1) if wrapped else t
        lit = _LITERAL.fullmatch(t)
        if lit:
            paths.append(lit.group(2))
        elif len(binds.get(t.strip(), [])) == 1 and _bound_once(t.strip(), inline) and not re.search(
                r"\b" + re.escape(t.strip()) + r"\s*(\+=|\.|\[)", inline):
            paths.append(binds[t.strip()][0])
        else:
            return True
    return any(scope(_norm(p, cwd)) or names_scope(p) for p in paths)


_PRINTF_ESCAPES = {"n": "\n", "t": "\t", "\\": "\\", "'": "'", '"': '"'}


def printf_text(words: list[str]) -> str | None:
    """What `printf FORMAT [ARG...]` prints, for the subset this hook can be sure of: %s and
    %% conversions and the \\n \\t \\\\ escapes, the format reused while arguments remain
    (as the shell does). None for anything else (another conversion, an option, a backslash
    escape outside that set): the caller treats the write as opaque (Codex r1 F3)."""
    if not words or words[0].startswith("-"):
        return None
    fmt, args = words[0], list(words[1:])
    pieces, i = [], 0
    while i < len(fmt):
        c = fmt[i]
        if c == "\\":
            nxt = fmt[i + 1:i + 2]
            if nxt not in _PRINTF_ESCAPES:
                return None
            pieces.append(("lit", _PRINTF_ESCAPES[nxt]))
            i += 2
        elif c == "%":
            nxt = fmt[i + 1:i + 2]
            if nxt == "%":
                pieces.append(("lit", "%"))
            elif nxt == "s":
                pieces.append(("arg", ""))
            else:
                return None
            i += 2
        else:
            pieces.append(("lit", c))
            i += 1
    n_args = sum(1 for k, _ in pieces if k == "arg")
    out = []
    # Each pass takes at least one argument when the format has a %s, and a format with
    # none runs once, so max(len(args), 1) passes are all it can need; the break below
    # is the real stop. The bound keeps a wrong break condition from hanging the hook.
    for _ in range(max(len(args), 1)):
        for kind, text in pieces:
            out.append(text if kind == "lit" else (args.pop(0) if args else ""))
        if not args or n_args == 0:
            break
    return "".join(out)


def _expand(word: str, env: dict) -> list[str]:
    return (_expand_vars(word, env) or [word]) if "$" in word else [word]


def _literal_texts(command: str) -> set[str]:
    """Texts the shell will NOT expand: quoted-delimiter heredoc bodies, and words in which
    every `$` and backtick sits inside a single-quoted span (replay 2026-10-21: a printf
    format mixing '...' and "'" segments, with backticks inside the single quotes)."""
    # A text is literal only if EVERY token carrying it is: `'$V'` and `"$V"` decode to the
    # same text, and the simple-command words keep only the text (Grok confirmation F1).
    literal: dict[str, bool] = {}
    for t in tokenize(command):
        if t.kind == "heredoc":
            this = bool(t.quoted)
        elif not 0 <= t.start <= t.end <= len(command):
            # A span outside the command (shell_tokens offsets after backticks inside a
            # double-quoted word): it cannot be checked, so it is not literal. Before
            # 2026-11-29 this raised IndexError and the hook failed open (S9 replay 1: 17 real
            # commands).
            this = False
        else:   # literal when no `$` or backtick sits outside '...'
            sq = [(a, b) for k, a, b in t.spans if k == "sq"]
            active = [i for i in range(t.start, t.end) if command[i] in "$`"]
            this = all(any(a <= i < b for a, b in sq) for i in active)
        literal[t.text] = literal.get(t.text, True) and this
    return {text for text, ok in literal.items() if ok}


def expanded_content(content: str, literal: bool, env: dict) -> str | None:
    """The text the shell will write. A `$` or backtick outside a literal is expanded from
    the command's own assignments; None when that does not resolve to exactly one text
    (Codex confirmation F1: `V='  promoted: x'; printf '%s\\n' "$V" >> f` was judged on
    the literal `$V`)."""
    if literal or ("$" not in content and "`" not in content):
        return content
    if "`" in content or "$(" in content:
        return None
    values = _expand_vars(content, env)
    return values[0] if len(values) == 1 else None


def _program_index(words: list[str]) -> int:
    """Index of the word the shell runs, past leading assignments and wrappers."""
    positions = sorted(_command_positions(words))
    for k in positions:
        if _is_interpreter(os.path.basename(words[k])):
            return k
    return next((k for k in positions if os.path.basename(words[k]) not in _WRAPPERS),
                len(words))


_FIND_EXEC = frozenset({"-exec", "-execdir", "-ok", "-okdir"})


def _find_exec_commands(words: list[str]) -> list[list[str]]:
    """The command each -exec/-execdir/-ok/-okdir of a `find` runs, up to its `;` or `+`."""
    out: list[list[str]] = []
    i = 0
    while i < len(words):
        if words[i] in _FIND_EXEC:
            j = i + 1
            while j < len(words) and words[j] not in (";", "\\;", "+"):
                j += 1
            out.append(words[i + 1:j])           # an empty one runs nothing
            i = j
        i += 1
    return out


def _is_interpreter(prog: str) -> bool:
    return prog in INTERPRETERS or bool(_INTERP_VERSIONED.match(prog))


# A file name either hook guards (a rule file, or lessons.md). Used only after a `cd` the
# hook cannot resolve, where a bare name could be in either folder.
_SCOPE_NAME = re.compile(r"^(?:(?:feedback|reference|project|user)_[\w.\-]*|lessons)\.md$")
_MD_LITERAL = re.compile(r"""['"]([\w./\-]+\.md)['"]""")
_QUOTED = re.compile(r"""['"]([^'"\n]+)['"]""")


def _cd_target(words: list[str], env: dict, cur: str | None, prev: str | None,
               cwd: str) -> tuple[str | None, str | None]:
    """(new dir, previous dir) after `cd`/`pushd`. None is a dir the hook cannot know: an
    unresolved variable or substitution, `cd -` with no earlier dir, more than one value."""
    args = [w for w in words[1:] if not re.fullmatch(r"-[LPe@]+", w)]
    if args == ["-"]:
        return prev, cur
    vals = _expand(args[0], env) if args else [HOME]
    if len(vals) != 1 or "$" in vals[0] or "`" in vals[0]:
        return None, cur
    v = vals[0]
    if cur is None and not (os.path.isabs(v) or v.startswith("~")):
        return None, cur
    return _norm(v, cur if cur is not None else cwd), cur

# ------------------------------------------------------------------ structured operations
# What a command copies or moves, which scripts it runs or sources and with which arguments,
# and which files a perl/ruby -i edits in place, as data (design-page guard redesign, owner
# ruling 2026-12-17 "Redesign guard now"). Each guard judges these against its own scope.
# Before this the design-page guard parsed command text itself, and two review rounds found
# spellings its parser missed and this walk already had to model (7.F1, 7.F2).

# THE copier table (Q313 a, 2026-12-18): every program that takes a destination and lands
# files there, judged by that destination alone. cp, mv, install, rsync, ditto, scp and ln
# are here; tee and `dd of=` are the redirect-shaped writers extract_write_targets finds.
# The hook's check reads this table, not a list of its own: before, a second list left
# rsync out of the into-the-folder check (Codex 1.F1, Fable 2.F1; repeats 6.F2, 7.F1, 2.F1).
COPY_PROGRAMS = frozenset({"cp", "mv", "install", "rsync", "ln", "ditto", "scp"})
SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh"})
# Short options that take a value, per program (getopt: the rest of the cluster, or the next
# word). `t` is the target folder of the GNU coreutils copiers; rsync's -t keeps times.
_COPY_SHORT_VALUES = {"cp": "St", "mv": "St", "ln": "St", "install": "mogSt",
                      "rsync": "efTB", "ditto": "", "scp": "PiocFlSJ"}
_COPY_LONG_VALUES = frozenset({
    "--target-directory", "--suffix", "--mode", "--owner", "--group", "--strip-program",
    "--rsh", "--exclude", "--include", "--filter", "--files-from", "--exclude-from",
    "--include-from", "--chmod", "--chown", "--temp-dir", "--partial-dir", "--backup-dir",
    "--log-file", "--link-dest", "--compare-dest", "--copy-dest", "--block-size",
    "--bwlimit", "--timeout", "--max-size", "--min-size", "--rsync-path"})
# A runner's option grammar, getopt-style (Fable g1 W F2/F3: matching whole words read
# `bash -euo pipefail` and `python3 -mjson.tool` wrong, and a regex read perl's -Mstrict as
# -i). Per short option letter: "value" takes the cluster's rest or the next word, "rest"
# takes only the cluster's rest, "next" takes the next word and the cluster goes on, "code"
# is inline code (rest or next word), "module" is python's -m, "inplace" is perl/ruby -i
# (its rest is a backup suffix), "digits" takes the digits that follow (perl -0777, -l0),
# "shell_c" makes the first operand a shell's code. Any other
# letter is a flag. python's -I takes no value (restraint replay 2026-12-17).
_SHORT_GRAMMAR = {
    "python": {"X": "value", "W": "value", "m": "module", "c": "code"},
    "shell": {"o": "next", "O": "next", "c": "shell_c"},
    "perl": {"e": "code", "E": "code", "i": "inplace", "I": "value", "M": "rest",
             "m": "rest", "x": "rest", "0": "digits", "l": "digits", "C": "rest", "d": "rest",
             "D": "rest", "F": "rest"},
    "ruby": {"e": "code", "i": "inplace", "I": "value", "r": "value", "C": "value",
             "E": "value", "0": "digits", "F": "rest", "x": "rest", "W": "rest", "T": "rest",
             "K": "rest", "l": "digits"},
}
# Long options (and node's options) that take the next word as their value, or =value.
# Codex g1 W F1: python's --check-hash-based-pycs.
_LONG_VALUES = {
    "python": frozenset({"--check-hash-based-pycs"}),
    "shell": frozenset({"--rcfile", "--init-file"}),
    "node": frozenset({"-r", "--require", "--import", "--loader", "--input-type"}),
}
_NODE_CODE = frozenset({"-e", "-p", "--eval", "--print"})


def _runner(prog: str) -> str:
    if prog in SHELLS:
        return "shell"
    if prog.startswith("python"):
        return "python"
    return "node" if prog in ("node", "nodejs") else prog


@dataclass(frozen=True)
class CopyOp:
    """A copy, move or link: `sources` land at `dest`, or inside it when `into_dir`
    (-t DIR, --target-directory=DIR). Paths are as written, variables expanded."""
    prog: str
    sources: tuple
    dest: str
    into_dir: bool
    here: str | None         # the dir it runs in; None after a cd the walk cannot follow
    dirs: tuple              # every dir a relative path could resolve against
    unknown: bool            # some cd before it could not be followed
    kind: str = "copy"


@dataclass(frozen=True)
class RunOp:
    """A script run or sourced. via: interpreter | shell | source | direct. `script` is the
    script file ("" for inline code or a module); `code` is True for inline code (-c, -e,
    `-`, or stdin with no script); `text` is that code (the -c/-e words, or the heredoc or
    here-string a runner with no script reads), "" when a script file or module runs;
    `args` are the words after the script, module or code, and a --name=value word is
    followed by its value."""
    via: str
    prog: str
    script: str
    module: str
    code: bool
    code_flag: bool          # the code came from -c/-e (its text is an argument)
    args: tuple
    here: str | None
    dirs: tuple
    unknown: bool
    text: str = ""
    kind: str = "run"


@dataclass(frozen=True)
class EditOp:
    """perl -i / ruby -i / truncate: each file in `targets` is rewritten in place."""
    prog: str
    targets: tuple
    here: str | None
    dirs: tuple
    unknown: bool
    kind: str = "edit"


def _operands(word: str) -> list[str]:
    """A word, and for --name=value also its value."""
    return [word] + ([word.split("=", 1)[1]] if word.startswith("-") and "=" in word else [])


def copy_operands(prog: str, args: list[str]) -> tuple[list[str], str | None]:
    """(positional operands, the -t / --target-directory folder or None) of a copier."""
    short = _COPY_SHORT_VALUES.get(prog, "")
    pos: list[str] = []
    target = None
    i, opts = 0, True
    while i < len(args):
        w = args[i]
        i += 1
        if opts and w == "--":
            opts = False
        elif opts and w.startswith("--"):
            name, eq, val = w.partition("=")
            if not eq and name in _COPY_LONG_VALUES and i < len(args):
                val, eq = args[i], "="
                i += 1
            if name == "--target-directory" and eq:
                target = val
        elif opts and w.startswith("-") and len(w) > 1:
            for k, ch in enumerate(w[1:], 1):
                if ch in short:
                    val = w[k + 1:]
                    if not val and i < len(args):
                        val = args[i]
                        i += 1
                    if ch == "t":
                        target = val
                    break
        else:
            pos.append(w)
    return pos, target


def truncate_targets(args: list[str]) -> list[str]:
    """The files `truncate` rewrites: its operands past -s/-r and their values (Fable g2
    24.F6: truncate -s 0 PAGE was neither a copier nor a redirect)."""
    out, i, opts = [], 0, True
    while i < len(args):
        w = args[i]
        i += 1
        if opts and w == "--":
            opts = False
        elif opts and w in ("-s", "-r", "--size", "--reference"):
            i += 1
        elif not (opts and w.startswith("-") and len(w) > 1):
            out.append(w)
    return out


@dataclass
class _Parts:
    script: str = ""
    module: str = ""
    texts: list = None
    stdin: bool = False
    first: int = 0           # index of the first argument word
    in_place: bool = False


def _run_parts(prog: str, words: list[str]) -> _Parts:
    """How an interpreter or shell command runs: its script, module or inline code, where
    its arguments start, and whether it edits files in place (perl/ruby -i). One getopt
    walk per runner (_SHORT_GRAMMAR); options end at `--`, `-`, or the first operand."""
    kind = _runner(prog)
    grammar, longs = _SHORT_GRAMMAR.get(kind, {}), _LONG_VALUES.get(kind, frozenset())
    p = _Parts(texts=[])
    shell_c = False
    i = 1
    while i < len(words):
        w = words[i]
        if w == "--":
            i += 1
            break
        if w == "-" or not w.startswith("-"):
            break
        i += 1
        if kind == "node" or w.startswith("--"):
            name, eq, val = w.partition("=")
            if kind == "node" and (name in _NODE_CODE or re.fullmatch(r"-(?:pe|ep)", name)):
                p.texts.append(val if eq else (words[i] if i < len(words) else ""))
                i += 0 if eq else 1
            elif name in longs and not eq:
                i += 1
            continue
        k = 0
        while k + 1 < len(w):
            k += 1
            how, rest = grammar.get(w[k]), w[k + 1:]
            if how == "digits":
                # -0 takes octal digits or xHEX, -l octal digits (Fable g2 W F3: a hex
                # alphabet for -l read the e of -le as a digit).
                k += len(re.match(r"x[0-9a-fA-F]*|[0-7]*" if w[k] == "0" else r"[0-7]*",
                                  rest).group(0))
            elif how == "next":
                i += 1
            elif how == "shell_c":
                shell_c = True
            elif how is None:
                p.stdin = p.stdin or (kind == "shell" and w[k] == "s")
            else:                              # value, rest, code, module, inplace
                p.in_place = p.in_place or how == "inplace"
                if how in ("value", "code", "module") and not rest and i < len(words):
                    rest = words[i]
                    i += 1
                if how == "code":
                    p.texts.append(rest)
                    if kind == "python":       # python's argv starts after -c CODE
                        p.first = i
                        return p
                elif how == "module":
                    p.module, p.first = rest, i
                    return p
                break                          # the option took the cluster's rest
    if p.texts:
        p.first = i
        return p
    if shell_c:
        p.texts.append(words[i] if i < len(words) else "")
        p.first = i + 1
        return p
    if i < len(words) and words[i] == "-":
        p.stdin, p.first = True, i + 1
        return p
    if i < len(words) and not p.stdin:
        p.script, p.first = words[i], i + 1
        return p
    p.stdin, p.first = True, i
    return p


# How deep a shell's code inside a shell's code is walked (`bash -c "bash -c '...'"`).
_MAX_NESTING = 4


class _Walk:
    """The simple commands of a command in order, with the dir each runs in. `dirs` is the
    starting dir plus every dir a cd names, and a relative path is judged against ALL of
    them: the walk does not model subshells, untaken branches or a failed `&&`, so a cd
    there may not have moved the shell (Codex combined F1). `cur` follows the cds in order,
    only to resolve a relative or `cd -` target; None is a cd the walk cannot resolve.
    A walk of a shell's code (`bash -c CODE`, `bash <<EOF`) starts where its parent is."""

    def __init__(self, command: str, cwd: str, env: dict, parent: "_Walk | None" = None):
        self.command, self.cwd, self.env = command, cwd, env
        self.cur: str | None = cwd
        self.prev: str | None = None
        self.dirs = {cwd}
        self.unknown = False
        self.depth = 0
        if parent is not None:
            self.cur, self.dirs = parent.cur, set(parent.dirs)
            self.unknown, self.depth = parent.unknown, parent.depth + 1

    def __iter__(self):
        for sc in simple_commands(self.command):
            words = list(sc.words)
            while words and words[0] in _COMPOUND_PREFIX:  # `do printf ...`, `then cat ...`
                words.pop(0)
            # Leading VAR=value words and wrappers (env, sudo) are not the program (Grok
            # install-r2 F1): an interpreter wins, then the first non-wrapper position.
            words = words[_program_index(words):]
            prog = os.path.basename(words[0]) if words else ""
            if prog in ("cd", "pushd"):
                self.cur, self.prev = _cd_target(words, self.env, self.cur, self.prev, self.cwd)
                if self.cur is None:
                    self.unknown = True
                else:
                    self.dirs.add(self.cur)
            elif prog == "popd":            # the stack is not tracked: the dir is unknown
                self.cur, self.prev, self.unknown = None, self.cur, True
            yield sc, words, prog
            if prog == "find":        # `find ... -exec cp {} DEST \;` (Fable 124114357f F2)
                for seg in _find_exec_commands(words):
                    seg_prog = os.path.basename(seg[_program_index(seg):][0]) \
                        if seg[_program_index(seg):] else ""
                    yield (SimpleCommand(words=list(seg), quoted=[False] * len(seg)),
                           seg[_program_index(seg):], seg_prog)

    def nested(self, op) -> "_Walk | None":
        """The walk of a shell's own code (Codex g1 W F2, Fable g1 W F5: `bash -c 'cp x
        PAGE'` was one opaque run). Its variables are its own assignments over the
        parent's (an exported parent variable reaches it)."""
        if op.kind != "run" or op.via != "shell" or not op.text.strip() \
                or self.depth >= _MAX_NESTING:
            return None
        env = {**self.env, **command_assignments(op.text)}
        return _Walk(op.text, self.cwd, env, parent=self)

    def ops(self, words: list[str], prog: str, sc=None) -> list:
        """The structured operations of one simple command (not those of a shell's code:
        see nested). `sc` gives the heredoc or here-string a runner with no script reads."""
        env, here = self.env, self.cur
        dirs, unknown = tuple(sorted(self.dirs)), self.unknown
        exp = lambda ws: [x for w in ws for x in _expand(w, env)]  # noqa: E731
        out: list = []
        if prog in COPY_PROGRAMS:
            pos, target = copy_operands(prog, words[1:])
            if target is not None and pos:
                for d in _expand(target, env):
                    out.append(CopyOp(prog, tuple(exp(pos)), d, True, here, dirs, unknown))
            elif target is None and len(pos) >= 2:
                for d in _expand(pos[-1], env):
                    out.append(CopyOp(prog, tuple(exp(pos[:-1])), d, False, here, dirs,
                                      unknown))
            return out
        if prog == "truncate":
            files = exp(truncate_targets(words[1:]))
            return [EditOp(prog, tuple(files), here, dirs, unknown)] if files else out
        text = ""
        if prog in ("source", "."):
            via, script, module, code, flag, rest, in_place = (
                "source", words[1] if len(words) > 1 else "", "", False, False, words[2:], False)
        elif _is_interpreter(prog) or prog in SHELLS:
            p = _run_parts(prog, words)
            script, module, in_place = p.script, p.module, p.in_place
            flag, code = bool(p.texts), not p.script and not p.module
            via, rest = ("interpreter" if _is_interpreter(prog) else "shell"), words[p.first:]
            if flag:
                # A $VAR code word the command assigns is walked as its value (Fable g2
                # W F4: CMD='cp ...'; bash -c "$CMD").
                text = "\n".join(x for t in p.texts for x in _expand(t, env)[:1])
            elif code and sc is not None:
                # A heredoc or here-string is code only when no script file runs: beside a
                # script file it is that script's stdin, its data (Fable r1 C-F3).
                text = "".join(
                    [r.body for r in sc.redirections if r.op in ("<<", "<<-") and r.body] +
                    [r.target for r in sc.redirections if r.op == "<<<" and r.target][:1])
        elif "/" in (words[0] if words else ""):
            via, script, module, code, flag, rest, in_place = (
                "direct", words[0], "", False, False, words[1:], False)
        else:
            return out
        args = tuple(x for w in rest for o in _operands(w) for x in _expand(o, env))
        script = _expand(script, env)[0]           # "" stays ""
        out.append(RunOp(via, prog, script, module, code, flag, args, here, dirs, unknown,
                         text))
        if in_place:
            out.append(EditOp(prog, tuple(a for a in args if not a.startswith("-")),
                              here, dirs, unknown))
        return out


def _ops_of(walk: _Walk) -> list:
    out: list = []
    for sc, words, prog in walk:
        for op in walk.ops(words, prog, sc):
            out.append(op)
            child = walk.nested(op)
            if child is not None:
                out += _ops_of(child)
    return out


def write_ops(command: str, cwd: str) -> list:
    """Every copy, script run and in-place edit in a command, in order (CopyOp, RunOp,
    EditOp), including those in a shell's own code (`bash -c CODE`, `bash <<EOF`), which
    follow the shell's RunOp. Public: guards judge these against their own scope (6.F10)."""
    return _ops_of(_Walk(command, cwd, command_assignments(command)))


# Public names of the walk's pieces (6.F10): consumers import these, not the private names.
norm = _norm
expand = _expand
program_index = _program_index
is_interpreter = _is_interpreter


def bash_actions(command: str, cwd: str, scope, names_scope, folder=None,
                 scope_name=None, into=None, _parent: _Walk | None = None,
                 by_source_name: bool = True) -> list[Action]:
    """Every write this command makes to a path `scope` accepts, with its shape, including
    the writes in a shell's own code (`bash -c CODE`, `bash <<EOF`; Codex g1 W F2).
    `names_scope(text)` says whether script text names such a path. `folder(path)` says a
    script write whose target is that folder may land guarded files (default: the memory
    folder or any folder above it). `into(path)` says a cp/mv/install/ditto into that folder
    lands guarded files (default: `folder` when given, else the memory folder itself).
    `scope_name` matches a bare file name the guard covers, used after a cd the walk cannot
    resolve (default: a memory rule file or lessons.md). 6.F8, 2026-12-17: these were
    memory-only before. `by_source_name` False judges a copy by its destination only,
    not by the name each source lands under (RULING Q340 c: design pages)."""
    env = command_assignments(command)
    if _parent is not None:
        env = {**_parent.env, **env}
    literals = _literal_texts(command)
    scope_name = scope_name or _SCOPE_NAME
    into = into or folder or (lambda n: Path(n) == memory_dir())
    what, where = (("a rule", "the memory folder") if folder is None else
                   ("a guarded", "a guarded folder"))
    out: list[Action] = []
    # Where a relative path can land (data audit item 1: 121 replay calls cd into the
    # memory folder and write a rule file by bare name): see _Walk.
    walk = _Walk(command, cwd, env, parent=_parent)

    def at(path: str) -> str:
        """`path` resolved: in a guarded file from any dir it could be in, if one is.
        (An absolute or `~` path resolves the same from every dir.)"""
        found = [q for q in (_norm(path, d) for d in sorted(walk.dirs)) if scope(q)]
        return found[0] if found else _norm(path, walk.cur if walk.cur is not None else cwd)
    # Redirect targets, judged above against their own dir. Counted, not a set: the scan
    # below lists each write once, and `sed -i ... f && cat >> f` names f twice.
    redirected: Counter[str] = Counter()
    for sc, words, prog in walk:
        cur, dirs, unknown = walk.cur, walk.dirs, walk.unknown
        here = cur if cur is not None else cwd
        ops = walk.ops(words, prog, sc)
        body = next((r.body for r in sc.redirections
                     if r.op in ("<<", "<<-") and r.body is not None), None)
        run = next((o for o in ops if o.kind == "run"), None)
        child = walk.nested(run) if run is not None else None
        if child is not None:
            out += bash_actions(run.text, cwd, scope, names_scope, folder, scope_name, into,
                                _parent=walk, by_source_name=by_source_name)
        if _is_interpreter(prog) and run is not None:
            args = words[1:]
            # The code the walk reports: -c/-e text, or a heredoc or here-string when no
            # script file runs (beside a script file it is that script's stdin, its data:
            # Fable r1 C-F3). Before g1 the -c form was judged as ' -c CODE ARGS', which no
            # parser reads, so the resolved-target analysis never ran (Fable g2 24.F10).
            inline = run.text
            if run.script:
                sf = Path(_norm(run.script, here))
                # D4 (Nick 2026-11-29, N11): this repo's tools/ in a linked worktree
                # is exempt like main's (shell_writes.is_repo_tools_dir).
                if sf.parent not in (TOOLS_DIR, REPO_ROOT / "tools") and \
                        not is_repo_tools_dir(sf.parent, TOOLS_DIR):
                    inline += _read(sf) or ""
            # An argument naming a rule file, or the memory folder itself (a script that
            # joins the folder with a file name it holds: replay 2026-10-14, `python3 - "$M"`).
            # The caller's `folder` too, when the script spells a guarded file name to join
            # onto it (Fable g3 W F3: the probe name x.md is the memory rule's own). Without
            # the name, 17 scripts writing their own files into a scratch folder blocked
            # (restraint replay 2026-12-17).
            named = folder is not None and any(
                scope_name.match(os.path.basename(m)) for m in _QUOTED.findall(inline))
            arg_hits = any(scope(_norm(x, d)) or scope(os.path.join(_norm(x, d), "x.md"))
                           or (named and folder(_norm(x, d)))
                           for w in args for x in _expand(w, env) for d in sorted(dirs))
            # A relative name the script opens, resolved against the dir `cd` left.
            bare = [m.group(1) for m in _MD_LITERAL.finditer(inline)]
            bare_hits = any(scope(_norm(b, d)) for b in bare for d in sorted(dirs))
            py = prog.startswith("python")
            if inline and (names_scope(inline) or arg_hits or bare_hits) and any(
                    script_writes(inline, d, scope, names_scope, folder, py)
                    for d in sorted(dirs)):
                out.append(Action("(script)", f"blocked:a {prog} script that writes the file"))
            elif (inline and unknown
                  and any(scope_name.match(os.path.basename(b)) for b in bare)
                  and script_writes(inline, "", lambda q: True, names_scope, folder, py)):
                out.append(Action("(script)", f"blocked:a {prog} script that writes a rule "
                                  "file by name after a cd the hook cannot resolve"))
            elif py and inline and any(_resolves_into_scope(inline, d, scope)
                                       for d in sorted(dirs)):
                out.append(Action("(script)", f"blocked:a {prog} script whose resolved write "
                                  "target is a rule file"))
        for op in ops:
            if op.kind == "edit":
                for t in op.targets:
                    if unknown and not os.path.isabs(t) and scope_name.match(
                            os.path.basename(t)):
                        out.append(Action(t, f"blocked:an in-place {prog} edit after a cd the "
                                          "hook cannot resolve"))
                    elif scope(at(t)):
                        out.append(Action(at(t), f"blocked:an in-place {prog} edit"))
            if op.kind != "copy" or prog not in COPY_PROGRAMS:
                continue
            # RULING Q330 a: each source is judged by where it lands: the destination, and
            # the source's base name inside it (the shell does that whenever the
            # destination is a folder: a tree copy of `memory` into its parent lands the
            # folder; Fable 124114357f F1, 7.F1).
            landing = op.sources if by_source_name else ()
            lands = [op.dest] + [os.path.join(op.dest, os.path.basename(s.rstrip("/")))
                                 for s in landing if os.path.basename(s.rstrip("/"))
                                 not in ("", ".", "..", "{}")
                                 and not (prog == "rsync" and s.endswith("/"))]
            if prog in ("rsync", "scp") and re.match(r"^[^/]*:", op.dest):
                continue                                      # host:path, not a local folder
            substituted = "$" in op.dest or "`" in op.dest
            # Fable 124114357f F3: a destination made in a fresh temp folder is elsewhere.
            if substituted and _TEMP_DEST.match(op.dest):
                continue
            # A destination whose folder part is known is judged by that folder; only an
            # unknown folder falls back to the names (Fable 2.F2, F3).
            folder_known = substituted and "$" not in os.path.dirname(op.dest) \
                and "`" not in os.path.dirname(op.dest)
            for d in ([op.dest] if folder_known else lands):
                nd = at(d)
                into_dir = any(into(_norm(d, x)) for x in sorted(dirs))
                if folder_known:
                    into_dir = any(into(_norm(os.path.dirname(d), x)) for x in sorted(dirs))
                    nd = at(os.path.dirname(d))
                    if into_dir:
                        out.append(Action(nd, f"blocked:{prog} into {where}"))
                    continue
                # Fable 2.F2: a variable from an earlier call stays text; the names decide.
                unresolved = substituted and any(
                    scope_name.match(os.path.basename(n.rstrip("/")))
                    for n in (*landing, op.dest))
                if unresolved:
                    out.append(Action(d, f"blocked:{prog} of a {what} file to a destination "
                                      "the hook cannot resolve"))
                    break                                     # one report per copy
                elif unknown and not os.path.isabs(d) and scope_name.match(os.path.basename(d)):
                    out.append(Action(d, f"blocked:{prog} to {what} file after a cd the "
                                      "hook cannot resolve"))
                elif scope(nd) or into_dir:
                    out.append(Action(nd, f"blocked:{prog} into {where}"))
        for r in sc.redirections:
            if r.op not in (">", ">>", ">|"):
                continue
            for t in _expand(r.target, env):
                redirected[at(t)] += 1
                lost = (unknown and not os.path.isabs(t) and not t.startswith("~")
                        and scope_name.match(os.path.basename(t)))
                if lost:
                    out.append(Action(t, "blocked:a redirect to a rule file after a cd the "
                                      "hook cannot resolve"))
                nt = at(t)
                if lost or not scope(nt):
                    continue
                content = None
                if prog == "cat" and body is not None:
                    content = expanded_content(body, body in literals, env)
                elif prog == "echo" and len(words) > 1:
                    args = [w for w in words[1:] if not re.match(r"^-[neE]+$", w)]
                    args = [expanded_content(w, w in literals, env) for w in args]
                    if None not in args:
                        content = " ".join(args).replace("\\n", "\n")
                elif prog == "printf":
                    args = [expanded_content(w, w in literals, env) for w in words[1:]]
                    content = None if None in args else printf_text(args)
                if content is None:
                    out.append(Action(nt, f"blocked:a redirect from `{prog or 'a group'}`"))
                    continue
                out.append(Action(nt, "append" if r.op == ">>" else "create", content))
    for t in extract_write_targets(command):
        seen = next((k for k in [t, *(_norm(t, d) for d in sorted(walk.dirs))]
                     if redirected[k] > 0), None)
        if seen is not None:
            redirected[seen] -= 1
            continue
        # Any dir the command was in: this scan does not know which command wrote.
        for d in sorted(walk.dirs):
            nt = _norm(t, d)
            if scope(nt):
                out.append(Action(nt, "blocked:an in-place writer (sed -i, tee, dd)"))
                break
        else:
            if (walk.unknown and not os.path.isabs(t) and not t.startswith("~")
                    and scope_name.match(os.path.basename(t))):
                out.append(Action(t, "blocked:an in-place writer to a rule file after a cd "
                                  "the hook cannot resolve"))
    return out


def judge_bash(command: str, cwd: str) -> list[str]:
    reasons = []
    for a in bash_actions(command, cwd, in_scope, _names_scope):
        name = Path(a.target).name
        if a.shape.startswith("blocked:"):
            reasons.append(f"{name}: {a.shape[len('blocked:'):]}")
        elif a.shape == "create":
            reasons += [f"{name}: {r}" for r in judge_text(Path(a.target), a.content)]
        elif _STATE_LINE.search(a.content):
            # A `---` line in an append is a markdown divider in the body, not frontmatter
            # (frontmatter exists only at the top of the file): 9 legitimate supplements in
            # the replay open with one. A state-key line is refused because the line-based
            # readers still in use until the cutover would read it as the field.
            reasons.append(f"{name}: an append may not set a state key on a line of its own")
    return reasons


def text_after(tool: str, ti: dict, current: str | None) -> str | None:
    """The file text a Write/Edit/MultiEdit call would leave; None when there is nothing to
    judge (an edit to a missing file, or an old_string the tool will not find)."""
    if tool == "Write":
        return ti.get("content", "")
    edits = ti.get("edits") if tool == "MultiEdit" else [ti]
    return None if current is None else apply_edits(current, edits if isinstance(edits, list) else [])


def judge(p) -> list[str]:
    """Every reason to block this call; [] to allow. One exit, so the mutation key of an
    empty return is not shared between paths (org 72, 2026-11-22)."""
    tool, ti = p.tool_name, p.tool_input
    reasons: list[str] = []
    if tool == "Bash":
        try:
            reasons = judge_bash(p.command, p.cwd)
        except Exception as e:
            # Fail CLOSED (ORG 11 ruling, 2026-11-29): an uncaught error exited 1, which
            # Claude Code treats as allow, so a command this hook could not read went through.
            reasons = [f"(command): it could not be parsed ({type(e).__name__}), so a write "
                       "to a memory rule file cannot be ruled out"]
    elif tool in ("Write", "Edit", "MultiEdit") and in_scope(p.file_path, p.cwd):
        target = Path(_norm(p.file_path, p.cwd))
        new = text_after(tool, ti, _read(target))
        if new is not None:
            reasons = [f"{target.name}: {r}" for r in judge_text(target, new)]
    return reasons


def main() -> None:
    p = read_payload()
    if not p.ok:
        if p.truncated and _names_scope(p.raw):
            sys.stderr.write(f"BLOCKED by {NAME}: the payload was cut off at the intake cap, "
                             "so a write to a memory rule file could not be checked\n")
            sys.exit(2)
        sys.exit(0)          # unreadable payload: fail open (policy)
    reasons = judge(p)
    if reasons:
        sys.stderr.write(f"BLOCKED by {NAME}: memory rule frontmatter\n"
                         + "".join(f"  - {r}\n" for r in reasons) + f"  {ROUTE}\n")
        sys.exit(2)
    # Falling off the end exits 0. No explicit sys.exit(0) here: it would share a mutation
    # key with the fail-open exit above (same function, same text), so an allowlist entry
    # for this equivalent mutant would also cover that one (org 72, 2026-11-22).


if __name__ == "__main__":
    main()
