<!--
Nightly applications brief: the template tools/nightly_brief.py fills. Do not copy it by hand.

  PYTHONIOENCODING=utf-8 python3 tools/nightly_brief.py --date YYYY-MM-DD --org ORG --standby ORG2

The generator reads the day's apply rows (S3's export, output/nightly-applications/<date>/
apply-rows.json), fills {{name}} fields, repeats each BLOCK once per section or role, copies the
shared rules from framework/templates/overnight-brief.md (the one copy; this file holds no
numbered rule line), reads the standing owner rulings from `nightly_run.py rulings` (this file
holds no ruling text), and refuses to write a brief launch_swarm.brief_check refuses for any
reason other than the review, retro and lesson gates. No nightly_run.py command that records,
waits for or stops a step is typed here: each is a field nightly_run.py fills, and the generator
refuses a template that lacks one. Every other command is a whole field too ({{end_cmd}},
{{spines_cmd}} and the rest), built by shlex.join from checked values, so no value is ever filled
into a command here. Text reaches a command only by file: a record command that carries text
prints --generated and no path, and this file names the one file it reads (a {{file_...}} field,
nightly_run.generated_path) beside the command; the session writes the text into that file with
its file-writing tool, never into a command; the people commands read names as "$(cat -- PATH)"
of generated paths.

Phases: NIGHT is brief.md (apply rows only, Do (0) to (3), one worker subagent per role, ends at
the spine). MORNING is morning.md beside it (one fresh session per role, from the CV through the
draft). Outreach rows are morning-only (org ruling 2026-12-09 17:06, 2700.F1). STEPS_APPLY and
STEPS_OUTREACH are the step commands of one morning section, filled into its {{steps}} by route.
-->

<!-- PHASE night -->
Last updated: {{date}}

# Nightly applications run {{date}} ({{folder}}): Do (0) to (3) for the {{n_apply}} role(s) the owner marked apply in the daily table, one worker subagent per role, each ending at the spine

Organizer: **{{org}}**
Standby org: **{{standby}}** (takes over on a stale heartbeat, per the Handover line; named before launch)
Handover: Nothing lives only in an organizer's session: every cron and one-shot prompt is written to {{folder}}/prompts/ (where launch_swarm.py writes them), state to org-state.md, and liveness to org-heartbeat.txt each tick; the standby takes over only when the heartbeat is older than 60 minutes.
Needs owner: `{{folder}}/NEEDS-OWNER.md` (exists before the first dispatch; every question for the owner is listed there as it arises)
Generated-from: framework/templates/nightly-applications-brief.md; inputs {{folder}}/brief-inputs.json; phase night
Job-search output: applications: for each of the {{n_apply}} role(s) marked apply on {{date}}, a live check, a refreshed dossier, the warm path or none, the people with their email lookups, and one Outreach Brief that passes `nightly_run.py check-brief`, ready for the owner's spine in the morning; 0 sends, 0 applications, 0 pipeline writes by any section.
Review bar: a finding must show a section that cannot reach its Done when; a claim false against the named file or line; a change that reverses a standing owner ruling (the rulings block below); a write to a file rule 3 forbids; two sections writing one file; or a misstated number. One Codex + Fable (or Grok) round runs before launch (owner ruling 2026-12-09 14:37); only a P0 blocks the launch.
Clean base: no section changes code, so no section has a branch or a worktree; every section reads the main checkout and writes only its Owns paths and its roles' state through nightly_run.py.
Ends at: {{ends_at}}
Provider fallback: if Exa or Clay runs out, a role finishes from the existing dossier and contacts files in its company folder, marks each step it could not run "not run: PROVIDER unavailable" in its brief, and the section reports it to the org.

**Governing test (the owner, 2026-11-18):** "Will this help me get a job?" Every section moves applications: a role the owner picked becomes an Outreach Brief ready for his spine.

**Standing owner rulings (read from `nightly_run.py rulings` at {{generated_at}}; workers read the file again at each step):**
{{rulings}}

## Ranked backlog

Ranked in the daily table's row order, which is the owner's order of picks.

| Rank | Item | Moves | Evidence | Section |
|---|---|---|---|---|
{{backlog_rows}}

## Rules checked against this plan

