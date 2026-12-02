# check_draft_artifact

Last updated: 2026-11-29

**What it stops:** opening a draft that carries an attachment (an `ATTACH:` line) or a link other than your bio links (the LinkedIn and GitHub links in `data/profile.md`), when the draft has no `ARTIFACT:` line saying what the attachment or link is.

**Where you meet it:** the outreach-draft step, if the message links to a deck, a write-up or a job posting.

**Why it exists:** anything you send someone (a deck, a one-pager) is part of your search, and the repo can only track it if it is recorded. On 2026-10-23 the owner found that artifacts sent by email left no record anywhere the system reads, and approved this check on 2026-10-26. It is partial on purpose: a file you attach yourself in Gmail never passes through here, and `tools/sent_artifact_check.py` finds those after the send.

**What to do instead:** add one header line to the draft. For a plain link such as a job posting: `ARTIFACT: none (job posting)`. For something you built: `ARTIFACT: output/<company>/BUILD-LOG.md`, naming a build log that says who it is for. A rendered CV passes without a header.

**The general point:** the last step before something leaves your hands is the one place a check can still catch it. Checks belong at those points.

Source: `tools/check_draft_artifact.py`. Index: [docs/hooks.md](../hooks.md).
