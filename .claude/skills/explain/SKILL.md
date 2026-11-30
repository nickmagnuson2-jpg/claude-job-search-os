---
name: explain
description: Explain the last thing that stopped Claude in this session, in plain terms - which check blocked it, what it stopped, why that rule exists, and what to do instead - with a link to its page under docs/guardrails/. Also explains Claude's own last judgment call when nothing was blocked. Use when the user says "/explain", "why did that get blocked", "what just happened", "why won't it let you".
argument-hint: "[optional: path to a session transcript]"
user-invocable: true
allowed-tools: Read(*), Bash(PYTHONIOENCODING=utf-8 python3 tools/explain_block.py:*)
---

# Explain

The user wants to understand something that just happened. Talk to them as a capable adult who is new to this tool: plain words, no lecture, no praise, no "great question". Short.

## Step 1: Find the last block

```
PYTHONIOENCODING=utf-8 python3 tools/explain_block.py
```

If the user gave a transcript path, add `--transcript <path>`. Without it the script reads the most recently changed session file for this project; if two sessions are open, that may be the other one, so check that the hook and message it returns match what happened here.

It prints one JSON object. Act on `status`:

- **`block`**: go to Step 2.
- **`no_block`**: no check stopped anything in this session. Go to Step 3.
- **`error`**: say the session file could not be read, and quote the `error` field.

## Step 2: Explain the block

If `page` is set and `page_exists` is true, Read that page. Then answer in this order, in 3 to 6 sentences:

1. **What it stopped**: the action, in the user's terms ("opening the draft in Gmail"), not the hook's internals. Use the `message` field for the specifics of this case.
2. **Why the rule exists**: the page's incident, in one sentence.
3. **What to do instead**: the page's route, applied to this case. If the fix is Claude's (a typo, a wrong command form), say Claude will fix it and do so.
4. The link: `docs/guardrails/<hook>.md`.

If `page` is null, this check is not one a new user usually meets. Explain it from the `message` field and the hook's own description in `docs/hooks.md` (find the row for `hook`), and say there is no separate page for it.

Never offer to bypass, disable or edit the check. If the user thinks it is wrong for them, say what the page says about changing it (for their own lists, the page names the file; for anything else, it is their decision and they make the change themselves).

## Step 3: No block, so explain the last judgment

Name the last decision Claude made on its own in this session that the user might not have expected (a source it chose, a step it skipped, a claim it softened, a file it picked), say why, and say what the user can change if they would decide differently. If there is no such decision, say so in one line.

## Output

Plain prose, no headings. End with the page link when there is one.
