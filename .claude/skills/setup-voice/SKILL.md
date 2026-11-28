---
name: setup-voice
description: Build your voice reference (framework/voice-reference.md) from 20-40 of your own sent emails, or from 5 dictated answers when you have fewer, and check it against 3 held-out emails. The drafting skills write from this file, so run it once before your first outreach draft.
argument-hint: "[pasted-emails-file | gmail]"
user-invocable: true
allowed-tools: Read(*), Glob(*), Bash(PYTHONIOENCODING=utf-8 python3 tools/setup_voice.py:*), Bash(PYTHONIOENCODING=utf-8 python3 tools/voice_extract.py:*), Bash(PYTHONIOENCODING=utf-8 python3 tools/voice_features.py:*), Write(framework/voice-reference.md), Write(data/voice-corpus/**)
---

# Setup Voice: your voice reference, built from what you actually sent

`/cold-outreach`, `/follow-up` and `/draft-email` write each draft by adapting one of your real sent messages to the new recipient (see `framework/voice-reference.md`, "Exemplars"). On a fresh install that file does not exist and the drafts fall back to neutral prose. This skill builds it from your own emails, then checks that it describes you: 3 of your emails are held out, and the measured ranges from the rest must fit them.

You stay the author. Every exemplar in the file is a message you wrote; every rule is a pattern measured in your emails or one you state yourself.

## Step 0: Prerequisites

1. `data/profile.md` exists with real content. If not: stop and say "Run `/import-cv` first."
2. If `framework/voice-reference.md` already exists and has no `TODO` lines, ask before replacing it. Default: keep it and stop.
3. If `data/voice-corpus/` already has emails, say how many (`ls data/voice-corpus/*.md | wc -l`) and ask whether to add to them or start over. Never delete files there without a yes.

## Step 1: Collect 20-40 of your sent emails

Ask which source the user has. Two are supported:

- **Pasted emails (works with any mail account).** Ask the user to copy 20-40 of their own sent emails into one text file (for example `files/my-emails.txt`): each email starts with a `Subject: ...` line, emails are separated by a line of `=====`. Their own writing only: delete quoted replies they did not write, if the cleaner misses them. Then run:
  `PYTHONIOENCODING=utf-8 python3 tools/setup_voice.py ingest --input files/my-emails.txt --corpus data/voice-corpus`
- **Gmail label (only if Gmail access is already set up).** This needs `tools/gmail_credentials.json` (see `tools/gmail_fetch.py` header). The Gmail connector in Claude cannot be used here: `check_gmail_read_mcp.py` blocks it. The user labels 20-40 sent emails `job-search/voice-ref`, then:
  `PYTHONIOENCODING=utf-8 python3 tools/voice_extract.py --sender <their address> --include-replies`
  Ask for their address; never guess it.

Pick emails that are real outreach: first notes to strangers, thank-yous, follow-ups, scheduling replies. Short one-liners teach little; the cleaner drops anything under 90 characters.

Read the `kept` and `skipped_too_short` counts from the JSON output and report them.

## Step 2: Fewer than 20 emails? Add 5 dictated answers

If `kept` is under 20, give the user `examples/data/voice-prompts.md`. They answer the 5 prompts by dictation or fast typing into one file in the same pasted format, and you ingest it into the same corpus with the `ingest` command above. Say plainly that dictated answers measure speech more than writing, so the reference will be weaker until real sent emails replace them.

## Step 3: Hold out 3 and measure

```
PYTHONIOENCODING=utf-8 python3 tools/setup_voice.py split --corpus data/voice-corpus
PYTHONIOENCODING=utf-8 python3 tools/voice_features.py --corpus data/voice-corpus --output-json data/voice-features.json --output-md data/voice-features-report.md
```

`split` needs at least 8 emails (3 held out, 5 to measure). If it refuses, go back to Step 2. `voice_features.py` reads only the top level of the corpus, so the 3 held-out emails are not in the measurement.

Ignore the report's "signature phrases" section: those phrases are a fixed list, not measured from your emails.

## Step 4: Write framework/voice-reference.md

Start from the structure of `examples/framework/voice-reference.md`.

- **Voice Rules:** 5-10 rules, each from a number in `data/voice-features-report.md` (sentence length, punctuation per 100 words, pronoun ratios, openers, sign-offs). Write the number beside the rule. Do not add a rule the report does not show; if the user states a rule ("I never use exclamation points"), add it with "(stated by you)".
- **Exemplars:** for each of the 5 categories, paste 2-3 of the user's emails from `data/voice-corpus/` verbatim (not from `holdout/`). If a category has none, leave its `TODO` and say so.
- Show the user the rules and the chosen exemplars before writing. Write only on their yes.

## Step 5: Check against the held-out emails

```
PYTHONIOENCODING=utf-8 python3 tools/setup_voice.py check --corpus data/voice-corpus
```

Report both numbers from the JSON, with their denominators:

- `inconsistent` of `holdout_count`: a held-out email with fewer than 60% of its measured features inside the training range. 0 is the pass. If one fails, read its `out_of_range` list: usually the corpus mixes two kinds of email (long formal notes and short replies). Add more of the kind that failed and rerun from Step 3 with a fresh corpus copy.
- `gate_blocked` of `holdout_count`: held-out emails that the mechanical voice check (`tools/check_draft_voice.py`) would flag. These are the user's own words, so a hit means that check's rule does not fit this user. List the `gate_hits` text to the user and add each one to the Voice Rules section as "Known conflict: the draft check flags <pattern>, which you use." Do not edit the check.

Exit 0 means both are 0; exit 1 means at least one is not.

## Step 6: How the reference improves

Tell the user: when they correct a draft's wording ("I would never say that", "too formal"), the correction is recorded as a row in `memory/lessons.md` Section 2. `/cold-outreach` Step 0 reads that file, and a correction recorded twice is offered for promotion into this file's Voice Rules, on their yes. Replacing dictated answers with real sent emails and rerunning this skill makes the reference sharper.

## Output

One line per number: emails kept, held out, inconsistent of held out, gate-blocked of held out; and the path `framework/voice-reference.md`. Next step: `/research-company <company>` then `/cold-outreach`.
