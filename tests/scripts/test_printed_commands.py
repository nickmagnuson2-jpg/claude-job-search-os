"""No tool prints a command with a value from outside placed directly in it (part 2, org -55).

A blocked or failed tool call shows the session a command to run next. A blank (`<name>`) or a
filled field (`{x}`) in that command is filled by the session or by code. The session puts outside
text (a company, person, role, URL, quoted text, a reason) into the shell if it types it there.

Read: every string constant, f-string, `+` join and `.format` string in git-tracked tools/*.py,
docstrings left out, and `%` strings. A printed command is the part of a LINE from a program to the end of the line
(or to the closing backtick): `python3 x.py`, `PYTHONIOENCODING=...`, or a script followed by an
argument anywhere in the line; git, gh, rm, cp ... at the start of the line, after a label or in
backticks. Not read: a command built as a list and joined.
A message is not a command: the program stands bare (no python3, no backtick) and the line says
what it did (failed, exited, error ...). Other messages have a row in ALLOW_PRINTED.
A blank or field is accounted for when it is the file form "$(cat -- <file:NAME>)", sits in a
file-style option (--body-file, --text-file), is wrapped in shlex.quote(...), is a choice of fixed
words (<add|remove>), or has a row in ALLOW_PRINTED. A quoted "..." counts as a blank.
"""
import ast
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))

import outside_text  # noqa: E402

PROGRAM = re.compile(
    r"(?:PYTHONIOENCODING=utf-8\s+)?python3?\s+(?:-\w+\s+)*[\w/.${}-]*\.py\b"
    r"|PYTHONIOENCODING=utf-8\s"
    r"|(?<![\w}])(?:\{\w+\}|[A-Z][A-Z0-9_]+)=(?:'[^']*'|\"[^\"]*\")\s+(?:git|gh|python3?)\s"
    r"|(?<![\w/.-])(?:tools/)?[\w-]+\.py(?=\s+(?:[a-z][\w-]*|--?[\w-]+|[\"'<{]))"
    r"|(?:(?<=`)|(?<=: )|^(?:\d+[.)]\s+[^:]{0,40}:\s+|[-*]\s+)?)"
    r"(?:(?:git|gh|rm|mv|cp|mkdir|grep|curl|launchctl|bash)\s(?=\S)|open\s+(?=[-/\"~{]))")
MESSAGE = re.compile(
    r"\b(?:failed|exited|error|refused|could not|timed out|hit the|not runnable|printed no|"
    r"returned no|output is not|unexpected|no error message)\b|:\s\{[^}]*stderr|value-path: \{e\}")
CHOICE = re.compile(r"^<[a-z-]+(?:\|[a-z-]+)+>$")
ELLIPSIS = re.compile(r"([\"'])\.\.\.\1")
FIELD = re.compile(r"\{([^{}]+)\}")
FILE_OPTION = re.compile(r"--(?:body|text|input|message|reason|lesson|note)-file\b")

