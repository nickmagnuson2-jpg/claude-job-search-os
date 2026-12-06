"""The session guard in tests/conftest.py: every model CLI resolves to a stub.

Origin 2026-12-06: a Claude Code self-update removed the claude binary for a moment during
three landing suites, and tests that resolved the real binary failed on two branches that
did not touch them. These tests fail if the guard is removed or stops covering a model.
"""
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))

import codex_verify  # noqa: E402
from tests.conftest import STUB_RC  # noqa: E402


def test_every_model_cli_resolves_to_the_session_stub(_model_clis_are_stubs):
    for model in codex_verify.MODELS.values():
        found = Path(codex_verify.resolve_binary(model.argv[0]))
        assert found.parent == _model_clis_are_stubs, (
            f"{model.argv[0]} resolved to {found}, a real binary: a test result would then "
            "depend on what is installed and on when an installer runs")


def test_a_stub_refuses_to_act_as_a_model(_model_clis_are_stubs):
    name = codex_verify.MODELS["fable"].argv[0]
    proc = subprocess.run([str(_model_clis_are_stubs / name), "-p", "hi"],
                          capture_output=True, text=True)
    assert proc.returncode == STUB_RC
    assert "no test may run a real model CLI" in proc.stderr
