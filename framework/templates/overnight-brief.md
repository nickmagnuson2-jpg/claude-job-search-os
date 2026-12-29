Last updated: YYYY-MM-DD

# Overnight run YYYY-MM-DD: <one-line purpose>

The rules below reach commands by file: rule 20 says how to fill a `<file:NAME>`.

<!--
HOW TO USE. Write the brief in another file, with every <...> filled and without the parts the
template owns (`tools/brief_write.py new` adds them and names each one it finds), create
output/overnight-<MMDDYY>/NEEDS-OWNER.md, and make the brief from it:

  PYTHONIOENCODING=utf-8 python3 tools/brief_write.py new output/overnight-"$(cat -- <file:mmddyy>)"/brief.md --input "$(cat -- <file:input>)"

Edit it only with the other commands of brief_write.py: the launcher refuses a text that they did
not write. Then launch with:

  PYTHONIOENCODING=utf-8 python3 tools/launch_swarm.py output/overnight-"$(cat -- <file:mmddyy>)"/brief.md --org "$(cat -- <file:org_session>)" --dry-run

tools/launch_swarm.py refuses to open any window unless this brief passes its checks (the
headings below, the org line matching --org, the backlog before the sections, each
section's Owns / Log file / Done when lines and its Outcome / Baseline / Target / Needs owner /
Governing workstream / Requires / Requirements lines (each Requirements item citing a source), a Premise when present, a Job-search output line that is
not none, and NEEDS-OWNER.md existing). It also writes
each session's launch prompt, including the logging block, so that text lives only there.

REVIEW BEFORE LAUNCH. The launcher also refuses unless the cross-model ledger holds a Codex
AND a Grok review of the brief's exact current text, with every finding dispositioned
(tools/finding_write.py set <run>.<id>). While cross_model_gate.FABLE_STANDIN_UNTIL is
active, a Fable review fills either one missing slot; while cross_model_gate.FABLE_SOLE_UNTIL
is active (until 2026-12-05), it fills both. Run both commands from the
repo root after the last edit; any later edit voids them, except the org's session name on the
Organizer line and its session tokens on an Org address line; any other change to those lines,
and any Standby change, still voids them. They inline the brief between ===BRIEF START=== and
===BRIEF END===, which is how the launcher matches a review to the brief:

  PYTHONIOENCODING=utf-8 python3 tools/codex_verify.py --model codex --target "Plan review of this overnight swarm brief (shape: framework/templates/overnight-brief.md). A finding must show a section that cannot reach its Done-when, a claim false against the named code, a violated constraint, two sections editing one tracked file, a misstated number, or a part of a section that could be removed, or merged with existing code, while still meeting that section's Requirements. Severity P0/P1/P2. ===BRIEF START===$(cat 'output/overnight-<MMDDYY>/brief.md')===BRIEF END==="

  PYTHONIOENCODING=utf-8 python3 tools/codex_verify.py --model grok --target "Plan review of this overnight swarm brief (shape: framework/templates/overnight-brief.md). A finding must show a section that cannot reach its Done-when, a claim false against the named code, a violated constraint, two sections editing one tracked file, a misstated number, or a part of a section that could be removed, or merged with existing code, while still meeting that section's Requirements. Severity P0/P1/P2. ===BRIEF START===$(cat 'output/overnight-<MMDDYY>/brief.md')===BRIEF END==="

ADOPTION IS NOT ENFORCED. A swarm launched by hand, without tools/launch_swarm.py, skips
every check. The checks bind only when the launcher is used.

Keep the headings exactly as written; the checker reads them.
-->

