#!/usr/bin/env python3
"""check_guard_edit_approval.py — PreToolUse hook (Write|Edit|MultiEdit, and Bash).

BLOCKS an edit to guard infrastructure — `tools/check_*.py`, the hook libraries they
decide with (HOOK_LIBRARIES: shell_tokens, hook_runtime, hook_command_lint,
approval_signing, calendar_approval), and
`.claude/settings.json` — so that changing a
guard is always a deliberate, approved act rather than something that happens in
the same motion as being blocked by one.

WHY THIS EXISTS (2 fires, gate tripped 2026-08-14):
  2026-07-28  `check_email_via_skill.py` blocked an Edit to voice-reference.md.
              The allowlist gap was real; Claude added the entry, then surfaced it
              after. Nick: "keep it but never again."
  2026-08-14  `check_todo_write_kwargs.py` blocked the new `update` subcommand's
              flags. Claude edited the guard in the same turn and reported after,
              reasoning that the guard's CONTRACT had legitimately changed because
              Nick had just approved building `update`. That is a better argument
              than 7/28's "the fix is obviously correct" -- and it is still not
              approval. It is also more dangerous, because a genuinely-changed
              contract makes the edit feel like maintenance rather than
              self-unblocking.

  The mechanical tell both times: editing a `tools/check_*.py` in the same turn
  that one blocked you. Nothing else about the situation matters, which is exactly
  what makes it hook-able.

WHAT THIS HOOK CAN AND CANNOT DO -- read before trusting it:
  It CANNOT detect intent. A legitimate guard build and a self-unblocking edit are
  byte-identical at the tool-call layer. What it does is convert a silent act into
  a deliberate one: the block forces a stop, and the only way past is an override
  that the agent must consciously set, which is the moment to ask Nick instead.

  It is therefore bypassable by the actor it constrains. That is a real weakness
  and it is NOT a reason to skip it: per feedback_llm_self_policing_fails the tier
  ladder is memory < skill < hook < independent reviewer, and this moves the rule
  up one rung from a memory file that had already failed twice. An override used
  without asking is itself a rule violation (see the rule's "How to apply" step 3),
  not a loophole the design endorses.

BLOCK tier (exit 2), per feedback_warn_vs_block_hook_design: a PreToolUse exit-0
WARN is never surfaced by Claude Code, so a WARN here would warn into a void. The
memory file's originally-named WARN target was stale and is explicitly superseded.

FALSE-POSITIVE SURFACE (content hook => PATH SCOPE, per tools/HOOK_AUTHORING.md):
  - `tests/` is excluded. A hook that judges its own fixtures makes the suite
    unrunnable (origin: check_prep_doc_format.py, 2026-08-12).
  - `tests/scripts/test_check_*.py` are tests, not guards. Excluded by the same rule.
  - Docs about hooks (`tools/HOOK_AUTHORING.md`) are not guards. Not matched.
  - Creating a NEW guard is still matched, deliberately. Building a guard is normal
    work, but it is work Nick should know is happening, and the override makes it
    one keystroke rather than a debate.

Override (only after explicit approval in this session):
  GUARD_EDIT_APPROVED=1
  For Bash, put it IN the command (`GUARD_EDIT_APPROVED=1 python3 patch.py`): the hook
  process does not inherit the agent's environment, and the transcript then records
  the approval. An Edit/Write cannot carry it, so an approved edit goes through Bash.

BASH (added 2026-10-01, Nick's approval). Until then a Bash command could rewrite any
guard unchecked, and a scratchpad patch script did exactly that to shell_tokens.py.
See bash_guard_writes for what is covered. It is a heuristic over the command text and
any script file it runs: a path assembled from parts, or a write through a tool under
tools/, is not seen.
"""
import fnmatch
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hook_runtime import read_payload  # noqa: E402

# Libraries a guard decides WITH. Changing one changes every guard built on it, so it
# is guarded like the guards (Nick, 2026-10-01: shell_tokens.py was edited unapproved
# because it was not listed). tests/.../test_every_tools_module_a_guard_imports_is_
# classified fails when a check_*.py imports a tools module in neither set.
# approval_signing and calendar_approval (2026-10-28): check_calendar_mcp allows a calendar
# write only when calendar_approval.approve() returns, which needs approval_signing.verify()
# to pass, so a change to either changes a guard verdict.
# vault_paths (2026-11-01, Nick approved): check_sealed_read reads the sealed vault folders
# from vault_paths.sealed_rels(), so a change there changes which reads the guard blocks.
# eic_review (2026-10-30, Nick approved): check_eic_review blocks the published-post record
# exactly while eic_review.open_reviews() is non-empty, so a change to it changes a verdict.
# shell_writes (2026-11-01, Nick approved): the Bash write-target walk with cwd tracking that
# check_eic_review, check_handoff_producer and check_public_pii all judge from.
# memory_frontmatter and learning_state (2026-11-22, Nick, option A in org 72's window):
# check_memory_frontmatter_write and check_lessons_write decide with their reader, validator
# and vocabulary, so an unguarded edit to either changes what those guards block (the
# 2026-08-14 self-unblocking shape). stage_vocab stays NOT because no guard decides with it.
# facts and source_corrections: a library feeding a CV verdict (check_draft_artifact reads
# the owner's CV stem through sent_artifact_check -> facts) is guarded (Nick, N25,
# 2026-11-28; NEEDS-NICK N25 from review 1841.F2 on repo-anon-1129).
# decision_write (2026-12-03, Nick, RULING Q78): owner questions, picks and rulings are
# written and sealed through it, and ladder() scores the model's own agreement record,
# so an unapproved edit could rescore that record or weaken the seals.
HOOK_LIBRARIES = ("shell_tokens", "hook_runtime", "hook_command_lint", "approval_signing",
                  "calendar_approval", "vault_paths", "eic_review", "shell_writes",
                  "memory_frontmatter", "learning_state", "facts", "source_corrections",
                  "heavy_grant", "decision_write", "outside_text")