# file -> {blank or field as written: reason}. Valid reasons: a sha, branch, generated id, date,
# number, a path or name we generate, a fixed choice, the session's own words, a message that is no
# command. Never: a company, person, role, URL, quoted text.
MSG = "a message, not a command"
OWNER = "a waiver: only the owner types this line, in their own words"
ALLOW_PRINTED = {
    "tools/audit_pii_record.py": {"{fix}": "a command built just above, each value through shlex.quote"},
    "tools/calendar_fetch.py": {"{tool}": "a tool name fixed in the code"},
    "tools/check_automation_health.py": {"{label}": "a launchd label from our own job list"},
    "tools/check_banned_phrase.py": {"{USER_TABLE_WRITER}": "a tool path fixed in the code"},
    "tools/check_bare_python.py": {"<script>": "a script name in tools/"},
    "tools/check_eic_review.py": {"<capture-id>": "a generated id", "<gmail id>": "a generated id"},
    "tools/check_heavy_grant.py": {
        "{kind}": "a fixed choice", "<kind>": "a fixed choice", "{top}": "a worktree path we made",
        "<path>": "a worktree path we made", "<pct>": "a number", "<n>": "a number",
        "<org>": "a session name"},
    "tools/check_lessons_write.py": {"<value>": "a fixed choice (Yes, No, Partial)"},
    "tools/check_memory_frontmatter_write.py": {
        "<file>": "a memory file name we chose", "{path.name}": "a memory file name we chose"},
    "tools/check_module_imports.py": {
        "{path.parent}": "the folder of a tools file", "{path.stem}": "the name of a tools file"},
    "tools/check_network_git.py": {
        "<owner>": "our own GitHub account", "<repo>": "our own repo",
        "<scratch>": "a scratch path the session chose", "<path>": "a repo path"},
    "tools/check_pipe_close_via_update.py": {"{stage}": MSG},
    "tools/check_prep_doc_format.py": {"<token>": "a fixed artifact word", "<YYYY-MM-DD>": "a date"},
    "tools/check_public_pii.py": {"<path>": "a repo path"},
    "tools/check_scanner_examined_something.py": {
        "<sweep-flag>": "a flag name",
        "{flags[0] if flags else '<sweep-flag>'}": "a flag the script declares"},
    "tools/check_script_error_logged.py": {"{result.returncode}": MSG, "{reason[:300]}": MSG},
    "tools/check_status_query_verification.py": {"<file>": "a repo path"},
    "tools/check_todo_write_kwargs.py": {"{flag}": MSG, "{where}": MSG},
    "tools/check_workstream_heading_time.py": {"{target}": "a workstream file name we chose"},
    "tools/concurrent_commit_guard.py": {
        "<your paths>": "the session's own file paths",
        "{WAIVE_ENV}": OWNER, "<why>": OWNER},
    "tools/cross_model_gate.py": {
        "<addr>": "a generated finding address", "<paths>": "repo file paths",
        "<reason>": OWNER, "<why>": OWNER,
        "{suggest}": "repo file paths"},
    "tools/cv_merge_theme.py": {"{captured}": "a generated id"},
    "tools/design_checklist.py": {"{branch}": "a branch name", "<run json>": "a path we generate"},
    "tools/design_write.py": {"{d['page_id']}": MSG},
    "tools/draft_capture.py": {"{capture_id}": "a generated id"},
    "tools/finding_write.py": {"{where}": "a generated finding address"},
    "tools/frame_sections.py": {
        "<frame>": "a frame path we generate", "<N>": "a number", "<file>": "a path the session chose",
        "<deck>": "a deck path we generate"},
    "tools/inbox_drain_apply.py": {"<id>": "a generated id"},
    "tools/land_branch.py": {
        "{GRANT_CLASS}": "a fixed word", "{branch}": "a branch name", "<branch>": "a branch name",
        "{at}": "a sha", "{base}": "a sha", "{cur}": "a sha", "{REVIEW_ROUND_CAP}": "a number",
        "{len(trees)}": "a number", "{main}": "the main checkout's path", "{rc}": MSG,
        "{why[0][:200]}": MSG},
    "tools/launch_swarm.py": {
        "{model}": "a fixed choice", "{REVIEW_ASK}": "text fixed in the code",
        "{FRAME_REVIEW_ASK}": "text fixed in the code", "{brief_rel}": "a path we generate",
        "{run_rel}": "a path we generate", "{since}": "a time", "{org}": "a session name",
        "<name-ref>": "a session name", "{run}": "a generated run id", "{line}": "a number",
        "{folder[len('lessons-'):]}": "a generated swarm id", "{frame_rel}": MSG, "{s.source}": MSG,
        "{section.log_file}": "a workstream file name we chose", "<S>": "a generated swarm id",
        "<N>": "a number", "{'|'.join(ll.DISPOSITION_KINDS)}": "a fixed choice",
        "{FIXES_LESSON_FIELD}": MSG, "<MMDD[x]>": MSG, "<line>": MSG},
    "tools/md_to_pdf_doc.py": {"<input.md>": "a path the session chose"},
    "tools/memory_frontmatter.py": {"{path}": "a memory file we chose", "<n>": "a number"},
    "tools/memory_write.py": {
        "{m.group(1)}": "a generated swarm id", "{m.group(2)}": "a number",
        "{auto_session(ref)}": "a generated session name", "<file>": "a memory file name we chose"},
    "tools/model_experiment.py": {"<file>": "a test file path"},
    "tools/mutation_check.py": {"<scratch>": "a scratch path the session chose"},
    "tools/mutation_self.py": {"{d}": "a worktree path we generate"},
    "tools/networking_write.py": {
        "{pending[0]['id']}": "a generated id", "<id>": "a generated id",
        "{args.capture}": "a generated id"},
    "tools/new_guard.py": {
        "{date}": MSG, "{out}": "a path we generate", "{src}": "a path we generate",
        "{dest}": "a path we generate", "{name}": "a guard name the tool checks against NAME",
        "<your-project-slug>": "the project folder's name", "{tools}": "a fixed list of tool names",
        "{control}": "a fixed option"},
    "tools/nightly_brief.py": {"{where}": "a path we generate"},
    "tools/nightly_run.py": {
        "{_now().strftime(STAMP)}": MSG, "{by_hand}": MSG, "{e}": MSG, "{S3_BRANCH}": MSG,
        "{args.org}": "a session name", "{brief}": "a path we generate"},
    "tools/open_draft.py": {
        "{capture_id}": "a generated id", "{cid}": "a generated id",
        "<image>": "a screenshot path the session chose"},
    "tools/precommit_pii_guard.py": {"{OVERRIDE_ENV}": OWNER, "<why>": OWNER},
    "tools/prepush_pii_guard.py": {
        "<reason>": OWNER,
        "{cp.list_path(root, 'tools/.pii-manual-additions.txt').resolve()}":
            "a sentence after the command"},
    "tools/prior_art.py": {"{_show(own)}": "a branch name"},
    "tools/profile_ready.py": {"{template_rel}": "a template path fixed in the code"},
    "tools/scan_jobs.py": {"{version}": MSG},
    "tools/source_check.py": {"{NOTES_REL}": MSG},
    "tools/swarm_lessons_write.py": {
        "{rule}": "a memory file name we chose", "<YYYY-MM-DD>": "a date",
        "{ref}": "a generated lesson address"},
    "tools/swarm_retro.py": {
        "{c['window'][0]}": MSG, "{c['window'][1]}": MSG, "{sid}": "a generated swarm id"},
    "tools/todo_write.py": {
        "<id>": "a source id from our own list", "[PRIORITY]": "usage text, a fixed choice",
        "[DUE]": "usage text, a date", "[NOTES]": "usage text; the same message gives the file form"},
    "tools/workstream_state.py": {"{n}": MSG},
    "tools/workstream_write.py": {"{target}": "a workstream file name we chose"},
}


