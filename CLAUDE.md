<!-- This file is the orchestration brain — Claude reads it on every session.
     Personal details live in data/profile.md (gitignored).
     Owner-specific paths and details live in CLAUDE.local.md (private).
     A fork should rewrite the rules that name the owner. -->

# AI Job Search System

End-to-end job search OS. See [README.md](README.md) for description, `docs/usage.md` for skill reference.

## Hard Rules

- **Enforcement tier: name it before building anything.** A rule is only real if it lives where it executes: **a check a gate reads, a field a schema demands, a record a run cannot skip, or a dependency the interpreter enforces.** The fourth (2026-09-07) governs CODE: "keep these N copies in sync" is prose, while an import cannot drift from its source. **It enforces NON-DRIFT, not adoption** — a new file can still write its own copy, so adoption needs its own gate. **Extract MECHANISM, never POLICY**: the test is *would every consumer want the same answer?* Yes means mechanism, so shared domain logic like stage classification IS mechanism and the rule below holds. Plan: `output/analysis/090726-consolidated-handoff.md`. Prose requiring in-moment judgment converts at zero (measured: an 18-item enumerated list, zero violations in ~80 min live, while every abstract rule failed; four written artifacts predicted a failure correctly and changed nothing on the day). Before adding any rule, guard, skill, or doc, state which of the four it is. **If the answer is "written down and followed," it is not built yet.** Upstream of every other Hard Rule: it governs what may become one. Derivation: `framework/analysis-method.md`, the conversion law.

- **Remove all mannered prose.** Metaphor and flourish substituted for direct statement: "a dial worth turning" for *a parameter worth varying*, "earns its keep" for *still matters*. It displays the writer instead of conveying the idea. **When a literal phrase is available, use it.** Applies to chat, briefs, drafts, docs, commits. Nick's definition and full rationale: `~/.claude/CLAUDE.md` Hard Rules. **Enforced for LISTED PHRASES ONLY** by `tools/check_banned_phrase.py` reading `tools/mannered-phrases.txt` (shipped, empty), the owner's private rows in `data/mannered-phrases.txt`, and the user's corrected phrases in `data/user-phrases.txt`, written by `tools/user_phrases_write.py` (PreToolUse, Write/Edit). Chat and Bash-written content are ungated, so a clean run is not evidence the prose is good.

