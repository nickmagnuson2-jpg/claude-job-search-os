"""tools/brief_write.py: the writer for overnight-swarm briefs.

Origin: 2026-11-28, org 9f hand-edited a backlog row with escaped pipes and brief_check
refused the brief (output/lessons-1128/ORG-9f-89de00.md item 3); no writer existed. The
writer runs brief_check (imported from launch_swarm) on every candidate and refuses any
problem the file did not already have, refuses any pipe in a row cell, and refuses an edit
that voids review rows unless --void-reviews is passed (org 67 ruling, 2026-11-28).
"""
from __future__ import annotations

import hashlib
import importlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "tools"
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import launch_swarm as ls  # noqa: E402
from test_launch_swarm import OUTSIDE_LINE, filled_template, review  # noqa: E402  (one fixture, imported)


@pytest.fixture
def bw(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBSEARCH_LOCK_DIR", str(tmp_path / "locks"))
    monkeypatch.setattr(ls, "LEDGER_ROOT", tmp_path)  # never the real ledger
    mod = importlib.import_module("brief_write")
    return mod


@pytest.fixture
def brief(tmp_path):
    d = tmp_path / "output" / "overnight-010126"
    d.mkdir(parents=True)
    (d / "NEEDS-OWNER.md").write_text("# Needs owner\n")   # the template's label (S11)
    ws = tmp_path / "data" / "workstreams"
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "filled.md").write_text("# filled\n")   # the filled template's Governing workstream (brief_check, S1)
    # brief_check resolves data/workstreams/ against the checkout holding the brief (launch_swarm.repo_root_of:
    # the nearest ancestor with a .git entry), and brief_write passes it an empty temp ledger root, so
    # without this marker the fixture's workstream is looked up in that temp dir and never found.
    (tmp_path / ".git").mkdir()
    p = d / "brief.md"
    p.write_text(filled_template())
    return p


def call(bw, capsys, *argv):
    code = bw.main([str(a) for a in argv])
    return code, json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def structural(path: Path, tmp_path: Path) -> list:
    """brief_check's problems other than the review lines (an empty ledger root)."""
    empty = tmp_path / "empty-ledger"
    empty.mkdir(exist_ok=True)
    org = ls.parse_brief(path.read_text()).org or ""
    return ls.brief_check(path, org, ledger_root=empty)


ROW = ["--rank", "2", "--item", "a second item", "--moves", "speed",
       "--evidence", "measured: 3 of 9 runs", "--section", "S1"]


# ---- the fixture is a clean brief, so every new problem below is the edit's own -------------

def test_the_fixture_has_only_review_problems(brief, tmp_path):
    assert [p for p in structural(brief, tmp_path) if "review" not in p] == []


# ---- rows -----------------------------------------------------------------------------------

def test_add_row_appends_a_row_brief_check_reads(bw, brief, capsys, tmp_path):
    code, out = call(bw, capsys, "add-row", brief, *ROW)
    assert code == 0 and out["status"] == "ok", out
    text = brief.read_text()
    assert "| 2 | a second item | speed | measured: 3 of 9 runs | S1 |" in text
    backlog = ls._h2_block(text, "Ranked backlog")
    assert backlog.index("| 1 |") < backlog.index("| 2 |")
    assert [p for p in structural(brief, tmp_path) if "review" not in p] == []


@pytest.mark.parametrize("cell", [r"a \| b", "a | b", "a|b"])
def test_the_org_9f_escaped_pipe_row_is_refused_and_the_file_is_untouched(bw, brief, capsys, cell):
    before = sha(brief)
    code, out = call(bw, capsys, "add-row", brief, "--rank", "2", "--item", cell, "--moves", "speed",
                     "--evidence", "e", "--section", "S1")
    assert code == 1 and out["code"] == "pipe_in_cell"
    assert "escaped" in out["message"]  # the reason: brief_check splits on every pipe
    assert sha(brief) == before


def test_a_newline_in_a_cell_is_refused(bw, brief, capsys):
    before = sha(brief)
    code, out = call(bw, capsys, "add-row", brief, "--rank", "2", "--item", "a\nb", "--moves", "speed",
                     "--evidence", "e", "--section", "S1")
    assert code == 1 and out["code"] == "bad_value"
    assert sha(brief) == before


def test_add_row_refuses_a_rank_already_in_the_table(bw, brief, capsys):
    before = sha(brief)
    code, out = call(bw, capsys, "add-row", brief, "--rank", "1", "--item", "x", "--moves", "speed",
                     "--evidence", "e", "--section", "S1")
    assert code == 1 and out["code"] == "duplicate"
    assert sha(brief) == before


def test_replace_row_rewrites_only_that_row(bw, brief, capsys):
    call(bw, capsys, "add-row", brief, *ROW)
    text = brief.read_text()
    code, out = call(bw, capsys, "replace-row", brief, "--rank", "1", "--item", "new item",
                     "--moves", "conversations", "--evidence", "e2", "--section", "S1")
    assert code == 0, out
    new = brief.read_text()
    assert "| 1 | new item | conversations | e2 | S1 |" in new
    assert "| 2 | a second item |" in new
    assert len(new.splitlines()) == len(text.splitlines())


