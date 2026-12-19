---
name: setup-voice
description: Build your voice reference (framework/voice-reference.md) from 20-40 of your own sent emails, adding 5 dictated answers when you have fewer, and check it against up to 3 of your sent emails held out. The drafting skills write from this file, so run it once before your first outreach draft.
argument-hint: "[pasted-emails-file | gmail | connector]"
user-invocable: true
allowed-tools: Read(*), Glob(*), Bash(PYTHONIOENCODING=utf-8 python3 tools/setup_voice.py:*), Bash(PYTHONIOENCODING=utf-8 python3 tools/voice_extract.py:*), Bash(PYTHONIOENCODING=utf-8 python3 tools/voice_features.py:*), Write(framework/voice-reference.md), Write(memory/lessons.md), Bash(PYTHONIOENCODING=utf-8 python3 tools/lessons_write.py:*), Bash(PYTHONIOENCODING=utf-8 python3 tools/outside_text.py value-path:*)
---

# Setup Voice: your voice reference, built from what you actually sent

Values reach commands only by file: write each value to a file with the Write tool, at a path you choose yourself that uses only letters, digits, `.`, `_`, `-` and `/` and is never made from the value; run `PYTHONIOENCODING=utf-8 python3 tools/outside_text.py value-path` followed by that path, then put the path it prints where a command shows `<file:NAME>`, keeping the surrounding double quotes exactly as written.

`/cold-outreach`, `/follow-up` and `/draft-email` write each draft by adapting one of your real sent messages to the new recipient (see `framework/voice-reference.md`, "Exemplars"). On a fresh install that file does not exist and the drafts fall back to neutral prose. This skill builds it from your own emails, then checks that it describes you: 3 of your emails are held out, and the measured ranges from the rest must fit them.

You stay the author. Every exemplar in the file is a message you wrote; every rule is a pattern measured in your emails or one you state yourself.

## Step 0: Prerequisites

1. `data/profile.md` exists with real content. If not: stop and say "Run `/import-cv` first."
2. If `framework/voice-reference.md` already exists and has no `TODO` lines, ask before replacing it. Default: keep it and stop.
3. If `data/voice-corpus/` already has emails, count them with the Glob tool (`data/voice-corpus/*.md`) and ask whether to add to them or start over. To start over, the user moves the `.md` files at the top of `data/voice-corpus/`, and the `holdout/` folder, into a dated folder beside them (for example `data/voice-corpus/archive-2026-01-15/`) themselves. Never tell the user to delete anything, and never tell them to delete or move the whole `data/voice-corpus/` folder or any other subfolder of it: other skills keep data there, and `data/voice-corpus/granola/` (the call transcripts `/debrief` reads) is left untouched. If `data/voice-corpus/holdout/` has files from an earlier run, run `PYTHONIOENCODING=utf-8 python3 tools/setup_voice.py unsplit --corpus data/voice-corpus` before adding more.

## Step 1: Collect 20-40 of your sent emails

Ask which source the user has. Three are supported. Lay out each one's setup and what it can read, and let the user choose:

- **Pasted emails (works with any mail account).** Ask the user to copy 20-40 of their own sent emails into one text file (for example `files/my-emails.txt`): each email starts with a `Subject: ...` line, emails are separated by a line of `=====`. Their own writing only: cut quoted replies they did not write out of the pasted text, if the cleaner misses them. Then run:
  `PYTHONIOENCODING=utf-8 python3 tools/setup_voice.py ingest --input files/my-emails.txt --corpus data/voice-corpus`
- **Gmail label, through the script (OAuth).** Setup: a Google Cloud project and `tools/gmail_credentials.json` once, then a browser sign-in (see the `tools/gmail_fetch.py` header). Reads: read-only, only what the script asks for, and the script is in this repo for the user to read. The user labels 20-40 sent emails `job-search/voice-ref`, then:
  `PYTHONIOENCODING=utf-8 python3 tools/voice_extract.py --sender "$(cat -- <file:address>)" --include-replies`
  Ask for their address; never guess it.
