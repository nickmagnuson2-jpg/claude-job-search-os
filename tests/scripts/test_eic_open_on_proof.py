"""A review opens only when record_sent's returned proof is gmail or owner; the manual `open`
command keeps its current path (page DP-121326-S7-1 v633 hash 648acc6a, G82).

The env fixture comes from test_eic_review.py, where a confirm gets a stand-in proof so the
later steps can be tested. The tests here that call a confirm put the real function back.
"""
import inspect
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import draft_capture as dc  # noqa: E402
import eic_review as er  # noqa: E402
from test_eic_review import EIC, draft, env, sent_to  # noqa: E402,F401

REAL_OPEN_REVIEW = dc._open_review          # taken at import, before any fixture replaces it


@pytest.fixture
def real_confirm(env, monkeypatch):
    monkeypatch.setattr(dc, "_open_review", REAL_OPEN_REVIEW)
    return env


def linked_capture():
    """A capture to the EIC that carries a networking link, as open_draft.py leaves it."""
    cid = dc.capture(draft(EIC), skill="draft-email")
    meta = dc.read_meta(cid)
    dc._write_meta(dc.store_dir() / cid, {**meta, "networking": {"contact": "Jane Doe"}})
    return cid


def test_a_confirm_with_no_link_opens_no_review(real_confirm):
    meta = dc.confirm(dc.capture(draft(EIC), skill="draft-email"), "unchanged")
    assert meta["status"] == "unchanged" and "eic_review" not in meta
    assert er.reviews() == []


@pytest.mark.parametrize("proof,opens", [("gmail", True), ("owner", True), (None, False)])
def test_a_linked_confirm_opens_a_review_only_when_the_send_was_proven(real_confirm, monkeypatch,
                                                                       proof, opens):
    monkeypatch.setattr(dc, "_record_networking",
                        lambda *a, **k: {"proof": proof, "changed": False})
    meta = dc.confirm(linked_capture(), "unchanged")
    assert (meta.get("eic_review") == "opened") is opens
    assert [r["status"] for r in er.reviews()] == (["open"] if opens else [])


def confirmed_meta(env):
    """A capture to the EIC confirmed sent, with no review opened yet by open_for."""
    meta = sent_to(EIC)
    path = er._record_path(meta["id"])
    path.unlink(missing_ok=True)
    return dc.read_meta(meta["id"])


@pytest.mark.parametrize("proof,opens", [("gmail", True), ("owner", True), ("manual", True),
                                         (None, False), ("recorded", False), ("anything", False)])
def test_open_for_opens_only_on_gmail_or_owner_proof_or_the_manual_path(env, proof, opens):
    meta = confirmed_meta(env)
    assert er.open_for(meta, proof=proof) is opens


def test_the_manual_open_path_is_unchanged(env):
    meta = confirmed_meta(env)
    assert er.open_for(meta) is True            # no proof argument: the manual `open` command


def test_open_review_in_confirm_works_with_or_without_the_proof_parameter(real_confirm, monkeypatch):
    meta = confirmed_meta(real_confirm)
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
