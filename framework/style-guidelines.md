Last updated: 2026-07-28

# Style Guidelines

> **This file is the canonical INDEX of the user's writing system.** Three layers, three homes — this doc is
> the map (and the CV/format home). The two rule stores are pointed to, not duplicated here.
>
> | Layer | Governs | Canonical home |
> |---|---|---|
> | **Voice mechanics** | punctuation, filler, phrasings, rhythm, openers/closers | `voice-reference.md` (gitignored, built from your own sent email; starter: [`examples/framework/voice-reference.md`](../examples/framework/voice-reference.md)) — empirical rules + verbatim exemplars |
> | **Drafting judgment** | what to SAY / CUT / POSITION per audience (hold-the-proof, one-ask, register, attribution, verification) | `content-rules.md` (gitignored) — human index · `content-rules.yaml` — machine-readable, backs the skills' pre-send **Content-Rules Pass** |
> | **CV / cover-letter** | tone derivation, regional formats, `voice:` provenance tiers | this file (sections below) |
>
> Drafting skills (`/cold-outreach`, `/follow-up`, `/draft-email`, `/cover-letter`, `/outreach-batch`) LOAD
> the two rule stores directly; this index says which layer owns what. New corrections route by layer —
> see the promotion loop in `memory/lessons.md` Section 2. The `voice:` provenance vocabulary
> (`self`/`mixed`/`co-authored`) is defined at the bottom of this file and is shared by the voice corpus
> and all vault files.

## Tone & Voice

Derive the CV's tone from the candidate's data files — don't assume a default persona.

Before writing, read:
- `data/professional-identity.md` — identity statements, strengths, and narrative patterns define how the candidate should sound (e.g. hands-on builder vs. strategic advisor vs. consultative leader)
- `data/profile.md` — location and language context inform spelling variant and market conventions

Then apply these universal principles:
- **Professional but not stiff** — match the energy of the candidate's identity, not a generic corporate template
- **Use the narrative patterns table** — if `professional-identity.md` contains reframes, apply them. The candidate's default framing is usually weaker than the coached version
- **Use concrete numbers** where the source data provides them (scale, duration, team size, impact metrics)
- **Language variant:** Infer from `data/profile.md` location or match the job posting's language. Maintain consistency within a single CV. Match the formality level expected in the target market's language conventions (e.g. German resumes use formal professional German)
- **Never impose a work-style assumption** (e.g. "hands-on", "building and operating", "consulting on") — let the projects and identity data speak for themselves

## The user's Voice — Outreach & Email

**Canonical source for VOICE: `framework/voice-reference.md` (gitignored; starter: [`examples/framework/voice-reference.md`](../examples/framework/voice-reference.md)).** Corpus-validated rules + verbatim exemplars from 37 labeled emails. Drafting skills (`/cold-outreach`, `/follow-up`, `/draft-email`, `/cover-letter`) read voice-reference.md directly — they MUST load both rules and exemplars.

**Canonical source for DRAFTING JUDGMENT: `framework/content-rules.md` (gitignored)** (+ machine-readable `content-rules.yaml`). Voice = *how* the user writes; content-rules = *what* to say, cut, and position per audience (hold-the-proof, one-ask, register calibration, attribution integrity, fact-verification). The drafting skills load it in their Load-Context step and run a rule-gated **Content-Rules Pass** in their Quality Gate. Do NOT duplicate those judgment rules here — they live in content-rules; this section stays voice-only.

The legacy aspirational rules that previously lived here were reconciled into voice-reference.md Section 3 on 2026-05-07. KEEP rules are now canonical; DROP rules (e.g. close with `Thanks!` not `Best,`; ban ` - ` spaced-hyphen in outreach) were factually contradicted by the corpus and removed. See voice-reference.md "Reconciliation from legacy style-guidelines.md" for the full table.

### CV / cover-letter punctuation rule (still active here)

The em-dash and spaced-hyphen rule applies to **CVs and cover letters** (formal documents), not outreach:

- **No em dashes (—) anywhere.**
- **In CVs and cover letters,** also avoid the spaced hyphen ` - ` functioning as an em dash. Use comma, semicolon, period, or colon based on clause relationship.
- **In outreach emails,** ` - ` (space-hyphen-space) IS the user's voice signature (0.86 occurrences per 100 words in corpus). Do NOT replace it. See voice-reference.md Section 1 punctuation profile.

