"""Tests for tools/rederivation_log.py.

WHY THIS FILE EXISTS. The tool writes a data ledger (memory/rederivation-log.md) and had no
tests (finding 89.F24). Each test below pins one defect found by cross-model review on
2026-09-17 and confirmed open on 2026-11-06, and was written to fail before its fix.
"""
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOL = REPO_ROOT / "tools" / "rederivation_log.py"
sys.path.insert(0, str(REPO_ROOT / "tools"))
import rederivation_log as rl  # noqa: E402


def run(root: Path, *args) -> dict:
    env = {"PYTHONIOENCODING": "utf-8", "PATH": "/usr/bin:/bin", "HOME": str(root),
           "JOBSEARCH_LOCK_DIR": str(root / ".locks")}
    p = subprocess.run([sys.executable, str(TOOL), "--repo-root", str(root), *args],
                       capture_output=True, text=True, env=env)
    out = json.loads(p.stdout)
    assert p.returncode == 0, out
    return out


def append(root, surface="s1", rebuilt="r1", existed="a.md:1", why="w1", date="2026-01-01"):
    return run(root, "append", surface, rebuilt, "--existed", existed,
               "--why-missed", why, "--date", date)


def ledger(root: Path) -> Path:
    return root / "memory" / "rederivation-log.md"


# ---- 88.F7: concurrent appends must not lose an update ---------------------------------

def test_concurrent_appends_lose_nothing(tmp_path):
    append(tmp_path)  # create the row, then hammer the increment path
    n = 16
    with ThreadPoolExecutor(max_workers=8) as ex:
        list(ex.map(lambda _: append(tmp_path), range(n)))
    rows = run(tmp_path, "list")["rows"]
    assert len(rows) == 1
    assert rows[0]["count"] == n + 1


# ---- 89.F6: re-wiring keeps the watermark ----------------------------------------------

def test_rewire_keeps_watermark_and_records_history(tmp_path):
    append(tmp_path, date="2026-01-01")
    run(tmp_path, "wire", "s1", "--how", "first wiring", "--date", "2026-01-02")
    append(tmp_path, date="2026-01-03")                     # fired SINCE wiring
    run(tmp_path, "wire", "s1", "--how", "second try", "--date", "2026-01-04")
    run(tmp_path, "wire", "s1", "--how", "third try", "--date", "2026-01-05")
    lad = run(tmp_path, "ladder")
    assert lad["all"][0]["owes"] == rl.OWES_MECHANISM, lad
    wired = rl.read_wired(ledger(tmp_path))
    assert len(wired) == 1
    assert wired[0]["how"] == "first wiring" and wired[0]["date"] == "2026-01-02"
    assert wired[0]["fires_at_wiring"] == 1
    hist = rl.read_wiring_history(ledger(tmp_path))
    assert [(h["how"], h["date"]) for h in hist] == [("second try", "2026-01-04"),
                                                     ("third try", "2026-01-05")]


# ---- 89.F7: a differing --existed / --why-missed is kept, not discarded ----------------

def test_differing_why_missed_is_kept_as_its_own_row(tmp_path):
    append(tmp_path, why="first reason")
    out = append(tmp_path, why="second reason", date="2026-01-02")
    assert out["action"] == "added_variant"
    rows = run(tmp_path, "list")["rows"]
    assert sorted(r["why_missed"] for r in rows) == ["first reason", "second reason"]


def test_identical_values_still_increment(tmp_path):
    append(tmp_path)
    out = append(tmp_path, date="2026-01-02")
    assert out["action"] == "incremented"
    rows = run(tmp_path, "list")["rows"]
    assert len(rows) == 1 and rows[0]["count"] == 2


# ---- 89.F12 + Codex 938.F2: unmanaged text survives, and is never read as rows ---------

NOTES = ("\n## Notes\n\nHand-written prose that must survive.\n\n"
         "| a | b | c | d | e | f | g |\n|---|---|---|---|---|---|---|\n"
         "| n1 | n2 | n3 | n4 | 9 | x..y | n7 |\n")


def test_hand_added_section_survives_and_is_not_parsed(tmp_path):
    append(tmp_path)
    p = ledger(tmp_path)
    p.write_text(p.read_text(encoding="utf-8") + NOTES, encoding="utf-8")
    append(tmp_path, date="2026-01-02")
    text = p.read_text(encoding="utf-8")
    assert NOTES.strip() in text
    rows = run(tmp_path, "list")["rows"]
    assert [r["surface"] for r in rows] == ["s1"]
    assert run(tmp_path, "query", "n2")["count"] == 0
    assert all(o["surface"] != "n1" for o in run(tmp_path, "ladder")["all"])


