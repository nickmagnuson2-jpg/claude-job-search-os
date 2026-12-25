# Swarm retro template

Values reach commands only by file: write each value to a file with the Write tool, at a path you choose yourself that uses only letters, digits, `.`, `_`, `-` and `/` and is never made from the value; run `PYTHONIOENCODING=utf-8 python3 tools/outside_text.py value-path` followed by that path, then put the path it prints where a command shows `<file:NAME>`, keeping the surrounding double quotes exactly as written.

Copy this file to `output/swarm-<MMDDYY>[x]/RETRO.md` (the swarm's own folder; a swarm launched
by `tools/launch_swarm.py` may use `output/overnight-<MMDDYY>[x]/RETRO.md`). Every swarm since
2026-12-03 must have a RETRO.md that passes
`PYTHONIOENCODING=utf-8 python3 tools/swarm_retro.py check --swarm "$(cat -- <file:swarm_mmdd_with_optional_letter>)"` before the next swarm
starts. Two places refuse a launch while one is missing: `tools/launch_swarm.py` (brief_check), and
the Workflow hook `tools/check_swarm_retro.py` once the owner has wired it into
`.claude/settings.json` (it is not wired until then). Each section below says what `check` reads;
the rest is the analysis the check cannot judge.

Stated scope (what the gate does not see): a swarm started with Agent fan-out, headless
`claude -p`, or by hand, unless it leaves an `output/swarm-*` folder; a worktree whose
`.claude/settings.json` does not carry the hook. `check` proves the evidence is a recount of real
transcripts and that every cited rule, file and lesson exists and agrees; it cannot prove the
findings are right or complete.

The order matters: evidence first, then the findings, then the corrections. A finding written
before the evidence files exist is recollection, and the retro exists to replace recollection.

## Step 1: build the evidence with the script (deterministic, no judgment)

```
PYTHONIOENCODING=utf-8 python3 tools/swarm_retro.py evidence --swarm "$(cat -- <file:swarm_mmdd_with_optional_letter>)" --since "$(cat -- <file:launch_iso_with_offset>)" --until "$(cat -- <file:end_of_the_morning_landing_iso_with_offset>)" --transcript "$(cat -- <file:org_session>)".jsonl --out output/overnight-"$(cat -- <file:mmddyy>)"/retro/evidence-"$(cat -- <file:mmdd>)"
PYTHONIOENCODING=utf-8 python3 tools/swarm_retro.py claims --swarm "$(cat -- <file:swarm_mmdd_with_optional_letter>)" --package output/swarm-"$(cat -- <file:mmddyy>)"/morning/SUMMARY.md --package "$(cat -- <file:every_other_morning_file_the_owner_was_told_to_act_on>)" --out output/overnight-"$(cat -- <file:mmddyy>)"/retro/evidence-"$(cat -- <file:mmdd>)"
```

`evidence` reads the org transcript, its subagents and workflow agents, and every other session
transcript in the same project folder modified since `--since` (headless review sessions are
separate files there; `--no-discover` turns that off). It writes counts.json (with the arguments,
so `check` can recount it), events.jsonl, timeline.md and said.jsonl (what the org told the owner), and
embeds `tools/run_metrics.py`'s report, which is project-wide. Every text field that touches a
sealed marker is withheld. It refuses a window under an hour or one with no org record. `claims`
checks every sha and path the morning package names; a package must be a non-empty file inside the
repo. End the window at the end of the morning landing, not at the morning package: the landing
is where the package's claims meet the code.

Record the two files with their hashes (`shasum -a 256 <file>`). `check` requires: the Swarm line
equals the id; each file exists, matches its hash and is swarm_retro output for this swarm; the
evidence window is within a day of the swarm date and a recount of its transcripts gives the same
totals; the claims packages are unchanged since claims ran; claims' ref resolved; and every sha
claims found to be no git object and every path it found missing is named somewhere in the retro
besides the Claims line (a commit off main needs no mention: READY tips are off main until they
land). A relative `--out` is under the main checkout, where `check` reads it.

A swarm dated 2026-12-24 or later also names an evidence sweep made after its last launch:

```
PYTHONIOENCODING=utf-8 python3 tools/learning_ledger.py sweep
```

