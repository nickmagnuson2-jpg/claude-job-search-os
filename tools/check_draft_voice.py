#!/usr/bin/env python3
"""
check_draft_voice.py — PreToolUse hook for Claude Code.

Content-gate that scans tools/.pending-draft.txt for known voice anti-patterns
before open_draft.py opens the draft in Gmail compose.

Failure modes caught (drawn from memory/lessons.md Section 2 + framework/voice-reference.md):
  - Filler adverbs: "genuinely", "truly", "honestly", "structurally" (Claude tells)
  - Em dashes (—)
  - Semicolons (;)
  - "Just wanted to" / "circling back" / "just checking in"
  - Stacked "really" (>1 in single email body)
  - "load-bearing" (banned LLM-tell metaphor)
  - "if you have a sec/minute" performative-casual scaffold
  - Meta-narration labels ("Quick reframe", "To summarize", "Here's where I'm headed")
  - "not as X, but as Y" rhetorical contrast (drop the contrast; name the artifact)

Those are the OWNER'S rules, kept in PATTERNS below only as the source of his private
Voice Gate rows (owner_gate_text) and for tools/setup_voice.py and
tools/check_doc_precedence.py, which read them. The hook never applies them: every user,
the owner included, is judged by rules built from that user's own writing (owner ruling
2026-11-29, 20:07/20:12). Those are the rows of the `## Voice Gate` section of the
user's framework/voice-reference.md (load_voice_gate) plus the user's own phrase list,
data/user-phrases.txt, read through check_banned_phrase.load_user_table (one loader for
both hooks). No Voice Gate: only the phrase list.

Cleanly-detectable voice anti-patterns only. Semantic ones (coined hyphenated
compounds, speculative framing of the recipient's work, temporal jump-cuts,
dev-jargon lists to non-technical recipients) can't be regex'd without false
positives, so they stay behavioral in framework/voice-reference.md, which the
drafting skills load at draft time.

Triggered by .claude/settings.json PreToolUse hook matching Bash calls to open_draft.py.

Exit codes:
  0 — clean, no violations
  2 — violations found, blocks the tool call (Claude Code convention for PreToolUse)
  0 — file not found or other error (fail-open, never block on infrastructure issues)

Provenance gate: job-search emails must be drafted via /draft-email, /cold-outreach,
or /follow-up (proven by a fresh .pending-draft.source marker). Personal recipients
listed in .personal-recipients.txt are EXEMPT from this gate — personal correspondence
has no drafting skill. Voice/content checks still run for them. A draft mixing a
personal contact with a job-search recipient stays gated (must be entirely personal).

Override: set DRAFT_OVERRIDE=1 in environment to bypass (for rare legitimate cases).
Note: DRAFT_OVERRIDE only works when the hook process inherits it (e.g. exported in
the harness env), not from an inline prefix on the blocked Bash command.

Usage:
  python3 tools/check_draft_voice.py        # scans .pending-draft.txt
  DRAFT_OVERRIDE=1 python3 tools/check_draft_voice.py  # bypass
"""
import json
import os
import re
import shlex
import sys
from pathlib import Path

# Shared literal-context stripping (quoted spans + heredoc bodies). Single source
# of truth — never re-implement per hook (that drift caused the command-position
# family's repeat fires). See tools/HOOK_AUTHORING.md.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hook_command_lint import _strip_heredoc_bodies, strip_literals  # noqa: E402
from hook_runtime import read_payload  # noqa: E402
# The user's phrase list and the table grammar have ONE definition, in the banned-
# phrase hook. Imported, never copied (CLAUDE.md enforcement tier: a dependency).
from check_banned_phrase import TableError, load_user_table, parse_rows  # noqa: E402
from check_banned_phrase import DATA_ROOT  # noqa: E402

