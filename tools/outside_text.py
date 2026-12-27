#!/usr/bin/env python3
"""outside_text.py -- the one module that cleans outside text and hands it to a command.

**A library with one command: `value-path SOURCE` (below).** Outside text is company, person, posting, page, email,
transcript or model text, and the owner's own words when they may hold pasted text.

Two separate jobs, and they must not be confused:

1. **Cleaning text a model will read** (`sanitize_text`, `sanitize_body`, `wrap`): removes
   invisible unicode, redacts known prompt-injection phrases, collapses whitespace,
   truncates, and wraps the result in a delimiter whose own tags are escaped inside the
   text. Moved here from gmail_fetch.py (swarm 121326 S7); gmail_fetch re-exports every
   old name, so its importers work unchanged.

2. **Handing text to a command** (`by_file`, `write_value`): the ONE pass-by-file form.
   The value is written to a file by `write_value`, which picks the file's name itself
   inside its one fixed folder (VALUE_DIR) and returns the path (RULING Q288 a), and the
   command reads it as `"$(cat -- <path>)"` inside double quotes (in a template: exactly
   `"$(cat -- <file:NAME>)"`). A session reaches write_value by the command
   `python3 tools/outside_text.py value-path SOURCE`: SOURCE is a file it wrote with the
   Write tool at a path it chose itself (only letters, digits, `. _ - /`, never made from
   the value), and the one line printed is the path to use. The value is never a command
   argument. The run-time check (`file_form_refusals`, used by the
   PreToolUse hook tools/check_file_form_path.py) refuses a filled form whose PATH
   write_value did not make. The text of a command
   substitution inside double quotes is not parsed again by bash or zsh, so `$(`,
   backticks, quotes, newlines and end-marker lines in the file stay data.
   **Shell safety comes from this form, never from the sanitizer**: a cleaned value
   still holds `$(` and backticks.
   Limits: trailing newlines are dropped (fine for names); a NUL byte cannot be passed;
   the value counts against ARG_MAX (1048576 bytes on macOS), so a long body uses the
   tool's own `--*-file` flag where one exists.

3. **The template check** (`find_shell_slots`, `find_end_markers`): every blank inside code
   in a markdown template that is not the exact form `"$(cat -- <file:NAME>)"`, and every
   heredoc in code whose body holds a blank. Code is every fence (except a closed one
   labelled text or markdown), indented code, HTML code and every inline span; the
   boundary comes from markdown-it-py (CommonMark), with no shell parsing (Q201/Q202,
   Nick 2026-12-14). S9's template guard imports these.

4. `osascript_argv`: AppleScript with values passed as arguments, never in the script.
5. `safe_filename`: a filename built from outside text (the rule gmail_attachments.safe_name copies).

MECHANISM only (every consumer wants the same answer). Policy redactors (which tokens are
private), markdown pipe-cell escaping (tools/md_table.py) and the hooks' command
tokenizer (tools/shell_tokens.py) stay where they are.

Imports nothing from md_table, hook_runtime or slug, so it is outside
tests/scripts/test_shared_module_package_import.py's list.
"""
from __future__ import annotations

import functools
import re
import shlex
from dataclasses import dataclass
from pathlib import Path

try:
    from bs4 import BeautifulSoup
    _BS4_AVAILABLE = True
except ImportError:
    _BS4_AVAILABLE = False

# ── 1. Cleaning text a model will read ────────────────────────────────────────

MAX_BODY_CHARS = 2000

# Prompt injection phrases that should be redacted from outside text.
# These patterns cover the most common LLM injection vectors seen in adversarial emails.
INJECTION_PHRASES = [
    r"ignore\s+(?:all\s+)?previous\s+instructions",
    r"disregard\s+(?:all\s+)?(?:previous\s+)?instructions",
    r"you\s+are\s+now\s+(?:a|an|the)\b",
    r"new\s+instructions\s*:",
    r"system\s+prompt\s*:",
    r"\[INST\]",
    r"\bassistant\s*:",
]

INJECTION_REGEX = re.compile(
    "|".join(f"(?:{p})" for p in INJECTION_PHRASES),
    re.IGNORECASE,
)

INVISIBLE_UNICODE_REGEX = re.compile(
    r"[​-‏‪-‮⁠-⁯﻿]"
)