def _text(n):
    if isinstance(n, ast.Constant) and isinstance(n.value, str):
        return n.value
    if isinstance(n, ast.JoinedStr):
        out = ""
        for v in n.values:
            out += v.value if isinstance(v, ast.Constant) else "{" + ast.unparse(v.value) + "}"
        return out
    if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add):
        a, b = _text(n.left), _text(n.right)
        if a is not None or b is not None:
            return "".join(_operand(x) if t is None else t for x, t in ((n.left, a), (n.right, b)))
    if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Mod) and _text(n.left) is not None:
        return re.sub(r"%(?:\(\w+\))?[srd]", "{%}", _text(n.left))
    if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "format":
        return _text(n.func.value)
    return None


def _holds_string(n):
    return any(isinstance(v, ast.Constant) and isinstance(v.value, str) for v in ast.walk(n))


def _operand(n):
    """The text of a joined piece that is no plain string: a field, or nothing when the piece
    holds strings of its own (an `x if y else z`), which are then read by themselves."""
    return "" if _holds_string(n) else "{" + ast.unparse(n) + "}"


def _read_with(n):
    """The nodes whose text _text(n) already holds, so they are not read a second time."""
    if isinstance(n, ast.BinOp) and _text(n) is not None:
        for side in (n.left, n.right) if isinstance(n.op, ast.Add) else (n.left,):
            if _text(side) is not None:
                yield side
                yield from _read_with(side)
    elif isinstance(n, ast.JoinedStr):
        yield from (v for v in ast.walk(n) if v is not n)
    elif isinstance(n, ast.Call) and _text(n) is not None:
        yield n.func.value
        yield from _read_with(n.func.value)


def tool_files():
    out = subprocess.run(["git", "ls-files", "-z", "tools/*.py"], cwd=REPO, capture_output=True, timeout=60)
    return sorted(n for n in out.stdout.decode("utf-8").split("\0") if n)


def printed_lines(source):
    """(line number, text of one line) for every line of a string in the source."""
    tree = ast.parse(source)
    skip, inner = set(), set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)) and n.body \
                and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant):
            skip.add(id(n.body[0].value))
        inner.update(id(v) for v in _read_with(n))
    out = []
    for n in ast.walk(tree):
        if id(n) in skip or id(n) in inner:
            continue
        s = _text(n)
        if s:
            for l in re.sub(r"\\\n\s*", " ", s).split("\n"):
                out.append((n.lineno, l.strip()))
    return out


