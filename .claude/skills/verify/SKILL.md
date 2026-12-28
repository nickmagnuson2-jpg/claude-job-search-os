---
name: verify
description: Run second models (Codex, plus Grok and Fable) against work that matters and land the result where something reads it. Use when verifying a plan, a handoff, a build log, or a large code change before pushing; when a push is blocked by the cross-model gate; when a finished document for a named reader (a take-home, brief, deck, page or cover letter) needs an accuracy, usefulness and confidentiality review (tools/reader_review.py); or when the user says "verify this", "have codex check this", "validate this with codex", "second opinion". Also covers the diverge mode for an independent take on a goal.
---

# /verify

Values reach commands only by file: write each value to a file with the Write tool, at a path you choose yourself that uses only letters, digits, `.`, `_`, `-` and `/` and is never made from the value; run `PYTHONIOENCODING=utf-8 python3 tools/outside_text.py value-path` followed by that path, then put the path it prints where a command shows `<file:NAME>`, keeping the surrounding double quotes exactly as written.

A second model finds what the author cannot see. Measured across four real runs on
2026-09-02 and 2026-09-03, Codex found something Claude had missed **every time**:
three P0s in a plan; a counterexample that broke a framing already built into a shipped
tool; a silent-loss defect that the *fix* for a silent-loss defect had rebuilt and that
was losing roles live; and four wrong claims in an analysis about to be reported as fact.

## Pick the mode first — they have OPPOSITE information rules

| Mode | Use for | What it gets |
|---|---|---|
| `verify` (default) | Checking work that exists: a diff, a plan, an analysis, a claim set | The diff, your numbered claims, your known errors, any prior report |
| `diverge` | An independent answer to the same goal | The goal ONLY. Diff and claims are structurally withheld |

**Do not use `verify` when you want independence.** An agent that has seen the artifact
anchors to it even when told not to, and the contamination is silent: the output looks
independent while drifting toward what it saw. `diverge` refuses to assemble the diff or
the claims so that cannot happen by oversight.

## Running it

Every value below is text you choose, so each one goes by file: the `target` file holds what to verify
(for example the name of a fix and the system it touches), each `path` file holds one repository path,
each `claim` file holds one claim the work makes, the `known_errors` file holds the mistakes already
found in earlier passes, and the `prior` file holds the path of an earlier report.

```bash
PYTHONIOENCODING=utf-8 python3 tools/codex_verify.py --target "$(cat -- <file:target>)" --paths "$(cat -- <file:path_one>)" "$(cat -- <file:path_two>)" --claim "$(cat -- <file:claim_one>)" --claim "$(cat -- <file:claim_two>)" --known-errors "$(cat -- <file:known_errors>)" --prior "$(cat -- <file:prior>)"
```

`--print-only` assembles the prompt without spending a run. `--mode diverge` for the
independent form.

**A reviewer that is not installed is skipped, said so, and the step continues.** When the
model's CLI is missing (a user with no Codex or Grok), `codex_verify.py` prints
`skipped: no key for <provider> (<model>)` and exits 6, writing no ledger row. Tell the user that line,
run the next model in the step, and never report the skipped one as a clean review. A
push the gate qualifies still needs its required families; a skip does not count as one.

**Reviewing a plan before any code exists:** omit `--paths`. A verify run refuses a tracked path
with no diff (and an untracked or missing one), because the ledger would record it as reviewed
when no diff was sent; gitignored files are exempt. Inline the plan text in `--target`. Naming
files there only asks the reviewer to open them: the tool does not attach them or record that
they were read, and the sandbox denies the private and gitignored trees outside `output/`. Put
anything the review depends on in `--target` itself.

## Guard changes: state the bar first (`--bar`, required)

When `--paths` touch guard infrastructure (`tools/check_*.py`, `shell_tokens.py`,
`hook_runtime.py`, `hook_command_lint.py`, `.claude/settings*.json`), `codex_verify.py`
refuses with exit 4 unless `--bar` states, in at least a sentence, the threat model the
guard serves, what a finding must show to count, and when the review stops. The bar is
sent to the reviewer. Quote the guard's own contract if its docstring has one.

