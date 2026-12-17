"""tests for the design-page Fable stand-in in cross_model_gate (owner ruling 2026-12-16,
"Until you revoke it", logged in orchestration.md 22:47).

For a design-page review (a DESIGN-*.json page reviewed through codex_verify --page), Fable
stands in for Grok with no end date; Codex is still required. Every other review keeps the
dated stand-in, which ends after 2026-12-18.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import cross_model_gate as g  # noqa: E402


@pytest.fixture
def after_the_window(monkeypatch):
    """The dated stand-in and the sole window have both ended (after 2026-12-18)."""
    monkeypatch.setattr(g, "fable_standin_active", lambda today=None: False)
    monkeypatch.setattr(g, "fable_sole_active", lambda today=None: False)


CODEX_FABLE = {"openai", g.AUTHOR_FAMILY}


def test_a_page_review_with_codex_and_fable_passes_after_the_window(after_the_window):
    used: list = []
    assert g.families_cover(set(CODEX_FABLE), 2, used, "p", page=True) is True
    assert used == ["p"]


def test_a_non_page_review_with_codex_and_fable_fails_after_the_window(after_the_window):
    assert g.families_cover(set(CODEX_FABLE), 2, [], "p") is False
    assert g.families_cover(set(CODEX_FABLE), 2, [], "p", page=False) is False


def test_a_page_review_still_needs_codex(after_the_window, monkeypatch):
    assert g.families_cover({"xai", g.AUTHOR_FAMILY}, 2, [], "p", page=True) is False
    monkeypatch.setattr(g, "fable_standin_active", lambda today=None: True)
    assert g.families_cover({"xai", g.AUTHOR_FAMILY}, 2, [], "p", page=True) is False
    monkeypatch.setattr(g, "fable_sole_active", lambda today=None: True)
    assert g.families_cover({g.AUTHOR_FAMILY}, 2, [], "p", page=True) is False


def test_a_page_review_with_codex_and_grok_needs_no_standin(after_the_window):
    used: list = []
    assert g.families_cover({"openai", "xai"}, 2, used, "p", page=True) is True
    assert used == []


def test_fable_alone_with_codex_missing_never_covers_a_page(after_the_window):
    assert g.families_cover({g.AUTHOR_FAMILY}, 1, [], "p", page=True) is False


def test_page_standin_names_the_rule():
    assert g.page_standin(set(CODEX_FABLE)) is True
    assert g.page_standin({"openai", "xai", g.AUTHOR_FAMILY}) is False
    assert g.page_standin({"xai", g.AUTHOR_FAMILY}) is False
    assert g.page_standin({"openai"}) is False
    assert (g.PAGE_STANDIN_SLOT, g.PAGE_STANDIN_NEEDS) == ("xai", "openai")