### Sensitive names — internal-only

Some real people appear throughout the private corpus (reflections, private notes,
company notes, interaction logs). They are **internal-only**: they may appear in
gitignored files (`data/`, `output/`, `memory/`, `coaching/`) and must **never** appear
in a public artifact or in anything sent outside.

- **Public artifacts** (`tests/`, `.claude/skills/`, `framework/`, `docs/`, `tools/*.py`,
  top-level `*.md`) use generic placeholders: Acme, Globex, Northwind, Contoso, Jane Doe.
- **External-facing artifacts** (CVs, cover letters, outreach) refer to people by role,
  not name, unless the person is a public figure or the recipient already knows them.
- Former colleagues, managers, recruiters, and contacts are all in scope. Past employers
  and schools are **not** (Zuora, McKinsey, Tuck, Duke, Yahoo, ESPN, IBM are public).

**Enforcement is two-layer and neither layer is sufficient alone:**
`tools/check_public_pii.py` blocks known tokens from the generated denylist, and
`/audit-pii` runs a semantic subagent that catches names the denylist has never seen.
The denylist is generated from `data/networking.md`, `data/job-pipeline.md` and
`data/scan-targets.yaml` by `tools/gen_pii_denylist.py`; **a real entity living in any
other file is invisible to the deterministic layer.** That is not hypothetical: on
2026-08-12 a real target company reached a public test file as a fixture name and only
the semantic pass caught it, because `scan-targets.yaml` was not yet a denylist source.

Origin: this rule was referenced by reflections for months (`sensitive names: ...
internal-only`) but was never actually written down here. Codified 2026-08-12.

### Capitalization rule — universal

**Use proper capitalization in every draft, regardless of channel or register.** Sentences start with capitals; proper nouns capitalized; "I" capitalized. This applies to LinkedIn DMs, Slack notes, text messages, voice transcriptions surfaced as drafts — all of it.

Casual register is achieved through *voice* (contractions, conversational rhythm, parenthetical asides, looser scaffolding, lower-formality vocabulary) — **never** through lowercase-everything styling. Lowercase-everything is a tech-Twitter / Gen-Z aesthetic the user is not in; it reads as performatively casual, which is the opposite of authentic casual.

When dialing register *down* from formal toward casual, change these: contraction use up, sentence scaffolding cut ("Quick update:" / "I wanted to reach out about..."), conversational asides allowed, vocabulary lower-register. Do **not** change capitalization, basic punctuation, or paragraph breaks. The rule holds even when matching a recipient who writes lowercase — the user's voice doesn't.

Origin: a LinkedIn DM draft. The user explicit: *"Use proper capitalization, and I want to just make it known that even casual writings do not mean lowercase."* See `memory/feedback_casual_register_proper_capitalization.md`.

### When to Apply

Voice patterns: `/cold-outreach`, `/follow-up`, `/draft-email`, `/cover-letter`, and any outreach drafted inline. Read 2-3 entries from `data/networking.md` Interaction Log for additional tone-matching context if available.

### CEO/founder post-call follow-up (canonical exemplar)

When drafting a thank-you / momentum note to a **founder or CEO** after a substantive call, the four failure modes below are non-obvious and recur. Full guidance + verbatim exemplar: **voice-reference.md → Exemplar 5**. The short form:

1. **Never grade their own decision back to them** ("X is the right answer/way"). Go a level deeper — name the mechanism it unlocks, as a peer-level claim.
2. **No AI abstraction-preamble** ("A few things stuck with me, the one I keep coming back to..."). Lead straight into the specific thing.
3. **Callback posture = peer, not student.** "I came in with a question, your framing answered it, that really resonated" — not "it made it click for me."
4. **Preference framing + deferential close.** "the part of X I cared about most" / "Looking forward to hopefully hearing from <coordinator> on potential next steps soon" — not "what I'm best at" / "Let me know the next step" (and softer than even "next steps with <coordinator>"). Refinement (3rd touch): a warm forward-looking line ("Looking forward to meeting in person!"), NOT an over-hedged tag ("No rush, whenever is convenient" — the user cut exactly that). Deferential ≠ hedgy. Promoted after 2nd occurrence (two separate founder follow-ups).
5. **Subject = plain-warm, not the clever hook.** "Thanks for today" — never the body's specific synthesized phrase ("the circle you drew"). Earned in the body, performed in the subject. The user's subject voice is functional, not a line he's proud of.

