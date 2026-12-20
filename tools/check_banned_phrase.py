#!/usr/bin/env python3
"""
check_banned_phrase.py — PreToolUse hook for Write|Edit|MultiEdit (CONTENT hook).

WHAT IT IS
----------
An ENUMERATED-PHRASE gate. It matches the regexes listed in
`tools/mannered-phrases.txt` against the text being written, and blocks on a hit.

It is NOT a mannered-prose detector, and nothing downstream may describe it as
one. Manneredness is a semantic property; no static signature can certify it.
Two prior attempts at semantic-property detectors in this repo
(`name_the_scope`, `guard_must_hard_abort_on_empty_input`) were measured against
real corpora and BOTH failed for exactly this reason. A clean exit here means no
LISTED phrase was found. It never means the prose is good.

WHAT IT CARRIES
---------------
Two rule families, distinguished by the table's `scope` column:

  scope=all       The load/bearing ban (2026-05-25). Nick: "I don't want that
                  anywhere in your vocabulary." Its documented reach is "anywhere
                  in output to Nick -- prep docs, chat responses, memory writes,
                  agent prompts, anywhere," so it is NOT narrowed by the
                  path exemptions added for the mannered-prose rows.

  scope=authored  Mannered prose (2026-09-03). Nick's definition: metaphor and
                  flourish substituted for direct statement. These rows stand
                  down on verbatim trees (transcripts, other people's email),
                  Nick's dated reflections, the append-only interaction logs, and
                  his own identity/decision files -- see AUTHORED_EXEMPT.

The per-row scope exists because a single shared exemption list would have
silently shrunk the older rule while generalizing it. Cross-model review,
2026-09-03, F1.

A third source, the USER'S OWN LIST (E4, owner ruling 2026-11-29):
`data/user-phrases.txt`, gitignored, written only by `tools/user_phrases_write.py`
when a correction recurs. Its rows add to the shipped table; with no file the hook
behaves exactly as before. `load_user_table()` is the one loader, and
check_draft_voice.py imports it, so a user's correction blocks in both hooks.
A hand Write/Edit of the list is refused (the writer validates every row).

WHY IT EXISTS AT ALL
--------------------
The load/bearing rule was marked "promoted" and the promotion did not hold. Its
`promoted:` field read PARTIAL: check_draft_voice.py gated ONE surface
(tools/.pending-draft.txt), while the rule claimed seven. On 2026-08-20 Claude
used the phrase 6x across 3 authored files plus repeatedly in chat, with that
flag reading yes. This hook is the matcher the reopen gate asked for.

It then sat UNWIRED in `.claude/settings.json` from its own build until
2026-09-03, so for that entire period it judged nothing at all. That is the
defect it now also serves as a reminder of: a written hook is not a wired one.

WHAT IT MEASURES (a property, not a presence)
---------------------------------------------
A fact about the bytes being written: does a listed phrase appear on a line that
is not itself documenting the ban? Measured at build time: the load/bearing
compound appeared 580 times across tracked+untracked `.md` files.

HOOK TYPE: content hook. Per tools/HOOK_AUTHORING.md, a content hook's
false-positive surface is PATH SCOPE, not command position. Exemptions:

  1. PATH, universal (EXEMPT_PATH) — `fixtures/` dirs, `test_*` files, and the
     rule's own artifacts including the table itself. A fixture must be allowed
     to carry the bad pattern on purpose or the suite becomes unrunnable.
  2. PATH, scope=authored only (AUTHORED_EXEMPT) — the verbatim and Nick-authored
     trees named above.
  3. CONTENT — a write that is *about* the ban must be able to name the phrase.
     File-level: content mentioning the rule slug, this checker, or the table
     passes wholesale. Line-level: a line carrying a ban marker passes.

The line-level hatch is trivial to satisfy in good faith and therefore trivial to
abuse; that is the accepted cost of not blocking the rule's own documentation. It
guards against reflexive use, which is the failure mode actually observed.

KNOWN FALSE NEGATIVES — do not mistake a clean exit for coverage
----------------------------------------------------------------
  * Chat output is not gated. No PreToolUse surface exists for it, and it is the
    largest surface this rule applies to.
  * Content written through Bash is not gated: heredocs, `>` redirects, and every
    `tools/*.py` writer. Most writes to `data/` go through Bash helpers.
  * `new_contents()` sees only the ADDED text, so an Edit whose `new_string`
    completes a phrase together with unchanged surrounding text is missed
    (`load-` already present, `bearing` added). Pre-existing; cross-model review
    2026-09-03, F8. Fixing it requires reconstructing the prospective result.
  * Only TEXT_SUFFIXES are judged. A `.py` or `.json` file is not.

Exit codes:
  0 — clean, unparseable payload, non-text target, no content, or exempt
  2 — banned phrase in new content, OR the table could not be loaded

Origin: the morning of a case interview. Nick, reading his own prep docs, found the
phrase ~35 times across active files. 2nd fire 2026-08-20. Generalized to a table
and wired 2026-09-03.
"""
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hook_runtime import read_payload  # noqa: E402
import vault_paths  # noqa: E402

