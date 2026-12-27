---
name: generate-cv
description: Generate a tailored CV + interview cheat sheet for a specific role — follows the 11-step resume workflow, saves to output/, and updates the pipeline
argument-hint: <job-url-or-jd> [context]
user-invocable: true
allowed-tools: AskUserQuestion, Read(*), Glob(data/*), Glob(plugins/*), Glob(framework/*), Write(output/**), Write(data/job-pipeline.md), mcp__exa__web_search_exa, mcp__exa__web_fetch_exa, WebFetch, WebSearch, Bash(python3 tools/projects_to_yaml.py:*), Bash(python3 tools/cv_merge_theme.py:*), Bash(PYTHONIOENCODING=utf-8 python3 tools/facts.py owner), Bash(PYTHONIOENCODING=utf-8 python3 tools/profile_ready.py:*), Bash(PYTHONIOENCODING=utf-8 python3 tools/skill_cmd.py:*), Bash(PYTHONIOENCODING=utf-8 python3 tools/outside_text.py value-path:*)
---

# Generate CV — Tailored Resume + Cheat Sheet

Values reach commands only by file: write each value to a file with the Write tool, at a path you choose yourself that uses only letters, digits, `.`, `_`, `-` and `/` and is never made from the value; run `PYTHONIOENCODING=utf-8 python3 tools/outside_text.py value-path` followed by that path, then put the path it prints where a command shows `<file:NAME>`, keeping the surrounding double quotes exactly as written.

Generate a fully tailored CV and companion interview cheat sheet for a specific job posting. Produces ATS-optimised output in the right format for the market and saves both files to `output/`. Quality standards, tailoring rules, and the pre-output checklist are defined in `framework/application-workflow.md`.

## Arguments

- `$ARGUMENTS` (required at minimum a job URL or pasted JD text):
  - **`<job-url-or-jd>`** (required) — a URL to the job posting, or the full pasted job description text
  - **`[context]`** (optional) — additional instructions, e.g. `"emphasize consulting work"`, `"US resume format"`, `"focus on operations experience"`

Examples:
- `/generate-cv https://jobs.northwind.example.com/ops-role` — fetch and tailor to that posting
- `/generate-cv "Operations Lead, Northwind..." "emphasize food/FMCG experience"` — pasted JD with context
- `/generate-cv https://example.com/job "US format, keep to 1 page"`

If no arguments provided, display usage:
```
Usage: /generate-cv <job-url-or-jd> [context]

Examples:
  /generate-cv https://company.com/jobs/role
  /generate-cv "Job description text..." "emphasize operations"
  /generate-cv https://company.com/job "US format"
```

## Instructions

### Entry: Profile Guard (mandatory, runs first)

Before anything else in this skill, run:

```bash
PYTHONIOENCODING=utf-8 python3 tools/profile_ready.py
```

Exit 0: continue. Exit 2: stop, show the user the `message` field of its JSON, and do nothing else in this skill. Any other exit: stop and show the error. Never fall back to a generic candidate. This check has one definition, `tools/profile_ready.py`; do not restate or re-implement it here (`tests/scripts/test_skill_profile_ready_calls.py`).

### Step 1: Parse Arguments

Parse `$ARGUMENTS`:
1. **Detect URL vs pasted text** — if the first token contains `http` or a recognisable domain pattern, treat it as a URL. Otherwise treat the entire argument (up to any quoted context string) as pasted JD text.
2. **Extract context string** — any quoted string that follows the URL/JD, or text after the job description ends.
3. **If URL detected**: use WebFetch to retrieve the job posting content. If the fetch fails, ask the user to paste the JD text directly.

### Step 2: Load Candidate Context (parallel)

Read all CV-relevant files listed in `framework/application-workflow.md` § Candidate Context Loading (the "CV" column). Skip any that don't exist, never fail.

Derive the company slug from the JD in Step 1 if already parsed, otherwise read `data/company-notes/<company-slug>.md` and the company dossier after Step 3.

Run the **Company Dossier Staleness Check** from `framework/application-workflow.md` § Company Dossier Staleness Check.

### Step 3: Analyse the Role

From the job posting text, extract:

- **Company name** and generate a slug (lowercase, hyphens, e.g. `beacon`)
- **Role title** and a role slug (e.g. `chief-of-staff`)
- **Required skills** (must-haves stated explicitly)
- **Nice-to-have skills** (preferred, bonus, or desirable)
- **Seniority level** (IC, manager, director, VP, C-suite)
- **Top 10 ATS keywords** — the most important terms to appear in the CV for ATS passage. Prioritise: job title words, required skills, industry-specific terms, tools/technologies named.
- **Market** — infer from location mentions or company HQ: `US`, `UK`, `DACH`, or `international`. Default to `US` if unclear.
- **Industry** — infer from company and role context.

### Step 4: Check Plugins

If `data/plugin-activation.md` exists, read it. Glob `plugins/*/plugin.md` and check for any plugin with `scope: cv` or `scope: all`. If found, read those plugin files and apply any instructions they contain for CV generation.

### Step 5: Select Projects & Generate Factual Stubs

1. Read `data/project-index.md` — scan all entries for relevance to the role's required skills, industry, seniority level, and company type.
2. Select **3–6 most relevant projects**. Criteria: skill overlap with required skills > industry/domain match > seniority match > recency.
3. Read the full project files for each selected project from `data/projects/`.
4. **NEVER read or use files from `data/project-background/`** — those are internal-only and must not appear in CVs.
5. Note the rationale for each selected project (will be used in the cheat sheet).
6. **Generate factual EXPERIENCE stubs.** Run:
   ```bash
   PYTHONIOENCODING=utf-8 python3 tools/projects_to_yaml.py --include "$(cat -- <file:include>)" --out /tmp/cv-experience-stubs.yaml --json
   ```

   Files for the command above: `include` holds the comma-separated list \<slug1\>,\<slug2\>,....
   Where `<slug>` matches the filename (no `.md`) of each selected project, in the order they should appear on the CV (most recent first). Read the resulting YAML — it is the **source-of-truth baseline** for company, position, date, location, and highlights. Per lesson #54, every quantified claim on the final CV must trace back to either this stub or directly to `data/projects/<slug>.md`. Tailored phrasing is fine; invented numbers are not.

### Step 6: Generate the CV YAML

The CV is emitted as a **RenderCV YAML** in the same shape as the canonical reference `output/example-ventures/042826-cos-example.yaml`. The design block is NOT included here — it is composed in from the shared theme in Step 9b.

**The header comes from the user's profile, never from this file.** Run:
```bash
PYTHONIOENCODING=utf-8 python3 tools/facts.py owner
```
It prints `header_name`, `location`, `email`, `phone`, `linkedin`, `github`, `cv_stem` and `pdf_title`, read from `data/profile.md`. Use each value as printed. It exits 2 when the profile has no Name line, or a Name with no letters: stop and tell the user to run `/import-cv`; never fill the header from memory or another file. When it prints `NOTE: no Location in profile; set Location: <City, ST>`, the location is empty: tell the user to add a `- **Location:**` line to `data/profile.md`, and never fill it from the Address line or anywhere else. Education comes from `data/education.md`. Structure:

```yaml
# yaml-language-server: $schema=https://raw.githubusercontent.com/rendercv/rendercv/refs/tags/v2.8/schema.json
cv:
  name: <header_name>
  location: <location>
  email: <email>
  phone: tel:<phone, digits and hyphens>
  social_networks:
    - network: LinkedIn
      username: <linkedin>
  sections:
    SUMMARY:
      - <3–4 line tailored summary>
    EXPERIENCE:
      - <entries from Step 5 stubs, tailored>
    EDUCATION:
      - <one entry per school in data/education.md: institution in capitals, area, degree, date, location>
    ADDITIONAL INFORMATION:          # Spec: "Additional Information" below. Every entry comes from the user's own files.
      - label: Building              # ONLY when data/profile.md has '## CV defaults: Building bullets'
        details: "(github.com/<github-handle>)\n- <bullets per the profile's Building sections>"   # the (github.com/...) link line only when the profile has a GitHub line; otherwise a short lead line, never a leading "- "
      - label: Skills
        details: <the profile's '## CV defaults: Skills line', or a line tailored from data/skills.md>
      - label: Hobbies
        details: <hobbies line from profile.md>
locale:
  language: english
settings:
  current_date: today
  bold_keywords: []
  pdf_title: <pdf_title>
```

Apply all **Tailoring Rules** and **CV Quality Standards** from `framework/application-workflow.md`. Key requirements:

- **Professional summary** — 3–4 lines tailored to this specific role. Opens with a hook tied to the company's mission or the role's core challenge. **Voice:** if `data/profile.md` has `## CV defaults: Summary voice`, follow it as written. Otherwise lead with the user's strongest results for this role, not a credential. First-person ("I ...") is acceptable for the summary.
  - **The summary names the most recent role (mandatory, SM-11).** One sentence names the most recent employer and title, whatever the positioning for this role. Leaving it out to steer how the CV reads is the user's call, never the draft's: if you think it hurts, keep it and raise it as a Step 11 decision. Origin: skills-maintenance row SM-11 (2026-10-08: a draft left the most recent role out of the summary on purpose and the user restored it on review).
- **Experience entries** — start from the Step 5 stubs verbatim. Tailor bullet PHRASING for JD relevance (emphasize keywords, lead with most-relevant impact). Do NOT invent quantified claims not present in the stubs or in `data/projects/<slug>.md`. Lesson #54: prior-CV numbers are hypotheses, source files are tests.
- **Dates follow the profile's locked CV decisions first (mandatory, SM-12).** Before setting any date, read the CV-decision lines in `data/profile.md` (date format, how a gap is handled). A locked profile decision outranks the generic checks in `framework/application-workflow.md`, including #10 (month-level dates) and #17 (gap framing): apply the profile's format to the entries it names, and record in the QC summary which check yielded and to which profile line. Origin: skills-maintenance row SM-12 (a generic date check was applied literally and overrode a locked profile decision about date format).
- **Experience ordering** — strict reverse-chronological (most recent first). Do NOT reorder by relevance — non-chronological CVs are flagged by ATS systems and confuse recruiters. Tailor through bullet selection and emphasis, not ordering.
- **Skills section.** If `data/profile.md` has `## CV defaults: Skills line`, the Skills details EQUAL the one backticked line there, and the notes under that heading bind (`tools/cv_fixed_sections.py` blocks the render otherwise). With no such section, write one Skills line tailored to the JD from `data/skills.md`.
  - Hedge words (`-adjacent`, `exposure`, `familiarity`) stay forbidden. Keep the evidence rule: every tool must trace to `data/skills.md` or a project file.
- **Additional Information.** Entries and their order come from the user's profile: Building only as above, Skills as above, then Hobbies from `data/profile.md`. Any page-placement or format rule for this section lives in the profile's `## CV defaults: Building rules`.
  - **RenderCV markup gotcha:** bullets inside a one-line entry need text or a line break BEFORE the first `- `. `details: "- A\n- B"` renders the first item as a literal hyphen. Correct: `details: "(github.com/<github-handle>)\n- A\n- B"`.
  - **Verify every number taken from a project file against its live source before it goes on a CV.** On 2026-09-23 a project file said "169 automated test files"; the repo gave 217 at that file's own as-of date and 294 on the day. A project file is a pointer, not a measurement. If the number cannot be reproduced, drop it or recount and update the project file with a dated note.
- **Building entry (only when `data/profile.md` has `## CV defaults: Building bullets`).** Its label, link line, bullets, recount commands and placement follow `## CV defaults: Building bullets` and `## CV defaults: Building rules` in the profile, word for word; tailor only when the user asks. `tools/cv_fixed_sections.py` checks the entry exists and, when the profile has a GitHub line, that it starts with `(github.com/<github-handle>)`. A user with no Building section gets no Building entry.
- **Summary must pass the McKinsey lede test (added 2026-09-14).** Apply `framework/slide-craft-mckinsey.md`
  to the SUMMARY specifically. (a) **Insight lede, not process lede** - the first sentence is a claim the
  reader could disagree with, not a category label or a chronology. (b) **No phase-counting** - "Consultant,
  then operator, now building" enumerates rather than summarizes, which that framework names directly
  ("Counting the sub-bullets is not a summary"). (c) **No empty adjectives or hedge-quantifiers** - "large"
  organization, "mostly" a change problem. (d) **No want-statements** - "that is the part I want to own" is
  a wish, not a claim; the wanting is implied by applying. The user's word for the failure mode: "it feels fluffy."
- **Rank, do not negate (added 2026-09-14, the user's own edit).** An absolute contrast asserts the other side out
  of existence and invites an instant rebuttal. "The constraint is behavioral, not technical" tells an
  engineering audience their technical problem does not exist. **"The HARDER constraint is behavioral, not
  technical"** concedes both and ranks them. Prefer the comparative in any X-not-Y construction.
- **Never downgrade a source verb (added 2026-09-14).** If `data/projects/*.md` says "Defined", write
  "Defined". A weaker verb is justified ONLY by a dated correction comment in the source file that demands it.
  Silent conservatism reads as hedging and the user will catch it: "Advised is not a strong word."
- **The user's own standing CV rules** (what may be called "production", which bullet goes to which
  kind of employer, and similar) live in `data/profile.md` `## CV defaults: Rules`. Each binds as written.
- **One engagement, one bullet (added 2026-09-14).** Do not split a single client engagement across two
  bullets to fit more detail. Merge and cut. A reader scanning bullets reads them as separate achievements.
  **Exceptions** the user has set (a named engagement that keeps two bullets) live in `data/profile.md`
  `## CV defaults: Rules`; every other engagement gets one bullet.
- **ATS keyword coverage** — verify all 10 extracted keywords appear at least once in the CV text. If a keyword is missing, find a natural place to include it.
- **Achievements over responsibilities** — lead bullets with quantified outcomes where possible (sourced from stubs, not invented).
- **No content from `data/project-background/`** — enforce absolutely.
- **No em dashes** (per CLAUDE.md hard rule) — but the EN DASH (`–`) is used in date ranges per the reference YAML.

### Step 5b: NEVER TEMPLATE OFF A PRIOR CV (added 2026-09-14, the highest-yield rule in this file)

**Generate every bullet from the Step 5 stubs and `data/projects/*.md`. A previous CV is a reference for
SHAPE ONLY (section order, roughly how many bullets, how long a line runs). Never copy its bullet text.**

Why this outranks the individual content rules below: a CV built by copying a prior CV and editing it
carries that CV's defects forward intact, and **each such defect is one an existing rule would have caught**
(a section placed outside ADDITIONAL INFORMATION, a source verb upgraded into ownership, Learnings material
presented as an achievement, a source verb silently downgraded).

**The diagnosis that matters:** no rule is missing. The copy path bypasses every content rule at once,
because a carried-over sentence never gets checked against the source the way a freshly written one does.
Defects that already shipped in the prior CV get propagated, not merely repeated. Owner-specific examples:
`framework/interview-prep-discipline.md` (private; skip if absent).

**Operationally:** open `data/projects/<slug>.md` for every bullet you write, every time. If you catch
yourself pasting a sentence from `output/<other-company>/*.content.yaml`, stop and rewrite it from source.

### Step 6a-corrections: Reconcile against source corrections (mandatory, BEFORE first render)

Run this against every source project file you drew bullets from in Step 5/6:

```bash
PYTHONIOENCODING=utf-8 python3 tools/source_corrections.py data/projects/"$(cat -- <file:file>)".md
```

Each further project file is one more argument on the same command, in the same `data/projects/` form as the first, its name read from a file of its own.

Source files carry their honesty history in HTML comments pinned to the bullet they correct. Those comments are invisible while you are reading the claim text you're paraphrasing, which is exactly how this has failed more than once, each time with the source file already read in full in the same session: a drafted bullet reintroduced an overclaimed verb that the source file had carried a dated correction against for months. Owner-specific examples: `framework/interview-prep-discipline.md` (private; skip if absent).

For each correction returned, check the drafted line against the **corrected** wording, not the original claim. A correction that says "keep this wording, but the underlying fact is X" (there is one live example) means the CV line stands and the *cheat sheet* must carry the real fact — do not silently rewrite the bullet.

**Then the check of fixed and approved text (BLOCKS the render):**

```bash
PYTHONIOENCODING=utf-8 python3 tools/cv_fixed_sections.py output/"$(cat -- <file:company_slug>)"/"$(cat -- <file:mmddyy>)"-"$(cat -- <file:cv_stem>)".yaml
```

Exit 2 means one of three things, each named with the text found:

- **A bullet departs from approved wording.** A line in `data/projects/*.md` may carry the note `Approved CV wording: "..."`. A bullet on the same topic must contain that wording word for word; other words may stand around it. Use the approved wording, or leave the point out. There is no exception for one CV. When the user wants another wording, show them the note and, on their yes, add it at the end of that project line in the same form; the newest note counts for every later CV. To keep the earlier wording allowed as well, put both into the new note, each as `Approved CV wording: "..."`.
- **An em dash** stands somewhere in the CV.
- **A fixed section the user set in `data/profile.md` is wrong:** the Skills details differ from the one backticked line under `## CV defaults: Skills line`, or the Building entry is missing or does not start with `(github.com/<github-handle>)`. The CV was templated off an older CV (fired twice, `feedback_never_template_a_cv_off_a_prior_cv`). Fix the YAML from the profile, never from a prior CV, and rerun until it exits 0. Do not render before it does: `render-cv` runs the same check before every render and refuses too, so a trim after the first render is checked again. A line printed as `NOT CHECKED` has an approval that a later note replaced, or a wording of fewer than three content words: ask the user for the wording that counts now. stdout names which checks ran; a user whose profile sets neither section passes with both "not checked". The script reads the fixed lines from the profile, so a change to them is made there, not in the script or this file.

**Why here and not Step 10b:** both failures were caught only by the 6-agent deep review, after the render. This check costs one command and runs before the expensive pass. Origin: `memory/feedback_cv_em_dash_and_source_verb_regression.md`.

### Step 6b: Inline Quality Review (mandatory — do NOT skip)

Before generating the cheat sheet, run all 20 checks from `framework/application-workflow.md` § CV Quality Checks against the CV you just produced. Fix any issues found **in place** — rewrite the CV, don't just flag problems.

After all fixes, record a QC summary using the template in `framework/application-workflow.md` § QC Summary Template.

**Summary trace (required field of the QC summary).** The Professional Summary is the one slot with no source file behind it, so a source-file audit passes it by default. Two of three summary overclaims got past `/review-cv-deep` and the user caught them in the PDF (`memory/feedback_summary_is_synthesis_that_source_auditing_cannot_reach.md`). Fill this table in the QC summary before Step 7:

| # | Summary clause (verbatim) | Backing CV bullet (role, quoted; `file:line` added in the final trace) | Verdict |
|---|---|---|---|

- **One row per clause.** Split the summary at every claim, not at every sentence. A company descriptor ("At X, a billing platform") gets a row too, marked "descriptor, sourced from `data/projects/<x>.md`".
- **One row per number that appears only in the summary** (years of experience, headcounts, totals). Compute it from the dated records in `data/projects/*.md`, never from the calendar span. The number must also appear in a CV bullet; if it does not, cut it from the summary. A correct calculation is not a backing bullet.
- **A clause with no backing bullet is cut**, or rewritten so a bullet backs it. Do not soften it. Write the cut into the Verdict column.
- **A scope qualifier in the bullet stays in the summary** or the clause is cut. "AI-in-the-development-lifecycle strategy" in the bullet does not back "the AI strategy" in the summary.
- **Two clauses that are each backed can still overclaim together.** Check the link between them: "listening that became a business case" needs a bullet that says the listening produced the case. If no bullet states the link, the joined claim is unbacked: split it or cut it.
- **AI-thesis check, one line under the table:** if a sentence makes a claim about AI and the next sentence's proof is not AI work, flag it and rewrite (neutral thesis; AI goes in a later sentence that carries its own AI proof). Write "AI-thesis check: none" when there is none.
- **A summary that reads like the JD is a warning, not a strength.** If a clause paraphrases the posting, its row must still name a bullet.

**Final trace, after the last content edit.** Step 6b runs before the CV is saved, and Step 10b can still change the summary or its bullets. So after Step 10b's fixes (or after Step 9b-verify when `--no-deep-review` is set), redo the table against the final `output/<company-slug>/MMDDYY-<cv_stem>.md`: every clause of the summary as it now reads appears exactly once, and every backing bullet carries its `file:line` in that file with a quote that matches it. A row from the earlier pass that no longer matches the file is redone, not carried over. **Every row must end Backed, Cut, or Descriptor** (Descriptor only for the company-descriptor rows above). A row that ends unbacked means: cut or rewrite the clause in the YAML, re-render, re-run Step 9b-verify, and redo this trace. **Any YAML edit, including a rewrite made in this trace or in Step 10b, voids the trace:** it is complete only when it was run against Markdown rendered from the current YAML, with no edit since. Step 11 does not start until then.

Copy the final table into the Step 11 display under "Summary trace". A QC summary without it is incomplete, and the CV is not presented.

### Step 7: Generate Companion Cheat Sheet

Alongside the CV, generate a pre-interview cheat sheet following the structure, quality rules, and markdown template in `framework/application-workflow.md` § Cheat Sheet Structure.

### Step 8: Determine Output Filenames

- Generate date prefix: `MMDDYY` (today's date)
- Use the company slug from Step 3 as the subfolder: `output/<company-slug>/`
- **CV artifacts all use the `MMDDYY-<cv_stem>` stem**, `<cv_stem>` from `facts.py owner` (the user's surname: clean person-named files for submission, no role title in CV filenames; `tools/sent_artifact_check.py` recognises a sent CV by the same stem):
  - CV YAML (content-only, no design block): `output/<company-slug>/MMDDYY-<cv_stem>.content.yaml`
  - CV YAML (final, design baked in, render-ready and reproducible standalone): `output/<company-slug>/MMDDYY-<cv_stem>.yaml`
  - CV PDF (the artifact you send): `output/<company-slug>/MMDDYY-<cv_stem>.pdf`
  - CV Markdown (rendercv-emitted, used by review skills): `output/<company-slug>/MMDDYY-<cv_stem>.md`
- Cheat sheet **does** include the role slug (it is role-specific, not interchangeable across roles at the same company): `output/<company-slug>/MMDDYY-[role-slug]-cheatsheet.md`
- If a CV file at that path already exists (e.g. two applications at the same company on the same day), append `-v2`, `-v3` etc. to ALL four CV files in the set. The cheat sheet's role-slug already disambiguates it.

### Step 9: Save CV Source YAML

Write the tailored content-only YAML from Step 6 to:
`output/<company-slug>/MMDDYY-<cv_stem>.content.yaml`

The `.content.yaml` MUST NOT contain a `design:` block — design lives in `framework/cv-themes/tuck-mbb.yaml` and is composed in by Step 9a. `tools/cv_merge_theme.py` will error if a design block is already present (that's how the duplication safety net works).

### Step 9a: Compose Theme

Merge the content YAML with the shared design theme:

```bash
PYTHONIOENCODING=utf-8 python3 tools/cv_merge_theme.py --content output/"$(cat -- <file:company_slug>)"/"$(cat -- <file:mmddyy>)"-"$(cat -- <file:cv_stem>)".content.yaml --out output/"$(cat -- <file:company_slug>)"/"$(cat -- <file:mmddyy>)"-"$(cat -- <file:cv_stem>)".yaml --json
```

The `.yaml` file is now complete and standalone — design + content baked together. Anyone with this single file can re-render the exact PDF months from now, even if the shared theme has changed since.

### Step 9b: Render PDF + Markdown + PNG

**The action checks the CV first (`cv_fixed_sections.py`, see Step 6a-corrections). When the check refuses, it prints `PAGES: none`, renders nothing and leaves the earlier PDF and PNG in the folder: they are not this CV. Fix the YAML and run it again. When the check passes, it deletes the previous PDF, then renders.** A failed render writes no PDF, so without this the last run's PDF survives and Step 9b-verify counts its pages as a pass (infrastructure-defects D5: a YAML colon in a bullet broke the render and `PAGES: 1` still printed).

```bash
PYTHONIOENCODING=utf-8 python3 tools/skill_cmd.py render-cv "$(cat -- <file:company_slug>)" "$(cat -- <file:cv_file_stem>)"
```
The `company_slug` file holds the slug and `cv_file_stem` holds `MMDDYY-<cv_stem>` (the file name without its extension). The action refuses any value that is not an ordinary name, then: runs the check, and stops there with a non-zero exit when it refuses; deletes the PDF named `MMDDYY-<cv_stem>.pdf` in the company folder; runs `rendercv render` on the `.yaml` of that name with `--pdf-path` and `--markdown-path` set to the same stem (`.pdf` and `.md`), `--output-folder rendercv_output` and `--dont-generate-html`; and prints `PAGES: n`, or `PAGES: none` with a non-zero exit when no PDF was written (a render that failed can never leave the last run's page count standing).

**No `cd`, deliberately.** `--pdf-path` and `--markdown-path` are resolved *relative to the input file* (verified against `rendercv render --help`), so the artifacts land beside the YAML exactly as before. `--output-folder` resolves the same way. **Corrected 2026-09-23:** this note used to say `--output-folder` resolves against the cwd and prescribed `output/<company-slug>/rendercv_output`; in practice that produced a nested `output/<company-slug>/output/<company-slug>/rendercv_output/`. Pass the bare `rendercv_output` and the PNGs land at `output/<company-slug>/rendercv_output/` as the later steps expect. The shell cwd resets between tool calls in this harness, which makes a relative `cd` a latent false-confirmation bug — see `memory/feedback_bash_confirm_must_chain_to_operation.md`.

The PDF is the artifact you send. The markdown is the rendercv-emitted version used by `/review-cv` and `/review-cv-deep`. The PNG (in `rendercv_output/*_1.png`) is for the layout verification in Step 9b-verify — do NOT delete `rendercv_output/` until after that step.

### Step 9b-verify: Render & verify before presenting (mandatory — checks #19, #20)

Per `framework/application-workflow.md` § Render & verify. Do NOT skip — this is where the layout/length defects that otherwise force user iteration get caught.

1. **`Read` the PNG** (`output/<company-slug>/rendercv_output/*_1.png`). Visually confirm: exactly one page for the user; italics, line breaks, and spacing render cleanly (no stray asterisks, no broken emphasis, no awkward title wraps); page well-filled, not overflowing. Reasoning from the markdown alone misses these — the rendercv gotchas (bare-year → "Jan YYYY"; `\n` breaking position italics) are only visible in the render. **Bare-year fix (owner ruling, 2026-06-22):** for a single-year role, write the date as an UNQUOTED integer (`date: 2024`) — that renders as "2024". A quoted `date: '2024'` renders as "Jan 2024" (wrong, and it spotlights short stints / the silent gap). Multi-year ranges (`date: 2022 – 2024`) already render verbatim.
2. **Count pages:** the `PAGES:` line `render-cv` printed (it reads the PDF with `pypdf`; run the action again after a re-render). For the user this must be 1. `PAGES: none` means that there is no new CV: the check refused (the PDF and PNG in the folder are earlier ones) or the render failed (no PDF). Look at neither; go back to Step 9b.
3. **If over one page or layout is off, fix it now and re-render** — trim per § Length & One-Page Verification (tighten summary → merge/cut weakest-oldest bullets → shorten the Building entry → drop filler, before touching design). Never hand over a 2-page CV or one with mechanical layout defects for the user to "edit down."
3b. **Fill the page — don't leave a half-empty CV (owner ruling, 2026-06-22).** If there is meaningful blank space at the bottom, the CV is under-filled — bump sizing in the FINAL `MMDDYY-<cv_stem>.yaml` design block (NOT the shared theme, so other CVs are unaffected) and re-render: body `11pt` / name `20pt`, `line_spacing: 0.6em`, `sections.space_between_regular_entries: 0.5em`, and `section_titles.space_above: 0.45cm` for clear breaks between SUMMARY / EXPERIENCE / EDUCATION / ADDITIONAL INFORMATION. Re-check it still holds at one page (Step 2). The target is a full, balanced single page, not a top-heavy one.
4. Once verified, remove the PNG folder: `PYTHONIOENCODING=utf-8 python3 tools/skill_cmd.py render-cv-clean "$(cat -- <file:company_slug>)"` (deletes only `output/<company-slug>/rendercv_output/`).

### Step 9c: Save Cheat Sheet

Write the cheat sheet from Step 7 to: `output/<company-slug>/MMDDYY-[role-slug]-cheatsheet.md` (cheat sheets keep the role slug — they are role-specific, not interchangeable across roles at the same company)

### Step 10: Update Pipeline

1. Read `data/job-pipeline.md`.
2. Search for the company name (case-insensitive, fuzzy match — check if the company name from the JD appears as a substring in any active pipeline entry).
3. If found: update that entry's **CV Used** field to the CV output filename (just the filename, not full path).
4. If not found: note in the summary that the company isn't in the pipeline yet and suggest `/pipe add "[Company]" "[Role]"`.

### Step 10b: Run Deep Review (always — do NOT skip)

After saving the CV and updating the pipeline, automatically invoke `/review-cv-deep` against the just-saved CV. This is mandatory, not optional. The deep review produces a six-perspective audit (Recruiter / Hiring Manager / Competitor / Skeptic / Copy Editor / Source Auditor) saved to `output/<company-slug>/MMDDYY-<cv_stem>-DEEP-REVIEW.md`.

**Rationale:** A single-pass inline review (Step 6b) catches surface issues but routinely misses (a) source-data fabrications detectable only by cross-referencing project files, (b) chronology bugs that a structured external-eyes pass surfaces, and (c) high-leverage missed assets documented in source files but absent from the CV. The 6-agent flow is the only reliable way to catch these. Speed is not an acceptable trade-off — every CV gets the same scrutiny.

Pass two arguments to `/review-cv-deep`: the CV filename (just the filename — the skill reads from `output/`) and the JD (pass the URL if provided; otherwise write the JD text to a temp file and pass that path).

Wait for the deep review to complete before proceeding to Step 11. Capture the key verdicts (Recruiter phone-screen decision, Hiring Manager interview decision, Competitor shortlist rank, top 3 CRITICAL/IMPORTANT findings) for the Step 11 summary display.

**Apply the high-confidence quality fixes before presenting — do NOT hand the user a report of cleanup they have to ask for.** After the deep review returns, auto-apply (and re-render + re-verify per Step 9b-verify) the objective, low-risk findings the panel converges on: cut vague/source-unbacked filler bullets, fix skills format/filler, remove a location line from the summary, fix any unevidenced skill or label, resolve layout/one-page defects. Then re-run Step 9b-verify, then redo the final summary trace (Step 6b) against the saved Markdown. **Summary-trace cuts are applied here, not left for the user:** an unbacked summary clause, a dropped scope qualifier, an unbacked link between clauses, or an AI thesis followed by non-AI proof is cut or rewritten to what a bullet backs. A Source Data Auditor finding of this kind is enough on its own; it does not need the panel to converge. The user decides only the replacement wording, in DECISIONS FOR YOU. Leave for the user ONLY the judgment/voice calls (summary phrasing they must stand behind, which optional achievements to include, claim-level decisions). **Surface those in the DECISIONS FOR YOU block, which is the REQUIRED first block of Step 11 and has a mandatory format — see Step 11.** "A short menu" was the prior wording and it produced nothing for three months, because an instruction with no shape does not convert into an artifact. Origin: a CV for a recruiter-sourced role, where the deep review flagged filler bullets, the skills grouping, and the summary location line, but they were left for the user to catch, driving ~6 extra rounds.

**Opt-out:** if the user explicitly passes `--no-deep-review` in `[context]`, skip this step and note "Deep review skipped per --no-deep-review flag" in the Step 11 summary. This exists for fast-iteration cases (drafting variants); the default is always-on.

### Step 11: Display Summary

**The DECISIONS FOR YOU block comes FIRST, before the file paths. This is required, not optional.**

**Why it leads:** the user's read of a finished CV catches a class no reviewer catches. On 2026-09-14 the
six-perspective deep review caught two source-fidelity violations and flagged ZERO of the six things
The user caught themselves: a fluffy summary, a downgraded verb, an overclaimed "production", a misplaced
Building section, a missing role-specific bullet, and an absolute claim that should have been comparative.
Those are voice, emphasis, and claim-level calls. No agent makes them.

**But handing them a finished PDF makes that pass expensive** — they have to FIND the decisions before they
can make them, and expensive is what gets skipped on a tired day. In their words: "my human QC is an
important step but sometimes I get lazy." The fix is not more discipline from them. It is presenting
the decisions instead of the artifact.

```markdown
## Decisions for you — [N] calls before this ships

1. **[What the CV currently does]** — [the one-line reason it is a judgment call, not a mechanical fix]
   → Alternative: [the specific other option, written out]
   → *Keep / switch?*

2. **[...]**
   → Alternative: [...]
   → *Keep / switch?*
```

**Rules for this block:**
- **3 to 6 items. Never zero.** An empty block means you did not look; every tailored CV contains
  claim-level and emphasis choices someone has to own.
- **Pre-name the alternative.** The user picks, they do not generate. "Consider revisiting the summary" is
  not a decision, it is homework.
- **Only judgment calls.** Mechanical fixes are already applied per Step 10b. If it has one right
  answer, it does not belong here.
- **Always include, when present:** any verb where you chose more conservative wording than the source
  file permits; any claim whose scope is arguable ("production", scale figures, attributed outcomes);
  what the summary leads with; and which proof carries the argument for this specific role.
- **Ask them, do not only list them (mandatory, added 2026-10-26).** Immediately after printing the
  block, put the same decisions in AskUserQuestion: four per call, each question naming the current
  state, the recommended option first, the pre-named alternative as the second. Keep the written block
  as the record. Do this before moving to any other task in the session. **Why:** a prose decisions
  list inside a message that carries anything else goes unanswered, while the same decisions
  offered as options are answered in one reply. See `memory/feedback_blocking_decisions_go_through_the_question_tool.md`.
- **List every bullet cut for space (mandatory, SM-11).** After the decisions, one line per bullet removed from a role during trimming: the role, the bullet's first words, and that role's bullet count before and after. "None cut" when none were. The user should not have to count bullets to find out a role lost one. Origin: skills-maintenance row SM-11 (2026-10-08: a role went to three bullets in a trim and the user found it on review).
- Then, and only then, print the file paths and the rest of the summary below.

```markdown
## CV Generated — [Role Title] at [Company]

**Format:** [US/UK/DACH/international] | **Market:** [market]
**CV PDF (send file):** `output/<company-slug>/MMDDYY-<cv_stem>.pdf`
**CV YAML (source):** `output/<company-slug>/MMDDYY-<cv_stem>.yaml`
**CV Markdown (for review):** `output/<company-slug>/MMDDYY-<cv_stem>.md`
**Cheat sheet:** `output/<company-slug>/MMDDYY-[role-slug]-cheatsheet.md`

### QC Summary (from Step 6b self-review)
- **Keyword coverage:** N/10 matched [list any unfixable gaps]
- **Claims verified:** N checked, N corrected
- **Issues fixed:** [list or "none"]
- **Language consistency:** clean / N items fixed
- **Summary trace:** [the final Step 6b table, against the saved Markdown: each summary clause and each summary-only number, its backing bullet with line, verdict; clauses cut; the AI-thesis check line]

### Deep Review Verdict (from Step 10b — always runs)
- **Deep review file:** `output/<company-slug>/MMDDYY-<cv_stem>-DEEP-REVIEW.md`
- **Recruiter (phone invite?):** Yes / No / Maybe
- **Hiring Manager (interview?):** Yes / No / Maybe
- **Competitor shortlist rank:** N of 8
- **Top 3 critical/important issues surfaced:** [one-line each]
- **Recommendation:** [one-line — proceed, fix before submitting, or reconsider]

### ATS Keyword Coverage
| Keyword | Present? | Where |
|---------|----------|-------|
| [keyword 1] | ✅ | Professional Summary |
| [keyword 2] | ✅ | Project: [name] |
| [keyword 3] | ⚠️ | Gap — candidate lacks this skill |

**Coverage: N/10 keywords**

### Projects Selected
1. [Project name] — [one-line rationale]
2. ...

### Pipeline
[✅ CV Used field updated in pipeline for [Company]] OR [⚠️ [Company] not in pipeline — add with: `/pipe add "[Company]" "[Role]"`]

### Suggested Next Step
- Review output: `/review-cv output/<company-slug>/MMDDYY-<cv_stem>.md`
- On the user's yes, reveal the printable PDF in Finder: `PYTHONIOENCODING=utf-8 python3 tools/skill_cmd.py reveal "$(cat -- <file:pdf_path>)"` (the `pdf_path` file holds `output/<company-slug>/MMDDYY-<cv_stem>.pdf`)
- When ready to apply: `/pipe update "[Company]" Applied`
- Before interview: `/prep-interview "[Company]"`
```

## Edge Cases

- **URL fetch fails**: Ask user to paste the JD text directly. Do not attempt to reconstruct the JD from partial content.
- **Too few projects**: If fewer than 3 relevant projects exist, use all available. Note in summary: "Only N projects available — consider adding more to `data/projects/`."
- **Missing or placeholder profile.md or goals.md**: the entry profile guard stops the skill; show `tools/profile_ready.py`'s message.
- **Missing `coaching/coached-answers/`**: Skip that section of cheat sheet silently. Read the whole directory when present, not a single file.
- **Keywords not coverable**: If a keyword can't be added naturally to the CV (e.g. a technology the candidate genuinely doesn't have), flag it in the ATS coverage table as `⚠️ Gap — omit` and note it in the summary as a genuine skill gap.
- **Multiple roles at same company in pipeline**: Update the most recently active matching entry.
