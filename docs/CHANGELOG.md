# Changelog

All notable changes to this job search system are recorded here.
Format: newest entries at the top.

Forked from raphaotten/claude-interview-coach (MIT / CC BY 4.0).

## 2026-12-27: a strong claim in a project file needs its state

- **`check_data_projects.py` blocks instead of warning.** A new bullet in `data/projects/*.md` that
  starts with built, led, shipped, launched or deployed needs
  `<!-- STATE: live|delivered (YYYY-MM-DD, source) -->`; with prototype or in-progress the verb is
  refused. Bullets already in the file are not judged. The warning on ten other verbs and the
  switch `PROJECTS_OVERRIDE=1` are gone. `cv_fixed_sections.py` skips a STATE note when it looks for
  approved CV wording.

## 2026-12-27: small commands removed or merged, the weekly rules job retired

- **The weekly job `memory-promotion-scan` is retired**; its plist is in `tools/launchd/disarmed/`.
  `/standup` runs the same scan each time through `attention.py`. Three things no longer happen by
  themselves: `memory/promotion-backlog.md` is not renewed, no "Memory refresh" to-do is made, and
  no work item is opened when a repaired problem returns. `scan_promotion_candidates.py --mode cron`
  still does all three by hand.
- **The nightly job `detector-scan` is retired**; its plist is in `tools/launchd/disarmed/`. Nothing
  read its report. `learning_ledger.py` no longer reads a detector lane and lists it under `retired`
  instead of `absent`. `detector_run.py` can still be run by hand, and `detector_probe.py` stays
  because a promotion uses it to test a signature.
- **`promotion_schema.py reach`** runs in the Monday step of `/standup`; `--memory-dir` is optional.
- **Merged:** `outreach_monthly_series.py` is `outreach_reply_split.py --monthly`;
  `example_only_probe.py` is `finding_write.py example-only`; `learning_ledger.py dispose` has one
  refusal for all lanes it does not write; `/checkout` step 1b is part of step 3.
- **Removed:** `friction_log.py close-stale`, `outreach_status.py --networking`,
  `finding_write.py parked-debt --list`, `decision_write.py set-close-outcome`.
- **`networking_write.py correct-text`** puts the sent text into an old entry that still quotes the
  draft. It refuses an entry whose quoted text is not exactly that draft.

## 2026-12-24: heavy-job grants enforced, push hand-over, evidence sweep, question limit

- **`check_heavy_grant.py` is wired.** While the organizer's gate is on, a mutation run or a full
  suite needs a grant for its worktree; `mutation_check.py --list` and `mutation_sweep.py --targets`
  pass without one.
- **`mutation_check.py`** refuses a run estimated past `--max-hours` before its first mutant
  (`--accept-estimate` starts it anyway), and its default time limit grows with the number of test
  files.
- **`suite_record.py`** records every run, not only a pass, shows the progress of a running suite,
  and stops cleanly on TERM.
- **`land_branch.py --hand-over`** gives the owner the push line and records when; the wait in the
  landing record now ends at the push, not at the check.
- **`learning_ledger.py sweep`** counts the failed tool calls behind each open item;
  `launch_swarm.py` and `swarm_retro.py` require it for swarms dated 2026-12-24 or later.
- **`swarm_watch.py --org-check`** reports a swarm whose organizer stopped, also at login through
  the optional `swarm-login` job.
- **`decision_write.py add`** allows 3 open non-urgent questions while a swarm is live and asks for
  each question in plain words.

## 2026-11-23: check_save_claims retired

- **The Stop hook `check_save_claims.py` is removed, with its two test files and its
  registry entries.** 2026-11-23: 0 true positives in 44 blocks. That count covers every block
  it made from 2026-08-31 to 2026-11-23, and two independent readers labelled the blocks
  without seeing each other's labels. Every block was a false positive:
  - a real file in a root the hook did not check (sibling repo, memory folder, skills, scratchpad)
  - a sentence that was not a completion claim (a proposal, to-do, negation or example)
  - a tokenizer cut, a library name, or another subject's action
  Each block cost a turn. Patching it over eleven weeks moved the false-positive shapes
  around without producing a single true catch. Ruling: owner ruling, 2026-11-23.
- The file was last changed in 5ebfb4f6 and is present through b2495952, so git history
  holds it if it is ever wanted back. `tests/scripts/test_retired_hooks.py` keeps it unwired,
  off disk and out of every registry.
- `hook_runtime.last_assistant_text` stays: `check_stale_file_claim.py` and
  `check_derived_ratio.py` still use it.

## 2026-11-05: One reply logged once, diff-scoped mutation runs, private names out of tracked files