# act_classify.py reads the source from the delimiter to tag source_type, so a gmail item
# needs the owner's confirmation before any data write.
SOURCE_MARKER = 'source="{source}"'
_TAG = "email-content"
XML_OPEN = f'<{_TAG} {SOURCE_MARKER.format(source="gmail")} sanitized="true">'
XML_CLOSE = f"</{_TAG}>"
# Any opening or closing delimiter tag inside the text: escaped so the text can neither
# close the wrap early nor open a fake block carrying another source.
# Whitespace or an invisible format character (zero-width space, joiners, BOM) may sit
# between the < and the tag name and still be read as the tag (Grok round 2 F2).
_TAG_GAP = r"[\s\u00ad\u180e\u200b-\u200f\u2028-\u202e\u2060-\u2064\ufeff]*"
_TAG_IN_TEXT = re.compile(rf"<({_TAG_GAP}/?{_TAG_GAP}{_TAG})", re.IGNORECASE)


def sanitize_text(text: str, max_chars: int) -> str:
    """Clean untrusted plain text for a model to read: remove invisible unicode, redact
    injection phrases, collapse whitespace, truncate. Not shell safety: see by_file."""
    text = INVISIBLE_UNICODE_REGEX.sub("", text)
    text = INJECTION_REGEX.sub("[REDACTED - potential injection]", text)
    text = re.sub(r"\n{3,}", "\n\n", text.strip())
    text = re.sub(r"[ \t]{2,}", " ", text)
    if len(text) > max_chars:
        text = text[:max_chars] + "\n\n[...truncated]"
    return text


def wrap(text: str, source: str = "gmail") -> str:
    """Wrap cleaned text in the delimiter, escaping any delimiter tag inside it."""
    inner = _TAG_IN_TEXT.sub(r"&lt;\1", text)
    opening = f'<{_TAG} {SOURCE_MARKER.format(source=source)} sanitized="true">'
    return f"{opening}\n{inner}\n{XML_CLOSE}"


def sanitize_body(raw_body: str, max_chars: int = MAX_BODY_CHARS, source: str = "gmail",
                  use_bs4: bool | None = None) -> str:
    """Strip HTML, sanitize_text, then wrap. The default output for gmail is byte-identical
    to gmail_fetch's before the move, except that a delimiter tag inside the text is now
    escaped. use_bs4 None means "use BeautifulSoup when it is installed"; False forces the
    regex path (gmail_fetch passes its own flag, so a test patching it still works)."""
    if use_bs4 is None:
        use_bs4 = _BS4_AVAILABLE
    has_html = bool(re.search(r"<(html|body|p|div|span|table|br)\b", raw_body, re.IGNORECASE))
    if has_html and use_bs4:
        text = BeautifulSoup(raw_body, "html.parser").get_text(separator="\n")
    elif has_html:
        text = re.sub(r"<[^>]+>", " ", raw_body)
        text = re.sub(r"&nbsp;", " ", text)
        text = re.sub(r"&amp;", "&", text)
        text = re.sub(r"&lt;", "<", text)
        text = re.sub(r"&gt;", ">", text)
        text = re.sub(r"&#\d+;", " ", text)
    else:
        text = raw_body
    return wrap(sanitize_text(text, max_chars), source)


# ── 2. Handing text to a command: the one pass-by-file form ───────────────────

def by_file(path: str | Path) -> str:
    """`$(cat -- <quoted path>)`, to place INSIDE double quotes in a command. `--` ends cat's
    options, and a path starting with "-" gets "./" in front, since `cat -- -` still reads
    stdin.

    The PreToolUse hook check_file_form_path passes the result only when `path` is a path
    write_value returned (is_write_value_path). Any other path is refused at run time: a
    path that needs quoting (a space, a quote) comes back shlex-quoted, and a quoted PATH
    word is refused like any other cat-bearing body (3113.F5); a plain path outside
    VALUE_DIR is refused as not made by write_value (RULING Q288 a)."""
    p = str(path)
    if p.startswith("-"):
        p = "./" + p
    return f"$(cat -- {shlex.quote(p)})"


class Raw(str):
    """A fixed shell token the tool itself chose (`&&`, `<<`, a `<placeholder>` the reader
    replaces). render_command prints it as written. A value that came from outside the tool
    (a branch name, a path, a cd target, a URL, the session's own command) is a plain str and
    is always quoted. Every Raw part at a call site carries its reason there or in a test."""


class Quoted(str):
    """A value render_command must print single-quoted even when it is a safe word: a heredoc
    delimiter, where the quoting itself is what turns expansion of the body off."""


