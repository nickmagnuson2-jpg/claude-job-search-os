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
   `write_value`) and the command reads it as `"$(cat -- <path>)"` inside double quotes
   (in a template: exactly `"$(cat -- <file:NAME>)"`). The text of a command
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