**One reply is logged once (PR #19, dedupe-inbound)**
- A reply could be logged twice (once by `/follow-up`, again by `/networking` or `/remember`),
  and `/follow-up` logged its entry as sent at draft approval, before any send. Now
  `networking_write.py log` refuses a second open reply with `possible_duplicate_reply`
  (`--new-reply` for a genuinely new message), and the rule has one implementation, which
  `/remember` checks a whole call against before writing anything.
- Writers hold a lock on `data/networking.md` from read to save, so two cannot interleave.
- A draft is logged plain and linked to its capture (`--capture`); `draft_capture.py confirm`
  marks it sent through the new `mark-sent` only when the send is confirmed.

**Mutation runs measure only what a change can affect (PR #20, mutation-speed)**
- `tools/mutation_check.py` runs only the mutants on lines changed against the merge-base
  with origin/main by default (`--whole-file` for the old behaviour; the overnight sweep stays
  whole-file). Changed tests, pytest config and deleted test files widen the scope to the whole
  file by flat rules, after four rounds of review each found a gap in an import-graph inference.
- Per-line test selection (`--line-map`) and a verdict cache (`--cache`) are opt-in and off by
  default: selection measured slower than the file tier once it had to rule out false kills,
  and the cache key has known gaps.

**Private names out of tracked files; the vault-read guard fails closed (PR #21, pii-scrub-1101)**
- The sealed folder's location, the private meeting keywords and the private calendar hosts
  moved from tracked code into gitignored configs. The private meeting type is now `sealed`;
  a missing or unreadable config classifies every meeting as `unknown`.
- Sealed transcripts are written only inside the configured sealed folder, judged by where the
  write lands, so a symlink inside the repo cannot route one into it.
- In the vault repo, only a plain `git status` passes the read guard; every other git command
  there counts as a content read. Three review rounds had each found a leak in the previous
  allowlist of commands that "print no content".

**Docs (this entry's PR, docs-1101)**
- `/audit-pii` Step 0 reads the remote's refs through the read-only GitHub API instead of
  `git ls-remote`, which raised an unprompted Touch ID prompt. Pull refs are expected and
  permanent; only leftover branches are flagged.
- `tools/HOOK_AUTHORING.md`: a hand mutation must purge bytecode when it restores, or the next
  run can execute a same-length mutant restored within the same second.
- `docs/tools-reference.md`: rows for the new `networking_write.py` flags and the
  `mutation_check.py` scope flags.

## 2026-11-04: Repost check, no typed skill count, shipped/waiting in /checkout, table owners

**What prompted it.** On 11/02 a social repost captioned as an agents masterclass turned out to
be a general talk on using LLMs, starting several minutes in, with no agent content. The
caption had been taken as a description of the video. Separately, the typed skill count in
`CLAUDE.md` said 39 when there were 38, and the README and usage docs repeated it.

**Changed**
- **`/analyze-stream` Step 0 item 5 and Step 1 (PR #15, bd-lessons-1103):** when the URL is a social
  repost of a video, find the original before `acquire`. Then, between `acquire` and
  `transcribe`, match a line from the reupload against the original's official captions. No
  pipeline subcommand transcribes a clip, so Step 1 cuts the first two minutes of the acquired
  file with `ffmpeg` and runs `whisper-cli` on that alone. If nothing matches, or it matches a
  different talk than the post claims, the skill stops before `transcribe`. A first version
  offered `/analyze` on the original instead; review found that `/analyze` sends any recording
  over about 45 minutes back to `/analyze-stream`, so that shortcut was removed.
- **Skill counts:** `CLAUDE.md` now gives the command that produces the count
  (`ls -d .claude/skills/*/ | wc -l`) instead of a number. The README and `docs/usage.md` drop
  their typed counts too. Both skill tables were checked against the 38 skill directories and
  list every one, `/check` included.

**Shipped and waiting in /checkout (PR #16, checkout-shipped)**
- `/checkout`'s System Changes read only this file, so a day of merged PRs with no entry
  rendered empty (11/03: PRs #10-#14 merged, checkout showed none). `todo_daily_metrics.py`
  now reports `shipped_today` (first-parent commits on main in the logical day, 04:00 to
  04:00, with PR number, branch and title) and `waiting_to_merge` (unmerged local branches
  with a commit in the last 7 days, with ahead counts). Both read `origin/main`, with an
  `as_of`, since local main moves only on pull; no fetch by default (`--fetch` opts in).
  Unreadable git returns `available: false`, never an empty list.

**Pipeline and contact writes go through their owners (PR #17, table-routing)**
- `data/job-pipeline.md` is written only by `pipe_write.py`, and `data/networking.md` by
  `networking_write.py` (one parked exception, `remember_apply.apply_contact_note`).
  `fmt_row` and `fmt_contact_row` pass every cell through `sanitize_cell`, so a `|` in a
  value cannot add a column.
- New `pipe_write note <company> --append T [--role R]` changes only the Notes cell; it
  refuses a row with more than 8 cells instead of dropping the cells after the 8th.
  `pipe_write add` takes `--notes` and `--next-action`.
- `act_apply pipeline-add` and `contact-add` call the owners by subprocess and relay their
  JSON. `remember_apply`'s pipeline note calls `pipe_write note`; the old writer joined
  notes with a literal " | ", which split the row.
- **Retired:** `tools/networking_direction_backfill.py` (added 10/30, see that entry) and its
  tests are deleted. It was applied on 11/02 and rewrote all of `networking.md`, so it was a
  second writer of that table. It stays in git at `162260f9`.

**Open.** Parked review findings on item 5: it has no branch for an original that cannot be
found; after a match it transcribes the reupload rather than acquiring the original; and it
names no tool for fetching the original's captions (`tools/fetch_transcript.py` is
YouTube-only). Nothing yet tests the docs against the skill tree.

## 2026-11-03: Review sandbox size, guard exemption for merges, PermitSF, and mutation cleanup

**What prompted it.** Five branches landed in order after the 11/01 merges (PRs #10-#14). Every
branch's full suite showed the same 8 `codex_verify` failures that passed when the file ran
alone; merge commits were refused by the concurrent-commit guard until every incoming path was
named by hand; and the permit lookup missed every filing in the city's newer permit system.

**Review sandbox (PR #10, `tools/codex_verify.py`)**
- The sandbox wrote one seatbelt rule for each folder beside the review root. From a linked
  worktree that was one rule per worktree, and in a full test run one per pytest tmp folder.
  Past macOS's 64 KB profile limit, `sandbox-exec` refused to start, which caused the 8 failures.
- `seal_rules()` writes ONE rule per parent folder: deny everything under it except the review
  root and the folders on the path down to it. Configured private trees stay as subpath denies.
  Profile size no longer depends on how many folders sit beside the repo (3,000 peers: same
  size; the old code produced 468,128 bytes). A loose file beside the repo is now denied too.
- Tests ask the real jail (`sandbox-exec ls`) whether a path is readable instead of asserting on
  the rule list.

**Booking tracker (PR #11, `tools/booking_tracker.py`)**
- About 1 read in 25 returns a stripped page whose pageProps holds only the handle, which
  failed the hourly check. `fetch_props()` re-reads such a page after 10 s, at most twice more,
  for the booking and store pages. If every read is stripped it returns the last one, so a real
  page change still surfaces as the parser's usual error.

**Property records (PR #12, `tools/sf_property_records.py`)**
- PermitSF (data.sf.gov `tyz3-vt28`), the city's newer permit system, is now queried.
- `street_of()` is the one place that decides which street a row belongs to, so "MAIN" and
  "MAIN PARK BLVD" stay separate. One street is decided for the whole report: an optional
  suffix argument picks it, and when two suffixes share the house number (10TH ST and 10TH AVE)
  every section says AMBIGUOUS and withholds its records.
- `query()` pages with `$offset` past the old 200-row limit; quotes in a street name are doubled
  for SoQL. Each section prints a count_report line, a failed query marks its section INCOMPLETE,
  and the run exits 1. The tool had no tests before; it now has an offline suite.

**Concurrent-commit guard (PR #13, `tools/concurrent_commit_guard.py`)**
- A staged path is exempt as merge-incoming only when a merge is in progress, the session itself
  ran `git merge` or `git pull`, the index entry equals the incoming head's entry (mode
  included), the branch had not changed the path since the single merge base, and the path
  exists there or is added on the incoming side. Anything else is refused as before, and git
  errors fail closed. On the largest real merge, 708 of 789 incoming paths are exempt. Guard
  edit approved by the owner.

**Mutation cleanup (PR #14)**
- Case-1 survivors from the mutation audit were closed by removing the redundant code they
  exposed, not by allowlisting it, across `mutation_sweep`, `schema_guard`, `job_quiesce`,
  `frame_write`, `check_pipeline_exit_status`, `check_workflow_scriptpath`,
  `check_table_integrity` and `check_frame_integrity`. A test that could not fail was deleted.

## 2026-11-01: Gmail sync recovers missed mail, and fixes to the mutation and review tools

**What prompted it.** Three branches landed after the 10/31 merges. A review of
`gmail_fetch.py` found that an expired history cursor skipped the mail in between, and a run
killed mid-write could lose or duplicate mail. While landing the 10/30 branches, a stale
`.pyc` produced false kills in mutation runs, and a review run from a linked worktree could
read the main checkout. The parked follow-ups from the overnight-1029 review were also closed.

**Gmail sync (`tools/gmail_fetch.py`)**
- Forward sync reads every history page (500 per page). The cursor moves only after the last
  page, so a failure part-way leaves it where it was.
- A message that fails to fetch or write is kept in `state["retry_ids"]` and retried on the
  next run; it is dropped with a warning after 5 attempts.
- An expired cursor (HTTP 404 or `invalidHistoryId`) now recovers the gap: it lists every
  message since the last run's start minus 1 hour, in the same label scope, all pages. The
  window is capped at 30 days, or 7 days when no last run is recorded, and a warning says
  when older mail is not recovered. The check uses the HTTP status when there is one, so a
  500 whose URL contains "404" is no longer read as an expired cursor.
- Writes are idempotent by Gmail id: a message whose id is already on an inbox file's
  Message-ID line or in `state["written_ids"]` (kept 30 days) is skipped, so a run killed
  after writing and before saving state writes nothing new when it is replayed.
- The state file and each inbox file are written to a temp file and renamed into place, so a
  death mid-write leaves no partial file. Old inbox files are cleaned up only after the state
  is saved. `last_refresh` is the time the run started. `--backfill` works on a throwaway copy
  of the state and never saves it. A non-UTF-8 inbox file is skipped instead of crashing the
  scan.
- `.gitignore`: the token and both state files are ignored by stem globs
  (`tools/gmail_token*`, `tools/.gmail_state*`), which cover the temp files a death leaves and
  a Finder duplicate such as `gmail_token 2.json`. Two tests in
  `test_gitignore_public_safety.py` check each name with `git check-ignore`.

**Career scanner**
- `career_scanner/dedup.py`: the fuzzy title match threshold is 0.90 (was 0.80), and "Sr." and
  "Jr." are expanded before comparing, so different levels of one title at one company are no
  longer merged as one role.

**To-dos**
- `todo_write.py done`: the repair path for a Pending row stranded under `## Completed` now
  refuses a recurring row, as the live path already did. Both paths call one check.
- `todo_write.py update --notes`: the value is trimmed like every other Notes cell.
- `source_check.py`: an In Progress recurring row counts as live, not retired. It imports
  `rotate`'s own status set, so the two tools cannot disagree about a row.

**Mutation and review tools**
- `mutation_check.py`: deletes the target's cached bytecode on every write (each mutant and
  the restore). A test that starts a child with a fresh environment wrote the `.pyc` anyway,
  and a same-size mutant written in the same second ran as the earlier mutant and was
  reported KILLED. This replaces the manual `chmod a-w tools/__pycache__` workaround.
- `codex_verify.py`: run from a linked worktree, it finds the main checkout through git and
  seals the main checkout, its peer repos and the paths listed in the main checkout's
  `tools/.sealed-paths.conf`. Before, it sealed only
  the worktree's siblings in the worktrees folder.
- Redundant code removed across 12 tools, so mutants that could never be killed no longer
  exist: `pipe_write.is_data_row`, `allowlist_write`, `career_scanner/dedup.find_match`,
  `friction_surface`, `scan_promotion_candidates`, `mutation_sweep`, `mutation_report`,
  `conftest_guard`, `frame_write`, `coverage_invariant`, `todo_daily_metrics` (with its unused
  `ACTIVE_PROCESS_STAGES`), and `schema_guard`, whose `__main__` self-check is deleted (its
  tests cover the same cases). Allowlist entries for removed code are deleted and false
  reasons rewritten in `tools/mutation-allow.json`.

**Docs**
- `CLAUDE.md`: the Self-Improvement Loop's Step 2 records a REOPEN gate in the rule file's
  `reopen_gate` frontmatter, or in the owning `data/workstreams/` file, not as a parked to-do.
  The `/memory-refresh` mentions are removed; the weekly `memory-promotion-scan` job is the
  reader.

## 2026-10-31: Calendar and inbox approvals behind Touch ID, a morning page, and one parser per data file

**What prompted it.** The work from 10/23 to 10/31 merged to main as PRs #1 to #5 and
five direct merges (overnight-deletions, overnight-simplicity, overnight-codify,
overnight-inbox-signing, and the overnight-calendar follow-ons). The runs deleted unused
tools, moved private parsers onto shared readers, codified the artifact workflow, and added
calendar access behind Touch ID. Guard edits were approved by the owner.

**Deleted**
- `tools/linkedin-scanner/` (replaced by `contact_finder.py`), four June one-shot migration
  tools, `/dashboard` (its only command had failed with an ImportError since July),
  `tools/inbox_triage.py`, and `tools/check_checkout_status.sh` (its launchd job was not
  installed).
- `/weekly-review` (no invocations in 282 transcripts). On the first working day of a week,
  `/standup` Step 2w writes the week's Top 5 to `data/weekly-review-log.md`, which `/checkout`
  reads only when the entry is this week's. `/standup`'s allowed-tools grant Write for that
  one file.
- `/memory-refresh` archived; the weekly scan's to-do points at `memory/promotion-backlog.md`.
- `check_edit_after_mutation.py` deleted and unwired: it exited 0 with a stdout warning the
  model never sees.

**New gates**
- **`commit_msg_pii_guard.py` (run by `tools/hooks/commit-msg`)**: blocks a commit message
  that contains a denylist name. The ambiguous and target-word tiers only warn. The pre-commit
  gate now also blocks on the denylist only and warns on the other tiers.
- **`check_build_log_present.py`**: blocks creating or editing a build file (HTML, code,
  notebook, spreadsheet, deck) under `output/<company>/` until a `BUILD-LOG.md` on the path
  to it has `reader_ask` filled and the company dossier exists. `copy_destinations` in
  `check_handoff_producer.py` now reports each landed file for a copy into a folder, so `cp`,
  `mv`, `install` and `rsync` into `output/` are judged too.
- **`check_draft_artifact.py`**: opening a staged draft with an attachment or a non-bio link
  needs an `ARTIFACT:` header naming a BUILD-LOG for that reader, or `none (<reason>)` for a
  link. A rendered CV passes.
- **`check_frozen_file.py`**: blocks a write to an existing file with no owner-write bit (a
  build's `chmod a-w` freeze).
- **`check_calendar_mcp.py`**: blocks Google Calendar connector reads (use
  `calendar_fetch.py`), and allows a write only after a macOS dialog showing the event is
  approved and a Touch ID signature over the exact call verifies. Each decision is logged by
  hash only.
- **`check_sealed_read.py`** also blocks reads and recursive walks of a sibling personal
  repo's sealed folder.
- **`tests/conftest.py`** fails any test that changes one of the four real data tables. Two
  tests had been adding a "Memory refresh" row to the real to-do file on every run.

**Artifact workflow**
- `framework/artifact-workflow.md`, `framework/decision-tree.md` and
  `framework/templates/build-log.md`: one workflow for every reader-facing build.
- `build_check.py` checks every `output/**/BUILD-LOG.md` and renders the `/standup` Builds
  line. `sent_artifact_check.py` flags any attachment or link in Gmail Sent that no BUILD-LOG
  names; its launchd job stays in `tools/launchd/disarmed/`.
- The outreach log gains an Artifact column, and `outreach_status.py --append` is the row
  writer the outreach skills call.

**Calendar and inbox**
- `calendar_fetch.py` (read-only token) lists upcoming events and prints an event marked private,
  or one naming a host on the gitignored private-hosts list, as "Private appointment" with its
  times only. `calendar_write.py` creates, updates or deletes
  one event with its own `calendar.events.owned` token, only after the dialog and a Touch ID
  signature. Invitations go out only with `--attendee`.
- `approval_signing.py`: an inbox-drain approval counts only with a Touch ID signature, which
  covers the exact set of blocks and each block's command and destination. Any change voids
  the approval.

**Daily views**
- `/check` and `day_check.py`: read-only midday counts of sends, replies, calls, applications,
  pipeline moves and closed to-dos against the weekly targets. A source it cannot read is
  null, never 0.
- `morning_page.py`: a static HTML page rendered from read-only sources
  (`standup_collect.py --read-only`, `day_check`, `calendar_fetch`). Its launchd job is armed.
  The page scrolls at every window height, to-dos lead with their due tag, and `--demo` moves
  the sample calendar to the render day.
- New tools: `duet_snapshot.py` (a privacy-filtered daily snapshot of search state),
  `booking_tracker.py` (public booking-page data for venues in a gitignored config),
  `sf_property_records.py` (SF open-data records for one address), `cv_fixed_sections.py`
  (blocks a CV render whose fixed sections came from an older CV), `coverage_invariant.py`
  (every untracked file is backed up or listed as ephemeral).

**One parser per data file**
- Pipeline: six tools and `pipeline_staleness.py` read rows through `pipe_read.parse_all_rows`,
  so "closed" means what `/pipe` means. An alignment separator row is no longer a company.
  `webset_discover.py` uses `agent_core`'s helpers, so a rejected company is not re-proposed.
- Outreach log: `outreach_read.parse_rows` is the one row reader.
- To-dos: `todo_read.py` is the one reader. Overdue means due strictly before today, and
  before 04:00 the run is about the previous day (`todo_read.py --logical-date`).
- Replies: `reply_classify.py` is the one rule for "did the contact reply", used by
  `networking_write.py`, `day_check.py` and `remember_classify.py`. It counts a reply only on
  a positive signal, and a negated note ("never replied") is not a reply.
  Superseded by PR #9 (the 10/30 entry below, merged after this one): `log` now
  requires `--direction`, and `reply_classify.py` reads only the interaction type.
- `todo_daily_metrics.py` reads `last_interaction` from the Last Interaction column through
  `networking_read.parse_contacts`; it had read the Added column.

**Writers**
- `todo_write.py rotate <fragment> --due YYYY-MM-DD` closes a recurring row and recreates it in
  one verified write; a failed check restores the file. `done` refuses a recurring row and
  points to `rotate`; `withdraw` still retires one. `source_check.py mark` calls `rotate`.
  `check_todo_write_kwargs.py` allows each subcommand only the exact flags it takes.
- `networking_write.py log --followup` reports `todo_added` and `todos_file`; `--no-todo`
  skips the to-do.
- `open_draft.py` reply mode opens a Gmail search for the thread.
- Outreach: a `Closed` status leaves the awaiting lists, and only rows newer than the last
  Replied or Closed row decide whether a recipient is awaited.
- `pipe_write.py add` checks duplicates on company and role, not company alone.

**Review and mutation tools**
- `codex_verify.py` prints the open-P0 count beside the GATE line, gives each default report a
  run id, and diffs a branch with no upstream against origin. Until 2026-11-12 a Fable review
  may fill one of a tier's slots in place of Grok.
- `reader_review.py --panel` runs 3 to 5 real decision-maker seats, each in isolation.
- `mutation_check.py`: `--in-worktree` runs in a throwaway linked worktree; `--max-hours`
  stops starting mutants and reports status `incomplete`; each mutant runs first against the
  test files that execute the target. Tests that need the owner's real data carry
  `@pytest.mark.live_data` and skip in a linked worktree.
- Mutation survivors were closed or allowlisted with reasons in most of the tools above.

## 2026-10-30: Reply and send direction is recorded, not guessed from the note

**What prompted it.** Whether a networking note was a reply or a send was decided by
rules that read its English. Every review round found a new phrasing they got wrong, so
the rules never converged. The direction is now a field set when the interaction is
logged, decided by the user.

**Changed**
- **`networking_write.py log` requires `--direction in|out|both|none`.** It is stored in
  the interaction type: `email (inbound)`, `(outbound)`, `(two-way)` (one note with a
  message each way), or plain. Only `in` and `both` mark the outreach-log row Replied.
  `--reply-received` and `--no-reply-flip` are removed.
- **`reply_classify.py` reads only the type.** `classify(kind)` takes no summary;
  `direction()`, `base_type()` and `with_direction()` are the only code that reads or
  writes the suffix. Two-way counts as one reply and one send on the morning page.
- **`/remember` asks** "did they reach you, or did you reach them?" for a contact note.
  `remember_classify.py` never infers a reply; `remember_apply.py` refuses a contact
  note without a direction. The `outreach_reply` destination is folded into it.
- Readers of the type use `base_type()`: `day_check.py`, `conversations_metric.py`,
  `todo_daily_metrics.py` (outreach touches: `(outbound)` and `(two-way)` entries count under
  their base channel; replies relabelled `(inbound)` by the backfill stop counting as touches).
  `person_history.py` shows the raw type, direction included.
- **`networking_direction_backfill.py` (new, one-off):** labels existing entries from the
  verdict the old rules gave them (`--classifier` = the old module from git). `plan`
  writes a review file and never touches `data/`; `apply` needs `--approved`, refuses a
  changed file or an edited plan, backs up, and writes atomically.

**Closed.** 44 surviving mutants in untouched functions of `remember_apply.py` (38) and
`remember_classify.py` (6) were already in the mutation baseline. Exact-output tests now
kill them, except six equivalent mutants allowlisted with traced reasons; both files have
0 survivors.

## 2026-10-25: Review findings fixed, and two recurring mistakes turned into gates

**What prompted it.** The 10/23 push left a set of parked review findings. They were
fixed on one branch, and two mistakes from the same night that had recurred (a commit
made while its PII scan had failed, and a wait loop that could never end) became checks
that run without anyone remembering them. Guard edits were approved by the user.

**New gates**
- **`tools/precommit_pii_guard.py` (new, run by `tools/hooks/pre-commit`)**: refuses a
  commit that adds a known real name to a public file. It reads only the lines the
  commit adds, so old text needs no new verdict. Replayed over the last 400 commits.
- **`check_poller_self_match.py` (new, PreToolUse on Bash)**: blocks a wait loop whose
  `pgrep -f` or `ps | grep` pattern matches its own command. Replayed over 28,265 real
  Bash commands: 5 blocks, each a loop that could not end.

**Fixes**
- `check_derived_ratio.py`: a result word ("actual", "vs") between a target word and
  the ratio ends the target exemption.
- `check_voice_pure.py`: each MultiEdit edit is judged on its own.
- `check_zsh_word_split.py`: wrapper options (`command -p`, `exec -a NAME`, `nohup --`)
  and prefix-assignment chains are no longer read as the command.
- `draft_capture.py`: a revision captured in the same second still counts as later.
- To-do tools: one closed-status rule in `stage_vocab.py` for the writer and the
  metrics reader; `todo_write clear` now moves dated Done/Withdrawn rows, and "Done
  tomorrow" no longer counts as closed. "Screening" counts as a scheduled event.
- Career scanner CLI lists every role instead of the first ten; three docs that still
  said scanned roles go to the inbox now say role queue.

## 2026-10-23: Public front page, and a drain of the rule backlog

**What prompted it.** The repo link was going out on LinkedIn, so the front page and every
public doc were rewritten for a first-time reader and scrubbed of personal detail. The same
day a second session worked down the queue of memory rules waiting for a mechanical check.
Every guard edit below was approved by the user and reviewed by Codex and Grok before the push.

**Public docs and privacy**
- **README rewritten** in the third person for a reader who has never used Claude Code:
  what it does, a worked example, lessons from building it, layers, privacy, setup.
- **`docs/hooks.md` (new)**: every hook, its trigger as wired in `.claude/settings.json`,
  and what it blocks; warn-only hooks are marked.
- **Private docs untracked and gitignored**: design specs, data-file conventions, the
  self-improvement-loop history and the framework index. `CLAUDE.md` links to them as
  "(private, local only)". Owner-specific rules moved to a gitignored `CLAUDE.local.md`.
- **Dated interview references and real-data test fixtures removed** from skills,
  framework docs, tool comments and tests. Fixtures copied from real pipeline rows,
  outreach rows and CV text were replaced with fictional ones that test the same thing.
  The owner's past employers still appear where a test needs a real proof source.

**New checks**
- **`check_derived_ratio.py` (Stop hook)**: blocks a reply that states a ratio or
  percentage in one of the shapes it lists ("7 of 22 is 31.8%", "7 of the 22, or 31.8%")
  when no tool output or user message carries it. A quoted ratio and a stated target are
  not blocked. **`count_report.py`** is the helper to use instead: one line that states the
  population, what was included and what was excluded.
- **`check_save_claims.py`** also checks the inverse claim: "X is missing" while a file by
  that name is on disk blocks the stop. For write claims, a line opening with `File:` ends
  the claim window.
- **`check_voice_pure.py`** blocks a `## Notes` or `## Analysis` section in a dated
  reflection. Content hooks now also read MultiEdit text, through one shared
  `hook_runtime` property.
- **`check_draft_voice.py`** blocks "please make sure" and "send it my way" in an outbound
  draft.
- **`check_prep_doc.py` check 7**: the Primary proof may not name a source the owner has
  called too dated to lead with (`DATED_PROOF_SOURCES`) unless the doc records the user's override
  with a reason, on the Primary line or the line after it.
- **`check_deck_craft.py`** now runs frame check F15 (every number a page prints must come
  from a cited fact), which never ran on a real build before.
- **`check_table_integrity.py` and `check_edit_after_mutation.py`** reject an unknown flag
  (exit 2) instead of falling through to hook mode and scanning nothing.
- **`todo_write.py` and `networking_write.py --followup`** refuse a wrong weekday/date pair,
  sharing the parser in `check_draft_weekday.py`. A weekday list heading a date range
  (slash, comma, hyphen, "or", "to") is not read as a pair.
- **`tools/mannered-phrases.txt`**: three figurative substitutes for "the role".
- **`check_zsh_word_split.py` (new, PreToolUse on Bash)**: blocks an unquoted `$VAR` that
  zsh passes as one argument or loops over once. It fired 11 times before this hook; the
  last sent two review rounds a joined path, so they ran with no diff. A replay of 24,014
  past Bash calls blocked 46; read by hand, 45 were clear mistakes and 1 likely. **`codex_verify.py`** now refuses
  (exit 5) a `--paths` entry that is neither on disk nor in the diff base, so a review can
  no longer be recorded for files the reviewer never saw.
- **Overnight review fixes**: `codex_verify.py` also refuses an untracked or unchanged
  path (each still had no diff); `agent_collect.py` no longer marks proposals seen when the
  inbox write failed, which lost them for good; the zsh hook reads assignments
  made through export/local/declare, judges printf, and leaves `--name=$X`, `[[ ]]` and
  `case` alone; `standup_collect.py` reports a script that exited nonzero but printed data
  as partial, not failed.
- **`codex_verify.py` test interlocks**: inside pytest it refuses to start a real verifier
  or write the real ledger. Every mutation run of the file since 2026-09-18 had let a test
  call the real model and leave rows in the ledger the push gate reads (22 rows).

**Fixes and smaller changes**
- `mutation_check.py` refuses to mutate a wired hook inside a live Claude session unless
  `--allow-live-wired` is passed or the run is in a linked worktree. Separately, the
  refusals for a run already in progress point at `--wait` and `stranded_backups()` instead
  of a process-name grep, which matches the polling shell itself.
- `scan_jobs.py` caps an ad with a blank description at "maybe" and tags it `title_only`,
  and `record` now also refuses the same role twice within one call.
- **`standup_collect.py` (new)**: `/standup` Step 1 runs its ten preprocessing scripts in one
  call from argv lists, with stderr kept apart from the JSON. Closes a to-do approved
  2026-09-30.
- `codex_verify.py` asks `mutation_check`'s run lock whether a run is live (new
  `run_lock_held`), instead of `pgrep -f mutation_check.py`, which matched any process that
  merely named the file.
- `/prep-interview` seeds the self-doubt table from common beliefs when the candidate has no
  catalog, instead of stopping to ask (a public-fork regression from the privacy scrub).
- `pipe_write.py update --notes` re-appends a dropped `[fit-reason ...]` tag and returns the
  previous notes.
- `cv_merge_theme.py` deletes the previous output before any step that can fail.
- A parity test requires the four drafting skills to draft from the matched
  `voice-reference.md` exemplar; `/draft-email` and `/cover-letter` lost their pasteable
  templates.

## 2026-10-22: Deterministic /scan-jobs, one slugify, and a post readout tool

**What prompted it.** `/scan-jobs` scored roles with a prose percentage rubric while the
deterministic scorer sat unused (finding 45.F1). The user asked for the skill to be as
deterministic as possible, and the same day's reviews kept finding small tools that had
each grown their own copy of one function.

- **`/scan-jobs` is now script-scored.** Claude fetches listings and copies them into a
  fixed format; `tools/scan_jobs.py` dedupes, applies the nightly scanner's location rule,
  scores with the career scanner's scorer, sets status by cutoffs and writes the
  cache. A posting URL is now a role's identity, so a role in another office is no longer
  hidden by a cached one with the same title. The cutoffs were calibrated on 72 labeled
  roles; the scorer's AUC there is 0.61, so the gain is consistency, not accuracy.
- **Scoring fixes** (three open P0s from 2026-09-08): a preset's own weights now override
  the global ones; funding stage comes only from the explicit field, not from any mention in
  a description; seniority matches whole words, so "International" no longer reads as
  intern (plurals and SVP/EVP still match).
- **`tools/slug.py`**: one slugify replaces fifteen copies that disagreed on accents,
  trailing hyphens and punctuation. Accents fold on Latin letters only. Verified on live
  data: over 340 real names, one slug changed, and that was the bug being fixed.
- **`tools/linkedin_post_readout.py`**: turns a LinkedIn post analytics export into a
  one-page readout, one dot per member reached, with a runbook for LinkedIn's rounded,
  top-values-only data. Nine review rounds; one P0 in round 2.
- **`/verify`** gained a stopping rule: fix P0s, park P1/P2 with a reason, and put the bar
  in the first round's target.
- **`sweep.py --public` and `--history`**: after a scrub, find every public file and every
  commit that still carries the token. `/audit-pii` now requires it.
- **`gmail_fetch.py --list-labels`**, and the Gmail MCP label read is gated in favor of it.
- **`open_draft.py`** reads the clipboard back and counts only an exact match; a draft with
  no To, Cc or Subject goes to the clipboard instead of opening an empty compose window.
- **`/generate-cv`** deletes the old PDF before rendering, so a failed render cannot pass
  the page check by reading the previous run's file.
- **`pipe_write.py update --notes-append / --notes-prepend`**; a shared `merge_notes` also
  fixed `todo_write.py` silently dropping a prepend when both flags were given.
- **`check_script_error_logged.py`** logs a crash beside a friction-log call and blames the
  script that actually crashed.

## 2026-10-21: One copy of each shared mechanism

**What prompted it.** A fix to `check_save_claims.py` added a fifth way to answer "does
this claimed file exist", the question four earlier helpers already answered separately.
The user asked for the simpler shape, then for the same technique wherever it applied without
losing behavior. Measured each time: identical copies only, behavior verified on real
data, mutation-tested.

- **`check_save_claims.py`**: `resolve`, `peer_repo_hit`, `memory_tier_hit` and
  `skill_dir_hit` became one `candidate_paths()` list checked with `is_file()`. Fixes an
  open P1: a directory named like a file passed the direct check (23.F2).
- **`hook_runtime.py`** gained two shared functions:
  - `last_assistant_text()` replaces identical copies in `check_save_claims` and
    `check_stale_file_claim`. It also skips a transcript line that is JSON but not an
    object, which crashed both copies.
  - `claude_project_dir()` replaces seven separate derivations of the Claude project
    folder. Three of them hard-coded one machine's folder name.
- **`check_status_query_verification.py`** now uses `hook_runtime.read_payload` instead
  of its own bounded reader, the one `hook_runtime` was ported from (97 lines removed).
- **`check_public_pii.py`**: three identical list loaders are now one, and one
  repo-root lookup replaces two copies.
- **`md_table.py` (new)**: one copy of the markdown-table helpers that were duplicated
  across up to eleven writers (net 285 lines removed). Two things came to light:
  - No test checked where a new row lands, in any of the five copies of
    `table_insert_pos`. `test_md_table.py` now pins every branch.
  - `personal_todo_write` never got the 2026-07 fix that stops a "|" in a value from
    splitting a row. It now uses the shared `safe_cell`.
- **PII denylist**: an operations word added to `STOPWORDS` on 2026-10-06 moved to
  `INDUSTRY_WORDS`, the list for ordinary words the dictionary omits. `STOPWORDS` is
  for generic glue words.

## 2026-10-21: One writer for outreach-log statuses

**What prompted it.** A LinkedIn DM reply could not be marked `Replied`: `outreach_status.py
--set-status` required `--artifact`, which a plain message does not have, so the row was
edited by hand. Looking for the fix turned up three separate writers of the Status cell with
different matching rules, and only one of them checked its own write.

- **`outreach_status.py`**: `write_status` is now the only code that writes a Status cell.
  It picks the row and writes from the same read of the file, re-reads just before an atomic
  replace, and starts over from a fresh read if anything changed, so another writer's edit to
  a different row is kept rather than overwritten (3 attempts, then it refuses). Each write
  uses its own temp file. The old whole-file rollback is gone. Re-applying the current status
  is a no-op instead of a reported failure. Residual: a write landing in the instant between
  the last re-read and the replace; closing that needs cross-process locking, out of scope. Two ways to pick the row: by recipient
  and date with `--artifact` now optional, or `--latest` for the recipient's newest open
  (Drafted/Sent) row, where a same-date tie goes to the later row because the log is
  chronological.
- **`networking_write.py log --reply-received`** and **`remember_apply.py` `outreach_reply`**
  call `set_latest_open` instead of rewriting the row themselves. Both now use the shared
  name matcher, which refuses an ambiguous name rather than guessing.
- **`/follow-up` Step 1b** sets `Replied` / `No reply` with `--set-status --latest` instead
  of a hand edit.
- Regression tests: each caller must call `set_latest_open` and make no direct write call in
  its own body (the pre-change copies trip it), and no tool may write a status literal into
  a cell. Neither proves `write_status` is the only writer: a write moved into a helper, or a
  dynamic assignment, would pass. Round 3 (`output/analysis/102126-codex-round-3-final-on-the-outreach-log-stat.md`)
  confirmed the round-2 fixes and flagged only this overclaim, now reworded.
- **Reviewed by Codex** (`output/analysis/102126-codex-merge-of-three-outreach-log-status-cell.md`):
  7 findings, all fixed, including `Pending` dropped from the open set (it was never a
  recognized status), and `/remember` now reports an ambiguous name instead of "no open row".
  Round 2 (`output/analysis/102126-codex-round-2-fixes-for-the-7-findings-on-the.md`) found
  the first concurrency fix still lost a concurrent edit; fixed as above.
- Smaller behavior changes: `--artifact` is optional on `--set-status`; an empty or malformed
  log now gives `/remember` the "outreach row not updated (reason)" warning instead of
  "No outreach-log.md found".

## 2026-10-21: Two hook false positives fixed; guard reviews now need a stated bar

**What prompted it.** `check_sealed_read.py` blocked a Python program that only wrote a brief
naming the sealed directory as text, and `check_guard_edit_approval.py` blocked scripts that
read, hashed or ran a guard and wrote elsewhere (3 friction-ledger fires).

- **`check_sealed_read.py`** (de7b3a4): a Python program on stdin or in `-c` may name the
  sealed directory when its syntax tree proves the string only ends up as output. Built from
  positive lists (allowed imports and their attributes, builtins, `open()` as the only file
  call, paths that fold to literals). Residuals stated in the hook.
- **`check_guard_edit_approval.py`** (c914c43): a Python script naming a guard is judged by
  where its writes go; 15 replayed false positives cleared, none newly blocked. Not proof
  against a script written to evade it, consistent with the hook's own contract.
- **`codex_verify.py`** (bba22fa): refuses a review of guard infrastructure without `--bar`.
  `tools/HOOK_AUTHORING.md` Step 0b: set the bar, measure the real cases before building,
  allow-lists over deny-lists.

**Why the last item.** The two fixes took about fifteen hours of review and mutation rounds,
mostly because reviewers were asked to find any bypass with no stopping rule. Evidence for all
three: `output/analysis/sealed-read-patch-102026/`.

## 2026-10-06: Documentation brought back in line with the skills, two skill contradictions closed, one framework doc depersonalized

**What prompted it.** A single stale path (`coaching/coached-answers.md`, retired 2026-09-21) turned
up in four framework docs. Checking for others showed the drift was wider than paths: the user-facing
docs described several skills as they worked months ago. No tool or hook changed in this pass; it is
docs, three skill files, and two framework files.

**Stale references repointed.**
- `coaching/coached-answers.md` (single file) -> the `coaching/coached-answers/` directory, 20
  references across 10 files. Two framework docs named pitch sections that no longer exist; they now
  point at the "Current pitch" section of `recruiter-pitch.md`.
- `coaching/progress-recruiter/` and `coaching/progress-interview/` -> the single
  `coaching/progress/` directory that `/debrief` writes to, about 20 references including `CLAUDE.md`.
- One archived research file repointed to its archive location.

**Inventories corrected.**
- Skill count 38 -> 40 in `README.md`, `CLAUDE.md`, `docs/usage.md`. Five skills were missing from
  the README catalog and two from the usage table.
- 18 hooks wired in `.claude/settings.json` had no row in the README hook table; added, each from its
  own docstring and trigger. `check_plan_partner_critique.py` was documented as active and is not
  wired; its row now says so.
- Two scheduled jobs (`automation-health`, `detector-scan`) added to `docs/tools-reference.md`.

**Skill descriptions checked against all 40 `SKILL.md` files** (four parallel read-only reviewers,
each finding re-checked against the cited skill line before it was applied). About 100 doc lines
changed across `docs/usage.md`, `docs/methodology.md`, `docs/workflows.md`,
`docs/getting-started.md`, `docs/faq.md`, `docs/tools-reference.md` and `README.md`. The largest:
- `/apply` was documented as a CV + cover-letter bundle. It is a research-first campaign (dossier,
  hiring-manager contact, outreach brief, seeded CV), with a cover letter only on `--cover-letter`,
  and it writes "To Apply", not "Draft Generated".
- `/debrief` was documented as per-answer ratings feeding coached answers. It is candidate-first
  scoring on five dimensions with reconciliation, and it writes progress, hypotheses and the
  anti-pattern tracker. It does not write coached answers.
- `/cold-outreach`: brief first, stop for the spine, four-question gate, 200-300 words.
- `/research-company` and `/research-industry`: six agents, Exa primary with a web cross-check.
- `/scan-contacts`: Exa-based, no LinkedIn login. `/discover-companies`: Exa Agent API.
- `/generate-cv`: reverse-chronological, person-named file stem, PDF output, automatic deep review.
- Argument forms corrected for `/pipe`, `/todo`, `/networking`, `/draft-email`, `/follow-up`,
  `/wispr`, `/critique-plan`, `/verify`, `/learn`, `/cover-letter`.

**Two skill contradictions closed.**
- **`/outreach-batch` drafted before the spine.** `/cold-outreach` changed its default on 2026-10-01
  (Outreach Brief, then stop for the candidate's spine, then draft). `/outreach-batch` still went
  from research straight to drafting. It now writes a Brief per contact to the review queue, stops
  for the spine, and drafts only contacts whose spine has been stated. Its gate is the four-question
  form.
- **`/voice-export` disagreed with its own Step 7 gate in four places.** The mandatory
  eight-property gate was treated as authoritative: the prompt no longer ends with a `Say "Start"`
  line (property 1 fails it) and uses the first-words block plus the `Ready.` / `go` handshake; the
  output is two blocks, durable half and first-message half (property 6), not one; the size check is
  the ~6KB-per-paste ceiling (property 4), replacing a looser 8,000-word limit; and the full-sim
  length is 15-20 minutes everywhere (one line said ~25). `framework/voice-export.md` section 7
  updated to match.
- Smaller self-inconsistencies fixed in `/research-industry` (intro said five agents) and
  `/discover-companies` (heading still said Websets).

**`framework/application-workflow.md` depersonalized.** Verbatim application answers, application
dates, an employment detail the candidate does not volunteer, real titles used as an example, and
origin-incident specifics were replaced with generic statements of the same rules. The specifics
moved to a private memory file that the doc points to, so the standing-answer behavior is unchanged.

**Framework versus workflow made explicit.** `framework/analysis-method.md` named
`.claude/workflows/analysis-method.js` as its execution layer; that script does not exist. The doc
now has a table of what runs each part (the session, `tools/frame_write.py`,
`tools/check_frame_integrity.py`, and `plan-hardening.js` for the adversarial fork), and
`framework/multi-agent-workflows.md` maps each workflow script to its framework doc.
`framework/multi-model-architecture.md`, cited four times, also does not exist; those references
now point at the `/verify` skill and its scripts.

**Planned, not built (both queued as to-dos):** `analysis-method.js`, to be built from the logged ad
hoc runs, and `framework/multi-model-architecture.md`.

**Left open for a decision, deliberately not changed:**
- The profile guard. `CLAUDE.md` says never fall back to generic candidate context;
  `/research-company`, `/research-industry` and an edge case in `/generate-cv` say to proceed
  without a profile, and `docs/methodology.md` lists several skills as guarded that carry no guard.
- `/todo withdraw` is in the docs and the script but not in the skill file.
- `/personal-todo` and `/remember` disagree on where a personal action item goes.
- `/review-cv` prepends `output/` to its argument while `/generate-cv` suggests a path that already
  starts with it.

**What this pass does not establish.** Docs were compared to skill files, not to the scripts the
skills call. The dated "what was built" history in `docs/methodology.md` was left as history.

## 2026-09-14: CLAUDE.md trimmed to 1.1KB of headroom, and a reconciler so agent shortlists stop recommending closed companies

**`CLAUDE.md` was 26 bytes from its 40,960-byte always-loaded budget.** A documentation pass earlier
the same day had pushed it to 40,934, and the next addition of any substance would have breached it.
`/trim-context-file` moved the two sections that measured a **rule density of 0.00** out to
`docs/framework-index.md`: *Problem Solving & Communication Craft* (1,426 B) and *Resume Generation &
Interview Training* (567 B). Both are descriptions of what lives inside `framework/*.md`, consulted
when you need the method rather than the name, so neither belonged in the tier that must never
depend on recall.

Verified rather than asserted: the Step 0 gate reproduced all 40,934 source bytes across 13 blocks
before anything moved; both moved sections were re-checked against their manifest sha256 and are
byte-identical in the destination; byte accounting balances exactly (40,934 - 1,993 moved + 880
pointer = 39,821); and rule conservation was checked against the **union** of the trimmed source and
the destination, not the source alone -- all 68 baseline normative lines survive, and the 3 that left
`CLAUDE.md` are precisely the ones relocated. 239 tests pass.

**Net: 40,934 -> 39,821 bytes. Headroom 26 -> 1,139.** Four other sections were proposed and
declined, deliberately: *Data Files* is the skill's own example of a lookup table that encodes a rule
("Edit silently fails on rows >500 chars"), *Memory Hygiene* argues in its own text for residency
because archiving happens in any hygiene pass, and *Repository Structure* carries the THREE PHYSICAL
ROOTS warning that backs a Hard Rule about absence assertions.

**Separately: `tools/pipeline_reconcile.py`, built because a research agent recommended two
already-rejected companies.** An agent producing a target shortlist reasons from the public web and
cannot see `data/job-pipeline.md`, so a closed company looks identical to a fresh lead. It happened
twice: on 2026-09-08 the miss was caught only because the company sat in always-loaded Critical
Context, and on 2026-09-14 two companies that did **not** sit there were ranked #1 and #3 and reached
The user in a written summary. The tool takes a company list and reports which are already tracked and on
which rows (`active_pipeline` / `terminal_history_only` / `mixed_history` / `ambiguous_name` /
`not_found`), wired as a mandatory step into `/research-company` 4b and `/discover-companies` 3.

Three design decisions worth recording, each forced by evidence rather than taste:

- **It reports, it never suppresses.** A closed company stays visible under "previously closed --
  reconsider?". Suppression would trade this defect for a worse one: a company worth re-approaching
  would vanish with nothing for anyone to notice.
- **Only normalized-exact resolves automatically.** `normalize_name` already folds `Acme Co.` onto
  `Acme Co`, so the containment tier in the original plan bought nothing for the case that motivated
  it, while matching three genuinely distinct company pairs in live data. Containment and similarity
  now route to an `ambiguous` bucket for a human.
- **It does not reuse `career_scanner/dedup.py`**, despite the memory rule's own reopen_gate saying
  to. That module's `load_pipeline_entries` returns only `active_entries` -- the exact complement of
  the terminal rows this needs -- so reusing it would have returned zero matches and looked clean.

Mutation testing found what the green suite could not: **30 survivors of 109 on the first run**, with
34 tests passing throughout. Two failure-mode tests asserted only the exception *type*, so both
input guards could be deleted while a different branch raised the same exception; the ambiguous
rendering block had zero coverage; and two guards plus a `_candidates` self-match check were dead
code and were deleted rather than tested. Final: 86 killed, 0 unallowlisted survivors, 11 allowlisted
with written reasons, 0 isolation failures.

**`check_guard_edit_approval.py` blocked the original filename and was right.** `tools/check_*.py` is
this repo's PreToolUse hook namespace; a non-hook library there would have needed a
`NON_HOOK_CHECKERS` entry to explain a naming mistake. No override was requested -- the file was
renamed to `pipeline_reconcile.py`.

**Also corrected: an always-loaded claim in MEMORY.md that was false.** The 2026-09-07 caveat said
the hook registry is the UNION of three settings layers and that the global `~/.claude/settings.json`
"really does wire at least one (`check_public_pii.py`)." Measured by parsing each layer's `hooks`
block: the global file holds 22 hook commands, every one a `.js` or `.sh` under `~/.claude/hooks/`,
and **zero** referencing any `tools/check_*.py`. The two grep hits live under the `autoMode` key as
prose. The registry is the project `.claude/settings.json` alone. The caveat was written from a grep
count that could not tell a hook from a sentence -- the same error it existed to prevent. Counts
refreshed 41/33/8 -> 41/32/9, all 9 unwired declared, zero stale entries.

## 2026-09-07: five tested gates that guarded nothing, and a suite that could not see itself

The wiring backlog closed, and the process of closing it produced a sharper finding than the
wiring did.

**Five `tools/check_*.py` were built, tested, and wired to nothing (`6bde792`).** Each declared
itself a PreToolUse hook in its own docstring and carried a passing suite. A gate wired to nothing
is worse than an absent one, because the rule it enforces reads as promoted while nothing runs.
A role-title guard and `check_workflow_scriptpath` are now wired;
`check_plan_partner_critique` is declared CLI-only in `tools/hook-unwired-allow.json`, because it
cannot exit 2 and duplicates coverage `cross_model_gate.py:60-62` already enforces at push. Ground
truth now: 41 gates on disk, 33 wired, 8 unwired and all 8 declared with written reasons.

**Restraint was measured by replaying real history, not by guessing.** 12,990 historical tool
calls extracted from 101 transcripts, fed through each gate as hook payloads.
The role-title guard would have blocked **1 of 12,990** (0.008%), a true positive -- a
stale title in a prep doc. `check_workflow_scriptpath` would have blocked **21 of 37** Workflow
calls, every one a true positive: 20 launches by `name` (which silently runs a cached snapshot
rather than the file on disk) plus one `scriptPath` into a snapshot directory. A high rate on a
tiny denominator, correct every time.

**And that measurement was the wrong one to ship on.** Wiring a blocking gate needs two
independent things: that it does not fire on legitimate work, and that its own verdict logic is
not decorative. Both gates went in on the first alone. The precondition requiring the second was
written in a comment inside `tests/scripts/test_no_silent_failures.py` and went unread until after
the action it governed. Mutation then came back 47/0 and 54/1, so nothing broke and the sequence
was still wrong. **A precondition living in a code comment is not enforcement** -- the same
conversion law this project applies to rules, now applied to preconditions and written into
`CLAUDE.md` and `tools/HOOK_AUTHORING.md`.

**The 2026-08-25 survivor counts those gates carried were artifacts.** "56 survivors across five"
predated `8efb8d3`. Remeasured: `check_workflow_scriptpath` 47/0, the role-title guard
54/1, `check_pipeline_exit_status` 44/0, `check_scanner_examined_something` 61/0 with 4
allowlisted, `check_banned_phrase` 74/5. The scanner result answers the original worry directly --
18 survivors with 9 inside `_verdict` became 4 with one, and that one is a redundant fast-path the
loop below it already enforces.

**The absence-assertion rule got a surface that fires before the claim (`9dc0d22`).** You cannot
hook an assertion; there is no gate on assistant text. But both recorded instances of the failure
happened while answering the same shape of question -- a status or readiness query -- and that
arrives as user input, which IS hookable. `check_status_query_verification.py` is the repo's first
`UserPromptSubmit` hook, built from a spec that had sat unbuilt since 2026-07-31. It always exits
0: on that event stdout is the injection channel, so exit 0 delivers, the opposite of PreToolUse
where an exit-0 warning reaches nobody.

**Its first suite was 49 green tests and 46% decorative.** Mutation measured **12 survivors of
26**. Seven were real gaps, closed with tests rather than allowlist entries. The sharpest is a
failure mode not previously named here: the long-prompt test used prose that matched no trigger,
so the real function and a mutant with the length ceiling REMOVED both returned False, for
different reasons. **The test was structurally incapable of observing the guard it targeted**, and
no assertion could fix it -- only a different input. A second instance surfaced the same night in
`check_banned_phrase`, where a clean-path guard is unreachable with the live fixture because
`scope_covers()` returns True for every "all"-scoped row (`4afccbb`). Captured as
`feedback_a_test_whose_input_fails_twice_cannot_see_its_target`. Distinct from a weak assertion
(`assert not x` where the mutant returns `None`), which IS fixed by tightening to `is False` --
the two look identical and take opposite fixes.

**Three gates were measurable only by accident of what else happened to be green.**
`mutation_check.map_tests` selects any test that MENTIONS a module, so one red test returns
`baseline_red` for tools that do not import it. `check_banned_phrase` was unmeasurable until an
unrelated live-data test in `test_mutation_report.py` -- mapped to it by a single fixture line
using its path as sample data -- went green. `check_public_pii` was in the same state.
`inbox_lock.py` still is. Parked at Medium with three options and a REOPEN gate; note the naive
fix is explicitly wrong, since `code_text()` was made generous on purpose after an earlier pass
selected 15 files instead of 6.

**Numbers not to cite.** The corpus-wide "34% of decisions unprotected" in `MEMORY.md` and the
29.2% recomputed over verdict-bearing rows come from a baseline in churn. Neither is safe until a
fresh sweep lands.

**Also:** the `xfail(strict=True)` ratchet on the unwired-gate assertion is removed, so it is a
live guard -- write a new gate, leave it unwired without a reason, and the suite fails. Three
sessions worked this repo concurrently; the coordination that worked was explicit exchanges of
which files each held, not tooling. Attribution failed three times between agents because `%an`
reads identically on every commit; the `Claude-Session` trailer is the field that varies.

## 2026-09-06: three measurements that reported success while losing information

A crash post-mortem that turned into four fixes, all of the same family: something reporting a
clean result while quietly destroying or fabricating the thing it measured.

**The machine went down on 2026-09-05 and left a tool AST-unparsed for 34 hours.** The overnight
sweep died mid-target at 07:27:53; `tools/todo_write.py` sat in the working tree with its shebang
gone, every comment stripped and every string re-quoted, 620 deletions against HEAD. No panic file,
no clean shutdown record, on AC at 100%. The stranded backup lives at
`~/Library/Caches/claude-mutation-backups/` under a URL-encoded name, so a repo-scoped
`find . -name "*.mutation_backup"` returns nothing and reads as all-clear -- a false absence this
session produced twice before using `conftest_guard.stranded_backups()`, which is the only correct
resolver. Restoring the file unblocked a test suite that had been refusing to collect since Friday.

**The corruption ratchet was killing every mutant of its own target (`8efb8d3`).**
`test_no_silent_failures.py` fails when a tracked `tools/*.py` loses the shebang it has in HEAD --
the ast.unparse signature of a crashed mutation run. But mutating a file IS that transformation, so
while `mutation_check` mutated tool X and ran X's mapped tests, the ratchet fired on X itself and
every mutant scored KILLED regardless of what it changed. Measured across 99 tools in
`baseline.jsonl`: the 5 whose mapped tests include that file reported **0 survivors of 180
mutants**, against **34.1%** for the other 94 -- roughly 1-in-13,000 by chance. `run_tests` now
exports `MUTATION_CHECK_TARGET` and the ratchet drops that one path, never the whole check, because
BYSTANDER corruption is what it exists for and that happens during a run. Passed only from the
mutation loop, never the baseline, so real corruption still returns `baseline_red`. Verified by
outcome: `proof_domains.py` went `0 of 27` to `killed=21 survived=6`, all six survivors in `main()`
argument handling. **17 tools totalling 1419 mutants still carry artifact numbers and need
remeasuring; the corpus-wide 34.1% is wrong until they do.**

**A hung mutant's grandchildren outlived the timeout forever (`9433149`, extended in `2be7b47`).**
`subprocess.run(timeout=)` SIGKILLs only the direct child -- pytest -- and the tools pytest
exercises spawn their own processes. Those reparent to launchd and run until reboot. Observed:
`check_prep_doc.py` spawned four seconds into a run, still at 98.8% CPU **36 minutes later, after
the sweep had exited**. Two such orphans were killed by hand this session. Both call sites now spawn
with `start_new_session=True` and SIGKILL the whole process group on timeout. This is the
best-supported mechanism for the 2026-09-05 wedge: orphans accumulating across a nine-hour
unattended run, each holding a core.

**Nothing stopped two mutation runs from owning the same tree (`2be7b47`).** It fired three times in
one evening across four concurrent Claude sessions: one spurious `baseline_red` banked against an
unrelated tool, and two suite refusals that read like corruption. `acquire_run_lock()` takes a
per-repo exclusive flock -- not one global lock, since two checkouts are independent trees.
`mutation_sweep` takes it before quiescing launchd, so a second sweep that bails cannot restore jobs
the first still needs down, and sets `MUTATION_SWEEP_ACTIVE` so its own children pass through
instead of deadlocking against their parent. flock rather than a pidfile deliberately: the OS
releases it on SIGKILL or power loss, where a pidfile would have survived Friday's crash and blocked
every later sweep until deleted by hand. Two defects the suite caught while building it are kept as
comments where they bit -- flock is per open-file-description so the lock was not re-entrant and
refused 28 sweep tests, and the reaping helper hardcoded the wrong `cwd` so fixture tests silently
ran the engine in the real tree.

**The findings ledger writer erased audit rows it reported success for (`e998825`).** Found by
adversarial cross-model verification, run to satisfy the pre-push gate. `set_disposition` rewrote
the whole append-only ledger from an unlocked snapshot: two dispositions read version V, each
changed a different finding, and the second replacement restored its stale copy of the first, both
printing success. A `cross_model_gate.append_row()` landing between the read and the replace was
absent from the snapshot and deleted by it. It also used a shared temp path, so overlapping writers
could have one install the other's bytes and print its own in-memory result. The tool built to drain
the findings queue could destroy the findings queue, and with several sessions live the race was
real rather than theoretical. Fixed by reusing `inbox_lock.atomic_update`, whose docstring already
describes this exact defect for `data/inbox.md`; `append_row` takes the same lock, because locking
only the rewriter still loses the append. `set_disposition` also now requires exactly one id match
instead of taking the first.

**Also this session, not code.** 47 stale `To Evaluate` pipeline rows closed with six per-row reason
categories (`To Evaluate` 49 -> 2); 5 linked todos withdrawn; `todo_write.py sync` measured at ~36
false positives out of 41 candidates and correctly left as preview-only. Four memory rules written
and three existing ones tripped their promotion gates. Parked work is specced in
`output/090626-post-sweep-execution-spec.md`, which opens with a GATE 0 checklist.

**Other sessions committed the same night** -- `12c592f`, `ad481a6`, `6bde792`, `1d7e80c` -- including
a test for the durability half of `e998825`. Those are described by their own authors; they are named
here so this entry is not mistaken for the whole day.

## 2026-09-03: a null read as a zero, an unwired gate, and a hold-back reversed

Three changes, and the first one is the one that reached the user as a false statement.

**`mutation_report.py` reported unmeasured tools as tools whose tests kill nothing.** The morning
brief told the user that `check_public_pii.py`, the gate standing between this public repo and real
names, had no effective tests. It had killed 271 of 271 the previous day. The line was
`dead = [r for r in ok if r["mutants"] and not (r.get("killed") or 0)]`: the `ok` partition
excluded only statuses starting with `UNAUDITED`, so a `status: "error"` row with `killed: null`
was admitted, and `or 0` read a null verdict as a zero score. Twenty-three tools landed in that
section; exactly one belonged there. The same coercion in the aggregate sums put unmeasured
mutants in the denominator with no kills in the numerator, which is why the report's own survival
rate (31.0%) disagreed with `mutation_trend`'s (37.34%) on the identical file. `ok` now requires a
real verdict, `dead` tests `killed == 0`, and an UNMEASURED section names the tools and says that
`baseline_red` means the tool's own tests were already failing, not that the tool is untested. The
coverage line no longer prints "All auditable tools were measured" while 23 had no verdict; that
sentence is what licensed arming the next sweep on a broken run. Verified against the real errored
baseline: 24 claimed dead tools became 1. Mutation: 86 of 86 killed. Two survivors on the first
pass were both in the new code and uncovered by the new tests; they were killed with tests, not
allowlisted.

**Why it was undiagnosable: `mutation_sweep.py` recorded that a tool errored and discarded why.**
`mutation_check` returns a structured error with a `code` (`baseline_red`, `no_tests`,
`self_mutation_refused`), a message, and the mapped tests. The sweep kept only `status`, so 23
errors sat unexplained. It now records all three plus a stderr tail on any non-ok status. Root
cause of the errors themselves is split: 2 tools (`attention.py`, `handoff_state.py`) failed
because `test_handoff_state_block.py` was red from state drift, reproduced directly and fixed by
regenerating the block; 20 failed because `test_no_silent_failures.py` was red during the sweep,
established by a perfect correlation (every tool mapping that test errored, zero counterexamples,
all 95 that do not map it succeeded) but with the specific assertion NOT identified, because it is
green now. Two hypotheses were tested and rejected: `job_quiesce` uses `launchctl bootout` rather
than editing plists, and the mutation backup store lives outside the tree it serves. Rather than
guess a third time, the instrumentation above will record the reason on the next run.
`tools/sweep.py` errored on both days and is a separate, uninvestigated cause.

**`check_banned_phrase.py` was written, tested, and never wired.** It had judged nothing since its
own build. It is now generalized from one hardcoded phrase to a table
(`tools/mannered-phrases.txt`) and wired into the `Write|Edit|MultiEdit` block, deliberately not
the block containing `NotebookEdit`, for which `new_content()` returns no content and the
registration would have been decorative. The table carries a per-row `scope`: the load/bearing row
is `all` and keeps its original reach, while the mannered-prose rows are `authored` and stand down
on verbatim trees, the user's dated reflections, the interaction logs, and his own identity files.
`coaching/progress/`, `data/people/` and `_`-prefixed reflections are gated, because they hold
Claude-authored synthesis and exempting those trees would let the prose land there and be copied
into a gated artifact later. A cross-model review marked six of eight claims in the build plan
wrong and produced that scope split. **It is an enumerated-phrase gate, not a mannered-prose
detector**, and the block message says so: a clean exit means no listed phrase was found, never
that the prose is good. Chat output and Bash-written content remain ungated. Mutation: 79 of 79.

**Trim: `CLAUDE.md` 41,592 to 39,926 bytes**, against a 40,960 limit it had reached with one byte
to spare. `Three Identity Docs`, `Workbook Outputs Update Existing Docs` and `Projects` moved
verbatim to `docs/data-file-conventions.md`, joining the sibling subsection moved there on
2026-08-14. **This reverses a deliberate hold-back.** The 2026-08-14 entry below records
`Three Identity Docs` as held back for "boundary rules whose violation is silent." The user was shown
that entry and the arithmetic (restoring it alone puts the file back over the limit at 41,011) and
chose to keep it moved; the pointer names all three identity files as its trigger. `Write-Only
Files` and `Resume Bullets vs Spoken STAR` stayed resident, the latter because it is phrased as a
prohibition. Byte-identical against the Step 0 blocks; rule conservation 0 of 67 missing against
the union. The first conservation check reported a spurious HARD ABORT naming untouched sections
because rule identity was keyed on line number and the trim shifted every line below; it was
re-keyed on rule text rather than relaxed.

## 2026-09-03: a rule that fired correctly and missed anyway, and a screen out of its population

Two guard failures surfaced from ordinary use rather than from a sweep, and both are scope defects
rather than logic defects. The rules were correct. What they were pointed at was wrong.

**A correct rule, correctly followed, missed the thing it exists to catch.** `/ss` was asked to
assess a document captured across five screenshots. `ls -t` sorts by time and the parse rule
defaults to N=1, so one capture was read and a complete-looking assessment came out of it, with a
recommendation and a confidence tag, and the shape of the subject backwards. The other four
captures held the title, the pay band, the responsibilities and the reporting line. A rule for
exactly this already existed from 2026-07-15 and did not fire: it was scoped to
person-conversations inside the Step 2.7 gate, and this content was a job posting, so Step 2.7
routed it away before the check was reachable. **The rule had generalized to the content type of
its origin incident rather than to the mechanism.** Promoted to `~/.claude/skills/ss/SKILL.md`
**Step 1.4**: the trigger is now timestamp clustering (2 or more captures within ~2 minutes of the
pinned target are one document), it is content-type-independent by construction, and it runs before
the source-read and before the classification, because by Step 2.7 the classification has already
been made on partial evidence. Recorded as `promoted: partial`, not `yes`. Step 1.4 is prose
requiring in-moment judgment, which the conversion law in CLAUDE.md prices at zero; the exit1 is to
extend `ss_check_seen.py`, already invoked on the pinned paths at Step 1.5, to return cluster
membership and a count so the target set is computed rather than judged. Not built. A 3rd fire is
the trigger and is the proof the prose did not convert.

**The general claim: partial input produces confident output, not visibly incomplete output.**
Plausibility survives missing input, so this class cannot be caught by inspecting the output. The
guard has to sit on input completeness, which is why the check moved upstream of every read.

**A screening rule inherits the population it was calibrated on, and fails silently because it
still returns a verdict.** The title-shape screen was derived from a larger company with
real accounts and a real support function, where the distinction it tests was a live fact about the
job. Pointed at a 10-person company whose posting promised renewals and a full book of accounts, it
returned a clean negative. At 10 people, with the accounts the posting itself says the founding team
still runs personally, nobody has a book of accounts and there is nothing to renew: the posting was
describing the company the founders intend to become. The screen had gone out of population and had
no way to say so. `feedback_jd_promises_are_not_filter_evidence` was extended from the PASS
direction it was written for to **both** directions, with the new condition that below roughly 15
employees a posting's role-shape language is presumed aspirational and converts into a question for
a human rather than a verdict. An earlier company of comparable size, closed under the same
title, is now a candidate mis-screen and is flagged for re-reading before it is cited as precedent
again. The exit1 is named and deliberately not built, because it intersects fit-layer work in
progress: make the source a field the schema demands, so `pipe_write.py --fit-verdict` requires a
companion `--fit-source` and a verdict sourced from a posting cannot be written as `fit` or
`not-fit` at all.

**`promoted: partial` has a required shape and two of these files were written wrong.**
`promotion_schema.py` rejected `partial` without `promoted_date`, then again without `exit_path`.
Also worth recording as a writer-side error: a partial state written as
`promoted: "yes -- ... PARTIAL: ..."` reads as fully promoted to `scan_promotion_candidates.py` and
the rule vanishes from the detector. The schema already has a `partial -- <what is missing>` token
for this and the wrong one was used first. Repo-wide promotion-schema violations went 41 to 38.

**Docs.** `/ss` was absent from the Skills Reference table in `docs/usage.md` while `/wispr`, its
sibling capture skill, was listed. Added.

## 2026-09-02: coverage that existed and never ran, and a rate that measured something else

The re-sweep put a valid number on the corpus for the first time since the bytecode fix:
**10,794 mutants, 3,657 survived, 33.88% of all decisions unprotected.** Reading it surfaced two
failure modes that are worse than a bad survival rate, because both look like coverage in every
count that matters.

**A survival rate is only evidence when the tool has its own suite.** `map_tests` selects covering
tests by filename *and by import reference*, so a tool with no `tests/scripts/test_<stem>.py` still
gets a number — computed from tests written for something else. That produced `check_email_via_skill`
at 23/23 and `open_draft` at 113/113, both of which read as "tests that catch nothing" when the truth
was "no tests at all"; 13 of 106 scored tools were in that state. `mutation_sweep` now records an
`own` field on every row, and a new gate fails if a hook wired in `settings.json` has no suite named
for it. The sweep structurally could not see this: a tool mapping to zero test files is skipped by
`build_targets`, so those hooks were absent from the baseline rather than failing in it.

**Coverage can exist and never run.** `tools/test_schema_guard.py` was 148 lines of real regression
coverage for the 2026-06-08 column-drift incident, sitting in `tools/` — which the suite does not
collect and `map_tests` does not glob. It stopped running in June and nothing noticed. A repo scan
found **129 test functions** across `tools/` and `tools/career_scanner/` that had never executed; all
are now ported into `tests/scripts/` and a second gate blocks the next one. It catches two shapes,
and the second is why `git mv` is not always the fix: a pytest file nothing collects, and a
`test_*.py` that is really an assert script with its own PASS/FAIL counters, which pytest reports
`no tests ran` on. (The first count of that scan said 38 — it anchored `def test_` at column 0 and
missed every class-based test.)

**Four guards went from unmeasured to measured.** `schema_guard` 18/26 → 0 (`ok`),
`check_email_via_skill` 23/23 → 0 (`ok`), `scan_promotion_candidates` 47/125 → 16,
`scan_transcript_failures` 135/177 → 46. Suite 3,539 → 3,684 passing. Writing them found three
vacuous assertions in the new tests themselves — predicates over lists that contain nothing bad, so
inverting them stayed green — each fixed by asserting the real predicate against synthetic input.
The orphan gate's own vacuity guard had to be rebuilt twice: `len(found) >= 5` stopped meaning
anything once the debt was paid, and its replacement `len(found) == 0 or all(...)` was vacuous in
exactly the way that file exists to catch.

**The PII harvester was harvesting half a line, and the fix immediately over-fired.**
`gen_pii_denylist.parse_networking_names` kept only `group(1)` of a `### Name — Company`
header and **discarded the company half by design**, so 179 companies named that way reached
no tier; a leading `[ARCHIVED]` tag was also captured as part of the name, so the person's
name reached none either. Both fixed, with harvested header companies routed to the
**WARN tier, never BLOCK** — they are parsed from prose-shaped headers, and a false BLOCK on
an always-on PreToolUse hook stops real work.

It stopped real work within minutes. `data/networking.md` turns out to contain a demo
interaction logged against the repo's own **fictional cast**, and the harvester cannot tell a
demo row from a real contact because both are `### Name — Company`. Fixing the status-prefix
bug promoted a fictional surname to BLOCK and the hook blocked three legitimate public files
— including `examples/README.md`, the file that *defines* that persona as fictional. The cast
is now excluded by declared name (not by a heuristic guessing which rows are demos), and the
append-forever retired-tokens list had to be purged by hand, because a token that lands once
persists through every later rebuild.

**A correction to an earlier claim in this session.** That demo row was first reported as a
confirmed real contact and employer leaking into a tracked public file. It was not; it was
cast data. Three fictional-cast name collisions were renamed anyway, and one genuinely
real-entity reference — a transcript filename carrying a company and a person, in
`filler_baseline.py` and already on `origin/main` — was scrubbed. `UNRELIABLE` there is now
keyed by a date-time prefix instead of a filename, matched by `startswith`.

**New guard: `tests/scripts/test_mutation_allow_analysis.py`.** A surviving mutant already
needed a written reason; "non-empty" is a low bar, and an allowlist that accepts assertions
is how a corpus decays back into "green means done". An entry now needs substance, a named
verdict class (equivalent / dead branch / unreachable by construction / non-portable / CLI
plumbing / whitespace-only), and a traced mechanism. Profiling the existing 87 first mattered:
the first rule failed 32 of them, several using vocabulary the rule had not listed. Seven were
genuinely thin and were upgraded rather than the rule widened to admit them — including a
57-character cross-reference, which is precisely the shape that lets an unverified entry ride
in behind a verified one.

**New: `tools/mutation_trend.py`** (`record` / `show`) — the longitudinal series each sweep used to
overwrite. Append-only, refuses an unchanged baseline so a second `record` cannot invent a flat data
point, and excludes no-verdict tools from the denominator rather than counting them clean.

---

## 2026-09-01: the mutation instrument was optimistic, and the PII gate matched half a phrase

Four independent defects, three of them found by something failing rather than by review.

**`mutation_check.py` recorded surviving mutants as KILLED.** It rewrites its target dozens of times per
second and spawned pytest without `PYTHONDONTWRITEBYTECODE`; CPython invalidates a cached `.pyc` by
`(mtime, size)`, coarse enough that a later mutant could run as an earlier one's bytecode. The direction is
what matters: false *kills* mean survivors are **under-reported**, so a baseline reads cleaner than the
corpus is and a tool that looks hardened may not be. **Every "mutation-clean" claim made before 2026-08-31
is unverified.** `mutation_report.py` now prints a staleness banner above the numbers for any pre-fix
baseline, and it disappears on its own once a post-fix baseline exists. Second defect in the same file:
`map_tests` selected covering tests by bare substring over raw source, which chose 15 files instead of 6
for `todo_write.py`, blew the 5h cap, and left that tool unmeasured entirely. Selection is now AST-derived.

**launchd fired into the tree the sweep was mutating, ~80 times a night.** `conftest.py` refuses to run
while a mutation is in flight, which covers pytest and nothing else. `gmail-fetch` (every 900s),
`granola-auto-debrief` (every 3h) and `detector-scan` all shell into the same `tools/*.py`; `gmail_fetch.py`
carries 377 mutants, so during its own measurement window a fetch job would run mutated mail code against
real Gmail. New `tools/job_quiesce.py` unloads the jobs for the run and restores exactly what was up. The
guard could not live inside the scheduled tools — mutating a guard's own `if` is what the sweep does. The
sweep also moved 16:00 to 18:00, because an unattended run that makes the tree unsafe belongs after the
workday.

**The PII denylist matched phrases literally, so half a phrase walked through.** A multi-token company was
emitted only as the whole phrase plus its slug; 171 of 470 entries were multi-token. Separately, the list
was rebuilt from *current* `data/` every run, so a company that left `scan-targets.yaml` lost its coverage
while its name stayed in files written while it was a target. Both closed: distinctive components now
reach BLOCK and ordinary-English ones the WARN tier, and tokens accumulate in a gitignored retired file
merged into every rebuild. The first tightening produced **7 false positives across 522 public files** —
the system dictionary has no plurals, so ordinary plurals read as brand tokens; a general fix for the
compound cases was written and rejected the same hour because it also dissolved a legitimate brand name
into two ordinary words. Final: 565 tokens, **zero** false positives, and the sentence that leaked now
blocks.

**Nine real leaks were live in public skill files, with the deterministic scanner reporting clean.** A
date-plus-outcome fingerprint, a verbatim sentence from a sent email, two industry verticals, a private
company note copied into a test fixture, and two real companies published with their rank in the target
list. None contained a denylisted token — the same 523-file scan returned zero BLOCK hits in the same
minute. All scrubbed. **A green deterministic sweep is not evidence about this class**; only the semantic
pass or a human reading the line is.

Also: `act_apply.py` interpolated a literal `" | "` into a Notes cell, making every source-tagged pipeline
row 11 fields wide and shifting the URL column into Notes — new `check_table_integrity.py` hook catches the
shape. `frame_write.py` gained canonical-location enforcement (three frame conventions were live at once,
and nothing globs for frames, so a misplaced one was simply lost) and a fix for an uncaught
`FileNotFoundError` on its own first `init`. A stale unmerged branch was deleted from the public remote.

Suite **3222 to 3269**. Commits `f10e644`, `2ae4af9`, `b22e76b`, `9bdfd45`, `98fbcfa`, `e44d2a8`,
`295dce0`, `3b41d0f`, `3ad7bfa`, `0a3381d`, `43af02e`.

## 2026-08-21: plan-hardening v2 — bounded probes and per-defect retest replace the adversarial panel

`.claude/workflows/plan-hardening.js` was rewritten against `framework/plan-hardening-v2-spec.md`.
Suite **2114 to 2155** (33 tests in `test_plan_hardening_invariants.py` + 8 in
`test_workflow_arg_contracts.py`, both up from 0). Committed `fc8b449`, with audit corrections in
`689dfdd` and the arg-contract guard in the commit below.

**Why the old design had to go, measured not argued.** Two instrumented v1 runs on the same plan:
88 agents / 5.24M tokens / 5 rounds and 46 agents / 2.94M tokens / 2 rounds. **Neither converged.**
Hole counts across run 1's five rounds were 82 / 84 / 78 / 75 / 76, with ~26 *new* blocking holes
every round. The delta gate could never fire because **"attack this plan" is an unbounded question**
— fresh critics re-derive it indefinitely. Three compounding defects: the revise step mutated the
plan between rounds so late critics attacked the panel's own output; premise findings were reported
as peers of execution findings and got buried (run 1's deepest finding arrived as one of 82 and had
to be hand-extracted); and the final reviser received a **3-character payload** and reconstructed
the plan from critics' paraphrases, which it disclosed only in its own header.

**What v2 does differently.** Every stage asks a question with a decidable answer:

```
S0 goal extraction (2 agents, one BLIND to the plan) → S1 premise gate — HARD STOP if open
→ S2 typed target generation → S3 scoped probes (1/target + 1 unscoped)
→ S4a one agent per hole decides it → S4b one reviser applies the edits
→ S5 per-hole retest → S6 repo-grounded validation → persisted register
```

**The value, on the same plan:**

| | v1 rounds | v2 bounded |
|---|---|---|
| Agents / tokens | 88 / 5.24M | 81 / 2.88M |
| Converged | **No** | **Yes**, one pass |
| Output | 82 holes, hand-extraction required | 25 holes, each with a verdict |
| Real fix vs. claimed fix | **indistinguishable** | **14 of 25 "fixed" holes still fired** |
| Premise defects | buried among 82 peers | gated upstream; 3 surfaced at S1 |
| Payload integrity | rebuilt a plan from 3 chars | asserted; run aborts instead |

**The per-defect retest is where the value concentrates.** A fix is not verified until it is checked
against the specific defect it claims to remove. v1 threw the revised plan at a fresh panel, which
cannot tell a real fix from a topic that got mentioned. On the first v2 run, 25 holes were all
dispositioned `fixed` and **14 did not close** — that gap is invisible under v1 by construction. It
is the plan-level analogue of CLAUDE.md's rule that a green test is not evidence.

**Six guards abort the run rather than warn**: payload floor, structurally-asserted blindness on the
plan-blind goal agent, execution stages unreachable while `premise_status: open`, ID coverage, a
written reason on every `accepted` finding, and bounded mutation (6a retention + 6b accretion).
Against spec §9 that is **four of six as specified** — §9.4's cross-pass half is unbuilt and §9.6 as
written was replaced rather than implemented. Each implemented guard is broken on
purpose by a test; the driver executes the real workflow source under a stubbed DSL rather than
regex-matching it, because a suite that only ran the happy path would prove nothing about a guard.

**Three defects found by RUNNING it, none of which reasoning had surfaced:**

1. **The fix stage could not scale.** One agent asked to disposition 25 holes and rewrite the plan
   returned dispositions for E1-E8 and stopped. INVARIANT 4 aborted the run — correct behavior, and
   v1 would have dropped 17 holes silently — but the stage could not complete on any plan yielding
   more than ~8 holes. Split into S4a (one agent per hole) + S4b (a reviser that applies edits and
   reviews nothing), so ID coverage is **structural** rather than checked after the fact.
2. **`registerPath` and `outPath` were advertised fiction.** Both sat in the workflow's argument
   contract and were never read by the code. This is the "written down and followed" defect one
   layer out, in an *interface*: the contract documented behavior that did not exist. The DSL has
   no filesystem access, so persistence now runs through an agent with Write tools, mirroring how
   `planPath` is already read.
3. **INVARIANT 6 conflated two different failures.** A flat 1.15x growth cap aborted a **faithful**
   edit — 2.30x growth but 83% verbatim line retention and identical section headers. Split into
   **6a reconstruction** (retention floor, independent of hole count) and **6b accretion** (budget =
   original x 1.15 + fixes x 800, with a hard 3x ceiling). The ceiling was necessary: without it a
   short plan with 25 fixes permitted **12.66x**, so the first version of the fix passed its own
   test for the wrong reason.

**The lesson from (3), which generalizes:** the tempting move when a guard fires is to raise the
threshold until the run passes. Measuring what it actually caught — retention, header diff — is what
separated a false positive from a real catch. A test now protects the **calibration itself**:
zeroing the per-fix allowance reinstates the false positive and fails the suite.

**Mutation-tested by hand, and the caveat matters.** `tools/mutation_check.py` is a **Python AST**
mutator and cannot parse JavaScript, so this repo's mutation instrument has never run against this
file and there is no `tools/mutation-allow.json` entry for it. Each new guard was instead broken on
purpose in the source and the suite re-run. Every mutant died except one: `all_writes_returned: true`
meant nothing detected a failed write being reported as success — the payload-loss shape one layer
out. A test was added and the mutant now dies. Suite passes in isolation and in full (**2147**).

**Efficiency: bounded retry, capped at one attempt.** Two runs (999k and 1.6M tokens) were discarded
whole because a single agent produced one bad output. A flaky hole agent is now retried once, and a
reviser that breaks the budget gets one retry with the specific numbers quoted back. The cap is part
of the guarantee, not a tuning knob — an unbounded revise-recheck loop is precisely how v1 died.

**What did NOT get built, named rather than glossed.** Spec §9.4's *cross-pass* half. Hole IDs are
stable within a pass, but no prior register is read back, so an ID from pass *n* is not guaranteed to
denote the same hole in pass *n+1*. Single-pass runs are sound; **a second pass is not yet
trustworthy**, and with 14 holes still open that is blocking rather than hypothetical. The spec's
status header says `BUILT, with one named gap` for exactly this reason.

**Deliberately NOT done: batching the retest.** It would cut ~25 agents to ~8 and reintroduce the
truncation failure in (1). Saving tokens by reinstating a known failure mode is a cheaper way to be
wrong, not an efficiency.

**Tooling gotcha, cost 40 minutes.** `Workflow({name: "..."})` resolves a **stale script snapshot**
rather than the file on disk, and announces nothing. A run launched at 09:43 executed the v1
workflow while v2 had been on disk since 09:41. **Always launch with `scriptPath`** and verify the
persisted script's header first. Docs updated accordingly in `framework/analysis-method.md` and
`framework/multi-agent-workflows.md`.

**A guard against the defect class this entry keeps describing.** Three separate arg-contract
defects landed in one day — `registerPath`/`outPath` advertised but never read; `targets` read but
silently dropped from the contract, and it bypasses a whole stage; `extract-verify.js` advertising a
`date` it never reads. A fourth was adjacent: `research-audit.js` read `cfg.date` with no default and
no guard, so omitting it wrote `undefined-best-practices-audit.md` — a silent success with a corrupt
filename. `tests/scripts/test_workflow_arg_contracts.py` now enforces the contract in **both**
directions across every `.claude/workflows/*.js`: every advertised arg must be read, and every read
arg must be advertised. Exemptions require a written reason, same contract as `mutation-allow.json`.
Four mutants, all killed — including one that was **equivalent on the first attempt** (relocating the
guard "after" the filename actually left it before) and had to be re-cut to mean anything.

**Docs swept in the same pass** (per the back-propagation rule — a new design enforced forward while
old descriptions still describe the dead one is how a rule sits "captured" while artifacts rot):
`framework/multi-agent-workflows.md` (pattern #3 marked superseded, new #3b with the stage graph and
the comparison table), `docs/tools-reference.md`, `framework/review-findings-protocol.md` (its
"persists nothing" blocker is now half-closed), `framework/analysis-method.md` (invocation contract:
`rounds`/`lenses` removed, they no longer exist), `framework/smb-decision-analysis.md`. Historical
CHANGELOG entries were left as written — they record what was true at the time. **One exception,
found by audit and disclosed here:** commit 33bd0da also carried a pre-existing uncommitted
working-tree edit to an older entry, redacting a real Gmail label ID to `--job-search-label`. A
correct redaction in a public file, not authored as part of this work, swept in by staging the whole
file.

## 2026-08-19: three verification tools that could not describe their own scope

Suite **2034 to 2053**. Follow-on from the `gmail_fetch --search ""` fix earlier the same day.

**An audit of the whole class.** An AST scan over all 130 `tools/*.py` (72 declare argparse) found
**79 (file, flag) pairs across 31 files** where a string flag with `default=None` is later
truthiness-tested, so "supplied but empty" is indistinguishable from "never supplied." **69 are
harmless parameters.** Ten were flagged, three verified live, and all three sit in verification
instruments whose failure mode is a false clean bill of health:
`blind_canary.py --control ""` returned `ok / clean:true` with the `control` key **absent
entirely** while a WRONG token correctly refuses; `audit_rule_violations.py --ext ""` turned 588
violations into `count:0 status:ok`; `friction_log.py list --surface ""` returned 257 rows where
the scoped query returns 1.

**Fixed by making the reports self-describing, not by rejecting input.** Scope now travels with
the conclusion: `control.checked` / `proves_agent_read_input`; `files_scanned` / `exts_applied` /
`exts_defaulted`; `total_rows` / `filters_applied`. **Additive JSON fields only** — no status value
and no exit code moved, because all three tools are prescribed in always-loaded CLAUDE.md (lines
23, 33, 86) and breaking a live prescribed invocation to prevent a never-observed one has an
inverted risk sign. Mutation-checked per CLAUDE.md:23 with `--isolation`: **no mutation to any of
the new code survived** in any of the three.

**The tests found two defects in the session's own work, which is the part worth keeping.**
(1) The audit asserted `files: 0` was the tell in `audit_rule_violations`. It is not — `files`
counts files WITH violations, so it reads 0 on a genuine clean sweep too, meaning the output had
**no scope signal at all**. That is why `files_scanned` now exists, and the audit doc carries a
dated correction. (2) The first `friction_log` fix reported `surface: null` whenever `.strip()`
was empty, but `"   "` is truthy and DID filter to zero rows: a report lying about its own scope
is worse than the silent skip it replaced. It now mirrors the filter's exact condition.

**A plan-hardening pass ran and returned UNCONVERGED** (3 rounds, 56 agents, 3.67M tokens). Two
legitimate catches: no mutation step in a plan whose entire deliverable was guards and their
tests, and a `dest=` collision risk in the proposed helper. Its top-rated blocking finding was
about machinery **the panel itself added** during revision, and it said so. Recorded because the
cost/yield ratio is the finding.

**Also corrected: an exposure claim that was wrong.** "Measured exposure: zero" came from a grep
whose pattern omitted three of the nine tools and which searched plists rather than always-loaded
prose. Three ARE prescribed in CLAUDE.md. What survives is narrower and still decision-relevant:
**non-zero at the tool level, zero at the flag level** — these tools run, but not through the
vulnerable doors.

**Two tiers deliberately NOT built, with the reasoning recorded** in
`output/analysis/081826-build-batch-plan.md` as `[SKIP]` rows: the shared `reject_empty` helper
(superseded by the self-describing design) and the AST-detector allowlist guard test (judged a net
negative — ~69 hand-maintained entries encoding a judgement the AST can rank but not decide, which
would read as coverage). Both carry REOPEN gates. `tools-reference.md` gained rows for all three
tools, none of which had one.

## 2026-08-19 (later): a flag that silently changed mode, and an article analysis

Suite **2034 passed / 0 failed**.

**`gmail_fetch.py --search ""` ran a forward SYNC instead of a read-only search.** Every
optional string flag defaults to `None` and was tested for *truthiness*, so an empty string was
indistinguishable from "never supplied": the flag was accepted, parsed, and silently ignored.
For `--search` that is not a degraded parameter, it is a **mode change** — the read-only branch
was skipped and control fell through to the sync path, which writes files into `inbox/` and
advances `.gmail_state.json`. `--search "" --max 25` read as "list 25 messages" and performed a
sync. Found by hitting it, not by review: the accidental run happened to fetch the exact email
being looked for, so the failure was invisible because the outcome was useful.

Fixed as a class rather than a line. A guard after `parse_args()` rejects empty or
whitespace-only values on **`--search`, `--label-id`, `--since`, `--inbox-dir`, `--state-file`**
with exit 2, naming `--backfill --max N` as the read-only listing path; the mode selector is now
`is not None` regardless, so it does not depend on the guard staying in place. Whitespace is in
the guard because `"   "` is truthy and would otherwise fail somewhere less legible. 12 new
tests, **mutation-checked** (reverting the source fails 12, restoring passes 62).

**The generalizable half:** an argparse flag with `default=None` that is later truthiness-tested
cannot distinguish *supplied but empty* from *never supplied*. Harmless when the flag is a
parameter that degrades to a default, dangerous when it selects a **mode**. An AST scan
(`scan_flag_class.py`, scratchpad) found the same shape across ~30 `tools/*.py`; almost all are
parameters, but the mode-selecting subset is unaudited and is the real follow-up.

**Docs swept, not just the code.** Per the source-fix rule, the module docstring, the
`tools-reference.md` table (which had **no `gmail_fetch.py` row at all** despite CLAUDE.md
pointing there before invoking any tool), `/draft-email` and `/follow-up` (both prescribe
`--search "<query>"`), and the memory-tier rule that makes `--search` the Gmail reflex all now
carry the no-empty-query constraint and the listing recipe. The listing recipe was verified live
before shipping: it lists, writes zero files, and leaves `historyId` untouched.

**An article analysis, unrelated to the above.** `/analyze` on Michel Tricot's "Designing Agent
State Machines for Long-Running Business Workflows" → `output/analysis/<MMDDYY>-designing-agent-state-machines.md`.
It located an empty axis in an existing concept list: every concept assumed the process is alive
at the moment it acts, and none asked what holds a workflow between Monday and Friday. Added as a
new concept. The off-lens finding from the same run: **every REOPEN gate in the memory corpus is a waiting
state with no clock and no destination**, which is what 40 of 432 parked rules look like from
the outside.

## 2026-08-19 (later): mutation_check.py, and the tool that corrupted the repo

Added `tools/mutation_check.py` and a CLAUDE.md Hard Rule: **a green test is not evidence,
mutation survival is.** The rule exists because four separate green-suite illusions surfaced
in one session, including a flag deciding whether PRIVATE mail lands in this PUBLIC repo that
could be made a no-op with zero test failures.

Beyond plain mutation it classifies HOW a mutant died — an assertion firing versus a bare
crash — because mutation survival measures observability, not assertion quality. A suite that
kills every mutant by crashing scores perfectly and asserts nothing.

**Then it corrupted two files.** Run on itself, a mutant of its own restore logic left
`vault_paths.py` and `gen_pii_denylist.py` damaged — the latter silently disabling a security
feature built hours earlier. Only the full suite going red caught it. Self-mutation is now
refused, with a sidecar backup and an integrity assert; both files were reconstructed.

**It is NOT wired to anything.** `/plan-hardening` returned UNCONVERGED after 2 rounds, with
several of its own round-1 fixes failing verification. Full reasoning:
`output/analysis/081826-build-batch-plan.md`.

## 2026-08-19: the Bash PII hole, a disarmed guard, and two extractions

An overnight build session off a bulk to-do triage. Suite went from **1888 passed / 1 failed** at the session's true start (1923/1 is the count after the first fix landed)
to **1998 passed / 0 failed**.

**The PII gate had a hole the size of the most common write.** `check_public_pii.py` was wired
on `Write|Edit` only, so `cat > docs/x.md <<'EOF'` — the usual way an agent writes a file —
reached the public repo unscanned. Now wired on `Bash` too, with write targets parsed out of
the command (redirects incl. `2>`, `tee`, `sed -i`, `dd of=`) and the command text itself
scanned, heredoc body included. Evaluation is **per command-segment**: the first live smoke
false-positived on a compound call that wrote clean content to `docs/` and a real name to a
private path, and a guard that false-positives on normal work gets switched off.

**A stopword silently disarmed the guard for a live pipeline company.** `/audit-pii`'s semantic
pass found a real company sitting in `STOPWORDS`, whose docstring promises it holds none. Being
there kept it out of BOTH denylist tiers, so nothing would have blocked that name reaching a
public file. The deterministic layer could not find this **by construction** — the hole was in
the deterministic layer. Removed (denylist 434 → 436, now BLOCK-tier) and pinned by a new
`test_gen_pii_stopwords_guard.py` that hashes the token rather than naming it.

**Documenting a leak re-committed it.** The first incident comment for that fix wrote the
company name into a public file and tripped the hook that had just been repaired.

**Account-specific Gmail label IDs left the public repo.** They were hardcoded in
`gmail_fetch.py` and in two tracked plists. Now resolved by key from the gitignored
`tools/.gmail-labels.conf` via `--job-search-label` / `--personal`. Updating the docs surfaced
the worse case: the tracked `gmail-fetch-personal` plist also hardcoded the **private vault
path**, the exact disclosure `vault_paths.py` exists to prevent. Both jobs reloaded and
kickstarted clean.

**`personal_mail_dir()` was corrected against reality.** Its first version returned an invented
`<root>/data/mail`; the live job had been writing to `<root>/inbox` for months. Caught by
reading the running plist, not by testing.

**Two extractions, each with an anti-drift guard.** `tools/meeting_vocab.py` now owns meeting
classification (`granola_auto_debrief.py` 1149 → 905 lines; the interactive CLI no longer
imports rules from the launchd script), and `resolve_inbox_dir()` was pulled out of `main()`
because a mutation proved `--personal` could be a no-op with no test failing.

**`/remember` gained `#personal` routing**, which short-circuits classification entirely — a
personal note that mentions a known contact must not be filed in the vault *and* copied into
`data/networking.md`.

**Also:** the read-ledger (`check_edit_after_mutation.py`) now records Bash reads. It held ONE
file mid-session while dozens had been read via `cat`/`sed`, because the harness instructs
Bash-first reading — so any "was this cited file actually read?" gate built on it would have
fired on nearly every correct session. And the long-standing `content-rules` B7/B8 parity
failure was a single `<!-- phrases -->` comment sitting under the wrong bullet.

**The pattern worth keeping:** every real defect this session was caught by *running* the thing
— live smoke, a kickstarted job, a mutation pass. Green unit tests were never sufficient
evidence, and two tests were found passing for the wrong reason and rewritten.

## 2026-08-18 (later): the Self-Improvement Loop, compressed in CLAUDE.md, justification split out

`## Self-Improvement Loop` was 9,939 bytes, 24.8% of an always-loaded file, and the only section
describing a multi-step procedure. It was compressed in place to 7,613 bytes rather than moved,
because directives must not be paged out of the always-loaded tier.

**The justification went to `docs/self-improvement-loop.md`, and that file contains NO directives.**
The first design put a full verbatim copy there. That was rejected on the user's question "how do I
mitigate duplication drift?", and the honest answer was that a line saying "change it in both
places" is prose, which by this repo's own first Hard Rule is not built. **Two copies of this exact
protocol have already drifted once**, costing 384 of 403 `feedback_*.md` files their visibility to
the promotion detector for a month. So the fix is structural: the two files share no prose, and
there is nothing to keep in sync. Verified mechanically at zero shared substantive lines.

**The verbatim pre-compression text lives in git** (`git show 67e0ada:CLAUDE.md`), which is a better
archive than a second copy because it cannot drift.

**A rewrite cannot be verified the way a move can**, so three instruments were used instead of one:

1. **Blind two-agent enumeration.** Two agents independently listed every normative directive, one
   seeing only the original and one only the compressed text, neither told a compression test was
   running, neither shown the other's output. **72 directives in the original, 71 in the compressed,
   zero lost, zero invented.**
2. **Union rule conservation**, which **HARD ABORTED at 20 lost lines.** It was not loosened. All 20
   were adjudicated individually: 14 were reworded-and-present; the other 6 were the body-section
   labels (Rule / Why / Origin / How to apply / Connections / Tier ladder), collapsed from six
   bullets into one 364-character prose line.
3. **A direct label-and-qualifier check** confirming all six survived with their qualifiers.

**The abort earned its keep even though nothing was lost.** Collapsing six enumerated bullets into
one prose line preserves the directives while degrading exactly the property this repo measures as
load-bearing: enumerated, absolute, small-N converts, prose does not. That is the highest-stakes item
in the section, since the body schema is what the 384-of-403 failure was about. **The six bullets
were restored verbatim** (+150 bytes), which also brought the line-exact diff from 20 to 14.

**A finding about method.** A hand-built 28-row directive inventory was drafted first and would have
been an unsafe instrument: the blind reader found **72**, splitting the YAML block into eight
obligations the hand list treated as one. A dropped frontmatter key would have diffed clean against
it. Self-derived inventories are not a check.

**CLAUDE.md across the day: 41,310 to 38,264 bytes (40.3 KB to 37.4 KB), 301 to 268 lines.**
3,046 bytes off the per-session tax, with the anti-pattern list and five origin traces still one
triggered pointer away.

**Verification:** union rule conservation adjudicated to zero genuine losses · zero shared prose
between CLAUDE.md and the new doc · full suite 1,881 passed · the one test citing the section does so
in a docstring narrative, not an assertion.

## 2026-08-18: CLAUDE.md back under budget, and what deliberately did NOT move

`CLAUDE.md` crossed its 40 KB always-loaded budget (41,310 bytes) after the 08-17 source fixes
that taught it the three memory roots and the mandatory grep-mirror prunes. Trimmed via
`/trim-context-file` to **40,024 bytes (39.1 KB), 301 to 274 lines**.

**What moved: `## Tools & Environment`, partially, verbatim, to `docs/tools-reference.md`**
(new `## Environment & per-workflow recipes` section, which names its origin and date). Moved:
the Python 3.10+/PEP-604 constraint, the RenderCV invocation, the `.pending-draft.txt` format
block, the post-interview 6-step workflow, the separator-row and edit-safety-hook gotchas, and
the historical n8n note. This is the split the 2026-08-14 entry flagged as needed rather than a
wholesale move.

**What stayed, and why:** the `PYTHONIOENCODING=utf-8` requirement and the
`tools/launchd/logs/` provenance-xattr prohibition. Both are things Claude must not violate
*without knowing*, which is the always-loaded test. The router line that replaced the section
carries a widened trigger, naming email drafts, CV rendering, and post-interview work explicitly,
because a pointer without a trigger condition is a pointer nobody follows.

**Rejected the script's advice in two places.** `context_file_audit.py` suggested MOVE on
`## Data Files`; its first subsection is the Write-Only Files table, which encodes a rule
(`Edit` fails silently on rows >500 chars, so mutate via `todo_write.py`/`pipe_write.py`). That
is the exact case the skill names as a load-bearing table that reads as a lookup table. It stays.
It also flagged `## Repository Structure` as REVIEW; the three-memory-roots tree added 08-17 is
rule-bearing (never search the rsync mirrors, never delete them) and was the source fix for a
trap that had fired three times.

**`## Self-Improvement Loop` (9,913 bytes, 24.8%) stays in CLAUDE.md by the user's call.** A
compression-in-place is queued instead of a move, and it is a REWRITE, not a relocation, so byte
conservation cannot vouch for it and the rules diff fails open by construction (same detector on
both sides). It gets a rule-by-rule preservation table reviewed before anything is written.

**Verification:** Step 0 gate passed (13 blocks reconstructing 41,310 bytes exactly,
`rule_count=69`). Byte conservation: every moved fragment byte-identical to its Step 0 block.
Rule conservation against the UNION of trimmed source plus destination: **0 of 69 baseline rules
lost** (union 95). Full suite: 1,881 passed. No artifact cited the moved section by heading, so
no back-propagation was required.

**Still over budget, tracked, not addressed here:** `memory/index-system.md` (29.3 KB) and
`memory/index-verification.md` (31.3 KB) against a ~24 KB shard budget. Sharding buys headroom;
it does not stop growth.

## 2026-08-17: a note that broke a parser, and the invariant that will catch the next one

Three defects in `data/job-todos.md` tooling, found in sequence, each exposed by fixing the one
before it. The last is the only one that generalises.

**1. Eighteen rows were unreachable.** The 2026-08-05 bad `sync` withdrew 18 todos; the
restore-from-backup put them back under `## Completed` with their status still `Pending`. `done`
and `update` search the Active section only, so those rows were invisible to both — and to anyone
reading the Active list — while `todo_daily_metrics.py` kept counting them Pending. They had been
inflating the overdue count on every `/standup` since early August. The producer was already fixed
on 8/10 (verified in code, not assumed); this was the backward sweep that fix skipped.

Built: an `audit` subcommand (read-only, reports section/status disagreement with line numbers), a
`done` fallback that repairs a misfiled row in place and reports `repaired_misfiled`, an `update`
refusal that names the section instead of the bare "No ACTIVE task found" that had sent an earlier
investigation chasing match-string variants, and `withdraw` scrub + disambiguation.

Disposition of the 18 was 5 Completed / 10 Withdrawn / 3 back to Active — deliberately not a bulk
close, because three were live parked work that a mechanical sweep would have destroyed. Pending
253 → 245, overdue 131 → 116.

**2. Two defects the fixture suite could not see.** Both surfaced only on the real file. A misfiled
row is in ACTIVE column format inside a COMPLETED-format section, so its status word lands where
that schema reads `notes` — `withdraw` set the date correctly and left the literal string "Pending"
in ten rows. And because `withdraw` searches Active first, running it after re-adding a recovered
row withdraws the *new* row, leaving two same-named Completed rows and a permanent "Multiple
matches" bail.

**3. A Notes cell impersonated a section header, and every check missed it.** A recovery note
written during (1) contained the literal text `## Completed`. `todo_daily_metrics.py` found sections
with an *unanchored* regex, so it matched inside the table row and collapsed the Completed section
from 744 rows to 2. **`completed_today` reported 0 while five rows in the file read
"Completed 2026-08-17".** No error, no warning, a plausible number — flowing straight into the daily
log, the streak, and velocity.

Every check the writer had passed, because `todo_write.py` walks lines and was never vulnerable: the
writer's checks and the writer's bug were on the same side of the boundary. It was caught only
because a number failed to reconcile.

**The fix is two-layered.** All four section regexes are now `^`-anchored with `MULTILINE` (a table
row starts with `|`, so `^##` can only match a real header), guarded by a test that greps the source
for the unanchored form — which immediately caught two more call sites that had been missed. And
`save_lines`, the single choke point all eleven mutation paths funnel through, now **verifies every
write with the downstream consumer**: it re-reads the file via `todo_daily_metrics.section_row_counts`
and rolls back if the reader sees different counts or a missing section. Proven against the live
file: a forced divergence returned writer `(252, 746)` vs reader `(1, 1)`, rejected, file
byte-identical.

The generalisable lesson is not about markdown in cells. It is that **verifying a mutation with the
tool that made it proves nothing about the tool that reads it** — the same shape as the green fixture
suite in (2) and the unswept damage in (1). The invariant is in the write path because a rule about
what may be typed into a note converts at zero.

Suite 1854 → 1869.

## 2026-08-14: the ECONNRESET drops are upstream, proved by TTL, after two wrong answers of my own

Four days of investigation had narrowed the recurring `API Error: Connection dropped (ECONNRESET)`
to a hard ~180s cliff but could not identify who owned the timer: home router NAT, ISP CGNAT, or
the server edge. A packet capture settled it.

**The answer: Anthropic's edge resets live connections.** Of 37 connections captured, **17 were
reset by the server with no client FIN first** (one took 13 consecutive RSTs). A further 8 were
benign client-close-then-server-RST pool teardowns, which is the trap — counting those as failures
inflates the result, so each RST was paired against its own connection's prior events.

**The discriminator was TTL.** Every packet from the API IP — the RSTs, the bare option-less ones,
and the ordinary data packets — arrives at `ttl=57`. An RST injected by a middlebox on our side of
the path would carry a different hop count. **Home router and ISP are both eliminated.** Nothing on
this machine fixes it; the keepalive sysctl applied earlier was reverted, having targeted a local
path timer that does not exist.

**Two of my own conclusions had to be retracted first, and both failures were measurement, not
reasoning:**

1. **An investigation contaminates its own corpus.** Counting transcript lines containing
   `ECONNRESET` returned 89 records; only **18** were real (`isApiErrorMessage: true`). The other
   80% were us *discussing* the problem — prose, changelog quotes, and recursively the tool result
   from reading the investigation doc. The count rises the more you investigate, in the direction
   that makes the problem look urgent. It nearly shipped a "16x worse after the fix" finding.
2. **A sleep-resume theory I called "conclusive" was refuted an hour later.** Debug logs showed
   errors 0.5s after resume-from-idle, which looked decisive. But on clean data **0 of 18 real
   errors follow a ≥10min idle**, while 72% land in the 150–230s band. Two distinct phenomena had
   been conflated: transient dead-pool sockets that self-heal via retry and never surface, versus
   the user-visible ~180s failures.

**The contaminated data had also produced the original investigation's wrong refutation.** It
dismissed keep-alive idle reuse because "73% of resets occur within 15s of the previous entry" —
that 73% was entirely discussion records, which naturally sit seconds apart mid-conversation. On
real errors it is **0%**. The contamination was hiding the cliff, not creating it.

**Method note:** the capture nearly produced a false negative twice. A 0-byte pcap was write
buffering, and a `wc -l` of 0 was a failed `sudo` producing no output — neither was a measurement.
A positive control (open/close a TCP connection and confirm it was recorded) is what separated
"no events" from "instrument not working."

Evidence preserved at `output/analysis/evidence/081426-econnreset-rst-capture.pcap`; full writeup
in the RESOLVED banner atop `output/analysis/081426-econnreset-investigation.md` (both gitignored,
private-backup only).

## 2026-08-14: the PII ambiguous-tier problem dissolved by renaming, not by a smarter guard

A real pipeline-target company had a single-word name that is also an ordinary English word.
`gen_pii_denylist.py` builds the denylist from the pipeline company column, so that word became a
token — but it appears 396 times as ordinary prose across the private trees and 76 times across 32
public tracked files. The generator therefore routed it to the ambiguous WARN tier, which exits 0
and is not surfaced, so it protected nothing.

**What did not work:** designing a discriminator. A `/plan-hardening` pass (47 agents, ~2.9M tokens)
returned UNCONVERGED and correctly concluded the design could not work — public files are
overwhelmingly markdown, capitalization does not separate the cases, and the hook sees only
`new_string` on an Edit so surrounding context is unavailable.

**What worked:** the user renamed the pipeline cell to the company's domain-style form, which is not an
English word. Measured before/after — ambiguous tier 1 → 0, BLOCK list 0 → 1 (plus the slug form);
an ordinary-prose public write now exits 0 unflagged, and a public write containing the company
token exits 2 and blocks. A three-byte edit where the alternative was unshippable. The dossier and
JD were renamed to match and the output directory moved to the `output/<slug>/<slug>.md` convention;
the company's own product terminology and the append-only daily log were left verbatim.

**This entry is itself evidence the fix works.** The first draft named the company in prose and
`check_public_pii.py` BLOCKED the write at exit 2 — the token is now on the deterministic denylist
instead of the invisible WARN tier, and it caught a real public-artifact leak minutes after shipping.

**The lesson, captured as a rule:** when a guard cannot separate a true positive from a false
positive, the ambiguity is upstream in the data it reads, not in the detector. CLAUDE.md Step 3
already mandates tracing to source before building a guard; the miss was skipping grey-area step (0),
which is itself a Hard Rule and exists to make rules like that bind. A user-named process
("run /plan-hardening first") occupied the slot where the pre-check belongs. Parked a Low todo for
the structural gate with a 4th-fire REOPEN trigger.

**Also fixed:** two docs indexed (`tools-reference.md` was never listed either), three stale counts
corrected (7 → 11 memory shards in two places, 35 → 38 skills), and the memory-hygiene handoff
regenerated to rev 5 from live detector output — backlog 40/432, and rev 4's "start with the two at
5 fires" advice replaced, having been tested and found wrong.

**Known and unpatched, logged to `memory/friction-log.md` at 1 fire:** `check_save_claims.py:184`
and `check_stale_file_claim.py:234` both prune directories starting with `.`, so nothing under
`.claude/` is findable by bare basename — all 38 skills, every workflow, `settings.json`. Confirmed
live. Convention is log at 1 fire, patch at 3.

## 2026-08-14: plan-hardening workflow was unrunnable — unescaped backticks in a prompt

`.claude/workflows/plan-hardening.js` failed to parse when invoked, aborting before any agent
ran. Line 257 sits inside a template literal and contained an unescaped backtick pair around the
word `why`, which breaks out of the string mid-prompt.

**It passed `node --check`.** The two backticks cancel each other, so overall parity stays balanced
and a syntax check reports clean — but the Workflow runtime's parser rejected it, and more
importantly the prompt text was wrong regardless: inside a template literal, a backtick must be
escaped to be literal text. A file can be parseable and still say the wrong thing.

Introduced by `516098a` ("the judge derives severity instead of inheriting it"), which added the
"ALSO CHECK WHAT THE PANEL BUILT" paragraph. Shipped and pushed; the workflow had been unrunnable
since. Fixed by escaping both backticks. A parity scan over the whole file confirms this was the
only occurrence.

Found because the workflow was invoked for real. A prompt-only change inside a template literal is
invisible to the test suite and to `node --check`, so nothing but an actual run would have caught it.

## 2026-08-14: check_stale_file_claim.py Stop hook, and the WARN-tier correction chain

Backfilled — these six commits shipped before this entry existed. See the note at the end.

**`tools/check_stale_file_claim.py` (new, Stop hook, exit 2)** — catches telling the user a named
file "hasn't had a pass this session" when mtime says otherwise. Built first as a process guard
("did an `ls` run on this path?"), which passed 35 unit tests and then scored ~zero true positives
against 4,085 real assistant messages: the dominant false positive was the legitimate self-report
("`data/goals.md` untouched", meaning *I chose not to edit it*), which carries the same evidence
signature as the defect. Redesigned to check mtime instead — 6 hits (0.15%), two of them the
original 2026-07-31 incident recovered verbatim, 0 spurious blocks across 60 real transcripts.
37 tests. Commit `8e80024`.

**The WARN-tier chain (`9e71d52`, `dde8231`, `506a19a`, `ad96350`).** Writing that hook put a real
pipeline-company name into two public files. It was caught by hand at staging, not by the always-on
PII hook — which had detected it correctly and emitted an exit-0 stderr WARN that Claude Code does
not surface. Tracing that to source found a recall dead-end:
`memory/feedback_warn_vs_block_hook_design.md` had been archived and deleted in the 2026-06-13 pass
while 13 `tools/*.py`, `CLAUDE.md`, `HOOK_AUTHORING.md` and this changelog still cited it by name.
Its 2026-05-28 correction — *a PreToolUse exit-0 WARN is non-functional; default to BLOCK, or don't
build the hook* — was therefore unreachable, and `gen_pii_denylist.py` had implemented the rule's
superseded "default to WARN" form. Worse, `CLAUDE.md`'s own hook-tier bullet prescribed that
superseded form to every session.

Fixed at the source, not just the symptom: memory file restored (3 fires); `CLAUDE.md` hook-tier
bullet corrected to "PreToolUse: BLOCK (exit 2) or don't build it"; `gen_pii_denylist.py` docstring
and generated header corrected; `.claude/skills/audit-pii/SKILL.md` gained the second deterministic
blind spot (pipeline membership does not imply BLOCK-tier coverage, because dictionary-word company
names are routed to the invisible WARN tier); `HOOK_SPEC_status_query_verification.md` clarified
that its always-exit-0 design is correct for `UserPromptSubmit`, where stdout injection *is*
delivery, and must not be generalized to PreToolUse. No hook behavior changed.

**Why this entry is a backfill.** Six pushes went out before any changelog entry was written.
`tools/check_changelog_currency.py` exists to prevent exactly that and did not fire: run directly,
it exits 0 with no stdout and no stderr, and every return path in it is `return 0`. It is a third
instance of the defect above — a guard that cannot reach the agent it is guarding. The user supplied
the correction the hook could not.

## 2026-08-14: CLAUDE.md 41.1KB -> 37.2KB, data-file conventions moved to docs/data-file-conventions.md

CLAUDE.md went 142 bytes over its 40KB always-loaded budget when a Hard-Rules bullet was
corrected (the hook-tier bullet had been prescribing the superseded "default to WARN exit 0",
which is how a WARN tier shipped that warns into a void). The file had **24 bytes of headroom**
before that edit, so any correction longer than the wrong line it replaced would trip the
budget. Scraping 142 bytes would have tripped again on the next fix.

Moved verbatim to `docs/data-file-conventions.md` (3,710 bytes, two contiguous subsections):
**Decisions & Accomplishments Logs** and **Personal Exploration — Four Kinds**. A pointer block
stays behind carrying explicit triggers ("read before writing to data/decisions.md or
data/accomplishments.md, routing a /remember capture between them, or creating a reflection,
workbook, private notes doc, or identity file") rather than a bare see-also.

**What deliberately did NOT move**, confirming the 2026-08-13 entry's warning about this exact
section: `### Write-Only Files` stayed resident. The audit script scores it reference-shaped,
but its table encodes a rule — `Edit` silently fails on rows >500 chars, so a session that never
read it would corrupt `data/job-todos.md` without an error. Also held back for a later pass:
Three Identity Docs (boundary rules whose violation is silent), Resume Bullets vs Spoken STAR
(contains a real prohibition), and Tools & Environment (one undifferentiated block mixing two
load-bearing rules with pure reference — needs splitting, not relocating).

The sealed-folder prohibition stays in Hard Rules; only its elaboration moved, verified against
line 14 before the move.

Verification: Step 0 gate passed (72-rule baseline, 13 blocks reconstructing all 41,102 bytes);
byte accounting balances exactly (41,102 = 38,099 trimmed + 3,710 moved - 707 pointer); rule
conservation checked against the UNION of source and destination with 0 missing; suite 1650
passed; `oversized_context_files` back to 0.

Also this session: `feedback_warn_vs_block_hook_design.md` restored to the memory corpus after
being archived in June while 13 tools/*.py, CLAUDE.md, HOOK_AUTHORING.md and this changelog
still cited it by name — a recall dead-end that let a build implement the rule's superseded form.

## 2026-08-13: CLAUDE.md trimmed 56.5KB -> 37.5KB, tool tables moved to docs/tools-reference.md

CLAUDE.md was 1.38x over its 40KB always-loaded budget — a size paid as a tax on every
session, forever. Four pure-lookup tables moved out verbatim to `docs/tools-reference.md`:
atomic write scripts (37 rows), launchd background jobs (9), private local config (10),
multi-agent workflow templates (5). A router pointer with a trigger condition stays behind
("read before invoking any tools/*.py script"), because a pointer with no trigger is a
pointer nobody follows.

**What deliberately did NOT move**, against the audit script's own advice: the script scored
Tools & Environment as MOVE wholesale and Data Files as MOVE. Both are wrong in part, because
rule-shaped lines sit inside reference-shaped sections. The `PYTHONIOENCODING=utf-8`
requirement and the prohibition on creating/truncating files in `tools/launchd/logs/` (which
killed 8 launchd jobs for ~18 hours) stay resident — they are prohibitions with destructive
failure modes, not lookups, even though they sit beside the tables that left. Data Files stays
whole: its "write-only files, use these scripts not Edit" table encodes a rule (Edit silently
fails on rows >500 chars). Hard Rules and the Self-Improvement Loop stay regardless of byte
share.

Verified per the trim-context-file protocol: Step 0 gate (90-rule baseline, 13 blocks
reconstructing 56,487 bytes exactly); rule conservation against the UNION of trimmed source
and destination, 0 of 90 missing; byte conservation with all 61 moved table rows
byte-identical to their Step 0 block; 1590 tests green; 0 hits against 414 PII denylist
tokens.

Back-propagated: `feedback_ship_isnt_done_until_doc_surfaces_swept` named "the CLAUDE.md tools
table" as its future hook's enforcement target in four places. Repointed. Unswept, that hook
would have been built to check a table no longer there — and would have passed every commit
silently, which is worse than no hook, because it reports green.


## 2026-08-13: memory shards re-split 7 -> 11, and the promotion backlog worked down

**Shards.** `index-tools` (42KB, 1.72x) and `index-system` (38KB, 1.53x) were over the ~24KB
read budget five weeks after the 7-shard restructure. Split by artifact type into four new
shards -- `index-hooks`, `index-repo-ops`, `index-agents`, `index-verification` -- per the
CLAUDE.md rule to split rather than let a shard grow past budget again. Every shard is now
under; the largest is `index-outreach` at 24.3KB.

Destinations are topical, not parent-derived: a verification rule filed under tools moved to
`index-verification` regardless of origin. 80 of 248 entries (32%) were ambiguous to the keyword
classifier and were resolved by reading each file's own `description` frontmatter instead of
guessing. One duplicate index entry (`blind_sighted_pair_for_self_audit`, listed in two shards)
was collapsed. Conservation asserted on line count and line multiset before writing.

**Archival was measured and rejected as the lever:** under the memory-refresh CLASS guard only
7 of 318 entries were archivable (646 bytes), because 242 are unpromoted live rules. Splitting
was the only thing that could work.

**Promotion backlog 22 -> 12.** New `terminal:` frontmatter key retires rules no artifact can
enforce (12 marked, each with a stated reason, fails open). Five rules promoted to skill or
hard-rule tier; `tools/source_corrections.py` added; five broken or missing reopen gates
repaired. Four audit verdicts from the 2026-08-13 corpus mining were overturned on inspection.


---

## 2026-08-13: Two repeat-fire rules promoted out of memory tier

Both surfaced by `/memory-refresh` — but only after fixing the reason it could not see
them. **The promotion detector reads an `occurrences:` frontmatter key; `/lessons-learned`
writes a `## Promotion criterion` prose section. 288 memory files had the prose, 4 had the
key**, so a scan returning "0 promotion candidates" was an empty scan reading as an
all-clear. Two rules at 2 and 3 fires — one with its structural fix already designed and
unbuilt — had never surfaced. The global `/lessons-learned` skill now emits both forms and
increments `occurrences:` on update.

**`plan-hardening` no longer returns a pass/fail certificate.** `airtight: true` is a
claim the panel makes about itself, and it was wrong twice — most recently certifying a
470-line spec that produced 7 real defects on execution, two of which the panel had
flagged as blocking in round 1 and silently dropped in round 2. The judge now returns
`residual_risks[]` (status mitigated/accepted/open, each with a `where_to_verify`) plus
`unverified_claims[]` — repo-state assertions the plan makes that were never checked,
which the executing agent must treat as work. The loop stops on a **delta rule** (no NEW
blocking hole for K rounds) rather than waiting for a verdict that is anti-convergent by
construction, and the reviser gets a hard length budget so rounds replace rather than
accrete.

**`check_public_pii.py --scan`, and `/audit-pii` uses it.** This rule was *already* at
skill tier and still failed: Step 0b has always said to use word boundaries, and a
pre-push sweep hand-rolled `grep -qiF` anyway, producing ~190 false hits from short tokens
matching inside unrelated words. The root cause was ergonomic — the correct matcher was
reachable only through a per-file synthetic stdin payload, so auditing a tree meant
reaching for grep. `--scan` makes the correct sweep one command over a path list, with the
same public/gitignored/binary filters. Exit 1 when it scans zero files, because an empty
sweep is not a pass. Step 1 now forbids hand-rolled greps and names the `--replace-text`
corruption risk.

Docs brought current in the same pass: the 8 tools from the 8/12 build were missing from
the CLAUDE.md tools table entirely, and both `/plan-hardening` descriptions (CLAUDE.md +
`framework/multi-agent-workflows.md` §3) still described the removed certificate.

---

## 2026-08-12: Drafting-integrity hardening — send-state, reserve proofs, exclusion scans

Four workstreams closing defects from recent sessions. Each is independently
landable; build order W1 → W4 → W3 → W2.

**A prep doc can no longer tell you to withhold something that never arrived.** The old
chain was "a draft file exists under `output/`" → *"CV already sent, do not re-offer
it."* The CV had bounced. `outreach_status.py` derives send-state from
`data/outreach-log.md` and splits *transmission* from *receipt*: only `delivered=true`,
for the named artifact, unlocks suppressive phrasing. A recipient-level query can never
report `delivered:true`, because the recipient may have replied on an unrelated thread.
`--set-status` makes a bounce recordable; the log's status vocabulary gains `Bounced` /
`Delivered` / `Delivery unknown` (header only, nothing backfilled).

**Mentioning an artifact is not sending it.** Found by running the mandated real-data
validator, not by the fixture suite: 8 of 16 artifact-bearing log rows name a CV without
sending one — resume merely offered, CV promised but not yet sent, an explicit "not
attached", a thread whose subject contains the word — and several carry `Replied`.
Scoping receipt on mentions returned `delivered:true` for a CV that was
never sent — the original defect, reproduced by its own fix.
`artifact_vocab.find_transmitted_in_text()` gates it, nearest-marker-wins, deliberately
asymmetric: a missed send is harmless, a false send unlocks suppression.

**Prep docs bind a primary AND a reserve proof, in canonically different domains.**
Binding one proof is a single point of failure — an interviewer excluded that domain
partway into a call and there was no fallback. `proof_domains.py` is a closed enum, so
`customer-experience` and `customer-ops` cannot pose as a fallback for each other.
`check_prep_doc.py` runs six checks and now gates `/prep-interview` Step 6a, **before**
the PDF render: the PDF is what gets read on paper, so a defect that reaches it has
already done its work.

**The transcript gets scanned for domain exclusions before a bound proof is deployed.**
`transcript_exclusions.py`, scoped to the counterpart by default (the user uses "never"
constructions himself; surfacing his own line would block a valid proof). `hit_count: 0`
is explicitly not a clearance — every output carries a `coverage` string saying
paraphrases are not detected. `/follow-up` Step 3e runs on every follow-up type and emits
`[exclusion scan: NOT RUN — no transcript]` rather than passing silently. `/debrief`
Step 1c scores an undeployed proof as "interviewer excluded the domain", not as a miss.

**`content-rules` beats `voice-reference` on conflict, and a checker proves it.**
`X rather than Y` sat in voice-reference's "Patterns to ADD" as validated (n=1) while
content-rules B7 banned it by name; a drafting pass took the one labelled validated.
Precedence is now declared in all three files, all 69 rules carry a phrase registry
mirrored into the human index the skills actually load, and `check_doc_precedence.py`
compares them by bidirectional template subsumption. `rather than` is registered *only*
as a construction — as a bare literal it fires on ~10 benign prose uses, and a checker
that cries wolf gets ignored.

**One new hook, deliberately narrow.** `check_prep_doc_format.py` (PreToolUse,
`Write|Edit`) blocks only the two prep-doc defects decidable from the text alone: a
malformed or non-v2 `outreach_status` stamp, and proof domains that are invalid or
collapse to the same tag. Missing reserves, suppressive phrasing and stale stamps stay at
skill tier — they need context, and a PreToolUse "warn" is invisible in Claude Code, so
every hook is block-or-nothing.

103 new tests (1428 total). Spec, build log and reconciliation audit under
`output/analysis/` (gitignored).

---

## 2026-08-12: Data-integrity fixes, a discovery feedback loop, and four closed traps

**`todo_write.py sync` was destroying to-dos.** Two independent defects: the company name
was substring-matched against all columns joined, so a to-do that merely mentioned a
company in its Notes was withdrawn; and nothing checked whether that company also held a
live row in Active Pipeline. A single stale Archived row had mass-withdrawn 18 to-dos, 3
unrelated. Now matches the task column only, on a word boundary, and skips any company
with a non-terminal row. Verified against a copy of the live files: pre-fix withdrew 2
that day, post-fix withdrew 0.

**`pipe_write.py remove` gains `--stage`.** It hardcoded `Withdrawn`, so a loop that ended
because the company passed was recorded as a withdrawal. Opposite facts, and every
conversion metric computed off the file inherited the error.

**Discovery output now routes, and rejections compound.** `act_apply.py` gains
`target-add` / `target-reject`; `scan-targets.yaml` gains outreach-only rows (no `ats`,
skipped by the nightly scan); and `agent_core.load_known_names` reads `rejected:` as well
as `companies:`, so a declined company stops returning to the inbox every week. 44 scored
candidates triaged: 24 kept, 20 rejected. Collector dedup set 11 to 55.

**Inbox tooling.** `inbox_census.py` (comment-span-aware oracle; a 372-line HTML comment
was hiding headers, so the real count was 147/31 not 150/34) and `inbox_triage.py`
(read-only extraction of 108 non-machine blocks, grouped by destination).

**PII: the denylist had a blind spot over the entire target pool.** `gen_pii_denylist.py`
read only `networking.md` and `job-pipeline.md`, never `scan-targets.yaml`. A real target
company reached a public test file as a fixture name and was **not** blocked; the semantic
subagent pass caught it, the deterministic hook did not. Fixed at source; 332 to 414
tokens.

**Four standing traps closed.** The suite runs clean with **no `--ignore` flags** (1325
passing): `scan.py` called `tqdm.pandas()` at import time, hard-requiring a scanner-only
dependency and breaking collection for the whole suite, while enabling a feature the
package never uses. That had been hiding a genuinely failing test (`KeyError:
'target_role'` from a stale template test; production was correct). The pre-push PII gate
is now tracked in `tools/hooks/` with an installer, closing a gap where a fresh clone had
**no push-time gate at all**. And the internal-only naming rule, cited by reflections for
months, is finally written into `framework/style-guidelines.md`.

**Known and deliberate:** one previously sent CV carries a
GenAI-workshop overclaim corrected on 2026-07-08. Decision 2026-08-12: **leave as is**, it
is the record of what was sent. The canonical reference CV was fixed so it stops
propagating.

---

## 2026-08-12: Sleep-killed API connections, eight silently-dead launchd jobs, and a rebuilt trim guard

**API errors: macOS idle-sleep, not the API.** Recurring `ECONNRESET` / "connection closed
mid-response" traced to the machine sleeping every 60 seconds on battery *and* on AC
(`pmset sleep 1` on both), tearing down pooled TCP connections between requests. 2,044
sleep/wake events in one day. Raised to 15 min (battery) / 30 min (AC). Proxy, DNS, MTU,
IPv6 and API reachability were each ruled out with evidence first.

**All 8 launchd jobs were dead for ~18 hours, silently.** `EX_CONFIG` (78) is a *job setup*
failure: launchd opens `StandardOutPath` itself, and the log files carried a
`com.apple.provenance` xattr that denied it. The script never ran, so nothing was logged to
explain why. Isolated by cloning the plist and changing one variable at a time — identical
job, only the log-file identity differed. **Files created from a Claude Code Bash call
inherit the tag**, so recreating a log reproduces the bug and `xattr -d` reports success
without removing it. Fix: delete the log, let launchd recreate it. Logs archived, all 8
verified exit 0 and firing on schedule.

**Gmail token corruption.** `token_path.write_text()` truncates in place; a death mid-write
(ample opportunity, given the sleeping) left an empty token and a `JSONDecodeError` on every
later run. Now atomic via temp + `os.replace`, with a corrupt token reporting how to re-auth
instead of a traceback.

**career-scan was silently scanning nothing** for two companies: both had migrated Greenhouse
→ Ashby and the config was never updated (one is a pipeline company with 73 open roles). A
third target has no reachable ATS at all and was deactivated. Nothing is cached — targets are
read fresh from `scan-targets.yaml` each run; the config had simply aged out.

**`/trim-context-file` re-enabled behind a real gate.** The skill relocates sections out of
`CLAUDE.md`, which holds every hard rule, and had been disabled since 2026-08-10 because its
verification invoked flags that did not exist — producing an empty before-set that made the
"any normative line missing is a hard abort" check pass vacuously. `context_file_audit.py`
gained `--capabilities`/`--require`, `--rules`, `--emit-blocks`, `--expect-blocks`, and
fence-aware splitting (the old splitter produced phantom sections in 32 of 113 tracked
markdown files), each with a loud failing mode. New `tools/trim_context_gate.sh` is a
mandatory Step 0.

Built builder → tester → auditor, and **each round found a defect the previous one
introduced**: the guard against stale blocks became a file-deleter that destroyed a folder of
numbered user notes at exit 0 (fixed by requiring `manifest.json` as provenance — filename
shape is a *guess* about provenance, not evidence); the guard against empty baselines left a
*thin* baseline that missed the em-dash hard rule entirely (fixed with a structural
bolded-bullet rule, coverage 16% → 29%). The auditor wrote its spec before reading the code,
then mutation-tested: 15 of 18 mutants caught, and the two survivors were rule-detector
coverage — no test asserted a *known* rule was captured, so the detector could silently
narrow while the suite stayed green. Closed with fixtures where each keyword is the sole
marker on its line. 184 tests.

Two corrections that generalize: **byte conservation is the load-bearing guarantee, the rules
diff is corroborating** (both sides share a detector, so a systematic omission cancels out);
and a gate must check **exit status**, never file existence or size, because `cmd > f`
truncates `f` before `cmd` runs.

**Personal-vault path swept.** The vault root was hardcoded in 17 places across 7 public
files, so scrubbing any one was cosmetic. Now resolved solely via `tools/vault_paths.py`
(env var or gitignored `tools/.personal-vault.conf`). No fallback by design — the vault holds
private-meeting routing, so a guessed destination is worse than stopping. Accessors are
functions, not constants, so an unconfigured vault fails at *use* rather than making the
module unimportable. Regression test greps tracked public files and fails if the root returns.

**A guard that passed on staging state.** The regression test added to lock the vault sweep
spelled the root literally as its `git grep` needle, putting the string in a tracked public
file so the guard matched its own source. It went green only because `git grep` searches
*tracked* files and the test was still untracked when written — a pass that depended entirely
on staging state. Once committed it failed. Needle now built from parts; a guard that flags
itself gets deleted rather than fixed.

**Doc drift corrected:** `agent-discover-collect` was documented at $0.05/run from a two-preset
measurement; a third preset was added and lane-b costs 4x the others, so it is $0.15 (~$7.80/yr).
Skill count 35 → 38. An external system's codename removed from two `Origin:` notes.

---

## 2026-08-10: Public-repo privacy hardening, portable hook paths, and a silent-failure test suite

**Privacy.** A full `/audit-pii` pass (deterministic denylist scan + four independent semantic reviewers over 63 changed public files) surfaced leaks the denylist structurally could not catch.

**Root cause, corrected.** An earlier draft of this entry said `gen_pii_denylist.py` "emits person names only." That is false — verified: it parses 105 companies and 70 reach the denylist. The real mechanism is narrower and was a *deliberate* design choice: `is_distinctive_single()` drops single-token company names that are ordinary English words, because matching them would false-positive against prose. 35 companies are dropped this way. A live pipeline company whose name is an everyday noun was therefore absent from the denylist while all three of its interviewers were present — and its name reached six public files. **Fix: a second WARN-only tier** (`tools/.pii-denylist-ambiguous.txt`, gitignored, 29 tokens) that surfaces these without blocking, per `feedback_warn_vs_block_hook_design`. Verified: ambiguous token → WARN at exit 0; hard denylist token → BLOCK at exit 2; clean content → silent.

Also fixed in this pass:

- Real contact/company names scrubbed from two hook scripts, five test files, and one skill doc (45 replacements).
- A new leak class documented: test fixtures whose *names* were placeholder-ized while **verbatim sealed-transcript content** was copied across unchanged. A name denylist can never catch this. Fixtures derived from real transcripts must be paraphrased, not just renamed.
- Consulting-case material moved out of the repo into the gitignored archive.
- `framework/content-rules.{md,yaml}` made private (gitignored) — the exemplar corpus held a real compensation figure and a valuation/headcount/stage triple identifying one company. Paths unchanged, so all five referencing skills keep working and degrade gracefully.
- Private backup remote, GitHub account, and overlay git-dir removed from `CLAUDE.md`, `/checkout`, `docs/usage.md`, and `backup-data.sh`; they now load from the gitignored `tools/.private-backup.conf`. Missing config is a **hard failure**, never a silent skip.
- Owner email removed from `granola_auto_debrief.py`, now loaded from gitignored `tools/.owner-identity.txt`, falling back to the public name so forks work unchanged.

**Portability.** All 25 hook commands in `.claude/settings.json` migrated from hardcoded absolute paths to `$CLAUDE_PROJECT_DIR`. The repo is now forkable without editing settings.

**Silent-failure test suite** (`tests/scripts/test_no_silent_failures.py`, 9 tests). Guards the failure class this repo actually suffers from — things that quietly stop running. Asserts: settings.json parses; every hook command resolves to an existing, compiling script; no command hardcodes a home path; `$CLAUDE_PROJECT_DIR` resolves; one representative hook executes end-to-end; every `check_*.py` is registered or explicitly exempt; every launchd plist points at a real script and has a schedule. **Each assertion was mutation-tested** — verified to fail when the invariant is broken — rather than trusted because it passed on first write.

Also: `backup-data.sh` now backs up the newly-private config files, and derives the Claude project-memory path instead of hardcoding it. Full suite green at 1024 tests.

---

## 2026-07-08: MEMORY.md restructured into a 7-shard router + memory-overhaul promotion backlog closed out

### Changed
- **`memory/MEMORY.md` is now a router, not the index.** It holds only a small always-visible Critical Context block (facts that must never depend on recall — employment status, family contacts, active hard-rule-DUE items) plus a Topic Shards table pointing to 7 `memory/index-<topic>.md` files (outreach, coaching, research, tools, system, personal, projects). All ~267 prior index entries were classified by topic and migrated verbatim, with one-line cross-link pointers for entries spanning two shards. MEMORY.md itself dropped from 279 lines / 66KB to 27 lines / 4KB, well under the 24.4KB auto-load cap that had been silently truncating it. This supersedes the earlier 2026-06-04 restructure prep (family-consolidation approach, never built) with a simpler topic-shard split.
- **`.claude/skills/{weekly-review,wispr,memory-refresh,analyze}/SKILL.md`** and **`CLAUDE.md`** updated to route index writes/reads to the correct shard instead of assuming a flat `MEMORY.md`.
- **`~/.claude/skills/lessons-learned/SKILL.md`** (global, cross-project) now detects the router pattern and routes new lesson captures to the right shard when present, falling back to flat-file behavior for projects that don't use it.
- **`tools/todo_daily_metrics.py`** and **`tools/scan_promotion_candidates.py`**: exclude `index-*.md` shard files from memory-file counts/scans so they aren't miscounted as individual memory entries.

### Fixed (bug fixes shipped same day, unrelated to the restructure but part of the same session)
- `todo_write.py`: new `list` subcommand + a `_safe_cell()` guard that neutralizes literal `|` characters before they're written into a table row (root cause of a job-todos.md column-drift bug); 366 drifted rows migrated back to canonical 4 columns.
- `pipe_write.py`: reject `update`/`remove` on a pipeline row with the wrong column count instead of silently truncating Notes/URL.
- `remember_classify.py` / `remember_apply.py`: new `source_article` and `deferred_idea` routing branches.
- `gen_pii_denylist.py`: emit slug-forms alongside name-forms so path-embedded PII doesn't slip the denylist.
- `friction_log.py`: fixed an inverted `--unpromoted` filter.
- `career_scanner/cli.py`, `gmail_fetch.py`, `scan_transcript_failures.py`: import-path fix, label-scoped history-sync gap, transcript flush-race hardening respectively.

### Promoted (memory-overhaul promotion backlog worked to completion)
- 8 memory rules promoted into skill/hook/hard-rule tier: `follow-up`/`cold-outreach`/`draft-email` SKILL.md (voice-pure dictation mode, reply-mode source grounding, spine-first trigger), `audit-pii` SKILL.md (anti-rationalization subagent instruction, cross-check requirement, full-tree+history+remote-ref sweep step), and a new CLAUDE.md Hard Rule banning role-title inference (fired 3x).
- 2 more confirmed already-landed on inspection (`/wispr` topic-match gate, `/ss` source-read pass).
- ~34 correctly re-verified against their own stated promotion gates and left parked with dated notes in `memory/promotion-backlog-2026-07.md`.

### Origin
- Multi-session memory-overhaul project (handoff: `output/analysis/070826-memory-overhaul-handoff.md`). This entry closes it out.

---

## 2026-06-18: Atomic-write hardenings — todo supersede, reply-direction fix, draft CC, traceback friction-log

### Added
- **`todo_write.py supersede <prefix>`**: withdraws every open Active row whose task starts with the given prefix, keeping a single live item per logical group. Superseded rows archive to Completed marked `Withdrawn <today>` (a cancellation, not a completion). Built so `networking_write.py log --followup` can supersede a contact's prior auto-generated follow-up before adding a fresh one, instead of stacking duplicate `Follow up: <name> — ...` rows on repeated logging. The `— ` prefix match targets only the auto format, leaving a manually-curated variant untouched. New tests in `tests/scripts/test_todo_write_withdraw.py`.
- **`open_draft.py` `CC:` field**: `tools/.pending-draft.txt` now accepts an optional `CC:` line (placed between `TO:` and `SUBJECT:`); the address is threaded into the Gmail compose URL. Omit the line entirely when unused.
- **`check_script_error_logged.py` Branch B (traceback capture)**: the friction-log hook now also catches Python crashes that do **not** follow the `tools/*.py` `{"status":"error"}` JSON contract — inline `python3 - <<heredoc` scripts and skill helpers outside `tools/` that raise a traceback. A traceback is an unambiguous crash signal (no graceful-empty carve-out); surface name is derived from the command's tools script, then skill name, then deepest real `.py` frame. The two self-referential scripts (`friction_log.py`, `check_script_error_logged.py`) are excluded to avoid logging loops. Origin: the `/ss` U+202F hand-typed-path `FileNotFoundError` (2nd fire 2026-06-18) was invisible to the old JSON-contract-only path.

### Fixed
- **`networking_write.py log` reply-direction false-flip**: logging the user's *own* outbound reply ("Replied to her intro") previously flipped the matching `outreach-log.md` row to `Replied`, which means the *recipient* replied. The new `reply_received()` heuristic only flips on an inbound subject ("she replied", "heard back", "reply from"); an outbound marker ("replied to", "my reply", "I replied") suppresses the flip. Explicit `--reply-received` / `--no-reply-flip` flags override the heuristic. New tests in `tests/scripts/test_networking_write.py`.
- **`/learn` `args`-binding guard**: some runtimes deliver the workflow `args` parameter as a JSON-encoded *string* rather than an object, so `cfg.topic` read undefined and the run silently fell back to the `'UNSPECIFIED TOPIC'` placeholder (observed 2026-06-15, ~700k tokens wasted on agents that correctly refused to fabricate). `learn-workflow.js` now self-parses the string case (`string → JSON.parse → config`); SKILL.md documents the failure signature.

### Origin
- 2026-06-18 networking/todo session: blind follow-up logging stacked duplicate `Follow up:` todos (264/265 dup), and an outbound "Replied to her intro" log false-flipped a Sent row to Replied. Both traced to the atomic-write layer and fixed at the script tier with regression tests.

---

## 2026-06-14: /checkout proposes milestone accomplishment candidates (propose-only, anti-inflation)

### Added
- **`/checkout`**: new **Step 4e** ("Surface accomplishment candidates") scans the day's already-computed artifacts — substantive work (outputs, memories, reflections, inbox), the day's System Changes, and any win-shaped reflection — and proposes 0-2 milestone-level wins for `data/accomplishments.md`. Reuses Step 1 inputs (no new reads). Candidates must clear a strict three-part bar to qualify: **milestone, not maintenance** (a landed onsite, shipped dossier, compounding capability — not a log entry or hook fix); **process win, not career-history** (about the search, not a resume bullet); and **stands on its own a week from now**. Default output is **zero candidates** — anti-inflation is the explicit design intent, and a heavy build day is still usually maintenance. De-dupes against the top of `accomplishments.md`. Never auto-writes: it surfaces candidates in a new **Step 6 `#### Accomplishments check`** block (omitted entirely when nothing clears the bar) and only appends on the user's explicit confirmation, via `tools/remember_apply.py` (`accomplishment` type), honoring any decline or edit verbatim.
- Docs sync: this CHANGELOG backfilled for 2026-06-11 (afternoon) through today; `docs/usage.md` hook-stack table updated with `check_public_pii.py` + `check_replace_all_safety.py`, skill catalog updated with `/learn` and `/audit-pii`, and the `/standup` + `/checkout` one-liners refreshed.

### Origin
- 2026-06-13: the commonplace-book launch was a genuine compounding win that only got captured because the user volunteered it after the silent-failure probe — faulty recall, not faulty system. This step makes that capture structural without turning every build into an "accomplishment." Deliberately **evidence-grounded** (propose from real artifacts) rather than open-ended: distinct from the silent-failure probe in valence (wins, not gaps) and method (grounded proposal, not open prompt). Composes with the `accomplishments.md` boundary (milestone-level process wins only) and the CLAUDE.md "never inflate" rule.

---

## 2026-06-13: Fail-closed Granola meeting classifier (private-meetings leak fix) + replace_all substring-collision hook

### Added
- **`tools/check_replace_all_safety.py`** (+ `tests/scripts/test_check_replace_all_safety.py`, 14 tests): a PreToolUse hook on `Edit`/`MultiEdit` that BLOCKs (exit 2) a `replace_all: true` call when `old_string` is a short single token (no whitespace, ≤12 chars) that appears glued inside a longer word in the target file — the substring-corruption class where `"Ann"` → `"Anne"` silently expands an existing `"Anne"` to `"Annee"` everywhere. Word-char (`\w`) adjacency is the only danger signal, so punctuation-bounded matches (`color` inside `background-color`) don't fire; the block message surfaces the exact longer words it would alter. Fail-open on unreadable target / bad stdin / internal error; `REPLACE_ALL_OVERRIDE=1` bypasses for confirmed-intentional cases. Wired into the `PreToolUse` array in `.claude/settings.json`. Hook-tier promotion of the Edit-`replace_all` surface of `feedback_replace_all_substring_check` from behavioral to enforced — **supersedes the 2026-06-04 parked note** that flagged this as the one genuinely hook-able should-promote held back from the memory restructure. Commit `37cfb41`.

### Fixed
- **Closed a private-meetings-to-inbox leak in the Granola cron.** A mis-titled private meeting with no attendees previously defaulted to `"networking"` and was posted to `data/inbox.md` and the voice corpus. The title-keyword-only classifier is replaced by **`classify_meeting(meeting, config)`**, a three-way, fail-closed classifier: a meeting matching the private allowlist or private title keywords is routed to the personal vault and never to the inbox; a meeting with an external attendee is classified `networking` (the only class that reaches the inbox and voice corpus); everything else is **`unknown`, which fails closed: persisted nowhere and flagged for a manual pull**. The orchestrator fetches the full note for attendees and classifies once, passing the resolved type into persistence so routing and storage cannot disagree. Wired into both the cron (`granola_auto_debrief.py`) and the manual path (`granola_cli.py`, which now exits 2 on `unknown` and asks for an explicit `--type`). 14 new tests (`tests/scripts/test_granola_classify.py`); full suite 471 passing. Commit `6dcf357`.

### Changed
- **Private-meeting PII scrubbed from public code.** Real names and emails used by the classifier moved to a gitignored config file loaded at runtime; public code carries only generic keywords. Stray real names in example paths and docstrings were replaced with generic ones. Commit `6dcf357`.

### Origin
- The leak case was a mis-titled, attendee-less private meeting, the case `feedback_granola_autotitle_unreliable_for_classification` warned about: auto-titles cannot be trusted for meeting-type classification, so the cron now classifies by attendee and transcript signal and fails closed when it cannot. The hook closes the REOPEN gate parked in the 2026-06-04 memory-restructure entry (`feedback_replace_all_substring_check`, the `Smit`→`Smith`→`Smithh` corruption class).

---

## 2026-06-12: Public-repo PII commit-gate, fuzzy contact-dedup guard, /learn skill, transcript-aware follow-up

### Added
- **`tools/check_public_pii.py`** (+ `tests/scripts/test_check_public_pii.py`, 115 lines): an always-on `PreToolUse` hook on `Write|Edit`, wired into `.claude/settings.json`, that **BLOCKs** (exit 2) writing a real contact name or pipeline-target company into a public-repo artifact (`tests/`, `.claude/skills/`, `framework/`, `docs/`, `tools/*.{py,md,sh}`, top-level `*.md`). Deterministic, high-precision: case-sensitive whole-word/phrase match against the gitignored denylist. Acts only on tracked, non-gitignored public paths; private `data/**`, the denylist, caches, and the in-repo `./memory` copy are skipped. Fails OPEN on any error.
- **`tools/gen_pii_denylist.py`** (178 lines) + gitignored **`tools/.pii-denylist.txt`**: regenerates the distinctive-token denylist (full names + brand-name companies) from current contacts/pipeline rows, so newly-added entities are covered by the deterministic layer immediately.
- **`/audit-pii` skill** (`.claude/skills/audit-pii/SKILL.md`): the commit-time gate. Refreshes the denylist, runs the deterministic scan over changed public files, then dispatches a **fresh, anti-anchored subagent** (given the file contents and the KEEP/SCRUB boundary but NOT the denylist) for a high-recall semantic pass that catches new names, ambiguous brand-words, emails, and phone numbers the denylist misses. Reads and proposes generic-placeholder fixes; never commits. The second of two layers with the always-on hook.
- **`tools/name_dedup.py`** (63 lines, stdlib `difflib`+`unicodedata`) + **`tests/scripts/test_networking_dedup.py`** (10 cases): a fuzzy name-duplicate matcher (normalize → accent-fold → `SequenceMatcher`, default threshold 0.84) that catches spelling variants, nickname-vs-full-name, and accent-only differences exact matching misses.
- **`/learn` skill** (`.claude/skills/learn/SKILL.md` + `learn-workflow.js`): a validated deep-briefing generator. Six-phase multi-agent workflow — scope (anti-anchored coverage checklist) → parallel live-web research → synthesis (BLUF-and-bullets, URLs required) → comprehension/interview quiz → adversarial verification (load-bearing claims independently refuted against live sources) → finalize (auto-correct flagged claims, attach real source URLs, write a validation report). Sibling to `/analyze` (one artifact) and `/deep-research` (one question); `/learn` is for understanding a whole subject well enough to teach or interview on it.

### Changed
- **`/follow-up` Step 3b — transcript-aware post-interview drafting**: for a post-meeting follow-up off a real call, auto-detects the contact's recent Granola transcript (`data/voice-corpus/granola/`, name-token + ~7-day match) plus any companion AI summary and debrief file, and sources the specific callback from it. **Content only, never tone**: a new Step 5 guard makes a transcript an invalid tone source (spoken, mixed-voice), so email voice stays anchored on the corpus; transcript-sourced callbacks are cited (provenance `I`), not invented. Graceful degradation when no transcript exists.
- **`/debrief` Step 12**: after a real-interview debrief, hands off to the transcript-aware `/follow-up` (offered, not auto-invoked), completing the chain `/granola-pull → /debrief → /follow-up`. Skipped for drills.
- **`networking_write.py add`** now BLOCKs on a fuzzy name match to an existing contact (`code: possible_duplicate`, `--force` to override) via `name_dedup.py`, on top of the existing exact-match check — closing the silent variant-spelling duplicate-row gap.

### Fixed
- **`outreach_pending.py` suppresses resolved threads from "awaiting response"**: outreach tied to a closed/passed pipeline company or whose subject is a thank-you / graceful close is still counted in sent/replied stats but no longer flagged as an overdue open loop, so `/standup` stops nagging on outreach that is already settled. New pipeline-stage cross-reference against `job-pipeline.md`; covered by expanded `tests/scripts/test_outreach_pending.py`.

### Origin
- 2026-06-11/12 — the PII gate promotes `feedback_generalize_examples_in_public_artifacts` to hook + skill tier after real names reached a public fixture; the dedup guard and closed-thread suppression are tier promotions of the dedup-before-append and `feedback_reconcile_stale_gate_against_specific_intel` rules; the transcript-aware follow-up grounds post-interview notes in what was actually said. Full suite: **457 passed, 3 skipped**; `/audit-pii` clean over all changed public files.

---

## 2026-06-11: Scheduled-interview surfacing in standup/checkout, batched email pings, auto-backup, public-tree tidy

### Added
- **Scheduled events from the pipeline Next-Action now surface in `/standup` and `/checkout`** (`tools/todo_daily_metrics.py`, `tools/todos_summary.py`). Both rankers built Top-3 from todo due-dates + pipeline stage only, so an interview written into the pipeline **Next-Action** free text (not filed as a dated todo) was invisible to both — a next-day interview got missed. New `parse_upcoming_scheduled()` parses ISO and bare `M/D` dates out of the Next-Action column, filters to a 3-day window, flags true events (interview/screen/call/onsite/panel) via `is_event`, and handles the Dec→Jan year rollover. `todos_summary.py` (standup's script) imports the same parser so both consumers can't drift. `/checkout` Step 5a and `/standup` Step 2 pin any `is_event: true` entry to Top-3 slot #1. New `/checkout` Step 5b also reconciles outbound "reach out / apply" todos against recent networking touches to suppress redundant actions. 7 new tests in `tests/scripts/test_todo_daily_metrics.py`. Commit `b3c6371`.
- **Batched desktop ping for new job emails** (`tools/gmail_fetch.py`). Fires one macOS notification per fetch cycle when new job-search-tagged emails land, summarizing senders and prompting to run `/act`. Counts only emails newly written that cycle (not the `inbox/` backlog), so untriaged items don't re-nag every 15 minutes; quiet hours 21:00–08:00 suppress the ping while files still land. Best-effort, never raises. Commit `757a704`.
- **`/checkout` auto-backs-up private data at end of day** (new Step 7). Runs `tools/backup-data.sh` as a closing, non-blocking action so the private data snapshot pushes automatically each evening (via the overlay git-dir and remote named in the gitignored `tools/.private-backup.conf`; never touches the public repo). Surfaces a `Private backup: pushed/up-to-date/skipped` line and degrades gracefully on network/auth failure — a backup failure never aborts checkout. Replaces the prior manual-only backup. Commit `24abb04`.

### Changed
- **Housekeeping for the public tree** (no PII): moved stale/internal dev artifacts and doc snapshots out of the public repo into the private archive (`docs/archive/`, `framework/archive/resume-workflow.md`); genericized the LinkedIn-scanner fallback profile + rubric examples in `tools/linkedin-scanner/` (real profile still loads from gitignored `data/profile.md`); and dropped retired `notion_write.py` references from `CLAUDE.md`, `docs/CHANGELOG.md`, `docs/methodology.md`. Commits `4e0bb02`, `25ad7e0`.

### Origin
- Origin: a next-day interview sat in the pipeline Next-Action and was missed by both `/standup` and `/checkout` (`feedback_surface_scheduled_events_in_ranking`); a separate reach-out was re-surfaced after it had already been logged the day prior (`feedback_reconcile_stale_gate_against_specific_intel`). The backup auto-wire follows the 2026-06-11 private-repo reconcile making the overlay git-dir canonical; the tidy/genericize commits were prep for the public git-history sanitization pass.

---

## 2026-06-11: CV first-draft quality defaults promoted into the framework + /generate-cv

### Changed
- **`framework/application-workflow.md`**: new CV Quality Standards subsections — **Summary Discipline** (opener must be standable, not fluff, not metric-stuffed; no location in summary), **Skills Section Discipline** (sentence case not Title Case; strongest-first; cut generic-buzzword filler even when evidenced), **Length & One-Page Verification** (one-page default for the user; cut vague source-unbacked filler bullets, header-only entries OK). Added a **Render & verify** step to the CV Output Pipeline (render a PNG and Read it; count pages; rendercv layout gotchas: bare-year→"Jan YYYY", and the close/reopen-emphasis trick for stacked italic titles). Strengthened check #12 (skills format/filler), added checks **#19** (one page + PNG layout verification) and **#20** (summary + skills discipline) — now a 20-point checklist. Added a baseline-propagation Tailoring Rule (re-verify titles/labels/numbers against source, not a prior CV).
- **`.claude/skills/generate-cv/SKILL.md`**: Step 9b now renders a PNG; new **Step 9b-verify** (mandatory PNG layout + page-count check before presenting); Step 10b now **auto-applies the deep review's high-confidence objective fixes** (filler, skills, layout, one-page) and re-verifies, leaving the user only voice/judgment calls.

### Origin
- Origin: a CV for a recruiter-sourced role took ~10+ user rounds, almost all mechanical cleanup the deep review had already flagged (IBM filler, skills grouping/case, redundant summary location line, two-page length) plus layout guessed from markdown instead of a render. The user: "put it into the system so we don't have to do that again." Memories: `feedback_cv_first_draft_quality_defaults`, `feedback_cv_summary_must_be_standable`, `reference_rendercv_layout_tricks`, a role-title guard (title fix + source canonicalization).

---

## 2026-06-10: YouTube transcript fetcher, /analyze video branch, /prep-interview pipeline-advance, example persona refresh

### Added
- **`tools/fetch_transcript.py`** (+ `tests/scripts/test_fetch_transcript.py`): pulls a YouTube transcript plus title/author (oEmbed, no API key) and emits the `ExtractionBlock` JSON contract, caching a markdown copy to `data/source-transcripts/<video_id>.md`. Reusable by `/analyze`, `/reflect`, `/remember`. Optional dep `youtube-transcript-api>=1.2.0` (PEP 668: install `--user --break-system-packages`).

### Changed
- **`/analyze`**: the `video` source type is now live, wired to `fetch_transcript.py` (previously a documented stub).
- **`/prep-interview`**: on a confirmed, dated round it now advances the `data/job-pipeline.md` stage via `pipe_write.py` (new Step 7b), closing the gap where a pipeline read-consumer left the stage stale after prep. Origin: an executive screen with a target company.
- **Example data** (`examples/`): replaced the original DevOps-consultant demo persona ("Alex Chen", Berlin) with a San Francisco product-to-sales pivot persona ("Priya Anand"); regenerated the sample CV with the current RenderCV pipeline (`examples/output/sample-cv-priya-anand.yaml` + rendered PDF).

### Docs
- Swept `docs/methodology.md` architecture section: corrected the unit-test count (176 → 424), replaced the retired n8n automation description with the launchd job set, and refreshed the skill tree (27 → 33) and tools tree.
- Reconciled `README.md` (skill-count note), `docs/usage.md` (analyze video + prep-interview pipeline-advance), `docs/privacy.md` (gitignore table: `inbox/`, `memory/`), and `CLAUDE.md` (launchd + tool tables).

---

## 2026-06-08: /analyze skill, Daily Stoic pipeline, pipeline-staleness + friction-scan fixes

### Added
- **`/analyze` skill** (`.claude/skills/analyze/SKILL.md`): a user-invocable skill that takes a URL (research paper, GitHub repo, or article) and answers one question, "does this help the user's systems or his wisdom?" It is a critical teardown, not a summary. Pipeline: cheap triage with a stated bail reason before any full read; a common `ExtractionBlock` contract; an adaptive repo path (README + `gh` metadata first, shallow-clone + Explore-subagent code read only if it clears the relevance bar); and a mandatory non-empty "where it does NOT fit" carve-out so it never just cheerleads. Output to `output/analysis/MMDDYY-<slug>.md` plus a tight chat summary; routing is proposed, never auto-written. The `video` source type is a documented stub (parked transcript-fetcher todo). Built to `docs/superpowers/specs/2026-06-08-analyze-skill-design.md` via brainstorm to writing-plans to a subagent-driven build with spec + quality review; smoke-tested on one real paper, one real repo, and a triage-bail dud. Commits `5f1d8c4`, `80a4340`, merge `44ec711`.
- **Daily Stoic pipeline** (`tools/daily_stoic.py` + a `/standup` step): `--sync` / `--backfill` archive Daily Stoic meditation emails to `data/source-emails/daily-stoic/` (promo and digest subjects filtered out, a data-derived 28-kept / 15-dropped split on the seed corpus); `--mark-prompted` records which meditation `/standup` surfaced. `/standup` now distills a daily Stoic prompt from the latest meditation and logs it to `data/reflections/_stoic-prompts.md`; answering it in your own voice creates a normal dated reflection. Read-only Gmail, reusing the launchd `gmail_fetch` token and sanitizer; `sanitize_body` gained a backward-compatible `max_chars` kwarg. State in `tools/.daily_stoic_state.json` (gitignored). Merge `a5d1a4b`.
- **`/todo withdraw <item>` command**: marks an Active to-do as `Withdrawn <date>` (a withdrawal is not a completion), or corrects a row already mis-marked Completed. Pairs with the metrics fix below. Commit `9eb0b67`.

### Changed
- **`/debrief` now advances the job-pipeline stage** (new Step 9b). A real-interview debrief means the call happened, so it updates the `data/job-pipeline.md` row via `pipe_write.py` instead of leaving it reading "round scheduled." This was the source of phantom "prep needed" items in `/standup`: the debrief closed the prep todos but the pipeline row stayed stale, so standup re-surfaced it. Skipped for drills. Commit `0fbc2b1`.
- **`pipeline_staleness.py` parses the canonical `pipe_write.py` column schema** (Date Updated | Next Action | CV Used | Notes | URL) and now gates staleness flagging to active-pursuit stages by keyword, so backlog and closed rows (To Evaluate, To Apply, Deprioritized, Watch) are still counted in the distribution but never nagged. Commit `0fbc2b1`.

### Fixed
- **Stop-hook transcript scan now catches masked SHELL failures**, not just masked python tracebacks. A zsh `no matches found` (unmatched glob) or a BSD/GNU bad-flag error (`ls: illegal option`) whose non-zero exit was swallowed by a pipe (`| awk`) or an `|| echo` fallback read as exit 0, so it evaded both `PostToolUseFailure` and the python-masked path. New `is_masked_shell_failure` + `masked_shell_error_line` + a line-anchored `MASKED_SHELL_RE` in `tools/scan_transcript_failures.py`; the nature is the error line, not the whole output. Line-anchoring plus `EXCLUDE_SCRIPTS` keep the friction log's own table rows (which start with `|`) from false-positiving. 9 new tests + an end-to-end `scan()` smoke; full suite 401 passed / 3 skipped. Commit `77e51ef`.
- **`todo_daily_metrics.py` excludes Withdrawn rows** from completion-rate, streak, and velocity counts (a withdrawal is not a completion). Commit `0fbc2b1`.

### Docs
- Drift sweep across the user-facing docs: skill count 31 to 33 in README.md, CLAUDE.md, and usage.md (current-truth instances only; the Apr-May 2026 usage-audit line keeps its historical 31). Added `/analyze` and `/discover-companies` to the README Full Skill Catalog and the usage.md Skills Reference (both were shipped but undocumented in the guides). Documented `/todo withdraw`, the `/debrief` pipeline-advance, and the Daily Stoic standup prompt. Added `check_bare_python.py` and `check_changelog_currency.py` to the hook tables in README.md and usage.md (both were wired in `.claude/settings.json` but missing from the docs).

### Learned
- A defensively-written shell one-liner (`| awk`, `|| echo`, `2>/dev/null`) masks its own non-zero exit, so the friction auto-capture, which keys off a failure signal, never sees it. The structural fix mirrors the existing python-masked path: detect the error text by a line-anchored signature regardless of exit code. Three such errors this session were caught only by a manual friction-log append before the fix landed.

---

## 2026-06-08: todo_write positional-placeholder fix

### Fixed
- **`todo_write.py` rejected its own documented `--` placeholder.** `cmd_add` accepts a bare `--`/`-`/`""` as a "use default" sentinel for an omitted priority/due/notes, but the upfront flag guard rejected ANY `--`-prefixed token — so the `/todo` SKILL.md instruction to pass `--` always failed with `Unknown flag(s)`. Narrowed the guard to reject only `--word` kwarg-style flags (`len > 2`), leaving the bare `--`/`-` placeholder valid (resolving the cmd_add-vs-guard contradiction at the source); updated `/todo` SKILL.md to use a bare `-` placeholder; added `tests/scripts/test_todo_write_guard.py` (5 cases). Full suite 364 pass / 3 skip.

---

## 2026-06-05: Friction-log masked-failure auto-capture + heredoc-aware hook linting + changelog-currency hook + Gmail search CLI

### Added
- **`tools/check_changelog_currency.py`** (+ test): a Stop hook that WARNs when commits since the last `docs/CHANGELOG.md` edit have touched system surfaces (`tools/`, `.claude/skills/`, `framework/`, `.claude/settings.json`, `requirements.txt`) without a changelog update. Cursor-deduped to warn at most once per HEAD (not every turn); fail-open, never blocks. This is the structural promotion of the changelog-drift rule (REOPEN gate tripped after a 2nd same-day fire). Wired into the `Stop` hook array alongside `scan_transcript_failures.py`.
- **Masked-failure auto-capture in the friction-log Stop scan**: the scan only inspected `tool_results` with `is_error:true`, so a `python3 -c "..." 2>&1 | head` crash whose non-zero exit was swallowed by the pipe was never logged (the traceback was in the output but the exit code read 0). New `is_masked_python_failure` + `looks_like_python_crash` in `tools/scan_transcript_failures.py` catch `is_error:false` Bash results that ran python in command position and ended with an exception line; new `python_invoked` + non-stdlib import attribution in `tools/friction_surface.py` fix the surface (was junk `inline:os`) and `derive_nature` now strips the `Shell cwd was reset` harness footer. Smoke-validated on real transcripts (caught 5 genuine masked crashes while rejecting a 6-case false-positive class of commands that merely print a traceback as data). 72 friction tests pass. Commit `3f3b853`.
- **`tools/hook_command_lint.py`** (+ test): single shared source of `strip_literals` for command-detection hooks, now including heredoc-body stripping. Quoted-delimiter heredocs (`<<'EOF'`/`<<"EOF"`) stripped fully; unquoted (`<<EOF`) stripped only when the body holds no `$()`/backtick so a genuine `$(python …)` invocation is still caught. Commit `cfcb28e`.
- **Gmail read-only `--search` CLI**: arbitrary Gmail search (defaulting to the Job Search label) via the existing read-only launchd token. Commit `e19865b`.

### Changed
- **`check_bare_python.py` + `check_todo_write_kwargs.py`** now import the shared `strip_literals` and drop their duplicated copies — the duplication was the root cause of this hook family's 4th/5th false-positive fires (a fix landing in one copy, not the other). This closes the parked "2nd heredoc fire" REOPEN gate, which tripped when a `git commit -F - <<'EOF' … python … EOF` message body was wrongly blocked. `HOOK_AUTHORING.md` snippet updated to import the shared module (it had prescribed heredoc stripping in prose while its code did not implement it). Commit `cfcb28e`.

### Fixed
- **Pre-existing test-suite drift swept** (full suite now 359 passed / 3 skipped / 0 failed). Three tests were asserting old behavior against intentionally-evolved code: `test_remember_apply` (decisions now route to `data/decisions.md`, not a `## Decisions` section in notes.md — also fixed the stale routing docstring in `remember_apply.py`), `test_dossier_freshness` (staleness now defaults to pipeline-targeted dossiers; test opts into `--all-stale` for the date-threshold check), and `test_todo_daily_metrics` (`pipeline_snapshot` changed from a flat list to a categorized dict). The 3 linkedin-scanner tests now `pytest.importorskip("termcolor")` so a missing optional sub-tool dep skips cleanly instead of erroring collection.

### Learned
- The auto-capture net had a structural hole (pipe-masked exits) independent of the behavioral log-before-fix rule — surfaced when an inline-fixed `/ss` error went unlogged and the user had to ask twice. Smoke-testing on real transcripts, not unit reasoning, caught the masked-failure detector's false-positive class.
- The three "data drift" test failures were each actually a stale test against an intentional behavior change (return-type/routing/default change) — classified per-case rather than force-greened, confirming the code was correct and the tests lagged.

---

## 2026-06-04: Memory restructure prep (MEMORY.md overflow fix, planned not built)

### Added
- **MEMORY.md restructure plan + family-assignment tooling (prep; build parked to a dedicated session)**: `MEMORY.md` had grown to 235 lines / 88.7KB against the ~100-line / 24.4KB load budget, so the harness was silently truncating it. Diagnosed the root cause (a one-line-per-file index grows monotonically; the dir now holds 282 memory files) and locked the architecture: a curated sub-100-line hot set in `MEMORY.md`, with the 223 feedback rules consolidated into 13 mechanism-family framework docs (the `verification-umbrella.md` pattern, new docs under `framework/rule-families/`) plus thin per-type indexes for project/reference/user. Built three reusable scripts: `tools/memory_index_partition.py` (partition by type + classify each feedback rule's promotion tier from its `Current tier:` line), `tools/memory_family_assign.py` (first-pass keyword assignment to the 13 families), `tools/memory_family_finalize.py` (authoritative manual overrides + invariant check, all 223 files assigned). Cold-pickup handoff at `docs/memory-restructure-plan-2026-06-04.md`, final roster at `docs/memory-restructure-family-rosters.json`, rollback snapshot at `memory/MEMORY.backup-2026-06-04.md`. Commit `c3b9a93`.

### Learned
- The promotion backlog was essentially already clear: of 87 plain-behavioral rules, only about 2 had a genuine un-built tripped gate. The lever to get `MEMORY.md` under 100 lines is demote-already-promoted plus consolidate-families, not a promotion sweep.
- Parked the one genuinely hook-able should-promote (`check_replace_all_safety.py`, blocks substring-corrupting short `replace_all` Edits) as its own standalone to-do, independent of the restructure.

---

## 2026-06-03: /discover-companies skill (Exa Websets discovery layer) + Diataxis docs reorg

### Added
- **`/discover-companies` skill**: a new Exa Websets-backed discovery layer that surfaces net-new target companies and feeds `/scan-companies`. Scores each discovered company against the thesis with a geography hard-gate plus weighted stage / sector / keyword dimensions, lane-a/lane-b keyword presets derived from role-shape + goals, dedup, and slug generation. Built spec to plan to TDD (9 tasks). New `.claude/skills/discover-companies/SKILL.md`, `tools/webset_discover.py` (+ test), `tools/career_scanner/company_scorer.py` (+ test), version-controlled `data/discover-presets.yaml`, and the `exa-py` dependency in `requirements.txt`. Commits `ae895a8`, `d149018`, `8b3d128`, `709019c`, `2d90dd4`, `f94a033`, `4d98ac0`, `8170d96`, `de8efcb`, `a38b612`, `4680c35`, `737028c`.
- **Diataxis docs reorg**: added value / flows / getting-started / FAQ docs and reorganized `docs/` navigation around the Diataxis model. Commit `dd7e0d5`.

### Changed

---

## 2026-06-02: bare-python source fix + hook-authoring template, friction-log attribution, vault rename, /act dedup

### Added
- **`tools/HOOK_AUTHORING.md`**: a command-detection hook template (command-position regex, quote-stripping, clean/block tests, mandatory live smoke) so new hooks stop repeating the substring-vs-command-position blind spot.
- **`tools/audit_rule_violations.py`** (+ test): a greppable-rule violation auditor for back-propagating a newly-learned rule across existing artifacts.
- **`tools/check_bare_python.py`** (+ test): a PreToolUse hook blocking bare `python` at command position (not as a substring). Commits `50f261d`, `6dcf8f9`, `ca3c3f1`.

### Changed
- **Bare-python killed at the source**: swept the ~13 skill docs + tool docstrings that *prescribed* bare `python`, instead of only guarding the symptom with the hook. Commits `6dcf8f9`, `ca3c3f1`, `0abd757`.
- **Vault rename**: `00-inbox` to `00-voice-corpus-archive` across the spec and all references. Commit `a71f3f4`.
- **`/act` + dossier-freshness**: dedup already-categorized Gmail and scope dossier-freshness nudges to the active pipeline only. Commit `296bbe3`.
- **Docs archive**: moved completed handoff/audit docs to `docs/archive/`. Commit `14824d1`.

### Fixed
- **Outreach response-rate math + friction-log dedup**: corrected the outreach-pending calculation (was reporting ~93% for a true ~48%) and sharpened friction-log surface-keying so distinct frictions stop merging into a noise bucket. Commits `50f261d`, `e63f030`.
- **`check_todo_write_kwargs.py` quote-blindness**: command-position fix so the kwarg guard stops matching the token inside quoted strings. Commit `e63f030`.

---

## 2026-06-01: Longitudinal synthesis, relationship dossiers, checkout cascade, decisions/accomplishments logs

### Added
- **`/my-world` longitudinal three-axis synthesis**: daily orientation plus a gated synthesis pass over reflections, written to `data/reflections/_longitudinal.md`. New `tools/my_world_synthesis.py` (status + atomic append), gating logic with malformed-frontmatter warnings and marker insertion, and read-wiring into `/standup`, `/weekly-review`, and `/checkout` (T5). `/my-world deep` forces the synthesis pass. `/my-world` and `/reflect` are global commands in `~/.claude/commands/`, not project skills. Commits `ace6d7e`, `5331dd2`, `46a0366`, `2f68148`, `192407c`.
- **Per-person relationship dossiers (E2)**: `tools/person_write.py` plus a `data/people/<slug>.md` dossier format for active relationships. `/networking promote <name>` creates a dossier; the `/networking` view now shows dossier indicators and a promote suggestion for active contacts. Five read-consumers wired. Commit `5a20e9a`.
- **`/checkout` Granola debrief cascade (E3) + silent-failure probe (E6)**: checkout Step 4d surfaces un-debriefed calls from the day (propose-only, never auto-debriefs) and runs a probe at close to catch tracked items left in an unexpected state. Commit `dc3bddd`.
- **Decisions + accomplishments logs (E1/E4)**: append-only chronological logs `data/decisions.md` (strategic search decisions) and `data/accomplishments.md` (process wins), newest first. `/remember` routes `decision` and `accomplishment` captures to them; `/weekly-review` and `/standup` read them. Commit `c6e3422`.

### Changed
- **Research routing, Exa default sweep (E1)**: research subagents now default to Exa MCP (`web_search_exa` / `web_fetch_exa`) as primary retrieval, with web as a scoped cross-check. Commit `c6e3422`.
- **Additive-vs-pruning carve-out (E5)** and **MEMORY.md trim** (243 to 195 lines).
- **`fetch_source_email.py`**: untruncated source-email body fetch. Commit `d83c64e`.

---

## 2026-06-01: Verification framework, friction-capture system, McKinsey craft docs, skill hardenings

### Added
- **`framework/verification-umbrella.md` (M1)**: the Family L composite operating manual covering 20 verification-family rules across 5 mechanism clusters, the iron law (never assert state without this-session evidence), and the family-N tier-promotion procedure. Commit `9096706`.
- **Interview-prep-discipline canon + `/prep-interview` Family V wiring (M3)**: interview-prep methodology codified and wired into the prep skill. Commit `f43b71f`.
- **`framework/voice-pure-dictation.md` (M4)**: Family B + C8 mode triad for voice-pure dictation handling. Commit `b320f62`.
- **Read-state hook (M2)**: `tools/check_edit_after_mutation.py`, a PreToolUse guard on Edit/MultiEdit that warns when a file changed on disk since last read this session or was never read. Also friction-log dedup tooling and Phase-E queue reconciliation. Commit `3c00234`.
- **Friction-log transcript-capture system**: `tools/log_tool_failure.py` (PostToolUseFailure logger) + `tools/scan_transcript_failures.py` (Stop-hook transcript scan) + backfill, closing the gap where standard PostToolUse hooks never fire on tool errors. Commit `547da9b`.
- **McKinsey craft docs**: `framework/problem-solving-mckinsey.md` (7-step method), `framework/slide-craft-mckinsey.md` (visual synthesis), and an MBB case-flow doc. Commit `37c5290`.
- **PDF print-reassembly footer** on prep-doc PDFs, plus a mckinsey-slides pptx-export spec. Commit `d2c3ce9`.

### Changed
- **`/wispr` Step 4.7 topic-match gate**: explicit token-count gate before routing dictation to a topic. Commit `e44d48b`.
- **`/debrief` hardening**: Step 6b Signal Analysis (Tier-1 non-negotiable screen with gap surface) and Step 0.5 raw-Granola precondition hard gate. Commits `925c1c1`, `060e98d`.
- **`/apply` submission gate**: post-generation submission confirmation now gates the pipeline stage flip, so artifacts in `output/` never silently mark an application as Applied. Commit `108085c`.
- **Hook hardenings**: `check_todo_write_kwargs.py` PreToolUse hook blocks kwarg-style invocation of the atomic to-do writer (`718f5e1`); `check_email_via_skill.py` allowlist extended to `/follow-up`, `/cold-outreach`, `/cover-letter` (`f5f15a6`); friction-log chokepoint drops test-output false positives plus voice-anchor BLOCK patterns (`bc9e5fb`).

### Fixed
- **Voice reference**: added phrasings from a founder exchange and an Exemplar 5 rule. Commit `e5c3a3d`.

---

## 2026-05-28 — networking_followup respects explicit close markers

### Fixed
- **`tools/networking_followup.py`** — when the most-recent interaction entry's `**Follow-up:**` line is `—` or starts with `Closed`/`Resolved`, the contact is now marked closed instead of falling through to stale older entries. Caught a contact still surfacing as overdue 8 days after a 5/20 closeout. Total overdue follow-ups dropped from 17 → 7 (filtered five other contacts in addition to that one). Commit `6f8b1a7`.

---

## 2026-05-21 — Friction-log capture system + email Substance-Provenance Audit + weekly-review integration

### Added
- **`tools/friction_log.py` + `memory/friction-log.md`** — append-only ledger for small recurring errors that burn turns (commit `29019b0`). Auto-invoked from a PostToolUse Bash hook on script errors (commit `eae17cc`) plus a Stop hook scanning transcript JSONL at turn-end (Build B, commit `82306b7`). Occurrence ≥2 → auto-memory; ≥3 → structural patch. First production day captured 61 friction events that would otherwise have rotted.
- **`/draft-email`, `/follow-up`, `/cold-outreach` — Substance-Provenance Audit (Step 6b)** — every substantive sentence in a draft is labeled N (user-dictated) / C (user-corpus) / I (Claude-inferred from cited research) / G (Claude-generated). G-blocks fire in self-positioning / new-value-add / bridge / story / opener-referencing-recipient-work slots — drafting halts until the user supplies the spine. Catches voice corruption before it reaches the user as a fait accompli. Build A from the 5/21 lessons audit. Commit `55dc358`.
- **`/weekly-review` Step 5b** — audits friction-log for unpromoted entries during the weekly retro. Commit `6d40499`.

### Fixed
- **`tools/todo_write.py`** — rejects unknown `--flags` (e.g., `--priority`) at the arg parser instead of silently slot-shifting them into positional arguments. Promotion #3 after the rule fired three times in a session. Commit `744df6b`.

---

## 2026-05-19 — Exa promoted to primary retrieval, web as cross-check

### Changed
- **`/research-industry`, `/research-company`, multi-agent research patterns** — Exa MCP (`mcp__exa__web_search_exa`, `mcp__exa__web_fetch_exa`) is now primary retrieval for the 5 parallel research agents; WebSearch/WebFetch is preserved as a sixth dedicated cross-check agent. Pattern locked after A/B test on a target company's AI-native case research where Exa decisively beat web on primary-source reach (TechFundingNews, BusinessWire, Crunchbase exclusives) and paywall avoidance. Commit `5e8af4d`.
- **`.claude/settings.json`** — allowlisted Exa MCP tools for sub-agents so the parallel-research pattern works without permission prompts. Commit `a0a70da`.

---

## 2026-05-18 — Interview Live-Need Bridge (H4) + living-log voice-purity hook + Substack-triage automation + CEO/founder voice exemplar

### Added
- **Live-Need Bridge (H4) answering strategy** — `framework/answering-strategies/live-need-bridge.md` codifies the muscle of bridging an interviewer's stated live-need to the user's wedge in a 2-sentence move (a + b + c clauses). Wired into `/prep-interview` Step N as a mandatory drill before any onsite. Commits `c544dba`, `755b8e7`.
- **`/debrief` H4 binary** — Live-Need Bridge is now a binary scored field in every debrief, feeding the cross-call interview knowledge system M layer. Commit `755b8e7`.
- **`tools/check_living_log_purity.py` + PreToolUse hook** — blocks Write/Edit/MultiEdit on `data/garden-log.md`, `data/practice-log.md`, `data/coffee-log.md`, `data/farmers-market-log.md`. The sanctioned writer is `tools/living_log_append.py` only — preserves verbatim voice-purity, no agent paraphrasing. Commit `9ece82c`.
- **`tools/alirohde_nudge.py` + state file `tools/.alirohde_state.json` + launchd schedule** — daily 9:15 AM cheap-check on "Ali Rohde Jobs" Substack inbox; emits review-gated triage prompt when a new edition lands (otherwise no-op). Commit `0657c5a`.
- **`framework/voice-reference.md` Exemplar 5 — CEO/founder post-call thank-you** — canonical exemplar with 5 encoded anti-patterns (never grade their strategy back to them; no AI abstraction-preamble; peer-not-student callback; deferential close ≠ hedgy; subject = plain-warm not clever-hook). Sourced from 5 user-directed passes on a founder thank-you note. Commit `545924e`.

---

## 2026-05-14 — Verification hook stack + Granola/voice/Notion tooling + framework docs for personal-vs-job-OS architecture

### Added
- **Verification hook stack** (`tools/check_*.py`) — `check_edit_safety.py`, `check_email_via_skill.py`, `check_draft_voice.py`, and others — PreToolUse hooks that block bad writes structurally instead of relying on behavioral discipline. Commit `6503a59`.
- **Granola REST integration** — `tools/granola_cli.py` + `tools/granola_fetch.py` + `tools/granola_save.py` + launchd `granola-auto-debrief` plist (every 3 hrs). Auto-persists transcripts AND posts `<!-- voice: cloud-generated -->` debrief snippets to `data/inbox.md`. Calls classified as private are skipped. Commit `2c365a4`.
- **`/research-company` Agent 6 (Exa neural search)** — sixth research agent dedicated to Exa neural search, separate from the five Haiku agents (early pattern that became the 5/19 promotion). Commit `51cc569`.
- **`/wispr` skill (project-local override)** — Wispr Flow voice-dictation ingestion with the four-step date+framing anchor check (Step 4.5) for dated reflection files. Commit `7951114`.
- **Framework architecture docs** — `framework/personal-vs-job-os-architecture.md` (the personal vault relocation decision from 2026-05-04), `framework/two-tier-capture.md` (voice-pure tier + synthesis tier), `framework/overnight-queue-design.md` (sealed-aware background processing). Commit `7951114`.

### Changed
- **Skill rewires** — multiple skills rewired around the verification hook stack and the two-tier capture pattern. Commit `7951114`.

---

## 2026-05-12 — CV generation migrated to RenderCV pipeline

### Changed
- **`tools/projects_to_yaml.py` + `tools/cv_merge_theme.py` + `framework/cv-themes/tuck-mbb.yaml`** — CV generation migrated from `xhtml2pdf` (lossy, brittle on Unicode) to **RenderCV** (LaTeX-based, professional typography, theme system). `data/projects/*.md` is now the source-of-truth for experience entries — `projects_to_yaml.py` converts to RenderCV YAML stubs, `cv_merge_theme.py` composes content + theme into render-ready standalone YAML, `~/.local/bin/rendercv render` produces the PDF. Tuck/MBB theme is the project default. Reference YAML: `output/example-ventures/042826-cos-example.yaml`. Commit `09d3602`.

### Fixed
- **GMAIL-AUTH-FAILURE alert** — cleared stale auth alert + documented the RenderCV pipeline in CLAUDE.md. Commit `93d480b`.

---

## 2026-05-07 — Interview Knowledge System (M layer) + voice-reference reconciliation

### Added
- **Interview Knowledge System (M layer)** — `/debrief` and `/prep-interview` rewired around a cross-call knowledge layer: themes, hypotheses, anti-patterns, and signals propagate from one debrief into the prep doc for the next call. Spec at `docs/interview-knowledge-system-spec.md`. Plan at `docs/interview-knowledge-system-plan.md`. Commits `99224c0`, `738bf2e`, `9dd0e3c`.

### Changed
- **`framework/voice-reference.md`** — reconciled legacy `framework/style-guidelines.md` "the user's Voice" rules into voice-reference.md Section 3. KEEP rules became canonical (corpus-validated). DROP rules were factually contradicted by the corpus and removed (e.g., "close with Thanks not Best" was wrong — corpus is 59% `Best,\n<first name>`). Commit `d64892e`.

---

## 2026-05-04 — `/personal-todo` skill

### Added
- **`/personal-todo` skill + `tools/personal_todo_write.py`** — lightweight todo list for personal life (admin, household, family, finances, errands) scoped outside the job search. Sibling to `/todo` (job-search-scoped). Atomic write script. Commit `728d08f`.

---

## 2026-04-09 — Phase 03: Pipeline Dashboard (TUI) — `/dashboard` skill

### Added
- **`/dashboard` skill + Textual-based pipeline TUI** — stage-grouped tables with staleness flags, conversion funnel visualization, search/filter, sort toggles, keyboard navigation. Launches via `/dashboard` for a visual cross-section of the job pipeline outside the markdown surface. Commits `bc8c804`, `4f741c6`, `c2fc81d`.

### Fixed
- **Async handler races** — awaited `_rebuild_tables` in `on_mount` and action handlers; capped funnel rates at 100%. Commits `a792c3b`, `2413a9a`.

---

## 2026-04-09 — Phase 02: Browser-automation job discovery — `/scan-companies` skill

### Added
- **`/scan-companies` skill** — orchestrator that scans 45+ company career portals + job boards, parses postings via three ATS API parsers (Greenhouse, Lever, Ashby) + Playwright generic fallback, scores roles against profile/goals on four dimensions, dedups against pipeline. Daily launchd schedule `career-scan` writes new matches to `inbox/`. Commits `88775c3`, `13b284f`, `dddb0b0`, `30fbfd3`, `1ce8415`, `b50190d`, `07d34ed`.

---

## 2026-04-08 — Phase 01: Granola MCP integration + auto-debrief orchestrator

### Added
- **`/debrief` Granola MCP integration** — `/debrief` can now fetch transcripts directly from Granola via MCP, append intel to `data/company-notes/<slug>.md`, and run enhanced filler-tracking. Commit `3ce94ca`.
- **Auto-debrief orchestrator** — `tools/granola_fetch.py` (REST API client) + `tools/call_analyzer.py` (transcript analysis engine) + macOS n8n launcher script. Polls Granola every N minutes, auto-debriefs new transcripts, routes by meeting type. Commits `bf43a50`, `d3eafcd`, `78cf0a6`.

### Changed
- **`tools/granola_save.py`** — handles Granola's `Me:/Them:` transcript format correctly. Commit `ae441f5`.

---

## 2026-03-12 — Documentation cleanup and navigation index

### Added
- **`docs/README.md`** — navigation index mapping all documentation by audience (Claude, new users, design) and framework files by domain (application, interview, outreach, coaching, templates). The missing "which file do I read for X?" entry point.
- **`Last updated` headers** on 11 docs/framework files — enables the staleness-check logic in the global CLAUDE.md snippet (14-day threshold).

### Changed
- **`CLAUDE.md`** — trimmed Purpose section from 10-line lifecycle list to one-line pointer to README.md (saves ~200 tokens/session of duplicated content). Updated structure tree: added `coaching/` subdirectories (coached-answers, pressure-points, anti-pattern-tracker, progress-recruiter), changed `docs/` comment to point to new index.
- **`docs/privacy.md`** — added cross-reference to CLAUDE.md Profile Guard section under "What stays local."
- **`framework/outreach-guide.md`** — added precedence note: user-specific voice in `style-guidelines.md` overrides generic guidance here.
- **`docs/global-claude-md-snippet.md`** — added scope note: these are project-agnostic patterns; project-specific overrides live in `style-guidelines.md` and `CLAUDE.md`.

### Archived
- **`docs/phase2-handoff.md`** → `docs/archive/` — Phase 2 complete (commit `9791808`). No skills reference it.
- **`docs/research-skills-upgrade-summary.md`** → `docs/archive/` — Proposal doc; adopted parts already in CLAUDE.md research standards. Unadopted parts would contradict current standards.

---

## 2026-03-04 — Private local files

### Added
- Private local scripts and one private framework doc (gitignored).

---

## 2026-03-10 — Fix date logic bugs in standup preprocessing scripts

### Fixed
- **`networking_followup.py` — column mismatch bug:** Script read `cols[5]` as "Follow-Up Action" but the real Contacts table has 7 columns (`Name | Company | Role | Relationship | Added | Last Interaction | Email`) where `cols[5]` is Last Interaction (a date). This caused every contact's last interaction date to be parsed as a follow-up note — `infer_followup_date()` found a YYYY-MM-DD pattern and treated it as the due date, making contacts appear "overdue" the day after any interaction. **Symptom:** a contact showed "1 day overdue" on 2026-03-10 despite being emailed 2026-03-09 with a follow-up target of ~2026-03-16.
- **`networking_followup.py` — wrong data source:** Follow-up information lives in the Interaction Log section (`**Follow-up:**` lines under `### Name — Company`), not in the Contacts table. The script now reads follow-ups from the Interaction Log and uses the entry's `#### YYYY-MM-DD` date for relative inference (e.g., "next week" = entry_date + 7d). Contacts with no interaction log, `—` follow-ups, or "None required" follow-ups are skipped.
- **`outreach_pending.py` — no cross-reference for replies:** Script only read `outreach-log.md`. When a reply was logged via `networking_write.py log`, the outreach entry still showed "Sent" because the two data files were independent. Now cross-references `networking.md` Interaction Log: if a contact has an interaction dated *after* their outreach, the outreach is treated as "Replied". **Symptom:** a contact still showed "awaiting response" after their reply was logged.

### Added
- **`networking_write.py` — auto-update outreach-log.md on reply detection:** When `log` is called and the summary contains reply-signal keywords (replied, responded, call scheduled, meeting set, etc.), the most recent "Sent" entry for that contact in `outreach-log.md` is updated to "Replied". This is write-path reconciliation complementing the read-path cross-reference in `outreach_pending.py`.
- **4 new tests in `test_networking_followup.py`:** `test_most_recent_followup_used`, `test_none_required_followup_skipped`, `test_stale_contact_followup_bug_regression`, `test_dash_followup_skipped`
- **3 new tests in `test_outreach_pending.py`:** `test_cross_reference_networking_reply`, `test_cross_reference_no_later_interaction`, `test_cross_reference_no_networking_file`

### Changed
- **`test_networking_followup.py` rewritten:** All fixtures updated from the incorrect 6-column format (`Name | Company | Role | Relationship | Last Interaction | Follow-Up Action`) to the real 7-column format + Interaction Log sections. 6 tests → 9 tests.
- **Test count:** 165 → 176 (11 net new tests)

### Root Cause
Two scripts (`networking_followup.py` and `outreach_pending.py`) and the data model (`networking.md` Contacts table vs Interaction Log) drifted out of sync. The Contacts table schema changed when `networking_write.py` was built (Added + Email columns replaced Follow-Up Action), but the read scripts were never updated. The outreach-log.md ↔ networking.md data silo existed from inception — both were designed as independent stores with no cross-referencing.

---

## 2026-03-09 — Context trimming + memory hygiene

### Changed
- **`CLAUDE.md`** — trimmed from 396 → 196 lines (51% reduction, ~5,350 tokens saved per conversation):
  - Repository structure tree collapsed from 112 lines to 15 (top-level with brief descriptions)
  - "Working With This Repo" section (50 lines of user-facing docs) removed — `docs/usage.md` covers this
  - Answering Strategies expanded list collapsed to one sentence
  - Output file examples reduced from 7 to 3
  - Tools section condensed — kept gotchas and atomic write scripts, dropped per-script descriptions
- **`memory/MEMORY.md`** — trimmed from 157 → 66 lines (57% reduction, ~1,375 tokens saved per conversation). Archived resolved sections to `memory/archive-2026-03.md`.
- **`README.md`** — fixed "23 skills" → "27 skills" in architecture description; updated `tools/` description from "PDF conversion utilities" to "Python scripts: PDF, preprocessing, atomic writes, n8n automation"
- **`docs/methodology.md`** — added 5 missing preprocessing scripts to tools tree (`todo_daily_metrics.py`, `pipeline_staleness.py`, `outreach_pending.py`, `networking_followup.py`, `dossier_freshness.py`); added `memory/` directory to architecture tree; updated test count 137 → 165

### Added
- **`CLAUDE.md` "Memory Hygiene" section** — rules for when to archive vs keep entries in MEMORY.md (archive when: codebase is source of truth, leads resolved, features stable >2 weeks, reminders past date)
- **`memory/archive-2026-03.md`** — archived resolved sections: completed skill additions, output hierarchy migration, skills audit fixes, CV quality check sync, skill updates, a target company's research briefs, stale outreach notes, resolved search leads

### Removed (from MEMORY.md)
- n8n API key (security concern — should not be stored in auto-loaded memory)
- Stale "NEW" labels on established skills
- Completed migration notes (output hierarchy, skills audit fixes)
- Resolved lead context (two companies in the pipeline)

### Notes
- Combined token savings: ~6,725 tokens per conversation (~$0.10-0.20 saved per session at Opus rates)
- All information removed from CLAUDE.md either exists in `docs/usage.md` (user guide), is discoverable via Glob (file structure), or was redundant with section content that follows the tree
- Methodology test count updated from 137 (Phase 2 baseline) to 165 (current)

---

## 2026-03-04 — Extract application workflow framework

### Added
- **`framework/application-workflow.md`** — single source of truth for shared application standards. Contains 6 sections: Candidate Context Loading (with per-output-type table), Company Dossier Staleness Check, Tailoring Rules (incl. Keyword Pragmatism), CV Quality Standards (5 subsections), 16-point CV Quality Checks, and Cheat Sheet Structure (contents, quality rules, markdown template).

### Changed
- **`/generate-cv`** — replaced ~165 lines of inline rules with references to `framework/application-workflow.md`. Deleted Tailoring Rules section, CV Quality Standards section, Cheat Sheet Format template, and the "Future: Application Workflow Framework" TODO.
- **`/apply`** — replaced ~65 lines of inline rules with framework references. **Fixed two bugs:** (1) broken reference to `framework/style-guidelines.md` for Tailoring Rules/Quality Standards (that file doesn't contain those rules), now correctly points to `framework/application-workflow.md`; (2) candidate context loading was missing `data/goals.md` in the numbered list (now uses framework superset).
- **`/cover-letter`** — replaced candidate context loading and dossier staleness check with framework references (~15 lines saved). Cover letter quality gates remain inline (unique to this skill).
- **`CLAUDE.md`** — added `application-workflow.md` to framework/ listing; updated Resume Generation section description.

### Notes
- `/review-cv` and `/review-cv-deep` intentionally NOT modified — they operate from a reviewer perspective and don't share the same generation rules.
- This extraction was triggered by the TODO in generate-cv (line 349): "if the same rule needs to be updated in more than one skill at the same time" — which happened twice in the 2026-03-04 session (quality checks 9-16 sync and cover letter format sync).

---

## 2026-03-04 — Cover letter rewrite + /apply quality sync

### Changed
- **`/cover-letter` skill rewritten** — replaced generic 3-paragraph hook/value/close with research-backed **Problem-Solution format** (4 sections: Hook → Proof → Bridge → Close). Based on meta-analysis of 80+ cover letter studies showing Problem-Solution outperforms traditional formats. Key changes: leads with company's specific challenge, uniqueness test quality gate, resume separation test, ATS keyword weaving (3-5 terms), 250-350 word target.
- **`/apply` Step 7 updated** — cover letter section now uses the same Problem-Solution format as standalone `/cover-letter` skill.
- **`/apply` Step 6b synced with `/generate-cv`** — added quality checks 9-16 that were missing: date math validation, month-level dates for short/recent tenures, causal attribution check, skills evidence check, metric specificity, client engagement disambiguation, role progression in titles, jargon translation.

### Notes
- Cover letter research sources: Interview Guys meta-analysis (80+ studies), HBR 2025, Ask a Manager, Jobscan, Resume Genius (625 managers), MyPerfectResume (1,000+ seekers). Key stat: 94% of hiring managers say cover letters influence interview decisions; 90% of generic letters rejected.
- Both `/cover-letter` and `/apply` now enforce the same Problem-Solution structure and quality gates.

---

## 2026-03-01 — n8n background automation (4 workflows)

### Added
- **4 n8n workflows** built and active at http://localhost:5678 (`n8n start` via `tools/run_n8n.bat`):
  - **Gmail Fetch** (every 15 min) — runs `gmail_fetch.py --job-search-label`; replaces Windows Task Scheduler task
  - **Standup Cache Warm** (weekdays 8am) — runs `act_classify.py` + `pipeline_staleness.py` in parallel; writes pre-computed JSON to `tools/.cache/`
  - **Follow-up Nudge + Dossier Freshness** (daily 9am) — runs `n8n_outreach_nudge.py` + `n8n_dossier_nudge.py` in parallel; writes inbox items when overdue follow-ups or stale dossiers are found
  - **Weekly Review Reminder** (Friday 4pm) — runs `n8n_weekly_reminder.py`; writes `inbox/YYYYMMDD-weekly-review-reminder.md`
- **`tools/n8n_outreach_nudge.py`** — delegates to `outreach_pending.py`; writes inbox nudge if `awaiting_response_overdue` is non-empty
- **`tools/n8n_dossier_nudge.py`** — delegates to `dossier_freshness.py`; writes inbox nudge if `staleness_alerts` is non-empty
- **`tools/n8n_weekly_reminder.py`** — writes weekly review reminder to `inbox/`
- **`tools/run_n8n.bat`** — n8n startup script; sets `NODES_EXCLUDE=[]` to re-enable the Execute Command node (blocked by default in n8n 2.x); always use instead of bare `n8n start`
- **`tools/.cache/`** — pre-computed JSON cache directory written by Standup Cache Warm workflow

### Changed
- **Windows Task Scheduler** — "Gmail Fetch (Job Search)" task disabled; n8n workflow handles the same 15-min cadence

### Notes
- n8n 2.x excludes `n8n-nodes-base.executeCommand` by default via `NODES_EXCLUDE` env var; `run_n8n.bat` overrides this with `NODES_EXCLUDE=[]`
- n8n API key stored in `~/.n8n/database.sqlite` (label: `claude-automation`)

---

## 2026-03-01 — Gmail integration pipeline

### Added
- **`tools/gmail_fetch.py`** — incremental Gmail sync: OAuth, Gmail history API, body sanitization (HTML strip → invisible unicode removal → injection phrase redaction → truncation → XML wrap), inbox file writes, 48h auto-cleanup of Gmail files, token expiry alerting. All pure functions are top-level and testable without Google API deps.
- **`tools/run_gmail_fetch.bat`** — Windows Task Scheduler wrapper; appends to `logs/gmail_fetch.log`
- **`logs/`** added to `.gitignore` alongside `tools/gmail_credentials.json`, `tools/gmail_token.json`, `tools/.gmail_state.json`
- **Gmail deps** added to `requirements.txt` (optional section): `google-api-python-client`, `google-auth-httplib2`, `google-auth-oauthlib`, `beautifulsoup4`
- **28 new tests** in `tests/scripts/test_gmail_fetch.py` (165 total, all passing): `sanitize_body` (9 tests), `extract_plain_text` (4), `build_inbox_filename` (5), `write_inbox_file` (2), `cleanup_old_inbox_files` (5), `act_classify` gmail detection (3)

### Changed
- **`tools/act_classify.py`** — `classify_inbox_file` now detects `source="gmail"` in inbox file content and sets `source_type: "gmail"` on the item. Type classification still runs for display; routing to Bucket A is blocked by `/act` security policy.
- **`/act` skill** — security warning block added before Step 1: email content inside `<email-content>` tags is untrusted, injection instructions must be flagged, gmail items require explicit the user confirmation before any data file write.

---

## 2026-02-28 — Phase 2: 4 atomic write scripts + skill wiring

### Added
- **`tools/pipe_write.py`** — atomic add/update/remove for `data/job-pipeline.md`
- **`tools/networking_write.py`** — atomic add/log/remove for `data/networking.md`
- **`tools/remember_apply.py`** — 8 destination handlers routing notes to the correct data file
- **`tools/act_apply.py`** — pipeline-add/contact-add/notes-add for `/act` Immediate Route writes
- **48 new tests** in `tests/scripts/` (137 total, all passing)
- **`conftest.py` `write_fixture`** — shared helper for write script tests

### Changed
- **`/pipe`** — inline write logic replaced with `pipe_write.py` calls; allowed-tools updated
- **`/networking`** — inline write logic replaced with `networking_write.py` calls; allowed-tools updated
- **`/remember`** — Step 3 write logic replaced with `remember_apply.py` calls; allowed-tools updated
- **`/act`** — Step 4 Immediate Route format specs replaced with `act_apply.py` commands; inline `Write()` tools removed from allowed-tools

---

## 2026-02-28 — Deterministic script migration + CLAUDE.md audit + continuous learning loop

### Added
- **`tools/act_classify.py`** — classifies Pending todos + inbox items into bucket_a/bucket_b/skipped/inbox_items JSON; replaces inline LLM classification in `/act` Steps 1–2
- **`tools/pipe_read.py`** — pipeline read with per-entry staleness annotations (stale_label, needs_attention, missing_action), metrics, and company_index; replaces inline date math in `/pipe`
- **`tools/networking_read.py`** — contacts read with stale_contacts, pipeline_connections, interaction counts, and metrics; replaces inline stale detection in `/networking`
- **`tools/remember_classify.py`** — 8-priority rule engine: classifies note text into typed destinations[] with entity matching against networking/pipeline/dossier slugs; replaces classification table in `/remember`
- **24 new tests** in `tests/scripts/` covering all 4 new scripts (89 total, all passing)

### Changed
- **`/act`** — Steps 1–2 (75 lines of inline classification tables) replaced with `act_classify.py` call + JSON parse
- **`/pipe`** — Show command inline staleness math replaced with `pipe_read.py` JSON fields
- **`/networking`** — Show command inline stale detection + pipeline scan replaced with `networking_read.py`; `Edit(data/networking.md)` removed from allowed-tools
- **`/remember`** — Step 1 classification table replaced with `remember_classify.py` call
- **`CLAUDE.md`** — skill count corrected (20→27); LEGACY dirs removed from tree (deleted 2026-02-25); `/standup` + `/checkout` added to Ongoing Tracking; `/apply` added to Applications; all 9 preprocessing scripts listed in tools section
- **`memory/lessons.md`** — Section 2 back-populated with 8 the user's Voice patterns (all Promoted=Yes); closes the email correction loop
- **`docs/self-improving-data-framework.md`** — stale Note Routing and Longitudinal Logging entries updated to reflect `remember_classify.py`, `act_classify.py`, and `/checkout`
- **`docs/methodology.md`** — `/todo daily` replaced with `/checkout` in Daily Operations section

---

## 2026-02-28 — /critique-plan skill, /scan-contacts skill, todo_write.py, PDF + style fixes

### Added
- **`/critique-plan` skill** — six-agent plan critique + hybrid plan synthesis. Inserts a structured review step between Codex plan generation and Claude execution. Five analytical agents (completeness, risk/safety, codebase alignment, simplicity/scope, sequencing) run in parallel against the Codex plan; a sixth independent Claude planner receives only the stated goal (no Codex steps — no anchoring) to generate a clean-room plan. Synthesizes a diff table (Codex vs Claude) and an enhanced hybrid plan with all blockers resolved, gaps filled, and order corrected. Inline output only — no file written. Agents 1/2/3/6 use sonnet; agents 4/5 use haiku.
- **`/scan-contacts` skill** — LinkedIn contact scanner for a target company. Runs `tools/linkedin-scanner/scan.py` to fetch profiles, then ranks each contact on four dimensions: role proximity (hiring decision authority), education overlap, network connectedness, and industry fit. Outputs a ranked table and adds top contacts to `data/networking.md`.
- **`tools/todo_write.py`** — atomic mutation tool for `data/job-todos.md`. Handles `add`, `done`, `clear`, and `sync` without loading the full file into Claude's context. Outputs JSON. The `sync` command fast-paths out immediately if the pipeline Archived section is empty.

### Changed
- **`/todo` skill** — all mutation commands (add, done, clear, sync) now delegate to `tools/todo_write.py` via Bash. Direct file manipulation removed. Pipeline sync step rewritten to call `todo_write.py sync` instead of reading and rewriting the file manually.
- **`tools/md_to_pdf.py`** — major rewrite for 1-page CV output: switched from Helvetica to Calibri (registered via ReportLab TTFont from `C:/Windows/Fonts/`), tightened page margins (8mm/13mm), reduced line-height to 1.1, reduced body font-size to 8.5pt, tightened section spacing throughout.
- **`framework/style-guidelines.md`** — added the user's CV formatting preferences: no em dashes or en dashes (use hyphens everywhere), comma separators for skills lists (not dots or bullets).
- **`CLAUDE.md`** — added `todo_write.py` to repo structure listing; updated Write-Only Files section to specify that mutations must use `todo_write.py`; added `todo_write.py` usage examples to Tools & Environment section.
- **`.claude/settings.local.json`** — added pre-approved WebFetch domains (five event and target-company domains) and pre-approved Bash patterns (`git add:*`, `PYTHONIOENCODING=utf-8 python:*`).

### Tests added
- `tests/scripts/test_linkedin_scanner_parser.py` — unit tests for LinkedIn profile parser
- `tests/scripts/test_linkedin_scanner_scan.py` — integration tests for scan workflow
- `tests/scripts/test_linkedin_scanner_unit.py` — unit tests for scanner core
- `tests/skills/SCAN_CONTACTS_TESTING.md` — manual testing guide for `/scan-contacts`

### Files changed
- `.claude/skills/critique-plan/SKILL.md` — new
- `.claude/skills/scan-contacts/SKILL.md` — new
- `tools/todo_write.py` — new
- `tests/scripts/test_linkedin_scanner_parser.py`, `test_linkedin_scanner_scan.py`, `test_linkedin_scanner_unit.py` — new
- `tests/skills/SCAN_CONTACTS_TESTING.md` — new
- `.claude/skills/todo/SKILL.md` — mutation commands rewired to todo_write.py
- `tools/md_to_pdf.py` — major rewrite (Calibri, tight spacing)
- `framework/style-guidelines.md` — the user's CV formatting preferences added
- `CLAUDE.md` — todo_write.py docs added; Write-Only Files section updated
- `.claude/settings.local.json` — domain + bash permissions added

---

## 2026-02-26 — Edit tool safety: Write-only enforcement + PostToolUse hook

### Root cause
The Edit tool silently fails (returns success, no change) when `old_string` spans lines >~500 characters in markdown table files. No external linter is involved — this is intrinsic Edit tool behavior. Affected files: `data/job-todos.md` (543 chars max), `data/job-pipeline.md` (524 chars max), all `output/**/*.md` dossiers (up to 1,677 chars).

### Changed
- **7 skill `allowed-tools` fixes** — removed `Edit()` on risky files, keeping only `Write()`:
  - `todo/SKILL.md` — removed `Edit(data/job-todos.md)`
  - `pipe/SKILL.md` — removed `Edit(data/job-pipeline.md)`
  - `apply/SKILL.md` — removed `Edit(data/job-pipeline.md)`
  - `cover-letter/SKILL.md` — removed `Edit(data/job-pipeline.md)`
  - `generate-cv/SKILL.md` — removed `Edit(data/job-pipeline.md)`, `Edit(output/**)`
  - `remember/SKILL.md` — removed `Edit(data/job-pipeline.md)`, `Edit(output/**)`
  - `act/SKILL.md` — removed `Edit(data/job-todos.md)`, `Edit(data/job-pipeline.md)`, `Edit(output/**)`

### Added
- **`tools/check_edit_safety.py`** — PostToolUse hook script; warns when Edit is used on markdown files with rows >500 chars; hard-stops on known write-only files (`job-todos.md`, `job-pipeline.md`)
- **`.claude/settings.json`** — PostToolUse hook registration; triggers `check_edit_safety.py` after every Edit call on `.md` files

### Documented
- **`CLAUDE.md` Write-Only Files section** — lists the two affected data files and all output dossiers; explains the root cause; points to the hook

### Files changed
- `.claude/skills/todo/SKILL.md`, `pipe/SKILL.md`, `apply/SKILL.md`, `cover-letter/SKILL.md`, `generate-cv/SKILL.md`, `remember/SKILL.md`, `act/SKILL.md` — allowed-tools updated
- `tools/check_edit_safety.py` — new
- `.claude/settings.json` — new
- `CLAUDE.md` — Write-Only Files section added

---

## 2026-02-26 — /checkout + /apply skills, preprocessing scripts, token optimization

### Added
- **`/checkout` skill** — end-of-day close-out, bookend to `/standup`. Absorbs `/todo daily` entirely. Runs `todo_daily_metrics.py` to build today's snapshot, writes daily log entry, calculates streak/velocity, surfaces tomorrow's top 3 cross-referenced against the weekly review's Top 5 priorities.
- **`/apply` skill** — one-command apply bundle: fetches JD, runs CV generation logic, runs cover letter logic, and adds/updates the pipeline entry. Eliminates the 3-command apply flow.
- **5 preprocessing scripts** in `tools/` — each accepts `--target-date` and `--repo-root`, outputs JSON to stdout:
  - `todo_daily_metrics.py` — todos, daily log, pipeline snapshot, outreach, research, changelog (~2,300 tokens saved per `/checkout` run)
  - `pipeline_staleness.py` — per-stage staleness thresholds (Researching=7d, Applied=5d, Screening=5d, Interview=7d, Offer=3d)
  - `dossier_freshness.py` — detects dossiers by filename==parent pattern, classifies by freshness
  - `outreach_pending.py` — awaiting/overdue outreach, response rate calculation
  - `networking_followup.py` — infers follow-up due dates from free-text (next week, 3–5 biz days, explicit dates, default 14d)
- **28 pytest tests** in `tests/scripts/` — full coverage of all 5 scripts; `conftest.py` sets `PYTHONIOENCODING=utf-8` for Windows compatibility

### Changed
- **`/standup`** — Step 1 now runs `pipeline_staleness.py`, `outreach_pending.py`, `networking_followup.py` instead of reading 6 files and parsing manually; `allowed-tools` simplified to `Read(*)`
- **`/weekly-review`** — Steps 2/3/5 now use script JSON instead of manual file parsing; Step 1 calls 3 scripts + reads only 2 files; velocity (Step 4) reads from daily log (not raw todos); edge case note updated from `/todo daily` to `/checkout`
- **`/scan-jobs`** — Step 7b added: after scoring, surfaces shortlisted roles (≥80%) not already in pipeline and prompts to add them
- **`/todo`** — `daily` command removed; replaced with one-line redirect to `/checkout`
- **`prep-interview`, `generate-cv`, `cold-outreach`, `follow-up`** — inline stale dossier warning (>30 days old) with refresh suggestion; never blocks execution

### Files changed
- `.claude/skills/checkout/SKILL.md` — new
- `.claude/skills/apply/SKILL.md` — new
- `tools/todo_daily_metrics.py`, `pipeline_staleness.py`, `dossier_freshness.py`, `outreach_pending.py`, `networking_followup.py` — new
- `tests/scripts/conftest.py` + 5 test files — new
- `tests/skills/TESTING_CHECKLIST.md` — new
- `.claude/skills/standup/SKILL.md` — Step 1 rewritten, Step 2 analysis sections replaced with JSON refs
- `.claude/skills/weekly-review/SKILL.md` — Steps 1/2/3/5 rewritten; allowed-tools updated
- `.claude/skills/scan-jobs/SKILL.md` — Step 7b added
- `.claude/skills/todo/SKILL.md` — daily command removed
- `.claude/skills/prep-interview/SKILL.md`, `generate-cv/SKILL.md`, `cold-outreach/SKILL.md`, `follow-up/SKILL.md` — stale dossier warning added

---

## 2026-02-25 — Response tracking + lessons loop auto-promotion

### Added
- **Response tracking in `/follow-up`** — Step 1b inserted between Step 1 and Step 2 in Named Contact Mode. Before drafting, `/follow-up` now scans `data/outreach-log.md` for Drafted/Sent rows for this contact, asks "Did they reply?", and updates the Status column to `Replied` or `No reply`. The reply status flows into Step 3 to ensure the correct follow-up type is selected (e.g., a Nudge can't be chosen if they already replied).
- **Lessons loop auto-promotion in all outreach skills** — Step 0 added to `/cold-outreach`, `/follow-up`, and `/draft-email`. Before drafting, each skill scans `memory/lessons.md` Section 2 for patterns with Occurrences ≥ 2 AND Promoted = No, then prompts the user to promote them to `framework/style-guidelines.md`. Prevents the user's Voice rules from stagnating in lessons.md indefinitely.
- **Outreach reply routing in `/remember`** — New classification type: "Outreach reply" detected when a note mentions a person's name alongside reply-indicating words ("replied", "got back to me", "heard back from", etc.). Routes to `data/outreach-log.md` — updates the most recent Drafted/Sent row to `Replied`. Falls back to networking.md if no matching row found. Reply notes that also contain contact info write to both files.

### Files changed
- `.claude/skills/follow-up/SKILL.md` — added Step 1b (reply status check) + Step 3 reply_status routing note
- `.claude/skills/cold-outreach/SKILL.md` — added Step 0 (lessons promotion check)
- `.claude/skills/draft-email/SKILL.md` — added Step 0 (lessons promotion check)
- `.claude/skills/remember/SKILL.md` — added Outreach reply classification + Step 3 handler + two new examples

---

## 2026-02-25 — Self-improvement loop repairs + email tone clarity

### Bugs fixed
- **`memory/lessons.md` didn't exist** — the self-improvement loop defined in `CLAUDE.md` wrote corrections to this file, but it was never created. Any email/outreach edits since the loop was added had nowhere to land. File created with the correct two-section table structure (Section 1: general corrections; Section 2: email/outreach corrections with Occurrences + Promoted tracking).
- **`/draft-email` silently ignored the user's Voice** — `/cold-outreach` and `/follow-up` both loaded `framework/style-guidelines.md` for the user's voice patterns, but `/draft-email` Step 3 only loaded `outreach-guide.md`. Thank-you notes, status updates, and intro requests were drafted without the learned phrasing rules. Added `framework/style-guidelines.md` to `/draft-email` context loading.

### Improved
- **Disambiguation between the two tone sources** — both `framework/outreach-guide.md` and `framework/style-guidelines.md` contained tone guidance with no stated relationship. Added scope notes to each:
  - `outreach-guide.md` Tone Matching Protocol: marks it as HOW to calibrate tone from prior messages; directs agents to style-guidelines for WHAT the user sounds like.
  - `style-guidelines.md` the user's Voice: marked as the canonical source, precedence over outreach-guide when they conflict, fed by the lessons loop from `memory/lessons.md`.

### Files changed
- `memory/lessons.md` — created
- `.claude/skills/draft-email/SKILL.md` — added `framework/style-guidelines.md` to Step 3
- `framework/style-guidelines.md` — disambiguation header on the user's Voice section
- `framework/outreach-guide.md` — scope note on Tone Matching Protocol

---

## 2026-02-25 — the user's Voice guidelines + outreach skill wiring

- Added "the user's Voice — Outreach & Email" section to `framework/style-guidelines.md` with specific greetings, closings, phrasing patterns, and sentence-level rules derived from actual sent messages
- Wired the user's Voice into `/cold-outreach` and `/follow-up` skills

---

## 2026-02-25 — Company notes convention

- Added `data/company-notes/<slug>.md` as the standard location for personal company context (recruiter calls, video notes, call prep, observations)
- Wired into all generative skills: `/generate-cv`, `/cover-letter`, `/prep-interview`, `/cold-outreach`
- Added convention to `/remember` and `/act` so new observations are routed there automatically

---

## 2026-02-25 — Self-improvement loop

- Added Self-Improvement Loop section to `CLAUDE.md`: after any correction, open `memory/lessons.md`, add/update a row, promote to `framework/style-guidelines.md` when pattern hits 2+ occurrences

---

## 2026-02-25 — Output hierarchy migration

- Adopted company-first output structure: every named entity gets `output/<slug>/` subfolder
- Dossier file: `output/<slug>/<slug>.md` (no date prefix — canonical, in-place versioned)
- All other artifacts inside the folder use `MMDDYY` date prefix
- Updated `/generate-cv`, `/cover-letter`, `/prep-interview`, `/cold-outreach`, `/follow-up`, `/draft-email`, `/research-industry`
- Removed legacy `data/company-research/` and `data/industry-research/` references from all skills

---

## 2026-02-25 — Skill audit fixes (8 bugs)

- `allowed-tools` glob depth: switched from `*` to `**` for subdirectory writes across all output-writing skills
- `Edit(data/job-todos.md)` removed from 7 skills — linter reverts Edit changes on this file; only `Write` works
- Dossier read path standardized to `output/<slug>/<slug>.md` across all skills
- `/prep-interview` missing `Write(data/job-todos.md)` added
- `/import-cv` Step 5 had wrong command name (`/onboard` → `/import-cv`)

---

## 2026-02-24 — New skills: `/setup-goals`, `/cover-letter`

- `/setup-goals` — identity-aware goals bootstrapper; reads `professional-identity.md`, derives what it can, asks only the missing fields, writes `data/goals.md`
- `/cover-letter` — 3-paragraph cover letter (hook → value bridge → close with ask); saves to `output/<company-slug>/MMDDYY-cover-letter.md`, syncs pipeline
- `framework/templates/goals.md` slimmed: removed Priority Stack, Industries, Non-Negotiables (those live in `professional-identity.md`)

---

## 2026-02-24 — Profile guard

- Added hard prerequisite check before all generative and research skills: both `data/profile.md` and `data/goals.md` must exist and contain real content before proceeding
- Skills affected: `/generate-cv`, `/research-company`, `/research-industry`, `/prep-interview`, `/cold-outreach`, `/follow-up`, `/draft-email`, `/voice-export`, `/extract-identity`, `/review-cv`, `/review-cv-deep`, `/weekly-review`, `/scan-jobs`, `/standup`

---

## 2026-02-24 — Research quality standards

- Added Executive Summary + BLUF-per-section to all research dossiers
- Added evidence quality tiers (A/B/C), confidence tags, contradiction handling, and freshness rules
- Added Evidence Summary Table and contradiction audit as mandatory output sections in `/research-company` and `/research-industry`
- Added refresh behavior: if dossier exists and is fresh, offer "view existing" or "refresh"

---

## 2026-02-23 — `/standup` skill

- Morning briefing: reads goals/pipeline/todos/outreach/networking in parallel, outputs daily brief + one suggested action

---

## 2026-02-23 — Scope expansion

- Expanded `CLAUDE.md` from interview coach to full job search operating system
- Added pipeline tracking, outreach, networking, weekly reviews, and research workflows
- Added `/generate-cv`, `/prep-interview`, `/weekly-review` skills
