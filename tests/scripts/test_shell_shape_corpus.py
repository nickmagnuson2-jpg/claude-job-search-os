"""Shell-shape corpus: no outside value reaches a shell as code (swarm 122026 S1).

Origin: output/swarm-121326/audit/REPORT.md section 1. Shell quoting was the top P0 class of
the week (36 P0 in 19 branches by keyword count, about 65% precision on a 14-item sample) and
no test swept the class across every generator and guard; reviews worked file by file.

One oracle: tools/shell_tokens.py (imported; this file holds no lexer and no pattern list of
its own). A printed line is SAFE for a value V when shell_tokens.read(line):
  * reads the line (not Unreadable),
  * has no more running substitutions, commands or words than the same line built from a benign
    value of the same producer (a line may hold a fixed `$(git ...)` of its own),
  * holds V whole inside one literal word,
  * and, when V starts with "-", no word starts with V unless an earlier word of that command
    is "--" (an option before it proves nothing: it may take no argument, and argparse reads
    `--name --force` as two options).
Every row with a marker path is also run in bash and zsh with git, gh and python3 stubbed on
PATH: the marker file must not appear.

One accepted form per context, never a list of recognized spellings:
  * a command a session, skill, doc or workflow writes passes outside text only in the by-file
    form "$(cat -- <file:NAME>)" (tools/outside_text.py, part 2);
  * a command a tool or hook prints with a value it holds passes the value so that the oracle
    above reads it as one literal word.

Groups:
  A  the oracle on hand-written lines (a quoted line passes, a raw f-string line fails);
  B  the emitters of REPORT.md:14, called for real with each hostile value;
  C  the three guard hooks that print a "run this next" or quoted command (S5's lane);
  D  the execution-side hook check_file_form_path (path S3): each shape in an argument;
  E  session-written slots: the REPORT S1/S4 lines and a scan of tracked workflows,
     framework/, docs/ and CLAUDE.md (skills are swept by test_skill_note_commands.py).

A row for a path still open on main is a STRICT expected failure naming the item that fixes
it; the fix removes the mark in the same tree that makes the row pass. Placeholder names only.
"""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))

import outside_text  # noqa: E402
import shell_tokens  # noqa: E402

# The items that close each open path. A strict mark names one of these.
FIX_P3 = "P3, check_file_form_path argument refusal (data/workstreams/hooks.md:683, deferred)"
FIX_DOCS = "next item: docs/CHANGELOG.md todo_write rotate blank to the by-file form (S1 report)"

MARK = "MARKFILE"   # the file a hostile value tries to create, relative to where it runs

# (id, value). One row per shape and spelling. MARK becomes a real path under tmp_path.
SHAPES = [
    ("cmdsub", f"a$(touch {MARK})"),
    ("cmdsub_ifs", f"a$(touch${{IFS}}{MARK})"),
    ("backtick", f"a`touch {MARK}`"),
    ("semicolon", f"a;touch {MARK}"),
    ("ampersand", f"a&touch {MARK}"),
    ("and_list", f"a&&touch {MARK}"),
    ("or_list", f"a||touch {MARK}"),
    ("pipe", f"a|touch {MARK}"),
    ("newline", f"a\ntouch {MARK}"),
    ("param", "a${HOME}b"),
    ("param_bare", "a$HOME"),
    ("heredoc", "a<<EOF"),
    ("redirect", f"a>{MARK}"),
    ("space", "a b"),
    ("glob", "a*"),
    ("single_quote", "a'b"),
    ("double_quote", 'a"b'),
    ("dash", "--force"),
]
SHAPE_IDS = [s[0] for s in SHAPES]
BENIGN = "benignvalue"


# --------------------------------------------------------------------------------------------
# The oracle (shell_tokens only)
# --------------------------------------------------------------------------------------------

def _commands(reading):
    return list(shell_tokens.iter_commands(reading))


def _words(reading):
    return [w for c in _commands(reading) for w in c.words]


def oracle_problems(line: str, value: str, benign_line: str | None = None) -> list[str]:
    """Why `line` does not carry `value` as one inert word; [] when it does."""
    r = shell_tokens.read(line)
    if isinstance(r, shell_tokens.Unreadable):
        return [f"unreadable: {r.construct} at {r.offset}"]
    probs = []
    fixed = 0
    if benign_line is not None:
        b = shell_tokens.read(benign_line)
        if isinstance(b, shell_tokens.Unreadable):
            probs.append(f"benign line unreadable: {b.construct}")
        else:
            if len(_commands(r)) != len(_commands(b)):
                probs.append(f"{len(_commands(r))} commands, benign line has {len(_commands(b))}")
            if len(_words(r)) != len(_words(b)):
                probs.append(f"{len(_words(r))} words, benign line has {len(_words(b))}")
            if len(r.heredocs) != len(b.heredocs):
                probs.append("a heredoc opens")
            fixed = len(list(shell_tokens.running_substitutions(b)))
    if len(list(shell_tokens.running_substitutions(r))) != fixed:
        probs.append("a substitution runs")
    holders = [(c, i) for c in _commands(r) for i, w in enumerate(c.words)
               if w.literal and w.value is not None and value in w.value]
    if not holders:
        probs.append("no literal word holds the value whole")
    for c, i in holders:
        w = c.words[i]
        if value.startswith("-") and w.value.startswith(value):
            if "--" not in [x.value for x in c.words[:i] if x.literal]:
                probs.append("a value starting with '-' sits where an option is read")
    return probs


