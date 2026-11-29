# Tools Reference

Lookup tables moved out of `CLAUDE.md` on 2026-08-13, verbatim, when that file was 1.38x over
its 40KB always-loaded budget. Nothing here was reworded in the move.

**Read this before invoking any `tools/*.py` script**, before touching `tools/launchd/`, or when
a gitignored private config file appears to be missing.

**What deliberately did NOT move, and still lives in `CLAUDE.md`:** the `PYTHONIOENCODING=utf-8`
requirement on every script, and the prohibition on creating/truncating/`touch`ing files in
`tools/launchd/logs/` from a Claude Code Bash call. Those are prohibitions with destructive
failure modes, not lookups, so they stay in the always-loaded tier even though they sit beside
these tables.

## Atomic write scripts

**Atomic write scripts** (return JSON):

| Script | Purpose |
|---|---|
| `md_table.py` | **Library, not an entry point.** The shared table mechanism the writers below import: `read_file`, `write_atomic` (sibling temp file + rename), `out_ok`/`out_error`, `is_sep_row`, `parse_cols`, regex `find_section`, and `table_insert_pos(lines, start, end, is_data_row)`. Which rows count as data is each writer's own `is_data_row`. Until 2026-10-21 these were copied into up to eleven tools; the todo writers still keep their own `read_file`, exact-match `find_section` and code-less `out_error` on purpose. |
| `todo_write.py` | add/done/withdraw/supersede/clear/sync/**audit**/**rotate** `data/job-todos.md` (**`rotate <fragment> --due YYYY-MM-DD`** closes a recurring row and recreates it in one verified write; **`done` refuses a recurring row**, live or stranded under `## Completed`, and points to `rotate`, while `withdraw` still retires one; `supersede <prefix>` withdraws all open rows matching a prefix — keeps one live follow-up per contact; **`audit`** is read-only and reports MISFILED ROWS: rows sitting under `## Completed` while still marked Pending, which are invisible to `done`/`update` and to anyone reading the Active list, yet still counted Pending by `todo_daily_metrics.py`. 18 existed on 2026-08-17). **Every mutation is round-trip verified** — after the write, `save_lines` re-reads the file with `todo_daily_metrics.section_row_counts` (the downstream consumer) and rolls back if the reader sees a different row count or a missing section. **`add` and `update` refuse a weekday/date pair whose weekday is wrong** ("Mon 3/17" when 3/17 is a Tuesday), using `find_mismatches` from `check_draft_weekday.py`, so drafts and to-dos share one parser. |
| `pipe_write.py` | add/update/**note**/remove `data/job-pipeline.md` (`--repo-root .` before subcommand), the only writer of that table; every cell goes through `sanitize_cell`, so a `\|` in a value cannot add a column. `add` takes `--notes` and `--next-action`. `note <company> --append T [--role R]` changes only the Notes cell (Stage and Date Updated are kept, so `day_check` does not count a note as a pipeline move), looks in Active then Archived, and refuses a row with more than 8 cells (`malformed_row`), as `update` and `remove` do. `remove --stage Withdrawn\|Rejected\|Accepted` archives under the REAL terminal stage; default `Withdrawn` records a rejection as a withdrawal, which inverts the fact. `update --notes-append X` / `--notes-prepend X` add to Notes (both may be combined; either with `--notes` is refused); `--notes` replaces it, re-appends any `[fit-reason ...]` tag the new text dropped, and returns `previous_notes` so the caller sees what it replaced |
| `networking_write.py` | add/**update**/log/remove `data/networking.md`. `add` takes `--email`; `update <name>` changes only the fields passed (never `Added`) and rewrites the Interaction Log header when `--company` changes, so use it instead of remove+re-add, which leaves an `[ARCHIVED]` stub. `log` requires `--direction in|out|both|none` and never guesses it from the summary: `in` writes the type as `<type> (inbound)` and flips the contact's newest open (Drafted/Sent) `data/outreach-log.md` row to `Replied` (through `outreach_status.set_latest_open`), `out` writes `<type> (outbound)`, `both` writes `<type> (two-way)` (one entry with a message each way; counts as a reply and a send, and flips), and `none` leaves the type plain. Only `in` and `both` flip. The suffix is read and written by `reply_classify.direction()` / `base_type()` / `with_direction()`. `log --followup` refuses a wrong weekday/date pair, like `todo_write`, adds a follow-up to-do and reports `todo_added`; `--no-todo` skips the to-do. **One reply is logged once (PR #19):** `log` refuses a second reply while the contact's newest directional entry is a reply with no message from Nick after it, with code `possible_duplicate_reply` naming the existing entry; `--new-reply` logs a genuinely new message. `--check` runs every check the log would run (roster, duplicate reply, capture) and writes nothing. `--capture <id>` (requires `--direction none`) links a draft's entry to its `draft_capture` id; `mark-sent <name> --date --type --summary [--undo]` marks that entry `(outbound)` when `draft_capture.py confirm` confirms the send. `log` and `mark-sent` hold a lock on `networking.md` from read to save; a lock held past 30 s is refused with code `locked`, nothing written |
| `records_lookup.py` | **Use this, not an ad-hoc grep, to answer "is this person or company in my records?"** `records_lookup.py "north wind" ["Jordan Lee" ...] [--deep] [--repo-root .]`. Matching ignores case, spaces and punctuation on both sides, folds accents and ligatures, and uses no regex. Default scope: roster, pipeline, to-dos, inbox, outreach log, person dossiers, company and industry notes, output folder names, company dossiers; `--deep` adds every `.md` under `output/`, `coaching/`, `inbox/`. Never searches the sealed folder, by name or through a symlink. Exit 0 hit / 1 no hit / 2 unusable term. Hits are typed (`line` or `folder`); a file reached twice or through a symlink is counted once. **Quote `citable_claim` when reporting a negative**: it lists exactly which sources were searched, with file counts, and flags any missing core source; nothing outside that list was searched. Added 2026-10-09. |
| `remember_apply.py` | route notes to 11 destinations. A `contact_note` needs `"direction": in/out/both/none` (asked by /remember when `remember_classify.py` returns `direction_needed`); it writes the type `remember (inbound)` / `(outbound)` / `(two-way)` / `remember`, and `in` and `both` also set the newest open outreach row to `Replied` through `outreach_status.set_latest_open` |
| `networking_direction_backfill.py` | **retired 2026-11-04, in git at 162260f9** (deleted by PR #17 after it was applied on 2026-11-02). Was a one-off, 2026-10-30: labels each existing `data/networking.md` interaction `(inbound)`/`(outbound)` from the verdict the old summary rules gave it. `plan --classifier <file holding git show dfccc00:tools/reply_classify.py>` writes a review file and a plan and touches no data; `apply --plan P --approved` refuses unless the file's sha256 and the acceptance check (0 verdict changes) hold, backs up, and writes atomically |
| `gmail_fetch.py` | Incremental Gmail sync → `inbox/` (the launchd path), plus read-only modes. **`--search "<query>"` is the reflex for reading any specific email** (full Gmail syntax; `--all-mail` widens past the Job Search label, `--body` prints plain text, `--max N` caps at 25). **`--all-mail` includes DRAFTS, so it is not a send record.** A draft hit carries a `From:`, `Date:`, `Subject:` and `Snippet:` exactly like a sent message; on 2026-09-02 an abandoned draft was read as a second email delivered to a recipient. Every hit now prints a `Mailbox:` line (`DRAFT - NOT SENT` / `SENT` / `INBOX` / `SPAM` / `TRASH`) — read it, or scope the query with `in:sent`, before any claim that a message was sent. See `memory/feedback_draft_archive_is_not_proof_of_send.md`. **There is no empty-query listing mode** — to enumerate a label read-only use `--backfill --label-id <ID> --max N --dry-run`, which prints `[dry-run] Would write:` plus a preview per message, creates no files, and leaves `historyId` untouched. Since 2026-08-19 an empty or whitespace value on `--search` / `--label-id` / `--since` / `--inbox-dir` / `--state-file` **exits 2**; before that `--search ""` was falsy, skipped the read-only branch, and fell through to the SYNC, which writes files and advances state. `--repo-root` also resolves the OAuth token, so pointing it at a scratch dir fails on "No token found" — redirect output with `--inbox-dir` instead. **`--list-labels`** prints every Gmail label as JSON (read-only, refused together with `--auth`); the Gmail MCP `list_labels` read is blocked in favor of it. **The sync is safe to rerun after a kill**: an expired history cursor recovers mail since the last run's start minus 1 hour (capped at 30 days, 7 with no recorded run), a message already written (by Gmail id) is skipped, and state and inbox files are written to a temp file and renamed |
| `calendar_fetch.py` | Read-only list of upcoming Google Calendar events as JSON (`--days N`, `--calendar ID`, repeatable). Own token (`tools/calendar_token.json`, gitignored, 0600) with the `calendar.readonly` scope only; one-time `--auth` reuses the Gmail OAuth client. Titles and locations go through the Gmail sanitizer; descriptions and attendees are never output. An event Google marks private or confidential, or whose location, description or meeting link names a host listed in the gitignored `tools/.private-calendar-domains.txt`, prints as `Private appointment` with its times only; the output's `private_hosts_configured` says whether that list was found. A refusal from Google prints one `ERROR:` line and exits 1. The calendar connector's read tools are blocked in favor of this |
| `calendar_write.py` | `create` / `update EVENT_ID` / `delete EVENT_ID` for one event, each with explicit flags (`--title --start --end [--location] [--attendee ...] [--calendar] [--timezone]`). Own token (`tools/calendar_write_token.json`, gitignored, 0600) with the `calendar.events.owned` scope only; one-time `--auth`. **Nothing is sent until Nick approves that exact request**: a dialog shows the event and invitees, then a Touch ID signature over the request must verify (shared mechanism: `calendar_approval.py`). Exit 2 for no approval or bad arguments, exit 1 if Google refuses. Invitations go out only when `--attendee` is given (`sendUpdates=all`, and the dialog says so); otherwise `none`, including for delete. Every decision is logged by hash only. The token on disk is the capability: the gate covers this tool, not the file |
| `daily_stoic.py` | `--sync`/`--backfill` archive Daily Stoic meditations to `data/source-emails/daily-stoic/` (promo/digest filtered, 28 kept / 15 dropped on the seed corpus); `--mark-prompted <id>` records standup prompts. State: `tools/.daily_stoic_state.json`. Read-only Gmail; reuses gmail_fetch auth + sanitizer. |
| `act_apply.py` | pipeline-add / contact-add / notes-add / company-note-add / **target-add** / **target-reject** for inbox routing (`--repo-root`/`--dry-run` go BEFORE the subcommand). `pipeline-add` and `contact-add` call the table owners (`pipe_write.py add`; `networking_write.py add`, then `log --direction none --no-todo`) by subprocess and relay their JSON. The target-* pair writes `data/scan-targets.yaml` at the TEXT level (never re-serialises, which would strip its hand-written comments) and validates the result, rolling back on corruption. `target-reject` records declines so `agent_collect.py` stops re-proposing them |
| `person_write.py` | `create` (scaffold a `data/people/<slug>.md` dossier, idempotent) / `add-entry` (atomic newest-first dated append to commitments/owed/touchpoints) / `list`. `--repo-root` before subcommand. See `/networking promote`. |
| `projects_to_yaml.py` | `data/projects/*.md` → RenderCV experience YAML stubs (source-of-truth for CV experience entries) |
| `cv_merge_theme.py` | compose CV content YAML with `framework/cv-themes/tuck-mbb.yaml` → render-ready, standalone CV YAML. Deletes the previous `--out` file before any step that can fail, so a failed merge cannot leave stale content for RenderCV to render |
| `md_to_pdf_doc.py` | prep-doc PDFs (cheat sheets, dossiers, prep packages) via weasyprint — Georgia, multi-page |
| `convert_pdfs.py` | extract text from PDFs in `files/` |
| `fetch_transcript.py` | YouTube transcript + oEmbed metadata → ExtractionBlock JSON; caches markdown to `data/source-transcripts/<id>.md`. Used by `/analyze` video branch. Dep: `youtube-transcript-api`. |
| `agent_discover.py` | on-demand company/people discovery via the **Exa Agent API** (structured `output_schema` + citations). `--preset`/`--query`, `--entity company\|person`, `--effort`, `--async`/`--collect`. Reads `data/discover-presets.yaml`; company results scored by `company_scorer`. Engine: `agent_core.py`. (Replaces the retired Websets path `webset_discover.py` — Websets 401s for this account + is deprecating.) |
| `agent_collect.py` | launchd collector: re-runs each `monitor:`-flagged preset's Agent query, dedups vs known targets, every pipeline company (open or closed, via `pipeline_reconcile`; near-name matches are kept and marked) and a per-preset seen-set (`tools/.agent_seen.json`), writes new review-gated proposals to `data/inbox.md`, and marks them seen only after the write succeeds. Takes `--today YYYY-MM-DD`. |
| `inbox_census.py` | Comment-span-aware census of `data/inbox.md`. The ORACLE every later inbox step asserts against, and the only figure that does not come from the code under test. A naive `## ` scan miscounts: a 372-line HTML comment hides headers. `--write` pins the result plus a source sha256. Aborts on unbalanced comment markers or a zero-header parse |
| `inbox_lock.py` | Advisory lock around `data/inbox.md` so concurrent writers (launchd collectors + interactive skills) cannot interleave a partial block. |
| `ledger_diff.py` | Diffs a meeting's commitment ledger against the prior call: what was kept, dropped, or newly promised. Consumed by `/meeting`. |
| `pipeline_reconcile.py` | **Read-only.** Takes company names (argv or stdin) and reports which are already in `data/job-pipeline.md` and on which rows: `active_pipeline` / `terminal_history_only` / `mixed_history` / `ambiguous_name` / `not_found`. `--format markdown` emits a block to paste straight into a dossier. **Exit 1 = at least one name is already tracked; exit 2 = the pipeline could not be read, which is NOT an all-clear.** Built because a research agent reasons from the public web and cannot see the pipeline, so a closed company looks identical to a fresh lead — it reached Nick ranked #1 twice (2026-09-08, 2026-09-14). Mandatory step in `/research-company` 4b and `/discover-companies` 3; `/apply` inherits it by delegation. **It reports, it never suppresses**: a `terminal_history_only` company stays visible under "previously closed — reconsider?", and `mixed_history` is labelled do-not-exclude, because silently dropping a company worth re-approaching trades this defect for a worse and less visible one. **Only normalized-exact resolves automatically** — containment and similarity route to `ambiguous` for a human, since `normalize_name` already folds `Acme Co.`/`Acme Co` while containment would merge genuinely distinct companies (three such pairs exist in live data). Reuses `pipe_read.parse_all_rows` + `stage_vocab` + `name_dedup`; deliberately **not** `career_scanner/dedup.py`, whose `load_pipeline_entries` returns only `active_entries` — the exact complement of the rows this needs, so reusing it would return zero matches and look clean. |
| `hook_trace.py` | Shared rotating trace-log writer for the auto-capture hooks (`log_tool_failure.py`, `scan_transcript_failures.py`). Caps `tools/.hook-trace.log` at 256KB + one rotated generation. Library, not an entry point. |
| `mutation_check.py` | Deterministic mutation testing: breaks the code on purpose and reports whether any test dies. Classifies each kill as `assertion` (a test checked a value), `error` (a WEAK kill, observed only by crashing), or `unknown` (unparseable, never counted as weak). A `timeout` is neither a kill nor a survivor: the mutant went unmeasured. Also statically flags assertion-free and tautological tests. `--isolation` runs each test file alone; `--strict` fails on weak kills. **Refuses to mutate itself** and keeps a sidecar backup — it rewrites live source, and on 2026-08-19 a self-run corrupted two bystander files. A MANUAL instrument, NOT a gate. **Inside a Claude session and outside a linked worktree it refuses to mutate a currently wired hook** (or `hook_runtime.py` / `shell_tokens.py`), because a live session runs the broken copy on its next tool call; `--allow-live-wired` overrides, a linked worktree is preferred. Inside a session, `hook_runtime.py` also requires an explicit `--tests`. To wait for another run, use `--wait N` or `stranded_backups()`, never a process-name grep, which matches the polling shell itself. `--in-worktree` runs in a throwaway linked worktree made from HEAD, also when called from inside a linked worktree (then from that worktree's HEAD; before 2026-11-16 it was silently ignored there and mutated the caller's tree in place). It refuses if the target or its mapped tests have uncommitted changes; `--max-hours N` stops starting mutants and reports the rest as unfinished, status `incomplete`, exit 2. **Diff scope by default (PR #20):** only mutants on lines changed against `--base` (default: merge-base of HEAD and origin/main; uncommitted edits count) run; `--whole-file` runs every mutant, and the overnight sweep (`MUTATION_SWEEP_ACTIVE`) stays whole-file. An ADDED test function extends the scope to the target lines it executes. An edited, removed or renamed test, any file deleted under `tests/`, an unmapped test file changed other than by appending tests, any `conftest.py` or pytest config, or a changed helper a mapped test uses widens the scope to the whole file; the reason is in `scope.reason`. Opt-in, off by default: `--line-map` (per-line test selection) and `--cache` (verdict cache in `.mutation-cache/`; its key has known gaps, so it is not defaulted on); `--no-line-map` and `--no-cache` turn them off. |
| `mutation_sweep.py` | Runs `mutation_check.py` across the whole tool corpus and banks one JSON line per tool. **Serial on purpose** — the engine rewrites its target in place, so two runs in one tree corrupt each other; parallelism means one git worktree per runner, never one tree. **Resumable**: banked tools are skipped, so a kill or reboot costs at most the tool in flight. A timeout or unparseable result is recorded `UNAUDITED_*`, never as zero survivors — an empty scan is not a clean one. `--targets` rebuilds the list and runs no mutations. Selection does NOT consult `mutation-allow.json` (it is per-MUTANT and honoured by `mutation_check.py`); excluding whole tools there had silently removed 9 from the corpus, including the public-repo PII hook. Per-tool cap 120 min, and a timed-out tool is repaired before the next starts — SIGKILL cannot be caught, so one timeout used to leave a mutated file that poisoned 41 later results. Self-excludes (it executes from that file), as does `mutation_check.py`; both are recorded `mutants: -1` so the accounting still names them. **While it runs the tree is unsafe for ordinary work** — one `tools/*.py` is mutated at any instant and skills that shell out would run the mutant against real data. See `docs/mutation-baseline-runbook.md` |
| `mutation_self.py` | A tool-made mutation record for `tools/mutation_check.py` itself, which refuses to mutate the file it runs from (also under `--in-worktree`). `run --branch B --base REF --tests ...` makes two detached checkouts of the branch tip: the engine's copy of `mutation_check.py` (checked byte-for-byte against the blob at `--engine-ref`, default the tip) mutates the other checkout's copy, with `MUTATION_REPO_ROOT` and cwd on the target checkout and a private `MUTATION_BACKUP_DIR` under the trees dir (outside the main checkout, whose paths the engine scrubs from its test subprocesses). Git calls drop `GIT_*`. Refuses `self_target` when the engine could be the file it mutates, and `target_tree_not_detached` for a branch's own worktree, so a frozen branch's tree never changes. Keeps the engine's stdout verbatim as `run.json` with a `manifest.json` of hashes, then records through S1's `design_checklist.py mutation-record` (`--writer`, default its brief-fields-1128 worktree path). Recording refuses a `run.json` edited after the run (`run_json_modified`), any `kind: hand-mutation` JSON, a `--list` run directory, an engine status other than ok (a survivors refusal carries the survivor list), and an unrestored target or a stranded `*.mutation_backup`. `--list` enumerates mutants and records nothing; `--no-record` then `record --run-dir D` splits the two steps. Run directories default to `output/analysis/mutation-self/`. Limit: the manifest is a plain file, so an edit that also rewrites its hash gets past the hash check; the writer's own checks still apply. |
| `job_quiesce.py` | Unloads every `com.nickmagnuson.jobsearch.*` launchd job for the duration of a mutation sweep and restores exactly the ones that were up. **Not a general-purpose tool — it is the sweep's own restore path**, which is why `mutation_sweep.build_targets` refuses to mutate it (`RUNNER_DEPENDENCIES`): a SIGKILL mid-mutation would leave the NEXT run importing a mutated restorer at startup. The guard cannot live inside the scheduled tools themselves, because mutating a guard's own `if` is what the sweep does. Marker file records what went down BEFORE the first bootout; a failed restore KEEPS the marker so the next sweep or the 08:00 `check_automation_health.py` retries. Restore by hand: `bash tools/launchd/install.sh install`. |
| `mutation_report.py` | Turns a sweep into the ranked worst-first survivor map. **States coverage FIRST and names every unmeasured tool**, so a partial run cannot read as a complete one — the failure it guards is real here, where a scan of 64 of 883 files was once reported as a corpus-wide percentage. Every ratio prints its denominator and how that denominator was obtained. `UNAUDITED_*` rows are excluded from all totals and listed separately. Also reports the crash-only kill share per tool: few survivors plus mostly crash kills is not a well-tested tool, just one that crashes readily. |
| `mutation_trend.py` | The longitudinal record `mutation_report.py` cannot keep, because each sweep overwrites the last. `record` appends one dated row per sweep (survival %, mutants, survivors, clean tools, no-verdict tools); `show` prints the series with deltas. **Append-only, and it refuses to re-record an unchanged baseline** — two `record` calls after one sweep would otherwise invent a second data point showing zero change, which reads as 'we measured again and nothing moved'. Tools with no verdict are excluded from the denominator rather than counted as clean: folding an errored tool in as a zero reports an UNMEASURED tool as a protected one. The number to watch is the survival percentage — 33.88% on 2026-09-02. |
| `blind_canary.py` | Detects whether a supposedly-blind agent read material it was never handed, as a set difference on disk (`outside_only = tokens(engagement dir) - tokens(scratch)`). **Always emits a `control` block**, including when no token was supplied: `checked: false` means blindness is UNPROVEN and a clean result must not be read as a proven one (before 2026-08-19 `--control ""` skipped the check and the key was absent entirely, while a WRONG token correctly refuses). Detects TOKEN leakage, not CONCEPT leakage. Exit 3 = refused. |
| `audit_rule_violations.py` | The back-propagation sweep, prescribed in **CLAUDE.md** as a mandatory Self-Improvement-Loop step: `--pattern '<regex>'` finds every existing artifact already violating a newly-learned rule. **Read `files_scanned`, not `files`** — `files` counts files WITH violations and so reads 0 on a genuine clean sweep, which is why a scope-of-nothing used to be indistinguishable from clean. `exts_applied` / `exts_defaulted` state the scope; `--ext ""` normalizes to `{"."}` and scans nothing. Exit 0 always: a report, not a gate. |
| `check_table_integrity.py` | PostToolUse hook (`Bash|Write|Edit|MultiEdit`) + standalone scanner for a markdown-table row whose pipe-delimited field count differs from the rest of its own table — the signature of an unescaped `|` inside a cell, which shifts every later column right by one. **Silent in all four directions that matter:** the file still renders as a table, index-based parsers return a plausible value from the neighbouring cell without raising, name-based parsers silently disagree with them, and nothing downstream flags it. Self-calibrating (modal field count per contiguous run, no per-file column map), so it stays correct when a table gains a column. Fail-open: any unexpected exception exits 0. ~1.2ms per pass. **Accepts only its documented argv forms**; an unknown or mistyped flag exits 2 instead of falling through to hook mode and reporting a clean scan of an empty stdin. |
| `friction_log.py` | The `--debug` ledger (`append` / `list` / `query` / `resolve`), ladder in CLAUDE.md. **`list` output carries `filters_applied` + `total_rows`** — `--surface` is truthiness-tested, so `--surface ""` silently returns the whole ledger where a scoped query returns 1 row, and the ladder counts fires PER SURFACE. `filters_applied.surface` mirrors the filter that actually ran (whitespace included), so the report cannot misstate its own scope. |
| `meeting_vocab.py` | The ONLY place a Granola meeting is CLASSIFIED (private meeting / personal / networking / unknown). Imported by `granola_auto_debrief.py` and `granola_cli.py`; extracted 2026-08-19 so the interactive path no longer imports rules out of the launchd script. Fail-closed: an unclassifiable meeting persists NOWHERE. |
| `vault_paths.py` | The ONLY place the personal-vault root resolves (env `PERSONAL_VAULT_ROOT` or gitignored `tools/.personal-vault.conf`) + named accessors (private-meetings dir, personal inbox, voice corpus, todos, living logs). Never hardcode the root; a regression test fails the build if it reappears in a tracked public file. Unconfigured raises `VaultRootMissing` — no fallback, since the vault holds sealed material. Library, not an entry point. |
| `context_file_audit.py` | Measures an always-loaded context file section by section (bytes, rule/lookup density, advisory KEEP/MOVE) and backs `/trim-context-file`. Exit codes are the contract: 4 = zero rules (refuses an empty baseline), 5 = zero blocks, 6 = unsafe output dir, 7 = block count != `--expect-blocks`. Fence-aware splitting; `--emit-blocks` writes verbatim per-section blocks + a sha256 manifest. |
| `trim_context_gate.sh` | Step 0 gate for `/trim-context-file`. Exercises `--rules`/`--emit-blocks` on the real target and independently re-derives byte conservation from the source. Gates on exit status and parsed content, never on file existence or size (`cmd > f` truncates before `cmd` runs). |
| `backfill_memory_schema.py` | One-shot Phase 1 backfill that made the legacy memory corpus visible to `scan_promotion_candidates.py` (383 files, 4.7% -> 100% feedback coverage, 2026-08-13). Stamps `occurrences: 1` / `promoted: no` / `reopen_gate` / `needs_review: true` and **deliberately omits `last_cited`** — the PostToolUse hook stamps that on a genuine Read, so no value in the corpus is fabricated. `occurrences: 1` from this script is a **floor, not a count**; `needs_review: true` is what says so. Dry run by default; `--apply` writes atomically; refuses a zero-file scope (exit 2); conservation-checked per file before each write; idempotent. |
| `sweep.py` | **The one way to run an ad-hoc "does this token appear anywhere" scan.** Takes an EXPLICIT path list (never a glob computed in a prior shell call — shell state does not persist between Bash calls), **raises/exits 2 on an empty scope** (an empty sweep is an error, never a negative result), and every result carries its own denominator (`scanned` / `matched` / `paths`) because a verdict without one is not a verdict. **Word-boundary matching by default**; `--substring` is opt-in and labelled in the output. `--control <token>` is a positive control: a known-present token that must match, or `clean` is withheld and it exits 3 — a negative result is only trustworthy once the mechanism is proven to have read the files. Library (`from sweep import sweep`) + CLI. Promoted 2026-08-13 from two memory rules at 4 and 3 fires; `tests/scripts/test_sweep_signature_guard.py` bans the three shell shapes it replaces. **`--public`** scans every file git does not ignore (tracked and untracked; symlinks skipped), and **`--history`** lists every commit on any ref that added or removed the token (case-insensitive with `-i`). `/audit-pii` runs both after any scrub, once per token removed. |
| `count_report.py` | **Use this for any one-off count you will report as "N of M".** Prints one line that states its reach: `scope: <scope> \| population N \| included K \| excluded: <reason> <n>, ...`. Library: `sys.path.insert(0, "tools")` from the repo root (or `"<repo-root>/tools"` from `/private/tmp`), then `from count_report import report; report(scope, population, included, {"reason": n})`. Raises when population != included + sum(excluded) and when the scope is empty. CLI for counting files: `PYTHONIOENCODING=utf-8 python3 tools/count_report.py files <root>... [--glob '*.md'] [--newer-than-days N] [--grep REGEX] [--list]`. **Walks with `os.walk`, not ripgrep or git, so gitignored `data/` and `output/` ARE seen**; always prunes `.git`, `memory/canonical-sidecar`, `memory/global-claude-mirror` and counts their files as a named exclusion; the scope names every root searched, so a zero result still says where it looked. Missing root exits 2. Difference from `sweep.py`: sweep takes an explicit file list and answers "does this token appear"; count_report walks roots and accounts for every file it saw. `tests/scripts/test_tools_announce_reach.py` fails any NEW `tools/*.py` that prints counts without importing it, unless `tools/count-report-allow.json` gives a written reason. Added 2026-10-23. |
| `scan_jobs.py` | **The deterministic half of `/scan-jobs`.** `assess` dedupes copied ads against the cache (a posting URL is a role's identity; title+company only for a URL-less row), applies the nightly scanner's own location rule, scores with the career scanner's `score_role`, and sets status by cutoffs (default shortlisted 7+, maybe 5-6, skip 4 or less, overridable under `status_cutoffs` in `data/calibration/fit-spec.yaml`; an ad with a blank description is capped at maybe and tagged `title_only`). `record` appends assessed rows to the cache and refuses any row already in it or repeated within the same call. The model only fetches and copies listings into a fixed schema. Cutoffs were calibrated on 72 labeled pipeline roles; the scorer's AUC there is 0.61, so the gain is consistency, not accuracy. Added 2026-10-22. |
| `standup_collect.py` | **The one call `/standup` Step 1 makes.** Runs the ten preprocessing scripts (pipeline staleness, outreach pending, networking follow-ups, to-do summary, automation health, attention, conversations metric, source check, workstream state, role queue) in parallel from argv lists, never a shell loop, and prints one JSON keyed by script: parsed `data`, or `text` when a script prints non-JSON, plus `stderr` for any script that exited nonzero. A script with no usable output (nonzero exit without JSON, empty output, or a timeout) is named in `failed`; one that exited nonzero but printed JSON is `partial`. Neither stops the others. Exit 1 when any failed. Added 2026-10-23 after the hand-typed zsh loop failed every script on five mornings. |
| `slug.py` | **The one slugify** behind every tool that names a file or folder after a person, company or title. `slugify(text, maxlen, fallback, drop_punctuation)`: folds accents on Latin letters only, never leaves a trailing hyphen at a length cap, and in title mode deletes punctuation and keeps letters in any script. Replaced fifteen copies that had drifted apart on 2026-10-22. |
| `linkedin_post_readout.py` | Turns a LinkedIn post analytics export (`.xlsx`, parsed with the standard library) into a one-page readout: `data` prints the parsed export, `build` writes a page from `framework/templates/linkedin-post-readout.html` (with `--vercel-dir`, a deployable folder behind a password gate), `refresh` swaps only the data block of an existing page. Fails on missing fields or categories rather than drawing a wrong page. Method and honesty rules for LinkedIn's rounded, top-values-only data: `framework/linkedin-post-readout-runbook.md`. Added 2026-10-22. |
| `source_corrections.py` | Surfaces the dated corrections pinned to source-project bullets as HTML comments, so drafting external-facing prose stops depending on noticing them. **The comment sits with the claim, which is exactly why it is invisible while you paraphrase that claim** — this fired twice (2026-07-08 CV, 2026-08-07 application answer) with the file already read in full in the same session, and both times only an after-the-fact review agent caught it. Reports EVERY HTML comment, not a marker whitelist, and splits unfilled template `TODO:` scaffolding into its own count rather than dropping it. Empty scope exits 2 (same contract as `sweep.py`: a scan that read nothing must never look like a scan that found nothing). Wired into `/generate-cv` Step 6a-corrections and `/cover-letter` 2b; `/apply` inherits it by delegating the CV to `/generate-cv`. |
| `facts.py` | One record per fact about the owner (role titles and similar), written as an HTML comment in its canonical home file and resolved source-first, then by date. `get <key> [--audience <name>]` prints the current record's form for that audience, or with no `--audience` its first-listed form (exit 3 with no record: absence is not evidence the fact is false; exit 2 on a malformed record or a conflict); `validate` prints as JSON the record count, the keys, the parse errors and the conflicts, and exits 1 if there are any errors or conflicts; `sweep` checks the copies registered in the main checkout's `output/facts/copies.txt` and the search-facing artifacts for stale or wrong forms, exits 1 when it finds one, and exits 2 on a missing or empty copy list, an unreadable file, a malformed record or a sealed path. Knowledge-base pilot builds 1-2 (2026-11-27). |
| `attention.py` | **One read-only view of every review queue that dead-ends.** Aggregates inbox (via `inbox_census`, the oracle), overdue todos, promotion candidates, and stale pipeline rows. Built 2026-08-13 after measuring that four producers write review-gated items and none is consumed on a cadence. **A missing source is a loud SKIP carrying `count: null`, never `0`** — a silently-omitted queue turns "nothing needs attention" into a lie — and `complete: false` flags the report. Every count carries its denominator. **Read-only by construction: takes no lock, so it is safe to run while another session drains `data/inbox.md`.** `--memory-dir` is explicit because the corpus lives outside the repo and `--repo-root` does not scope it. |
| `calibration_review.py` | Reviews logged prediction-vs-outcome pairs from `data/calibration/` (gitignored). |
| `backup-data.sh` | Nightly private-data backup driver, run by `/checkout`. **Reads the private remote + overlay git-dir from the gitignored `tools/.private-backup.conf`** — the public repo never names them. Missing config is a hard failure, never a silent skip. |
| `outreach_status.py` | Derives send-state for a recipient from `data/outreach-log.md`. **`sent` and `delivered` are separate, and `delivered` is tri-state and computed ONLY over rows matching a named `--artifact`** — a recipient-level query can never return `delivered:true`, because they may have replied on an unrelated thread. `--stamp` emits the frozen v2 provenance comment that `/prep-interview` pastes into Logistics; `--set-status` records a status on one row addressed by (recipient ∧ date ∧ optional artifact), or with `--latest` on the recipient's newest open row, writing nothing if it matches 0 or ≥2. **The only writer of a Status cell:** `networking_write.py log --direction in|both` and `remember_apply.py` (a contact note with direction `in` or `both`) call `set_latest_open`. Regression tests check that those two callers delegate and that no tool writes a status literal into a cell; a write routed through a helper, or a dynamic assignment, would not be caught. Ambiguous recipient exits 2 and never guesses. Origin: a prep doc claimed "CV already sent, do not re-offer" about a CV that had bounced. |
| `artifact_vocab.py` | Single source of truth for artifact tokens (`cv`, `cover-letter`, `deck`, `portfolio`, `writeup`, `link`) + aliases. **Two functions, and the distinction matters:** `find_in_text` = does this sentence NAME the artifact (right question for a suppressive sentence); `find_transmitted_in_text` = does it say the artifact was actually SENT (right question for receipt). On the live log, 8 of 16 artifact-bearing rows name a CV without sending one, so scoping receipt on mentions returns a false `delivered:true`. Library + CLI. |
| `proof_domains.py` | Closed canonical enum of prep-doc proof domains + aliases. Exists so `customer-experience` and `customer-ops` cannot pose as different domains — a "reserve" proof in the primary's domain dies to the same exclusion sentence. Library + CLI (`--list`, `--canonicalize`). |
| `prep_doc_parse.py` | Shared prep-doc locator (`find_prep_doc`, newest by `MMDDYY` prefix) + the **frozen Primary/Reserve proof-line regex**, imported by `/prep-interview`, `/follow-up` Step 3e and `check_prep_doc.py` so the three cannot disagree about where a prep doc is or what it bound. `parse_proofs_text` checks in-flight content for the hook. Library + CLI. |
| `check_prep_doc.py` | Seven checks on a prep doc; **run by `/prep-interview` Step 6a, which blocks the PDF render on failure.** 1-3: a primary AND reserve proof exist with canonically DIFFERENT domains. 4-6: suppressive phrasing ("do not re-offer", "already sent") must name its artifact and be backed by a stamp for that artifact reading `delivered=true` — `delivered=unknown` and `artifact=none` both fail, and a malformed/v1 stamp fails rather than being ignored. `SUPPRESSIVE_PATTERNS` is versioned and enumerated; extend it only with a fixture. Locates the Logistics block at ANY heading level (the live doc uses `#`, the skill template `##`). 7: the Primary proof may not name a source in `DATED_PROOF_SOURCES` unless the doc records the owner's choice as `<!-- proof_override: nick <reason> -->` (an override with no reason does not count; the Reserve slot is exempt). The override counts only on the Primary proof line or the line after it. |
| `check_prep_doc_format.py` | **PreToolUse hook** (wired on `Write\|Edit\|MultiEdit\|NotebookEdit`; it reads Write, Edit and MultiEdit text through `hook_runtime`; a NotebookEdit is not read) — the context-free subset of the above: a malformed/non-v2 stamp, and proof domains that are invalid or collapse. Fires only when BOTH proof lines are present, so it never blocks mid-authoring. Scoped to `output/<slug>/*prep*.md`, excluding `tests/` and `output/analysis/` (a hook that blocks its own fixtures makes the suite unrunnable). Missing reserves and unbacked suppression stay at skill tier — contextual, would over-fire. |
| `check_probe_prompt.py` | **retired 2026-11-16, in git at f58251d6** (deleted on branch q4-checkers-1116, 8c480dcd; RULING Q4 in data/workstreams/hooks.md: nothing called it). Was: **Run by hand before a voice-sim rep**, over a probe prompt FILE: `PYTHONIOENCODING=utf-8 python3 tools/check_probe_prompt.py <file> [--speaker NAME] [--max-bytes N] [--json]`. Seven structural properties — literal first-words block, role bound to the speaker by name, prohibition + pre-send redirect, <=6KB, standalone paste, one probe unless CASE MODE is declared, `Ready.`/`go` handshake. Exit 0 all pass, 1 any fail, 2 usage. **Property 8, POSITION, is deliberately NOT checked and the tool says so on every run** — it is a fact about where the text was pasted, and it is the property that broke four consecutive reps while every content property was satisfied. A clean run means seven of eight, not safe. Not a hook: a probe prompt is incomplete for most of its authoring life. |
| `transcript_exclusions.py` | Scans a Granola transcript for sentences where the **counterpart** ruled a domain out of scope. `--speaker Them` by default: Nick uses "never" constructions himself, and surfacing his own line as an interviewer exclusion would block a valid proof. Body is bounded by the next `##`/`---` so a trailing `## Granola Private Notes` (Nick's TYPED notes) is never reported as spoken. Every output carries a `coverage` string — **`hit_count: 0` is not a clearance**; `--wide` adds low-precision `candidates[]`, never merged into `hits[]`. Used by `/follow-up` Step 3e and `/debrief` Step 1c. |
| `check_doc_precedence.py` | Catches a phrase `content-rules` BANS while `voice-reference` still advertises it (precedence: content-rules wins). Bidirectional template subsumption over the `banned_phrases`/`preferred_phrases` registry, so a construction ban collides with a literal ADD. **All three source files are gitignored**, so it SKIPS loudly from a clean clone and its real validation is Tier 2 local. `rather than` is registered only as a construction — as a bare literal it fires on ~10 benign prose uses. |


## Multi-agent workflows

**Multi-agent workflows.** Reusable orchestration templates live in `.claude/workflows/*.js`, invocable as skills. Patterns documented in `framework/multi-agent-workflows.md`: agents supply judgment, the script supplies deterministic control flow (fan-out, loops, convergence gates).

| Workflow | Pattern | Use when |
|---|---|---|
| `/plan-hardening` | **v2 since 2026-08-21** (`framework/plan-hardening-v2-spec.md`). Two layers: a premise gate that HARD STOPS before any execution critique, then scoped probes with a **per-hole regression retest** ("does hole E4 still fire?"). Returns a residual risk register with a retest verdict per finding — **there is deliberately no `airtight` boolean** — and persists it via `registerPath`/`outPath`. Replaces the round-based panel, which failed to converge in two instrumented runs. Launch with `scriptPath`, never `name` (stale-snapshot bug). | Before executing an expensive or irreversible plan |
| `/extract-verify` | Extract records, then re-derive each in a fresh context (anti-anchoring) | Turning a messy corpus into a labeled dataset with provenance |
| `/research-audit` | Fan-out research per angle + adversarial claim validation | Deciding whether existing systems are stale and what to change |

Args are passed as a **JSON object**, not a bare string — e.g. `{"planPath": "...", "context": "...", "registerPath": "...", "outPath": "..."}`. A bare string fails at parse time before any agent runs. (`maxRounds` and `lenses` appeared in this example until 2026-08-21; **both were deleted in the v2 rewrite and no workflow reads them.**)


## Private local config

**Private local config (gitignored, required for full function).** The public repo carries no real identities or infra names; these files supply them locally and each degrades gracefully or fails loudly when absent:

| File | Supplies | Absent behavior |
|---|---|---|
| `tools/.private-backup.conf` | Private backup remote + overlay git-dir | `backup-data.sh` exits non-zero with instructions (never a silent no-op) |
| `tools/.personal-vault.conf` | Personal Obsidian vault root (one line; `~` expanded). Read only via `tools/vault_paths.py` — never hardcode the path. Env `PERSONAL_VAULT_ROOT` overrides. | `VaultRootMissing` with setup instructions. **No fallback by design:** the vault holds private meeting material, so a guessed destination is worse than stopping. Consumers: `granola_auto_debrief.py`, `granola_save.py`, `living_log_append.py`, `personal_todo_write.py` |
| `tools/.owner-identity.txt` | Owner email(s) for external-attendee detection | Falls back to the public name alone |
| Private-meeting classifier list (filename in `tools/meeting_vocab.py`) | Real identities and title keywords used to classify private meetings | Every meeting classifies "unknown" and nothing is persisted until the file is restored |
| `tools/.sealed-folders.conf` (read by `tools/vault_paths.py`) | Which personal-vault folders are sealed, one vault-relative folder per line | `check_sealed_read.py` treats every folder under the vault's `data/` as sealed; sealed transcripts are not written |
| `tools/.private-calendar-domains.txt` (read by `tools/calendar_fetch.py`) | Hosts whose events print as `Private appointment` | Only events Google marks private or confidential are redacted; the output says `private_hosts_configured: false` and a warning goes to stderr |
| `tools/.personal-projects.txt` | Personal-OS project routing allowlist | Two-way split instead of four-way |
| `tools/.gmail-labels.conf` | Gmail label IDs by key (`job_search=`, `personal=`). Account-specific identifiers; read via `gmail_label_id()` — never hardcode one in a tracked file | `--job-search-label` / `--personal` error with the fix named |
| `tools/.pii-manual-additions.txt` | Hand-maintained PII entries for real people/companies that exist only in `data/projects/`, source articles, or the personal vault, so the generator's automatic sources cannot see them. `[block]` (default) / `[ambiguous]` sections | Template auto-created on first regen; contributes nothing |
| `tools/.pii-denylist.txt` | Generated PII tokens, harvested from `networking.md` + `job-pipeline.md` + `scan-targets.yaml` | Regenerate with `gen_pii_denylist.py`. **A real entity living in any other file is invisible to the deterministic hook**, so run `/audit-pii` (semantic pass) before any push |
| `framework/content-rules.{md,yaml}` | Voice/content rule corpus + exemplars | Skills skip the Content-Rules Pass |
| `tools/.local-validators.json` | Real-name / real-path / verbatim-quote expectations for the Tier 2 `--validate-local` runs of `outreach_status.py`, `transcript_exclusions.py`, `check_prep_doc.py`, `check_doc_precedence.py`. Four keys (`w1`-`w4`). The committed tests use placeholders only, so this file is where the real historical regressions actually get proven | Each validator prints `{"status":"SKIPPED","reason":"tools/.local-validators.json absent"}` and exits 0 — **loudly SKIPPED, never a silent pass** |


## --repo-root placement

`todo_write.py` accepts `--repo-root` anywhere; `pipe_write.py` and `networking_write.py` require it before the subcommand.


## launchd automation

**Background automation (launchd, macOS-native).** Schedules live as plists in `tools/launchd/`. Install/manage with `bash tools/launchd/install.sh {install|uninstall|status}`. Logs at `tools/launchd/logs/`.

| Plist label | Schedule | Effect |
|---|---|---|
| `gmail-fetch` | Every 15 min | `gmail_fetch.py --job-search-label` → `inbox/`. The label ID comes from `tools/.gmail-labels.conf`, not the plist (the plist is tracked and public) |
| `gmail-fetch-personal` | Every 15 min | `gmail_fetch.py --personal` → the personal vault's `inbox/`. `--personal` supplies BOTH the label and the destination from private config, so the tracked plist carries neither the vault path nor a label ID (it hardcoded both until 2026-08-19) |
| `career-scan` | Daily | scans target company career pages for new matches |
| job-newsletter triage | Daily 9:15 | A job-newsletter triage job: a cheap check that does nothing unless a new newsletter edition landed in `inbox/`; then writes a review-gated triage file to `inbox/` that points to `/scan-jobs <url>`. |
| `granola-auto-debrief` | Every 3 hrs at :20 (00:20, 03:20, …) | `granola_auto_debrief.py` → persists transcript+summary pair via `granola_save.py` (sealed-aware), AND posts a `<!-- voice: cloud-generated -->` snippet to an inbox. **Four-way routing:** private meetings → sealed vault, no inbox; `personal` → personal vault corpus + `personal/data/inbox.md`, tagged with a project slug, CTA points at `/meeting`; `networking` → this repo's corpus + `data/inbox.md`, CTA points at `/debrief`; `unknown` → fail-closed, persisted nowhere. Personal-OS routing is driven by the gitignored `tools/.personal-projects.txt` allowlist (project → attendee/name/title rules); with no allowlist the behavior is identical to the pre-2026-08-06 two-way split. Private meetings always outrank personal. |
| `memory-promotion-scan` | Weekly (Mon 07:00) | `scan_promotion_candidates.py` → surfaces memory rules due for promotion/demotion into `memory/promotion-backlog.md` (`/memory-refresh` was archived 2026-10-29) |
| `agent-discover-collect` | Weekly (Mon 09:45) | `agent_collect.py` → runs each monitored Exa Agent preset, drips new companies/people to `data/inbox.md` (review-gated). **Measured cost: $0.15 per run** ($0.025 lane-a + $0.10 lane-b + $0.025 deployment-leads; ~$7.80/yr weekly) — real but negligible. Corrected 2026-08-11 from a stale "$0.05 / 2 presets / ~$2.60/yr" claim: a 3rd preset was added and lane-b costs 4x the others. Verified against a live run producing 34 new companies (lane-a 2, lane-b 31, deployment-leads 1). Re-measure whenever a preset is added — the cost scales per preset, not per job. ⚠️ **`install.sh` installs this job unconditionally** along with the other 8 active jobs — there is no opt-out flag, so any `bash tools/launchd/install.sh install` restarts it. The doc previously said "NOT installed by default," which was false. It is on: the measured cost above is small against a live lead source. Disable: `launchctl bootout gui/$(id -u)/com.nickmagnuson.jobsearch.agent-discover-collect && rm ~/Library/LaunchAgents/com.nickmagnuson.jobsearch.agent-discover-collect.plist`. Check state: `launchctl list \| grep agent-discover-collect`. |
| `automation-health` | Daily 08:00 | `check_automation_health.py` → watchdog that lives outside the jobs it watches, so a scheduler failure is caught within a day; surfaced by `/standup` |
| `detector-scan` | Daily 03:20 | `detector_run.py` → replays each memory rule's `detector_signature` against recent sessions and increments the rule's own `occurrences` count, so a repeat fire reaches the promotion backlog without a session having to notice it |


---

## Landing branches: `land_branch.py`

Added 2026-11-21. Nick, 2026-11-18: no PRs; one command and one Touch ID land every ready branch
as merge commits on GitHub main. The check mode runs from any checkout of the repo (it finds each
branch's worktree, and runs the audit, PII and suite checks from the main checkout's `tools/`
wherever it is called); `--merge-push` is run from the main checkout. It never fetches, never
pushes and never rebases; it prints the commands Nick runs with `!`. `--suite` only checks that a
suite record exists for the tip: run `tools/suite_record.py run --branch <branch>` first.

- **`land_branch.py <branch> ... [--suite] [--json]`** checks each branch and writes nothing
  (git objects aside): its worktree is clean, its upstream is not main, it merges cleanly against
  GitHub main (read with `gh api`), main's push gate passes it (since 2026-11-27 the main
  checkout's hook and gate judge every branch, never the branch's own copy; `own_gate` and a
  note report when the branch's own gate would block a per-branch push), it has a clean `/audit-pii`
  record, and (`--suite`) a suite record. Conflicts between two named branches are reported with a
  merge order but do not make a branch not ready. Exit 0 when every branch is ready, 1 otherwise,
  2 for a usage error.
- **`land_branch.py --merge-push <branch> ...`** builds every ready branch into one chain of merge
  commits on GitHub main's exact sha (`tools/merge_chain.py`) and prints one push. Each merge
  message is the branch's reviewed description at `output/landing-descriptions/<branch>.md`: a
  title of at most 72 characters, a blank line, a body, and the Claude Code footer as the last
  line, with no em dash and no denylist hit. The only conflict it resolves is
  `tools/mutation-allow.json`, merged key by key. A branch is held, and the rest still land, when
  it fails a check, has any other conflict, has no valid description, or is stacked on a held
  branch. Nothing is printed to push when GitHub main is not in the local object store (it prints
  the SSH fetch command instead), the installed pre-push hook differs from `tools/hooks/pre-push`,
  a push, fetch or GitHub ssh session is running, the main checkout's `tools/` is not current
  GitHub main, the push gate preview blocks, or the full suite on the merged tree fails. A real
  run copies the branches' review and audit rows into the main checkout's ledgers and records the
  suite.
- **`--merge-push --dry-run`** judges with the `tools/` next to the script (so a new gate can be
  tried from its worktree before it lands). It writes no ledger rows and no refs, only
  unreferenced git objects, unless `--suite` is given: that runs the full suite on the merged tree
  and `suite_record.py` appends a row to the main checkout's `tools/.suite-ledger.jsonl` when it
  passes.
- **`--verify-landed BASE..TIP`** runs after the push. It checks through `gh api` that every
  merged branch tip and the chain tip are on GitHub main, and that a key-resolved
  `mutation-allow.json` on GitHub main holds every merged key. Then it appends a landing record
  to `data/workstreams/orchestration.md`. Since 2026-11-27 it also accepts a single fast-forward
  (BASE an ancestor of TIP, no merge commits): TIP must be on GitHub main, and the record names
  the local branches that point at TIP.

How the push gates judge a merge chain: `framework/multi-model-architecture.md`, section
"A push of merge commits".

## Environment & per-workflow recipes

> Moved verbatim from `CLAUDE.md` `## Tools & Environment` on 2026-08-18 to hold that
> always-loaded file under its 40 KB budget. Nothing was reworded. The two prohibitions
> from that section (the `PYTHONIOENCODING` requirement and the `tools/launchd/logs/`
> provenance-xattr rule) deliberately stayed in CLAUDE.md.

Python 3.10+ (several `tools/*.py` use PEP 604 `X | None` annotations evaluated at def time — e.g. `networking_read.py`, `networking_followup.py`, `pipe_read.py`, `pipeline_staleness.py`). `pip install -r requirements.txt` for PDF features. **All `tools/*.py` scripts require `PYTHONIOENCODING=utf-8` prefix or they crash on Unicode.**

**CV PDFs use RenderCV** (`~/.local/bin/rendercv render <yaml>`) — see `/generate-cv` and `/apply` SKILL.md for the full pipeline. Reference YAML: `output/example-ventures/042826-cos-example.yaml`. Theme: `framework/cv-themes/tuck-mbb.yaml`.

**Email drafts.** Use `tools/open_draft.py` (Google MCP lacks draft-creation permissions). Write `tools/.pending-draft.txt`:

```
TO: recipient@example.com
CC: optional@example.com
SUBJECT: Subject line
BODY:
Email body here
```

`CC:` is optional (omit the line entirely if unused). Then `PYTHONIOENCODING=utf-8 python3 tools/open_draft.py` opens Gmail compose pre-filled.

**Attachments are staged (added 2026-10-08).** Each `ATTACH:` line (absolute path, between `SUBJECT:` and `BODY:`) is copied into `~/Documents/to-send` after that folder is emptied, and Finder opens with the copy selected, so the folder holds only the file(s) for the current draft. Override the folder with `OPEN_DRAFT_STAGING_DIR`. The tool empties only a folder carrying its own `.open-draft-staging` marker and refuses a non-empty folder without one. Origin: CVs share one filename pattern, and on a reply the previous day's CV was attached in place of the current one.

**Post-interview workflow:**
1. `data/company-notes/<slug>.md` — call intel, newest at top
2. `pipe_write.py` — stage, next-action, notes
3. `networking_write.py log --direction none` — interaction
4. `todo_write.py add` — follow-up task
5. `tools/open_draft.py` — thank-you email
6. If a mock session preceded the call: update `coaching/progress/`

**Job postings on Ashby / Greenhouse / Lever are JavaScript-rendered; WebFetch returns a shell.** Use the APIs instead (added 2026-09-23):
- **Open roles on a board:** `career_scanner.ashby.fetch_ashby('<slug>')` (also `greenhouse.fetch_greenhouse`, `lever.fetch_lever`) in `tools/career_scanner/`. Run from the repo root with `sys.path.insert(0,'tools')`.
- **Full JD text, one Ashby posting:** the public `https://api.ashbyhq.com/posting-api/job-board/<slug>` returns `descriptionPlain` per job.
- **Ashby application form fields** (required flags, field types, select options): the `ApiJobPosting` GraphQL query with `applicationForm { sections { ... } }`. The full command is in `/apply` Step 7b.

**Gotchas:**
- Filter separator-row noise from script output: `[e for e in entries if e.get("task") != "---"]`.
- Edit-safety hook (`.claude/settings.json`) runs `tools/check_edit_safety.py` on every `.md` Edit.

The (now-historical) n8n setup (`tools/run_n8n.bat`, dashboard at localhost:5678) was replaced by launchd ~2026-04-28; n8n binaries may still exist but no jobs run there.

## Other tools (one line each)

Every tracked `tools/*.py` not described above or in `docs/hooks.md`, one line each, from the first paragraph of its docstring (backfilled 2026-11-25). Read the file's own docstring and `--help` before invoking it. `tests/scripts/test_tools_documented.py` fails when a tracked tool is named in neither doc and not in `tests/scripts/tools_doc_allowlist.json`, so a new tool lands with its line.

| Script | Purpose |
|---|---|
| `act_classify.py` | Pre-process /act classification for bucket A/B routing and inbox triage. |
| `alirohde_nudge.py` | Write an inbox triage nudge when a new edition of a tracked jobs newsletter has landed (deterministic detect + extract; no scoring). |
| `allowlist_merge.py` | key-wise three-way merge for tools/mutation-allow.json. |
| `allowlist_write.py` | add or remove a mutation-allowlist entry, under a lock. |
| `apply_memory_verdicts.py` | apply VERIFIED mining verdicts to memory frontmatter. |
| `approval_signing.py` | an approval is a signature made with Nick's Touch ID key. |
| `audit_pii_record.py` | the record /audit-pii writes on a CLEAN verdict, and the check the pre-push guard runs against it. |
| `backfill_transcript_failures.py` | one-shot recovery of friction events missed by the broken-PostToolUse-on-error hook design (2026-05-21 → 2026-05-27). |
| `blind_view.py` | extract a REDACTED view of a frame for a blind agent. |
| `booking_tracker.py` | snapshot public booking-page data for venues on a public booking site; watch for changes. |
| `build_check.py` | run the SCRIPT checks over every BUILD-LOG.md and report the drain flags. |
| `call_analyzer.py` | Transcript analysis engine for interview call debriefs. |
| `check_dark_inputs.py` | find extraction that is POPULATED BUT NOT USABLE. |
| `check_deck_craft.py` | Run the mechanizable subset of Sections A-C of framework/deck-rubric.md against a rendered deck. |
| `check_deck_geometry.py` | the deck rules that can only be checked against the RENDER. |
| `check_frame_integrity.py` | Run the deterministic subset of Section F against a frame.yaml. |
| `check_hook_warn_tier.py` | Not a hook: a guard test over `tools/check_*.py` that flags any hook which writes to stderr and exits 0, a shape whose output reaches nobody. |
| `check_status_query_verification.py` | UserPromptSubmit hook (absence-assertion reminder), built and **deliberately unwired** on precision (CLAUDE.md, Self-Improvement Loop Step 3). |
| `chrome_runner.py` | Find headless Chrome, and run it against a deck. The mechanism, once. |
| `coaching_metrics.py` | Longitudinal projection of interview performance, for the console. |
| `codex_verify.py` | run a second model against work that matters, and land the result. |
| `commit_msg_pii_guard.py` | refuse a commit whose MESSAGE names a known real entity. |
| `company_dim.py` | the company dimension: canonical names, aliases, and type. |
| `company_key.py` | the one answer to "is this the same company?". |
| `company_queue.py` | the discovery queue: where discovered companies wait for Nick's call. |
| `conflict_diff.py` | Mechanically diff v1 (workbook Contact Register) against v3 (records TSV). |
| `conftest_guard.py` | Shared definitions for the mutation guard in tests/conftest.py. |
| `contact_finder.py` | deterministic contact discovery via Exa search. |
| `conversations_metric.py` | Count the OUTCOME metric Nick actually cares about: conversations and interviews HAD. |
| `coverage_invariant.py` | every file in the working tree is recoverable, or declared not to be. |
| `cross_model_gate.py` | require a cross-model verification before a big push. |
| `cv_fixed_sections.py` | BLOCK a CV render whose fixed sections were copied from an older CV. |
| `day_check.py` | "where am I today": the day's activity, counted from the logs. Read-only. |
| `db_sync.py` | Push the markdown pipeline into Postgres (Neon) as a DERIVED read model. |
| `decision_write.py` | the question queue: route each open question for Nick to the window of the session that will act on it. |
| `deck_to_pdf.py` | Print a screen-authored deck to a single 16:9 PDF, one slide per page. |
| `detector_probe.py` | a detector that cannot fire on its own control is not a detector. |
| `dossier_freshness.py` | Pre-process dossier staleness for /act. |
| `duet_snapshot.py` | Daily Markdown snapshot of job-search state for a proactive agent. |
| `engagement_runs.py` | How many times has the analysis method actually been run, and how far did each run get? |
| `exa_search.py` | Exa neural-search wrapper. Its docstring names /research-company Agent 6, but that skill now makes Agent 6 web-only (no Exa); Agents 1-5 use the Exa MCP tools. |
| `extract_decisions.py` | Extract an operator's verbatim decisions from a frame, a process log and session transcripts, with the query that surfaced each one. |
| `fetch_source_email.py` | pull ONE labeled email full-body for the source-email curation workflow. |
| `fetch_x_source.py` | pull an X (Twitter) post or X Article into the job-search OS. |
| `filler_baseline.py` | Compute the FULL ranked filler-density baseline over the Granola voice corpus. |
| `finding_write.py` | disposition a cross-model finding, atomically. |
| `fit_chart_viewbox.py` | Tighten a chart's viewBox to its own ink, vertically, by MEASURING it. |
| `frame_write.py` | the ONLY sanctioned mutation path for output/<slug>/frame.yaml. |
| `friction_surface.py` | shared surface/nature derivation for the friction-log auto-capture hooks (log_tool_failure.py PostToolUseFailure + scan_transcript_failures.py Stop). |
| `funnel_state.py` | the numbers the morning page's funnel section shows. |
| `gmail_attachments.py` | Durably save Gmail attachments for a label or query. |
| `granola_fetch.py` | REST API client for fetching Granola meetings and transcripts. |
| `hook_command_lint.py` | shared literal-context stripping for command-detection PreToolUse hooks (check_bare_python.py, check_todo_write_kwargs.py). |
| `hook_telemetry.py` | the hooks workstream's speed and block-rate PROBE. |
| `inbox_decision_log.py` | schema-checked append + coverage report for the inbox drain. |
| `inbox_drain_apply.py` | execute the approved half of the inbox drain. |
| `inbox_extract.py` | per-block extractor for data/inbox.md, oracle-checked. |
| `json_leaves.py` | Walk a nested JSON structure and yield every leaf with its dotted path. |
| `launch_swarm.py` | open one Terminal window per overnight-swarm section, but only from a brief that passes brief_check. |
| `learning_cutover.py` | the hash-bound cutover report, and the check that binds to it. |
| `learning_ledger.py` | one record shape across every lane the learning loop captures into. |
| `learning_state.py` | the one definition of every learning-loop state. |
| `memory_frontmatter.py` | the one reader and the one validating writer of memory-rule frontmatter. |
| `memory_prepass.py` | the deterministic stage of the memory-mining pipeline. |
| `memory_usage.py` | When did each memory rule file's text last enter a session? (nightly, from transcripts) |
| `merge_mining_verdicts.py` | turn per-agent mining records into one verdict file. |
| `morning_page.py` | the plain morning page (D5): one static local HTML file for the laptop. |
| `mutation_linemap.py` | which tests execute which lines of ONE file, via sys.monitoring. |
| `mutation_state.py` | the ONE definition of where mutation work lives. |
| `my_world_synthesis.py` | deterministic gating + atomic append for the /my-world longitudinal three-axis synthesis (data/reflections/_longitudinal.md). |
| `name_dedup.py` | Fuzzy name-duplicate detection for contact/entity adds. |
| `note_divergence.py` | find pipeline rows whose artifacts are NEWER than the row. |
| `outreach_metrics.py` | Analytics projection of the outreach log, for the console dashboard. |
| `outreach_pending.py` | Pre-process outreach follow-up status for /standup. |
| `outreach_read.py` | the one reader for data/outreach-log.md table rows. |
| `person_history.py` | the whole record on a person or company, ORIGIN FIRST. |
| `pipeline_history.py` | one pipeline-history check for both role scanners. |
| `population_probe.py` | The FOUNDATION PROBE: is a comparison's denominator commensurable on both sides? |
| `prepush_pii_guard.py` | public-repo pre-push PII gate. |
| `promotion_schema.py` | make a promotion an OBSERVABLE EVENT, and make exit 2 cost something. |
| `provenance_probe.py` | THE PROVENANCE PROBE: which printed numbers have no formula behind them? |
| `reader_review.py` | three-question cross-model review of a finished document for a named reader. |
| `recruiter_views.py` | ledger of LinkedIn "Recruiter Views" and what was done about each. |
| `rederivation_log.py` | the ledger of things we rebuilt that already existed. |
| `render_slides.py` | Render each .slide in a deck HTML to its own PNG, one page per file. |
| `replay_coverage.py` | say which command shapes a hook replay actually measured. |
| `role_queue_read.py` | read the career-scan role queue for /standup. |
| `run_metrics.py` | rebuild one run's metrics from Claude Code session transcripts. |
| `schema_guard.py` | Shared column-schema guard for positional markdown-table parsers. |
| `scorer_eval.py` | read-only evaluation harness for the job-search scoring systems. |
| `scoring_probe.py` | measure whether the fit scorers still discriminate, on REAL data. |
| `sent_artifact_check.py` | flag any artifact that left by Gmail with no record of it. |
| `sf_property_records.py` | pull San Francisco public records for one street address. |
| `shell_writes.py` | where a Bash command writes, with the shell's working directory tracked. |
| `slide_check.py` | THE SLIDE HARNESS: assert a value PRINTED ON A PAGE against a recomputation. |
| `source_check.py` | Log a recurring job-lead source check in ONE action. |
| `stack_check.py` | refuse a branch stacked on another unlanded branch whose current tip it lacks. |
| `stage_vocab.py` | Single source of truth for classifying freeform pipeline stages. |
| `stream_pipeline.py` | acquire, transcribe, validate, and chunk a long recorded stream. |
| `stream_validate.py` | deterministic evidence checks for /analyze-stream. |
| `target_drift.py` | Check that the scanners accept every title Nick advertises, and that goals.md is fresh. |
| `title_cut_ruling.py` | Nick's rulings on roles the career scan cut at fetch (the R1 log). |
| `todo_read.py` | the one reader for data/job-todos.md, and the one definition of overdue. |
| `todos_summary.py` | Pre-process job-todos.md for /standup. |
| `validate_run.py` | Gate a v4 run: reject one whose evidence was not preserved, then emit the scoring input. |
| `voice_corpus_audit.py` | Falsifiable test for the two-tier capture principle. |
| `voice_extract.py` | Pull labeled Gmail emails, clean to prose-only, save corpus. |
| `voice_features.py` | Compute quantitative voice features across data/voice-corpus/. |
| `wispr_pull.py` | Pull Wispr Flow Notes (the synced phone+desktop thoughts feature) into the Obsidian vault inbox as voice-pure markdown. |
| `workstream_probe.py` | small, generic probes for data/workstreams/*.md. |
| `workstream_state.py` | Generic probe runner for the workstreams registry (`data/workstreams/*.md`). |
