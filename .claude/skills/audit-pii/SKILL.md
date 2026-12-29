---
name: audit-pii
description: Pre-commit PII gate for the public repo. Regenerates the denylist, runs the deterministic scan over changed public files, then dispatches a fresh subagent for a semantic PII pass that catches real names/companies/emails the denylist misses. Run before committing or pushing public artifacts (tests, skills, framework, docs, tool code).
argument-hint: "(no args — scans staged + unstaged changes to public files)"
user-invocable: true
allowed-tools: Read(*), Glob(*), Grep(*), Bash(PYTHONIOENCODING=utf-8 python3 tools/gen_pii_denylist.py:*), Bash(PYTHONIOENCODING=utf-8 python3 tools/check_public_pii.py:*), Bash(PYTHONIOENCODING=utf-8 python3 tools/sweep.py:*), Bash(PYTHONIOENCODING=utf-8 python3 tools/scan_commit_messages.py:*), Bash(PYTHONIOENCODING=utf-8 python3 tools/phrase_overlap.py:*), Bash(git status:*), Bash(git diff:*), Bash(git ls-files:*), Task, Bash(PYTHONIOENCODING=utf-8 python3 tools/outside_text.py value-path:*), Bash(PYTHONIOENCODING=utf-8 python3 tools/skill_cmd.py:*)
---

# Audit PII — Pre-Commit Public-Repo Leak Gate

Values reach commands only by file: write each value to a file with the Write tool, at a path you choose yourself that uses only letters, digits, `.`, `_`, `-` and `/` and is never made from the value; run `PYTHONIOENCODING=utf-8 python3 tools/outside_text.py value-path` followed by that path, then put the path it prints where a command shows `<file:NAME>`, keeping the surrounding double quotes exactly as written.

The job-search OS repo (`claude-job-search-os`) is **public**. This skill is the
commit-time gate that stops a real contact, pipeline/target company, email, or phone
number from shipping into a public artifact (tests, `.claude/skills/`, `framework/`,
`docs/`, tool code/comments, top-level `*.md`).

Two layers, by design (per `feedback_generalize_examples_in_public_artifacts`):

- **Deterministic** (`tools/check_public_pii.py`, always-on PreToolUse hook + re-run here):
  high-precision exact match against the gitignored denylist. Catches known tokens.
