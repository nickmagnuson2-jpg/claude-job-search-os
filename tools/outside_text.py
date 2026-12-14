#!/usr/bin/env python3
"""outside_text.py -- the one module that cleans outside text and hands it to a command.

**Library, not an entry point.** Outside text is company, person, posting, page, email,
transcript or model text, and the owner's own words when they may hold pasted text.

Two separate jobs, and they must not be confused:

1. **Cleaning text a model will read** (`sanitize_text`, `sanitize_body`, `wrap`): removes
   invisible unicode, redacts known prompt-injection phrases, collapses whitespace,
   truncates, and wraps the result in a delimiter whose own tags are escaped inside the
   text. Moved here from gmail_fetch.py (swarm 121326 S7); gmail_fetch re-exports every
   old name, so its importers work unchanged.

2. **Handing text to a command** (`by_file`, `write_value`): the ONE pass-by-file form.
   The value is written to a file (by a skill with the Write tool, or by Python with
   `write_value`) and the command reads it as `"$(cat <path>)"` inside double quotes,
   the shape launch_swarm.review_command already uses. The text of a command
   substitution inside double quotes is not parsed again by bash or zsh, so `$(`,
   backticks, quotes, newlines and end-marker lines in the file stay data.
   **Shell safety comes from this form, never from the sanitizer**: a cleaned value
   still holds `$(` and backticks.
   Limits: trailing newlines are dropped (fine for names); a NUL byte cannot be passed;
   the value counts against ARG_MAX (1048576 bytes on macOS), so a long body uses the
   tool's own `--*-file` flag where one exists.

3. **The template check** (`find_shell_slots`, `find_end_markers`): every filled value
   (placeholder) inside a shell command in a markdown template that is not in the
   pass-by-file form, and every heredoc whose body a filled value can reach. S9's
   template guard imports these. Reach is not decided here: every slot is flagged.

4. `osascript_argv`: AppleScript with values passed as arguments, never in the script.
5. `safe_filename`: a filename built from outside text (the rule gmail_attachments.safe_name copies).

MECHANISM only (every consumer wants the same answer). Policy redactors (which tokens are
private), markdown pipe-cell escaping (tools/md_table.py) and the hooks' command
tokenizer (tools/shell_tokens.py) stay where they are.

Imports nothing from md_table, hook_runtime or slug, so it is outside
tests/scripts/test_shared_module_package_import.py's list.
"""
from __future__ import annotations

