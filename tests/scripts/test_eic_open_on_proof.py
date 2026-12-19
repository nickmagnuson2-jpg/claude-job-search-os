"""A review opens only when record_sent's returned proof is gmail or owner; the manual `open`
command keeps its current path (page DP-121326-S7-1 v633 hash 648acc6a, G82).

The proof parameter of eic_review.open_for is a guard-file edit (tools/eic_review.py) that is
proposed in output/swarm-121326/sec-2b-build/guard-edit.diff and not yet installed, so the
tests marked RED UNTIL INSTALL fail with a TypeError until it is. test_confirm_* pass before and
after: draft_capture._open_review passes the proof only when open_for takes it.
"""
import inspect
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import draft_capture as dc  # noqa: E402
import eic_review as er  # noqa: E402
from test_eic_review import EIC, env, sent_to  # noqa: E402,F401


def confirmed_meta(env):
    """A capture to the EIC confirmed sent, with no review opened yet by open_for."""
    meta = sent_to(EIC)
    path = er._record_path(meta["id"])
    path.unlink(missing_ok=True)
    return dc.read_meta(meta["id"])


# RED UNTIL INSTALL
@pytest.mark.parametrize("proof,opens", [("gmail", True), ("owner", True), ("manual", True),
                                         (None, False), ("recorded", False), ("anything", False)])
def test_open_for_opens_only_on_gmail_or_owner_proof_or_the_manual_path(env, proof, opens):
    meta = confirmed_meta(env)
    assert er.open_for(meta, proof=proof) is opens


def test_the_manual_open_path_is_unchanged(env):
    meta = confirmed_meta(env)
    assert er.open_for(meta) is True            # no proof argument: the manual `open` command


def test_open_review_in_confirm_works_with_or_without_the_proof_parameter(env, monkeypatch):
    meta = confirmed_meta(env)
    calls = []
    def old(m, now=None):
        calls.append(("old", None)); return True
    def new(m, now=None, proof="manual"):
        calls.append(("new", proof)); return True
    monkeypatch.setattr(er, "open_for", old)
    assert dc._open_review(meta, None, "gmail") and calls[-1] == ("old", None)
    monkeypatch.setattr(er, "open_for", new)
    assert dc._open_review(meta, None, "gmail") and calls[-1] == ("new", "gmail")
    assert dc._open_review(meta, None, None) and calls[-1] == ("new", None)