The `bar` file holds that text, for example: the guard's own contract, what a finding must show,
and the round on which to stop. Pass it by file:

Add `--bar` and the file form to that command:

```bash
PYTHONIOENCODING=utf-8 python3 tools/codex_verify.py --target "$(cat -- <file:target>)" --paths "$(cat -- <file:path_one>)" --bar "$(cat -- <file:bar>)"
```

Why it is a gate: on 2026-10-20/21 one hook fix took ten review rounds with no stated
bar, and the next converged in two once the bar was written down. A reviewer asked to
find bypasses with no stopping rule always finds one. Codex refuses bypass-hunting prompts
under OpenAI's cyber filter, but answers the same review framed as correctness and
regression against the stated bar. Guard changes need an OpenAI review AND an xAI review to
clear the gate (`cross_model_gate.py` counts model families), so outside an active review
exception (below), Fable alone does not.

**Active review exceptions (read the gate, not this file):** the gate can let Fable, the
author's own family, fill review slots for a dated window after an owner ruling. Each
window is a constant in `tools/cross_model_gate.py`: `FABLE_STANDIN_UNTIL` (Fable fills
one slot; at least one family outside Anthropic is still needed) and `FABLE_SOLE_UNTIL`
(Fable fills every slot, and each push it clears is recorded in the sole ledger). This
file never types their dates. To see which are active today, read those constants or the
`GATE:` line `codex_verify.py` prints; when the two disagree with this text, the gate is
right. Origin: skills-maintenance row SM-25 (the banner and the gate disagreed;
occurrences 6). A test (`tests/scripts/test_skill_mandatory_steps_l5.py`) fails when a
new `*_UNTIL` constant is not named here.

## Reader review: a finished document someone will read

For anything built for a reader, read `output/<slug>/BUILD-LOG.md` Phase 0 first and pass
`--gate <path>`: it fills `--reader` and `--purpose` from the log and refuses a log whose
`reader` or `value_item` is blank. If no log exists, that is the first finding
(`framework/artifact-workflow.md` step 6).

For a page, brief, prep pack or take-home written FOR A NAMED READER, do not hand-build the
prompt. `tools/reader_review.py` renders the document (HTML: the rendered text with hidden and
collapsed content included, plus light-mode screenshots at the page's measured height; Markdown:
text as-is) and runs Codex, Fable and Grok in parallel on three questions: **Q1 accuracy**
(against `--source-dir` if given), **Q2 usefulness to this reader**, **Q3 confidentiality**
(only what `--protect` names; skipped explicitly when omitted). Grok gets text only.

```bash
PYTHONIOENCODING=utf-8 python3 tools/reader_review.py "$(cat -- <file:html_path>)" --reader "$(cat -- <file:reader>)" --purpose "$(cat -- <file:purpose>)" --protect "$(cat -- <file:protect>)" --source-dir "$(cat -- <file:source_dir>)" --known-errors "$(cat -- <file:known_errors>)"
```

Each value goes in its own file. The `html_path` file holds `output/<slug>/<file>.html` and the `source_dir` file holds `output/<slug>/research`. Example values: reader `Director of Operations at a mid-size manufacturer`, purpose `how to set up a monthly operating review`, protect `internal figures from past employers of the author`.

`--dry-run` prints the prompt and plan. Inputs land in `output/analysis/reader-review-inputs/`,
reports in `output/analysis/MMDDYY-<model>-<slug>-reader-review.md`. Pair it with one
`--mode diverge` run on the reader's goal (artifact withheld) to see what the page missed.

## What to feed it — this is the part that decides whether the run is worth anything

Ranked by measured value:

1. **Numbered claims** (`--claim`, repeatable). The single biggest lever. "What do you
   think of this framing?" returns thoughtful agreement, which is worth nothing;
   *"here are my seven claims, say which are wrong"* corrected four of them.