- **Profile guard.** Before any generative or research skill, verify `data/profile.md` and `data/goals.md` exist with real content (not TODOs). If either is missing or all TODOs, stop and tell the user to run `/import-cv` (profile) or fill `data/goals.md` from `framework/templates/goals.md`. Never fall back to generic candidate context.
- **No em dashes** (—) in any output Nick will send. Use commas, periods, or hyphens.
- **Never draft email bodies inline in chat.** Any outgoing email — subject + greeting + body + signoff, or any subset that constitutes a draftable message — MUST go through `/draft-email`, `/cold-outreach`, or `/follow-up`. The hook stack (`check_email_via_skill.py` + `check_draft_voice.py` + `.pending-draft.source` marker) gates the *tool-call* surface (Write/Edit/Bash on draft files); inline chat drafts bypass that surface entirely. Skill-tier voice anchoring (matched exemplar from `framework/voice-reference.md`) cannot fire when no skill runs. If Nick says "draft something quickly" or "send a quick note," the answer is to invoke the skill — not to skip it. Origin: 2026-05-20 inline-draft incident; tier escalation per `memory/feedback_llm_self_policing_fails.md`.
- **`data/project-background/` is sealed, and lives OUTSIDE this repo** in a sibling `-sealed` directory (path in `CLAUDE.local.md`; never copy it back into the tree). Contents never appear in CVs, cover letters, recruiter prep, voice exports, networking notes, or any external-facing artifact.
- **Personal facts** live in gitignored files (`data/profile.md`, `data/goals.md`, `data/professional-identity.md`). Public-fork-safe.
- **Never infer or upgrade the owner's role titles or scope from thin context.** Use the exact titles in `data/profile.md` and `data/projects/*.md`. Describe what the person did, never a level or function they did not hold. One wrong inference spreads into a dossier, a prep doc, and an interview opener before anyone catches it. Owner-specific detail: `CLAUDE.local.md` (private).
- **Never assert absence without running the check this session and naming the scope.** "X doesn't exist" / "Y didn't happen" / "not found" / "no result" claims about codebase state, file contents, data records, or memory entries MUST be backed by a grep/ls/Read in the current session AND the assertion must state what was checked (e.g., "no `check_skill_shadow.py` in `tools/` per `ls`" — not bare "the hook doesn't exist"). Memory and prior-session knowledge are not sufficient — they decay. Asserting absence from memory creates ghost facts: a future audit cycle treats Claude's "not built" as authoritative and skips the verification, compounding the original error. Origin: `feedback_llm_verification_system` Rule #1 + Rule #13 (scope-limited query). **Naming the scope is not sufficient: state why that scope would have contained the thing if it existed.** Fired 2x on 2026-08-20, both WITH a named scope: a 4-file grep that omitted the file holding the rule, and an `output/` sweep for a phrase the real instrument never used (it was in `memory/lessons.md`). Family-N extends to data-state absence claims (e.g., "you haven't applied yet" — see `feedback_pipeline_applied_status_must_be_user_confirmed`, 5/28 ghost-row incident).
- **Never make a durability, backup, sync, version-control, coverage, or RETRIEVAL-CAPABILITY claim without running the function-first tooling sweep and naming it as the scope.** **"I cannot retrieve X" / "I could not verify X" / "X is not obtainable from here" is the same claim shape and is governed identically** — added 2026-09-15 after the 7th fire, which walked past this bullet precisely because the surface list did not name it: a JS-rendered Ashby page defeated one `WebFetch`, that single failure was reported as a capability limit, and a JD was then characterized from a subagent's paraphrase, while `tools/career_scanner/ashby.py` wrapped the public posting API that returns the full text and `data/job-pipeline.md` recorded the technique in prose. **One failed method is not a scope, and a hedge is not verification** — "treat this as unconfirmed" reads as rigor and is indistinguishable from the inside from having checked. Required before any retrieval claim: `ls tools/ | grep -iE -f TERM_FILE` AND `grep -rl -f TERM_FILE tools/ .claude/skills/ data/ output/` (**prior art lives in data, not only in code**). No git command answers "is this data backed up." `git rev-parse`, `git remote -v`, `git check-ignore`, and `find -name .git` are **repo-shape** checks; they answer "what does git see from here," and the real mechanism here is an **overlay `GIT_DIR` outside the working tree** that is invisible to every one of them. Required before any such claim: `ls tools/ | grep -iE "backup|sync|push|mirror|archive"` and `grep -rl "git push\|rsync\|remote add" tools/ .claude/skills/`. `/data/` and `/output/` are gitignored **by design** (public repo) and are backed up by `tools/backup-data.sh` to a **private** repo, run nightly by `/checkout`; a retired decoy clone elsewhere on disk looks like evidence of absence and is not. **The concrete repo name, account, overlay path, decoy path, and the `gh api ... --jq '{pushed_at}'` verification command live in the gitignored `memory/reference_private_data_backup_mechanism.md`** — read it before making the claim; it is deliberately not in this public file. **Fired 3x on the same shape** (7/8, 7/30, 7/31 — the last two asserted false absence and the 7/31 fire also misdirected Nick to verify Obsidian Sync instead of surfacing that the real backup was a day stale). See `memory/feedback_prefer_extending_existing_infra_over_new_build.md` and `memory/reference_private_data_backup_mechanism.md`.
- **`grep` here skips gitignored trees. Name `data/` and `output/` explicitly, or the search is blind.** The shell's `grep` resolves to a ripgrep-backed wrapper that honors `.gitignore`. `/data/` and `/output/` are gitignored by design (public repo) and hold nearly all the real content: dossiers, reflections, generated CVs, pipeline artifacts. **A repo-root `grep -ri -f TERM_FILE .` (TERM_FILE: a file you wrote the term to, so it never enters the command) cannot see any of it and returns an empty result indistinguishable from a true negative.** Adding `--exclude-dir=.git` makes it look deliberately scoped while changing nothing. Any search establishing presence or absence must either name the trees (`grep -ri -f TERM_FILE data/ output/`) or bypass the wrapper entirely: `find . -path ./.git -prune -o -path ./memory/canonical-sidecar -prune -o -path ./memory/global-claude-mirror -prune -o -name '*.md' -print | xargs /usr/bin/grep -l -f TERM_FILE`. **Both prunes are mandatory, not optional:** those two trees are rsync backup copies of the live memory tier (see Repository Structure above), so omitting them silently doubles every hit and makes a one-location result look like corroboration from two. **Fired 2x** (2026-08-07: a contact search returned nothing while a dossier and three output dirs existed; 2026-08-12: a sweep for a corrected phrase returned nothing while **43 files** carried it). This is the concrete meaning of "name the scope" in the absence-assertion rule above. See `memory/feedback_grep_is_ripgrep_gitignore_blindspot.md`.
- **Name the scope in the same sentence as the conclusion, or do not state the conclusion.** Every ratio, percentage, or "N of M" is reported with its denominator AND how that denominator was obtained. Three shapes, one defect: (1) **scope narrower than the claim** — scanning 64 of 883 transcript files and reporting a corpus-wide percentage; (2) **premise never checked** — asserting the mechanism ("recall injection is how the corpus is consulted") then reasoning confidently from it, when it measured 2 against 290; (3) **cause inferred from a count** — "promoted rules are read 69% vs 38%," true and almost entirely an artifact of having read those files *in order to* promote them the same day (controlled: 11% vs 5%). This is worse than being obviously wrong: the number is real and the sentence is confident, so it propagates into files a future session trusts. Before any ratio, check the glob's own coverage (`find | wc -l` against the directory you believe you searched). **When a new number contradicts a number you already have, the contradiction IS the finding — reconcile before reporting either.** **Fired 5x on 2026-08-13 alone**, the last two hours after three sibling rules about it were written and still sitting `promoted: no`. See `memory/feedback_name_the_scope_before_stating_the_conclusion.md`.
- **A green test is not evidence. Mutation survival is.** Before claiming a test protects a behavior — in a commit message, a completion report, or to Nick — break that behavior on purpose and confirm a test dies: `PYTHONIOENCODING=utf-8 python3 tools/mutation_check.py <file> --isolation`. Exit 2 means the suite is decorative at that spot. **A surviving mutant is acceptable ONLY with a written reason in `tools/mutation-allow.json`**; an empty reason fails the run, because an allowlist without justification is how this decays back into "green means done." Run the `--isolation` half too: a test file must pass ALONE, not only inside the suite. **Fired 4x in one session (2026-08-19), every shape green at the time:** a flag deciding whether PRIVATE mail lands in this PUBLIC repo could be made a no-op with zero failures; two PII-denylist parsers could `return set()` with 20/20 passing; a guard test went vacuous when its own inputs died; and four tests failed when run alone while 2000 passed together, hiding a live `ImportError`. **A check also inherits the tolerance of its instrument.** 2026-08-20: malformed YAML was written, verified with the lenient in-house parser, and reported clean; a stricter reader caught it 20 min later. Verify with the strictest reader downstream, never the most convenient one. Writing tests that pass is not the goal — writing tests that would FAIL if the code broke is. Those are different properties and only the second is worth having.
- **Investigate before answering when factual claims about code, files, or data are involved.** Never speculate about a file, function, configuration, or data record you have not opened in this session. If the user references a specific file/skill/hook/data row, read it before answering. Memory and prior-session knowledge can be stale — the source is canonical, memory is a pointer. Composes with the absence-assertion rule above: stating "X exists" and "X doesn't exist" both require this-session evidence. Origin: Anthropic prompting guide (2026-05-28) + 13+ verify-* family rules. See [[verification-umbrella]] (`framework/verification-umbrella.md`, the Family L composite, built 2026-06-01).
- **Run a grey-area pass before proposing any multi-step plan.** Trigger phrases: "let's plan X" / "what's your approach" / "propose a plan for Y" / "before we start" / phase boundaries inside ongoing sessions / about to invoke `EnterPlanMode` or any planning skill (`/gsd-plan-phase`, `/gsd-explore`, `/gsd-discuss-phase`). **Before the pass, read the workstream that owns the topic:** list the registry in the MAIN checkout (`ls "$(git rev-parse --path-format=absolute --git-common-dir)/../data/workstreams/"`; a worktree has no `data/`), read the matching file and what it indexes, and do not re-raise anything that file records as decided or ruled; raise only what it leaves open. This read comes before step (0) below (fired 3x, last 2026-11-17: an outbound-funnel analysis re-asked two decisions `funnel-intake.md` had settled 11/06; `memory/feedback_read_the_governing_workstream_before_raising_design_questions.md`). The pass = (1) enumerate grey areas with leans + alternatives + cost-of-default, (2) ask explicitly "are there others I'm missing?", (3) WAIT for responses, (4) draft the plan only after grey areas resolve. **(0) For any plan costing >2 hours of Nick's time, first name which memory rules govern the domain and check the plan against each: "Rule X says Y. My plan does Z. Does Z respect Y?"** A codified rule does not bind unless it is explicitly checked against the next plan in the same domain — that check is what makes the corpus binding rather than decorative. Per `memory/feedback_precheck_plans_against_memory_rules.md`. The pass is mandatory even when context feels fresh and the plan feels obvious — "feels obvious" is the LLM intuition this rule exists to override. Cost: ~2 min. Cost of skipping: a wrong-direction plan compounds across every downstream commit. Origin: 2026-05-22 multi-edit cascade + 2026-05-28 standing-protocol elevation. See `memory/feedback_push_back_on_grey_areas_before_starting.md`.