# Imported by a guard but deliberately NOT guarded (Nick's call, 2026-10-01: "just the
# hook libraries"). Each is domain logic or tooling that ordinary work edits.
NOT_HOOK_LIBRARIES = {
    "stage_vocab": "pipeline stage vocabulary; domain logic shared with data tools",
    "artifact_vocab": "artifact naming vocabulary; domain logic",
    "prep_doc_parse": "prep-doc parser shared with the prep skill",
    "proof_domains": "domain list for proof checks; data, edited in ordinary work",
    "slide_check": "slide render checker, also a standalone tool",
    "chrome_runner": "headless Chrome wrapper used by render tools",
    "job_quiesce": "launchd job coordination, not a decision library",
    "mutation_state": "mutation_check bookkeeping, not a decision library",
    "friction_surface": "friction-ledger surface/nature derivation shared with the "
                        "transcript scanners; decides what gets logged, never blocks",
    "build_check": "BUILD-LOG parser and /standup report; its ask_state() is read by "
                   "check_build_log_present and check_draft_artifact, but it is domain "
                   "logic edited with the artifact workflow (2026-10-26)",
    "sent_artifact_check": "Sent-mail scan; check_draft_artifact imports its URL, bio "
                           "and CV rules so the two agree; domain logic (2026-10-26)",
    "gmail_fetch": "Gmail OAuth and fetch tooling, imported via sent_artifact_check",
    "gmail_attachments": "Gmail MIME part walker, imported via sent_artifact_check",
    "slug": "slug helper, imported via the Gmail tooling",
    "count_report": "reach-line formatter for counted output, imported via build_check "
                    "and sent_artifact_check; formatting, never a decision",
    "draft_capture": "draft/sent record store, imported via eic_review's manual `open` "
                     "command; it decides when a review opens, never what the hook blocks, "
                     "and test_eic_review covers that opening step (2026-10-30, Nick "
                     "approved)",
    "workstream_write": "workstream writer (add-section, add-next); check_workstream_heading_time "
                        "imports newest_next_date so the guard, the writer and the suite share "
                        "one definition; domain tooling edited in ordinary work (2026-11-23, S5)",
    "workstream_state": "workstream registry parser, imported via workstream_write; domain "
                        "logic shared with /standup and the suite (2026-11-23, S5)",
    "inbox_lock": "file-lock helper, imported via workstream_write; shared by every atomic "
                  "data writer, never a decision (2026-11-23, S5)",
    # 2026-12-19, Nick installed (security part 2b, wave 1): draft_capture records a send in
    # process through networking_write and outreach_status, so these are reachable from
    # check_eic_review by import. That hook only reads the review records; it calls none of
    # these when it decides to block.
    "networking_write": "networking writer, imported via draft_capture; domain tooling",
    "outreach_status": "outreach-log writer, imported via draft_capture; domain tooling",
    "sent_check": "Gmail Sent match, imported via networking_write; proves a send, blocks nothing",
    "company_dim": "company names and aliases, imported via networking_write; domain logic",
    "company_key": "same-company rule, imported via networking_read; domain logic",
    "gen_pii_denylist": "denylist generator, imported via todo_write; writes data, blocks nothing",
    "md_table": "markdown-table mechanism, imported via networking_write; shared by data writers",
    "name_dedup": "duplicate-name matching, imported via networking_write; domain logic",
    "networking_read": "networking reader, imported via todo_daily_metrics; domain logic",
    "outreach_metrics": "outreach analytics, imported via company_dim; reporting only",
    "outreach_pending": "outreach follow-up reader, imported via outreach_metrics; reporting only",
    "outreach_read": "outreach-log reader, imported via outreach_status; domain logic",
    "outreach_sends": "outreach-sent rule, imported via outreach_status; domain logic",
    "pipe_read": "pipeline reader, imported via company_dim; domain logic",
    "pipe_write": "pipeline writer, imported via networking_write; domain tooling",
    "reply_classify": "did-they-reply rule, imported via networking_write; domain logic",
    "schema_guard": "table column check, imported via todo_read; used by readers, not by hooks",
    "todo_daily_metrics": "daily metrics, imported via todo_write; reporting only",
    "todo_read": "todo reader, imported via todo_write; domain logic",
    "todo_write": "todo writer, imported via networking_write; domain tooling",
}

# Guard infrastructure. Repo-relative, matched against the tail of the path so an
# absolute path from the tool payload still resolves.
GUARD_PATTERNS = (
    re.compile(r"(^|/)tools/check_[A-Za-z0-9_]+\.py$"),
    re.compile(r"(^|/)tools/(" + "|".join(HOOK_LIBRARIES) + r")\.py$"),
    re.compile(r"(^|/)\.claude/settings(\.local)?\.json$"),
)
# The same, anchored at a checkout's root: the Write/Edit branch judges the path relative
# to the checkout of this repo that holds it (D6, Nick 2026-11-29), so a copy nested deeper
# (`output/x-staging/tools/check_y.py`) is not the guard.
# Case-insensitive: on a case-insensitive disk TOOLS/CHECK_X.PY is the guard (Fable r2 F3).
_GUARD_AT_ROOT = tuple(re.compile("^" + g.pattern[len("(^|/)"):], re.IGNORECASE)
                       for g in GUARD_PATTERNS)
# A bare file name, after `cd tools` (`sed -i ... shell_tokens.py`).
_GUARD_BASENAME = re.compile(r"^(check_[A-Za-z0-9_]+|" + "|".join(HOOK_LIBRARIES) + r")\.py$")
# A guard path as a whole string literal in a script ('tools/check_x.py', also with a
# directory before it). A literal, not a mention: a script writing a note whose prose
# names a guard was 2 of the first 6 replay blocks sampled (2026-10-01).
# `--output=` (Codex r1 F1): git's glued output option names its file inside the word.
_GUARD_IN_TEXT = re.compile(r"""['"](?:--output=)?(?:[^'"\s]*/)?(?:tools/(?:check_[A-Za-z0-9_]+|"""
                            + "|".join(HOOK_LIBRARIES)
                            + r""")\.py|\.claude/settings(?:\.local)?\.json)['"]""")