- **Semantic** (this skill's subagent): high-recall judgment pass. Catches *new* names
  not yet on the denylist, ambiguous brand-words the denylist deliberately skips
  (e.g. real companies that are also dictionary words), emails, phone numbers, and
  any other identifying detail. This is the layer the deterministic hook cannot do.

Run this **before every commit or push that touches public files.** It is the
commit-flow step — there is no separate git pre-commit hook.

Step 1c reads commit messages, which exist only once committed: run the audit again after
the last commit and before the push (Step 3c requires that moment too).

## Boundary (KEEP vs SCRUB)

Per `memory/feedback_nick_pii_redaction_boundary`:

- **KEEP (public-safe):** real employers/schools (Zuora, McKinsey, Tuck, Duke, Yahoo,
  ESPN), public-figure authors (Ali Rohde, Ryan Holiday, Molly Graham), generic
  products (Notion, Stripe, Anthropic, GitHub), the user's own handle/name where already
  public, Raphael attribution.
- **SCRUB (leak):** pipeline/target companies, recruiter and contact names, real
  emails/phones, side-venture names, donor/WPI work, anything sealed.
- **Ambiguous → flag, don't auto-edit.** Surface it and let the user decide.
- **KEEP because "already public" is not final while another branch removes the token (L78,
  2026-11-29).** Pass every such token to Step 3c as `--keep-public FILE:TOKEN`. The recorder
  refuses (`keep_under_removal`) when an unmerged branch removes the token and this change ADDS
  instances. It lists the added lines apart from the carried ones. Treat the added lines as
  REMOVE. A KEEP you do not declare is not checked.

## Steps

### Step 0 — Check for leftover branches on the public remote

Read the remote refs through the read-only GitHub API. **Do not run `git ls-remote`**: every remote
is SSH through a Touch ID key, so it raises a prompt the user did not start (fired twice, see
`memory/feedback_no_network_git_without_checking_touch_id_rule.md`).

```bash
PYTHONIOENCODING=utf-8 python3 tools/skill_cmd.py remote-heads
```

The first lists every branch by bare name; the second (paged, hence `--paginate`) lists the branches in THIS repository that have an open PR (a fork's PR
with the same branch name does not count). Only `main` and the names in the second list should
appear in the first. Any other branch is a leftover: report it and ask the user to delete it in the GitHub UI (the gh token is read-only). The
repo setting "Automatically delete head branches" removes a branch when its PR merges.

**Pull refs (`refs/pull/N/head`) are expected, not a finding.** GitHub creates one for every PR
and keeps it permanently; nobody but GitHub Support can delete it, and it keeps that PR's commits
reachable after the branch is gone. So anything pushed is public for good, and the protection is
before the push: the pre-push denylist gate plus this skill's semantic pass on what is about to be
pushed. Only a PII hit inside a PR's commits makes a pull ref matter; then the remedies are a
GitHub Support sensitive-data-removal request or deleting and recreating the repo from a clean
`main`. Origin: 2026-07-07 fable-audit finding, remediated 2026-07-08 by recreation
(`memory/audit-2026-07-07.md`); rule narrowed 2026-11-05 (owner ruling) once every PR's ref was found
to trip the old "any non-main ref is blocking" wording.

### Step 0b — Full-tree + history + remote-ref sweep (mandatory before any squash, filter-repo, or force-push)

The routine Step 1 scope (changed/staged files in the working tree) is correct for a normal commit, but is **insufficient** before any history-rewriting or snapshot-publishing operation — a squashed-snapshot force-push, `git filter-repo`, or branch recreation publishes or exposes *every* file and *all* history, not just what you touched this session. A changed-file-only scan gives a false all-clear in that scenario. See `memory/feedback_pii_sweep_must_cover_siblings_and_history.md`.

Before any such operation, sweep three axes (not just the file you edited):

1. **All tracked files, not just changed ones:** `PYTHONIOENCODING=utf-8 python3 tools/sweep.py --pattern "$(cat -- <file:token>)" -i --public` across every file git does not ignore, for each denylist token (the token goes in the `token` file) and any newly-known real entity.
2. **Git history, not just the working tree:** `PYTHONIOENCODING=utf-8 python3 tools/sweep.py --pattern "$(cat -- <file:token>)" -i --public --history`, which also lists every commit on any ref, remote branches included, that added or removed the token, and every merge commit whose conflict resolution added it (it replaces a `git grep` over `git rev-list --all`, which has silently returned empty before when its list was pre-expanded). **And the content of each remote branch**, which the commit list does not show: for each branch name `remote-heads` printed, `PYTHONIOENCODING=utf-8 python3 tools/skill_cmd.py grep-ref "$(cat -- <file:ref>)" "$(cat -- <file:token>)"` (the `ref` file holds `origin/BRANCH`, the `token` file the token; case-insensitive, fixed-string, with line numbers).
3. **Contextual variants, not just exact tokens:** quoted strings, path-embedded fragments (e.g. `<topic>-<name>-transcript.md`), case variants. For short single-word company/person tokens that could also appear as a substring of an unrelated common word, use word-boundary matching (the `sweep.py` default; `--substring` is the opt-in) rather than plain substring — plain substring produces false positives that both cause false alarms and can corrupt unrelated content if fed into a `--replace-text` scrub.

Surface every hit and triage by hand for a small set. Do not report "clean" from a changed-files-only scan when the operation touches the full history/tree.

**After ANY scrub, also run the sibling sweep (mandatory, not only before history rewrites).** Once per token removed:

```bash
PYTHONIOENCODING=utf-8 python3 tools/sweep.py --pattern "$(cat -- <file:token>)" -i --public --history
```

`--public` scans every file git does not ignore (tracked and untracked), so a sibling still carrying the token is a hit; exit 1 means one remains. `history_commits` lists every commit that added or removed it; check which of those are on `origin/main` to know whether the token is already public. Word-boundary matching is the default. Origin: the 4th fire of `feedback_pii_sweep_must_cover_siblings_and_history`, caught only by running this sweep by hand after the scrub.

### Step 1 — Refresh the denylist and run the deterministic scan

```bash
PYTHONIOENCODING=utf-8 python3 tools/gen_pii_denylist.py --repo-root .
```

Then collect the changed **public, non-gitignored** files, the branch's committed changes and
the working tree's together:

```bash
PYTHONIOENCODING=utf-8 python3 tools/skill_cmd.py changed-public
```

It lists files added or modified in `origin/main...HEAD` plus every path `git status` lists, and
no ignored untracked file. Exit 1 means it could not read git: fix that, never read it as empty.
A path of your own that it does not list is public if:
- `PYTHONIOENCODING=utf-8 python3 tools/skill_cmd.py ignored "$(cat -- <file:path>)"` exits non-zero (NOT ignored; the `path` file holds the path, which must be inside this repo; it prints the matching ignore rule when ignored).

**That single condition IS the definition of a public artifact.** Anything git does not
ignore reaches the public remote on the next `git add -A`. `tests/`, `.claude/skills/`,
`.claude/workflows/`, `framework/`, `docs/`, `examples/`, `plugins/`, `tools/*.{py,md,sh}`
and top-level `*.md` are the common cases, and `check_public_pii.py` keeps them as a fast
path — but **do not use that list as the test.** It has under-covered twice: 2026-08-13
(`.claude/workflows/*.js`, tracked and public, never once scanned by the always-on hook)
and 2026-08-18 (`.claude/settings.json`, tracked, plus a stray `.claude/settings.json.bak`
that was untracked, NOT gitignored, and one `git add -A` from shipping). Both times the fix
had been to append another prefix, which treats the symptom.

Skip everything else (private `data/**`, gitignored caches, `output/**`, the denylist).
A deleted file is not listed: it ships no content and `--scan` cannot read it.

If the public-file set is still empty, report "No public files changed", skip the `--scan`
command below (on an empty list it exits 1 by design), and go to Step 1c: the branch's
commit messages still ship with the next push, so the audit is not over.

Sweep them in ONE command with `--scan`, which runs the hook's own word-boundary
matcher over a path list and applies the same public/gitignored/binary filters:

```bash
PYTHONIOENCODING=utf-8 python3 tools/skill_cmd.py changed-public \
  | PYTHONIOENCODING=utf-8 python3 tools/check_public_pii.py --scan --stdin-paths
```

Or pass paths directly: `... check_public_pii.py --scan path/a.md path/b.py`.
Exit 2 = denylist hits (in `hits[]`); exit 1 = it scanned **zero** files, which is a
failure, not a pass; exit 0 = clean.

**Exit 3 = an ambiguous-tier match has no verdict, and the audit is not done.** Each
entry of `ambiguous_unresolved[]` is `FILE:TOKEN`: a pipeline company name that is also
an ordinary word, found in that file. `ambiguous_hits[].lines` gives the line numbers.
Open each one and decide:

- it refers to the real company: replace it with a placeholder and rerun;
- it is the ordinary word: rerun with `--accept-ambiguous FILE:TOKEN`, once per entry.

There is no way to accept a token for every file, because the same word is a placeholder
in one file and the real company in another. A verdict lasts for one run and is never
stored. Report the entries you accepted in the audit summary. An accept that matched
nothing comes back in `ambiguous_accept_unused[]`; treat it as a typo to fix.

**Never hand-roll this sweep with `grep`.** Hand-rolled greps default to substring
matching, and a short brand token then fires inside unrelated common words — a 2026-08-12
pre-push sweep produced ~190 such false hits before being redone. Worse, a substring
sweep feeding a `git filter-repo --replace-text` scrub corrupts unrelated content. If you
genuinely must grep, use word boundaries with `grep -E` and `\b` around the tokens. See
[[feedback_replace_all_substring_check]].

Collect the `hits[]` entries into the findings list.

### Step 1b — Scan the changed public files for 4-word phrases shared with owner files (mandatory)

Run this whenever Step 1 found at least one public file, before the Step 2 semantic pass:

```bash
PYTHONIOENCODING=utf-8 python3 tools/phrase_overlap.py --changed
# or:
PYTHONIOENCODING=utf-8 python3 tools/phrase_overlap.py --changed --owner-file "$(cat -- <file:file>)"
```

Files for the command above: repeat `--owner-file` once for each value.

`--changed` takes Step 1's public-file set (committed changes against `origin/main...HEAD` plus
`git status --porcelain`, ignored paths dropped) and also a committed rename-with-edits and a
non-ASCII path, which Step 1's diff command misses. The owner files are
`data/projects/*.md`, `data/profile.md` and `data/goals.md` of the main checkout, read at run
time. Add one `--owner-file` for each NEEDS-OWNER or rulings file the run named.