# WHOSE RULES JUDGE THE DRAFT (D8; owner ruling 2026-11-29, 20:07/20:12). The user's
# own: the fenced table rows of the `## Voice Gate` section of <repo root>/
# framework/voice-reference.md (the same grammar as tools/mannered-phrases.txt, each
# pattern a complete regex), plus the user's phrase list (data/user-phrases.txt).
# There is NO fallback to another user's rules: without a Voice Gate section only the
# phrase list applies. The owner keeps his rules by holding them in his own Voice Gate
# (owner_gate_text renders PATTERNS as those rows).
# The voice reference is gitignored, so it lives in the main checkout; DATA_ROOT is the
# banned-phrase hook's resolution of that (a linked worktree has no copy; Fable 1.F3).
VOICE_REFERENCE = DATA_ROOT / "framework" / "voice-reference.md"
# A suffix after the words is allowed ("## Voice Gate (my rows)"), as for the Exemplars
# heading; "## Voice Gateway" is a different heading (Fable 1.F6).
VOICE_GATE_HEADING = re.compile(r"^ {0,3}##[ \t]+Voice Gate\b", re.IGNORECASE)
_SECTION_CLOSER = re.compile(r"^ {0,3}#{1,2}(?:[ \t]|$)")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
# The weekend/holiday pleasantry check (check_draft_pleasantry.py) runs only for a user
# whose own voice reference opts in with this line in its Voice Gate section, outside
# a fence. /setup-voice writes it when the user's sent mail shows the warm line.
PLEASANTRY_OPT_IN = re.compile(r"^ {0,3}pleasantry-check:[ \t]*on[ \t]*$", re.IGNORECASE)


def _scan_voice_gate(lines: list, label: str, *, parse: bool) -> tuple:
    """(rows, found, pleasantry_on) for the `## Voice Gate` section of `lines`.

    Rows sit inside fenced blocks in the section; text outside a fence is explanation,
    except the pleasantry opt-in line. parse=False skips row parsing (no TableError).

    A stray fence can hide the section: opened above `## Voice Gate` and never closed, or
    (the common shape) a stray ``` that the gate's own ``` row block "closes", after
    which the gate's closer opens a fence that runs to end of file. Either way the file
    ends inside an open fence after a Voice Gate heading was seen inside a fence. With
    parse=True that raises TableError (a BLOCK with a message), never a silent "no
    rules" (Fable r1b.F2, r2.F1). The flag that records the hidden heading is never
    reset, which is what catches the second shape. A heading inside a fence in a file
    that ends with every fence closed is text, not a heading, as before.
    """
    rows, inside, found, fence, opt_in = [], False, False, None, False
    opened_at, hidden_gate = 0, 0
    for i, line in enumerate(lines, start=1):
        opener = _FENCE.match(line)
        if fence is not None:
            stripped = line.strip()
            if stripped and set(stripped) == {fence[0]} and len(stripped) >= len(fence):
                fence = None
            elif inside and parse:
                rows.extend(parse_rows(line, label, optional=True,
                                       first_line=i, word_bound=False))
            elif not hidden_gate and VOICE_GATE_HEADING.match(line):
                hidden_gate = i
        elif opener:
            fence, opened_at = opener.group(1), i
        elif _SECTION_CLOSER.match(line):
            inside = bool(VOICE_GATE_HEADING.match(line))
            found = found or inside
        elif inside and PLEASANTRY_OPT_IN.match(line):
            opt_in = True
    if parse and fence is not None and hidden_gate:
        raise TableError(f"{label}: the file ends inside a code fence (last opened at line "
                         f"{opened_at}) and the '## Voice Gate' heading at line {hidden_gate} "
                         "sits inside a fence, so the section is hidden; close the stray fence "
                         "above it")
    return rows, found, opt_in


def load_voice_gate(path: "Path | None" = None) -> "list | None":
    """The user's own gate rows, or None when the voice reference has no Voice Gate.

    None and [] judge alike (only the phrase list applies); None is kept so a caller
    can tell "no section" from "a section with no rows". An unreadable file or a
    malformed row raises TableError, which main() turns into a BLOCK.
    """
    path = VOICE_REFERENCE if path is None else path
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as exc:
        raise TableError(f"voice reference could not be read ({exc.__class__.__name__}): {path}")
    rows, found, _opt_in = _scan_voice_gate(lines, f"{path} (Voice Gate)", parse=True)
    return rows if found else None