def test_custom_preamble_is_preserved(tmp_path):
    append(tmp_path)
    p = ledger(tmp_path)
    text = p.read_text(encoding="utf-8").replace("# Re-derivation Log",
                                                 "# Re-derivation Log\n\nLocal note.")
    p.write_text(text, encoding="utf-8")
    append(tmp_path, date="2026-01-02")
    assert "Local note." in p.read_text(encoding="utf-8")


# ---- 89.F23: a later section's table is not read as wired rows -------------------------

def test_section_after_wired_is_not_read_as_wired(tmp_path):
    append(tmp_path)
    run(tmp_path, "wire", "s1", "--how", "h", "--date", "2026-01-02")
    p = ledger(tmp_path)
    p.write_text(p.read_text(encoding="utf-8")
                 + "\n## Later\n\n| x | y | z | 0 |\n|---|---|---|---|\n| ghost | g | 2026-01-09 | 0 |\n",
                 encoding="utf-8")
    assert [w["surface"] for w in rl.read_wired(p)] == ["s1"]


# ---- 89.F21: every subcommand is in the usage block ------------------------------------

def test_usage_block_names_every_subcommand():
    usage = rl.__doc__.split("Usage:", 1)[1]
    for cmd in ("append", "wire", "list", "query", "ladder"):
        assert f"rederivation_log.py {cmd}" in usage, cmd


# ---- the real ledger reads the same before and after (format unchanged) ---------------

@pytest.mark.live_data("memory/rederivation-log.md")
def test_real_ledger_round_trips_unchanged(tmp_path):
    real = REPO_ROOT / "memory" / "rederivation-log.md"
    p = ledger(tmp_path)
    p.parent.mkdir(parents=True)
    text = real.read_text(encoding="utf-8")   # read once: another session may append to it
    p.write_text(text, encoding="utf-8")
    before = (rl.read_rows(p), rl.read_wired(p))
    rl.write_rows(p, before[0], before[1])
    assert (rl.read_rows(p), rl.read_wired(p)) == before
    assert p.read_text(encoding="utf-8") == text


# ---- region-parser edges (mutation survivors, 2026-11-06) -------------------------------