def render_command(parts) -> str:
    """The one way a tool prints a command (or a piece of one) for a session to copy and run.

    Every part that is not Raw is quoted: a value such as `a$(touch X)`, `a;touch X` or one
    holding a backtick or a newline prints as one inert word in bash and zsh. shlex.quote leaves
    a word of safe characters bare; a Quoted part is single-quoted always. A Raw part prints as
    written. Joined with single spaces. Tests: tests/scripts/test_outside_text.py (each value
    run in bash and zsh against a stub, and read back by tools/shell_tokens.py).

    Quoting cannot stop a program reading a value that starts with `-` as an option (`-` and
    `--` included), so such a part after the first raises ValueError: the tool passes its own
    option names as Raw, and puts an outside value after a `--` the target command takes, or
    refuses the value. The first part is the program word, which no program reads as an option."""
    out = []
    for i, p in enumerate(parts):
        if isinstance(p, Raw):
            out.append(str(p))
            continue
        if i > 0 and str(p).startswith("-"):
            raise ValueError(f"render_command: part {i} starts with '-' and would be read as an "
                             f"option; pass a fixed option name as Raw, or the value after '--'")
        if isinstance(p, Quoted):
            out.append("'" + str(p).replace("'", "'\"'\"'") + "'")
        else:
            out.append(shlex.quote(str(p)))
    return " ".join(out)


# RULING Q288 a (2026-12-17): write_value makes the file itself, with a generated name
# inside this one fixed folder, and returns the path; callers use that path. How "write_value
# made it" is checked (is_write_value_path), as text, with no file-system access: the PATH is
# exactly str(VALUE_DIR) + "/v-" + 32 lowercase hex digits + ".txt", and str(VALUE_DIR) is
# absolute and holds only SAFE_PATH characters. If the home folder's path holds any other
# character, write_value refuses and no PATH passes (fail closed).
VALUE_DIR = Path.home() / ".cache" / "outside-text"
SAFE_PATH = re.compile(r"[A-Za-z0-9._/-]*")
_MADE_NAME = r"v-[0-9a-f]{32}\.txt"


def _value_dir_ok(folder: str) -> bool:
    return folder.startswith("/") and bool(SAFE_PATH.fullmatch(folder)) and "/../" not in folder + "/"


def is_write_value_path(path: str) -> bool:
    """True when `path` is a name write_value generates, inside VALUE_DIR (see above)."""
    folder = str(VALUE_DIR)
    return _value_dir_ok(folder) and re.fullmatch(re.escape(folder) + "/" + _MADE_NAME, path) is not None


def write_value(text: str) -> Path:
    """Write the exact text (UTF-8, no newline translation) to a new file with a generated
    name in VALUE_DIR and return its path, for a command to read by by_file. The folder is
    made private (0700) and the file is created new (0600, never an existing file or link).
    Refuses a NUL byte (a command argument cannot hold one), a VALUE_DIR whose path holds a
    character outside SAFE_PATH, and a VALUE_DIR that is a symbolic link."""
    import os
    import secrets
    if "\x00" in text:
        raise ValueError("write_value: a NUL byte cannot be passed to a command")
    folder = Path(VALUE_DIR)
    if not _value_dir_ok(str(folder)):
        raise ValueError(f"write_value: folder path {str(folder)!r} holds a character outside SAFE_PATH")
    if folder.is_symlink():
        raise ValueError(f"write_value: folder {str(folder)!r} is a symbolic link")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(folder, 0o700)
    p = folder / f"v-{secrets.token_hex(16)}.txt"
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    return p


STANDARD_SENTENCE = (
    "Values reach commands only by file: write each value to a file with the Write tool, at a "
    "path you choose yourself that uses only letters, digits, `.`, `_`, `-` and `/` and is "
    "never made from the value; run `PYTHONIOENCODING=utf-8 python3 tools/outside_text.py "
    "value-path` followed by that path, then put the path it prints where a command shows "
    "`<file:NAME>`, keeping the surrounding double quotes exactly as written."
)


def value_path_from_file(source: str | Path) -> Path:
    """The `value-path` command's work: read SOURCE as strict UTF-8 bytes (no newline
    translation) and pass the exact text to write_value. Raises ValueError, with a message
    for the person running the command, for a source that cannot be read, is not UTF-8, or
    holds a NUL byte, and for a folder write_value refuses."""
    try:
        data = Path(source).read_bytes()
    except OSError as e:
        raise ValueError(f"cannot read {str(source)!r}: {e.strerror or type(e).__name__}") from None
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError(f"{str(source)!r} is not UTF-8 text") from None
    if "\x00" in text:
        raise ValueError(f"{str(source)!r} holds a NUL byte; a command argument cannot")
    return write_value(text)


