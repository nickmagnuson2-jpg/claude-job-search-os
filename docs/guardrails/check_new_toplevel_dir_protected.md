# check_new_toplevel_dir_protected

Last updated: 2026-11-29

**What it stops:** creating a file in a new top-level folder of the repo (for example `notes/ideas.md` when no `notes/` folder exists) unless that folder is either excluded from git or included in the data backup.

**Where you meet it:** any step where Claude saves something and picks a new folder for it, often a scratch file during the goals or research steps.

**Why it exists:** this repo is public. Your private files live in `data/` and `output/`, which git ignores, so they never reach the public copy. A new top-level folder has none of that protection: the next `git add -A` would publish it. And a folder git ignores but the backup does not know about is never backed up. Both happened to the owner, on 2026-08-16 and again on 2026-08-17.

**What to do instead:** put the file where it belongs: your own notes under `data/`, anything Claude generates under `output/`. If a new top-level folder is really needed, add it to `.gitignore` (private) or decide it is meant to be public, before writing into it.

**The general point:** where a file lands decides who can read it. A model picks folder names freely; this check makes the privacy decision explicit.

Source: `tools/check_new_toplevel_dir_protected.py`. Index: [docs/hooks.md](../hooks.md).