# G2 switch (Nick's call, NEEDS-NICK N1). True: N1 closed; the 2026-11-28 restraint
# replay measured about 76 wrong blocks and 0 right ones in its window. False: N1 open
# as on main; the rest of this revision (N8, G3) is unchanged.
G2_BARE_NAMES = True
# The same, plus a bare guard file name as a whole literal ('check_x.py', './check_x.py'):
# after `cd tools` that literal IS the guard (NEEDS-NICK N1/N12, 2026-11-28: `cd tools &&
# python3 - <<'PY' open('check_x.py', 'w')` passed). Used only by the wide checks, which
# can add a block and never remove one (main()).
_GUARD_IN_TEXT_WIDE = re.compile(r"""['"](?:--output=)?(?:(?:[^'"\s]*/)?(?:tools/(?:check_[A-Za-z0-9_]+|"""
                                 + "|".join(HOOK_LIBRARIES)
                                 + r""")\.py|\.claude/settings(?:\.local)?\.json)|(?:\./)*(?:check_[A-Za-z0-9_]+|"""
                                 + "|".join(HOOK_LIBRARIES) + r""")\.py)['"]""")
# A call that writes, renames or deletes a file, in Python, Perl, Ruby or Node.
_WRITE_CALL = re.compile(
    r"write_text|write_bytes|\.write\(|writeFileSync|writeFile\(|"
    r"open\([^)]*['\"][wa]b?\+?['\"]|shutil\.(?:copy\w*|move)|"
    r"os\.(?:replace|rename|remove|unlink|truncate)|\.unlink\(|\.rename\(|"
    r"File\.write|unlinkSync|renameSync|"
    # tempfile's file creators (D5, 2026-11-29): `mkstemp(prefix='check_', suffix='.py',
    # dir='tools')` creates a guard-named file and has no other write token.
    r"mkstemp|NamedTemporaryFile")
_INTERPRETER = re.compile(r"^(?:python[0-9.]*|perl|ruby|node)$")
_APPROVAL_WORD = "GUARD_EDIT_APPROVED=1"
_TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
_MAX_SCRIPT_BYTES = 2_000_000

# Path scope exclusions. A content hook that judges its own fixtures cannot be tested.
EXCLUDE_PATTERNS = (
    re.compile(r"(^|/)tests/"),
    re.compile(r"(^|/)fixtures?/"),
)

OVERRIDE_ENV = "GUARD_EDIT_APPROVED"

MESSAGE = """BLOCKED: this edits guard infrastructure ({path}).

Changing a guard is the guard owner's call, not the actor's. Two prior fires
(2026-07-28, 2026-08-14) were both "the fix is correct" -- and both were correct,
and both were still the wrong sequence.

If a guard just blocked you and you are here to fix it, STOP and do this instead:
  1. Tell Nick what was blocked, why the hook fired, and whether it is a true
     positive or a genuine gap in the guard's contract.
  2. Name the proposed change.
  3. WAIT for his yes.
  4. Then re-run with {env}=1 prefixed.

A guard's contract legitimately changing (because Nick approved something the
guard does not know about yet) is a reason to ask FASTER, not a reason to skip
asking -- that shape is exactly the 2026-08-14 fire.

If this is a false positive -- you are editing something that is not a guard --
log it so the FP is visible, since PreToolUse blocks are invisible to the
auto-logger:
  PYTHONIOENCODING=utf-8 python3 tools/friction_log.py append \\
      check_guard_edit_approval.py "$(cat -- <file:reason>)"\n  (<file:reason> is a path: write the reason, starting with FP:, to a file, then use the path outside_text.py value-path prints for it)

Rule: memory/feedback_never_modify_guard_hook_to_unblock_self.md (2 fires)
"""


def is_guarded(path: str) -> bool:
    """True when `path` is guard infrastructure and not a test/fixture."""
    if not path:
        return False
    p = path.replace("\\", "/")
    if any(x.search(p) for x in EXCLUDE_PATTERNS):
        return False
    return any(g.search(p) for g in GUARD_PATTERNS)


_REPO_ROOT = os.path.dirname(_TOOLS_DIR)


def is_repo_guard(path: str, cwd: str = "") -> bool:
    """D6 (Nick 2026-11-29, NEEDS-NICK D6 (a)): `path` is a guard file of THIS repo: inside
    the main checkout or a linked worktree of it (shell_writes.checkout_root_of), at a guard
    path relative to that checkout's root, and not a test or fixture. A relative path is
    resolved against the payload's cwd. Staging and scratch copies, in the repo or outside
    it, are not guards; the copy into tools/ still is. The user-level Claude Code settings
    (~/.claude/settings.json, settings.local.json) stay guarded too: they are live hook
    wiring, not a copy (replay 1, 2026-11-29: 7 edits to them would have newly passed)."""
    if not path:
        return False
    from shell_writes import checkout_root_of
    full = os.path.join(cwd or os.getcwd(), os.path.expanduser(path))
    if _is_user_settings(full):
        return True
    root = checkout_root_of(full, _TOOLS_DIR)
    if root is None:
        return False
    rel = os.path.relpath(os.path.realpath(os.path.abspath(full)), root).replace("\\", "/")
    if any(x.search(rel) for x in EXCLUDE_PATTERNS):
        return False
    return any(g.search(rel) for g in _GUARD_AT_ROOT)


def _guard_files() -> list[str]:
    """Repo-relative paths of the guard files that exist."""
    return ([f"tools/{n}" for n in sorted(os.listdir(_TOOLS_DIR)) if _GUARD_BASENAME.match(n)]
            + [".claude/settings.json", ".claude/settings.local.json"])