class TableError(Exception):
    """The denylist could not be loaded. Always a BLOCK, never a pass."""


# The shipped table. Not overridable from the payload: a hook whose policy file
# can be redirected by its own input is not a gate.
TABLE_PATH = Path(__file__).resolve().parent / "mannered-phrases.txt"

# The repository this hook ships in. Every path the hook anchors to (the user's
# phrase list, the user's voice reference) is resolved from here, never from the
# payload and never from a path suffix.
REPO_ROOT = Path(__file__).resolve().parent.parent

# THE OWNER'S PRIVATE TABLE (owner ruling 2026-11-29, 20:07/20:12: a user's rules come
# from that user's own corpus, never from the owner's). The shipped table above holds
# only rows every user should have, and ships with none; the rows the owner wrote for
# the owner's own prose live in data/mannered-phrases.txt in his main checkout (gitignored),
# same grammar and same loader as the shipped table. He edits it by hand, as he edited
# the shipped one (EXEMPT_PATH's mannered-phrases\.txt$ covers it). No file: no rows.
#
# THE USER'S OWN PHRASE LIST (E4, owner ruling 2026-11-29). A correction a user
# makes twice becomes a row here, written only by tools/user_phrases_write.py. It is
# gitignored with the rest of data/, so each clone carries its own user's list. Same three columns as
# the shipped table, but each pattern is a COMPLETE regex: the writer adds word
# boundaries only where the phrase starts or ends with a word character, so a row
# for punctuation (a dash, a semicolon) still matches. No file means no user rows,
# so a clone without a list behaves exactly as before.
#
# data/ and framework/voice-reference.md are gitignored, so they exist only in the MAIN
# checkout; a linked worktree has neither. The writer writes the main checkout's copy, so
# the hook reads it there too, or in a worktree session every row would pass silently
# (Fable 1.F3, run 1 on user-loop-1129; the same shape as check_sealed_read._root).
DATA_ROOT = vault_paths.main_checkout(REPO_ROOT)
PRIVATE_TABLE_PATH = DATA_ROOT / "data" / "mannered-phrases.txt"
USER_TABLE_PATH = DATA_ROOT / "data" / "user-phrases.txt"
USER_TABLE_TARGET = re.compile(r"(?:^|/)data/user-phrases\.txt$", re.IGNORECASE)
USER_TABLE_WRITER = "tools/user_phrases_write.py"

# A line that is documenting the ban may name the phrase.
BAN_MARKER = re.compile(
    r"\b(?:ban|bans|banned|banning|forbidden|prohibit(?:ed)?|"
    r"never\s+use|do\s+not\s+use|don'?t\s+use|avoid\s+the\s+phrase|"
    r"llm[\s-]tell|llm\s+term|replacement\s+table)\b",
    re.IGNORECASE,
)

# A file that names the rule or this checker anywhere is ban documentation.
FILE_MARKER = re.compile(
    r"feedback_no_load_bearing_vocabulary|check_banned_phrase|check_draft_voice"
    r"|mannered-phrases",
    re.IGNORECASE,
)

# Surfaces Nick reads as prose. Code files are judged by other gates; a .py
# docstring naming a phrase is almost always a checker, not prose to Nick.
TEXT_SUFFIXES = (".md", ".markdown", ".mdx", ".txt")

