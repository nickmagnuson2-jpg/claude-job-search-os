"""A test run cannot read the live draft-capture store (page DP-121326-S7-1 v582, G77 d).

draft_capture.store_dir() returns the main checkout's output/draft-captures when
DRAFT_CAPTURE_DIR is unset, and networking_write.py log reads it for a pending draft.
"""
import json
import os
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))
import draft_capture as dc  # noqa: E402
from vault_paths import main_checkout  # noqa: E402


def test_store_dir_is_never_the_main_checkouts_store_during_a_test():
    live = Path(main_checkout(REPO_ROOT)) / "output" / "draft-captures"
    assert os.environ.get("DRAFT_CAPTURE_DIR")
    assert dc.store_dir() != live and live not in dc.store_dir().parents
    assert dc.store_dir() != dc.REPO_ROOT / "output" / "draft-captures"


def test_a_pending_capture_in_the_main_checkout_store_is_not_seen(tmp_path, monkeypatch):
    fake_main = tmp_path / "main"
    d = fake_main / "output" / "draft-captures" / "20200101-000000-aaaaaa"
    d.mkdir(parents=True)
    (d / "meta.json").write_text(json.dumps(
        {"id": d.name, "kind": "email", "status": "opened", "contact": "Jane Doe"}), "utf-8")
    monkeypatch.setattr(dc, "main_checkout", lambda root: fake_main)
    # What an unisolated run would read: the contact has a pending draft.
    monkeypatch.delenv("DRAFT_CAPTURE_DIR")
    assert [m["id"] for m in dc.pending_for("Jane Doe")] == [d.name]
    # What the suite reads: its own empty store.
    monkeypatch.undo()
    assert dc.pending_for("Jane Doe") == []


def test_each_test_starts_with_an_empty_store_first():
    store = dc.store_dir()
    assert list(store.iterdir()) == []
    (store / "left-behind").mkdir()


def test_each_test_starts_with_an_empty_store_second():
    """Runs after the one above in file order: its leftover folder is gone."""
    store = dc.store_dir()
    assert not (store / "left-behind").exists()


@pytest.mark.parametrize("nth", [1, 2])
def test_the_store_adds_no_entry_to_pytests_base_folder(tmp_path_factory, nth):
    """One numbered folder per test made pytest list every earlier one, so each test cost
    more than the one before (measured 2026-12-24). The stores share one parent folder.
    Two tests, because a parent made anew per test shows only from the second one on."""
    store = Path(os.environ["DRAFT_CAPTURE_DIR"])
    assert store.is_dir()
    in_base = tmp_path_factory.getbasetemp().glob("capture-store*")
    assert [d for d in in_base if not d.is_symlink()] == [store.parent]   # pytest's "current" link