| Rule | What it says | This plan |
|---|---|---|
| daily-pick | funnel-intake.md, the RULING dated 2026-12-09 14:23: a short apply/skip table each day; only apply rows go into that night's batch | the night brief holds the apply rows of S3's export only |
| outreach-morning-only | funnel-intake.md (org ruling 2026-12-09 17:06, 2700.F1): outreach rows do not enter the night batch | outreach rows appear only in morning.md |
| fit-before-research | funnel-intake.md, the RULING dated 2026-12-09 14:23: no research for a role that is not a good fit | only rows the owner marked are researched |
| one-agent-per-role | output/swarm-120926a/run-evidence.md:71: one subagent per role keeps the main session's context low | one worker subagent per role; the main session dispatches, reviews and copies |
| rulings-in-file | output/swarm-120926a/run-evidence.md:70: a ruling relayed by message went stale | every worker reads `nightly_run.py rulings` at the start of each step |
| ends-at-spine | output/swarm-120926a/run-evidence.md:179: parked sessions cost hours | the night section ends at `nightly_run.py end` once every role is at brief or stopped |
| warm-path-every-brief | funnel-intake.md, the RULING dated 2026-12-09 14:02: a standard warm-path check in every brief | Do (2) pastes `warm_path.py` output verbatim |
| ats-raw-fetch | output/swarm-120926a/run-evidence.md:68: a summarized fetch dropped a secondary location | Do (0) reads the posting by script (`nightly_run.py fetch-posting`, through ats_board.py), stored as fetched |
| no-caps-1541 | funnel-intake.md, the RULINGs dated 2026-12-09 15:31 (Clay) and 15:41 (Exa): both caps are dropped | no cap, ledger or spend check; rule 9 still applies per session |
| rule-3-no-data-writes | rule 3: no sends, no applications, no pipeline, scan-target, queue or inbox writes | no section writes data/; the org writes the pipeline row after the owner's yes |
| spine-is-owner | .claude/skills/apply/SKILL.md, Step 5: the spine is the owner's | every role stops at the brief until the owner's spine |
| title-ban | CLAUDE.local.md:7: never infer or upgrade the owner's titles | briefs use the titles in data/profile.md and data/projects/*.md |
| two-sections-one-file | review bar: two sections never write one file | each section owns only its roles' company folders; the log is appended through workstream_write.py |

## Limits

| Limit | Value |
|---|---|
| Child agents per section at once | 3 |

## Rules for every session

{{rules}}

## The night worker (every role)

Each role gets one worker subagent. Its whole instruction is its own file, {{folder}}/roles/ROLE/worker.md (generated, at most 4,000 bytes); it does not read this brief. The section's main session dispatches the workers (at most 3 at once), reviews each Outreach Brief, copies it into the company folder, logs, then runs the section's end command (last in its Do line) and closes out.

## Sections

<!-- BLOCK night-section -->
### {{sid}}: {{roles_title}} | moves: applications

- **Outcome:** {{roles_list}} each reach an Outreach Brief that passes `nightly_run.py check-brief` (state step brief), or a recorded stop with its reason
- **Baseline:** `{{baseline_cmd}}` = {{baseline_value}} (run {{baseline_at}} by `date`, at generation)
- **Target:** each of {{next_cmds}} prints spine or stopped
- **Simplifies:** one worker per role from a generated instruction file; no brief written by hand
- **Needs owner:** none; the spines come in the morning (morning.md)
- **Governing workstream:** `data/workstreams/applications.md`
- **Requires:** none
- **Requirements:** apply rows only (daily-pick, fit-before-research); one worker per role (one-agent-per-role); rulings read at each step (rulings-in-file); ends at the spine (ends-at-spine, spine-is-owner); warm path in every brief (warm-path-every-brief); postings read raw (ats-raw-fetch); no caps (no-caps-1541); no data writes (rule-3-no-data-writes); titles as written (title-ban)
- **Branch:** none
- **Input:** {{inputs}}
- **Do:** for each of {{role_keys}}, in that order: dispatch one worker subagent on {{folder}}/roles/ROLE/worker.md; review its Outreach Brief; copy it into the role's company folder; log. Then `{{end_cmd}}`.
- **Owns:** {{owns}}
- **Scratch isolation:** each worker writes only in these places, ROLE being its role key, and adds every path it writes, repo-relative, as a line of {{folder}}/roles/ROLE/provenance.txt before writing it: {{write_places}}
- **Log file:** `data/workstreams/applications.md`
- **Done when:** every role of {{role_keys}} has its brief recorded, so that `nightly_run.py next` prints spine or stopped, and the section's `end` command (last in Do) exited 0
- **Outside check:** owner `the spines`; pass: the owner writes a spine on each brief, or stops the role
- **Workarounds:** a workaround needs a filed source fix in the same report, or a NEEDS-OWNER item when the fix is the owner's call.
- **One definition:** the role list is the apply rows of output/nightly-applications/{{date}}/apply-rows.json; the brief format is `nightly_run.py check-brief --print-format`
- **Writer:** the skills write the files in the section's Owns folders; nightly_run.py writes each role's state; workstream_write.py writes the log entries
- **Writer guard:** rule 3; `nightly_run.py state` with step brief refuses a brief that fails check-brief
- **Reader:** the owner, who writes each spine in the morning; `nightly_run.py spines`
- **Breaking it:** no code is changed, so no mutation run; the check is `nightly_run.py check-brief` on each brief
- **Audience:** owner-only
- **Shared files:** data/workstreams/applications.md through workstream_write.py only
<!-- /BLOCK -->