- **The Gmail connector in Claude (only if the user turned it on).** Setup: none beyond the connector they already connected, plus one line in `data/email-sources.yaml` (copy `examples/data/email-sources.yaml`; it is `gmail_connector_access: off` by default). Two levels, and the user picks; state both before they choose:
  - `sent-search`: `tools/check_gmail_read_mcp.py` allows a `search_threads` call whose query is restricted to sent mail (for example `in:sent newer_than:1y`). It returns the threads that contain a sent message, and for each the subject, a snippet, sender and recipients of up to 5 messages, so snippets of replies the user received in those threads are visible too. No full bodies: use it to list candidate emails; the user pastes the ones they pick (the first source above).
  - `read-threads`: that search plus `get_thread`, so you can read the picked emails and the user pastes nothing. The cost: any thread in their mailbox becomes readable, not only sent mail, because the hook cannot tell a sent thread from any other. With this level, call `get_thread` only on thread ids the sent-mail search returned and the user picked; copy only the user's own messages from each thread, in the pasted format, into one text file, show the user the file, and run the same `ingest` command as the first source.
  At both levels single messages and the label list stay blocked. The hook cannot tell which skill is asking, so the level applies to every skill in this repo. Never set or change the line for the user.

Pick emails that are real outreach: first notes to strangers, thank-yous, follow-ups, scheduling replies. Short one-liners teach little; the cleaner drops anything under 90 characters.

Report the `count` line from the JSON output as printed (it states how many blocks were read, kept, and dropped as too short).

## Step 2: Fewer than 20 emails? Add 5 dictated answers

If `kept` is under 20, give the user `examples/data/voice-prompts.md`. They answer the 5 prompts by dictation or fast typing into a separate file of their own, never the emails file, in the same pasted format (for example `files/my-answers.txt`), and you ingest it with `--source dictated`:
  `PYTHONIOENCODING=utf-8 python3 tools/setup_voice.py ingest --input files/my-answers.txt --corpus data/voice-corpus --source dictated`
Check that the ingest's `kept` count is 5. If it is lower, an answer was dropped as too short or two answers ran together without a `=====` line: tell the user which, have them fix the answers file, and ingest it again before Step 3. Dictated answers are measured but never held out: the check is whether the reference fits what the user actually sent. Say plainly that dictated answers measure speech more than writing, so the reference will be weaker until real sent emails replace them.

How many sent emails the check needs: `split` holds out up to 3 sent emails and needs 5 emails or answers left to measure. 5 dictated answers plus 3 sent emails is the smallest corpus with a full check. With 1 or 2 sent emails, the check runs on those (`holdout_short: true` in the output; say the check is partial). With no sent emails, `split` refuses. Then write only the measured Voice Rules (Step 4) from the dictated answers' numbers, leave every exemplar slot as `TODO`, take no greeting or sign-off counts, and tell the user the reference is unchecked until they add sent emails. Dictated text never becomes an exemplar or a greeting or sign-off count, on any path.

## Step 3: Hold out 3 and measure

```
PYTHONIOENCODING=utf-8 python3 tools/setup_voice.py split --corpus data/voice-corpus
PYTHONIOENCODING=utf-8 python3 tools/voice_features.py --corpus data/voice-corpus --output-json data/voice-features.json --output-md data/voice-features-report.md
```

If `split` refuses, read its `error`: too few to measure means go back to Step 2; no sent emails means the reference stays unchecked (Step 2). `voice_features.py` reads only the top level of the corpus, so the 3 held-out emails are not in the measurement.

Ignore the report's "signature phrases" section and its sign-off field: the phrases are a fixed list, not measured from your emails, and the sign-off field only recognizes one name, so for you it is empty. Never copy the report's "Openers" sample into the reference either: it quotes the first words of every corpus file, dictated answers included. Read openers and sign-offs from the sent emails themselves (Step 4).

## Step 4: Write framework/voice-reference.md

Start from the structure of `examples/framework/voice-reference.md`.