# Universal exemptions — apply to EVERY scope, including "all".
# Fixtures and tests must be allowed to carry the bad pattern on purpose, or the
# suite becomes unrunnable. The rule's own artifacts must be writable.
EXEMPT_PATH = re.compile(
    r"(?:^|/)(?:fixtures?|__pycache__)/"
    r"|(?:^|/)test_[^/]*$"
    r"|feedback_no_load_bearing_vocabulary\.md$"
    r"|HOOK_AUTHORING\.md$"
    r"|mannered-phrases\.txt$",
    re.IGNORECASE,
)

# Exemptions that apply ONLY to scope "authored" — the mannered-prose rows.
#
# These are trees whose prose is NOT Claude's: verbatim transcripts, other
# people's email, Nick's own dated reflections and identity files, and the
# append-only interaction logs that quote correspondence in full.
#
# Deliberately NOT exempt, because they are Claude-authored synthesis living
# inside otherwise-personal trees: coaching/progress/, data/people/,
# data/company-notes/, and the underscore-prefixed files in data/reflections/
# (_longitudinal.md carries `voice: cloud-generated`). Exempting those whole
# trees would let mannered prose land in a debrief or dossier and be copied
# into a gated artifact later. Origin: cross-model review 2026-09-03, F3.
#
# The five identity/decision files (profile, goals, professional-identity,
# decisions, accomplishments) are exempt because they are NICK'S OWN WRITING.
# That started as Claude's judgment call and was CONFIRMED BY NICK 2026-09-03.
# Do not re-litigate it; changing it needs him, not a reading of this comment.
# `captures/` is a VERBATIM tree, the same class as data/voice-corpus and
# data/source-emails: it holds other people's frozen words -- call transcripts,
# meeting summaries, text threads -- which Claude did not author and must never
# edit. Added 2026-09-03 on Nick's explicit approval, when freezing a third
# party's ChatGPT-written call summary into a new sibling private repo was
# blocked on a phrase inside that person's own text. Paraphrasing to satisfy the
# gate would have corrupted the capture, which is the one thing a verbatim tree
# exists to prevent. Verified at add time: no `captures/` directory existed in
# job-search or personal, so this widened nothing already on disk. Matched
# anywhere in the path, deliberately -- the tree lives in a sibling repo, not
# under data/.
AUTHORED_EXEMPT = re.compile(
    r"(?:^|/)captures/"
    r"|(?:^|/)data/(?:voice-corpus|source-emails)/"
    r"|(?:^|/)data/reflections/\d[^/]*$"
    r"|(?:^|/)data/(?:networking|job-pipeline|inbox)\.md$"
    r"|(?:^|/)data/(?:profile|goals|professional-identity"
    r"|decisions|accomplishments)\.md$",
    re.IGNORECASE,
)

VALID_SCOPES = ("all", "authored")


def load_table(table_path: Path, *, optional: bool = False, allow_empty: bool = False,
               word_bound: bool = True) -> list[tuple[re.Pattern, str, str]]:
    """Parse the denylist. Raises TableError on anything that is not a usable table.

    Fails closed by construction: every caller treats TableError as a BLOCK. A
    gate that passes when its own policy file is missing is not a gate.

    optional=True is the user's own list: a missing file or a file with no rows is
    an empty list, not an error, because a user who has corrected nothing yet has
    nothing to enforce. A file that exists and is malformed still raises.
    allow_empty=True is the shipped table: the file must exist and parse, but it may
    hold no rows (it ships with none). A missing shipped table still raises.
    word_bound=False compiles each pattern as written (the user list's rows carry
    their own boundaries); the shipped table keeps the loader-added \\b on both ends.
    """
    try:
        raw = table_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        if optional:
            return []
        raise TableError(f"denylist not found: {table_path}")
    except IsADirectoryError:
        raise TableError(f"denylist is a directory, not a file: {table_path}")
    except PermissionError:
        raise TableError(f"denylist not readable: {table_path}")
    except UnicodeDecodeError:
        raise TableError(f"denylist is not valid UTF-8: {table_path}")
    except OSError as exc:
        raise TableError(f"denylist could not be read ({exc.__class__.__name__}): {table_path}")
    return parse_rows(raw, str(table_path), optional=optional or allow_empty,
                      word_bound=word_bound)