def pleasantry_opted_in(path: "Path | None" = None) -> bool:
    """True only when the user's Voice Gate section carries `pleasantry-check: on`.

    No file, an unreadable file, no section or no line: False (the check does not run).
    """
    path = VOICE_REFERENCE if path is None else path
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return False
    return _scan_voice_gate(lines, str(path), parse=False)[2]

# open_draft.py is always run as a script argument to a python interpreter
# (PYTHONIOENCODING=utf-8 python3 tools/open_draft.py). Match THAT shape, not a
# bare substring — so the token inside a grep pattern, commit message, or JSON
# payload string is not a false trigger. The [^|;&\n]* keeps python and the
# script on the same command segment (a separate `grep open_draft.py` won't pair
# with an earlier `python`). Run on strip_literals(command), not the raw string.
OPEN_DRAFT_INVOKE = re.compile(r"\bpython[0-9.]*\b[^|;&\n]*\bopen_draft\.py\b")


def read_hook_command() -> "str | None":
    """Read hook stdin (Claude Code PreToolUse JSON) once and return the Bash
    command, or None if stdin is unreadable (caller should fail conservative)."""
    p = read_payload()
    if not p.ok:
        return None
    data = p.data
    tool_input = data.get("tool_input", {}) or {}
    return tool_input.get("command", "") or ""


def is_open_draft_invocation(command: "str | None") -> bool:
    """
    Check whether this Bash call is invoking open_draft.py. The Bash matcher in
    settings.json fires for every Bash tool use; we only care about
    open_draft.py calls.

    Returns True if the command actually invokes open_draft.py (python interpreter
    + the script, after stripping quoted/heredoc literals), or if command is None
    (fail-safe: when we can't tell, run the check to be conservative). A bare
    mention of the token (grep pattern, commit message, JSON payload) is NOT an
    invocation and must not trigger the gate.
    """
    if command is None:
        return True
    if OPEN_DRAFT_INVOKE.search(strip_literals(command)):
        return True
    return _invokes_via_argv(command)


_PYTHON = re.compile(r"^python[0-9.]*$")
_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_SEPARATORS = {";", "&&", "||", "|", "&", "(", ")"}
_OPTS_WITH_ARG = {"-X", "-W", "-Q"}


def _invokes_via_argv(command: str) -> bool:
    """Parse each command segment the way the shell does and ask what Python RUNS.

    strip_literals blanks every quoted span, so `python3 'tools/open_draft.py'`,
    `python3 "tools/open_draft.py"` and `python3 -m tools.open_draft` all ran the script
    with no voice or provenance check (cross-model 110.F3, P0; reproduced 2026-09-23).
    Heredoc bodies are removed first (they are literal text); then each line is split
    with shlex, which keeps a quoted path as ONE argument, so the script argument is
    found whether or not it is quoted. A mention inside a commit message or a grep
    pattern is an argument to git or grep, never a Python script argument.
    """
    try:
        text = _strip_heredoc_bodies(command)
    except Exception:
        text = command
    for line in text.split("\n"):
        try:
            lex = shlex.shlex(line, posix=True, punctuation_chars=True)
            lex.whitespace_split = True
            tokens = list(lex)
        except ValueError:
            continue                       # unbalanced quotes: the regex pass stands
        segment: list = []
        for tok in tokens + [";"]:
            if tok in _SEPARATORS:
                if _segment_runs_open_draft(segment):
                    return True
                segment = []
            else:
                segment.append(tok)
    return False


def _segment_runs_open_draft(argv: list) -> bool:
    i = 0
    while i < len(argv) and (_ASSIGN.match(argv[i]) or argv[i] == "env"):
        i += 1
    if i >= len(argv) or not _PYTHON.match(os.path.basename(argv[i])):
        return False
    i += 1
    while i < len(argv):
        a = argv[i]
        if a.startswith("-m"):
            mod = a[2:] or (argv[i + 1] if i + 1 < len(argv) else "")
            return mod == "open_draft" or mod.endswith(".open_draft")
        if a == "-c":
            return False                  # a program string, not a script
        if a in _OPTS_WITH_ARG:
            i += 2
            continue
        if a.startswith("-"):
            i += 1
            continue
        return os.path.basename(a) == "open_draft.py"
    return False