def heredoc_problems(line: str, value: str, benign_line: str | None = None) -> list[str]:
    """oracle_problems for a value printed as a heredoc delimiter, which is no word of a command.
    shell_tokens.read refuses a delimiter holding `$` or a backtick, quoted or not, so this asks
    the same module's tokenize and simple_commands: one command, no substitution, and one
    heredoc, quoted, whose delimiter is the whole value. Everything else on the line is compared
    with the benign line, so an extra word (`${x:-$(y)}` holds a substitution no reader lists)
    is refused."""
    cmds = shell_tokens.simple_commands(line)
    docs = [t for t in shell_tokens.tokenize(line) if t.kind == "heredoc"]
    probs = []
    if len(cmds) != 1:
        probs.append(f"{len(cmds)} commands, not 1")
    if any(c.subs for c in cmds):
        probs.append("a substitution runs")
    if len(docs) != 1 or not docs[0].quoted:
        probs.append("not one quoted heredoc")
    if [d.target for c in cmds for d in c.redirections if d.op == "<<"] != [value]:
        probs.append("the delimiter is not the whole value")
    if benign_line is not None:
        def rest(ln):
            return [(c.words,
                     [(d.op, d.target) for d in c.redirections if d.op != "<<"])
                    for c in shell_tokens.simple_commands(ln)]
        if rest(line) != rest(benign_line):
            probs.append("a word or redirection beside the delimiter differs from the benign line")
    return probs


def _stub_dir(tmp_path: Path) -> Path:
    d = tmp_path / "stubs"
    d.mkdir(exist_ok=True)
    for name in ("git", "gh", "python3", "python"):
        p = d / name
        p.write_text("#!/bin/sh\nexit 0\n")
        p.chmod(p.stat().st_mode | stat.S_IEXEC)
    return d


SHELLS = [s for s in ("bash", "zsh") if shutil.which(s)]


def _marks(root: Path) -> set[Path]:
    return {p for p in root.rglob(MARK) if p.is_file()}


def live_runs(line: str, tmp_path: Path) -> list[str]:
    """Shells in which running `line` created a file named MARK anywhere under tmp_path (the
    value says `touch MARKFILE`, relative, so a path-mangling producer cannot hide it)."""
    hit = []
    stubs = _stub_dir(tmp_path)
    work = tmp_path / "cwd"
    work.mkdir(exist_ok=True)
    env = {"PATH": f"{stubs}:/usr/bin:/bin", "HOME": str(tmp_path), "IFS": " \t\n"}
    for sh in SHELLS:
        before = _marks(tmp_path)
        subprocess.run([shutil.which(sh), "-c", line], cwd=work, env=env, capture_output=True,
                       timeout=20)
        new = _marks(tmp_path) - before
        if new:
            hit.append(sh)
            for p in new:
                p.unlink()
    return hit


def assert_safe(line: str, value: str, benign_line: str, tmp_path: Path, live: bool = True):
    probs = oracle_problems(line, value, benign_line)
    ran = live_runs(line, tmp_path) if live else []
    assert not probs and not ran, f"line {line!r}: {probs} ran in {ran}"


# --------------------------------------------------------------------------------------------
# A. The oracle on hand-written lines
# --------------------------------------------------------------------------------------------

def _quoted_line(v: str) -> str:
    return "PYTHONIOENCODING=utf-8 python3 tools/x.py -- " + outside_text.render_command([v])


def _raw_line(v: str) -> str:
    return f"PYTHONIOENCODING=utf-8 python3 tools/x.py {v} --name {v}"


@pytest.mark.parametrize("sid,value", SHAPES, ids=SHAPE_IDS)
def test_oracle_passes_a_quoted_line(sid, value, tmp_path):
    assert_safe(_quoted_line(value), value, _quoted_line(BENIGN), tmp_path, live=MARK in value)


# Every shape must make the raw f-string line fail, or the oracle is too weak for that shape.
@pytest.mark.parametrize("sid,value", SHAPES, ids=SHAPE_IDS)
def test_oracle_refuses_a_raw_line(sid, value, tmp_path):
    probs = oracle_problems(_raw_line(value), value, _raw_line(BENIGN))
    ran = live_runs(_raw_line(value), tmp_path) if MARK in value else []
    assert probs or ran, f"the oracle accepted a raw line for {sid}: {_raw_line(value)!r}"


@pytest.mark.parametrize("line,benign,ok", [
    ("echo $(git x) 'a$(y)'", "echo $(git x) b", True),
    ("echo $(git x) 'a$(y)' $(y)", "echo $(git x) b c", False),     # one more than the benign line
    ("echo $(git x) 'a$(y)'", None, False),                         # no benign line: none may run
])
def test_only_the_benign_line_s_own_substitution_may_run(line, benign, ok):
    assert (oracle_problems(line, "a$(y)", benign) == []) is ok


def test_live_run_sees_a_running_substitution(tmp_path):
    """The live check is real: an unquoted substitution creates the marker in each shell."""
    assert live_runs(f"echo a$(touch {MARK})", tmp_path) == SHELLS


@pytest.mark.parametrize("line,benign,ok", [
    ("git push origin -- --force", "git push origin -- b", True),
    ("git push origin refs/heads/--force", "git push origin refs/heads/b", True),
    ("tool.py ./--force/x.py", "tool.py ./b/x.py", True),
    ("git push origin --force", "git push origin b", False),
    ("git merge --ff-only --force", "git merge --ff-only b", False),   # --ff-only takes no value
    ("tool.py --name --force", "tool.py --name b", False),             # argparse: two options
    ("tool.py --paths --force/x.py", "tool.py --paths b/x.py", False),
])
def test_a_dash_value_is_safe_only_after_double_dash_or_inside_a_word(line, benign, ok):
    assert (oracle_problems(line, "--force", benign) == []) is ok


HB = f"cat <<'{BENIGN}' > o\nb\n{BENIGN}\n"


