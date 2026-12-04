---
name: new-guard
description: Turn a correction you keep making into a check that blocks the mistake before it happens. Scaffolds the check, its tests (run red, then green), a replay over your own past sessions, and the settings change, all into a staging folder; you install it. Use when you say "stop doing X", "never again", "make a rule for this", or a correction has come back twice.
argument-hint: "[what you keep correcting]"
user-invocable: true
allowed-tools: Read(*), Glob(*), Bash(PYTHONIOENCODING=utf-8 python3 tools/new_guard.py:*), Bash(PYTHONIOENCODING=utf-8 python3 tools/user_phrases_write.py:*)
---

# New Guard: a check of your own

A hook is a small script Claude Code runs before a tool call. If it exits 2, the call is blocked and Claude sees the message. A rule written in a note depends on Claude remembering it at the right moment; a hook runs every time. This skill builds one from your correction. It never turns it on: the last step is yours.

The method is the one in `tools/HOOK_AUTHORING.md`, done for you by `tools/new_guard.py`.

## Step 1: Is a hook the right tool?

Ask what the correction is, in the user's words, and pick the smallest thing that enforces it:

- **A phrase in drafts or documents** ("never write 'I read how'"): this is not a new hook. Add it to the user's phrase list, which two existing hooks already read, and stop:
  `PYTHONIOENCODING=utf-8 python3 tools/user_phrases_write.py add --phrase "<phrase>" --replacement "<what to write instead>"`
- **A habit in their emails that their own sent mail never shows** (a punctuation mark, a sign-off): it belongs in the `## Voice Gate` section of their `framework/voice-reference.md` (see `framework/templates/private-layer/voice-gate-section.md`). Show them the row; write it on their yes.
- **Anything else a pattern can see**: text written to some files (a content hook), or a shell command (a command hook). Go to Step 2.
- **A judgment no pattern can see** ("too formal", "wrong audience"): a hook cannot hold it. Say so, and record it as a memory rule instead (`framework/templates/private-layer/memory-rule.md`).

## Step 2: Write down the examples

Agree with the user, before running anything:

- **name**: lower_snake_case, what it stops (`no_force_push`).
- **kind**: `content` (text Claude writes with Write/Edit) or `command` (a Bash command).
- **pattern**: a regular expression, matched case-insensitively. Keep it as narrow as the correction.
- **message**: what to do instead, shown when it blocks.
- **2+ block examples**: real text or commands from the times they corrected it.
- **2+ allow examples**: close calls that must stay allowed (the same words in a different sense, a quoted mention).
- **path scope** (content only, optional): a regex of the paths it judges, when it should not judge every file. With a scope, also give a **sample path** the scope matches (`--sample-path`); the tests write the examples there.
- **why**: one sentence, with the date and what happened.

## Step 3: Scaffold

```
PYTHONIOENCODING=utf-8 python3 tools/new_guard.py scaffold --name <name> --kind <content|command> \
    --pattern '<regex>' --message '<what to do instead>' \
    --block '<example>' --block '<example>' --allow '<example>' --allow '<example>' \
    --why '<date: what happened>' --out output/new-guard/<name>
```

It writes the tests first and runs them: all must fail, because the check does not exist yet. Then it writes the check and runs them again: all must pass. Report both counts from the JSON (`red`, `green`). Then it runs the staging check: three repo-wide tests against a copy of the repo with the staged folder on top. A new hook needs a row in `docs/hooks.md` and its name in the TOOLS list of `tests/scripts/test_shared_module_package_import.py`; stage those edits in `--out` at their repo paths before scaffolding, or the scaffold refuses, names the failing test, and writes no INSTALL.md. A refusal lists its reasons; fix the input, never the tool. If a `--block` example is missed or an `--allow` example is hit, the pattern is wrong: rework it with the user.

## Step 4: Replay it over their past sessions

```
PYTHONIOENCODING=utf-8 python3 tools/new_guard.py replay --hook output/new-guard/<name>/check_<name>.py \
    --transcripts ~/.claude/projects/<project-slug> --days 30 --tools <Write,Edit,MultiEdit|Bash> \
    --control '<a payload that must block, from INSTALL.md step 3>' --out output/new-guard/<name>/replay.json
```

The project slug is this repo's absolute path with every `/` replaced by `-`. Report `blocked` of `processed` (and `eligible` if `capped` is true), and read each entry in `blocked_sample` with the user. A block on work they consider fine means the pattern is too wide: add that text as an `--allow` example and scaffold again into a new folder. If the replay refuses because the control did not block, nothing it counted means anything; say so.

## Step 5: Hand over the install

Show the user `output/new-guard/<name>/INSTALL.md`. Installing means copying the check into `tools/`, the test into `tests/scripts/`, and merging `settings-fragment.json` into `.claude/settings.json`. That last step turns the check on, so the user does it, or tells you to in their own words. Do not edit `.claude/settings.json` or copy the check into `tools/` from this skill. The repo's own guard blocks writes to `tools/check_*.py` and to `.claude/settings.json`, and that block is correct.

## Output

One short report: the name, what it blocks, red and green counts, the replay count with its denominator, and the path to INSTALL.md.
