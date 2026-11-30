"""Tests for the friction_log.py append-time non-friction guard (D2-H1).

The auto-log hooks (log_tool_failure.py PostToolUseFailure, scan_transcript_
failures.py Stop) funnel through `friction_log.py append`. A failing test run or
success stdout must NOT be recorded as a tool friction. The guard rejects these
at the append chokepoint, reusing is_false_positive() (shared with dedup).
"""
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "tools" / "friction_log.py"

# Import the module for direct unit access to is_false_positive().
_spec = importlib.util.spec_from_file_location("friction_log", SCRIPT)
friction_log = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(friction_log)


# --- unit: is_false_positive classification ---------------------------------

@pytest.mark.parametrize("nature", [
    "[auto] ============================= test session starts ====================",
    "[auto] test_foo (tests.test_bar.TestX.test_foo) ... ok",
    "[auto] test_foo (unittest.loader._FailedTest.test_foo) ... ERROR",
    "[auto] test_x ... FAIL",
    "[auto] PDF written to /Users/x/out.pdf",
    "[auto] Total messages: 3",
    "[auto] -rw-r--r--@ 1 mag staff 2120 May 20 data/x.md",
    "audit-2026-05-21.md",
    # broadened patterns (echoed shell scaffolding, not frictions):
    "[auto] === rerun tests after cleanup ===",
    "[auto] ===== global reflect skill? =====",
    "[auto] ...............                                          [100%]",
    '[auto] """Shared pytest configuration for preprocessing script tests."""',
    "[auto] ?? tests/scripts/test_my_world_synthesis.py",
    f"[auto] 151 {os.path.expanduser('~')}/.claude/skills/ss/SKILL.md",
    "0",
    "[auto] <tool_use_error>Cancelled: parallel tool call Bash(git commit -m)",
    "[auto] test_route (unittest.loader._FailedTest.test_route) collection error",
])
def test_false_positives_detected(nature):
    assert friction_log.is_false_positive(nature) is True


@pytest.mark.parametrize("nature", [
    "[auto] (eval):1: command not found: python",
    "[auto] <tool_use_error>File has not been read yet.</tool_use_error>",
    "[auto] Unknown flag(s): --priority. todo_write.py is positional-only",
    "[auto] Traceback (most recent call last):",
    "Contact not found: Jordan",
    "No entry found for Acme AI / Strategist, Agent Development",
])
def test_real_frictions_not_flagged(nature):
    assert friction_log.is_false_positive(nature) is False


# --- cross-surface logical-friction collapse (the bare-`python` case) --------

def _dedup(led, dry_run=False):
    env = dict(os.environ, FRICTION_LEDGER=str(led), PYTHONIOENCODING="utf-8")
    cmd = [sys.executable, str(SCRIPT), "dedup"]
    if dry_run:
        cmd.append("--dry-run")
    r = subprocess.run(cmd, capture_output=True, text=True, env=env)
    return json.loads(r.stdout.strip().splitlines()[-1])


def _rows(led, *lines):
    """Write a ledger with the given pre-built table rows."""
    body = ("# Friction Log\n\n## Entries\n\n"
            "| Date | Surface | Nature | Fix | Occurrences | Promotion |\n"
            "|---|---|---|---|---|---|\n" + "\n".join(lines) + "\n")
    led.write_text(body, encoding="utf-8")
    return led


def test_dedup_never_merges_across_surfaces(tmp_path):
    """RULING Q10 (2026-11-16): each surface keeps its own count; dedup used to sum the same
    nature across surfaces onto one representative row (Codex + Grok P0 on 1a6c4750)."""
    led = _rows(
        tmp_path / "friction-log.md",
        "| 2026-06-02 | pipeline_staleness.py | (eval):1: command not found: python | — | 1 | — |",
        "| 2026-06-01 | remember_classify.py | (eval):1: command not found: python | — | 1 | — |",
        "| 2026-05-31 | bash:cd | (eval):1: command not found: python | — | 1 | — |",
        "| 2026-05-27 | networking_write.py | (eval):1: command not found: python | — | 1 | — |",
    )
    rep = _dedup(led)
    assert rep["rows_after"] == 4
    assert all(c["occurrences"] == 1 for c in rep["clusters"])
    assert rep["reconciles"] is True  # all 4 source rows accounted for


def test_dedup_sums_existing_counts(tmp_path):
    """occurrences = sum of rows' running counts, not row count."""
    led = _rows(
        tmp_path / "friction-log.md",
        "| 2026-05-27..2026-06-01 | tool:Edit | File has not been read yet. Read it first before writing | — | 3 | script-patch (mandatory) |",
        "| 2026-05-20..2026-05-26 | tool:Edit | File has not been read yet. Read it first before writing | — | 2 | memory (do now) |",
    )
    # Same surface on both rows: dedup no longer merges across surfaces (RULING Q10).
    rep = _dedup(led)
    assert rep["rows_after"] == 1
    assert rep["clusters"][0]["occurrences"] == 5  # 3 + 2, not 2


def test_dedup_keeps_distinct_natures_apart(tmp_path):
    """Different errors do NOT merge even at the same/low surface overlap."""
    led = _rows(
        tmp_path / "friction-log.md",
        "| 2026-06-02 | bash:cd | (eval):1: command not found: python | — | 1 | — |",
        "| 2026-06-02 | bash:cd | String to replace not found in file | — | 1 | — |",
    )
    rep = _dedup(led)
    assert rep["rows_after"] == 2


