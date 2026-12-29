Last updated: 2026-12-11

# Maintaining the system

Values reach commands only by file: write each value to a file with the Write tool, at a path you choose yourself that uses only letters, digits, `.`, `_`, `-` and `/` and is never made from the value; run `PYTHONIOENCODING=utf-8 python3 tools/outside_text.py value-path` followed by that path, then put the path it prints where a command shows `<file:NAME>`, keeping the surrounding double quotes exactly as written.

For someone taking over this repo: how it is put together, where state lives, how changes get built and landed, how the learning loop works, and how to add a skill or a hook. It explains and links; the per-tool details stay in [tools-reference.md](tools-reference.md) and the per-hook details in [hooks.md](hooks.md).

**The rule behind most of the design.** An instruction written in a markdown file is followed most of the time. A check that runs in code is followed every time it runs. So before adding a rule, decide where it will execute: a hook that blocks a tool call, a field a schema requires, a record a gate reads, or an import that keeps one copy of the logic. If the honest answer is "it is written down and the agent is expected to follow it," it is not enforced yet. `CLAUDE.md` states this as its first Hard Rule.

---

## Architecture

| Layer | Where | Tracked? | What changes it |
|---|---|---|---|
| Instructions | `CLAUDE.md` | yes | Loaded into every Claude Code session. Has a 40 KB budget; move reference material out with `/trim-context-file` rather than growing it |
| Skills | `.claude/skills/<name>/SKILL.md` | yes | One directory per slash command |
| Methodology | `framework/` | yes | Docs the skills cite by path, and templates |
| Tools | `tools/*.py` | yes | Writers, readers, scheduled jobs, gates |
| Hooks | `tools/check_*.py`, wired in `.claude/settings.json` | yes | Run by Claude Code on tool calls |
| Git hooks | `tools/hooks/` | yes | Installed into `.git/hooks/` by `bash tools/hooks/install.sh` (git does not copy hooks on clone) |
| Tests | `tests/scripts/` | yes | pytest; `tests/conftest.py` sets the environment |
| Owner data | `data/` | no (gitignored) | The owner, and the atomic writers |
| Generated output | `output/<company-slug>/` | no (gitignored) | Skills |
| Memory | `memory/` in the repo, plus Claude Code's auto-memory folder `~/.claude/projects/<project-slug>/memory/` | no | The learning loop's writers |
| Scheduled jobs | `tools/launchd/*.plist`, installed by `tools/launchd/install.sh` | yes | macOS launchd runs them |

**`data/` and `output/` are split on purpose.** `data/` holds facts the owner wrote or confirmed: profile, goals, pipeline, contacts, decisions, per-project records. `output/` holds what the system generated: dossiers, CVs, drafts, analysis. Skills read both, but a fact is only a fact if it is in `data/`. In Obsidian, `output/` is excluded from the vault so generated text does not mix with the owner's notes.