def parse_rows(raw: str, source: str, *, optional: bool = False, first_line: int = 1,
               word_bound: bool = True) -> list[tuple[re.Pattern, str, str]]:
    """The table grammar, one definition: `pattern<TAB>scope<TAB>replacement` per row.

    Blank lines and `#` comments are skipped. `source` and `first_line` only label
    errors, so a table embedded in another file (check_draft_voice.py's Voice Gate
    section) reports the line the user sees.
    """
    table_path = source
    rows: list[tuple[re.Pattern, str, str]] = []
    for lineno, line in enumerate(raw.splitlines(), start=first_line):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) != 3:
            raise TableError(
                f"{table_path} line {lineno}: expected 3 tab-separated fields, got {len(parts)}"
            )
        pattern, scope, replacement = (part.strip() for part in parts)
        if not pattern:
            raise TableError(f"{table_path} line {lineno}: empty pattern")
        if scope not in VALID_SCOPES:
            raise TableError(
                f"{table_path} line {lineno}: scope must be one of {VALID_SCOPES}, got {scope!r}"
            )
        if not replacement:
            raise TableError(f"{table_path} line {lineno}: empty replacement")
        try:
            compiled = re.compile(rf"\b{pattern}\b" if word_bound else pattern, re.IGNORECASE)
        except re.error as exc:
            raise TableError(f"{table_path} line {lineno}: invalid regex ({exc})")
        if compiled.search(""):
            raise TableError(f"{table_path} line {lineno}: pattern matches empty text")
        rows.append((compiled, scope, replacement))

    if not rows and not optional:
        raise TableError(f"{table_path}: no usable rows")
    return rows


def load_private_table(path: "Path | None" = None) -> list[tuple[re.Pattern, str, str]]:
    """The owner's private table: the shipped grammar (loader-added \\b), optional.

    Missing or row-free file: []. Malformed file: TableError, a BLOCK.
    """
    return load_table(PRIVATE_TABLE_PATH if path is None else path, optional=True)


def load_user_table(path: "Path | None" = None) -> list[tuple[re.Pattern, str, str]]:
    """The user's own phrase list: the ONE loader, imported by check_draft_voice.py.

    Missing or row-free file: []. Malformed file: TableError, which both hooks treat
    as a BLOCK that names tools/user_phrases_write.py.
    """
    return load_table(USER_TABLE_PATH if path is None else path,
                      optional=True, word_bound=False)


def scope_covers(scope: str, path: str) -> bool:
    """Does a row with this scope judge this path?

    "all" reaches everywhere the universal exemptions allow. "authored" additionally
    stands down on the verbatim and Nick-authored trees.
    """
    if scope == "authored":
        return not AUTHORED_EXEMPT.search(path)
    return True


def new_contents(tool_name: str, tool_input: dict) -> list[str]:
    """Only the text being ADDED, one string per separate piece of new text.

    Edit sends old_string/new_string; blocking on old_string would make an
    existing violation impossible to edit away. Each MultiEdit new_string is its own
    piece and is judged on its own: joined, an edit that opens an Exemplars section
    would exempt the edits after it, which land elsewhere in the file (Fable 1.F3).
    """
    if tool_name == "Write":
        return [tool_input.get("content", "") or ""]
    if tool_name == "Edit":
        return [tool_input.get("new_string", "") or ""]
    if tool_name == "MultiEdit":
        edits = tool_input.get("edits", []) or []
        return [(e or {}).get("new_string", "") or "" for e in edits]
    return []


# The user's own words, copied verbatim (Nick, 2026-11-28, NEEDS-NICK N26 addendum:
# "exempt the user's own words"). /setup-voice pastes a new user's real sent emails into
# the Exemplars section of framework/voice-reference.md. A banned phrase there is the
# user's, not the writer's, so no row judges it, scope=all included; rewording it would
# corrupt the exemplar. Only that section of that file stands down: its ### headings, the
# Voice Rules section and every other file are judged as before. Judged on the text being
# written, so a Write of the whole file is exempt there and an Edit fragment without the
# section heading is not.
#
# Only the user's OWN voice reference, at <repo root>/framework/voice-reference.md, is
# exempt. A path that merely ends in framework/voice-reference.md (the public template
# examples/framework/voice-reference.md, a copy under output/) is model prose and is
# judged (Fable 1.F1, 1.F5).
VOICE_REFERENCE_REL = "framework/voice-reference.md"
EXEMPLARS_HEADING = re.compile(r"^ {0,3}##[ \t]+Exemplars\b", re.IGNORECASE)
# Markdown structure the section scan must read the way a renderer does (Fable 1.F2,
# 1.F4): a level-1 or level-2 ATX heading (space- or tab-separated, or bare) or a setext
# underline closes the section; a heading of any level is judged; a fence opens a
# block in which nothing is a heading.
SECTION_CLOSER = re.compile(r"^ {0,3}#{1,2}(?:[ \t]|$)")
ANY_HEADING = re.compile(r"^ {0,3}#{1,6}(?:[ \t]|$)")
# A setext underline that may close the section: 3 or more '=' or '-'. A two-dash '-- '
# is the plain-text signature delimiter in pasted mail, never a heading here (Fable 1.F5).
SETEXT_UNDERLINE = re.compile(r"^ {0,3}(?:={3,}|-{3,})[ \t]*$")
QUOTE_LINE = re.compile(r"^ {0,3}>")
FENCE_OPEN = re.compile(r"^ {0,3}(`{3,}|~{3,})")