# A command writing the marker file (heredoc/printf/echo redirect) in the SAME
# Bash call that invokes open_draft.py. PreToolUse fires BEFORE the command
# executes, so this write is invisible to check_provenance() — the hook can
# only ever see the marker's state from a PRIOR, already-completed tool call.
# SKILL.md already prescribes writing .pending-draft.source via the Write tool
# (a separate, already-executed tool call) before the Bash call that runs
# open_draft.py, which sidesteps this entirely. This pattern exists only to
# give a diagnostic, actionable message when that instruction wasn't followed
# and a Bash printf/heredoc was used instead — it does NOT grant provenance;
# the file-based check below is unchanged and still authoritative.
# Origin: 2026-07-08 friction-log audit, 13 occurrences of this exact race
# (see memory/reference_pending_draft_marker_before_open_draft.md).
#
# Requires an actual write indicator (>, >>, tee) targeting the marker path,
# not just the bare substring — a plain mention (e.g. `cat
# tools/.pending-draft.source && python3 tools/open_draft.py`, debugging why
# the marker is missing) is a READ, and showing the "this command appears to
# write it" hint there would misdirect the fix (splitting into two calls does
# nothing when there's no write to move). This only affects the diagnostic
# TEXT — check_provenance()'s actual gate is unchanged and file-based either
# way. Tightened same-session (code review) after this exact false-positive
# was confirmed on a read-only command.
_INLINE_MARKER_WRITE_RE = re.compile(
    r"(?:>>?\s*\S*|\btee\s+(?:-a\s+)?\S*)\.pending-draft\.source\b"
)


def command_attempts_inline_marker_write(command: "str | None") -> bool:
    return bool(command) and bool(_INLINE_MARKER_WRITE_RE.search(command))

DRAFT_FILE = Path(__file__).parent / ".pending-draft.txt"
SOURCE_FILE = Path(__file__).parent / ".pending-draft.source"
PERSONAL_RECIPIENTS_FILE = Path(__file__).parent / ".personal-recipients.txt"
ALLOWED_SKILLS = {"draft-email", "cold-outreach", "follow-up", "outreach-batch"}
SOURCE_MAX_AGE_SECONDS = 300  # 5 min