def test_replace_row_refuses_a_rank_not_in_the_table(bw, brief, capsys):
    before = sha(brief)
    code, out = call(bw, capsys, "replace-row", brief, "--rank", "9", "--item", "x", "--moves", "speed",
                     "--evidence", "e", "--section", "S1")
    assert code == 1 and out["code"] == "no_match"
    assert sha(brief) == before


# ---- new-problem diff -----------------------------------------------------------------------

def test_a_new_structural_problem_is_refused_and_named(bw, brief, capsys):
    before = sha(brief)
    code, out = call(bw, capsys, "add-row", brief, "--rank", "2", "--item", "x", "--moves", "speed",
                     "--evidence", "e", "--section", "S99")
    assert code == 1 and out["code"] == "new_problems"
    assert any("S99" in p for p in out["new_problems"])
    assert sha(brief) == before


def test_an_old_problem_does_not_block_an_unrelated_edit(bw, brief, capsys):
    """New-problem diff, not zero-problem: an old brief stays editable."""
    brief.write_text(brief.read_text().replace("| 1 |", "| one |", 1))  # an existing problem
    code, out = call(bw, capsys, "add-row", brief, *ROW)
    assert code == 0, out
    assert any("rank 'one'" in p for p in out["old_problems"])


def test_problem_strings_name_the_brief_not_the_temp_candidate(bw, brief, capsys):
    code, out = call(bw, capsys, "add-row", brief, "--rank", "2", "--item", "x", "--moves", "speed",
                     "--evidence", "e", "--section", "S99")
    assert ".brief_write-" not in json.dumps(out)
    assert not list(brief.parent.glob(".brief_write-*"))  # the candidate is cleaned up


# ---- review voiding (org 67 ruling) ---------------------------------------------------------

def test_an_edit_that_voids_reviews_is_refused_without_the_flag(bw, brief, capsys, tmp_path):
    review(tmp_path, brief.read_text())
    assert [p for p in ls.brief_check(brief, "proj-org") if "review" in p] == []
    before = sha(brief)
    code, out = call(bw, capsys, "add-row", brief, *ROW)
    assert code == 1 and out["code"] == "voids_reviews"
    assert sorted(out["voided_reviews"]) == ["openai", "xai"]
    assert sha(brief) == before


def test_with_the_flag_the_edit_writes_and_names_the_voided_families(bw, brief, capsys, tmp_path):
    review(tmp_path, brief.read_text())
    code, out = call(bw, capsys, "add-row", brief, *ROW, "--void-reviews")
    assert code == 0, out
    assert sorted(out["voided_reviews"]) == ["openai", "xai"]
    assert "| 2 | a second item |" in brief.read_text()


def test_an_unreviewed_brief_needs_no_flag_and_voids_nothing(bw, brief, capsys):
    code, out = call(bw, capsys, "add-row", brief, *ROW)
    assert code == 0 and out["voided_reviews"] == []


def test_old_problems_carry_no_review_lines(bw, brief, capsys):
    brief.write_text(brief.read_text().replace("| 1 |", "| one |", 1))
    code, out = call(bw, capsys, "add-row", brief, *ROW)
    assert code == 0 and out["old_problems"] and all("review" not in p for p in out["old_problems"])


def test_a_review_problem_is_never_a_new_problem(bw, brief, capsys, tmp_path):
    """With the flag, the reviews' disappearance is reported, never counted as new_problems."""
    review(tmp_path, brief.read_text())
    code, out = call(bw, capsys, "add-row", brief, *ROW, "--void-reviews")
    assert code == 0 and out.get("new_problems", []) == []


# ---- header fields --------------------------------------------------------------------------

def test_set_field_replaces_the_value_and_keeps_the_trailing_text(bw, brief, capsys):
    code, out = call(bw, capsys, "set-field", brief, "Standby org", "proj-standby-2")
    assert code == 0, out
    line = next(ln for ln in brief.read_text().splitlines() if ln.startswith("Standby org:"))
    assert line.startswith("Standby org: **proj-standby-2** (takes over")
    assert ls.parse_brief(brief.read_text()).standby == "proj-standby-2"


def test_set_field_sets_the_path_brief_check_parses(bw, brief, capsys):
    call(bw, capsys, "set-field", brief, "Needs owner", "output/overnight-010126/NEEDS-OWNER-2.md")
    assert ls.parse_brief(brief.read_text()).needs_owner == "output/overnight-010126/NEEDS-OWNER-2.md"


def outgoing_org_wrote_a_lesson(root: Path, org: str = "proj-org") -> None:
    """A launch row for the fixture's swarm and one lesson row by its org after it, so a new
    Organizer passes open_successor.handover_problems (swarm 122026 S4); the refusals are
    tested in test_brief_write_handover.py."""
    ev = root / "output" / "swarm-events.jsonl"
    ev.write_text(json.dumps({"kind": "launch", "at": "2026-01-01T00:00:00+00:00", "stem": "010126",
                              "section": "S1", "session": "x", "prompt_sha": "0" * 64,
                              "source": "launch"}) + "\n")
    f = root / "output" / "lessons-0101" / "lessons.jsonl"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"at": "2026-01-01T01:00:00+00:00", "swarm": "0101", "session": org,
                             "kind": "validated", "lesson": "a lesson row before the handover"}) + "\n")