**Tracking files are written by scripts, not edited.** Markdown tables with long rows are corrupted by partial edits, so `data/job-pipeline.md`, `data/job-todos.md`, `data/networking.md` and the person files are changed through `tools/pipe_write.py`, `tools/todo_write.py`, `tools/networking_write.py` and `tools/person_write.py` (a person file's freeform sections, such as Where This Stands and Next Move, are edited by re-reading and writing the whole file). Hooks block direct writes to the append-only logs. Every `tools/*.py` script is run as `PYTHONIOENCODING=utf-8 python3 tools/<name>.py ...`.

**One copy of shared logic.** When two tools need the same rule (what counts as the same company, what stage a pipeline row is in, when a learning record is due), it lives in one module that both import, with a test that fails if a second copy appears. Examples: `tools/company_key.py`, `tools/stage_vocab.py`, `tools/learning_state.py`, `tools/vault_paths.py`.

**The public repo carries no personal data.** Anything git tracks is public. Examples in tracked files use placeholders (Acme Corp, Jamie Torres). The PII hook and the pre-push guard enforce the known names; `/audit-pii` is the broader pass before a commit. See [privacy.md](privacy.md).

**Data backup.** `data/`, `output/` and `memory/` are versioned to a separate private repository by `tools/backup-data.sh`, run at the end of the day by `/checkout`.

---

## Where state lives

- **Workstreams** (`data/workstreams/<name>.md`): one file per long-running piece of infrastructure work, holding its decisions, rulings and dated log entries. Entries are appended with `tools/workstream_write.py add-section`, which stamps the time from the clock; a hook blocks a typed time in a heading. `tools/workstream_state.py` prints every workstream's state. Before proposing a design, read the workstream that owns the topic: a question it already settled should not be asked again.
- **The question queue** (`tools/decision_write.py`): every question for the owner, with the asker's lean and what happens if nobody answers.
- **Review findings** (`tools/finding_write.py`): each cross-model review finding gets a disposition (fixed, parked with a reason, rejected).
- **Ledgers the gates read** (gitignored files in `tools/`): the cross-model review ledger, the suite ledger, the audit-pii ledger. A gate trusts a ledger row, never a message saying the check passed.

---

## Changing code: branches, reviews and landing

Pushes need the owner: Claude Code is blocked from network git commands (`tools/check_network_git.py`), so landing ends with commands the owner runs.

**One branch, one worktree.** Code changes are made on a branch in its own git worktree, never on `main` in the main checkout. Do not use `git stash` (the stash list is shared across worktrees; the same hook blocks it).

**Before a branch can land, these must exist as records, not claims:**

1. **Tests.** New behavior gets a test that fails without the change (write it first and watch it fail).
2. **Mutation.** `tools/mutation_check.py "$(cat -- <file:file>)" --isolation` on the changed lines. Every surviving mutant is killed by a new test or allowlisted with a written reason through `tools/allowlist_write.py`. `--isolation` also runs each test file alone, because a file that only passes inside the full suite is hiding an ordering dependency. See [mutation-baseline-runbook.md](mutation-baseline-runbook.md).
3. **Cross-model review.** `tools/codex_verify.py` sends the diff to a model from another vendor and records the result. `tools/cross_model_gate.py` decides how many independent models a push needs from what it touches (code size, file count, and whether it touches hooks, the gate, `CLAUDE.md`, skills, framework docs or data writers). Each finding is dispositioned with `finding_write.py`. Run the gate's dry run before asking for the suite: `git diff --numstat <base> <tip> > ns.txt` then `PYTHONIOENCODING=utf-8 python3 tools/cross_model_gate.py --since "$(cat -- <file:since>)" --tip "$(cat -- <file:tip_sha>)" --base "$(cat -- <file:base_sha>)" --numstat ns.txt` (the since file holds the tip commit's Unix time from `git log -1 --format=%ct`), with explicit shas. The gate refuses a call without `--since`.
4. **PII audit.** `/audit-pii` on any change to a tracked file; it writes a record keyed to the tip.
5. **Full suite on the merged tree.** `tools/suite_record.py run --branch "$(cat -- <file:branch>)"` merges the branch onto its base in a scratch worktree, runs the whole suite, and records a pass. Each branch has its own lock, so suites on different branches can run at once and a second run on the same branch is refused; `suite_record.py status --branch <branch>` reports whether that branch's slot is free (exit 0) or held (exit 1).

**Landing.** `tools/land_branch.py --json --suite "$(cat -- <file:branch>)" ...` checks each branch read-only: clean worktree, clean merge against the current main, the push gate's dry run, the audit-pii record, the PII scan and the suite record. To land several branches, `land_branch.py --merge-push --dry-run --suite --push-line-file <file> <b1> <b2> ...` builds one merge chain, runs the suite on the chain's tree and saves one push line; the owner runs it. `tools/merge_chain.py` and `tools/stack_check.py` handle branches that depend on other unlanded branches.

**Guard files are staged, not edited in place.** `tools/check_guard_edit_approval.py` blocks edits to the hooks (`tools/check_*.py`), the hook libraries and `.claude/settings.json` without the owner's approval. A change to one of them is written as a staged copy with an install note and a hash, under `output/overnight-<MMDDYY>/<section>-staging/` (the build-log hook exempts staging only under that prefix), and the owner installs it.

