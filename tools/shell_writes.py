"""shell_writes.py - where a Bash command writes, with the shell's working directory tracked.

WHY THIS EXISTS (2026-11-01, review finding J, approved by Nick the same day). A relative write
target means nothing until you know the directory the shell is in when the write runs. Three
gates judge Bash writes. check_public_pii tracked the directory (a `cd` earlier in the
command, see its apply_cd); check_eic_review and check_handoff_producer did not, so
`cd output/linkedin-profile/voice-sources && echo x > a-published.md` passed the EIC gate
while the same write by its full path was blocked. Patching each hook would leave three
copies to drift, so the walk lives here and every gate calls it.

MECHANISM, NOT POLICY. This module answers "which files might this command write, from which
directories". What counts as a violation stays in each hook.

TWO CALLERS, TWO PRECISIONS. check_public_pii calls walk() with the starting directories it
trusts and lets each `cd` be confirmed by a shell probe, so a cd that certainly moved the shell
REPLACES the candidates. The blocking gates (check_eic_review, check_handoff_producer) call
bash_write_targets(), which skips the probe: every cd only ADDS candidates, so their answer is a
superset, and it starts from the repo root and the payload's cwd as well. A superset can only add
a block, and it starts no subprocess. Each change to the walk is replayed over the real Bash
history before it lands; the counts are in the commit messages, not here, so this docstring
cannot go stale (Fable r4 F7).

The cd parsing, the shell probe and apply_cd still live in check_public_pii, which the other
gates already import their write-target parser from. Imported at module level here, and
check_public_pii imports this module inside main(), so neither import is circular.
"""
from __future__ import annotations

import os
import re
import shlex
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_public_pii as _pii  # noqa: E402


def walk(command: str, starts, exact: bool | None = None):
    """Yield (segment, env, cwds) for each segment of `command` that is not a bare cd.

    `cwds` is every directory the shell could be in when that segment runs. It begins as the
    absolute directories in `starts`, and each `cd` moves or widens it
    (check_public_pii.apply_cd). `env` holds the values the command assigns to shell
    variables, for the target extractor.

    `exact=None` asks check_public_pii.cwd_tracking_is_exact, which starts a shell to confirm
    each `cd` lands where it reads; only then does a cd REPLACE the candidates. `exact=False`
    skips that probe, so every cd only adds candidates.
    """
    env = _pii.command_assignments(command)
    pairs = _pii.segments_with_separators(command)
    cwds = list(dict.fromkeys(os.path.normpath(str(d)) for d in starts
                              if d and os.path.isabs(str(d))))
    if exact is None:
        exact = _pii.cwd_tracking_is_exact(command, pairs, cwds)
    yield from _walk(pairs, env, cwds, exact)


# Words that can open a segment without changing what it does: `! (...)`, `time {...}`, and
# the bodies of if/for/while (`then cd x`, `do cd x`, `else cd x`, `elif cd x`). Codex r3 F1,
# Fable r3 F1, Fable r4 F3. Wrappers (`env -i cp`) are found by _wrapped_copies instead.
_PREFIX = re.compile(r"^\s*(?:(?:!|time(?:\s+-p)?|then|do|else|elif)\s+)+")
# A redirect to /dev/null or to another fd on a cd changes nothing about where it lands.
# Covers >, 2>, &> and >& to /dev/null, and >&N (Codex r4 F2, Fable r4 F2).
_QUIET = re.compile(r"(?:\s+\d*|\s*&|\s*)>{1,2}(?:&\d|&?\s*/dev/null)")
_COMPOUND = re.compile(r"(if|for|select|while|until|case)\b")       # select: Fable r5 F3
_COMPOUND_END = {"if": "fi", "for": "done", "select": "done", "while": "done", "until": "done",
                 "case": "esac"}
# `case WORD in`, and an arm's `pattern)` label, which would hide a cd that opens the arm
# (Codex r4 F1, Fable r4 F1).
_CASE_HEAD = re.compile(r"^\s*\S+\s+in\b")
_CASE_LABEL = re.compile(r"^\s*\(?(?:\\.|[^();\\])*\)")    # `a\))`: an escaped ) (Codex r5)
_MAX_DEPTH = 32       # deeper groups are judged as one segment; recursion must not crash a hook


def _plain(segment: str) -> str:
    """The segment with leading `!`, `time`, `then`, `do` or `else` removed."""
    return _PREFIX.sub("", segment)


def _cd_segment(segment: str) -> str:
    """The segment as a plain `cd`: pushd read as cd, /dev/null redirects dropped."""
    seg = _QUIET.sub("", _plain(segment)).strip()
    return "cd" + seg[5:] if seg.startswith("pushd ") else seg


def _group_body(segment: str) -> str | None:
    """The body of a `( ... )` or `{ ...; }` group, or None for any other segment."""
    s = _plain(segment).strip()
    if s[:1] == "(":
        end = s.rfind(")")
    elif s[:1] == "{" and s[1:2].isspace():
        end = s.rfind("}")
    else:
        # if/for/while/until/case are also kept whole by the parser (Fable r3 F1).
        m = _COMPOUND.match(s)
        if not m:
            return None
        end = s.rfind(_COMPOUND_END[m.group(1)])
        if end <= m.end():
            return None
        body = s[m.end():end]
        if m.group(1) == "case":
            arms = re.split(r";;&?|;&", _CASE_HEAD.sub("", body, count=1))
            body = "; ".join(_CASE_LABEL.sub("", arm, count=1) for arm in arms)
        return body
    return s[1:end] if end > 0 else None