Origin: a founder post-call follow-up (5 user-directed passes). Rules in `memory/lessons.md` Section 2.

### Show fit with a named build; never map the company's thesis onto the user

When a pitch or warm-intro reply needs to say why the user fits:

1. **Show it with a named thing he built, not a claim about how he works.** Name the build (a shipped site, a working system) and what it does. A line like "building with AI hands-on rather than reading about it" tells; the named build shows. When a concrete build carries the point, it overrides the corpus-validated "X rather than Y" construction.
2. **Never construct a clever parallel between the user's experience and the company's own thesis** (e.g. restating their tagline as a description of his past job). The user reads these as "weird / doesn't make sense to me." State the plain, true reason he wants the role, which is often close to the company's own pitch in ordinary words.

Origin: a warm-intro pitch with three the user edits, recurring on three later drafts (4 occurrences, 2026-07-28 to 2026-10-22). Promoted from `memory/lessons.md` Section 2 on 2026-11-22. The same row's third edit (drop the scheduling link and offer times) is now the standard rule: the user ruled on 2026-11-22 that the ask offers 2-3 concrete times, with no calendar link unless the recipient asked for one or offered theirs (voice-reference.md Structure item 4; content-rules H7).

### In-person texture in post-meeting openers

When drafting a post-meeting follow-up (thank-you, momentum note, debrief reply) after the user met the recipient in person, add **in-person texture details** to the opener before the substantive callback. Texture means small concrete details that signal the user actually showed up and noticed: commute energy, office vibe, "seeing HQ in person," "the room," the case being enjoyable, "came away excited." These details are what Claude tends to skip as "too small to mention" — and exactly what makes the opener land as a user-voice thank-you rather than a templated one.

Do **not** stack texture (one or two details, not a list). Do **not** invent texture the user didn't experience. The detail must be sourceable from the user's actual visit — usually you'll have it from the call transcript, the prior context, or the user's inline notes after the call.

Origin: one founder follow-up added an opener with case enjoyment + office + commute + "came away excited"; a second send-time edit added "seeing HQ in person" (2nd occurrence, same shape). Promoted from `memory/lessons.md` Section 2 (Occurrences=2).

---

## CV Formats

> The format to use is determined by the target market from the job posting or `data/profile.md`. Regional formats below cover market-specific conventions. When in doubt, use the International format.

### US Resume Format (default)

For US-based roles and US job boards:
- Professional summary at the top (tailored, concise)
- No photo, no date of birth, no personal details beyond name/contact/LinkedIn
- Experience section with accomplishment-driven bullets (lead with impact metrics)
- Education at the bottom (unless recent graduate)
- Typically 1 page (senior roles may extend to 2)
- No availability or rate in the document - discuss in conversation

### International CV Format 

For international roles, direct applications, or when no regional format matches:
- Professional summary at the top (tailored)
- If the candidate has an anchor project (type: `flagship`), highlight it prominently. Otherwise, lead with the 2-3 most relevant projects for the target role
- Skills grouped thematically, not just listed
- Projects can be reordered by relevance rather than strictly chronological
- Education and certifications can be positioned for maximum impact

#### The user's CV Formatting Preferences
- **No em dashes or en dashes** - use hyphens (`-`) everywhere. In bullet text: ` - ` (with spaces). In date ranges: `2022-2024` (no spaces).
- **Skills separators:** use commas, not dots/bullets. Example: `SQL, Tableau, Looker, R, Excel` not `SQL · Tableau · Looker`
- **Job header format:** Use H3 with pipe-separated parts — `### Company | Title | Location | Date`. The PDF generator renders this as: **Company bold** + date right-aligned (row 1), *title italic* + location italic right (row 2). 3-part format `### Company | Title | Date` omits the location row.
- **Education header format:** Same H3 pipe format — `### School | Degree | Date`. Renders as: **School bold** + date right (row 1), *degree italic* below (row 2).
- **Do not use the old `### Title — Company` H3 format** — it bypasses the transform and renders as a plain bold line with no right-aligned date.

### UK CV Format

