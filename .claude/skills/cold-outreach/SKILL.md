---
name: cold-outreach
description: Research a contact and produce an Outreach Brief (why-now, sourced proofs, positioning, hard don'ts), stop for the user to propose the spine, then draft the email/LinkedIn message from their spine under the voice and quality gates. Auto-logs either way.
argument-hint: <name> <company> [role] [channel:email|linkedin] [context]
user-invocable: true
allowed-tools: Read(*), Glob(data/*), Grep(data/*), Bash(PYTHONIOENCODING=utf-8 python3 tools/todo_write.py:*), Write(tools/.pending-draft.txt), Write(tools/.pending-draft.source), Edit(data/outreach-log.md), Write(data/outreach-log.md), Write(output/**), Edit(framework/style-guidelines.md), Write(memory/lessons.md), mcp__exa__web_search_exa, mcp__exa__web_fetch_exa, WebSearch, WebFetch, Bash(PYTHONIOENCODING=utf-8 python3 tools/profile_ready.py:*), Bash(python3 tools/open_draft.py:*), Bash(PYTHONIOENCODING=utf-8 python3 tools/contact_email_write.py:*), mcp__claude_ai_Clay__run_subroutine_direct, mcp__claude_ai_Clay__get-task-context, Bash(sleep 20), Bash(PYTHONIOENCODING=utf-8 python3 tools/networking_write.py --repo-root . add:*), Bash(PYTHONIOENCODING=utf-8 python3 tools/outside_text.py value-path:*)
---

# Cold Outreach — First-Contact Messages

Values reach commands only by file: write each value to a file with the Write tool, at a path you choose yourself that uses only letters, digits, `.`, `_`, `-` and `/` and is never made from the value; run `PYTHONIOENCODING=utf-8 python3 tools/outside_text.py value-path` followed by that path, then put the path it prints where a command shows `<file:NAME>`, keeping the surrounding double quotes exactly as written.

> ## ⚠️ DEFAULT CHANGED 2026-10-01 — READ BEFORE RUNNING
>
> **This skill produces an Outreach Brief, stops, and waits for the user to propose the spine. It then
> drafts the message from their spine.** See **Step 5b**. owner ruling, 2026-10-01: *"I propose the spine, and
> then you draft ... under the existing voice and quality gates."*
>
> Steps 6-8 (drafting, quality gate, `.pending-draft.txt`, `open_draft.py`) run **only after the user has
> stated the spine in their own words.** **"Send it," "let's go," and time pressure are NOT a spine.**
> An orchestrator's inference written into this skill's arguments is not a spine either.
>
> History: from 2026-08-26 to 2026-10-01 this skill stopped at the Brief and the user wrote the prose.
> Origin and the dated reversal: the owner's private memory file on giving beats, not a polished script (not in this repo).

Research a recipient and hand the user everything they need to decide the spine of a first-contact message: sender context, verified recipient facts, the why-now, sourced proofs, positioning, and the hard don'ts. Once the user proposes the spine, draft the message from it and pass it through the provenance audit, the concision pass and the quality gate. Auto-logs the contact and creates a follow-up to-do either way.

## Arguments

- `$ARGUMENTS` (required): At minimum a name and company.
  - **Name** (required): The contact's name (quoted if multi-word)
  - **Company** (required): Their company name (quoted if multi-word)
  - **Role** (optional): Their role/title (quoted if multi-word)
  - **Channel** (optional): `channel:email` (default), `channel:linkedin`, `channel:inmail`
  - **Context** (optional): Additional context — why you're reaching out, what role you're interested in

Examples:
- `/cold-outreach "Sarah Chen" Stripe "Head of Ops"`
- `/cold-outreach "Sam Carter" "Lumen" channel:linkedin`
- `/cold-outreach "Priya Anand" "Acme AI" "VP Operations" channel:email "interested in CoS role"`
- `/cold-outreach "Tom Rivera" Acme "saw their talk on scaling ops"`

If no arguments provided, display usage:
```
Usage: /cold-outreach <name> <company> [role] [channel:email|linkedin|inmail] [context]

Examples:
  /cold-outreach "Sarah Chen" Stripe "Head of Ops"
  /cold-outreach "Sam Carter" "Lumen" channel:linkedin
  /cold-outreach "Priya Anand" "Acme AI" "VP Ops" "interested in CoS role"
```

## Instructions

### Entry: Profile Guard (mandatory, runs first)

Before anything else in this skill, run:

```bash
PYTHONIOENCODING=utf-8 python3 tools/profile_ready.py
```

Exit 0: continue. Exit 2: stop, show the user the `message` field of its JSON, and do nothing else in this skill. Any other exit: stop and show the error. Never fall back to a generic candidate. This check has one definition, `tools/profile_ready.py`; do not restate or re-implement it here (`tests/scripts/test_skill_profile_ready_calls.py`).

### Step 0: Lessons Promotion Check

Before drafting, surface any accumulated voice patterns ready to be canonized:

1. Read `memory/lessons.md`.
2. Scan Section 2 for rows where **Occurrences ≥ 2** AND **Promoted = No** AND the Pattern cell does not begin with `**[artifact]`. Artifact rows drain to `framework/artifact-workflow.md` step 8, never to the voice guidelines; count them and print `[artifact] rows due: N` on one line, no prompt.
3. If none found, skip silently and proceed to Step 1.
4. If any found, surface them before proceeding:
   ```
   [N] outreach rule(s) ready to add to your voice reference:

   1. Pattern: [pattern text]
      Rule: [rule text]
      Occurrences: [N]

   Promote now? Each goes to the file its layer names in item 5. (Y / N)
   ```
5. **If approved (Y):** For each rule, promote by LAYER per the `memory/lessons.md` Section 2 loop (indexed in `framework/style-guidelines.md`): **voice mechanics** → the Voice Rules section of `framework/voice-reference.md` (the section `/setup-voice` writes); **drafting judgment** (what to say/cut/position per audience) → `framework/content-rules.yaml` + its `content-rules.md` index, applying the C1 generalizability gate; **CV/format** → `framework/style-guidelines.md`. Then mark the lessons.md row promoted with `PYTHONIOENCODING=utf-8 python3 tools/lessons_write.py set-promoted "$(cat -- <file:row_match>)" Yes` (a hook blocks other writers).
   **A phrase the user never wants gets enforced, not only written down.** When the promoted correction names a literal phrase (a word, an opener, a sign-off, a punctuation mark), also add it to the user's own phrase list, so the draft check and the prose check both block it from the next draft on:
   `PYTHONIOENCODING=utf-8 python3 tools/user_phrases_write.py add --phrase "$(cat -- <file:the_phrase>)" --replacement "$(cat -- <file:what_to_write_instead>)" --lesson "$(cat -- <file:row_match>)"`
   Use the phrase exactly as it appeared in the draft. A refusal (`already listed`, an empty replacement) is reported to the user as printed; do not reword the phrase to get it accepted. A correction about judgment ("too formal", "cut the second paragraph") has no phrase and is not added.
6. **If declined (N):** skip and proceed. Rules remain in lessons.md for next time.

---

### Step 1: Parse Arguments

Parse `$ARGUMENTS` into components:

1. **Name** (required): First quoted string or first unquoted word(s) that look like a name.
2. **Company** (required): Next quoted string or next word after the name.
3. **Role** (optional): Next quoted string (if present and not a channel or context).
4. **Channel** (optional): Token matching `channel:email`, `channel:linkedin`, or `channel:inmail`. Default: `email`.
5. **Context** (optional): Remaining text after name, company, role, and channel.

### Step 2: Duplicate Check

Search `data/networking.md` for the contact name (case-insensitive substring match on full name).

- **If found with prior interactions:** Warn the user:
  ```
  Found existing contact: [Name] at [Company] — last interaction [date].
  You've already been in touch. Use `/follow-up [name]` instead?
  ```
  Proceed only if the user confirms they want a new cold outreach (e.g., different company, re-approaching after long gap).

- **If found with no interactions:** Note it and proceed — they were added but never contacted.

- **If not found:** Proceed normally.

### Step 3: Load Context

Read the following files in parallel. A file that does not exist is skipped, never silently: when `framework/outreach-guide.md` is absent (a fresh clone has none; it is gitignored), read the starter `examples/framework/outreach-guide.md` in its place and say so. For every file still missing after that, print one line before drafting, `Skipped (not installed): <path>`, and name what Step 7 loses without it (`framework/content-rules.md` and `content-rules.yaml`: the Content-Rules Pass; `framework/voice-reference.md`: the exemplar spine, so run `/setup-voice` first).

1. `data/profile.md` — sender background, location, interests
2. `data/professional-identity.md` — strengths, values, narrative patterns
3. `data/education.md` — schools, degrees (for alumni matching)
4. `data/networking.md` — for tone matching (read 2–3 prior sent messages as style reference)
4b. `data/people/<slug>.md` (if present; slug = recipient name lowercased, accents folded, spaces→hyphens) — synthesized relationship dossier (commitments, what the user owes them, pressure points, next move). Usually absent for a true cold contact, but read it if a prior relationship was promoted.
5. Company dossier — `output/<slug>/<slug>.md` (slug = company name, lowercase, spaces→hyphens)

   **Staleness check:** After reading, grep for `Last updated:` in the first 10 lines. If the dossier is more than 30 days old (or no `Last updated:` line is found), display this inline warning — then continue, never block:
   > ⚠️ Company dossier is [N] days old (last updated YYYY-MM-DD). Consider refreshing: `/research-company "[Company]"`
6. Company notes — `data/company-notes/<slug>.md` — personal context, recruiter call notes, observations
7. `data/job-pipeline.md` — pipeline status for this company
8. `framework/outreach-guide.md` — frameworks, constraints, anti-patterns, quality gate, and the **Concision Pass** section (run in Step 7; it links to the McKinsey framework sections, which you read at that point)
9. `framework/style-guidelines.md` — rules that hold for any user (see the "Voice — Outreach & Email" section); the user's own measured voice is in item 10
10. `framework/voice-reference.md` — **EMPIRICAL voice reference extracted from labeled corpus.** Contains validated rules + verbatim exemplars. **MUST read both the rules AND the exemplars sections — research finding: rules alone underperform; rules + 2-3 exemplars beats both.** **The matched exemplar is the generative spine for Step 6: draft by adapting it to this recipient, NOT by filling the Step 6 structure with fresh prose. The persuasion framework (Step 5) and the structure (Step 6) shape argument ORDER, not voice — the exemplar shapes voice. If the exemplar isn't doing the work, the draft will read generic.**
11. `framework/content-rules.md` — **DRAFTING-JUDGMENT index** (what to say / cut / position — distinct from voice mechanics). Cold outreach leans on the `L2`/`L3` (subject + no alum-handshake), `I1` (name the company in sentence one), `A3` (no invented research-signal on replies), `C1`/`C3` (one ask, no logistics) rules. The **active** rules are the pre-send checklist run in Step 7's Content-Rules Pass; reference-only rules (in `content-rules.yaml`) inform what to include and cut. Rule-gate to what applies here.

### Step 4: Research & Personalization Gate (mandatory)

**A cold email does not proceed past this step without a cited, recipient- or company-specific hook.** Per [[feedback_cold_outreach_flow_gaps]] (2026-07-15 Loop-2 voice test): flat personalization is the #1 reason a draft "doesn't sound like the user" and gets no reply. The hook must be a *specific, quotable* thing (the company's own words about its mission/problem, a named project, a post, a distinctive path) tied to something real about the user, NOT a headline paraphrase. It is `I`-provenance (cited to a source), never `G`.

Run a **real** research pass (not a skim): search BOTH the company and the person, with Exa (`mcp__exa__web_search_exa` / `web_fetch_exa`) if available, otherwise with the built-in WebSearch and WebFetch (no Exa account is needed), and fetch at least one primary source (the company's own site/about page, the recipient's public bio/post). Record the hook + its source URL for the Step 6b provenance audit. If no citable hook surfaces after a genuine pass, STOP and tell the user the personalization gap rather than drafting on the headline alone.

If no company dossier exists in `output/<slug>/`:

1. Run 2–3 targeted web searches:
   - `"[Name] [Company]"` — their role, LinkedIn, recent activity
   - `"[Company] news"` — recent developments, funding, launches
   - `"[Company] [industry/domain]"` — if context suggests a specific area
2. Find: their role, recent activity, company news, shared connections or alumni
3. Do NOT run a full `/research-company` — suggest it as a follow-up if the user wants depth:
   ```
   Tip: Run `/research-company "[Company]"` for a full dossier before reaching out.
   ```

If a dossier exists, use it as the primary research source and supplement with 1 search for the contact specifically: Exa (`mcp__exa__web_search_exa`) if available, otherwise WebSearch, then WebFetch for the page it finds.

### Step 5: Select Framework

Use the waterfall personalization logic from `framework/outreach-guide.md`:

| Priority | Signal | Framework |
|----------|--------|-----------|
| 1 | Shared alumni / mutual contact / same company history | Persona-Based |
| 2 | Known admirable work, content, or decisions | 3Ps (Praise-Picture-Push) |
| 3 | Identifiable operational pain you can address | PAS (Problem-Agitate-Solve) |
| 4 | Company at inflection point (post-funding, scaling, pivoting) | BAB (Before-After-Bridge) |
| 5 | General / no strong signal | AIDA |

Select the framework matching the highest-priority signal available. Note the signal and framework choice for the output.

### Step 5b: Outreach Brief, then the user's spine — **THE DEFAULT for cold outreach** (changed 2026-10-01)

> **STOP after the Brief. Do not fall through to Steps 6-8.** Produce the Outreach Brief below, hand
> it to the user, and ask them for the spine. Steps 6-8 run only after they have stated it.

**Division of work** (owner ruling, 2026-10-01): *"I propose the spine, and then you draft ... under the
existing voice and quality gates."* The spine is theirs. The first draft is the agent's.

**What counts as the spine.** The user's own statement, in any form (dictated, typed, bullets), of four things:

1. **The organizing claim** — why they are going after this class of role (Step 7 row 4 quotes it back).
2. **The hook** — which fact from the Brief the message uses.
3. **The proof(s)** — which of the Brief's candidate proofs, and in what order.
4. **The ask.**

If any of the four is missing, ask the user for it. Do not fill it in; Step 6b blocks `G` in exactly these
slots. Do not volunteer a spine for them to approve. If they ask for a suggestion, give one as beats
(no sentences) and wait for them to confirm or change it.

**Spine or dictated prose?** If what the user supplies is the message itself (sentences they intend to
send), the mechanical-diff rule below governs and no sentences are added. If it is beats, draft from
them in Step 6. If it is unclear which, ask one question before drafting.

**They can still write it themselves.** "I'll write it myself" / "I want to put it in my words" → stop at
the Brief; the mechanical-diff rule below governs whatever they dictate.

**Pass the user's words verbatim.** When an orchestrator invokes this skill, the spine goes in as the user
said it. An inferred spine is not theirs (2026-09-23 near miss, same memory file).

**History, kept because one part still binds** (owner ruling, 2026-08-26): *"how can I just get the beats to do the
research on the company, on the role, on what I would bring, how I should position myself, and then I
do the outreach? We automate everything around it so that it's still getting my voice."* An opt-in rule
requires them to remember to invoke it at the exact moment they are moving fast, which is the moment they
reach for the finished draft instead. **One cold email is the worked example: it ran
through this skill, it got a reply, and they still wanted the
prose to have been theirs.** A rule that only fires when they remember to ask loses to urgency. Per
the owner's private memory file on beats, not scripts (4th fire; not in this repo) and the owner's authenticity
non-negotiable. It is NOT grounded in a recipient objection (that file's supplement says so; do not cite
any recipient as the reason).

**What changed 2026-10-01 and what did not.** From 2026-08-26 this step stopped at the Brief and the user
wrote every sentence. On 2026-10-01 they moved the first draft back to the agent, on condition that the
spine is theirs. The part of the 2026-08-26 reasoning that still binds: **the stop is the default, not an
option they have to remember**, and urgency does not skip it. "Send it" and "let's go" are not a spine.
The pre-August flow, where the agent chose the spine and wrote the message in one pass, is not restored.

**The Outreach Brief — deliberately stops where the writing starts.** No subject line, no opener, no
sentences to edit. Anything the user could paste is a violation of this step.

**Warm path** (unnumbered, so items 1-8 keep their numbers): the Brief's first section after any Gate
section, as the heading `## Warm path`, holding the verbatim text output of
`PYTHONIOENCODING=utf-8 python3 tools/warm_path.py "$(cat -- <file:company>)" --name "$(cat -- <file:recipient>)"`. Its first line is
the tool's header `Warm path for ...: N hits`, and it always carries the tool's `scope:` lines (one per source), so a Brief
never says "no warm path" without naming what was searched. A hit is a lead to judge, not a tie: say in
one line whether it is a usable intro.

1. **Company** — what they do, stage, and **the one thing that changed recently**. This is the why-now
   and it is the beat most often missing (an earlier email had several recent, citable company events available
   and used none of them).
2. **Role** — the verbatim JD lines that matter, both shapes if it carries two, and the open screens.
3. **Recipient** — verified facts only. Flag every Wispr-dictated proper noun as unconfirmed.
4. **What the user would bring** — 2-3 candidate proofs, **each with its source line** (`data/projects/*.md`,
   a transcript, an archive). A proof with no source line does not go in the brief.
5. **Positioning** — the thesis in one sentence, and which prong carries it.
6. **The hook** — a real, cited research fact. The company's own words, never a headline alone.
7. **Hard don'ts** — the falsifiable traps for this specific recipient (bad-overlap dates, claims the user
   cannot make, a framing the company has moved off).
8. **Record line (four keys, every send):** `value_item: <a beat, not a sentence for the body> | prediction: <reply yes/no by date> | send_date: <date> | artifact: none | <output/<slug>/BUILD-LOG.md>`. `none` is the default for a first touch (Q0 of `framework/artifact-workflow.md` section 1); a page, demo or tool waits for a reply that names a need. For a cold first touch also name the matching proof used (`proof: <named> | none`); if present, the user's private artifact-workflow appendix (section 8.3) names the default proof and its count; without it, name the proof the user chose. A Brief missing any of the four keys stops before the draft step.

Then stop and ask the user for the spine (the four items above). When they give it, go to Step 6.

**Trigger for the dictation-cleanup rule below:** the user passes a voice-pure dictation guide (full prose, not beats) via argument or earlier in the conversation, OR signals they'll author the prose themselves ("I want to put it in my words," "I'll write it myself"), OR dictates the message itself after receiving the Brief above. A spine given as beats does NOT trigger this rule; it goes to Step 6.

**Rule:** The polished output's diff from the guide must be **mechanical only** — grammar, punctuation, Wispr-homophone silent-correct, sentence-boundary cleanup. Do NOT add new sentences, qualitative adjectives ("solid concept," "really cool"), feature-list descriptors when products are named, volume/scale estimates the user didn't include, a second ask, or URLs to a company's own docs when the recipient works there. Do NOT reorganize structure beyond the dictation. If something seems missing, pause and ask the user before adding.

**When the user signals they'll write it themselves**, the Brief is what they get: structure + key points + raw hook material, NOT a finished, polished message. Do NOT run the Step 6-8 drafting flow until they either propose a spine as beats or explicitly ask for a draft ("put a draft together").

**Pre-present check:** diff the polished draft against the guide. If the diff includes new content beyond mechanical fixes, revise to cut.

See `memory/feedback_voice_pure_diff_minimal.md`, `memory/feedback_minimize_polish_on_voice_pure_dictation.md`, `memory/feedback_no_product_docs_to_employees.md`, and the owner's private memory file on beats, not scripts (not in this repo).

### Step 6: Draft the Message

**SPINE FIRST, AND IT IS THE USER'S.** Do not start this step without the spine the user proposed in Step 5b.
Its first item is the organizing claim: *why is the user going after this class of seat?*, in plain
speech, not taxonomy. Draft that sentence from their wording; `data/goals.md` is the check on it, not a
substitute for it. If their spine has no organizing claim, ask them for one. The Step 4 research hook
supports the spine and must never replace it. **Step 7 row 4 will demand the organizing claim back,
quoted verbatim from the draft**, so a draft written without it fails the gate. Keep their hook, their
proofs and their order. Carry every pillar the user named (Step 7's pillar table enumerates them); if their spine
drops one, say so in the Step 8 block and do not add it back.

**Generate FROM the matched exemplar, not from the structure below.** The framework (Step 5) sets argument order; the structure below sets length and what each part must accomplish. Neither supplies voice — the `voice-reference.md` exemplar does. Adapt the exemplar to this recipient; any quoted text below is a spec of intent, never a sentence to paste or lightly reword. If the draft could have been sent to any contact at any company, the exemplar didn't drive it — restart from the exemplar, do not patch.

Follow channel constraints from `framework/outreach-guide.md`:

**Email (default):**
- **Length: the user's own cold band, measured from their sent mail. This skill sets no number.**
  Read it from the user's `framework/voice-reference.md`, in this order:
  1. a length rule for cold outreach in its Voice Rules section, if one is there (`/setup-voice` does
     not write one by itself; it is there only when the user stated it);
  2. otherwise, the word counts of the emails under its `Cold outreach` exemplar heading
     (count each; the band is their shortest to their longest);
  3. otherwise, the "Words per email" line of `data/voice-features-report.md` (average and
     range over the emails at the top of `data/voice-corpus/`: all kinds, not cold ones only, and not
     the up to 3 held out in `data/voice-corpus/holdout/`; say so in the Step 8 block). If any file in
     `data/voice-corpus/` is marked `> **Source:** dictated`, the report measures speech as well as
     writing: do not use it as a band.
  If none of the three exists, there is no band: say so, draft to the length of whatever
  sent emails the user has shown, and tell the user to run `/setup-voice` so the next draft has one.
  Never fill the gap with a number from another person's corpus or from this file's history.
  A word count for cold email in `framework/outreach-guide.md` (or its starter in `examples/`) is replaced by this band, never added to it.
  - **Symptom to watch for:** a draft far outside the band in either direction reads as someone
    else. Too long shows up as added explanation and a second resonance beat; too short as
    fragments and a dropped mission beat. Regenerate from the matched exemplar, do not trim or pad.
- 2–4 word subject line (<40 chars)
- Short paragraphs, as many as the user's cold exemplars use
- Structure (the ask is in the first paragraph; guardrail 6 below):
  1. **Connection hook** (1 sentence) — who the user is to this reader, the "why you" + "why now"
  2. **Low-pressure ask** (1 sentence, same paragraph as the hook) — in the user's own ask form (guardrail 5 below)
  3. **Credibility line** (1 sentence) — the "why me", impact not credentials
  4. **Specific company/person reference** (1 sentence) — proves research
  5. **Gracious close** — warm sign-off, first name

**LinkedIn connect request:**
- Under 300 characters total when the account sends 300-character notes (LinkedIn Premium, if you have it); otherwise under 200, and a free account can send only a few notes a day. Use 200 unless the user says their account allows 300.
- Plain text, no formatting
- 2–3 sentences maximum
- Structure: Identity hook → One credibility line → Soft reason to connect

**LinkedIn InMail:**
- Under 100 words body, under 200 chars subject
- Structure: Same as email but more compressed

**Tone matching:** Follow the tone matching protocol from `framework/outreach-guide.md`. Read 2–3 prior sent messages from `data/networking.md` and match the sender's natural voice. If no prior messages exist, default to professional, concise, peer-to-peer.

**Flow-gap guardrails (mandatory — per [[feedback_cold_outreach_flow_gaps]]).** Before presenting, verify each; the drafting flow — not the voice corpus — is what fails, and it fails the same four ways:

1. **Opener matches the user's own cold emails.** Read how the `Cold outreach` exemplars in the user's `framework/voice-reference.md` open (and any opener counts in its Voice Rules). If they open with a short warmth beat (for example `Hope <something specific> is going well`), open the same way, briefly; if they go straight to the point, do that. Never add an opener the user's own emails do not use. With no reference, ask the user how they usually open a cold email.
2. **No thesis-jargon recital.** Grep the draft for the user's own job-search taxonomy (the role labels, lane names and thesis phrases in `data/goals.md` and `data/professional-identity.md`, for example "<target-role label> seat" or "<thesis phrase>") and de-recite it into plain speech. Reading their positioning doc aloud at the recipient reads as inauthentic. (Exception: keep a real target term like "<role type> roles" when the recipient literally works in that kind of role or company — then it reads as fluency, not jargon. Judge per recipient.)
3. **One resonance beat, after the ask.** Two consecutive "why this resonates" paragraphs bury the ask for a 5-second scanner. Keep exactly ONE resonance beat, and place it after the ask (guardrail 6 puts the ask in the first paragraph).
4. **Tight + scannable (~5 seconds).** Cut surface repetition and any corpus-validated phrase that reads as filler *in this context* (corpus-validated ≠ always-keep). Cold email should be scannable fast.
5. **Ask the way the user asks.** Follow the ask form in the user's `framework/voice-reference.md` (its Voice Rules, or how its Cold outreach exemplars ask: specific times, a calendar link, or an open question). If it states none, ask the user which they want for this send.
6. **The ask is in the first paragraph (mandatory).** Count the paragraphs before the ask sentence. More than one: move the ask up into the first paragraph, right after the line that says who the user is, then let the credibility and research lines follow it. A busy reader may stop before the last paragraph and never see the request. If the user's own spine puts the ask later, keep their order and say so in the Step 8 block, so the choice is theirs and visible. Origin: skills-maintenance row SM-10 (ten revisions of a re-engagement email kept the ask as the closing paragraph because the skill's structure listed it late).

### Step 6b: Substance-Provenance Audit (mandatory)

**Before this step, apply `framework/writing-discipline.md`.** It is canonical for the four provenance labels (`N` / `C` / `I` / `G`), what counts as a substantive sentence, the audit output format, and the invariant that `G` is blocked in any slot carrying a claim about who the user is, what they bring, what they want, or what they have done. **This step adds only the slot table below.** Do not restate the labels here; if they need to change, change them there.

Label the provenance of every substantive sentence before the quality gate. Most acute in cold outreach because the recipient has no prior context to fact-check Claude's framing.

**Substantive sentences in cold outreach:** identity hook / credibility line / personalization / ask / value-prop / closing CTA. Standard pleasantries are not substantive; skip them.

**Audit rule (slot table for this artifact):**

| Slot | G allowed? | If G found |
|---|---|---|
| Identity hook (who the user is) | **No** | STOP. Pull from `data/professional-identity.md` or ask the user. |
| Credibility line (specific achievement / experience) | **No** | STOP. Pull from `data/projects/*.md` or ask the user. |
| Personalization (recipient-specific opener / connection) | **No** | STOP. Either it's `I` with a citable source, or it's speculation - replace. Cold outreach without real personalization fails worse than slightly-less-personalized outreach. |
| **Reader-provenance of the hook** (added 2026-08-25) | **No** | **A citable source makes the FACT real; it does not make the READING the user's.** Never write a sentence asserting the user read, saw, or noticed something Claude found in research. Either attribute it to the company / public record ("the company's own line is..."), or confirm with the user that they have seen it, or cut it. Origin 2026-08-25: a draft asserted the user had read a LinkedIn post Claude found via Exa; the audit passed clean because the slot was `I` with a real URL, and the user's verdict was "does not work at all." |
| Bridge sentence (linking recipient's situation to the user's offer) | **No** | STOP. Ask the user for the link or extract from corpus. |
| Ask (what the user wants from this contact) | **No** | STOP. Ask the user for the specific ask. |
| Standard pleasantries | Yes | Proceed. |
| Sign-off | Yes | Proceed. |

If any `G` blocks fire, return to Step 6 (draft) and request the spine for those slots, or surface a "this slot needs research" gap to the user before continuing. Do not proceed to Step 7 with `G` in any blocked slot. Trace every `I` to its source before Step 7.

**Cold-outreach-specific note:** Cold recipients judge the user almost entirely on the credibility + personalization slots. A `G` in those slots converts a cold outreach into a generic-template-spam read. The cost of stopping here (one the user turn) is much lower than the cost of sending a generic-coded message that burns the contact permanently.

### Step 7: Quality Gate

**This gate is an EXTRACTION, not a rating (rewritten 2026-08-25).** For each question you must
**quote the sentence in the draft that does the work, verbatim.** Do not paraphrase and do not
score. **An empty quote box is a STOP, not a low score** — it means the draft is missing that thing.

Why it changed: ratings are self-graded and effectively always pass. A draft that scored
Strong/Strong/Strong on 2026-08-25 had no organizing claim in it at all and one sentence that was
false about the user. A rating tests the strength of what is present and is structurally blind to what
is absent. Quoting cannot be blind to absence: either the sentence exists or the box is empty.

| # | Question | What to quote |
|---|---|---|
| 1 | **Why you?** | The sentence proving this is *this specific person*, not anyone at the company. |
| 2 | **Why now?** | The sentence carrying the timing trigger. |
| 3 | **Why me?** | The sentence establishing credibility **for this specific ask**. |
| 4 | **Why this class of role?** | The **organizing claim**: the sentence saying why the user is going after this *kind* of seat. Added 2026-08-25. This is the spine, and it is the box that was empty on the draft that passed 3-for-3. |

Rules for the extraction:

- **Quote verbatim from the draft.** If you find yourself writing the answer rather than copying it,
  the sentence is not in the draft, and the box is empty.
- **One box empty → STOP and revise before presenting.** Not "note what would strengthen it."
- **Question 4 cannot be satisfied by a proof point.** "I ran a contact center pilot" is evidence of
  capability; it is not a claim about what the user is going after. The spine names the *class of role*
  and why it fits. Pull it from `data/goals.md` and state it in plain speech, never in taxonomy.
- **A quote may serve only one row.** If the same sentence is doing double duty, one of the two jobs
  is not actually being done.

**Pillar coverage (mandatory, enumerated — no judgment call).** One row per pillar. Enumerated
checklists convert; abstract instructions do not (measured: an 18-item list produced zero violations
live while every abstract rule failed). The pillars are the user's own: the themes or strengths they
name for themselves in `data/goals.md` and `data/professional-identity.md`, in their words. This file
names none. If neither file names any, skip the table and say so in the Step 8 block; do not invent
pillars or borrow another person's.

| Pillar | In draft? | Sentence |
|---|---|---|
| <pillar 1, user's words> | ✓ or ✗ | quote or `—` |
| <pillar 2, user's words> | ✓ or ✗ | quote or `—` |

**Any `✗` requires a written reason in the Step 8 block.** Dropping a pillar because it fits the
recipient's product least is *under-selection*, the defect class measured 2026-08-20 at 6 of 13
send-time edits. It is a real choice sometimes; it is never a silent one.

**Tonal self-check (mandatory — the hook cannot catch this).** The three-question gate above tests *persuasion strength*, not voice fidelity; `check_draft_voice.py` is mechanical-only. Read the draft cold against the matched `voice-reference.md` exemplar and answer:

1. **Too polished / not human?** Smoother and more balanced than the exemplar — corporate copy rather than the user typing fast?
2. **Generic / could be anyone?** Strip the proper nouns: would an ex-colleague think "yeah, that's the user," or could any candidate have sent it? (the ex-colleague readability bar)
3. **Off register vs the exemplar?** Right content, wrong temperature — warmer/more eager, stiffer, or more hedged than the matched exemplar?

If any answer is bad, the exemplar didn't drive the draft. **Regenerate from the exemplar — do not patch sentence-by-sentence.** Present only once all three pass.

**Content-Rules Pass (mandatory — visible-output discipline, like the Step 6b provenance audit).** Load `framework/content-rules.md`. **Rule-gate:** select only the active rules whose trigger applies to a cold draft to THIS recipient (channel=cold always selects `L2`/`L3`/`I1`/`A3`/`C1`/`C3`; add `G2` if the recipient is non-technical, `G3` if they work at the company being discussed, `H6` for the availability close). Check the draft against each selected rule and record a one-line verdict in the Content-rules row of the Step 8 block. Advisory — you surface hits, the user decides; nothing blocks. Run it every time; a silent skip is the `[[feedback_llm_self_policing_fails]]` failure. (Rule `G1` is also hook-enforced by `check_draft_voice.py`.)

**Concision Pass (mandatory, visible output).** Run the `## Concision Pass` section of `framework/outreach-guide.md`. It cites five rules by file and heading in `framework/slide-craft-mckinsey.md` and `framework/problem-solving-mckinsey.md`; read each cited section now, then check the draft against it. The section's three limits apply: it is not a length target (the user's band from Step 6 stands), voice signatures from the matched exemplar stay, and sentences the user dictated are not edited. Record one line per rule in the Concision row of the Step 8 block: the sentence before and after, or `no hits`.

### Step 8: Stage, Then Present Draft

**Stage first, then present (mandatory order).** Write `tools/.pending-draft.txt` and its marker BEFORE the draft appears in chat, then present the staged text. The Message section you show is the staged `BODY:` copied, not retyped. Why: the `check_email_block_in_chat.py` Stop hook exempts an email block in chat only when its text is in a draft file this session staged, so a draft presented first and staged after is blocked when the turn ends. Every revision follows the same order: restage, refresh the marker, then show the revision. Origin: L2 Stop hook, ruled by the user 2026-12-02 14:33; swarm 120226 L6.

**Before staging: the `TO:` address (mandatory source check, email only).** The `TO:` address comes from one of four sources, checked in this order; when the draft is presented, say which source it came from:

1. The user gave it in this conversation, or it is in `data/networking.md`'s Email column for this person (an address the user logged).
2. An earlier lookup recorded it: read `output/<company-slug>/contact-emails.jsonl` if it exists (`/apply` Step 4 item 5 and `/scan-contacts` write it). A row for this person with an address is the source. A `--pending` row is polled once with `get-task-context` and its outcome recorded as a new row for the same task id; if it is still running, that is the Still pending case below, and no second lookup starts. A `--none` row is recorded both when Clay found nothing and when the task errored, and the record does not tell them apart, so it does not stop a lookup: tell the user an earlier lookup found nothing or failed, and run one new lookup.
3. An address the person published themselves (their own site, a post, a package manifest).
4. A Clay Work Email lookup. Run it when 1 to 3 give nothing, before staging, and before telling the user an address cannot be found or offering a generic inbox (`info@`) instead:
   - Print the call with `PYTHONIOENCODING=utf-8 python3 tools/contact_email_write.py args --name "$(cat -- <file:full_name>)" --domain "$(cat -- <file:company_domain>)" --company "$(cat -- <file:company_name>)" --linkedin "$(cat -- <file:profile_url>)"` (it reads the subroutine id from the gitignored `tools/.clay.conf` and refuses when it or a name, domain or company name is missing), pass that object to `run_subroutine_direct` unchanged (not `run_subroutine`, which needs the taskId of an earlier search), then poll `get-task-context` with the returned task id, running `sleep 20` between polls, at most 6 polls.

Record every lookup outcome and every self-published address. The recorder refuses a missing folder, so make sure the folder `output/` plus the company's slug exists first: the Write tool creates a folder when it saves a file, so write the slug's folder's `.gitkeep` with the Write tool if the folder is new (no shell command makes the folder, because the slug is outside text). Then: `PYTHONIOENCODING=utf-8 python3 tools/contact_email_write.py record --folder output/"$(cat -- <file:slug>)" --company "$(cat -- <file:company>)" --name "$(cat -- <file:full_name>)" --task "$(cat -- <file:task_id>)" --email "$(cat -- <file:address>)"`, or `--none` in place of `--email` when the waterfall returns nothing or the task errors, or `--pending` when it is still running after the 6th poll. A self-published address is recorded with `PYTHONIOENCODING=utf-8 python3 tools/contact_email_write.py record --folder output/"$(cat -- <file:slug>)" --company "$(cat -- <file:company>)" --name "$(cat -- <file:full_name>)" --email "$(cat -- <file:address>)" --self-published "$(cat -- <file:published_url>)"` in place of `--task`. Files for the two commands above: `full_name`, `company_domain`, `company_name`, `company`, `profile_url`, `slug`, `task_id`, `address` and `published_url` hold the values.

Then stage, and say which case applies; each needs different words:

- **Address found:** stage it in `TO:`.
- **Clay returned nothing (`--none`):** stage `TO:` blank and say "no verified email" plus the LinkedIn route.
- **Still pending:** stage `TO:` blank and say the lookup is still running, not that no email exists. Then poll the task once more before `open_draft.py` runs; record the outcome as a new row, and if it brings an address, restage `tools/.pending-draft.txt` with it, refresh the marker (step 2), and tell the user the address landed and which Clay task it came from before opening.
- **The lookup could not run** (`args` refused: no `tools/.clay.conf`, or no company domain; or `run_subroutine_direct` errored, for example the Clay connector is down or signed out, so no task id came back): say so and why, and that no lookup result exists. With no task id there is nothing to record. If `get-task-context` errored after a task id came back, the task may still be running: record it with `--pending` and treat it as the Still pending case. Never report it as "no verified email".

An address that arrives any other way after staging (the user supplies one) also restages the draft and refreshes the marker before `open_draft.py` runs. Never build an address from a company or domain pattern (content rule J6); the recorder refuses an address with no Clay task and no published URL. Origin: `feedback_run_clay_before_declaring_no_email`, 2nd fire 2026-12-15 (a founder's address was reported unverified, and Clay returned it in about 30 seconds once the user asked). Call shape shared with `/apply` Step 4 item 5 and `/scan-contacts`.

**1. Stage the draft.** Write `tools/.pending-draft.txt` with this format (overwriting any previous draft):

```
CONTACT: [the Name cell of the contact's roster row, exactly as written there]
SUMMARY: [Cold outreach — one-line summary]
CHANNEL: [email, or linkedin when there is no TO, CC or SUBJECT]
FOLLOWUP: Wait for response — follow up in 3–5 business days if no reply
LOG-ARTIFACT: [none, or type:ref, the Brief record line's artifact key]
TO:
SUBJECT: [subject line, or blank for LinkedIn]
ATTACH: [optional absolute path — omit line entirely if no attachment]
ARTIFACT: [none (<reason>) | output/<slug>/BUILD-LOG.md — required when the draft has an ATTACH: line or a link other than the bio links; omit otherwise]
BODY:
[full message text]
```

`CONTACT:`, `SUMMARY:`, `CHANNEL:`, `FOLLOWUP:` and `LOG-ARTIFACT:` are read by `tools/open_draft.py`, which writes the contact's one plain interaction entry from them when the draft opens (this skill runs no `networking_write.py log`); none of them is ever sent. `CONTACT:` must name a row of the Contacts table, so run Step 9 item 1 (add the contact) before `open_draft.py`. `TO:` is blank or exactly that row's Email cell; any other address is refused (`to_not_roster_email`) and nothing opens. `LOG-ARTIFACT:` is the same value as the Brief's `artifact` key (`none`, or a type from `tools/artifact_vocab.py` and a ref such as `page:output/acme/BUILD-LOG.md`); it is not the `ARTIFACT:` line below. `ARTIFACT:` is read by `tools/check_draft_artifact.py`, which blocks `open_draft.py` on a draft carrying an attachment or a non-bio link without it, and is never sent. It follows the Brief record line's `artifact` key, with one difference: the header's `none` needs a reason in parentheses, so a Brief's `artifact: none` becomes `ARTIFACT: none (<reason>)`, e.g. `ARTIFACT: none (job posting link)`. For a page, demo or file built for this reader it is the BUILD-LOG path. A rendered CV passes without it.

`ATTACH:` is optional and almost always omitted for cold outreach. Default behavior: do NOT attach a resume on first contact — offer to send if interested. Only include `ATTACH:` when the recipient has already asked for a CV/portfolio, or under the carve-out. **CV carve-out (the user's ruling 2026-11-22, item 8.1):** after the user has applied to a role at the company, a note to someone there carries the CV (add an `ATTACH:` line with the rendered CV). Before they have applied, attach it only if the recipient asked for it. Check `data/job-pipeline.md` for an applied row before deciding. When included, `open_draft.py` copies the file to the macOS clipboard so Cmd+V in Gmail compose attaches it.

**2. Write the marker.** Immediately after writing `.pending-draft.txt`, write `tools/.pending-draft.source` with two lines:

```
cold-outreach
<ISO 8601 timestamp, e.g. 2026-05-13T15:30:42>
```

This marker is read by the `check_draft_voice.py` PreToolUse hook to verify the draft was produced by a skill (not inline). Without it, the hook blocks `open_draft.py`.

**Write the marker in a SEPARATE Bash call that completes BEFORE the `open_draft.py` call — never chain them with `&&`.** The PreToolUse hook evaluates the whole command string before any of it runs, so a `printf` that writes `.pending-draft.source`, chained by `&&` to the `open_draft.py` call, is checked against the PREVIOUS marker: if that one is more than five minutes old the call BLOCKs as "stale marker", and if it is fresh the call passes on the previous draft's provenance rather than this one's (corrected 2026-09-23 after cross-model review; `check_draft_voice.py` requires the marker to exist, be readable, have a file modification time no more than five minutes old and no more than ten seconds in the future, and have an allowed skill name on its first line; the ISO timestamp on line two is never read, and the marker is never tied to the current draft). Two calls: (1) refresh the marker, (2) run `open_draft.py`. Same applies to every draft re-open when iterating. Per [[reference_pending_draft_marker_before_open_draft]] (fired 2026-06-22 + 2026-07-16).

**3. Present the draft** with this template. The Message section is the staged `BODY:` verbatim: the same words, no Markdown added inside it (no bold), no `[link]` placeholders. Line breaks may differ; words may not.

```markdown
## Cold Outreach Draft — [Name] at [Company]

**Channel:** [email / linkedin / inmail]
**Framework:** [name] — [why this framework was chosen]
**Key signal:** [the personalization signal used]

### Subject Line
[subject line — email only]

### Message
[the draft message]

---

**Quality Gate (extraction — quote the draft verbatim; an empty box is a STOP):**
- **Why you?** "[quoted sentence]"
- **Why now?** "[quoted sentence]"
- **Why me?** "[quoted sentence]"
- **Why this class of role?** "[quoted organizing claim]"

**Pillar coverage:**
| Pillar | In draft? | Sentence |
|---|---|---|
| [each pillar the user named] | [✓/✗] | "[quote]" or — |
[Any ✗ needs a one-line reason here. No pillars named in the user's files: say "skipped, none named".]

**Metrics:**
- Word count: [N] (target: the user's cold band and which source it came from, or "no band: run /setup-voice")
- Character count: [N] (LinkedIn only — target: the connect-request limit from Step 6)
- Suggested send time: [day/time in recipient timezone if known]
- TO: source: [the user | networking.md | contact-emails.jsonl row | self-published <URL> | Clay task <id> | none: found nothing / still pending / could not run (why)] (email only)
- Tone calibration: matched exemplar — [its heading in the user's framework/voice-reference.md] (cold = first contact, no prior body for this recipient)
- Content-rules pass: [rules checked: L2, L3, I1, C1... → `ok`, or rule-id + what fired]
- Concision pass: [rules 1-5 from `outreach-guide.md` → per rule: "before" → "after", or `no hits`]
- Spine: [the user's four items as they stated them; note any pillar their spine left out]

---
Want me to log this contact and create a follow-up to-do? (Y/N)
```

Then automatically run `python3 tools/open_draft.py` using the Bash tool to open the draft in Gmail. Show the output from the script to confirm it opened.

**After opening the draft**, also save an archive copy to `output/<company-slug>/MMDDYY-cold-outreach-<contact-slug>.md`:
- Company slug = company name, lowercase, spaces→hyphens (e.g., "Acme AI" → `acme-ai`)
- Contact slug = contact's full name, lowercase, spaces→hyphens (e.g., "Jordan Lee" → `jordan-lee`)
- Date prefix = `MMDDYY` (today's date)

Archive file format:
```markdown
# Cold Outreach: [Contact Name] @ [Company] — [YYYY-MM-DD]

**Channel:** [email / linkedin / inmail]
**Contact:** [Name][, Role if known]
**Company:** [Company Name]
**Date:** [YYYY-MM-DD]

---

[Full draft text as presented — subject line on first line if email, then message body]
```

### Step 9: Auto-Logging (after user approves)

**1. Add/update contact in `data/networking.md`:**

If the contact is not in the Contacts table, add them with the writer (it also creates their Interaction Log section, and refuses a likely duplicate of an existing contact with `possible_duplicate`):

```bash
PYTHONIOENCODING=utf-8 python3 tools/networking_write.py --repo-root . add "$(cat -- <file:name>)" --company "$(cat -- <file:company>)" --role "$(cat -- <file:role>)" --relationship peer --email "$(cat -- <file:email>)"
```

`--email` carries the `TO:` address found before staging into the roster's Email column, where this step's source 1 finds it next time; leave the flag out when there is none. Files for the add and update commands: `name`, `company`, `role`, `email` and `roster_name` hold the values.

If they already exist (from Step 2, found but no interactions), the log below updates the Last Interaction date. When this run found a `TO:` address their row lacks, also write it, giving the Name cell of their roster row exactly as it appears (Step 2 matches by substring; `update` matches the whole name):

```bash
PYTHONIOENCODING=utf-8 python3 tools/networking_write.py --repo-root . update "$(cat -- <file:roster_name>)" --email "$(cat -- <file:email>)"
```

**2. The interaction entry:** written by `open_draft.py` when the draft opens, from the staged `CONTACT:`, `SUMMARY:`, `CHANNEL:`, `FOLLOWUP:` and `LOG-ARTIFACT:` lines. It is plain and linked to the draft's capture: a drafted message is not a send. Run no `networking_write.py log` here. When the user says what happened to the draft, run `PYTHONIOENCODING=utf-8 python3 tools/draft_capture.py confirm "$(cat -- <file:capture_id>)" unchanged`, or `edited` with `--body-file` and the sent text, or `not-sent`. Files for the command above: `capture_id` holds the id `open_draft.py` printed on its `Draft captured as` line. A send is recorded only on proof: a Gmail Sent match on the address the entry stored, or the owner's typed line at the terminal. Without proof the entry stays plain and confirm exits 1 with `send_unconfirmed`; show the user the message and never mark the entry by hand. If `open_draft.py` exits 1 saying the entry was refused after the capture, run the `open_draft.py --log` line it printed; if it says the draft was not captured, no entry exists, and a send made from the draft is logged as a real send after it happens.

**3. Create follow-up to-do in `data/job-todos.md`:**

**If the log command's JSON has `"backdated": true`, skip this to-do step.** The entry is older than the contact's newest interaction (for example, their reply was logged first), so it records history and the live follow-up belongs to the newer interaction.

```bash
PYTHONIOENCODING=utf-8 python3 tools/todo_write.py add "$(cat -- <file:task>)" Med "$(cat -- <file:due>)" "$(cat -- <file:notes>)"
```

Files for the command above: `task` holds `Follow up: [Name] @ [Company] — check for response`; `due` holds the date 7 days from today (YYYY-MM-DD); `notes` holds `From /cold-outreach on [date]`. The writer changes only this row and creates the file when it is missing. Never write `data/job-todos.md` by hand: a row that another session adds in between would be lost.

**4. The `data/outreach-log.md` row:** written once by `draft_capture.py confirm` when the send is confirmed, from the networking entry above and the contact's roster name and company (owner ruling Q280 a, 2026-12-17). Do not append a row here. The confirm output carries `outreach_row.pointer` (`data/outreach-log.md:<line>`); for a build, that pointer is the BUILD-LOG's `sent:` line (`framework/artifact-workflow.md` step 7). If confirm exits 1 saying the row was not written, run the `PYTHONIOENCODING=utf-8 python3 tools/draft_capture.py outreach-row "$(cat -- <file:capture_id>)"` line it prints.

Confirm:
```
Logged to networking.md and created follow-up to-do (due [date]).
Outreach-log row: written when the send is confirmed.
```

## Edge Cases

- **No arguments:** Display usage message with examples.
- **Name matches existing contact with recent interaction (<14 days):** Strong warning to use `/follow-up` instead. Only proceed on explicit confirmation.
- **No company dossier and web search returns thin results:** Draft with available information, note research gaps, suggest `/research-company` for depth.
- **LinkedIn connect over the Step 6 limit:** Trim aggressively. Drop the least critical sentence. Count characters, not words.
- **No prior sent messages for tone matching:** Default to professional, concise, peer-to-peer tone.
- **Contact at a company already in pipeline:** Note the pipeline stage and tailor the outreach accordingly (e.g., if already "Applied", the cold outreach might reference the application).
- **`data/networking.md` doesn't exist:** Create it with the standard header and contacts table before adding the new contact.