def test_set_field_organizer_is_checked_against_its_own_value(bw, brief, capsys, tmp_path):
    outgoing_org_wrote_a_lesson(tmp_path)
    code, out = call(bw, capsys, "set-field", brief, "Organizer", "proj-org-2")
    assert code == 0, out
    assert ls.parse_brief(brief.read_text()).org == "proj-org-2"


@pytest.mark.parametrize("field,value,code_", [
    ("Organizer", "a**b", "bad_value"), ("Needs Nick", "a`b", "bad_value"),
    ("Organizer", "a\nb", "bad_value"), ("Organizer", "", "bad_value"),
    ("Hard limits", "x", "bad_field")])
def test_set_field_refusals(bw, brief, capsys, field, value, code_):
    before = sha(brief)
    code, out = call(bw, capsys, "set-field", brief, field, value)
    assert code == 1 and out["code"] == code_
    assert sha(brief) == before


def test_set_field_refuses_a_missing_line(bw, brief, capsys):
    brief.write_text("\n".join(ln for ln in brief.read_text().splitlines()
                               if not ln.startswith("Org address:")) + "\n")
    before = sha(brief)
    code, out = call(bw, capsys, "set-field", brief, "Org address", "x")
    assert code == 1 and out["code"] == "no_match"
    assert sha(brief) == before


def test_set_field_refuses_a_duplicated_line(bw, brief, capsys):
    brief.write_text(brief.read_text().replace("Organizer: **proj-org**",
                                               "Organizer: **proj-org**\nOrganizer: **proj-org**", 1))
    before = sha(brief)
    code, out = call(bw, capsys, "set-field", brief, "Organizer", "x")
    assert code == 1 and out["code"] == "duplicate"
    assert sha(brief) == before


def test_set_field_org_address_replaces_the_line_remainder(bw, brief, capsys):
    brief.write_text(brief.read_text().replace("Organizer: **proj-org**",
                                               "Organizer: **proj-org**\n\nOrg address: old [aa]", 1))
    code, out = call(bw, capsys, "set-field", brief, "Org address", "proj-org [bb]")
    assert code == 0, out
    assert "Org address: proj-org [bb]\n" in brief.read_text()
    assert "old [aa]" not in brief.read_text()


# ---- sections -------------------------------------------------------------------------------

SEC = ["--id", "S2", "--title", "A second section", "--moves", "speed",
       "--field", "Do", "build it",
       "--field", "Owns", "`tools/x.py`",
       "--field", "Log file", "`data/workstreams/orchestration.md`",
       "--field", "Done when", "tests pass",
       "--field", "Outside check", OUTSIDE_LINE.split(":** ", 1)[1],
       # The Outcome-first and design-checklist fields brief_check requires since S1/S5
       # (brief-fields-1128, landed with this file on 2026-11-29); values as test_launch_swarm fills them.
       "--field", "Outcome", "filled",
       "--field", "Baseline", "`filled` = filled (run 2026-01-01 00:00 on filled)",
       "--field", "Target", "filled",
       "--field", "Needs owner", "none",
       "--field", "Governing workstream", "`data/workstreams/filled.md`",
       "--field", "Requires", "none",
       "--field", "Requirements", "Q104",   # C1 ready-by-morning: each item cites a source
       "--field", "Input", "filled",
       "--field", "Scratch isolation", "filled",
       "--field", "One definition", "filled",
       "--field", "Writer", "filled",
       "--field", "Writer guard", "filled",
       "--field", "Reader", "filled",
       "--field", "Breaking it", "filled",
       "--field", "Audience", "factory",
       "--field", "Shared files", "filled",
       "--field", "Workarounds", "none"]


def test_add_section_renders_fields_brief_check_parses(bw, brief, capsys, tmp_path):
    code, out = call(bw, capsys, "add-section", brief, *SEC)
    assert code == 0, out
    b = ls.parse_brief(brief.read_text())
    s = next(s for s in b.sections if s.id == "S2")
    assert (s.title, s.moves, s.owns, s.log_file, s.done_when) == (
        "A second section", "speed", "`tools/x.py`", "data/workstreams/orchestration.md", "tests pass")
    assert [x.id for x in b.sections][-1] == "S2"
    assert "## Org work" in brief.read_text().split("### S2:")[1]  # stays inside ## Sections
    assert [p for p in structural(brief, tmp_path) if "review" not in p] == []


def test_add_section_refuses_an_existing_id(bw, brief, capsys):
    before = sha(brief)
    code, out = call(bw, capsys, "add-section", brief, *(["--id", "S1"] + SEC[2:]))
    assert code == 1 and out["code"] == "duplicate"
    assert sha(brief) == before