def _write(root, text):
    p = ledger(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


MAIN_ROW = "| s1 | r1 | a.md:1 | w1 | 1 | 2026-01-01..2026-01-01 | x |\n"


def test_a_second_main_shaped_table_is_text_not_rows(tmp_path):
    p = _write(tmp_path, rl.HEADER + rl.MAIN_HEAD + MAIN_ROW
               + "\n## Copy\n\n" + rl.MAIN_HEAD + "| ghost | g | b | c | 1 | d..e | f |\n")
    assert [r["surface"] for r in rl.read_rows(p)] == ["s1"]


def test_a_second_wired_heading_is_text(tmp_path):
    p = _write(tmp_path, rl.HEADER + rl.MAIN_HEAD + MAIN_ROW
               + "\n## Retrieval wired\n\n" + rl.WIRED_TABLE_HEAD + "| s1 | h | 2026-01-02 | 1 |\n"
               + "\n## Retrieval wired\n\n" + rl.WIRED_TABLE_HEAD + "| ghost | h | 2026-01-03 | 0 |\n")
    assert [w["surface"] for w in rl.read_wired(p)] == ["s1"]


def test_prose_between_heading_and_table_unmanages_the_table(tmp_path):
    p = _write(tmp_path, rl.HEADER + rl.MAIN_HEAD + MAIN_ROW
               + "\n## Retrieval wired\n\nA sentence.\n\n" + rl.WIRED_TABLE_HEAD
               + "| ghost | h | 2026-01-03 | 0 |\n")
    assert rl.read_wired(p) == []


def test_malformed_rows_are_skipped(tmp_path):
    p = _write(tmp_path, rl.HEADER + rl.MAIN_HEAD + MAIN_ROW + "| short | row |\n"
               + "\n## Retrieval wired\n\n" + rl.WIRED_TABLE_HEAD + "| only two | cells |\n"
               + "| s1 | h | 2026-01-02 | 0 |\n")
    assert [r["surface"] for r in rl.read_rows(p)] == ["s1"]
    assert [w["surface"] for w in rl.read_wired(p)] == ["s1"]


def test_a_prose_only_ledger_gains_a_main_table_and_keeps_its_prose(tmp_path):
    _write(tmp_path, "# My ledger\n\nOnly prose here.\n")
    append(tmp_path)
    text = ledger(tmp_path).read_text(encoding="utf-8")
    assert text.startswith("# My ledger\n\nOnly prose here.\n")
    assert [r["surface"] for r in run(tmp_path, "list")["rows"]] == ["s1"]


def test_each_section_is_written_once_and_history_only_when_needed(tmp_path):
    append(tmp_path)
    run(tmp_path, "wire", "s1", "--how", "h", "--date", "2026-01-02")
    append(tmp_path, date="2026-01-03")
    text = ledger(tmp_path).read_text(encoding="utf-8")
    assert text.count("\n## Retrieval wired\n") == 1
    assert "## Wiring history" not in text
    run(tmp_path, "wire", "s1", "--how", "h2", "--date", "2026-01-04")
    append(tmp_path, date="2026-01-05")
    text = ledger(tmp_path).read_text(encoding="utf-8")
    assert text.count("\n## Wiring history\n") == 1


def test_append_reports_fires_and_variant_only_when_it_is_one(tmp_path):
    first = append(tmp_path)
    assert first["surface_fires"] == 1 and "variant_of" not in first
    append(tmp_path, surface="other", rebuilt="x")
    again = append(tmp_path, date="2026-01-02")
    assert again["surface_fires"] == 1 and "variant_of" not in again
    var = append(tmp_path, why="different", date="2026-01-03")
    assert var["variant_of"] == "r1" and var["surface_fires"] == 2


PIPE_PROSE = "| surface | rebuilt | this is prose, not a table\n"


@pytest.mark.parametrize("before_table", [
    PIPE_PROSE + "\n",
    PIPE_PROSE,
    PIPE_PROSE + PIPE_PROSE + "\n",
    rl.MAIN_HEAD.splitlines(keepends=True)[0] + "\n",
], ids=["blank-line-between", "touching", "two-lines", "full-header-no-separator"])
def test_a_main_header_line_without_a_separator_is_prose(tmp_path, before_table):
    """2862.F1: such a line was taken as the main table, so the real rows were not read."""
    start = "# Ledger\n\n" + before_table
    _write(tmp_path, start + rl.MAIN_HEAD + MAIN_ROW)
    assert [r["surface"] for r in run(tmp_path, "list")["rows"]] == ["s1"]
    append(tmp_path, surface="s2")
    text = ledger(tmp_path).read_text(encoding="utf-8")
    assert text.startswith(start + rl.MAIN_HEAD)
    assert text.count("|---|---|---|---|---|---|---|") == 1
    assert [r["surface"] for r in run(tmp_path, "list")["rows"]] == ["s1", "s2"]


@pytest.mark.parametrize("sep", [
    "| --- | --- | --- | --- | --- | --- | --- |\n",
    "|:---|:---:|---:|---|---|---|---|\n",
    "| - | - | - | - | - | - | - |\n",
], ids=["spaced", "aligned", "one-dash"])
def test_every_markdown_separator_spelling_marks_a_table(tmp_path, sep):
    head = rl.MAIN_HEAD.splitlines(keepends=True)[0]
    p = _write(tmp_path, rl.HEADER + head + sep + MAIN_ROW)
    assert [r["surface"] for r in rl.read_rows(p)] == ["s1"]


@pytest.mark.parametrize("heading,head,row", [
    (rl.WIRED_HEADING, rl.WIRED_TABLE_HEAD, "| s1 | h | 2026-01-02 | 1 |\n"),
    (rl.HISTORY_HEADING, rl.HISTORY_TABLE_HEAD, "| s1 | h | 2026-01-02 |\n"),
], ids=["wired", "history"])
def test_a_pipe_line_under_a_managed_heading_is_prose_and_is_kept(tmp_path, heading, head, row):
    """It was taken as the managed table and overwritten by the next write. It is prose, so it
    unmanages the table after it, like any sentence there does."""
    note = "| surface | how | a note, not a table\n"
    _write(tmp_path, rl.HEADER + rl.MAIN_HEAD + MAIN_ROW + f"\n{heading}\n\n" + note + "\n"
           + head + row)
    run(tmp_path, "wire", "s1", "--how", "h2", "--date", "2026-01-03")
    run(tmp_path, "wire", "s1", "--how", "h3", "--date", "2026-01-04")
    text = ledger(tmp_path).read_text(encoding="utf-8")
    assert f"\n{heading}\n\n{note}\n{head}{row}" in text
    assert [w["how"] for w in rl.read_wired(ledger(tmp_path))] == ["h2"]
    assert [h["how"] for h in rl.read_wiring_history(ledger(tmp_path))] == ["h3"]


WIRED_ONLY = "# L\n\n## Retrieval wired\n\n" + rl.WIRED_TABLE_HEAD + "| s9 | h | 2026-01-02 | 0 |"


@pytest.mark.parametrize("start", [
    "# My ledger\n\nOnly prose here.",
    "# My ledger\n\nOnly prose here.\n",
    "# My ledger\n\nOnly prose here.\n\n",
    "# L\n\n| note | by |\n|---|---|\n| x | y |",
    "# L\n\n| note | by |\n|---|---|\n| x | y |\n",
    WIRED_ONLY,
    WIRED_ONLY + "\n",
    "",
], ids=["prose-no-newline", "prose-newline", "prose-blank-line", "table-no-newline",
        "table-newline", "wired-no-newline", "wired-newline", "empty"])
@pytest.mark.parametrize("first", ["append", "wire"])
def test_a_main_table_added_to_a_ledger_without_one_is_readable(tmp_path, start, first):
    """2867.F1: append said ok, but the new table was joined to the last line and read as 0 rows."""
    _write(tmp_path, start)
    if first == "wire":
        run(tmp_path, "wire", "s1", "--how", "h1", "--date", "2026-01-01")
    append(tmp_path)
    append(tmp_path, surface="s2")
    text = ledger(tmp_path).read_text(encoding="utf-8")
    assert text.startswith(start)
    assert text.count(rl.MAIN_HEAD) == 1
    assert [r["surface"] for r in run(tmp_path, "list")["rows"]] == ["s1", "s2"]
    wired = [w["surface"] for w in rl.read_wired(ledger(tmp_path))]
    assert wired == (["s9"] if start.startswith(WIRED_ONLY) else []) + (["s1"] if first == "wire" else [])


def test_a_main_table_is_added_after_exactly_one_blank_line(tmp_path):
    for start in ("Prose.", "Prose.\n", "Prose.\n\n"):
        _write(tmp_path, start)
        append(tmp_path)
        assert ledger(tmp_path).read_text(encoding="utf-8").startswith("Prose.\n\n" + rl.MAIN_HEAD)


# ---- second mutation round: the write path, the ladder, list filters, errors ------------

def test_second_managed_looking_tables_survive_a_write(tmp_path):
    """Only the FIRST main / wired table is managed; a later look-alike is user text and a
    write must leave it untouched, not overwrite it with a second copy of the managed one."""
    _write(tmp_path, rl.HEADER + rl.MAIN_HEAD + MAIN_ROW
           + "\n## Retrieval wired\n\n" + rl.WIRED_TABLE_HEAD + "| s1 | h | 2026-01-02 | 1 |\n"
           + "\n## Copy\n\n" + rl.MAIN_HEAD + "| ghostmain | g | b | c | 1 | d..e | f |\n"
           + "\n## Retrieval wired\n\n" + rl.WIRED_TABLE_HEAD + "| ghostwire | h | 2026-01-03 | 0 |\n")
    append(tmp_path, date="2026-01-04")
    text = ledger(tmp_path).read_text(encoding="utf-8")
    assert text.count("ghostmain") == 1 and text.count("ghostwire") == 1
    assert text.count("| s1 | r1 |") == 1


def test_a_failed_replace_leaves_no_temp_file(tmp_path, monkeypatch):
    p = ledger(tmp_path)
    p.parent.mkdir(parents=True)

    def boom(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(rl.os, "replace", boom)
    with pytest.raises(OSError):
        rl.write_rows(p, [], [])
    assert list(p.parent.glob("*.tmp")) == []


def test_a_wired_surface_with_no_new_fires_is_holding(tmp_path):
    append(tmp_path)
    out = run(tmp_path, "wire", "s1", "--how", "h", "--date", "2026-01-02")
    assert out["action"] == "wired" and out["owes"] == rl.WIRED_MARK
    assert run(tmp_path, "ladder")["all"][0]["owes"] == rl.WIRED_MARK
    assert run(tmp_path, "list")["rows"][0]["owes"] == rl.WIRED_MARK


def test_owes_is_updated_for_that_surface_only(tmp_path):
    append(tmp_path, surface="s1")
    append(tmp_path, surface="s2", rebuilt="r2")
    run(tmp_path, "wire", "s1", "--how", "h", "--date", "2026-01-02")
    append(tmp_path, surface="s1", date="2026-01-03")
    owes = {r["surface"]: r["owes"] for r in run(tmp_path, "list")["rows"]}
    assert owes == {"s1": rl.OWES_MECHANISM, "s2": rl.OWES_WIRE}


def test_wire_marks_only_its_surface(tmp_path):
    append(tmp_path, surface="s1")
    append(tmp_path, surface="s2", rebuilt="r2")
    run(tmp_path, "wire", "s2", "--how", "h", "--date", "2026-01-02")
    owes = {r["surface"]: r["owes"] for r in run(tmp_path, "list")["rows"]}
    assert owes == {"s1": rl.OWES_WIRE, "s2": rl.WIRED_MARK}


def test_list_filters_by_surface_and_due(tmp_path):
    append(tmp_path, surface="alpha one")
    append(tmp_path, surface="beta", rebuilt="r2")
    run(tmp_path, "wire", "beta", "--how", "h", "--date", "2026-01-02")
    assert [r["surface"] for r in run(tmp_path, "list", "--surface", "alpha")["rows"]] == ["alpha one"]
    assert [r["surface"] for r in run(tmp_path, "list", "--due")["rows"]] == ["alpha one"]
    assert run(tmp_path, "list")["count"] == 2


def test_ladder_counts_fires_and_puts_due_first(tmp_path):
    append(tmp_path, surface="held")
    run(tmp_path, "wire", "held", "--how", "h", "--date", "2026-01-02")
    append(tmp_path, surface="loud", rebuilt="a")
    append(tmp_path, surface="loud", rebuilt="b")
    lad = run(tmp_path, "ladder")
    assert [(o["surface"], o["fires"]) for o in lad["all"]] == [("loud", 2), ("held", 1)]
    assert [o["surface"] for o in lad["due"]] == ["loud"]


def test_an_error_exits_one_with_a_json_error(tmp_path):
    (tmp_path / "memory").mkdir()
    (tmp_path / "memory" / "rederivation-log.md").mkdir()        # a directory, unreadable
    p = subprocess.run([sys.executable, str(TOOL), "--repo-root", str(tmp_path), "list"],
                       capture_output=True, text=True,
                       env={"PYTHONIOENCODING": "utf-8", "PATH": "/usr/bin:/bin",
                            "HOME": str(tmp_path)})
    assert p.returncode == 1
    assert json.loads(p.stdout)["status"] == "error"


# ---- byte-identical round trip on a checked-in fixture (Codex review 2026-11-06) -------
# The live-data test above skips in a worktree and fails on a public clone without the
# private ledger, so it cannot carry the claim alone. This fixture has the real layout: an
# edited preamble that mentions the wired heading in prose, an escaped pipe, all three
# managed tables, and a hand-kept section holding a seven-column table.

FIXTURE = REPO_ROOT / "tests" / "fixtures" / "rederivation" / "ledger-sample.md"


def test_fixture_round_trips_byte_identical(tmp_path):
    p = _write(tmp_path, FIXTURE.read_text(encoding="utf-8"))
    before = (rl.read_rows(p), rl.read_wired(p), rl.read_wiring_history(p))
    assert len(before[0]) == 2 and len(before[1]) == 1 and len(before[2]) == 1
    assert before[0][0]["why_missed"] == "reason A | second half of reason A"
    rl.write_rows(p, *before)
    assert p.read_bytes() == FIXTURE.read_bytes()
    assert (rl.read_rows(p), rl.read_wired(p), rl.read_wiring_history(p)) == before


def test_an_append_changes_only_the_managed_main_table(tmp_path):
    p = _write(tmp_path, FIXTURE.read_text(encoding="utf-8"))
    append(tmp_path, surface="memory recall", rebuilt="rebuilt thing B",
           existed="memory/example.md:2", why="reason B", date="2026-01-05")
    old, new = FIXTURE.read_text(encoding="utf-8"), p.read_text(encoding="utf-8")
    cut = old.index("\n## Retrieval wired")
    assert new[new.index("\n## Retrieval wired"):] == old[cut:]
    assert new.split("| surface | rebuilt |")[0] == old.split("| surface | rebuilt |")[0]