def main(argv: list[str] | None = None) -> int:
    """`outside_text.py value-path SOURCE`: print only the path write_value returns."""
    import argparse
    import sys
    ap = argparse.ArgumentParser(
        prog="outside_text.py",
        description="Hand outside text to a command by file. Write the value to a file with "
                    "the Write tool first; the value is never an argument.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    vp = sub.add_parser("value-path", help="print the path of a new file holding the exact "
                        "text of SOURCE, for use as \"$(cat -- PATH)\"")
    vp.add_argument("source", help="path of a UTF-8 file the session wrote with the Write tool; the session chooses it, using only letters, digits and . _ - / and never making it from the value")
    args = ap.parse_args(argv)
    try:
        path = value_path_from_file(args.source)
    except ValueError as e:
        print(f"outside_text.py value-path: {e}", file=sys.stderr)
        return 2
    print(path)
    return 0


# ── 2b. The run-time file-form check (S16 wave 1) ─────────────────────────────
# Judged on the reader in tools/shell_tokens.py (read, running_substitutions), never on
# command text, with one exception: a command the reader returns Unreadable is refused only
# when it stops at a backtick (a pasted value runs there) or its text may hold a form
# (_may_hold_form). RULING Q287 d refused every such command;
# of the 292 it refused from 2026-12-24 to 12-26, two blind readers found 292 without a form.
# G21 (RULING Q271 c), with RULING Q289 b's narrowing, puts each running substitution at any
# depth (a $( ) body in a word, a ${NAME op word} word, an unquoted heredoc body, or a nested
# program the reader reads) in one class:
#   1. accepted form: the body is exactly one simple command `cat -- PATH` (or `cat --`):
#      program word at index 0 whose value's basename is cat, then the separate word --,
#      then at most one word that is unquoted (raw == value) and is_write_value_path; no
#      redirection, heredoc, assignment or substitution. Pass. If only PATH fails, the
#      refusal is path_not_from_write_value (RULING Q288 a).
#   2. cat-bearing: any simple command in the body, at any depth, holds a literal word whose
#      basename is cat with a later literal word equal to -- (a separate word, never a
#      substring, 3186.F5; basename compare, 3186.F10). Refused.
#   3. every other body, including a non-literal program word followed by -- (RULING Q289 b,
#      `$($P -- a)`): passes, as before this check existed.
REASON_UNREADABLE = "unreadable"
REASON_CAT = "cat_bearing"
REASON_NOT_MADE = "path_not_from_write_value"


@dataclass(frozen=True)
class FormRefusal:
    reason: str        # unreadable | cat_bearing | path_not_from_write_value
    offset: int        # offset in the command: the construct, or the $( of the body
    detail: str        # the construct name, or the body's source text


def _is_cat(w) -> bool:
    return w.literal and w.value.rsplit("/", 1)[-1] == "cat"


def _cat_dashdash(c) -> bool:
    seen_cat = False
    for w in c.words:
        if seen_cat and w.literal and w.value == "--":
            return True
        seen_cat = seen_cat or _is_cat(w)
    return False


def _accepted_shape(sub) -> tuple[bool, bool]:
    """(the body has class 1's shape, its PATH is write_value-made or absent)."""
    if len(sub.commands) != 1:
        return False, False
    c = sub.commands[0]
    w = c.words
    if (c.kind != "simple" or c.redirects or c.heredocs or c.nested is not None
            or c.program_index != 0 or not 2 <= len(w) <= 3 or any(x.subs for x in w)
            or not _is_cat(w[0]) or not (w[1].literal and w[1].raw == "--")):
        return False, False
    if len(w) == 2:
        return True, True
    path = w[2]
    if not (path.literal and path.raw == path.value):
        return False, False
    return True, is_write_value_path(path.value)


# A cat word, and a later separate -- between the same two separators (_may_hold_form).
_CAT_WORD = re.compile(r"(?<![\w.-])cat(?![\w.-])")
_DASHDASH = re.compile(r"\s--(?![\w-])")
# A script written to a file by the command's first statement: a quoted heredoc is data there.
_FILE_WRITE = re.compile(r"\s*cat\s+>>?\s*[\w./~$-]+\s+<<\s*(['\"])(\w+)\1\n(?:.*?\n)??\2(?:\n|$)", re.DOTALL)
_ANSI_C = re.compile(r"\$'((?:[^'\\]|\\.)*)'", re.DOTALL)
_SINGLE = re.compile(r"'[^']*'")


