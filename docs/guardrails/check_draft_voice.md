# check_draft_voice

Last updated: 2026-12-01

**What it stops:** opening a draft in Gmail when it contains a pattern you do not write. Which patterns:

- If your `framework/voice-reference.md` has a `## Voice Gate` section, its rows are the rules. You build that section from your own sent email with `/setup-voice` (template: `framework/templates/private-layer/voice-gate-section.md`).
- Without that section, only your own phrase list (`data/user-phrases.txt`) is checked, and with no list nothing is. No other user's rules apply, the owner's included.
- Either way, your own phrase list is added.

It also requires that the draft came from a drafting skill (`/cold-outreach`, `/draft-email`, `/follow-up`).

**Where you meet it:** the outreach-draft step, when the draft is opened for you to send.

**Why it exists:** the owner's drafts kept coming back with the same tells, and each was corrected by hand. On 2026-09-17 a post-call follow-up announced that something "stuck with" the writer instead of saying what it was; by 2026-09-23 the same correction to a closing line had been made four times, twice in 90 minutes while the rule was marked done. Each user's voice is different, so the rules come only from your own sent email: your Voice Gate section and your phrase list.

**What to do instead:** Claude rewrites the flagged line. If the check flags something you do write, the rule is wrong for you: change or remove that row in your Voice Gate section.

**The general point:** "sound like me" is not something a model can hold in mind. A short list of what you never write, taken from your own sent mail, is something it can be checked against.

Source: `tools/check_draft_voice.py`. Index: [docs/hooks.md](../hooks.md).
