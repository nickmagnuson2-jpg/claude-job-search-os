"""Tests for tools/convert_pdfs.py: which folder it reads and what its exit code says.

Each test runs a copy of the script inside a temp project, so the real files/ folder is
never read. pypdf is replaced by a stub: the script installs it with pip when the import
fails, and a test must not do that.
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

STUB = '''
class _Page:
    def __init__(self, text): self.text = text
    def extract_text(self): return self.text
class PdfReader:
    def __init__(self, path):
        text = open(path, encoding="utf-8").read()
        if text == "broken": raise ValueError("not a PDF")
        self.pages = [_Page(text)]
'''


@pytest.fixture
def project(tmp_path):
    (tmp_path / "tools").mkdir()
    shutil.copy(REPO_ROOT / "tools" / "convert_pdfs.py", tmp_path / "tools")
    (tmp_path / "stub").mkdir()
    (tmp_path / "stub" / "pypdf.py").write_text(STUB, encoding="utf-8")
    return tmp_path


def run(project, cwd=None, script="tools/convert_pdfs.py"):
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONPATH": str(project / "stub")}
    cwd = cwd or project
    return subprocess.run([sys.executable, script], cwd=cwd, env=env,
                          capture_output=True, text=True)


@pytest.mark.parametrize("cwd,script", [
    (".", "tools/convert_pdfs.py"),      # the documented command
    ("tools", "convert_pdfs.py"),        # a bare relative __file__
    ("stub", "../tools/convert_pdfs.py"),
])
def test_reads_the_repo_root_files_folder(project, cwd, script):
    (project / "files").mkdir()
    (project / "files" / "cv.pdf").write_text("Jordan Sample, Acme", encoding="utf-8")
    r = run(project, project / cwd, script)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Jordan Sample, Acme" in (project / "files" / "cv.txt").read_text(encoding="utf-8")


def test_does_not_read_tools_files(project):
    (project / "files").mkdir()
    (project / "tools" / "files").mkdir()
    (project / "tools" / "files" / "old.pdf").write_text("old", encoding="utf-8")
    r = run(project)
    assert "No PDF files found" in r.stdout
    assert not (project / "tools" / "files" / "old.txt").exists()


def test_missing_folder_is_a_failure_that_names_the_folder(project):
    r = run(project)
    assert r.returncode == 1
    assert f"Error: {project.resolve() / 'files'} not found" in r.stdout


def test_empty_folder_is_not_a_failure(project):
    (project / "files").mkdir()
    r = run(project)
    assert r.returncode == 0
    assert "No PDF files found" in r.stdout
    # sys.exit(None) ends with 0 as well, so the return value is read in process.
    (project / "check.py").write_text(
        "import sys; sys.path.insert(0, 'tools'); import convert_pdfs; "
        "sys.exit(0 if convert_pdfs.main() == 0 else 9)", encoding="utf-8")
    assert run(project, script="check.py").returncode == 0


def test_a_pdf_that_does_not_convert_is_a_failure(project):
    (project / "files").mkdir()
    (project / "files" / "a.pdf").write_text("broken", encoding="utf-8")
    (project / "files" / "b.pdf").write_text("Northwind", encoding="utf-8")
    r = run(project)
    assert r.returncode == 1
    assert "1/2 files converted" in r.stdout
    assert (project / "files" / "b.txt").exists()  # the others are still converted