2. **Your own known errors** (`--known-errors`). Counter-intuitive and the highest-value
   ingredient found so far: telling it what you already got wrong lets it identify which
   of your *surviving* conclusions rest on contaminated evidence. That is the finding
   you cannot generate yourself.
3. **The diff** (`--paths`). Scoped to the changed paths, never the whole repo — a
   larger payload buries the signal. Above 800 lines in several files the call is
   refused and prints one command per group of files that fits; send them all.
4. **The prior report** (`--prior`). Makes it check whether what it raised was actually
   fixed, rather than re-deriving it.

## Two questions that go in EVERY target, not just correctness ones

Correctness questions ask "is this right." These two ask "is this the right shape,"
and the answer compounds instead of decaying. Both earned their place on 2026-09-07,
in the same run, on a 39-line hook fix.

**1. What is now redundant, and what shape would let some of this be deleted?**

A fix that makes the code simpler retires debt; a fix that only adds a branch creates
it. Mutation testing cannot ask this question, because no mutant proposes a better
design. Cross-model review can, and it is nearly free to ask since the model has
already read the file.

Measured that day: `tools/check_save_claims.py` had accumulated FOUR separate
mechanisms answering one question, "does this token name a real file in a root other
than the obvious one" (`resolve`, `peer_repo_hit`, `memory_tier_hit`, and an
`os.walk` basename search). Each arrived as a separate fire-response with its own
guards, its own tests, its own mutation round. Four of the six commits on that file
are fixes to that one class. The simpler shape is one list of candidate roots, which
would DELETE two functions rather than add a third.

It was not built then, and on 2026-10-21 the next false positive added a fifth
mechanism (`skill_dir_hit`). The same day all five became one `candidate_paths` list
checked with a single `is_file`: four helpers replaced by two, 64 lines net removed, and an
open P1 (a directory named like a file passed the direct check) fixed in the same
place. A replay over 2,374 real messages changed no verdict.

**2. What is the most upstream mechanism this defect comes from, and would fixing it
there eliminate the downstream fixes?**

Take the deepest fix available, not the cheapest one that closes the ticket. The test
is not "does this stop the bug" but **"does this make the NEXT bug of this class
cheaper or impossible."**

Worked example from the same run: codex found that a relative `CLAUDE_PROJECT_DIR`
produced a nonsense memory-tier slug. The cheap fix was to canonicalize inside the
one function it flagged. The upstream fix was that `root` was never canonicalized at
its point of derivation, and FOUR resolvers consume it, all wrong for the same reason
on a relative root. One `project_root` at the single point of derivation fixed them
together and left nothing to remember at the call sites.

**The distinction that keeps this from becoming its own complexity: extract
MECHANISM, never POLICY.** Reading stdin safely, canonicalizing a root, finding the
target paths, emitting a verdict, all identical across 41 hooks, are mechanism and
belong in one tested module. What counts as a violation is policy, different in all
41, and belongs in the hook. A shared judgment layer would be the same mistake one
abstraction higher.

Ask both questions even when the change is small. The 39-line fix above is what
surfaced a 9,465-line duplication problem.

## The sandbox — do not loosen it

`--sandbox workspace-write` is a **local execution policy** on shell commands the model
runs on this machine. Write access buys exactly one thing: Codex writing its own report,
because `-o` captures the closing chat message and **not** the artifact.

Its price is isolation from the network and the user session. On 2026-09-02 its *lead*
finding was "automation is off, launchctl returned zero jobs" — **false**, an artifact of
its own sandbox, stated first, with cited evidence, in a register indistinguishable from
its true findings.

The fix is **not** `danger-full-access`, which would hand an external model unrestricted
shell to buy a `launchctl` reading. `codex_verify.py` runs the environment probes **here,
in the real shell**, and pastes the answers in as established facts. Never remove that.

