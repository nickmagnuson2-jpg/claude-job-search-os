"""Tests for tools/check_module_imports.py — the PostToolUse import probe.

Origin 2026-08-07: an inserted line made tools/career_scanner/scanner.py unimportable
(`Path` referenced before `from pathlib import Path`). 1022 tests passed while it
was broken. Only a real import catches that class.

P3 (2026-12-02, wiring-gaps gap 1): a hard import error now goes to STDERR with EXIT 2,
because PostToolUse stdout at exit 0 never reaches the model. Before that change the probe
itself had to stop lying: it executed the module without registering it in sys.modules,
so every @dataclass module "failed" (18 of 277 tools/*.py; 246 warnings in 60 days).
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))

import check_module_imports as cmi  # noqa: E402

HOOK = Path(cmi.__file__)


def _env():
    # The hook imports hook_runtime from its own folder; a staged copy has none beside it.
    return {**os.environ, "PYTHONPATH": str(REPO_ROOT / "tools")}


def run_hook(file_path):
    """(exit code, stdout, stderr)."""
    payload = json.dumps({"tool_input": {"file_path": str(file_path)}})
    r = subprocess.run([sys.executable, str(HOOK)], input=payload, env=_env(),
                       capture_output=True, text=True, timeout=60)
    return r.returncode, r.stdout, r.stderr


def in_tools(tmp_path) -> Path:
    """The hook is scoped to tools/, so fixtures must live under a tools/ dir."""
    d = tmp_path / "tools"
    d.mkdir(exist_ok=True)
    return d


def test_clean_module_is_silent(tmp_path):
    m = in_tools(tmp_path) / "clean_mod.py"
    m.write_text("from pathlib import Path\nX = Path('.')\n", encoding="utf-8")
    rc, out, err = run_hook(m)
    assert rc == 0 and out.strip() == "" and err.strip() == ""


def test_a_dataclass_module_imports_cleanly(tmp_path):
    """RED on main: the probe never registered the module, so @dataclass raised
    "'NoneType' object has no attribute '__dict__'" and a clean module "failed"."""
    m = in_tools(tmp_path) / "dc_mod.py"
    # String annotations are what make dataclasses read sys.modules[cls.__module__].
    m.write_text("from __future__ import annotations\nfrom dataclasses import dataclass\n\n"
                 "@dataclass\nclass Row:\n    a: int = 1\n", encoding="utf-8")
    rc, out, err = run_hook(m)
    assert rc == 0, err
    assert "FAILS TO IMPORT" not in out + err


def test_python_outside_tools_is_ignored(tmp_path):
    """Scope decision 2026-08-07: only tools/ is probed, so a scratch script with
    import side effects is never executed by the hook."""
    m = tmp_path / "scratch.py"
    m.write_text("raise RuntimeError('should never be imported by the hook')\n",
                 encoding="utf-8")
    rc, out, err = run_hook(m)
    assert rc == 0 and out.strip() == "" and err.strip() == ""


def test_the_actual_regression_shape_exits_2_on_stderr(tmp_path):
    """Path used before pathlib is imported — valid syntax, fails at import. RED on main:
    exit 0 with the warning on stdout, which the model never sees."""
    m = in_tools(tmp_path) / "broken_mod.py"
    m.write_text(
        "import sys\n"
        "sys.path.insert(0, str(Path(__file__).resolve().parents[1]))\n"
        "from pathlib import Path\n",
        encoding="utf-8")
    import ast
    ast.parse(m.read_text(encoding="utf-8"))     # the cheaper check does NOT catch it
    rc, out, err = run_hook(m)
    assert rc == 2
    assert "FAILS TO IMPORT" in err and "NameError" in err
    assert out.strip() == ""


def test_syntax_error_exits_2(tmp_path):
    m = in_tools(tmp_path) / "syntax_mod.py"
    m.write_text("def broken(\n", encoding="utf-8")
    rc, _out, err = run_hook(m)
    assert rc == 2 and "SyntaxError" in err


@pytest.mark.parametrize("err_name,src", [
    ("AttributeError", "import os\nos.no_such_attribute_xyz\n"),
    ("ImportError", "from os import no_such_name_xyz\n"),
    ("TypeError", "len(5)\n"),
    ("ValueError", "int('x')\n"),
    ("IndentationError", "def f():\nreturn 1\n"),
])
def test_each_hard_error_exits_2(tmp_path, err_name, src):
    m = in_tools(tmp_path) / f"hard_{err_name.lower()}.py"
    m.write_text(src, encoding="utf-8")
    rc, _out, err = run_hook(m)
    assert rc == 2 and err_name in err


def test_missing_dependency_is_soft_not_a_defect_claim(tmp_path):
    m = in_tools(tmp_path) / "dep_mod.py"
    m.write_text("import a_package_that_does_not_exist_xyz\n", encoding="utf-8")
    rc, out, err = run_hook(m)
    assert rc == 0
    assert "missing dependency" in out
    assert "FAILS TO IMPORT" not in out + err


def test_an_error_outside_hard_errors_stays_exit_0(tmp_path):
    """Only the listed classes exit 2 (gap 1's scope); a module raising RuntimeError at
    import keeps the stdout note."""
    m = in_tools(tmp_path) / "rt_mod.py"
    m.write_text("raise RuntimeError('boom at import')\n", encoding="utf-8")
    rc, out, _err = run_hook(m)
    assert rc == 0 and "failed to import" in out


def test_a_timeout_fails_open(tmp_path, monkeypatch):
    monkeypatch.setattr(cmi, "TIMEOUT_SECONDS", 1)
    m = in_tools(tmp_path) / "slow_mod.py"
    m.write_text("import time\ntime.sleep(5)\n", encoding="utf-8")
    assert cmi._import_probe(m) == (True, "")


@pytest.mark.parametrize("name", ["notes.md", "data.json", "script.sh"])
def test_non_python_ignored(tmp_path, name):
    f = in_tools(tmp_path) / name
    f.write_text("whatever", encoding="utf-8")
    rc, out, err = run_hook(f)
    assert rc == 0 and out.strip() == "" and err.strip() == ""


def test_missing_file_fails_open(tmp_path):
    rc, out, err = run_hook(in_tools(tmp_path) / "gone.py")
    assert rc == 0 and out.strip() == "" and err.strip() == ""


def test_bad_json_fails_open():
    r = subprocess.run([sys.executable, str(HOOK)], input="{not json", env=_env(),
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0 and r.stdout.strip() == ""


def test_empty_payload_fails_open():
    r = subprocess.run([sys.executable, str(HOOK)], input="{}", env=_env(),
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0 and r.stdout.strip() == ""


def test_skipped_directory_ignored(tmp_path):
    d = in_tools(tmp_path) / "__pycache__"
    d.mkdir()
    m = d / "x.py"
    m.write_text("raise RuntimeError('boom')\n", encoding="utf-8")
    rc, out, err = run_hook(m)
    assert rc == 0 and out.strip() == "" and err.strip() == ""


def test_real_repo_modules_import_cleanly():
    """Live smoke against real files, including dataclass modules the old probe failed."""
    for rel in ("tools/inbox_lock.py", "tools/granola_auto_debrief.py",
                "tools/agent_collect.py", "tools/remember_apply.py",
                "tools/career_scanner/scanner.py",
                # dataclass modules the old probe failed falsely (P3 replay, 18 of 277)
                "tools/facts.py", "tools/merge_chain.py", "tools/run_metrics.py"):
        rc, out, err = run_hook(REPO_ROOT / rel)
        assert rc == 0, f"{rel}:\n{err}"
        assert "FAILS TO IMPORT" not in out + err, f"{rel} is broken:\n{out}{err}"
