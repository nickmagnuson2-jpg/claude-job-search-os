"""The people steps call the tools, not a copy of their contents.

/apply, /scan-contacts and /cold-outreach record every lookup and self-published address through
tools/contact_email_write.py (the Clay Work Email waterfall) and never take one from a domain pattern
(/cold-outreach also accepts an address the user gave or logged); /apply and
/scan-contacts cap it at 3 lookups per role, and /cold-outreach looks up one person; every Outreach Brief
carries warm_path.py's output. The subroutine id comes from the environment or the gitignored
tools/.clay.conf, never from a skill or the public tool.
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
    # The printed object is a run_subroutine_direct call (run_subroutine needs a search taskId).
    ("apply calls run_subroutine_direct", APPLY, r"`run_subroutine_direct`"),
    ("scan-contacts calls run_subroutine_direct", SCAN, r"`run_subroutine_direct`"),
    ("apply may call run_subroutine_direct", APPLY, r"allowed-tools:.*mcp__claude_ai_Clay__run_subroutine_direct"),
    ("scan-contacts may call run_subroutine_direct", SCAN,
     r"allowed-tools:.*mcp__claude_ai_Clay__run_subroutine_direct"),
    # A task still running after the polls is recorded pending, not failed.
    ("apply records a slow task as pending", APPLY, r"contact_email_write\.py record[\s\S]{0,400}--pending"),
    ("scan-contacts records a slow task as pending", SCAN, r"contact_email_write\.py record[\s\S]{0,400}--pending"),
    # scan-contacts can run before /apply made the folder; the recorder refuses a missing one.
    ("scan-contacts creates the record folder", SCAN, r"write the slug's folder's `\.gitkeep` with the Write tool"),
    # cold-outreach looks up a missing TO: address the same way (2026-12-15 Codex review F1, F2).
    ("cold-outreach calls the recorder", COLD, r"contact_email_write\.py args"),
    ("cold-outreach records", COLD, r"contact_email_write\.py record"),
    ("cold-outreach calls run_subroutine_direct", COLD, r"`run_subroutine_direct`"),
    ("cold-outreach records a slow task as pending", COLD, r"contact_email_write\.py record[\s\S]{0,400}--pending"),
    ("cold-outreach may call run_subroutine_direct", COLD,
     r"allowed-tools:.*mcp__claude_ai_Clay__run_subroutine_direct"),
    ("cold-outreach may poll the task", COLD, r"allowed-tools:.*mcp__claude_ai_Clay__get-task-context"),
    # Round 1 review 2026-12-17 (Codex F1, F2; Fable F1, F2).
    ("cold-outreach records a self-published address with it", COLD,
     r"--self-published \"\$\(cat -- <file:published_url>\)\""),
    ("cold-outreach creates the record folder with the Write tool", COLD,
     r"the Write tool creates a folder when it saves a file"),
    ("cold-outreach writes the record folder's slug by file", COLD,
     r"--folder output/\"\$\(cat -- <file:slug>\)\""),
    ("cold-outreach reads the networking Email column", COLD, r"`data/networking\.md`'s Email column"),
    # Round 2 review 2026-12-17: a --none row is also a task error, so it never stops a lookup.
    ("cold-outreach does not trust a --none row", COLD, r"`--none` row[^\n]{0,300}run one new lookup"),
    ("cold-outreach waits between polls", COLD, r"allowed-tools:.*Bash\(sleep 20\)"),
    ("cold-outreach logs the found address", COLD, r"networking_write\.py --repo-root \. add[^`]*--email"),
    ("cold-outreach shows the TO source", COLD, r"- TO: source:"),
    # Round 3 review 2026-12-17 (Codex F1, Fable F1, F2).
    ("cold-outreach records a task whose poll errored as pending", COLD,
     r"`get-task-context` errored after a task id came back[^\n]{0,200}--pending"),
    ("cold-outreach may run the networking writer", COLD,
     r"allowed-tools:.*Bash\(PYTHONIOENCODING=utf-8 python3 tools/networking_write\.py --repo-root \. add:\*\)"),
    ("cold-outreach reports an address that lands on the re-poll", COLD,
     r"tell the user the address landed and which Clay task it came from"),
    ("cold-outreach writes the address to an existing contact", COLD,
     r"networking_write\.py --repo-root \. update \"\$\(cat -- <file:roster_name>\)\" --email \"\$\(cat -- <file:email>\)\""),
    ("cold-outreach reads an earlier lookup first", COLD, r"contact-emails\.jsonl"),
    ("cold-outreach may run the recorder", COLD,
     r"allowed-tools:.*Bash\(PYTHONIOENCODING=utf-8 python3 tools/contact_email_write\.py:\*\)"),
]


OLD_CALL_TABLE = [
    ("apply", APPLY),
    ("scan-contacts", SCAN),
    ("cold-outreach", COLD),
]


@pytest.mark.parametrize("label,path", OLD_CALL_TABLE, ids=[r[0] for r in OLD_CALL_TABLE])
def test_no_instruction_to_pass_the_object_to_run_subroutine(label, path):
    assert not re.search(r"to `run_subroutine` unchanged", text(path))
    assert not re.search(r"then `run_subroutine` Work Email", text(path))


def test_cold_outreach_settles_the_address_before_staging():
    """The TO: lookup runs before the draft is staged, and a later address restages it.

    Codex review 2026-12-15 F3: a check placed after staging let open_draft.py read the earlier
    blank or generic TO: line.
    """
    s = text(COLD)
    address = s.find("**Before staging: the `TO:` address")
    stage = s.find("**1. Stage the draft.**")
    assert address != -1 and stage != -1, "cold-outreach lacks the address step or the stage step"
    assert address < stage, "the TO: address step must come before the draft is staged"
    step = s[address:stage]
    assert re.search(r"restage[\s\S]{0,200}marker", step), "the address step must restage and refresh the marker"


@pytest.mark.parametrize("label,path,pattern", PEOPLE_STEP_TABLE, ids=[r[0] for r in PEOPLE_STEP_TABLE])
def test_skill_carries_step(label, path, pattern):
    assert re.search(pattern, text(path)), f"{path.relative_to(REPO)} lacks /{pattern}/"


NO_GUESS_TABLE = [
    ("apply", APPLY),
    ("scan-contacts", SCAN),
    ("cold-outreach", COLD),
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


def test_cold_outreach_repolls_a_pending_task_before_opening():
    """The Still pending case polls once more before open_draft.py (Fable round 1 F1, round 2 F8)."""
    line = next(l for l in text(COLD).splitlines() if l.startswith("- **Still pending:**"))
    poll, opener = line.find("poll the task once more"), line.find("before `open_draft.py` runs")
    assert poll != -1 and opener != -1 and poll < opener