def _guarded_target(path: str, cwd: str = "", env: dict | None = None,
                    wide: bool = False) -> bool:
    """A path that reaches a guard file of THIS repo: the file itself, a glob that
    matches one (`rm tools/check_*.py`), a directory holding one (`rm -rf tools`,
    `git restore .`), or a brace form (`mv tools/shell_tokens.py{,.bak}`): Codex and
    Grok reviews of b9cc6a5.

    Copies into another checkout (a scratchpad worktree for a mutation run,
    `cp x $W/tools/check_y.py`) are not guard edits: the replay of 88db514's review
    fixes flagged exactly that. A path that cannot be resolved (an unknown $VAR) and
    reaches THIS function is judged as written, which blocks when its spelling matches a
    guard pattern. Not every unresolvable path reaches it: extract_write_targets drops a
    redirect, tee, sed -i or dd target it cannot expand, so `echo x > $UNSET/tools/
    check_y.py` passes while `cp x $UNSET/tools/check_y.py` blocks (Fable r2 F9,
    2026-11-29; the same on main 71807344).

    `wide` (2026-11-28, N8): a bare name behind `./` counts as a bare name too, and the
    user-level settings count (F2). Off, the bare-name rule is main's."""
    from check_public_pii import _expand_vars
    candidates = (_expand_vars(path, env or {}) or [path]) if "$" in path else [path]
    for c in candidates:
        # A brace expansion (`{,.bak}`, `{a,b}`: a comma inside) expands to the word
        # without it, among others. `{}` is not one: it is find's placeholder, and
        # stripping it named the repo root (replay of this change, 2026-10-01).
        for form in dict.fromkeys([c, re.sub(r"\{[^{}]*,[^{}]*\}", "", c)]):
            if form and _names_a_guard(form, cwd, wide):
                return True
    return False


def _is_user_settings(path: str) -> bool:
    """The user-level Claude Code settings (~/.claude/settings.json, settings.local.json):
    live hook wiring outside every checkout. Guarded on Write/Edit (D6) and, in the wide
    pass, on Bash (Fable r1 F2, ruled in by ORG 11, 2026-11-29: `echo x >
    ~/.claude/settings.json` passed main 71807344, the path lying outside the repo)."""
    from shell_writes import _same                 # identity, not spelling (Fable r2 F3)
    user = os.path.expanduser("~/.claude")
    return any(_same(path, os.path.join(user, n))
               for n in ("settings.json", "settings.local.json"))


def _names_a_guard(c: str, cwd: str, wide: bool = False) -> bool:
    if "$" in c:                                  # unresolved: judged as written
        return is_guarded(c)
    full = os.path.abspath(os.path.join(cwd or os.getcwd(), os.path.expanduser(c)))
    if wide and _is_user_settings(full):
        return True                               # Fable r1 F2, ruled in 2026-11-29
    if full != _REPO_ROOT and not full.startswith(_REPO_ROOT + os.sep):
        return False                              # another checkout's copy
    rel = os.path.relpath(full, _REPO_ROOT)
    if any(ch in rel for ch in "*?["):
        return any(fnmatch.fnmatchcase(f, rel) for f in _guard_files())
    if os.path.isdir(full):
        return rel == "." or any(f.startswith(rel + "/") for f in _guard_files())
    if wide:
        # A bare name also behind `./` (`cd tools && echo x > ./shell_tokens.py`, and the
        # `./name` a `cp x .` destination becomes): NEEDS-NICK N8, 2026-11-28.
        c = re.sub(r"^(?:\./)+", "", c)
    # Judged as is_repo_guard judges it (owner 2026-12-10, funnel-intake "RULINGS S2 staging
    # via Write/Edit; guard-edit hook Bash fix approved"): relative to the root of the
    # checkout holding it, so a staging copy (output/<run>/S2-staging/tools/check_x.py) is
    # not a guard, while tools/check_x.py and a nested worktree's tools/ still are.
    return is_repo_guard(full) or ("/" not in c and bool(_GUARD_BASENAME.match(c)))


def _non_options(args: list[str]) -> list[str]:
    return [a for a in args if a and not a.startswith("-")]


def approved_in_command(command: str) -> bool:
    """True if a simple command in `command` ASSIGNS GUARD_EDIT_APPROVED=1, as a
    prefix (`GUARD_EDIT_APPROVED=1 python3 patch.py`) or via export. The text alone
    is not approval: `echo GUARD_EDIT_APPROVED=1` and a heredoc body carrying it
    approved before, and so did `=0` (Codex and Grok reviews of 88db514)."""
    from shell_tokens import simple_commands
    for cmd in simple_commands(command):
        words = cmd.words
        if words[:1] == ["export"]:
            words = words[1:]
        for w in words:
            if w == _APPROVAL_WORD:
                return True
            if not re.match(r"[A-Za-z_][A-Za-z0-9_]*=", w):
                break
    return False


def _copy_like_paths(name: str, rest: list[str], cwd: str) -> list[str]:
    """Paths cp/mv/install/ln change: the destination (DIR/<source name> when it is a
    directory or named by -t), and for mv the sources too, since they are removed
    (Codex and Grok reviews of 88db514: `cp -t tools x`, `mv tools/shell_tokens.py /tmp`).
    """
    target_dir = None
    operands: list[str] = []
    k = 0
    while k < len(rest):
        a = rest[k]
        if a in ("-t", "--target-directory") and k + 1 < len(rest):
            target_dir = rest[k + 1]
            k += 2
            continue
        if a.startswith("--target-directory="):
            target_dir = a.split("=", 1)[1]
        elif a.startswith("-t") and len(a) > 2:
            target_dir = a[2:]
        elif a and not a.startswith("-"):
            operands.append(a)
        k += 1
    if target_dir is not None:
        sources, dests = operands, [target_dir]
    else:
        sources, dests = operands[:-1], operands[-1:]
    out: list[str] = []
    for d in dests:
        is_dir = target_dir is not None or d.endswith("/") or os.path.isdir(
            os.path.join(cwd, os.path.expanduser(d)))
        out += [os.path.join(d, os.path.basename(src)) for src in sources] if is_dir else [d]
    if name in ("mv", "gmv"):
        out += sources
    return out


def _shell_script_files(rest: list[str]) -> list[str]:
    """Words after a shell that may be script files it runs (`bash patch.sh`): every
    non-option word, unless -c or -s makes them arguments. Over-approximates on
    purpose (`bash -o pipefail x.sh` also tries `pipefail`, which does not exist and
    reads as empty); _read_script skips repo tools and missing files."""
    for a in rest:
        if a.startswith("-") and not a.startswith("--") and ("c" in a[1:] or "s" in a[1:]):
            return []
    return [a for a in rest if not a.startswith(("-", "+"))]