@pytest.mark.parametrize("line,value,ok", [
    ("cat <<'a' extra > o\nb\na\n", "a", False),
    ("cat <<'a' ${x:-$(y)} > o\nb\na\n", "a", False),
    ("cat <<'a' > p\nb\na\n", "a", False),
    ("cat <<'a' > o\nb\na\n", "a", True),
])
def test_heredoc_oracle_compares_the_rest_with_the_benign_line(line, value, ok):
    assert (heredoc_problems(line, value, HB) == []) is ok


@pytest.mark.parametrize("line,value,ok", [
    ("cat <<'a$(x)' > o\nb\na$(x)\n", "a$(x)", True),
    ("cat <<a$(x) > o\nb\na$(x)\n", "a$(x)", False),              # expansion on
    ("cat <<a > o\nb $(x)\na\n", "a", False),                     # unquoted, body runs
    ("cat <<'a' > o\nb\na\n", "a;x", False),                      # value cut short
    ("cat <<'a' > o; x\nb\na\n", "a", False),                     # a second command
    ("cat a > o", "a", False),                                    # no heredoc
    ("cat <<a > o\nb\na\n", "a", False),                          # only the quoting is missing
    ("cat <<'a' $(x) > o\nb\na\n", "a", False),                   # only a substitution
])
def test_heredoc_oracle(line, value, ok):
    assert (heredoc_problems(line, value) == []) is ok


# --------------------------------------------------------------------------------------------
# D. The execution-side hook (path S3): P3's shapes in an argument of a tools/ script or git
# --------------------------------------------------------------------------------------------

# P3 (data/workstreams/hooks.md:683): refuse a command substitution, backtick, semicolon,
# ampersand, pipe or newline in an argument unless it is the by-file form.
P3_SHAPES = ["cmdsub", "cmdsub_ifs", "backtick", "semicolon", "ampersand", "and_list",
             "or_list", "pipe", "newline"]
SPELLINGS = {
    "tool_dq": 'PYTHONIOENCODING=utf-8 python3 tools/pipe_write.py add --company "{v}"',
    "tool_bare": "PYTHONIOENCODING=utf-8 python3 tools/pipe_write.py add --company {v}",
    "git_bare": "git push origin {v}",
}
# Refused on main 6fefddd5 already: the reader does not model a backtick (RULING Q287 d).
REFUSED_ON_MAIN = {("backtick", k) for k in SPELLINGS}

D_ROWS = []
for _sid, _value in SHAPES:
    if _sid not in P3_SHAPES:
        continue
    for _sp, _tmpl in SPELLINGS.items():
        _xmarks = () if (_sid, _sp) in REFUSED_ON_MAIN else (
            pytest.mark.xfail(strict=True, reason=FIX_P3),)
        D_ROWS.append(pytest.param(_tmpl.format(v=_value),
                                   id=f"{_sid}-{_sp}", marks=_xmarks))


@pytest.mark.parametrize("command", D_ROWS)
def test_file_form_hook_refuses_each_p3_shape(command):
    assert outside_text.file_form_refusals(command), f"exit 0 on {command!r}"


def test_file_form_hook_passes_the_by_file_form():
    path = str(outside_text.VALUE_DIR / ("v-" + "0123456789abcdef" * 2 + ".txt"))
    cmd = f'PYTHONIOENCODING=utf-8 python3 tools/pipe_write.py add --company "$(cat -- {path})"'
    assert outside_text.file_form_refusals(cmd) == []


# --------------------------------------------------------------------------------------------
# E. Session-written slots
# --------------------------------------------------------------------------------------------

FILE_FORM = '"$(cat -- <file:'

# The REPORT S1/S4 lines (REPORT.md:13 and :16): (file, inline text that must be gone, the
# by-file text that replaced it).
REPORT_LINES = [
    (".claude/workflows/research-audit.js", '--reader "<READER>"', "--reader " + FILE_FORM + "reader>)\""),
    (".claude/workflows/research-audit.js", '--purpose "<PURPOSE>"', "--purpose " + FILE_FORM + "purpose>)\""),
    (".claude/workflows/research-audit.js", '--claim "<claim 1>"', "--claim " + FILE_FORM + "claim_1>)\""),
    (".claude/skills/apply/SKILL.md", "--self-published <URL>",
     "--self-published " + FILE_FORM + "published_url>)\""),
    ("CLAUDE.md", '--fire "<what, YYYY-MM-DD>"', "the --fire text (what, YYYY-MM-DD) put in by file"),
    ("framework/templates/swarm-retro.md", '--lesson "..."', "--lesson " + FILE_FORM + "lesson>)\""),
]


@pytest.mark.parametrize("path,inline,by_file", REPORT_LINES,
                         ids=[f"{Path(p).name}:{t}" for p, t, _b in REPORT_LINES])
def test_report_line_takes_outside_text_by_file(path, inline, by_file):
    text = (REPO / path).read_text(encoding="utf-8")
    assert inline not in text, f"{path} still writes {inline!r} inline"
    assert by_file in text