def _walk(pairs, env, cwds, exact, depth=0):
    """The segment loop of walk(). Returns the directories the shell may be in after it."""
    for segment, before in pairs:
        # A `( ... )` or `{ ...; }` group stays ONE segment in the parser, so a cd inside it
        # was never seen (Codex eic-review r2 F1). Walk its body from here; a cd there only
        # ADDS candidates, and the directories it reaches stay candidates after the group:
        # right for `{ }`, where a cd persists, and only cautious for a subshell. The group
        # itself is still judged from outside, for a redirect such as `(...) > f`.
        body = _group_body(segment) if depth < _MAX_DEPTH else None
        if body is not None:
            inner = yield from _walk(_pii.segments_with_separators(body), env, cwds, False,
                                     depth + 1)
            # Everything but a ( ) subshell runs in this shell, so a cd in it persists;
            # a subshell's does not (Fable r3 F4).
            if _plain(segment).strip()[:1] != "(":
                cwds = inner
            yield segment, env, cwds
            continue
        cd_seg = _cd_segment(segment)
        operand = _pii.pure_cd_operand(cd_seg)
        if operand is not None:
            cwds = _pii.apply_cd(cwds, operand, certain=exact and before <= {";", "\n"})
            continue                                # a bare cd writes nothing
        # `dir=tools; cd "$dir"` moves the shell to every value the command gives dir.
        # Each is ADDED (never certain), so the old directories stay. A variable the
        # command does not assign adds nothing.
        text = _pii.cd_operand_text(cd_seg)
        if text is not None and text.startswith("~"):
            # `cd ~/x`: the redirect extractor expands ~, so the cd must too (Fable r3 F2).
            cwds = _pii.apply_cd(cwds, os.path.expanduser(text), certain=False)
            continue
        if text is not None and _pii._VAR_REF.search(text):
            for value in _pii._expand_vars(text, env):
                if (value and value[0] not in "-+"
                        and not _pii._CD_OPERAND_UNSAFE.search(value)):
                    cwds = _pii.apply_cd(cwds, value, certain=False)
            continue
        # When tracking is not exact no cd is `certain`, so apply_cd only ever adds
        # candidates and the starting directories stay among them.
        yield segment, env, cwds
    return cwds


def resolve(candidates, cwds) -> list[str]:
    """Each candidate as a path: an absolute one as is, a relative one joined to every cwd."""
    out: list[str] = []
    for cand in candidates:
        if not cand:
            continue
        out.extend([cand] if os.path.isabs(cand) else [os.path.join(c, cand) for c in cwds])
    return list(dict.fromkeys(out))


def _wrapped_copies(segment: str, copy_destinations) -> list[str]:
    """Destinations of a cp/mv/rsync/install run through a wrapper (`env -i cp`,
    `command -- cp`, `exec -a x mv`, `sudo -u u cp`). Where the wrapped command starts is
    check_public_pii's _all_command_positions, the one parser of wrapper options, so the
    copy gates and the PII gate agree on it (Codex r7 29.F1, r8; Fable r7 35.F3)."""
    out: list[str] = []
    for cmd in _pii.simple_commands(segment):
        words = cmd.words
        # copy_destinations reads a copy only at the start, so every command position can
        # be handed over as is; the ones that are not cp/mv/rsync/install return nothing.
        for k in sorted(_pii._all_command_positions(words)):
            # By base name (`/bin/cp`), and only up to find's `;`/`+` terminator, which the
            # copy parser would read as a separator (Fable r9 52.F1, 52.F2).
            run = [os.path.basename(words[k])] + words[k + 1:]
            run = run[:next((i for i, w in enumerate(run) if w in (";", "+")), len(run))]
            out += copy_destinations(" ".join(shlex.quote(w) for w in run))
    return out


def bash_write_targets(command: str, cwd: str, root) -> list[str]:
    """Every path `command` may write, from every directory the shell may be in: where the
    hook runs, the payload's session `cwd`, the repo `root`, and wherever a cd adds (no probe;
    see the module docstring).

    Redirects, tee, dd and sed -i come from check_public_pii.extract_write_targets, and
    cp/mv/rsync/install destinations from check_handoff_producer.copy_destinations, applied
    per segment. Every Bash write gate reads its targets from here (check_eic_review,
    check_handoff_producer, check_build_log_present; check_public_pii uses walk()).
    """
    # Imported here: check_handoff_producer imports this module at its top.
    from check_handoff_producer import copy_destinations
    out: list[str] = []
    for segment, env, cwds in walk(command, [os.getcwd(), str(root), cwd], exact=False):
        # _plain: a write that opens an if/for/else body (`then cp a b`) is still a write
        # (Fable r5 F1).
        segment = _plain(segment)
        cands = list(_pii.extract_write_targets(segment, env))
        # The copy parser takes no env and skips a destination holding `$`, so
        # `D=output/x; cp a.py $D/` reported no target while `echo x > $D/a.py` did (H33,
        # 2026-11-28). Each variant with the segment's variables expanded is parsed as well.
        for variant in dict.fromkeys([segment] + expand_known_vars(segment, env)):
            cands += copy_destinations(variant) + _wrapped_copies(variant, copy_destinations)
        out.extend(resolve(cands, cwds))
    return list(dict.fromkeys(out))


def expand_known_vars(text: str, env: dict) -> list[str]:
    """`text` with every variable reference the command or the environment can resolve
    replaced by each value it may hold (check_public_pii._expand_vars, the redirect path's
    expander); a reference it cannot resolve (`$1`, `${X%.md}`) stays as written. [] when
    `text` holds no resolvable reference. Over-approximates as _expand_vars does: a name keeps
    every value it is assigned, which can only add a target, never drop one."""
    results, pos, changed = [""], 0, False
    for m in _pii._VAR_REF.finditer(text):
        literal, pos = text[pos:m.start()], m.end()
        values = _pii._expand_vars(m.group(0), env)
        if values:
            changed = True
        else:
            values = [m.group(0)]
        results = [r + literal + v for r in results for v in dict.fromkeys(values)]
        results = results[:_pii._MAX_CANDIDATES]
    return [r + text[pos:] for r in results] if changed else []