---

## Running several sessions at once (the swarm)

Larger batches of work run as an overnight "swarm": one organizer session (the org) and several section sessions, each in its own terminal window, each owning a disjoint set of files and branches.

1. **Brief.** Write it in the shape of [`framework/templates/overnight-brief.md`](../framework/templates/overnight-brief.md) and make it with `tools/brief_write.py new "$(cat -- <file:brief>)" --input "$(cat -- <file:input>)"`, at the path `tools/launch_swarm.py`'s usage line names, `output/overnight-<MMDDYY>/brief.md`; the launcher refuses a brief that was made or edited by hand (the launcher also accepts an `output/swarm-<MMDDYY>/` folder; the template's staging and push-line paths stay under `overnight-`). It holds: the organizer and a standby organizer, a ranked backlog with evidence, the 18 rules every session follows, and one section per session with its **Owns** line (files and branches), **Log file** and **Done when**. Create `NEEDS-OWNER.md` next to it (the file where questions for the owner collect; the name is fixed by the launcher).
2. **Review the brief.** Codex and a second model review the brief's exact text, and every finding is dispositioned. Any later edit voids those reviews. Changes after launch go to sections as messages, logged next to the brief, so the reviewed text stays unchanged.
3. **Launch.** `tools/launch_swarm.py "$(cat -- <file:brief>)" --org "$(cat -- <file:org_session>)" --dry-run`, then without `--dry-run`. It refuses a brief that is missing a required heading, has two sections owning the same path, has an unfilled placeholder, or lacks the two reviews. It opens one window per section with the launch prompt.
4. **Run.** Sections check in with the org by message (what changed, what is uncommitted, what is unlogged, what blocks them) at least every 30 minutes, and log each step to their workstream file first. A hook blocks a check-in that reports unlogged work. The org grants suite slots and mutation runs (at most two mutation runs on the machine at once), and keeps questions for the owner in the queue.
5. **READY.** A branch is ready when the records in the list above exist for its tree: a suite pass for the merged tree, a mutation record with no unexplained survivors, Codex and second-model rows with every finding dispositioned, and an audit-pii row. A message saying "ready" is not enough; the org checks the files.
6. **Land and close out.** The owner runs the merge-push in the morning. Each session writes its lessons as proposals and an inventory of its work; `tools/run_metrics.py` rebuilds the run's timings and failures from the session transcripts.

---

## The learning loop

The loop turns a failure that recurs into a check. It has several capture lanes, and one module, [`tools/learning_state.py`](../tools/learning_state.py), defines when a record in any lane is due.

**Friction ledger** (tooling failures). When a script rejects valid input, a hook blocks something it should not, or a command burns a turn, the failure is appended with `tools/friction_log.py append "$(cat -- <file:surface>)" "$(cat -- <file:what_happened>)" --fix "$(cat -- <file:what_was_done_instead>)"`. Rows are deduplicated by surface and description and carry a count. A hook (`check_script_error_logged.py`) appends script errors automatically. The ladder: the 1st occurrence is logged; at the 2nd a written rule is due; at the 3rd a fix to the script or a new hook is due. A hook blocking as designed is not counted as friction.

**Memory rules** (corrections to how the agent works). Each is one file in the auto-memory folder with frontmatter that a script can read: `occurrences`, `promoted`, `reopen_gate` (in words) and `reopen_at` (the number of occurrences at which it is due). The state fields are changed only through `tools/memory_write.py`; a hook (`check_memory_frontmatter_write.py`) blocks other writes. A rule is due when `occurrences` reaches `reopen_at`. A rule with no number is never treated as due. Once it has fired at least twice (`CANDIDATE_MIN` in `learning_state.py`), a missing number is reported as a defect; below that it is simply not due.

**Writing corrections** (email and outreach voice). Rows in `memory/lessons.md`, written through `tools/lessons_write.py`; recurring ones are promoted into `framework/style-guidelines.md`.

