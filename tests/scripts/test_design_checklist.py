"""tools/design_checklist.py: the 13-item design checklist and its shadow-row writer.

The writer is the only way a row reaches a run's shadow-rows.jsonl (brief 112926, run
addition "Shadow-mode recording"), so each refusal below is a malformed row that would
otherwise be counted at close-out.
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import design_checklist as dc  # noqa: E402

TOOL = ROOT / "tools" / "design_checklist.py"


def _run(*args, env_lock=None):
    env = None
    if env_lock is not None:
        import os
        env = dict(os.environ, JOBSEARCH_LOCK_DIR=str(env_lock), PYTHONIOENCODING="utf-8")
    return subprocess.run([sys.executable, str(TOOL), *args], capture_output=True, text=True, env=env)


def _good(path, **over):
    a = {"--file": str(path), "--kind": "refusal", "--section": "S2", "--item": "7",
         "--source": "tools/land_branch.py:412", "--what": "land_branch refused: no mutation record"}
    a.update(over)
    out = []
    for k, v in a.items():
        if v is not None:
            out += [k, v]
    return out


def _rows(path):
    return [json.loads(x) for x in Path(path).read_text().splitlines() if x.strip()]


# --- the 13 items -------------------------------------------------------------------------

def test_thirteen_items_numbered_one_to_thirteen():
    assert [i.n for i in dc.ITEMS] == list(range(1, 14))
    assert len({i.key for i in dc.ITEMS}) == 13


def test_landing_items_are_the_ones_the_brief_names():
    # S1 Target: land_branch reads items 3, 5, 6 and 7 at landing.
    assert {i.n for i in dc.ITEMS if "landing" in i.checked_at} == {3, 5, 6, 7}


# --- record: a well-formed row --------------------------------------------------------------

def test_record_appends_one_stamped_row(tmp_path):
    f = tmp_path / "shadow-rows.jsonl"
    r = _run("record", *_good(f), env_lock=tmp_path / "locks")
    assert r.returncode == 0, r.stdout + r.stderr
    rows = _rows(f)
    assert len(rows) == 1
    row = rows[0]
    assert row["kind"] == "refusal" and row["section"] == "S2" and row["item"] == 7
    assert row["source"] == "tools/land_branch.py:412"
    assert row["what"] == "land_branch refused: no mutation record"
    assert row["ts"][:4].isdigit() and ("+" in row["ts"][10:] or "-" in row["ts"][10:])
    assert json.loads(r.stdout)["status"] == "ok"


def test_record_appends_not_overwrites(tmp_path):
    f = tmp_path / "shadow-rows.jsonl"
    for _ in range(3):
        assert _run("record", *_good(f), env_lock=tmp_path / "l").returncode == 0
    assert len(_rows(f)) == 3


def test_item_none_is_stored_as_none(tmp_path):
    f = tmp_path / "s.jsonl"
    assert _run("record", *_good(f, **{"--item": "none"}), env_lock=tmp_path / "l").returncode == 0
    assert _rows(f)[0]["item"] == "none"


@pytest.mark.parametrize("src", ["412a86eb", "ledger:1716", "ledger:1716.F2",
                                  "data/workstreams/orchestration.md:5724",
                                  "output/overnight-112926/brief.md",
                                  "https://example.com/x"])
def test_source_shapes_accepted(tmp_path, src):
    f = tmp_path / "s.jsonl"
    r = _run("record", *_good(f, **{"--source": src}), env_lock=tmp_path / "l")
    assert r.returncode == 0, r.stdout


def test_finding_needs_p0_or_p1(tmp_path):
    f = tmp_path / "s.jsonl"
    ok = _run("record", *_good(f, **{"--kind": "finding", "--severity": "P1"}), env_lock=tmp_path / "l")
    assert ok.returncode == 0, ok.stdout
    assert _rows(f)[0]["severity"] == "P1"
    for bad in (None, "P2", "p3"):
        r = _run("record", *_good(f, **{"--kind": "finding", "--severity": bad}), env_lock=tmp_path / "l")
        assert r.returncode == 2, (bad, r.stdout)
    assert len(_rows(f)) == 1


# --- record: refusals (each one red before the module existed) ------------------------------

@pytest.mark.parametrize("over,code", [
    ({"--source": None}, "source"),
    ({"--source": ""}, "source"),
    ({"--source": "   "}, "source"),
    ({"--source": "the org said so"}, "source"),
    ({"--source": "abc"}, "source"),
    ({"--item": "14"}, "item"),
    ({"--item": "0"}, "item"),
    ({"--item": "seven"}, "item"),
    ({"--kind": "other"}, "kind"),
    ({"--section": "lane two"}, "section"),
    ({"--what": ""}, "what"),
    ({"--what": "x\ny"}, "what"),
])
def test_malformed_row_refused_and_nothing_written(tmp_path, over, code):
    f = tmp_path / "s.jsonl"
    r = _run("record", *_good(f, **over), env_lock=tmp_path / "l")
    assert r.returncode == 2, r.stdout + r.stderr
    out = json.loads(r.stdout)
    assert out["status"] == "refused" and out["field"] == code
    assert not f.exists() or f.read_text() == ""


def test_severity_on_non_finding_refused(tmp_path):
    f = tmp_path / "s.jsonl"
    r = _run("record", *_good(f, **{"--severity": "P1"}), env_lock=tmp_path / "l")
    assert r.returncode == 2
    assert json.loads(r.stdout)["field"] == "severity"


def test_file_must_be_jsonl(tmp_path):
    r = _run("record", *_good(tmp_path / "rows.md"), env_lock=tmp_path / "l")
    assert r.returncode == 2
    assert json.loads(r.stdout)["field"] == "file"


def test_existing_corrupt_file_refused_not_appended(tmp_path):
    f = tmp_path / "s.jsonl"
    f.write_text("not json\n")
    r = _run("record", *_good(f), env_lock=tmp_path / "l")
    assert r.returncode == 2
    assert json.loads(r.stdout)["field"] == "file"
    assert f.read_text() == "not json\n"


def test_validate_row_in_process():
    row = dc.validate_row(kind="rework", section="org", item="3", source="412a86eb",
                          what="second definition removed", severity=None)
    assert row["item"] == 3 and row["section"] == "org"
    with pytest.raises(dc.RowError) as e:
        dc.validate_row(kind="rework", section="S1", item="3", source="",
                        what="x", severity=None)
    assert e.value.field == "source"


def test_concurrent_writers_lose_no_row(tmp_path):
    f = tmp_path / "s.jsonl"
    procs = [subprocess.Popen([sys.executable, str(TOOL), "record", *_good(f)],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              env=__import__("os").environ | {"JOBSEARCH_LOCK_DIR": str(tmp_path / "l")})
             for _ in range(8)]
    for p in procs:
        assert p.wait() == 0
    assert len(_rows(f)) == 8


# --- launch fields (items 3-7, 9, 10 per section; 11-13 per run) -----------------------------

FULL_SECTION = """
- **One definition:** stage vocab lives in tools/stage_vocab.py; test_stage_single_source.py
- **Writer:** tools/pipe_write.py
- **Writer guard:** tests/scripts/test_pipe_write_only_writer.py
- **Reader:** /standup step 3; Nick ran it 2026-01-01
- **Breaking it:** mutation_check on tools/pipe_write.py, record via design_checklist.py mutation-record
- **Audience:** product
- **Shared files:** tools/.suite-ledger.jsonl in the main checkout only
"""
RUN_HEADER = "Review bar: threat model X\nClean base: from main\nProvider fallback: stop at last reviewed commit\n"


def _drop(body, field):
    import re
    return re.sub(rf"^- \*\*{re.escape(field)}:\*\*.*\n", "", body, flags=re.M)


def test_full_section_has_no_problems():
    assert dc.section_problems("S1", FULL_SECTION, "branch READY") == []
    assert dc.run_problems(RUN_HEADER) == []


@pytest.mark.parametrize("field,n", [("One definition", 3), ("Writer", 4), ("Writer guard", 5),
                                     ("Reader", 6), ("Breaking it", 7), ("Audience", 9),
                                     ("Shared files", 10)])
def test_each_missing_section_field_is_named(field, n):
    probs = dc.section_problems("S1", _drop(FULL_SECTION, field), "x")
    assert len(probs) == 1 and f"item {n} " in probs[0] and field in probs[0], probs


def test_empty_field_counts_as_missing():
    body = FULL_SECTION.replace("- **Writer:** tools/pipe_write.py", "- **Writer:**   ")
    assert any("item 4 " in p for p in dc.section_problems("S1", body, "x"))


@pytest.mark.parametrize("field", ["Review bar", "Clean base", "Provider fallback"])
def test_each_missing_run_line_is_named(field):
    import re
    text = re.sub(rf"^{field}:.*\n", "", RUN_HEADER, flags=re.M)
    probs = dc.run_problems(text)
    assert len(probs) == 1 and field in probs[0]


def test_run_line_left_as_placeholder_is_refused():
    assert dc.run_problems(RUN_HEADER.replace("threat model X", "<bar>"))


def test_audience_must_be_one_of_three():
    bad = FULL_SECTION.replace("- **Audience:** product", "- **Audience:** everyone")
    assert any("item 9 " in p for p in dc.section_problems("S1", bad, "x"))
    for ok in ("factory", "owner-only: Nick's data", "Product"):
        good = FULL_SECTION.replace("- **Audience:** product", f"- **Audience:** {ok}")
        assert dc.section_problems("S1", good, "x") == [], ok


def _na(body, fields):
    for f in fields:
        import re
        body = re.sub(rf"^(- \*\*{re.escape(f)}:\*\*).*$", r"\1 n/a: no state written", body, flags=re.M)
    return body


def test_research_section_may_mark_4_to_7_na():
    body = _na(FULL_SECTION, ["Writer", "Writer guard", "Reader", "Breaking it"])
    assert dc.section_problems("S9", body, "output/x/report.md exists with every row sourced") == []


@pytest.mark.parametrize("done", ["the branch is READY", "commit lands", "tools/x.py exists",
                                  "mutation record clean"])
def test_na_refused_when_done_when_builds_state(done):
    body = _na(FULL_SECTION, ["Writer"])
    probs = dc.section_problems("S9", body, done)
    assert len(probs) == 1 and "item 4 " in probs[0] and "n/a" in probs[0], probs


@pytest.mark.parametrize("field", ["One definition", "Audience", "Shared files"])
def test_na_only_for_items_4_to_7(field):
    body = _na(FULL_SECTION, [field])
    assert any("only items 4-7" in p for p in dc.section_problems("S9", body, "report exists"))


def test_items_owned_elsewhere_are_not_rechecked_here():
    # 1 (Baseline), 2 (Workarounds), 8 (rule 8) are verified by launch_swarm; one check each.
    assert {i.n for i in dc.launch_fields()} == {3, 4, 5, 6, 7, 9, 10, 11, 12, 13}