def _script_rewrites_a_guard(text: str, cwd: str = ".", argv: list[str] | None = None,
                             wide: bool = False) -> bool:
    """An interpreter script that names a guard path and calls a write. A heuristic:
    it cannot see a path built from parts (`Path("tools") / name`). For a Python script
    (argv given) the write targets are then resolved, and a script whose writes all
    land outside the guards passes (`_python_rewrites_a_guard`). `wide` (2026-11-28,
    N1): a bare guard file name also triggers the analysis, and a bare target behind
    `./` counts as bare. Off, the pre-filter is main's; the analysis behind it is not
    main's in either mode (D5's shared _PyWrites folds f-strings and tempfile; Fable r2
    F7, 2026-11-29)."""
    pattern = _GUARD_IN_TEXT_WIDE if wide and G2_BARE_NAMES else _GUARD_IN_TEXT
    if not (pattern.search(text) and _WRITE_CALL.search(text)):
        return False
    return argv is None or _python_rewrites_a_guard(text, cwd, argv, wide)


# --- Python scripts: where do the writes go? ----------------------------------------
#
# The heuristic above blocks a script that NAMES a guard and WRITES anything, so a script
# that reads, hashes or runs a guard and writes its result elsewhere was blocked (friction
# ledger: 3 fires, script-patch rung, 2026-10-21). For Python the hook now finds every
# write the script makes and folds its target path through literals, simple variables,
# os.path.join, Path(...) and sys.argv (from the Bash words). Those are the only forms
# the 15 replayed false positives this change clears needed: f-strings, `+`, .parent,
# joinpath and function parameters were switched off one at a time, cleared none of the
# 15 by themselves, and were removed (each was a way to mis-fold a path, and an unfolded
# path just blocks; scripts using them stay blocked, as before). D5 (Nick 2026-11-29) added
# back f-strings whose every part folds (no format spec, no conversion but !s) and made
# tempfile analysable (N2, N30); the analysis itself now lives in shell_writes._PyWrites,
# shared with check_memory_frontmatter_write. The script still blocks when any target may be a
# guard: it resolves to one, or its last component is unknown or guard-shaped (an
# unknown part may be absolute or hold '..', so a known directory proves nothing). It also blocks when it
# cannot be analysed: it does not parse; it imports a module outside _PY_SAFE_MODULES
# (io.FileIO, fileinput's in-place mode and the like write files this list does not
# name, so the analysis applies only where its write list is complete) or uses `import *`;
# it reaches code or names dynamically (exec, getattr, sys.modules, a dunder attribute, a
# module held in a variable); it changes the working directory; or it refers to a write
# function without calling it (`w = os.replace`), passes arguments it cannot see
# (`*args`, `**kw`), or rewrites sys.argv.
#
# CONTRACT. Like the rest of this hook, this is a heuristic, not a proof: it is built
# so that a script the old heuristic examined still blocks when it edits a guard the
# ORDINARY way (open, write_text, shutil, os.replace, a command run through subprocess,
# a link), and it closes the cheap evasions
# reviews found. It is not proof against a script written to evade it (the hook already
# misses `Path("tools") / name`), consistent with WHAT THIS HOOK CAN AND CANNOT DO above.
# It turns blocks into allows, with one exception: `python3 -W x patch.py` now reads
# patch.py, which the old option loop mistook for `x`.
#
# NOT COVERED, pre-existing: a script reaches this analysis only when the old
# pre-filter fires (a guard path as a whole quoted string AND a _WRITE_CALL token), so
# `subprocess.run(['rm', G])` or `os.system("sed -i ... G")` alone is never examined.
# Widening the pre-filter to every write the analysis knows was measured on 3,472
# replayed commands (2026-10-21): 63 newly blocked, none of which wrote a guard. That
# trade is a separate decision, parked as a todo.

# The Python write-target analysis lives in shell_writes (D5, one definition); these
# names are re-exported for this hook and its tests.
from shell_writes import _GUARD_HIT, _UNKNOWN, _PyWrites, git_subcommand, git_output_targets  # noqa: E402,F401,E501


def _may_be_guard(value: str, cwd: str, wide: bool = False) -> bool:
    """Could this folded write target be a guard file of this repo? (_GUARD_HIT holds
    _UNKNOWN in its name, so it is caught below.)"""
    if _UNKNOWN not in value:
        return _guarded_target(value, cwd, wide=wide)
    base = value.rsplit("/", 1)[-1]
    return _UNKNOWN in base or bool(_GUARD_BASENAME.match(base)) or base in (
        "settings.json", "settings.local.json", "tools", ".claude", ".", "..", "")


def _python_rewrites_a_guard(text: str, cwd: str, argv: list[str], wide: bool = False) -> bool:
    import ast
    try:
        tree = ast.parse(text)
        w = _PyWrites(tree, argv, own_guard=_guarded_target)
        targets = w.targets(cwd)
    except (SyntaxError, ValueError, RecursionError):
        return True
    if targets is None:
        return True
    if w.strict and any(_UNKNOWN in t for t in targets):
        return True                                   # newly analysable: every target known
    return any(_may_be_guard(t, c, wide) for i, t in enumerate(targets)
               for c in w.dirs_for(i, cwd))


def _read_script(path: str, cwd: str, written: dict | None = None) -> str:
    """A script file an interpreter runs, unless it is a repo tool (mutation_check.py
    rewrites guards by design, and tools/ is reviewed code), in the main checkout or in a
    linked worktree of it (shell_writes.is_repo_tools_dir).

    `written`: files an earlier command of the same call fills from a heredoc
    (`cat > p.py <<'PY' ... PY` then `python3 p.py`). The file does not exist yet when
    this hook runs, so its text is the heredoc's, wherever it lands (G3, 2026-11-28)."""
    full = os.path.abspath(os.path.join(cwd, os.path.expanduser(path)))
    if written and full in written:
        return written[full]
    # D4 (Nick 2026-11-29): this repo's tools/ in a linked worktree is the repo's own code,
    # like main's (N11b, and the 608 file-source blocks in N13's replay).
    from shell_writes import is_repo_tools_dir
    if is_repo_tools_dir(os.path.dirname(full), _TOOLS_DIR) or not os.path.isfile(full):
        return ""
    try:
        with open(full, encoding="utf-8", errors="replace") as fh:
            return fh.read(_MAX_SCRIPT_BYTES)
    except OSError:
        return ""


