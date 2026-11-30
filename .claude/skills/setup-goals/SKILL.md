---
name: setup-goals
description: Identity-aware goals setup — reads professional-identity.md, derives what it can, then asks only the fields it can't infer (comp, stage, geography, phase, thesis) and writes data/goals.md and data/location.yaml
argument-hint: (no arguments needed)
user-invocable: true
allowed-tools: Read(*), Write(data/goals.md), Bash(PYTHONIOENCODING=utf-8 python3 tools/career_scanner/company_scorer.py write-location:*)
---

# Setup Goals — Identity-Aware Goals File Builder

Bootstrap `data/goals.md` from your professional identity. Reads `data/professional-identity.md` first, derives industries, non-negotiables, and priority stack from it, then asks only for the 5–6 fields that identity doesn't cover.

## Instructions

### Step 1: Check Prerequisites

1. Check that `data/professional-identity.md` exists and contains real content (not just a stub).
   - If missing: "⚠️ `data/professional-identity.md` not found. Run `/extract-identity` first to build your professional identity file — it's the foundation this skill builds on."
   - If it exists but is mostly empty/placeholder: proceed with Step 2 anyway, but note you'll need to ask more questions.

2. Read `data/professional-identity.md` in full.

### Step 2: Derive What You Can

Scan the identity file for these sections and extract:

- **Target industries / sectors** — look for Career Direction, Target Industries, or similar headings
- **Hard filters / non-negotiables** — look for "Not pursuing", "Hard filters", "Non-negotiables", or a "Won't do" list
- **Priority stack** — look for Values Hierarchy, Priority Stack, or What Matters Most
- **Work style** — look for Work Style, Environment preferences, or culture fit signals
- **Role types / titles** — look for Target Roles, Career Direction, or title aspirations

### Step 3: Show Derived Snapshot

Display a confirmation block so the candidate can see what you found before asking questions:

```
From your professional-identity.md, I can see:

**Target industries:** [list — or "not specified"]
**Role types:** [list — or "not specified"]
**Priority stack:** [list — or "not specified"]
**Non-negotiables / won't-do:** [list — or "not specified"]
**Work style signals:** [list — or "not specified"]

I'll carry these into goals.md without asking you to repeat them.
Here's what I still need:
```

If any section above shows "not specified", note that the candidate may want to run `/extract-identity` to fill those gaps, but don't block — continue with the questions.

### Step 4: Ask for Missing Fields

Ask for only these fields — present them as a numbered list so the candidate can answer all at once:

```
1. **Search thesis** — one sentence: role + company type + your narrative hook.
   [If identity gave you enough to suggest one, offer a draft: "Suggested: '[draft thesis]' — edit or replace entirely."]

2. **Role types** (ranked 1–3, most to least preferred)
   [Skip this question if you already extracted clear role types from identity with enough specificity for a ranked list.]

3. **Company stage / size preference** — e.g., Series A–C, growth-stage, public, any
   [Identity rarely specifies this — almost always ask.]

4. **Geographic constraint** — which city is home, which nearby towns you would commute to
   (or not), the wider area you'd accept, and whether remote-only roles count.
   [Ask even if identity names a city — identity might say "prefer X" without the flexibility.]

5. **Comp floor** — minimum base you'd accept, and total comp target (base + bonus + equity value)
   [Identity never has this — always ask.]

6. **Current phase + target offer date** — where are you in the search right now, and by when do you need an offer?
   (Exploring / Active / Interviewing / Negotiating + target date)
```

Wait for responses before proceeding.

### Step 5: Write data/goals.md

Using the template from `framework/templates/goals.md` as the structure, write `data/goals.md` with:

- **Search Thesis** — from the candidate's answer (or your suggested draft if accepted)
- **Role types** — from identity (derived) or candidate's answer
- **Company stage / size** — from candidate's answer
- **Geography** — from candidate's answer
- **Comp range** — from candidate's answer
- **Current Phase** — mark the correct checkbox; fill Phase notes with target date
- **This Week's Focus** — leave as TODO (the user fills it; Monday `/standup` drafts the week's Top 5 separately)
- **Week of** — leave as TODO
- **Success Metrics** — leave targets as TODO (candidate fills these in)
- **Notes** — add a line: `_Industries, priority stack, non-negotiables, and work style preferences are in data/professional-identity.md._`

For any field the candidate didn't answer, leave as TODO rather than guessing.

### Step 5b: Write data/location.yaml (the scan's location filter)

The career scan and `/discover-companies` read the user's location policy from
`data/location.yaml`. With no file, every location passes and the scan prints "no location
filter set". Turn the geography answer into the policy with the writer, which checks the file
with the scan's own loader before saving it:

```bash
PYTHONIOENCODING=utf-8 python3 tools/career_scanner/company_scorer.py write-location \
  --home "<home city>" --home "<its short form>" \
  --alias "<a spelling>=<a home term>" \
  --nearby "<commute town>" --region "<wider area>" \
  --remote drop \
  --check "<home city, state>" --check "<a city they would not take>" --check "Remote"
```

- `--home` (repeatable, required): the places that count as home, lowercase, including the
  short form people write ("new york", "nyc"). Add `--not-after south` style words when a
  nearby town's name contains the home name.
- `--nearby`: commute towns. Companies there are kept with a flag; roles there are dropped.
  `--region`: the wider area, kept and flagged.
- `--remote pass` only if the user said remote-only roles count; otherwise `drop`.
- Show the user the printed `checks` (the band each sample location gets: home, nearby,
  region, remote, excluded) and fix the answer if one is wrong.
- If the file already exists the writer refuses; ask the user, then rerun with `--replace`.
- Exit 2 means the loader refused the policy (for example no `--home`): nothing was written.
  Fix the arguments and rerun.

### Step 6: Confirm and Suggest Next Step

```
✅ data/goals.md written.
✅ data/location.yaml written (home: [home terms]; checks: [the printed bands]).

Profile guard check:
- data/profile.md: [exists ✅ / not found ⚠️]
- data/goals.md: ✅ just written

[If both exist:]
Profile guard will now pass — all generative skills are unblocked.

Suggested next step:
- Run `/standup` for a morning briefing now that goals are set
- Or Monday's `/standup` for the week's Top 5 priorities
- Fill in the Success Metrics targets in data/goals.md when you have a sense of your weekly pace
```

If `data/profile.md` is still missing, note: "⚠️ `data/profile.md` is still missing — run `/import-cv` to complete setup."

## Edge Cases

- **Identity file has good career direction but vague role titles:** Suggest 2–3 title options based on the direction and ask the candidate to rank them.
- **Candidate provides a thesis that's vague:** Accept it but add a gentle note: "Your thesis works — you may want to tighten it once you've applied to a few roles and know what's resonating."
- **data/goals.md already exists with real content:** Before writing, warn: "⚠️ `data/goals.md` already has content. Continuing will overwrite it. Proceed? (y/n)" — wait for confirmation.
- **No professional-identity.md:** Fall back to asking all fields including industries, priority stack, and non-negotiables. Note that running `/extract-identity` would make future updates much smoother.
