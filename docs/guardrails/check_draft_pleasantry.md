# check_draft_pleasantry

Last updated: 2026-11-29

**What it stops:** opening a draft in Gmail on a Friday, Saturday or Sunday, or within a day of a major US holiday, when the message has no warm line at the start or end.

**Where you meet it:** the outreach-draft step, when the draft is opened for you to send.

**Why it exists:** a note that lands on someone's weekend reads better with one human line ("hope the weekend is going well"). The owner's voice reference asked for that, and a pre-send checklist inside `/follow-up` repeated it after three misses. It was still skipped a fourth time, on 2026-07-24, a Friday send to a contact at a company the owner was pursuing. A checklist inside a skill depends on the model remembering to run it; this check does not.

**What to do instead:** add one line in your own words at the start or the end, then open the draft again. On an ordinary weekday the check stays silent; the line is optional then.

**The general point:** a model treats a written checklist as advice. If a step must happen every time, it has to be something that runs, not something to read.

Source: `tools/check_draft_pleasantry.py`. Index: [docs/hooks.md](../hooks.md).
