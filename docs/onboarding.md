# Onboarding: from a fresh clone to your first outreach draft

This is the shortest path for a new user whose first goal is conversations: one researched company and one first-contact message, written in your voice, that you review and send yourself. Nothing is ever sent for you.

Install and the demo tour are in [getting-started.md](getting-started.md) Steps 1-3. This page starts after them, with the demo data cleared (see [`examples/README.md`](../examples/README.md)).

## What you need

- A Mac with Claude Code, and Python 3.10+ (`python3 -m pip install -r requirements.txt`).
- Your CV (PDF, markdown or text).
- 20-40 emails you sent: first notes to people you did not know, thank-yous, follow-ups, scheduling replies. With fewer, Step 4 adds 5 dictated answers; at least 3 sent emails give the voice check its full 3 held-out emails, and with none the reference is built but unchecked.
- For company research, an Exa key (getting-started, "Optional integrations").

## The path

| Step | Run | You get | You decide |
|---|---|---|---|
| 1 | `/import-cv path/to/cv.pdf` | `data/profile.md`, `data/projects/` | fill the TODO lines the import could not extract |
| 2 | `/extract-identity` | `data/professional-identity.md` (strengths, work style, values), which `/setup-goals` reads | your answers in a short guided conversation |
| 3 | `/setup-goals` | `data/goals.md` (roles, stage, comp, geography) | every field it asks |
| 4 | `/setup-voice` | `framework/voice-reference.md`, checked against up to 3 of your sent emails held out | which emails go in; the rules and exemplars before they are written |
| 5 | `/research-company <company>` | `output/<company>/<company>.md`, a sourced dossier | which company |
| 6 | `/cold-outreach "<name>" "<company>"` | an outreach brief, then a draft | the spine: what the message says and asks, in your words |

## Why the drafts sound like you

- **You state the spine.** `/cold-outreach` writes a brief (why this person, why now, sourced proofs) and stops. You say what the message is for; the draft is built from your sentence.
- **Drafts are built from your own sent email.** Step 4 puts your real messages into `framework/voice-reference.md`; the drafting skills adapt the closest one to the new recipient instead of writing fresh prose.
- **Gates block generic or unverified text.** A draft check flags filler words and phrasing that reads as machine-written; claims in the brief carry their source.
- **Nothing is sent without you.** Drafts stop before send. You copy, edit and send from your own mail.

## When a draft is wrong

Say so in plain words ("too formal", "I would never say that"). The correction is recorded, and one that comes back twice is offered as a permanent rule in your voice reference. The system gets closer to your voice the more you correct it.

## Where to go next

- `/standup` each morning: pipeline, today's actions, outreach waiting on you.
- `/follow-up` for a thread with no reply.
- [usage.md](usage.md) for the other skills.