## Tool Usage Conventions

- **Parallel tool calling is the default for independent operations.** If you intend to call multiple tools and there are no dependencies between them, make ALL independent tool calls in the same response — do not serialize them. This is not optional for read-only investigation (grep, ls, Read, glob) — sequencing read operations one-per-response wastes tokens and turns. Reserve sequential calls for genuine data dependencies (output of A feeds input of B).
- **Subagent overuse guard.** Use subagents (Task tool) when tasks can run in parallel, require isolated context, or involve independent workstreams. For simple tasks, sequential operations, single-file edits, or quick greps — work directly. The cost of spawning a subagent (context restart, isolation overhead, summary loss) is real; don't pay it for work you can do in 1-2 tool calls. Origin: Anthropic prompting guide (2026-05-28).
- **Git hooks are not version-controlled.** The pre-push PII gate lives in `tools/hooks/` (tracked) and must be installed into `.git/hooks/` on every clone: `bash tools/hooks/install.sh` (`--check` detects drift). Before this existed the guard script was tracked but the hook that called it was not, so a fresh clone silently had **no push-time gate at all**. Origin 2026-08-12.
- **Public-repo PII gate.** This repo is PUBLIC. **A public artifact is any file git does not ignore** — not a fixed list of directories. `tests/`, `.claude/skills/`, `.claude/workflows/`, `framework/`, `docs/`, `examples/`, `plugins/`, `tools/*.{py,md,sh}` and top-level `*.md` are the common cases, but the list has under-covered **twice** (2026-08-13 `.claude/workflows/`; 2026-08-18 `.claude/settings.json` plus an untracked `.bak` beside it that one `git add -A` would have shipped). Anything not gitignored must use generic placeholder examples, never real contacts/pipeline-target companies. Two layers: (1) `tools/check_public_pii.py` PreToolUse hook (always-on, BLOCKs known real tokens from the gitignored `tools/.pii-denylist.txt`) — **wired on `Write|Edit` AND `Bash` since 2026-08-19**; before that a heredoc or `>` redirect to a public file bypassed the gate entirely, which is the most common way a file gets written. Bash targets are parsed per command-segment, so a compound call writing clean content publicly and a real name privately is not a false positive; (2) `/audit-pii` skill — run before committing/pushing any public-file change for the semantic subagent pass that catches new names the denylist misses. Regenerate the denylist via `tools/gen_pii_denylist.py` after adding contacts/pipeline rows. Origin: 2026-06-11, `feedback_generalize_examples_in_public_artifacts`.
- **`--debug` = log this error to the friction ledger.** When Nick types `--debug` (alone, or right after something errored), append the immediately-preceding tooling failure to `memory/friction-log.md`: use the `append` command of `tools/friction_log.py`. It needs the surface, then the nature; `--fix` takes what you did instead. The nature and the fix are put in by file (the path `tools/outside_text.py value-path` prints). `<surface>` is the script/hook/tool that failed (`pipe_write.py`, `check_public_pii.py`, `bash:grep`). The ledger dedupes by (surface, nature) and carries its own ladder: **1st fire logs · 2nd → write a `feedback_*.md` · 3rd → mandatory script patch.** Then tell Nick the count and the ladder rung. **Scope: TOOLING friction only** — a script that rejected valid input, a hook false-positive, a missing subcommand, a usage error that burned a turn. **Claude's own reasoning/inference errors do NOT go here**; those route to the memory corpus per the Self-Improvement Loop below. Mixing them makes the ladder meaningless, because a reasoning error has no `surface` to patch. Origin 2026-08-14: the ledger already existed with 254 lines and was referenced nowhere auto-loaded, so it never fired.

