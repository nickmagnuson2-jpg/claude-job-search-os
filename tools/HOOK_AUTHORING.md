# Authoring a `check_*.py` Bash/Write hook

**IMPORT the payload intake. Do NOT copy it.** Every hook starts the same way:

```python
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hook_runtime import read_payload  # noqa: E402

def main() -> None:
    p = read_payload()
    if not p.ok:
        sys.exit(0)          # YOUR policy: 33 of 33 hooks fail open; say so explicitly
    command = p.command      # or p.file_path / p.content / p.tool_name / p.tool_input
```

`tools/hook_runtime.py` owns the bounded read, the parse, and the field extraction --
mechanism every consumer wants the same answer to. Your hook owns what counts as a
violation and what to do with an unreadable payload -- policy, which differs per hook
and stays here.

**Why this is not a style preference.** Measured 2026-09-07: 33 of 41 hooks had their own
copy of this intake, in 13 variants that were one design implemented 13 times with
different subsets of the necessary features -- 32 of 33 with no bounded read (one had
already caused a live 300-second hang), 30 of 33 with no recursion guard. The variation
carried bugs, not meaning. An import cannot drift from its source; "keep 33 copies in
sync" is prose, and CLAUDE.md's enforcement-tier rule says prose converts at zero.

**Reading a field off a payload whose `.ok` is False RAISES.** That is deliberate: it makes
your `if not p.ok` line change behaviour instead of being decorative, so a mutation pass can tell
whether you actually handled the case. Do not work around it by reading `.data` directly.

**If your test copies the hook to a tmp dir** (the table-injection pattern in
`test_check_banned_phrase.py`), pass `env={**os.environ, "PYTHONPATH": str(SCRIPT.parent)}`
to the subprocess, or the sibling-directory import cannot resolve and every case in that
test fails for a reason unrelated to what it is testing.

---

The rest of this document is about the FP surfaces and the checklist. It bakes in the blind-spot class
that bit `check_bare_python.py` twice on 2026-06-02 (command-position-not-substring
family — see `memory/feedback_command_hook_match_position_not_substring.md`). Adapt the
MATCHER snippets below — those are policy and are meant to be written per hook — fill the
TODOs, and do NOT skip the smoke step. Nothing above the line is copyable: the intake is
imported, and the literal-stripping lives in `hook_command_lint.strip_literals`.

## The failure class this prevents

A command-detection hook scans the **raw command string** — which includes
arguments, quoted strings, grep patterns, commit messages, and heredoc bodies. A
naive `\btoken\b` match fires on the token wherever it appears, not only where
it's actually *invoked*. The cost of a false-positive BLOCK is high: it blocks
your own correct work (a grep, a commit) with no recourse but to reword.

Three blind spots, each found one shape at a time:
1. **Substring** — `python-dateutil`, `python.md` (fixed by a command-position anchor + negative lookahead).
2. **Quoted literal** — `grep "Bash(python "` (the `(` looks like shell grouping but is inside a string; fixed by stripping quoted spans).
3. **Heredoc body** — `git commit -F - <<'EOF' … python … EOF` message bodies (FIXED 2026-06-05: `tools/hook_command_lint.py` strips heredoc bodies — quoted-delimiter heredocs fully, unquoted ones only when they hold no `$()`/backtick so a real substitution is still caught).

**All three live in one shared module now: `tools/hook_command_lint.py` (`strip_literals`).** Do NOT re-implement the strip logic per hook — that drift is what caused this family's 4th/5th fires (the fix landed in one hook's copy, not the other's). Import the shared function.

## Two kinds of hook — classify BEFORE you scaffold

Everything above is about **command hooks** (PreToolUse on `Bash`), whose false-positive
surface is *command position*. A **content hook** (PreToolUse on `Write|Edit`) has a
completely different false-positive surface: **path scope**. Scaffolding a content hook
from the command-hook checklist gets you a correct matcher pointed at the wrong files.

| | Command hook (`Bash`) | Content hook (`Write|Edit`) |
|---|---|---|
| Scans | the raw command string | the file content + target path |
| FP surface | token appears but is not invoked | **path glob catches files it must not judge** |
| Canonical trap | `grep "python "` | its own test fixtures |

**A content hook MUST exclude its own fixtures, or it makes the suite unrunnable.** A hook
scoped to `output/<slug>/*prep*.md` also matches `tests/fixtures/w4/output/acme-corp/081026-prep.md`
— a file that contains the broken pattern *on purpose* — and `output/analysis/` specs that
quote the format as prose. Without those exclusions the W4 suite would not have run at all.
Origin: 2026-08-12, `check_prep_doc_format.py`; see
`memory/feedback_hook_fp_surface_depends_on_hook_type.md`.

