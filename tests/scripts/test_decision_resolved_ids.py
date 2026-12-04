"""Tests for decision_write.resolved_ids: the ids of resolved events whose record_hash verifies.

Generic fixtures only (public repo).
"""
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[2] / "tools"
sys.path.insert(0, str(TOOLS))

import decision_write as dw  # noqa: E402


def resolved(qid: str) -> dict:
    return dw.sealed({"type": "resolved", "id": qid, "at": "2026-01-01T00:00:00+00:00",
                      "outcome": "a"})


def test_sealed_resolved_event_is_included():
    assert dw.resolved_ids([resolved("Q1")]) == {"Q1"}


def test_edited_resolved_event_is_excluded():
    edited = dict(resolved("Q1"), outcome="b")      # changed after sealing: hash no longer matches
    assert dw.resolved_ids([edited, resolved("Q2")]) == {"Q2"}


def test_unsealed_resolved_event_is_excluded():
    bare = {"type": "resolved", "id": "Q1", "outcome": "a"}
    assert dw.resolved_ids([bare]) == set()


def test_non_resolved_events_are_ignored():
    events = [dw.sealed({"type": "asked", "id": "Q1", "question": "x"}),
              dw.sealed({"type": "picked", "id": "Q2"}),
              resolved("Q3")]
    assert dw.resolved_ids(events) == {"Q3"}


def test_empty_list_gives_empty_set():
    assert dw.resolved_ids([]) == set()
