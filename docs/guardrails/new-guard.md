# Making a guard of your own

Last updated: 2026-11-29

**Depends on:** branch `user-loop-1129` (the `/new-guard` skill, `tools/new_guard.py` and `tools/user_phrases_write.py`). Until it lands, this page describes what that branch adds.

Most checks on the other pages started as a correction the owner made more than once; a few came from a gap found once and fixed on purpose (`check_draft_artifact`). This page is how a correction of yours becomes one.

## When a correction is worth a guard

The second time you correct the same thing. Once can be chance; twice means the model will keep doing it, and a note asking it not to will be forgotten at the moment it matters. Most pages in this folder record that pattern: a written rule, the same mistake again, then a check.

## Pick the smallest thing that holds it

`/new-guard` asks what you keep correcting and picks one of four:

| Your correction | What holds it |
|---|---|
| a phrase in drafts or documents ("never write X") | one row in your phrase list, `data/user-phrases.txt`, which two existing checks already read. No new check. |
| a habit in your emails that your own sent mail never shows | one row in the `## Voice Gate` section of your `framework/voice-reference.md` |
| anything else a pattern can see in text Claude writes or a command it runs | a new check, built by `/new-guard` |
| a judgment no pattern can see ("too formal") | not a check: a written rule in your private memory, read when relevant |

## What `/new-guard` does for a new check

1. You give it 2 or more real examples it must block and 2 or more close calls it must allow.
2. It writes the tests first and runs them: all fail, because the check does not exist yet. Then it writes the check and runs them again: all pass. Both counts are reported.
3. It replays the check over your own past sessions (30 days by default) and shows you what it would have blocked. A block on work you consider fine means the pattern is too wide.
4. It stages everything in `output/new-guard/<name>/` with an `INSTALL.md`. Turning it on is yours to do: the repo blocks Claude from installing a check by itself, and that block is correct, because a check Claude could switch on could also be switched off by Claude.

## Why tests before the check

A test that passes proves nothing until you have seen it fail. Writing the tests first and watching them fail shows they can catch the mistake; only then does a pass mean the check works.

Run it: `/new-guard <what you keep correcting>`. All pages: [docs/learning-ai.md](../learning-ai.md).