**Fire only when the content is complete enough to judge.** A content hook that trips
mid-authoring blocks the author from reaching a valid state. `check_prep_doc_format.py`
fires only when BOTH proof lines are present, so a half-written doc is never blocked.

## Step 0 — probe the capability before designing around it

Before writing a hook that depends on a tool flag, an exit code, or an output field,
run the thing and read what it actually emits. A capability assumed from a docstring is
the same class of error as a claim asserted from memory: the docstring of
`check_no_confabulation.py` still advertises an uncited-number warn that **no code
implements**, and a reader would reasonably conclude the extension had shipped.
Per `memory/feedback_guard_must_hard_abort_on_empty_input.md`.

## Step 0b — before an EXEMPTION or false-positive fix (2026-10-21)

Two hook fixes on 2026-10-20/21 took about fifteen hours of review and mutation rounds
between them. Three rules would have cut most of it:

1. **Write the bar first.** State the threat model the hook serves (accidental or
   deliberate), what a finding must show to count, and when review stops. Quote the
   hook's own contract if its docstring has one. `tools/codex_verify.py` refuses a review
   of guard infrastructure without `--bar`. A reviewer asked to find bypasses with no
   stopping rule always finds one.
2. **Measure the real cases, then build only for them.** Replay history and list the
   false positives the fix must clear. Then switch each candidate feature off in turn
   and count what it alone clears. Delete anything that clears nothing, because it
   fails closed anyway, and every unused feature is a way to fool the hook (9 of 13
   features were unused on 2026-10-21; measurement and replay in
   `output/analysis/sealed-read-patch-102026/guard-edit-replay.json`, commit c914c43). Keep it as simple as possible without losing
   function.
3. **An exemption that judges code uses an allow-list, never a deny-list.** List the
   few modules, builtins, calls and paths that are allowed, and refuse everything else.
   A list of dangerous names lost every review round on both hooks. It was relearned on
   the second hook the same day.

## Checklist

- [ ] **Name the adversary and its bypass paths before claiming what the guard stops.** If
      the actor being checked is the agent, list what it can do to the guard: edit its code,
      remove its settings entry, skip it (`--no-verify`), or reach the protected action another
      way (another tool, an API, `sed -i` or `rm` on a read-only file in a writable folder).
      If any path works, call it a tripwire in the docs, or move the authority out of the
      agent's reach. Applies to any protection, not only hooks: a file permission was
      described as stopping writes when it did not.
      (`feedback_a_guard_against_the_agent_must_remove_a_capability.md`)
- [ ] **Classify the hook first** — command-scanner or content-scanner? Use the matching
      FP discipline (command position vs path scope). Content hooks: exclude `tests/` and
      any spec/analysis directory that quotes the pattern as prose.
- [ ] **Content hooks: test the real entry point, not just the helper.** A guarantee the
      CLI advertises needs a test that RUNS the CLI and content-scans its output. A 53-test
      suite stayed green while a mutant dropped the output filter in `main()`, because every
      test called the helper directly. Never emit a hardcoded "guarantees" block — that is
      self-attestation, not evidence. (`feedback_guard_tests_must_cover_shipped_surface.md`)
- [ ] **Run one mutation pass per advertised guarantee.** Break the behavior on purpose and
      confirm a test fails. Two of eighteen mutants survived a 124-test suite because every
      assertion checked internal consistency rather than coverage of known-present items.
      **A hand mutation must purge bytecode when it restores.** CPython accepts a cached `.pyc`
      when the source's size and mtime (whole seconds) match. A same-length mutant restored
      within the same second leaves a `.pyc` that still matches, so the next run executes the
      mutant while the file on disk reads correctly. In the `finally` that restores the file,
      delete `<dir>/__pycache__/<module>.*.pyc`, or run every hand check and the suites after it
      with `PYTHONDONTWRITEBYTECODE=1`. Prefer `tools/mutation_check.py`, which restores for you.
      Treat any verdict from a run that may have loaded a stale `.pyc` as void: a KILLED may be
      the mutant failing, and a SURVIVED may be a mutant that never loaded. (Fired twice: a
      full-suite failure hours after a restore, and a voided suite run on 2026-11-05.)
