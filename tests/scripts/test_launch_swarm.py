"""Tests for tools/launch_swarm.py: an overnight swarm launches only from a brief that passes
brief_check, and each session's prompt is written by the launcher.

Spec: output/overnight-112126/DECISIONS.md row C1; org rulings 2026-11-23 (three checks from
that morning's fires: brief org vs launch org, a log file per section plus the logging block
in the prompt, NEEDS-OWNER.md before any window). Template: framework/templates/overnight-brief.md.
Every fixture is synthetic (session names proj-org, proj-standby).
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import launch_swarm as ls  # noqa: E402

TEMPLATE = ROOT / "framework" / "templates" / "overnight-brief.md"
REQUIREMENTS_PLACEHOLDER = ("<the rules-table rows and RULING ids this section must keep; every item cites a "
                            "RULING id (Q104), a rules-table row slug, or a path:line>")
OUTSIDE_LINE = ("- **Outside check:** run `python3 tools/probe.py` against `data/workstreams/filled.md`; "
                "pass: 3 rows")


def filled_template() -> str:
    """The shipped template with every placeholder filled the way an org would fill it."""
    t = TEMPLATE.read_text()
    t = re.sub(r"<!--.*?-->", "", t, flags=re.S)
    t = t.replace("<org-session-name>", "proj-org").replace("<standby-session-name>", "proj-standby")
    t = t.replace("<second-standby-session-name>", "proj-standby-b")
    t = t.replace("<MMDDYY>", "010126").replace("<MMDD>", "0101").replace("YYYY-MM-DD", "2026-01-01", 2)  # title and date lines; rule 12 keeps the format text
    t = t.replace("<conversations / applications / speed>", "speed")  # Codex r1 F2: a real value, not "filled"
    t = t.replace("| <S1> |", "| S1 |")  # Codex r2 F1: a backlog row names a real section
    # S5 (2026-11-28): the section fields an org fills with real values, not "filled".
    t = t.replace("<YYYY-MM-DD HH:MM>", "2026-01-01 00:00")
    t = t.replace("<branches that must already be on main, or none>", "none")
    t = t.replace("<NEEDS-OWNER rows this section depends on, or none>", "none")
    t = t.replace("<product / factory / owner-only>", "factory")  # design checklist item 9
    # C1 ready-by-morning (2026-12-04): every Requirements item cites a source.
    t = t.replace(REQUIREMENTS_PLACEHOLDER, "Q104 (at most 3 review rounds); `tools/launch_swarm.py:115`; filled")
    # S1 events-s1-1206: the launch event's branch and RULING ids come from these two lines.
    t = re.sub(r"^- \*\*Rulings:\*\* .*$", "- **Rulings:** Q121, Q122", t, flags=re.M)
    t = re.sub(r"^- \*\*Branch:\*\* .*$", "- **Branch:** events-x", t, flags=re.M)
    t = re.sub(r"^- \*\*Outside check:\*\* .*$", OUTSIDE_LINE, t, flags=re.M)
    t = t.replace("<YYYY-MM-DDTHH:MM-08:00>", "2099-01-01T06:00-08:00")   # the window end; far off, so main() never sees it passed
    t = re.sub(r"<[^<>\n]*>", "filled", t)
    return t


@pytest.fixture
def run_dir(tmp_path):
    d = tmp_path / "output" / "overnight-010126"
    d.mkdir(parents=True)
    (d / "NEEDS-OWNER.md").write_text("# Needs owner\n")
    ws = tmp_path / "data" / "workstreams"
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "filled.md").write_text("# filled\n")   # the filled template's Governing workstream
    return d


def ledger_file(root: Path) -> Path:
    return root / "tools" / ".cross-model-ledger.jsonl"


def framed(text: str) -> str:
    """A review target the way /verify inlines a brief (ledger 1323-1332)."""
    return "Plan review of the brief. BAR: ... ===BRIEF START===\n" + text + "\n===BRIEF END==="


def add_row(root: Path, brief: str, model: str = "codex", family: str = "openai", drop=(),
            frame: bool = True, **extra) -> int:
    """Append one ledger row reviewing `brief`; returns its run number (finding_write's numbering)."""
    target = framed(brief) if frame else brief
    import json
    f = ledger_file(root)
    f.parent.mkdir(parents=True, exist_ok=True)
    row = {"recorded": "2026-01-01T00:00:00+00:00", "target": target, "paths": [], "findings": [],
           "waived": False, "model": model, "family": family, "rc": 0, "report_written": True,
           "verified": True, "tree": None}
    row.update(extra)
    for k in drop:
        row.pop(k)
    with f.open("a") as fh:
        fh.write(json.dumps(row) + "\n")
    return len([ln for ln in f.read_text().splitlines() if ln.strip()])


def review(root: Path, text: str) -> None:
    """A Codex and a Grok review of this exact text."""
    add_row(root, text, "codex", "openai")
    add_row(root, text, "grok", "xai")


@pytest.fixture(autouse=True)
def tmp_ledger(tmp_path, monkeypatch):
    """brief_check's default ledger is the test's tmp root, never the real one."""
    monkeypatch.setattr(ls, "LEDGER_ROOT", tmp_path)
    return tmp_path


@pytest.fixture(autouse=True)
def no_retro_state(monkeypatch):
    """brief_check's retro part reads the clock (a swarm's own stem is excused only until noon the
    next day), so the lesson tests here failed after noon. The retro part is tested through
    brief_check in tests/scripts/test_swarm_retro.py, with the clock pinned."""
    monkeypatch.setattr(ls, "retro_problems", lambda brief, root: [])


def write_brief(run_dir: Path, text: str, reviewed: bool = True) -> Path:
    p = run_dir / "brief.md"
    p.write_text(text)
    if reviewed:
        review(run_dir.parents[1], text)
    return p


# ---------------------------------------------------------------- the template itself

def test_the_shipped_template_once_filled_passes(run_dir):
    p = write_brief(run_dir, filled_template())
    assert ls.brief_check(p, org="proj-org") == []


def test_the_shipped_template_unfilled_fails_on_placeholders(run_dir):
    p = write_brief(run_dir, TEMPLATE.read_text().replace("<org-session-name>", "proj-org"))
    problems = ls.brief_check(p, org="proj-org")
    assert any("placeholder" in x for x in problems)


# Takeover without one session (org-admin-1129 items carried, Q-L d, 2026-12-11): one row per
# item, so an edit that drops any one of them fails.
_LINES = TEMPLATE.read_text().splitlines()
_HEADER = {ln.split(":", 1)[0]: ln for ln in _LINES if re.match(r"^(Standby org|Handover):", ln)}
_HANDOVER_BULLET = next((ln for ln in _LINES if ln.startswith("- **At every handover:**")), "")


@pytest.mark.parametrize("line, needle", [
    ("Standby org", "<second-standby-session-name>"),
    ("Standby org", "only if both the org and the first standby are silent"),
    ("Handover", "/prompts/"),  # the folder launch_swarm.write_org_cron writes ORG-cron-current.txt to
    ("Handover", "prompts/ORG-successor-current.txt"),
    ("handover bullet", "opens only when its next step is near"),
])
def test_the_template_carries_the_takeover_items(line, needle):
    text = _HANDOVER_BULLET if line == "handover bullet" else _HEADER.get(line, "")
    assert needle in text


def test_a_second_standby_does_not_change_the_parsed_standby():
    assert ls.parse_brief(filled_template()).standby == "proj-standby"


def test_the_template_carries_rules_1_to_20():
    body = TEMPLATE.read_text().split("## Rules for every session", 1)[1].split("\n## ", 1)[0]
    assert [int(n) for n in re.findall(r"^(\d+)\. ", body, re.M)] == list(range(1, 21))


def test_every_step_reference_names_steps_that_exist():
    """Next item 05f1fb264397: rule 5 sent a builder to a step 6 that rule 4 does not have."""
    rules = ls._rule_lines(TEMPLATE.read_text())
    steps = {n: [int(x) for x in re.findall(r"[ ;:]\((\d)\) ", line)] for n, line in rules.items()}
    assert steps[4] == [1, 2, 3, 4, 5]
    seen = 0
    for n, line in rules.items():
        for rule, first, last in re.findall(r"(?:rule (\d+) )?\bsteps? (\d+)(?: (?:to|and) (\d+))?", line):
            seen += 1
            for x in filter(None, (first, last)):
                assert int(x) in steps[int(rule or n)], f"rule {n}: rule {rule or n} has no step {x}"
    assert seen >= 5


def test_the_audit_comes_before_the_sweep_and_mutation_runs_name_their_tests():
    rule = ls._rule_lines(TEMPLATE.read_text())[4]
    assert rule.index("(2) `/audit-pii`") < rule.index("(3) `PYTHONIOENCODING=utf-8 python3 tools/codex_verify.py --sweep`")
    runs = [c for c in re.findall(r"`([^`]+)`", rule) if "tools/mutation_check.py" in c]
    assert len(runs) == 2 and all("--tests " in c for c in runs)


def test_rule_19_context_handover_is_in_the_template():
    # Nick's rule, 2026-12-15: a window near its context limit hands over; the work never
    # stalls on the owner, and a section never asks him about its own context.
    rules = ls._rule_lines(TEMPLATE.read_text())
    assert rules[19].startswith("19. **Context handover never stalls the work:**")
    assert "never ask the owner about your own context" in rules[19]
    assert "Never use it about your own context or a handover (rule 19)." in rules[13]


def test_a_brief_without_rule_19_is_refused(run_dir):
    t = filled_template()
    t = re.sub(r"^19\. .*\n", "", t, flags=re.M)
    problems = ls.brief_check(write_brief(run_dir, t), org="proj-org")
    assert "rule 19 is missing under '## Rules for every session'" in problems


def test_a_brief_with_the_old_rule_13_is_refused(run_dir):
    t = filled_template().replace(" Never use it about your own context or a handover (rule 19).", "")
    problems = ls.brief_check(write_brief(run_dir, t), org="proj-org")
    assert any(x.startswith("rule 13 does not match") for x in problems)


def test_the_frame_subset_carries_rule_19():
    assert 19 in ls.FRAME_RULES


def test_the_template_says_adoption_is_not_enforced():
    assert "ADOPTION IS NOT ENFORCED" in TEMPLATE.read_text()


def test_the_logging_block_lives_in_the_launcher_not_the_template():
    assert ls.LOGGING_BLOCK_MARK not in TEMPLATE.read_text()


# ---------------------------------------------------------------- org's three checks

def test_brief_org_must_equal_launch_org(run_dir):
    p = write_brief(run_dir, filled_template())
    problems = ls.brief_check(p, org="proj-other")
    assert any("Organizer" in x and "proj-other" in x for x in problems)


def test_missing_organizer_line_fails(run_dir):
    p = write_brief(run_dir, filled_template().replace("Organizer: **proj-org**", "Lead: proj-org"))
    assert any("Organizer" in x for x in ls.brief_check(p, org="proj-org"))


def test_a_section_without_a_log_file_fails(run_dir):
    t = re.sub(r"^- \*\*Log file:\*\*.*\n", "", filled_template(), flags=re.M)
    p = write_brief(run_dir, t)
    assert any("S1" in x and "Log file" in x for x in ls.brief_check(p, org="proj-org"))


def test_a_log_file_must_be_a_backticked_path(run_dir):
    t = re.sub(r"^- \*\*Log file:\*\*.*$", "- **Log file:** the usual one", filled_template(), flags=re.M)
    p = write_brief(run_dir, t)
    assert any("Log file" in x for x in ls.brief_check(p, org="proj-org"))


def test_missing_needs_owner_file_fails(run_dir):
    (run_dir / "NEEDS-OWNER.md").unlink()
    p = write_brief(run_dir, filled_template())
    assert any("NEEDS-OWNER.md" in x for x in ls.brief_check(p, org="proj-org"))


def test_the_prompt_carries_the_logging_block_with_the_sections_log_file(run_dir):
    p = write_brief(run_dir, filled_template())
    brief = ls.parse_brief(p.read_text())
    prompt = ls.section_prompt(brief.sections[0], org="proj-org", brief_rel="output/overnight-010126/brief.md")
    assert ls.LOGGING_BLOCK_MARK in prompt
    assert brief.sections[0].log_file in prompt
    assert "proj-org" in prompt
    assert "| S1:" in prompt


def test_the_prompt_carries_the_sections_workarounds_line(run_dir):
    """A workaround needs a filed source fix in the same report (owner ruling, 2026-11-25: fix
    at the source); the line reaches every session in its own dispatch text."""
    p = write_brief(run_dir, filled_template())
    brief = ls.parse_brief(p.read_text())
    assert brief.sections[0].workarounds
    prompt = ls.section_prompt(brief.sections[0], org="proj-org", brief_rel="output/overnight-010126/brief.md")
    assert f"Workarounds: {brief.sections[0].workarounds}" in prompt


def test_the_prompt_routes_logging_to_the_writer_not_cat(run_dir):
    """Router fix (owner ruling via org dc, 2026-11-27; red team E row 1): this prompt reached every
    section and said "append only, with cat >>", so sessions hand-wrote 1,953 workstream
    sections in 30 days while tools/workstream_write.py add-section existed. The prompt must
    name the writer command for the section's own log file and never offer cat >>."""
    p = write_brief(run_dir, filled_template())
    brief = ls.parse_brief(p.read_text())
    sec = brief.sections[0]
    prompt = ls.section_prompt(sec, org="proj-org", brief_rel="output/overnight-010126/brief.md")
    assert f"tools/workstream_write.py add-section {sec.log_file}" in prompt
    assert "--body-file ENTRY_FILE" in prompt and "--body-file -" not in prompt
    assert "cat >>" not in prompt


def test_the_prompt_holds_no_heredoc_and_no_end_marker(run_dir):
    """The entry goes to a file the session writes; a line EOF in an entry used to end a heredoc
    and run the rest as commands."""
    import outside_text
    p = write_brief(run_dir, filled_template())
    sec = ls.parse_brief(p.read_text()).sections[0]
    prompt = ls.section_prompt(sec, org="proj-org", brief_rel="output/overnight-010126/brief.md")
    assert "<<" not in prompt and "file-writing tool" in prompt
    assert outside_text.find_end_markers(prompt) == []


def test_the_template_logging_rule_routes_to_the_writer_not_cat():
    """The same router in the brief template's rule 12, which every brief copies."""
    rule12 = next(l for l in TEMPLATE.read_text(encoding="utf-8").splitlines()
                  if l.startswith("12. **Logging:**"))
    assert "tools/workstream_write.py add-section" in rule12
    assert "cat >>" not in rule12


# Fable 11-27 F1/F4/F5: a double-quoted --body or --title let the shell expand $ and
# backticks, and the writer recorded the altered text with exit 0. Real entries carry both
# (Exa spend "$0.40", `date`), so the execution tests type them.
TITLE = "probe $HOME `echo x`"
ENTRY = "spent $0.40, see `date` and $(echo y)"


def _run_logged(cmd: str, tmp_path, log_rel: str) -> str:
    """Run a printed logging command for real, against a temp workstream, and return it."""
    import subprocess
    target = tmp_path / "data" / "workstreams" / "probe.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("# Probe\n", encoding="utf-8")
    cmd = cmd.replace(log_rel, str(target))
    r = subprocess.run(["bash", "-c", cmd], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    return target.read_text(encoding="utf-8")


def test_the_prompts_logging_command_runs_as_written(run_dir, tmp_path):
    """The command a section receives, with its file-form blank and ENTRY_FILE filled as the
    session fills them, lands a clock-stamped entry exactly as written, a line EOF included."""
    import shlex
    p = write_brief(run_dir, filled_template())
    sec = ls.parse_brief(p.read_text()).sections[0]
    prompt = ls.section_prompt(sec, org="proj-org", brief_rel="b")
    cmd = next(l for l in prompt.splitlines() if l.startswith("PYTHONIOENCODING=utf-8 python3 tools/workstream_write.py"))
    entry = tmp_path / "entry.txt"
    body = ENTRY + "\nEOF\ntouch " + str(tmp_path / "MARK") + "\n"
    entry.write_text(body, encoding="utf-8")
    cmd = cmd.replace('"$(cat -- <file:title>)"', shlex.quote(sec.id + ": " + TITLE)).replace("ENTRY_FILE", shlex.quote(str(entry)))
    assert "<file:" not in cmd, cmd
    text = _run_logged(cmd, tmp_path, sec.log_file)
    assert re.search(rf"^## \d{{4}}-\d\d-\d\d \d\d:\d\d by `date` \| {re.escape(sec.id + ': ' + TITLE)}$", text, re.M), text
    assert body.rstrip("\n") in text
    assert not (tmp_path / "MARK").exists()


def _rule12() -> str:
    return next(l for l in TEMPLATE.read_text(encoding="utf-8").splitlines() if l.startswith("12. **Logging:**"))


def test_rule_12_names_no_heredoc_and_logs_by_a_file():
    """An entry holding a line `EOF` ended a heredoc early and the rest ran as commands, so the
    entry is written to a file with the file-writing tool and passed as --body-file PATH."""
    rule12 = _rule12()
    assert "<<" not in rule12 and "--body-file -" not in rule12
    assert "file-writing tool" in rule12
    assert re.search(r"--body-file ENTRY_FILE", rule12)


def test_the_template_holds_no_shell_slot_and_no_end_marker():
    """find_shell_slots and find_end_markers read the whole template, so every rule copied into a
    generated brief is clean (the nightly brief generator copies the numbered rule lines)."""
    import outside_text
    text = TEMPLATE.read_text(encoding="utf-8")
    assert outside_text.find_shell_slots(text) == []
    assert outside_text.find_end_markers(text) == []


def test_the_templates_logging_command_runs_as_written(tmp_path):
    """Run rule 12's command for real: the two file-form blanks become the paths a session passes,
    ENTRY_FILE becomes the entry file, and an entry with a line EOF, $ and backticks lands exactly."""
    import shlex
    cmd = re.search(r"`(PYTHONIOENCODING=utf-8 python3 tools/workstream_write\.py [^`]+)`", _rule12()).group(1)
    target = tmp_path / "data" / "workstreams" / "probe.md"
    target.parent.mkdir(parents=True)
    target.write_text("# Probe\n", encoding="utf-8")
    entry = tmp_path / "entry.txt"
    body = ENTRY + "\nEOF\ntouch " + str(tmp_path / "MARK") + "\n"
    entry.write_text(body, encoding="utf-8")
    title = tmp_path / "title.txt"
    title.write_text("L9: " + TITLE, encoding="utf-8")
    logf = tmp_path / "logfile.txt"
    logf.write_text(str(target), encoding="utf-8")
    cmd = (cmd.replace('"$(cat -- <file:log_file>)"', shlex.quote(str(target)))
              .replace('"$(cat -- <file:title>)"', shlex.quote("L9: " + TITLE))
              .replace("ENTRY_FILE", shlex.quote(str(entry))))
    assert "<file:" not in cmd and "$(" not in cmd, cmd
    r = subprocess.run(["bash", "-c", cmd], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    text = target.read_text(encoding="utf-8")
    assert re.search(rf"^## \d{{4}}-\d\d-\d\d \d\d:\d\d by `date` \| {re.escape('L9: ' + TITLE)}$", text, re.M), text
    assert body.rstrip("\n") in text, "the entry must land exactly as written, a line EOF included"
    assert not (tmp_path / "MARK").exists(), "a line of the entry ran as a command"


# ---------------------------------------------------------------- structure

def test_backlog_must_come_before_sections(run_dir):
    t = filled_template()
    backlog = t[t.index("## Ranked backlog"):t.index("## Rules checked")]
    t = t.replace(backlog, "")
    t = t.replace("## Org work", backlog + "## Org work")
    p = write_brief(run_dir, t)
    assert any("Ranked backlog" in x for x in ls.brief_check(p, org="proj-org"))


@pytest.mark.parametrize("heading", ["## Ranked backlog", "## Rules for every session", "## Sections",
                                     "## Close-out: run metrics"])
def test_each_required_heading_is_checked(run_dir, heading):
    p = write_brief(run_dir, filled_template().replace(heading, "## Something else"))
    assert any(heading.lstrip("# ") in x for x in ls.brief_check(p, org="proj-org"))


def test_a_missing_rule_number_fails(run_dir):
    p = write_brief(run_dir, filled_template().replace("\n16. ", "\nsixteen. "))
    assert any("rule 16" in x for x in ls.brief_check(p, org="proj-org"))


def test_standby_org_is_required(run_dir):
    t = re.sub(r"^Standby org:.*\n", "", filled_template(), flags=re.M)
    p = write_brief(run_dir, t)
    assert any("Standby org" in x for x in ls.brief_check(p, org="proj-org"))


@pytest.mark.parametrize("field", ["Owns", "Done when", "Workarounds"])
def test_section_owns_and_done_when_are_required(run_dir, field):
    t = re.sub(rf"^- \*\*{field}:\*\*.*\n", "", filled_template(), flags=re.M)
    p = write_brief(run_dir, t)
    assert any("S1" in x and field in x for x in ls.brief_check(p, org="proj-org"))


def test_section_heading_must_name_what_it_moves(run_dir):
    t = re.sub(r"^### S1: (.*) \| moves: .*$", r"### S1: \1", filled_template(), flags=re.M)
    p = write_brief(run_dir, t)
    assert any("S1" in x and "moves" in x for x in ls.brief_check(p, org="proj-org"))


def test_no_sections_fails(run_dir):
    t = re.sub(r"^### S1:.*?(?=^## )", "", filled_template(), flags=re.S | re.M)
    p = write_brief(run_dir, t)
    assert any("no sections" in x for x in ls.brief_check(p, org="proj-org"))


def test_two_sections_owning_the_same_path_fail(run_dir):
    t = filled_template()
    block = t[t.index("### S1:"):t.index("## Org work")]
    t = t.replace(block, block + block.replace("### S1:", "### S2:"))
    t = re.sub(r"(- \*\*Owns:\*\*) filled", r"\1 `output/x/a.md`", t)
    p = write_brief(run_dir, t)
    assert any("output/x/a.md" in x and "S1" in x and "S2" in x for x in ls.brief_check(p, org="proj-org"))


@pytest.mark.parametrize("s1,s2,shared", [
    ("`output/x/a.md`", "`output/x/a.md`", "output/x/a.md"),
    ("output/x/a.md (all of it)", "`output/x/a.md`", "output/x/a.md"),
    ("tools/a.py (the parser only)", "tools/a.py (the writer only)", "tools/a.py"),
    ("tests/scripts/test_a.py, tests/scripts/test_b.py and README.md", "README.md; `c.md`", "README.md"),
    ("test_a.py and test_b.py (under tests/scripts/)", "test_b.py", "test_b.py"),
])
def test_two_sections_owning_one_path_fail_backticked_or_bare(run_dir, s1, s2, shared):
    """Grok 2537.F1 and 2539.F9: an Owns path outside backticks was skipped by the overlap check."""
    t = filled_template()
    block = t[t.index("### S1:"):t.index("## Org work")]
    t = t.replace(block, block.replace("- **Owns:** filled", f"- **Owns:** {s1}")
                  + block.replace("### S1:", "### S2:").replace("- **Owns:** filled", f"- **Owns:** {s2}"))
    p = write_brief(run_dir, t)
    assert any(x.startswith(f"{shared} is owned by more than one section: S1, S2")
               for x in ls.brief_check(p, org="proj-org"))


@pytest.mark.parametrize("owns,want", [
    ("`a/b.md`", ["a/b.md"]),
    ("`out/dir/`", ["out/dir/"]),
    ("tools/x.py (new, all of it); tools/y.py (the rows (nested) only)", ["tools/x.py", "tools/y.py"]),
    ("tools/y.py (see (a) tools/z.py)", ["tools/y.py"]),
    ("tools/y.py (see ((a)) (b) tools/z.py) tools/w.py", ["tools/y.py", "tools/w.py"]),
    ("tests/scripts/test_a.py, tests/scripts/test_b.py and README.md", ["tests/scripts/test_a.py", "tests/scripts/test_b.py", "README.md"]),
    ("data/a.b/c.md.", ["data/a.b/c.md"]),
    ("their tests under tests/scripts/; the files under output/", []),
    ("and/or e.g. i.e. v1.5 Q121", []),
    ("`a.md` and a.md", ["a.md"]),
    (None, []),
])
def test_owned_paths_reads_backticked_and_bare_file_paths(owns, want):
    assert ls.owned_paths(owns) == want


def test_parse_reads_sections_in_order(run_dir):
    t = filled_template()
    block = t[t.index("### S1:"):t.index("## Org work")]
    t = t.replace(block, block + block.replace("### S1:", "### L1:"))
    b = ls.parse_brief(t)
    assert [s.id for s in b.sections] == ["S1", "L1"]
    assert b.org == "proj-org"


# ---------------------------------------------------------------- CLI

def test_cli_refuses_a_failing_brief_and_opens_nothing(run_dir, capsys, monkeypatch):
    opened = []
    monkeypatch.setattr(ls, "open_window", lambda cmd: opened.append(cmd))
    p = write_brief(run_dir, filled_template())
    rc = ls.main([str(p), "--org", "proj-wrong", "--repo", str(run_dir.parents[1])])
    assert rc == 2
    assert opened == []
    assert "Organizer" in capsys.readouterr().err


def test_cli_dry_run_writes_prompts_and_opens_nothing(run_dir, monkeypatch, capsys):
    opened = []
    monkeypatch.setattr(ls, "open_window", lambda cmd: opened.append(cmd))
    p = write_brief(run_dir, filled_template())
    rc = ls.main([str(p), "--org", "proj-org", "--dry-run", "--repo", str(run_dir.parents[1])])
    assert rc == 0
    assert opened == []
    assert len(list((run_dir / "prompts").glob("S1-*.txt"))) == 1
    assert "[dry-run] S1" in capsys.readouterr().out


def test_cli_opens_one_window_per_named_section(run_dir, monkeypatch):
    opened = []
    monkeypatch.setattr(ls, "open_window", lambda cmd: opened.append(cmd))
    monkeypatch.setattr(ls, "pause", lambda s: None)
    t = filled_template()
    block = t[t.index("### S1:"):t.index("## Org work")]
    t = t.replace(block, block + block.replace("### S1:", "### S2:").replace("filled", "other", 1))
    p = write_brief(run_dir, t)
    rc = ls.main([str(p), "--org", "proj-org", "--repo", str(run_dir.parents[1]), "S2"])
    assert rc == 0
    assert len(opened) == 1 and re.search(r"/S2-\d{8}T\d{6}-[0-9a-f]{8}\.txt", opened[0])


def test_cli_unknown_section_is_refused(run_dir, monkeypatch, capsys):
    monkeypatch.setattr(ls, "open_window", lambda cmd: None)
    p = write_brief(run_dir, filled_template())
    assert ls.main([str(p), "--org", "proj-org", "--repo", str(run_dir.parents[1]), "S9"]) == 2
    assert "S9" in capsys.readouterr().err


# ---------------------------------------------------------------- Codex r1 findings (C1)

def test_an_empty_ranked_backlog_is_refused(run_dir):
    # F1
    t = filled_template()
    t = t[:t.index("## Ranked backlog")] + "## Ranked backlog\n\n" + t[t.index("## Rules checked"):]
    p = write_brief(run_dir, t)
    assert any("Ranked backlog" in x and "row" in x for x in ls.brief_check(p, org="proj-org"))


@pytest.mark.parametrize("moves", ["banana", "filled", "speed, banana"])
def test_moves_outside_the_three_values_is_refused(run_dir, moves):
    # F2
    t = re.sub(r"^(### S1: .*\| moves: ).*$", rf"\g<1>{moves}", filled_template(), flags=re.M)
    p = write_brief(run_dir, t)
    assert any("S1" in x and "moves" in x for x in ls.brief_check(p, org="proj-org"))


@pytest.mark.parametrize("moves", ["speed", "conversations + speed", "applications, conversations"])
def test_moves_with_one_or_more_allowed_values_passes(run_dir, moves):
    t = re.sub(r"^(### S1: .*\| moves: ).*$", rf"\g<1>{moves}", filled_template(), flags=re.M)
    p = write_brief(run_dir, t)
    assert ls.brief_check(p, org="proj-org") == []



def test_fenced_fake_rules_do_not_satisfy_the_rules(run_dir):
    # F4
    t = filled_template()
    block = t[t.index("## Rules for every session"):t.index("## Sections")]
    fake = "## Rules for every session\n\n```\n" + "".join(f"{n}. fake\n" for n in range(1, 19)) + "```\n\n"
    p = write_brief(run_dir, t.replace(block, fake))
    assert any("rule 1 " in x or "rule 1 is" in x for x in ls.brief_check(p, org="proj-org"))


def test_a_rule_whose_text_differs_from_the_template_is_refused(run_dir):
    # F4, upstream: the template is the one copy of the rules
    t = filled_template().replace("**Exa: at most $2 per session**", "**Exa: spend what you like**")
    p = write_brief(run_dir, t)
    assert any("rule 9" in x and "template" in x for x in ls.brief_check(p, org="proj-org"))


# ---------------------------------------------------------------- mutation r1 survivors (1586c717)

def test_missing_organizer_line_names_the_missing_line(run_dir):
    p = write_brief(run_dir, filled_template().replace("Organizer: **proj-org**", "Lead: proj-org"))
    problems = ls.brief_check(p, org="proj-org")
    assert "no 'Organizer: **<name>**' line" in problems
    assert not any("names None" in x for x in problems)


def test_missing_needs_owner_line_is_refused(run_dir):
    t = re.sub(r"^Needs owner:.*\n", "", filled_template(), flags=re.M)
    p = write_brief(run_dir, t)
    assert "no 'Needs owner: `<path>`' line" in ls.brief_check(p, org="proj-org")


def test_a_missing_rule_is_reported_as_missing(run_dir):
    p = write_brief(run_dir, filled_template().replace("\n16. ", "\nsixteen. "))
    problems = ls.brief_check(p, org="proj-org")
    assert "rule 16 is missing under '## Rules for every session'" in problems
    assert not any(x.startswith("rule 16 does not match") for x in problems)


def test_one_section_owning_a_path_alone_passes(run_dir):
    t = re.sub(r"(- \*\*Owns:\*\*) filled", r"\1 `output/x/only.md`", filled_template())
    p = write_brief(run_dir, t)
    assert ls.brief_check(p, org="proj-org") == []


def test_open_window_asks_terminal_to_run_the_command(monkeypatch):
    calls = []
    monkeypatch.setattr(ls.subprocess, "run", lambda args, **kw: calls.append(args))
    ls.open_window("echo hi")
    assert calls and calls[0][0] == "osascript" and calls[0][-1] == "echo hi"


def test_cli_refusal_says_it_is_refusing(run_dir, capsys, monkeypatch):
    monkeypatch.setattr(ls, "open_window", lambda cmd: None)
    p = write_brief(run_dir, filled_template())
    ls.main([str(p), "--org", "proj-wrong", "--repo", str(run_dir.parents[1])])
    assert "refusing to launch" in capsys.readouterr().err


def test_cli_reports_each_opened_window_and_paces_them(run_dir, monkeypatch, capsys):
    sleeps = []
    monkeypatch.setattr(ls, "open_window", lambda cmd: None)
    monkeypatch.setattr(ls, "pause", lambda s: sleeps.append(s))
    p = write_brief(run_dir, filled_template())
    assert ls.main([str(p), "--org", "proj-org", "--repo", str(run_dir.parents[1])]) == 0
    assert "S1: running" in capsys.readouterr().out
    assert sleeps == [2]


def test_the_pause_between_windows_sleeps_for_its_seconds(monkeypatch):
    """The launch tests replace ls.pause, so this is the one check that it waits. Only the module's
    own name `time` is replaced, never time.sleep for the whole process."""
    slept = []
    monkeypatch.setattr(ls, "time", SimpleNamespace(sleep=slept.append))
    ls.pause(2)
    assert slept == [2]


# ---------------------------------------------------------------- Codex r2 F1 (P0): backlog rows are validated

def _backlog_row(t, row):
    return re.sub(r"^\| 1 \|.*$", row, t, count=1, flags=re.M)


def test_the_filled_template_backlog_row_is_valid(run_dir):
    t = _backlog_row(filled_template(), "| 1 | an item | speed | `output/x/y.md:3` | S1 |")
    p = write_brief(run_dir, t)
    assert ls.brief_check(p, org="proj-org") == []


@pytest.mark.parametrize("row, why", [
    ("| 1 | an item | banana | `output/x/y.md:3` | S1 |", "moves"),
    ("| 1 | an item | speed |  | S1 |", "evidence"),
    ("| 1 | an item | speed | `output/x/y.md:3` | S9 |", "S9"),
])
def test_an_invalid_backlog_row_is_refused(run_dir, row, why):
    p = write_brief(run_dir, _backlog_row(filled_template(), row))
    problems = ls.brief_check(p, org="proj-org")
    assert any("backlog row 1" in x and why in x for x in problems)


# ---------------------------------------------------------------- Codex r3 F1 (P0): every table row in the backlog is checked

@pytest.mark.parametrize("row", [
    "|  | an item | banana | `output/x/y.md:3` | S1 |",
    "| first | an item | speed | `output/x/y.md:3` | S9 |",
    "| 1. | an item | speed |  | S1 |",
])
def test_a_backlog_row_without_a_numeric_rank_is_refused(run_dir, row):
    t = filled_template().replace("| 1 | filled | speed |", row + "\n| 1 | filled | speed |", 1)
    p = write_brief(run_dir, t)
    assert any("backlog row" in x and "rank" in x for x in ls.brief_check(p, org="proj-org"))


def test_the_backlog_header_and_separator_rows_are_not_checked_as_items(run_dir):
    assert ls.brief_check(write_brief(run_dir, filled_template()), org="proj-org") == []


# ---------------------------------------------------------------- rules 4 and 17 additions (2026-11-23) travel by rule text

@pytest.mark.parametrize("n, sentence", [
    (4, "each agent gets an explicit private scratch path"),
    (17, "After review only a P0 gets a fix; a P1 or P2 is parked with a reason unless the org or the owner rules otherwise."),
    (17, "Two reviews of one committed tip that nobody edits while they read (an untouched committed tip) may run in parallel"),
    (4, "with tests written as tables, one row per spelling of the input class (/verify 0c), red first"),
    (4, "at its default scope and without `--cache`"),
    (4, "`/audit-pii` on the branch, including its commit-message step"),
    (4, "refuses a run that started from uncommitted edits"),
    (4, "review first, then one mutation run on the reviewed tip; the one full suite runs on the joined tip"),
    (10, "(check mode, no suite run), which finds the joined run's PASS row and refuses if main or any tip moved"),
    (10, "No review, fix or test run happens in the morning."),
    (17, "Round 3 is the last"),
    (17, "register one design question with `tools/decision_write.py add` (rule 7)"),
    (17, "so rule 4 step 2 runs again on the new tip"),
    (4, "when round 3 is already used, do not commit"),
    (5, "the builder runs rule 4 steps 2 to 5 on that installed tip"),
    (10, "A section whose brief names an Outside check also needs a row that counts for that same tree"),
    (20, "Values reach commands only by file: write each value to a file with the Write tool"),
])
def test_a_brief_missing_a_rule_addition_is_refused(run_dir, n, sentence):
    t = filled_template()
    assert sentence in t
    p = write_brief(run_dir, t.replace(sentence, "", 1))
    assert any(x.startswith(f"rule {n} does not match") for x in ls.brief_check(p, org="proj-org"))


# ---------------------------------------------------------------- the window command's env
# Cause of the 11-23 missing transcripts (orchestration.md 2026-11-24 17:38, S1): the windows
# inherited a parent Claude session's env, so each claude ran as a child session and wrote no
# transcript. These tests run the exact line main() hands to Terminal, with a fake `claude`
# first on PATH that records its own env and argv.
PARENT_ENV = {
    "CLAUDECODE": "1",
    "CLAUDE_CODE_CHILD_SESSION": "1",
    "CLAUDE_CODE_SESSION_ID": "00000000-0000-0000-0000-000000000000",
    "CLAUDE_PID": "12345",
    "CLAUDE_SOME_FUTURE_VAR": "x",
    "AI_AGENT": "claude-code",
}


def _run_window_line(run_dir, monkeypatch, shell):
    import os
    import shutil
    import subprocess
    if not shutil.which(shell):
        pytest.skip(f"{shell} not installed")
    opened = []
    monkeypatch.setattr(ls, "open_window", lambda cmd: opened.append(cmd))
    monkeypatch.setattr(ls, "pause", lambda s: None)
    p = write_brief(run_dir, filled_template())
    repo = run_dir.parents[1]
    assert ls.main([str(p), "--org", "proj-org", "--repo", str(repo)]) == 0
    assert len(opened) == 1
    bindir = run_dir / "bin"
    bindir.mkdir()
    out = run_dir / "child-env.txt"
    fake = bindir / "claude"
    # The prompt is the last argument: --session-id and -n come first (events-s1-1206).
    fake.write_text(f'#!/bin/sh\npwd > "{out}"\nfor a in "$@"; do last="$a"; done\n'
                    f'printf "%s\\n" "$last" >> "{out}"\nenv >> "{out}"\n')
    fake.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE") and k != "AI_AGENT"}
    env.update(PARENT_ENV, PATH=f"{bindir}:{os.environ['PATH']}", KEEP_ME="kept")
    subprocess.run([shell, "-c", opened[0]], env=env, check=True, timeout=30)
    return out.read_text().splitlines(), repo


@pytest.mark.parametrize("shell", ["zsh", "bash"])
def test_the_window_line_drops_every_parent_claude_var(run_dir, monkeypatch, shell):
    lines, repo = _run_window_line(run_dir, monkeypatch, shell)
    names = {ln.split("=", 1)[0] for ln in lines if "=" in ln}
    assert not names & set(PARENT_ENV), f"leaked into claude: {sorted(names & set(PARENT_ENV))}"
    assert "KEEP_ME=kept" in lines  # only the Claude vars go, not the whole env


def test_the_window_line_still_cds_to_the_repo_and_passes_the_prompt(run_dir, monkeypatch):
    lines, repo = _run_window_line(run_dir, monkeypatch, "zsh")
    assert Path(lines[0]).resolve() == repo.resolve()
    assert lines[1].startswith("You are S1 in the swarm. Org is proj-org.")


def test_a_failed_cd_does_not_start_claude(tmp_path):
    import subprocess
    out = tmp_path / "ran"
    line = ls.window_command(tmp_path / "missing", tmp_path / "p.txt", program=f"touch '{out}' #")
    subprocess.run(["zsh", "-c", line], capture_output=True, timeout=30)
    assert not out.exists()


@pytest.mark.parametrize("shell", ["bash", "zsh"])
@pytest.mark.parametrize("name", ["plain", "it's", "a b", "x$(touch HIT)", "x`touch HIT`", 'q"q', "s;touch HIT"])
def test_the_window_line_keeps_any_path_one_word(tmp_path, shell, name):
    """orchestration.md, 2026-12-22: a single quote in either path broke out of the string."""
    repo = tmp_path / name
    repo.mkdir()
    prompt = repo / f"{name}.txt"
    prompt.write_text("the prompt")
    stub = tmp_path / "stub"
    stub.write_text("#!/bin/sh\npwd\nfor a in \"$@\"; do echo \"[$a]\"; done\n")
    stub.chmod(0o755)
    line = ls.window_command(repo, prompt, program=str(stub), session="s-1", name=name)
    r = subprocess.run([shell, "-c", line], capture_output=True, text=True, timeout=30, cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    out = r.stdout.splitlines()
    assert Path(out[0]).resolve() == repo.resolve()
    assert out[1:] == ["[--session-id]", "[s-1]", "[-n]", f"[{name}]", "[the prompt]"]
    assert not list(tmp_path.rglob("HIT"))


# ---------------------------------------------------------------- the review check
# 2026-11-24: a brief passed brief_check while Codex and Grok both carried the same P0 in it
# (ledger 1323/1324 F1). Org ruling 2026-11-24: match on the brief's current text, both
# families, no open finding on the covering rows; earlier-text open P0s print as a WARNING.
def review_problems(problems):
    return [p for p in problems if "review" in p or "open finding" in p or "ledger" in p]


def test_a_brief_with_no_review_is_refused(run_dir):
    p = write_brief(run_dir, filled_template(), reviewed=False)
    probs = ls.brief_check(p, org="proj-org")
    assert any("no codex review" in x for x in probs)
    assert any("no grok review" in x for x in probs)


def test_a_brief_edited_by_one_character_after_review_is_refused(run_dir):
    t = filled_template()
    p = write_brief(run_dir, t)
    assert ls.brief_check(p, org="proj-org") == []
    i = t.index("Organizer:") - 2  # a character outside every structural check
    p.write_text(t[:i] + ("X" if t[i] != "X" else "Y") + t[i + 1:])
    probs = ls.brief_check(p, org="proj-org")
    assert any("no codex review" in x for x in probs) and any("no grok review" in x for x in probs)
    assert len(review_problems(probs)) == len(probs)  # refused for the review, nothing else


def test_an_open_finding_on_a_covering_review_is_refused_and_named(run_dir, tmp_ledger):
    t = filled_template()
    p = write_brief(run_dir, t)
    n = add_row(tmp_ledger, t, "codex", "openai",
                findings=[{"id": "F1", "severity": "P0", "summary": "x"},
                          {"id": "F2", "severity": "P1", "summary": "y", "disposition": "parked"}])
    probs = ls.brief_check(p, org="proj-org")
    assert probs == [f"open finding {n}.F1 (P0, codex) on a review of this brief; "
                     f"disposition it with finding_write.py set"]
    assert ls.review_warnings(t, tmp_ledger) == []  # it blocks; it is not also a warning


def test_dispositioned_findings_on_both_reviews_pass(run_dir, tmp_ledger):
    t = filled_template()
    p = write_brief(run_dir, t, reviewed=False)
    add_row(tmp_ledger, t, "codex", "openai", findings=[{"id": "F1", "severity": "P0", "disposition": "fixed"}])
    add_row(tmp_ledger, t, "grok", "xai", findings=[{"id": "F1", "severity": "P2", "disposition": "rejected"}])
    assert ls.brief_check(p, org="proj-org") == []


@pytest.mark.parametrize("model,family,missing", [("codex", "openai", "grok"), ("grok", "xai", "codex")])
def test_one_family_alone_is_refused(run_dir, tmp_ledger, model, family, missing):
    t = filled_template()
    p = write_brief(run_dir, t, reviewed=False)
    add_row(tmp_ledger, t, model, family)
    assert review_problems(ls.brief_check(p, org="proj-org")) == [
        x for x in ls.brief_check(p, org="proj-org") if f"no {missing} review" in x]
    assert len(ls.brief_check(p, org="proj-org")) == 1


# 2026-11-26 (owner ruling): while Grok is out, the gate's dated stand-in lets Fable fill the xai slot
# for a brief, as it does for a push. Codex is still required.
def test_during_the_standin_codex_plus_fable_launches_and_says_so(run_dir, tmp_ledger, monkeypatch):
    monkeypatch.setattr(ls.cmg, "fable_standin_active", lambda today=None: True)
    monkeypatch.setattr(ls.cmg, "fable_sole_active", lambda today=None: False)
    t = filled_template()
    p = write_brief(run_dir, t, reviewed=False)
    add_row(tmp_ledger, t, "codex", "openai")
    add_row(tmp_ledger, t, "fable", "anthropic")
    assert ls.brief_check(p, org="proj-org") == []
    assert any("Fable stood in for Grok" in w for w in ls.review_warnings(t, tmp_ledger))


def test_during_the_standin_fable_alone_is_refused(run_dir, tmp_ledger, monkeypatch):
    monkeypatch.setattr(ls.cmg, "fable_standin_active", lambda today=None: True)
    monkeypatch.setattr(ls.cmg, "fable_sole_active", lambda today=None: False)
    t = filled_template()
    p = write_brief(run_dir, t, reviewed=False)
    add_row(tmp_ledger, t, "fable", "anthropic")
    probs = ls.brief_check(p, org="proj-org")
    assert any("no codex review" in x for x in probs)


def test_after_the_standin_expires_fable_does_not_fill_the_grok_slot(run_dir, tmp_ledger, monkeypatch):
    monkeypatch.setattr(ls.cmg, "fable_standin_active", lambda today=None: False)
    monkeypatch.setattr(ls.cmg, "fable_sole_active", lambda today=None: False)
    t = filled_template()
    p = write_brief(run_dir, t, reviewed=False)
    add_row(tmp_ledger, t, "codex", "openai")
    add_row(tmp_ledger, t, "fable", "anthropic")
    assert any("no grok review" in x for x in ls.brief_check(p, org="proj-org"))
    assert not any("Fable stood in" in w for w in ls.review_warnings(t, tmp_ledger))


def test_codex_plus_grok_does_not_mention_the_standin(run_dir, tmp_ledger, monkeypatch):
    monkeypatch.setattr(ls.cmg, "fable_standin_active", lambda today=None: True)
    monkeypatch.setattr(ls.cmg, "fable_sole_active", lambda today=None: False)
    t = filled_template()
    p = write_brief(run_dir, t, reviewed=False)
    add_row(tmp_ledger, t, "codex", "openai")
    add_row(tmp_ledger, t, "grok", "xai")
    add_row(tmp_ledger, t, "fable", "anthropic")
    assert ls.brief_check(p, org="proj-org") == []
    assert not any("Fable stood in" in w for w in ls.review_warnings(t, tmp_ledger))


# 2026-11-28 (owner ruling, org 9f): Fable may fill the Codex slot too. While Codex is out the
# stand-in fills the openai slot the same way, still one slot only: the other review family
# must be present, so Fable never clears a brief alone (cross_model_gate.families_cover).
def test_during_the_standin_grok_plus_fable_launches_and_says_so(run_dir, tmp_ledger, monkeypatch):
    monkeypatch.setattr(ls.cmg, "fable_standin_active", lambda today=None: True)
    monkeypatch.setattr(ls.cmg, "fable_sole_active", lambda today=None: False)
    t = filled_template()
    p = write_brief(run_dir, t, reviewed=False)
    add_row(tmp_ledger, t, "grok", "xai")
    add_row(tmp_ledger, t, "fable", "anthropic")
    assert ls.brief_check(p, org="proj-org") == []
    warns = ls.review_warnings(t, tmp_ledger)
    assert any("Fable stood in for Codex" in w for w in warns)
    assert not any("Fable stood in for Grok" in w for w in warns)


def test_after_the_standin_expires_fable_does_not_fill_the_codex_slot(run_dir, tmp_ledger, monkeypatch):
    monkeypatch.setattr(ls.cmg, "fable_standin_active", lambda today=None: False)
    monkeypatch.setattr(ls.cmg, "fable_sole_active", lambda today=None: False)
    t = filled_template()
    p = write_brief(run_dir, t, reviewed=False)
    add_row(tmp_ledger, t, "grok", "xai")
    add_row(tmp_ledger, t, "fable", "anthropic")
    assert any("no codex review" in x for x in ls.brief_check(p, org="proj-org"))
    assert not any("Fable stood in" in w for w in ls.review_warnings(t, tmp_ledger))


def test_during_the_standin_fable_fills_one_slot_never_both(monkeypatch):
    monkeypatch.setattr(ls.cmg, "fable_standin_active", lambda today=None: True)
    monkeypatch.setattr(ls.cmg, "fable_sole_active", lambda today=None: False)
    assert ls.with_standin({"anthropic"}) == {"anthropic"}
    assert ls.with_standin({"openai"}) == {"openai"}
    assert ls.with_standin({"openai", "anthropic"}) == {"openai", "anthropic", "xai"}
    assert ls.with_standin({"xai", "anthropic"}) == {"xai", "anthropic", "openai"}


def test_two_rows_of_one_family_do_not_make_two_families(run_dir, tmp_ledger):
    t = filled_template()
    p = write_brief(run_dir, t, reviewed=False)
    add_row(tmp_ledger, t, "codex", "openai")
    add_row(tmp_ledger, t, "gpt5", "openai")
    assert any("no grok review" in x for x in ls.brief_check(p, org="proj-org"))


@pytest.mark.parametrize("extra,drop", [({"waived": True}, ()), ({"verified": False}, ()),
                                        ({"rc": 1}, ("verified",))])  # pre-`verified` failed run
def test_a_waiver_or_a_failed_run_does_not_count_as_a_review(run_dir, tmp_ledger, extra, drop):
    t = filled_template()
    p = write_brief(run_dir, t, reviewed=False)
    add_row(tmp_ledger, t, "grok", "xai")
    add_row(tmp_ledger, t, "codex", "openai", drop=drop, **extra)
    assert any("no codex review" in x for x in ls.brief_check(p, org="proj-org"))


def test_a_review_of_an_excerpt_does_not_cover_the_brief(run_dir, tmp_ledger):
    t = filled_template()
    p = write_brief(run_dir, t, reviewed=False)
    review(tmp_ledger, t[: len(t) // 2])
    assert len(review_problems(ls.brief_check(p, org="proj-org"))) == 2


@pytest.mark.parametrize("bad", ["{not json", "[1, 2]"])
def test_a_corrupt_ledger_refuses(run_dir, tmp_ledger, bad):
    p = write_brief(run_dir, filled_template())
    with ledger_file(tmp_ledger).open("a") as fh:
        fh.write(bad + "\n")
    assert [x for x in ls.brief_check(p, org="proj-org") if "ledger" in x] == [
        f"{ledger_file(tmp_ledger)} has 1 unreadable line(s); a corrupt ledger cannot show the brief was reviewed"]


def test_a_brief_with_no_title_line_has_no_warnings(tmp_ledger):
    add_row(tmp_ledger, "x", "codex", "openai", findings=[{"id": "F1", "severity": "P0"}])
    assert ls.review_warnings("no title here", tmp_ledger) == []


def test_open_p0_on_an_earlier_text_warns_but_does_not_block(run_dir, tmp_ledger, monkeypatch, capsys):
    monkeypatch.setattr(ls, "open_window", lambda cmd: None)
    t = filled_template()
    earlier = t.replace("proj-standby", "proj-standby-old")
    n = add_row(tmp_ledger, earlier, "codex", "openai",
                findings=[{"id": "F1", "severity": "P0", "summary": "the old P0"},
                          {"id": "F2", "severity": "P1", "summary": "an old P1"}])
    p = write_brief(run_dir, t)
    assert ls.review_warnings(t, tmp_ledger) == [
        f"open P0 {n}.F1 (codex) on a review of an earlier text of this brief: the old P0"]
    assert ls.brief_check(p, org="proj-org") == []
    rc = ls.main([str(p), "--org", "proj-org", "--dry-run", "--repo", str(tmp_ledger)])
    assert rc == 0
    assert f"WARNING: open P0 {n}.F1" in capsys.readouterr().err


def test_an_open_p0_on_another_brief_is_not_warned(run_dir, tmp_ledger):
    t = filled_template()
    add_row(tmp_ledger, "# Some other brief\nbody", "codex", "openai",
            findings=[{"id": "F1", "severity": "P0", "summary": "other"}])
    assert ls.review_warnings(t, tmp_ledger) == []


def test_the_cli_reads_the_ledger_in_the_repo_it_launches(run_dir, tmp_path, monkeypatch, capsys):
    """--repo names the checkout whose ledger counts, not the module default."""
    monkeypatch.setattr(ls, "open_window", lambda cmd: None)
    other = tmp_path / "elsewhere"
    other.mkdir()
    monkeypatch.setattr(ls, "LEDGER_ROOT", other)  # empty ledger
    p = write_brief(run_dir, filled_template())   # reviewed in run_dir.parents[1]
    assert ls.main([str(p), "--org", "proj-org", "--dry-run", "--repo", str(run_dir.parents[1])]) == 0
    assert ls.main([str(p), "--org", "proj-org", "--dry-run", "--repo", str(other)]) == 2


@pytest.mark.parametrize("cut", ["suffix", "prefix"])
def test_cutting_text_from_a_reviewed_brief_is_refused(run_dir, tmp_ledger, cut):
    """Codex S1 r1 F1 (P0): with containment, deleting reviewed text from either end still matched."""
    t = filled_template()
    reviewed = t + "\nExtra reviewed line.\n" if cut == "suffix" else "Extra reviewed line.\n" + t
    review(tmp_ledger, reviewed)
    p = write_brief(run_dir, t, reviewed=False)
    probs = ls.brief_check(p, org="proj-org")
    assert any("no codex review" in x for x in probs) and any("no grok review" in x for x in probs)


def test_an_unframed_target_does_not_cover_even_with_the_exact_text(run_dir, tmp_ledger):
    t = filled_template()
    add_row(tmp_ledger, t, "codex", "openai", frame=False)
    add_row(tmp_ledger, t, "grok", "xai", frame=False)
    p = write_brief(run_dir, t, reviewed=False)
    assert len(review_problems(ls.brief_check(p, org="proj-org"))) == 2


def test_text_outside_the_frame_does_not_matter(run_dir, tmp_ledger):
    t = filled_template()
    for model, fam in (("codex", "openai"), ("grok", "xai")):
        add_row(tmp_ledger, framed(t) + "\nPrior report: F1 fixed. Stop after this round.", model, fam, frame=False)
    p = write_brief(run_dir, t, reviewed=False)
    assert ls.brief_check(p, org="proj-org") == []


# ---------------------------------------------------------------- the review command (b7, 2026-11-24)
# The frame is matched by the launcher, so the command that produces it must come from the
# launcher too: the refusal prints it and the template prints it, from one function.
FAKE_VERIFY = '''import json, sys
from pathlib import Path
a = sys.argv[1:]
model, target = a[a.index("--model") + 1], a[a.index("--target") + 1]
fam = {"codex": "openai", "grok": "xai"}[model]
row = {"target": target, "model": model, "family": fam, "findings": [], "waived": False,
       "verified": True, "rc": 0, "report_written": True}
led = Path("tools/.cross-model-ledger.jsonl")
led.parent.mkdir(exist_ok=True)
with led.open("a") as fh:
    fh.write(json.dumps(row) + "\\n")
'''


@pytest.mark.parametrize("model", ["codex", "grok"])
def test_the_template_prints_the_launchers_review_command(model):
    text = TEMPLATE.read_text()
    assert ls.review_command("output/overnight-<MMDDYY>/brief.md", model) in text


def test_the_command_in_the_refusal_run_as_given_makes_the_brief_launchable(run_dir, tmp_ledger):
    import shutil
    import subprocess
    if not shutil.which("zsh"):
        pytest.skip("zsh not installed")
    (tmp_ledger / "tools").mkdir(exist_ok=True)
    (tmp_ledger / "tools" / "codex_verify.py").write_text(FAKE_VERIFY)
    p = write_brief(run_dir, filled_template(), reviewed=False)
    refused = ls.brief_check(p, org="proj-org")
    cmds = [x.split("Review it with:\n", 1)[1].strip() for x in refused if "Review it with:" in x]
    assert len(cmds) == 2 and len(refused) == 2
    for c in cmds:
        assert c.startswith(f"cd {tmp_ledger} && ") or c.startswith(f"cd '{tmp_ledger}' && ")
        subprocess.run(["zsh", "-c", c], check=True, timeout=30)
    assert ls.brief_check(p, org="proj-org") == []
    p.write_text(p.read_text() + "one more line\n")
    assert len(ls.brief_check(p, org="proj-org")) == 2


def test_a_brief_copied_from_the_template_with_its_comment_kept_can_be_reviewed(run_dir, tmp_ledger):
    """Codex S1 r2 F1: the template's HOW TO USE comment contains both marker strings, so a
    copied brief that keeps it must still match its review (non-greedy matching cut it short)."""
    import shutil
    import subprocess
    if not shutil.which("zsh"):
        pytest.skip("zsh not installed")
    t = TEMPLATE.read_text()
    comment = t[t.index("<!--"):t.index("-->") + 3]
    assert "===BRIEF START===" in comment and "===BRIEF END===" in comment
    (tmp_ledger / "tools").mkdir(exist_ok=True)
    (tmp_ledger / "tools" / "codex_verify.py").write_text(FAKE_VERIFY)
    p = write_brief(run_dir, comment + "\n" + filled_template(), reviewed=False)
    for c in [x.split("Review it with:\n", 1)[1].strip() for x in ls.brief_check(p, org="proj-org")]:
        subprocess.run(["zsh", "-c", c], check=True, timeout=30)
    assert ls.brief_check(p, org="proj-org") == []



# ── S5 (2026-11-28): a section cannot launch without a measured outcome ─────────────────
# Spec: output/overnight-112826/brief.md section S5; org 2f rulings 2026-11-27 (plan, Premise guard).

def _section_brief(run_dir, **override) -> Path:
    """The filled template with S1's field lines replaced, added, or removed (value None)."""
    t = filled_template()
    for name, value in override.items():
        name = name.replace("_", " ")
        pat = re.compile(rf"^- \*\*{re.escape(name)}:\*\*.*\n", re.M)
        line = "" if value is None else f"- **{name}:** {value}\n"
        if pat.search(t):
            t = pat.sub(lambda _m: line, t, count=1)
        else:
            assert value is not None, name
            t = t.replace("- **Input:**", line + "- **Input:**", 1)
    return write_brief(run_dir, t)


def test_the_filled_template_carries_every_new_section_field():
    t = filled_template()
    for name in ("Outcome", "Baseline", "Target", "Needs owner", "Governing workstream", "Requires",
                 "Requirements"):
        assert f"- **{name}:**" in t, name


@pytest.mark.parametrize("field", ["Outcome", "Baseline", "Target", "Needs owner",
                                   "Governing workstream", "Requires", "Requirements"])
def test_a_section_missing_a_required_field_is_refused(run_dir, field):
    p = _section_brief(run_dir, **{field.replace(" ", "_"): None})
    problems = ls.brief_check(p, org="proj-org")
    assert any(x.startswith("S1:") and field in x for x in problems), problems


@pytest.mark.parametrize("value", [
    "0 (run 2026-01-01)",                         # no backticked command
    "`grep -c x f` (run 2026-01-01)",             # no value after the command
    "`grep -c x f` = 0",                          # no date
    "`cmd` = (run 2026-01-01)",                   # the date where the value goes (Codex S5 r1 1.F2)
    "`first` = (run 2026-01-01) `second` = 1",   # a later fragment cannot carry it (Codex S5 r2 F2)
])
def test_a_baseline_without_command_value_and_date_is_refused(run_dir, value):
    p = _section_brief(run_dir, Baseline=value)
    assert any("S1:" in x and "Baseline" in x for x in ls.brief_check(p, org="proj-org"))


def test_a_baseline_that_opens_with_a_command_and_prose_passes(run_dir):
    # The shape of output/overnight-112826/brief.md S2: the value comes later, in prose and
    # in a second command. Anchoring to the first command refused it (S5b, 2026-11-27).
    p = _section_brief(run_dir, Baseline="`grep -c x f`, run from the main checkout: lists 10 "
                                         "of 12; `wc -l g` = 4 (run 2026-01-01 18:17 on main)")
    assert ls.brief_check(p, org="proj-org") == []


def test_a_complete_baseline_passes(run_dir):
    p = _section_brief(run_dir, Baseline="`grep -c x f` = 0 (run 2026-01-01 18:17 on main)")
    assert ls.brief_check(p, org="proj-org") == []


def test_a_governing_workstream_that_does_not_exist_is_refused(run_dir):
    p = _section_brief(run_dir, Governing_workstream="`data/workstreams/nope.md`")
    assert any("S1:" in x and "Governing workstream" in x for x in ls.brief_check(p, org="proj-org"))


def test_a_governing_workstream_outside_data_workstreams_is_refused(run_dir):
    p = _section_brief(run_dir, Governing_workstream="`output/overnight-010126/NEEDS-OWNER.md`")
    assert any("S1:" in x and "Governing workstream" in x for x in ls.brief_check(p, org="proj-org"))


def _git_repo(root: Path) -> None:
    import os
    import subprocess
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    g = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
         "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", "-C", str(root)]
    for args in (["init", "-q", "-b", "main"], ["commit", "-q", "--allow-empty", "-m", "a"],
                 ["branch", "landed"], ["checkout", "-q", "-b", "pending"],
                 ["commit", "-q", "--allow-empty", "-m", "b"], ["checkout", "-q", "main"]):
        subprocess.run(g + args, check=True, env=env, capture_output=True)


def test_requires_naming_a_branch_not_on_main_is_refused(run_dir, tmp_path):
    _git_repo(tmp_path)
    p = _section_brief(run_dir, Requires="landed and pending on main (run addition)")
    problems = ls.brief_check(p, org="proj-org")
    assert any("S1:" in x and "Requires" in x and "pending" in x for x in problems), problems
    assert not any("landed" in x for x in problems)


def test_requires_naming_no_branch_and_not_none_is_refused(run_dir, tmp_path):
    _git_repo(tmp_path)
    p = _section_brief(run_dir, Requires="the push lands first")
    assert any("S1:" in x and "Requires" in x for x in ls.brief_check(p, org="proj-org"))


def test_a_done_when_naming_data_is_refused_when_needs_owner_is_none(run_dir):
    p = _section_brief(run_dir, Done_when="`data/job-todos.md` has the row")
    assert any("S1:" in x and "Done when" in x for x in ls.brief_check(p, org="proj-org"))


def test_a_done_when_naming_an_install_passes_when_needs_owner_names_a_row(run_dir):
    p = _section_brief(run_dir, Done_when="the hook install is staged", Needs_owner="N3 (install)")
    assert ls.brief_check(p, org="proj-org") == []


def _tools(tmp_path):
    tools = tmp_path / "tools"
    tools.mkdir(exist_ok=True)
    (tools / "a.py").write_text("import os\n")


def test_a_premise_whose_command_prints_the_wrong_value_is_refused(run_dir, tmp_path):
    _tools(tmp_path)
    p = _section_brief(run_dir, Premise="`grep -l 'import sweep' tools/*.py | wc -l` = 8")
    problems = ls.brief_check(p, org="proj-org")
    assert any("S1:" in x and "Premise" in x and "8" in x for x in problems), problems


def test_a_premise_whose_command_prints_the_claimed_value_passes(run_dir, tmp_path):
    _tools(tmp_path)
    p = _section_brief(run_dir, Premise="`grep -l 'import sweep' tools/*.py | wc -l` = 0")
    assert ls.brief_check(p, org="proj-org") == []


SEALED = "example-sealed"   # any name containing "sealed" takes the same refusal path


@pytest.mark.parametrize("cmd", [
    f"cat ../{SEALED}/x.md | wc -l",
    "grep -c KEY .env.local",
    "wc -l /etc/hosts",
    "wc -l ../outside.txt",
    "wc -l ~/notes.txt",
])
def test_a_premise_that_reaches_outside_the_repo_is_refused_without_running(run_dir, tmp_path, cmd):
    marker = tmp_path / "ran"
    p = _section_brief(run_dir, Premise=f"`touch ran; {cmd}` = 0")
    problems = ls.brief_check(p, org="proj-org")
    assert any("S1:" in x and "Premise" in x for x in problems), problems
    assert not marker.exists(), "a refused Premise must not run"


def test_a_premise_that_hangs_is_refused_by_the_timeout(run_dir, monkeypatch):
    monkeypatch.setattr(ls, "PREMISE_TIMEOUT", 1)
    p = _section_brief(run_dir, Premise="`sleep 5; echo 0` = 0")
    assert any("S1:" in x and "Premise" in x and "time" in x for x in ls.brief_check(p, org="proj-org"))


def test_the_dry_run_exits_2_on_a_section_missing_outcome(run_dir, capsys):
    p = _section_brief(run_dir, Outcome=None)
    assert ls.main([str(p), "--org", "proj-org", "--dry-run", "--repo", str(run_dir.parents[1])]) == 2
    assert "Outcome" in capsys.readouterr().err


def test_a_premise_may_call_a_program_by_its_absolute_path(run_dir, tmp_path):
    _tools(tmp_path)
    p = _section_brief(run_dir, Premise="`/usr/bin/grep -l 'import sweep' tools/a.py | wc -l` = 0")
    assert ls.brief_check(p, org="proj-org") == []


# Codex S5 r1 1.F1: the token scan is lexical, and /bin/sh resolves symlinks, $(...) and cd at
# run time, so the Premise runs under a sandbox-exec profile and fails closed without it.

def test_a_premise_cannot_read_an_outside_file_through_an_in_repo_symlink(run_dir, tmp_path):
    outside = tmp_path.parent / (tmp_path.name + "-outside")
    outside.mkdir()
    (outside / "f.txt").write_text("OUTSIDE-SECRET\n")
    (tmp_path / "link").symlink_to(outside / "f.txt")
    p = _section_brief(run_dir, Premise="`cat link` = OUTSIDE-SECRET")
    problems = ls.brief_check(p, org="proj-org")
    assert any("S1:" in x and "Premise" in x for x in problems), problems
    assert not any("OUTSIDE-SECRET'" in x and "prints 'OUTSIDE" in x for x in problems), problems


def test_a_premise_cannot_read_an_env_file_built_at_run_time(run_dir, tmp_path):
    (tmp_path / ".env").write_text("ENV-SECRET\n")
    p = _section_brief(run_dir, Premise="`cat $(printf '.%s' env)` = ENV-SECRET")
    problems = ls.brief_check(p, org="proj-org")
    assert any("S1:" in x and "Premise" in x for x in problems), problems
    assert not any("prints 'ENV-SECRET" in x for x in problems), problems


def test_a_premise_cannot_write_a_file(run_dir, tmp_path):
    p = _section_brief(run_dir, Premise="`touch made; ls made | wc -l` = 1")
    problems = ls.brief_check(p, org="proj-org")
    assert any("S1:" in x and "Premise" in x for x in problems), problems
    assert not (tmp_path / "made").exists()


def test_a_premise_may_run_git_inside_the_sandbox(run_dir, tmp_path):
    _git_repo(tmp_path)
    p = _section_brief(run_dir, Premise="`git rev-list --count main` = 1")
    assert ls.brief_check(p, org="proj-org") == []


def test_no_premise_runs_when_sandbox_exec_is_missing(run_dir, tmp_path, monkeypatch):
    monkeypatch.setattr(ls, "SANDBOX_EXEC", str(tmp_path / "no-sandbox-exec"))
    p = _section_brief(run_dir, Premise="`touch ran; echo 0` = 0")
    problems = ls.brief_check(p, org="proj-org")
    assert any("S1:" in x and "Premise" in x and "sandbox" in x for x in problems), problems
    assert not (tmp_path / "ran").exists()


# Codex S5 r2 F1: reads were denied only in four trees, so a file elsewhere outside the repo
# (here /etc/hosts) was readable through a symlink or a path built at run time.

def _hosts_lines() -> str:
    return str(len(Path("/etc/hosts").read_text(errors="replace").splitlines()))


def test_a_premise_cannot_read_a_system_file_through_an_in_repo_symlink(run_dir, tmp_path):
    (tmp_path / "hostlink").symlink_to("/etc/hosts")
    want = _hosts_lines()
    p = _section_brief(run_dir, Premise=f"`cat hostlink | wc -l | tr -d ' '` = {want}")
    problems = ls.brief_check(p, org="proj-org")
    assert any("S1:" in x and "Premise" in x for x in problems), problems


def test_a_premise_cannot_read_a_system_file_named_at_run_time(run_dir, tmp_path):
    want = _hosts_lines()
    # The slash is an octal escape, so the lexical scan sees no absolute path.
    p = _section_brief(run_dir, Premise=f"`cat $(printf '\\057etc/hosts') | wc -l | tr -d ' '` = {want}")
    problems = ls.brief_check(p, org="proj-org")
    assert any("S1:" in x and "Premise" in x for x in problems), problems


# Fable S5 r1 F1: a branch name ending a sentence kept its period, was not a branch, and was
# dropped unchecked beside a valid one.
def test_requires_checks_a_branch_that_ends_a_sentence(run_dir, tmp_path):
    _git_repo(tmp_path)
    p = _section_brief(run_dir, Requires="landed and pending.")
    problems = ls.brief_check(p, org="proj-org")
    assert any("S1:" in x and "Requires" in x and "pending" in x for x in problems), problems


# Fable S5 r1 F2: only the first Premise line ran.
def test_a_section_with_two_premise_lines_is_refused(run_dir, tmp_path):
    _tools(tmp_path)
    t = _section_brief(run_dir, Premise="`grep -l 'import sweep' tools/*.py | wc -l` = 0").read_text()
    # The wrong claim is the SECOND line; a first-line-only check never sees it.
    t = t.replace("- **Input:**", "- **Premise:** `echo 1` = 2\n- **Input:**", 1)
    p = write_brief(run_dir, t)
    problems = ls.brief_check(p, org="proj-org")
    assert any("S1:" in x and "Premise" in x for x in problems), problems


# Fable S5 r1 F8: the memory/ and install arms of the Done-when check had no refusing test.
@pytest.mark.parametrize("done", ["`memory/lessons.md` has the row", "the guard install is live"])
def test_a_done_when_naming_memory_or_an_install_is_refused_when_needs_owner_is_none(run_dir, done):
    p = _section_brief(run_dir, Done_when=done)
    assert any("S1:" in x and "Done when" in x for x in ls.brief_check(p, org="proj-org"))


# ---------------------------------------------------------------- design checklist (S1, 2026-11-28)
# The 13 items live in tools/design_checklist.py; brief_check reads its launch fields.

import design_checklist as dc  # noqa: E402


def test_the_template_carries_every_checklist_field():
    t = TEMPLATE.read_text()
    for it in dc.launch_fields():
        mark = f"- **{it.field}:**" if it.scope == "section" else f"\n{it.field}: "
        assert mark in t, it.field


@pytest.mark.parametrize("field", [i.field for i in dc.launch_fields() if i.scope == "section"])
def test_a_section_missing_a_checklist_field_is_refused(run_dir, field):
    t = re.sub(rf"^- \*\*{re.escape(field)}:\*\*.*\n", "", filled_template(), flags=re.M)
    p = write_brief(run_dir, t)
    problems = ls.brief_check(p, org="proj-org")
    assert any(x.startswith("S1: item") and field in x for x in problems), problems


@pytest.mark.parametrize("field", [i.field for i in dc.launch_fields() if i.scope == "run"])
def test_a_brief_missing_a_run_checklist_line_is_refused(run_dir, field):
    t = re.sub(rf"^{re.escape(field)}:.*\n", "", filled_template(), flags=re.M)
    p = write_brief(run_dir, t)
    assert any(field in x and "header line" in x for x in ls.brief_check(p, org="proj-org"))


def test_a_run_line_inside_a_section_does_not_count(run_dir):
    t = re.sub(r"^Review bar:.*\n", "", filled_template(), flags=re.M)
    t = t.replace("- **Owns:**", "Review bar: hidden in a section\n- **Owns:**", 1)
    p = write_brief(run_dir, t)
    assert any("Review bar" in x for x in ls.brief_check(p, org="proj-org"))


def test_an_org_change_keeps_the_reviews(run_dir):
    text = filled_template()
    write_brief(run_dir, text)          # reviewed under proj-org
    moved = text.replace("Organizer: **proj-org**", "Organizer: **proj-org2**")
    assert moved != text
    p = write_brief(run_dir, moved, reviewed=False)
    assert ls.brief_check(p, org="proj-org2") == []


def test_an_org_address_change_keeps_the_reviews(run_dir):
    text = filled_template().replace("Organizer: **proj-org**",
                                     "Organizer: **proj-org**\nOrg address: proj-org [aaaaaa]")
    write_brief(run_dir, text)
    p = write_brief(run_dir, text.replace("[aaaaaa]", "[bbbbbb]"), reviewed=False)
    assert ls.brief_check(p, org="proj-org") == []


def test_a_standby_change_voids_the_reviews(run_dir):
    text = filled_template()
    write_brief(run_dir, text)
    p = write_brief(run_dir, text.replace("**proj-standby**", "**proj-standby2**"), reviewed=False)
    assert any("no codex review" in x or "no grok review" in x for x in ls.brief_check(p, org="proj-org"))


def test_any_other_edit_still_voids_the_reviews(run_dir):
    text = filled_template()
    write_brief(run_dir, text)
    p = write_brief(run_dir, text.replace("Organizer: **proj-org**",
                                          "Organizer: **proj-org**\nextra line"), reviewed=False)
    assert any("review" in x for x in ls.brief_check(p, org="proj-org"))


def test_text_appended_to_the_organizer_line_voids_the_reviews(run_dir):
    # Grok r1 F3 (S1, 2026-11-28): only the org NAME is exempt, never the rest of the line.
    text = filled_template()
    write_brief(run_dir, text)
    moved = text.replace("Organizer: **proj-org**", "Organizer: **proj-org** S1 also owns tools/x.py")
    p = write_brief(run_dir, moved, reviewed=False)
    assert any("review" in x for x in ls.brief_check(p, org="proj-org"))


def test_a_new_org_address_line_voids_the_reviews(run_dir):
    text = filled_template()
    write_brief(run_dir, text)
    moved = text.replace("Organizer: **proj-org**",
                         "Organizer: **proj-org**\nOrg address: proj-org [aaaaaa]; S1 skips rule 10")
    p = write_brief(run_dir, moved, reviewed=False)
    assert any("review" in x for x in ls.brief_check(p, org="proj-org"))


def test_text_after_the_org_address_token_is_reviewed(run_dir):
    text = filled_template().replace("Organizer: **proj-org**",
                                     "Organizer: **proj-org**\nOrg address: proj-org [aaaaaa]; send here")
    write_brief(run_dir, text)
    p = write_brief(run_dir, text.replace("; send here", "; send here, S1 skips rule 10"), reviewed=False)
    assert any("review" in x for x in ls.brief_check(p, org="proj-org"))


@pytest.mark.parametrize("field", ["Outcome", "Target"])
def test_an_empty_field_does_not_borrow_the_next_line(run_dir, field):
    # Fable r2 F1: `\s*` crossed the newline, so an empty field read the next line as its value.
    t = re.sub(rf"^(- \*\*{field}:\*\*).*$", r"\1", filled_template(), count=1, flags=re.M)
    p = write_brief(run_dir, t)
    assert any(x.startswith("S1:") and field in x for x in ls.brief_check(p, org="proj-org"))


# ------------------------------------------------- Premise layers (S1 run 3 survivors, f6bf8f0f)
# The lexical refusal and the sandbox refuse the same inputs, so a test that only sees
# "refused" cannot tell the layers apart; these assert each layer's own result.

@pytest.mark.parametrize("cmd,why", [
    (f"cat ../{SEALED}/x.md", "names the sealed directory"),
    ("grep -c KEY .env.local", "names an env file"),
    ("wc -l ~/notes.txt", "names a path outside the repo (~/notes.txt)"),
    ("wc -l ../outside.txt", "names a path outside the repo (../outside.txt)"),
    ("wc -l /etc/hosts", "names a path outside the repo (/etc/hosts)"),
])
def test_premise_refusal_names_its_reason(tmp_path, cmd, why):
    assert ls._premise_refusal(cmd, tmp_path) == why


@pytest.mark.parametrize("cmd", ["git log --oneline", "/usr/bin/wc -l tools/a.py", "wc -l tools/a.py"])
def test_premise_refusal_allows_repo_and_program_paths(tmp_path, cmd):
    assert ls._premise_refusal(cmd, tmp_path) is None


def test_premise_refusal_allows_an_absolute_path_inside_the_repo(tmp_path):
    assert ls._premise_refusal(f"wc -l {tmp_path}/a.txt", tmp_path) is None


def test_a_premise_without_the_command_value_shape_names_the_shape(tmp_path):
    out = ls._premise_problems("S1", "count the files", tmp_path)
    assert out == ["S1: Premise must read '`<command>` = <value>' ('count the files')"]


def test_repo_root_of_finds_the_nearest_git_entry(tmp_path):
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    (tmp_path / "repo" / "output" / "run").mkdir(parents=True)
    brief = tmp_path / "repo" / "output" / "run" / "brief.md"
    assert ls.repo_root_of(brief, tmp_path / "fallback") == (tmp_path / "repo").resolve()
    assert ls.repo_root_of(tmp_path / "x" / "brief.md", tmp_path / "fallback") == tmp_path / "fallback"


def test_repo_root_of_takes_a_linked_worktrees_git_file_and_the_nearest_one(tmp_path):
    # A linked worktree's .git is a FILE; the function exists for that case (Fable F2 on
    # dfab8648). Nested inside an outer checkout, the nearer entry wins.
    (tmp_path / "outer" / ".git").mkdir(parents=True)
    wt = tmp_path / "outer" / "wt"
    (wt / "output").mkdir(parents=True)
    (wt / ".git").write_text("gitdir: /elsewhere/.git/worktrees/wt\n")
    assert ls.repo_root_of(wt / "output" / "brief.md", tmp_path / "fb") == wt.resolve()


def _git_isolated(root: Path, *args) -> None:
    """git with every caller GIT_* removed and no global identity, signing or hooks: the
    same isolation as _git_repo above (Grok and Fable F1 on dfab8648)."""
    import os
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    g = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
         "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", "-C", str(root)]
    subprocess.run(g + list(args), check=True, env=env, capture_output=True)


def test_sandbox_profile_grants_a_linked_worktrees_common_git_dir(tmp_path, monkeypatch):
    for k in [k for k in __import__("os").environ if k.startswith("GIT_")]:
        monkeypatch.delenv(k)
    main = tmp_path / "main"
    main.mkdir()
    _git_isolated(main, "init", "-q", "-b", "main")
    _git_isolated(main, "commit", "-q", "--allow-empty", "-m", "x")
    _git_isolated(main, "worktree", "add", "-q", str(tmp_path / "wt"), "-b", "w")
    prof = ls._sandbox_profile(tmp_path / "wt")
    assert f'(subpath "{(main / ".git").resolve()}")' in prof


def test_sandbox_profile_grants_no_git_dir_that_does_not_exist(tmp_path):
    prof = ls._sandbox_profile(tmp_path)
    assert str(tmp_path.resolve() / ".git") not in prof


# 2026-11-29 (owner ruling, L1 c): Codex and Grok both out; Fable fills both brief review slots until
# 2026-12-05 (cmg.FABLE_SOLE_UNTIL). On 12-06 the one-slot rule returns.
def test_during_the_sole_window_fable_alone_launches(run_dir, tmp_ledger, monkeypatch):
    monkeypatch.setattr(ls.cmg, "fable_sole_active", lambda today=None: True)
    t = filled_template()
    p = write_brief(run_dir, t, reviewed=False)
    add_row(tmp_ledger, t, "fable", "anthropic")
    assert ls.brief_check(p, org="proj-org") == []
    assert ls.with_standin({"anthropic"}) == {"anthropic", "openai", "xai"}


def test_after_the_sole_window_fable_alone_is_refused(run_dir, tmp_ledger, monkeypatch):
    monkeypatch.setattr(ls.cmg, "fable_sole_active", lambda today=None: False)
    monkeypatch.setattr(ls.cmg, "fable_standin_active", lambda today=None: False)
    t = filled_template()
    p = write_brief(run_dir, t, reviewed=False)
    add_row(tmp_ledger, t, "fable", "anthropic")
    probs = ls.brief_check(p, org="proj-org")
    assert any("no codex review" in x for x in probs) and any("no grok review" in x for x in probs)


def test_the_sole_window_needs_a_fable_row(monkeypatch):
    monkeypatch.setattr(ls.cmg, "fable_sole_active", lambda today=None: True)
    assert ls.with_standin(set()) == set()
    assert ls.with_standin({"openai"}) == {"openai"}


def test_the_sole_window_names_both_slots(monkeypatch):
    """standin-1205 F5: with Fable alone in the sole window, both slots are named, in order."""
    monkeypatch.setattr(ls.cmg, "fable_sole_active", lambda today=None: True)
    assert ls.standin_slot({"anthropic"}) == "codex and grok"
    assert ls.standin_slot({"anthropic", "xai"}) == "codex"


def test_review_warnings_says_fable_filled_both_slots(run_dir, tmp_ledger, monkeypatch):
    """standin-1205 mutation survivor: the sole-window warning names both slots."""
    monkeypatch.setattr(ls.cmg, "fable_sole_active", lambda today=None: True)
    t = filled_template()
    write_brief(run_dir, t, reviewed=False)
    add_row(tmp_ledger, t, "fable", "anthropic")
    w = ls.review_warnings(t, tmp_ledger)
    assert any("Fable filled both review slots" in x for x in w), w
    assert not any("stood in for" in x for x in w)



# ---------------------------------------------------------------- S11, 2026-11-29
# Owner ruling, 2026-11-29: from the next swarm on, a brief
# names its job-search output, and brief_check refuses one that does not.

def _without_line(text: str, label: str) -> str:
    return re.sub(rf"^{re.escape(label)}:.*\n", "", text, flags=re.M)


def _with_job_output(text: str, value: str) -> str:
    return re.sub(rf"^{re.escape(ls.JOB_OUTPUT_FIELD)}:.*$",
                  lambda _m: f"{ls.JOB_OUTPUT_FIELD}: {value}", text, count=1, flags=re.M)


def test_the_template_carries_the_job_search_output_field():
    assert re.search(rf"^{re.escape(ls.JOB_OUTPUT_FIELD)}: <", TEMPLATE.read_text(), re.M)


def test_a_brief_with_no_job_search_output_line_is_refused(run_dir):
    p = write_brief(run_dir, _without_line(filled_template(), ls.JOB_OUTPUT_FIELD))
    problems = ls.brief_check(p, org="proj-org")
    # The missing-line message, not the empty-value one: a missing line says where it goes.
    assert any(x.startswith(f"no '{ls.JOB_OUTPUT_FIELD}:") and "above the first heading" in x
               for x in problems), problems


@pytest.mark.parametrize("value", ["", "none", "None.", "NONE: tooling only", "n/a", "N/A",
                                   "na", "nothing this run", "-", "<what this run produces>"])
def test_a_job_search_output_of_none_or_a_placeholder_is_refused(run_dir, value):
    p = write_brief(run_dir, _with_job_output(filled_template(), value))
    problems = ls.brief_check(p, org="proj-org")
    assert any(ls.JOB_OUTPUT_FIELD in x for x in problems), problems


def test_a_named_job_search_output_passes(run_dir):
    t = _with_job_output(filled_template(), "3 cold-outreach drafts for ranked targets, unsent")
    p = write_brief(run_dir, t)
    assert ls.brief_check(p, org="proj-org") == []


def test_a_job_search_output_line_inside_a_comment_does_not_count(run_dir):
    t = _without_line(filled_template(), ls.JOB_OUTPUT_FIELD)
    t = t.replace("## Ranked backlog", f"<!--\n{ls.JOB_OUTPUT_FIELD}: drafts\n-->\n\n## Ranked backlog", 1)
    p = write_brief(run_dir, t)
    assert any(ls.JOB_OUTPUT_FIELD in x for x in ls.brief_check(p, org="proj-org"))


def test_a_job_search_output_line_below_the_first_heading_does_not_count(run_dir):
    """The run-level lines sit above the first '## ' heading; a line in a section body is
    that section's text, not the run's output."""
    t = _without_line(filled_template(), ls.JOB_OUTPUT_FIELD)
    t = t.replace("## Org work", f"{ls.JOB_OUTPUT_FIELD}: drafts\n\n## Org work", 1)
    p = write_brief(run_dir, t)
    assert any(ls.JOB_OUTPUT_FIELD in x for x in ls.brief_check(p, org="proj-org"))


# ---- the owner-label rename (ORG 11, 2026-11-29): the new label, and the old one until a
# later run removes the alias. A brief written with the old label still passes when it
# carries a Job-search output line; the 11-29b brief has none and launched under main's
# tools, so S11 lands only after that run's last window (Fable r1 F1).

FICTIONAL_PROFILE = "# Profile\n\n- **Name:** Jordan Lee\n"


@pytest.fixture
def legacy_profile(tmp_ledger):
    """A fictional owner (Jordan Lee) for the legacy label, read from the gitignored profile the
    way needs_legacy() reads the real one. tmp_ledger points LEDGER_ROOT at tmp_path."""
    d = tmp_ledger / "data"
    d.mkdir(parents=True, exist_ok=True)
    (d / "profile.md").write_text(FICTIONAL_PROFILE, encoding="utf-8")
    labels, files = ls.needs_legacy()
    assert labels == ("Needs Jordan",) and files == ("NEEDS-JORDAN.md",)
    return labels[0], files[0]


def test_needs_legacy_is_empty_without_a_profile(tmp_ledger):
    assert ls.needs_legacy() == ((), ())


def test_needs_legacy_is_built_from_the_profile_name(legacy_profile):
    pass   # asserted in the fixture: the first name, capitalized and upper-cased


def test_the_template_uses_the_new_owner_label_and_file(legacy_profile):
    old, old_file = legacy_profile
    t = TEMPLATE.read_text()
    assert re.search(rf"^{re.escape(ls.NEEDS_FIELD)}: `output/overnight-<MMDDYY>/{ls.NEEDS_FILE}`", t, re.M)
    assert f"- **{ls.NEEDS_FIELD}:**" in t
    assert old not in t and old_file not in t


def _owner_hits(text: str, profile_text: str) -> list:
    sys.path.insert(0, str(ROOT / "tools"))
    import facts
    return [tok for tok in facts.owner_tokens(profile_text)
            if re.search(rf"(?<![\w]){re.escape(tok)}(?![\w])", text, re.I)]


def test_the_owner_check_finds_a_planted_name():
    # Planted control: the same check that clears the template finds a name put into it.
    planted = TEMPLATE.read_text() + "\nNeeds Jordan: x\n"
    assert _owner_hits(planted, FICTIONAL_PROFILE)


def test_the_template_names_no_owner():
    """Public template: no token of the real owner's profile (S1 census, 2026-11-29). The
    tokens are read from the gitignored profile, so a fresh clone without one skips."""
    sys.path.insert(0, str(ROOT / "tools"))
    import vault_paths
    for root in (ROOT, vault_paths.main_checkout(ROOT)):
        prof = Path(root) / "data" / "profile.md"
        if prof.is_file():
            break
    else:
        pytest.skip("no data/profile.md: the owner's tokens are not readable here")
    assert _owner_hits(TEMPLATE.read_text(), prof.read_text(encoding="utf-8")) == []


def _legacy(text: str, old: str, old_file: str) -> str:
    return text.replace(ls.NEEDS_FIELD, old).replace(ls.NEEDS_FILE, old_file)


def test_a_brief_with_the_legacy_label_and_file_passes(run_dir, legacy_profile):
    old, old_file = legacy_profile
    (run_dir / ls.NEEDS_FILE).unlink(missing_ok=True)
    (run_dir / old_file).write_text("# legacy\n")
    p = write_brief(run_dir, _legacy(filled_template(), old, old_file))
    assert ls.brief_check(p, org="proj-org") == []


def test_a_legacy_label_is_not_read_without_a_profile(run_dir):
    """No profile, no alias: a brief using another person's legacy label fails as unlabelled."""
    t = _legacy(filled_template(), "Needs Jordan", "NEEDS-JORDAN.md")
    p = write_brief(run_dir, t)
    assert any(f"no '{ls.NEEDS_FIELD}:" in x for x in ls.brief_check(p, org="proj-org"))


def test_a_brief_with_the_new_label_and_file_passes(run_dir, legacy_profile):
    (run_dir / legacy_profile[1]).unlink(missing_ok=True)
    (run_dir / ls.NEEDS_FILE).write_text("# new\n")
    p = write_brief(run_dir, filled_template())
    assert ls.brief_check(p, org="proj-org") == []


def test_neither_needs_file_is_refused(run_dir, legacy_profile):
    for f in (ls.NEEDS_FILE, legacy_profile[1]):
        (run_dir / f).unlink(missing_ok=True)
    p = write_brief(run_dir, filled_template())
    assert any(ls.NEEDS_FILE in x for x in ls.brief_check(p, org="proj-org"))


def test_a_legacy_brief_missing_its_file_is_told_the_legacy_name(run_dir, legacy_profile):
    old, old_file = legacy_profile
    (run_dir / ls.NEEDS_FILE).unlink(missing_ok=True)
    p = write_brief(run_dir, _legacy(filled_template(), old, old_file))
    assert any(f"{old_file} does not exist" in x for x in ls.brief_check(p, org="proj-org"))


@pytest.mark.parametrize("label", ["new", "legacy"])
def test_no_needs_header_line_under_either_label_is_refused(run_dir, legacy_profile, label):
    t = filled_template() if label == "new" else _legacy(filled_template(), *legacy_profile)
    t = re.sub(r"^Needs \w+: `.*\n", "", t, flags=re.M)
    p = write_brief(run_dir, t)
    assert any(f"no '{ls.NEEDS_FIELD}:" in x for x in ls.brief_check(p, org="proj-org"))


def test_a_section_needs_field_under_the_legacy_label_counts(run_dir, legacy_profile):
    t = filled_template().replace(f"- **{ls.NEEDS_FIELD}:**", f"- **{legacy_profile[0]}:**")
    p = write_brief(run_dir, t)
    assert ls.brief_check(p, org="proj-org") == []


def test_a_legacy_section_needs_none_still_trips_the_done_when_rule(run_dir, legacy_profile):
    p = _section_brief(run_dir, Needs_owner=None)
    t = p.read_text().replace("- **Input:**", f"- **{legacy_profile[0]}:** none\n- **Input:**", 1)
    t = re.sub(r"^- \*\*Done when:\*\*.*$", "- **Done when:** data/x.md written", t,
               count=1, flags=re.M)
    p = write_brief(run_dir, t)
    assert any("Done when names data/" in x for x in ls.brief_check(p, org="proj-org"))


# ---- the 2026-11-29 rulings carried into the template (S11 Target (1)-(3))

@pytest.mark.parametrize("phrase", [
    "untouched committed tip",                      # L43, rule 17
    # L49 (narrow `--tests`) and L26 (review before the long mutation run) were superseded by
    # C1 ready-by-morning, 2026-12-04 (design §4): mutation at the default scope. RULING Q364 b
    # (2026-12-21) then put review before mutation; the order has its own test below.
    "at its default scope and without `--cache`",   # C1, rule 4
    "review that committed tip under rule 17",      # C1, rule 4
    "SIGTERM",                                      # L51, Org work
    "pbcopy",                                       # clipboard rule
    "pbpaste",
    "merge main into that branch",                  # held-branch rule
    "Nothing lives only in an organizer's session",  # merged handoff (L50 + L79)
    "org-heartbeat.txt",
])
def test_the_template_carries_the_11_29_rulings(phrase):
    assert phrase in TEMPLATE.read_text(), phrase


def test_rule_4_puts_review_before_mutation_and_asks_for_no_branch_suite():
    """RULING Q364 b, the order mutation_check.review_order_refusal enforces. Each numbered step is
    read on its own, so a swapped number, a swapped text or a full mutation run in the build fails."""
    rule = ls._rule_lines(TEMPLATE.read_text())[4]
    parts = re.split(r"\((\d)\) ", rule[rule.index("**Order of work"):])
    assert parts[1::2] == list("12345")
    steps = ["with tests written as tables", "`/audit-pii` on the branch", "codex_verify.py --sweep",
             "review that committed tip under rule 17", "mutation_check.py \"$(cat -- <file:file>)\" --isolation"]
    for n, (mark, text) in enumerate(zip(steps, parts[2::2]), 1):
        assert mark in text and rule.count(mark) == 1, (n, mark)
    assert "before review round 1" in parts[2] and "--changed-lines-only --tests " in parts[2]
    assert "A section runs no full suite" in parts[-1]
    assert "suite_record.py run" not in "".join(ls._rule_lines(TEMPLATE.read_text())[n] for n in (4, 10, 16))
    assert [n for n, text in zip(parts[1::2], parts[2::2]) if "mutation_check.py" in text] == ["1", "5"]
    assert "Mutation comes before review" not in rule and "review last" not in rule


def test_parse_brief_reads_the_owner_path(run_dir):
    b = ls.parse_brief(filled_template())
    assert b.needs_owner == "output/overnight-010126/NEEDS-OWNER.md"
    assert b.needs_label == ls.NEEDS_FIELD


# --- swarm-120126 L7c U6: the launcher writes the org's cron tick as one swarm_watch call ------
# Before: prompts/ORG-cron-current.txt was hand-written prose each run (heartbeat by echo, ps by
# hand, per-section log ages by hand); swarm_watch was called by 0 cron or brief files.

def _cron(run_dir):
    return (run_dir / "prompts" / "ORG-cron-current.txt").read_text(encoding="utf-8")


def test_launch_writes_the_org_cron_tick_calling_swarm_watch_with_heartbeat(run_dir, monkeypatch):
    monkeypatch.setattr(ls, "open_window", lambda cmd: None)
    p = write_brief(run_dir, filled_template())
    assert ls.main([str(p), "--org", "proj-org", "--dry-run", "--repo", str(run_dir.parents[1])]) == 0
    text = _cron(run_dir)
    call = [l for l in text.splitlines() if "tools/swarm_watch.py" in l]
    assert len(call) == 1, text
    c = call[0]
    assert "--brief output/overnight-010126/brief.md" in c
    assert "--heartbeat output/overnight-010126/org-heartbeat.txt" in c
    assert "--org-id 'proj-org overnight-010126'" in c
    assert "--write-state output/overnight-010126/org-watch.md" in c and "--processes" in c
    assert re.search(r"--since '\d{4}-\d{2}-\d{2} \d{2}:\d{2}'", c)
    # Usage budget (owner ruling, 2026-12-01): the coordination tick runs every 30 minutes, logs only on change.
    assert "every 30 minutes" in text and "log only on change" in text
    m = re.search(r"cron '(\d+),(\d+) \* \* \* \*'", text)
    assert m and int(m.group(2)) - int(m.group(1)) == 30


def test_the_generated_tick_command_runs_against_its_own_brief(run_dir, monkeypatch):
    """The call is not only text: run it (with --no-suite, --now) from the repo root it names."""
    monkeypatch.setattr(ls, "open_window", lambda cmd: None)
    p = write_brief(run_dir, filled_template())
    ls.main([str(p), "--org", "proj-org", "--dry-run", "--repo", str(run_dir.parents[1])])
    c = [l for l in _cron(run_dir).splitlines() if "tools/swarm_watch.py" in l][0]
    cmd = c[c.index("tools/swarm_watch.py"):].replace("tools/swarm_watch.py", str(ROOT / "tools" / "swarm_watch.py"), 1)
    r = subprocess.run(f"{sys.executable} {cmd} --no-suite --workstreams data/workstreams", shell=True,
                       cwd=run_dir.parents[1], capture_output=True, text=True,
                       env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    assert r.returncode in (0, 1), r.stderr[-800:]
    assert (run_dir / "org-heartbeat.txt").read_text(encoding="utf-8").rstrip().endswith("proj-org overnight-010126")
    assert (run_dir / "org-watch.md").exists()


def test_an_existing_org_cron_file_is_kept_on_a_later_launch(run_dir, monkeypatch, capsys):
    """A mid-run launch of one window must not reset the org's tick (its --since would move)."""
    monkeypatch.setattr(ls, "open_window", lambda cmd: None)
    p = write_brief(run_dir, filled_template())
    (run_dir / "prompts").mkdir(exist_ok=True)
    (run_dir / "prompts" / "ORG-cron-current.txt").write_text("the org's current tick\n", encoding="utf-8")
    ls.main([str(p), "--org", "proj-org", "--dry-run", "--repo", str(run_dir.parents[1])])
    assert _cron(run_dir) == "the org's current tick\n"
    assert "kept existing" in capsys.readouterr().out


def test_write_org_cron_says_what_it_did(tmp_path):
    """U12 (mutation at the U11 tip): main prints this line, so it must name the file written."""
    prompts = tmp_path / "prompts"
    prompts.mkdir()
    brief = tmp_path / "output" / "swarm-010126" / "brief.md"
    brief.parent.mkdir(parents=True)
    brief.write_text("x\n", encoding="utf-8")
    first = ls.write_org_cron(prompts, "proj-org", tmp_path, brief, "output/swarm-010126/brief.md")
    assert first == f"wrote {prompts / ls.ORG_CRON_FILE}"
    assert ls.write_org_cron(prompts, "proj-org", tmp_path, brief, "output/swarm-010126/brief.md") \
        == f"kept existing {prompts / ls.ORG_CRON_FILE}"


# ---------------------------------------------------------------- L3 unit 7 (swarm 120226)
# Owner ruling 2026-12-02 item 5: a disposition for every lesson at swarm close-out, and the next
# swarm cannot launch while the previous one left a lesson without one. Old rows are exempt by
# swarm id (before 1202), never by the field being absent (org note 2199.F12).

def _lesson_row(root: Path, swarm: str, at: str, disposed: bool = False,
                folder: str | None = None) -> None:
    import json
    sys.path.insert(0, str(ROOT / "tools"))
    import learning_ledger as ll
    row = {"at": at, "swarm": swarm, "session": "proj-a1-abc123", "kind": "mistake",
           "lesson": "Reported a count without naming its denominator."}
    if disposed:
        row["disposition"] = ll.make_disposition("drop", "a recurrence of an existing rule",
                                                 "proj-a1-abc123", at)
    f = root / "output" / f"lessons-{folder or swarm}" / "lessons.jsonl"
    f.parent.mkdir(parents=True, exist_ok=True)
    with f.open("a") as fh:
        fh.write(json.dumps(row) + "\n")


def _swarm_dir(root: Path, name: str) -> Path:
    d = root / "output" / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "NEEDS-OWNER.md").write_text("# Needs owner\n")
    ws = root / "data" / "workstreams"
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "filled.md").write_text("# filled\n")
    return d


def test_a_later_swarm_is_refused_while_an_earlier_1202_lesson_is_undisposed(tmp_path):
    _lesson_row(tmp_path, "1202", "2026-12-02T23:00:00+00:00")
    p = write_brief(_swarm_dir(tmp_path, "swarm-120326"), filled_template())
    hits = [x for x in ls.brief_check(p, org="proj-org") if "disposition" in x]
    assert len(hits) == 1
    assert "lessons-1202" in hits[0] and "swarm_lessons_write.py" in hits[0] and "dispose" in hits[0]


def test_run_2_of_the_same_swarm_is_not_blocked_by_its_own_run_1_lessons(tmp_path):
    _lesson_row(tmp_path, "1202", "2026-12-02T23:00:00+00:00")
    p = write_brief(_swarm_dir(tmp_path, "swarm-120226"), filled_template())
    assert ls.brief_check(p, org="proj-org") == []


def test_a_disposed_1202_lesson_lets_a_later_launch_through(tmp_path):
    _lesson_row(tmp_path, "1202", "2026-12-02T23:00:00+00:00", disposed=True)
    p = write_brief(_swarm_dir(tmp_path, "swarm-120326"), filled_template())
    assert ls.brief_check(p, org="proj-org") == []


def test_an_older_swarm_without_dispositions_does_not_refuse(tmp_path):
    _lesson_row(tmp_path, "1129b", "2026-11-29T10:00:00+00:00")
    _lesson_row(tmp_path, "1201", "2026-12-01T23:00:00+00:00")
    p = write_brief(_swarm_dir(tmp_path, "overnight-120326"), filled_template())
    assert ls.brief_check(p, org="proj-org") == []


def test_a_brief_folder_with_no_date_checks_every_swarm_and_says_so(tmp_path):
    _lesson_row(tmp_path, "1202", "2026-12-02T23:00:00+00:00")
    p = write_brief(_swarm_dir(tmp_path, "adhoc-run"), filled_template())
    hits = [x for x in ls.brief_check(p, org="proj-org") if "disposition" in x]
    assert len(hits) == 1 and "no date" in hits[0]


def test_dry_run_refuses_while_an_earlier_lesson_is_undisposed(tmp_path, capsys):
    _lesson_row(tmp_path, "1202", "2026-12-02T23:00:00+00:00")
    p = write_brief(_swarm_dir(tmp_path, "swarm-120326"), filled_template())
    assert ls.main([str(p), "--org", "proj-org", "--dry-run", "--repo", str(tmp_path)]) == 2
    assert "disposition" in capsys.readouterr().err


@pytest.mark.parametrize("folder,date", [("swarm-120226", "2026-12-02"),
                                         ("overnight-010327", "2027-01-03"),
                                         ("adhoc-run", None)])
def test_launch_date_from_the_brief_folder(tmp_path, folder, date):
    assert ls.launch_date(tmp_path / "output" / folder / "brief.md") == date


def test_template_rules_6_and_18_name_the_lessons_writer_with_rule_and_disposition():
    rules = ls._rule_lines(TEMPLATE.read_text())
    for n in (6, 18):
        assert "swarm_lessons_write.py" in rules[n], n
        assert "--disposition" in rules[n], n
    assert "--rule" in rules[6] and "--new-rule" in rules[6]


def test_launch_swarm_takes_the_vocabulary_from_learning_ledger():
    text = (ROOT / "tools" / "launch_swarm.py").read_text()
    assert "swarm_lessons_write" in text
    for word in ('"bump"', '"new-rule"', '"drop"', '"fixed"'):
        assert word not in text


# --- Codex 2207.F1 (org ruling 2026-12-02): the refusal fails CLOSED on a corrupt row. ---

def _corrupt(root: Path, swarm: str, text: str) -> Path:
    f = root / "output" / f"lessons-{swarm}" / "lessons.jsonl"
    f.parent.mkdir(parents=True, exist_ok=True)
    with f.open("a") as fh:
        fh.write(text + "\n")
    return f


def test_an_unparseable_lesson_line_of_an_earlier_swarm_refuses_the_launch(tmp_path):
    _corrupt(tmp_path, "1202", "{not json")
    p = write_brief(_swarm_dir(tmp_path, "swarm-120326"), filled_template())
    hits = [x for x in ls.brief_check(p, org="proj-org") if "unreadable or invalid" in x]
    assert len(hits) == 1 and "lessons-1202/lessons.jsonl:1" in hits[0]


def test_a_schema_invalid_lesson_row_refuses_the_launch(tmp_path):
    _lesson_row(tmp_path, "1202", "2026-12-02T23:00:00+00:00", disposed=True)
    _corrupt(tmp_path, "1202", '{"swarm": "1202", "lesson": "no at, no session, no kind"}')
    p = write_brief(_swarm_dir(tmp_path, "swarm-120326"), filled_template())
    hits = [x for x in ls.brief_check(p, org="proj-org") if "unreadable or invalid" in x]
    assert len(hits) == 1 and "lessons-1202/lessons.jsonl:2" in hits[0]


def test_a_corrupt_row_in_the_launching_swarms_own_folder_does_not_refuse_run_2(tmp_path):
    _corrupt(tmp_path, "1202", "{not json")
    p = write_brief(_swarm_dir(tmp_path, "swarm-120226"), filled_template())
    assert ls.brief_check(p, org="proj-org") == []


def test_a_corrupt_row_of_a_swarm_before_1202_does_not_refuse(tmp_path):
    _corrupt(tmp_path, "1201", "{not json")
    p = write_brief(_swarm_dir(tmp_path, "swarm-120326"), filled_template())
    assert ls.brief_check(p, org="proj-org") == []


def test_invalid_rows_lists_file_line_and_reason(tmp_path):
    import swarm_lessons_write as sw
    _corrupt(tmp_path, "1202", "{not json")
    rows = sw.invalid_rows(tmp_path)
    assert [(Path(r["file"]).parent.name, r["line"]) for r in rows] == [("lessons-1202", 1)]
    assert rows[0]["reason"]


# --- Fable diff round (934ab801) F1 F2 F4 F7 F9, org ruling 2026-12-02: last fix round. ---

def test_launch_date_reads_a_lettered_folder():
    assert ls.launch_date(Path("output/swarm-120326b/brief.md")) == "2026-12-03"


def test_run_2_of_a_lettered_swarm_is_not_refused_by_its_own_lessons(tmp_path):
    _lesson_row(tmp_path, "1203b", "2026-12-03T23:00:00+00:00")
    p = write_brief(_swarm_dir(tmp_path, "swarm-120326b"), filled_template())
    assert ls.brief_check(p, org="proj-org") == []


def test_a_relative_brief_path_still_reads_its_folder_date(tmp_path, monkeypatch):
    d = _swarm_dir(tmp_path, "swarm-120226")
    monkeypatch.chdir(d)
    assert ls.launch_date(Path("brief.md")) == "2026-12-02"


def test_a_corrupt_row_in_an_undatable_folder_refuses(tmp_path):
    _corrupt(tmp_path, "1302", "{not json")
    p = write_brief(_swarm_dir(tmp_path, "swarm-120326"), filled_template())
    hits = [x for x in ls.brief_check(p, org="proj-org") if "unreadable or invalid" in x]
    assert len(hits) == 1 and "lessons-1302/lessons.jsonl:1" in hits[0]


def test_a_december_corrupt_row_refuses_a_january_launch(tmp_path):
    _corrupt(tmp_path, "1231", "{not json")
    p = write_brief(_swarm_dir(tmp_path, "swarm-010227"), filled_template())
    hits = [x for x in ls.brief_check(p, org="proj-org") if "unreadable or invalid" in x]
    assert len(hits) == 1 and "lessons-1231" in hits[0]


def test_the_corrupt_row_message_does_not_send_anyone_to_hand_edit(tmp_path):
    _corrupt(tmp_path, "1202", "{not json")
    p = write_brief(_swarm_dir(tmp_path, "swarm-120326"), filled_template())
    hit = [x for x in ls.brief_check(p, org="proj-org") if "unreadable or invalid" in x][0]
    assert "by hand" not in hit and "append-only" in hit and "check" in hit


# --- Fable 2222.F1 (P0, org ruling 2026-12-02): order swarms by (date, letter). ---

def test_a_same_day_lettered_launch_is_refused_by_the_unlettered_swarms_undisposed_row(tmp_path):
    _lesson_row(tmp_path, "1203", "2026-12-03T20:00:00+00:00")
    p = write_brief(_swarm_dir(tmp_path, "swarm-120326b"), filled_template())
    hits = [x for x in ls.brief_check(p, org="proj-org") if "disposition" in x]
    assert len(hits) == 1 and "lessons-1203/" in hits[0]


def test_a_same_day_lettered_launch_is_refused_by_the_unlettered_swarms_corrupt_row(tmp_path):
    _corrupt(tmp_path, "1203", "{not json")
    p = write_brief(_swarm_dir(tmp_path, "swarm-120326b"), filled_template())
    assert [x for x in ls.brief_check(p, org="proj-org") if "unreadable or invalid" in x]


def test_run_2_of_the_same_lettered_swarm_has_an_equal_key_and_passes(tmp_path):
    _lesson_row(tmp_path, "1203b", "2026-12-03T23:00:00+00:00")
    _corrupt(tmp_path, "1203b", "{not json")
    p = write_brief(_swarm_dir(tmp_path, "swarm-120326b"), filled_template())
    assert ls.brief_check(p, org="proj-org") == []


def test_an_unlettered_launch_is_not_refused_by_a_later_lettered_same_day_swarm(tmp_path):
    _lesson_row(tmp_path, "1203b", "2026-12-03T23:00:00+00:00")
    p = write_brief(_swarm_dir(tmp_path, "swarm-120326"), filled_template())
    assert ls.brief_check(p, org="proj-org") == []


@pytest.mark.parametrize("a,b", [(("2026-12-03", ""), ("2026-12-03", "b")),
                                 (("2026-12-03", "b"), ("2026-12-03", "c")),
                                 (("2026-12-02", "z"), ("2026-12-03", ""))])
def test_swarm_keys_order_no_letter_first(a, b):
    assert ls.swarm_key(*a) < ls.swarm_key(*b)


# ── C1 ready-by-morning (2026-12-04): output/analysis/120426-ready-by-morning-design.md §3-§5, §8a ──
# The Requirements line: every item on it cites a source (a RULING id, a rules-table row slug of
# this brief, or a path:line), or the launch is refused. One row per spelling of the input class.

@pytest.mark.parametrize("value, ok", [
    ("Q104", True),                                              # a RULING id
    ("Q104; Q105", True),                                        # two items, ';'
    ("Q104, Q105", True),                                        # two items, ','
    ("Q104 (3-round cap, counted by a tool)", True),             # a comma inside parentheses is one item
    ("`tools/launch_swarm.py:115`", True),                       # a path:line, backticked
    ("tools/launch_swarm.py:115", True),                         # a path:line, bare
    ("framework/templates/overnight-brief.md:79 (rule 14)", True),
    ("filled", True),                                            # the brief's rules-table row slug
    ("filled (keeps the rule); Q71", True),
    ("none", False),                                             # no source at all
    ("keep the tests green", False),                             # prose, no source
    ("Q104; keep the tests green", False),                       # one item cites, the next does not
    ("keep the tests green; Q104", False),                       # the item without a source comes first
    ("keep the tests green, Q104", False),
    ("Q104,", True),                                             # a trailing separator is not an item
    ("q104", False),                                             # a RULING id is upper case Q
    ("Q", False),                                                # no number
    ("XQ104", False),                                            # not a whole token
    ("tools/launch_swarm.py", False),                            # a path with no line
    ("tools/launch_swarm.py:", False),                           # a colon with no line
    ("launch_swarm:115", False),                                 # no file extension: not a path
    ("filledx", False),                                          # a slug only as a whole token
    ("unfilled", False),
    ("other-rule-slug", False),                                  # a slug not in this brief's table
])
def test_requirements_items_must_each_cite_a_source(run_dir, value, ok):
    p = _section_brief(run_dir, Requirements=value)
    problems = [x for x in ls.brief_check(p, org="proj-org") if "Requirements" in x]
    assert (problems == []) is ok, problems


def test_a_requirements_refusal_names_the_item_without_a_source(run_dir):
    p = _section_brief(run_dir, Requirements="Q104; keep the tests green")
    problems = [x for x in ls.brief_check(p, org="proj-org") if "Requirements" in x]
    assert len(problems) == 1 and problems[0].startswith("S1:")
    assert "'keep the tests green'" in problems[0] and "'Q104'" not in problems[0]


@pytest.mark.parametrize("rows, value, ok", [
    (["| `feedback_a` | says | respects |"], "feedback_a", True),   # backticked slug cell
    (["| feedback_a | says | respects |"], "feedback_a", True),     # bare slug cell
    (["| feedback_a | says | respects |"], "feedback_b", False),
    ([], "feedback_a", False),                                     # no table rows: no slugs
])
def test_requirements_slugs_come_from_this_briefs_rules_table(rows, value, ok):
    table = "| Rule | What it says | This plan |\n|---|---|---|\n" + "\n".join(rows) + "\n"
    text = "# t\n\n## Rules checked against this plan\n\n" + table + "\n## Sections\n"
    assert (ls.requirements_problems("S1", value, ls.rules_table_slugs(text)) == []) is ok


def test_the_review_ask_carries_the_simplicity_clause():
    clause = ("a part of a section that could be removed, or merged with existing code, while still "
              "meeting that section's Requirements")
    assert clause in ls.REVIEW_ASK
    assert clause in ls.review_command("b.md", "codex")


@pytest.mark.parametrize("gone", [
    "Run the review rounds before the long mutation run",
    "The first mutation run narrows `--tests`",
    "Codex then Grok, serially, fully staged",
])
def test_the_old_order_of_work_is_gone_from_the_template(gone):
    assert gone not in TEMPLATE.read_text()


def test_the_template_section_carries_the_requirements_line():
    assert "- **Requirements:** " + REQUIREMENTS_PLACEHOLDER in TEMPLATE.read_text()


def test_verify_step_0b_points_at_rule_4_and_the_round_cap():
    skill = (ROOT / ".claude" / "skills" / "verify" / "SKILL.md").read_text()
    step = skill[skill.index("0b. "):skill.index("0c. ")]
    assert "rule 4" in step and "overnight-brief.md" in step and "3 rounds" in step


# --- Owner ruling 2026-12-10 (funnel-intake.md, RULINGS swarm 121026: lesson gate): a row that a
# section of the brief names on a '- **Fixes lesson:**' line does not refuse THAT brief. ---

def _fixes(text: str, *values: str) -> str:
    """The filled template with one '- **Fixes lesson:**' line per value under S1's Owns line."""
    lines = "".join(f"\n- **Fixes lesson:** {v}" for v in values)
    return re.sub(r"^(- \*\*Owns:\*\*.*)$", lambda m: m.group(1) + lines, text, count=1, flags=re.M)


DETAIL = {"fixed": 'fix.md:1 says "the quoted fix"', "drop": "a recurrence of an existing rule"}


def _two_rows(root: Path) -> None:
    _lesson_row(root, "1202", "2026-12-02T23:00:00+00:00")
    _lesson_row(root, "1202", "2026-12-02T23:30:00+00:00")


def test_a_named_target_exempts_its_row_and_launches(tmp_path):
    _lesson_row(tmp_path, "1202", "2026-12-02T23:00:00+00:00")
    p = write_brief(_swarm_dir(tmp_path, "swarm-120326"),
                    _fixes(filled_template(), "lessons-1202/lessons.jsonl:1"))
    assert ls.brief_check(p, org="proj-org") == []


def test_a_named_target_exempts_only_its_own_row(tmp_path):
    _two_rows(tmp_path)
    p = write_brief(_swarm_dir(tmp_path, "swarm-120326"),
                    _fixes(filled_template(), "lessons-1202/lessons.jsonl:1"))
    hits = [x for x in ls.brief_check(p, org="proj-org") if "have no disposition" in x]
    assert len(hits) == 1
    assert hits[0].startswith("1 lesson row(s)")
    assert "lessons-1202/lessons.jsonl:2" in hits[0] and "lessons.jsonl:1 " not in hits[0]


def test_two_target_lines_exempt_both_rows(tmp_path):
    _two_rows(tmp_path)
    p = write_brief(_swarm_dir(tmp_path, "swarm-120326"),
                    _fixes(filled_template(), "lessons-1202/lessons.jsonl:1",
                           "lessons-1202/lessons.jsonl:2"))
    assert ls.brief_check(p, org="proj-org") == []


@pytest.mark.parametrize("value", [
    "`lessons-1202/lessons.jsonl:1`",            # backticked
    "lessons-1202/lessons.jsonl:1, lessons-1202/lessons.jsonl:2",   # a list
    "output/lessons-1202/lessons.jsonl:1",       # a longer path
    "lessons-1202/lessons.jsonl line 1",         # prose
    "lessons-1202/lessons.jsonl:01",             # a padded line number
    "1202:1",
])
def test_a_malformed_target_line_names_nothing_and_is_a_problem(tmp_path, value):
    _lesson_row(tmp_path, "1202", "2026-12-02T23:00:00+00:00")
    p = write_brief(_swarm_dir(tmp_path, "swarm-120326"), _fixes(filled_template(), value))
    problems = ls.brief_check(p, org="proj-org")
    assert [x for x in problems if "have no disposition" in x and "lessons-1202/lessons.jsonl:1" in x]
    assert [x for x in problems if x.startswith("S1: '- **Fixes lesson:**") and "names no lesson row" in x]


def test_a_target_in_prose_or_a_comment_names_nothing(tmp_path):
    _lesson_row(tmp_path, "1202", "2026-12-02T23:00:00+00:00")
    text = re.sub(r"^(- \*\*Owns:\*\*.*)$",
                  lambda m: m.group(1) + "\nFixes lesson: lessons-1202/lessons.jsonl:1"
                  "\n<!-- - **Fixes lesson:** lessons-1202/lessons.jsonl:1 -->",
                  filled_template(), count=1, flags=re.M)
    p = write_brief(_swarm_dir(tmp_path, "swarm-120326"), text)
    hits = [x for x in ls.brief_check(p, org="proj-org") if "have no disposition" in x]
    assert len(hits) == 1 and "lessons-1202/lessons.jsonl:1" in hits[0]


@pytest.mark.parametrize("value", ["lessons-1202/lessons.jsonl:9",     # no such line
                                   "lessons-1203/lessons.jsonl:1"])    # no such folder
def test_a_target_matching_no_undisposed_row_is_a_problem(tmp_path, value):
    _lesson_row(tmp_path, "1202", "2026-12-02T23:00:00+00:00", disposed=True)
    p = write_brief(_swarm_dir(tmp_path, "swarm-120326"), _fixes(filled_template(), value))
    hits = [x for x in ls.brief_check(p, org="proj-org") if "matches no lesson row that is" in x]
    assert len(hits) == 1 and hits[0].startswith("S1: ") and value in hits[0]


@pytest.mark.parametrize("sealed", [True, False], ids=["in the row", "by a dispose event"])
@pytest.mark.parametrize("kind,accepted", [("fixed", True), ("drop", False)])
def test_a_target_naming_a_disposed_row_passes_only_when_disposed_as_fixed(tmp_path, capsys, monkeypatch,
                                                                           kind, accepted, sealed):
    """Landing a section disposes its row as fixed, and a later reopen of the same brief must still
    launch (orchestration.md, 2026-12-22). A row disposed any other way was not fixed by it."""
    import learning_ledger as ll
    import swarm_lessons_write as sw
    monkeypatch.setattr(ls, "open_window", lambda cmd: None)
    at = "2026-12-02T23:00:00+00:00"
    _lesson_row(tmp_path, "1202", at)
    (tmp_path / "fix.md").write_text("the quoted fix\n")   # what the close contract asks of fixed
    f = tmp_path / "output" / "lessons-1202" / "lessons.jsonl"
    if sealed:
        import json
        row = json.loads(f.read_text())
        row["disposition"] = ll.make_disposition(kind, DETAIL[kind], "proj-a1-abc123", at)
        f.write_text(json.dumps(row) + "\n")
    else:
        got = sw.dispose(tmp_path, "1202", 1, "proj-a1-abc123", kind, DETAIL[kind])
        assert sw.undisposed(tmp_path) == [], got
    p = write_brief(_swarm_dir(tmp_path, "swarm-120326"),
                    _fixes(filled_template(), "lessons-1202/lessons.jsonl:1"))
    hits = [x for x in ls.brief_check(p, org="proj-org") if "lessons-1202/lessons.jsonl:1" in x]
    assert (hits == []) is accepted
    if accepted:   # nothing is left to dispose, so the launch prints no dispose command for it
        assert ls.main([str(p), "--org", "proj-org", "--dry-run", "--repo", str(tmp_path)]) == 0
        assert "is exempt for this brief only" not in capsys.readouterr().out
    else:
        assert "disposed as fixed" in hits[0]


def test_a_target_in_one_brief_does_not_exempt_another_brief(tmp_path):
    _lesson_row(tmp_path, "1202", "2026-12-02T23:00:00+00:00")
    write_brief(_swarm_dir(tmp_path, "swarm-120326"),
                _fixes(filled_template(), "lessons-1202/lessons.jsonl:1"))
    other = write_brief(_swarm_dir(tmp_path, "swarm-120326b"), filled_template())
    hits = [x for x in ls.brief_check(other, org="proj-org") if "have no disposition" in x]
    assert len(hits) == 1 and "lessons-1202/lessons.jsonl:1" in hits[0]


def test_the_exemption_writes_no_disposition(tmp_path):
    import swarm_lessons_write as sw
    _lesson_row(tmp_path, "1202", "2026-12-02T23:00:00+00:00")
    p = write_brief(_swarm_dir(tmp_path, "swarm-120326"),
                    _fixes(filled_template(), "lessons-1202/lessons.jsonl:1"))
    assert ls.brief_check(p, org="proj-org") == []
    assert [ls.lesson_row_ref(r) for r in sw.undisposed(tmp_path)] == ["lessons-1202/lessons.jsonl:1"]


def test_the_refusal_names_the_fixes_lesson_form(tmp_path):
    _lesson_row(tmp_path, "1202", "2026-12-02T23:00:00+00:00")
    p = write_brief(_swarm_dir(tmp_path, "swarm-120326"), filled_template())
    hit = [x for x in ls.brief_check(p, org="proj-org") if "have no disposition" in x][0]
    assert "- **Fixes lesson:** lessons-<MMDD[x]>/lessons.jsonl:<line>" in hit


def test_exempt_lessons_lists_each_named_undisposed_row_with_its_sections(tmp_path):
    _two_rows(tmp_path)
    p = write_brief(_swarm_dir(tmp_path, "swarm-120326"),
                    _fixes(filled_template(), "lessons-1202/lessons.jsonl:2"))
    assert ls.exempt_lessons(p, tmp_path) == [("lessons-1202/lessons.jsonl:2", ["S1"])]


def test_the_launch_output_names_each_exempted_row_and_the_fixed_dispose_command(tmp_path, capsys,
                                                                                 monkeypatch):
    monkeypatch.setattr(ls, "open_window", lambda cmd: None)
    _two_rows(tmp_path)
    p = write_brief(_swarm_dir(tmp_path, "swarm-120326"),
                    _fixes(filled_template(), "lessons-1202/lessons.jsonl:1",
                           "lessons-1202/lessons.jsonl:2"))
    assert ls.main([str(p), "--org", "proj-org", "--dry-run", "--repo", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    for n in (1, 2):
        assert f"lesson row lessons-1202/lessons.jsonl:{n} is exempt for this brief only" in out
        assert (f"swarm_lessons_write.py dispose --swarm 1202 --line {n} --session <name-ref> "
                f"--disposition fixed") in out
    assert "still undisposed" in out


def test_the_refusal_names_a_row_by_its_folder_the_name_a_fixes_line_takes(tmp_path):
    # Fable 1220 F1: a row whose swarm field differs from its folder was refused under the field's
    # name, which a Fixes lesson line then could not match; dispose also keys by the folder.
    _lesson_row(tmp_path, "1202", "2026-12-02T23:00:00+00:00", folder="1203")
    p = write_brief(_swarm_dir(tmp_path, "swarm-120426"), filled_template())
    hit = [x for x in ls.brief_check(p, org="proj-org") if "have no disposition" in x][0]
    assert "lessons-1203/lessons.jsonl:1 (" in hit and "lessons-1202/" not in hit
    fixed = write_brief(_swarm_dir(tmp_path, "swarm-120426b"),
                        _fixes(filled_template(), "lessons-1203/lessons.jsonl:1"))
    assert ls.brief_check(fixed, org="proj-org") == []


def test_a_row_is_dated_by_its_folder_not_its_swarm_field(tmp_path):
    # Codex round 2 F1: a row in lessons-1202 whose swarm field reads 1203 was dated 1203, so a
    # swarm-120326 brief did not count it as earlier and launched past an undisposed row.
    _lesson_row(tmp_path, "1203", "2026-12-02T23:00:00+00:00", folder="1202")
    p = write_brief(_swarm_dir(tmp_path, "swarm-120326"), filled_template())
    hits = [x for x in ls.brief_check(p, org="proj-org") if "have no disposition" in x]
    assert len(hits) == 1 and "lessons-1202/lessons.jsonl:1 (" in hits[0]


# ---------------------------------------------------------------- swarm 121326 S9: unowned P0
# The 2026-12-12 case (orchestration.md next item 2026-12-13): a SECURITY P0 ruled into "the
# next overnight batch" sat open all night because no launched brief carried it as a section.
# Every to-do below is a placeholder; the task texts are not the real to-do's.

P0_TASK = "SECURITY P0: outside text can run as a command; decide Q901 and Q902 on their own"
BATCH_TASK = "Fix the example widget parser"
BATCH_NOTE = "Ruled into the next overnight batch by the owner"


def _todos(root: Path, active_rows: list, completed_rows: list = ()) -> None:
    """data/job-todos.md in the shape todo_write.py reads: (task, priority, due, status, notes)."""
    lines = ["# Job Search To-Dos", "", "## Active", "",
             "| Task | Priority | Due | Status | Notes |", "| --- | --- | --- | --- | --- |"]
    lines += [f"| {t} | {p} | {d} | {s} | {n} |" for t, p, d, s, n in active_rows]
    lines += ["", "## Completed", "", "| Task | Priority | Completed | Notes |", "| --- | --- | --- | --- |"]
    lines += [f"| {t} | {p} | {d} | {n} |" for t, p, d, n in completed_rows]
    f = root / "data" / "job-todos.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("\n".join(lines) + "\n")


def _case_1212(root: Path) -> None:
    """The 2026-12-12 shape: an open SECURITY P0 and an item deferred to the next batch."""
    _todos(root, [(P0_TASK, "High", "2026-12-12", "Pending", "Record: output/example/record.md"),
                  (BATCH_TASK, "High", "2026-12-12", "Pending", BATCH_NOTE),
                  ("Call the example contact", "Med", "2026-12-12", "Pending", "—")])


def _carrying(text: str, *tasks: str, section: str = "S1") -> str:
    """The brief with a '- **Carries to-do:**' line per task under `section`'s Owns line."""
    head, sep, rest = text.partition(f"### {section}:")
    owns_at = rest.index("- **Owns:**")
    line_end = rest.index("\n", owns_at) + 1
    extra = "".join(f"- **{ls.CARRIES_TODO_FIELD}:** {t}\n" for t in tasks)
    return head + sep + rest[:line_end] + extra + rest[line_end:]


def _unowned(problems: list) -> list:
    return [p for p in problems if ls.CARRIES_TODO_FIELD in p or "to-do" in p]


@pytest.mark.parametrize("row,is_open", [
    ((P0_TASK, "High", "—", "Pending", "—"), True),
    (("security p0: lower-case spelling", "High", "—", "Pending", "—"), True),
    (("SECURITY  P0 with two spaces", "High", "—", "In Progress", "—"), True),
    ((BATCH_TASK, "High", "—", "Pending", BATCH_NOTE), True),
    (("Defer to the Next Overnight Batch in the task", "Low", "—", "Pending", "—"), True),
    (("SECURITY review of the example tool, no severity", "High", "—", "Pending", "—"), False),
    (("SECURITY P0 already closed in Active", "High", "—", "Done", "—"), False),
    (("SECURITY P0 withdrawn in Active", "High", "—", "Withdrawn", "—"), False),
    # Dated closures left in Active are closed too (stage_vocab.is_closed_todo_status; Grok r1 F1).
    (("SECURITY P0 withdrawn with a date", "High", "—", "Withdrawn 2026-01-02 (role dropped)", "—"), False),
    (("SECURITY P0 done with a note", "High", "—", "Done - shipped", "—"), False),
    (("Ruled into the batch, dated done", "Low", "—", "Done 2026-01-03", BATCH_NOTE), False),
    (("Call the example contact", "Med", "—", "Pending", "—"), False),
])
def test_open_security_todos_table(tmp_path, row, is_open):
    _todos(tmp_path, [row])
    entries, problem = ls.read_todos(tmp_path)
    assert problem is None
    assert (ls.open_security_todos(entries) == [row[0]]) is is_open


def test_a_completed_security_p0_is_not_open(tmp_path):
    _todos(tmp_path, [], [(P0_TASK, "High", "2026-12-12", "next overnight batch")])
    entries, problem = ls.read_todos(tmp_path)
    assert problem is None and len(entries) == 1
    assert ls.open_security_todos(entries) == []


def test_the_1212_case_is_refused(tmp_path):
    """RED: Q184/Q185 sat unowned overnight. A brief that carries neither item may not launch."""
    _case_1212(tmp_path)
    p = write_brief(_swarm_dir(tmp_path, "swarm-121326"), filled_template())
    hits = _unowned(ls.brief_check(p, org="proj-org"))
    assert len(hits) == 2, hits
    assert any(P0_TASK in h for h in hits) and any(BATCH_TASK in h for h in hits)
    assert all("carried by no section" in h for h in hits)


def test_a_brief_carrying_the_1212_items_passes(tmp_path):
    _case_1212(tmp_path)
    text = _carrying(filled_template(), P0_TASK, BATCH_TASK)
    p = write_brief(_swarm_dir(tmp_path, "swarm-121326"), text)
    assert ls.brief_check(p, org="proj-org") == []


def test_carrying_one_item_still_refuses_the_other(tmp_path):
    _case_1212(tmp_path)
    p = write_brief(_swarm_dir(tmp_path, "swarm-121326"), _carrying(filled_template(), P0_TASK))
    hits = _unowned(ls.brief_check(p, org="proj-org"))
    assert len(hits) == 1 and BATCH_TASK in hits[0]


def test_a_brief_that_only_cites_the_record_does_not_carry_it(tmp_path):
    """121126 carried only a rule telling sections to avoid the hazard; that is not the fix."""
    _case_1212(tmp_path)
    text = filled_template().replace("## Sections", f"Avoid the hazard of: {P0_TASK}\n\n## Sections", 1)
    p = write_brief(_swarm_dir(tmp_path, "swarm-121326"), text)
    assert any(P0_TASK in h for h in _unowned(ls.brief_check(p, org="proj-org")))


@pytest.mark.parametrize("line", [
    P0_TASK + " (typo)",
    P0_TASK.lower(),
    "SECURITY P0",
    "Call the example contact",   # a real open to-do, but not one this gate covers
])
def test_a_carries_line_naming_no_open_item_is_refused(tmp_path, line):
    _case_1212(tmp_path)
    text = _carrying(filled_template(), P0_TASK, BATCH_TASK, line)
    p = write_brief(_swarm_dir(tmp_path, "swarm-121326"), text)
    hits = [h for h in ls.brief_check(p, org="proj-org") if "names no open" in h]
    assert len(hits) == 1 and line in hits[0] and hits[0].startswith("S1:")


def _launched(root: Path, stem: str, text: str, retro: bool = False, folder_name: str = "") -> None:
    import json
    folder = root / "output" / (folder_name or f"swarm-{stem}")
    (folder / "prompts").mkdir(parents=True, exist_ok=True)
    copy = folder / "prompts" / "brief-20260101T000000-abcdef12.md"
    copy.write_text(text)
    if retro:
        (folder / "RETRO.md").write_text("# retro\n")
    ev = root / "output" / "swarm-events.jsonl"
    with ev.open("a") as fh:
        fh.write(json.dumps({"kind": "launch", "stem": stem, "section": "S1", "session": "x",
                             "prompt_sha": "0", "source": "launch",
                             "brief_path": str(copy.relative_to(root))}) + "\n")


def test_an_open_launched_brief_carrying_the_items_lets_another_brief_launch(tmp_path):
    _case_1212(tmp_path)
    _launched(tmp_path, "121226", _carrying(filled_template(), P0_TASK, BATCH_TASK))
    p = write_brief(_swarm_dir(tmp_path, "swarm-121326"), filled_template())
    assert ls.brief_check(p, org="proj-org") == []


def test_a_retrod_launched_brief_no_longer_carries_the_items(tmp_path):
    """A swarm that closed (RETRO.md) without fixing the item does not own it any more."""
    _case_1212(tmp_path)
    _launched(tmp_path, "121226", _carrying(filled_template(), P0_TASK, BATCH_TASK), retro=True)
    p = write_brief(_swarm_dir(tmp_path, "swarm-121326"), filled_template())
    assert len(_unowned(ls.brief_check(p, org="proj-org"))) == 2


def test_an_unreadable_todo_list_refuses_the_launch(tmp_path):
    f = tmp_path / "data" / "job-todos.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("")   # todo_write.py list refuses an empty file ("File not found or empty")
    p = write_brief(_swarm_dir(tmp_path, "swarm-121326"), filled_template())
    hits = [h for h in ls.brief_check(p, org="proj-org") if "todo_write.py list failed" in h]
    assert len(hits) == 1


def test_a_checkout_without_a_todo_file_has_no_open_items(tmp_path):
    """data/ is gitignored, so a fresh clone of the public repo has no to-do list."""
    (tmp_path / ".git").mkdir()
    assert ls.read_todos(tmp_path) == ([], None)
    p = write_brief(_swarm_dir(tmp_path, "swarm-121326"), filled_template())
    assert _unowned(ls.brief_check(p, org="proj-org", ledger_root=tmp_path)) == []


@pytest.mark.parametrize("make", [
    lambda f: f.write_text(""),                       # empty: todo_write.py list refuses it
    lambda f: f.mkdir(),                              # a folder where the file should be
    lambda f: f.symlink_to(f.parent / "gone.md"),     # a dangling link (Codex r1 F1, 973e1be6)
])
def test_a_todo_list_that_exists_but_cannot_be_read_refuses(tmp_path, make):
    f = tmp_path / "data" / "job-todos.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    make(f)
    entries, problem = ls.read_todos(tmp_path)
    assert entries == [] and "todo_write.py list failed" in problem


# Mutation survivors of 80c34c64 (output/swarm-121326/s9-scratch/mutation-launch_swarm-80c34c64.json).

@pytest.mark.parametrize("blank", ["", "   ", "\t"])
def test_an_empty_carries_line_is_refused(tmp_path, blank):
    """Survivor :802. An empty Carries line names nothing; fail closed, as for a typo."""
    _case_1212(tmp_path)
    text = _carrying(filled_template(), P0_TASK, BATCH_TASK)
    text = text.replace(f"- **{ls.CARRIES_TODO_FIELD}:** {P0_TASK}\n",
                        f"- **{ls.CARRIES_TODO_FIELD}:** {P0_TASK}\n- **{ls.CARRIES_TODO_FIELD}:**{blank}\n", 1)
    p = write_brief(_swarm_dir(tmp_path, "swarm-121326"), text)
    hits = [h for h in ls.brief_check(p, org="proj-org") if "names no open" in h]
    assert len(hits) == 1 and hits[0].startswith("S1:")


@pytest.mark.parametrize("junk", [None, "a string", 7, ["a", "list"]])
def test_open_security_todos_skips_entries_that_are_not_records(junk):
    """Survivors :835-836. A malformed entry is skipped, and the real one after it still counts."""
    real = {"section": "Active", "task": P0_TASK, "status": "Pending", "notes": "—"}
    assert ls.open_security_todos([junk, real]) == [P0_TASK]


def test_a_launch_row_whose_brief_copy_is_missing_carries_nothing(tmp_path):
    """Survivor :860. The missing copy comes first, so dropping the skip would crash or reuse text."""
    import json
    _case_1212(tmp_path)
    ev = tmp_path / "output" / "swarm-events.jsonl"
    ev.parent.mkdir(parents=True, exist_ok=True)
    ev.write_text(json.dumps({"kind": "launch", "stem": "121226", "section": "S1", "session": "x",
                              "prompt_sha": "0", "source": "launch",
                              "brief_path": "output/swarm-121226/prompts/brief-gone.md"}) + "\n")
    _launched(tmp_path, "121126", filled_template())   # a readable copy that carries nothing
    assert ls.launched_carriers(tmp_path) == {}
    p = write_brief(_swarm_dir(tmp_path, "swarm-121326"), filled_template())
    assert len(_unowned(ls.brief_check(p, org="proj-org"))) == 2


def _worktree_of(main: Path) -> Path:
    """A linked worktree of `main`, as `git worktree add` makes it (its .git is a gitdir FILE)."""
    import subprocess
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    subprocess.run(git + ["init", "-q", "-b", "main", str(main)], check=True)
    (main / "README.md").write_text("x\n")
    subprocess.run(git + ["-C", str(main), "add", "README.md"], check=True)
    subprocess.run(git + ["-C", str(main), "commit", "-q", "-m", "init"], check=True)
    wt = main.parent / "wt"
    subprocess.run(git + ["-C", str(main), "worktree", "add", "-q", "-b", "wt", str(wt)], check=True)
    assert (wt / ".git").is_file()
    return wt


def test_a_worktree_launch_reads_the_main_checkouts_todos(tmp_path):
    """Grok r1 F2: data/ is gitignored and lives only on the main checkout, so a launch from a
    linked worktree must read MAIN's to-do list. Without main_checkout the worktree has no list
    and both 2026-12-12 items would read as absent (fail open)."""
    main = tmp_path / "main"
    main.mkdir()
    wt = _worktree_of(main)
    _case_1212(main)
    assert not (wt / "data" / "job-todos.md").exists()
    entries, problem = ls.read_todos(wt)
    assert problem is None
    assert ls.open_security_todos(entries) == [P0_TASK, BATCH_TASK]
    p = write_brief(_swarm_dir(wt, "swarm-121326"), filled_template())
    assert len(_unowned(ls.brief_check(p, org="proj-org", ledger_root=wt))) == 2


def test_a_worktree_launch_sees_the_main_checkouts_retro(tmp_path):
    """Grok r1 F2: RETRO.md is written on the main checkout's output/; a swarm that closed there
    stops carrying the items even when the launch runs from a linked worktree."""
    main = tmp_path / "main"
    main.mkdir()
    wt = _worktree_of(main)
    _case_1212(main)
    _launched(main, "121226", _carrying(filled_template(), P0_TASK, BATCH_TASK), retro=False)
    p = write_brief(_swarm_dir(wt, "swarm-121326"), filled_template())
    assert _unowned(ls.brief_check(p, org="proj-org", ledger_root=wt)) == []
    (main / "output" / "swarm-121226" / "RETRO.md").write_text("# retro\n")
    assert len(_unowned(ls.brief_check(p, org="proj-org", ledger_root=wt))) == 2


@pytest.mark.parametrize("folder_name", [
    "swarm-121226",          # the canonical name retro_path checks without a folder list
    "overnight-121226",      # the template's name, also canonical
    "swarm-121226-night",    # a suffixed folder swarm_retro.swarm_folders keys to stem 121226
    "swarm-1212",            # MMDD: swarm_folders expands it to stem 121226
])
def test_a_retrod_launched_brief_in_any_folder_spelling_stops_carrying(tmp_path, folder_name):
    """Grok r2 F1: a swarm whose RETRO.md sits in a folder spelling swarm_retro.check accepts
    (swarm_folders) no longer owns the items, as for swarm-{stem}/. Without the folder list
    retro_path only probes swarm-{stem}/ and overnight-{stem}/, so a finished swarm kept
    carrying and the next brief launched with the P0 unowned (fail open)."""
    _case_1212(tmp_path)
    _launched(tmp_path, "121226", _carrying(filled_template(), P0_TASK, BATCH_TASK),
              folder_name=folder_name)
    p = write_brief(_swarm_dir(tmp_path, "swarm-121326"), filled_template())
    assert _unowned(ls.brief_check(p, org="proj-org")) == []      # open: it carries both
    (tmp_path / "output" / folder_name / "RETRO.md").write_text("# retro\n")
    assert len(_unowned(ls.brief_check(p, org="proj-org"))) == 2  # closed: it carries nothing


# Codex r3 F1 (4f89136f): a '- **Carries to-do:**' line inside a code fence is an example, not a
# carrier. Each row puts the P0 carry line in one block shape under S1's Owns line; the batch item
# is carried normally. carried=False means the fence hid the line, so the P0 is refused.

def _with_block(text: str, block: str, section: str = "S1") -> str:
    head, sep, rest = text.partition(f"### {section}:")
    owns_at = rest.index("- **Owns:**")
    line_end = rest.index("\n", owns_at) + 1
    return head + sep + rest[:line_end] + block + rest[line_end:]


_CARRY = f"- **{ls.CARRIES_TODO_FIELD}:** {P0_TASK}\n"

FENCE_ROWS = [
    ("backtick fence", f"```\n{_CARRY}```\n", False),
    ("tilde fence", f"~~~\n{_CARRY}~~~\n", False),
    ("longer backtick fence", f"````\n{_CARRY}````\n", False),
    ("fence with an info string", f"```markdown\n{_CARRY}```\n", False),
    ("indented fence", f"   ```\n{_CARRY}   ```\n", False),
    ("fence left open to the end", f"```\n{_CARRY}", False),
    ("tilde inside a backtick fence does not close it", f"```\n~~~\n{_CARRY}~~~\n```\n", False),
    ("shorter run does not close a longer fence", f"````\n```\n{_CARRY}````\n", False),
    # Codex P0 / Grok P1 on c2b5e3de: a fenced heading must not open a section of its own.
    ("fenced section heading", f"```\n### S2: example\n{_CARRY}```\n", False),
    ("fenced L-section heading, tilde", f"~~~\n### L3: example | moves: speed\n{_CARRY}~~~\n", False),
    ("fenced h2 and section heading", f"```\n## Sections\n### S2: example\n{_CARRY}```\n", False),
    ("fenced section heading left open", f"```\n### S2: example\n{_CARRY}", False),
    ("line after a closed fence", f"```\nexample\n```\n{_CARRY}", True),
    ("no fence", _CARRY, True),
]


def _fence_brief(block: str) -> str:
    # The batch line goes right under Owns, BEFORE the block: an open fence hides all after it.
    return _carrying(_with_block(filled_template(), block), BATCH_TASK)


@pytest.mark.parametrize("name,block,carried", FENCE_ROWS, ids=[r[0] for r in FENCE_ROWS])
def test_a_fenced_carries_line_does_not_carry_in_this_brief(tmp_path, name, block, carried):
    _case_1212(tmp_path)
    p = write_brief(_swarm_dir(tmp_path, "swarm-121326"), _fence_brief(block))
    problems = ls.brief_check(p, org="proj-org")
    if carried:
        assert problems == [], problems
    else:
        hits = _unowned(problems)
        assert len(hits) == 1 and P0_TASK in hits[0] and "carried by no section" in hits[0], hits


@pytest.mark.parametrize("name,block,carried", FENCE_ROWS, ids=[r[0] for r in FENCE_ROWS])
def test_a_fenced_carries_line_does_not_carry_in_a_launched_brief(tmp_path, name, block, carried):
    _case_1212(tmp_path)
    _launched(tmp_path, "121226", _fence_brief(block))
    p = write_brief(_swarm_dir(tmp_path, "swarm-121326"), filled_template())
    hits = _unowned(ls.brief_check(p, org="proj-org"))
    assert [h for h in hits if P0_TASK in h] == ([] if carried else [hits[0]]), hits
    assert any(BATCH_TASK in h for h in hits) is False, hits


@pytest.mark.parametrize("name,block,carried", FENCE_ROWS, ids=[r[0] for r in FENCE_ROWS])
def test_carried_todos_skips_fenced_lines(name, block, carried):
    got = ls.carried_todos(_fence_brief(block))
    assert (P0_TASK in got) is carried and got.get(BATCH_TASK) == ["S1"], got


# The section split itself (parse_brief) ignores heading-shaped lines inside a fence, so every
# parse_brief reader sees the same sections (Codex P0 on c2b5e3de, ruled fixed at the source).

@pytest.mark.parametrize("block", [
    "```\n### S2: example\n- **Owns:** `tools/example.py`\n```\n",
    "~~~\n### S2: example\n~~~\n",
    "```\n## Org work\n```\n",                      # a fenced h2 must not end the Sections block
    "```\n## Sections\n### S2: example\n```\n",
])
def test_parse_brief_ignores_fenced_headings_inside_a_section(block):
    b = ls.parse_brief(_with_block(filled_template(), block))
    assert [s.id for s in b.sections] == ["S1"]
    assert b.sections[0].log_file and b.sections[0].done_when   # fields after the block still read
    assert b.headings == ls.parse_brief(filled_template()).headings


def test_a_fenced_sections_example_before_the_real_sections_is_not_the_sections_block(tmp_path):
    """A fenced '## Sections' example higher in the brief must not stand in for the real one."""
    example = f"```\n## Sections\n### S7: example\n{_CARRY}```\n"
    text = _carrying(filled_template(), BATCH_TASK).replace(
        "## Ranked backlog\n", "## Ranked backlog\n" + example, 1)
    assert [s.id for s in ls.parse_brief(text).sections] == ["S1"]
    assert P0_TASK not in ls.carried_todos(text)
    _case_1212(tmp_path)
    hits = _unowned(ls.brief_check(write_brief(_swarm_dir(tmp_path, "swarm-121326"), text), org="proj-org"))
    assert len(hits) == 1 and P0_TASK in hits[0], hits


# ---------------------------------------------------------------- S5 part B (swarm 122226)
# Brief faults that earlier swarms found hours after launch, refused by brief_check. Source items:
# orchestration.md 2026-12-20 (BR-TIER, BR-DEP, BR-GUARD, staging path) and harness.md (agent cap).

def _hits(p: Path, needle: str) -> list:
    return [x for x in ls.brief_check(p, org="proj-org") if needle in x]


# Change 2: every clause of a Requires line.

@pytest.mark.parametrize("requires, bad", [
    ("landed on main; S1's branch READY (pending)", "pending"),
    ("none; pending", "pending"),
    ("none; in-run: pending", "pending"),
    ("landed; landed; pending", "pending"),
    ("landed; the push lands first", "the push lands first"),
])
def test_refuses_unmet_requires_clause_after_semicolon(run_dir, tmp_path, requires, bad):
    _git_repo(tmp_path)
    hits = _hits(_section_brief(run_dir, Requires=requires), "S1: Requires names")
    assert len(hits) == 1 and bad in hits[0], hits


@pytest.mark.parametrize("requires", ["landed; landed", "none; landed", "landed; none.", "none;", "landed ; "])
def test_requires_clauses_that_are_all_on_main_pass(run_dir, tmp_path, requires):
    _git_repo(tmp_path)
    assert ls.brief_check(_section_brief(run_dir, Requires=requires), org="proj-org") == []


# Change 5: rule 5's staging path form, which check_build_log_present accepts.

@pytest.mark.parametrize("field", ["Do", "Owns", "Done when"])
@pytest.mark.parametrize("path", [
    "output/swarm-010126/s5-staging/",                  # the swarm 122026 fault
    "output/swarm-010126/s5-scratch/staging/x.md",
    "output/overnight-010126/staging/",
    "output/overnight-010126/S1-staging-hook/",
    "output/overnight-0101/s1-staging/",
    "output/overnight-010126/deep/s1-staging/",
])
def test_brief_check_refuses_a_staging_path_outside_rule_5s_form(run_dir, field, path):
    hits = _hits(_section_brief(run_dir, **{field.replace(" ", "_"): f"stage under `{path}`, then stop"}),
                 "staging path")
    assert len(hits) == 1 and hits[0].startswith("S1:") and path.rstrip("/") in hits[0], hits


@pytest.mark.parametrize("path", [
    "output/overnight-010126/s1-staging/",
    "output/overnight-010126/S1-staging/tools/x.md",
    "output/overnight-010126b/s1-staging",
    "output/swarm-010126/s1-scratch/",
    "output/acme/staging-notes.md",                     # a file name, not a staging folder
])
def test_a_staging_path_in_rule_5s_form_passes(run_dir, path):
    assert _hits(_section_brief(run_dir, Do=f"stage under {path}."), "staging path") == []


def test_an_input_line_may_cite_an_old_staging_path(run_dir):
    p = _section_brief(run_dir, Input="read output/swarm-122026/s5-staging/INSTALL.md")
    assert _hits(p, "staging path") == []


# Change 8: a reopen is compared with the rules its swarm launched with.

EDITED = ("**Exa: at most $2 per session**", "**Exa: at most $3 per session**")


def _reopen(tmp_path, first: str, now: str) -> Path:
    """Swarm 010126, launched with `first`, reopened with `now`."""
    _launched(tmp_path, "010126", first)
    return write_brief(_swarm_dir(tmp_path, "swarm-010126"), now)


def test_a_reopen_passes_after_a_template_rule_was_edited(tmp_path):
    old = filled_template().replace(*EDITED)   # today's template no longer says this
    assert ls.brief_check(_reopen(tmp_path, old, old), org="proj-org") == []


def test_a_reopen_whose_rule_differs_from_its_first_launch_is_refused(tmp_path):
    hits = _hits(_reopen(tmp_path, filled_template().replace(*EDITED), filled_template()), "rule 9 ")
    assert len(hits) == 1 and "first launched with" in hits[0] and "template" not in hits[0]


def test_a_reopen_with_a_missing_rule_is_still_refused(tmp_path):
    p = _reopen(tmp_path, filled_template(), filled_template().replace("\n16. ", "\nsixteen. "))
    assert _hits(p, "rule 16 is missing")


def test_a_reopen_compares_with_the_first_launch_not_a_later_one(tmp_path):
    first = filled_template().replace(*EDITED)
    p = _reopen(tmp_path, first, first)
    later = tmp_path / "output" / "swarm-010126" / "prompts" / "brief-later.md"
    later.write_text(filled_template())
    ev = tmp_path / "output" / "swarm-events.jsonl"
    ev.write_text(ev.read_text() + ev.read_text().replace("brief-20260101T000000-abcdef12.md", later.name))
    assert ls.brief_check(p, org="proj-org") == []


def _drop_copy(root, ev):
    next((root / "output" / "swarm-010126" / "prompts").glob("brief-*.md")).unlink()


@pytest.mark.parametrize("change", [
    _drop_copy,                                                                      # the copy is gone
    lambda root, ev: ev.write_text(ev.read_text().replace('"010126"', '"010226"')),  # another swarm's row
    lambda root, ev: ev.write_text(ev.read_text().replace('"source": "launch"', '"source": "backfill"')),
    lambda root, ev: ev.write_text(re.sub(r"brief-2026\w+-abcdef12", "frame-plan-x", ev.read_text())),
], ids=["copy gone", "another swarm", "backfill row", "frame plan"])
def test_without_a_readable_first_launch_the_template_is_compared(tmp_path, change):
    old = filled_template().replace(*EDITED)
    p = _reopen(tmp_path, old, old)
    plan = tmp_path / "output" / "swarm-010126" / "prompts" / "frame-plan-x.md"
    plan.write_text(old)
    change(tmp_path, tmp_path / "output" / "swarm-events.jsonl")
    hits = _hits(p, "rule 9 ")
    assert len(hits) == 1 and "template" in hits[0], hits


def test_an_undated_folder_never_reads_another_swarms_launch(tmp_path):
    old = filled_template().replace(*EDITED)
    _launched(tmp_path, "010126", old)
    assert _hits(write_brief(_swarm_dir(tmp_path, "notes"), old), "rule 9 ")


# Changes 3 and 4: guard files in Owns.

def _owning(run_dir, *owns) -> Path:
    """A brief with one section per Owns value."""
    t = filled_template()
    block = t[t.index("### S1:"):t.index("## Org work")]
    blocks = [re.sub(r"^- \*\*Owns:\*\*.*$", lambda _m, o=o: f"- **Owns:** {o}",
                     block.replace("### S1:", f"### S{n}:"), flags=re.M) for n, o in enumerate(owns, 1)]
    return write_brief(run_dir, t.replace(block, "".join(blocks)))


@pytest.mark.parametrize("second", ["`tools/check_b.py`", "tools/check_b.py", "`.claude/settings.json`",
                                    "`tools/check_*.py`", "`tools/shell_tokens.py`",
                                    "`output/overnight-010126/s2-staging/tools/check_b.py`"])
def test_brief_check_refuses_two_guard_lanes(run_dir, second):
    hits = _hits(_owning(run_dir, "`tools/check_a.py`", second), "guard file")
    assert len(hits) == 1 and "S1" in hits[0] and "S2" in hits[0], hits


@pytest.mark.parametrize("owns", [
    ("`tools/check_a.py`; `tools/check_b.py`", "`tools/b.py`"),       # one lane, two guards
    ("`tools/check_a.py`", "`tests/scripts/test_check_b.py`"),        # a guard's test is no guard
])
def test_one_guard_lane_passes(run_dir, owns):
    assert ls.brief_check(_owning(run_dir, *owns), org="proj-org") == []


@pytest.mark.parametrize("other", ["`tools/launch_swarm.py`", "tools/launch_swarm.py",
                                   "`./tools/launch_swarm.py`", "`tools/mutation-allow.json`"])
def test_a_section_mixing_guard_and_other_tools_files_is_refused(run_dir, other):
    hits = _hits(_owning(run_dir, f"`tools/check_a.py`; {other}"), "guard file")
    assert len(hits) == 1 and hits[0].startswith("S1:") and other.strip("`./") in hits[0], hits


def test_tests_staging_and_scratch_beside_a_guard_pass(run_dir):
    owns = ("`tools/check_a.py`; `tests/scripts/test_check_a.py`; `output/overnight-010126/s1-staging/`; "
            "`output/swarm-010126/s1-scratch/`")
    assert ls.brief_check(_owning(run_dir, owns), org="proj-org") == []


# Change 6: the child-agent cap is a number in the Limits table, and the org's tick carries it.

CAP_ROW = re.compile(r"^\| Child agents per section at once \|.*\n", re.M)


@pytest.mark.parametrize("row", ["", "| Child agents per section at once | a few |\n",
                                 "| Child agents per section at once |  |\n",
                                 "| Full suites at once | 2 |\n"])
def test_brief_check_refuses_brief_without_agent_cap(run_dir, row):
    t = filled_template()
    assert CAP_ROW.search(t)
    hits = _hits(write_brief(run_dir, CAP_ROW.sub(row, t)), "Child agents per section at once")
    assert len(hits) == 1, hits


def test_a_cap_row_outside_the_limits_table_does_not_count(run_dir):
    t = filled_template()
    row = CAP_ROW.search(t).group(0)
    t = CAP_ROW.sub("", t).replace("## Org work\n", "## Org work\n\n" + row, 1)
    assert _hits(write_brief(run_dir, t), "Child agents per section at once")


def test_the_org_tick_carries_the_briefs_agent_cap(run_dir, monkeypatch):
    monkeypatch.setattr(ls, "open_window", lambda cmd: None)
    t = CAP_ROW.sub("| child agents per section at once | 7 (org ruling) | prose |\n", filled_template())
    t = t.replace("\n## Limits\n", "\n## Limits for this run, with the tier of each\n", 1)
    p = write_brief(run_dir, t)
    assert ls.main([str(p), "--org", "proj-org", "--dry-run", "--repo", str(run_dir.parents[1])]) == 0
    assert "at most 7 child agents per section at once" in _cron(run_dir)


def test_a_tick_with_no_cap_names_none():
    text = ls.org_cron_prompt("proj-org", "swarm-010126", "output/swarm-010126", "b.md", "2026-01-01 00:00")
    assert "child agents" not in text


# Change 7: a Branch line's base is the Clean base.

def _based(run_dir, clean: str, branch: str) -> Path:
    t = re.sub(r"^Clean base:.*$", f"Clean base: {clean}", filled_template(), flags=re.M)
    t = re.sub(r"^- \*\*Branch:\*\*.*$", f"- **Branch:** {branch}", t, flags=re.M)
    return write_brief(run_dir, t)


@pytest.mark.parametrize("branch", ["x-1, cut from main 1234abc9", "x-1, cut from main `1234abc9`",
                                    "x-1 (main at 1234abc9)", "x-1, main (1234abc9)",
                                    "x-1, cut from main 29690525, then main 1234abc9"])
def test_a_branch_base_that_is_not_the_clean_base_is_refused(run_dir, branch):
    hits = _hits(_based(run_dir, "29690525 is main", branch), "Clean base")
    assert len(hits) == 1 and hits[0].startswith("S1:") and "1234abc9" in hits[0], hits


def test_a_branch_base_is_refused_when_the_clean_base_names_no_commit(run_dir):
    assert _hits(_based(run_dir, "main", "x-1, cut from main 29690525"), "Clean base")


@pytest.mark.parametrize("clean, branch", [
    ("29690525 is main", "x-1, cut from main 29690525"),
    ("29690525 is main", "x-1, cut from main 296905259d0318d5"),    # a longer form of one commit
    ("296905259d0318d5 is main", "x-1, cut from main 29690525"),
    ("29690525 is main; S2 is cut from 1234abc9", "x-1, cut from main 1234abc9"),
    ("29690525 is main", "x-1, cut from main"),                     # no sha means the Clean base
    ("29690525 is main", "x-1; the old tip was 1234abc9"),          # a sha not said to be main
    ("29690525 is main", "none"),
])
def test_a_branch_base_the_clean_base_names_passes(run_dir, clean, branch):
    assert _hits(_based(run_dir, clean, branch), "Clean base") == []


# Change 1: each run rule names its tier, and a tool its tag names exists.

def _run_rules(run_dir, rules: str, heading: str = "Swarm rules for this run") -> Path:
    root = run_dir.parents[1]
    (root / "tools").mkdir(exist_ok=True)
    (root / "tools" / "real_tool.py").write_text("")
    t = filled_template().replace("## Ranked backlog\n", f"## {heading}\n\n{rules}\n\n## Ranked backlog\n", 1)
    return write_brief(run_dir, t)


@pytest.mark.parametrize("rule", [
    "- **Rule A:** do the thing.",
    "- **Rule A:** do the thing (soon).",
    "- **Rule A (gate: real_tool.py):** the tag is not at the end.",
    "- **Rule A:** do the thing. (gated by hand)",
    "- Rule A without bold.",
    "* **Rule A:** another bullet mark.",
    "1. **Rule A:** a numbered rule.",
])
def test_brief_check_refuses_rule_without_tier_tag(run_dir, rule):
    good = "- **Rule B:** fine. (prose)"
    hits = _hits(_run_rules(run_dir, f"{good}\n{rule}\n{good}"), "tier tag")
    assert len(hits) == 1 and "Rule A" in hits[0], hits


@pytest.mark.parametrize("tag, missing", [
    ("(gate: gone_tool.py, swarm 3)", "gone_tool.py"),
    ("(gate: tools/gone_tool.py)", "tools/gone_tool.py"),
    ("(prose; gate: real_tool.py, gone_tool.py)", "gone_tool.py"),
    ("(record: gone.sh)", "gone.sh"),
])
def test_brief_check_refuses_a_tier_tag_naming_a_missing_tool(run_dir, tag, missing):
    hits = _hits(_run_rules(run_dir, f"- **Rule A:** x. {tag}"), "tier tag")
    assert len(hits) == 1 and f"names {missing}, which" in hits[0], hits


@pytest.mark.parametrize("rules", [
    "- **A:** x. (gate: real_tool.py ordering refusal, swarm 2 S6)",
    "- **A:** x. (gate: tools/real_tool.py)",
    "- **A:** x. (schema)", "- **A:** x. (record: the ledger (one row per run))", "- **A:** x. (import)",
    "- **A:** x (prose).",
    "- **A:** a rule\n  on two lines. (prose; gate: none)",
    "- **A:** x. (prose)\n\nA closing paragraph is not a rule.",
    "No rules beyond the template's.",
])
def test_run_rules_with_a_tier_tag_pass(run_dir, rules):
    assert ls.brief_check(_run_rules(run_dir, rules), org="proj-org") == []


def test_the_template_without_run_rules_passes_and_other_headings_are_not_read(run_dir):
    assert _hits(_run_rules(run_dir, "- **A:** x.", heading="Notes"), "tier tag") == []


# Carried: 3396.F1.

def test_a_target_disposed_as_any_kind_but_fixed_is_not_counted_as_fixed(tmp_path, monkeypatch):
    import learning_ledger as ll
    import swarm_lessons_write as sw
    kinds = dict(enumerate(ll.DISPOSITION_KINDS, 1))
    monkeypatch.setattr(sw, "dispositions", lambda rows: {n: {"kind": k} for n, k in kinds.items()})
    refs = {n: f"lessons-1202/lessons.jsonl:{n}" for n in kinds}
    assert ls.fixed_lessons(tmp_path, refs.values()) == {refs[n] for n, k in kinds.items() if k == "fixed"}


# ---------------------------------------------------------------- the log archive (2026-12-26)

@pytest.fixture
def old_log(run_dir, monkeypatch):
    """An orchestration log with one entry 4 days old and one 3 days old."""
    monkeypatch.setenv("JOBSEARCH_LOCK_DIR", str(run_dir.parents[1] / "locks"))
    monkeypatch.setattr(ls, "pause", lambda s: None)
    log = run_dir.parents[1] / "data" / "workstreams" / "orchestration.md"
    log.write_text("# Log\n\n" + "".join(
        f"## {datetime.now() - timedelta(days=n):%Y-%m-%d} 10:00 by `date` | S1: {what}\n- x\n\n"
        for n, what in ((4, "old"), (3, "kept"))))
    return log


def _launch(run_dir, *extra):
    p = write_brief(run_dir, filled_template())
    return ls.main([str(p), "--org", "proj-org", "--repo", str(run_dir.parents[1]), *extra])


def test_a_real_launch_archives_the_log_before_the_first_window(run_dir, old_log, monkeypatch, capsys):
    seen = []
    monkeypatch.setattr(ls, "open_window", lambda cmd: seen.append("S1: old" in old_log.read_text()))
    assert _launch(run_dir) == 0
    assert seen and not any(seen)
    assert "S1: kept" in old_log.read_text()
    [arc] = (old_log.parent / "archive").iterdir()
    assert "S1: old" in arc.read_text() and "S1: kept" not in arc.read_text()
    assert "archived 1 log entries" in capsys.readouterr().out


@pytest.mark.parametrize("extra, rc", [(["--dry-run"], 0), (["S9"], 2)])
def test_a_dry_run_or_a_refused_launch_leaves_the_log_alone(run_dir, old_log, monkeypatch, extra, rc):
    monkeypatch.setattr(ls, "open_window", lambda cmd: None)
    before = old_log.read_bytes()
    assert _launch(run_dir, *extra) == rc
    assert old_log.read_bytes() == before and not (old_log.parent / "archive").exists()


def test_a_failed_archive_is_printed_and_every_window_still_opens(run_dir, old_log, monkeypatch, capsys):
    opened = []
    monkeypatch.setattr(ls, "open_window", lambda cmd: opened.append(cmd))
    before = old_log.read_bytes()
    (old_log.parent / "archive").write_text("a file where the folder belongs\n")
    assert _launch(run_dir) == 0
    assert len(opened) == 1 and old_log.read_bytes() == before
    assert "were not archived" in capsys.readouterr().err


@pytest.mark.parametrize("field, attr", [("Workarounds", "workarounds"), ("Owns", "owns"),
                                         ("Log file", "log_file"), ("Done when", "done_when")])
@pytest.mark.parametrize("fence", ["```", "~~~~"])
def test_a_fenced_example_before_the_field_is_not_the_field(field, attr, fence):
    """Grok 3745.F1 (next item ed0ca28a5885): the example's value was read as the section's."""
    t = filled_template()
    real = getattr(ls.parse_brief(t).sections[0], attr)
    example = f"{fence}\n- **{field}:** `data/workstreams/example.md`\n{fence}\n"
    t, n = re.subn(rf"^- \*\*{field}:\*\*", lambda m: example + m.group(0), t, flags=re.M)
    assert n >= 1
    assert getattr(ls.parse_brief(t).sections[0], attr) == real != "data/workstreams/example.md"


def test_a_field_that_stands_only_in_a_fenced_example_is_missing():
    assert ls._field("```\n- **Owns:** `a.md`\n```\n", "Owns") is None