def test_dedup_drops_broadened_fp_rows(tmp_path):
    led = _rows(
        tmp_path / "friction-log.md",
        "| 2026-06-01 | bash:echo | === rerun tests after cleanup === | — | 1 | — |",
        "| 2026-06-02 | pipeline_staleness.py | (eval):1: command not found: python | — | 1 | — |",
    )
    rep = _dedup(led)
    assert rep["dropped_fp"] == 1
    assert rep["rows_after"] == 1
    assert rep["reconciles"] is True  # 1 dropped + 1 clustered == 2 source rows


def test_append_never_merges_across_surfaces(tmp_path):
    """RULING Q10 (2026-11-16): the same nature on a NEW surface opens its own row. A
    cross-surface merge moved occurrences onto another surface's promotion count (an
    auto-mode classifier timeout counted 12 times against check_public_pii.py)."""
    led = _rows(
        tmp_path / "friction-log.md",
        "| 2026-06-01 | remember_classify.py | (eval):1: command not found: python | — | 1 | — |",
    )
    out = _append(led, "pipeline_staleness.py", "(eval):1: command not found: python")
    assert out["action"] == "appended"
    assert out["occurrences"] == 1


# --- integration: append rejects FP natures, keeps real ones ----------------

def _ledger(tmp_path):
    led = tmp_path / "friction-log.md"
    led.write_text(
        "# Friction Log\n\n## Entries\n\n"
        "| Date | Surface | Nature | Fix | Occurrences | Promotion |\n"
        "|---|---|---|---|---|---|\n",
        encoding="utf-8",
    )
    return led


def _append(led, surface, nature):
    env = dict(os.environ, FRICTION_LEDGER=str(led), PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, str(SCRIPT), "append", surface, nature],
                       capture_output=True, text=True, env=env)
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_append_skips_test_output(tmp_path):
    led = _ledger(tmp_path)
    out = _append(led, "bash:cd", "[auto] test_x (tests.test_y.T.test_x) ... FAIL")
    assert out["status"] == "ok"
    assert out["action"] == "skipped"
    assert "| bash:cd |" not in led.read_text(encoding="utf-8")  # nothing written


def test_append_records_real_friction(tmp_path):
    led = _ledger(tmp_path)
    out = _append(led, "todo_write.py", "[auto] Unknown flag(s): --priority")
    assert out["action"] == "appended"
    assert out["occurrences"] == 1
    assert "todo_write.py" in led.read_text(encoding="utf-8")


def test_a_third_block_occurrence_emits_model_habit_not_script_patch(tmp_path):
    """Codex r3 F2 (P0) / Grok r3 F1: the emitted promotion_action must not tell the consumer
    to patch a hook that blocked as designed. Since the Kind column (2026-11-22) such a row
    is kind block-as-designed, which does not count toward the ladder at all, so no
    promotion is asked for; the stored rung stays model-habit."""
    led = _ledger(tmp_path)
    for _ in range(3):
        out = _append(led, "block:check_demo.py", "[auto-stop] BLOCKED: unquoted glob in x")
    assert out["occurrences"] == 3
    assert out["kind"] == "block-as-designed"
    assert out["promotion_action"] == "none"
    # The stored rung does not climb either (Codex r1 F2): a non-counting row keeps "—".
    assert out["row"].endswith("| 3 | — | block-as-designed |")


def test_a_third_ordinary_occurrence_still_emits_script_patch(tmp_path):
    led = _ledger(tmp_path)
    for _ in range(3):
        out = _append(led, "pipe_write.py", "[auto] usage: pipe_write.py update company new_stage")
    assert out["promotion_action"] == "script-patch"


def test_append_starts_the_ledger_on_a_new_users_first_entry(tmp_path):
    """A fresh clone has no memory/friction-log.md: the first append creates it with the
    ## Entries marker and the table header, then records the row (SU-10a). Before, it
    exited 1 "ledger not found"."""
    led = tmp_path / "memory" / "friction-log.md"
    env = dict(os.environ, FRICTION_LEDGER=str(led), PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, str(SCRIPT), "append", "pipe_write.py",
                        "refused a valid company name", "--fix", "quoted it"],
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["status"] == "ok" and out.get("created_file") is True
    text = led.read_text(encoding="utf-8")
    assert text.startswith("# Friction Log\n") and "## Entries" in text
    assert "| Date | Surface | Nature | Fix | Occurrences | Promotion | Kind |" in text
    assert "| pipe_write.py | refused a valid company name |" in text


def test_a_non_append_writing_command_creates_no_ledger_directory(tmp_path):
    """Only `append` may start a ledger, so only `append` creates its directory. Another
    writing command on a clone with no ledger reports it absent and leaves no empty
    directory behind (mutation survivor, main line 1051)."""
    led = tmp_path / "memory" / "friction-log.md"
    env = dict(os.environ, FRICTION_LEDGER=str(led), PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, str(SCRIPT), "dedup"], capture_output=True, text=True, env=env)
    assert r.returncode != 0
    assert not (tmp_path / "memory").exists()