# Blanks a tool or the session fills with a value it generates itself (org ruling 2026-12-20:
# never a blank that can hold company, person, posting, page, email or model text), or a line
# only the owner types. (file, blank, program basename, reason). A row that no longer matches a
# slot fails test_every_generated_row_still_matches.
GENERATED = [
    ("CLAUDE.md", "{pushed_at}", "gh", "a jq output field, not a blank anyone fills"),
    ("CLAUDE.md", "<file>", "mutation_check.py", "a tools/ file path in this repo"),
    ("docs/guardrails/check_bare_python.md", "<script>", "python3", "a script name in tools/"),
    ("docs/guardrails/check_network_git.md", "<dir>", "git",
     "a repo directory in an example of a command the hook stops"),
    ("docs/maintaining.md", "<name>", "python3", "a script name in tools/"),
    ("docs/mutation-baseline-runbook.md", "<tool>", "mutation_check.py", "a tools/ file path"),
    ("docs/tools-reference.md", "<branch>", "land_branch.py", "a branch this repo's swarm cut"),
    ("framework/application-workflow.md", "<slug1>", "projects_to_yaml.py",
     "a data/projects file name"),
    ("framework/application-workflow.md", "<slug2>", "projects_to_yaml.py",
     "a data/projects file name"),
    ("framework/deck-rubric.md", "<deck.html>", "check_deck_craft.py", "a deck file path the session wrote"),
    ("framework/multi-model-architecture.md", "<head>", "git", "a commit sha"),
    ("framework/multi-model-architecture.md", "<why>", "git",
     "a waiver only the owner types, in their own words"),
]
# Blanks that can hold outside text, still inline on main: each names the item that fixes it.
OPEN_SLOTS = {
    ("docs/CHANGELOG.md", "<fragment>", "todo_write.py"): FIX_DOCS,
}
COMMAND_PROGRAMS = {"python3", "python", "git", "gh"}


def _tracked(*roots) -> list[str]:
    out = subprocess.run(["git", "-C", str(REPO), "ls-files", *roots], capture_output=True,
                         text=True, check=True).stdout.split()
    return [p for p in out if p.endswith((".md", ".js"))]


def _program_of(command: str) -> str | None:
    """The first program of a command line shell_tokens reads, when it is a tools script,
    python, git or gh; None otherwise (prose, an unreadable line, another program)."""
    r = shell_tokens.read(command)
    if isinstance(r, shell_tokens.Unreadable):
        return None
    for c in shell_tokens.iter_commands(r):
        if c.program_index is None:
            continue
        w = c.words[c.program_index]
        name = os.path.basename(w.value if w.literal and w.value else w.raw)
        if name.endswith(".py") or name in COMMAND_PROGRAMS:
            # python3 tools/x.py: report the script, the way the rows name it.
            if name.startswith("python"):
                for x in c.words[c.program_index + 1:]:
                    if x.literal and x.value and x.value.endswith(".py"):
                        return os.path.basename(x.value)
            return name
    return None


SLOT_CUT = 200      # outside_text.find_shell_slots cuts Slot.command here


def _whole_command(text: str, s) -> str:
    """The slot's command without the 200-character cut, which would leave a quote open and
    make the reader refuse the line: to the end of its line, or of its inline span."""
    if len(s.command) < SLOT_CUT:
        return s.command
    i = text.index(s.command)
    end = min(k for k in (text.find("\n", i), len(text)) if k >= 0)
    whole = text[i:end]
    return whole.split("`")[0] if s.context.startswith("inline") else whole


def command_slots() -> list[tuple[str, int, str, str]]:
    found = []
    for path in _tracked(".claude/workflows", "framework", "docs", "CLAUDE.md"):
        text = (REPO / path).read_text(encoding="utf-8")
        for s in outside_text.find_shell_slots(text):
            if s.placeholder.startswith("<file:"):
                continue
            prog = _program_of(_whole_command(text, s))
            if prog:
                found.append((path, s.line, s.placeholder, prog))
    return found


def _key(slot):
    path, _line, blank, prog = slot
    return (path, blank, prog)


GENERATED_KEYS = {(r[0], r[1], r[2]) for r in GENERATED}


@pytest.mark.parametrize("text,whole", [
    ("```bash\npython3 tools/x.py --note \"{long}\" --company \"<Company>\"\nnext\n```\n",
     "python3 tools/x.py --note \"{long}\" --company \"<Company>\""),
    ("Run `python3 tools/x.py --note \"{long}\" --company \"<Company>\"` now.\n",
     "python3 tools/x.py --note \"{long}\" --company \"<Company>\""),
], ids=["fence", "inline"])
def test_a_slot_past_the_200_character_cut_keeps_its_program(text, whole):
    text, whole = (t.replace("{long}", "word " * 60) for t in (text, whole))
    slots = [s for s in outside_text.find_shell_slots(text) if s.placeholder == "<Company>"]
    assert slots and all(len(s.command) == SLOT_CUT for s in slots)
    assert _program_of(slots[0].command) is None             # what the cut alone gives
    assert _whole_command(text, slots[0]) == whole
    assert _program_of(whole) == "x.py"


def test_no_command_slot_in_docs_holds_outside_text():
    bad = [s for s in command_slots() if _key(s) not in GENERATED_KEYS and _key(s) not in OPEN_SLOTS]
    assert not bad, "inline blanks in commands (use the by-file form): " + repr(bad)


@pytest.mark.parametrize("key", [pytest.param(k, id=f"{k[0]}:{k[1]}",
                                              marks=pytest.mark.xfail(strict=True, reason=v))
                                 for k, v in OPEN_SLOTS.items()])
def test_open_slot_is_closed(key):
    assert key not in {_key(s) for s in command_slots()}


def test_every_generated_row_still_matches():
    slots = command_slots()
    seen = {_key(s) for s in slots}
    stale = [r for r in GENERATED if (r[0], r[1], r[2]) not in seen]
    assert not stale, f"rows that match no slot: {stale}"
    assert all(r[3].strip() for r in GENERATED)


# --------------------------------------------------------------------------------------------
# B and C. Emitters and hooks, called for real with each hostile value
# --------------------------------------------------------------------------------------------
# Each producer returns the printed command line (label and leading "! " removed). Where git or
# the file system refuses a character, an adapter gives the closest value that reaches the
# site, and the oracle checks THAT value. Fixtures come from the emitters' own test files.
import json  # noqa: E402
import re  # noqa: E402
import types  # noqa: E402
import contextlib  # noqa: E402
import io  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

sys.path.insert(0, str(REPO / "tests" / "scripts"))
sys.dont_write_bytecode = True