def _one_value(word: str, env: dict) -> str:
    """A Bash word as one string: its single possible expansion, else _UNKNOWN. A
    command substitution comes back from _expand_vars unexpanded, so the `[$`]` test
    catches it, and an unset variable expands to nothing."""
    from check_public_pii import _expand_vars
    vals = set(_expand_vars(word, env))
    return vals.pop() if len(vals) == 1 and not re.search(r"[$`]", next(iter(vals))) \
        else _UNKNOWN


# `cd X && cmd`: a failed cd stops the chain, so cmd runs only in X. Only `&&`, and a pipe
# inside such a chain (it binds tighter than `&&`), carry X forward; `;`, a newline, `||`,
# `&` and `)` return to the union of every directory seen. Before this, a script editing
# ANOTHER checkout's copy of a guard after `cd <worktree> &&` was blocked as if it edited
# this repo's (Nick approved, 2026-11-16; a replay of 39,816 past commands cleared 5 such
# blocks and blocked nothing new). A chain starts only at a cd that is certain to run in
# the shell itself: not right of `||` (it may be skipped), not in a pipe (a subshell). A
# command that may move the shell (popd, source, `.`, eval, ...) ends the chain. Review
# round 1, Codex F2 and Grok F1-F3.
_CHAIN_OPS = ("&&", "|", "|&")
_CERTAIN_BEFORE = (None, ";", "\n", "&&", "&")
_MOVES_SHELL = {"cd", "pushd", "popd", "source", ".", "eval", "builtin", "command", "exec"}
# An operand naming a place by history, not by path: `-`, an option, a directory-stack
# entry (`+1`, `-1`, `~1`, `~+1`) or OLDPWD (`~-`). It can name the starting directory,
# so it never starts a chain (review round 2, Codex F1 and Grok F1).
_NOT_A_PATH = re.compile(r"^(?:[-+]|~[-+0-9])")


def _following_ops(command: str) -> list:
    """The control operator after each simple command of `command` (None after the last),
    one to one with shell_tokens.simple_commands: the same boundary rule, a command ends
    at an operator once it has a word or a redirection."""
    from shell_tokens import tokenize as sh_tokenize
    ops: list = []
    content = False
    toks = sh_tokenize(command)
    k = 0
    while k < len(toks):
        t = toks[k]
        if t.kind == "op":
            if content:
                ops.append(t.text)
                content = False
        elif t.kind in ("redir", "word"):              # a redirection's target is a word:
            content = True                            # it changes nothing either way
        k += 1
    if content:
        ops.append(None)
    return ops


def _heredoc_files(cmd, dirs: list, words: list, written: dict | None = None) -> dict:
    """Files this command fills from a heredoc, by absolute path: `cat > f <<'X'`,
    `cat >> f`, `tee [-a] f <<'X'`. An append is judged as the file's current text plus
    the body. A target holding `$` or a backtick is keyed as spelled: the run that
    follows usually spells it the same way (`cat > $T <<X` then `python3 $T`), and
    _read_script looks it up by the same spelling (Fable round-2 P2: skipping it let
    that pair pass)."""
    bodies = [r.body for r in cmd.redirections
              if r.op.lstrip("0123456789") in ("<<", "<<-") and r.body is not None]
    lead = [w for w in words if not re.match(r"[A-Za-z_]\w*=", w)]
    head = os.path.basename(lead[0]) if lead else ""
    feeder = getattr(cmd, "fed_by", None)
    if not bodies and head == "tee" and feeder is not None:
        # `cat <<'X' | tee p.py`: the heredoc belongs to the cat that feeds tee (round-1
        # review, Grok P1).
        flead = [w for w in feeder.words if not re.match(r"[A-Za-z_]\w*=", w)]
        if flead and os.path.basename(flead[0]) == "cat" \
                and not [w for w in flead[1:] if not w.startswith("-")]:
            bodies = [r.body for r in feeder.redirections
                      if r.op.lstrip("0123456789") in ("<<", "<<-") and r.body is not None]
    if not bodies:
        return {}
    outs: list[tuple[str, bool]] = []
    if head in ("cat", "tee"):
        outs += [(r.target, r.op.lstrip("0123456789") == ">>") for r in cmd.redirections
                 if r.op.lstrip("0123456789") in (">", ">|", ">>") and r.target]
    if head == "tee":
        append = any(w in ("-a", "--append") for w in lead[1:])
        outs += [(w, append) for w in lead[1:] if not w.startswith("-")]
    body = "".join(bodies)
    files: dict = {}
    for target, append in outs:
        for d in dirs:
            full = os.path.abspath(os.path.join(d, os.path.expanduser(target)))
            # An append adds to what an earlier heredoc of this call wrote (round-1
            # review, Grok P1), else to what is on disk.
            files[full] = (_read_script(full, d, written) if append else "") + body
    return files


