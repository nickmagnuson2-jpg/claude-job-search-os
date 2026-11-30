# CLAUDE.local.md (private: git ignores this file at the repo root)

<!-- TEMPLATE. Copy this file to the REPO ROOT as CLAUDE.local.md and fill it. Claude Code
loads that file with CLAUDE.md every session. This copy is deliberately NOT named
CLAUDE.local.md: Claude Code also loads a CLAUDE.local.md from any folder it reads files
in, so a template under that name would become live instructions for whoever opened this
folder. Put here what is true only for you; the public CLAUDE.md holds what is true for
every user. Delete any section you do not need. -->

## Who I am

- Name and current situation: see `data/profile.md` and `data/goals.md` (both private). Do not restate them here; point to them.
- Titles I held, exactly as written in `data/profile.md`. Never describe a level or function I did not hold.

## My rules

<!-- One bullet per rule, each with the date you made it and why. For example:
     **No exclamation points in outreach** (2026-01-15): they read as forced in my emails.
     Enforced by my Voice Gate section, not only by this line. -->
- **<your rule>** (YYYY-MM-DD): <why>.

## My paths

- My memory folder: `~/.claude/projects/<your-project-slug>/memory/` (the slug is this repo's path with `/` replaced by `-`).
- Any private folder the assistant must never read: name it here. A line here is a note, not a block. To have it enforced, run `/new-guard` for a check that refuses reads of that path.

## How I want corrections handled

- When I correct a draft's wording, record it with `tools/lessons_write.py append-row`; when it comes back, `bump`.
- A phrase I correct twice goes into my phrase list through `tools/user_phrases_write.py add`, on my yes.
- A rule that needs a structural check gets a hook through `/new-guard`; I install the settings change myself.
