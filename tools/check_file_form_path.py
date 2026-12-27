#!/usr/bin/env python3
"""check_file_form_path.py -- PreToolUse hook for Bash (S16 wave 1; RULINGs Q240 b, Q271 c,
Q287 d, Q288 a, Q289 b).

Outside text (a company or person name, a quote) reaches a command only by file: Python
writes it with outside_text.write_value, which names the file itself, and the command reads
it as "$(cat -- PATH)". Once filled, PATH is shell syntax inside the substitution, so a PATH
holding `;`, `$(`, a quote or a space can run or split: `echo "$(cat -- x; touch MARK)"`
creates MARK in bash and zsh.

The rule lives in tools/outside_text.py (file_form_refusals), imported, never copied. It
reads the command with the recognize-or-refuse reader in tools/shell_tokens.py and refuses:
  * a command the reader returns Unreadable that stops at a backtick or whose text may
    hold a form (outside_text._may_hold_form), naming the construct (narrows RULING
    Q287 d);
  * a running substitution, at any depth, holding a literal cat with a later separate --
    that is not exactly `cat -- PATH` (cat_bearing, G21 class 2);
  * `cat -- PATH` whose PATH is not a path write_value made (path_not_from_write_value,
    RULING Q288 a).
Every other command passes.

Exit codes:
  0 -- nothing refused, or the payload is not a JSON tool call with a command string
  2 -- BLOCKED, each refusal named with its offset and the fix; also a payload cut off by
       hook_runtime's size or time limit (the command could not be seen)
This hook never exits 1 (Claude Code reads 1 as allow): an error inside the check on a
command it was given is a refusal (exit 2).
"""
import sys

# Run as a script, Python puts this file's folder first on sys.path, so hook_runtime,
# outside_text and shell_tokens import from tools/ with no path change here.

SHOWN = 80
FIX = {
    "unreadable": "the reader does not model this construct, so the command cannot be "
                  "checked. Rewrite it without the construct (for example a script file run "
                  "with python3, or plain quoting).",
    "cat_bearing": "a $( ) body holding cat with a later -- must be exactly "
                   "$(cat -- PATH) with PATH a path outside_text.write_value returned, "
                   "unquoted, and nothing else in the body.",
    "path_not_from_write_value": "write the value to a file with the Write tool, run "
                                 "python3 tools/outside_text.py value-path on that file's path, and "
                                 "put the path it prints in the form (RULING Q288 a).",
}


TRUNCATED = object()


def _command():
    """The Bash command string; None when the payload is not usable (exit 0); TRUNCATED
    when stdin was cut off, so the command could not be seen (exit 2, hook_runtime's rule
    for a BLOCK-tier guard)."""
    try:
        from hook_runtime import read_payload
        p = read_payload()
        if p.truncated:
            return TRUNCATED
        # A payload that is not ok carries data == {}, so it falls through to None below.
        ti = p.data.get("tool_input")
        cmd = ti.get("command") if isinstance(ti, dict) else None
    except Exception:  # noqa: BLE001 - a payload that cannot be read is not judged
        return None
    return cmd if isinstance(cmd, str) and cmd else None


def main() -> None:
    command = _command()
    if command is None:
        sys.exit(0)
    if command is TRUNCATED:
        print("BLOCKED check_file_form_path: the hook payload was cut off before the end, so "
              "the command could not be checked; refused, not passed.", file=sys.stderr)
        sys.exit(2)
    try:
        from outside_text import file_form_refusals
        refusals = file_form_refusals(command)
    except Exception as e:  # noqa: BLE001 - a check that failed on a real command refuses
        print(f"BLOCKED check_file_form_path: the check failed on this command "
              f"({type(e).__name__}); refused, not passed.", file=sys.stderr)
        sys.exit(2)
    if not refusals:
        sys.exit(0)
    lines = ["BLOCKED check_file_form_path (S16): outside text reaches a command only as "
             "\"$(cat -- PATH)\" with PATH from outside_text.write_value."]
    for r in refusals:
        detail = r.detail if len(r.detail) <= SHOWN else r.detail[:SHOWN] + "..."
        lines.append(f"  {r.reason} at offset {r.offset}: {detail!r}. Fix: {FIX[r.reason]}")
    print("\n".join(lines), file=sys.stderr)
    sys.exit(2)


if __name__ == "__main__":
    main()
