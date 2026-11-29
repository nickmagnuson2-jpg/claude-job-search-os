"""The owner's meeting identifiers come from data/profile.md's Name line plus the gitignored
tools/.owner-identity.txt, never from a name written in the code (S1 2026-11-29: the census
over every tracked file). Every name here is synthetic."""
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))
import meeting_vocab as mv  # noqa: E402


def _root(tmp_path, name: str | None) -> Path:
    (tmp_path / "data").mkdir()
    if name is not None:
        (tmp_path / "data/profile.md").write_text(f"# Profile\n\n- **Name:** {name}\n")
    return tmp_path


def test_the_profile_name_is_the_first_identifier(tmp_path):
    root = _root(tmp_path, "Robin Quillfeather")
    cfg = tmp_path / "ids.txt"
    cfg.write_text("# private\nrq@example.org\n")
    assert mv._load_owner_identifiers(cfg, repo_root=root) == ("robin quillfeather", "rq@example.org")


def test_no_profile_leaves_only_the_config_identifiers(tmp_path):
    cfg = tmp_path / "ids.txt"
    cfg.write_text("rq@example.org\n")
    assert mv._load_owner_identifiers(cfg, repo_root=_root(tmp_path, None)) == ("rq@example.org",)


def test_a_missing_config_degrades_to_the_profile_name(tmp_path):
    root = _root(tmp_path, "Robin Quillfeather")
    assert mv._load_owner_identifiers(tmp_path / "absent.txt", repo_root=root) == ("robin quillfeather",)