Organizer: **<org-session-name>**
Standby org: **<standby-session-name>** (takes over on a stale heartbeat, per the Handover line; named before launch); second standby **<second-standby-session-name>**, with a later threshold: it acts only if both the org and the first standby are silent
Handover: Nothing lives only in an organizer's session: every cron and one-shot prompt is written to output/overnight-<MMDDYY>/prompts/ (where launch_swarm.py writes ORG-cron-current.txt), state to org-state.md, and liveness to org-heartbeat.txt each tick; the standby takes over only when the heartbeat is older than <N> minutes. The org also keeps the successor prompt at prompts/ORG-successor-current.txt (launch_swarm.py does not write it): it reads org-state.md and the heartbeat, then recreates the cron, the after-midnight next items and the capacity probe.
Needs owner: `output/overnight-<MMDDYY>/NEEDS-OWNER.md` (exists before the first dispatch; every question for the owner is listed there as it arises)
Job-search output: <what this run produces that the job search uses (drafts stopped before send, applications prepared, targets researched), with counts; none is refused (the owner, 2026-11-29)>
Review bar: <every review's bar for this run: threat model, what counts as a finding, when review stops>
Clean base: <the commit every section branches from; no branch cut from an unlanded branch>
Ends at: <YYYY-MM-DDTHH:MM-08:00>
<!-- The swarm's window end, one ISO 8601 time with its UTC offset and nothing else on the line. launch_swarm.py writes it on every launch row (ends_at); codex_verify.py and mutation_check.py refuse to start a run after it. -->
Provider fallback: <which sections keep landing, in what order, if a review provider runs out; the rest stop at their last reviewed commit>

**Governing test (the owner, 2026-11-18):** "Will this help me get a job?" Each section names which of conversations, applications or speed of a repeatable workflow it moves.

## Ranked backlog

Ranked by value to the search before any section is written: live processes first, then new roles, then tooling. Each row names the evidence for its rank.

| Rank | Item | Moves | Evidence | Section |
|---|---|---|---|---|
| 1 | <item> | <conversations / applications / speed> | <path:line or measured count with denominator> | <S1> |

The Evidence cell of every row cites one row of a recent sweep as `evidence-sweep/FILE.json#ROW_ID`, beside any other source (`launch_swarm.py` refuses a swarm dated 2026-12-24 or later without it). The row id of a next item is the id that `workstream_write.py` prints. An item with no row first gets a next item (`workstream_write.py add-next`), then a new `learning_ledger.py sweep`. The sweep may be at most 14 days older than the swarm date.

## Rules checked against this plan

| Rule | What it says | This plan |
|---|---|---|
| <memory rule slug> | <what it says> | <how this plan respects it> |

## Limits

| Limit | Value |
|---|---|
| Child agents per section at once | 20 |

## Rules for every session