It writes a new file under output/evidence-sweep/ and prints its path and hash. The file counts, for
each open item, the failed calls of the tools that the item names. For a row with
`read_excerpts: true`, read its cited lines (3 at most) and judge the cause; the count alone does not
show it. In the retro of an earlier swarm, delete the `Evidence sweep:` line.

```
Swarm: <MMDD>[x]
Window: <since> to <until>
Evidence: `<path to counts.json>` sha256:<hex>
Claims: `<path to claims.json>` sha256:<hex>
Evidence sweep: `PATH_TO_EVIDENCE_SWEEP_JSON` sha256:HEX
Author: SESSION_UUID_OF_THE_RETRO_AUTHOR
Plan review: `PATH_TO_PLAN_REVIEW_JSONL` sha256:HEX
Sources: <transcripts and workflow dirs read>
```

## Step 2: the plan review, by sessions other than the author's

The retro finds failures; the plan review tests what the brief promised. Swarms dated 2026-12-23 or
later owe one, and an earlier swarm's retro whose `Plan review:` line is filled in is checked the
same way; leave that line as it is in the retro of an earlier swarm that owes none. A swarm launched
only from a frame (`launch_swarm.py --frame`) has no brief and owes none. Write the stubs, then give the two prompts of `framework/templates/swarm-plan-review.md` to two
sessions that did not write this retro:

```
PYTHONIOENCODING=utf-8 python3 tools/swarm_retro.py plan-claims --swarm "$(cat -- <file:swarm_mmdd_with_optional_letter>)"
```

It writes one row per Outcome, Target and Done when of each section, per ruling id on a section's
Rulings line, per backlog row, per owner ruling and approved proposal of the brief's "Owner rulings this run builds" block, and per
LEARNINGS-MAP.tsv row sent to a section. `check` refuses while a claim of the brief has no row, no
verdict, no evidence or no result; while a PARTLY or NOT MET row cites no existing next item, lesson
row or ruling; while a row's reviewer is the session on the `Author:` line, or its main sha is older
than the last landing inside the Window. It prints the first words of each cited item: read them
against the claim, because an item that exists can still be about something else. Hash the file for
the `Plan review:` line after the last row is filled in.

## Timeline

