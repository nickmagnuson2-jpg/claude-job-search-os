"""check_derived_ratio and check_scope_claim read the transcript themselves, not through
hook_runtime.last_assistant_text, so P15's errors="replace" did not reach them: one
non-UTF-8 byte anywhere in the transcript raised UnicodeDecodeError (not OSError) out of
evidence_sets, and the Stop hook exited 1 on the very turn it would block (Fable 5.F1 on
P15, 2026-12-02). Each test fails on main and passes with errors="replace" on the open.
"""
import json
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[2] / "tools"
sys.path.insert(0, str(TOOLS))
import check_derived_ratio  # noqa: E402
import check_scope_claim  # noqa: E402


def _transcript(tmp_path) -> Path:
    good = {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": "17 of 40 files matched"}]}}
    p = tmp_path / "t.jsonl"
    # A raw 0xFF byte in an earlier line (a tool result that carried binary output), then a
    # well-formed record holding the evidence.
    p.write_bytes(b'{"type": "user", "message": {"content": "bad \xff byte"}}\n'
                  + (json.dumps(good) + "\n").encode("utf-8"))
    return p


@pytest.mark.parametrize("mod", [check_derived_ratio, check_scope_claim],
                         ids=["check_derived_ratio", "check_scope_claim"])
def test_a_non_utf8_byte_does_not_stop_evidence_being_read(tmp_path, mod):
    sets = mod.evidence_sets(str(_transcript(tmp_path)))
    printed = set().union(*sets) if sets else set()
    assert {"17", "40"} <= {str(x).removesuffix(".0") for x in printed}


@pytest.mark.parametrize("mod", [check_derived_ratio, check_scope_claim],
                         ids=["check_derived_ratio", "check_scope_claim"])
def test_a_transcript_of_only_bad_bytes_reads_as_no_evidence(tmp_path, mod):
    p = tmp_path / "t.jsonl"
    p.write_bytes(b"\xff\xfe\x00garbage\n")
    assert mod.evidence_sets(str(p)) == []
