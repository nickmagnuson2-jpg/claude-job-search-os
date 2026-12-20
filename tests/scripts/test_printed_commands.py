"""No tool prints a command with a value from outside placed directly in it (part 2, org -55).

A blocked or failed tool call shows the session a command to run next. A blank (`<name>`) or a
filled field (`{x}`) in that command is filled by the session or by code. The session puts outside
text (a company, person, role, URL, quoted text, a reason) into the shell if it types it there.

Read: every string constant, f-string, `+` join, `.format` and `%` string in git-tracked tools/*.py,
docstrings left out. A LINE of one is a printed command when, after an optional list number and
label ("1. Fetch her reply:"), it starts with a program (python3, PYTHONIOENCODING=, a tools/ path, a
`name.py`, git, gh, rm, ...). Rule for messages that only say a program failed: a line that ends
in "failed" or has the program in the middle of a sentence is not a command, because it does not start
with the program; no line is listed by name. A blank or field is accounted for when it is the file
form "$(cat -- <file:NAME>)", sits in a file-style option (--body-file, --text-file), is wrapped in
shlex.quote(...), or a row of ALLOW_PRINTED covers it: (file, blank or field as written, reason).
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
    r"^(?:\d+[.)]\s+[^:]{0,40}:\s+|[-*]\s+)?"
    r"(?:PYTHONIOENCODING=utf-8\s+)?"
    r"(?:python3?\s+(?:-\w+\s+)?)?"
    r"(?:(?:tools/|\./)?[\w/.-]*\.py\b|git\s|gh\s|rm\s|mv\s|cp\s|open\s|mkdir\s|grep\s|curl\s|launchctl\s|bash\s)")
FIELD = re.compile(r"\{([^{}]+)\}")
FILE_OPTION = re.compile(r"--(?:body|text|input|message|reason|lesson|note)-file\b")

# (file, blank or field as written, reason). Valid reasons: a sha, branch, generated id, date,
# number, a path we generate, a fixed choice. Never: a company, person, role, URL, quoted text.
ALLOW_PRINTED = []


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
        if a is not None and b is not None:
            return a + b
    if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "format":
        return _text(n.func.value)
    return None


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
        if isinstance(n, (ast.JoinedStr, ast.BinOp)):
            for v in ast.walk(n):
                if v is not n:
                    inner.add(id(v))
    out = []
    for n in ast.walk(tree):
        if id(n) in skip or id(n) in inner:
            continue
        s = _text(n)
        if s:
            for l in re.sub(r"\\\n\s*", " ", s).split("\n"):
                out.append((n.lineno, l.strip()))
    return out


def is_command(line):
    return bool(PROGRAM.match(line)) and not re.search(r"\b(?:failed|exited|error)\b[^`]*$", line)


def unaccounted(path, source, allow=None):
    """[(line, blank or field, text)] for each blank or field of a printed command no rule covers."""
    rows = ALLOW_PRINTED if allow is None else allow
    bad = []
    for lineno, line in printed_lines(source):
        if not is_command(line):
            continue
        plain = outside_text.FILE_FORM.sub("", line)
        found = [m.group(0) for m in outside_text.BLANK.finditer(plain)]
        for m in FIELD.finditer(plain):
            expr = m.group(1)
            if expr.startswith("shlex.quote(") or expr.startswith("shlex.join("):
                continue
            found.append(m.group(0))
        if FILE_OPTION.search(line):
            found = [f for f in found if not re.search(rf"{FILE_OPTION.pattern}\s+\S*{re.escape(f)}", line)]
        for f in found:
            if not any(r[0] == path and r[1] == f for r in rows):
                bad.append((lineno, f, line[:100]))
    return bad


@pytest.mark.parametrize("path", tool_files())
def test_no_printed_command_holds_outside_text_directly(path):
    assert unaccounted(path, (REPO / path).read_text(encoding="utf-8")) == []


def test_every_allow_row_still_matches_a_printed_field():
    stale = []
    for path, field, reason in ALLOW_PRINTED:
        assert reason.strip()
        src = (REPO / path).read_text(encoding="utf-8")
        if not any(is_command(l) and field in l for _, l in printed_lines(src)):
            stale.append((path, field))
    assert stale == []


@pytest.mark.parametrize("src", [
    'print(f"PYTHONIOENCODING=utf-8 python3 tools/pipe_write.py remove \\"<company>\\"")',
    'print("python3 tools/x.py add --role " + "\\"<role>\\"")',
    'msg = "git diff {rng} failed"\nprint("git log {rng}")',
    'print("PYTHONIOENCODING=utf-8 python3 tools/friction_log.py append x.py \\"FP: <what>\\"")',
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