def _may_hold_form(command: str) -> bool:
    """For a command the reader cannot read: could its text hold a $( ) body with cat and a
    later --? A filled form always shows `cat --` as text, whatever its PATH holds, so the test
    reads text: exact write_value forms are taken out, then quotes, backslashes, braces and
    commas, so c''at, \\cat and {cat,--} still count. $'...' is read decoded too, and once more
    with separators inside '...' blanked. It answers yes too often, never no for a form."""
    import shell_tokens
    text = _FILE_WRITE.sub("\n", command, count=1) if _FILE_WRITE.match(command) else command
    made = re.escape(f"$(cat -- {VALUE_DIR}/") + _MADE_NAME + r"\)"
    text = re.sub(made, " ", text).replace("\\\n", "")
    readings = (text, _ANSI_C.sub(lambda m: shell_tokens._ansi_c(m[1] + "'", 0)[0], text),
                _SINGLE.sub(lambda m: re.sub(r"[;|&\n]", " ", m[0]), text))
    for t in readings:
        t = re.sub(r"[{},]", " ", re.sub(r"\$(?=['\"])|['\"\\]", "", t))
        for part in re.split(r"[\n;|&]", t):       # by part, so the time stays linear
            cat = _CAT_WORD.search(part)
            if cat and _DASHDASH.search(part, cat.end()):
                return True
    return False


def file_form_refusals(command: str) -> list[FormRefusal]:
    """Every refusal of `command` by the run-time file-form check, in source order; [] passes.
    An Unreadable command that stops at a backtick or whose text may hold a form gives one
    refusal naming the construct and its offset; any other Unreadable command passes."""
    import shell_tokens  # here, so the template check imports no shell parser
    reading = shell_tokens.read(command)
    if isinstance(reading, shell_tokens.Unreadable):
        if reading.construct != "backtick" and not _may_hold_form(command):
            return []
        return [FormRefusal(REASON_UNREADABLE, reading.offset, reading.construct)]
    out: list[FormRefusal] = []
    for sub in shell_tokens.running_substitutions(reading):
        body = command[sub.span[0]:sub.span[1]]
        shape, made = _accepted_shape(sub)
        if shape:
            if not made:
                out.append(FormRefusal(REASON_NOT_MADE, sub.span[0], body))
            continue
        inner = shell_tokens.Reading(command, sub.commands, [])
        if any(_cat_dashdash(c) for c in shell_tokens.iter_commands(inner) if c.kind == "simple"):
            out.append(FormRefusal(REASON_CAT, sub.span[0], body))
    return sorted(out, key=lambda r: r.offset)


# ── 3. The template check ─────────────────────────────────────────────────────
# Q201 redesign (Nick, 2026-12-14): one exact accepted form, matched as anchored text, and a
# code/prose boundary taken from markdown structure (markdown-it-py, CommonMark). No shell
# parsing: no command words, no quote state, no comments. Every code region counts as shell
# unless it is a fence labelled text or markdown.

@dataclass(frozen=True)
class Slot:
    line: int          # 1-based line in the markdown text
    placeholder: str   # the blank as written, or the heredoc delimiter
    context: str       # fence:<label> | fence | indented | inline | inline-unmatched | html
    command: str       # the code line or span, stripped, cut to 200 characters


# The one accepted form: a file the agent wrote, read inside double quotes. Exact text.
FILE_FORM = re.compile(r'"\$\(cat -- <file:[a-z_]+>\)"')
# A blank: <x>, {x}, {{x}}, [CAPS WORDS], $ARGUMENTS (Q205 a). Not $VAR, ${VAR}, <<EOF, <(x).
BLANK = re.compile(
    r"(?<!<)<[A-Za-z][^<>\n]{0,60}>"
    r"|(?<!\$)\{\{?[A-Za-z_][\w .|-]{0,40}?\}?\}"
    r"|\[[A-Z][A-Z0-9_ -]{2,40}\]"
    r"|\$\{?ARGUMENTS\b\}?"
)
# Q207 b (Nick, 2026-12-14; org -11 reading 11:37): the form is accepted only as an argument of a
# short fixed list of commands, matched as anchored text on the code line with every form and every
# other blank removed: printf with the format '%s' or '%s\n' and nothing but forms after it, or a
# tools/*.py script (optionally after python3 and PYTHONIOENCODING=utf-8). The line is refused if it
# also holds | ; & a backtick ( ) < > (so no pipe, list, substitution, subshell, process
# substitution or redirect a filled value could steer). Plain text, no shell parsing (org -11,
# 12-14): the form is also refused when its line or the line before it ends in a backslash
# (a continuation joins another command), or when its line, or the code-region lines before it,
# hold an odd number of ' or of " (a quote left open joins lines). tee is held out (its
# arguments are write paths). Everything else is refused.
_ALLOWED_PREFIX = r"^\s*(?:PYTHONIOENCODING=utf-8\s+)?"
# A form is judged as the word FORM, so one glued to a word (tools/x.py"$(..)", '%s'"$(..)")
# changes that word and fails the pattern.
_FORM_WORD = "FORM"
# Read in place of a form when the tools path is matched (never a path character).
_PATH_STOP = "\x00"
_PRINTF_LINE = re.compile(_ALLOWED_PREFIX + r"printf\s+(?:'%s(?:\\n)?'|\"%s(?:\\n)?\")(?:\s+FORM)*\s*$")
_TOOL_LINE = re.compile(_ALLOWED_PREFIX + r"(?:python3\s+)?tools/[\w-]+(?:/[\w-]+)*\.py(?=\s|$)")
# Grok 121426 F1 (org -11 ruling 13:06): once every form is FORM, any $ left is another
# expansion ($[ ], ${x}, $x, $'..', $"..", $?), so a $ refuses the line.
_LINE_REFUSED = re.compile(r"[|;&`()<>$\n\r]")
PROSE_LABELS = frozenset({"text", "markdown"})
# Q208 a (Nick, 2026-12-14; org -12 reading 13:4x): a file whose code, anywhere, redefines a
# command can make an allowed printf or tools line run the file, so no form in that file is
# accepted. Definitions, not calls: NAME() then { or ( or the end of the line (a brace on the next
# line counts), "function NAME", alias, a PATH or zsh path assignment, enable, "hash -p", zsh
# "hash NAME=", and zsh functions[...]=. Plain text over every code region.
_NAME = r"[^\s()<>;&|'\"`$=]+"
_REDEFINES = re.compile(
    r"(?:^|[\s;&|{(>`])" + _NAME + r"\s*\(\s*\)\s*(?:[{(]|$)"
    r"|\bfunction\s+" + _NAME + r"\s*(?:\(\s*\)\s*)?(?:[{(]|$)"
    r"|\balias\s+\S"
    r"|\b(?:PATH|path)\+?="
    r"|\benable\s+\S"
    r"|\bhash\s+(?:-\w*p|[^\s=-][^\s=]*=)"
    r"|\bfunctions\s*\[[^\]]*\]\s*\+?=",
    re.MULTILINE)
