"""The owner's meeting identifiers come from data/profile.md's Name line plus the gitignored
tools/.owner-identity.txt, never from a name written in the code (S1 2026-11-29: the census
over every tracked file). Every name here is synthetic."""
import sys

import pytest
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


def test_the_owner_identifiers_have_a_neutral_name_and_the_old_import_still_resolves():
    # Fable r1 2045.F2: the constant and helper carried the owner's first name.
    assert mv.OWNER_IDENTIFIERS == mv.NICK_IDENTIFIERS        # alias for old importers
    assert callable(mv._is_owner)
    import subprocess as _sp
    r = _sp.run([sys.executable, "-c", "import sys; sys.path.insert(0, 'tools'); "
                 "import granola_auto_debrief"], cwd=str(REPO_ROOT), capture_output=True, text=True)
    assert r.returncode == 0, r.stderr



# --- mutation survivors (S1 7161c0a6) ---------------------------------------------------------

def test_profile_name_is_empty_text_without_a_profile(tmp_path):
    assert mv._profile_name(tmp_path) == ""


@pytest.mark.parametrize("attendee,mine", [
    ({"name": "Robin Quillfeather", "email": ""}, True),
    ({"name": "", "email": "rq@example.org"}, True),
    ({"name": "Casey Ortiz", "email": "casey@example.org"}, False),
    ({"name": "", "email": ""}, False),
])
def test_is_owner_matches_a_name_or_an_email_token(monkeypatch, attendee, mine):
    monkeypatch.setattr(mv, "OWNER_IDENTIFIERS", ("robin quillfeather", "rq@example.org"))
    assert mv._is_owner(attendee) is mine
    assert mv._is_nick(attendee) is mine


def test_the_module_imports_as_part_of_the_tools_package():
    import subprocess as _sp
    r = _sp.run([sys.executable, "-I", "-c",
                 f"import sys; sys.path.insert(0, {str(REPO_ROOT)!r}); import tools.meeting_vocab"],
                capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_a_missing_sealed_config_message_covers_a_lost_file_and_a_new_user(monkeypatch, tmp_path):
    """SU-23 (2026-11-29): the message told a second user to "restore" a file they never had.
    Fable r3 P0 on the first fix: telling everyone to create it empty invites the owner, whose
    file is lost or absent in a linked worktree, to switch sealing off (an empty file seals
    nothing). A missing file cannot be told apart from a lost one, so the message carries both
    branches: restore it if you had it, never create it empty then; create it empty only if
    you never had meetings to keep private."""
    monkeypatch.setattr(mv, "DEFAULT_SEALED_CONFIG", tmp_path / "absent.txt")
    msg = mv.unclassified_reason()
    low = msg.lower()
    assert ".sealed-meetings.txt" in msg and "tools/meeting_vocab.py" in msg
    assert "if you had this file" in low and "restore" in low
    assert "do not create it empty" in low
    assert "only if you have never had meetings to keep private" in low
    # The restore branch comes first: a reader who stops early must not reach "create it empty".
    assert low.index("restore") < low.index("create it empty only")


def test_the_guard_still_fails_closed_for_a_meeting_that_would_be_networking(monkeypatch, tmp_path):
    """The guard is unchanged: a call with an external attendee, which an empty config
    classifies as networking, stays unknown when the config is missing."""
    monkeypatch.setattr(mv, "DEFAULT_SEALED_CONFIG", tmp_path / "absent.txt")
    call = {"title": "Coffee", "attendees": [{"name": "Sam Carter", "email": "sam@example.com"}],
            "transcript": "Me: hi"}
    assert mv.classify_meeting(call) == "unknown"
    assert mv.classify_meeting(call, {"attendees": set(), "names": [], "keywords": []}) == "networking"
