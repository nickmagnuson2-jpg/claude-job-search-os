---
name: pipe
description: Track job applications through stages with auto-generated action items per stage
argument-hint: [add|update|remove <company> [role|stage] [url]]
user-invocable: true
allowed-tools: Read(*), Glob(data/*), Grep(data/*), Bash(PYTHONIOENCODING=utf-8 python3 tools/pipe_read.py:*), Bash(PYTHONIOENCODING=utf-8 python3 tools/pipe_write.py:*), Bash(PYTHONIOENCODING=utf-8 python3 tools/outside_text.py value-path:*)
---

# Job Application Pipeline

Values reach commands only by file: write each value to a file with the Write tool, at a path you choose yourself that uses only letters, digits, `.`, `_`, `-` and `/` and is never made from the value; run `PYTHONIOENCODING=utf-8 python3 tools/outside_text.py value-path` followed by that path, then put the path it prints where a command shows `<file:NAME>`, keeping the surrounding double quotes exactly as written.

Track job applications through a stage-based pipeline with auto-generated action items per stage transition.

## Arguments

- `$ARGUMENTS`: Optional. If empty, show the current pipeline summary.
  - `add <company> <role> [url]` — add a new application
  - `update <company> <new-stage>` — advance an application to a new stage
  - `remove <company>` — remove/archive an application
  - `restage <company> --stage <stage>` — correct the terminal stage of an already-archived row

Examples:
- `/pipe` — show pipeline summary and what needs attention
- `/pipe add Stripe "Senior PM"` — add new application at Researching stage
- `/pipe add Notion "Product Manager" https://notion.so/careers/pm` — add with URL
- `/pipe update Stripe "Phone Screen"` — advance Stripe to Phone Screen
- `/pipe remove Stripe` — archive the Stripe application

## Data File

All pipeline data lives in `data/job-pipeline.md`.

## Instructions

### Command: Show Pipeline (no arguments)

1. Read `data/job-pipeline.md`.
2. If the file is empty or has no entries, display a welcome message:
   ```
   Pipeline is empty. Add your first application:
     /pipe add <company> <role> [url]

   Stages: Researching → Applied → Phone Screen → Interview → Offer → Accepted/Rejected/Withdrawn
   ```
3. Run `pipe_read.py` to get structured pipeline data:
   ```bash
   PYTHONIOENCODING=utf-8 python3 tools/pipe_read.py
   ```
   Use the JSON output to build the display:
   - `needs_attention[]` → "Needs Attention" table (above Full Pipeline); use `stale_label` for the Days Since Update column and note `missing_action` entries
   - `active_entries[]` → "Full Pipeline" table, most recently updated first; use each entry's `stale_label` for inline Stage annotations
   - `metrics` → summary stats header (total_active, total_stalled)
   - `stage_distribution` (top-level key, NOT under `metrics`) → per-stage counts
   - `metrics.archived_count` → Archived section count (collapsed)
   - `company_index` → use in `add` command to check for duplicates before writing

### Command: `add <company> <role> [url]`

0. **Fit-reason capture (do this first).** Ask the user a one-line fit read: *"Quick fit read — why is (or isn't) this in your lane?"* If they give one, pass it through in step 1 as the `--fit-reason` flag, its value in a file holding their words, plus `--fit-verdict {fit|not-fit|neutral|unknown}` if they name a verdict. Keep it optional and light (one prompt, accept a skip) — do NOT block the add on it. Rationale: this one line is the source-coverage input the calibration loop was starving for: when a fit call is never written down, the scoring has nothing to learn from on that role.
1. Call `pipe_write.py add`:
   ```bash
   PYTHONIOENCODING=utf-8 python3 tools/pipe_write.py --repo-root . add "$(cat -- <file:company>)" "$(cat -- <file:role>)" [--url "$(cat -- <file:url>)"] [--fit-reason "$(cat -- <file:fit_reason>)"] [--fit-verdict VERDICT]
   ```
   `VERDICT` is one of `fit`, `not-fit`, `neutral`, `unknown`. Each optional flag is written only when it has a value, and its value goes in its own file.
2. If result `action == "duplicate_warning"`: warn user and show `existing_roles[]`. Ask if they want to add a second role anyway (if yes, re-run with `--stage` override) or update the existing entry.
3. On success: display the new entry and its auto-generated action items (see Stage Actions below). If the result has `"created_file": true`, this was the first entry: say "Started your pipeline at `data/job-pipeline.md`." The file is created only by `add`; every other command still reports `file_not_found` until the first `add`.
4. **Cross-reference**: Check if this company/role appears in `.claude/skills/scan-jobs/cache.md` — if found, mention the fit score from the scan.

### Command: `update <company> <new-stage>`

0. ⛔ **`update` NEVER closes a row. Closing is `remove --stage`.** If the new stage is terminal —
   anything meaning the opportunity is over (`Closed`, `Closed - they passed`, `Considered - passed`,
   `Declined`, `Skipped`, `Withdrawn`, `Rejected`) — **stop and use the `remove` command below
   instead.** `update` leaves the row in `## Active Pipeline` with a freeform stage string, which:
   - keeps it counted as a live company by `todo_write.py sync`, so its prep/research to-dos can
     never be auto-withdrawn, and
   - puts it in sync's "still live" set, which **blocks that company from ever syncing** even after a
     later correct archive.

   Measured 2026-08-14: **30 companies** were in this state, some for four months, because this step
   used to list close stages as valid `update` targets. A `check_pipe_close_via_update.py` hook now
   BLOCKs it. See `docs/CHANGELOG.md` 2026-08-14.

1. **Fit-reason capture on fit-forming stage changes.** When the user declines, self-passes, or a company
   passes — the **highest-signal fit-negatives** — OR the user volunteers a fit read, ask one line: *"One-line
   fit read for the ledger — why did this fit or not?"* and pass it as the `--fit-reason` flag, its value in a file holding their words
   (+ `--fit-verdict` if named) **on the `remove` call**. Light and optional (accept a skip); do not
   block. Skip the prompt for routine mechanical advances (e.g. Researching → Applied) unless the user
   offers a read.
1. Call `pipe_write.py update`:
   ```bash
   PYTHONIOENCODING=utf-8 python3 tools/pipe_write.py --repo-root . update "$(cat -- <file:company>)" "$(cat -- <file:new_stage>)" [--role "$(cat -- <file:role>)"] [--new-role "$(cat -- <file:new_role>)"] [--next-action "$(cat -- <file:next_action>)"] [--fit-reason "$(cat -- <file:fit_reason>)"] [--fit-verdict VERDICT]
   ```
   The `new_stage` file holds the new stage name; `VERDICT` is as under `add`.
   `--role` SELECTS which row when a company has several; `--new-role` SETS the Role cell.
   Use `--new-role` to correct a title that arrived after the row was created. Do NOT
   remove-and-re-add for a rename: `remove` soft-deletes, so it leaves a duplicate company
   row behind, and the next `update` then fails with `ambiguous_match`.
2. If result `code == "ambiguous_match"`: show the `matches[]` list and ask user to specify `--role`.
3. If result `code == "not_found"`: tell user no active entry was found.
4. On success: display the updated entry with stage-appropriate action items and any relevant coaching links.

### Command: `remove <company>` — this is also how you CLOSE a row

1. **Ask which terminal stage, do not derive it.** `--stage` takes exactly one of
   `Withdrawn | Rejected | Accepted`, and the distinction is a fact about what happened:

   | Stage | Means | Use when |
   |---|---|---|
   | `Rejected` | **They** passed on the user | company declined, ghosted an application, or stopped advancing the user |
   | `Withdrawn` | **the user** passed on them | self-pass, failed a hard filter, or the role evaporated |
   | `Accepted` | offer taken | — |

   ⛔ **Never infer this from the row's Notes.** Classifying 30 closes from their notes on 2026-08-14
   was right ~28/30, and the misses *inverted a fact about someone else's decision*. `Closed - no
   response` meant Withdrawn for one company and Rejected for three others on the same day; only the user
   knows whether they actually applied and how far they engaged. Present the classification for
   confirmation, in one batch. Per [[feedback_pipeline_applied_status_must_be_user_confirmed]].
   The tool's own help says it: *"archiving a rejection as a withdrawal inverts the fact."*

2. Call `pipe_write.py remove`:
   ```bash
   PYTHONIOENCODING=utf-8 python3 tools/pipe_write.py --repo-root . remove "$(cat -- <file:company>)" [--role "$(cat -- <file:role>)"] --stage STAGE [--fit-reason "$(cat -- <file:fit_reason>)"] [--fit-verdict VERDICT]
   ```
   `STAGE` is `Withdrawn`, `Rejected` or `Accepted`, written in place.
   `--stage` defaults to `Withdrawn` if omitted — do not rely on the default when the company passed.
3. If `code == "ambiguous_match"`: show `matches[]` and ask user which role to remove. A company with
   two roles can have two different outcomes; resolve each separately.
4. On success: confirm the archive (moved to `## Archived` under the chosen terminal stage).

### Command: `restage <company> --stage <stage>` — fix an archived row's terminal stage

`remove` reads `## Active` only, and `update` with a terminal stage is blocked, so a row archived
under the wrong outcome is corrected with `restage`, never by hand-editing the file. The same rule
as `remove` step 1 applies: **ask the user which stage, do not derive it from Notes.**
```bash
PYTHONIOENCODING=utf-8 python3 tools/pipe_write.py --repo-root . restage "$(cat -- <file:company>)" [--role "$(cat -- <file:role>)"] --stage STAGE
```
`STAGE` is `Withdrawn`, `Rejected` or `Accepted`, written in place.
Date Updated is kept (a correction is not a pipeline move) and Notes gets
`[restaged <date>: Old -> New]`. Codes: `not_found` (no archived row; an active row closes with
`remove`), `ambiguous_match` (pass `--role`), `unchanged_stage`, `invalid_stage`.

## Pipeline Stages

```
Researching → Applied → Phone Screen → Interview → Offer → Accepted
                                                         → Rejected
                                                   → Withdrawn (at any point)
```

Terminal stages: `Accepted`, `Rejected`, `Withdrawn`

## Stage Actions

Auto-generated action items when entering each stage:

### → Researching
- Research the company (product, culture, recent news)
- Check fit against your profile (`data/profile.md`)
- Identify the right CV angle for this role
- Find the job posting URL if not already captured

### → Applied
- Note which CV was used (update CV Used column)
- Set a follow-up reminder for 1 week out
- Save the job posting text for interview prep

### → Phone Screen
- Review `framework/answering-strategies/anti-patterns.md` (60-second checklist)
- Prep your recruiter pitch using `coaching/coached-answers/recruiter-pitch.md`
- Review relevant coached answers for this role type
- Run `/voice-export` to practice if time allows

### → Interview
- Prep technical/behavioral answers for this specific role
- Research the team and interviewer(s) if known
- Review company-specific notes from the Researching stage
- Run a mock interview session with `/debrief` workflow

### → Offer
- Review compensation expectations from `data/profile.md`
- Compare against market rates
- Prepare negotiation points

### → Accepted
- Archive other active applications or mark as Withdrawn
- Update `data/profile.md` with new role details

### → Rejected
- Note rejection reason if known (for pattern tracking)
- Review what could be improved for similar roles
- **Close linked networking threads (mandatory):** grep `data/networking.md` for contacts whose Company column matches this entry (or a recruiter/agency tied to it, e.g. a marketplace recruiter for a recruiter-sourced role). For each contact with an open follow-up on this thread, log an entry with `networking_write.py log` (command: `/networking` SKILL.md, step 9), `--direction none`, `--followup` holding only `—`, and `--no-todo`. Text after the dash makes `networking_followup.py` read the thread as open. Without this, `networking_followup.py` keeps resurfacing a dead thread in every future `/standup` (origin: a pipeline entry closed but a contact's networking follow-up kept surfacing as due).

### → Withdrawn
- Note reason for withdrawing
- **Close linked networking threads** — same sweep as Rejected above.

## Display Format

When showing the pipeline, use this format:

```markdown
## Job Pipeline — [date]

**Active: N applications** | Researching: X | Applied: X | Phone Screen: X | Interview: X | Offer: X | Stalled: X

### Needs Attention
| Company | Role | Stage | Days Since Update | Next Action |
|---------|------|-------|------------------|-------------|
| Acme AI | Strategy & Ops | Researching ⚠️ | 5 days | — |
| Northwind | Chief of Staff | Researching ⚠️ | 9 days | Follow up with recruiter |

### Full Pipeline
| Company | Role | Stage | Updated | Next Action | CV | URL |
|---------|------|-------|---------|-------------|-----|-----|
| Acme AI | Strategy & Ops | Researching ⚠️ [5 days stale] | 2026-02-18 | — | — | — |
| Northwind | Chief of Staff | Researching ⚠️ [9 days stale] | 2026-02-14 | Follow up | — | — |
| Beacon | CoS | Researching | 2026-02-23 | Research role | — | — |

### Archived (N)
[collapsed — show count only unless user asks]
```

Sort by Date Updated descending (most recent first).

**Staleness and attention logic is computed by `pipe_read.py`** — use `stale_label` and `missing_action` fields from the JSON output. Do not re-compute dates inline.