# Patterns to block. Each tuple: (compiled_regex, human-readable description, fix suggestion)
PATTERNS = [
    (
        re.compile(r"\bgenuinely\b", re.IGNORECASE),
        '"genuinely" — Claude tell projecting sincerity',
        "drop the word, or replace with nothing",
    ),
    (
        re.compile(r"\btruly\b", re.IGNORECASE),
        '"truly" — Claude tell',
        "drop the word",
    ),
    (
        re.compile(r"\bhonestly\b", re.IGNORECASE),
        '"honestly" — Claude tell',
        "drop the word",
    ),
    (
        re.compile(r"\bstructurally\b", re.IGNORECASE),
        '"structurally" — Claude tell',
        "use plain alternative or drop",
    ),
    (
        re.compile(r"—"),
        "em-dash (—) — never in Nick's voice (0/37 in corpus)",
        "replace with comma, period, or restructure",
    ),
    (
        re.compile(r";"),
        "semicolon (;) — never in Nick's voice (0/37 in corpus)",
        "split into two sentences or use comma",
    ),
    (
        re.compile(r"\bjust wanted to\b", re.IGNORECASE),
        '"Just wanted to..." — absent from corpus, hedges intent',
        'state the reason directly: "Wanted to..." or just say what you want',
    ),
    (
        re.compile(r"\bcircl(?:ing|e)\s+back\b", re.IGNORECASE),
        '"circle back" / "circling back" — absent from corpus',
        'use "Wanted to follow up here" or give a concrete reason',
    ),
    (
        re.compile(r"\bjust checking in\b", re.IGNORECASE),
        '"just checking in" — absent from corpus, no reason given',
        "give a reason every time you reach out",
    ),
    (
        # Same row as tools/mannered-phrases.txt: "work" and "job" are too broad, and a
        # hyphenated compound ("role-title error") names something else (556.F1).
        re.compile(r"\bshape\s+of\s+(?:the|this|that|your|our|my|a|an)\s+(role|seat|gig|position|opportunity)\b(?!-)", re.IGNORECASE),
        '"shape of the role/seat/gig/position/opportunity" — hard-banned euphemism (memory/feedback_no_shape_of_role_phrasing); "shape of the work" is allowed',
        'use direct noun ("the role," "the seat," "what you described"); permitted: "same shape as," "X-shaped" adjectival',
    ),
    (
        re.compile(r"\bthe\s+shape\s+(?:i|that\s+i|i\'d)\s+(like|want|prefer|enjoy)\b", re.IGNORECASE),
        '"the shape I like/want" — hard-banned euphemism',
        'name the actual attribute (team-structure, role mix, stage, etc.)',
    ),
    # --- T10 voice-anchor bundle (2026-06-01): cleanly-detectable patterns only ---
    (
        re.compile(r"\bload[\s-]?bearing\b", re.IGNORECASE),
        '"load-bearing" — banned LLM-tell metaphor (memory/feedback_no_load_bearing_vocabulary)',
        'use "the thing that matters" / "the central X" / "the X that holds"',
    ),
    (
        re.compile(r"\b(?:if|when)\s+you(?:'ve)?\s+(?:have|get|got)\s+a\s+(?:sec|second|minute|min|moment|chance)\b", re.IGNORECASE),
        '"if/when you have a sec/minute" — banned performative-casual scaffold (memory/feedback_no_if_you_have_a_sec_scaffold)',
        "state the ask directly without the softener",
    ),
    (
        re.compile(r"\b(?:quick\s+re-?frame|quick\s+note\s+on|to\s+summarize|here'?s\s+where\s+(?:i'?m|i\s+am)\s+headed)\b", re.IGNORECASE),
        'meta-narration label — announces what the sentence will do instead of doing it (voice-reference.md, 5/21)',
        "lead with the substance; cut the announcement clause",
    ),
    (
        re.compile(r"\bnot\s+as\b[^.?!\n]{1,50}?\bbut\s+as\b", re.IGNORECASE),
        '"not as X, but as Y" — performs the contrast instead of stating substance (voice-reference.md, 5/21)',
        "drop the contrast and name the built artifact (content-rules B7)",
    ),
    (
        re.compile(r"\bstuck\s+with\s+me\b", re.IGNORECASE),
        'resonance frame — "the part that stuck with me", "a few things stuck with me", "has stuck with me since" all announce that something landed instead of stating it (content-rules F1; 3rd variant caught 2026-09-17 in a post-call follow-up draft)',
        "state the thing itself: name the mechanism or the fact, with no announcement clause",
    ),
    (
        re.compile(r"\b(?:keep|kept)\s+coming\s+back\s+to\b", re.IGNORECASE),
        'resonance frame sibling — "the one I keep coming back to" is the same announcement clause as "stuck with me" (content-rules F1)',
        "state the thing itself; cut the announcement",
    ),
    # --- Hedged time ask (2026-09-23, 4th fire of feedback_check_drafts_for_implied_claims).
    # Nick rewrites this close EVERY time. The defect is ask SIZE: the hedged form asks the
    # recipient to first decide whether the meeting is worth having and THEN respond, which is
    # two asks and performs indifference about the answer. The sent form asks only to schedule.
    # The 2026-09-08 promotion was a JUDGMENT step and did not convert: Claude wrote the hedged
    # close twice more in 90 minutes with the rule marked Promoted. Hence a BLOCK.
    # Both patterns require an explicit minutes token, so ordinary "happy to take a look" and
    # "happy to send that over" do not trip. Sent forms that must stay CLEAN:
    #   "Would love 15 minutes on your calendar if you can spare it."
    #   "Would love 15 minutes on your calendar!"
    #   "Would still love 15 minutes if your calendar allows."
    (
        re.compile(
            r"\b(?:happy|glad|love)\s+to\s+(?:take|do|grab|find|jump\s+on|hop\s+on)\b"
            r"[^.?!\n]{0,40}?\b(?:minutes?|mins?)\b"
            r"[^.?!\n]{0,60}?\bif\s+(?:it|that)(?:\'s|\s+is)\s+(?:useful|helpful)\b",
            re.IGNORECASE,
        ),
        'hedged time ask — "happy/glad to take N minutes if it is useful" asks the recipient to '
        'judge the meeting worth scheduling before scheduling it (4th fire; memory/lessons.md '
        'Section 2, voice-reference.md "Close a time ask on the CALENDAR")',
        'close on the logistic: "Would love 15 minutes on your calendar if you can spare it."',
    ),
    (
        re.compile(
            r"\b(?:\d+|a\s+few|some)\s*(?:minutes?|mins?)\b[^.?!\n]{0,60}?\bwhenever\b",
            re.IGNORECASE,
        ),
        'deferred time ask — "N minutes whenever ..." hands the recipient a standing offer they '
        'can ignore instead of a logistic they can act on (4th fire; voice-reference.md)',
        'name the logistic instead: "on your calendar", "if your calendar allows"',
    ),
    # --- Recipient directive in a thread reply (content-rules C6, 2 fires). A judgment
    # gate passed the origin draft untouched, hence a BLOCK. Narrow on purpose: a bare
    # "make sure" is self-directed in Nick's own sent mail ("wanted to make sure ...").
    (
        re.compile(r"\bplease\s+make\s+sure\b", re.IGNORECASE),
        '"please make sure" — instructs a competent recipient in their own job (content-rules C6)',
        "cut it; the recipient does this already, state the fact or filter once",
    ),
    (
        re.compile(r"\bsend\s+(?:it|them|those|any|that|these)\s+my\s+way\b", re.IGNORECASE),
        '"send it my way" — restates as an instruction what the stated filter already implies (content-rules C6)',
        "cut it; the recipient does this already, state the fact or filter once",
    ),
]