## Org work

- **Before launch:** the owner said go this evening; S5's evening preflight passed and its one review round ran; a next item dated today is in data/workstreams/applications.md (`workstream_write.py add-next`); NEEDS-OWNER.md exists.
- **During the run:** the check-in cron; every owner question the sections send, asked in the org window.
- **After the last night section ends:** `{{spines_cmd}}` builds SPINES.md for the morning, with each role's own command to record its spine; the morning brief is {{folder}}/morning.md.
- **Ending a session:** the org ends a closed-out session by SIGTERM to the pid mapped from its socket and confirmed in its launch prompt, only after its close-out entry exists; never by a name pattern.

## Close-out: run metrics

The org runs `{{metrics_cmd}}` (WINDOW_START and WINDOW_END replaced by the window's times) after the last session answers the close-out; the 7-day retro covers this run.
<!-- /PHASE -->

<!-- PHASE morning -->
Last updated: {{date}}

# Morning applications run {{date}} ({{folder}}): from the owner's spines to a CV and a draft for each of the {{n_morning}} role(s), one fresh session per role

Organizer: **{{org}}**
Standby org: **{{standby}}** (takes over on a stale heartbeat, per the Handover line; named before launch)
Handover: Nothing lives only in an organizer's session: every cron and one-shot prompt is written to {{folder}}/prompts/, state to org-state.md, and liveness to org-heartbeat.txt each tick; the standby takes over only when the heartbeat is older than 60 minutes.
Needs owner: `{{folder}}/NEEDS-OWNER.md` (exists before the first dispatch; every question for the owner is listed there as it arises)
Generated-from: framework/templates/nightly-applications-brief.md; inputs {{folder}}/brief-inputs.json; phase morning
Job-search output: applications: for each apply role, a CV from /generate-cv and an email draft opening with the applied line; for each outreach role, an outreach draft from the owner's spine; the owner applies and sends himself; 0 sends, 0 applications, 0 pipeline writes by any section.
Review bar: a finding must show a section that cannot reach its Done when; a claim false against the named file or line; a change that reverses a standing owner ruling; a write to a file rule 3 forbids; two sections writing one file; or a misstated number. Only a P0 blocks the launch.
Clean base: no section changes code, so no section has a branch or a worktree; every section reads the main checkout and writes only its Owns paths and its role's state through nightly_run.py.
Ends at: {{ends_at}}
Provider fallback: if a provider runs out, the session stops at its last recorded step (`nightly_run.py next` names it) and reports to the org; a relaunch resumes there.

**Governing test (the owner, 2026-11-18):** "Will this help me get a job?" Every section moves applications: a submitted application and a first message to the person who decides.

**Standing owner rulings (read from `nightly_run.py rulings` at {{generated_at}}; sessions read the file again at each step):**
{{rulings}}

## Ranked backlog

Ranked in the daily table's row order.

| Rank | Item | Moves | Evidence | Section |
|---|---|---|---|---|
{{backlog_rows}}

## Rules checked against this plan

| Rule | What it says | This plan |
|---|---|---|
| base-cv-1431 | funnel-intake.md, the RULING dated 2026-12-09 14:31: a CV is built from its role type's approved base, tailoring limited | not in force yet: no approved base exists, and branch cv-base-1209 (redesign, Q165 e) brings it; until it lands, step (a) builds each CV with /generate-cv and its full deep review |
| today-one-role | output/swarm-120926b/today-evidence.md finding 1: one role's CV and review filled a session | one fresh session per role |
| today-order | output/swarm-120926b/today-evidence.md finding 3: CV first, then apply, then the email | steps (a) to (f) in that order |
| today-send-edits | output/swarm-120926b/today-evidence.md finding 4: the owner's send-time edits | draft defaults below |
| today-calendar | output/swarm-120926b/today-evidence.md finding 4: proposed times from one calendar read | `calendar_fetch.py --days 7` once per morning |
| today-resume | output/swarm-120926b/today-evidence.md finding 9: a relaunched session restarts from scratch | each session runs `nightly_run.py next` first |
| outreach-morning-only | funnel-intake.md (org ruling 2026-12-09 17:06, 2700.F1): outreach rows run in the morning only | outreach sections run liveness to draft |
| rule-3-no-data-writes | rule 3: no sends, no applications, no pipeline writes | the org writes the pipeline row with pipe_write.py after the owner confirms |
| applied-user-confirmed | .claude/skills/apply/SKILL.md, Step 8: Applied is set only when the owner confirms | step (c) waits for the applied record in the role's state |
| spine-is-owner | .claude/skills/apply/SKILL.md, Step 5: the spine is the owner's | the draft is written from the spine in the role's state |
| title-ban | CLAUDE.local.md:7: never infer or upgrade the owner's titles | CV and draft use data/profile.md titles |
| two-sections-one-file | review bar: two sections never write one file | one role per section; the log through workstream_write.py |

## Limits

| Limit | Value |
|---|---|
| Child agents per section at once | 20 |

## Rules for every session

{{rules}}

## The morning session (every role)

Start: run the next command in your section's Target line and begin at the step it names. When it prints stopped and its morning section is null, the role was stopped in the night and takes no more writes: write one log entry naming the stop and its reason, tell the org that entry is this section's end, and do nothing else (`end` cannot exit 0 for it). Record and wait for each step with the commands in your section's Step commands list, run from the repo root exactly as printed. A command printed with --generated reads one file, named right beside it: write the text into that file first with the file-writing tool, exactly as it is; never put text into a command. Each waited-for step is recorded by the org; until then its wait command exits 3. Read `nightly_run.py rulings` at the start of each step.

Apply route, in order:
- **(a) CV.** /generate-cv on the saved JD's text, every step and gate, its deep review (Step 10b) included, except one: its [context] says "skip Step 10", the update of data/job-pipeline.md (rule 3: the section does not write it). That skip is an instruction, not a gate: /generate-cv has no switch for it. Read the role's row in data/job-pipeline.md before and after the run, and report any change to the org. Apply every CV call in `nightly_run.py rulings --tag cv-call`; report one numbered list of remaining decisions, each with a lean and its source line. Run the cv record command, its text the CV file path, so the org has it at (d). When cv-base-1209 lands, its redesign is meant to replace this per-role build, the deep review on every CV, and the unenforced skip.
- **(b) The owner's CV calls.** Stop until the cv-calls wait command exits 0 (the org records each call and then closes them); apply each call.
- **(c) Applied.** Stop until the applied wait command exits 0; the owner applies himself.
- **(d) Pipeline.** The org, not the section, writes the row as Applied with tools/pipe_write.py, with the CV file path the cv record carries, and then records the pipeline step. Stop until the pipeline wait command exits 0.
- **(e) Email.** /cold-outreach from the spine in the role's state, opening with the applied line (one sentence naming the role and the company; its wording is a draft-default ruling), with the final CV PDF as ATTACH (cold-outreach Step 8 carve-out).
- **(f) Draft.** The draft slot from the org, then open_draft.py; run the draft record command.

Outreach route: liveness (the command in the section's Do line), research, contacts, brief (as the night worker does), each recorded before the next; then `{{spines_cmd}}` so the owner's SPINES.md shows the brief; then stop until the spine wait command exits 0, then (e) and (f) without the applied line and without ATTACH.

Draft defaults (the owner's send-time edits): read `nightly_run.py rulings --tag draft-default` and apply each one; they hold his subject, scheduling and wording choices, which are private and so are not written here. If it returns none, say so in the draft's report to the org. Proposed times come from one list built from `PYTHONIOENCODING=utf-8 python3 tools/calendar_fetch.py --days 7`, a different slot for each draft of the morning; the hook names its source and platform with the URL from the brief; the ask keeps the owner's spine words.

## Sections

<!-- BLOCK morning-section -->
### {{sid}}: {{roles_title}} | moves: applications

- **Outcome:** {{roles_list}} reaches a saved draft ({{route_outcome}}), or a recorded stop with its reason
- **Baseline:** `{{baseline_cmd}}` = {{baseline_value}} (run {{baseline_at}} by `date`, at generation)
- **Target:** `{{next_cmd}}` prints done or stopped
- **Simplifies:** a fresh session per role resumes from its state file; no brief written by hand
- **Needs owner:** the spine, the CV calls and the application are the owner's (NEEDS-OWNER.md)
- **Governing workstream:** `data/workstreams/applications.md`
- **Requires:** none
- **Requirements:** one role per session (today-one-role); steps in order (today-order); resume from state (today-resume); CV from /generate-cv until a base is approved (base-cv-1431); applied only on the owner's word (applied-user-confirmed); the spine is the owner's (spine-is-owner); draft defaults (today-send-edits, today-calendar); no data writes (rule-3-no-data-writes); titles as written (title-ban)
- **Branch:** none
- **Input:** {{inputs}}
- **Do:** The morning session, {{route}} route, for {{role_keys}}. Liveness, outreach route only: {{liveness}}. The commands are in Step commands, at the end of this section.
{{people_block}}
- **Owns:** {{owns}}
- **Scratch isolation:** the session writes only under {{folder}}/roles/{{role_keys}}/ and the role's company folder
- **Log file:** `data/workstreams/applications.md`
- **Done when:** `nightly_run.py next` prints done or stopped for {{role_keys}}, and `{{end_cmd}}` exited 0; for a role stopped in the night, the log entry of its stop is written, without `end`
- **Outside check:** owner `the spine, the CV calls and the application`; pass: the owner approves the draft, or stops the role
- **Workarounds:** a workaround needs a filed source fix in the same report, or a NEEDS-OWNER item when the fix is the owner's call.
- **One definition:** the role is row {{row_n}} of output/nightly-applications/{{date}}/apply-rows.json; its state is {{folder}}/roles/{{role_keys}}/state.json, written only by nightly_run.py
- **Writer:** the skills write the files in the section's Owns folder; nightly_run.py writes the state; workstream_write.py writes the log entries
- **Writer guard:** rule 3; the pipeline row is the org's, after the owner confirms
- **Reader:** the owner, who applies and sends
- **Breaking it:** no code is changed, so no mutation run; the check is the CV gates and the owner's read of each draft
- **Audience:** owner-only
- **Shared files:** data/workstreams/applications.md through workstream_write.py only
- **Step commands ({{route}} route):** who runs each is named before it

{{steps}}
<!-- /BLOCK -->

## Org work

The org records the owner's words and its own pipeline record with the commands in each section's Step commands list: it writes the words into the file named beside each command (the command prints --generated and no path), with its file-writing tool, then runs the command as printed. Words never go into a command.

- **Before launch:** every apply role's spine is in its state (the spine wait command of its section exits 0); the night sections ended, so prompts/ORG-cron-current.txt was moved to ORG-cron-night.txt by `nightly_run.py end` and this launch writes a fresh org cron.
- **During the run:** the owner's spine, each CV call (add `--decision N` for a numbered one) and the close of the calls, and the owner's application, recorded as he gives them; the pipeline row written with pipe_write.py and then the pipeline step recorded, which the section waits for at (d); the draft slot granted one section at a time.
- **A role stopped in the night:** its morning session's log entry is that section's end; do not wait for an `end` from it, which can never exit 0 because a stopped role takes no more writes.
- **Ending a session:** the org ends a closed-out session by SIGTERM to the pid mapped from its socket and confirmed in its launch prompt, only after its close-out entry exists; never by a name pattern.

## Close-out: run metrics

The org runs `{{metrics_morning_cmd}}` (WINDOW_START and WINDOW_END replaced by the window's times) after the last session answers the close-out; the 7-day retro covers this run.
<!-- /PHASE -->

<!-- PHASE steps_apply -->
Spine, recorded by the org in the owner's words, before launch:
```
{{record_spine}}
```
File it reads: `{{file_spine}}`.
Wait for it: `{{wait_spine}}`

(a) CV, recorded by this session; the text is the CV file path:
```
{{record_cv}}
```
File it reads: `{{file_cv}}`.
(b) CV calls, recorded by the org in the owner's words, one command per call:
```
{{record_cv_calls}}
```
File it reads, rewritten for each call: `{{file_cv_calls}}`.
The org closes the calls: `{{record_cv_calls_final}}`
Wait for the close: `{{wait_cv_calls}}`

(c) Applied, recorded by the org in the owner's words:
```
{{record_applied}}
```
File it reads: `{{file_applied}}`.
Wait for it: `{{wait_applied}}`

(d) Pipeline, recorded by the org after it writes the row; the text is what it wrote:
```
{{record_pipeline}}
```
File it reads: `{{file_pipeline}}`.
Wait for it: `{{wait_pipeline}}`

(f) Draft, recorded by this session: `{{record_draft}}`

Stop the role, run by this session; the text is the reason:
```
{{stop}}
```
File it reads: `{{file_stop}}`.
<!-- /PHASE -->

<!-- PHASE steps_outreach -->
Liveness, recorded by this session; the text is the evidence:
```
{{record_liveness}}
```
File it reads: `{{file_liveness}}`.
Research, recorded by this session: `{{record_research}}`
Contacts, recorded by this session: `{{record_contacts}}`
Brief, recorded by this session: `{{record_brief}}`
File it reads: `{{file_brief}}`.

Spine, recorded by the org in the owner's words:
```
{{record_spine}}
```
File it reads: `{{file_spine}}`.
Wait for it: `{{wait_spine}}`

(f) Draft, recorded by this session: `{{record_draft}}`

Stop the role, run by this session; the text is the reason:
```
{{stop}}
```
File it reads: `{{file_stop}}`.
<!-- /PHASE -->

<!-- PHASE worker -->
# Night worker: {{company}}, {{title}} (row {{row_n}}, {{sid}})

Your folder is {{folder}}/roles/{{role}}/: text/, brief.md, people.md and words.md are in it. Write only in these places: {{write_places}}. Before writing any file, add its repo-relative path as a line of provenance.txt in your folder. No sends, no applications, no data/ writes.

At the start of each step: `PYTHONIOENCODING=utf-8 python3 tools/nightly_run.py rulings`; a ruling there overrides this file.

Record each step as it ends, in order, from the repo root, as printed. Write the file a --generated command reads first, with your file-writing tool, never into a command.
```
{{record_liveness}}
```
Reads `{{file_liveness}}`.
Research: `{{record_research}}`
Contacts: `{{record_contacts}}`
Stop (reason as text): `{{stop}}`
Reads `{{file_stop}}`.

- **Do (0) Liveness.** {{liveness}}. Then record liveness.
- **Do (1) Dossier.** /research-company's retrieval; refresh output/{{role}}/{{role}}.md in place, adding `## What Changed` when it is 14 or more days old. Save the JD as {{jd_new}}; then {{jd_diff}}.
- **Do (2) People.** Run the commands in people.md as printed: warm_path first, its output pasted verbatim into the brief; then for each of 3 contacts the Clay lookup (args, run_subroutine_direct on the object it prints, record). Report a failed lookup as failed; guess no address.
- **Do (3) Outreach Brief.** Write brief.md in the format `PYTHONIOENCODING=utf-8 python3 tools/nightly_run.py check-brief --print-format` prints; the owner's words on his pick (words.md) and any fit doubt are questions in it. Then `{{record_brief}}`, which reads `{{file_brief}}` and refuses a brief check-brief fails. Stop: the spine is the owner's.

Hand back: the brief path, its hooks, anything not run and why.
<!-- /PHASE -->