def test_add_section_missing_a_required_field_is_a_new_problem(bw, brief, capsys):
    before = sha(brief)
    code, out = call(bw, capsys, "add-section", brief, *SEC[:-3])  # no Workarounds
    assert code == 1 and out["code"] == "new_problems"
    assert any("S2: no '- **Workarounds:**'" in p for p in out["new_problems"])
    assert sha(brief) == before


def test_add_section_owning_another_sections_path_is_refused(bw, brief, capsys):
    assert call(bw, capsys, "add-section", brief, *SEC)[0] == 0
    before = sha(brief)
    argv = list(SEC)
    argv[1] = "S3"
    code, out = call(bw, capsys, "add-section", brief, *argv)
    assert code == 1 and out["code"] == "new_problems"
    assert any("`tools/x.py`" in p or "tools/x.py is owned" in p for p in out["new_problems"])
    assert sha(brief) == before


def test_replace_section_swaps_only_that_section(bw, brief, capsys):
    call(bw, capsys, "add-section", brief, *SEC)
    s1_before = ls.parse_brief(brief.read_text()).sections[0].body
    argv = list(SEC)
    argv[argv.index("build it")] = "build it better"
    code, out = call(bw, capsys, "replace-section", brief, *argv)
    assert code == 0, out
    b = ls.parse_brief(brief.read_text())
    assert [s.id for s in b.sections].count("S2") == 1
    assert "build it better" in b.sections[-1].body
    assert b.sections[0].body == s1_before
    assert "## Org work" in brief.read_text()


def test_replace_section_refuses_an_unknown_id(bw, brief, capsys):
    before = sha(brief)
    code, out = call(bw, capsys, "replace-section", brief, *(["--id", "S7"] + SEC[2:]))
    assert code == 1 and out["code"] == "no_match"
    assert sha(brief) == before


@pytest.mark.parametrize("argv,code_", [
    (["--id", "X2"], "bad_value"),
    (["--id", "S2", "--title", "a | b"], "pipe_in_cell"),
    (["--id", "S2", "--title", "a\nb"], "bad_value"),
])
def test_section_heading_refusals(bw, brief, capsys, argv, code_):
    full = list(SEC)
    full[1] = argv[1]
    if len(argv) > 2:
        full[3] = argv[3]
    before = sha(brief)
    code, out = call(bw, capsys, "add-section", brief, *full)
    assert code == 1 and out["code"] == code_
    assert sha(brief) == before


@pytest.mark.parametrize("name,value", [("Do:", "x"), ("D*o", "x"), ("Do", "a\nb"), ("", "x")])
def test_bad_field_names_and_values_are_refused(bw, brief, capsys, name, value):
    full = list(SEC)
    full[full.index("Do")] = name
    full[full.index("build it")] = value
    before = sha(brief)
    code, out = call(bw, capsys, "add-section", brief, *full)
    assert code == 1 and out["code"] == "bad_value"
    assert sha(brief) == before


# ---- target, lock, CLI ----------------------------------------------------------------------

def test_a_missing_brief_is_not_created(bw, tmp_path, capsys):
    p = tmp_path / "nope.md"
    code, out = call(bw, capsys, "add-row", p, *ROW)
    assert code == 1 and out["code"] == "not_found"
    assert not p.exists()


def test_a_held_lock_times_out_and_writes_nothing(bw, brief, capsys, monkeypatch):
    monkeypatch.setattr(bw, "LOCK_TIMEOUT_S", 0.2)
    holder = subprocess.Popen(
        [sys.executable, "-c",
         "import sys,time; sys.path.insert(0, %r)\n"
         "from inbox_lock import file_lock\n"
         "with file_lock(%r, timeout=0):\n"
         "    print('held', flush=True); time.sleep(30)\n" % (str(TOOLS), str(brief.resolve()))],
        stdout=subprocess.PIPE, text=True, env={**os.environ})
    try:
        assert holder.stdout.readline().strip() == "held"
        before = sha(brief)
        code, out = call(bw, capsys, "add-row", brief, *ROW)
    finally:
        holder.kill()
        holder.wait()
    assert code == 1 and out["code"] == "lock_timeout"
    assert sha(brief) == before


def test_the_writer_imports_brief_check_never_copies_it(bw):
    assert bw.brief_check is ls.brief_check
    assert "def brief_check" not in (TOOLS / "brief_write.py").read_text()


def test_the_cli_runs_as_a_script(brief, tmp_path):
    env = {**os.environ, "JOBSEARCH_LOCK_DIR": str(tmp_path / "locks"), "PYTHONIOENCODING": "utf-8"}
    env.pop("PYTHONPATH", None)
    r = subprocess.run([sys.executable, str(TOOLS / "brief_write.py"), "add-row", str(brief), *ROW],
                       capture_output=True, text=True, env=env, cwd=str(ROOT))
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert r.returncode == 0 and out["status"] == "ok", r.stderr