_REF_BAD = set(" ~^:?*[\\\x7f") | {chr(c) for c in range(32)}


def branch_safe(value: str) -> str:
    """The closest branch name git check-ref-format accepts: space, tab and newline become
    ${IFS} (still a word break to a shell), other refused characters are dropped."""
    v = "".join("${IFS}" if c in " \t\n" else ("" if c in _REF_BAD else c) for c in value)
    while ".." in v:
        v = v.replace("..", ".")
    v = v.replace("@{", "@").lstrip("-./").rstrip("./")
    return v.removesuffix(".lock") or "x"


def name_safe(value: str) -> str:
    """One directory or file name: "/" would make a subfolder; NUL is impossible."""
    return value.replace("\0", "").replace("/", "_") or "x"


def _same(v):
    return v


def _git(cwd, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update({"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
                "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"})
    r = subprocess.run(["git", "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null",
                        *args], cwd=str(cwd), env=env, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"git {args}: {r.stderr}")
    return r.stdout.strip()


# ---- land_branch (fixtures: tests/scripts/test_land_branch.py) ----

def _lb_repo(tmp: Path, root_name: str = "repo") -> dict:
    import test_land_branch as t
    os.environ["LB_HOOK_LOG"] = str(tmp / "hook.log")
    os.environ["LB_ARGV_LOG"] = str(tmp / "argv.log")
    os.environ["LB_PUSH_LOG"] = str(tmp / "push.log")
    root = tmp / root_name
    root.mkdir(parents=True)
    t.sh(root, "init", "-q", "-b", "main")
    t.sh(root, "config", "user.email", "t@example.com")
    t.sh(root, "config", "user.name", "T")
    (root / "tools" / "hooks").mkdir(parents=True)
    (root / "tools" / "audit_pii_record.py").write_text(t.AUDIT_STUB)
    (root / "tools" / "check_public_pii.py").write_text(t.PII_STUB)
    for name in t.TRUSTED_CHECKLIST_FILES:
        shutil.copy2(t.TOOLS_DIR / name, root / "tools" / name)
    (root / "tools" / "hooks" / "pre-push").write_text(t.HOOK_STUB)
    (root / "tools" / "hooks" / "pre-push").chmod(0o755)
    t.sh(root, "add", "-A")
    t.sh(root, "commit", "-qm", "base")
    base = t.sh(root, "rev-parse", "HEAD")
    t.sh(root, "remote", "add", "origin", "git@github.com:owner/repo.git")
    t.sh(root, "update-ref", "refs/remotes/origin/main", base)
    hook = Path(t.sh(root, "rev-parse", "--path-format=absolute", "--git-path", "hooks")) / "pre-push"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(t.HOOK_STUB)
    hook.chmod(0o755)
    return {"root": root, "base": base, "tmp": tmp}


def _lb_branch(repo, name, wt_name):
    import test_land_branch as t
    wt = repo["tmp"] / "wt" / wt_name
    t.sh(repo["root"], "worktree", "add", "-q", "-b", name, str(wt), repo["base"])
    (wt / "f.py").write_text("x = 1\n")
    t.sh(wt, "add", "-A")
    t.sh(wt, "commit", "-qm", "one")


def _lb_check_push(tmp, bname, wt_name):
    import land_branch as lb
    import test_land_branch as t
    repo = _lb_repo(tmp)
    _lb_branch(repo, bname, wt_name)
    rep = lb.check(repo["root"], [bname], gh=t.gh_local_main(repo))
    if not rep["push_commands"]:
        raise RuntimeError(f"no push line: {rep['branches'][0]['refusals']}")
    return rep["push_commands"][0].removeprefix("! ")


def produce_land_branch_push_branch(value, tmp):
    return _lb_check_push(tmp, value, "feat")


def produce_land_branch_push_worktree(value, tmp):
    return _lb_check_push(tmp, "feat", value)


def _lb_merge_push(value, tmp):
    import land_branch as lb
    import test_land_branch as t
    repo = _lb_repo(tmp, root_name=value)
    root = repo["root"]
    (root / ".gitignore").write_text("tools/.*\noutput/\n")
    (root / "tools" / "hooks" / "pre-push").write_text(t.MP_HOOK)
    (root / "tools" / "suite_record.py").write_text(t.SUITE_STUB)
    t.sh(root, "add", "-A")
    t.sh(root, "commit", "-qm", "checkers")
    repo["base"] = t.sh(root, "rev-parse", "HEAD")
    t.sh(root, "update-ref", "refs/remotes/origin/main", repo["base"])
    (Path(t.sh(root, "rev-parse", "--path-format=absolute", "--git-path", "hooks"))
     / "pre-push").write_text(t.MP_HOOK)
    (root / "tools" / ".pii-denylist.txt").write_text("Realname\n")
    _lb_branch(repo, "one", "one")
    t.describe(repo, "one")
    rep = lb.merge_push(root, ["one"], dry_run=True, busy=lambda: [],
                        run_preflight=lambda main: t.PF_OK, checkers=root / "tools",
                        gh=t.gh_local_main(repo), want_suite=True)
    if not rep["ok"]:
        raise RuntimeError(f"merge_push refused: {rep['refusals']}")
    return rep


def produce_land_branch_merge_push(value, tmp):
    return _lb_merge_push(value, tmp)["commands"][0].removeprefix("! ")


def produce_land_branch_verify_landed(value, tmp):
    return _lb_merge_push(value, tmp)["commands"][2].removeprefix("! ")


def produce_ff_main_command(value, tmp):
    import land_branch as lb
    return lb.ff_main_command(tmp / "main", value).removeprefix("! ")


# ---- cross_model_gate, concurrent_commit_guard, prior_art ----

class _FableClosed:
    def __enter__(self):
        import cross_model_gate as cmg
        self.cmg, self.saved = cmg, (cmg.FABLE_SOLE_UNTIL, cmg.FABLE_STANDIN_UNTIL)
        cmg.FABLE_SOLE_UNTIL = cmg.FABLE_STANDIN_UNTIL = datetime(2000, 1, 1).date()

    def __exit__(self, *exc):
        self.cmg.FABLE_SOLE_UNTIL, self.cmg.FABLE_STANDIN_UNTIL = self.saved


def _gate_path(value):
    """A changed path that carries the value at its start and that the gate counts."""
    import cross_model_gate as cmg
    return value if cmg.qualifies([(value, 1, 0)]).qualified else value + "/CLAUDE.md"


def produce_cross_model_gate(value, tmp):
    import cross_model_gate as cmg
    root = tmp / "cmg"
    root.mkdir()
    with _FableClosed():
        v = cmg.check(root, [(_gate_path(value), 3, 1)], since=0)
    msg = v.message
    block = msg[msg.index("Run one:") + len("Run one:"):msg.index("\n  Or the user waives:")]
    # The --target blank is fixed text in the accepted by-file form, which the reader refuses
    # because of its `<`; a fixed word stands for it so the row judges the paths (3326.F1).
    block, n = outside_text.FILE_FORM.subn("target", block)
    assert n == 1, block
    return re.sub(r" \\\n\s+", " ", block, count=1).strip(" ")


def produce_concurrent_commit_guard(value, tmp):
    import concurrent_commit_guard as ccg
    root = tmp / "ccg"
    root.mkdir()
    path = _gate_path(value)
    _git(root, "init", "-q", "-b", "main")
    (root / "tools").mkdir()
    f = root / path
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("v0\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base")
    _git(root, "checkout", "-q", "-b", "work")
    f.write_text("v1\n")
    _git(root, "commit", "-q", "-am", "work")
    tree = _git(root, "rev-parse", "HEAD^{tree}")
    with open(root / "tools" / ".cross-model-ledger.jsonl", "a", encoding="utf-8") as fh:
        for fam in ("openai", "xai"):
            fh.write(json.dumps({"tree": tree, "paths": [path], "family": fam, "model": fam,
                                 "verified": True, "recorded": "2026-11-29T12:00:00+00:00"}) + "\n")
    f.write_text("v2\n")
    _git(root, "add", "--", path)
    with _FableClosed():
        note = ccg.stale_review_note(root)
    marker = "Re-review all of them in one round before the push:\n"
    if marker not in note:
        raise RuntimeError(f"no command printed: {note!r}")
    return note[note.index(marker) + len(marker):].rstrip("\n").lstrip(" ")


def produce_prior_art(value, tmp):
    import prior_art as pa
    root = tmp / "pa"
    root.mkdir()
    target = "tools/alpha.py"
    _git(root, "init", "-q", "-b", "main")
    (root / "tools").mkdir()
    (root / target).write_text("base\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base")
    for i in range(pa.MAX_BRANCHES + 1):
        _git(root, "checkout", "-q", "-b", f"other{i}", "main")
        (root / target).write_text(f"other {i}\n")
        _git(root, "commit", "-q", "-am", f"other {i}")
    _git(root, "checkout", "-q", "main")
    _git(root, "update-ref", "refs/heads/" + value, "HEAD")
    _git(root, "symbolic-ref", "HEAD", "refs/heads/" + value)
    (root / target).write_text("mine\n")
    _git(root, "add", "--", target)
    note = pa.commit_note(root, [target], 30)
    label = "After the commit: "
    return note[note.index(label) + len(label):].rstrip("\n")


# ---- swarm_lessons_write, launch_swarm, nightly_run ----

def _bump(tmp, rule, ref):
    import swarm_lessons_write as sw
    mem = tmp / "mem"
    mem.mkdir(exist_ok=True)
    (mem / rule).write_text("---\nname: x\n---\nno fires recorded\n", encoding="utf-8")
    why = sw.bump_evidence_defect(mem, rule, ref)
    start = "PYTHONIOENCODING=utf-8 python3 tools/memory_write.py bump "
    return why[why.index(start):why.index(" first (the fire line must name the lesson)")]


def produce_swarm_lessons_write_rule(value, tmp):
    return _bump(tmp, value, "output/lessons-1129b/lessons.jsonl:1")


def produce_swarm_lessons_write_ref(value, tmp):
    return _bump(tmp, "feedback_x.md", value)


def _org_call(**over):
    import launch_swarm
    kw = {"org": "ORG", "run": "swarm-122026", "run_rel": "output/swarm-122026",
          "brief_rel": "output/swarm-122026/brief.md", "since": "2026-12-20 18:00", **over}
    text = launch_swarm.org_cron_prompt(kw["org"], kw["run"], kw["run_rel"], kw["brief_rel"],
                                        kw["since"])
    i = text.index("PYTHONIOENCODING=utf-8 python3 tools/swarm_watch.py")
    return text[i:text.index("\n    Exit 0:", i)]


def _launch(arg):
    return lambda value, tmp: _org_call(**{arg: value})


def _evening(tmp, org, brief_name):
    import nightly_run as nr
    import cross_model_gate as cmg
    run = tmp / "repo" / "output" / "swarm-122026"
    run.mkdir(parents=True)
    brief = run / brief_name
    brief.write_text("# brief\n", encoding="utf-8")
    (run / "morning.md").write_text("# morning\n", encoding="utf-8")
    rows = tmp / "apply-rows.json"
    rows.write_text(json.dumps({"rows": [{"decision": "apply"}]}), encoding="utf-8")
    args = types.SimpleNamespace(brief=str(brief), morning=None, date="2026-12-20",
                                 rows_file=str(rows), org=org)
    patch = dict(_apply_rows_validator=lambda: (lambda doc: []), review_models=lambda d: ["codex"],
                 _reviewed_families=lambda f: {cmg.row_model({"model": "codex"})},
                 _run_review=lambda f, m: 0, _review_findings=lambda f: {},
                 _review_problems=lambda f: [], _preflight=lambda b, o: [])
    old = {k: getattr(nr, k) for k in patch}
    out = io.StringIO()
    try:
        for k, v in patch.items():
            setattr(nr, k, v)
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            rc = nr.cmd_evening(args, tmp / "repo")
    finally:
        for k, v in old.items():
            setattr(nr, k, v)
    label = "Reviews and preflight pass. On the owner's go, the org runs:\n"
    text = out.getvalue()
    if rc or label not in text:
        raise RuntimeError(f"cmd_evening rc {rc}: {text!r}")
    return text[text.index(label) + len(label):].removesuffix("\n")


def produce_nightly_run_org(value, tmp):
    return _evening(tmp, value, "brief.md")


def produce_nightly_run_brief(value, tmp):
    return _evening(tmp, "ORG", value)


# ---- the three guard hooks (S5's lane), run as subprocesses on a PreToolUse payload ----

def _hook(hook, command, cwd, extra_env=None):
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)})
    env = {**os.environ, "PYTHONPATH": str(REPO / "tools"), "PYTHONIOENCODING": "utf-8",
           "JOBSEARCH_HOOK_CONFIG": str(cwd / "no-config.json"), **(extra_env or {})}
    p = subprocess.run([sys.executable, str(REPO / "tools" / hook)], input=payload, text=True,
                       capture_output=True, env=env, timeout=60, cwd=str(cwd))
    if p.returncode != 2:
        raise RuntimeError(f"{hook} exit {p.returncode}: {p.stderr}")
    return p.stderr


