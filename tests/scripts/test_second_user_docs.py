"""Second-user doc fixes (SU-4, SU-6, 2026-11-29).

SU-6: examples/README.md's "How to remove" list was typed by hand and missed
data/location.yaml, so after cleanup the demo's San Francisco filter stayed on a new
user's job scans. The block now derives the list from examples/data itself, and removes a
file only while it is byte-identical to the demo copy, so a goals or profile file she has
already written is kept. These tests run the README's own block.

SU-4: docs/faq.md stated a job count ("nine ... eight active and one disarmed") that had
drifted from the folder (12 standing, 2 disarmed). It now points at install.sh status.
"""
import re
import shutil
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
README = REPO / "examples" / "README.md"
FAQ = REPO / "docs" / "faq.md"


def _remove_block(text=None):
    text = text if text is not None else README.read_text(encoding="utf-8")
    section = text.split("## How to remove", 1)[1]
    return re.search(r"```bash\n(.*?)```", section, re.S).group(1)


def _clone(tmp_path):
    shutil.copytree(REPO / "examples", tmp_path / "examples")
    shutil.copytree(REPO / "examples" / "data", tmp_path / "data")
    (tmp_path / "output").mkdir()
    (tmp_path / "output" / "demo.md").write_text("x", encoding="utf-8")
    return tmp_path


def _run(tmp_path, block):
    return subprocess.run(["bash", "-c", block], cwd=tmp_path, capture_output=True,
                          text=True)


def test_removal_deletes_every_demo_file_including_location(tmp_path):
    root = _clone(tmp_path)
    assert (root / "data" / "location.yaml").exists()
    r = _run(root, _remove_block())
    assert r.returncode == 0, r.stderr
    left = sorted(str(p.relative_to(root / "data")) for p in (root / "data").rglob("*")
                  if p.is_file())
    assert left == [], left
    assert [p for p in (root / "output").rglob("*") if p.is_file()] == [
        root / "output" / "demo.md"], "only the demo's own output goes"


def test_removal_keeps_and_names_a_file_the_user_edited(tmp_path):
    root = _clone(tmp_path)
    (root / "data" / "goals.md").write_text("my own goals\n", encoding="utf-8")
    r = _run(root, _remove_block())
    assert r.returncode == 0, r.stderr
    assert (root / "data" / "goals.md").read_text(encoding="utf-8") == "my own goals\n"
    assert "data/goals.md" in r.stdout, r.stdout
    assert not (root / "data" / "profile.md").exists()


def test_removal_leaves_files_the_demo_never_had(tmp_path):
    root = _clone(tmp_path)
    (root / "data" / "inbox.md").write_text("mine\n", encoding="utf-8")
    _run(root, _remove_block())
    assert (root / "data" / "inbox.md").exists()


def test_faq_states_no_job_count_and_names_the_status_command():
    text = FAQ.read_text(encoding="utf-8")
    para = next(l for l in text.splitlines() if "background automation" in l)
    assert not re.search(r"\b(one|two|three|four|five|six|seven|eight|nine|ten|eleven|"
                         r"twelve|\d+)\s+(`launchd` )?job", para), para
    assert "install.sh status" in para, para


def test_removal_keeps_output_the_user_generated(tmp_path):
    # Fable r1 F9: `rm -rf output/*` deleted CVs she generated while trying the demo.
    root = _clone(tmp_path)
    shutil.copytree(REPO / "examples" / "output", root / "output", dirs_exist_ok=True)
    (root / "output" / "my-real-cv.md").write_text("mine\n", encoding="utf-8")
    r = _run(root, _remove_block())
    assert r.returncode == 0, r.stderr
    assert (root / "output" / "my-real-cv.md").exists()
    demo = [p.relative_to(REPO / "examples" / "output")
            for p in (REPO / "examples" / "output").rglob("*") if p.is_file()]
    assert demo and not any((root / "output" / d).exists() for d in demo)


def test_gmail_setup_points_at_arm_not_install():
    # Fable r1 F5: gmail-fetch is optional, so `install` no longer schedules it.
    text = (REPO / "tools" / "gmail_fetch.py").read_text(encoding="utf-8")
    assert "install.sh install" not in text
    assert text.count("install.sh arm gmail-fetch") == 2