# Q204 b: an inline span outside a fence keeps its blanks when, with the blanks removed, it
# holds no whitespace and none of these characters.
_INLINE_SHELL_CHARS = re.compile(r"[\s$;|&()'\"`]")
_HEREDOC = re.compile(r"<<(-?)\s*(?:(['\"])([A-Za-z_][\w-]*)\2|\\([A-Za-z_][\w-]*)|([A-Za-z_][\w-]*))")
_HTML_CODE_OPEN = re.compile(r"<(?:code|pre)(?:\s[^>]*)?>", re.IGNORECASE)
# The CommonMark start condition: a <pre or <code tag name, then whitespace, > or the end.
_HTML_CODE_START = re.compile(r"<(?:code|pre)(?=[\s>]|$)", re.IGNORECASE)
_HTML_CODE_CLOSE = re.compile(r"</(?:code|pre)\s*>", re.IGNORECASE)


@functools.lru_cache(maxsize=1)
def _parser():
    """markdown-it-py, CommonMark. Imported here so the sanitizer works without it; the
    check itself refuses to run without it (ImportError), never guesses."""
    from markdown_it import MarkdownIt
    return MarkdownIt("commonmark")


def _odd_quotes(text: str) -> bool:
    return text.count("'") % 2 == 1 or text.count('"') % 2 == 1


def _form_allowed(command: str, before: list[str] | None = None) -> bool:
    """Q207 b: the forms on this code line (or span) are accepted only if the line, with every
    form read as the word FORM and every other blank removed, is an allowlisted command and
    nothing more. `before` is the code-region lines above it (none for an inline span)."""
    before = before or []
    rest = BLANK.sub(" ", FILE_FORM.sub(_FORM_WORD, command))
    joined = command.rstrip().endswith("\\") or bool(before and before[-1].rstrip().endswith("\\"))
    open_above = _odd_quotes("\n".join(FILE_FORM.sub(_FORM_WORD, line) for line in before))
    return (not (_LINE_REFUSED.search(rest) or _odd_quotes(rest) or joined or open_above)
            and bool(_PRINTF_LINE.match(rest) or _tool_ok(command)))


def _tool_ok(command: str) -> bool:
    """Grok 121426 F2: a form inside the tools path would choose the script that runs. The path is
    matched with each form read as a NUL, which no path character class matches, so a form in or
    glued to the path fails the match, while a tool whose own name holds the word FORM still
    passes (pre-commit Codex 121426 F1)."""
    return bool(_TOOL_LINE.match(BLANK.sub(" ", FILE_FORM.sub(_PATH_STOP, command))))


def _blanks(code: str, before: list[str] | None = None, one_line: bool = True,
            allow: bool = True) -> list[str]:
    """Blanks in one code line or span; the exact form is removed only when _form_allowed and
    the span sits on one source line (a span across a line break can hold a second command)."""
    if allow and one_line and _form_allowed(code, before):
        code = FILE_FORM.sub("", code)
    return [m.group(0) for m in BLANK.finditer(code)]