def commands(line):
    """Each printed command in the line: from its program to the closing backtick or the line's end."""
    out, pos = [], 0
    while m := PROGRAM.search(line, pos):
        cmd = line[m.start():]
        if line[:m.start()].endswith("`"):
            cmd = cmd.split("`")[0]
        elif not re.match(r"PYTHONIOENCODING|python", m.group(0)) and MESSAGE.search(cmd):
            pos = m.end()
            continue
        out.append(cmd)
        pos = max(m.end(), m.start() + len(cmd))
    return out


def open_fields(line):
    """Each blank or field of the line's printed commands that no rule covers (rows not applied)."""
    out = []
    for cmd in commands(line):
        plain = outside_text.FILE_FORM.sub("", cmd)
        found = [m.group(0) for m in outside_text.BLANK.finditer(plain) if not CHOICE.match(m.group(0))]
        for m in FIELD.finditer(plain):
            if not m.group(1).startswith(("shlex.quote(", "shlex.join(")) and m.group(0) not in found:
                found.append(m.group(0))
        found += [m.group(0) for m in ELLIPSIS.finditer(plain)]
        out += [f for f in found
                if not re.search(rf"{FILE_OPTION.pattern}\s+\S*{re.escape(f)}", plain)]
    return out


def unaccounted(path, source, allow=None):
    """[(line, blank or field, text)] for each blank or field of a printed command no rule covers."""
    rows = (ALLOW_PRINTED if allow is None else allow).get(path, {})
    return [(n, f, line[:140]) for n, line in printed_lines(source)
            for f in open_fields(line) if f not in rows]


@pytest.mark.parametrize("path", tool_files())
def test_no_printed_command_holds_outside_text_directly(path):
    assert unaccounted(path, (REPO / path).read_text(encoding="utf-8")) == []


def test_every_allow_row_still_matches_a_printed_field():
    stale = []
    for path, rows in ALLOW_PRINTED.items():
        src = (REPO / path).read_text(encoding="utf-8")
        seen = {f for _, line in printed_lines(src) for f in open_fields(line)}
        stale += [(path, f) for f, reason in rows.items() if f not in seen or not reason.strip()]
    assert stale == []


@pytest.mark.parametrize("src", [
    'print(f"PYTHONIOENCODING=utf-8 python3 tools/pipe_write.py remove \\"<company>\\"")',
    'print("python3 tools/x.py add --role " + "\\"<role>\\"")',
    'msg = "git diff {rng} failed"\nprint("git log {rng}")',
    'print("PYTHONIOENCODING=utf-8 python3 tools/friction_log.py append x.py \\"FP: <what>\\"")',
    'print("route: `memory_write.py bump <file> --fire x` for a fire")',
    'print("newest first; append via: person_write.py add-entry <name> --section owed -->")',
    'print("False positive? PYTHONIOENCODING=utf-8 python3 tools/friction_log.py append "\n      "x.py \\"FP: <what>\\"")',
    'print("Resolve it: python3 tools/proof_domains.py " f"--canonicalize \'{tag}\'")',
    'print("append via: person_write.py add-entry --text \\"...\\"")',
    'print(f"python3 tools/x.py add {name} after it failed")',
    'print("bump it: `git log {rng}`")',
    'print("route: `memory_write.py list` or `memory_write.py bump x --fire \\"<what>\\"`")',
    'print("Use:\\n" + ("  python3 tools/a.py --list" if x else "  python3 tools/a.py --search \\"<query>\\""))',
    'print("python3 tools/x.py add " + name)',
    'print("waive it: SOME_WAIVE=\'<why>\' git commit")',
    'print(f"    {WAIVE_ENV}=\'<why>\' git commit")',
    'print("python3 tools/x.py add %s" % name)',
])
def test_a_printed_command_with_a_blank_or_field_is_refused(src):
    assert unaccounted("tools/made_up.py", src) != []


@pytest.mark.parametrize("src", [
    'print("python3 tools/x.py add \\"$(cat -- <file:name>)\\"")',
    'print(f"git diff {rng} failed")',
    'print(f"x.py error: {e}")',
    'print(f"git log {shlex.quote(rng)}")',
])
def test_a_file_form_a_failure_message_and_a_quoted_field_pass(src):
    assert unaccounted("tools/made_up.py", src) == []
