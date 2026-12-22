---
name: apply
description: Research a role end to end and produce the outreach that actually gets sent - dossier, then the people, then a cold-outreach brief for the hiring manager, then a CV seeded with all of it. Cover letter only when the application demands one.
argument-hint: "<job-url-or-jd> [context] [--cover-letter] [--no-deep-review] [--skip-research]"
user-invocable: true
allowed-tools: Read(*), Glob(data/*), Glob(framework/*), Glob(plugins/*), Write(output/**), Bash(PYTHONIOENCODING=utf-8 python3 tools/pipe_write.py:*), mcp__exa__web_search_exa, mcp__exa__web_fetch_exa, WebFetch, WebSearch, Bash(PYTHONIOENCODING=utf-8 python3 tools/profile_ready.py:*), Bash(PYTHONIOENCODING=utf-8 python3 tools/warm_path.py:*), Bash(PYTHONIOENCODING=utf-8 python3 tools/contact_email_write.py:*), mcp__claude_ai_Clay__run_subroutine_direct, mcp__claude_ai_Clay__get-task-context, Bash(PYTHONIOENCODING=utf-8 python3 tools/skill_cmd.py:*), Bash(PYTHONIOENCODING=utf-8 python3 tools/outside_text.py value-path:*)
---

# Apply — Research First, Outreach Second, CV Last

Values reach commands only by file: write each value to a file with the Write tool, at a path you choose yourself that uses only letters, digits, `.`, `_`, `-` and `/` and is never made from the value; run `PYTHONIOENCODING=utf-8 python3 tools/outside_text.py value-path` followed by that path, then put the path it prints where a command shows `<file:NAME>`, keeping the surrounding double quotes exactly as written.

Run a complete application campaign for one role. **The cold outreach email to a named human is the
deliverable, and the CV is of equal importance.** Neither supports the other; both get sent, both get read,
both get the full quality bar. What the order below buys is **context flow**: the CV is generated last so it
can be seeded with everything the research and the outreach positioning surfaced, and so it says the same
thing the email says.

## Arguments

- **`<job-url-or-jd>`** (required) — URL to the job posting, or pasted job description text.
- **`[context]`** (optional) — extra instructions, e.g. `"emphasize the McKinsey work"`, `"warm intro via a mutual contact"`. Passed through to every delegate verbatim.

Flags, all optional and all off by default:
- **`--cover-letter`** — the application form requires one. Runs Step 7. Skipped otherwise.
- **`--no-deep-review`** — passes through to `/generate-cv` for fast iteration. The deep review is otherwise always on.
- **`--skip-research`** — reuse an existing dossier without refreshing. Only valid when `output/<slug>/<slug>.md` exists and is under 14 days old; otherwise ignored with a note.

```
Usage: /apply <job-url-or-jd> [context] [--cover-letter] [--no-deep-review] [--skip-research]
```

## Why this order

Rewritten after a run that produced the bundle in the old order (CV first, cover letter, research
never). Three things went wrong and all three trace to sequencing:

1. **The CV was written from the job description**, because that was the only context available at Step 5. It
   claimed things the record did not support, and read as a paraphrase of the posting - which one review
   agent scored as a *strength*.
2. **The cover letter was generated, audited, and never used.** What the user actually sent was an email to the
   hiring manager with the CV attached. The bundle spent its effort on the one artifact nobody read. The
   cover letter is the thing to cut under time pressure - never the quality of either co-equal artifact.
3. **The research ran afterwards, by hand, and immediately made everything better** - it found the hiring
   manager, a public signal that the hiring manager welcomed direct messages, material in the company's own
   words, and the fact that became the strongest line in the email.

The dossier is the seed. Everything downstream is better for having it, and nothing downstream is cheap to
redo once it is wrong.

## Instructions

### Entry: Profile Guard (mandatory, runs first)

Before anything else in this skill, run:

```bash
PYTHONIOENCODING=utf-8 python3 tools/profile_ready.py
```

Exit 0: continue. Exit 2: stop, show the user the `message` field of its JSON, and do nothing else in this skill. Any other exit: stop and show the error. Never fall back to a generic candidate. This check has one definition, `tools/profile_ready.py`; do not restate or re-implement it here (`tests/scripts/test_skill_profile_ready_calls.py`).

### Step 1: Parse arguments and fetch the JD

1. Strip and record the flags above. Leave everything else in `[context]` untouched for pass-through.
2. If the first remaining token is a URL, fetch it. **Ashby, Greenhouse and Lever postings are
   JavaScript-rendered and WebFetch returns a shell.** For Ashby, hit the GraphQL API directly:
   ```bash
   PYTHONIOENCODING=utf-8 python3 tools/skill_cmd.py ashby-posting "$(cat -- <file:org>)" "$(cat -- <file:id>)"
   ```
   Both values come from the posting URL (`org` and `id` files). The action posts the same `ApiJobPosting` query (id, title, department, location, employment type, description) to that endpoint. Strip the HTML. If the fetch fails, ask for a paste; do not
   reconstruct a JD from the URL slug.
3. Derive the company slug and role slug. Record the **department** (it tells you which org the seat sits in,
   which matters for Step 3).

### Step 2: Profile guard

Done at entry: see **Entry: Profile Guard** above. Do not continue past it on exit 2.

### Step 3: Company dossier — FIRST, and DELEGATED to `/research-company`

**Invoke `/research-company`. Do not do an inline search pass instead.**

```
/research-company "<Company>" <company URL if known> "applying for <role>; <[context]>"
```

Pass the specific questions this role raises, not just the company name. At minimum ask for: funding and
runway, real customer traction versus self-reported claims, the org shape around this seat and who it
reports to, competitive set, and **anything published in the company's own voice about how they work** -
engineering blogs, deployment write-ups, founder interviews. That last one is consistently the highest-value
input to Step 5 and the easiest to miss.

**If a dossier already exists** at `output/<slug>/<slug>.md`: under 14 days old and `--skip-research` was
passed, reuse it. Otherwise refresh. Never proceed on a dossier older than 30 days without saying so.

**Carry forward:** opportunity rating, the two or three facts that would change whether the user wants this, the
company's own language for what it does, and any risk the user should decide about before he spends more time.

**Surface the risks to the user now, not in the final summary.** If the research turns up something that could
change his mind about applying at all - ownership structure, runway, political exposure, a founder story that
does not hold up - say it here, plainly, before the outreach work begins. He decides whether to continue.

### Step 4: Find the person — who does this actually go to?

The dossier's people section is the starting point, not the answer. Determine specifically:

1. **Who is the hiring manager for THIS req?** Search for the role title plus the company; hiring managers
   frequently post their own openings and say "message me." That post is the single best outreach signal
   available and it expires.
2. **Who else is a legitimate door?** A vertical lead, a functional peer already in the seat, someone with a
   shared institution. Rank by whether they can actually decide, not by how reachable they are.
3. **Check for existing ties with one command** before treating anyone as cold:
   `PYTHONIOENCODING=utf-8 python3 tools/warm_path.py "$(cat -- <file:company>)" --name "$(cat -- <file:person>)"`. Each further person is one more `--name` in the same form, the name read from a file of its own. It searches
   `data/networking.md`, every `data/people/*.md` and the newest LinkedIn `Connections.csv` (Company and
   name columns), whole-word, and prints one `scope:` line per source with its size. Its output goes into the
   Outreach Brief's `## Warm path` section verbatim; "no warm path" is only ever stated with those scope lines.
4. **Verify every person fact against a primary source.** Agent-drip entries in `data/inbox.md` are
   unreviewed and have been wrong: on 2026-08-17 a scan stamped the company HQ onto two people who were
   actually eight time zones away, and both sat unquestioned until checked.
5. **Find the contact route.** If the person named a channel themselves ("message me"), that channel wins.
   Otherwise an email comes from exactly one of two sources, at most 3 Clay lookups per role (the top 3
   hiring-side people):
   - **Clay Work Email waterfall.** For each person, print the call with
     `PYTHONIOENCODING=utf-8 python3 tools/contact_email_write.py args --name "$(cat -- <file:full_name>)" --domain "$(cat -- <file:company_domain>)" --company "$(cat -- <file:company_name>)" --linkedin "$(cat -- <file:profile_url>)"`
     (it reads the subroutine id from the gitignored `tools/.clay.conf` and refuses when it is missing, and refuses a missing name, domain or company name, the field the 2026-12-09 calls failed on), pass that
     object to `run_subroutine_direct` unchanged (not `run_subroutine`, which needs the taskId of an earlier
     search), then poll `get-task-context` with the returned task id every 20 seconds, at most 6 polls.
     Record every outcome:
     `PYTHONIOENCODING=utf-8 python3 tools/contact_email_write.py record --folder output/"$(cat -- <file:slug>)" --company "$(cat -- <file:company>)" --name "$(cat -- <file:full_name>)" --task "$(cat -- <file:task_id>)" --email "$(cat -- <file:address>)"`,
     or `--none` in place of `--email` when the waterfall returns nothing or the task errors, or `--pending`
     when it is still in progress after the 6th poll. A failed lookup is recorded as failed; a slow one as
     pending, never as failed. Before the people step ends, poll each pending task once more and record its
     outcome as a new row for the same task id.
   - **An address the person published themselves** (their own site, a package manifest, a post), recorded
     with the page's URL in place of the task id:
     `PYTHONIOENCODING=utf-8 python3 tools/contact_email_write.py record --folder output/"$(cat -- <file:slug>)" --company "$(cat -- <file:company>)" --name "$(cat -- <file:full_name>)" --self-published "$(cat -- <file:published_url>)" --email "$(cat -- <file:address>)"`.
   No result means "no verified email" plus the LinkedIn route. Never build an address from a domain pattern;
   the recorder refuses an address with no Clay task and no published URL.

**If no named person can be found**, say so plainly and ask the user whether to submit cold or hold. Do not
default to submitting into a portal because the research was inconclusive.

### Step 5: Cold outreach — DELEGATED to `/cold-outreach`

**This is the deliverable, co-equal with the CV. Invoke `/cold-outreach`.**

```
/cold-outreach "<Name>" "<Company>" "<Role>" channel:<email|linkedin|inmail> "<everything from Steps 3 and 4 that matters: the why-now, the verified facts about this person, the company's own words, the open screens, [context]>"
```

Pass the dossier findings in the argument. The delegate will do its own research pass, but it should not have
to rediscover what Step 3 already established.

**The Brief, then the user's spine, then the draft (changed 2026-10-01).** `/cold-outreach` produces an Outreach
Brief - the why-now, verified recipient facts, sourced proofs, positioning, the hook, hard don'ts - and
**stops for the user to propose the spine**. It drafts the message only after he has stated it. Urgency is not a
spine, and a spine inferred here and passed in the argument is not his. Per owner ruling, 2026-10-01; from 2026-08-26
until then the skill stopped at the Brief and the user wrote the sentences.

**Carry forward into Step 6:** the spine the user proposed, the proofs it selected, and the hook. **These
are the seed for the CV.** A CV written after the positioning is settled says the same thing as the outreach;
a CV written before it says whatever the job description said.

### Step 6: CV — DELEGATED to `/generate-cv`, seeded with everything above

**Invoke `/generate-cv`. Do not select projects, write CV YAML, or apply CV quality rules here.**

```
/generate-cv <JD from Step 1> "<[context]>. Seeded by /apply: positioning spine is <spine from Step 5>; the proofs the outreach leads with are <proofs>; the company's own framing is <their language>. Do NOT update the pipeline, /apply owns that step. <pass --no-deep-review through if set>"
```

`/generate-cv` owns the CV end to end: project selection and factual stubs, the source-corrections
reconciliation gate, the tailored YAML, its inline quality checks, theme merge, render, the mandatory
render-and-verify pass, the companion cheat sheet, and the always-on six-perspective deep review, including
auto-applying that review's mechanical fixes.

**Why this is a delegation and not a copy.** These rules used to live in both skills and they drifted. On
2026-08-25 `/generate-cv` gained content rules `/apply` never received - "do not lead with a credential-first
opener," "the Building entry lives in ADDITIONAL INFORMATION and NEVER in EXPERIENCE," "name the AI products
by capability, never by listing internal primitives," a ban on JD-mirroring competency phrases in Skills, an
always-on deep review, and a render-and-verify gate. On 2026-09-01 an `/apply` run reproduced every one and
The user corrected each by hand against rules that already existed six days earlier. **One source of truth.** If a
CV rule needs to change, change it in `/generate-cv`.

**Carry forward:** CV paths, cheat sheet path, selected projects and rationale, the deep review verdicts, and
any finding the delegate deliberately left as a judgment call.

**Then surface the judgment calls to the user before anything ships.** Not a list of mechanical edits - the
delegate already applied those - but the claim-level and voice-level decisions he has to stand behind.

### Step 7: Cover letter — ONLY if `--cover-letter` was passed

Skipped by default. Most applications do not read one, and a fully generated and audited cover
letter once went unused because the real artifact was an email.

When the form does require one, follow the Problem-Solution structure in
`framework/application-workflow.md`: lead with their challenge, prove you have solved something like it,
bridge to what you would do for them. 250-350 words, hard ceiling 400.

**Then run the Substance-Provenance Audit.** Apply `framework/writing-discipline.md`, which is canonical for
the `N` / `C` / `I` / `G` labels and the invariant that `G` is blocked in any slot carrying a claim about who
The user is, what he brings, what he wants, or what he has done.

| Slot | `G` allowed? | If `G` found |
|---|---|---|
| Thesis / opening claim | **No** | STOP. Ask the user to dictate it. |
| Their-problem statement | **No** | STOP. Either `I` with a citable source, or it is speculation. |
| Proof-point framing | **No** | STOP. Facts come from `data/projects/*.md`; framing must be `N` or `C`. |
| Self-positioning | **No** | STOP. Ask the user to dictate that slot. |
| Bridge | **No** | STOP. Ask for the link or extract from corpus. |
| Closing CTA / logistics | Yes | Proceed. |
| Salutation / sign-off | Yes | Proceed. |

**Expect this to block, and do not treat that as a failure.** A cover letter is self-positioning nearly end
to end. If most substantive sentences come back `G`, the finding is that the letter should not be drafted
yet - ask the user for the spine.

Save to `output/<company-slug>/MMDDYY-cover-letter.md`. This is the only filename `/apply` owns; CV and cheat
sheet names belong to the delegate.

### Step 7b: Application form answers (whenever the portal asks free-text questions)

**Pull the real form first; never guess the fields.** For Ashby the same GraphQL endpoint returns the form
(added 2026-09-23, verified live):

```bash
PYTHONIOENCODING=utf-8 python3 tools/skill_cmd.py ashby-posting "$(cat -- <file:org>)" "$(cat -- <file:id>)" form
```

The `org` and `id` files hold the same two values as in Step 1; the trailing word `form` makes the action post the application-form query instead. Each field carries `isRequired`, a `type` (String, Email, ValueSelect, Location, Boolean, File, Url, LongText)
and, for selects, its `selectableValues`. Fill factual fields from `data/profile.md`. **Never infer pronouns;
ask.** Draft LongText answers per `framework/application-workflow.md` § Application Answers (150-170 words,
hard-filter gate, no volunteered disqualifiers) and save everything, with a provenance note per answer, to
`output/<company-slug>/MMDDYY-application-answers.md`.

**Create-your-own-role postings.** When the posting is an open-ended "create your own role" door, the "Why us?" answer IS the role definition: a named title plus 2-4 owned
responsibilities the user picks (offer options; he chooses). **Sequence:** application first, outreach second,
and the outreach points to it (it says which role he wants and that the application defines it). The email then does not have to carry the definition itself.

### Step 8: Confirm submission status (mandatory — do NOT skip)

`/apply` produces artifacts. Submission is a separate human action. Before any pipeline write that would set
`Applied`, ask:

> Did you submit this application to **[Company]**? (Y/N)

- **Y** → `pipeline_stage = "Applied"`.
- **N** → `pipeline_stage = "To Apply"`, next action `Submit when ready - bundle generated [today]`.

**Why:** auto-flipping to `Applied` on artifact generation creates ghost rows. Origin 2026-05-28: `/apply`
produced artifacts on 2026-05-08 and the row read `Applied 5/8` for three weeks while the user never submitted.
See `memory/feedback_pipeline_applied_status_must_be_user_confirmed`.

**The same discipline applies to the outreach.** Do not log a drafted message into `data/networking.md` as
though it were sent. Log it only once the user confirms it went, and log **his** text, not the draft - he edits
on send, and a log entry is indistinguishable from a record of what happened. Fired twice: 2026-08-19 and
2026-09-01.

### Step 9: Fit-reason capture (mandatory prompt, optional answer)

> One-line fit read for the calibration ledger - why is this in your lane, or where is the reservation?

Capture verbatim as `fit_reason`, plus `fit_verdict` ∈ {fit, not-fit, neutral, unknown} if he names one.
Accept a skip; never block on it. Sanitize any `|` to `/` so the table row survives.

Rationale: this is the source-coverage input the calibration loop needs. The blind machine re-run abstained
on 9 of 52 of the user's fit calls because his reasoning lived only in his head
(`output/analysis/071526-machine-vs-human-agreement.md`).

### Step 10: Update the pipeline

Use `tools/pipe_write.py` (never Edit — rows exceed the Edit-safe length).

- **Not in the pipeline:** `add` with `--stage <pipeline_stage>`, `--url`, and the fit-reason flags.
- **Already present:** `update`. Set CV Used, next action, notes. **Never regress a stage** - if the row is
  already `Applied` or later, leave it and note that in the summary.
- **`--notes` REPLACES the Notes cell**, so it drops any existing `[fit-reason ...]` tag. Re-apply the
  fit-reason in a separate `update` call after setting notes, or compose both in one call.
- **A move into `Applied` stamps `Applied <today>` in Notes** (pipe_write.py, 2026-11-18). That text is
  what `tools/day_check.py` counts as an application on the morning page and in `/check`. Run this step
  the day the user confirms the submission (Step 8); if he submitted on an earlier day, add
  `--notes-append` with its value by file, so the stamp is skipped and the right day counts. The
  `applied_note` file holds `Applied` and the date he submitted, such as `Applied 2026-12-01`:

  ```bash
  PYTHONIOENCODING=utf-8 python3 tools/pipe_write.py --repo-root . update "$(cat -- <file:company>)" "$(cat -- <file:new_stage>)" --notes-append "$(cat -- <file:applied_note>)"
  ```

### Step 11: Display summary

```markdown
## [Role] at [Company] — [Applied / bundle ready]

### The person
[Name, role, why them, the channel, and the confidence on the contact route]

### Outreach
[Brief delivered / draft sent. If sent: date, channel, attachment.]

### Research
**Opportunity rating:** [High/Med/Low] — [one line]
**Worth knowing before you go further:** [the one or two facts that could change his mind, or "none"]
**Dossier:** `output/<slug>/<slug>.md`

### CV
- **PDF:** `output/<slug>/MMDDYY-<cv_stem>.pdf`
- **Deep review:** `output/<slug>/MMDDYY-<cv_stem>-DEEP-REVIEW.md`
- **Recruiter / Hiring Manager verdicts:** [from the delegate]
- **Judgment calls left for you:** [claim and voice decisions only, not mechanical edits]

### Pipeline
[stage, and the follow-up date]

### Open
[Anything unresolved, stated plainly. People with no verified email (recorded `--none`), unverified facts, untested changes.]
```

## Edge cases

- **JD fetch fails:** ask for a paste. Never reconstruct from a URL slug.
- **No dossier possible** (stealth company, no public footprint): say so, proceed, and mark every downstream
  claim about the company as unverified.
- **Company name collides with a better-known company:** check this explicitly in Step 3 and warn the user. A
  target company can be far less indexed than an unrelated firm with nearly the same name, and plain web
  search then returns mostly wrong-company results.
- **Hiring manager unreachable:** offer the peer path or the portal, and say which you recommend.
- **Existing pipeline entry at `Applied` or later:** never regress; update CV Used only and surface a note.
- **Research surfaces a genuine reason not to apply:** stop and say so. Finishing the bundle is not the goal.
