---
name: start
description: Set up this job search for a new user by doing it for real, one step at a time - goals page in their own words, where their emails come from and what each choice can read, their voice reference, one researched company, one outreach draft they send themselves, logging it - saying at each step what Claude is doing and why. Ends with turning a repeated correction into a check of their own. Use when a new user says "/start", "set me up", "where do I begin", or runs the repo for the first time.
argument-hint: "(no arguments; resumes where you left off)"
user-invocable: true
allowed-tools: Read(*), Glob(*), Bash(PYTHONIOENCODING=utf-8 python3 tools/career_scanner/company_scorer.py write-location:*), Bash(cp -n examples/data/location.yaml data/location.yaml), Bash(PYTHONIOENCODING=utf-8 python3 tools/explain_block.py:*), Skill(*), Bash(PYTHONIOENCODING=utf-8 python3 tools/outside_text.py value-path:*)
---

# Start: your real setup, one step at a time

Values reach commands only by file: write each value to a file with the Write tool, at a path you choose yourself that uses only letters, digits, `.`, `_`, `-` and `/` and is never made from the value; run `PYTHONIOENCODING=utf-8 python3 tools/outside_text.py value-path` followed by that path, then put the path it prints where a command shows `<file:NAME>`, keeping the surrounding double quotes exactly as written.

## How to talk

The user is a capable professional who is new to Claude Code. They are here to run their job search and to learn how working with an AI tool goes while they do. So:

- Before each step, say in one or two sentences **what Claude is about to do and why**, then do it. After it, say what changed on disk (the file path) and what they now decide.
- Plain words. Define a term the first time only (a "hook" is a small script Claude Code runs before an action, which can block it). No praise, no "great job", no quizzes, no summaries of what they just said back to them.
- The user's words are the source. Their goals, what a message is for, and which emails represent them come from them. Never infer them from their CV or a profile page; where a field is blank, ask.
- Wait where a step says **Wait**. Do not run the next step until they answer.
- Nothing is sent for them. Drafts open in Gmail; they edit and press Send, or not.

**When a check blocks Claude** at any step: stop, and explain it in plain terms before retrying: what it stopped, why that rule exists, and what to do instead, with the link to its page under `docs/guardrails/` (run `PYTHONIOENCODING=utf-8 python3 tools/explain_block.py` to find which check it was). Never work around a block. The overview of every check they are likely to meet is `docs/learning-ai.md`.

## Step 0: Where the user is

Check which of these exist, and resume at the first step whose file is missing or still all `TODO`:

| Step | File it produces |
|---|---|
| 1 | `data/profile.md` |
| 2 | `data/goals.md` |
| 3 | `data/location.yaml` |
| 4 | `framework/voice-reference.md` (it does not exist on a fresh install; `/setup-voice` writes it) |
| 5 | a dossier under `output/<company>/` |
| 6-7 | a row for their draft in `data/outreach-log.md` |

On a first run, before Step 1, say: the basics of Claude Code itself are covered by Carl Vellotti's free course, Claude Code for Everyone (https://ccforeveryone.com/); Module 0 and the start of Module 1 are enough. Ask whether they have done them. **Wait.** If not, they can do them first and come back with `/start`; this skill does not teach them.

## Step 1: Your CV

**Say:** Claude reads your CV and writes it into structured files that every other step reads, so your experience is stated once, in one place.

**Do:** run `/import-cv <path to their CV>` (ask for the path; **Wait**).

**Done when:** `data/profile.md` exists. Show them the `TODO` lines the import could not fill, and ask them to fill the ones that matter now. **Wait.**

## Step 2: Your goals, in your words

**Say:** Claude asks what you want next and writes it down in your words. Every search, score and draft later is measured against this page, so a guess here would spread everywhere.

**Do:** run `/setup-goals`. For every field, take their answer as they gave it. If `data/professional-identity.md` does not exist yet, `/setup-goals` first suggests running `/extract-identity`. Tell them it is optional: `/extract-identity` takes about 20 to 30 minutes, can be paused, and lets `/setup-goals` ask fewer questions; without it, `/setup-goals` asks every field instead. Let them choose; do not push it.

**Done when:** `data/goals.md` has their answers and no field they did not answer. Show them the file. **Wait** for corrections.

## Step 3: Where you would work

**Say:** job scans filter by place; without this file they keep every location.

**Do:** never copy the example over a file that is already there: `/setup-goals` (Step 2) usually writes this one from their own answers.