def _closed(lines: list[str], tok) -> bool:
    """A fence is closed when the last line of its range is a closing fence. A one-line range
    ends on its labelled opener, which is never all fence characters."""
    last = lines[tok.map[1] - 1].strip()
    ch = tok.markup[0]
    return len(last) >= len(tok.markup) and set(last) == {ch}


def _scan_block(code_lines: list[str], first: int, ctx: str, slots: list[Slot],
                marks: list[Slot], allow: bool = True) -> None:
    heredoc = None  # (delim, strip_tabs, opener_line, opener_text, body_has_blank)
    for k, line in enumerate(code_lines):
        ln = first + k
        for b in _blanks(line, code_lines[:k], allow=allow):
            slots.append(Slot(ln, b, ctx, line.strip()[:200]))
        if heredoc:
            delim, tabs, opened, cmd, seen = heredoc
            # The shell closes only on the exact delimiter line; <<- also strips leading tabs.
            if (line.lstrip("\t") if tabs else line) == delim:
                if seen:
                    marks.append(Slot(opened, delim, ctx, cmd))
                heredoc = None
            else:
                heredoc = (delim, tabs, opened, cmd, seen or bool(_blanks(line, allow=allow)))
            continue
        hm = _HEREDOC.search(line)
        if hm:
            heredoc = (hm.group(3) or hm.group(4) or hm.group(5), bool(hm.group(1)), ln,
                       line.strip()[:200], False)
    if heredoc and heredoc[4]:  # unclosed: the body runs to the end of the region
        marks.append(Slot(heredoc[2], heredoc[0], ctx, heredoc[3]))


def _span_line(raw: str, start: int, span: str, cursor: int) -> tuple[int, int, bool]:
    """Line offset of a span inside a block's raw text, the new search cursor, and whether the
    span's source crosses a line break (True when it cannot be found: fail closed)."""
    words = span.split()
    pat = r"\s+".join(re.escape(w) for w in words) if words else re.escape(span)
    m = re.compile(pat).search(raw, cursor)
    if not m:
        return start, cursor, True
    return start + raw[:m.start()].count("\n"), m.end(), "\n" in m.group(0)


def _scan_inline_span(span: str, ln: int, ctx: str, slots: list[Slot], marks: list[Slot],
                      crosses: bool = False, allow: bool = True) -> None:
    found = _blanks(span, one_line=not crosses, allow=allow)
    if found and _INLINE_SHELL_CHARS.search(BLANK.sub("", span)):
        for b in found:
            slots.append(Slot(ln, b, ctx, span.strip()[:200]))
    hm = _HEREDOC.search(span)
    if hm:  # the body is filled outside the span, so the end marker is always reachable
        marks.append(Slot(ln, hm.group(3) or hm.group(4) or hm.group(5), ctx, span.strip()[:200]))


def _scan_inline(tok, slots: list[Slot], marks: list[Slot], allow: bool = True) -> None:
    start = tok.map[0] + 1 if tok.map else 1
    raw, cursor = tok.content, 0
    html_code: list[str] | None = None
    odd: list[str] | None = None  # prose after an unmatched backtick
    for child in tok.children or []:
        if odd is not None and child.type in ("text", "html_inline"):
            odd.append(child.content)
        if html_code is not None:
            if child.type == "html_inline" and _HTML_CODE_CLOSE.fullmatch(child.content.strip()):
                span = "".join(html_code)
                ln, cursor, crosses = _span_line(raw, start, span, cursor)
                _scan_inline_span(span, ln, "html", slots, marks, crosses, allow)
                html_code = None
            elif child.type in ("softbreak", "hardbreak"):
                html_code.append("\n")  # a line break is whitespace for Q204 b
            else:
                html_code.append(child.content)
            continue
        if child.type == "code_inline":
            ln, cursor, crosses = _span_line(raw, start, child.content, cursor)
            _scan_inline_span(child.content, ln, "inline", slots, marks, crosses, allow)
        elif child.type == "html_inline" and _HTML_CODE_OPEN.fullmatch(child.content.strip()):
            html_code = []
        elif child.type == "text" and "`" in child.content and odd is None:
            # CommonMark leaves an unmatched backtick run as literal text; a model may read it
            # as opening code, so blanks after it fail closed (org -11).
            odd = [child.content[child.content.index("`"):]]
    if odd:
        rest = "".join(odd)
        ln, cursor, _ = _span_line(raw, start, rest, cursor)
        for b in [m.group(0) for m in BLANK.finditer(rest)]:
            slots.append(Slot(ln, b, "inline-unmatched", rest.strip()[:200]))
    if html_code:  # an unclosed <code>: the rest of the block is code
        span = "".join(html_code)
        ln, cursor, crosses = _span_line(raw, start, span, cursor)
        _scan_inline_span(span, ln, "html", slots, marks, crosses, allow)