def is_repo_voice_reference(path: str) -> bool:
    """True only for the voice reference at this repository's root (or, from a linked
    worktree, at the main checkout's root, where the gitignored file actually lives)."""
    p = Path(path)
    if p.is_absolute():
        resolved = str(p.resolve()).lower()
        return any(resolved == str((root / VOICE_REFERENCE_REL).resolve()).lower()
                   for root in (REPO_ROOT, DATA_ROOT))
    return os.path.normpath(path).replace(os.sep, "/").lower() == VOICE_REFERENCE_REL


def _is_setext_heading_text(lines: list[str], i: int) -> bool:
    """Is 1-based line i-1 the text of a setext heading underlined by line i?

    Only a one-line paragraph that is not a quote line: the line above it is blank, a
    heading, or the start of the file. A rule under the last line of a pasted email (a
    multi-line paragraph, or a '> ' quote) is the email's own separator, not a heading,
    and must not end the exemption for every exemplar after it (Fable 1.F5).
    """
    text = lines[i - 2]
    if not text.strip() or QUOTE_LINE.match(text):
        return False
    above = lines[i - 3] if i >= 3 else ""
    return not above.strip() or bool(ANY_HEADING.match(above))


def _closes_fence(line: str, fence: str) -> bool:
    stripped = line.strip(" \t")
    return (len(line) - len(line.lstrip(" ")) <= 3
            and len(stripped) >= len(fence)
            and set(stripped) == {fence[0]})


def verbatim_exemplar_lines(content: str) -> set[int]:
    """1-based line numbers inside the '## Exemplars' section, excluding its headings."""
    lines = content.splitlines()
    exempt: set[int] = set()
    inside, fence = False, None
    for i, line in enumerate(lines, start=1):
        opener = FENCE_OPEN.match(line)
        if fence is not None:
            if _closes_fence(line, fence):
                fence = None
            verbatim = inside
        elif opener:
            fence = opener.group(1)
            verbatim = inside
        elif SECTION_CLOSER.match(line):
            inside = bool(EXEMPLARS_HEADING.match(line))
            verbatim = False
        elif ANY_HEADING.match(line):
            verbatim = False
        elif (inside and SETEXT_UNDERLINE.match(line) and (i - 1) in exempt
              and _is_setext_heading_text(lines, i)):
            # The line above is a setext heading's text: it closes the section and is judged.
            inside = False
            exempt.discard(i - 1)
            verbatim = False
        else:
            verbatim = inside
        if verbatim:
            exempt.add(i)
    return exempt


def violations(path: str, content: str,
               table: list[tuple[re.Pattern, str, str]]) -> list[tuple[int, str, str]]:
    """Return (line_no, matched_text, replacement) per blocking hit. Empty = clean."""
    if not path or not content:
        return []
    if not path.lower().endswith(TEXT_SUFFIXES):
        return []
    if EXEMPT_PATH.search(path):
        return []
    if FILE_MARKER.search(content):
        return []

    rows = [row for row in table if scope_covers(row[1], path)]
    if not rows:
        return []

    verbatim = verbatim_exemplar_lines(content) if is_repo_voice_reference(path) else set()
    hits: list[tuple[int, str, str]] = []
    for i, line in enumerate(content.splitlines(), start=1):
        if BAN_MARKER.search(line) or i in verbatim:
            continue
        for pattern, _scope, replacement in rows:
            m = pattern.search(line)
            if m:
                hits.append((i, m.group(0), replacement))
                break
    return hits


