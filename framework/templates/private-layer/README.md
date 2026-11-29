# Your private layer: how this repo learns your rules

The public repo ships the same tools and rules to everyone. What makes it yours is a private layer: files that live only in your clone (git ignores them) and that the assistant reads every session. This folder holds a template for each one. Copy what you need; nothing here runs until you do.

The layer has four parts, from least to most enforced.

| Part | Lives at | Who writes it | What it does |
|---|---|---|---|
| Your instructions | `CLAUDE.local.md` (repo root) | you | Loaded with `CLAUDE.md` every session: facts about you and rules only you need. Template: `claude-local.template.md` in this folder (copy it to the repo root as `CLAUDE.local.md`). |
| Your memory | `~/.claude/projects/<your-project-slug>/memory/` | the assistant, when you correct it | One file per rule, recalled when relevant. Example: `examples/memory/feedback_example_say_what_you_read.md`. |
| Your corrections log | `memory/lessons.md` | `tools/lessons_write.py` | One row per correction to a draft; `bump` counts each time it comes back. `/setup-voice` installs it from `examples/memory/lessons.md`. |
| Your gates | `data/user-phrases.txt`, the `## Voice Gate` section of `framework/voice-reference.md`, and any `tools/check_*.py` you add | `tools/user_phrases_write.py`, `/setup-voice` (its Voice Gate step, or paste `voice-gate-section.md` yourself), `/new-guard` | Checks that block a write before it happens. These are the only part that holds without the assistant remembering. |

## How a correction moves up

1. **You correct a draft once.** The assistant records it with `lessons_write.py append-row`. Nothing is enforced yet: one correction can be a one-off.
2. **The same correction comes back.** `lessons_write.py bump` makes it Occurrences 2. `/cold-outreach` Step 0 offers to promote it.
3. **You say yes.** A writing habit goes into the Voice Rules section of your `framework/voice-reference.md`. If the correction names a phrase you never want, it also goes into your phrase list:
   ```
   PYTHONIOENCODING=utf-8 python3 tools/user_phrases_write.py add --phrase "I read how" --replacement "say what you read and why it matters"
   ```
   From then on, two hooks block that phrase: `check_banned_phrase.py` (any `.md`, `.markdown`, `.mdx` or `.txt` file the assistant writes with Write or Edit; text written through a shell command is not checked) and `check_draft_voice.py` (any email draft before it opens).
4. **A rule a phrase list cannot express** (a check on a file's structure, a command you never want run) becomes its own hook. Run `/new-guard`: it scaffolds the check, its tests and a replay over your own past sessions, and stages the settings change for you to install.

Why the ladder: a rule written in a file depends on the assistant reading and applying it at the right moment, and that fails more often than it seems. A gate runs on every write whether anyone remembers it or not. So rules start as cheap notes and move into gates once they have proved they recur.

## Whose rules judge your drafts

`check_draft_voice.py` carries the repo owner's measured habits (no em dashes, no semicolons, and others). Those are one person's voice. When your `framework/voice-reference.md` has a `## Voice Gate` section, the check uses your rows instead, and your phrase list either way. `/setup-voice` writes the section from counts in your own sent email when your copy of the skill has its Voice Gate step (Step 4); without that step, paste the sample from `voice-gate-section.md` here and edit the rows.

## Files in this folder

- `claude-local.template.md`: your instructions, with the sections most users fill. Copy it to the repo root as `CLAUDE.local.md`; it is not named that here because Claude Code would load it as live instructions from this folder.
- `memory-rule.md`: the shape of one memory rule file.
- `user-phrases.txt`: what your phrase list looks like (the writer creates the real one; do not copy this over it).
- `voice-gate-section.md`: a sample `## Voice Gate` section for your voice reference.