Each output line is one group of overlapping 4-word phrases: `PUBLIC:LINE  OWNER:LINE  words=N
hash=XXXXXXXX`. The words are never printed. For every group, open the owner line and the
public line yourself and either:

- rewrite the public text into invented placeholder text and rerun, or
- keep it (an ordinary phrase, or text already public) by rerunning with
  `--keep PUBLIC:LINE:HASH`, and give the reason for each kept group in the report.

Exit 0 = no group left; exit 1 = a group is neither rewritten nor kept, and **the verdict is
not clean**; exit 2 = the scan could not run (a missing owner file, no `origin/main`, zero files
scanned): fix the cause and rerun, never read it as clean. Copy every stderr line (`scope:`,
`phrase_overlap:`, and any `--keep matched no group` line, which means a typed `--keep` did
nothing) into the report under "3b — Merge and present", and list kept groups as `KEPT-PHRASE
PUBLIC:LINE:HASH — <reason>`. Never write a group's words into the report or a public file.

**Before dispatching an outside review** (Codex, Grok, Fable), scan the assembled prompt too:
write it with `tools/codex_verify.py` and its `--print-only` flag to a file outside the repo's public
tree and run `PYTHONIOENCODING=utf-8 python3 tools/phrase_overlap.py --prompt-file "$(cat -- <file:prompt_path>)"` (the file's path goes in the `prompt_path` file); a group in a prompt is replaced with "[omitted]" before the prompt is sent.

Why: semantic passes have kept owner phrase groups in test files as an "echo of shape" that a
mechanical 4-word comparison found.

### Step 1c — Scan the branch's unpushed commit messages (always, by script)

Commit messages are published with the push, exactly as files are. Run the scanner on
every commit the push would send; never pipe `git log` by hand (owner ruling, 2026-11-28):

```bash
msgs="$(mktemp -t audit-pii-messages)"
PYTHONIOENCODING=utf-8 python3 tools/scan_commit_messages.py --messages-out "$msgs"
```

The default range is every commit reachable from `HEAD` that is not under
`refs/remotes/origin/` (the destination remote only: a commit that reached only a mirror
ref is still scanned). Pass `--base <ref>` for an explicit `<base>..HEAD`, `--remote <name>`
for another destination, `--tip <ref>` once per ref when the push sends a ref other than
`HEAD`.

The script also reads the branch's landing description, `output/landing-descriptions/<branch>.md`
in the main checkout, because `land_branch.py` publishes it as the merge commit's message. Its
stderr line says which file it read, or `landing description: none`. When a description is written
or changed after the audit, run this step and Step 2 on it again.

What this range does not hold: the `Merge-push:` trailer `land_branch.py` adds after the audit. Nothing reads that trailer before the push until the pre-push
guard scans pushed messages (branch `prepush-guard-1129`, which imports this scanner).

- Exit 2 = a denylist token in a message; `hits[]` names each commit sha. Add each to the
  findings as `<commit SHA8 message>`. A message is fixed only by rewording that unpushed
  commit, so say so. A hit named `landing description` plus the branch name is fixed by editing that file.
- Exit 1 = the scan could not run (missing or empty denylist, a rev that does not
  resolve), or the messages file was refused or could not be written. The audit is not done; fix the cause and rerun.
- Exit 0 = no denylist hit. `warned[]` lists ordinary words that are also a pipeline
  company name; the Step 2 subagent reads those messages anyway.

The messages file goes to a temp dir, never into the repo: the scanner refuses (exit 1) a
`--messages-out` path inside a checkout that git does not ignore, because that file is the
very content this step keeps off the remote.

Keep the stderr reach line `scope: commit messages scanned, range ... | population N | included N | excluded: none`: it goes into the report
under "3b — Merge and present" in Step 3, verbatim, including when N is 0 and the line says the range is empty.

A denylist match cannot see a count, a private directory name, or a name not yet on the
list. Those are why the messages file goes to the Step 2 subagent.

### Step 2 — Dispatch a FRESH subagent for the semantic pass

Spawn one subagent (Task tool, `general-purpose`) over the candidate files **and the
Step 1c messages file** (each message under its `--- <sha>` line). Give it
ONLY the file list, the file contents, the messages, and the KEEP/SCRUB boundary above — do **not**
give it the denylist (you want an independent judgment pass that catches what the
denylist missed, per the anti-anchoring rule in CLAUDE.md / Multi-Agent Design).

Subagent instructions:
> You are a PII reviewer for a PUBLIC code repository. Below are changed files and the
> messages of the commits about to be pushed, with the branch's landing description when there
> is one (it becomes the merge commit's message). All are public, and permanent once pushed;
> a private count, metric or directory name in them is a leak too. Flag every
> count taken from live data (pipeline rows, active processes, contacts, ledger sizes), in the
> messages, the landing description and the changed files, as type `live-data count`, and
> suggest a general wording without the number. Find
> every piece of real personal/company identifying information that should not be in a
> public repo: real person names, pipeline/target company names, email addresses, phone
> numbers, physical addresses, side-venture names. Apply this boundary: KEEP real
> employers/schools/public-author names/generic products [list]; SCRUB everything else.
> **A real name/company used as an EXAMPLE, test fixture, code comment, or "Origin:"
> provenance note is STILL a leak — "it's just an example" is NOT a reason to mark it
> clean.** Flag it exactly as you would a live reference.
> For each finding return: file, line, exact text, type, KEEP/SCRUB/AMBIGUOUS, and a
> suggested generic placeholder that preserves the example's intent. Return structured
> findings only. If a file is clean, say so. Do not edit anything.

**Why the anti-rationalization line is mandatory:** subagents systematically rationalize a real name in an example/test/Origin-note as "benign illustrative data" and report false-clean — fired 3x in one session (2026-06-15) before this line existed. See `memory/feedback_pii_subagents_rationalize_examples.md`.

### Step 3 — Verify, merge, present, and gate

**Bound by `framework/review-findings-protocol.md`.** This skill already distrusts the subagent's
*clean* verdicts (see the cross-check below). The same distrust applies to its *positive* findings,
and that half was missing until 2026-08-14.

**3a — Verify each SCRUB/AMBIGUOUS finding before it gates anything.** For each one:

1. **Open the file at the cited line and quote it.** The subagent's paraphrase is not the line.
2. **Establish the token is a real entity, not a house placeholder.** This repo uses a fictional
   cast (`Jordan Lee <jordan@example.com>`, Acme AI, Northwind, `company.com`) across many public
   skill files. Grep the token repo-wide before believing it: a name appearing in nine skills beside
   `example.com` addresses is the placeholder persona, not a leak. **Cross-check first names against
   the FULL denylist entry** — a first-name collision with a real contact is not a leak.
3. **Establish exposure state, because it sets the remediation, not just the urgency.** Run
   `PYTHONIOENCODING=utf-8 python3 tools/sweep.py --pattern "$(cat -- <file:token>)" --public --history` (the history list covers every ref, `origin/main` included) and `PYTHONIOENCODING=utf-8 python3 tools/skill_cmd.py grep-ref "$(cat -- <file:ref>)" "$(cat -- <file:token>)"` with `origin/main` in the `ref` file (the content of `origin/main` now). *Already on the public remote* and
   *staged for the next commit* are different problems: the first is a history question, the second a
   working-tree scrub. Do not report the second as the first, or the reverse.
4. **Check whether the finding's evidence is itself public.** A date or oblique reference that
   resolves to a company only via a gitignored tree (`coaching/`, `data/`, `output/`) is not
   walkable by a public reader. Verify with `PYTHONIOENCODING=utf-8 python3 tools/skill_cmd.py ignored "$(cat -- <file:path>)"` and
   `git ls-tree -r origin/main --name-only`.

**Assign your own SCRUB/AMBIGUOUS/CLEAR verdict.** The subagent's is an input. It has been wrong in
both directions: false-clean on real names in examples (2026-06-15, 3x) and false-positive on a
placeholder that collided with a real first name (2026-08-14).

**3b — Merge and present.** Merge deterministic hits (Step 1) with your *verified* SCRUB + AMBIGUOUS
findings. De-duplicate by (file, text). Also list every KEEP-because-public token: a token the
subagent or you kept because it is already on origin/main (checked in 3a with `PYTHONIOENCODING=utf-8 python3 tools/sweep.py --pattern "$(cat -- <file:token>)" --history` and `PYTHONIOENCODING=utf-8 python3 tools/skill_cmd.py grep-ref "$(cat -- <file:ref>)" "$(cat -- <file:token>)"` with `origin/main` in the `ref` file). Each one becomes a `--keep-public FILE:TOKEN` argument in Step 3c, so list
them under their file with that exact FILE:TOKEN. A KEEP for any other reason (a public employer,
a placeholder) is not listed. Present grouped by file:

```
## PII Audit — N file(s) scanned
scope: commit messages scanned, range ... | population N | included N | excluded: none
Step 1b: <its stderr lines, verbatim> | exit <0|1|2> | KEPT-PHRASE: <PUBLIC:LINE:HASH — reason, one per kept group, or none>

### <commit SHA8 message>
- ⛔ SCRUB  "<text>"  (<type>) → reword the unpushed commit

### <path>
- ⛔ SCRUB  L<line>  "<text>"  (<type>) → suggest: "<placeholder>"
- ⚠️ AMBIGUOUS  L<line>  "<text>" → your call (likely KEEP because ...)
- KEEP-PUBLIC  L<line>  "<token>" → already on origin/main; Step 3c: --keep-public <path>:<token>

[If clean:] ✅ <path> — clean
```

A KEEP-PUBLIC line does not block the verdict. It is the list Step 3c passes as `--keep-public`.
If the list is empty, say so in the report ("KEEP-PUBLIC: none"), so a missing list is visible.

**No ledger table here, deliberately** — this gate runs before every public commit, and a
mandatory table on a high-frequency path is the kind of ceremony that gets skipped, which
costs more than it buys. `framework/review-findings-protocol.md` requires a ledger of
ledger-*bearing* surfaces; this one carries the obligation in the cheaper form below.

**What is still mandatory: show the disagreements and the refusals inline.** For any finding
where your verdict differs from the subagent's, add one line under that file:

```
- ↩︎ REFUTED  "<text>"  — subagent said SCRUB; <the evidence that refuted it>
```

That single line preserves the only thing the table existed to expose. **A run where you
refuted nothing and every verdict matched the subagent's is a relay, not a review** — say so
plainly in that case rather than reporting a clean pass, because a semantic agent that is
right six times out of six has not been observed yet (2026-08-14: two of six were wrong).

- **Any *verified* SCRUB finding in a file this commit touches = do not commit yet.** Offer to
  apply the generic-placeholder fixes (re-read + Write/Edit each file), then re-run to confirm green.
- **A SCRUB finding already on the public remote is NOT a commit gate** when the pending commit
  does not touch those lines — pushing adds no new exposure. Report it as a separate standing item
  with its remediation options (scrub-forward, which leaves history; or scrub plus history rewrite,
  which is what the July delete-and-recreate cost). Blocking a clean commit on a two-month-old
  public string is the overstated-severity failure, and it trains the gate to be ignored.
- **AMBIGUOUS findings** are surfaced for the user's decision, never auto-edited.
- **Known and accepted.** A small set of example-URL hostnames in `apply/SKILL.md` and
  `generate-cv/SKILL.md` were reviewed on 2026-08-14 and accepted by the user as-is. Do not re-gate a
  commit on them; surface a one-line note instead. **The list itself lives in the gitignored
  `memory/reference_accepted_public_pii_exceptions.md`** — enumerating them here, in a public file,
  with the reasoning for why each was a real entity, would disclose more than the strings already do.
  A bare hostname in an examples block reads as a placeholder; a note confirming it was a genuine
  target does not.
- **The structural gap behind that entry is worth knowing.** `gen_pii_denylist.py` harvests from
  `networking.md`, `job-pipeline.md` and `scan-targets.yaml`, so an entity that was researched and
  archived without ever entering any of those is invisible to the deterministic layer **by
  construction** — `output/archive/` holds several. The semantic pass is load-bearing there, not a
  backstop, and a green Step 1 alone does not cover it.
- **Two more gaps were found and CLOSED on 2026-09-01, both by a live leak rather than by reasoning.**
  (a) *Components.* A multi-token company was emitted only as the whole phrase plus its slug, and
  `find_pii` matches a phrase literally — so a public file naming ONE word of a two-word company was not
  a hit. 171 of 470 entries were multi-token. Distinctive components now reach BLOCK, ordinary-English
  ones the WARN tier, and a person contributes a surname but never a bare first name (the fictional cast
  would otherwise turn every placeholder into a block). (b) *Retired targets.* The list was rebuilt from
  CURRENT `data/` each run, so a company that left `scan-targets.yaml` lost its coverage while its name
  stayed in files written while it WAS a target — exactly how a retargeted-away company sat on the public
  remote on neither tier. Tokens now accumulate in a gitignored `tools/.pii-denylist-retired.txt`, merged
  into every rebuild and hand-prunable. See [[feedback_coverage_must_outlive_the_source_it_was_derived_from]].
- **What is still NOT covered, and is the next thing to build.** A single-token company whose name is an
  ordinary English word still routes to WARN, which on the write path reaches nobody. That rule
  ([[feedback_pii_denylist_drops_common_word_company_names]]) tripped its 2nd-fire gate on 2026-09-01 and
  its fix — an allowlist of actual target names that bypasses the dictionary filter — is **owed, not
  built**. Do not read the two closures above as covering it.
- **Calibration for how much the deterministic layer is worth on the semantic class.** On 2026-09-01 it
  scanned all 523 tracked files and returned **zero BLOCK hits**, in the same minute that a semantic pass
  found **nine real leaks** in six public skill files — a date-plus-outcome fingerprint, a verbatim
  sentence from a sent email, an industry vertical, and a real company published with its rank in the
  target list. None contained a denylisted token. **Never report a green Step 1 as "the public tree is
  clean."**
- **Pipeline membership does NOT imply BLOCK-tier coverage — the second gap, found 2026-08-14.**
  `gen_pii_denylist.py` routes single-token company names that are also ordinary English words to
  `tools/.pii-denylist-ambiguous.txt` (WARN) instead of the BLOCK denylist, so matching them will not
  false-positive on ordinary prose. That reasoning is sound, but **a PreToolUse WARN is exit 0 +
  stderr, which Claude Code does not surface** (`tools/HOOK_AUTHORING.md` L77). So for this class of
  company the always-on hook detects the token, prints a correct warning, and **nobody reads it**.
  A live pipeline company reached two public files that way; it was caught by hand at staging, not
  by the hook.

  Two consequences for this skill: (1) never conclude "not on the denylist" from grepping the BLOCK
  list alone — check the ambiguous list too, and prefer *running* the hook over inspecting either;
  (2) **`ambiguous_hits[]` from Step 1 is the only place this tier becomes visible.** Treat a
  non-empty `ambiguous_hits[]` as requiring an explicit verdict per entry, not as advisory noise —
  this skill is the reader that the write-path warning never had.
- **Treat a subagent "clean" verdict as a hypothesis, not a conclusion.** Cross-check
  its clean calls against the deterministic denylist scan (Step 1) and a direct grep
  for known real entities (recent `data/networking.md` / `data/job-pipeline.md` names,
  Origin-note dates that name a real person/company). Do not accept "clean" purely on
  the subagent's say-so — the failure mode this guards against is a confidently-wrong
  all-clear, which is worse than no check at all. See
  `memory/feedback_pii_subagents_rationalize_examples.md`.
- **All clean** → report `✅ PII audit clean — safe to commit.`, then do Step 3c. All clean
  requires the Step 1b line in the report with `exit 0` (or "No public files changed" from
  Step 1); a report without that line is not clean.

### Step 3c — Record the clean pass (mandatory, and ONLY on an all-clean verdict)

The pre-push guard (`tools/prepush_pii_guard.py`) BLOCKS a push to the public repo whose
pushed tip tree has no clean record (owner ruling, 2026-11-05). After an all-clean Step 3, and only
then, record it for the commit that will be pushed:

```bash
PYTHONIOENCODING=utf-8 python3 tools/audit_pii_record.py record --tip "$(cat -- <file:tip>)" --files "$(cat -- <file:n_scanned>)"
# or:
PYTHONIOENCODING=utf-8 python3 tools/audit_pii_record.py record --tip "$(cat -- <file:tip>)" --files "$(cat -- <file:n_scanned>)" --keep-public "$(cat -- <file:keep_public>)"
# or:
PYTHONIOENCODING=utf-8 python3 tools/audit_pii_record.py record --tip "$(cat -- <file:tip>)" --files "$(cat -- <file:n_scanned>)" --accept "$(cat -- <file:accept>)"
# or:
PYTHONIOENCODING=utf-8 python3 tools/audit_pii_record.py record --tip "$(cat -- <file:tip>)" --files "$(cat -- <file:n_scanned>)" --accept "$(cat -- <file:accept>)" --keep-public "$(cat -- <file:keep_public>)"
```

Files for the command above: `accept` holds one FILE:TOKEN; repeat `--accept` once for each; `keep_public` holds one FILE:TOKEN; repeat `--keep-public` once for each; `tip` holds the output of `git rev-parse HEAD`.

- `--tip` is the commit being pushed. The record is keyed to its TREE, so rewording a commit
  message keeps it, and any content change after the audit needs a new pass. The record
  does not cover messages: after any reword, rerun Step 1c and the Step 2 pass on the
  messages before pushing. Audit after the
  last commit, not before it.
- A record with any `--accept` or `--keep-public` entry must be made at a branch tip, not at
  main's HEAD or any commit already on main: there it is refused with `keep_at_tip_on_main`
  and nothing is recorded. For `--keep-public` the reason is that the removal check has no
  change over main to look at; `--accept` entries are refused there too (ruling of 2026-12-01).
- `--accept` repeats each ambiguous entry you passed to `--accept-ambiguous` in Step 1.
- `--keep-public` names each KEEP whose reason is that the token is already public: pass
  every KEEP-PUBLIC line from 3b, one `--keep-public FILE:TOKEN` each. Only this list is
  checked against unmerged branches that remove the token. `--accept` entries are not: an
  accept says the word is an ordinary word, not that the token is already public, so another
  branch removing it does not change the verdict (2026-12-02). A `keep_under_removal`
  refusal writes no record: change the added lines, then audit again.
- Never write a record for a pass with any SCRUB or unresolved AMBIGUOUS finding, for a pass
  whose semantic subagent did not run, or for a tree you did not scan.
- Check with `python3 tools/audit_pii_record.py check --tip "$(cat -- <file:sha>)"` (exit 0 = recorded).
- The only way past the guard without a record is the user typing `git push` with the `AUDIT_PII_WAIVE` variable set to a reason,
  which is recorded. Never set it yourself.
- Limit: you write the record, so it proves the pass ran to a clean verdict on that tree. It
  does not prove the pass was any good; the cross-checks in Step 3 are what make it so.

### Step 4 — On fix-and-recommit

If the user approves fixes, apply them, re-run Steps 1–3 once, and confirm a fully green
pass before handing back to the commit flow. The deterministic hook will also fire on
each Write/Edit as a backstop.

## Notes

- This skill READS and proposes; it does not commit or push. Its one write is the clean-pass
  record in Step 3c, to the gitignored `tools/.audit-pii-ledger.jsonl`.
- The denylist is regenerated each run so newly-added contacts/pipeline rows are covered
  by the deterministic layer immediately.
- Origin: 2026-06-11, hook+subagent promotion of `feedback_generalize_examples_in_public_artifacts`.
  Pairs with `tools/check_public_pii.py` (the always-on reflex) and
  `tools/gen_pii_denylist.py` (the token source).
