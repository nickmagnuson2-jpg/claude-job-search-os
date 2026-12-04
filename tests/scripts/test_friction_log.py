"""L3 unit 2 (swarm 120226): friction_log FL1 and C3.

FL1 (output/swarm-120226/inventory/learning-friction-due.md section 2.6): `append` parsed the
matched row's count cell with int(), so one free-text count cell ("1 note") stopped every append
that matched its row, while the reader already used _occ_int.

C3 (Nick, 2026-12-02 14:22, item 3): `tool:*` and `bash:*` rows ride the model-habit rung, as
RULING Q9 put `block:*` there. A harness validation error on the model's own call, or a shell
word misused, has no script to patch. Surfaces and natures below are invented.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "tools" / "friction_log.py"
sys.path.insert(0, str(REPO / "tools"))
import friction_log as fl  # noqa: E402

HEAD = """# Friction Log

## Entries

| Date | Surface | Nature | Fix | Occurrences | Promotion | Kind |
|---|---|---|---|---|---|---|
"""


def run(ledger: Path, *args):
    r = subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True,
                       env={"FRICTION_LEDGER": str(ledger), "PYTHONIOENCODING": "utf-8",
                            "PATH": "/usr/bin:/bin"}, timeout=60)
    lines = (r.stdout or "").strip().splitlines()
    return r.returncode, (json.loads(lines[-1]) if lines else {}), r.stderr


def cells(ledger: Path, surface: str):
    for ln in ledger.read_text(encoding="utf-8").splitlines():
        c = [x.strip() for x in ln.strip().strip("|").split("|")]
        if len(c) > 1 and c[1] == surface:
            return c
    return None


def test_fl1_append_onto_a_free_text_count_cell_counts_up(tmp_path):
    led = tmp_path / "friction-log.md"
    led.write_text(HEAD + "| 2026-11-20 | widget_sync.py | widget parser rejects a flag | "
                   "[auto-logged] | 1 NOT a 1st fire: see note | — | friction |\n",
                   encoding="utf-8")
    code, out, err = run(led, "append", "widget_sync.py", "widget parser rejects a flag")
    assert code == 0, err
    assert out["occurrences"] == 2
    assert cells(led, "widget_sync.py")[4] == "2"


@pytest.mark.parametrize("surface", ["tool:Edit", "tool:mcp__x__y", "bash:ls", "bash:cat"])
def test_c3_tool_and_bash_surfaces_ride_the_model_habit_rung(surface):
    assert fl.promotion_for(3, surface, "friction") == fl.MODEL_HABIT_RUNG
    assert fl.promotion_for(9, surface, "friction") == fl.MODEL_HABIT_RUNG
    assert fl.promotion_for(2, surface, "friction") == "memory (do now)"


@pytest.mark.parametrize("surface", ["widget_sync.py", "inline python3 (heredoc)",
                                     "inline:json", "harness:permission"])
def test_c3_script_surfaces_keep_the_script_patch_rung(surface):
    assert fl.promotion_for(3, surface, "friction") == "script-patch (mandatory)"


def test_c3_append_reports_model_habit_action_for_a_tool_row(tmp_path):
    led = tmp_path / "friction-log.md"
    led.write_text(HEAD + "| 2026-11-20 | tool:Edit | File has not been read yet | "
                   "[auto-logged] | 2 | memory (do now) | friction |\n", encoding="utf-8")
    code, out, err = run(led, "append", "tool:Edit", "File has not been read yet")
    assert code == 0, err
    assert out["promotion_action"] == "model-habit"
    assert cells(led, "tool:Edit")[5] == fl.MODEL_HABIT_RUNG


def test_c3_block_surface_unchanged():
    assert fl.promotion_for(3, "block:check_widget.py", "friction") == fl.MODEL_HABIT_RUNG
