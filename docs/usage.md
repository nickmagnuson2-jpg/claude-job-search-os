Last updated: 2026-11-28

# Usage Guide

Values reach commands only by file: write each value to a file with the Write tool, at a path you choose yourself that uses only letters, digits, `.`, `_`, `-` and `/` and is never made from the value; run `PYTHONIOENCODING=utf-8 python3 tools/outside_text.py value-path` followed by that path, then put the path it prints where a command shows `<file:NAME>`, keeping the surrounding double quotes exactly as written.

The commands below run a job search from research to signed offer. Each one reads your own files (profile, goals, pipeline, contacts, past messages) before it writes, and every message stops for your point and waits for you to send it. For a five-minute tour with the fictional demo profile, start with [A first session](#a-first-session-with-the-demo-profile).

Practical how-to for using the system. For how the system works internally, see [methodology.md](methodology.md). For extending it with plugins and custom formats, see [customization.md](customization.md).

## Table of Contents

- [A first session with the demo profile](#a-first-session-with-the-demo-profile)
- [First-Time Setup](#first-time-setup)
- [Daily Operations](#daily-operations)
- [Job Search Operations](#job-search-operations)
- [Research & Analysis](#research--analysis)
- [Application Materials](#application-materials)
- [Outreach & Networking](#outreach--networking)
- [Interview Coaching](#interview-coaching)
- [Voice Simulation](#voice-simulation)
- [Interview Preparation](#interview-preparation)
- [Skills Reference](#skills-reference)
- [PDF Tools](#pdf-tools)
- [System Hygiene](#system-hygiene)

---

## A first session with the demo profile

The demo is a fictional person, Priya Anand (`examples/data/profile.md`), a product manager in San Francisco moving into enterprise sales.

```bash
mkdir -p data output
cp -r examples/data/. data/
cp -r examples/output/. output/
PYTHONIOENCODING=utf-8 python3 tools/facts.py owner     # the CV header now reads Priya's name and city
```

1. `/research-company "Acme Corp"` writes `output/acme-corp/acme-corp.md`, a sourced dossier.
2. `/generate-cv "<paste a job ad>"` builds `output/acme-corp/MMDDYY-anand.pdf` from Priya's project files. The header and file name come from her profile, not from the code.
3. `/cold-outreach "Jamie Torres" "Acme Corp"` writes an Outreach Brief and **stops**. You type the one point the message must make; only then is a draft written, each sentence labelled by source (your words, your past email, cited research, or generated). A generated sentence about who you are stops the draft.
4. Nothing is sent. You read the draft, change what you want, and press Send yourself.

When you are done, delete the demo files from `data/` and `output/` and import your own (below).

---

## First-Time Setup

### Step 1: Import your CV

```
/import-cv path/to/your-cv.pdf
```

Extracts structured data into `data/` files (projects, skills, certifications, education, profile). Run it multiple times to merge data from different CVs. It is additive, not destructive.

### Step 2: Discover your professional identity

```
/extract-identity
```

A guided coaching conversation (6-8 themes, 2-3 exchanges each, roughly 20-30 minutes estimated from that count; you can stop and resume) that produces `data/professional-identity.md`: your strengths, growth edges, values, and narrative patterns. This informs how CVs get written, how coaching sessions evaluate your answers, and how `/setup-goals` derives your search criteria. Do this before generating any CV.

### Step 3: Set up your search goals

```
/setup-goals
```

Reads your professional identity, derives what it can (industries, non-negotiables, priority stack), then asks only the fields it can't infer: compensation, company stage, geography, current phase, and search thesis. Writes `data/goals.md`.

If you skip this step, generative skills will stop and ask you to run it before proceeding. The guard exists because CV generation, research, and outreach all depend on knowing what you're targeting.

### Step 4: Set where you will work

```bash
cp examples/data/location.yaml data/location.yaml
```

Edit the copy: `home.terms` are the places that count as home (a job listing naming one of them anywhere passes), `nearby` the commute towns that are flagged, `region` the wider area. `/scan-jobs`, the nightly career scan and `/discover-companies` read it. Without the file every location passes and the scan prints "no location filter set".

### Step 5: Build your voice reference

```
/setup-voice
```

Builds `framework/voice-reference.md` (gitignored) from 20-40 of your own sent emails: measured rules (sentence length, punctuation, greetings and sign-offs you actually use) and verbatim exemplars by email type. The drafting skills adapt the closest exemplar to each new recipient. It holds 3 of your emails out and checks that the measured rules fit them (`tools/setup_voice.py check`). With fewer than 20 emails it adds 5 dictated answers (`examples/data/voice-prompts.md`).

You choose where the emails come from: pasted into a text file (no setup); Gmail through `tools/gmail_fetch.py` (one-time OAuth setup); or the Gmail connector in Claude, at a level you set in `data/email-sources.yaml` (`gmail_connector_access`, off by default; template `examples/data/email-sources.yaml`). `sent-search` allows only a search restricted to sent mail; it returns the threads holding a message you sent, with subject, snippet, sender and recipients for up to 5 messages each (received replies in those threads included), and no full bodies, so you paste the emails you pick. `read-threads` also allows reading whole threads, so you paste nothing, but any thread in your mailbox becomes readable. At both levels `tools/check_gmail_read_mcp.py` keeps single messages, the label list and every other search blocked. Full steps: [onboarding.md](onboarding.md).

### Step 6: Review and fill in your project files

Many project files generated by `/import-cv` will have TODO sections, areas where the import couldn't extract detail from your CV text. Open each file in `data/projects/` and fill in the gaps. The more complete the project data, the better everything downstream performs.

### Want to try it first?

Copy the example data to explore features with a fictional profile before importing your own:

```bash
mkdir -p data output
cp -r examples/data/. data/
cp -r examples/output/. output/
```

---

## Daily Operations

### Morning briefing

```
/standup
```

Reads your goals, pipeline, todos, outreach log, and networking contacts in parallel, then outputs:
- Pipeline health snapshot (stages, staleness alerts)
- Today's top 3 actions, with any interview/screen scheduled within 3 days (parsed from the pipeline Next-Action column, which the to-do ranker can't see) pinned to the top, then cross-references to relevant contacts and companies
- Outreach awaiting a response, oldest first, with days since sent and channel (cross-references networking.md to detect replies not yet reflected in outreach-log.md; threads tied to a closed/rejected/withdrawn pipeline company, or thank-you / graceful-close messages, are suppressed from the "awaiting response" list)
- Headline outcome metric: conversations and interviews had over 7/30/90 days, shown beside outreach sent. When the 7-day count is 0 or 1, Today's Top 3 is shaped toward creating conversations
- New roles from the nightly career scan, each with a ready `/apply <url>` (shown only when there are new ones)
- A one-line queue-depth summary and an automation-health warning when a background job is broken
- Networking follow-ups due or overdue (inferred from Interaction Log `**Follow-up:**` lines, not the Contacts table)
- One suggested priority action

Run this first thing each day instead of manually checking multiple files.

If you subscribe to a daily newsletter and route it to `data/source-emails/daily-stoic/`, it also surfaces a daily reflection prompt distilled from the latest issue (logged to `data/reflections/_stoic-prompts.md`). The prompt sparks your own reflection; answering it in your voice creates a normal dated reflection.

### To-do list

```
/todo                  # View active list with priority and due-date flags
/todo add <task> [priority] [due]   # Add a new item (priority High/Med/Low; due YYYY-MM-DD)
/todo done <item>      # Mark complete
# Mark withdrawn (fell away, not a completion)
PYTHONIOENCODING=utf-8 python3 tools/todo_write.py withdraw "$(cat -- <file:fragment>)"
/todo clear            # Archive all completed items
```

Tasks cross-reference pipeline entries and contacts, so you can see that several open items are all related to the same company.

### Personal to-dos

```
/personal-todo                          # View active personal to-dos
/personal-todo add "Renew license" High 2026-06-30
/personal-todo done "Renew license"
```

Sibling to `/todo`: same schema, different scope. Writes to a separate personal Obsidian vault (the path shown is the author's; point it at your own personal vault, or skip `/personal-todo` entirely and keep everything in `/todo`). No pipeline sync, no daily log, no cross-references. Use for admin, household, family, finances, errands. `/wispr` and `/remember` route personal action items here automatically.

### End-of-day close-out

```
/checkout
```

Bookend to `/standup`. Runs `todo_daily_metrics.py` to build today's progress snapshot (completed count, streak, velocity, overdue trend), writes it to the top of `data/job-todos-daily-log.md`, and surfaces tomorrow's top 3 priorities, pinning any interview/screen scheduled within 3 days (from the pipeline Next-Action column) ahead of regular to-dos, then cross-referenced against the week's Top 5 that Monday's `/standup` wrote.

It also runs a Granola debrief cascade (Step 4d): surfaces calls from the day that haven't been debriefed yet and proposes them, propose-only, it never auto-debriefs. It proposes any milestone-level accomplishment candidates from the day's real artifacts for you to confirm into `data/accomplishments.md` (a strict bar: most days produce none, and nothing is ever auto-logged), and runs a state audit that surfaces stuck tasks, long-overdue to-dos and stalled pipeline rows for your decision without closing any of them, and ends with a silent-failure probe: an open question asking whether anything happened today that the system never captured. As its closing action it pushes an automatic private-data backup to a private remote (non-blocking: a backup failure never aborts checkout, and the public repo is never touched).

### Weekly priorities

There is no separate weekly skill. On Mondays, `/standup` drafts the week's Top 5 priorities and prepends them to `data/weekly-review-log.md`, which `/checkout` reads to mark tomorrow's Top 3. (`/weekly-review` was deleted 2026-10-29: it was never run.)

### Autonomous execution

```
/act
```

Reviews your active to-do list, classifies items as Bucket A (executable: careers page checks, article reads, company research) or Bucket B (manual: phone calls, in-person tasks), previews the action plan, then executes Bucket A items in parallel on your confirmation. At the preview you can type `run`, `run fast` (skip company research), `run 1 2 5`, `skip 3`, or `cancel`. It also processes the `inbox/` raw capture zone: items that came from Gmail are held for a second per-item approval, and inbox files detected as stale are deleted on `run` without per-item approval. (Two distinct places share the name: `inbox/` is the top-level directory where automated capture lands (fetched emails, nudges) for `/act` to triage; `data/inbox.md` is the single file where `/remember` routes your mid-session notes.) The 15-minute `gmail-fetch` job fires a single batched desktop notification when new job emails land (sender summary plus count), prompting you to run `/act` to triage them from `inbox/`.

---

## Job Search Operations

### Pipeline tracking

```
/pipe                              # View full pipeline with staleness alerts
/pipe add <company> <role> [url]   # Add a new entry
/pipe update <company> <stage>     # Advance to a non-terminal stage
/pipe remove <company>             # Close a row: archived as Withdrawn, Rejected, or Accepted (update to a terminal stage is blocked)
```

Stages: Researching → Applied → Phone Screen → Interview → Offer → Accepted / Rejected / Withdrawn

Entries with no update in >7 days are flagged automatically. The pipeline CV Used field updates automatically when `/generate-cv` runs for a company.

### Scan company career pages

```
/scan-companies            # Scan all active targets, queue new matches for /standup
/scan-companies --dry-run  # Preview scores without writing the queue
```

Fetches open roles from every company listed in `data/scan-targets.yaml`, scores each role against your profile and goals on four dimensions, deduplicates against the pipeline, and writes new matches to the role queue that `/standup` reads. A role is marked new only the first time it is seen, and one matching a closed pipeline row is tagged with that row's stage. ATS types supported: Greenhouse, Lever, Ashby, and a Playwright generic fallback for all others.

To configure targets, edit `data/scan-targets.yaml`:

```yaml
- name: Northwind
  ats: ashby
  slug: northwind
  active: true
  role_filters:
    - "operations"
    - "strategy"
```

To find a company's ATS slug: visit their careers page and check the URL. If it redirects to `boards.greenhouse.io/`, `jobs.lever.co/`, or `jobs.ashbyhq.com/`, the slug is the path segment after the domain. Use `ats: generic` with `careers_url:` for anything else.

A daily launchd schedule (`career-scan`) runs this automatically, so new matches reach the role queue that `/standup` shows without manual invocation. Run `/scan-companies` manually to trigger on demand or debug results.

For roles scoring 7+, the skill suggests: `/research-company`, `/generate-cv`, or `/pipe add`.

---

## Research & Analysis

### Industry research

```
/research-industry "logistics software"
/research-industry "climate fintech" "focus on Series A-B companies"
```

Six parallel agents: five cover market overview and structure, key players, talent demand, trends and regulation, and entry strategy using Exa retrieval, and a sixth runs an independent web-search cross-check. Produces a dossier at `output/<slug>/<slug>.md`. Run this first when entering a new sector. It produces a ranked target company list you can then deep-dive with `/research-company`.

### Company research

```
/research-company "Bluefin Health"
/research-company "Clearpath" "https://clearpath.example.com" "CoS role, coffee chat next week"
```

Six parallel agents: five cover overview, funding, people/culture, news/strategy, and competitive landscape using Exa retrieval, and a sixth re-covers the same ground with plain web search as an independent cross-check. Output includes conversation starters calibrated to your context (coffee chat, interview, networking) and a ranked similar-companies shortlist.

**Research handoff chain:** `/research-industry` → `/research-company` → `/cold-outreach` or `/follow-up`. Each skill suggests the next step explicitly at the end of its output.

### Scan job boards

```
/scan-jobs linkedin.com chief of staff series b
/scan-jobs ashby.io operations B2B SaaS
```

Scans a job portal for matching roles and outputs a ranked table. Claude only fetches the listings and copies each one into a fixed format; `tools/scan_jobs.py` does the rest, using the same scorer and location rule as the nightly career scan, so the same listings always get the same verdict. Previously evaluated ads are skipped via a cache at `.claude/skills/scan-jobs/cache.md`. Boards hosted on Greenhouse, Lever, or Ashby are read through their public APIs. Roles the script shortlists (score 7+ of 10) that are not already in the pipeline are offered for a confirmed add.

### Discover new target companies

```
/discover-companies                 # default preset (lane-a)
/discover-companies lane-b          # a named preset
/discover-companies --query "vertical SaaS for the trades"
```

Uses the Exa Agent API to find companies you are not yet tracking, scores each against your thesis (geography as a hard gate, then configurable stage / sector / keyword weights with lane keywords from your goals), deduplicates against the pipeline and existing targets, and proposes the survivors to `data/inbox.md` for review. Feeds `/scan-companies`: discovery finds the company, the career-page scan finds the role. Engine: `tools/agent_discover.py` (the earlier Websets path was retired). Config in `data/discover-presets.yaml`.

### Analyze an external artifact

```
/analyze https://arxiv.org/abs/2506.12345
/analyze https://github.com/owner/repo "is this worth adopting for /research-company?"
/analyze https://www.youtube.com/watch?v=VIDEO_ID "does this change how I should run outreach?"
```

Takes a URL (research paper, GitHub repo, article, or YouTube video) and answers one question: does this help your systems or your wisdom? It is a critical teardown plus an honest mapping to your actual architecture and goals, not a summary. It triages relevance cheaply first (and bails with a stated reason on a dud), then extracts thesis/method/evidence (paper), what-it-does/architecture/maturity (repo), or the transcript (YouTube video, pulled automatically via `tools/fetch_transcript.py`), and runs an applicability pass with a mandatory "where it does NOT fit" section so it never just cheerleads. Numbers are quoted verbatim or marked "not stated," and every applicability claim is confidence-tagged. Saves to `output/analysis/MMDDYY-<slug>.md` plus a chat summary; any build or capture it suggests is proposed, never auto-written.

### Learn a topic deeply

```
/learn "retrieval-augmented generation"
/learn "PLG metrics for vertical SaaS"
```

Turns a topic into a deep briefing you can trust and cite. Fans out parallel live-web research, synthesizes a BLUF-and-bullets learning document with a comprehension and interview quiz, then runs an adversarial validation pass that independently tries to refute each central claim against live sources, auto-corrects anything wrong or overstated, and attaches real source URLs. Sibling to `/analyze` (evaluates one artifact you were handed) and `/deep-research` (answers one question; an optional global skill, not in this repo). `/learn` is for understanding a whole subject well enough to interview or speak on it. Validation is always on. Saves the briefing (with quiz) to `output/MMDDYY-<topic-slug>-briefing.md`, a validation report to `output/MMDDYY-<topic-slug>-validation.md`, and a PDF of the briefing. Default depth is about 6,000-8,000 words; `--focused` and `--comprehensive` change it. A run is token-heavy.

---

## Application Materials

### Generate a tailored CV

```
/generate-cv https://jobs.lever.co/company/role-id
```

Or paste a job description directly:

```
/generate-cv "Full job description text..." "optional context"

```

Runs an 11-step workflow: matches your experience to the role, selects the most relevant projects, tailors the summary, keeps experience in strict reverse-chronological order, and picks the market format. Saves the CV under `output/<company-slug>/` with the stem `MMDDYY-<lastname>` (`.pdf`, `.yaml`, `.content.yaml`, `.md`), then runs `/review-cv-deep` on it automatically (skip with `--no-deep-review`), plus a companion cheat sheet at `output/<company-slug>/MMDDYY-[role-slug]-cheatsheet.md`.

The cheat sheet maps coached answers to each must-have requirement. Keep it open during recruiter calls.

### Research-first application campaign

```
/apply https://jobs.lever.co/company/role-id
/apply https://jobs.lever.co/company/role-id "context notes" --cover-letter
```

Runs a full campaign for one role, in this order: company dossier (delegated to `/research-company`), identification of the hiring manager and a contact route, an Outreach Brief and message (delegated to `/cold-outreach`, which stops for you to state the spine), then a tailored CV and cheat sheet (delegated to `/generate-cv`, seeded with the research and the outreach positioning). It then asks whether you actually submitted before writing the pipeline stage. A cover letter is generated only with `--cover-letter`. Other flags: `--no-deep-review` (skip the CV deep review) and `--skip-research` (reuse a dossier under 14 days old). Use `/generate-cv` alone when you want only the CV.

### Generate a cover letter

```
/cover-letter https://jobs.lever.co/company/role-id
/cover-letter "Chief of Staff, Bluefin Health... [pasted job description]" "emphasize operations experience"
```

**Problem-Solution format**: leads with the company's challenge, not your background: Hook (their problem) → Proof (you've solved it) → Bridge (how it maps to what they need now) → Close (specific ask). 250–350 words. Before the quality gates it runs the Substance-Provenance Audit and stops to ask you for the spine if a self-positioning or bridge sentence is model-generated. Saves to `output/<company-slug>/MMDDYY-cover-letter.md` and renders `MMDDYY-cover-letter.pdf` beside it.

### Review a CV

```
/review-cv verdant-foods/022526-<lastname>.md
/review-cv verdant-foods/022526-<lastname>.md https://jobs.lever.co/company/role
```

Fast quality-gate check: keyword coverage, claim integrity, formatting, no self-sabotage language.

```
/review-cv-deep verdant-foods/022526-<lastname>.md https://jobs.lever.co/company/role
```

Six parallel reviewers (recruiter, hiring manager, competitor analyst, skeptic, copy editor, source data auditor) each assess the CV from their perspective. Produces severity-rated issues, specific rewrites, and the Top 10 Probing Interview Questions this CV would trigger, useful input for voice simulation. Each finding is verified against the CV before it enters the report, and rejected findings are kept in a Findings Ledger. The report is saved beside the CV as `<cv-filename>-DEEP-REVIEW.md`. `/generate-cv` runs this review automatically.

---

## Outreach & Networking

### Cold outreach

```
/cold-outreach "Jordan Kim" "Verdant Foods" "Chief of Staff" email "MBA alum connection"
```

Runs a cited research pass, selects a framework (Persona-Based, 3Ps, PAS, BAB, or AIDA), and produces an Outreach Brief, then stops until you state the spine (organizing claim, hook, proofs, ask). It drafts from your spine within channel limits (a cold first-contact email at your own cold band, measured from your sent mail in `framework/voice-reference.md` / <300 chars LinkedIn connect) and runs a four-question gate (Why you? Why now? Why me? Why this class of role?) that must quote the draft. After you approve, it logs to `data/networking.md` and `data/outreach-log.md`, creates a follow-up to-do, and archives to `output/<slug>/MMDDYY-cold-outreach-[contact-slug].md`.

### Follow-up

```
/follow-up "Jordan Kim"
```

Checks the message history with this contact, determines sequence position (1st through 5th+), drafts a tone-matched follow-up that adds new value. Without an argument, shows the Stale Contact Dashboard: all contacts with pending follow-ups ordered by urgency. After a real interview or call, it also auto-detects that contact's recent Granola transcript and sources the specific callback from what was actually said (the resonant moment, a named next step, a concern you can now answer); the transcript is a content source only, so your email voice still comes from your sent-message corpus, never the spoken transcript.

### General email drafts

```
/draft-email "Jamie Torres" "thank you for coffee chat"
/draft-email "Jordan Kim" "update on my job search"
```

Auto-detects message type and matches tone to prior messages with the same recipient.

### Substance-Provenance Audit

Every outgoing draft (`/draft-email`, `/follow-up`, `/cold-outreach`) runs a Substance-Provenance Audit (Step 6b in `/follow-up` and `/cold-outreach`, Step 5b in `/draft-email`; `/cover-letter` runs it too) before presenting the draft. Each substantive sentence is labeled:

| Label | Meaning |
|---|---|
| **N** | User-dictated: verbatim from this session's voice/text input |
| **C** | User's prior writing: drawn from prior sent messages, reflections, or `voice-reference.md` |
| **I** | Claude-inferred: synthesized from cited research (dossier, company notes, public source) |
| **G** | Claude-generated: no user source, pure model output |

**G in critical slots halts drafting.** The skill stops and asks for the spine before proceeding. Slots that disallow G:

| Slot | G allowed? |
|---|---|
| Self-positioning (who the user is, what they bring, what they want) | No |
| Bridge sentence (linking the recipient's situation to the user's offer) | No |
| Story / anecdote | No |
| Opener referencing recipient's work / product / strategy | No |
| Logistics / scheduling / pleasantries | Yes |
| Sign-off | Yes |

This is a structural guard, not a style check. It is a step inside the drafting skills, so it runs only when a draft goes through one of them.

### Contact tracking

```
/networking add "Jamie Torres" "Bluefin Health" "Chief of Staff"
/networking log "Jamie Torres" "coffee chat 2026-02-20, discussed CoS role"
/networking                       # all contacts, stale ones flagged
```

Logs interactions (calls, emails, coffee, events, LinkedIn), flags contacts with no activity in 14+ days, and auto-generates follow-up to-dos. Every logged interaction states who reached whom (in, out, both or none); the networking skill asks when it is not clear. Logging one where the contact reached you (in, or both) updates `data/outreach-log.md` status from "Sent" to "Replied". The note's wording is never read for this. Adding a contact blocks on a fuzzy name match to someone already in the roster (a spelling variant of the same person), reporting the likely duplicate; re-run with `--force` once you've confirmed they're distinct.

```
/networking promote "Jamie Torres"
```

Promotes a contact to a per-person relationship dossier at `data/people/<slug>.md` (via `tools/person_write.py`) for deeper, longitudinal relationship tracking. The default `/networking` view now shows dossier indicators next to contacts that already have one, and offers a promote suggestion for active contacts that don't.

---

## Interview Coaching

Provide a job description and ask for a session. Use a real job ad URL, paste a description, or ask Claude to invent a fictional role.

### Session types

**Recruiter screening**: survive the 15–20 minute filter:
```
I want to practice a recruiter screening for this role: https://jobs.lever.co/company/role
```

**Hiring manager mock**: practice depth and differentiation:
```
Start a mock interview for a Chief of Staff at a Series B B2B SaaS company. Come up with a realistic role profile.
```

**Full simulation**: uninterrupted conversation, coaching comes after:
```
Run a full simulation for a Head of Operations screening at a growth-stage startup. Invent a realistic job profile.
```

Each session type offers **normal** and **tough** difficulty. Tough mode targets your weak points, follows up on gaps, and includes compensation pushback.

### IC and OOC prefixes

Sessions alternate between **in-character (IC)** exchanges with the interviewer and **out-of-character (OOC)** coaching discussion. Use prefixes to make it clear:

- **`ic:`**: said to the interviewer. They hear it and react.
- **`ooc:`**: said to the coach. The interviewer does not hear this.

```
ic: I've spent the last several years at the intersection of strategy and operations...
```

```
ooc: I'm not sure whether to mention the consulting work here, since it was short-term.
```

Without a prefix, Claude infers from context. But explicit prefixes help when a message mixes an answer with a coaching question.

**Session conventions:**
- Say **"go on"** to resume the interview after coaching feedback
- Say **`ooc: please wrap up`** to end early and move to the debrief
- OOC is a safe space: admitting gaps or doubts to the coach is intelligence, not a performance failure

---

## Voice Simulation

Three-step workflow for spoken practice.

### Step 1: Generate a voice prompt

```
/voice-export output/verdant-foods/022526-chief-of-staff.md https://jobs.lever.co/company/role
```

Produces a self-contained interview simulation prompt: persona, question pool, call flow, and all needed context included. The persona is set on four axes (temperature, the actual next interviewer where known, round type, and a scenario-hold clause), and you choose a full sim or a 10–12 minute focused rep that is guaranteed to reach its must-hit beats. Copy it into a voice-capable AI app (Claude mobile app or similar).

### Step 2: Practise by speaking

No typing, no coaching. A full simulation or a 10–12 minute focused rep. As close to the real thing as possible.

### Step 3: Debrief the transcript

```
/debrief "Verdant Foods hiring-manager call, 2026-02-25"
```

The debrief works from the call transcript, which must be saved to `data/voice-corpus/granola/` first (the optional global `/granola-pull` skill, not in this repo, does this; `/debrief` blocks otherwise, unless `DEBRIEF_NO_RAW=1`). It:
- Asks you to score the call cold on five dimensions (Format Resilience, Delivery Crispness, STAR Quality, Applied Listening, Authenticity) before Claude says anything
- Claude then scores independently with quoted evidence; any dimension where the two scores differ by 1+ point is reconciled, and your adjudicated score is final
- Flags every triggered anti-pattern and updates the counts
- Screens the call against the non-negotiables in `data/goals.md`
- Appends a row to each active hypothesis's test log in `coaching/hypotheses.md`
- Writes the per-call file to `coaching/progress/` and updates `coaching/progress/_summary.md`
- For a networking call (nobody evaluating you), it skips the rubric: you rate only how you told your story, and Claude extracts new information, commitments on both sides, the next step, and creates the to-do for anything you owe
- Advances the `data/job-pipeline.md` stage for the company (real interviews only, Step 9b), so a debriefed round is not re-surfaced by `/standup` as "prep needed"
- For a real interview, offers to hand off to `/follow-up` (Step 12), which reuses this transcript to ground the thank-you content, completing the chain `/granola-pull → /debrief → /follow-up` (`/granola-pull` is an optional global Granola-integration skill, not in this repo, that pulls a meeting transcript; it needs the Granola app + MCP. Without it, save the transcript with `tools/granola_save.py` first; `/debrief` blocks until the raw transcript is on disk, unless `DEBRIEF_NO_RAW=1` is set for a notes-only debrief.)

---

## Interview Preparation

### One-command prep package

```
/prep-interview "Verdant Foods" "Chief of Staff"
/prep-interview "Bluefin Health" "CoS" "coffee chat with Jamie Torres, MBA alum"
```

Three parallel agents produce a single prep document:

1. **Question mapping**: 10–12 likely questions mapped to your coached answers. Gaps flagged explicitly.
2. **Company context digest**: mission, key challenge, culture signals, recent news, conversation starters.
3. **Tactics & logistics**: opening/closing strategy, 5–7 questions to ask the interviewer, logistics checklist.

Saved to `output/<company-slug>/MMDDYY-prep.md`. A debrief to-do is created automatically. On a confirmed, dated round, it also advances the `data/job-pipeline.md` stage (via `pipe_write.py`) so the prepped round isn't later re-surfaced as "prep needed."

---

## Skills Reference

Full list of the skills in `.claude/skills/`:

| Skill | Arguments | What it does |
|---|---|---|
| `/import-cv` | `<path>` or pasted text | Extract and merge CV data into `data/` files. Additive, safe to run repeatedly. |
| `/extract-identity` | *(none, interactive)* | Guided conversation → `data/professional-identity.md` |
| `/setup-goals` | *(none, interactive)* | Identity-aware goals setup → `data/goals.md` |
| `/setup-voice` | *(none, interactive)* | Builds the voice corpus drafts are written from, out of your own sent email. Steps: `docs/onboarding.md` |
| `/generate-cv` | `<job-url-or-jd> [context]` | 11-step tailored CV (PDF + YAML + Markdown) + cheat sheet in `output/<slug>/`; runs `/review-cv-deep` afterwards unless `--no-deep-review` is in the context |
| `/apply` | `<job-url-or-jd> [context] [--cover-letter] [--no-deep-review] [--skip-research]` | Research-first application campaign: dossier → hiring-manager contact → cold-outreach brief → seeded CV + cheat sheet → confirmed pipeline update. Cover letter only with `--cover-letter` |
| `/cover-letter` | `<job-url-or-jd> [context]` | Problem-Solution cover letter saved to `output/<slug>/` as Markdown + PDF |
| `/review-cv` | `<cv-path> [job-ad-url-or-file]` | Fast quality gate: keywords, claims, format |
| `/review-cv-deep` | `<cv-path> <job-ad-url-or-file>` | 6-perspective deep review + Top 10 probing questions |
| `/scan-jobs` | `<portal> [search terms]` | Scan a job portal, score fit, deduplicate |
| `/scan-contacts` | `"Company Name" [count]` | Exa-based contact finder (no LinkedIn login): drops anyone without quotable evidence of current employment, then ranks by role proximity, warm tie, reachability, and personalization surface; offers to add picks to `data/networking.md` |
| `/pipe` | `[add/update/remove + args]` | Application pipeline with staleness alerts; `remove` closes a row |
| `/todo` | `[add/done/clear + args]` | Task manager with pipeline/contact cross-references and a confirm-first pipeline sync |
| `/personal-todo` | `[add/done/clear + args]` | Personal life to-do list (household, admin, errands), sibling of `/todo`, vault-scoped |
| `/scan-companies` | `[--dry-run]` | Scan configured career pages, score vs. profile, queue new matches for `/standup` |
| `/discover-companies` | `[preset-name \| --query "..."]` | Exa Agent API discovery of new target companies (or people), scored vs. thesis, proposed to `data/inbox.md` |
| `/analyze` | `<url> [focus]` | Teardown of a paper/repo/article/video vs. your systems and wisdom -> `output/analysis/MMDDYY-<slug>.md` |
| `/learn` | `<topic> [--focused\|--comprehensive] [--repos <paths>] [--no-quiz] [--no-pdf] [--neutral] [--audience "..."]` | Validated deep briefing: parallel research, BLUF synthesis, comprehension and interview quiz, adversarial claim-check that auto-fixes and cites → `output/MMDDYY-<topic-slug>-briefing.md` (+ PDF) and `-validation.md` |
| `/standup` | *(none)* | Morning briefing: conversations-had metric, pipeline, new scanned roles, top 3 (scheduled interviews pinned), outreach, follow-ups, suggested priority |
| `/check` | `[YYYY-MM-DD]` | Read-only midday counts from `tools/day_check.py`: today's sends, replies logged, calls, applications, pipeline moves and to-dos closed, plus the week so far against the weekly targets |
| `/checkout` | *(none)* | End-of-day close-out: daily log, scheduled-event pins, accomplishments capture, tomorrow's top 3, velocity snapshot, auto private-backup |
| `/trim-context-file` | `<path>` (default `CLAUDE.md`) | Shrink an always-loaded context file by relocating reference-shaped sections to on-demand docs, leaving a router pointer. Measures first, proposes KEEP/MOVE per section, never deletes, never acts without approval. Runs `tools/trim_context_gate.sh` as a mandatory Step 0. |
| `/act` | *(none)* | Autonomous execution of Bucket A to-dos, processes inbox/ |
| `/analyze-stream` | `<url or "day N of <event>"> [stream_type] [focus]` | Analyze a long recording (45+ min livestream, conference session, podcast, workshop): local Whisper transcription, anomaly review, per-chunk evidence extraction, synthesis against goals, adversarial verification pass → `output/analysis/MMDDYY-<slug>.md` and `-verify.md` |
| `/verify` | *(no declared argument: state what to verify, the changed paths, your numbered claims and known errors; for guard infrastructure also `--bar`, required)* | Second-model review. Default mode runs `tools/codex_verify.py` against a plan, handoff, build log or large code change; `--mode diverge` gives an independent answer from the goal alone; a finished document for a named reader goes through `tools/reader_review.py` (Codex, Fable and Grok on accuracy, usefulness, confidentiality). Results land in the ledger read by the pre-push gate and `/standup` |
| `/critique-plan` | `<path-to-plan-file>` | Six-agent critique of a plan file (five critique lenses plus an independent plan written without seeing the original steps), then an inline hybrid plan. Writes no file |
| `/research-industry` | `"industry name" [context]` | Parallel-agent industry dossier → `output/<slug>/<slug>.md` |
| `/research-company` | `"Company Name" [url] [context]` | Parallel-agent company dossier → `output/<slug>/<slug>.md` |
| `/cold-outreach` | `"Name" "Company" [role] [channel:email\|linkedin\|inmail] [context]` | Outreach Brief → stops for your spine → first-contact draft, quality-gated, logged on approval |
| `/outreach-batch` | `"Company" [count] [draft:N]` | Batch cold outreach for one company: finds + ranks contacts, writes an Outreach Brief for each of the top N, stops for your spine, then drafts from it; everything lands in one review queue in `output/outreach-queue/`. Never auto-sends. |
| `/follow-up` | `["Name"] [channel:email\|linkedin\|inmail] [context]` | Sequence-aware follow-up, tone-matched; no arg = stale contact dashboard |
| `/draft-email` | `"Recipient" "purpose" [context]` | General email drafting: thank-you, status update, intro request, expression of interest |
| `/networking` | *(none)* or `add/log/remove/promote "Name" [args]` | Contact tracker with interaction logs, stale-contact alerts, and per-person dossiers via `promote` |
| `/prep-interview` | `"Company" [role] [context]` | 3-agent prep package → `output/<slug>/MMDDYY-prep.md` + `.pdf` (rendered only after `tools/check_prep_doc.py` passes) |
| `/voice-export` | `<cv-path> <job-ad-url>` | Self-contained voice simulation prompt for the Claude App |
| `/debrief` | `<call context>` (company or person, date) | Interview or drill debrief: you score five dimensions first, Claude annotates, disagreements of 1+ point are reconciled → per-call file in `coaching/progress/`, `_summary.md`, `hypotheses.md`, `anti-pattern-tracker.md` |
| `/remember` | `<note>` | Route a mid-session note to the right data file (decisions and accomplishments route to their chronological logs) |
| `/audit-pii` | *(none)* | Pre-commit public-repo PII gate: deterministic denylist scan + anti-anchored semantic subagent pass over changed public files |
| `/wispr` | `[30m\|2h\|24h\|all\|peek]` | Pull Wispr Flow voice dictations since the last pull (or a given window) into the session; route to reflections, inbox, or the active workflow. `peek` previews without writing |

**Note on CV paths:** `/review-cv` and `/review-cv-deep` accept paths relative to `output/` (e.g., `verdant-foods/022526-chief-of-staff.md`). All other skills that take a CV path expect the full relative path from the repo root (e.g., `output/verdant-foods/022526-chief-of-staff.md`).

---

## PDF Tools

### CV PDFs: RenderCV pipeline

`/generate-cv` and `/apply` run this three-step pipeline automatically:

```
data/projects/*.md
       ↓  tools/projects_to_yaml.py
experience YAML stubs
       ↓  tools/cv_merge_theme.py  +  framework/cv-themes/tuck-mbb.yaml
render-ready standalone CV YAML
       ↓  ~/.local/bin/rendercv render
PDF + Markdown output
```

**Manual re-render after edits:**

```bash
# Step 1: convert project files to YAML stubs (if you edited data/projects/)
PYTHONIOENCODING=utf-8 python3 tools/projects_to_yaml.py

# Step 2: compose content + theme into render-ready YAML
PYTHONIOENCODING=utf-8 python3 tools/cv_merge_theme.py --content output/"$(cat -- <file:company_slug>)"/MMDDYY-"$(cat -- <file:lastname>)".content.yaml --theme framework/cv-themes/tuck-mbb.yaml --out output/"$(cat -- <file:company_slug>)"/MMDDYY-"$(cat -- <file:lastname>)".yaml

# Step 3: render to PDF
~/.local/bin/rendercv render output/<company-slug>/MMDDYY-<lastname>.yaml \
  --pdf-path MMDDYY-<lastname>.pdf \
  --markdown-path MMDDYY-<lastname>.md \
  --dont-generate-html --dont-generate-png
```

Reference YAML: `examples/output/sample-cv-priya-anand.yaml`. Theme: `framework/cv-themes/tuck-mbb.yaml`. Source of truth for experience entries: `data/projects/*.md`.

**Extract text from PDFs in `files/`:**

```bash
python3 tools/convert_pdfs.py
# Processes all PDFs in files/, outputs text files for /import-cv
```

**Setup** (one time; `pyyaml` is required by the CV pipeline, the PDF packages are optional):

```bash
pip install -r requirements.txt
```

---

## System Hygiene

### Verification hook stack

Hooks in `.claude/settings.json` enforce rules on every relevant tool call, with no manual invocation. The complete list, with what each hook blocks or warns on and when it runs, is in [hooks.md](hooks.md).

Override flags (for rare legitimate bypasses): `DRAFT_OVERRIDE=1`, `PROJECTS_OVERRIDE=1`, `CONFAB_OVERRIDE=1`, `PARTNER_CRITIQUE_OVERRIDE=1`, `EMAIL_VIA_SKILL_OVERRIDE=1`, `REPLACE_ALL_OVERRIDE=1`.

### Public-repo PII safety

This repo is public, so real contacts and pipeline-target companies must never reach a public artifact (any file git does not ignore; the directory list is a fast path, not the definition). Two layers enforce it:

1. **`check_public_pii.py`**: an always-on PreToolUse hook that blocks a known real name or company (from the gitignored denylist) the moment it is written to a public file.
2. **`/audit-pii`**: run before committing or pushing any public-file change. It regenerates the denylist, runs the deterministic scan over changed public files, then dispatches an anti-anchored subagent for a semantic pass that catches new real names the denylist hasn't learned yet.

### Friction log

The friction log is an append-only ledger of small recurring errors that waste turns (wrong flags, mismatched file paths, template snags). Captured automatically; no manual logging required.

**How it works (three-hook chain):**
- `check_script_error_logged.py` (PostToolUse on Bash) fires after a `tools/*.py` call that returns a JSON error (Branch A) or any `python3` invocation that crashes with a traceback, including inline heredocs and skill helpers outside `tools/` (Branch B), and auto-appends to `memory/friction-log.md`.
- `log_tool_failure.py` (PostToolUseFailure on Bash/Edit/Write/MultiEdit) is the primary capture for outright tool-call failures, which standard PostToolUse hooks never see.
- `scan_transcript_failures.py` (Stop hook) scans the session transcript at turn-end for harness pre-check errors (e.g., "file not read" Edit rejections) that the other two hooks cannot see.

**Promotion ladder:**

| Occurrences | Action |
|---|---|
| 1st fire | Row logged, no promotion |
| 2nd fire | Auto-memory file created (`memory/feedback_<slug>.md`) |
| 3rd fire | Structural patch: script or hook updated to prevent recurrence |

**Manual entry** (if you spot a friction the hook missed):
```bash
PYTHONIOENCODING=utf-8 python3 tools/friction_log.py append \
  "tools/todo_write.py" "rejects --priority flag" \
  --fix "use --notes instead"
```

**Query:**
```bash
PYTHONIOENCODING=utf-8 python3 tools/friction_log.py list --unpromoted
PYTHONIOENCODING=utf-8 python3 tools/friction_log.py query "flag"
```

`list` reports `filters_applied` and `total_rows` alongside `count`. Check them before reading a
result as scoped: `--surface ""` is falsy, so the filter is skipped and the WHOLE ledger comes
back looking exactly like a scoped answer. The ladder above counts fires per surface, so an
unfiltered read overstates every rung at once.

Ledger: `memory/friction-log.md`.

---

## Other Tasks

**Add new experience manually:**
Create a file in `data/projects/` by copying `framework/templates/project.md`. Add an entry to `data/project-index.md` and update `data/skills.md` if new skills were used.

**Update professional identity:**
After coaching sessions or career reflection, run `/extract-identity` again or directly edit `data/professional-identity.md` with new insights.

**Capture a mid-session note:**
```
/remember Jamie Torres mentioned they're hiring a second CoS-type role in Q2
```

Routes to the right file automatically (contact note → networking.md, company note → `data/company-notes/<slug>.md`, pipeline update → job-pipeline.md, etc.). A note that matches nothing falls back to `data/notes.md`. Tag a note `#personal` to send it to your personal vault's inbox instead; nothing is then written to this repo. Captures classified as a `decision` route to `data/decisions.md` and captures classified as an `accomplishment` route to `data/accomplishments.md`, both append-only chronological logs, newest first. `/standup` reads these logs.

**Daily orientation (global command):**
```
/my-world
/my-world deep
```

`/my-world` is a global command (lives in `~/.claude/commands/`, not among the 40 project skills). It loads daily orientation, then runs a gated longitudinal three-axis synthesis over your reflections, written to `data/reflections/_longitudinal.md`. The synthesis pass is gated by default; `/my-world deep` forces it. It is driven by `tools/my_world_synthesis.py`.
