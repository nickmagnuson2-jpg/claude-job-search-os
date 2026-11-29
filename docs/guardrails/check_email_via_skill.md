# check_email_via_skill

Last updated: 2026-11-29

**What it stops:** Claude writing an email (a subject line, a greeting, a body, a sign-off) into a file outside the drafting skills.

**Where you meet it:** the outreach-draft step, if Claude tries to write a message directly instead of running `/cold-outreach`, `/draft-email` or `/follow-up`.

**Why it exists:** the drafting skills do three things a free-hand draft skips: they start from your own sent emails in `framework/voice-reference.md`, they make you state what the message is for before anything is written, and they stage the draft where the voice check (`check_draft_voice`) reads it. On 2026-05-20 the owner asked for a quick note and Claude wrote it straight into the chat, so none of those steps ran. A draft in the chat is out of this check's reach (it reads only files Claude writes), so that case rests on a written rule. This check holds the file case: a file outside the skills' own draft files is blocked when it looks like an email, meaning at least two of five markers: a `Subject:` line, a `To:` line with an address, a `Hi <Name>,` opener, a `BODY:` marker, and a "Best," or "Thanks," sign-off followed by the owner's first name (so that one matches only the owner's own sign-off). A file with fewer than two passes.

**What to do instead:** ask for the message through the skill: `/cold-outreach "<name>" "<company>"` for a first contact, `/follow-up` for a thread, `/draft-email` for anything else. "Draft something quickly" means a short run of the skill, not skipping it.

**The general point:** asking a model for a quick version of something usually removes the steps that made it good. Putting the good steps in a skill, and blocking the shortcut, keeps them.

Source: `tools/check_email_via_skill.py`. Index: [docs/hooks.md](../hooks.md).