def simple_command_write_targets(cmd, env) -> list[str]:
    """The paths ONE parsed simple command (shell_tokens.SimpleCommand) may write, NOT joined
    to any directory: its redirects, tee, sed -i and dd of=, by check_public_pii's
    extract_write_targets on the command rebuilt from its words and output redirections.

    D7 (Nick 2026-11-29, N19): check_guard_edit_approval tracks the shell's directory per
    command (a certain `cd X &&` chain moves it; anything else keeps every directory seen),
    so it needs each command's targets on their own and joins them itself. bash_write_targets
    instead joins whole segments to every directory the walk may reach, which keeps the start
    directory after `cd X &&`: replay 1 of this change, 2026-11-29, read
    `cd <worktree> && cp x tools/` as a write into the main checkout's tools/ 43 times."""
    # A word that was quoted keeps quotes: shlex.quote leaves a safe word bare, which made a
    # quoted search term (`grep "tee" f`) read as a tee command (Fable r2 F4, 2026-11-29).
    quoted = list(getattr(cmd, "quoted", [])) + [False] * len(cmd.words)
    text = " ".join("'" + w.replace("'", "'\"'\"'") + "'" if q else shlex.quote(w)
                    for w, q in zip(cmd.words, quoted))
    for r in cmd.redirections:
        # `>&word` with a FILE word writes stdout and stderr to it, and `<>` opens a file
        # read-write, creating it; a descriptor word (`2`, `2-`, `-`) is a dup or a close.
        base = r.op.lstrip("0123456789&")
        if r.body is None and r.target and (base in (">", ">>", ">|", "<>") or (
                base == ">&" and not re.fullmatch(r"\d+-?|-", r.target))):
            text += f" {r.op} {shlex.quote(r.target)}"
    return list(_pii.extract_write_targets(text, env)) if text.strip() else []


def _real(path) -> str:
    return os.path.realpath(os.path.abspath(str(path)))


def _same(a, b) -> bool:
    """`a` and `b` are the same file or folder: by identity (device and inode) when both
    exist, so a different-case spelling on a case-insensitive disk or a symlinked spelling
    counts; else by real path. Fable r2 F3, 2026-11-29: a string compare let a Write to
    the guard spelled /users/... (one file with /Users/... on APFS) read as outside the repo."""
    try:
        return os.path.samefile(a, b)
    except OSError:
        return _real(a) == _real(b)


def _linked_worktree_of(root: str, main: str) -> bool:
    """`root` is a linked git worktree of the checkout at `main`, checked BOTH ways with plain
    file reads (no git subprocess, safe in a hook): root/.git is a file reading
    `gitdir: <main>/.git/worktrees/<name>`, and that entry's own `gitdir` file points back at
    root/.git. The back-pointer is what git writes for a real worktree; without it any folder
    could claim to be one by holding a one-line .git file."""
    try:
        with open(os.path.join(root, ".git"), encoding="utf-8") as fh:
            line = fh.read().strip()
    except (OSError, UnicodeDecodeError, IsADirectoryError):
        return False
    if not line.startswith("gitdir:"):
        return False
    entry = line[len("gitdir:"):].strip()
    entry = _real(entry if os.path.isabs(entry) else os.path.join(root, entry))
    if not _same(os.path.dirname(entry), os.path.join(main, ".git", "worktrees")):
        return False
    try:
        with open(os.path.join(entry, "gitdir"), encoding="utf-8") as fh:
            back = fh.read().strip()
    except (OSError, UnicodeDecodeError):
        return False
    back = _real(back if os.path.isabs(back) else os.path.join(entry, back))
    return _same(back, os.path.join(root, ".git"))


def is_repo_tools_dir(directory, tools_dir) -> bool:
    """`directory` is this repo's own tools/ folder: the hook's `tools_dir`, the main
    checkout's tools/, or tools/ of a linked worktree of that main checkout (D4, Nick
    2026-11-29: N11, N11b and the 608 file-source blocks of N13 came from guards that exempt
    main's tools/ but judged the same reviewed code in a worktree as a foreign script).
    The main checkout is found from `tools_dir` the way vault_paths.main_checkout finds it,
    so a hook running from a worktree also accepts main and the sibling worktrees."""
    d, t = _real(directory), _real(tools_dir)
    if _same(d, t):
        return True
    if os.path.basename(d).lower() != "tools":
        return False
    from vault_paths import main_checkout
    main = _real(main_checkout(os.path.dirname(t)))
    root = os.path.dirname(d)
    if _same(root, main):
        return True
    return _linked_worktree_of(root, main)


def checkout_root_of(path, tools_dir) -> str | None:
    """The root of the checkout of this repo that holds `path` (absolute): the main checkout
    found from `tools_dir`, or a linked worktree of it (checked both ways, as in
    is_repo_tools_dir). None when the path is in neither. The nearest enclosing checkout
    wins, so a worktree placed inside the main checkout's folder is judged as itself. D6,
    Nick 2026-11-29: the guard's Write/Edit branch judges this repo's checkouts only."""
    from vault_paths import main_checkout
    main = _real(main_checkout(os.path.dirname(_real(tools_dir))))
    d = _real(path)
    # A bounded walk: the path and each of its parents once, nearest first. No condition
    # can make it endless (long B 2026-12-01: the old `while True` hung under a mutant).
    from pathlib import PurePath
    for c in (d, *map(str, PurePath(d).parents)):
        if _same(c, main) or _linked_worktree_of(c, main):
            return c
    return None