- [ ] **When a mutant SURVIVES, check reachability before blaming the test.** A guard can
      survive because the condition it checks cannot occur from the entry point — an upstream
      filter already prevents it. That guard is defence-in-depth against a future edit, and it
      is untestable through the CLI by construction. Extract it to a named function and unit-test
      it directly with a deliberately bad payload (plus one clean payload, so the fix for a
      narrowing is not an over-broad widening). Diagnose in this order: weak assertion →
      self-consistency-not-coverage → **unreachable** → equivalent mutant, and only conclude
      "equivalent" last. (2026-08-16, `blind_view.py`: a leak assertion killed 0 of 14 tests
      when removed, while its two sibling guards killed 10 and 1.)
- [ ] **Extractors: assert that named known items ARE captured, and near-misses are not.**
      Self-consistency is not coverage — a detector can be perfectly consistent about the
      39 lines it sees and silently miss the 201 it does not.
- [ ] **Every cap reports its own drop.** A `slice()`, `head`, `LIMIT` or top-N over a set of
      findings, claims or files must print both counts, eligible and processed, into its own
      output. A truncation that does not announce itself reads as full coverage.
      (`feedback_a_silent_cap_reads_as_full_coverage.md`)
- [ ] **Anchor the token to command position** — start, or after a separator (`|`, `;`, `&`, `(`, newline), with optional leading `VAR=val`. Never a bare substring.
- [ ] **Strip quoted literals before matching** so a boundary char inside a string isn't read as shell syntax.
- [ ] **Negative lookahead** for adjacent word chars / `.` / `-` so prefixed names (`python3`, `python-dateutil`, `python.md`) stay clean.
- [ ] **Exclude backtick as a boundary** — `` `token` `` in prose/markdown is inline code, not command substitution; `$(...)` is already covered by `(`.
- [ ] **Take the payload from `hook_runtime.read_payload()`** -- never a private
      `json.load(sys.stdin)`. See the top of this file. A hand-rolled intake is how 32 of 33
      hooks ended up without a bounded read.
- [ ] **Fail open** on bad JSON / empty command (exit 0) -- and write the `if not p.ok`
      branch explicitly, because that is policy and only you know whether your hook wants
      fail-open or fail-conservative (`check_draft_voice.py` wants the latter).
- [ ] **Wiring a gate needs TWO measurements, not one. Restraint AND mutation.** Restraint is
      "does it fire on legitimate work", measured by replaying real history through it (extract
      historical tool calls from `~/.claude/projects/<project>/*.jsonl`, feed each as a hook
      payload, count exit-2s). Mutation is "is its own verdict logic decorative". **They fail
      independently and a rigorous measurement of one is not evidence for the other.** On
      2026-09-06 two gates were wired on a 12,990-call restraint replay alone (1 block and
      21-of-37, all true positives) while the precondition requiring the mutation half sat in a
      comment in `tests/scripts/test_no_silent_failures.py` and went unread until afterwards.
      Mutation came back clean, so nothing broke and the sequence was still wrong. Say the
      sentence before wiring: *this measures X, the decision needs X and Y.*
- [ ] **A test can be structurally incapable of seeing the guard it targets. Check the input, not
      the assertion.** If the chosen input would produce the expected result ANYWAY, for a reason
      unrelated to the guard, the real code and the mutant genuinely agree and no assertion is
      strong enough. Two live instances, both 2026-09-06/07: a length-ceiling test whose long
      input also matched no pattern, so both returned False for different reasons; and a
      clean-path test in `check_banned_phrase` that was unreachable with the live table fixture,
      because `scope_covers()` returns True for every "all"-scoped row so the row set is never
      empty. The first needs a different input, the second a different FIXTURE. Distinguish this
      from a weak assertion (`assert not x` where the mutant returns `None`), which IS fixed by
      tightening to `is False` — the two look identical and take opposite fixes. Mechanical test,
      cheaper than reasoning: delete the guard, run the test, confirm it dies. Per
      `feedback_a_test_whose_input_fails_twice_cannot_see_its_target`.
- [ ] **Tests written in the same sitting as the code cover what you were thinking about, not
      what is risky. Test every return value and every error path, and assert on the error
      MESSAGE, not only the exception type.** When a guard raises and deleting it would still
      raise by a different route, a test that checks only the exception type passes either
      way. This is not the input-blindness case above: there the input never reaches the guard
      and needs a new input; here the guard is reached, so the assertion must say which raise
      happened. Treat a surviving mutant as a missing test before treating it as an allowlist
      entry. (2026-09-06/07: 12 survivors in a 20-test suite and 12 of 26 in a 49-test suite,
      all in dispatch, return values or messages. `feedback_guard_tests_must_cover_shipped_surface.md`)
