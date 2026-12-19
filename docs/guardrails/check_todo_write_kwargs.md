# check_todo_write_kwargs

Values reach commands only by file: write each value to a file with the Write tool, at a path you choose yourself that uses only letters, digits, `.`, `_`, `-` and `/` and is never made from the value; run `PYTHONIOENCODING=utf-8 python3 tools/outside_text.py value-path` followed by that path, then put the path it prints where a command shows `<file:NAME>`, keeping the surrounding double quotes exactly as written.

Last updated: 2026-11-29

**What it stops:** adding a to-do with flags (`--task`, `--priority`, `--due`, `--notes`) when the to-do writer takes plain positional values.

**Where you meet it:** the logging step, when `/start` records your follow-up as a to-do.

**Why it exists:** `tools/todo_write.py add` takes its values in order, not as flags. A flag form is always rejected, so the attempt costs a turn and Claude tries again. The check was first written as a warning, and on 2026-05-28 the owner found that Claude Code never shows a warning from this kind of check, so it was changed to a block that shows the right form.

**What to do instead:** nothing on your side. Claude reruns it as `PYTHONIOENCODING=utf-8 python3 tools/todo_write.py add "$(cat -- <file:task>)" "$(cat -- <file:priority>)" "$(cat -- <file:due_date>)"`.

**The general point:** a check that only warns is invisible to the model in this setup. If the model needs to see it, the check has to block.

Source: `tools/check_todo_write_kwargs.py`. Index: [docs/hooks.md](../hooks.md).