For UK-based roles:
- Personal statement / professional summary at the top
- No photo (unless creative industry)
- Experience section with achievement-oriented bullets
- Education section (include A-levels/GCSEs only for junior candidates)
- Typically 2 pages
- "References available on request" is optional and increasingly omitted

### DACH Freelancer Profil

For the DACH freelance market (platforms like freelance.de, GULP, Hays, etc.):
- Header: Name, title, contact, photo placeholder, availability, daily/hourly rate
- Certificates section near the top
- Skills as a table (skill + years)
- Projects listed reverse-chronologically with: period, role title, client/industry, bullet points, technologies
- Education at the bottom
- No professional summary (or very brief)
- Date and location at the bottom ("[City], [date]")

---

## Voice Provenance & Vault Tiers

> Added 2026-04-28 alongside Obsidian vault migration. Refines the original "Agents read, humans write" rule from a binary into a three-tier model that reflects how the user's reflective writing actually gets produced.

Every vault file gets a `voice:` frontmatter field declaring its provenance. This drives which skills can use it as a tone reference vs. a content reference.

| Tier | Meaning | Examples | Test: does it sound like the user? |
|---|---|---|---|
| `voice: self` | the user wrote/dictated every word, no AI editing | Raw Wispr captures, manually-typed outreach drafts, first-draft journal entries, `/remember` captures | Yes (gold standard) |
| `voice: mixed` | the user's voice with **light AI editing** OR recalled content from others | Lightly-Claude-edited reflections, recruiter debriefs in `coaching/progress/`, networking interaction logs, call notes citing what someone else said | Yes (still recognizable) |
| `voice: co-authored` | **Heavy AI articulation.** The user approved the synthesis but didn't write the prose. | `data/professional-identity.md` (from `/extract-identity`), `data/projects/*.md`, `data/goals.md` three-paths framework, `data/profile.md` (from `/import-cv`), Claude-synthesized journal/debrief writeups | No — reads more like Claude |

**The mixed-vs-co-authored line is a judgment call.** The test: would a recruiter who knows the user recognize the voice? Light editing (Claude trimming, fixing typos, tightening) keeps the answer yes — `mixed`. Heavy synthesis (Claude structuring sections, writing the prose, applying Claude's pattern-stamps like "Lesson:" / parallel structure / em dashes) reads as Claude — `co-authored`.

### Hard rule for skills

- **Voice-source skills** (`/voice-export`, `/cold-outreach`, `/follow-up`, `/draft-email`, `/cover-letter`, `/generate-cv`) — filter to `voice: self` only. Never use `co-authored` content as a tone reference. Outputs should sound like the user, not like Claude articulating the user.
- **Content-reference skills** (anything reading vault for facts, decisions, capability evidence — `/research-company`, `/prep-interview`, `/standup`, `/reflect`) — can include `co-authored`. They use the content, not the tone.

### Awareness note (2026-04-28)

Existing reflections in `data/reflections/` have been **lightly Claude-edited**. They've been classified `voice: mixed` rather than `co-authored` — the editing is light enough that the voice still reads as the user's. This is a judgment call.

**Watch for drift in voice-source skill outputs:**
- Em dashes the user wouldn't write
- Parallel-structure rhetorical patterns (e.g., "X is the rule. Y is the exception.")
- Stamped epigrammatic closes ("Lesson:", "Pattern:", "The transferable lesson is...")
- Hedging/precision tells Claude uses ("genuinely," "structurally," "honestly")

If outputs read clean, the existing `voice: mixed` tolerance is fine. If they drift toward Claude voice, retroactively re-tag suspect files as `voice: co-authored` and the filter rule kicks in.

### Why this tier exists

The original "Agents read, humans write" rule prevents agent dossiers from polluting the personal graph. Real reflective writing exists on a continuum — sometimes the user dictates raw thoughts, sometimes Claude synthesizes a session and the user approves the synthesis. The three-tier model preserves the rule's *intent* (skills don't generate Claude-flavored output) while not throwing away genuinely valuable AI-articulated reflections.

### Frontmatter shape

```yaml
---
type: reflection | identity | company | industry | workbook | journal | meeting | note
voice: self | mixed | co-authored
date: YYYY-MM-DD
people: [name1, name2]
project: job-search | personal | other
source: wispr-flow | manual | imported | meeting-debrief
---
```

`source` is optional but useful — Wispr captures, manual writes, and Granola meeting debriefs each have different downstream handling.