- **Voice Rules:** 5-10 rules, each from a number in `data/voice-features-report.md` (sentence length, punctuation per 100 words, pronoun ratios) or a count you take from the user's sent emails in `data/voice-corpus/` and `data/voice-corpus/holdout/` (greetings and sign-offs: read each email's first and last lines and count each form, for example "Best, 14 of 22"). Never count a file marked `> **Source:** dictated`: a spoken answer has no real greeting or sign-off. Greetings and sign-offs are not among the measured features, so counting held-out emails does not affect the Step 5 check. Write the number beside the rule. Do not add a rule the report does not show; if the user states a rule ("I never use exclamation points"), add it with "(stated by you)".
- **Exemplars:** for each of the 5 categories, paste 2-3 of the user's sent emails verbatim, from `data/voice-corpus/` or `data/voice-corpus/holdout/`. Never use a file marked `> **Source:** dictated` as an exemplar: dictated answers feed the measured rules only. Exemplars are not part of the measurement, so taking one from `holdout/` does not affect the Step 5 check. If a category has no sent email, leave its `TODO` and say so.
- **Voice Gate:** add a `## Voice Gate` section after Voice Rules. Its rows and the user's phrase list are the only rules the draft check (`tools/check_draft_voice.py`) applies; there is no built-in list behind it, so without this section only the phrase list is checked, and the user's real sent emails are never judged by someone else's habits. Put the rows in one fenced block, one per line: `pattern<TAB>all<TAB>what to write instead`. Each pattern is a complete regex: `\bphrase\b` for a word or phrase, a bare `—` or `;` for punctuation. Add a row only for a Voice Rule whose count in the user's sent emails is 0 (for example "em dashes: 0 per 100 words") or that the user stated ("(stated by you)"). An empty block is allowed: the check then enforces only the user's phrase list (`data/user-phrases.txt`). Sample: `framework/templates/private-layer/voice-gate-section.md`. **Weekend line:** if the user's sent emails carry a warm weekend or holiday line (for example "have a great weekend"; pasted emails may carry no send date, so look for the line itself), tell the user so, quote those lines, and ask whether drafts sent on those days should be required to carry one. On their yes, add the line `pleasantry-check: on` inside the Voice Gate section, outside the fenced block (it turns on `tools/check_draft_pleasantry.py`). Otherwise leave it off.
- Show the user the rules and the chosen exemplars before writing. Write only on their yes.

## Step 5: Check against the held-out emails

```
PYTHONIOENCODING=utf-8 python3 tools/setup_voice.py check --corpus data/voice-corpus
```

Report both numbers from the JSON, with their denominators:

- `inconsistent` of `holdout_count`: a held-out email with fewer than 60% of its measured features inside the training range. 0 is the pass. If one fails, read its `out_of_range` list: usually the corpus mixes two kinds of email (long formal notes and short replies). Run `unsplit` (Step 0), add more emails of the kind that failed with `ingest`, and rerun from Step 3.
- `gate_blocked` of `holdout_count`: held-out emails that the mechanical voice check (`tools/check_draft_voice.py`) would flag. These are the user's own words, so a hit means one of the user's own rules does not fit their writing. Do not edit the check. The held-out check reads only the user's own Voice Gate rows and phrase list. For each `gate_hits` entry, show the user the row or phrase and the email it matched. A Voice Gate row: on their yes rewrite the Voice Gate block without that row. A phrase-list entry: on their yes, take the phrase off their list with `tools/user_phrases_write.py`, the one writer of that list (its `--help` lists the command). If they keep it, add it to the Voice Rules section as "Known conflict: the draft check's banned list includes <pattern>, which you use."

Exit 0 means both are 0; exit 1 means at least one is not.

## Step 6: How the reference improves

If `memory/lessons.md` does not exist (check with the Glob tool), read `examples/memory/lessons.md` and Write its text, unchanged, to `memory/lessons.md`. Never overwrite an existing `memory/lessons.md`. Corrections are recorded in it only through `PYTHONIOENCODING=utf-8 python3 tools/lessons_write.py append-row` (a new correction) and `bump` (one that came back); a hook blocks other writers.

Tell the user: when they correct a draft's wording ("I would never say that", "too formal"), the correction is recorded as a row in `memory/lessons.md` Section 2. `/cold-outreach` Step 0 reads that file, and a correction recorded twice is offered for promotion into this file's Voice Rules, on their yes. Replacing dictated answers with real sent emails and rerunning this skill makes the reference sharper.

## Output

One line per number: emails kept, held out, inconsistent of held out, gate-blocked of held out; and the path `framework/voice-reference.md`. Next step: `/research-company <company>` then `/cold-outreach`.
