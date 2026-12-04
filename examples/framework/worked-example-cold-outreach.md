# Worked example: one first-contact email, and where each part came from

<!-- EXAMPLE for the fictional demo persona "Priya Anand" (examples/data/profile.md). Larkspur Data, its people and every email below are fictional and hand-written to show the flow. The live skills produce the same parts from your own files. -->

This page follows one message from research to the compose window, so you can see which parts are yours and which parts Claude adds, and what stops it.

## 1. Research: `/research-company "Larkspur Data"`

Writes the dossier [`examples/output/larkspur-data/larkspur-data.md`](../output/larkspur-data/larkspur-data.md): what the company sells, who buys it, recent news, each fact with its source.

## 2. The brief: `/cold-outreach "Dana Okonkwo" "Larkspur Data"`

The skill reads the dossier, `data/profile.md` and `data/networking.md`, then writes an Outreach Brief and **stops** (`.claude/skills/cold-outreach/SKILL.md`, Step 5b). A shortened brief:

> **Why now:** Larkspur posted an Enterprise AE role that asks for reps who run technical discovery themselves (dossier, "Executive Summary").
> **Proofs you could use:** your two years selling a data product to data-engineering teams (`data/projects/`).
> **Don't:** claim you have used their product; you have not.

## 3. The spine: your words, not Claude's

Nothing is drafted until you say what the message is for. Priya types:

> "I want to ask Dana for 20 minutes about how their AEs split discovery with the solutions team, because that's the part of the job I'm best at."

## 4. The voice: an email you already sent

`/setup-voice` built `framework/voice-reference.md` from Priya's own sent mail. The skill picks the closest exemplar, a first note she once sent to a stranger:

> Hi Sam, I saw your talk on pipeline testing and had one question about how your team splits ownership with platform. Would you have 15 minutes next week? Tuesday or Thursday afternoon both work. Thanks, Priya

The draft adapts that email to Dana. It does not write fresh prose.

## 5. The draft, with each sentence labelled by its source

| Sentence | Label | Source |
|---|---|---|
| "Hi Dana, I saw Larkspur is hiring Enterprise AEs who run their own technical discovery." | I | the dossier, with its link |
| "That's the part of selling I'm best at: two years taking data-engineering teams from first call to signed pilot." | C + N | Priya's project file, and her spine |
| "Would you have 20 minutes to tell me how your AEs split discovery with the solutions team?" | N | her spine |
| "Tuesday or Thursday afternoon both work. Thanks, Priya" | C | her exemplar |

The labels come from `framework/writing-discipline.md`. A first pass had one more sentence, "I'm passionate about the future of data observability." It was labelled **G** (generated, no source) and made a claim about who Priya is, so the draft stopped there until she replaced or cut it. She cut it.

## 6. Checks, then you send

When the draft opens, `tools/check_draft_voice.py` blocks the compose window if it finds a pattern from Priya's own Voice Gate or a phrase on her list, and `tools/check_draft_weekday.py` blocks a weekday that does not match its date. `tools/open_draft.py` then opens a Gmail compose window with the draft. **Nothing is sent for you.** Priya edits a word and presses Send herself.

## 7. After the send

`tools/networking_write.py` logs the message to `data/networking.md`, and a follow-up to-do is created. If Priya had said "too formal" about the draft, the correction would go to `memory/lessons.md` through `tools/lessons_write.py`, and a correction that comes back twice is offered as a rule in her voice reference.
