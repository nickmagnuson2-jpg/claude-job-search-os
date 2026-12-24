---
name: checkout
description: End-of-day close-out — writes daily log, surfaces tomorrow's top 3 priorities, optional reflection prompt. Bookend to /standup.
argument-hint: ""
user-invocable: true
allowed-tools: Read(*), Glob(data/*), Glob(output/**), Write(data/job-todos-daily-log.md), Bash(PYTHONIOENCODING=utf-8 python3 tools/todo_write.py:*), Bash(python3 tools/todo_daily_metrics.py:*), Bash(python3 tools/granola_cli.py:*), Bash(find:*), Bash(grep:*), Bash(bash tools/backup-data.sh:*), Bash(PYTHONIOENCODING=utf-8 python3 tools/ask_capture.py backfill:*), Bash(PYTHONIOENCODING=utf-8 python3 tools/gmail_fetch.py:*), Skill(follow-up), TaskList, Grep(data/networking.md), Bash(PYTHONIOENCODING=utf-8 python3 tools/outside_text.py value-path:*)
---

# Checkout — End-of-Day Close-Out

Values reach commands only by file: write each value to a file with the Write tool, at a path you choose yourself that uses only letters, digits, `.`, `_`, `-` and `/` and is never made from the value; run `PYTHONIOENCODING=utf-8 python3 tools/outside_text.py value-path` followed by that path, then put the path it prints where a command shows `<file:NAME>`, keeping the surrounding double quotes exactly as written.

End-of-day bookend to `/standup`. Owns the daily log entirely — writes today's snapshot, calculates progress trends, and surfaces tomorrow's top 3 priorities. Nothing is re-derived elsewhere; this is the single source of truth for daily progress data.

Takes no arguments. Always runs for today's date.

## Instructions

### Step 1: Pre-Process Data

Run the preprocessing script to extract all daily metrics in one call:

```bash
python3 tools/todo_daily_metrics.py --target-date $(PYTHONIOENCODING=utf-8 python3 tools/todo_read.py --logical-date)
```

Parse the JSON output. The script reads all source files and returns:
- `completed_today[]` — tasks with today's date in their completion notes (separator rows filtered)
- `active_remaining[]` — all active (non-done) tasks (`---` separator rows filtered out)
- `overdue[]` — tasks past their due date
- `outreach_sent_today[]` — **UNION** of outreach-log entries + today's blockquoted networking touches (de-duped by name+channel). Each entry has a `source` field: `"outreach-log"` or `"networking.md"`.
- `outreach_touches_today_from_networking[]` — raw subset (the networking-only side of the union, for transparency)
- `research_completed_today[]` — dossier files updated today
- `changelog_today[]` — changelog entries for today
- `metrics{}` — streak, this_week, last_7, last_30, all_time, avg_per_day, overdue_trend, labels. Every count that includes today takes today as the larger of today's log entry and the todo file's completions, so today counts before Step 3 writes the entry. The Overdue arrow reads today's overdue count from the todo file the same way. Limit: on a single run, todos closed after Step 1 (e.g. by Step 4b) are not in today's numbers; a second /checkout the same day picks them up, and a run between midnight and the 04:00 rollover leaves them to the next day's run. `labels{}` names each metric's window; print those labels.
- `pipeline_snapshot{}` — **BUCKETED**: `{ active_process: [], evaluation_backlog: [], terminal: [] }`. Use `active_process` for the displayed snapshot. `evaluation_backlog` is the "To Evaluate / To Apply / Researching" surface (count it, don't list it). `terminal` is Closed/Rejected/Withdrawn/Skipped/Archived (don't display).
- `networking_activity[]` — contacts with pending todos (separator rows filtered)
- `upcoming_scheduled[]`: interviews, screens and calls parsed from the pipeline Next-Action column for the next 3 days, each `{ company, role, date, days_until, is_event, stage, ... }`. Step 5a reads it.
- `substantive_work{}` — `{ outputs_today, outputs_by_entity{}, outputs_paths_by_entity{}, reflections_today, reflections_paths[], memories_today, memories_names[], inbox_entries_today }`. **Treat this as a first-class progress signal**, not optional decoration — heavy work-up days (deep reviews, agent runs, memory captures, drafts) show up here when `completed_today` undercounts them.
- `shipped_today{}` — `{ available, items: [{sha, time, pr, branch, title}], ref, fresh, as_of, fetch_error, reason }`: every first-parent commit on `origin/main` in the logical day (04:00 to 04:00), in landing order, merged PRs with number, branch and title, direct pushes with `pr: null`. **`available: false` is never "nothing shipped"**: render `Shipped to main: unavailable (<reason>)`. The script does not fetch by default (the SSH key prompts for Touch ID), so when `fresh` is false add `(origin/main as of <as_of>)`: a PR merged on GitHub after that time is not in the list yet. If `ref` is `main`, there is no remote; say so. Origin 2026-11-03: five PRs merged and the checkout showed none, because System Changes reads only `docs/CHANGELOG.md`.
- `waiting_to_merge{}` — `{ available, items: [{branch, last_commit, ahead}], older_count, ref, reason }`: local branches not merged into `ref` (same ref as `shipped_today`) with a commit in the last 7 calendar dates. `ahead` is `null` when its count could not be read: render "ahead unknown". **`available: false` is never "nothing waiting"**: render `Waiting to merge: unavailable (<reason>)`. Work held for review lives here, not in open PRs (2026-11-03: zero open PRs, five branches from that day waiting on next-day reviews). List the items; give `older_count` as one number.

**Do not re-read the source files** — use these values directly in Steps 3–7. Specifically: **do NOT call Read on `data/job-todos.md` with a `limit:` parameter** — silent truncation past line 120 produces wrong rankings (origin: 2026-05-13 /standup miss + same-day /checkout fix; see `memory/feedback_todos_full_file_read_required.md`).

Also read separately (not covered by the metrics script):
- **Workstreams moved since the morning `/standup`:** run `PYTHONIOENCODING=utf-8 python3 tools/workstream_state.py --json` and read `summary.names` with each row's `previous` and `value`. A name whose row is `typed` (no probe, so no `previous` or `value`) renders as `[name]: typed, no probe`. **Never acknowledge here**: `/standup` owns the ack, so "moved" means moved since the user last saw it. If `/standup` did not run today, say the comparison spans more than a day. A row in `error` is shown, never dropped.
- `data/weekly-review-log.md`: for tomorrow's top 3 cross-reference (Step 5). Monday's `/standup` (Step 2w) writes its newest entry.
- `data/reflections/_longitudinal.md` (if present) — read the TOP entry only (newest). Surface 1-2 headline lines from its three axes (thinking patterns / decision biases / communication tendencies) as the longitudinal read in the checkout summary. This is the `/my-world` deep-pass output; skip silently if the file does not exist.

### Step 1b: Heavy work-up signal

The artifact counts come from `substantive_work` in the Step 1 output; do not run `find` for them. If any entity has 3+ files modified today (`substantive_work.outputs_by_entity[entity] >= 3`), list the files individually from `substantive_work.outputs_paths_by_entity[entity]`. Otherwise just show the count.

### Step 2: Check for Existing Entry

Check `data/job-todos-daily-log.md` for an entry with today's date header (`### YYYY-MM-DD`):
- If found: replace that entry when writing in Step 3.
- If not found: prepend a new entry after the log header.

### Step 3: Write Daily Log Entry

Write today's entry to `data/job-todos-daily-log.md` in this exact format:

```markdown
### YYYY-MM-DD (Weekday)

**Completed today: N** | Active remaining: N | Overdue: N

#### Done
- [x] Task description (Priority)
- [x] Task description (Priority)
(or "Nothing completed yet today." if zero)

#### Still Active
- [ ] Task description [Priority | Due: date]
- [ ] Task description [Priority | Due: date]

#### Research Completed
- Company: [Name] (output/[slug]/[slug].md)
- Industry: [Name] (output/[slug]/[slug].md)
(omit section entirely if no research completed today)

#### Outreach Sent
- [Name] @ [Company] — [channel] — "[subject/summary]"
(omit section entirely if no outreach sent today)

#### System Changes
- [Entry title] — [one-line summary]
(omit section entirely if no changelog entries match today)

#### Shipped to Main
- [HH:MM] PR #N [branch]: [title]   (or "[HH:MM] direct: [subject]" when pr is null)
(from `shipped_today`; "unavailable (<reason>)" if `available` is false; "Nothing merged to main today." if available and empty; append "(origin/main as of [as_of])" when `fresh` is false)

#### Waiting to Merge
- [branch] — [ahead] commit(s) ahead, last commit [date]   ("ahead unknown" when ahead is null)
> [older_count] older unmerged branches (snapshots and pre-merge copies, not listed)
(from `waiting_to_merge`; "unavailable (<reason>)" if `available` is false; omit the section only when available and empty)

#### Workstreams Moved
- [name]: [previous] -> [value]   ("[name]: typed, no probe" for a typed row; "[name]: error" for an errored one)
(from `workstream_state.py --json` summary.names; omit only when summary.names is empty)

#### Artifacts Produced Today
**Outputs (N files across M entities):**
- `output/<entity>/` — N files (list paths if heavy work-up, otherwise count only)
**Reflections:** N files (list paths)
**Memories:** N captured (list names)
**Inbox:** N new entries today
(omit each line if zero; omit section entirely if all four are zero)

#### Pipeline Snapshot (Active Process Only)
| Company | Role | Stage |
|---------|------|-------|
| [Company] | [Role] | [Stage] |

(Use `pipeline_snapshot.active_process` from the script — roles actively moving forward. Do NOT include the To-Evaluate backlog or Closed/Rejected/Withdrawn here.)

> Evaluation backlog: N entries pending screening (from `pipeline_snapshot.evaluation_backlog.length`)
> Terminal (closed/rejected/withdrawn) this cycle: N (from `pipeline_snapshot.terminal.length`) — historical only

#### Networking Activity
- [Name] ([Company], [relationship]) — last: [date], pending to-dos: N
(omit section if no relevant activity)

---
```

**If `data/job-todos-daily-log.md` doesn't exist:** Create it with this header before writing:
```markdown
# Job Search — Daily Progress Log

> Auto-generated by `/checkout`. One entry per day.
> Newest entries first. Do not delete entries — they power progress tracking.

---
```

### Step 4: Use Trend Metrics from Script Output

The `metrics{}` block from Step 1 already contains all trend data — use it directly:

- `metrics.streak` — consecutive days with completions
- `metrics.this_week` — completed items in the last 7 days
- `metrics.avg_per_day` — average completions per active day
- `metrics.labels` — the window of each metric above (e.g. `labels.this_week`, `labels.avg_per_day`); the Progress line prints these, never a retyped window name
- `metrics.overdue_trend` — `↑`, `→`, or `↓`
- `metrics.entry_count` — if 0, display "N/A — first day tracked" for history-dependent metrics

### Step 4b: Auto-close prep todos with completion evidence (mandatory)

Before computing Tomorrow's Top 3, sweep for `Pending` todos whose trigger event happened today but were never closed by their owning skill. This is the catch-all gate that fixes drift when `/debrief` or `/standup` didn't run or didn't close their trigger todos.

Patterns to sweep (run each in parallel, treat absent matches as no-op):

1. **Call-prep todos with debrief evidence:** for each file in `coaching/progress/$(PYTHONIOENCODING=utf-8 python3 tools/todo_read.py --logical-date)-*.md`, extract the slug from the filename and write `<slug> call` to the `call_todo` file and run `PYTHONIOENCODING=utf-8 python3 tools/todo_write.py done "$(cat -- <file:call_todo>)"`. Report any closures.
2. **Morning-starter read todo:** if `data/workbooks/_morning-starter-<D>.md` exists, where D is `$(PYTHONIOENCODING=utf-8 python3 tools/todo_read.py --logical-date)`, run `PYTHONIOENCODING=utf-8 python3 tools/todo_write.py done "READ FIRST: data/workbooks/_morning-starter-<D>.md"`. If status is "No task found," skip (already closed by `/standup`). If "ok," report closure.
3. **Print-before-call todos:** if a `Print [Company] [doc] PDF before [Person] call` todo exists and the corresponding call file exists in `coaching/progress/<D>-*.md` (D as above, the logical date), close it.

Display closures under `#### System Changes` in the checkout summary as: `Auto-closed N prep todo(s): [task fragments]`.

If `status: error, "Multiple matches"` is returned by any sweep, surface the matches and ask the user before closing. Don't guess.

Origin: an audit that found a phantom-overdue prep todo. Skill workflows can fail to close their trigger todos; `/checkout` is the daily safety net.

All three patterns key on a call. **Outreach has no auto-close pattern on purpose:** a todo paired with an outreach send today is surfaced for the user's decision in Step 4c surface 6, never closed here, because a name match cannot tell whether the user still means to act on that thread.

### Step 4c: Audit unexpected state — diagnose, don't close (mandatory)

Before declaring checkout complete, audit any tracked items in unexpected state. **Don't reflexively close anything in this step.** The point is to surface gaps, name causes, and let the user decide.

Origin: 2026-05-27 task #4 reflexive close — see `memory/feedback_diagnose_unexpected_state_before_closing.md`. Family N=3 with `feedback_audit_before_claiming_done_at_session_end` + `feedback_end_of_session_gap_audit`.

**Audit surfaces (run each):**

1. **Claude Code session task state.** Call `TaskList` **if it is available in this session** — it is not present in every harness build. If the tool does not exist, do NOT silently skip: state one line in the State Audit section ("`TaskList` unavailable this session — stuck-task surface not audited") and continue with the other surfaces. An unaudited surface reported as clean is the failure this whole step exists to prevent. When available, for each task with `status: in_progress`:
   - Note when it was last updated (from the task data).
   - State your best guess at root cause: "work completed but never closed," "work blocked," "abandoned," "actively in progress."
   - Surface the task + cause to the user. Do NOT close it without explicit confirmation.

2. **Job-todos overdue >7 days.** From `active_remaining` (Step 1 output), filter for items where `due` is more than 7 days in the past AND status is still `Pending`. For each:
   - State why it's overdue (trigger event happened but skill didn't close? skill never ran? trigger never fired?).
   - Don't auto-close. Surface for the user's decision.

3. **Pipeline entries with no movement in 14+ days.** From `pipeline_snapshot.active_process`, identify stages that haven't changed in 2+ weeks. State whether this is normal cadence (recruiter ghosting) or unexpected (mid-process stall). Don't change stages — just flag.

4. **Networking contacts with pending follow-ups overdue.** From `networking_activity`, identify contacts with pending to-dos past their due date. Surface for follow-up decision.

5. **Overdue todos that read as already-done.** For each `Pending` todo in `active_remaining` overdue by 7+ days (same set as audit #2), fuzzy-match its text against the top 5 entries of `data/accomplishments.md` and `data/decisions.md`, plus today's `substantive_work` output paths — not just today's Done list, since this catches work completed on an earlier day whose todo was never closed (e.g. a "ship N projects" todo left open for weeks after the last of N shipped). A match is a strong keyword/entity overlap (same project name, same deliverable noun), not a topic-level resemblance. Surface each candidate match for the user's confirm; on "yes, close it," run `todo_write.py done`. Never auto-close — this is a fuzzy match, more error-prone than the exact-slug patterns in Step 4b. Origin: 2026-07-09 — two High-priority todos (a shipped-project todo and a completed voice-pass todo) sat open for weeks/a day respectively and surfaced as false "Today's Top 3" items in `/standup` before the user caught it.

6. **Pending todos paired with today's outreach (mandatory; propose, never close).** For each entry in `outreach_sent_today` (Step 1 output), take its `name` and `company` and list every `Pending` todo in `active_remaining` whose text names that person or company. Surface each match as a candidate to close, with the outreach entry it matches. When two or more Pending todos name the same thread, say so: they are likely duplicates. On "yes, close it," run `todo_write.py done`. Never close on a name match alone: the user may keep a row open because they still intend to act on that thread. If `completed_today` looks low against `outreach_sent_today` and `substantive_work`, report this surface's result; do not explain the number. Origin: skills-maintenance row SM-7 (2026-09-15, checkout reported 1 todo completed on a day with 3 outreach touches logged; 5 Pending rows matched those touches, 2 pairs of them duplicates of one thread each).

**Display under a new section `#### State Audit (diagnose, don't close)`** in the checkout summary. Format:

```
#### State Audit (diagnose, don't close)
- **Stuck Claude task #N** ([subject]) — in_progress since [time]. Likely cause: [diagnosis]. Action: [proposed; awaiting decision].
- **Long-overdue todo:** "[task]" — [N days overdue]. Cause: [diagnosis].
- **Stalled pipeline:** [Company] at [Stage] since [date] — [normal/unexpected].
(omit section entirely if every audit returns clean)
```

**The discipline: name the cause before naming the action.** If you can't diagnose, say so explicitly ("I don't know why this is stuck — need your input"). Reflexive closure is the failure mode this step exists to prevent.

### Step 4d: Granola debrief cascade (propose only)

Scan today's Granola meetings for calls that were never debriefed, and surface them so the day's residue is visible before checkout closes. **Propose only. Never auto-run `/debrief`** — `/debrief` is user-first cold-scoring, and auto-running it inside `/checkout` would corrupt that methodology.

Origin: an external personal-OS system's `/eod` cascade (E3, build queue 2026-05-28). Composes with the T7 raw-Granola precondition gate in `/debrief`.

**Steps:**

1. **List recent meetings, with private ones already removed.** Run exactly this one command and use only its output; never run `granola_cli.py list` on its own here, because its unfiltered output would put private meeting titles into context:
   ```bash
   PYTHONIOENCODING=utf-8 python3 tools/granola_cli.py list --hours 24 --format json | PYTHONIOENCODING=utf-8 python3 tools/meeting_vocab.py drop-sealed
   ```
   Parse the JSON array (each entry has `id`, `title`, `created_at`, `local_time`). The filter drops every meeting whose title holds a sealed-meeting keyword. Never open the gitignored config it reads: that file also holds sealed contacts' names.

2. **If the filter exits 2 (its config is missing), skip this whole cascade for today** and say only that the meeting check is unavailable. Do not name a dropped meeting, count it, or hint at it in the checkout summary.

3. **Cross-reference each remaining meeting against existing debrief artifacts.** A meeting is "debriefed" if either:
   - a debrief file exists in `coaching/progress/` whose date matches the meeting's local date AND whose filename slug fuzzy-matches the meeting title (e.g. "recruiter screen" matches `2026-06-01-recruiter-acme.md`), OR
   - a raw transcript for it already lives in `data/voice-corpus/granola/` for that date (secondary signal that it was at least pulled).

   A meeting with neither is **un-debriefed**.

4. **Surface un-debriefed meetings** under a `#### Granola Debrief Cascade` section in the checkout summary (Step 6). For each: `[local_time] — [title]` plus the exact next-step command. Do not run the command.

5. If every non-private meeting is already debriefed, or none were found, **omit the section entirely.**

**Graceful degradation:** if `granola_cli.py` errors (no auth, network, Granola unavailable), skip the cascade and note one line in the summary: `Granola cascade skipped (unavailable).` Do not block checkout on it.

### Step 4e: Surface accomplishment candidates (propose, never auto-log)

Scan the day's work for milestone-level wins worth logging to `data/accomplishments.md`, and PROPOSE them for the user's confirmation. This is the evidence-grounded counterpart to the silent-failure probe: checkout already computed the day's artifacts, so a real win should not depend on the user remembering to mention it.

**Inputs (all from Step 1 — no new reads):** `substantive_work` (outputs, memories, reflections, inbox), the day's `#### System Changes`, and any win-shaped reflection in `substantive_work.reflections_paths`.

**The milestone bar.** `data/accomplishments.md` holds milestone-level job-search process wins, the kind worth a retro or a LinkedIn post. It is not a daily-task log and not career history. A candidate qualifies only if it clears all three:
1. **Milestone, not maintenance.** A landed onsite, a shipped dossier/artifact, a new system or capability that compounds, a relationship ladder built — not "wrote a log entry," "fixed a hook," "triaged todos."
2. **Process win, not career-history.** About the *search* (or a builder-credibility asset for it), not a resume bullet (those live in `data/projects/`).
3. **Stands on its own a week from now.** If it reads as routine in seven days, it is daily work, not an accomplishment.

Most days have no candidate, and a heavy build day is usually maintenance. Propose at most 2, and only ones that clear all three tests; when unsure, leave it out (the silent-failure probe and `/remember` still catch it). Never auto-write: logging routine work as wins corrupts the retro record (CLAUDE.md "never inflate"). Origin: 2026-06-13, the commonplace-book launch was a compounding win that was captured only because the user mentioned it after the silent-failure probe; this step proposes from the day's artifacts so a win does not depend on recall (the user's call, 2026-06-13).

**De-dupe:** read the top entries of `data/accomplishments.md` and skip anything already logged today or already proposed this session.

**Output:** feed candidates into the `#### Accomplishments check` block in Step 6. On the user's explicit confirmation, append via:

```bash
PYTHONIOENCODING=utf-8 python3 tools/remember_apply.py --note-file "$(cat -- <file:tmpfile>)" --destinations '[{"type":"accomplishment"}]' --repo-root .
```

Match the file's entry style: a `What landed:` / `Why it matters:` / `Source:` body. The script writes a bare `## YYYY-MM-DD` header with the title on the next line; after writing, merge them into `## YYYY-MM-DD: <title>` to match the existing entries (sibling-format drift observed 2026-06-13). Wait for explicit approval before writing; if the user declines or edits the wording, honor that verbatim.

### Step 4f: Resolve day context BEFORE any cadence or displacement line (mandatory)

Run the `date` check and classify the day before Step 3 writes the log entry, so the day context goes into that entry (add a `Day context:` line under the entry's date heading); the State Audit (Step 4c), the Progress block and Tomorrow's Top 3 also depend on it.

Run `date "+%A %Y-%m-%d"` and classify the day: **working day**, **weekend**, **holiday**
(name it), or **holiday weekend**. Render it on the `**Day context:**` line of the summary.
That line is not optional — a checkout summary without it is incomplete.

**Then apply the gate to everything downstream** — the Progress block, the State Audit, the
"nothing moved outward" style of read, and Tomorrow's Top 3. Every cadence, streak,
overdue-count, and displacement observation carries an implicit "during working days" scope,
because that is the context those patterns were recorded in.

On a non-working day:

- **Report the observation, hold the recommendation.** "A pipeline row's gate date passed and no
  reply came" is a fact and belongs in the log. "You should have spent tonight on it instead" is the
  part that needs the calendar check. Frame it "for Monday" and move on.
- **Never count a non-working day toward a zero-activity streak,** and never read zero outreach
  on a holiday as a signal. Outreach sent on a holiday has near-zero expected value.
- **The daily log is the longitudinal substrate.** If the entry records a holiday as a
  displacement day, `/my-world` and Monday's `/standup` will read it back as one. Write the day
  context into the log entry itself, not only into the chat summary.
- `data/goals.md` Search Principle 4 governs the infrastructure-vs-outreach pattern
  specifically. **Read it, do not recall it** — it is a weekday-morning test by construction
  and it states the energy is "a signal, not a guilt trigger."
- The user's own recorded ordering is evidence about his priorities, not a schedule he owes
  compliance to on his own time.

**Also check the session boundary, not just the calendar boundary.** `/checkout` metrics are
date-bounded. A run before 04:00 local targets the previous day
(`tools/todo_read.py --logical-date`, used by the Step 1 command and every daily tool's
default), so a late checkout lands on the day it closes. A session that runs past 04:00 is
still split.
Before writing "Completed today: 0", run
`git log --since="<yesterday> 12:00" --pretty="%h %ad %s" --date=format:'%H:%M'` and, if the
commit stream is continuous across midnight, say so in the entry and characterize the whole
block. Origin 2026-09-07: a 22-commit, ~7-hour session was logged as a 10-commit tail.

Origin: `feedback_check_calendar_context_before_surfacing_a_cadence_pattern`, fired 2026-09-06
and again 2026-09-07 (both Labor Day weekend, same failure, second one after the rule was
already written). Promoted to skill tier on the 2nd fire.

### Step 5: Identify Tomorrow's Top 3 (from active_remaining)

From the current Active to-dos in `data/job-todos.md`, rank tomorrow's top 3:

**Step 5a — Pin imminent scheduled events FIRST (mandatory).** Before ranking todos, read `upcoming_scheduled[]` from the Step 1 metrics output. These are interviews/screens/calls parsed from the pipeline **Next-Action** column within the next 3 days — they live in free text, not dated todos, so the todo ranker is blind to them. **Any entry with `is_event: true` is a fixed commitment and outranks every todo: it takes Top-3 slot #1 (earliest date first).** Show it as `[Company] [role] — [event] ([date], [days_until]d)`. A `false` entry (a dated follow-up) is a strong candidate but doesn't auto-pin. If `upcoming_scheduled` is empty, skip and rank from todos only. Origin: a next-day interview sat in the pipeline Next-Action and was invisible to both /standup and /checkout — see `memory/feedback_surface_scheduled_events_in_ranking.md`.

**Step 5b: Reconcile against recent intel before surfacing any "reach out / apply / warm-intro" todo.** If a candidate todo is an outbound action toward a named entity, check `networking_activity[]` (and the pipeline Next-Action) for that entity's most recent touch. If a touch within ~the last few days already covers it (e.g. the warm-intro message was already sent), DO NOT surface the redundant action; surface the actual next move (await reply / nudge on its gate date) or drop it. Generic-stale pipeline stage ("To Apply") must not override specific-recent networking reality. This is the `[[feedback_reconcile_stale_gate_against_specific_intel]]` pattern at the Top-3 surface. Origin 2026-06-11: surfaced a "reach out to [contact] re [company]" warm-intro action when that reach-out had been logged the day before.

#### Step 5b.1: Search Gmail for an unlogged reply before surfacing a follow-up todo

For each follow-up todo that is a Top-3 candidate, search Gmail for an inbound reply from that person since the last outbound (`PYTHONIOENCODING=utf-8 python3 tools/gmail_fetch.py --all-mail --search "$(cat -- <file:search>)"`, where the `search` file holds from:\<their address\> after:\<YYYY/MM/DD\>). Take the address from that person's row in `data/networking.md` (the Grep tool on `data/networking.md`, pattern the name, case-insensitive; this targeted read is allowed despite the no-re-read rule in Step 1), and write the last outbound date with slashes. With no address on file, search `from:"<First Last>"` instead. If the command exits non-zero, say "Gmail check failed: <error>" beside that follow-up and keep it; never read a failure as "no reply". `networking_activity[]` holds only what was logged, and a reply nobody logged makes the follow-up wrong. If a reply is found, do not surface the follow-up. Surface the reply instead, and offer to draft the answer with `/follow-up <person>`, which reads the thread and drafts under the voice gates. Never draft the reply inline. Origin: swarm lesson output/lessons-1202/lessons.jsonl:2.

**Ranking logic (todos, after the pins above):**
1. Overdue items first (due date < today, status ≠ Done/Withdrawn)
2. High priority, earliest due date
3. Med priority, earliest due date
4. Low priority, earliest due date (rarely surfaces unless nothing higher)

**Cross-reference with this week's priorities:**
- Read the most recent Top 5 from `data/weekly-review-log.md`: the newest `#### Top 5 Priorities for Coming Week` section (this exact heading, which Monday's `/standup` Step 2w writes).
- **Use it only if it is this week's.** The entry's `### Week of YYYY-MM-DD` header must name this week's Monday. If the newest entry is from an earlier week, treat it as no entry (see Edge Cases: say so in one line); never star last week's priorities.
- For each item in the Top 5 that hasn't been completed (not in the Done section of today's log), annotate it in the top 3 list if it matches — add `(⭐ weekly priority)`.

**Display:** Show 3 items maximum. For each: the task, priority, due date (if set), and a brief "why" (overdue / priority / weekly goal).

### Step 6: Display Checkout Summary

Output in this exact format:

```markdown
## Checkout — [Day, Date spelled out: e.g., Thursday, February 26]

**Day context:** [Working day | Weekend | Holiday — <name> | Holiday weekend] — MANDATORY, never omit
**Today:** [N] done · [N] active · [N] overdue · Active Process: [N] · Eval Backlog: [N]

#### Done Today
- [x] Task 1 (Priority)
- [x] Task 2 (Priority)
(or "> Nothing completed yet today." if zero)

#### Substantive Work (first-class signal — does NOT depend on todo completion)
- **Outputs:** N files across M entities — [entity1: N], [entity2: N]. List paths inline if any entity has 3+ files.
- **Memories captured:** N — [list memory names, or "(none)" if zero]
- **Reflections:** N — [list paths or "(none)"]
- **Inbox entries:** N today
- **Outreach touches (union):** N — [list "Name @ Company (channel)" for each, marking source where useful]

If all five rows are zero, show: "> No substantive artifacts today — light day or maintenance work."

#### Research / Outreach (legacy bucket — keep if filled)
- [Research dossier updates if any in `research_completed_today`]
- [Outreach-log specifics if useful detail beyond the Substantive Work block]

#### System Changes
- [Changelog entry — omit section entirely if none]

#### Shipped Today / Waiting to Merge
- **Shipped to main:** [N] — [one line each: time, PR #, title]. "Unavailable (<reason>)" if git could not be read. Add "(as of [as_of])" when `fresh` is false.
- **Waiting to merge:** [N] branch(es) from the last 7 days — [branch (ahead)] ... · [older_count] older. "Unavailable (<reason>)" if `available` is false.
- **Workstreams moved since standup:** [name prev -> value, ...] or "none"

#### State Audit (diagnose, don't close)
- [Stuck Claude tasks, long-overdue todos, stalled pipeline, overdue networking follow-ups — see Step 4c. Omit section entirely if all audits clean.]

#### Granola Debrief Cascade
- [local_time] — [meeting title] → `/debrief` (or `tools/granola_cli.py pull <id>`)
(Un-debriefed non-private calls from the last 24h, per Step 4d. Propose only. Omit section entirely if all debriefed or none found.)

#### Progress
Streak: **N days** | {metrics.labels.this_week}: **N** | {metrics.labels.avg_per_day}: **N.N/day** | Overdue: **↑/→/↓**

(Print each label exactly as `metrics.labels` gives it: the tool names each window once, so "This week" is a 7-day total and Velocity an all-time mean per active day, and the two are not comparable. The totals include today's completions present when Step 1 ran, before today's log entry is written; todos closed after Step 1 are not in this run's numbers.)

> Note: "Done" count reflects formal todo completions only. Substantive Work above is the real volume signal — a heavy work-up day with low "Done" count + high Outputs/Memories/Outreach is a high-output day, not a low-output day. Don't conflate the two.

---

#### Tomorrow's Top 3
1. **[Task]** — [Priority | Due: date | why: overdue / weekly priority / etc.]
2. **[Task]** — [Priority | Due: date]
3. **[Task]** — [Priority]

---

> Private backup: [pushed (`<short SHA>`) / up to date / skipped (`<reason>`)] — see Step 7.

#### Accomplishments check
[0-2 milestone candidates from Step 4e. For each: the win in one line + the evidence behind it.]
[If a candidate clears the bar:]
Today may hold a milestone win:
- **[Win]** — [evidence: the artifacts / system change / reflection behind it]

Milestone-level (retro- or LinkedIn-worthy), or just good daily work? If it clears the bar I'll log it to `accomplishments.md`. (Default: none.)
[If no candidate clears the bar: omit this section entirely — most days have no milestone.]

Anything to capture? Run `/remember "..."` for insights, contacts, or decisions from today.

**Silent-failure probe:** Did anything happen today the system didn't catch? A call that never got logged, a decision made in your head, a setback, an idea you didn't write down? If so, let's route it now.
```

**On the silent-failure probe (Step 6 close):** this is an open-ended, reflective human prompt, not another automated scan. Step 4c audits *known* surfaces (stuck tasks, overdue todos, stalled pipeline); this probe catches what no structured audit can see because the system was never told about it. Ask it plainly, then stop and let the user answer. Don't pre-fill guesses, don't turn it into a checklist. If the user names something, route it via `/remember`, the relevant write script, or the right skill.

**On the accomplishments check (Step 4e / Step 6):** it differs from the silent-failure probe in valence (wins, not gaps) and method (a proposal grounded in the day's artifacts, not an open question). The milestone bar and the origin are in Step 4e.

### Step 6a: Capture today's chat-box answers (mandatory, non-blocking)

Run before Step 7, so the backup includes what it adds. Every question put to the user in the chat box and their answer becomes one row in `data/run-manifest/asks.jsonl`, which the decision ladder reads (`decision_write.py check`). Run it on every checkout, whether or not the PostToolUse hook staged in `output/overnight-112926b/S6-staging/` is installed: the backfill also catches answers the hook missed. It adds nothing twice: rows are keyed by session, tool call and question index.

```bash
PYTHONIOENCODING=utf-8 python3 tools/ask_capture.py backfill
```

With no `--transcripts` it reads this project's transcript folder and the session folders of this repository's worktrees (worktree sessions write transcripts under their own project folders; other repositories' folders are left out). Read the JSON it prints and add one line under `#### System Changes` in the Step 6 summary: `Chat-box answers captured: <added> new (<asks> questions read in <files> transcripts)`. On a non-zero exit or no JSON, write `Chat-box answers: not captured (<one-line reason>)` and continue. Never block checkout on it.

### Step 7: Back up private data (closing action — mandatory, non-blocking)

Run this once all writes are done (after the daily log in Step 3 and the auto-closes in Step 4b) and just before rendering the Step 6 summary, so its result can fill the `Private backup:` line. This is the end-of-day private snapshot.

```bash
bash tools/backup-data.sh
```

What it does: force-adds the private path-set (`data/ output/ coaching/ memory/ inbox/ _archive/` + the tracked private `framework/*.md` docs + the 2 private tool scripts), commits (`--allow-empty`), and pushes a fast-forward to the **private backup repo via an overlay git-dir outside the working tree**. **It does NOT touch the public repo.** Safe to run multiple times a day — each push is an idempotent fast-forward. (Concrete repo name, account, and overlay path live in the gitignored `memory/reference_private_data_backup_mechanism.md`; `backup-data.sh` reads them itself, so nothing here needs them inline.)

**Non-blocking / graceful (mandatory):** a backup failure must never abort checkout. Read the tail of the output and set the `Private backup:` line in the Step 6 summary accordingly. Note git's push format is `<old>..<new>  master -> master` (the SHAs come *before* `master`, e.g. `   42ca07c..202cb8b  master -> master`):
- An `INCOMPLETE` line is present → `incomplete`, then in brackets what was not copied, also when a range is present: the push ran, but a copy failed and the backup holds an old version of it. Check this first.
- A range `<old>..<new>` is present → `pushed (`<new short SHA>`)`. The new SHA is the part after `..` (since `backup-data.sh` commits with `--allow-empty`, this is the normal/expected case on every run).
- `Everything up-to-date` (no range) → `up to date`.
- `! [rejected]`, `fatal:`, network/auth error, or non-zero exit → `skipped (<one-line reason>)`, and add: run `bash tools/backup-data.sh` later. Do NOT retry, do NOT block, do NOT touch the public repo to "fix" it.

Origin: wired into `/checkout` 2026-06-11, replacing the manual-only backup. The overlay git-dir is the canonical private backup (per the 2026-06-11 reconcile); `backup-data.sh` is its driver. This makes the end-of-day private snapshot automatic.

## Edge Cases

- **job-todos.md missing or empty:** Note "No to-dos tracked yet" — skip snapshot sections. Still write a minimal log entry and display the checkout summary.
- **No completions today:** Show "Nothing completed yet today." — still write the log entry. This is valid data (streak resets if this was the only entry).
- **Existing entry for today:** Replace it in place — do not append a duplicate. This supports running `/checkout` multiple times in a day (last run wins).
- **No weekly-review-log.md, or no entry this week:** Say so in one line, "No weekly priorities on file for this week (Monday's `/standup` writes them in Step 2w)", then display Tomorrow's Top 3 based on todo priority/date only. Never skip silently: a missing week is how a broken Step 2w would otherwise go unnoticed.
- **No active to-dos:** Display "No active to-dos — run `/todo add` to capture tomorrow's work" instead of the Top 3 section.
- **All files missing:** Display a setup message: "No data files found yet. Start with `/import-cv` to populate your profile, then `/pipe add` to track your first application."
- **Daily log file doesn't exist:** Create it with the standard header (see Step 4) before writing the first entry.
- **Backup fails (offline / push rejected / auth):** Never block checkout. Set the `Private backup:` line to `skipped (<reason>)` and finish the summary normally (see Step 7).
