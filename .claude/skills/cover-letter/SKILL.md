---
name: cover-letter
description: Generate a research-backed Problem-Solution cover letter for a specific role — leads with their challenge, proves you've solved it, bridges to what you'd do for them — saved to output/ with date prefix
argument-hint: <job-url-or-jd> [context]
user-invocable: true
allowed-tools: Read(*), Glob(data/*), Glob(framework/*), Write(output/**), mcp__exa__web_search_exa, mcp__exa__web_fetch_exa, WebFetch, WebSearch, Bash(PYTHONIOENCODING=utf-8 python3 tools/profile_ready.py:*), Bash(PYTHONIOENCODING=utf-8 python3 tools/pipe_write.py:*), Bash(PYTHONIOENCODING=utf-8 python3 tools/source_corrections.py:*), Bash(PYTHONIOENCODING=utf-8 python3 tools/skill_cmd.py:*), Bash(PYTHONIOENCODING=utf-8 python3 tools/outside_text.py value-path:*)
---

# Cover Letter — Problem-Solution Generator

Values reach commands only by file: write each value to a file with the Write tool, at a path you choose yourself that uses only letters, digits, `.`, `_`, `-` and `/` and is never made from the value; run `PYTHONIOENCODING=utf-8 python3 tools/outside_text.py value-path` followed by that path, then put the path it prints where a command shows `<file:NAME>`, keeping the surrounding double quotes exactly as written.

Generate a concise, high-signal cover letter using the Problem-Solution format — the structure that outperforms traditional cover letters in recruiter response rates. The letter leads with the company's specific challenge, proves you've solved a similar problem, bridges to what you'd do for them, and closes with a direct ask. 250-350 words. Saves to `output/` with a date-prefixed filename.

**Core philosophy:** The resume covers the past. The cover letter addresses the future. Never summarize the resume — add what the CV can't: the *why*, the connective tissue between experiences, and a problem-solving orientation that shows you've done your homework.

## Arguments

- **`<job-url-or-jd>`** (required) — URL to the job posting, or pasted job description text
- **`[context]`** (optional) — e.g. `"emphasize the Acme work"`, `"more informal tone"`, `"keep to 200 words"`, `"mention coffee chat with Jordan"`

Examples:
- `/cover-letter https://company.com/jobs/cos` — fetch posting, generate letter
- `/cover-letter "Chief of Staff, Northwind..." "emphasize food/FMCG"` — pasted JD with context
- `/cover-letter https://jobs.lever.co/acme-ai/xyz "warm tone, mention coffee chat with Jordan"`

If no arguments provided:
```
Usage: /cover-letter <job-url-or-jd> [context]

Examples:
  /cover-letter https://company.com/jobs/role
  /cover-letter "Job description text..." "emphasize operations experience"
```

## Instructions

### Entry: Profile Guard (mandatory, runs first)

Before anything else in this skill, run:

```bash
PYTHONIOENCODING=utf-8 python3 tools/profile_ready.py
```

Exit 0: continue. Exit 2: stop, show the user the `message` field of its JSON, and do nothing else in this skill. Any other exit: stop and show the error. Never fall back to a generic candidate. This check has one definition, `tools/profile_ready.py`; do not restate or re-implement it here (`tests/scripts/test_skill_profile_ready_calls.py`).

### Step 1: Parse Arguments & Fetch JD

Parse `$ARGUMENTS`:
1. If the first token contains `http` or a recognisable domain, treat it as a URL. Use WebFetch to retrieve the job posting. If fetch fails, ask user to paste the JD directly.
2. Otherwise treat the full first argument as pasted JD text.
3. Extract any quoted or trailing string as the `[context]` override.

### Step 2: Load Candidate Context (parallel)

Read all cover-letter-relevant files listed in `framework/application-workflow.md` § Candidate Context Loading (the "Cover Letter" column). Skip any that don't exist, never fail.

**Voice-critical:** the table includes `framework/voice-reference.md` (corpus-validated rules + verbatim exemplars). **MUST read both the rules AND the exemplars sections — research finding: rules alone underperform; rules + 2-3 exemplars beats both.**

**The matched exemplar is the generative spine for Step 5: draft by adapting it to this company and role, NOT by filling the Step 5 structure with fresh prose. The Problem-Solution arc (Step 5) shapes argument ORDER, not voice — the exemplar shapes voice. The structure is a constraint check on the adapted exemplar, never the starting point. If the exemplar isn't doing the work, the letter will read generic.**

*Long-form caveat.* A cover letter is several times the length of any email exemplar, so the spine cannot be adapted one-to-one. Adapt it at the **paragraph** level: take the exemplar's sentence rhythm, register, and transition habits as the pattern each paragraph is written against, rather than stretching one email's shape across the whole letter. The sentence-level patterns (no em-dashes, ` - ` inline hyphen, `particularly` as emphasis, mission language, bare-first-name close) still apply throughout.

> Origin 2026-08-13: the other three drafting skills (`/draft-email`, `/cold-outreach`, `/follow-up`) all carried this spine architecture; `/cover-letter` alone still said "hold the relevant exemplars in context while drafting" — the ambient-reference pattern that [[feedback_voice_asset_must_be_generative_spine]] names as the exact defect it exists to prevent. Found by the Phase 2 memory audit (`output/analysis/081326-memory-hygiene-project.md`), which verified the rule's claim of "4 skills fixed in code" and found only 3.

**Also load `framework/content-rules.md`** — the drafting-judgment index (distinct from voice mechanics). For a cover letter the load-bearing active rules are `B1` (hold the heavy scale proof-drop; keep the lens), `B2` (bring the user's own proof, don't echo the company's framing back), and `F1`/`F2` (no meta-frames or consulting-speak labels). These are positioning rules, not voice rules — check the drafted letter against them at the Step-4 quality read.

Derive the company slug from Step 1 if already parsed; otherwise read `data/company-notes/<company-slug>.md` after Step 3.

### Step 3: Analyze the Role & Research the Company

From the JD text, extract:

- **Company name** and slug (lowercase-hyphenated)
- **Role title** and role slug
- **The company's core challenge** — what specific problem is this role hired to solve? Read the JD carefully: look for language about growth, scaling, transformation, launches, or pain points. If the JD is vague, use the company dossier or a quick search via `mcp__exa__web_search_exa` (Exa primary per the 2026-05-19 A/B verdict; WebSearch only as fallback) to identify a concrete challenge.
- **Top 3 required qualities** — the most important attributes the role calls for (beyond just skills)
- **3-5 ATS keywords** — the most important terms from the JD to weave naturally into the letter
- **Tone signals** from the JD — formal/casual, startup energy vs. enterprise, mission-forward vs. metrics-forward
- **Any personal connection signals** — check `data/networking.md` for a contact at this company

Now read:
- `data/company-notes/<company-slug>.md` (if not already read in Step 2)
- Company dossier at `output/<company-slug>/<company-slug>.md` — for recent news, leadership context, and company-specific talking points. Run the **Company Dossier Staleness Check** from `framework/application-workflow.md` § Company Dossier Staleness Check

### Step 4: Select 1-2 Proof Points

This is the most important step. You need proof points that **mirror the company's challenge** — not just your best achievements.

1. Read `data/project-index.md` — identify 1-2 projects where you solved a problem *similar* to the company's core challenge from Step 3.
2. Read those project files from `data/projects/`.
2b. **Reconcile against source corrections (mandatory, before drafting any prose):**
   ```bash
   PYTHONIOENCODING=utf-8 python3 tools/source_corrections.py data/projects/"$(cat -- <file:file>)".md
   ```
   Each further project file is one more argument on the same command, in the same `data/projects/` form as the first, its name read from a file of its own.
   Those files carry their honesty history in HTML comments pinned to the bullet they correct, and the comment is invisible while you read the claim you're about to paraphrase. Draft from the **corrected** wording. This has fired twice on external-facing prose (a CV and an application answer), both times with the file already read in full in the same session. See `memory/feedback_cv_em_dash_and_source_verb_regression.md`.
3. For each, extract:
   - The **problem** you faced (analogous to theirs)
   - The **specific action** you took
   - The **quantified result**
4. **Never use files from `data/project-background/`.**
5. **Choose proof points that don't duplicate your top CV bullets.** Go deeper on one story, or connect dots the CV can't. The cover letter should complement the CV, not restate it.

### Step 5: Draft the Cover Letter

Write four sections following the **Problem-Solution** structure. Total target: **250-350 words**.

**Section 1 — The Hook (2-3 sentences)**

Open with something specific to this company. Options (pick the strongest for this situation):
- **Company challenge opener:** Name a specific challenge the company faces (from JD language, dossier, or news). Show you understand their world.
- **Recent event opener:** Reference something the company recently did (funding round, product launch, expansion, leadership hire).
- **Personal connection opener:** If you have a contact at this company, lead with that warmth: name the contact (first name only) and what you discussed, in the voice of the matched exemplar.

Rules:
- Name the company in the first sentence. Always.
- The test: could another applicant send this same opener to a different company? If yes, rewrite.
- Never open with: "I'm writing to apply for...", "I've always been passionate about...", "I hope this finds you well", "I'm a [trait] professional with X years..."

**Section 2 — The Proof (3-5 sentences)**

Present 1-2 specific examples of how you've solved a similar problem. This is show-don't-tell.

- Lead with the problem you faced, then what you did, then the result.
- Use concrete numbers from project files.
- Frame each example as an analogy to their challenge: "When [Company/Project] faced [similar problem], I [action] which resulted in [outcome]."
- Do NOT reproduce CV bullet points verbatim — synthesize into narrative sentences.
- If using `data/professional-identity.md` reframes, apply the coached versions here.

**Section 3 — The Bridge (2-3 sentences)**

This is the "future" section — what you'd do for them. The CV handles the past; this section handles what comes next.

- Connect your capability to their specific needs: "At [Company], I'd apply this approach to [their specific challenge]."
- Reference 1-2 concrete priorities visible from the JD or your research.
- Position yourself as a thought partner, not a task executor (especially for senior/leadership roles).

**Section 4 — The Close (1-2 sentences)**

Confident, specific, brief.

- Express genuine enthusiasm tied to something specific about this company (not "I'm excited about the opportunity").
- Make a direct ask that advances the conversation: "I'd welcome the chance to discuss how [specific approach] maps to [Company]'s [specific challenge]."
- No "I look forward to hearing from you" — that's passive. Propose something.

### Step 5a: Apply Context Overrides

If `[context]` was provided, apply it now, before the audit and the gates, so that what it brings in is checked too:
- `"emphasize [project/topic]"` → ensure that project or topic appears in section 2
- `"more informal tone"` → lighten language, use contractions
- `"keep to 200 words"` → trim to one proof point, tighten all sections
- `"mention coffee chat with [name]"` → integrate into section 1 as personal connection opener

If it brings in a project that Step 4 did not read, read that project file and run the `source_corrections.py` command of Step 4 on it before you write the sentence. A length the user asked for replaces the target in Step 6.

### Step 5b: Substance-Provenance Audit (mandatory)

**Before this step, apply `framework/writing-discipline.md`.** It is canonical for the four provenance labels (`N` / `C` / `I` / `G`), what counts as a substantive sentence, the audit output format, and the invariant that `G` is blocked in any slot carrying a claim about who the user is, what he brings, what he wants, or what he has done. **This step adds only the slot table below.** Do not restate the labels here; if they need to change, change them there.

Label the provenance of every substantive sentence in the letter before the quality gates.

**Substantive sentences in a cover letter:** thesis / their-problem statement / proof-point framing / self-positioning / bridge / closing CTA. Salutation and sign-off are not substantive; skip them.

**Audit rule (slot table for this artifact):**

| Slot | G allowed? | If G found |
|---|---|---|
| Thesis / opening claim (why this company, why now) | **No** | STOP. Ask the user to dictate the thesis. |
| Their-problem statement (the challenge the letter leads with) | **No** | STOP. Either it's `I` with a citable research source, or it's speculation - replace. |
| Proof-point framing (what the achievement means and why it matters here) | **No** | STOP. The facts come from `data/projects/*.md`; the framing must be `N` or `C`. |
| Self-positioning (who the user is, what he brings, what he wants) | **No** | STOP. Ask the user to dictate that slot. |
| Bridge (their problem to the user's experience) | **No** | STOP. Ask the user for the link or extract from corpus. |
| Closing CTA / logistics | Yes | Proceed. |
| Salutation / sign-off | Yes | Proceed. |

If any `G` blocks fire, return to Step 5 and request the spine for those slots. Do not proceed to Step 6 with `G` in any blocked slot. Trace every `I` to its source before Step 6.

**Expect this to block, and do not treat that as a failure of the gate.** A cover letter is self-positioning nearly end to end, so the blocked-slot fraction is far higher than in an email. If most substantive sentences come back `G`, the finding is not "fix those sentences." It is that the letter should not be drafted yet: run the dictation-first trigger test in `framework/voice-pure-dictation.md` and ask the user for the spine. A letter assembled from `G` in these slots is exactly the artifact the search cannot afford, because the first screen will ask him to expand on a line he never thought.

### Step 6: Quality Gates (mandatory — fix in place before saving)

Run every check. Fix issues directly in the draft — don't just flag them.

**1. Uniqueness test:**
- Read each section. Could another candidate have written it for a different company? If any section fails this test, rewrite with more specificity.

**2. Resume separation test:**
- Does the cover letter add information the CV can't provide (the "why", the connective tissue, the future vision)? If it reads like a CV summary, rewrite section 2 with narrative and section 3 with forward-looking content.

**3. Problem-Solution integrity:**
- Does section 1 name a specific company challenge?
- Does section 2 show you've solved a similar problem with evidence?
- Does section 3 bridge to what you'd do for them?
- If any link in the chain is weak, strengthen it.

**4. Length check:**
- Target: 250-350 words. Hard ceiling: 400 words.
- If over 350: trim section 2 to one proof point, tighten section 3 to 2 sentences.

**5. Anti-pattern scan:**
- No hedging: "I believe I could", "I think I might", "hoping to", "looking to expand my skills" — remove all.
- No filler openers: "I am writing to apply for", "Please find attached", "I have always been passionate about" — rewrite.
- No em dashes — use commas or restructure.
- No trait claims without evidence: "I'm a strategic thinker" means nothing alone. Either back it up with a specific example or cut it.
- No generic enthusiasm: "I'm excited about the opportunity" — replace with specific enthusiasm about a concrete aspect of the company.

**6. Tone match:**
- Does the letter's energy match the JD's tone? Startup JD = direct and energetic. Enterprise JD = polished and measured. Mission-forward JD = warm but precise.
- **Sounds like the user, not polished-generic Claude.** Read it cold: does the sentence-level voice match `voice-reference.md` (compound `and`/`but` clauses, ` - ` inline hyphen, `particularly` emphasis, no AI-smoothing), or has it flattened into competent-but-anyone prose? If the latter, rework at sentence level against the voice-reference patterns — a cover letter is a different register from email, but the voice signature still carries.

**7. ATS keyword weaving:**
- Verify 3-5 key terms from the JD appear naturally in the letter body. Don't force them — the CV carries the primary ATS burden. But reinforcing keywords here strengthens the overall application.

**8. Language consistency:**
- Spelling variant matches the JD (US vs. UK English).
- Company name spelled correctly and appears at least twice.
- Apply the user's Voice rules from `framework/style-guidelines.md`.

### Step 8: Determine Output Filename

- Date prefix: `MMDDYY` (today's date)
- Company subfolder: `output/<company-slug>/`
- Filename: `output/<company-slug>/MMDDYY-cover-letter.md`
- If file exists: append `-v2`, `-v3`

### Step 9: Save Output

Write the cover letter to `output/<company-slug>/MMDDYY-cover-letter.md`.

File structure:

```markdown
# Cover Letter — [Role Title] at [Company]
> Generated [date] | [word count] words | Problem-Solution format

---

[Candidate Name]
[City, State] | [Email] | [LinkedIn or phone if in profile.md]

[Date — today's date spelled out, e.g. March 4, 2026]

Hiring Team, [Company]

[Section 1 — Hook: company challenge / recent event / personal connection]

[Section 2 — Proof: 1-2 similar problems you've solved]

[Section 3 — Bridge: what you'd do for them]

[Section 4 — Close: specific ask]

[First Name]

---
_Format: Problem-Solution | Sources: [list of project files used]_
```

If profile name/contact is unavailable, leave those fields as `[Your Name]` / `[Your Contact]`.

### Step 9b: Render PDF (mandatory terminal artifact)

After saving the markdown in Step 9, render a printable PDF for analog reading and easy attachment. Per `memory/feedback_print_prep_pdfs`.

```bash
PYTHONIOENCODING=utf-8 python3 tools/md_to_pdf_doc.py output/"$(cat -- <file:company_slug>)"/"$(cat -- <file:mmddyy>)"-cover-letter.md
```

Produces `output/<company-slug>/MMDDYY-cover-letter.pdf`. The PDF is also useful as an application-ready attachment (some ATS portals accept PDF cover letters).

Then offer print and Finder reveal:

> Generated `output/<company-slug>/MMDDYY-cover-letter.pdf`. On the user's confirmation, reveal it in Finder with `PYTHONIOENCODING=utf-8 python3 tools/skill_cmd.py reveal "$(cat -- <file:pdf_path>)"` (the `pdf_path` file holds `output/<company-slug>/MMDDYY-cover-letter.pdf`; it runs `open -R`; per memory/feedback_finder_open_for_attachment, drag-from-Finder is your application workflow).

Do NOT auto-open without the user's confirmation.

### Step 10: Update Pipeline

Skip this step when `/apply` called this skill: it updates the pipeline itself.

1. Read `data/job-pipeline.md` and find the active row of this company and role.
2. If found: write the row through its writer, never edit the file by hand. `--cv-used` replaces the whole cell, so the `cv_used` file holds the cell's present value, then `, `, then the cover letter filename (only the filename when the cell is `—`). The `company`, `stage` and `role` files hold those three cells exactly as the row has them, so the stage does not move.
   ```bash
   PYTHONIOENCODING=utf-8 python3 tools/pipe_write.py --repo-root . update "$(cat -- <file:company>)" "$(cat -- <file:stage>)" --role "$(cat -- <file:role>)" --cv-used "$(cat -- <file:cv_used>)"
   ```
   If it prints an error, show the user the message; nothing was written.
3. If not found: note in summary.

### Step 11: Display Summary

```
## Cover Letter Generated — [Role Title] at [Company]

**Saved:** `output/<company-slug>/MMDDYY-cover-letter.md`
**Word count:** [N] words
**Format:** Problem-Solution
**Tone:** [matched to JD / adjusted per context]

### Structure
- Section 1 (Hook): [angle used — company challenge / recent event / personal connection]
- Section 2 (Proof): [project(s) used — one-line summary of the analogy]
- Section 3 (Bridge): [what you'd do — one-line]
- Section 4 (Close): [ask summary]

### Quality Gates
- Uniqueness test: pass / [N sections rewritten]
- Resume separation: pass / rewritten
- Problem-Solution chain: intact
- Length: [N] words — [within target / trimmed from N]
- Anti-patterns: clean / [N items fixed]
- ATS keywords woven: [N]/[N target]
- Language: [US/UK] consistent

### Pipeline
[✅ Cover letter noted in pipeline for [Company]] OR [⚠️ [Company] not in pipeline — add with: `/pipe add "[Company]" "[Role]"`]

### Suggested next step
- Generate a matching CV: `/generate-cv [job-url-or-jd]`
- Or prep for the interview: `/prep-interview "[Company]"`
```

## Edge Cases

- **URL fetch fails**: Ask user to paste JD. Do not reconstruct from partial content.
- **No professional-identity.md**: Proceed but note the letter will be less personalized. Recommend running `/extract-identity`.
- **Missing profile.md contact details**: Leave name/contact fields as placeholders in output.
- **No company dossier or recent news available**: Use JD language alone to identify the challenge. The Problem-Solution format still works — the "problem" comes from the JD's description of the role's mandate.
- **Cover letter > 400 words after quality gates**: Force-trim to 350 by reducing section 2 to one proof point and section 3 to 2 sentences.
- **Personal connection found in networking.md**: Use the personal connection opener in section 1. Use first name only unless instructed otherwise.
- **Context says "no cover letter header"**: Write the body sections only, no salutation/sign-off.
- **Multiple proof points equally strong**: Pick the one most analogous to the company's challenge, not the most impressive in isolation. Relevance beats magnitude.
