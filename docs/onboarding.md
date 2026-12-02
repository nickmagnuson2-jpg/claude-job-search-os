# Onboarding: from a fresh clone to your first outreach draft

This is the shortest path for a new user whose first goal is conversations: one researched company and one first-contact message, written in your voice, that you review and send yourself. Nothing is ever sent for you.

Install and the demo tour are in [getting-started.md](getting-started.md) Steps 1-3. This page starts after them, with the demo data cleared (see [`examples/README.md`](../examples/README.md)).

## What you need

- A Mac with Claude Code, and Python 3.10+ (`python3 -m pip install -r requirements.txt`).
- Your CV (PDF, markdown or text).
- 20-40 emails you sent: first notes to people you did not know, thank-yous, follow-ups, scheduling replies. With fewer, Step 5 adds 5 dictated answers; at least 3 sent emails give the voice check its full 3 held-out emails, and with none the reference is built but unchecked.
- For company research, an Exa key (getting-started, "Optional integrations").

## The path

| Step | Run | You get | You decide |
|---|---|---|---|
| 1 | `/import-cv path/to/cv.pdf` | `data/profile.md`, `data/projects/` | fill the TODO lines the import could not extract |
| 2 | `/extract-identity` | `data/professional-identity.md` (strengths, work style, values), which `/setup-goals` reads | your answers: 6-8 themes, 2-3 exchanges each (`.claude/skills/extract-identity/SKILL.md`), about 20-30 minutes (an estimate from that count, not a timed run); you can stop and resume |
| 3 | `/setup-goals` | `data/goals.md` (roles, stage, comp, geography) | every field it asks |
| 4 | `cp examples/data/location.yaml data/location.yaml`, then edit it | `data/location.yaml`: your home area, the towns you would commute to, the wider region | which places count; without the file the job scans keep every location and print "no location filter set" (`tools/career_scanner/company_scorer.py`) |
| 5 | `/setup-voice` | `framework/voice-reference.md`, checked against up to 3 of your sent emails held out (`tools/setup_voice.py check`) | where your emails come from (below); which emails go in; the rules and exemplars before they are written |
| 6 | `/research-company <company>` | `output/<company>/<company>.md`, a sourced dossier | which company |
| 7 | `/cold-outreach "<name>" "<company>"` | an outreach brief, then a draft | the spine: what the message says and asks, in your words |

## Where your sent emails come from (Step 5)

You pick one. `/setup-voice` lays out the same choices, with the cost of each connector level, before you decide.

| Source | Setup | What it can read |
|---|---|---|
| Paste them into a text file | none | only what you paste |
| Gmail through `tools/gmail_fetch.py` | once: a Google Cloud project, `tools/gmail_credentials.json`, a browser sign-in (header of `tools/gmail_fetch.py`) | read-only, but `tools/gmail_fetch.py` can read any of your mail: its regular sync copies new messages from the whole mailbox into `inbox/` (kept out of git), and its search covers all mail unless you configure a label ID. `tools/voice_extract.py` uses the same sign-in and pulls only the emails you label `job-search/voice-ref` |
| The Gmail connector in Claude, level `sent-search` | one line in `data/email-sources.yaml`: `gmail_connector_access: sent-search` (copy [`examples/data/email-sources.yaml`](../examples/data/email-sources.yaml); off by default) | one kind of search, restricted to your sent mail (`in:sent`). It returns each thread that holds a message you sent, with the subject, a snippet, sender and recipients of up to 5 messages, so snippets of replies you received in those threads show too. No full bodies: you still paste the emails you pick |
| The Gmail connector in Claude, level `read-threads` | the same line set to `read-threads` | that search plus whole threads, so you paste nothing. The cost: any thread in your mailbox becomes readable, not only sent mail |

At both connector levels, single messages and your label list stay blocked by `tools/check_gmail_read_mcp.py`, and the level applies to every skill in this repo, since the check cannot tell which skill is asking.

## Why the drafts sound like you

- **You state the spine.** `/cold-outreach` writes a brief (why this person, why now, sourced proofs) and stops (`.claude/skills/cold-outreach/SKILL.md`, Step 5b). You say what the message is for; the draft is built from your sentence.
- **Drafts are built from your own sent email.** Step 5 puts your real messages into `framework/voice-reference.md`; the drafting skills adapt the closest one to the new recipient instead of writing fresh prose.
- **Gates block generic or unverified text.** Each sentence is labelled by its source (`framework/writing-discipline.md`), and a generated claim about who you are stops the draft until you supply your own words. Before the draft opens, `tools/check_draft_voice.py` blocks patterns your own sent emails never use (your Voice Gate) and phrases you have corrected more than once.
- **Nothing is sent without you.** `tools/open_draft.py` opens a Gmail compose window; you edit and press Send.

The whole flow on the fictional demo persona, sentence by sentence: [`examples/framework/worked-example-cold-outreach.md`](../examples/framework/worked-example-cold-outreach.md).

## When a draft is wrong

Say so in plain words ("too formal", "I would never say that"). The correction is recorded in `memory/lessons.md` through `tools/lessons_write.py`, and one that comes back twice is offered as a permanent rule in the Voice Rules section of your voice reference (`/cold-outreach` Step 0). The system gets closer to your voice the more you correct it.

## Where to go next

- `/standup` each morning: pipeline, today's actions, outreach waiting on you.
- `/follow-up` for a thread with no reply.
- [usage.md](usage.md) for the other skills.
