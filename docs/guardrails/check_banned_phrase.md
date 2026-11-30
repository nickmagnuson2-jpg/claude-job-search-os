# check_banned_phrase

Last updated: 2026-11-29

**Depends on:** branch `user-loop-1129` for your own phrase list. Until that branch lands, the check reads only the shipped list.

**What it stops:** writing a file that contains a phrase on one of two lists:

- the shipped list, `tools/mannered-phrases.txt`: stock phrases that stand in for a plain statement, each with the plain wording to use instead;
- your own list, `data/user-phrases.txt` (private, not in git): phrases you have corrected more than once. Only `tools/user_phrases_write.py` writes it, so every row is checked before it counts. The draft voice check reads the same list, so a phrase you add is blocked in documents and in drafts.

A clean pass means no listed phrase was found. It does not mean the writing is good; no pattern can judge that.

**Where you meet it:** any document or draft Claude writes for you. Your own files (`data/goals.md`, `data/profile.md`, `data/professional-identity.md` and a few others) are checked against one shipped phrase only, because they hold your words. Your own rows stand down on the same files unless you add them with `--scope all`.

**Why it exists:** on 2026-08-20 Claude used a phrase the owner had banned six times across three files, while the rule against it was marked as done. A rule that only lives in notes depends on the model remembering it while it writes, and that is the moment it forgets. A list it is checked against does not.

**What to do instead:** Claude rewrites the sentence with the replacement the block names. To add your own phrase after correcting it twice: `/new-guard` (its first step adds it to your list), or directly `PYTHONIOENCODING=utf-8 python3 tools/user_phrases_write.py add --phrase "<phrase>" --replacement "<what to write instead>"`.

**The general point:** a model has favourite phrasings. A list it is checked against catches them reliably; asking it to avoid them does not.

Source: `tools/check_banned_phrase.py`. Index: [docs/hooks.md](../hooks.md). Making your own: [new-guard.md](new-guard.md).
