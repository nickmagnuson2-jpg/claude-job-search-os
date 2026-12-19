"""Commands in /remember and /networking take a note, an email or a name only by file.

Origin: reviews of 2026-12-19, two P0 findings. A pasted email holding $(...) ran as code,
because both skills showed the text inside double quotes on the command line.
"""
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))

import outside_text  # noqa: E402

# Placeholders that stand for a fixed choice or an id the tools make, never outside text.
FIXED = {"<commitments|owed|touchpoints>", "<in|none>", "<id>"}


def raw_slots(text):
    """Blanks in a bash fence or a `python3 tools/` span; usage text such as `log <name>` is not a command."""
    return [s for s in outside_text.find_shell_slots(text)
            if s.placeholder not in FIXED and not s.command.startswith("#")
            and (s.context == "fence:bash" or "python3 tools/" in s.command)]


@pytest.mark.parametrize("skill", ["remember", "networking"])
def test_no_command_holds_outside_text_directly(skill):
    text = (REPO / ".claude" / "skills" / skill / "SKILL.md").read_text(encoding="utf-8")
    assert [(s.line, s.placeholder) for s in raw_slots(text)] == []


def test_the_check_sees_the_two_reported_commands():
    note = "```bash\npython3 tools/remember_classify.py --note \"[escaped $ARGUMENTS]\"\n```\n"
    log = "```bash\npython3 tools/networking_write.py log \"<name>\" --type note\n```\n"
    assert [s.placeholder for s in raw_slots(note)] == ["$ARGUMENTS"]
    assert [s.placeholder for s in raw_slots(log)] == ["<name>"]