# --- Python scripts: where do the writes go? (moved from check_guard_edit_approval) --------
#
# D5 (Nick 2026-11-29, NEEDS-NICK D5 (a)): one definition of a Python script's write targets,
# shared by check_guard_edit_approval and check_memory_frontmatter_write. MECHANISM only:
# _PyWrites.targets() returns every write target folded as far as it can be, with _UNKNOWN
# marking the parts it cannot know, or None when the script cannot be analysed at all. What
# counts as a violation (a guard file, a memory rule file) stays in each hook. The design
# notes for this analysis (what is folded and why, the CONTRACT, what is NOT COVERED) stay
# in check_guard_edit_approval's comment block "Python scripts: where do the writes go?".

_UNKNOWN = "\0"
# The last component of a directory tempfile.mkdtemp() or TemporaryDirectory() makes when no
# dir= is given: a FRESH directory under the system temp dir, so it is no existing folder and
# no ancestor of one (ORG f6 ruling (B), 2026-11-29: Nick's D5 relief for N30's mkdtemp copy-out
# stays a KNOWN target while the memory guard fails closed on every unknown one). With dir=,
# the fresh directory's parent is that value and its own name stays unknown.
_FRESH_TEMP_DIR = "\x01fresh-temp-dir"
_PY_TEMP_DIRS = {"tempfile.mkdtemp": 2, "tempfile.TemporaryDirectory": 2}   # dir= position
_GUARD_HIT = "\0guard"            # a command that edits a guard; never a real path
_READ_ONLY_COMMANDS = {"ls", "cat", "grep", "rg", "head", "tail", "wc", "echo", "printf",
                       "diff", "stat", "du", "file", "which", "pwd", "date", "true"}
_READ_ONLY_GIT = {"status", "diff", "log", "show", "rev-parse", "ls-files", "ls-remote",
                  "branch", "remote", "blame", "grep"}
# git's global options, before the subcommand (S14, 2026-12-15): `git -C DIR show` and
# `git --no-pager show` read a file as plainly as `git show`. ONE definition: this hook library
# and tools/check_guard_edit_approval.py both find the subcommand with git_subcommand().
# Options git reads the NEXT word for (git.c handle_options). A bare --exec-path takes none
# (it prints the path), so it is not here: listing it would skip past the subcommand.
GIT_GLOBAL_WITH_VALUE = ("-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env",
                         "--super-prefix", "--attr-source")
# What a read may carry. -C, --git-dir and --work-tree only say where to read, so their value
# may be unknown. -c sets config, and config can run a program (diff.<x>.textconv, core.pager,
# alias.*, log.showSignature runs gpg), so -c passes only for these keys (org ruling,
# 2026-12-15); any other key, or a -c with no '=', blocks. --exec-path, --config-env and every
# other global option block: the list fails closed.
_GIT_READ_PLACES = ("-C", "--git-dir", "--work-tree")
_GIT_READ_FLAGS = ("--no-pager", "-P", "--literal-pathspecs", "--no-optional-locks")
_GIT_READ_CONFIG = re.compile(r"(?:color\.[A-Za-z0-9_.-]+|core\.quotepath|i18n\.[A-Za-z0-9_.-]+"
                              r"|safe\.directory)=", re.IGNORECASE)


def git_subcommand(words: list[str], start: int = 0) -> tuple[int, list[list[str]]]:
    """(index of git's subcommand in `words`, the global options skipped before it, each as
    [opt] or [opt, value]). words[start] is the first word after `git`. An option glued to its
    value (--git-dir=x) is one word."""
    g, opts = start, []
    while g < len(words) and words[g].startswith("-"):
        n = 2 if words[g] in GIT_GLOBAL_WITH_VALUE else 1
        opts.append(words[g:g + n])
        g = min(g + n, len(words))
    return g, opts


def git_read_options(opts: list[list[str]]) -> bool:
    """May a read carry these global options? Anything not listed fails closed."""
    for o in opts:
        name, glued = o[0].split("=", 1)[0], "=" in o[0]
        if name in _GIT_READ_PLACES and (len(o) == 2 or (glued and name != "-C")):
            continue
        if o[0] in _GIT_READ_FLAGS:
            continue
        if o[0] == "-c" and len(o) == 2 and _UNKNOWN not in o[1] \
                and _GIT_READ_CONFIG.match(o[1]):
            continue
        return False
    return True
def git_output_targets(words: list[str], start: int = 0) -> tuple[list[str], bool]:
    """(files the git command writes through a subcommand option, whether it runs a program
    named by one). words[start] is the first word after `git`. Codex r1 F1 / Grok r1 F2 (org
    ruling 2026-12-15): `--output=X` and `--output X` on show, log, diff and the rest write X,
    read from git's -C directory; `git grep -O<prog>` and --open-files-in-pager run a program
    (for diff and log, -O reads an order file and runs nothing). After git's literal `--`
    every word is a pathspec, never an option."""
    g, opts = git_subcommand(words, start)
    here = ""
    for o in opts:
        if o[0] == "-C":
            value = o[1] if len(o) == 2 else _UNKNOWN
            here = value if os.path.isabs(value) else os.path.join(here, value)
    rest = words[g + 1:]
    rest = rest[:rest.index("--")] if "--" in rest else rest
    out, runs, k = [], False, 0
    while k < len(rest):
        w = rest[k]
        if w == "--output":
            out.append(rest[k + 1] if k + 1 < len(rest) else _UNKNOWN)
            k += 1
        elif w.startswith("--output="):
            out.append(w[len("--output="):])
        elif words[g:g + 1] == ["grep"] and (w.startswith("-O")
                                             or w.startswith("--open-files-in-pager")):
            runs = True
        k += 1
    return [t if os.path.isabs(t) or not here else os.path.join(here, t) for t in out], runs