**Standing calibration: discount its ENVIRONMENT claims, never its code reasoning.**
Asymmetric, and measured twice.

## Never `--with-api-key`

The ChatGPT subscription grants **zero** API credits; that flag switches to separate
pay-as-you-go billing on top of it.

## Where the output goes

Every run appends a row to `tools/.cross-model-ledger.jsonl`, which has two real readers:

- **`tools/cross_model_gate.py`** — the pre-push gate. A push carrying a governed
  document, a wired hook, or a large/broad code change is BLOCKED unless a verification
  covers it, or the user pushes with the variable `CODEX_VERIFY_WAIVE` set to a reason.
- **`/standup`** — surfaces open findings and the running waiver count.

**Findings arrive undispositioned on purpose.** A finding stays open until someone marks
it fixed, rejected with a reason, or parked with a reason. This is deliberate and it has
an origin: for three weeks the career scanner scored ~30 roles a night into a file
nothing read. A report written to `output/analysis/` and consumed by nobody is that same
defect in a new costume.

## Ending a blocked push

The gate's block message names what is blocking and the commands that clear it; follow
it. This section holds only what the gate cannot know.

0. **Choose reviewers against the `GATE:` line, before dispatch.** `codex_verify.py` prints
   to stderr what the gate will demand for `--paths`: the tier, how many families outside
   Anthropic it needs, and whether this run counts. Enforcement machinery needs both
   `codex` and `grok`; `fable` counts toward the total only inside an active review
   exception (see "Active review exceptions" above). **Run every family the gate names in
   round 1, on the same target (mandatory).** Do not run one model until it converges and add
   the second at the end: each round anchors on its own prior report, so a second family's
   first pass finds what the first family's later rounds never raise, and a family added after
   the last commit forces one more round. Origin: skills-maintenance row SM-28 (2026-10-01, a
   first Grok pass after about 16 Codex rounds found two P0s; 2026-10-19, Grok's first pass
   after 8 Codex rounds found a routing gap). A review row records
   the tree it read (`tree`); it covers a push only when that equals the pushed tip's
   tree, so a commit after a review voids it unless the tree is unchanged (a message
   amend or same-tree re-commit keeps it). Rows with no `tree` predate 2026-11-16 and
   are voided by any later commit. Before telling the user to push, run the gate's dry run
   (`PYTHONIOENCODING=utf-8 python3 tools/cross_model_gate.py --since <epoch> --tip <tip sha> --numstat "$(cat -- <file:numstat_path>)"`, with the epoch of the newest commit); exit 0 means clear.

0b. **State the stopping rule before round 1, and tie it to what the gate blocks.** The gate
   blocks on an open P0 and on missing reviews after the newest commit. It does not block on
   P1 or P2. Every fix is a commit, and every commit makes the reviews stale, so fixing each
   P1 buys a full new round. Default: fix P0s; park P1/P2 with a reason
   (`PYTHONIOENCODING=utf-8 python3 tools/finding_write.py set <addr> --disposition parked --why "$(cat -- <file:why>)" --root-cause "$(cat -- <file:root_cause>)" --next-item <id>`) unless the fix is worth
   another round, and say so when you choose it. A park needs the root cause in one sentence and
   the id of the open next item that will fix it (`tools/workstream_write.py add-next` prints the
   id); the script refuses it without both. Put the bar (what counts as a finding, when to
   stop) in `--target` from round 1. Give every run its own `--report` path: two same-day runs
   of one model with the same target prefix write to one file. Origin: 2026-10-22, nine rounds on
   a small tool; one P0 in round 2, then one P1 per round from Codex while Grok was clean from
   round 5. In an overnight section the order of work is
   `framework/templates/overnight-brief.md` rule 4 (build with table tests, sweep, /audit-pii,
   review, then one mutation run and one suite on the reviewed tip) and rule 17 caps review at 3 rounds, after which a P0 still open goes to the owner
   as one `decision_write.py add` question.

