# check_draft_weekday

Last updated: 2026-11-29

**What it stops:** a draft that pairs a weekday with a date that falls on a different weekday, such as "Monday, Dec 2" when Dec 2 is a Wednesday.

**Where you meet it:** the outreach-draft step, when the draft proposes a time to talk.

**Why it exists:** a model does not know what day it is unless it checks, and it often guesses a weekday for a date. The owner's rule "compute dates, never infer them" was broken a sixth time in an outbound draft that paired weekdays with the wrong dates; the check was built on 2026-10-14. A wrong weekday in a scheduling email costs the reader a reply asking which one you meant.

**What to do instead:** let Claude run `date` (or a calendar lookup) and correct the pair. A bare weekday ("talk Thursday") or a bare date is never checked.

**The general point:** when a fact can be computed, have the model compute it rather than state it. Dates, counts and totals are the common cases.

Source: `tools/check_draft_weekday.py`. Index: [docs/hooks.md](../hooks.md).
