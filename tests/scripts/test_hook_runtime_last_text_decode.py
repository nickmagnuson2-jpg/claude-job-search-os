#!/usr/bin/env python3
"""hook_runtime.last_assistant_text never raises on a transcript it can open (P15,
2026-12-02).

Found while fixing Codex r1b 2.F1 on the staged check_email_block_in_chat: a non-UTF-8
byte in the transcript raised UnicodeDecodeError out of last_assistant_text, so every
Stop hook calling it exited 1, against the function's own docstring ("A missing or
unreadable file ... returns ''"). The same function also crashed on a non-string text
block, and treated an int transcript_path as a file descriptor.
"""
import importlib
import json
import os
import sys

import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO_ROOT, "tools"))

import hook_runtime as hr  # noqa: E402


def _assistant(text):
    return {"type": "assistant", "message": {"role": "assistant",
                                             "content": [{"type": "text", "text": text}]}}


def test_a_non_utf8_byte_is_replaced_not_raised(tmp_path):
    """RED on main: UnicodeDecodeError."""
    p = tmp_path / "t.jsonl"
    p.write_bytes(b"\xff\xfe not json\n" + (json.dumps(_assistant("final answer")) + "\n").encode())
    assert hr.last_assistant_text(str(p)) == "final answer"


def test_a_non_utf8_byte_inside_the_final_message_keeps_the_rest(tmp_path):
    p = tmp_path / "t.jsonl"
    line = json.dumps(_assistant("café ok"), ensure_ascii=False).encode()
    line = line.replace("é".encode(), b"\xe9")      # a raw latin-1 byte, not UTF-8
    assert b"\xe9" in line
    p.write_bytes(line + b"\n")
    out = hr.last_assistant_text(str(p))
    assert out.startswith("caf") and out.endswith(" ok")


@pytest.mark.parametrize("bad", [None, 7, ["x"], {"t": 1}])
def test_a_non_string_text_block_is_skipped(tmp_path, bad):
    """RED on main for every case: TypeError in the join."""
    rec = {"type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "text", "text": bad}, {"type": "text", "text": "kept"}]}}
    p = tmp_path / "t.jsonl"
    p.write_text(json.dumps(rec) + "\n", encoding="utf-8")
    assert hr.last_assistant_text(str(p)) == "kept"


@pytest.mark.parametrize("path", [None, b"/tmp/x", ""])
def test_a_transcript_path_that_is_not_a_string_is_empty(path):
    """RED on main for None (TypeError from open)."""
    assert hr.last_assistant_text(path) == ""


def test_an_int_transcript_path_is_not_opened_as_a_descriptor(tmp_path, monkeypatch):
    """open(3) reads whatever file descriptor 3 is. RED on main: the descriptor is opened."""
    import builtins
    opened = []
    real_open = builtins.open
    monkeypatch.setattr(builtins, "open",
                        lambda f, *a, **k: opened.append(f) or real_open(f, *a, **k))
    r, w = os.pipe()
    os.write(w, (json.dumps(_assistant("from a pipe")) + "\n").encode())
    os.close(w)
    try:
        assert hr.last_assistant_text(r) == ""
        assert r not in opened
    finally:
        try:
            os.close(r)
        except OSError:
            pass


@pytest.mark.parametrize("hook", ["check_derived_ratio", "check_scope_claim",
                                  "check_stale_file_claim"])
def test_every_stop_hook_uses_this_one_function(hook):
    """The fix reaches each Stop hook only if it calls this function, not a copy."""
    mod = importlib.import_module(hook)
    src = open(mod.__file__, encoding="utf-8").read()
    assert "last_assistant_text" in src
    assert getattr(mod, "last_assistant_text", None) is hr.last_assistant_text \
        or "hook_runtime.last_assistant_text" in src
