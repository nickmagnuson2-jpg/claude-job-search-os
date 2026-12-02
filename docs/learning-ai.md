# Learning AI through your job search

Last updated: 2026-11-29

This repo runs a job search with Claude Code. Using it also shows how to work with an AI model: where it is reliable, where it is not, and what holds it to what you asked. This page is the map.

## Start here

1. **The basics of Claude Code.** Carl Vellotti's free course, [Claude Code for Everyone](https://ccforeveryone.com/), covers what Claude Code is and how to work with it. Module 0 and the start of Module 1 are enough to begin. (Course by Carl Vellotti, CC BY-NC-ND 4.0; linked here, not copied.)
2. **Your real setup.** Run `/start` in this repo. It walks you through your goals page, where your emails come from, your voice reference, one researched company and one outreach draft, saying at each step what Claude is doing and why. Nothing is ever sent for you.
3. **When something stops you.** Run `/explain`. It reads your session, finds the last check that blocked Claude, and explains what it stopped, why that rule exists and what to do instead, with a link to its page.

## Three ideas the repo is built on

- **A written rule is a request; a check is a rule.** A model follows instructions most of the time, and forgets them at the moment it is busiest. Things that must happen every time are checks (small scripts Claude Code runs before an action, called hooks) that block the mistake. Everything else is guidance.
- **You decide anything that leaves your hands.** Drafts open in Gmail for you to edit and send. Network git, installing a check and widening email access are yours to start.
- **Corrections compound.** When you correct the same thing twice, it can become a check of your own, so you stop correcting it. That is the last step of `/start`.

## The checks you are likely to meet

Each page says what the check stops, where in `/start` you would meet it, the real incident it came from (dated, with the owner's details removed), and what to do instead.

| Check | Stops | `/start` step |
|---|---|---|
| [check_banned_phrase](guardrails/check_banned_phrase.md) | listed stock phrases, and your own list | any document or draft |
| [check_new_toplevel_dir_protected](guardrails/check_new_toplevel_dir_protected.md) | a file in a new top-level folder that would become public | any new file |
| [check_gmail_read_mcp](guardrails/check_gmail_read_mcp.md) | reading Gmail through the connector beyond the level you chose | email source |
| [check_email_via_skill](guardrails/check_email_via_skill.md) | an email written outside the drafting skills | outreach draft |
| [check_draft_voice](guardrails/check_draft_voice.md) | patterns you do not write, in a draft | outreach draft |
| [check_draft_pleasantry](guardrails/check_draft_pleasantry.md) | a weekend send with no warm line, if your voice reference turns it on | outreach draft |
| [check_draft_weekday](guardrails/check_draft_weekday.md) | a weekday that does not match its date | outreach draft |
| [check_draft_artifact](guardrails/check_draft_artifact.md) | an attachment or link with no record of what it is | outreach draft |
| [check_todo_write_kwargs](guardrails/check_todo_write_kwargs.md) | the wrong form of the to-do command | logging |
| [check_bare_python](guardrails/check_bare_python.md) | `python` where macOS only has `python3` | any step |
| [check_network_git](guardrails/check_network_git.md) | git commands that reach a server, and `git stash` | any step |

The repo has more checks than these; they guard the owner's own files and workflows. All of them are listed in [docs/hooks.md](hooks.md).

**Your own:** [Making a guard of your own](guardrails/new-guard.md).
