---
name: standup
description: Morning briefing — pipeline health, today's top 3 actions, pending outreach, corpus state, and a momentum read of the search state
argument-hint: [none]
user-invocable: true
allowed-tools: Read(*), Glob(inbox/*), Glob(data/reflections/*), Glob(data/workbooks/*), Bash(PYTHONIOENCODING=utf-8 python3 tools/standup_collect.py:*), Bash(PYTHONIOENCODING=utf-8 python3 tools/promotion_schema.py reach:*), Bash(PYTHONIOENCODING=utf-8 python3 tools/mutation_trend.py first-run), Bash(PYTHONIOENCODING=utf-8 python3 tools/fetch_source_email.py:*), Bash(ls:*), Bash(stat:*), Write(data/weekly-review-log.md), Bash(PYTHONIOENCODING=utf-8 python3 tools/outside_text.py value-path:*)
---

# Standup — Morning Briefing

Values reach commands only by file: write each value to a file with the Write tool, at a path you choose yourself that uses only letters, digits, `.`, `_`, `-` and `/` and is never made from the value; run `PYTHONIOENCODING=utf-8 python3 tools/outside_text.py value-path` followed by that path, then put the path it prints where a command shows `<file:NAME>`, keeping the surrounding double quotes exactly as written.

Reads five data files and generates a focused daily brief. Output is in-chat only. The one write is Step 2w's: on the first working day of the week it prepends the week's Top 5 to `data/weekly-review-log.md` (S6, 2026-10-29). The same step runs the rule reach measure, which writes its own record under `output/rule-reach/`. Nothing else is written to disk.

## Instructions

### Step 0: Route the day's work (summary, not a gate)

Read `framework/decision-tree.md`. If Nick has named something to make or send today, state the branch in one line, as a field in the brief: `Branch: <number> <name>. Entry: <skill>. Build log: <path or none>.` If nothing is named, write `Branch: none named` and continue. This step never blocks the briefing and does not prevent a build: the checks that can stop one are the hooks named in `framework/artifact-workflow.md` section 6.

For branch 6, open `framework/artifact-workflow.md` section 1 (Q0-Q4) and render the `Builds:` line from the `build_check` probe (Step 1).

### Step 1: Load Data

**Run all preprocessing in ONE call:**
```bash
PYTHONIOENCODING=utf-8 python3 tools/standup_collect.py --repo-root .
```
It runs the Step 1 scripts in parallel (pipeline_staleness, outreach_pending,
networking_followup, todos_summary `--top-n 6`, check_automation_health, attention,
conversations_metric, source_check due, workstream_state `--render`, role_queue_read
`--top 5`, build_check, sent_artifacts) and prints one JSON: `results.<name>.data` is each script's parsed output,
`failed` names any that produced no usable output, with its stderr; `partial` names any that exited nonzero but still printed data (workstream_state does this when a probe errors), which you use while saying what failed. **Do not start these scripts
yourself in a shell loop.** zsh passes `"x.py --flag"` as one argument, which failed every
script on five mornings before this collector existed. A name in `failed` is a source to
degrade on (say which one is missing in the brief), never a reason to stop.

`skipped` maps each source the collector did not run to a one-line note: its input does not exist
for this user (no `data/source-checks.json`, no Gmail connection, no Claude Code memory folder
for the project, no scheduled job from `tools/launchd/` installed). A skipped source is not a
failure and its section of the brief is left out. Show one line, only when `skipped` is
non-empty: `Not set up (skipped): <name> (<note>); ...`. A new user sees this on day one; it
tells them what exists to set up later, not that something broke.

**Calls with no prep file (from `calls_without_prep`, the first key of the JSON): the first lines of
the brief, above automation health, the checkout nudge and the date header.** The script finds every
call of today and tomorrow in the pipeline, the open to-dos and the follow-up lines, and looks for
its prep file. Do not rebuild the list yourself. One line per entry of `calls`, in its order; a
`newest_prep` that is not null is a file of an earlier call, so name it as old. One line per entry of
`undated`: a text with a call and a clock time whose date the script could not read, so it may be
today. One line per entry of `unreadable`: an unread source is not "no calls". When all three are
empty, print nothing.

**On `workstream_state.py` — the registry, and the one rule that makes it honest.**

It runs each workstream's declared probe and rewrites that file's `STATE-BLOCK`. Read
`summary.surfacing`, `summary.names`, and each row's `state` / `value` / `previous`.

**After the brief has actually been rendered to Nick — and only then — advance the ack:**

```bash
PYTHONIOENCODING=utf-8 python3 - <<'PY'
import json, subprocess, sys
from pathlib import Path
sys.path.insert(0, "tools")
import workstream_state as ws
rows = list(ws.scan_registry())
vals = {r["name"]: r["value"] for r in rows if r.get("surfaces") and "value" in r}
if vals:
    ws.acknowledge(ws.REGISTRY / ws.OBSERVATIONS, vals)
    print(f"acked {len(vals)}: {sorted(vals)}")
PY
```

**Never acknowledge before rendering.** The ack is what makes "changed" mean *changed since
Nick last saw it*. If the brief is interrupted between the probe run and the display, an
un-advanced ack re-surfaces the change next morning — the failure direction is "shown twice",
never "silently dropped". Advancing it inside the runner would invert that and rebuild the
career-scanner defect: state moving forward whether or not a human ever saw it.

**OUTCOME METRIC (from `conversations_metric.py`) — surface THIRD, and it is the headline number of the brief.**

Nick changed the primary metric on 2026-09-01: *"My metric that I first is outreach: number of outreach
sent. I need to start thinking about interviews and conversations had. I need to actually get those
outcomes up and then determine how I schedule my day based off of how I can get those things."*
**Outreach sent is an INPUT. Conversations and interviews had is the OUTCOME.** Lead with the outcome.

Render exactly one line, immediately under Queues:

```
🎯 **Conversations & interviews had:** 7d **N** · 30d **N** · 90d **N**   (outreach sent: 7d N · 30d N · 90d N)
```

Four rules, all mandatory:

- **Never render a `null` count as `0`.** If `complete: false`, append
  `⚠️ metric incomplete — unreadable: <unreadable_sources>`. A source that silently zeroes turns
  "no conversations" into a lie, which is the one failure this metric exists to prevent.
- **Never compute or state a conversion rate.** The script deliberately does not return one, because
  conversations in a window are not caused by that window's outreach (lag, plus interviews also arrive
  via applications). Show the two counts side by side and let the gap speak.
- **`interviews.untagged[]` is surfaced when non-empty**, as
  `(N progress file(s) have no stage: tag and were not counted)`. Uncounted is not zero.
- **`outcome_counts` are NOT conversations.** They are loop results (offer/rejection news). Mention
  them only if non-zero in 7d, as a separate clause.

**Builds and sent artifacts (from `build_check` and `sent_artifacts`, i.e. `tools/sent_artifact_check.py`) — one line each, under the outcome metric, only when there is something to say.**

`results.build_check.data` lists every `output/**/BUILD-LOG.md` and its flags. Render
`Builds: [N] open · <slug> (V<n>, step <n>, sent [N]d ago, opened: [N | unknown], flags: <...>, failed checks: [N])`. Name each failed check under a build that has any: a log can show `flags: none` and still have failed a check
when it returns a build or a warning. Zero logs is a warning line, never `0 builds`.

`results.sent_artifacts.data` lists Gmail Sent messages carrying an attachment or a link
that no BUILD-LOG `sent:` line, rendered CV, or `data/sent-artifact-ack.md` line explains.
Render `Sent artifacts unexplained: [N] · <date> <to> <subject>` per flag. Each one is a real
send with no record: name it, and Nick either opens its BUILD-LOG after the fact or writes one
ack line with a reason. An auth error is a failed source, never `0 flags`.

**New roles: the daily apply/skip/outreach table (`role_decision_write.py`) — directly under the outcome metric.**

This is THE drain for the role queue, and the owner's fit call before any research
(ruling 2026-12-09 14:23 and 14:37): every pending role, numbered, with its source and fit
lines; he marks rows apply, skip or outreach; only the apply and outreach rows go into that
night's applications batch. From 2026-08-11 to 2026-09-02 the scanner wrote ~30 roles a
night that nobody saw (it wrote `data/inbox.md` while this skill globbed a directory that
never existed); pinned by `tests/scripts/test_role_queue_path_contract.py`.

First the queue-health lines, from `results.role_queue.data` (already run by `standup_collect.py`),
every day whatever the count:

- **`exists: false` is NOT zero.** Render `⚠️ career scan has not produced a queue — check
  the job`, never "0 new roles", and skip the table.
- **`is_stale: true`** → `⚠️ scan is [N]h old`. A daily job silent for 36h is broken, not quiet.
- **`fetch_failures > 0`** → `⚠️ [N] board(s) failed to fetch: [companies]`, always. Every ATS
  parser returns `[]` on HTTP error; a scan that examined nothing must never look like a scan
  that found nothing.
- **`pending_overflow: true`** → `⚠️ [N] roles pending acknowledgement`: the queue fills
  faster than this step drains it.
- **`fit_overlay_warning`** is rendered in the Drift step below, every day (115.F3).

Then the table (date = today, `YYYY-MM-DD`):

```bash
PYTHONIOENCODING=utf-8 python3 tools/role_decision_write.py --repo-root . table --date <today>
```

Show `output/nightly-applications/<today>/decision-table.md` as written: one row per pending
role (number, company, role, location with secondary locations, posted pay, score, fit,
posted, source, link), ordered by score with no score cut. A role matching a closed pipeline
row carries `(previously: <stage>, <date>)`. **A second /standup the same day** gets exit 2
with `a table for <today> already exists`: show the existing
`output/nightly-applications/<today>/decision-table.md` and keep deciding on ITS row numbers,
the ones the owner already read. Never pass `--replace` once he has seen the table: a rewrite
after a new scan renumbers the rows under him. Any other exit 2 is a refusal: print its
`error` and do not build a table by hand. Ask the owner for row numbers with a, s or o in his own words; rows he
does not name stay in the queue for tomorrow.

For each row he marks, record it with his words verbatim (one call per row). The words go
in a file written with the Write tool (the `words` file), so an apostrophe in them ("I'd", "don't")
cannot end the string:

```bash
PYTHONIOENCODING=utf-8 python3 tools/role_decision_write.py --repo-root . decide --date <today> --row <N> --decision DECISION --words "$(cat -- <file:words>)"
```

`DECISION` is `apply`, `skip` or `outreach`, written in place.

`decide` writes the mark to `data/role-decisions.jsonl` FIRST and then acks that one row out
of the queue BY KEY (`role_queue_read.acknowledge`), never by count, so a role a scan inserted
after the table was read is never consumed unseen. It refuses a row not in today's table, empty
words, and a second mark on a row; a changed mind is `--supersede`. Never use
`role_queue_read.py --ack-all` here.

Then export, and print the counts for the evening ask:

```bash
PYTHONIOENCODING=utf-8 python3 tools/role_decision_write.py --repo-root . export --date <today>
```

Render `🎯 Tonight's batch: [apply] apply · [outreach] outreach ([skip] skipped, [unmarked]
left for tomorrow)`. `output/nightly-applications/<today>/apply-rows.json` (schema
`apply-rows/1`) is what the evening applications brief reads; with 0 apply and 0 outreach
rows there is no batch tonight.

**Drift (from `results.role_queue.data.target_drift`) — EVERY day, whatever `new_count` is.**
The scan writes its drift report into the queue every night; before kb-drift-1128 this
skill rendered the queue only when `new_count` was non-zero, so on a quiet night drift
reached nobody (its only other renderer, `/scan-companies`, ran in 0 of 192 sessions in
30 days). Read `target_drift` and its nested `fact_drift` (the `tools/facts.py` sweep):

```
🧭 **Drift:** goals.md last reviewed 2026-01-01 (21 days; limit 14) · Fact records missing (NEEDS-NICK N2)
```

- **`results.role_queue.data.fit_overlay_warning`, when non-null, is one item, first**, as
  `⚠️ <fit_overlay_warning>`. It means data/calibration/fit-spec.yaml could not be used, so
  the scan ranked every role without the revealed-fit overlay (115.F3). Null (`fit_overlay`
  loaded, absent, or a queue written before the key) adds nothing.
- **Each `target_drift.problems` entry is one item**, as written.
- **`fact_drift.error` containing "no fact records"** is its own item, `Fact records
  missing (NEEDS-NICK N2)`: no record is in a home yet, so no copy was checked. It is
  never a stale-fact count.
- **Any other `fact_drift.error`** is `Fact sweep could not run: <error>`.
- **Otherwise, counted hits** are `Stale facts: [N] lines (copies [X], artifacts [Y])`
  from `fact_drift.scopes.*.hits`, plus the first `path:line key` from `first_hits`.
- **`target_drift` present but no `fact_drift` in it** (a queue written before
  kb-drift-1128, which is every morning until the next scan writes) adds the item
  `Fact sweep not in this queue (written before kb-drift-1128).` It is never read as clean.
- **No queue, or no `target_drift` in it, is "drift unknown"**, never "no drift". The
  same null-vs-zero rule as the roles above.
- **A `target_drift` with no item from any rule above is `No drift.`**, said once; this
  step never renders as silence.
- The morning page renders the same block (`tools/morning_page.py` `drift_view`). Where
  this list and `drift_view` differ in wording or in how many `path:line key` lines show,
  `drift_view`'s output is the one to copy.

**New companies (from `results.company_queue.data`, `tools/company_queue.py`) — MONDAYS (first working day of the week) only, or whenever `oldest_first_seen` is more than 7 days old.**

The weekly discovery job writes here, not to the inbox (funnel-intake decision 3, Nick 2026-11-06). Before this queue it left 44 unread blocks in `data/inbox.md`. Render at most 4 lines:

```
🏢 **New companies:** [pending_companies] waiting ([pending_people] people) · oldest [oldest_first_seen]
- [Name] ([score]) — [description, ~10 words] [· lane X] [· rec: Y] [· bench: Z] [· ⚠️ pipeline: <pipeline_note>] [· possible match: X] [· possible duplicate of Y] [· location unverified]
```

Each company stays one line. Omit a bracket when its key is null: rows from the weekly job carry no `lane`, `recommendation`, `bench` or `pipeline_note`; rows from `/discover-companies` do. `fit`, `bench_note`, `stage_text`, `url` and `slug_guess` stay in the queue (`company_queue.py read --top 25` shows them) and are shown only when Nick asks about a company.

- `exists: false` is NOT zero: say `⚠️ discovery queue unreadable: <reason>`.
- Nick decides each one in plain words; run the decision for him, one company at a time:
  `PYTHONIOENCODING=utf-8 python3 tools/company_queue.py --repo-root . decide --name "$(cat -- <file:name>)" --accept`, or, to reject, `PYTHONIOENCODING=utf-8 python3 tools/company_queue.py --repo-root . decide --name "$(cat -- <file:name>)" --reject --reason "$(cat -- <file:reason>)"` (his words go in the `reason` file).
  Accept checks for a public Ashby / Greenhouse / Lever board, then adds a scan target. The board check has three outcomes; say which one happened:
  - **a board was found:** scan target with `ats` and `slug` (an empty board, 0 postings, is still a scan target and shows on the empty-board line below);
  - **every probe answered and none found a board:** outreach-only target, and say so;
  - **the check could not conclude:** `decide` returns `"code": "board_check_failed"`, writes nothing, and the company **stays queued**. This happens when a probe failed (for example a timeout, 5xx or rate limit), when no board slug can be built from the name, or when the name has a letter with no ASCII form and no board with postings was found (the slug that was never built may be the real board). Show Nick the `message` (it carries the reason) and ask whether to retry the accept later or reject. Never record it outreach-only on his behalf, and do not add the target by hand with `act_apply.py`: that adds the scan target without moving the queue entry, which then stays pending.
  Any other error code (for example `already_known` or `act_apply_failed`) also writes nothing to the queue and leaves the company queued: show Nick the `message` as it is, and do not describe it as one of the three outcomes above.
  Reject records it so the collector never proposes it again (funnel-intake decision 1).
- Reading never consumes; nothing is acknowledged. A company leaves the queue only when decided.
- Zero pending renders nothing.

**Empty ATS boards (from `results.company_queue.data.empty_boards`) — EVERY day, whenever non-empty.**

Nick, 2026-11-19: "empty boards can stay scan targets, but I want them to bring it up." A board with zero postings is still a scan target; this line says so until he has seen it. One line per entry in `empty_boards`, worded by `source`:

```
📭 **Empty board:** [name]: [ats]/[slug] had 0 postings when accepted [detected_on]; still a scan target
📭 **Empty board:** [name]: [ats]/[slug] dropped to 0 postings in the scan of [detected_on]; still a scan target
```

- `source: accept` takes the first wording, `source: scan` the second (Nick 2026-11-21, "4, sure": a target whose board later drops to 0). Per his rulings the same day, the scan flags a board only the first night it reads 0 after a scan that saw postings, never one that has never had postings, and not again while it stays at 0. The line goes away by itself the first night the board has postings again, acked or not, or once it is no longer a scan target.
- Two entries can share a name (two boards for one company). Then the ack needs the board: add `--board <ats>/<slug>`, as the line prints it; a bare `--name` that matches two is refused and clears nothing.
- `empty_boards: null` is NOT zero: the queue was unreadable (the `⚠️ discovery queue unreadable` line already covers it).
- After Nick has seen the line, clear it: `PYTHONIOENCODING=utf-8 python3 tools/company_queue.py --repo-root . ack-empty --name "$(cat -- <file:name>)" [--board "$(cat -- <file:board>)"]`. The `--board` part is required when two lines share the name; copy the `ats/slug` pair from the line into the `board` file. Reading never clears it.

**Cross-model findings (from `cross_model_gate.py`) — surface whenever non-empty.**

```bash
PYTHONIOENCODING=utf-8 python3 -c "
import sys; sys.path.insert(0,'.')
from pathlib import Path
from tools import cross_model_gate as g
print(g.summary(Path('.')))"
```

This is the consumer half of `/verify` (renamed from `/codex-verify`). Built 2026-09-03 with the drain still
fresh: a Codex report written to `output/analysis/` and read by nobody is the
career-scan defect in a new costume, and the whole reason findings carry a
`disposition` is so an unresolved one cannot be quietly filed away.

- **Open findings are listed**, most severe first, as
  `🔍 [P0] <summary> — from <report>`. A finding stays open until it is dispositioned
  (fixed / rejected with a reason / parked with a reason).
- **`waivers` is surfaced when non-zero**, as `⚠️ [N] cross-model waiver(s) recorded`.
  Nick's condition for this not being theatre was that skipping is a conscious act; a
  waiver count nobody sees is how it stops being one. A rising count is the signal that
  the gate is being routed around rather than used.
- **Parked findings get their own section** for as long as they stay parked: verified
  real, deferred with a reason, NOT closed. Parked P0s awaiting Nick's acceptance come
  first, by name, because they are blocking pushes and only he can clear them
  (`finding_write.py accept`). The P0s grandfathered on 2026-10-14 are counted, not listed.
- **Nothing open, nothing parked and zero waivers renders nothing at all** — same rule
  as the role queue. A daily "0 findings" line trains the reader to skip the section.

Empty queue with `new_count: 0` renders **nothing at all** for the roles — a daily
"0 new roles" line trains the reader to skip the section, which is how the original defect
stayed invisible. The Drift step above is exempt: it renders every day, the fit overlay warning
included.

**This metric drives Today's Top 3 (mandatory).** After computing it, ask: *what would produce a
conversation this week?* If the **7d conversations count is 0 or 1**, Today's Top 3 must be shaped
toward creating conversations — follow-ups on live threads, scheduling asks, warm intros, recruiter
replies — and **not** toward research, tooling, or corpus work, whatever `top_n` ranked. Say so
explicitly in one line: `Top 3 is conversation-shaped: 7d conversations = N.` If 7d is 2+, rank
normally. Origin: 2026-09-01, Nick's metric change, wired here rather than `/weekly-review` because
he did not run that skill (deleted 2026-10-29).

**Learning lanes (from `results.learning_ledger.data`, S7):** one line, `Learning lanes: <due_total> due across <N> lanes`, inside the queue-depth block below. `due_total` counts the records `learning_state` calls due across all five capture lanes (memory: occurrences reached the rule's own `reopen_at`; friction and lessons: the ladder, 2, on an open row), plus the rulings lane (S6, 2026-11-29): a correction Nick made in the decision queue whose one-line why has not yet become a rule (`decision_write.py close-candidate` closes it), plus the swarm-lessons lane (Q97, 2026-12-04): a swarm lesson that needs Nick, from a swarm dated on or after 2026-12-02 (learning_ledger.classify_swarm_lessons). No other surface shows these. If the source failed, say "learning ledger unavailable" and continue. **Swarm lessons (Q97, 2026-12-04), same line:** append ` · swarm lessons: <lanes["swarm-lessons"].due> due, <lanes["swarm-lessons"].open_pre_cutoff> older open`. Due is a swarm lesson that needs Nick (names no rule, names two, proposes the rule, or its rule file cannot take a fire) from a swarm dated on or after 2026-12-02; older open is the same kind from earlier swarms, awaiting Q97's triage. Print both numbers even when 0; if the `swarm-lessons` lane is missing from `lanes` (listed in `absent`), print `swarm lessons: absent`. Never dispose a lesson from /standup.

**Decision queue (from `results.decision_check.data`, S6 2026-11-29):** lines after the memory-freshness line in the queue-depth block, each only when its list is non-empty. Read the lists whatever `status` says: `check` sets `problems` for unrelated defects (a stale topic anchor, an interrupted add) and still returns both lists, which is why the collector reports it as partial, not failed. (1) `unwritten_next`: a ruling whose next item no workstream file accepted, so it is work nobody holds. Print `⚠️ Ruling with no next item: <id> for <intended> (<refusals>): <action>`, one per entry. (2) `rule_candidates_open`: corrections Nick made whose one-line why has not yet become a rule. Print `Corrections awaiting a rule: <ids>`. (3) If `status` is `problems`, add `Decision queue: <N> problems, run decision_write.py check`. Print `Decision queue unavailable` when `results.decision_check.data` is null (the source failed) or carries any other `status` than `ok` or `problems` (check refused, e.g. `org_file_split`, and returned no lists); never print nothing in that case, because silence reads as a clean queue. Never resolve, pick or close anything from /standup.

**Rulings without action (from `results.ruling_action.data`, L3 2026-12-02):** one line in the queue-depth block, after the decision-queue lines: `Rulings without action: <unlinked_count> (last 14 days: <unlinked_recent_count>)`, then the newest 3 `unlinked` keys. A ruling is linked when a to-do or pipeline row cites its key (`Q<n>` or `<workstream>@<YYYY-MM-DD HH:MM>`); the fix is a `todo_write.py add` whose Notes carry the key, never a /standup edit. If the data is null, print `Ruling probe unavailable`.

**Memory freshness (from `results.memory_freshness.text`, B4 2026-11-22):** print the one line verbatim, inside the queue-depth block below, after the learning-lanes line. It counts memory rules as current / unverified / unknown by kind, from the nightly `memory_usage.py` transcript scan, and says what changed since the last run. **Never call a rule "unused" or suggest deleting one from this line:** unverified means no re-confirmation was observed, and the scan has known gaps. If the line says "no run yet" or the source failed, say "memory freshness unavailable" and continue.

**Example-only findings (from `results.example_only.data`, RULING Q298 b 2026-12-18):** inside the queue-depth block, after the rulings line. A design-page review finding that named one input and not the class of input that gets through is recorded example_only. Print `Example-only findings open: <open_count>` and the first 3 `addr` values from `open`, only when `open_count` is above 0. If the data is null, print `Example-only probe unavailable`. Never disposition a finding from /standup.

**Typed claims (from `results.doc_probe.data`, S12 2026-11-29):** inside the queue-depth block, after the memory-freshness line. `doc_probe` re-measures every typed claim pinned to a probe and every staged hash in a recent INSTALL.md. Read the data whatever its exit status: exit 1 means drift and still carries the lists, which is why the collector reports it as partial. (1) For each row in `drift` (at most 5, then `+N more`), print `⚠️ Typed claim drifted: <file>:<line> typed <claim>, measured <value>`. (2) If `error_count` is above 0, print `Typed-claim probes failing: <error_count>`. (3) If neither applies and `ok_count` is above 0, print `Typed claims: <ok_count> re-measured, no drift`. (4) If `ok_count`, `drift_count` and `error_count` are all 0, or `results.doc_probe.data` is null, print `Typed claims: nothing re-measured` and never print nothing in that case, because silence reads as no drift. Never edit a claim or an INSTALL.md from /standup.

**Queue depth (from `attention.py`) — surface SECOND, right below automation health.** This is the only place the promotion backlog is ever seen: `attention.py` runs the scan itself, and no job writes it to a file. Render a single compact block, never a duplicate of the Pipeline/Inbox sections below:

```
📥 **Queues:** inbox N · todos N overdue (oldest Nd) · promotion N (N partial) · pipeline N stale — **total N**
```

Three rules for this block:
- **`complete: false` is surfaced, always.** Append `⚠️ N of 4 queues unreadable: <names>`. A queue that silently drops out turns "nothing needs attention" into a lie — a skipped queue reports `count: null`, never `0`, and you must not render a null as a zero.
- **Every count keeps its denominator** where the JSON provides one (`157 / 160`). A bare count is not a finding.
- **`partial` is called out separately** from the promotion total. A half-landed rule needs its enforcement finished; an untouched one needs a tier chosen. Different work, so don't merge the numbers.

If `total_open` is `null`, say `Queues: UNREADABLE` rather than omitting the line — the absence is the signal.

**Automation health (from `check_automation_health.py`) — surface FIRST if anything is wrong.** This is the independent watchdog: it lives outside the launchd jobs so a scheduler failure is caught even when the jobs (and their own in-process alerts) are dead. If `warnings[]` is non-empty, prepend a block at the very top of the brief, above the date header:
```
⚙️ **Automation health:** [each warning on its own line]
```
The two failure modes it catches: (1) **Gmail fetch stalled** (`last_refresh` older than the threshold) — your email-derived pipeline/inbox data is going stale; (2) **a launchd job is broken** (non-zero last exit). If `warnings[]` is empty, surface nothing (don't add a "healthy" line — keep the brief clean). Origin: 2026-06-15 — all 8 launchd jobs silently died for ~2 weeks (stale `com.apple.macl` xattr on log files after a macOS TCC update → `EX_CONFIG`); the in-job Gmail alert couldn't fire because the job never ran. Fix for a poisoned log is to delete it so launchd recreates it fresh.

**Critical: do NOT bypass `todos_summary.py` by reading `job-todos.md` yourself.** The file is long (often 500+ lines) and silent truncation by Read produces a confidently-wrong Top 3 (origin: 2026-05-13 standup miss — see `memory/feedback_todos_full_file_read_required.md`). The script is the source of truth for ranking; Read `data/job-todos.md` only for cross-checking specific tasks you found in the JSON output.

**Morning-starter check (built into `todos_summary.py`):**
The script also returns `morning_starter.{path, exists, content_preview}`. If `exists: true`, the file at `data/workbooks/_morning-starter-YYYY-MM-DD.md` is the canonical source of today's chain. Read it in full, and use its **Sequence** section to construct Today's Top 3 — overriding the script's `top_n` ranking for the Top 3 itself (the chain is the day's shape; the rest of `top_n` is supporting context). Origin: `memory/feedback_morning_starter_doc_pattern.md`.

**Close the morning-starter read todo (mandatory if morning_starter.exists == true):**
After reading the morning-starter file, close its companion `READ FIRST: data/workbooks/_morning-starter-YYYY-MM-DD.md` todo. `/standup` is the closure point for that todo — nothing else closes it.

```bash
PYTHONIOENCODING=utf-8 python3 tools/todo_write.py done "READ FIRST: data/workbooks/_morning-starter-$(date +%Y-%m-%d).md"
```

Parse the result:
- `status: ok` → report inline at the top of the brief: `✓ Morning-starter read todo closed.`
- `status: error, "No task found"` → skip silently (todo may have been closed in a prior /standup run today).
- `status: error, "Multiple matches"` → display matches; ask Nick which to close.

Origin: 2026-05-14 audit. Skill workflows that consume trigger todos must close them, not just read them.

**Also read in parallel:**
1. `data/goals.md` — current phase, this week's focus, search thesis
2. `data/job-todos-daily-log.md` — daily progress log (for checkout nudge check)
3. `data/decisions.md` (most recent 2-3 entries) + `data/accomplishments.md` (most recent entry) — for the momentum read in Step 2: the latest strategic decision is current-direction context, the latest win is momentum fuel. Skip silently if missing.
4. `data/reflections/_longitudinal.md` (if present) — read the TOP entry only (newest). Surface 1-2 headline lines from its three axes (thinking patterns / decision biases / communication tendencies) as the longitudinal read in the Momentum Read. This is the `/my-world` deep-pass output; skip silently if the file does not exist.

Also check `inbox/` for any captured items: `Glob(inbox/*)` — list filenames only.

**Corpus state check (run in parallel with the above):**
```bash
ls -lt data/reflections/*.md 2>/dev/null | head -20
ls -t data/projects/*.md 2>/dev/null | head -1 | xargs ls -lt 2>/dev/null
ls -lt data/professional-identity.md data/conviction.md 2>/dev/null
ls -lt coaching/coached-answers/*.md 2>/dev/null | head -5
```
Use to compute "unsharpened reflection count" — see Step 2 corpus-state block.

**Checkout nudge check (run after loading daily log):**
Check if an entry exists for **yesterday's date** (look for `### YYYY-MM-DD` header matching yesterday). If no entry for yesterday is found, prepend this one-line nudge at the very top of the brief output (before the date header):

```
💡 Yesterday's checkout wasn't logged — run `/checkout` when wrapping up today.
```

If yesterday's entry exists, skip silently.

### Step 1c: Overnight run (read last night, arm tonight)

**GATE FIRST — this entire step is conditional, and the default is silence.** Render nothing,
not even the heading, unless BOTH conditions below hold. A daily report on a job that is not
running is the same defect as a daily "0 new roles" line: it trains the reader to skip the
section, which is how the career-scan drain stayed invisible for three weeks.

```bash
sweep_plist=$(ls tools/launchd/*.mutation-sweep.plist 2>/dev/null | head -1)
[ -n "$sweep_plist" ] && launchctl print gui/$(id -u)/"$(basename "$sweep_plist" .plist)" > /dev/null 2>&1
echo "sweep_armed=$?"   # 0 = loaded; non-zero = not scheduled (or no sweep job in this repo)
```

**`sweep_armed` non-zero means SKIP STEP 1c ENTIRELY.** The sweep is a TEMPORARY job,
deliberately absent from `tools/launchd/install.sh`'s `PLISTS` array, and it is unloaded once a
campaign finishes. Not-armed is the normal resting state, not a fault. Do not warn about it, do
not offer to arm it, do not run `mutation_trend.py record` or `show`. Say nothing. (Step 2w's
`first-run` line reads other data and does not depend on the sweep.)

If armed:

```bash
PYTHONIOENCODING=utf-8 python3 tools/mutation_trend.py record --note "overnight $(date +%Y-%m-%d)"
PYTHONIOENCODING=utf-8 python3 tools/mutation_trend.py show
PYTHONIOENCODING=utf-8 python3 tools/mutation_report.py
```

**`record` returning `skipped` is NOT the only "nothing happened" case, and it is the weaker
one.** `skipped` fires only when `baseline.jsonl`'s mtime is unchanged. A sweep that runs every
night and measures nothing still APPENDS rows, so the mtime moves and `skipped` never fires —
the brief then reports a stale survival number as if it were fresh, every single morning, which
is the exact failure this step was built to prevent.

**So compare the numbers, not the timestamp.** Read the last two rows of the trend file
(`tools/mutation_state.py` owns the path — never hardcode it, the store was renamed on
2026-09-08 and three hardcoded copies in this file broke silently):

```bash
PYTHONIOENCODING=utf-8 python3 -c "
import json, sys, collections; sys.path.insert(0,'.')
from tools import mutation_state as m
rows=[json.loads(l) for l in open(m.trend_path()) if l.strip()]
a,b=(rows[-2],rows[-1]) if len(rows)>1 else (None,rows[-1])
moved = a is None or (a['survived'],a['tools_scored'])!=(b['survived'],b['tools_scored'])
print('measurement_advanced=',moved)
base=[json.loads(l) for l in open(m.baseline_path()) if l.strip()]
latest={}
for r in base: latest[r['tool']]=r          # last row wins == current state
hist=collections.Counter(r['tool'] for r in base if r.get('status')=='error')
stuck={t:hist[t] for t,r in latest.items() if r.get('status')=='error'}
print('stuck_tools=',len(stuck),'max_retries=',max(stuck.values()) if stuck else 0)
for t,c in sorted(stuck.items(), key=lambda kv:-kv[1]):
    e=latest[t].get('elapsed')
    kind='TIMEOUT' if e and e>=290 else 'fast-fail'
    print(f'  {t}  nights={c}  elapsed={e}  {kind}')
"
```

**`measurement_advanced=False` is the headline finding**, not a footnote: the sweep ran and
banked nothing. Report it as a broken night, never as a coverage number.

**`stuck_tools` is the futile-retry detector and it outranks the coverage percentage.** A tool
with 3+ error rows is being re-attempted every night and failing the same way, burning the whole
run. Six nights of this went unreported because nothing looked at it. When `stuck_tools > 0`,
that is the Overnight Run section — surface the tools and the retry count, and say plainly that
the sweep is not making progress. Diagnose before arming anything.

**A `baseline_red` verdict has two causes that need different fixes, and conflating them wastes
a night.** Check `elapsed` on the error row: a sub-second failure is a genuinely red or
uncollectable mapped test set, while an elapsed at or near `DEFAULT_TIMEOUT` (300s) is a TIMEOUT
being mis-reported as a red suite. Per [[feedback_baseline_red_can_be_a_timeout_not_a_failing_suite]].
**Verify a fix against a tool that is actually stuck** — checking a tool that was never in the
stuck set proves nothing about the set.

**Arming tonight** (only when the sweep completed AND `mutation_report` shows full coverage AND
`stuck_tools` is 0):

```bash
PYTHONIOENCODING=utf-8 python3 -c "
import shutil, sys, time; sys.path.insert(0,'.')
from tools import mutation_state as m
src=m.baseline_path(); dst=src.with_name(f'baseline.pre-{time.strftime(\"%m%d%y\")}.jsonl')
shutil.copy2(src,dst); print('snapshot:',dst)"
PYTHONIOENCODING=utf-8 python3 tools/mutation_sweep.py --targets
```

`--targets` is not optional on a rebuild: it re-derives the tool list (a tool only enters the
sweep once it has a collected suite, so ported tests ADD targets — 110 to 125 on 2026-09-02) and
populates the `own` field.

**Do NOT truncate `baseline.jsonl`.** This step used to end with `: > .../baseline.jsonl` and
that line is removed deliberately (2026-09-13, Nick's call). The sweep resumes by tool name
against whatever the file holds, so clearing it buys nothing and is the only operation in the
system that can destroy banked measurement. The snapshot above is belt-and-braces, not a licence
to clear.

**Do NOT arm while a sweep is in flight.** Check the state the run leaves, not a process name:
`PYTHONIOENCODING=utf-8 python3 -c "import sys; sys.path.insert(0,'tools'); import conftest_guard as g; print(g.stranded_backups())"`
must print `[]`. A `pgrep`/`ps aux | grep` poll matches the polling shell whenever its loop body
names the tool, and never exits (per [[feedback_a_poller_must_not_match_itself]]).

### Step 1b: Read Manifest (mandatory before synthesis)

Before producing the brief in Step 3, emit a Read manifest as an internal-check step:

```
## Read manifest
**Files Read in full this session:**
- [each file path actually called via Read tool]

**Files referenced by grep/snippet/filename only (NOT Read in full):**
- [list, or "(none)"]
```

**Rule:** Do not make content claims about any file in the second list. If the brief requires content from a not-yet-read file, Read it first. Partial reads (head, offset+limit, grep snippets) count as "snippet only," not "full Read."

This manifest is internal-check; do not surface it in the user-facing brief unless the user asks. But if any content claim in the brief cites a file from the second list, the brief must be revised before output.

Origin: [[feedback_no_confabulation_in_corpus_synthesis]] (Conviction Workbook Part 1 audit 2026-05-12). The manifest is the structural check that prevents filename/snippet inference from masquerading as content analysis.

### Step 2: Analyze Each Data Source

**From goals.md:**
- Extract: current phase (Exploring / Active / Interviewing / Negotiating)
- Extract: this week's top 3 focus items
- Extract: search thesis (one-sentence version)
- If goals.md is all TODOs or missing: flag "⚠️ goals.md not populated — run `/standup` after filling in `data/goals.md`" and skip goals-dependent sections

**From pipeline_staleness.py JSON:**
- `stalled_entries[]` — each entry has: `name`, `role`, `stage`, `days_since_update`. Use for the "Attention Needed" list.
- Suggested action per stage: Researching → "run `/research-company` or move on"; Applied → "follow up or check status"; Screening → "send thank-you / follow up"; Interview → "follow up on timeline"; Offer → "respond or negotiate"
- `stage_distribution{}` — use for the pipeline snapshot count (N per stage)
- `metrics.total_active` — total active entries

**From `todos_summary.py` output:**
- `upcoming_scheduled[]` — **pin these FIRST, before any todo ranking.** Interviews/screens/calls parsed from the pipeline Next-Action column within the next 3 days; they live in free text, not dated todos, so `top_n` is blind to them. **Any entry with `is_event: true` is a fixed commitment that takes Today's Top 3 slot #1** (earliest date first), even ahead of the morning-starter chain when it falls today. Show as `[Company] [role] — [event] ([date], [days_until]d)`. Empty list → skip. Origin: a next-day interview in the pipeline Next-Action was missed by standup — see `memory/feedback_surface_scheduled_events_in_ranking.md`.
- `top_n[]` is already sorted by (priority asc, distance-from-today asc, overdue-tiebreak). Use it directly, **below any `upcoming_scheduled` pins.**
- If `morning_starter.exists` → Read the file in full and use its Sequence section as Today's Top 3 (the chain is the source of truth). The `top_n` items are supporting context shown below the chain. (An `is_event: true` item dated today still pins above the chain — a real interview beats the planned chain.)
- Else → take the first 3 entries of `top_n` for "Today's Top 3"
- `total_pending`, `overdue_count`, `high_priority_count` go in the footer line.

**Staleness sanity check on Today's Top 3 (mandatory, cheap):** before presenting, fuzzy-match each of the (up to) 3 chosen task strings against the entries already loaded for the Momentum Read — the 2-3 most recent `data/decisions.md` entries and the most recent `data/accomplishments.md` entry (Step 1, item 3) — plus any filenames seen in the corpus-state `ls` output (Step 1 corpus-state check). A likely match is a shared distinctive noun/entity/deliverable name, not topic-level resemblance (e.g. a todo saying "ship N projects" against an accomplishments entry naming that same project as shipped). If a candidate looks done, do not present it as fact in Today's Top 3 — either drop it in favor of the next-ranked `top_n` item, or present it flagged: `⚠️ [task] — this may already be done (per [source]); confirm before treating as open`. This is a read-only flag; `/standup` never writes closures itself (`/checkout`'s Step 4c#5 owns the actual close). Origin: 2026-07-09 — two already-completed High-priority todos (one done weeks earlier, one the day before) were presented as live Top 3 items and Nick had to correct them live.

**From outreach_pending.py JSON:**
- `awaiting_response_overdue[]` + `awaiting_response[]` — sorted by `days_since_sent` descending (oldest first)
- Each entry has: `name`, `company`, `channel`, `days_since_sent`
- Show overdue entries first, then non-overdue awaiting entries
- **Do NOT surface the response-rate metric** (`recent_outreach.response_rate_percent`). Nick doesn't track it (decided 2026-06-15) — it added noise without changing behavior, and the underlying formula had a history of being wrong (the `replied/(sent−replied)` bug reported 93% for a true 48%, 2026-06-02). Use `awaiting_response*[]` for the nudge lists; ignore the rate. Raw `sent`/`replied` counts are fine if a momentum sentence needs volume, but never compute or state a percentage.

**From networking_followup.py JSON:**
- `followup_overdue[]` — contacts with overdue follow-ups (show first)
- `followup_due[]` — contacts with follow-ups due within 7 days (show after overdue)
- Each entry has: `name`, `company`, `follow_up_action`
- `suppressed_closed[]` — nudges withheld because the contact's company reached a
  terminal pipeline stage AND the contact has not been touched since that close. Each
  carries `close_date` and `suppression_reason`. **Report the count as a single line
  under Follow-Up Due, never the full list:**
  ```
  🔇 N nudge(s) suppressed — company closed, no contact since. Run `/networking` to review.
  ```
  Do not silently drop them: a suppressed nudge is still a row someone may want to
  retire properly. Suppression is display-only and writes nothing.

  **A contact touched *after* the close is never suppressed** — that touch is deliberate
  relationship work (the "close the loop, buy you a beer" text) and outlives the
  opportunity. Origin: 2026-05-13 (4 ghost rows in one standup, parked 3 months) and
  a later case where a recruiting coordinator surfaced as due-today with prep
  instructions for a loop that had already closed.

**From inbox/:**

The `inbox/` folder is fed by launchd automation (gmail-fetch, gmail-fetch-personal, alirohde-triage, granola-auto-debrief) PLUS ad-hoc captures. Surface them by category so the feeds actually surface — don't just count. (The dossier-freshness and follow-up/weekly-review nudge jobs were retired; those category patterns below now only match hand-dropped files, so they may stay empty.)

Run:
```bash
ls inbox/ 2>/dev/null | grep -v "^README"
```

Categorize each filename by pattern:
- `*dossier-freshness-alert*` → **Dossier freshness** category
- `*follow-up-nudge*` → **Follow-up nudges** category
- `*weekly-review-reminder*` → **Weekly review reminders** category
- `GMAIL-AUTH-FAILURE*` or `*-AUTH-FAILURE*` → **System alerts** category (always surface)
- Anything else → **Captures** category (raw notes, emails, ad-hoc inputs)

For the **two most recent** files in each non-empty category (excluding System alerts — always read all of those), peek at content with `head -20` and extract the key signal:
- Dossier freshness: which companies are stale
- Follow-up nudges: which contacts are due
- Weekly review: confirm date
- Career-scan: which roles surfaced

Skip categories with zero items.

**Corpus state — sharpening loop check:**

This section enforces `memory/feedback_volume_as_cope_yellow_flag.md` (2026-05-08 refinement: corpus-with-sharpening-loop is OK; cold corpus when loop is dormant is the actual risk).

1. **Find the most recent sharpening trigger.** Take max of these mtimes (skip if file missing):
   - The most recently modified `data/projects/*.md` (the newest project file)
   - `data/professional-identity.md`
   - `data/conviction.md` (if exists)
   - Newest file in `coaching/coached-answers/*.md`
   - Newest file in `output/**/cheat-sheet*.md` (most recent prep-interview output)
   Call this `last_sharpening_at`.

2. **Count unsharpened reflections.** Files in `data/reflections/*.md` **excluding any underscore-prefixed file** (e.g. `_themes.md`, `_longitudinal.md`, `_stoic-prompts.md`) with mtime > `last_sharpening_at`. Call this `unsharpened_count`.

3. **Find next interview/outreach in 7 days.** From pipeline next-actions and networking_followup output, identify any interview, recruiter call, or scheduled outreach within 7 days from today. Call this `next_use`.

4. **Decide what to surface:**
   - `unsharpened_count == 0` → "Corpus is current — last sharpening pass was N days ago." (1-line, healthy)
   - `unsharpened_count >= 1 and unsharpened_count <= 2` → "Corpus has N new reflection(s) since last sharpening. Light load." (informational, no action)
   - `unsharpened_count >= 3` AND `next_use` exists → recommend a sharpening pass tied to that use: "N unsharpened reflections + [next_use] in [days] days → run `/prep-interview [company]` or `/voice-export [role]` to pull fresh material in."
   - `unsharpened_count >= 3` AND no `next_use` within 7 days → soft prompt: "N unsharpened reflections accumulated. No upcoming use to anchor to — corpus is fine to keep growing, but flag for next weekly review if it crosses 5+ entries."

5. **List the unsharpened reflection filenames** (just the dated stems, max 5) so Nick can see what's queued for the next sharpening pass.

### Step: Reflection staleness + commonplace intake

Two cheap checks. Both are **nudges, never questions** — standup does not ask reflection questions
inline. Reflection needs its own space; the only job here is to stop it going invisible.

**a) Days since the last reflection.**

```bash
ls data/reflections/[0-9]*.md | sort -r | head -1
```

Take the leading `YYYY-MM-DD` from the basename (NOT the mtime — files get edited later, which would
reset the clock and hide a real gap). Compute days since. **Surface a line only when it is 5+ days.**
Under 5, print nothing at all: a daily "you reflected 2 days ago" is noise that trains him to skip the
whole block. Ignore `_`-prefixed files (`_themes.md`, `_stoic-prompts.md` and friends are not
reflections). If the glob matches nothing, skip silently.

**b) Unreacted commonplace intake.** Only when `data/source-emails/` exists (a user who keeps a
reading intake from a Gmail label) AND `results.sent_artifacts` was not skipped for a missing Gmail
connection. Otherwise skip the whole block silently: there is no intake to report on.

```bash
PYTHONIOENCODING=utf-8 python3 tools/fetch_source_email.py --label "Interesting thoughts" --list --json --repo-root . --max 40
```

`Interesting thoughts` is the label this step was built for; a user who files reading under
another label runs `PYTHONIOENCODING=utf-8 python3 tools/fetch_source_email.py --label "$(cat -- <file:label>)" --list --json --repo-root . --max 40` instead. Read-only: it enumerates the Gmail label and diffs it
against `data/source-emails/` by Message-ID.
Writes nothing. Parse the JSON and use `unpulled_count`.

- This makes a network call. **On any failure, non-zero exit, or unparseable output, skip the block
  silently** and continue standup. Never fail the brief on it.
- If `source_dir_exists` is false, say so instead of reporting the count: every message reads as
  unpulled when the directory is missing, which is a false alarm, not a backlog.
- **Report the count, do not list the subjects.** The brief stays scannable, and the subjects are
  real correspondents.

**Why this is here at all:** the intake path existed since 2026-06-13 and went dormant after one day,
because the tool required `--match` and there was no way to ask what was sitting unread. This
reverses the earlier deliberate "manual-first, do not automate surfacing" decision in
`memory/project_commonplace_book_system.md`. Nick called it on 2026-09-02 with the dormancy as the
evidence. **Surfacing only — never auto-pull, never auto-write a take.** The take is voice-pure and
stays his (`memory/feedback_commonplace_take_is_voice_pure.md`).

### Step: Daily Stoic prompt

**Gate:** only when `data/reflections/_stoic-prompts.md` exists (a user who has set up the daily
meditation prompt). Otherwise skip this whole step silently; it is a personal practice, not part
of the search.

1. Archive any new meditation and read state:

   Run: `PYTHONIOENCODING=utf-8 python3 tools/daily_stoic.py --sync --repo-root .`

   Parse the JSON. If `newest_id` is null, skip this whole step silently (no email yet, or tool error - graceful degradation; never fail standup on this step).

2. If `already_prompted` is true, skip silently (today's meditation already got a prompt this cycle).

3. Otherwise read the archive file at `newest_path` (relative to repo root). Inside the `<email-content>` block, the meditation is mixed with promotional header/footer text (tour, ticket links, bare URLs). Extract ONLY the meditation: the reflective prose paragraphs. Ignore ticket/tour/CTA lines and URLs. Distill Ryan's core point into ONE sentence.

4. Craft a **prompt for Nick**:
   - One line: Ryan's theme, plainly stated.
   - One pointed question. **Framing: follow what's alive for Nick.** Read `data/job-pipeline.md`, the two most recent dated `data/reflections/*.md` files, and the top of `data/reflections/_themes.md` to sense what is current. Usually the question connects to the search; when a search angle would be forced (a meditation about mortality, family, friendship), let it be a pure life/personal prompt. NEVER manufacture a job-search connection on a meditation that is not about work.
   - No em dashes. Beats, not a polished script (per `feedback_give_nick_beats_not_a_polished_script`). Keep it short.

5. Surface it in the briefing under a distinct **"Stoic prompt"** sub-head, placed near the Momentum Read (not competing with the top-3 actions). Show the catch-up note ONLY when BOTH conditions hold: `new_since_last_prompt > 1` AND `had_prior_prompted_id` is true (from the tool's JSON). When `had_prior_prompted_id` is false (first-ever prompt, after backfill), suppress the catch-up count entirely -- the backlog is a backfill artifact, not a real gap.

6. Append the prompt to `data/reflections/_stoic-prompts.md` (newest first; the file already has a header). Entry format:

   ```markdown
   ## YYYY-MM-DD -- "<meditation subject>"

   **Theme (Ryan):** <one sentence>
   **Prompt for you:** <one pointed question>
   Source: [[<archive-file-basename-without-extension>]]
   ```

7. Record that the prompt fired:

   Run: `PYTHONIOENCODING=utf-8 python3 tools/daily_stoic.py --mark-prompted <newest_id> --repo-root .`

**Error handling:**
- Steps 1-6 (before anything is shown to Nick): if any sub-step errors, skip the entire stoic block silently and continue standup.
- Step 7 (`--mark-prompted`, runs AFTER the prompt is already surfaced and logged): a failure here must NOT be silent. Add an inline warning in the briefing: "Note: stoic prompt shown but state update failed; it may reappear next standup." Nick needs to know the state is out of sync.

### Step 2z: Resolve day context BEFORE any cadence or displacement line (mandatory)

Run `date "+%A %Y-%m-%d"` and classify the day: **working day**, **weekend**, **holiday**
(name it), or **holiday weekend**. Render the result on the `**Day context:**` line of the
brief. That line is not optional — a brief without it is incomplete.

**Then apply the gate.** Every cadence, streak, overdue-count, stale-pipeline, and
displacement observation in this brief carries an implicit "during working days" scope,
because that is the context those patterns were recorded in. On a non-working day:

- **Report the observation, hold the recommendation.** "Three threads are waiting on you" is
  a fact and is fine any time. "You should stop what you are doing and go send them" is the
  part that needs the calendar check. Frame it "for Monday" and move on.
- **Never count a non-working day toward a zero-activity streak.** Zero outreach on a
  holiday has no signal in it; outreach sent on a holiday has near-zero expected value.
- `data/goals.md` Search Principle 4 is the governing test for the infrastructure-vs-outreach
  pattern specifically. **Read it, do not recall it** — it is a weekday-morning test by
  construction and it states the energy is "a signal, not a guilt trigger."
- Nick's own recorded ordering is evidence about his priorities, not a schedule he owes
  compliance to on his own time.

Origin: `feedback_check_calendar_context_before_surfacing_a_cadence_pattern`, fired
2026-09-06 and again 2026-09-07 (both Labor Day weekend, same failure, second one after the
rule was already written). Promoted to skill tier on the 2nd fire.

### Step 2w: Mondays only: this week's Top 5 priorities

`/weekly-review` was deleted on 2026-10-29 (S6, ruled 2026-10-28: "Delete, fold into Monday
/standup"; it had 0 invocations in 282 transcripts). Its one output something else read, the
week's Top 5 priorities, moved here. **Run this step on the first working day of the week:** when Step 2z resolved
the day as a working day AND `data/weekly-review-log.md` has no entry yet for this week's
Monday (the `### Week of <Monday>` header). That is Monday, or Tuesday after a Monday
holiday, and it runs once a week whichever day comes first.

Rank 5 specific, actionable priorities for the next 7 days, from the same Step 1 data (no new
reads). If the Momentum Read's 7-day output column is thin, priority #1 must be output-shaped.
Score in this order:

1. **Blocking status**: is this preventing stage advancement? (highest weight)
2. **Time sensitivity**: overdue item or hard deadline approaching?
3. **Stage advancement potential**: would this action move a pipeline entry forward?
4. **Relationship maintenance**: contact awaiting response, follow-up window closing?
5. **Research gap**: pipeline entry with no company dossier?

Each priority is one line: `[Specific action] - [Company/Contact] - [Why urgent/important]`.
Show them in the brief under **This Week's Priorities**, then prepend one entry to
`data/weekly-review-log.md` (newest first, never delete older entries; create the file with a
`# Job Search - Weekly Priorities Log` header if it is missing):

```markdown
### Week of YYYY-MM-DD (Monday): priorities from /standup

#### Top 5 Priorities for Coming Week
1. [action - company/contact - why]
2. ...
```

If an entry for this Monday already exists, replace it rather than adding a second.
`/checkout` reads the newest `#### Top 5 Priorities for Coming Week` section from this file
to mark tomorrow's Top 3, so the heading text must stay exactly as above.

**Rule reach (same day, once a week).** Start this at the beginning of the step, in the background
(about 2 minutes). For each rule that a check enforces, it breaks the check in a scratch copy of
the repo and runs the test the rule names:

```bash
PYTHONIOENCODING=utf-8 python3 tools/promotion_schema.py reach
```

It prints one JSON line per rule and a last line with `rules` and `verdicts`. Print one line in
the brief: `Rule reach: <proven> of <rules> rules proven; others: <rule> (<verdict>), ...`, and
leave out `others` when there are none. "Proven" means that the test runs the check and fails when
the check is broken, not that it tests the right decision. If the command is not done when the
brief is ready, print `Rule reach: still running` and give the line when it ends; if it fails,
print `Rule reach unavailable (<error>)`.

**Do new tests get better (same day, once a week).** This runs whether or not the sweep job of
Step 1c is loaded:

```bash
PYTHONIOENCODING=utf-8 python3 tools/mutation_trend.py first-run
```

Print its one line in the brief, verbatim, under the `Rule reach` line, also when it says
`unavailable`.

### Step 3: Generate the Brief

Output the brief in this exact format:

```markdown
[Per entry of calls_without_prep.calls: 🚨 **No prep file:** [who], [day] [time, or "time not given"] → `/prep-interview [company]` [If newest_prep: (newest is [newest_prep], from an earlier call)]]
[Per entry of calls_without_prep.undated: ⚠️ Call date not understood: [who], "[text]" → write the date in [source]]
[Per entry of calls_without_prep.unreadable: ⚠️ Calls not checked in [file]: [reason]]

## Morning Brief — [Today's date, spelled out: e.g., Tuesday, February 25]

**Search thesis:** [one sentence from goals.md, or "— not set" if missing]
**Current phase:** [phase from goals.md, or "— not set"]
**Day context:** [Working day | Weekend | Holiday — <name> | Holiday weekend] — MANDATORY, never omit

📥 **Queues:** inbox [N / N] · todos [N] overdue (oldest [N]d) · promotion [N] ([N] partial) · pipeline [N] stale — **total [N]**
Learning lanes: [due_total] due across [N] lanes · swarm lessons: [lanes.swarm-lessons.due] due, [lanes.swarm-lessons.open_pre_cutoff] older open
[results.memory_freshness.text, verbatim; if it says "no run yet" or the source failed: Memory freshness unavailable]
[Per entry of results.decision_check.data.unwritten_next, whatever its status: ⚠️ Ruling with no next item: [id] for [intended] ([refusals]): [action]] [If rule_candidates_open is non-empty: Corrections awaiting a rule: [ids]] [If status is problems: Decision queue: [N] problems, run decision_write.py check] [If data is null, or status is neither ok nor problems: Decision queue unavailable]
[Rulings without action: [unlinked_count] (last 14 days: [unlinked_recent_count]); newest 3 keys] [If results.ruling_action.data is null: Ruling probe unavailable]
[If results.example_only.data.open_count > 0: Example-only findings open: [open_count]; first 3 addrs] [If results.example_only.data is null: Example-only probe unavailable]
[If complete=false: ⚠️ [N] of 4 queues unreadable: [names]]
[If total_open=null: **Queues: UNREADABLE** — say this, never omit the line]

🧭 **Workstreams:** [N] moved — [name (was X, now Y)], … [· ⚠️ [N] probe error: [names]]
[**SELF-CLEARING: omit this line entirely when `summary.surfacing` is 0.** Nothing moved is not news.]
[⚠️ **A probe `error` is NEVER silent and never reads as zero** — if any row is `error`, the line
 appears even when nothing else moved, and names the workstream. A broken probe otherwise looks
 exactly like a workstream that is fine, which is the defect the runner's contract exists to prevent.]
[⚠️ **A `typed` row (a workstream with no probe) is a defect and surfaces every run**: append
 `· ⚠️ [N] with no probe: [names]`. Every workstream is required to have one (2026-10-13);
 `tools/workstream_probe.py` has four generic readings, so wiring it is one PROBE line.]

🎯 **Conversations & interviews had:** 7d **[N]** · 30d **[N]** · 90d **[N]**   (outreach sent: 7d [N] · 30d [N] · 90d [N])
[If complete=false: ⚠️ metric incomplete — unreadable: [sources]]
[If interviews.untagged non-empty: ([N] progress file(s) untagged, not counted)]

---

### This Week's Focus
[Numbered list from goals.md weekly focus section, or "— goals.md not populated" if missing]

[Mondays only (Step 2w):]
**This Week's Priorities**
1. [action - company/contact - why]
2. ... (5 lines)
Rule reach: <proven> of <rules> rules proven; others: <rule> (<verdict>), ...
[the line of `mutation_trend.py first-run`, verbatim]

---

### Pipeline — Attention Needed
[For each stale item:]
- **[Company]** — [stage] for [N] days → [suggested action]

[If no stale items:]
> Pipeline looks healthy — no items overdue for action.

**Snapshot:** [N] Researching · [N] Applied · [N] Screening · [N] Interviewing · [N] Offer

---

### Today's Top 3
[If 7d conversations <= 1, first line is: **Top 3 is conversation-shaped: 7d conversations = [N].**]
1. [Highest priority todo with due date if set]
2. [Second priority]
3. [Third priority]

> [N] total pending to-dos — run `/todo` to see the full list.

---

### Reflection & Reading

[Only render this section if at least one of the two lines below fires. If both are silent, omit the
whole section including its heading -- an empty section is a daily reminder that nothing is wrong.]

[If days since the newest dated reflection is 5+:]
> 🪞 Last reflection was [N] days ago. `/reflect` when you want it.

[If unpulled_count >= 1:]
> 📚 **[N] unread in "<label>"** — `/analyze` or pull one into `data/source-emails/`. Each needs your own take before it counts.

[If source_dir_exists is false:]
> ⚠️ `data/source-emails/` not found — the unread count is unreliable (everything reads as unpulled).

---

### Corpus State

[If `unsharpened_count == 0`:]
> Corpus is current — last sharpening pass [N] days ago.

[If `unsharpened_count == 1` or `2`:]
> [N] new reflection(s) since last sharpening pass. Light load.

[If `unsharpened_count >= 3` AND a `next_use` exists within 7 days:]
> ⚡ **[N] unsharpened reflections** + [interview/call name] in [N] days → recommend running `/prep-interview [company]` or `/voice-export [role]` to pull fresh material in.
> Queued reflections: [list 5 most recent dated stems]

[If `unsharpened_count >= 3` AND no `next_use` within 7 days:]
> [N] unsharpened reflections accumulated, no upcoming use to anchor to. Fine to keep growing — flag for next weekly review if it crosses 5+.
> Queued: [list dated stems]

---

### Overnight Run

[OMIT THIS ENTIRE SECTION, heading included, when `sweep_armed` is non-zero. Not-armed is the
normal resting state of a temporary job — it is not a finding and gets no line.]

[If `stuck_tools > 0` — this outranks every other line in the section, and it is the one that
should interrupt the day:]
> ⚠️ **The sweep is stuck, not progressing.** [N] tool(s) have failed `baseline_red` on
> [M] consecutive nights: [tool] ([c]x), [tool] ([c]x). Each night re-attempts them and appends
> another error row. Coverage numbers below are unchanged and will stay unchanged until this is
> fixed. Check `elapsed` per row first: sub-second = genuinely red mapped tests, ~300s = a
> TIMEOUT mis-reported as red. Do not arm tonight.

[If `measurement_advanced` is False:]
> ⚠️ **The sweep ran and banked nothing** — `survived` and `tools_scored` are identical to
> [last date] despite a new baseline mtime. Do not report the coverage number as fresh.

[If `measurement_advanced` is True:]
> **Guard coverage: [pct]% of decisions unprotected** ([delta] since [last date]).
> [N] tools measured, [K] fully clean, [M] with no verdict.

[If any tool's survivor count ROSE:]
> ⚠️ **Survivors rose in [N] tool(s):** [tool] [old]→[new]. A rise means a behaviour lost its
> test, not that the tool got worse. Check before anything else.

[If the job is armed but `launchctl` reports a non-zero last exit:]
> ⚠️ **`mutation-sweep` last exited [N].** Exit 78 is a log-file provenance problem, not a code
> problem. Exit 1 usually means unmeasured tools remained, which the stuck-tools line covers.

[Open decisions, from the two gate allowlists — this is the queue Nick answers:]
> **Needs your call:** [N] wired hook(s) with no suite (`KNOWN_MISSING`), [M] orphaned test
> file(s) (`KNOWN_ORPHANS`). Both empty = the backlog is drained.

---

### Awaiting Response
[For each outreach awaiting reply:]
- **[Name]** @ **[Company]** — sent [N] days ago ([channel: LinkedIn/email])

[If nothing pending:]
> No outreach awaiting response (last 30 days).

A thread Nick says is resolved (no reply coming, or the loop closed elsewhere) leaves this list
when its row is marked `Closed`, the terminal status (2026-10-29, todo #120). Only on his word:
`PYTHONIOENCODING=utf-8 python3 tools/outreach_status.py --recipient "$(cat -- <file:recipient>)" --set-status --date <today> --status Closed` (the recipient's name goes in the `recipient` file).

---

### Follow-Up Due
[For each contact with overdue follow-up:]
- **[Name]** ([Company]) — [what to do]

[If nothing due:]
> No follow-ups overdue.

---

### Job-Lead Sources

From `source_check.py due`. These are the recurring lead sources; Nick checks them by hand
and the point of surfacing them here is that marking one checked is a SINGLE action.

[For each source where `retired` is true, surface it LOUDLY, first — this is a dropped lead
source, not a late one:]
> ⚠️ **[label] has no live todo row.** The recurring check was closed without being recreated,
> so this lead source is silently retired. Recreate it before anything else in this section.

[For each source where `is_due` is true and `retired` is false:]
- **[label]** — due [due][, N days overdue]. Checked it? → `PYTHONIOENCODING=utf-8 python3 tools/source_check.py mark <id> --none`
  (or `PYTHONIOENCODING=utf-8 python3 tools/source_check.py mark <id> --found "$(cat -- <file:found>)"`, what turned up in the `found` file).

(A retired source also carries `is_due: true`; the `retired` check above is what keeps it from
rendering twice.)

[If nothing is due and nothing is retired:]
> Lead sources current.

**Never mark a check on Nick's behalf.** He is the one who looked at the board; `mark` records
an observation only he can make. Surface the command, let him run it or tell you to.

**Never close the recurring todo by hand** (`todo_write.py done`) — that is the exact move that
retires a source. `source_check.py mark` closes and recreates in ONE write
(`todo_write.py rotate`) and verifies the result before reporting ok.

---

### Inbox

[If categorized items exist, surface them by category — don't just count. Format:]

**[Total N] items in inbox/** — categorized below.

[For each non-empty category, output a labeled bullet group:]

- **🔔 Follow-up nudges (N)** — most recent contacts due:
  - [Contact 1]: [reason / context from peek]
  - [Contact 2]: [reason / context from peek]
- **📊 Dossier freshness (N)** — companies with stale research:
  - [Company A, B, C — list up to 5 names, comma-separated]
- **📅 Weekly review reminders (N)** — most recent: [date / week]
- **⚠️ System alerts (N)** — [always list all in full, e.g., "GMAIL-AUTH-FAILURE 2026-05-10"]
- **📝 Captures (N)** — [count only; route via `/act` or `/remember`]

[If total exceeds 15, add this line:]
> Inbox is heavy. Consider a triage pass — `/act` to route, or bulk-delete stale system nudges.

[If inbox is empty:]
> Inbox clear.

---

### Momentum Read
[1–2 honest sentences assessing search momentum based on the data above.
Be direct — if momentum is stalling, say so. If it's strong, say that.
Base it on: pipeline activity, outreach cadence (are sends going out, are replies coming back), todo completion pace. Do not cite a response-rate percentage.

**Lead the momentum read with the outcome metric, not with activity.** The first sentence names
conversations-and-interviews-had over 7d and 30d and whether that is moving. Outreach volume, todo
pace, and pipeline motion are supporting detail *behind* that number, never a substitute for it. If
7d conversations is 0, say that plainly in the first sentence — a busy week with zero conversations is
a stalled week, and reporting the busyness first is how that gets obscured.

**Engine vs output (mandatory — classify the last 7 days before writing the sentences).**
Split the last 7 days of completed work into two columns internally; print the split only when
the output column is thin, otherwise let it shape the momentum sentences.

| Output — moved toward a job | Engine — improved the system |
|---|---|
| applications sent, calls taken, prep done, outreach sent, an artifact Nick can *speak from* | skills, hooks, tools, docs refactors, memory hygiene, dashboards |

Three calls this has to get right, or the classification is worse than not doing it:

- **Package-to-speak is OUTPUT, refactor-to-organize is ENGINE, and they feel identical from the
  inside.** Articulating principles so Nick can use them in an interview is output. Cleaning up the
  OS docs that hold those principles is engine. The tell is the phrase *"codify / organize /
  refactor my OS."*
- **Clear-mind activity counts as output.** Walking Phil, yoga, Peloton — when they bring his best
  self they are not the absence of work. Never score them as slack.
- **Engine weeks are not automatically bad.** `goals.md` Search Principle 4 arbitrates, in its
  stated order: (1) did it displace the morning foundational window? (2) was a judgment or ship rep
  available and avoided? (3) otherwise it compounds legitimately, and the energy is a signal, not a
  guilt trigger. The crowding-out test wins ties.

**If the 7-day output column is thin, say so plainly and make Today's Top 3 output-shaped.** Nick
asked to be held to this. This lives here, on the daily surface, because the identical check at
`/weekly-review` Step 5c was anchored to a skill he did not run (deleted 2026-10-29) — per
[[user_nick_invokes_standup_not_weekly_review]] and [[feedback_verify_the_surface_fires_before_anchoring_to_it]].
Rolling 7 days rather than a calendar week so a daily invocation needs no stored state.
Examples:
- "Pipeline is active with 4 companies in motion, but 2 applications are stale — outreach would unblock both."
- "Search has slowed — no new applications this week and 3 todos are overdue. Worth a focused session today."
- "Strong week — pipeline moving at all stages and outreach follow-ups are current."]

---

### Stoic Prompt
[Include this section only when the Daily Stoic step fires (newest_id is non-null, already_prompted is false).]

**Theme (Ryan):** [one sentence distilling the meditation's core point]
**Prompt for you:** [one pointed question, grounded in what's alive for Nick]

[If new_since_last_prompt > 1 AND had_prior_prompted_id is true (from tool JSON):]
> [N] new meditations archived since last standup; prompting on the newest.

[Otherwise -- including when had_prior_prompted_id is false (first-ever prompt) -- omit the catch-up note.]
```

### Step 4: Suggest One Action

After the brief, add a single suggested action — the one thing most likely to move the search forward today based on what you found:

```
**One thing:** [Specific, actionable — e.g., "Follow up with Acme AI (applied 6 days ago) — run `/follow-up 'Acme'`" or "Process inbox items before anything else — run `/act`"]
```

## Edge Cases

- **goals.md all TODOs:** Proceed with other sections; note goals.md is unpopulated at the top of the brief and skip the thesis/phase/focus sections.
- **job-pipeline.md missing:** Skip pipeline section, note "pipeline.md not found — run `/pipe add` to start tracking."
- **job-todos.md missing or empty:** Show "No active to-dos — run `/todo add` to capture actions."
- **outreach-log.md missing:** Skip awaiting-response section, note "No outreach log found."
- **networking.md missing:** Skip follow-ups section.
- **All files missing:** Display "⚠️ No data files found. Start with `/import-cv` to populate your profile, then `/pipe add` to track your first application."
- **No stale pipeline items:** Show the healthy message.
- **No todos:** Note it and suggest adding some.
