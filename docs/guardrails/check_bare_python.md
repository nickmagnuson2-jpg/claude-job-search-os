# check_bare_python

Last updated: 2026-11-29

**What it stops:** a shell command that runs `python` instead of `python3`.

**Where you meet it:** any step of `/start` that runs a script, usually when Claude types the command from habit.

**Why it exists:** macOS ships no `python` command, only `python3`, so `python script.py` always fails with `command not found` and costs a turn. Between 2026-05-27 and 2026-06-02 the owner's friction log recorded this same failure five times. A written note to use `python3` did not stop it; the check did.

**What to do instead:** nothing on your side. Claude reruns the command with `python3`. Every script in `tools/` is run as `PYTHONIOENCODING=utf-8 python3 tools/<script>.py`.

**The general point:** a model repeats small habits from its training data even after being told otherwise. When a mistake has exactly one correct fix, a check that blocks it is cheaper than a reminder.

Source: `tools/check_bare_python.py`. Index of all hooks: [docs/hooks.md](../hooks.md).