def test_the_package_import_works(tmp_path):
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    r = subprocess.run([sys.executable, "-c", "import tools.brief_write"], cwd=str(ROOT),
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr


# ---- branches a mutation run would otherwise leave unexercised ------------------------------

def _refused(bw, capsys, brief, *argv):
    before = sha(brief)
    code, out = call(bw, capsys, *argv)
    assert code == 1 and sha(brief) == before
    return out


def test_no_backlog_heading_is_named(bw, brief, capsys):
    brief.write_text(brief.read_text().replace("## Ranked backlog", "## Ranked list", 1))
    out = _refused(bw, capsys, brief, "add-row", brief, *ROW)
    assert out["code"] == "no_match" and "## Ranked backlog" in out["message"]


def test_a_doubled_sections_heading_is_refused(bw, brief, capsys):
    brief.write_text(brief.read_text() + "\n## Sections\n")
    out = _refused(bw, capsys, brief, "add-section", brief, *SEC)
    assert out["code"] == "duplicate" and "more than one '## Sections'" in out["message"]


def test_a_heading_inside_a_comment_is_not_found(bw, brief, capsys):
    brief.write_text(brief.read_text() + "\n<!--\n## Sections\n-->\n")
    code, out = call(bw, capsys, "add-section", brief, *SEC)
    assert code == 0, out
    assert brief.read_text().index("### S2:") < brief.read_text().index("## Org work")


def test_a_backlog_without_a_table_is_named(bw, brief, capsys):
    text = brief.read_text()
    s = text.index("## Ranked backlog")
    e = text.index("## ", s + 3)
    brief.write_text(text[:s] + "## Ranked backlog\n\nnone yet\n\n" + text[e:])
    out = _refused(bw, capsys, brief, "add-row", brief, *ROW)
    assert out["code"] == "no_match" and "no table" in out["message"]


def test_replace_row_with_two_rows_of_that_rank_is_refused(bw, brief, capsys):
    brief.write_text(brief.read_text().replace(
        "| 1 |", "| 1 | dup | speed | e | S1 |\n| 1 |", 1))
    out = _refused(bw, capsys, brief, "replace-row", brief, "--rank", "1", "--item", "x",
                   "--moves", "speed", "--evidence", "e", "--section", "S1")
    assert out["code"] == "duplicate" and "more than one" in out["message"]


def test_replace_section_with_two_sections_of_that_id_is_refused(bw, brief, capsys):
    call(bw, capsys, "add-section", brief, *SEC)
    text = brief.read_text()
    brief.write_text(text.replace("## Org work", "### S2: again | moves: speed\n\n## Org work", 1))
    out = _refused(bw, capsys, brief, "replace-section", brief, *SEC)
    assert out["code"] == "duplicate" and "more than one" in out["message"]


def test_a_non_numeric_rank_is_refused(bw, brief, capsys):
    out = _refused(bw, capsys, brief, "add-row", brief, "--rank", "2a", "--item", "x", "--moves",
                   "speed", "--evidence", "e", "--section", "S1")
    assert out["code"] == "bad_value" and "not a number" in out["message"]


def test_a_carriage_return_is_refused(bw, brief, capsys):
    out = _refused(bw, capsys, brief, "set-field", brief, "Organizer", "a\rb")
    assert out["code"] == "bad_value"


def test_values_are_stripped(bw, brief, capsys, tmp_path):
    outgoing_org_wrote_a_lesson(tmp_path)
    code, out = call(bw, capsys, "add-row", brief, "--rank", " 2 ", "--item", "  padded  ",
                     "--moves", " speed ", "--evidence", " e ", "--section", " S1 ")
    assert code == 0, out
    assert "\n| 2 | padded | speed | e | S1 |\n" in brief.read_text()
    code, out = call(bw, capsys, "set-field", brief, "Organizer", "  proj-org-3  ")
    assert "Organizer: **proj-org-3**" in brief.read_text()


def test_a_field_name_is_stripped(bw, brief, capsys):
    full = list(SEC)
    full[full.index("Do")] = "  Do  "
    assert call(bw, capsys, "add-section", brief, *full)[0] == 0
    assert "\n- **Do:** build it\n" in brief.read_text()


def test_a_no_op_edit_reports_unchanged_and_keeps_mtime(bw, brief, capsys):
    call(bw, capsys, "add-row", brief, *ROW)
    st = brief.stat().st_mtime_ns
    code, out = call(bw, capsys, "replace-row", brief, *ROW)
    assert code == 0 and out["changed"] is False
    assert out["old_problems"] == [] and out["voided_reviews"] == []
    assert brief.stat().st_mtime_ns == st


def test_a_concurrent_modification_is_named(bw, brief, capsys, monkeypatch):
    def always(*a, **k):
        raise bw.ConcurrentModification("moved")
    monkeypatch.setattr(bw, "atomic_update", always)
    out = _refused(bw, capsys, brief, "add-row", brief, *ROW)
    assert out["code"] == "concurrent_modification"


def test_the_lock_timeout_is_passed_to_atomic_update(bw, brief, capsys, monkeypatch):
    seen = {}
    real = bw.atomic_update

    def spy(path, transform, timeout, **k):
        seen["timeout"] = timeout
        return real(path, transform, timeout=timeout, **k)
    monkeypatch.setattr(bw, "atomic_update", spy)
    call(bw, capsys, "add-row", brief, *ROW)
    assert seen["timeout"] == bw.LOCK_TIMEOUT_S == 10.0


def test_output_keeps_non_ascii_text(bw, brief, capsys):
    code = bw.main(["add-row", str(brief), "--rank", "2", "--item", "café", "--moves", "speed",
                    "--evidence", "e", "--section", "S1"])
    raw = capsys.readouterr().out
    assert code == 0 and "\\u" not in raw
    code = bw.main(["add-row", str(brief), "--rank", "3", "--item", "x|é", "--moves", "speed",
                    "--evidence", "e", "--section", "S1"])
    assert "x|é" in capsys.readouterr().out


def test_the_command_is_in_the_json(bw, brief, capsys):
    assert call(bw, capsys, "add-row", brief, *ROW)[1]["command"] == "add-row"


def test_the_candidate_file_is_removed_after_a_refusal_and_a_write(bw, brief, capsys):
    call(bw, capsys, "add-row", brief, "--rank", "2", "--item", "x", "--moves", "speed",
         "--evidence", "e", "--section", "S99")
    call(bw, capsys, "add-row", brief, *ROW)
    assert sorted(p.name for p in brief.parent.iterdir()) == ["NEEDS-OWNER.md", "brief.md"]


def test_a_missing_needs_file_names_the_real_run_dir(bw, brief, capsys):
    """The candidate is checked beside the brief, so the NEEDS-OWNER.md check sees the real dir."""
    (brief.parent / "NEEDS-OWNER.md").unlink()
    code, out = call(bw, capsys, "add-row", brief, *ROW)
    assert code == 0, out
    assert any("NEEDS-OWNER.md does not exist" in p and str(brief.parent) in p for p in out["old_problems"])


def test_voided_families_are_only_the_ones_that_covered_the_old_text(bw, brief, capsys, tmp_path):
    from test_launch_swarm import add_row
    add_row(tmp_path, brief.read_text(), "codex", "openai")  # codex only
    out = _refused(bw, capsys, brief, "add-row", brief, *ROW)
    assert out["code"] == "voids_reviews" and out["voided_reviews"] == ["openai"]


# ---- review round 1 (Grok + Fable on 2b5c2756) ----------------------------------------------

def test_a_corrupt_ledger_line_fails_closed(bw, brief, capsys, tmp_path):
    """Grok/Fable r1 F1: review_check returns only the corruption line, so voids were invisible."""
    review(tmp_path, brief.read_text())
    with (tmp_path / "tools" / ".cross-model-ledger.jsonl").open("a") as fh:
        fh.write("{not json\n")
    out = _refused(bw, capsys, brief, "add-row", brief, *ROW)
    assert out["code"] == "review_coverage_unknown" and "unreadable" in out["message"]
    code, out = call(bw, capsys, "add-row", brief, *ROW, "--void-reviews")
    assert code == 0 and out["review_coverage_unknown"]


def test_a_reworded_review_message_fails_closed(bw, brief, capsys, monkeypatch):
    """Fable r1 F5: the families are read from review_check's wording; drift must refuse."""
    monkeypatch.setattr(bw, "review_check", lambda *a, **k: ["no Codex review covers it (openai)"])
    out = _refused(bw, capsys, brief, "add-row", brief, *ROW)
    assert out["code"] == "review_coverage_unknown"


def test_open_findings_do_not_make_coverage_unknown(bw, brief, capsys, tmp_path):
    from test_launch_swarm import add_row
    text = brief.read_text()
    add_row(tmp_path, text, "codex", "openai", findings=[{"id": "F1", "severity": "P2", "summary": "s"}])
    add_row(tmp_path, text, "grok", "xai")
    out = _refused(bw, capsys, brief, "add-row", brief, *ROW)
    assert out["code"] == "voids_reviews" and out["voided_reviews"] == ["openai", "xai"]


@pytest.mark.parametrize("rank", ["01", "001"])
def test_a_rank_spelled_with_zeros_is_the_same_rank(bw, brief, capsys, rank):
    out = _refused(bw, capsys, brief, "add-row", brief, "--rank", rank, "--item", "x", "--moves",
                   "speed", "--evidence", "e", "--section", "S1")
    assert out["code"] == "duplicate"
    code, out = call(bw, capsys, "replace-row", brief, "--rank", rank, "--item", "x2", "--moves",
                     "speed", "--evidence", "e", "--section", "S1")
    assert code == 0, out


def test_a_non_ascii_digit_rank_is_refused(bw, brief, capsys):
    out = _refused(bw, capsys, brief, "add-row", brief, "--rank", "²", "--item", "x", "--moves",
                   "speed", "--evidence", "e", "--section", "S1")
    assert out["code"] == "bad_value"


def test_replace_section_replaces_an_inner_subheading_too(bw, brief, capsys):
    """Grok r1 F2 / Fable r1 F4: the span ends at the next SECTION heading, as parse_brief reads it."""
    argv = list(SEC)
    argv[argv.index("build it")] = "build it"
    call(bw, capsys, "add-section", brief, *argv)
    text = brief.read_text()
    brief.write_text(text.replace("- **Workarounds:** none\n",
                                  "- **Workarounds:** none\n\n### Notes\n\n- **Owns:** `stale.py`\n", 1))
    a2 = list(SEC)
    a2[a2.index("build it")] = "rebuilt"
    code, out = call(bw, capsys, "replace-section", brief, *a2)
    assert code == 0, out
    new = brief.read_text()
    assert "### Notes" not in new and "stale.py" not in new and "rebuilt" in new
    assert "## Org work" in new


def test_replace_section_before_another_section_keeps_the_next_one(bw, brief, capsys):
    call(bw, capsys, "add-section", brief, *SEC)
    a3 = list(SEC)
    a3[1] = "S3"
    a3[a3.index("`tools/x.py`")] = "`tools/y.py`"
    call(bw, capsys, "add-section", brief, *a3)
    a2 = list(SEC)
    a2[a2.index("build it")] = "rebuilt"
    assert call(bw, capsys, "replace-section", brief, *a2)[0] == 0
    ids = [s.id for s in ls.parse_brief(brief.read_text()).sections]
    assert ids[-2:] == ["S2", "S3"]
    assert "\n\n### S3:" in brief.read_text()


@pytest.mark.parametrize("col", ["--item", "--moves", "--evidence", "--section"])
@pytest.mark.parametrize("cell", [r"x \| y", "x | y"])
def test_a_pipe_in_any_row_column_is_refused(bw, brief, capsys, col, cell):
    """Grok r1 F4: every column, since brief_check reads cells [2:5] and ignores extras."""
    argv = list(ROW)
    argv[argv.index(col) + 1] = cell
    out = _refused(bw, capsys, brief, "add-row", brief, *argv)
    assert out["code"] == "pipe_in_cell"


def test_the_pipe_reason_names_rows_and_headings_correctly(bw):
    assert "every '|'" in bw.PIPE_REASON and "'| moves:'" in bw.PIPE_REASON


@pytest.mark.parametrize("argv", [
    ["set-field", "Standby org", "proj-standby-9"],
    ["add-section"] + SEC,
    ["replace-row", "--rank", "1", "--item", "changed", "--moves", "speed", "--evidence", "e",
     "--section", "S1"],
])
def test_every_command_refuses_a_review_void_without_the_flag(bw, brief, capsys, tmp_path, argv):
    review(tmp_path, brief.read_text())
    out = _refused(bw, capsys, brief, argv[0], brief, *argv[1:])
    assert out["code"] == "voids_reviews"
    code, out = call(bw, capsys, argv[0], brief, *argv[1:], "--void-reviews")
    assert code == 0 and out["voided_reviews"] == ["openai", "xai"]


@pytest.mark.parametrize("argv", [
    ["add-row", "--rank", "2", "--item", "<zz>", "--moves", "speed", "--evidence", "e", "--section", "S1"],
    ["set-field", "Organizer", "<org>"],
])
def test_a_placeholder_value_is_refused(bw, brief, capsys, argv):
    """Fable r1 F3: brief_check truncates its placeholder list at 8, so check each value."""
    out = _refused(bw, capsys, brief, argv[0], brief, *argv[1:])
    assert out["code"] == "bad_value" and "placeholder" in out["message"]


# ---- review round 2 (Grok + Fable on 58128f81), org 67 ruling --------------------------------

def test_a_reword_seen_only_on_the_candidate_side_fails_closed(bw, brief, capsys, monkeypatch):
    """Grok r2 F2: the current text fully reviewed reads [], the candidate reads a line this
    reader cannot place; that must refuse, not count as 'nothing voided'."""
    real, old = bw.review_check, brief.read_text()

    def fake(text, root, path):
        if Path(root) != Path(ls.LEDGER_ROOT):
            return real(text, root, path)  # the empty-root lines brief_check's diff drops
        return [] if text == old else ["Codex review is missing for this text (openai)"]
    monkeypatch.setattr(bw, "review_check", fake)
    out = _refused(bw, capsys, brief, "add-row", brief, *ROW)
    assert out["code"] == "review_coverage_unknown"
    assert "Codex review is missing" in out["message"]


def test_a_relative_path_without_the_needs_file_names_it(bw, brief, capsys, monkeypatch):
    """Fable r2 F1: the old side named a relative parent, the candidate an absolute one."""
    (brief.parent / "NEEDS-OWNER.md").unlink()
    monkeypatch.chdir(brief.parent.parent)
    code, out = call(bw, capsys, "add-row", Path(brief.parent.name) / brief.name, *ROW)
    assert code == 0, out
    assert any("NEEDS-OWNER.md does not exist" in p for p in out["old_problems"])


def test_a_placeholder_in_a_field_name_is_refused(bw, brief, capsys):
    """Grok r2 F3 / Fable r2 F2: field names skipped the per-value placeholder check."""
    full = list(SEC)
    full[full.index("Do")] = "<zz>"
    out = _refused(bw, capsys, brief, "add-section", brief, *full)
    assert out["code"] == "bad_value" and "placeholder" in out["message"]


# ---- review round 3 (Grok F1 + Fable F1, P0), org 67 ruling ----------------------------------

def test_from_a_worktree_the_void_check_reads_the_main_checkouts_ledger(bw, brief, capsys, tmp_path,
                                                                         monkeypatch):
    """Grok/Fable r3 F1: run from a linked worktree, LEDGER_ROOT is the worktree, whose ledger has
    no rows for the brief, so a void of main's reviews read as 'nothing voided'."""
    main = tmp_path / "main"
    (main / ".git" / "worktrees" / "wt").mkdir(parents=True)
    wt = tmp_path / "wt"
    wt.mkdir()
    (wt / ".git").write_text(f"gitdir: {main / '.git' / 'worktrees' / 'wt'}\n")
    review(main, brief.read_text())            # the reviews live in main's ledger only
    monkeypatch.setattr(ls, "LEDGER_ROOT", wt)  # the script runs from the worktree
    out = _refused(bw, capsys, brief, "add-row", brief, *ROW)
    assert out["code"] == "voids_reviews" and out["voided_reviews"] == ["openai", "xai"]


def test_in_the_main_checkout_the_ledger_root_is_unchanged(bw, tmp_path):
    (tmp_path / ".git").mkdir(exist_ok=True)
    assert bw._ledger_root() == ls.LEDGER_ROOT


def test_a_refusal_message_is_the_plain_sentence(bw, brief, capsys):
    """Mutation r1 survivor: without WriteError's super().__init__(message), str(e) is the
    args tuple ('duplicate', '...'), which every substring check above still matched."""
    out = _refused(bw, capsys, brief, "add-row", brief, "--rank", "1", "--item", "x", "--moves",
                   "speed", "--evidence", "e", "--section", "S1")
    assert out["message"] == "rank 1 is already in the backlog; use replace-row"


def test_a_missing_row_or_section_says_there_is_none(bw, brief, capsys):
    out = _refused(bw, capsys, brief, "replace-row", brief, "--rank", "9", "--item", "x", "--moves",
                   "speed", "--evidence", "e", "--section", "S1")
    assert out["message"] == "replace-row needs exactly one row with rank 9; there is none"
    out = _refused(bw, capsys, brief, "replace-section", brief, *(["--id", "S7"] + SEC[2:]))
    assert out["message"] == "replace-section needs exactly one section S7; there is none"


# ---- 'Needs owner' (S11's renamed template field) beside the legacy label, ORG 11 2026-11-29 ----
# brief_write accepts both labels; which one brief_check reads is launch_swarm's business
# (S11's accepts both), so these assert only what brief_write itself does.

@pytest.fixture
def owner_brief(brief):
    # The template writes "Needs owner" since S11, so the plain fixture already is one.
    assert "Needs owner: `" in brief.read_text()
    assert (brief.parent / "NEEDS-OWNER.md").is_file()
    return brief


def test_set_field_needs_owner_is_backticked(bw, owner_brief, capsys):
    code, out = call(bw, capsys, "set-field", owner_brief, "Needs owner",
                     "output/overnight-010126/NEEDS-OWNER.md")
    assert code == 0, out
    assert "Needs owner: `output/overnight-010126/NEEDS-OWNER.md`" in owner_brief.read_text()


def test_the_legacy_field_name_sets_a_needs_owner_line_too(bw, owner_brief, capsys):
    code, out = call(bw, capsys, "set-field", owner_brief, "Needs Nick", "x/NEEDS-OWNER.md")
    assert code == 0, out
    assert "Needs owner: `x/NEEDS-OWNER.md`" in owner_brief.read_text()


def test_a_needs_owner_value_may_not_hold_a_backtick(bw, owner_brief, capsys):
    before = sha(owner_brief)
    code, out = call(bw, capsys, "set-field", owner_brief, "Needs owner", "a`b")
    assert code == 1 and out["code"] == "bad_value" and sha(owner_brief) == before


def test_a_missing_needs_owner_file_is_an_old_problem_not_a_new_one(bw, owner_brief, capsys):
    (owner_brief.parent / "NEEDS-OWNER.md").unlink()
    code, out = call(bw, capsys, "add-row", owner_brief, *ROW)
    assert code == 0, out
    assert any("does not exist" in p for p in out["old_problems"])


def test_a_relative_path_without_needs_owner_is_still_editable(bw, owner_brief, capsys, monkeypatch):
    (owner_brief.parent / "NEEDS-OWNER.md").unlink()
    monkeypatch.chdir(owner_brief.parent.parent)
    code, out = call(bw, capsys, "add-row", Path(owner_brief.parent.name) / owner_brief.name, *ROW)
    assert code == 0, out
    assert any("does not exist" in p for p in out["old_problems"])