**Finding what is due.** `tools/scan_promotion_candidates.py` lists the due memory rules; `/standup` runs it through `tools/attention.py` and shows the count. `tools/learning_ledger.py` reads every lane into one record shape so the whole queue can be counted.

**Promoting a rule.** A rule leaves the queue by one of four exits, recorded in its frontmatter and validated by `tools/promotion_schema.py`:
- `exit1`: a check that blocks (a hook, a schema field, a test). Try this first. The record names the gate and a test that proves it blocks the original failure.
- `exit2`: the rule becomes always-loaded text in `MEMORY.md` (a `CLAUDE.md` Hard Rule is a separate promotion). This costs context in every session, so it requires a detector signature that shows when the rule would have fired, and space has to be made for it.
- `skill`: the rule becomes a step in a named skill. Only worth it if that skill is run often.
- `terminal`: retired, superseded, merged into another rule, or parked, each with a pointer to where.

Before promoting, find what produced the bad input. If a doc or template prescribes the failing pattern, fix that in the same change, or the new guard will fire on every run.

---

## Adding a skill

1. Create `.claude/skills/<name>/SKILL.md` with frontmatter: `name`, `description` (one line; Claude Code uses it to decide when the skill applies), `argument-hint`, `user-invocable: true`, and `allowed-tools` listing exactly the files and commands it may use (prefer the atomic writers over `Edit` on tracking files).
2. Write the body as numbered steps. Reference methodology by path in `framework/` rather than restating it. If the skill generates content, start with the profile guard (stop if `data/profile.md` or `data/goals.md` is missing or still holds TODOs).
3. Put deterministic work (parsing, counting, filtering, writing a row) in a script in `tools/` and have the skill call it. Keep judgment and writing for the model.
4. Add the skill to the table in the top-level `README.md` and an entry in [usage.md](usage.md). If it adds a script, name the script in [tools-reference.md](tools-reference.md): `tests/scripts/test_tools_documented.py` fails for a tracked tool named in neither tools-reference nor hooks.md.
5. A new skill file counts as a governed change for the cross-model gate, so its push needs two model reviews.

## Adding a hook

Read [`tools/HOOK_AUTHORING.md`](../tools/HOOK_AUTHORING.md) first; it holds the checklist and the shared detection code. In short:

1. **Decide that it should be a hook.** A hook is right when there is a tool call to intercept at the moment of the mistake. A missing file or a property of the whole tree is a test, not a hook.
2. **Block or do not build it.** A `PreToolUse` hook that exits 0 with a warning writes to stderr, which Claude never sees. A hook that should change behavior exits 2 with a message saying what to do instead.
3. **Scaffold from the guide**: detect commands in command position (not as a substring anywhere in the text), strip quoted strings and heredoc bodies with the shared helper, and write tests for both a blocked case and a clean case.
4. **Measure restraint and strength.** Replay the hook against real past tool calls to count how often it would have blocked legitimate work, and run `mutation_check.py` on it to confirm its tests fail when its logic is broken. These fail independently; do both.
5. **Wire it** in `.claude/settings.json` with the `PYTHONIOENCODING=utf-8 python3 $CLAUDE_PROJECT_DIR/tools/check_<name>.py` command form, give it its own test file `tests/scripts/test_check_<name>.py` (`test_wired_hooks_have_own_suite.py` fails without one), and add its row to [hooks.md](hooks.md).
6. Settings and hooks are guard files: the change is staged and installed with the owner's approval, and its push needs two model reviews.

---

## Where to look next

| You need | Read |
|---|---|
| What a specific script does and its arguments | [tools-reference.md](tools-reference.md) |
| What each hook blocks | [hooks.md](hooks.md) |
| How to run and read a mutation baseline | [mutation-baseline-runbook.md](mutation-baseline-runbook.md) |
| What changed and why, by date | [CHANGELOG.md](CHANGELOG.md) |
| The design patterns the loop came from | [self-improving-data-framework.md](self-improving-data-framework.md) |
| The skills, from a user's side | [usage.md](usage.md), [workflows.md](workflows.md) |