import re
import shlex
import shutil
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
    stdin."""
    p = str(path)
    if p.startswith("-"):
        p = "./" + p
    return f"$(cat -- {shlex.quote(p)})"


def write_value(text: str, path: str | Path) -> Path:
    """Write the exact text (UTF-8, no newline translation) for a command to read by
    by_file. Refuses an empty path and a NUL byte (a command argument cannot hold one)."""
    if not str(path).strip():
        raise ValueError("write_value: empty path")
    if "\x00" in text:
        raise ValueError("write_value: a NUL byte cannot be passed to a command")
    p = Path(path)
    with open(p, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    return p


# ── 3. The template check ─────────────────────────────────────────────────────

@dataclass(frozen=True)
class Slot:
    line: int          # 1-based line in the markdown text
    placeholder: str   # the filled value as written, or the heredoc delimiter
    context: str       # bare | double | single | heredoc-unquoted | heredoc-quoted
    command: str       # the command line, stripped, cut to 200 characters


_FENCE = re.compile(r"^\s*(```+|~~~+)\s*([\w+-]*)")
_SHELL_LANGS = {"bash", "sh", "zsh", "shell", "console", "shell-session"}
_CMD_START = re.compile(
    r"^\s*(?:\$\s+)?(?:[A-Z_]+=\S*\s+)*(?:python3?|bash|zsh|sh|git|gh|cd|ls|grep|rg|cat|echo|"
    r"printf|curl|npx|npm|node|for|while|if|find|sed|awk|mkdir|cp|mv|rm|touch|open|osascript|"
    r"launchctl|codex|claude|jq|head|tail|wc|xargs|sort|diff|test|\[\s|\[\[\s|\(\(|export|source|\.\s|pbcopy|"
    r"PYTHONIOENCODING|uv|pip|pytest|pdftotext|rendercv|tools/|\./|[\w./-]+\.(?:py|sh)\b|"
    # an executable named by an absolute or home path: /usr/bin/grep, ~/.local/bin/x
    r"(?:~|/)[\w.-]*/[\w./-]*\s)"
)
# <word ...> (not a redirect or <<), {x} / {{x}} (not ${...}), [CAPS WORDS], $ARGUMENTS,
# and a quoted bare-caps word used as a value ("TASK").
_PLACEHOLDER = re.compile(
    r"(?<![<$\\])<(?![<\s=&])[A-Za-z][^<>\n]{0,60}?>(?!>)"
    r"|(?<!\$)\{\{?[A-Za-z_][\w .|-]{0,40}?\}?\}"
    r"|\[[A-Z][A-Z0-9_ -]{2,40}\]"
    r"|\$\{?ARGUMENTS\b\}?"
    # A quoted heredoc delimiter (<<'EOF') is not a value.
    r"|(?<!<<['\"])(?<!<<-['\"])(?<!<< ['\"])(?<=[\"'])[A-Z][A-Z0-9_]{2,}(?=[\"'])"
)
_HEREDOC = re.compile(r"<<-?\s*(?:(['\"])([A-Za-z_][\w-]*)\1|\\([A-Za-z_][\w-]*)|([A-Za-z_][\w-]*))")
# A markdown code span: a run of backticks, the text, the same run (CommonMark pairing).
_INLINE = re.compile(r"(?<!`)(`+)(?!`)([^\n]+?)(?<!`)\1(?!`)")
# Prose fences whose inline code spans can still hold a command (an output template).
_PROSE_LANGS = {"markdown", "md", "text", "txt", ""}
# The pass-by-file form: the placeholder is the whole path of "$(cat ...)" opened in double
# quotes, or its leading root (<scratch>/x.txt). A placeholder later in the path
# (/tmp/<path>, output/<company>/q.txt) is a filled value in the command and is flagged. The
# accepted operand must be a path the agent or launcher generates, never outside text.
_PASS_BY_FILE = re.compile(r"\"\$\(cat\s+(?:--\s+)?$")
# The path operand of an existing --*-file flag.
_FILE_FLAG = re.compile(r"--[\w-]*file(?:=|\s+)[\"']?$")
_CTX = {"": "bare", "'": "single", '"': "double"}
# A first word that is not on _CMD_START still starts a command when it is a shell builtin or
# keyword, or an executable on PATH (eval, env sh -c, sudo, lpr), in any case. PATH differs by
# machine, so it only ever adds slots: the machine-independent part is the fixed floor, the
# builtins, the shell prefixes and the quoted-placeholder rule below (org -8 ruling, round 2).
_FIRST_WORD = re.compile(r"^\s*(?:\$\s+)?(?:[A-Z_]+=\S*\s+)*([A-Za-z][\w.+-]*)\s")
# Shell syntax that runs what follows it: a command substitution, a negation, a subshell, a
# backtick substitution, a brace group, in any run. Stripped before the first-word test.
_SHELL_PREFIX = re.compile(r"^(?:\s*(?:\$\(|\{\s|[(!`])\s*)+")
_SHELL_BUILTINS = frozenset({
    "alias", "builtin", "caffeinate", "case", "command", "coproc", "declare", "do", "doas",
    "else", "env", "eval", "exec", "function", "let", "local", "nice", "nohup", "parallel",
    "read", "script", "select", "set", "source", "su", "sudo", "then", "time", "timeout",
    "trap", "typeset", "unset", "until", "watch", "xargs",
})


def _quoted_placeholder(span: str) -> bool:
    """A value placeholder (<x>, {x}, [X], $ARGUMENTS) inside quotes: shell-shaped whatever
    the first word, so it is a command (fail closed). A quoted bare-caps word is not."""
    for m in _PLACEHOLDER.finditer(span):
        if m.group(0)[0] in "<{[$" and _quote_state(span[:m.start()], "") in ("'", '"'):
            return True
    return False


def _is_command(span: str) -> bool:
    if _CMD_START.match(span):  # before the strip, so (( and [[ are seen whole
        return True
    p = _SHELL_PREFIX.match(span)
    if p:
        span = span[p.end():]
    if _CMD_START.match(span) or _quoted_placeholder(span):
        return True
    m = _FIRST_WORD.match(span)
    if not m:
        return False
    word = m.group(1)
    # macOS file systems are usually case-insensitive, so LPR runs lpr: try both spellings.
    return (word.lower() in _SHELL_BUILTINS or shutil.which(word) is not None
            or shutil.which(word.lower()) is not None)


def _quote_state(segment: str, state: str) -> str:
    """Walk segment from quote state ('' / "'" / '"') and return the state at its end."""
    i = 0
    while i < len(segment):
        c = segment[i]
        if state == "'":
            if c == "'":
                state = ""
        elif state == '"':
            if c == "\\":
                i += 1
            elif c == '"':
                state = ""
        else:
            if c == "\\":
                i += 1
            elif c in "'\"":
                state = c
        i += 1
    return state


def _comment_start(line: str, state: str) -> int:
    """Index where an unquoted shell comment starts (a # at a word start), else len."""
    i = 0
    while i < len(line):
        c = line[i]
        if state == "'":
            if c == "'":
                state = ""
        elif state == '"':
            if c == "\\":
                i += 1
            elif c == '"':
                state = ""
        elif c == "\\":
            i += 1
        elif c in "'\"":
            state = c
        elif c == "#" and (i == 0 or line[i - 1] in " \t;&|("):
            return i
        i += 1
    return len(line)


def _scan_lines(lines: list[str], first: int, slots: list[Slot], marks: list[Slot]) -> None:
    state = ""
    heredoc = None  # (delim, quoted, opener_line, opener_command, body_has_placeholder)
    for k, line in enumerate(lines):
        ln = first + k
        if heredoc:
            delim, quoted, opened, cmd, seen = heredoc
            if line.strip() == delim:
                if seen:
                    marks.append(Slot(opened, delim, "heredoc-" + ("quoted" if quoted else "unquoted"), cmd))
                heredoc = None
                continue
            for m in _PLACEHOLDER.finditer(line):
                seen = True
                if not quoted:
                    slots.append(Slot(ln, m.group(0), "heredoc-unquoted", line.strip()[:200]))
            heredoc = (delim, quoted, opened, cmd, seen)
            continue
        pos = 0
        cut = _comment_start(line, state)
        for m in _PLACEHOLDER.finditer(line):
            if m.start() >= cut:
                break  # a shell comment: the shell runs none of it
            state = _quote_state(line[pos:m.start()], state)
            pos = m.start()
            prefix = line[:m.start()]
            if _PASS_BY_FILE.search(prefix) or _FILE_FLAG.search(prefix):
                continue
            slots.append(Slot(ln, m.group(0), _CTX[state], line.strip()[:200]))
        state = _quote_state(line[pos:cut], state)
        hm = _HEREDOC.search(line[:cut])
        if hm:
            delim = hm.group(2) or hm.group(3) or hm.group(4)
            quoted = bool(hm.group(2) or hm.group(3))
            heredoc = (delim, quoted, ln, line.strip()[:200], False)


def _scan_inline(line: str, ln: int, slots: list[Slot], marks: list[Slot]) -> None:
    for m in _INLINE.finditer(line):
        span = m.group(2).strip()
        if len(span) >= 4 and _is_command(span) and (" " in span or _quoted_placeholder(span)):
            _scan_lines([span], ln, slots, marks)
            # An inline command that opens a heredoc: its body is filled outside the span,
            # so the end marker is always reachable.
            hm = _HEREDOC.search(span[:_comment_start(span, "")])
            if hm:
                marks.append(Slot(ln, hm.group(2) or hm.group(3) or hm.group(4),
                                  "heredoc-inline", span[:200]))


def _scan(text: str) -> tuple[list[Slot], list[Slot]]:
    slots: list[Slot] = []
    marks: list[Slot] = []
    lines = text.split("\n")
    i = 0
    while i < len(lines):
        fm = _FENCE.match(lines[i])
        if fm:
            fence, lang = fm.group(1), fm.group(2).lower()
            j = i + 1
            while j < len(lines) and not lines[j].strip().startswith(fence[:3]):
                j += 1
            body = lines[i + 1:j]
            first = next((b for b in body if b.strip()), "")
            if lang in _SHELL_LANGS or (lang == "" and any(_is_command(b) for b in body if b.strip())):
                _scan_lines(body, i + 2, slots, marks)
            elif lang in _PROSE_LANGS:
                for k, bline in enumerate(body):
                    _scan_inline(bline, i + 2 + k, slots, marks)
            i = j + 1
            continue
        _scan_inline(lines[i], i + 1, slots, marks)
        i += 1
    return slots, marks


def find_shell_slots(text: str) -> list[Slot]:
    """Every placeholder in a shell context of a markdown text (shell fences, unlabelled
    fences with a command line, inline commands) that is not in the pass-by-file
    form or the path of a --*-file flag. A span or unlabelled fence is a command when,
    after any leading $( ! ( or backtick, its first word (any case) is a known tool, a
    shell builtin or keyword, or an executable on PATH; or when it holds a placeholder
    inside quotes, whatever the first word (fail closed). An unlabelled fence is a command
    when ANY of its lines is (org -8 ruling, round 2); then every line is scanned. A
    placeholder inside a path is flagged, including one after the root of a "$(cat ...)"
    path. A quoted
    heredoc body is not a slot (see find_end_markers); an unquoted one is."""
    return _scan(text)[0]


def find_end_markers(text: str) -> list[Slot]:
    """Every heredoc in a shell context whose body holds a placeholder, quoted or not: a
    filled line equal to the delimiter ends the document early and the shell runs the
    rest. The Slot's placeholder is the delimiter and its line the opener's."""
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
