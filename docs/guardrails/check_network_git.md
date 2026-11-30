# check_network_git

Last updated: 2026-11-29

**What it stops:** git commands that reach a server (`git fetch`, `pull`, `push`, `ls-remote`, `clone` of a remote, and similar) when Claude types them, in any form: `git -C <dir> pull`, after a `cd`, inside `bash -c` or `$(...)`. It also stops `git stash` except `list`, `show` and `create`.

**Where you meet it:** any step, most often when Claude wants to update the repo or set work aside before trying something.

**Why it exists:** on the owner's machine every git remote signs in with a hardware key that asks for a fingerprint. A network git command started by Claude raises a prompt the person did not start, which they either deny as a surprise or approve without knowing what for. That happened on 2026-11-04 and 2026-11-05, both times from a skill step that told Claude to run `git ls-remote`. The `git stash` part was added on 2026-11-25: the stash list is shared by every copy of the repo on the machine, so one session's stash can bury or pop another's, and it had done so six times.

**What to do instead:** run network git yourself, with a `!` in front so it runs in your session: `! git pull`. Instead of a stash, copy the file aside, or look at the committed version with `git show HEAD:<path>`.

**The general point:** some actions should start only when you start them, because their side effects (a sign-in prompt, a push to a shared server) are yours. A check can hold that line even when an instruction somewhere tells Claude to cross it.

Source: `tools/check_network_git.py`. Index: [docs/hooks.md](../hooks.md).
