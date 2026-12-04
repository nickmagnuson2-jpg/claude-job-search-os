"""The owner's bare surname is public-safe (git author name, README credit) and stays off
the BLOCK tier; it is read from data/profile.md at run time, never written in the code
(S1 2026-11-29: the census over every tracked file). The full phrase still blocks.
Every name here is synthetic."""
import json
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))
import gen_pii_denylist as g  # noqa: E402

SCRIPT = REPO_ROOT / "tools" / "gen_pii_denylist.py"


def _root(tmp_path, profile: str | None) -> Path:
    (tmp_path / "data").mkdir()
    if profile is not None:
        (tmp_path / "data/profile.md").write_text(profile)
    # A contact who shares the owner's surname: the case that promoted the bare surname.
    (tmp_path / "data/networking.md").write_text(
        "# Networking\n\n### Casey Quillfeather\n- **Company:** Nowhere\n")
    (tmp_path / "data/job-pipeline.md").write_text("# Pipeline\n")
    return tmp_path


def _dry(root: Path) -> dict:
    r = subprocess.run([sys.executable, str(SCRIPT), "--repo-root", str(root), "--dry-run"],
                       capture_output=True, text=True,
                       env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_owner_keep_reads_the_surname_from_the_profile(tmp_path):
    root = _root(tmp_path, "# Profile\n\n- **Name:** Robin Quillfeather\n")
    assert g.owner_keep(root) == {"quillfeather"}


def test_no_profile_means_no_owner_exemption(tmp_path):
    assert g.owner_keep(_root(tmp_path, None)) == set()


def test_the_owner_surname_is_not_blocked_but_the_full_phrase_is(tmp_path):
    out = _dry(_root(tmp_path, "# Profile\n\n- **Name:** Robin Quillfeather\n"))
    toks = {t.lower() for t in out["tokens"]}
    assert "quillfeather" not in toks
    assert "casey quillfeather" in toks


def test_without_the_profile_the_bare_surname_blocks(tmp_path):
    # The control: the exemption comes from the profile, not from a literal in the code.
    out = _dry(_root(tmp_path, None))
    assert "quillfeather" in {t.lower() for t in out["tokens"]}