- **Data tools are verified on REAL data, not fixtures; duplicated domain logic gets ONE source of truth.** Any `tools/*.py` that reads/parses/aggregates a real data file (pipeline, networking, outreach, todos) is not "done" on a green fixture suite — run it against the live file and inspect the output; when two tools must agree, run both and diff. A green suite is an artifact of rigor that hides real-data divergence (fable-audit Theme 2: 29 closed companies mis-counted as "active," undetected by a passing suite). When the same domain rule (stage classification, schema parsing) appears in a 2nd tool, consolidate it into one module + a single-source-of-truth guard test + a cross-tool parity test — never patch the copies in parallel. Exemplar: `tools/stage_vocab.py` + `tests/scripts/test_stage_classification_consistency.py`. Full rule: [[verification-umbrella]] `verify_data_tool_on_real_data_not_fixtures` + `memory/feedback_consolidate_duplicated_domain_logic_and_verify_on_real_data.md`.

## Self-Improvement Loop

After any user correction, run the **full tiered protocol** — not just a lessons.md row. The tier ladder (per [[feedback_llm_self_policing_fails]]: memory < skill < hook < independent reviewer) determines *where* the rule lives; the steps below determine *how* it gets there.

### Step 1 — Capture at memory tier (always)

1. **Create** `<memory-dir>/feedback_<kebab-case-slug>.md` (the auto-memory folder, `~/.claude/projects/<project-slug>/memory/`; exact path in `CLAUDE.local.md`). **All six `metadata` keys are mandatory for `type: feedback`:**

   ```yaml
   ---
   name: feedback_<kebab-case-slug>
   description: <one line, used for recall relevance>
   metadata:
     node_type: memory
     type: feedback
     occurrences: 1        # 1 at creation; each repeat fire: the bump command of tools/memory_write.py, the --fire text (what, YYYY-MM-DD) put in by file
     promoted: no          # no | partial | "<tier>, <date>" (yes, skill, hook, principle, hard-rule, framework, script, doc, schema) | pointer form below
     reopen_gate: "<trigger + target; MUST name a number ('3rd fire'), never 'the next dated fire'>"
     reopen_at: 3          # the number the gate names; due when occurrences >= reopen_at (none = never due)
     last_cited: YYYY-MM-DD
     promoted_date: YYYY-MM-DD   # these set on exit only; promotion_schema.py BLOCKS
     exit_path: exit1            # exit1 | exit2 | skill | terminal
     detector_signature: "..."   # REQUIRED for exit2
     exit1_gate: tools/check_x.py   # REQUIRED for a completed exit1: the gate that blocks
     exit1_evidence: tests/scripts/test_x.py::test_blocks_origin   # pytest node I8 runs
     skill_file: .claude/skills/<name>/SKILL.md   # REQUIRED for exit_path skill; must exist
     skill_step: "<the step that now carries the rule>"   # REQUIRED for exit_path skill
   ---
   ```

   **Pointer forms** (a rule leaving the backlog without a gate): `superseded by <dated ruling or path>`, `merged into <memory file>`, `parked by <ref, YYYY-MM-DD>`. State fields go through `tools/memory_write.py`; `check_memory_frontmatter_write.py` blocks other writers.

   **`occurrences` / `promoted` / `reopen_gate` / `last_cited` are the ONLY keys `tools/scan_promotion_candidates.py` reads** — the detector that `/standup` runs through `tools/attention.py`. A memory file without them is **invisible** to it: the rule accumulates fires while reporting as a first-timer, and no promotion ever surfaces. Prose alone does not register. (384 of 403 `feedback_*.md` files, 95%, were invisible this way until it was fixed 2026-08-13.)

   - **Rule:** the new rule, plainly stated
   - **Why:** the underlying principle
   - **Origin:** the specific incident that triggered the correction (date + concrete trace)
   - **How to apply:** the operational test ("when X happens, do Y")
   - **Connections:** `[[wikilinks]]` to related memory rules — link liberally even if the target doesn't exist yet
   - **Tier ladder:** name the next promotion target (skill / hook / framework) and the trigger condition

   **If the rule is about absence-assertion, verification-before-claim, or hook/skill effectiveness**, default to skill or hook tier — NOT memory tier — and check the family-N count across [[verification-umbrella]]. These failures compose silently, and memory-tier capture alone has a documented track record of not preventing recurrence.