1. **Check in with the org by SendMessage** at start (name + section), at each commit, when blocked, when done, and at least every 30 minutes. Silence for 30+ minutes is chased; 60 is flagged.
2. **Timestamps come from `date`**, never an estimate. Log entries go through the writer in rule 12, which stamps each heading from the clock, into your section's log file (named per section below).
3. **No sends, no pushes, no applications.** Do not write `data/job-pipeline.md`, `data/scan-targets.yaml`, the company queue or `data/inbox.md`. Drafts only through `/follow-up`, `/cold-outreach`, `/draft-email`, stopping before send.
4. **Code only in a worktree** under `~/Library/Caches/claude-worktrees/`. Ask the org for the suite slot. A section that runs parallel subagents runs at most 20 at once; each agent gets an explicit private scratch path, every other scratchpad path is forbidden to it, and each agent writes a provenance file of the scratch paths it touched. No `git stash`: the stash list is shared across worktrees, so a stash in one session can be popped by another. **Order of work (RULING Q364 b, 2026-12-21: review first, then one mutation run on the reviewed tip; the one full suite runs on the joined tip of a push, 2026-12-26):** (1) build, with tests written as tables, one row per spelling of the input class (/verify 0c), red first, and commit; before review round 1, one short mutation run on the changed lines (`PYTHONIOENCODING=utf-8 python3 tools/mutation_check.py "$(cat -- <file:file>)" --changed-lines-only --tests "$(cat -- <file:test_file>)"`, once per changed tool; `--tests` names the tool's main test file and every test file that calls a changed function, because without it every mapped test file runs), with a test for each survivor (owner, 2026-12-26); (2) `/audit-pii` on the branch, including its commit-message step, before the sweep, because a scrub is a new commit and voids the sweep; (3) `PYTHONIOENCODING=utf-8 python3 tools/codex_verify.py --sweep` on that commit, and fix what it finds; round 1 needs a passing record for the exact tip it reads, so any commit made before round 1 (a sweep fix, an audit scrub) needs steps 2 and 3 again, and later rounds need no sweep; (4) review that committed tip under rule 17, giving the reviewers the section text; (5) once the round is complete, `PYTHONIOENCODING=utf-8 python3 tools/mutation_check.py "$(cat -- <file:file>)" --isolation --tests "$(cat -- <file:test_file>)"` once per changed tool on the reviewed tip, at its default scope and without `--cache`, `--max-hours 2` unless the section says otherwise (`mutation_check.py` refuses a full run on a tip whose review round is not complete, and `design_checklist.py mutation-record` refuses a run that started from uncommitted edits); fix each survivor with a test, or allowlist it with a written reason, in one new commit that goes through step 2 and steps 4 to 5 again as the next round; when round 3 is already used, do not commit: stage that diff under the section's scratch folder and register one question for the owner with `tools/decision_write.py add` (rule 7), who approves landing it without a review or parks the branch. A section runs no full suite: the org runs one on the joined tip (rule 10).
5. **Guard-protected files** (`tools/check_*.py`, `.claude/settings.json`, `CLAUDE.md`, anything `check_guard_edit_approval` blocks): stage the change under `output/overnight-<MMDDYY>/<section>-staging/` with INSTALL.md and a sha256 baseline; INSTALL.md is written only once the staged set passes `tools/new_guard.py stage-check --staged-dir "$(cat -- <file:dir>)"`. Do not ask another session to apply it. The org installs onto the section's branch and commits; THEN the builder runs rule 4 steps 2 to 5 on that installed tip, with `--bar` on both reviews. Reviews of the staged copy do not count for the push. Any repair after install is a new staged baseline, a new install commit and both reviews again.
6. **Memory tier:** only the sections named for it write it, only after the org says so, only through the writers (`record_fire` / `memory_write`). Everyone else proposes lessons to `output/lessons-<MMDD>/<session>-<ref>.md` and writes each one through `PYTHONIOENCODING=utf-8 python3 tools/swarm_lessons_write.py add --swarm "$(cat -- <file:mmdd>)" --session "$(cat -- <file:session>)"-"$(cat -- <file:ref>)" --kind "$(cat -- <file:kind>)" --lesson "$(cat -- <file:text>)"`, with `PYTHONIOENCODING=utf-8 python3 tools/swarm_lessons_write.py add --swarm "$(cat -- <file:mmdd>)" --session "$(cat -- <file:session>)"-"$(cat -- <file:ref>)" --kind "$(cat -- <file:kind>)" --lesson "$(cat -- <file:text>)" --rule "$(cat -- <file:rule_file>)"` when it is a fire of an existing rule or `PYTHONIOENCODING=utf-8 python3 tools/swarm_lessons_write.py add --swarm "$(cat -- <file:mmdd>)" --session "$(cat -- <file:session>)"-"$(cat -- <file:ref>)" --kind "$(cat -- <file:kind>)" --lesson "$(cat -- <file:text>)" --new-rule "$(cat -- <file:rule_file>)"` when it should become one, and, when the disposition is known, the same command with `--disposition` (one of the kinds it accepts) and `--detail` added, each taking its value by the same file form.
7. **Questions for the owner go only through `tools/decision_write.py add`** (with `--plain`, `--predict`, `--rests-on`, `--if-nothing`; blind by default, so no `--lean`), registered before the question is asked in chat, after checking `data/goals.md`, RULING lines in `data/workstreams/*.md` and the decision queue. The morning page lists them.
8. **Every number states its denominator and how it was obtained.** A number that decides a question for the owner rests on at least 2 independent blind readers; the brief names the second reader. Verify on real data. `/verify` before commit; `/audit-pii` before landing any public-file change. Public repo: placeholders only in tracked files.
9. **Exa: at most $2 per session**, logged per batch.
10. **READY means files and git, not a message**: a mutation record under `output/analysis/` with 0 unexplained survivors; and, for the branch tip's own tree, Codex and Grok rows in the main cross-model ledger with every finding dispositioned and an audit-pii row in main's ledger. A section whose brief names an Outside check also needs a row that counts for that same tree, written last, after the mutation run, by the reviewer's own session: `PYTHONIOENCODING=utf-8 python3 tools/swarm_retro.py outside-check --swarm "$(cat -- <file:mmdd>)" --section "$(cat -- <file:section>)" --result pass --line-file "$(cat -- <file:line_path>)" --output "$(cat -- <file:output>)" --branch "$(cat -- <file:branch>)"`, where the output is a new file for each check; any later commit needs a new check, so a waiting branch without a conflict is not brought up to date with main. The org checks each before landing. A builder checks its own branch with `PYTHONIOENCODING=utf-8 python3 tools/land_branch.py --json "$(cat -- <file:branch>)"`: the branch is READY for the joined run when its only refusal is the missing suite PASS row (its note says `waits only for a suite PASS row of the joined tree`). No branch gets a full suite of its own, except to look for the cause of a red joined run. **Landing several branches is ONE command (org, close-out):** `PYTHONIOENCODING=utf-8 python3 tools/land_branch.py --merge-push --dry-run --json --suite --push-line-file output/overnight-"$(cat -- <file:mmddyy>)"/push-line.txt "$(cat -- <file:b_one>)" "$(cat -- <file:b_two>)"` (one file form per branch, in landing order). It runs preflight; it holds every branch refused for anything besides the missing suite PASS row (named in `not_ready`), so a held branch is never in the push line; then it builds one merge chain of the rest on GitHub main's exact sha, runs ONE suite on the joined tip (writing the heavy_grant row while the heavy-job gate is on) and saves the joined `&&` push line. Do not push branches one by one: each push moves main, so the joined PASS row no longer covers the rest. When the joined run fails, there is no push line: follow "Red joined run" in `docs/tools-reference.md` to find the branch, leave it out until its tip changes, and run the command again. Before the dry run, add a next item dated the landing day to `data/workstreams/orchestration.md` (`tools/workstream_write.py add-next`), so the landing record's `stale_next` check cannot refuse after the push. In the morning the org re-runs only `PYTHONIOENCODING=utf-8 python3 tools/land_branch.py --json "$(cat -- <file:b_one>)" "$(cat -- <file:b_two>)"` (one form per branch, the same branches as in the saved line) (check mode, no suite run), which finds the joined run's PASS row and refuses if main or any tip moved; only when nothing moved does the org hand the saved line to the owner, with `PYTHONIOENCODING=utf-8 python3 tools/land_branch.py --hand-over output/overnight-"$(cat -- <file:mmddyy>)"/push-line.txt`, never with `pbcopy` by hand: without the row it writes, the landing record is refused. The line's second step fast-forwards the main checkout's main at paste time: `merge --ff-only` when main is checked out there, otherwise `fetch .` with the tip's sha and `:refs/heads/main` after it, so no other branch moves. Its last step, `--verify-landed`, writes the landing record through `workstream_write.add_section`; when that write is refused (`stale_next`, an exempt file past its cutover, `short_write`) it prints `LANDED; landing record failed:` and exits 1: the push HAS landed, and the printed `add-section --blank-line` command (whose lines end with a line that starts with `Landing verified` and then the time) writes the record once the cause is fixed; after a `short_write`, first delete the partial section named by its heading title. No review, fix or test run happens in the morning.
11. **Scope:** only your section. Report anything else to the org; do not start it.
12. **Logging:** every section logs to its named log file through the writer, never by hand. Write the entry's lines to a file with your file-writing tool, so no line of the entry (a line holding only `EOF`, a `$`, a backtick) is ever typed into a command, then run `PYTHONIOENCODING=utf-8 python3 tools/workstream_write.py add-section "$(cat -- <file:log_file>)" --title "$(cat -- <file:title>)" --body-file ENTRY_FILE`, where ENTRY_FILE is the path of the entry file you wrote; the title is the section id, a colon and what happened, written to its own file the same way. It stamps the heading `## YYYY-MM-DD HH:MM by \`date\` |` followed by your title from the clock and appends under the file's lock. Write at start, each commit, each review result, block, plan change, done; never more than 30 minutes apart. Log first, then message the org. The org's cron reads the newest heading that carries your section id and chases a gap over 30 minutes. At its first check-in, each section creates its own check-in cron (two fixed minutes per hour, 30 apart), so the cadence does not depend on remembering.
13. **Check-in format:** every check-in and every reply to an org ping is "(1) changed (2) uncommitted (3) unlogged (4) blocked on". For a check-in run `PYTHONIOENCODING=utf-8 python3 tools/checkin_write.py --file "$(cat -- <file:log_file>)" --who "$(cat -- <file:section>)" --title "$(cat -- <file:title>)" --changed "$(cat -- <file:changed>)" --uncommitted "$(cat -- <file:uncommitted>)" --blocked "$(cat -- <file:blocked>)"`: it writes the log entry of rule 12 and prints the message; send what it prints to the org with SendMessage. The title there is what happened, without the section id. Reply to an org ping in the same turn. Before any AskUserQuestion or long measurement, message the org "waiting on the owner for X" / "measuring X until about HH:MM". Each section runs in its own Terminal window, so its AskUserQuestion reaches the owner. Use it only for an approval that must live in that window (a guard install, a memory-tier write), and tell the org first. Never use it about your own context or a handover (rule 19).
14. **Ask why, and is there a better way, before building:** every build plan, design lean or pilot names Why (conversations / applications / speed, with evidence) and Alternatives considered (2+, including services the owner already has) and why the chosen one wins. The org rejects plans without both lines. Send the plan to the org before the first code commit. Every plan also names the existing tool it extends, and why the change is the smallest that keeps the same function.
15. **Next items are add-only:** never rewrite, reorder or delete another entry's text in a workstream file, by hand or by script; add a new dated entry that supersedes it. The one exception is `tools/launch_swarm.py`, which at a launch moves old entries of the organizer log unchanged to `data/workstreams/archive/`; look for an old entry there and do not move it back. Never edit a STATE-BLOCK.
16. **Suite slot = a live "go now" from the org only**, granted when the org's memory gate allows another suite and none is running on that branch. "Free whenever you're ready" is not a grant. The org running rule 10's `land_branch.py --merge-push --dry-run --suite` is the grant for the one suite that command starts, on the joined tip: it writes the heavy_grant row itself while the heavy-job gate is on (`check_heavy_grant.py` does not see runs it starts). A section gets a slot only to look for the cause of a red joined run. Release it by message when done. The check is `PYTHONIOENCODING=utf-8 python3 tools/suite_record.py status`: exit 0 means free, exit 1 means held, exit 2 means it could not locate the lock (grant nothing). When held, the JSON names the holder's branch, start time and pid if the holder has recorded itself (all null, with `pid_alive: null`, for a run that has not named itself yet); `pid_alive: false` means its pytest still holds the lock after the run that started it exited. It asks the lock itself, so do not parse `ps` or `pgrep`. The grant goes in a later tool call than the check, after its result is read. The authority is `suite_record.py`'s own lock (commit 642ef597; per branch since S11, 2026-11-29): a second `run` on the same branch refuses with `suite_locked` and names the holder, and runs on different branches go at once, so the org's memory gate decides how many run. With no `--branch`, `status` exits 1 while any suite runs and lists every running branch under `held`; `PYTHONIOENCODING=utf-8 python3 tools/suite_record.py status --branch "$(cat -- <file:branch>)"` asks only that branch's lock. `status` is the org's check, so a slot is not granted into that refusal. Limit: a worktree branched before 642ef597 runs its suite without the lock, so `status` cannot see it. Branch every section worktree from a base that contains that commit. That requirement is written down, not enforced: no gate checks a worktree's base, and copies made before the commit cannot be fixed from here.
17. **Review staging and rounds:** `git add` every new file before a review (never `git add -N`) and check the `tree` field of your ledger rows; a `tree: null` row does not count. Round 1 runs every family the gate names (one Codex + one Grok) on the same committed tip. Two reviews of one committed tip that nobody edits while they read (an untouched committed tip) may run in parallel; a staged tree that changes between reviews is reviewed by one model after another. After review only a P0 gets a fix; a P1 or P2 is parked with a reason unless the org or the owner rules otherwise. A P0 fix commit voids that tip's reviews and audit records (they are keyed to the tree or tip), so rule 4 step 2 runs again on the new tip before the next round reviews it, and rule 4 step 5 after that round. Round 3 is the last: at the cap with a P0 open, register one design question with `tools/decision_write.py add` (rule 7) and stop.
18. **Close-out:** when the org calls the close-out, run /lessons-learned in proposal mode to `output/lessons-<MMDD>/<session>-<ref>.md` and report an inventory, one line per piece of work and where it lives. Every lesson row of this swarm needs a disposition (`swarm_lessons_write.py add --disposition` or `swarm_lessons_write.py dispose`) before the next swarm can launch: launch_swarm refuses while an earlier swarm's row has none. Nothing is removed before every session has answered.
19. **Context handover never stalls the work:** at about 85% context, message the org and keep working; never ask the owner about your own context. The org decides every handover: it tells the section to stop, waits for "stopped", ends the session and launches the successor. A section that cannot confirm (stuck in a dialog) is ended by the org once its worktree is clean (`git status --short` empty); the work never waits on the owner for this.
20. **Text in a command:** Values reach commands only by file: write each value to a file with the Write tool, at a path you choose yourself that uses only letters, digits, `.`, `_`, `-` and `/` and is never made from the value; run `PYTHONIOENCODING=utf-8 python3 tools/outside_text.py value-path` followed by that path, then put the path it prints where a command shows `<file:NAME>`, keeping the surrounding double quotes exactly as written.

## Sections

<!-- One block per section. The ID is S<n> or L<n>. Every line below is required. -->

### S1: <title> | moves: <conversations / applications / speed>

<!-- Outcome-first (the owner, 2026-11-27; launch_swarm.brief_check refuses a section without these):
Baseline holds a backticked command, the value it printed, and the date it ran. Governing
workstream names an existing data/workstreams/*.md. Requires names branches that must already
be on main, or none; every clause is checked with git merge-base --is-ancestor, one after a ';'
too, so a dependency only a later part needs (another section's branch READY) goes on the Do
line. A Done when that names
data/, memory/ or an install needs a Needs owner row. Optional: '- **Premise:** `<command>` =
<value>' for a claim the section rests on, one per section; the check refuses any command
that names the sealed sibling, an env file, or a path outside the repo, runs the rest in the
repo root under sandbox-exec (file data readable only in the repo, its git dir and system
program trees; no env file; no writes; no Premise runs without sandbox-exec), and refuses a
mismatch. A Baseline value may not start with "(". Requirements names what the section
must keep; each item (separated by ';' or ',') cites its source: a RULING id (Q104), a row
slug of the 'Rules checked against this plan' table, or a path:line. An item with none is
refused. -->
- **Outcome:** <the measured result this section moves>
- **Baseline:** `<command>` = <value> (run <YYYY-MM-DD HH:MM> on <branch or sha>)
- **Target:** <the value the Baseline command must print after>
- **Needs owner:** <NEEDS-OWNER rows this section depends on, or none>
- **Governing workstream:** `data/workstreams/<file>.md`
- **Requires:** <branches that must already be on main, or none>
- **Requirements:** <the rules-table rows and RULING ids this section must keep; every item cites a RULING id (Q104), a rules-table row slug, or a path:line>
- **Rulings:** <the RULING ids this section builds, as a comma list (Q121, Q122); launch_swarm stamps them on the launch event and the landing carries them as a `Rulings:` trailer; leave the line out when none>
- **Branch:** <the branch this section builds on; launch_swarm refuses a section without one>
- **Input:** <files, rulings, with paths>
- **Do:** <steps>
- **Owns:** <every file or path this section writes; no other section writes them>
- **Scratch isolation:** <only if the section runs parallel subagents: the scratch root, one private path per agent, and where each agent's provenance file goes; otherwise 'none'>
- **Log file:** `data/workstreams/<file>.md`
- **Done when:** <the named files that exist, with every listed field filled>
- **Outside check:** <run / reader / owner> `<the command, the reader, or the Needs owner row>` against `<an input this section does not write>`; pass: <the result that counts as a pass>
- **Workarounds:** a workaround needs a filed source fix in the same report: the branch that fixes the source, or a NEEDS-OWNER item when the fix is the owner's call.
<!-- Outside check (launch_swarm.outside_check_problems): who checks the result from outside, not
the section's own tests. run: a command; reader: a person or model that did not build it; both
read an input the section does not own, outside this swarm's folder. owner: a row that stands on the
Needs owner line, without "against". Only a section with Branch none, every Owns path under output/
and Writer "n/a: no state written" may leave the line out or write none. The result is recorded with
swarm_retro.py outside-check; without it the branch does not land and the next swarm does not start. -->
<!-- Design checklist (tools/design_checklist.py ITEMS; launch_swarm.brief_check refuses a
section without these lines). Writer, Writer guard, Reader and Breaking it may read
"n/a: no state written" only when Done when names no commit, branch, mutation, READY or tools/
path. Audience starts with product, factory or owner-only. land_branch checks Breaking it at
landing: a design_checklist.py mutation-record row for the branch, 0 unexplained survivors. -->
- **One definition:** <the rule or constant this section defines, where its one definition lives, and the single-source test; or none>
- **Writer:** <the script that writes the state this section changes>
- **Writer guard:** <the guard or test that refuses any other writer>
- **Reader:** <what reads this output (hook, launchd job, skill step, /standup) and when the owner last ran it>
- **Breaking it:** <the mutation run or hand mutation that proves the tests, recorded with design_checklist.py mutation-record>
- **Audience:** <product / factory / owner-only>
- **Shared files:** <which copy of a shared ledger or file this section writes, or none>

## Org work

- **Before launch:** NEEDS-OWNER.md created; the Job-search output line names what the run produces; the backlog ranked; the standby org named; file ownership checked for overlaps.
- **Before launch and before any irreversible step:** read every peer message queued during the turn; a hold from a peer stops the step.
- **At every handover:** the incoming org checks each item it keeps against the sections' Owns lines and the owner's rulings. A handed-over session's successor opens only when its next step is near, so idle windows do not hold memory.
- **During the run:** the suite slot; installs of staged guard changes under the owner's logged approval; the check-in cron.
- **When the owner asks where things stand:** run `PYTHONIOENCODING=utf-8 python3 tools/swarm_status.py` and answer with the three lines it prints: what needs the owner, what runs, what comes next.
- **Commands only the owner may run** (pushes, waivers, `--force`, installs, `--verify-landed`): each is sent as one ready line: a `! ` prefix, steps chained with `&&`, subshells for `cd`, put on the owner's clipboard by writing the line to a file with the Write tool and copying that file with `pbcopy`, then confirmed with `pbpaste`. The push line goes through `land_branch.py --hand-over` instead (rule 10).
- **Landing a held branch after main moves:** merge main into that branch, never build a new combined branch. A new combined branch has no records of its own, and `tools/land_branch.py`'s per-branch preview already refuses that (push gate rows keyed to the tip's tree, `audit_pii_record check`, `suite_record check`).
- **Ending a session:** the org ends a closed-out session by SIGTERM to the pid mapped from its socket and confirmed in its launch prompt, only after its close-out entry and lessons file exist; never by a name pattern.
- **Morning:** `output/overnight-<MMDDYY>/MORNING.md` with READY branches, one push command, the decision-queue count and the lanes' outputs.

## Close-out: run metrics

The org runs this after the last session answers the close-out, and links the output from MORNING.md:

```
PYTHONIOENCODING=utf-8 python3 tools/run_metrics.py --start "$(cat -- <file:window_start_iso_with_offset>)" --end "$(cat -- <file:window_end>)" --org "$(cat -- <file:org_session_name>)" --run-id overnight-"$(cat -- <file:mmddyy>)" --out output/overnight-"$(cat -- <file:mmddyy>)"/run-metrics.json
# after a handover, name the successor org as well:
PYTHONIOENCODING=utf-8 python3 tools/run_metrics.py --start "$(cat -- <file:window_start_iso_with_offset>)" --end "$(cat -- <file:window_end>)" --org "$(cat -- <file:org_session_name>)" --org "$(cat -- <file:successor_org>)" --run-id overnight-"$(cat -- <file:mmddyy>)" --out output/overnight-"$(cat -- <file:mmddyy>)"/run-metrics.json
```

`run-metrics.json` carries the run fields (`RUN_FIELDS` in `tools/run_metrics.py`): sessions with timings and owner-minutes, branches with time-to-land, and `failure_candidates` with a catcher. The candidates are a starting list, not a count: validated on the 11-21 run, the catcher matched 6 of 14 hand-coded rows. The org writes the run's failure table from them (failure, who caught it, fix tier).

**Retro (required before the next swarm).** After the morning landing, write `output/swarm-<MMDDYY>/RETRO.md` (or `output/overnight-<MMDDYY>/RETRO.md`) from `framework/templates/swarm-retro.md`: evidence from `tools/swarm_retro.py evidence` and `claims`, every failure tied to the rule it broke or marked GAP, every correction with its enforcement tier and a lesson row from `tools/swarm_lessons_write.py`. `tools/launch_swarm.py` (and the Workflow hook `tools/check_swarm_retro.py`, once wired in `.claude/settings.json`) refuses the next swarm until `PYTHONIOENCODING=utf-8 python3 tools/swarm_retro.py check --swarm "$(cat -- <file:swarm_mmdd_with_optional_letter>)"` passes; that refusal, not this paragraph, is what makes the retro happen. The morning SUMMARY.md names the previous swarm's RETRO.md and its check result in its first lines.
