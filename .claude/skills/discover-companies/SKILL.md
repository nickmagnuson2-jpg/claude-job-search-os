---
name: discover-companies
description: Discover new target companies (or people) via the Exa Agent API, score them against your thesis, and queue them for review in the company queue /standup reads
argument-hint: "[preset-name | --query \"...\"]"
user-invocable: true
allowed-tools: Bash(*), Read(*), Write(data/discover-presets.yaml), Write(output/discover-companies/**), Bash(PYTHONIOENCODING=utf-8 python3 tools/outside_text.py value-path:*)
---

# Discover Companies (Exa Agent API)

Values reach commands only by file: write each value to a file with the Write tool, at a path you choose yourself that uses only letters, digits, `.`, `_`, `-` and `/` and is never made from the value; run `PYTHONIOENCODING=utf-8 python3 tools/outside_text.py value-path` followed by that path, then put the path it prints where a command shows `<file:NAME>`, keeping the surrounding double quotes exactly as written.

Discover *new* companies matching the user's role-shape thesis, score them
deterministically, and queue a review-gated proposal in the company queue
(`tools/company_queue.py`), which `/standup` reads.
Feeds the front of `/scan-companies` (which scores roles after you promote a
company). This skill does NOT modify `data/scan-targets.yaml`.

## Arguments

`$ARGUMENTS`: a preset name (`lane-a`, `lane-b`), or a freeform `--query` text
with optional `--criteria` text (repeatable). No argument defaults to `lane-a`.

## Steps

### Step 0: Profile guard

Verify `data/profile.md` and `data/goals.md` exist with real content (not TODOs).
If `data/profile.md` is missing/empty: STOP, tell the user to run `/import-cv`.
If `data/goals.md` is missing/all TODOs: STOP, tell the user to fill it from
`framework/templates/goals.md`.

### Step 1: Resolve the preset

If `data/discover-presets.yaml` is missing, tell the user it needs bootstrapping
and offer to draft `lane-a`/`lane-b` from `data/role-shape-engagement-lead.md` +
`data/goals.md`. Otherwise default to `lane-a` unless the user named a preset or
passed `--query`.

### Step 2: Run the discovery tool

```bash
PYTHONIOENCODING=utf-8 python3 tools/agent_discover.py --preset lane-a \
  --exclude-names-from data/scan-targets.yaml data/job-pipeline.md
```

For a freeform run, fold geo/stage constraints into the query text itself (for example, the industry, the home area and the funding range), write that text to a file, and pass it by file:

```bash
PYTHONIOENCODING=utf-8 python3 tools/agent_discover.py --query "$(cat -- <file:query>)" --entity company --exclude-names-from data/scan-targets.yaml data/job-pipeline.md
```

Discovery runs on the **Exa Agent API** (`tools/agent_discover.py`, engine
`agent_core.py`). It prints JSON: `candidate_count`, `cost`, per-field
`grounding` citations, and a score-sorted `candidates` list. Add `--entity person`
for cross-company people discovery (e.g. `--preset deployment-leads`); people are
surfaced with role/company/location, not scored. Agent runs take ~1-10 minutes;
use `--async` to get a `run_id` back immediately and `--collect <run_id>` later.
If the tool returns a JSON `error` (e.g. EXA_API_KEY unset, run failed), relay it
and stop. (The old Websets path `webset_discover.py` is retired — Websets 401s for
this account and is deprecating in favor of Agent.)

### Step 3: Annotate (judgment layer)

**FIRST, reconcile against the pipeline (MANDATORY, before any annotation).** The discovery
tool reasons from the public web and cannot see `data/job-pipeline.md`, so a company already
closed arrives looking exactly like a fresh lead:

Write every candidate name, one per line, to a file at `output/discover-companies/` plus a file name you choose (letters, digits, `.`, `_`, `-`), never one made from a company name. Write that file's path to a second file, the `names_path` file, and pass it by file:

```bash
PYTHONIOENCODING=utf-8 python3 tools/pipeline_reconcile.py --repo-root . --format markdown --names-file "$(cat -- <file:names_path>)"
```

Pass every candidate. Exit 1 means at least one is already tracked; **exit 2 means the pipeline
could not be read and the result is not an all-clear.** Carry the verdict into the queued proposal (`pipeline_note`) so
the reviewer sees it:

- **`Previously closed`** — annotate with the stage and date. **Never silently drop it.** A closed
  loop is information the reviewer may still want, and a company that simply vanishes from the
  proposal leaves nothing for anyone to notice.
- **`Mixed history`** — has both closed and live rows. **Never exclude.**
- **`Similar names`** — resolved by nobody. Check by hand before writing anything about it.

Origin: `feedback_diff_agent_recommendations_against_closed_rows`.

Then, for each candidate, add a one-line fit read the deterministic score cannot capture:
- Which lane it fits (A enterprise / B SMB-trades) and why.
- Mission/energy alignment against `data/goals.md` and `data/professional-identity.md`.
- The home-area nuance: a `geo_flag: true` means the HQ is in the user's region or a
  nearby town but not home, or unknown (`geo_band` says which: home, nearby, region,
  remote, excluded, unknown; data/location.yaml sets the policy) - call that out.
- **Founding-team read (added 2026-08-26) — a RANKING signal, never a rejection.** From public
  data only (LinkedIn, the company site, an Exa `category:people` lookup), answer one question:
  **is there anyone on this team who has done the commercial or delivery craft before?** Report
  what you actually found in one line — approximate headcount, roughly how many non-engineers,
  and the founders' prior roles — then tag the candidate:
  - `bench: yes` — someone has held the seat or an adjacent one (an ex-consultant founder, a
    commercial lead with delivery history, a second-time operator).
  - `bench: thin` — engineer-heavy with one recent commercial hire.
  - `bench: unknown` — public data too sparse to say. **This is a real and common answer. Say it.**

  **Sort `thin` and `unknown` down in the Step 5 chat table; do NOT drop them.** (The queue and
  `/standup` keep their own order, by score; they show the `bench` tag on each line.) Two reasons this is not a filter: public
  data is stale often enough to matter (in one case Exa's tenure figure for a target's commercial
  lead was contradicted by what he said on the call), and the part that actually decides it — whether the
  guidance is real, whether there is any structure — is not visible from outside and needs the
  conversation. Per the `goals.md` non-negotiable added 2026-08-26. Worked example: a target
  company would have tagged `bench: thin` and sorted down; it still would have been worth the cold
  email, and the call is what settled it.
- Recommend or hold.

Do NOT re-score; the number is deterministic. You are adding judgment on top — the founding-team
read is a sort key and an annotation, not an input to the score.

### Step 4: Queue the proposal (the company queue `/standup` reads)

Discovery output waits in the company queue, not in `data/inbox.md` (funnel-intake
decision 3, 2026-11-06). `/standup` shows the queue and the user accepts or rejects each
company there (`tools/company_queue.py decide`), which is what turns a company into a
scan target. Write through the queue's own writer, never a raw Write: it holds the file
lock and skips a company already pending or already decided.

Write one JSON list, one object per candidate, to a file with the Write tool at `output/discover-companies/` plus a file name you choose (letters, digits, `.`, `_`, `-`), never one made from a company name. Text from the web goes in as JSON strings and nowhere else. The list looks like this (the blanks are what you fill in):

```json
[{"name": "Acme AI", "description": "<from the tool>", "score": 9,
  "lane": "A", "geo_band": "home", "geo_flag": false, "stage_text": "Series C",
  "fit": "<one-line fit read>", "url": "<careers link>", "slug_guess": "acme-ai",
  "recommendation": "promote", "bench": "thin", "bench_note": "<what you found>",
  "pipeline_note": "Previously closed: <stage, date>"}]
```

Then queue it, the path to that file in the `candidates_path` file:

```bash
PYTHONIOENCODING=utf-8 python3 tools/company_queue.py --repo-root . add --preset lane-a --json-file "$(cat -- <file:candidates_path>)"
```

| Step 3 / table field | Key |
|---|---|
| Score | `score` (copy the tool's number, never re-score) |
| Company | `name` |
| Lane (A / B) | `lane` |
| Home area? | `geo_band`, `geo_flag` (copy from the tool) |
| Stage | `stage_text` (the tool's own key) |
| Fit read | `fit` |
| Careers | `url` |
| Slug guess | `slug_guess` (the tool's own key) |
| Rec (promote / hold) | `recommendation` |
| Founding-team read | `bench` (`yes` / `thin` / `unknown`) and `bench_note` |
| Pipeline reconcile verdict | `pipeline_note` (omit when the reconcile found nothing) |

Use the preset name you ran (`--preset lane-b`, or `--preset freeform` for a `--query`
run). For `--entity person` runs pass `--entity person` and the tool's `role`,
`company`, `location`. The command prints `{"status": "ok", "added": n, "skipped": n}`;
a skipped company is one already in the queue or already decided there. Check the
result with `tools/company_queue.py --repo-root . read --top 25`.

Never write to `data/scan-targets.yaml` from this skill - promotion is the user's
explicit, gated action, through `company_queue.py decide`.

### Step 5: Present

Show the sorted table in chat and report `candidate_count` / `excluded_count`.
If the JSON has `partial: true`, the Webset hit the timeout - say so and note the
results are incomplete (re-run or raise `--timeout`). Free tier caps a run at 25
results; mention that if the count is at the cap. Then say they are queued for
`/standup`, where accepting one makes it a scan target; then `/scan-companies`
scores its roles.

## Hard rules

- No em dashes in any drafted output.
- Review-gated: nothing auto-enters `scan-targets.yaml`.
- If `EXA_API_KEY` is unset, the tool returns a JSON error - relay it and stop.