def bash_guard_writes(command: str, cwd: str = ".", _depth: int = 0,
                      _wide: bool = False) -> list[str]:
    """Guard files a Bash command would write, rename, delete or restore.

    Covers redirects, tee, sed -i, dd (via check_public_pii.extract_write_targets),
    cp/mv/install/ln destinations, rm/unlink/truncate, git checkout/restore/rm/mv,
    perl/ruby -i, and an interpreter script (inline, on stdin, or a file outside
    tools/) that names a guard path and calls a write. Command strings a shell runs
    (`sh -c`, stdin, `$( )`) are followed. Added 2026-10-01: Bash was outside this
    hook entirely, and a scratchpad patch script rewrote shell_tokens.py unapproved.

    `_wide` (2026-11-28, S9 package G). Off, each wide check below is skipped, but the
    pass is NOT main's code line for line: the ruled reliefs run in it too (D4: a tools/
    script of this repo's worktree is not read; D5: the shared _PyWrites folds f-strings
    and tempfile). Fable r2 F7, 2026-11-29, corrected the earlier "every line it runs is
    main's". On, it adds checks that can only find MORE guard writes; main() blocks when
    either pass finds one, so the hook's decision is this pass OR the wide checks:
      - N1/N12: a quoted bare guard name ('check_x.py', './check_x.py') in an INLINE
        program (heredoc, -c, stdin) or a heredoc-written script triggers the Python
        analysis. A script read from disk keeps main's pre-filter (restraint replay,
        2026-11-28: widening it for disk files blocked 608 runs of repo tools from
        linked worktrees).
      - N8: a bare guard name behind `./` is a bare name.
      - G3: a file filled from a heredoc earlier in the call (cat/tee, appends, a cat
        feeding tee) is judged from that text AND from the disk, a union.
      - Nested text ($( ), sh -c) is judged from every directory the walk resolved, as
        well as from the start.
    """
    from check_public_pii import (_SHELLS, _all_command_positions, _stdin_texts,
                                  command_assignments, extract_write_targets,
                                  scripts_run_by)
    from shell_tokens import simple_commands
    if _depth > 8:
        return []
    from shell_tokens import tokenize as sh_tokenize
    env = command_assignments(command)
    hits = [t for t in extract_write_targets(command, env)
            if _guarded_target(t, cwd, env, wide=_wide)]
    # Every directory a later Python program may run in: the start, plus each `cd` seen
    # (kept alongside the old ones, since a cd can fail). None: a cd we cannot resolve.
    cwds: list[str] | None = [cwd]
    written: dict = {}                                # wide only: heredoc-filled files (G3)
    expanded: set = set()                             # wide only: texts the shell expands
    try:
        literal = {t.text for t in sh_tokenize(command) if t.kind == "heredoc" and t.quoted}
    except Exception:
        literal = set()
    cmds = simple_commands(command)
    ops = _following_ops(command)
    if len(ops) != len(cmds):
        ops = [None] * len(cmds)                      # cannot align: no chains, the union
    chain: list[str] | None = None                    # set: the next command runs only here
    for n, (cmd, op) in enumerate(zip(cmds, ops)):
        here = chain if chain is not None else cwds
        certain = cmd.fed_by is None and (ops[n - 1] if n else None) in _CERTAIN_BEFORE
        lead = [w for w in cmd.words if not re.match(r"[A-Za-z_]\w*=", w)]
        if lead[:1] in (["cd"], ["pushd"]) and cwds is not None:
            to = _one_value(lead[1], env) if len(lead) > 1 else _UNKNOWN
            moved = None if _UNKNOWN in to else [
                os.path.abspath(os.path.join(c, os.path.expanduser(to))) for c in here]
            cwds = None if _UNKNOWN in to else list(dict.fromkeys(
                cwds + [os.path.abspath(os.path.join(c, os.path.expanduser(to))) for c in cwds]))
            if cwds is not None and len(cwds) > 8:
                cwds = None                           # too many places: the heuristic
            chain = (list(dict.fromkeys(moved)) if op == "&&" and certain and moved is not None
                     and cwds is not None and not _NOT_A_PATH.match(to) else None)
        else:
            moves = {os.path.basename(cmd.words[i]) for i in _all_command_positions(cmd.words)}
            chain = (chain if chain is not None and op in _CHAIN_OPS
                     and not moves & _MOVES_SHELL else None)
        # Wide only: nested text is also judged from each directory a cd moved to (main
        # judges it from the start cwd only); a union, so it can only add blocks.
        runs_in = list(dict.fromkeys([cwd] + (here or []))) if _wide else [cwd]
        # D7 / N19 (Nick 2026-11-29): a write is judged from the directories THIS command runs
        # in (a certain `cd X &&` chain, else every directory seen), not only the start:
        # `cd output && cp /tmp/x ../tools/check_y.py` passed main. Main's pass keeps the start
        # cwd, and the decision is the OR of both. Not runs_in: after a certain `cd W &&` the
        # start is not where the command runs (replay 1: `cd <worktree> && cp x tools/` read
        # as main's tools/).
        op_dirs = (here or [cwd]) if _wide else [cwd]
        if _wide:
            from shell_writes import simple_command_write_targets
            hits += [t for t in simple_command_write_targets(cmd, env)
                     if any(_guarded_target(t, c, env, wide=True) for c in op_dirs)]
        for inner in cmd.subs:
            for c in runs_in:
                hits += bash_guard_writes(inner, c, _depth + 1, _wide)
        words = cmd.words
        filled = _heredoc_files(cmd, here or [cwd], words, written) if _wide else {}
        if filled:
            written.update(filled)
            if any(r.body is not None and r.body not in literal and re.search(r"[$`]", r.body)
                   for r in cmd.redirections):
                expanded.update(filled.values())      # the shell rewrites $ and ` first
        for i in sorted(_all_command_positions(words)):
            name = os.path.basename(words[i])
            rest = words[i + 1:]
            paths: list[str] = []
            # (path, directory) pairs: a copy's destination depends on whether it is a
            # directory WHERE the command runs, so each path is judged only from the directory
            # it was read in (replay 2: `cp a b .` in a scratch dir since deleted kept '.' as a
            # file name, which then read as the main checkout's root).
            pairs: list[tuple[str, str]] = []
            if name in ("cp", "mv", "install", "ln", "gcp", "gmv"):
                # D7 / N19: a copy's destination directory is read where the command runs
                # (op_dirs; [cwd] in main's pass, so main is unchanged).
                pairs = [(q, c) for c in op_dirs for q in _copy_like_paths(name, rest, c)]
            elif name in ("rm", "unlink", "truncate", "shred"):
                paths = _non_options(rest)
            elif name == "git":
                # Global options come first (`git -C . restore`, `git --no-pager
                # checkout`: Grok review of 2ffecb1, F1).
                g = git_subcommand(rest)[0]      # one definition, in shell_writes (S14)
                if rest[g:g + 1] and rest[g] in ("checkout", "restore", "rm", "mv", "stash"):
                    paths = _non_options(rest[g + 1:])
                paths += git_output_targets(rest)[0]     # --output X writes X (Codex r1 F1)
            elif name in ("perl", "ruby") and any(a.startswith("-i") or a.startswith("-pi")
                                                  for a in rest):
                paths = _non_options(rest)
            # D7 / N19: each operand from the directories this command runs in.
            pairs += [(p, c) for c in op_dirs for p in paths]
            hits += [p for p, c in dict.fromkeys(pairs)
                     if _guarded_target(p, c, env, wide=_wide)]
            # env: a variable-held string runs too (`c='rm ...'; eval "$c"`, Grok
            # review of 2ffecb1, F3).
            for text in scripts_run_by(cmd, i, env):
                for c in runs_in:
                    hits += bash_guard_writes(text, c, _depth + 1, _wide)
            # `bash patch.sh` and `source patch.sh`: the file's commands run too
            # (Grok reviews of 88db514 F3 and 2ffecb1 F4).
            scripts = (_shell_script_files(rest) if name in _SHELLS
                       else rest[:1] if name in ("source", ".") else [])
            for script in scripts:
                for c in here or [cwd]:               # the directory a cd moved to
                    hits += bash_guard_writes(_read_script(script, c), c, _depth + 1, _wide)
                    if _wide:                         # G3: the heredoc text too (a union)
                        text = _read_script(script, c, written)
                        if text != _read_script(script, c):
                            hits += bash_guard_writes(text, c, _depth + 1, _wide)
            if _INTERPRETER.match(name):
                texts = list(_stdin_texts(cmd))
                disk: list = []                       # script sources read from disk
                # Bash expands $ and backticks in an unquoted heredoc, a here-string and
                # -c, so a program from there is analysed only if it has none. A heredoc
                # whose delimiter was quoted is literal (the tokenizer's own flag).
                expandable = [t for t in texts if t not in literal]
                argv = ["-"] + rest                   # what sys.argv will hold
                skip = False
                for k, a in enumerate(rest):
                    # -c, or a cluster ending in it (`python3 -uc`, `perl -pe`):
                    # Grok review of b9cc6a5, F4.
                    code_flags = "c" if name.startswith("python") else "ceE"  # python -E is a flag
                    if a[:1] == "-" and a[1:2] != "-" and a[-1] in code_flags \
                            and not (name.startswith("python") and a[1:2] in "WX") \
                            and k + 1 < len(rest):
                        texts.append(rest[k + 1])
                        expandable.append(rest[k + 1])
                        argv = ["-c"] + rest[k + 2:]
                        break
                    if a == "-m":
                        break
                    if skip:
                        skip = False
                        continue
                    if name.startswith("python") and a in ("-W", "-X"):
                        skip = True                   # its value is not the script
                    if a == "-":
                        argv = rest[k:]
                        break
                    if not a.startswith("-"):
                        disk += [_read_script(a, c) for c in here or [cwd]]
                        if _wide:                     # G3: the heredoc text too (a union)
                            texts += [_read_script(a, c, written) for c in here or [cwd]
                                      if _read_script(a, c, written) != _read_script(a, c)]
                        argv = rest[k:]
                        break
                py_argv = [_one_value(w, env) for w in argv] if name.startswith("python") \
                    else None
                # Inline programs and heredoc-written scripts get the wide pre-filter; a
                # script read from disk keeps main's (texts vs disk).
                if any(_script_rewrites_a_guard(
                        t, c, None if here is None or t in expanded
                        or t in expandable and re.search(r"[$`]", t) else py_argv,
                        wide=_wide and t not in disk)
                        for t in texts + disk for c in (here or [cwd])):
                    hits.append(f"{name} script naming a guard path")
    return list(dict.fromkeys(hits))