def main() -> None:
    p = read_payload()
    if not p.ok:
        sys.exit(0)

    tool_name = p.tool_name
    tool_input = p.tool_input

    path = tool_input.get("file_path", "") or tool_input.get("notebook_path", "") or ""

    # The user's phrase list has one writer. A hand edit could add a row the loader
    # rejects (which then blocks every write) or drop a correction the user made, so
    # every Write/Edit/MultiEdit of it is refused, deletions included.
    if (tool_name in ("Write", "Edit", "MultiEdit") and USER_TABLE_TARGET.search(path)
            and not EXEMPT_PATH.search(path)):
        print(
            f"BLOCKED (your phrase list has one writer): {path}\n"
            "\n"
            "This file holds the phrases you have corrected twice. Add a row with:\n"
            f"  PYTHONIOENCODING=utf-8 python3 {USER_TABLE_WRITER} add "
            "--phrase \"$(cat -- <file:phrase>)\" --replacement \"$(cat -- <file:replacement>)\"\n"
            "  (Each <file:NAME> is a path: write the text to a file, then use the path outside_text.py value-path prints for it.)\n"
            f"Run `python3 {USER_TABLE_WRITER} --help` to list or remove rows.\n",
            file=sys.stderr,
        )
        sys.exit(2)

    contents = [c for c in new_contents(tool_name, tool_input) if c]

    # Nothing to judge: do not pay the table-load cost, and do not turn an
    # unrelated tool call into a policy-file error.
    if not path or not contents:
        sys.exit(0)

    # The table is loaded AFTER we know there is content to judge, and any
    # failure to load it BLOCKS. Exit 2 deliberately: an uncaught exception
    # would exit 1, which is not the documented blocking verdict.
    try:
        table = load_table(TABLE_PATH, allow_empty=True) + load_private_table()
    except TableError as exc:
        print(
            f"BLOCKED (denylist unreadable): {exc}\n"
            "\n"
            "This hook fails closed. It cannot judge the write without its table,\n"
            "and passing an unjudged write would make the gate decorative.\n"
            "Fix the table, then retry.\n",
            file=sys.stderr,
        )
        sys.exit(2)

    try:
        table = table + load_user_table()
    except TableError as exc:
        print(
            f"BLOCKED (your phrase list is unreadable): {exc}\n"
            "\n"
            "The hook cannot judge the write without it. The list is written only by\n"
            f"{USER_TABLE_WRITER}; run `python3 {USER_TABLE_WRITER} check` to see the\n"
            "bad line, then fix it with the writer.\n",
            file=sys.stderr,
        )
        sys.exit(2)

    hits = [hit for piece in contents for hit in violations(str(path), piece, table)]
    if not hits:
        sys.exit(0)

    lines = "\n".join(
        f"  line {n}: {txt!r} -> {rep}" for n, txt, rep in hits[:10]
    )
    more = "" if len(hits) <= 10 else f"\n  ... and {len(hits) - 10} more\n"
    print(
        f"BLOCKED (banned phrase): {len(hits)} occurrence(s) in {path}\n"
        f"{lines}{more}\n"
        "\n"
        "Rewrite using the literal phrase on the right. Do not reword around the\n"
        "pattern -- a synonym for the same figure is the same defect.\n"
        "\n"
        "Mannered prose: metaphor and flourish substituted for direct\n"
        "statement. The phrases exist to display the writer, not to convey\n"
        "the idea. They are also imprecise, because a metaphor drags in\n"
        "connotations the writer did not choose. When a literal phrase is\n"
        "available, use it.\n"
        "\n"
        "SCOPE OF THIS CHECK: it matches the enumerated phrases in\n"
        f"{TABLE_PATH.name} and data/{PRIVATE_TABLE_PATH.name} and nothing else. It is NOT a mannered-prose\n"
        "detector; manneredness is a semantic property no regex can certify.\n"
        "A clean exit means no LISTED phrase was found, never that the prose is good.\n"
        "\n"
        "Tables: tools/mannered-phrases.txt (rows for every user) and\n"
        "data/mannered-phrases.txt (your private rows; edit there, not here); your own\n"
        f"corrections: data/user-phrases.txt (add with {USER_TABLE_WRITER})\n"
        "Reference: memory/feedback_no_load_bearing_vocabulary.md\n",
        file=sys.stderr,
    )
    sys.exit(2)


if __name__ == "__main__":
    main()