# Modules whose every file-writing call the analysis below knows. Anything else imported
# leaves the script to the heuristic, which blocks.
_PY_SAFE_MODULES = {
    "os", "os.path", "posixpath", "shutil", "pathlib", "subprocess", "sys", "json", "re",
    "hashlib", "datetime", "time", "collections", "itertools", "functools", "math",
    "textwrap", "difflib", "csv", "glob", "fnmatch", "string", "typing",
    "statistics", "base64", "uuid", "random", "copy", "enum", "ast", "tokenize", "shlex",
    "dataclasses", "pprint", "traceback", "__future__", "warnings", "stat", "errno",
    "tomllib",
    # argparse writes only through FileType, which targets() follows (S2c, 2026-11-25).
    "argparse",
    # tempfile (D5, Nick 2026-11-29: N30's probe wrote its fixtures in a mkdtemp dir and was
    # refused only because tempfile was not on this list). Its only file-creating calls with
    # a caller-chosen name or place are mkstemp and NamedTemporaryFile, which targets()
    # follows (_PY_TEMP_FILES); mkdtemp and TemporaryDirectory make a fresh directory, whose
    # value folds as unknown, so a write into it is judged by its last component.
    "tempfile"}
# An attribute with one of these names is a module reached through another module
# (shutil.os, os.path.os), which the qualified-name tables would not recognise.
_PY_MODULE_ATTRS = {"os", "sys", "shutil", "subprocess", "pathlib", "io", "builtins",
                    "posix", "nt", "importlib"}
_PY_MAX_VALUES = 64
# Write functions by qualified name, and which positional arguments are paths they change.
_PY_WRITE_FUNCS = {
    "os.replace": (0, 1), "os.rename": (0, 1), "os.renames": (0, 1), "os.remove": (0,),
    "os.unlink": (0,), "os.truncate": (0,), "os.rmdir": (0,), "os.removedirs": (0,),
    # A link makes a later write to either end reach the other.
    "os.link": (0, 1), "os.symlink": (0, 1), "os.open": (0,), "os.chmod": (0,),
    "shutil.copy": (1,), "shutil.copy2": (1,), "shutil.copyfile": (1,),
    "shutil.copytree": (1,), "shutil.copymode": (1,), "shutil.copystat": (1,),
    "shutil.move": (0, 1), "shutil.rmtree": (0,), "shutil.unpack_archive": (1,),
    "shutil.make_archive": (0,),
}
_PY_OPENERS = {"open"}
# tempfile calls that create a FILE, with the positional index of their first name-shaping
# argument (suffix) and of `dir`. Called with no suffix, prefix or dir, the file is
# tmpXXXXXXXX in the temp dir, which no guard or rule file can be named; otherwise the
# target is <dir or unknown>/<unknown>, which blocks wherever an unknown name may be a guard.
_PY_TEMP_FILES = {"tempfile.mkstemp": (0, 2), "tempfile.NamedTemporaryFile": (4, 6)}
_PY_RUNNERS = {"subprocess.run", "subprocess.call", "subprocess.check_call",
               "subprocess.check_output", "subprocess.Popen", "subprocess.getoutput",
               "subprocess.getstatusoutput", "os.system", "os.popen"}
_PY_DYNAMIC = {"exec", "eval", "compile", "getattr", "setattr", "delattr", "__import__",
               "globals", "locals", "vars", "breakpoint", "sys.modules",
               "os.fchdir", "os.chroot"}
# os.chdir is followed, not refused (S2c, 2026-11-25): a chdir whose argument folds to ONE
# known absolute path adds that directory. A relative write target is checked against the
# start cwd AND every chdir that may have run before it. ORDER (Codex S2c r1 F1): in
# straight-line code a chdir applies only to writes on later lines, so a write before it
# is not read as landing in the new directory. DESIGN, not a deferred defect: when the
# chdir sits inside a loop or a function, or the write sits inside a function, execution
# order is not tracked and the chdir applies to that write whatever the line order. That
# can only add directories to check, so it can only over-block, never let a guard write
# through. Any other chdir cannot be followed and the script blocks.
# A script that uses chdir or argparse is analysable only since that change, so its
# verdict is STRICT: every write target must be fully known, or it blocks (org ce ruling:
# a newly allowed script shows all its write targets resolved).
_PY_CHDIR = "os.chdir"
_PY_FILETYPE = "argparse.FileType"
_PY_DYNAMIC_PREFIXES = ("os.exec", "os.spawn", "os.posix_spawn", "os.fork")
# Path methods: those that change the receiver, and those that move it to an argument.
_PY_PATH_WRITES = {"write_text", "write_bytes", "touch", "unlink", "rmdir", "chmod"}
# The receiver and the single argument: a move, a copy, or a link between the two.
_PY_PATH_MOVES = {"rename", "replace", "copy", "copy_into", "move", "move_into",
                  "symlink_to", "hardlink_to"}
_PY_PATH_CTORS = {"pathlib.Path", "pathlib.PurePath", "pathlib.PosixPath",
                  "os.path.join", "posixpath.join"}


def _join(parts: list[set]) -> set:
    """Every way to join one value from each part, os.path.join style."""
    import itertools
    import posixpath
    count = 1
    for p in parts:
        count *= len(p)
    if not parts or count > _PY_MAX_VALUES:
        return {_UNKNOWN}
    return {posixpath.join(*c) for c in itertools.product(*parts)}


def _concat(parts: list[set]) -> set:
    """Every way to concatenate one value from each part (an f-string)."""
    import itertools
    count = 1
    for p in parts:
        count *= len(p)
    if count > _PY_MAX_VALUES:
        return {_UNKNOWN}
    return {"".join(c) for c in itertools.product(*parts)}