def main() -> None:
    # Fail open on anything malformed: a guard that crashes blocks all work.
    p = read_payload()
    if not p.ok:
        sys.exit(0)

    if os.environ.get(OVERRIDE_ENV):
        sys.exit(0)

    if p.tool_name == "Bash":
        ti = p.data.get("tool_input") if isinstance(p.data, dict) else None
        command = ti.get("command", "") if isinstance(ti, dict) else ""
        if not isinstance(command, str) or not command:
            sys.exit(0)
        # Approval is visible in the command itself, so the transcript records it.
        if approved_in_command(command):
            sys.exit(0)
        cwd = p.data.get("cwd") or os.getcwd()
        cwd = cwd if isinstance(cwd, str) else "."
        try:
            hits = bash_guard_writes(command, cwd)          # main's judgement, unchanged
        except Exception as e:                    # fail open, like every other path
            print(f"check_guard_edit_approval.py error (allowing): {e}", file=sys.stderr)
            hits = []
        # The wide checks (2026-11-28, S9) can only ADD a block: the decision is main's
        # decision OR theirs. An error in them leaves main's decision standing.
        try:
            hits = list(dict.fromkeys(hits + bash_guard_writes(command, cwd, _wide=True)))
        except Exception as e:
            print(f"check_guard_edit_approval.py wide check error (main's verdict "
                  f"stands): {e}", file=sys.stderr)
        if hits:
            print(MESSAGE.format(path=", ".join(hits), env=OVERRIDE_ENV), file=sys.stderr)
        sys.exit(2 if hits else 0)

    if p.tool_name not in ("Write", "Edit", "MultiEdit"):
        sys.exit(0)

    path = p.file_path
    cwd = p.data.get("cwd") if isinstance(p.data, dict) else None

    try:
        guarded = is_repo_guard(path, cwd if isinstance(cwd, str) else "")
    except Exception as e:                        # fail open, like every other path
        print(f"check_guard_edit_approval.py error (allowing): {e}", file=sys.stderr)
        sys.exit(0)
    if not guarded:
        sys.exit(0)

    print(MESSAGE.format(path=path, env=OVERRIDE_ENV), file=sys.stderr)
    sys.exit(2)


if __name__ == "__main__":
    main()
