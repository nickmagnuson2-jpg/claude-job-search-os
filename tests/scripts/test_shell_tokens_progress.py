"""Progress guards in the tools/shell_tokens.py reader loops (Q321 b, 2026-12-18).

A mutated cursor update used to hang the reader (16 timed-out mutants in the 11-28 run).
Each loop now refuses when an iteration does not advance its cursor. These tests break the
cursor update in a COPY of the source and require a prompt _Refuse("no progress"); with the
guard removed the same copy loops forever and the alarm fails the test.
"""
from __future__ import annotations

import signal
import sys
import types
from pathlib import Path

import pytest

SRC = (Path(__file__).resolve().parents[2] / "tools" / "shell_tokens.py").read_text()


def _load(old: str, new: str, name: str):
    assert SRC.count(old) == 1, old
    mod = types.ModuleType(name)
    mod.__file__ = name
    sys.modules[name] = mod
    try:
        exec(compile(SRC.replace(old, new), name, "exec"), mod.__dict__)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return mod


def _alarm(_s, _f):
    raise TimeoutError("reader did not terminate")


@pytest.mark.parametrize("old,new,text", [
    ('            if s[i] in " \\t":\n                i += 1\n', '            if s[i] in " \\t":\n                i += 0\n', "  x"),
    ("val.append(c); mask.append(c); i += 1", "val.append(c); mask.append(c); i += 0", "abc"),
    ("                pos = end + 1\n", "                pos = end\n", "cat <<E\nx\nE\n"),
    ('cmd["end"] = i = w.span[1]', 'cmd["end"] = w.span[1]', "echo a"),
], ids=["blank", "word", "read_pending", "commands"])
def test_stalled_cursor_refuses_instead_of_hanging(old, new, text):
    mod = _load(old, new, "_shell_tokens_stalled")
    signal.signal(signal.SIGALRM, _alarm)
    signal.alarm(5)
    try:
        got = mod.read(text)
    finally:
        signal.alarm(0)
        sys.modules.pop("_shell_tokens_stalled", None)
    assert isinstance(got, mod.Unreadable), got
    assert got.construct == "no progress"


def test_unmutated_source_still_reads_normally():
    import importlib.util
    spec = importlib.util.spec_from_file_location("_shell_tokens_plain", Path(__file__).resolve().parents[2] / "tools" / "shell_tokens.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_shell_tokens_plain"] = mod
    try:
        spec.loader.exec_module(mod)
        got = mod.read("cat <<E\nx\nE\n  echo  a\\\n b")
    finally:
        sys.modules.pop("_shell_tokens_plain", None)
    assert not isinstance(got, mod.Unreadable), got