2. **If the correction refines an existing rule**, update that file with a dated supplement section instead of creating a duplicate.
3. **Do NOT write an index entry.** The corpus is a **ledger** queried by `grep`. The 11 `index-<topic>.md` shards are **frozen 2026-08-25: archived, never deleted.** The rule file IS the record. Write to MEMORY.md only for `exit_path: exit2`.
4. **For email/outreach corrections specifically:** also add a row to `memory/lessons.md` Section 2 (Occurrences=1, Promoted=No). Recurring → increment Occurrences. If Occurrences ≥ 2 and Promoted=No → update `framework/style-guidelines.md` "Nick's Voice" section and set Promoted=Yes. This email-specific path does NOT replace the auto-memory file.

### Step 2 — Plan promotion via REOPEN gate (when build cost > 5 min)

If the structural fix (skill edit / hook addition / framework rewrite) takes more than a few minutes and you're not building it now, **record the REOPEN gate in the rule file's `reopen_gate` frontmatter** (`tools/scan_promotion_candidates.py` reads it), or, when the fix belongs to a workstream, in that `data/workstreams/` file. Do not add a parked todo. Per [[feedback_defer_todos_as_reopen_gates]].

- **The REOPEN gate is mandatory.** "Build by [date]" is the failure mode; "REOPEN when this fires a 2nd time" is the correct shape.

### Step 3 — Promote when gate trips

When the REOPEN gate condition is met (2nd occurrence, threshold crossed, etc.):

**Two exits, NOT equal.** **`exit1`** (BLOCKing hook / schema field / check) is verifiable and **must be tried first**; a PRESENCE-only check is not a valid exit1. **`exit2`** (always-loaded) is **the residual**, priced by a `detector_signature` (**never waived**; validate via `tools/detector_probe.py`), an eviction, and a probation review. `promotion_schema.py` BLOCKS on all three. Detail: `output/analysis/082526-self-learning-loop-plan.md`.

Record `promoted_date` + `exit_path` (and for `exit1`, `exit1_gate` + `exit1_evidence`), or the promotion is unobservable and the drain rate cannot be measured.