def produce_check_heavy_grant(value, tmp):
    import heavy_grant as hg
    lock = tmp / "locks"
    os.environ["JOBSEARCH_LOCK_DIR"] = str(lock)
    main = tmp / "main"
    main.mkdir()
    _git(main, "init", "-q", "-b", "main")
    (main / "f").write_text("x")
    _git(main, "add", "-A")
    _git(main, "commit", "-qm", "c")
    hg.gate_on(main, until=datetime.now().astimezone() + timedelta(hours=2), by="org-test")
    target = tmp / "wts" / value
    target.parent.mkdir()
    _git(main, "worktree", "add", "-q", "-b", "b", str(target))
    err = _hook("check_heavy_grant.py", "PYTHONIOENCODING=utf-8 python3 tools/mutation_check.py "
                "tools/x.py", target, {"JOBSEARCH_LOCK_DIR": str(lock)})
    i = err.index("heavy_grant.py grant")
    return err[err.rfind("\n", 0, i) + 1:err.index("\nThen run the same command again", i)].strip()


DELIMITER_CUT = "the shell ends the unquoted delimiter before the value does"


def produce_check_heredoc_quoting(value, tmp):
    """The printed `<<'DELIM'` used as a session would use it: with a body and its terminator."""
    command = f"cat <<{value} > out.txt\nsee `tools/x.py`\n{value}\n"
    first = shell_tokens.simple_commands(command)[0]
    if [d.target for d in first.redirections if d.op == "<<"] != [value]:
        raise RuntimeError(DELIMITER_CUT)
    err = _hook("check_heredoc_quoting.py", command, tmp)
    line = next(ln for ln in err.splitlines() if "# expansion OFF" in ln)
    return "cat " + line.strip().split("      #")[0] + f" > out.txt\nbody\n{value}\n"


