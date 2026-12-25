#!/usr/bin/env python3
"""Run the hook files named on the command line in one process, each as if started alone.

.claude/settings.json holds the list of hooks. Exit 2 with the text of every blocking hook,
or when this program itself fails (a missing hook file, a crash); else exit 0 with the hooks'
own output. A hang or a kill blocks through "onFailure": "block" in settings.json.
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import traceback
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hook_runtime import read_stdin_bounded_ex  # noqa: E402


def run(path: str, source: bytes) -> tuple[int | str, str, str]:
    """(exit code or error text, stdout, stderr) of one hook."""
    sys.stdin.seek(0)
    sys.argv = [path]
    sys.modules["__main__"] = module = types.ModuleType("__main__")
    module.__file__ = path
    code = 0
    with contextlib.redirect_stdout(io.StringIO()) as out, \
            contextlib.redirect_stderr(io.StringIO()) as err:
        try:
            exec(compile(source, path, "exec"), module.__dict__)
        except SystemExit as stop:
            code = stop.code or 0
        except BaseException:
            code = traceback.format_exc()
    return code, out.getvalue(), err.getvalue()


def main(paths: list[str]) -> int:
    raw, cut_off = read_stdin_bounded_ex()
    if cut_off:
        print("BLOCKED: the hooks could not read the whole tool call.", file=sys.stderr)
        return 2
    sys.stdin = tempfile.TemporaryFile("w+", encoding="utf-8", newline="")
    sys.stdin.write(raw)
    sources = [(p, open(p, "rb").read()) for p in paths]
    output, blocks, broken = "", "", ""
    for path, source in sources:
        code, out, err = run(path, source)
        label = f"[tools/{os.path.basename(path)}]: "
        if code == 2:
            blocks += label + err
        elif code:
            broken += f"{label}hook failed, not blocking: {code}\n{err}"
        else:
            output += out
    if blocks:
        sys.stderr.write(blocks + broken)
        return 2
    if broken:
        output = json.dumps({**json.loads(output or "{}"), "systemMessage": broken})
    sys.stdout.write(output)
    return 0


if __name__ == "__main__":
    try:
        code = main(sys.argv[1:])
    except Exception:
        traceback.print_exc()
        code = 2
    sys.exit(code)
