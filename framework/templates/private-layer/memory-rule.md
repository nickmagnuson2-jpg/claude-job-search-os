---
name: feedback_<short-kebab-case-slug>
description: <one line: what the rule is, used to decide when to recall it>
metadata:
  node_type: memory
  type: feedback
  occurrences: 1
  promoted: no
  reopen_gate: "<when to revisit, naming a number, e.g. 'promote to a gate at the 2nd fire'>"
  reopen_at: 2
  last_cited: YYYY-MM-DD
---

**Rule:** <the rule, stated plainly>

**Why:** <the reason, so a later session can judge an edge case>

**Origin:** <date and what happened: the draft, the correction, your words>

**How to apply:** <the test: "when X happens, do Y">

**Next tier:** <where the rule goes if it recurs: the phrase list (`tools/user_phrases_write.py`), the Voice Gate section, or a hook (`/new-guard`)>