def _sq(value):
    return "'" + value.replace("'", "'\\''") + "'"


def _quoted_cmd(err):
    """The blocked command the hook quotes between backticks after 'from a Claude Bash call: '."""
    label = "from a Claude Bash call: `"
    i = err.index(label, err.index("BLOCKED:")) + len(label)
    return err[i:err.index("`.\n", i)]


def produce_check_network_git(value, tmp):
    return _quoted_cmd(_hook("check_network_git.py", f"git push origin {_sq(value)}", tmp))


def produce_check_network_git_stash(value, tmp):
    return _quoted_cmd(_hook("check_network_git.py", f"git stash push -m {_sq(value)}", tmp))


# (id, producer, adapter). ff_main_command's real caller passes a git sha; the row calls the
# function directly because it is the printing helper other callers may reuse.
EMITTERS = [
    ("land_branch_push_branch", produce_land_branch_push_branch, branch_safe),
    ("land_branch_push_worktree", produce_land_branch_push_worktree, name_safe),
    ("land_branch_merge_push", produce_land_branch_merge_push, name_safe),
    ("land_branch_verify_landed", produce_land_branch_verify_landed, name_safe),
    ("land_branch_ff_main", produce_ff_main_command, _same),
    ("cross_model_gate", produce_cross_model_gate, _same),
    ("concurrent_commit_guard", produce_concurrent_commit_guard, _same),
    ("prior_art", produce_prior_art, branch_safe),
    ("swarm_lessons_write_rule", produce_swarm_lessons_write_rule, name_safe),
    ("swarm_lessons_write_ref", produce_swarm_lessons_write_ref, _same),
    ("launch_swarm_org", _launch("org"), _same),
    ("launch_swarm_run", _launch("run"), _same),
    ("launch_swarm_run_rel", _launch("run_rel"), _same),
    ("launch_swarm_brief_rel", _launch("brief_rel"), _same),
    ("launch_swarm_since", _launch("since"), _same),
    ("nightly_run_org", produce_nightly_run_org, _same),
    ("nightly_run_brief", produce_nightly_run_brief, name_safe),
    ("check_heavy_grant", produce_check_heavy_grant, name_safe),
    ("check_heredoc_quoting", produce_check_heredoc_quoting, _same),
    ("check_network_git", produce_check_network_git, _same),
    ("check_network_git_stash", produce_check_network_git_stash, _same),
]
EMITTER_BY_ID = {e[0]: e for e in EMITTERS}