# The owner's count rule. main() never calls it; tools/setup_voice.py:188 (S1's file)
# still scores held-out mail with it until /setup-voice reads the user's own gate.
def check_stacked_really(body: str) -> list[str]:
    matches = re.findall(r"\breally\b", body, re.IGNORECASE)
    if len(matches) > 1:
        return [
            f'"really" appears {len(matches)} times in body — '
            f'corpus rule: max 1 per email (filler creep above 1)'
        ]
    return []


# The same count rule as a Voice Gate row for the owner's paste: it matches
# only when a second "really" follows the first, so a single one passes.
STACKED_REALLY_ROW = (r"\breally\b[\s\S]*?\breally\b", 'keep at most one "really" per email')


def owner_gate_text() -> str:
    """The owner's rules as a `## Voice Gate` section for his private voice reference.

    One row per PATTERNS entry (same regex, its fix as the replacement), the
    stacked-"really" row, and the pleasantry opt-in line. The install appends this to
    his framework/voice-reference.md, so the rules that judged his drafts before still
    judge them, now as his own gate. The rule descriptions are left out on purpose: one
    names the banned-phrase rule's memory file, and any file naming it is exempt from
    check_banned_phrase.py as a whole (FILE_MARKER), so it would un-gate his voice
    reference. The header names no checker for the same reason.
    """
    rows = []
    entries = [(rx.pattern, fix) for rx, _desc, fix in PATTERNS]
    entries.append(STACKED_REALLY_ROW)
    for pattern, fix in entries:
        for field in (pattern, fix):
            if "\t" in field or "\n" in field:
                raise ValueError(f"a tab or newline in a gate row field: {field!r}")
        rows.append(f"{pattern}\tall\t{fix}")
    return (
        "## Voice Gate\n\n"
        "Rows generated from the owner's former built-in draft rules,\n"
        "one per line: pattern, scope, replacement. Edit them here; the voice hook reads\n"
        "the rows in this section and your phrase list, nothing else.\n\n"
        "pleasantry-check: on\n\n"
        "```\n" + "\n".join(rows) + "\n```\n"
    )


