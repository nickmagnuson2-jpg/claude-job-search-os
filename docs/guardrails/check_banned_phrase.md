# check_banned_phrase

Values reach commands only by file: write each value to a file with the Write tool, at a path you choose yourself that uses only letters, digits, `.`, `_`, `-` and `/` and is never made from the value; run `PYTHONIOENCODING=utf-8 python3 tools/outside_text.py value-path` followed by that path, then put the path it prints where a command shows `<file:NAME>`, keeping the surrounding double quotes exactly as written.

Last updated: 2026-12-01

**What it stops:** writing a file that contains a phrase on one of three lists:

- the shipped list: `tools/mannered-phrases.txt` ships with no rows. It is for rows every user should have, and there are none yet;
- your private list, `data/mannered-phrases.txt` (private, not in git): stock phrases you want kept out of your files, each with the plain wording to use instead. It has the shipped list's format (pattern, scope and replacement, separated by tabs), and you edit it by hand. No file means no rows;
- your own list, `data/user-phrases.txt` (private, not in git): phrases you have corrected more than once. Only `tools/user_phrases_write.py` writes it, so every row is checked before it counts. The draft voice check reads the same list, so a phrase you add is blocked in documents and in drafts.

A clean pass means no listed phrase was found. It does not mean the writing is good; no pattern can judge that.

**Where you meet it:** any document or draft Claude writes for you. Your own files (`data/goals.md`, `data/profile.md`, `data/professional-identity.md` and a few others) hold your words, so on them only rows marked `all` apply. Rows marked `authored` stand down there, and your own rows are marked `authored` unless you add them with `--scope all`.

**Why it exists:** on 2026-08-20 Claude used a phrase the owner had banned six times across three files, while the rule against it was marked as done. A rule that only lives in notes depends on the model remembering it while it writes, and that is the moment it forgets. A list it is checked against does not.

**What to do instead:** Claude rewrites the sentence with the replacement the block names. To add your own phrase after correcting it twice: `/new-guard` (its first step adds it to your list), or directly `PYTHONIOENCODING=utf-8 python3 tools/user_phrases_write.py add --phrase "$(cat -- <file:phrase>)" --replacement "$(cat -- <file:what_to_write_instead>)"`.

**The general point:** a model has favourite phrasings. A list it is checked against catches them reliably; asking it to avoid them does not.

Source: `tools/check_banned_phrase.py`. Index: [docs/hooks.md](../hooks.md). Making your own: [new-guard.md](new-guard.md).