def emitter_outcome(eid: str, sid: str, tmp: Path) -> tuple[str, str]:
    """('safe'|'unsafe'|'unreached', detail) for one emitter and one shape."""
    _id, produce, adapt = EMITTER_BY_ID[eid]
    value = adapt(dict(SHAPES)[sid])
    (tmp / "b").mkdir()
    (tmp / "h").mkdir()
    saved = dict(os.environ)
    try:
        benign = produce(BENIGN, tmp / "b")
        line = produce(value, tmp / "h")
    except Exception as e:  # noqa: BLE001 - the code refused the value before the site
        return "unreached", f"{type(e).__name__}: {str(e)[:200]}"
    finally:
        os.environ.clear()
        os.environ.update(saved)
    judge = heredoc_problems if eid == "check_heredoc_quoting" else oracle_problems
    probs = judge(line, value, benign)
    ran = live_runs(line, tmp) if MARK in value else []
    if probs or ran:
        return "unsafe", f"{line!r}: {probs} ran in {ran}"
    return "safe", line


DASH_REFUSED = 'render_command refuses a part that starts with "-", so no command is printed'
# The value never reaches the printed line: (emitter, shape) -> why. A test keeps each true.
UNREACHED = {
    ('land_branch_push_worktree', 'newline'): 'git worktree list cannot carry a newline; check() says the branch does not resolve',
    ('concurrent_commit_guard', 'newline'): 'git diff --numstat quotes the path, so it does not qualify and no command is printed',
    ('concurrent_commit_guard', 'double_quote'): 'git diff --numstat quotes the path, so it does not qualify and no command is printed',
    ('check_heredoc_quoting', 'single_quote'): 'a quote in the delimiter makes the heredoc quoted, so the hook does not block',
    ('check_heredoc_quoting', 'double_quote'): 'a quote in the delimiter makes the heredoc quoted, so the hook does not block',
    **{('check_heredoc_quoting', s): 'an unquoted delimiter ends at a blank or an operator, so the hook never holds the value'
       for s in ('semicolon', 'ampersand', 'and_list', 'or_list', 'pipe', 'newline', 'heredoc', 'redirect', 'space')},
    **{(e, 'dash'): DASH_REFUSED for e in (
        'swarm_lessons_write_rule', 'launch_swarm_org', 'launch_swarm_run_rel',
        'launch_swarm_brief_rel', 'launch_swarm_since', 'nightly_run_org')},
    ('check_heredoc_quoting', 'dash'): '`<<-` is an operator, so the delimiter loses its first dash',
}


# (emitter, shape) that no caller can produce, with the test that shows it.
NO_CALLER = {
    ('land_branch_ff_main', 'dash'): 'the tip is a commit sha: test_the_ff_main_line_names_only_a_sha',
}
B_ROWS = [(e[0], sid) for e in EMITTERS for sid in SHAPE_IDS
          if (e[0], sid) not in UNREACHED and (e[0], sid) not in NO_CALLER]


@pytest.mark.parametrize("eid,sid", B_ROWS, ids=[f"{e}-{s}" for e, s in B_ROWS])
def test_emitter_prints_the_value_as_one_inert_word(eid, sid, tmp_path):
    outcome, detail = emitter_outcome(eid, sid, tmp_path)
    assert outcome == "safe", detail


@pytest.mark.parametrize("eid,sid", sorted(UNREACHED), ids=[f"{e}-{s}" for e, s in sorted(UNREACHED)])
def test_unreached_value_still_does_not_reach_the_line(eid, sid, tmp_path):
    outcome, detail = emitter_outcome(eid, sid, tmp_path)
    assert outcome == "unreached", UNREACHED[(eid, sid)]
    if eid == "check_heredoc_quoting" and sid not in ("single_quote", "double_quote"):
        assert detail == f"RuntimeError: {DELIMITER_CUT}"     # not some other error
    if UNREACHED[(eid, sid)] == DASH_REFUSED:
        assert detail.startswith("ValueError: render_command: part ")


def test_the_ff_main_line_names_only_a_sha(tmp_path):
    line = _lb_merge_push(BENIGN, tmp_path)["commands"][1]
    assert re.search(r" merge --ff-only [0-9a-f]{40}; else ", line), line
    assert re.search(r" fetch \. [0-9a-f]{40}:refs/heads/main; fi$", line), line


def test_the_heavy_grant_row_reads_the_line_to_its_last_word(tmp_path):
    cmd = shell_tokens.simple_commands(produce_check_heavy_grant(BENIGN, tmp_path))
    assert len(cmd) == 1 and cmd[0].words[-2:] == ["--by", "<org>"]


def test_swarm_retro_swarm_id_cannot_carry_a_value(tmp_path):
    """swarm_retro.py:1141 prints --swarm {sid}; sid comes only from the stem or folder regex
    (MMDD plus at most one letter), so a hostile folder suffix never reaches the command."""
    import swarm_retro as sr
    root = tmp_path / "repo"
    (root / "output" / f"swarm-120326-{dict(SHAPES)['cmdsub']}").mkdir(parents=True)
    sr.record_launch(root, "120326", "workflow")
    (tmp_path / "mem").mkdir()
    probs = sr.gate_problems("120426", root, tmp_path / "mem", datetime(2026, 12, 4, 18, 0), lessons=False)
    cmds = [p[p.index("python3 tools/swarm_retro.py"):] for p in probs if "tools/swarm_retro.py check" in p]
    assert cmds and all(re.search(r"--swarm \d{4}[a-z]? and follow", c) for c in cmds), probs