`check` requires this section to carry the evidence's tool call count. Paste the totals block of
timeline.md and the per-source table. Every number keeps its denominator and says how it was
obtained (the timeline's "How counted" line does that for its own numbers). Add the owner's
messages from events.jsonl in order: they show what was asked and when.

## Log gaps

A swarm dated 2026-12-24 or later has one row here for each gap over 30 minutes between two of the
organizer's log entries, from the first launch to the end of the Window; `check` refuses a gap with
no row. This command prints the gaps, and the launches, grants, questions, push lines, parks, child
agents and handovers that no entry names (nothing when clean):

```
PYTHONIOENCODING=utf-8 python3 tools/swarm_retro.py log-check --swarm "$(cat -- <file:swarm_mmdd_with_optional_letter>)" --until "$(cat -- <file:end_of_the_morning_landing_iso_with_offset>)" --transcript "$(cat -- <file:org_session>)".jsonl
```

Start is the time the command prints; Why takes 20 or more characters. An action with no entry
belongs under Failures when it cost something.

| Start | Why |
|---|---|

## Promised vs true

`check` requires at least one table row whose last cell starts with Yes, No, Partly or Not tested.
One row per claim the session or the morning package made to the owner that a record can test. Sources:
said.jsonl (the org's replies), the morning package, the workstream sections the swarm wrote.

| Claim (where, when) | What the record shows (file, line, or event) | Holds? |
|---|---|---|

A claim the transcript contradicts is a failure row below, root cause `report-inaccurate`.

## Failures

`check` reads the header and every row. One row per distinct failure, not per occurrence: Count
carries the occurrences with a denominator. A swarm with nothing to correct leaves the table empty
and writes a line `None found: <why, 20 or more characters>` under it.

| ID | What happened | Count | Root cause | Rule broken | Correction | Tier | Where it lives | Ledger |
|---|---|---|---|---|---|---|---|---|

Column rules, each read by `swarm_retro.py check`:

- **What happened:** the event and its evidence reference (events.jsonl time and source, a file, a ledger row).
- **Count:** a number with its denominator, e.g. `3 of 3 mutation queues` (`N of M` or `N in M`).
- **Root cause:** one of `brief-gap`, `rule-unenforced`, `gate-bypassed`, `tool-defect`,
  `verification-skipped`, `contention`, `report-inaccurate`, `harness-limit`, `owner-input`.
- **Rule broken:** the existing rule this failure is a fire of: one memory file name
  (`feedback_x.md`, must exist in the live tier) or one repo file (a file, not a directory; must
  exist). Search before writing GAP: use the Grep tool on the lesson's key terms in the live
  memory tier's `feedback_*.md`, `framework/*.md` and `tools/*.py`. `GAP` when no rule covered it. A memory rule must be the `rule` of
  the cited lesson row; a GAP's lesson row must carry `new_rule`.
- **Correction:** what changes so it cannot recur.
- **Tier:** where the correction is enforced, per the Hard Rule on enforcement tier: `gate`
  (a check that blocks), `schema` (a field a writer demands), `record` (a record a run cannot
  skip), `import` (shared code that cannot drift), or `none` (written down only, which is not built).
- **Where it lives:** for a built correction, a file that exists (the gate, the schema's writer, a
  staged file such as `output/.../retro-staging/INSTALL.md`). For `none`:
  `REOPEN when <condition with a number, e.g. "a 2nd fire"> -> <gate|schema|record|import> <file>`.
- **Ledger:** the lesson row this failure became, `lessons-<MMDD>[x]/lessons.jsonl:<line>`, written by
  `tools/swarm_lessons_write.py add --swarm "$(cat -- <file:swarm_mmdd_with_optional_letter>)" --session "$(cat -- <file:session_name_and_hex>)" --kind mistake --lesson "$(cat -- <file:lesson>)" --incident "$(cat -- <file:incident>)"`; when it is a fire of an existing rule, by
  `tools/swarm_lessons_write.py add --swarm "$(cat -- <file:swarm_mmdd_with_optional_letter>)" --session "$(cat -- <file:session_name_and_hex>)" --kind mistake --lesson "$(cat -- <file:lesson>)" --incident "$(cat -- <file:incident>)" --rule "$(cat -- <file:rule_file_name>)"`; when it should become a new rule, by
  `tools/swarm_lessons_write.py add --swarm "$(cat -- <file:swarm_mmdd_with_optional_letter>)" --session "$(cat -- <file:session_name_and_hex>)" --kind mistake --lesson "$(cat -- <file:lesson>)" --incident "$(cat -- <file:incident>)" --new-rule "$(cat -- <file:new_rule_file_name>)"`.
  The row must be a valid lesson row of THIS swarm, cited by one failure only. `--rule` names the
  rule this is a fire of, so `memory_write.py bump-from-lessons` can bump its occurrences once
  the owner disposes the row.

## How each correction reaches the knowledge base

- **Every failure** becomes a lesson row (the Ledger column). `tools/learning_ledger.py` reads
  `output/lessons-*/lessons.jsonl` as its swarm-lessons lane, and `tools/launch_swarm.py`
  refuses the next swarm until each row of a swarm dated 2026-12-02 or later has a disposition
  (`swarm_lessons_write.py dispose ... --disposition bump|new-rule|skill|drop|fixed`). the owner's
  review path is that disposition step, not the retro author's judgment.
- **A tooling failure** (a script rejected valid input, a hook false positive) also goes to the
  friction ledger: `tools/friction_log.py append "$(cat -- <file:surface>)" "$(cat -- <file:nature>)" --fix "$(cat -- <file:what_was_done_instead>)"`.
- **A fire of an existing memory rule** is named with `--rule`, so the bump happens through
  `memory_write.py bump-from-lessons` after disposition, never by hand.
- **A decision the owner must make** (install a staged gate, approve a waiver) is registered blind with
  `tools/decision_write.py add`, not asked in prose.
- **A `new-rule` disposition needs the rule file.** `swarm_lessons_write.py dispose
  --disposition new-rule` refuses until the named file exists in the memory tier, so a GAP closes
  only when a rule is written.
- **The retro author does not edit memory files.** Proposals go through the lesson rows.

## Corrections not built

List every row with Tier `none`, and every staged correction that waits on an owner install, with
the owner action in dependency order. This is the list the owner acts on.

## Where the morning package points

The morning SUMMARY.md of the NEXT swarm names this file in its first lines: "Retro of the last
swarm: output/swarm-<MMDDYY>/RETRO.md (check: pass|fail)". The close-out section of
`framework/templates/overnight-brief.md` requires it.