def _code(tok, lines: list[str]) -> list[str]:
    """The code text of one token, as _scan reads it: a fence unless a closed text or markdown
    fence, an indented block, an HTML code block, and every inline span. An inline token holding
    HTML or an unmatched backtick counts whole (fail closed)."""
    if tok.type == "fence":
        label = tok.info.strip().split()[0].lower() if tok.info.strip() else ""
        return [] if label in PROSE_LABELS and _closed(lines, tok) else [tok.content]
    if tok.type == "code_block" or (tok.type == "html_block" and _HTML_CODE_START.search(tok.content)):
        return [tok.content]
    children = tok.children or []
    if any(c.type == "html_inline" or (c.type == "text" and "`" in c.content) for c in children):
        return [tok.content]
    return [c.content for c in children if c.type == "code_inline"]


def _scan(text: str) -> tuple[list[Slot], list[Slot]]:
    slots: list[Slot] = []
    marks: list[Slot] = []
    lines = text.split("\n")
    tokens = _parser().parse(text)
    # Q208 a: one redefinition anywhere in the file's code and no form in it is accepted.
    allow = not any(_REDEFINES.search(FILE_FORM.sub(" ", c)) for t in tokens for c in _code(t, lines))
    for tok in tokens:
        if tok.type == "fence":
            label = tok.info.strip().split()[0].lower() if tok.info.strip() else ""
            if label in PROSE_LABELS and _closed(lines, tok):
                continue  # prose fences may hold blanks, inline spans inside them too
            ctx = f"fence:{label}" if label else "fence"
            _scan_block(tok.content.split("\n"), tok.map[0] + 2, ctx, slots, marks, allow)
        elif tok.type == "code_block":
            _scan_block(tok.content.split("\n"), tok.map[0] + 1, "indented", slots, marks, allow)
        elif tok.type == "html_block" and _HTML_CODE_START.search(tok.content):
            # An opening <pre>/<code> tag is not a blank: only its "<" is blanked, so newlines
            # inside the tag and any blank in its attributes stay where they were.
            body = _HTML_CODE_OPEN.sub(lambda m: " " + m.group(0)[1:], tok.content)
            _scan_block(body.split("\n"), tok.map[0] + 1, "html", slots, marks, allow)
        else:  # inline tokens; every other token type has no children, so this is a no-op
            _scan_inline(tok, slots, marks, allow)
    return slots, marks


def find_shell_slots(text: str) -> list[Slot]:
    """Every blank inside code in a markdown text that is not the exact accepted form
    "$(cat -- <file:NAME>)" (NAME lowercase letters and underscores). Code is every fenced
    block (unless labelled text or markdown and closed), every indented code block, every
    HTML <code> or <pre>, and every inline code span; an inline span outside a fence keeps
    its blanks when, with them removed, it holds no whitespace and none of $ ; | & ( ) ' "
    or a backtick. Blanks are <x>, {x}, {{x}}, [CAPS WORDS] and $ARGUMENTS. Raises
    ImportError without markdown-it-py."""
    return _scan(text)[0]


def find_end_markers(text: str) -> list[Slot]:
    """Every heredoc in code whose body holds a blank, quoted or not, closed or not: a filled
    line equal to the delimiter ends the document early and the shell runs the rest. An
    inline span that opens a heredoc is always listed, since its body is filled outside the
    span. The Slot's placeholder is the delimiter and its line the opener's."""
    return _scan(text)[1]


# ── 4. AppleScript ────────────────────────────────────────────────────────────

def osascript_argv(script_lines: list[str], *values: str) -> list[str]:
    """An osascript argv whose script reads values as `item N of argv`; the values go
    after "--" and never into the script text."""
    argv = ["osascript"]
    for line in ["on run argv", *script_lines, "end run"]:
        argv += ["-e", line]
    return argv + ["--", *values]


# ── 5. Filenames from outside text ────────────────────────────────────────────

def safe_filename(name: str, maxlen: int = 120) -> str:
    """Runs of characters outside [A-Za-z0-9._-] become one "-", edges stripped, cut to
    maxlen; empty becomes "unnamed"."""
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", name or "unnamed").strip("-")
    return name[:maxlen] or "unnamed"


if __name__ == "__main__":
    import sys
    sys.exit(main())
