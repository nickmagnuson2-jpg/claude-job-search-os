"""Item 15 of swarm 121126: swarm sN-scratch folders are exempt from the build-log gate, nothing else.

Each test names the behaviour it protects: the scratch exemption, the company gate it must not
weaken, and the narrowness of the exemption (other swarm folders, near-miss folder names).
Set CBL_PATH to load a staged copy instead of tools/check_build_log_present.py.
"""
from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))

_path = os.environ.get("CBL_PATH") or str(REPO_ROOT / "tools" / "check_build_log_present.py")
_spec = importlib.util.spec_from_file_location("cbl_under_test", _path)
cbl = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cbl)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "output" / "acme").mkdir(parents=True)
    (tmp_path / "output" / "acme" / "acme.md").write_text("# Acme\n", encoding="utf-8")
    (tmp_path / "output" / "swarm-121126").mkdir(parents=True)
    return tmp_path


def write(repo: Path, rel: str) -> str | None:
    return cbl.decide("Write", {"file_path": rel, "content": "x = 1\n"}, root=repo)


def test_a_saved_py_in_a_swarm_scratch_folder_is_allowed(repo):
    assert write(repo, "output/swarm-121126/s3-scratch/saved/x.py") is None


def test_a_multi_digit_scratch_folder_is_allowed(repo):
    assert write(repo, "output/swarm-121126/s12-scratch/x.py") is None


def test_a_bash_write_into_swarm_scratch_is_allowed(repo):
    cmd = "cat > output/swarm-121126/s3-scratch/saved/x.py <<'E'\nx = 1\nE"
    assert cbl.decide("Bash", {"command": cmd}, root=repo, cwd=str(repo)) is None


def test_a_company_build_py_without_a_log_is_still_blocked(repo):
    msg = write(repo, "output/acme/build/x.py")
    assert msg and "BUILD-LOG" in msg


def test_a_swarm_py_outside_sn_scratch_is_still_blocked(repo):
    assert write(repo, "output/swarm-121126/other/x.py")


@pytest.mark.parametrize("folder", ["scratch", "s-scratch", "sx-scratch", "s3-scratch-old",
                                    "notes-s3-scratch", "S3-scratch"])
def test_near_miss_scratch_names_are_still_blocked(repo, folder):
    assert write(repo, f"output/swarm-121126/{folder}/x.py")


def test_a_scratch_folder_under_a_company_slug_is_still_blocked(repo):
    assert write(repo, "output/acme/s3-scratch/x.py")


def test_a_scratch_folder_deeper_than_the_first_level_is_still_blocked(repo):
    assert write(repo, "output/swarm-121126/other/s3-scratch/x.py")


def test_a_lettered_swarm_run_folder_is_allowed(repo):
    assert write(repo, "output/swarm-120826b/s3-scratch/x.py") is None


@pytest.mark.parametrize("slug", ["swarm-acme", "swarm-ai", "swarm-planning", "swarm121126",
                                  "swarmy-121126", "SWARM-121126", "swarm-12112", "swarm-1211263",
                                  "swarm-121126-acme", "swarm-121126bc", "overnight-121126"])
def test_a_slug_that_is_not_a_swarm_run_folder_is_still_blocked(repo, slug):
    """Codex and Grok F1/F2 on 0ef0e441: only swarm-<6 digits><optional letter> is exempt."""
    assert write(repo, f"output/{slug}/s3-scratch/x.py")