- [ ] **BLOCK (exit 2) only for unambiguous, single-correction violations** (per `feedback_warn_vs_block_hook_design.md`). PreToolUse WARN-via-exit-0+stderr is NOT surfaced by Claude Code — a true "warn" is invisible, so a real warning must be exit 2 with a corrective message, reserved for cases that always fail anyway. **The exception, and it is a real one: on `UserPromptSubmit`, stdout IS the injection channel, so exit 0 DELIVERS.** That is the correct home for a reminder that must not block — the surface did not exist in this repo until `check_status_query_verification.py` (2026-09-07), and it is now the fourth option alongside Stop, pre-commit and a skill step. Do not generalise it backwards: on PreToolUse, exit 0 plus stderr still reaches nobody.
- [ ] **Distinguishable block message** — make the BLOCKED line specific enough that a transcript scan can tell a true catch from a false-positive.
- [ ] **Log false-positives manually — this is the ONLY telemetry path for them.** Auto-capture cannot see or classify a hook block: a block is intent-ambiguous (a correct catch vs a wrong block look identical, and only the agent in-context knows which). The PostToolUse auto-logger is blind to PreToolUse blocks entirely; the transcript-scan backfill miscounts a false-positive as another occurrence of the thing being blocked. So if a hook blocks work you believe is legitimate, log it *at that moment*: `PYTHONIOENCODING=utf-8 python3 tools/friction_log.py append` with the hook's file name and the reason; write the reason, starting with `FP:`, to a file first and pass it by file (this file holds a function definition, so it cannot show the file form; see `docs/tools-reference.md`). A distinct nature keeps it separate from the true-positive row. Origin: 2026-06-02 #4 investigation. **PARKED — auto-logger PreToolUse-block blindness. REOPEN gate: if a buggy hook is discovered late because its false-positives were invisible/miscounted in the ledger, build a stderr FP-logging hint for BLOCK-tier hooks.**
- [ ] **A wait loop, retry or guard must not be able to satisfy its own exit condition.** A hook
      can fire on prose that quotes its own pattern; a poll can be satisfied by its own side
      effect (a loop waiting for a file that its own first iteration writes, a grep for a marker
      that the check itself prints). Before trusting the exit, name what else could make it
      true. macOS `pgrep` already excludes itself and its ancestors by default (`-a` turns
      that off; `man pgrep`), so a plain `pgrep -f` check does not match the shell running it.
      (`feedback_a_poller_must_not_match_itself.md`)
- [ ] **Write the test file** with BOTH block cases AND clean cases — including token-in-quoted-pattern and token-in-heredoc.
- [ ] **Smoke it live** before trusting it: pipe a real payload through, and run the actual command you expect to be clean (e.g. the grep you'll use to verify the sweep). Unit tests use inputs you chose; smoke surfaces the input shapes you didn't imagine (`feedback_smoke_test_catches_unit_test_blind_spots.md`).

## Canonical detection snippet

```python
import os
import re
import sys

# Shared literal-context stripping (quoted spans + heredoc bodies). Single source
# of truth — never re-implement per hook (that drift caused the 4th/5th fires).
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hook_command_lint import strip_literals  # noqa: E402

# Command boundary = start | newline | separator. Backtick EXCLUDED (inline code).
TOKEN = re.compile(r"(?:^|[\n;&|(])\s*(?:\w+=\S+\s+)*TODO_TOKEN(?![\w.\-])")

# match on:  TOKEN.search(strip_literals(command))
```

## Canonical test parametrize

```python
@pytest.mark.parametrize("command", [
    "TODO_token foo",                 # command position
    "ls; TODO_token x",               # after separator
    'echo "$(TODO_token x)"',         # cmd-subst inside double quotes (still real)
])
def test_blocks(command): assert _run(command) == 2

@pytest.mark.parametrize("command", [
    'git commit -m "fix TODO_token bug"',   # word in commit message
    "grep TODO_token f",                    # word as grep pattern
    'grep "X(TODO_token " dir/',            # boundary char INSIDE a quoted pattern
    "rg '(TODO_token' src/",                # boundary char inside single quotes
    "git commit -F - <<'EOF'\nTODO_token in a message body\nEOF",  # heredoc body
])
def test_allows(command): assert _run(command) == 0
```

## Exemplar

`tools/check_bare_python.py` + `tests/scripts/test_check_bare_python.py` are the
live reference — command-position regex, the shared `strip_literals()` import, and
the full clean/block parametrize including the quoted-pattern and heredoc-body
cases. The strip logic itself lives in `tools/hook_command_lint.py` with its own
unit tests (`tests/scripts/test_hook_command_lint.py`). Copy from there.
