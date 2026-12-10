"""The people steps call the tools, not a copy of their contents.

/apply and /scan-contacts get hiring-side emails only through tools/contact_email_write.py (the
Clay Work Email waterfall or a self-published address), at most 3 lookups per role, and never
from a domain pattern; every Outreach Brief carries warm_path.py's output. The subroutine id lives
only in the tool's constant, so a skill cannot drift from it.
"""
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SKILLS = REPO / ".claude" / "skills"
APPLY = SKILLS / "apply" / "SKILL.md"
SCAN = SKILLS / "scan-contacts" / "SKILL.md"
COLD = SKILLS / "cold-outreach" / "SKILL.md"
BATCH = SKILLS / "outreach-batch" / "SKILL.md"
ID_RE = re.compile(r"\bt_[0-9A-Za-z]{18,}\b")  # the shape of a Clay subroutine id


def text(p: Path) -> str:
    return p.read_text(encoding="utf-8")


PEOPLE_STEP_TABLE = [
    ("apply calls the recorder", APPLY, r"contact_email_write\.py args"),
    ("apply records", APPLY, r"contact_email_write\.py record"),
    ("apply caps lookups", APPLY, r"at most 3 (Clay )?lookups per role"),
    ("apply runs the warm path tool", APPLY, r"warm_path\.py"),
    ("apply names the config", APPLY, r"tools/\.clay\.conf"),
    ("scan-contacts names the config", SCAN, r"tools/\.clay\.conf"),
    ("scan-contacts calls the recorder", SCAN, r"contact_email_write\.py args"),
    ("scan-contacts records", SCAN, r"contact_email_write\.py record"),
    ("scan-contacts caps lookups", SCAN, r"at most 3 (Clay )?lookups per role"),
    ("cold-outreach brief has a warm path item", COLD, r"\*\*Warm path\*\*"),
    ("cold-outreach warm path runs the tool", COLD, r"warm_path\.py"),
    ("outreach-batch names the warm path item", BATCH, r"Warm path"),
]


@pytest.mark.parametrize("label,path,pattern", PEOPLE_STEP_TABLE, ids=[r[0] for r in PEOPLE_STEP_TABLE])
def test_skill_carries_step(label, path, pattern):
    assert re.search(pattern, text(path)), f"{path.relative_to(REPO)} lacks /{pattern}/"


NO_GUESS_TABLE = [
    ("apply", APPLY),
    ("scan-contacts", SCAN),
]


@pytest.mark.parametrize("label,path", NO_GUESS_TABLE, ids=[r[0] for r in NO_GUESS_TABLE])
def test_no_domain_pattern_instruction(label, path):
    assert not re.search(r"establish the domain pattern", text(path), re.I)


@pytest.mark.parametrize("path", [APPLY, SCAN, COLD, BATCH], ids=lambda p: p.parent.name)
def test_no_subroutine_id_in_skill(path):
    assert not ID_RE.search(text(path))


def test_no_subroutine_id_in_the_public_tool():
    """The id lives only in the gitignored tools/.clay.conf (org ruling 2026-12-09)."""
    assert not ID_RE.search(text(REPO / "tools" / "contact_email_write.py"))