class _PyWrites:
    def __init__(self, tree, argv: list[str], own_guard=None, fold_temp_dirs=False):
        # fold_temp_dirs: fold a plain mkdtemp()/TemporaryDirectory() to a fresh directory
        # under the system temp dir, and follow `with X as d`. Policy, so the CALLER opts in:
        # the memory guard does (it fails closed on unknown targets, ORG f6 (B)); the guard
        # hook does not (it judges a write into a temp dir by its last component, D5).
        self.fold_temp_dirs = fold_temp_dirs
        import ast
        self.ast, self.argv, self.tree = ast, argv, tree
        # own_guard(path, cwd): True for a program the CALLER owns as a guard; the
        # script running it is not editing it. Policy stays in the hook; the default
        # trusts no program.
        self.own_guard = own_guard or (lambda path, cwd: False)
        self.parent = {c: p for p in ast.walk(tree) for c in ast.iter_child_nodes(p)}
        self.imports: dict[str, str] = {}
        self.values: dict[str, list] = {}
        self.modules: set[str] = set()                 # local names bound to a module
        self.chdirs: list[str] = []                    # known absolute dirs from os.chdir
        self.chdir_nodes: list = []                    # the os.chdir call for each dir
        self.target_nodes: list = []                   # the call that produced each target
        self.strict = False                            # chdir or argparse: no unknown targets
        self.unsafe = False
        # Local names bound other than by one import: a def, a class, a parameter, a store, or
        # a second import. fold() trusts a call's NAME (tempfile.mkdtemp, os.path.join), so a
        # name in this set cannot be trusted to be the stdlib function (Fable r5 F1, Nick
        # route (a) 2026-11-30).
        self.rebound: set[str] = set()
        bound: dict[str, str] = {}
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                for a in n.names:
                    self.unsafe |= a.name not in _PY_SAFE_MODULES
                    self.strict |= a.name == "argparse"
                    local = a.asname or a.name.split(".")[0]
                    self.imports[local] = a.name if a.asname else a.name.split(".")[0]
                    self.modules.add(local)
                    if bound.setdefault(local, self.imports[local]) != self.imports[local]:
                        self.rebound.add(local)
            elif isinstance(n, ast.ImportFrom):
                self.unsafe |= n.level != 0 or n.module not in _PY_SAFE_MODULES
                self.strict |= n.module == "argparse"
                for a in n.names:
                    self.unsafe |= a.name == "*"
                    # `from tempfile import _os`: a private name is the same alias as F8's
                    # tempfile._io, reached without an attribute (Fable r2 F8, 2026-11-29).
                    self.unsafe |= a.name.startswith("_")
                    local = a.asname or a.name
                    self.imports[local] = f"{n.module}.{a.name}"
                    if bound.setdefault(local, self.imports[local]) != self.imports[local]:
                        self.rebound.add(local)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                self.rebound.add(n.name)
            elif isinstance(n, ast.arg):
                self.rebound.add(n.arg)
            elif isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load):
                self.rebound.add(n.id)
            if isinstance(n, ast.Assign):
                for t in n.targets:
                    if isinstance(t, ast.Name):
                        self.values.setdefault(t.id, []).append(n.value)
            elif isinstance(n, ast.arg):
                self.values.setdefault(n.arg, []).append(None)    # a parameter: unknown
            elif fold_temp_dirs and isinstance(n, ast.withitem) and isinstance(
                    n.optional_vars, ast.Name):
                # `with X as d`: d is bound to X's value (a TemporaryDirectory() folds to
                # its directory; anything else folds as unknown, as before)
                self.values.setdefault(n.optional_vars.id, []).append(n.context_expr)
            elif isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store) and not isinstance(
                    self.parent.get(n), ast.Assign) and not (
                    fold_temp_dirs and isinstance(self.parent.get(n), ast.withitem)
                    and self.parent.get(n).optional_vars is n):
                self.values.setdefault(n.id, []).append(None)     # a loop, a tuple: unknown

    def _root(self, e) -> str:
        """The leftmost name of `a.b.c`, or ''."""
        ast = self.ast
        while isinstance(e, ast.Attribute):
            e = e.value
        return e.id if isinstance(e, ast.Name) else ""

    def qual(self, e) -> str:
        """`os.path.join`, `shutil.copy` (also through `from shutil import copy`), or ''."""
        ast = self.ast
        if isinstance(e, ast.Name):
            return self.imports.get(e.id, e.id)
        if isinstance(e, ast.Attribute):
            base = self.qual(e.value)
            return f"{base}.{e.attr}" if base else ""
        return ""

    def fold(self, e, depth: int = 0) -> set:
        """The possible string values of a path expression; _UNKNOWN marks unknown parts."""
        ast = self.ast
        if e is None or depth > 12:
            return {_UNKNOWN}
        d = depth + 1
        if isinstance(e, ast.Constant):
            return {e.value} if isinstance(e.value, str) else {_UNKNOWN}
        if isinstance(e, ast.JoinedStr):
            return self._fold_fstring(e, d)
        if isinstance(e, ast.Name):
            return self._fold_name(e.id, d)
        if isinstance(e, ast.Subscript) and self.qual(e.value) == "sys.argv" \
                and isinstance(e.slice, ast.Constant) and isinstance(e.slice.value, int):
            i = e.slice.value
            return {self.argv[i]} if 0 <= i < len(self.argv) else {_UNKNOWN}
        if isinstance(e, ast.Call) and self.qual(e.func) in _PY_PATH_CTORS and e.args \
                and not e.keywords:
            return _join([self.fold(a, d) for a in e.args])
        if self.fold_temp_dirs and isinstance(e, ast.Call) and self.qual(e.func) in _PY_TEMP_DIRS:
            if any(isinstance(a, ast.Starred) for a in e.args) or any(
                    k.arg is None for k in e.keywords):
                return {_UNKNOWN}
            at = _PY_TEMP_DIRS[self.qual(e.func)]
            where = e.args[at] if len(e.args) > at else next(
                (k.value for k in e.keywords if k.arg == "dir"), None)
            if where is None:
                import tempfile
                return {tempfile.gettempdir().rstrip("/") + "/" + _FRESH_TEMP_DIR}
            return {x.rstrip("/") + "/" + _UNKNOWN for x in self.fold(where, d)}
        return {_UNKNOWN}

    def _fold_fstring(self, e, d: int) -> set:
        """An f-string whose every part folds (D5, Nick 2026-11-29; N2's f"{out}/x.json").
        A conversion other than !s or a format spec (`{n:03d}`, `{p!r}`) is unknown."""
        ast = self.ast
        parts: list[set] = []
        for v in e.values:
            if isinstance(v, ast.Constant) and isinstance(v.value, str):
                parts.append({v.value})
            elif isinstance(v, ast.FormattedValue) and v.conversion in (-1, ord("s")) \
                    and v.format_spec is None:
                parts.append(self.fold(v.value, d))
            else:
                return {_UNKNOWN}
        return _concat(parts)

    def _fold_name(self, name: str, d: int) -> set:
        """Every value a name can hold: the union over its plain assignments. A name
        bound any other way (a parameter, a loop, `with`) is unknown."""
        sources = self.values.get(name, [])
        if not sources or None in sources:
            return {_UNKNOWN}
        out = set().union(*(self.fold(v, d) for v in sources))
        return out if len(out) <= _PY_MAX_VALUES else {_UNKNOWN}

    def _write_mode(self, mode) -> bool:
        ast = self.ast
        return not (isinstance(mode, ast.Constant) and isinstance(mode.value, str)
                    and not set(mode.value) & set("wax+"))

    def targets(self, cwd: str):
        """The folded path of every write, or None when the script cannot be analysed."""
        ast = self.ast
        out: list[str] = []
        if self.unsafe:
            return None
        prev = None
        for n in ast.walk(self.tree):
            self.target_nodes += [prev] * (len(out) - len(self.target_nodes))
            prev = n
            name = n.attr if isinstance(n, ast.Attribute) else getattr(n, "id", "")
            if name.startswith("__") and name not in ("__name__", "__file__"):
                return None                           # __builtins__, os.__dict__[...]
            if isinstance(n, ast.Attribute) and n.attr in _PY_MODULE_ATTRS \
                    and self.qual(n) not in ("os.path",):
                return None                           # shutil.os.replace(...)
            if isinstance(n, ast.Attribute) and n.attr.startswith("_") \
                    and self.qual(n.value).split(".")[0] in _PY_SAFE_MODULES:
                # A private attribute of a known module (tempfile._io, shutil._os, os._exit)
                # may be another module or a writer under an alias the tables do not name
                # (Fable r2 F8, 2026-11-29: tempfile._io.open wrote a guard unseen).
                return None
            if isinstance(n, ast.Name) and n.id in self.modules and not (
                    isinstance(self.parent.get(n), ast.Attribute)
                    and self.parent[n].value is n):
                return None                           # `o = os`: a module as a value
            if isinstance(n, ast.Attribute) and not isinstance(n.ctx, ast.Load) \
                    and self._root(n) in self.imports:
                return None                           # `tempfile.mkdtemp = f`: monkeypatching
            q = self.qual(n)                          # "" for anything but a name or attribute
            if (q in _PY_PATH_CTORS or self.fold_temp_dirs and q in _PY_TEMP_DIRS) and (
                    self._root(n) not in self.imports or self._root(n) in self.rebound):
                # fold() trusts this name; trust it only when it is one import, never rebound
                # (`class tempfile:`, `def mkdtemp()`, `mkdtemp = os.getcwd`; Fable r5 F1)
                return None
            if q in _PY_DYNAMIC or q.startswith(_PY_DYNAMIC_PREFIXES):
                return None
            p = self.parent.get(n)
            if q == "sys.argv" and not (
                    isinstance(p, ast.Subscript) and p.value is n
                    and isinstance(p.ctx, ast.Load) and isinstance(p.slice, ast.Constant)):
                return None                           # sys.argv changed or passed around
            called = isinstance(p, ast.Call) and p.func is n
            if q in (_PY_CHDIR, _PY_FILETYPE) and not called:
                return None                           # `cd = os.chdir`: not followed
            writes = q in _PY_WRITE_FUNCS or q in _PY_OPENERS or q in _PY_RUNNERS \
                or q in _PY_TEMP_FILES or (
                isinstance(n, ast.Attribute)
                and n.attr in _PY_PATH_WRITES | _PY_PATH_MOVES | {"open"})
            if writes and not called:
                return None                           # `w = os.replace`: not followed
            if not isinstance(n, ast.Call):
                continue
            q, f = self.qual(n.func), n.func
            kw = {k.arg: k.value for k in n.keywords}
            method = f.attr if isinstance(f, ast.Attribute) else ""
            if q == _PY_CHDIR:
                self.strict = True
                dirs = self.fold(n.args[0]) if len(n.args) == 1 and not kw else {_UNKNOWN}
                d = next(iter(dirs)) if len(dirs) == 1 else _UNKNOWN
                if _UNKNOWN in d or not os.path.isabs(os.path.expanduser(d)):
                    return None                       # a chdir it cannot place
                self.chdirs.append(os.path.expanduser(d))
                self.chdir_nodes.append(n)
            if q == _PY_FILETYPE:
                if None in kw or any(isinstance(a, ast.Starred) for a in n.args):
                    return None
                mode = n.args[0] if n.args else kw.get("mode")
                if mode is not None and self._write_mode(mode):
                    out.append(_UNKNOWN)              # the path comes from the command line
            if (q in _PY_OPENERS or q in _PY_WRITE_FUNCS or q in _PY_RUNNERS
                    or q in _PY_TEMP_FILES
                    or method in _PY_PATH_WRITES | _PY_PATH_MOVES | {"open"}) and (
                    None in kw or any(isinstance(a, ast.Starred) for a in n.args)):
                return None                           # open(*a), open(p, **kw): unseen
            if q in _PY_TEMP_FILES:
                first, at = _PY_TEMP_FILES[q]
                if kw.keys() & {"suffix", "prefix", "dir"} or len(n.args) > first:
                    where = n.args[at] if len(n.args) > at else kw.get("dir")
                    out += [x.rstrip("/") + "/" + _UNKNOWN
                            for x in (self.fold(where) if where is not None else {_UNKNOWN})]
            if q in _PY_OPENERS:
                mode = n.args[1] if len(n.args) > 1 else kw.get("mode")
                if mode is not None and self._write_mode(mode):    # no mode: read
                    out += self.fold(n.args[0] if n.args else kw.get("file"))
            elif q in _PY_WRITE_FUNCS:
                for i in _PY_WRITE_FUNCS[q]:
                    out += self.fold(n.args[i] if i < len(n.args) else None)
            elif q in _PY_RUNNERS:
                # cwd= moves relative paths, executable= replaces the program.
                out += [_UNKNOWN] if kw.keys() & {"cwd", "executable"} else self._run_targets(
                    n.args[0] if n.args else kw.get("args"), cwd,
                    fed=bool(kw.keys() & {"input", "stdin", "shell"}))
            elif not method or isinstance(f.value, ast.Name) and f.value.id in self.modules:
                pass                                  # a module function: the tables above
            elif method in _PY_PATH_WRITES:
                out += self.fold(f.value)
            elif method in _PY_PATH_MOVES and (method != "replace"      # str.replace takes two
                                               or len(n.args) + len(n.keywords) == 1):
                dest = n.args[:1] or [k.value for k in n.keywords
                                      if k.arg in ("target", "target_dir")]
                if dest:                              # d.copy(): a dict, not a path
                    out += self.fold(f.value) | self.fold(dest[0])
            elif method == "open":
                mode = n.args[0] if n.args else kw.get("mode")
                if mode is not None and self._write_mode(mode):
                    out += self.fold(f.value)
        self.target_nodes += [prev] * (len(out) - len(self.target_nodes))
        return out

    def _inside(self, node, kinds) -> bool:
        p = self.parent.get(node)
        while p is not None:
            if isinstance(p, kinds):
                return True
            p = self.parent.get(p)
        return False

    def dirs_for(self, i: int, cwd: str) -> list[str]:
        """The directories target i may be relative to: the start cwd, and each chdir that
        may have run before it (see the ORDER note at _PY_CHDIR)."""
        ast = self.ast
        loops = (ast.For, ast.AsyncFor, ast.While, ast.FunctionDef, ast.AsyncFunctionDef,
                 ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
        # A comprehension or generator runs when it is evaluated or consumed, not
        # necessarily where it is written (Grok s2c 3.F1): its writes keep the union.
        funcs = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ListComp,
                 ast.SetComp, ast.DictComp, ast.GeneratorExp)
        t = self.target_nodes[i] if i < len(self.target_nodes) else None
        out = [cwd]
        for d, c in zip(self.chdirs, self.chdir_nodes):
            ordered = (t is not None and not self._inside(c, loops)
                       and not self._inside(t, funcs))
            if not ordered or (c.lineno, c.col_offset) < (t.lineno, t.col_offset):
                out.append(d)
        return out

    def _run_targets(self, cmd, cwd: str, fed: bool = False) -> list[str]:
        """A command the script runs: the guards its shell form writes, a guard it only
        runs (`python3 tools/check_x.py`), or _UNKNOWN when it cannot be read. A child
        fed on stdin (input=, stdin=) may be fed a program, so only this repo's own
        guard may take input."""
        ast = self.ast
        if isinstance(cmd, (ast.List, ast.Tuple)):
            parts = [self.fold(x) for x in cmd.elts]
            if len(parts) >= 2 and all(re.match(r"(?:.*/)?python[0-9.]*$", v) for v in parts[0]) \
                    and all(_UNKNOWN not in v and self.own_guard(v, cwd) for v in parts[1]):
                return []                             # running this repo's guard is not editing it
            # Any other command passes only if its program is on a read-only list: a
            # formatter, `git apply` or `patch` rewrites files the Bash scan cannot see
            # (pre-push review 2026-10-21), so an allow-list, not more writer names.
            if fed or not all(len(p) == 1 for p in parts):
                return [_UNKNOWN]
            words = [next(iter(p)) for p in parts]
            head = os.path.basename(words[0])
            if head == "git":
                # Global options come first (S14): `git -C DIR show`, `git --no-pager show`.
                # They are judged here, then dropped, so a place's unknown value does not block.
                g, opts = git_subcommand(words, 1)
                outputs, runs = git_output_targets(words, 1)
                read_only = words[g:g + 1] != [] and words[g] in _READ_ONLY_GIT \
                    and git_read_options(opts) and not runs
                words = [words[0], *words[g:]]
            else:
                outputs, read_only = [], head in _READ_ONLY_COMMANDS
            # An unknown word could be an option that writes (`git log --output=<f>`), so it
            # blocks, EXCEPT after git's literal `--`, where every word is a pathspec and
            # cannot be an option (S2c, 2026-11-25: `git log -1 -- <loop variable>`).
            known = words[:words.index("--")] if head == "git" and "--" in words else words
            # --output X writes X (Codex r1 F1): returned as a target, judged like any other.
            return (outputs or [""]) if read_only and _UNKNOWN not in "".join(known) \
                else [_UNKNOWN]
        return [_UNKNOWN]          # a shell string (os.system, shell=True): not followed
