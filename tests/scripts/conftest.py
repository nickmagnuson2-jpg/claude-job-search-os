"""Shared pytest configuration for preprocessing script tests."""
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

# Repository root — tests/scripts/ is two levels below root
REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures"
TOOLS_DIR = REPO_ROOT / "tools"


def run_script(script_name: str, *args, input_dir=None) -> dict:
    """Run a tools/ script and return parsed JSON output.

    Args:
        script_name: Script filename (e.g. 'todo_daily_metrics.py')
        *args: Additional CLI arguments passed to the script
        input_dir: Optional working directory override (default: REPO_ROOT)

    Returns:
        Parsed JSON dict from stdout

    Raises:
        subprocess.CalledProcessError: If script exits non-zero
        json.JSONDecodeError: If stdout is not valid JSON
    """
    script_path = TOOLS_DIR / script_name
    cmd = [sys.executable, str(script_path), *[str(a) for a in args]]
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding='utf-8',
        env={**os.environ, 'PYTHONIOENCODING': 'utf-8'},
        cwd=str(input_dir or REPO_ROOT),
        check=True,
    )
    return json.loads(result.stdout)


def run_script_raw(script_name: str, *args, input_dir=None):
    """Run a tools/ script WITHOUT check=True and return the CompletedProcess.

    Companion to run_script() for the many tools whose contract is an exit CODE plus
    JSON on stdout (ambiguous recipient -> 2, unrecognized status -> 3, ...). Those
    cases still print parseable JSON, so asserting on them requires a runner that does
    not raise. Callers do `json.loads(proc.stdout)` themselves.
    """
    script_path = TOOLS_DIR / script_name
    cmd = [sys.executable, str(script_path), *[str(a) for a in args]]
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding='utf-8',
        env={**os.environ, 'PYTHONIOENCODING': 'utf-8'},
        cwd=str(input_dir or REPO_ROOT),
    )


def write_fixture(tmp_path: Path, rel_path: str, content: str) -> Path:
    """Write dedented content to tmp_path/rel_path, creating parents as needed.

    Returns the path written. Shared by all write-script test files.
    """
    path = tmp_path / rel_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(content), encoding="utf-8")
    return path


@pytest.fixture
def fixtures_dir() -> Path:
    """Return path to tests/fixtures/ directory."""
    return FIXTURES_DIR


@pytest.fixture
def repo_root() -> Path:
    """Return path to repository root."""
    return REPO_ROOT


@pytest.fixture(autouse=True)
def _no_real_browser(monkeypatch):
    """No test may open a real browser tab.

    2026-10-28: a mutation run over tools/open_draft.py opened live Gmail tabs, because
    a mutant reached webbrowser.open before a test's own stub. Tests that want to see
    what was opened patch webbrowser.open themselves; that later patch wins. BROWSER=true
    covers any subprocess a test starts.
    """
    import webbrowser
    monkeypatch.setattr(webbrowser, "open", lambda *a, **k: True)
    monkeypatch.setattr(webbrowser, "open_new", lambda *a, **k: True)
    monkeypatch.setattr(webbrowser, "open_new_tab", lambda *a, **k: True)
    monkeypatch.setenv("BROWSER", "true")


@pytest.fixture(autouse=True)
def _launched_windows_run(monkeypatch):
    """launch_swarm.main waits up to two minutes for the sessions it opened. A test opens none, so
    there every window counts as running; test_launch_swarm_running.py tests the wait itself."""
    ls = sys.modules.get("launch_swarm")
    if ls is not None:
        monkeypatch.setattr(ls, "windows_not_running", lambda repo, windows: {})


@pytest.fixture(autouse=True)
def _brief_is_recorded(monkeypatch):
    """launch_swarm.main refuses a brief that brief_write.py did not write. Tests write theirs by
    hand, so there every brief counts as recorded; test_brief_recorded.py tests the refusal."""
    ls = sys.modules.get("launch_swarm")
    if ls is not None:
        monkeypatch.setattr(ls, "brief_record_problems", lambda brief, root: [])