- **Trace to source before building a guard (mandatory).** Before adding a hook or any forward-guard, ask: *what artifact or instruction generated this bad input?* If a doc, skill, template, or printed-help string prescribes the failing pattern, fix THAT in the same pass. A forward-guard over a poisoned source leaves the recurrence intact — the guard just trips on every run while the source keeps emitting the bad pattern. (2026-06-02: `check_bare_python.py` was built to block bare `python` while 13 skill docs + tool docstrings still prescribed it.)
- **Back-propagate to existing artifacts (mandatory for greppable rules).** A newly-learned rule is enforced FORWARD by default; the artifacts that ALREADY violate it must be swept in the same pass. When the rule has a greppable violation signature, run `PYTHONIOENCODING=utf-8 python3 tools/audit_rule_violations.py --pattern` with the signature put in by file (the path `tools/outside_text.py value-path` prints) and sweep or surface every existing hit. Skipping this is how a rule sits "captured" for weeks while broken artifacts accumulate.
- **Name the target surface AND when Nick last ran it (mandatory before any skill-tier promotion).** A rule anchored to a surface that never fires is **worse than an unpromoted rule**: the promotion flips `promoted: yes`, the rule leaves the backlog, and the detector stops surfacing it. Rank surfaces by whether they need Nick at all: **launchd job > hook > CLAUDE.md (auto-loaded) > `/standup` > a skill he invokes occasionally > a skill he rarely invokes**. `/standup` yes; `/weekly-review` and `/memory-refresh` no. If the only sensible home is a rarely-run skill, land it there but say so plainly and do NOT treat it as closed. (2026-08-13: two promotions landed on `/weekly-review` and `/memory-refresh` hours before Nick said he doesn't run them — correct content, dead surface.) **The same applies to a new tool:** name the auto-loaded surface that will invoke it (a hook, a launchd job, a skill step, `/standup`), or it is dead on arrival. `tools/friction_log.py` held a 254-line ledger that nothing referenced or ran until 2026-08-14.
- **Skill-tier promotion:** edit the relevant skill SKILL.md so the rule is a mandatory step, not implicit context.
- **Hook-tier promotion:** add a `check_*.py` hook in `tools/` and wire it into `.claude/settings.json`. **PreToolUse: BLOCK (exit 2) or don't build it** — an exit-0 WARN goes to stderr, which Claude Code never surfaces. Too soft for BLOCK? **`UserPromptSubmit` is the fourth option and the only one where a non-blocking hook still reaches the model** — stdout IS the injection channel there, so exit 0 delivers — but **none is wired in any layer** (2026-09-15); the one attempt, `check_status_query_verification.py`, is built and **deliberately unwired** on precision. Otherwise a `Stop` hook, pre-commit, or a skill step. **Wiring any gate takes TWO measurements — restraint (replay real history) AND mutation survival — which fail independently.** Per [[feedback_warn_vs_block_hook_design]] (its "default to WARN" form is **superseded**). Scaffold from `tools/HOOK_AUTHORING.md` (command-position regex + quote-stripping + clean/block tests + mandatory live smoke) so the new hook doesn't repeat the command-position-not-substring blind-spot class.
- **Framework-tier promotion:** for tonal/voice rules with Occurrences ≥ 2, update `framework/style-guidelines.md` "Nick's Voice" section (the email/outreach path above).
- **Hard-rule promotion:** for project-tier rules unmissable in any session, add a bullet to the `## Hard Rules` section of this file. Reserve for rules that meet the bar: structural, unambiguous, and bypassable by skill-tier defects.

### Step 4 — Scan on relevant sessions

Scan `memory/MEMORY.md` (auto-loaded every session — Critical Context + the Topic Shards router) at the start of relevant work, and `memory/lessons.md` on skill-edit / data-ops / CV-gen sessions. For anything beyond Critical Context, find rule files with `grep` over the memory folder; the `index-<topic>.md` shards are frozen archives. Full memory files load on demand via recall.

**Origin incidents behind these steps, plus the anti-pattern list** → `docs/self-improvement-loop.md` (private, local only). Read it when you want the incident a step came from, when deciding whether a step applies to an edge case, or when auditing whether this loop is working. **That file contains no directives and does not restate this protocol** — the procedure lives here and only here, so there is nothing to keep in sync.
## Repository Structure

```
framework/         Workflows, methodologies, style guides, templates
coaching/          coached-answers/, pressure-points/, anti-pattern-tracker.md, progress/
data/              Owner data (profile.md, goals.md, professional-identity.md gitignored)
  ├─ company-notes/, industry-notes/, projects/
  ├─ people/               Per-person relationship dossiers (active relationships only; no date prefix)
  ├─ (project-background/ is NOT here: sealed, in a sibling directory outside the repo)
  ├─ reflections/          Snapshots of Nick's processing (date-prefixed)
  └─ workbooks/            Reusable frameworks (no date prefix)
.claude/skills/    Slash-command skill definitions (count: ls -d .claude/skills/*/ | wc -l)
memory/            ⚠️ THREE PHYSICAL ROOTS, not one. Resolve before asserting any file is absent.
  ├─ ~/.claude/projects/<project-slug>/memory/
  │                    THE LIVE TIER (910 files, measured 2026-09-15). MEMORY.md (router + Critical
  │                    Context), index-<topic>.md shards (11), all feedback_/reference_/
  │                    project_/user_ files, archive-*.md. Does NOT hold lessons.md.
  ├─ <repo>/memory/    `memory/lessons.md` and `memory/friction-log.md` resolve HERE; `memory/feedback_*` and `memory/reference_*` resolve to the auto-memory folder above.
  │                    Holds lessons.md, friction-log.md, archive-2026-04-orphans.md. Gitignored.
  └─ <repo>/memory/canonical-sidecar/ + global-claude-mirror/
                       BACKUP DESTINATIONS ONLY, rsync'd by tools/backup-data.sh so the
                       out-of-repo live tier reaches the nightly private-repo backup.
                       NEVER search these: they duplicate every hit. NEVER delete them:
                       they are required for backup coverage.
tools/             Python scripts (PDF, preprocessing, atomic writes, launchd schedules)
output/            Generated outputs — company-first hierarchy
```

## Output Conventions

**Company-first hierarchy.** Every named entity gets `output/<slug>/` (slug = lowercase-hyphens). Dossier matches folder name (`output/<slug>/<slug>.md`, no date). All other files date-prefixed `MMDDYY-[descriptor].md`. Flat `output/MMDDYY-*.md` only for entity-less one-offs.

**Do not write a session handoff. Cross-session state goes to `data/workstreams/`.** 22 accumulated in `output/analysis/` + flat `output/`, each with an invented format and no disposition, so no reader could tell which was authoritative; one landed the day the registry replacing them shipped. **A workstream needs a decision open across sessions AND state a future session would re-derive** — only one, and it is a todo (`tools/todo_write.py`); derivable numbers go in a `PROBE`, never typed. `tools/check_handoff_producer.py` (PreToolUse) BLOCKS **creating** such a `.md` **in those two dirs only**. **The rule is broader than the gate**: `output/<slug>/` is ungated, and Bash bypasses exist (`cd x && >f`, `cp -t`, `touch`) incl. stripping a banner (3 P0 open, 2026-09-15). A Write-path backstop, not proof. The 22 carry a `<!-- DISPOSITION: {...} -->` banner enumerated by `tests/scripts/test_handoff_disposition.py`; **`live`/`reference` ones remain authoritative** — read the banner before trusting or retiring one.

`data/company-notes/<slug>.md` and `data/industry-notes/<slug>.md` hold free-form personal context. Append `## YYYY-MM-DD | [context]` entries. Generative skills read these automatically.

### Per-Person Relationship Dossiers (`data/people/<slug>.md`)

The judgment layer for an active relationship, distinct from the flat roster. Sharp boundary:

- **`data/networking.md`** = the roster + raw interaction log. Every contact, full message content, append-only, transactional. Mutated via `networking_write.py`.
- **`data/people/<slug>.md`** = the synthesized dossier for the ~active relationships only: Where This Stands, Pressure Points, Commitments (what they committed to), What I Owe, Touchpoints (pointers, not pastes), Next Move. NOT a duplicate of the interaction log; it is the "where does this relationship stand and what's my play."
- **`data/when-i-land.md`** = contact once an offer is signed, with news not an ask. Append-only.

slug = person name lowercased, accents folded, spaces→hyphens (matches the `output/<slug>` convention, e.g. `first-last`). Created on demand via `/networking promote` (or `person_write.py create`), never auto-created for every contact: anti-sprawl by recruitment. The structured sections (Commitments / What I Owe / Touchpoints) are atomic dated appends via `person_write.py add-entry`; the freeform sections are edited via re-read + Write. Read-consumers: `/networking`, `/follow-up`, `/cold-outreach`, `/draft-email`, `/prep-interview` load `data/people/<slug>.md` when present. Template: `framework/templates/person.md`. Exemplar: `data/people/<slug>.md`. Origin: comparison against an external personal-OS system, E2 (built 2026-06-01).

## Data Files

### Write-Only Files (use Write or atomic scripts, not Edit)

Edit silently fails on rows >500 chars. Mutate via:

- `data/job-todos.md` → `tools/todo_write.py` (`audit` finds Pending rows stranded in Completed, invisible to `done` and to the Active list)
- `data/job-pipeline.md` → `tools/pipe_write.py`
- All `output/**/*.md` dossiers → re-read and Write full content

PostToolUse hook warns when Edit hits an affected file.

### Decisions, accomplishments, and personal-exploration files

> **Moved 2026-08-14 → `docs/data-file-conventions.md`** (private, local only)
> (verbatim; relocated to hold this file under its 40 KB always-loaded budget).
>
> **Read it before:** writing to `data/decisions.md` or `data/accomplishments.md` ·
> routing a `/remember` capture between those logs · creating a reflection, workbook,
> personal processing doc, or identity file · deciding whether a new file takes a `YYYY-MM-DD-` prefix.
>
> **It covers:** the two append-only logs and their boundaries; the four kinds of personal
> exploration and which get date prefixes; the two-tier pattern for sensitive captures; the reflections
> two-voice pattern.

### Identity docs, workbook destinations, and the project schema

> **Moved 2026-09-03 → `docs/data-file-conventions.md`** (private, local only)
> (verbatim; relocated to hold this file under its 40 KB always-loaded budget). The workstream
> part was written there 2026-12-04, not moved.
>
> **Read it before:** writing to `data/profile.md`, `data/professional-identity.md`, or
> `data/goals.md` · routing the output of a `data/workbooks/*.md` exercise ·
> creating or editing a file in `data/projects/` · creating, retiring, or tagging a to-do
> to a workstream in `data/workstreams/`.
>
> **It covers:** the three-identity-doc boundary table and its boundary rules (comp facts
> live in `goals.md` only; work style in `professional-identity.md` only); the
> workbook-output destination table; the `data/projects/*.md` schema and its Type values;
> the workstream lanes, their boundary rules, and `workstream_write.py`, the only writer of
> `data/workstreams/*.md` (every tool that writes one calls it).

### Resume Bullets vs Spoken STAR Stories — Different Artifacts

Same underlying experience, different forms. Do not conflate.

- **Resume bullets** → `data/projects/<name>.md` → `Key Achievements`. Written, scannable. Used by `/generate-cv`, `/apply`, `/cover-letter`. Optimized for the 6-second resume scan.
- **Spoken STAR stories** → `coaching/coached-answers/<question-type>.md`. Conversational, practiced. Used by `/prep-interview`, `/voice-export`, `/debrief`. Optimized for spoken delivery — pacing, hedging-removal, emotional arc.

Never use a CV bullet as an interview answer or a spoken story as a CV bullet.

## Research Dossiers

**Two-speed reading design:**
1. **Executive Summary** — thesis, opportunity rating, top reasons/risks, next action. Scan in 2 min.
2. **Full dossier** — every section opens with bold **BLUF** sentence. Scan all BLUFs in 60 sec.

**Evidence rules:**
- Source tiers: A (primary/official), B (reputable secondary), C (aggregator/crowd — flag).
- High-impact claims tagged `[Confidence: High|Med|Low, as of YYYY-MM]`.
- Contradictions: show both sources, mark `[Needs verification]`.
- Self-reported metrics: always qualify ("they report" / "self-reported"). Never present as independently verified.
- Both `/research-company` and `/research-industry` include Evidence Summary Table and contradiction audit.

**Refresh:** Fresh dossier (<14 days) — offer "view existing" or "refresh." On refresh, include `## What Changed`. Flow: `/research-industry` → `/research-company` → `/cold-outreach` or `/follow-up`.

## Frameworks, Resume Standards & Interview Workflow

> **Moved 2026-09-14 → `docs/framework-index.md`** (private, local only) (verbatim, by
> `/trim-context-file`; both sections measured rule density 0.00).
>
> **Read it before:** applying the McKinsey 7-step method or building an issue tree · running an
> irreversible SMB decision (takeover, lease, capital) · producing any artifact an audience will
> scan first (prep PDF, dossier, cover letter) · tailoring a CV or running the 20-point checklist ·
> prepping or debriefing an interview.
>
> **It covers:** `framework/problem-solving-mckinsey.md`, `framework/smb-decision-analysis.md`,
> `framework/slide-craft-mckinsey.md`, `framework/application-workflow.md`,
> `framework/interview-workflow.md`, and `framework/answering-strategies/` — what the method
> inside each one actually is, not just that it exists.

## Tools & Environment

**All `tools/*.py` scripts require a `PYTHONIOENCODING=utf-8` prefix or they crash on Unicode.** Python 3.10+.

**Environment detail, tool tables, and per-workflow recipes** → `docs/tools-reference.md`. Read **before invoking any `tools/*.py` script** (argument order, flag placement, `--repo-root` position), before touching `tools/launchd/`, before writing an email draft or rendering a CV PDF, after an interview, or when a gitignored private config file appears to be missing. Contains: atomic write scripts, launchd background jobs, private local config, multi-agent workflow templates, the RenderCV pipeline, the `.pending-draft.txt` format, the post-interview 6-step workflow, and the Python/PEP-604 version constraint.

**Gotcha that must never depend on recall:**
- **Never create, truncate, or `touch` a file in `tools/launchd/logs/` from a Claude Code Bash call.** Files created that way inherit a `com.apple.provenance` xattr that launchd cannot open, so the job dies at setup with `EX_CONFIG` (78) **before the script runs** — nothing is logged to explain it. All 8 jobs sat dead for ~18 hours this way on 2026-08-11. Fix: `rm` the log and let launchd recreate it; `xattr -d` reports success without removing the tag, and `ls -l@` is the only reliable check. Log rotation must delete, never truncate. Diagnose with `launchctl print gui/$(id -u)/<label> | grep -i "last exit code"` — a `runs` count far below what `StartInterval` implies is the tell. Full trace: `memory/reference_launchd_ex_config_provenance_xattr.md`.
## Memory Hygiene

**MEMORY.md is loaded every conversation and is the ONLY channel measured to reach the model.** Its bytes are the scarce resource: **admission requires eviction.** It holds two things only — Critical Context, and `exit2` principles (Loop Step 3).

**Keep in MEMORY.md's Critical Context block (small, always-visible, never depend on recall):** employment status, family contacts, active hard-rule-DUE items. Plus `exit2` principles, each carrying a `detector_signature` and a probation review date. Nothing else belongs here: active search context, architectural patterns, unfixed bugs, and user preferences live in their own rule file in the live tier and are found by `grep`, not by an index.

**Archive to `memory/archive-YYYY-MM.md`** (from whichever shard the entry lives in) when:
- Skill change / bug fix / migration is completed and merged (codebase is source of truth)
- Search lead resolved (move with outcome)
- "New feature" note has been stable >2 weeks
- Session-specific reminders past their date

**Check CLASS before archiving, not just the ARCHIVE flag.** A file flagged `canonical` is safe to archive ONLY if it is pure MACHINERY (canon target `-`). If it is HYBRID or PRINCIPLE, the flag means only the *machinery half* shipped — the portable kernel is still in the file and archiving strands it. Join each candidate against `output/analysis/061226-memory-sort-results.md` (`FILE | CLASS | CANON | ARCHIVE`); route HYBRID/PRINCIPLE to "hold for principles promotion." **A file absent from that dataset HOLDS** — it classified 330 files on 2026-06-12 and the corpus is larger now, so a lookup miss means *unclassified*, never *safe*. Promotion and archival are separate decisions: never flip `promoted:` and archive in the same breath, which is the coupling that caused this. Fail-safe direction: an un-archived file costs shard bytes, a wrongly-archived hybrid costs the kernel. This guard lives here because archiving happens in any hygiene pass. Full rule: `memory/feedback_dont_archive_hybrid_before_kernel_promoted.md`.

**Before deleting the source file on archive, update citing artifacts.** `grep -rl <entry-slug> .claude/skills/ CLAUDE.md docs/` — if anything still cites it, either repoint the citation to the archive rollup or leave a one-line stub file that points to `[[archive-YYYY-MM]]`. A deleted memory file with live citations is a recall dead-end (fable-audit 2026-07-07 #1: 6 skill citations stranded this way).

## Style

See `framework/style-guidelines.md` for tone, language, CV format.