0c. **Before committing a fix for a bypass finding, list the input class (mandatory).** When a
   review finds that a validator, path check or ref parser lets one spelling through, do not
   fix only that spelling. First write down every spelling of the same input (absolute and
   relative paths, doubled separators, symlink and `/proc` aliases, `$HOME` and `~` forms,
   ref and revision syntaxes, whichever apply), add a failing test for each spelling, and fix
   them all in one commit. Fixing one spelling per round invites the next round to find the
   next spelling, and each round's commit voids the reviews before it. Origin:
   skills-maintenance row SM-26 (three sessions on 2026-11-25 each closed one spelling per
   round for 3 to 4 rounds; occurrences 4).

0d. **Before committing a file this session did not write, check who owns it (mandatory).** A
   fix to clear the gate can sweep in pre-existing uncommitted or untracked files. For each
   one, use the Grep tool with the path as the pattern, files-with-matches output, naming `output/` and `data/` as the paths (name both trees: a search that does not name them skips the gitignored files) and read any brief, run log or todo that names it, including the ownership
   lists in `output/swarm-*/brief.md` and `output/*/overnight-run-brief.md`. Put the result in
   the commit proposal to the user: "listed as owned by <session or brief>" or "no ownership
   claim found in output/ data/". Do this before asking "commit it?", not after. Origin:
   skills-maintenance row SM-30 (2026-10-29: two files were committed with the user's approval,
   and only afterwards a grep found a brief listing both as another session's).

0e. **Round 1 of a branch needs a sweep first.** Commit, then run `PYTHONIOENCODING=utf-8 python3 tools/codex_verify.py --sweep` in that checkout: the repo-wide tests, the changed
   modules' tests and a landing preview. Dispatch refuses round 1 without a passing record for the tip's tree.

1. **Run `/audit-pii` before the last verification round, not after.** The audit commits
   nothing, but a scrub it finds needs a commit, and a commit makes the earlier reviews
   stale: the gate counts a review only if it was recorded at or after the newest commit
   being pushed.
2. **A real P0 you are not fixing: park it, tell the user, and stop.** Parking
   (`PYTHONIOENCODING=utf-8 python3 tools/finding_write.py set <addr> --disposition parked --why "$(cat -- <file:why>)" --root-cause "$(cat -- <file:root_cause>)" --next-item <id>`) records why it is
   deferred. It does not unblock the push. A parked P0 blocks until the user accepts it with
   `finding_write.py accept`. Never run `accept` or set `CODEX_VERIFY_WAIVE` yourself:
   nothing local can stop you, which is why every push needs the user's Touch ID. List the
   addresses and reasons for him; he accepts and pushes with `! <command>`.
3. **Never propose the waiver as the way out.** owner ruling, 2026-09-23: "I don't want to have
   to waive anything."

`/standup` lists parked P0s awaiting acceptance by name, and shows every other parked
finding in its own section for as long as it stays parked.

## Before relaying anything it says

Cross-model output is where relaying is most tempting and least safe: you cannot inspect
its reasoning, see what it read, or assume its severity vocabulary matches yours. Run
every finding through `framework/review-findings-protocol.md` before it touches anything.

**Tag every model-derived claim carried into a deliverable with its evidence access
(mandatory).** A prep doc, brief, report or message to the user that carries a claim from a
model run marks it `[read: <what it read>]` when the run's report shows it read the sources
for that claim, or `[blind]` when it did not (no file access, a refused read, a `diverge`
run given only the goal). Agreement between models is not corroboration: models trained
alike share priors and fail together, so two or three agreeing runs are one instrument
sampled more than once. Do not write "independent models agree" as evidence; when runs
agree, name the shared assumption that would make them all wrong, and re-derive any number
a finding carries from the source data before acting on it. Origin: skills-maintenance row
SM-27 (2026-09-17, three models agreed on a count of about 75 that measured 12; 2026-09-28,
two `diverge` runs were headed "from two independent models" in a prep doc while one report
said it had been refused every file read; occurrences 3).