def extract_body(content: str) -> str:
    """
    Pull out the BODY: section. Format:
      TO: ...
      SUBJECT: ...
      ATTACH: ...
      BODY:
      <body text>
    """
    marker = "BODY:"
    idx = content.find(marker)
    if idx == -1:
        return content
    return content[idx + len(marker):].strip()


def load_personal_recipients() -> set:
    """
    Read .personal-recipients.txt — addresses exempt from the skill-provenance gate.

    Personal correspondence (family, friends) has no job-search drafting skill, so it
    never produces a provenance marker. Returns a lowercased set. Missing/unreadable
    file → empty set (fail-safe: no file means nothing is exempt, gate stays on).
    """
    try:
        lines = PERSONAL_RECIPIENTS_FILE.read_text(encoding="utf-8").splitlines()
    except Exception:
        return set()
    return {
        line.strip().lower()
        for line in lines
        if line.strip() and not line.strip().startswith("#")
    }


def extract_to(content: str) -> str:
    """Pull the TO: line from a pending-draft file (empty string if absent)."""
    for line in content.splitlines():
        if line.startswith("TO:"):
            return line[3:].strip()
    return ""


def recipients_all_personal(to_field: str, allowlist: set) -> bool:
    """
    True only when TO has at least one address AND every address is on the allowlist.

    A draft mixing a personal contact with a job-search recipient stays gated — the
    skill-provenance requirement only relaxes when the entire send is personal.
    """
    if not allowlist:
        return False
    addrs = [a.strip().lower() for a in to_field.split(",") if a.strip()]
    return bool(addrs) and all(a in allowlist for a in addrs)


def check_provenance(command: "str | None" = None) -> list[str]:
    """
    Verify .pending-draft.source marker exists, is fresh, and names an allowed skill.

    The marker is written by /draft-email, /cold-outreach, /follow-up at draft time.
    Its presence proves an email-drafting skill ran (rather than inline drafting that
    bypasses tone-matching, voice-reference loading, and quality structure).

    `command` is used ONLY to diagnose one specific failure mode (see
    command_attempts_inline_marker_write docstring) and never grants provenance
    by itself — the file-based check below is unchanged.

    Returns a list of violations (empty list = clean).
    """
    if not SOURCE_FILE.exists():
        inline_hint = ""
        if command_attempts_inline_marker_write(command):
            inline_hint = (
                "\n  This command appears to write .pending-draft.source itself — but "
                "PreToolUse fires BEFORE the command runs, so that write is invisible "
                "here. Use the Write tool for tools/.pending-draft.source (a separate, "
                "already-executed tool call), THEN invoke open_draft.py in a SEPARATE "
                "Bash call. See [[reference_pending_draft_marker_before_open_draft]]."
            )
        return [
            "No skill provenance marker (tools/.pending-draft.source)."
            + inline_hint + "\n"
            "  Job-search emails must be drafted via /draft-email, /cold-outreach, or /follow-up.\n"
            "  These skills load voice-reference.md, prior tone with this contact, and the right structure.\n"
            "  Inline drafts bypass that.\n"
            "  Pick the right skill and re-run:\n"
            "    /draft-email     — replies, thank-yous, intro requests, expressions of interest\n"
            "    /cold-outreach   — first-contact messages to strangers\n"
            "    /follow-up       — re-engaging existing contacts"
        ]

    import time
    age = time.time() - SOURCE_FILE.stat().st_mtime
    if age > SOURCE_MAX_AGE_SECONDS:
        return [
            f"Stale provenance marker (last written {int(age)}s ago, max {SOURCE_MAX_AGE_SECONDS}s).\n"
            "  Re-invoke the drafting skill to refresh the marker."
        ]
    if age < -10:  # 10s grace for clock skew; beyond that, future mtime is tampering
        return [
            f"Provenance marker has a future timestamp ({int(-age)}s ahead).\n"
            "  Re-invoke the drafting skill to refresh the marker."
        ]

    try:
        first_line = SOURCE_FILE.read_text(encoding="utf-8").strip().splitlines()[0].strip()
    except Exception:
        return ["Unreadable provenance marker. Re-invoke the drafting skill."]

    if first_line not in ALLOWED_SKILLS:
        return [
            f'Provenance marker names unknown skill "{first_line}".\n'
            f"  Allowed: {sorted(ALLOWED_SKILLS)}"
        ]

    return []


