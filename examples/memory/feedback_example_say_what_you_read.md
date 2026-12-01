---
name: feedback_example_say_what_you_read
description: Example rule. Outreach openers name what was read and why it matters, never "I read how ..."
metadata:
  node_type: memory
  type: feedback
  occurrences: 2
  promoted: "script, 2026-01-20"
  reopen_gate: "a 3rd fire after the phrase-list row means the row is too narrow; widen it"
  reopen_at: 3
  last_cited: 2026-01-20
---

<!-- EXAMPLE. A memory rule file as the assistant writes one after you correct it. Your real
files live in ~/.claude/projects/<your-project-slug>/memory/, not here. Template:
framework/templates/private-layer/memory-rule.md -->

**Rule:** An outreach opener states what I read and why it matters to me. It never starts "I read how ...".

**Why:** "I read how" reports the reading instead of saying something about it, so the reader learns nothing in the first line.

**Origin:** 2026-01-15, a cold email draft opened "I read how your team rebuilt onboarding." I changed it to the point I took from the post. Same opener again 2026-01-20.

**How to apply:** Before an opener that reports reading, write the one thing from the piece that connects to my work.

**Next tier:** done. At the 2nd correction it went into the phrase list:
`tools/user_phrases_write.py add --phrase "I read how" --replacement "say what you read and why it matters"`.
Both hooks now block it.