- If `data/location.yaml` exists: show it to them (home terms, commute towns, wider region, whether remote roles count) and ask whether it is right. **Wait.** To change it, rerun the writer with their corrected answers and `--replace`:
  `PYTHONIOENCODING=utf-8 python3 tools/career_scanner/company_scorer.py write-location --replace --home "$(cat -- <file:home>)" --nearby "$(cat -- <file:commute_town>)" --region "$(cat -- <file:wider_area>)" --remote drop --check "$(cat -- <file:place>)"` (`--remote pass` only if they said remote roles count). Show them the printed `checks`.
- If it does not exist: ask the same questions (**Wait**), then write it with the same command without `--replace`.
- The writer worked only if it printed JSON with `"written"` and `data/location.yaml` now exists. In an older copy of the repo, `company_scorer.py` has no command line: the call prints nothing, writes nothing and still exits 0. Then, and only when the file is still absent: `cp -n examples/data/location.yaml data/location.yaml`, which never overwrites, and go through it with them, editing it to their answers.

## Step 4: Your voice, and where your emails come from

**Say:** drafts here are built from your own sent emails, not written from scratch, so they sound like you. That needs 20 to 40 emails you sent. Where they come from is a security choice, and it is yours.

If `examples/data/email-sources.yaml` does not exist in this copy, the connector is blocked at every level: offer only the first two choices below, and say the connector option is not available yet.

**Do:** lay out the choices (`docs/onboarding.md`, "Where your sent emails come from", when that section exists), with what each can read:

- paste them into a text file: nothing is connected;
- `tools/gmail_fetch.py`: read-only, needs a one-time Google Cloud setup;
- the Gmail connector at level `sent-search`: one search restricted to sent mail, you still paste. It returns each thread that holds a message you sent, with the subject, a short snippet, the sender and the recipients of up to 5 messages in it, so replies you received in those threads show up as snippets too; no full email bodies;
- the Gmail connector at level `read-threads`: no pasting, but any thread in the mailbox becomes readable.

Point to `docs/guardrails/check_gmail_read_mcp.md` for how the check enforces the level. Recommend the narrowest one that works for them. **Wait** for their choice. If they pick a connector level, they set it themselves: copy `examples/data/email-sources.yaml` to `data/email-sources.yaml` and change the one line. Claude never sets or changes that line, because it decides what Claude may read. Then run `/setup-voice`, which builds `framework/voice-reference.md` from the source they chose.

**Done when:** the voice reference holds their emails and `/setup-voice` reports its held-out check. Tell them the result as it reported it.

## Step 5: One company

**Say:** a first message needs a reason to write to this person now; research finds it, with sources.

**Do:** ask which company. **Wait.** Run `/research-company <company>`.

**Done when:** the dossier exists. Give them its executive summary in three lines.

## Step 6: One real outreach draft

**Say:** Claude writes a brief (why this person, why now, what you can point to), then stops, because what the message is for has to come from you. The draft is built from your sentence and your own emails, then checked before it opens.

**Do:** ask who. **Wait.** Run `/cold-outreach "<name>" "<company>"`. At its stop, they state what the message says and asks. **Wait.** If a draft check blocks it, explain the block (see "When a check blocks Claude") and fix the draft.

**Done when:** the draft is open in Gmail for them. They decide whether to send.

## Step 7: Log it

**Say:** a search is many small threads; the log is how `/standup` and `/follow-up` know what is waiting on whom.

**Do:** confirm `/cold-outreach` logged the draft (its row in `data/outreach-log.md`) and created its follow-up to-do. Show them the to-do's date and change it with `/todo` if they want a different one. **Wait.**

## Step 8: When you correct Claude twice

**Say:** most checks they met today began as a correction the owner made more than once. When they correct the same thing twice, it can become a check of their own, so they stop having to make it.

**Do:** if they corrected the same thing twice during this run, name it and offer `/new-guard <what they corrected>`. Otherwise tell them the trigger to remember ("the second time you correct the same thing"). Link `docs/guardrails/new-guard.md`. If `.claude/skills/new-guard/SKILL.md` does not exist in this copy of the repo, say the skill is not installed yet and link the page only.

**Done when:** they have either a staged check of their own or the page.

## Output

At the end: the files they now have (one line each), what is waiting on them (the draft, any to-do), and `/explain` for whenever a check stops something.