def main():
    if os.environ.get("DRAFT_OVERRIDE") == "1":
        sys.exit(0)

    # Only fire when this Bash call is actually invoking open_draft.py.
    # PreToolUse(Bash) fires for every Bash tool use; without this gate the
    # provenance check blocks unrelated commands as long as .pending-draft.txt
    # exists.
    command = read_hook_command()
    if not is_open_draft_invocation(command):
        sys.exit(0)

    try:
        content = DRAFT_FILE.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        sys.exit(0)  # fail-open: no draft, or unreadable

    # Personal correspondence (family, friends on the allowlist) has no job-search
    # drafting skill, so it has no provenance marker. Skip the provenance gate for a
    # fully-personal recipient list, but keep the content/voice checks below, which
    # apply to any email the user sends.
    is_personal = recipients_all_personal(extract_to(content), load_personal_recipients())

    # Provenance check first — wrong path is louder than wrong content.
    if not is_personal:
        provenance_violations = check_provenance(command)
        if provenance_violations:
            msg = (
                "BLOCKED: tools/.pending-draft.txt was created outside an approved drafting skill.\n\n"
                + "\n\n".join(provenance_violations)
            )
            print(msg, file=sys.stderr)
            sys.exit(2)

    body = extract_body(content)

    try:
        user_rows = load_user_table()
        gate_rows = load_voice_gate()
    except TableError as exc:
        print(
            f"BLOCKED: the draft check cannot read your rules: {exc}\n"
            "Your phrase list is written by tools/user_phrases_write.py (run its `check`);\n"
            "Voice Gate rows live in a fenced block under '## Voice Gate' in\n"
            "framework/voice-reference.md, one `pattern<TAB>scope<TAB>replacement` per line.",
            file=sys.stderr,
        )
        sys.exit(2)

    violations = body_violations(body, gate_rows, user_rows)

    if violations:
        msg = (
            "BLOCKED: tools/.pending-draft.txt contains voice anti-patterns.\n\n"
            + "\n\n".join(violations)
            + "\n\nFix the draft, then re-run open_draft.py.\n"
            "To bypass intentionally: DRAFT_OVERRIDE=1 python3 tools/open_draft.py\n"
            "Reference: framework/voice-reference.md, memory/lessons.md Section 2."
        )
        print(msg, file=sys.stderr)
        sys.exit(2)  # PreToolUse: exit 2 blocks the tool call

    sys.exit(0)


def body_violations(body: str, gate_rows: "list | None", user_rows: list) -> list[str]:
    """Every rule hit in the body, as message blocks. Empty list = clean.

    gate_rows: the user's own Voice Gate rows (None or [] when there are none).
    user_rows: the user's phrase list. Nothing else judges the body.
    """
    rules = [(rx, f'"{rx.pattern}" (your Voice Gate)', fix) for rx, _scope, fix in gate_rows or []]
    rules += [(rx, f'"{rx.pattern}" (a phrase you corrected twice)', fix)
              for rx, _scope, fix in user_rows]

    violations = []

    # Pattern checks (run on body only — headers have legitimate uses of some terms)
    for regex, desc, fix in rules:
        for m in regex.finditer(body):
            line_no = body[:m.start()].count("\n") + 1
            snippet_start = max(0, m.start() - 25)
            snippet_end = min(len(body), m.end() + 25)
            snippet = body[snippet_start:snippet_end].replace("\n", " ").strip()
            violations.append(
                f'  • Line {line_no}: {desc}\n'
                f'    Match: "...{snippet}..."\n'
                f'    Fix: {fix}'
            )


    return violations


if __name__ == "__main__":
    main()
