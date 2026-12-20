"""tools/role_decision_write.py: the daily apply/skip/outreach table (daily-table-1209).

table writes the numbered table of every pending queue row and freezes each row; decide
records one mark in the owner's words and acks that row by key; export writes the apply
and outreach rows in the one apply-rows/1 format S1's generator reads.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from tools import role_decision_write as rdw  # noqa: E402
from tools.career_scanner import scanner  # noqa: E402
from tools.career_scanner.dedup import role_key  # noqa: E402

DATE = "2026-12-10"


def _role(n: int, **extra) -> dict:
    return {"title": f"Deployment Strategist {n}", "company": f"Example Co {n}",
            "url": f"https://jobs.example/{n}", "score": 10 - n, "location": "San Francisco",
            "published_at": f"2026-12-0{n % 9 + 1}", "description_plain": "jd", **extra}


def _seed(root: Path, rows: list[dict]) -> None:
    (root / "data").mkdir(exist_ok=True)
    scanner.write_queue_payload(root, scanner._queue_payload(rows, rows, [], []))


def _pending_keys(root: Path) -> list[str]:
    return [role_key(r) for r in scanner.read_queue_payload(root)["new"]]


def _records(root: Path) -> list[dict]:
    p = root / rdw.DECISIONS_REL
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()] if p.exists() else []


@pytest.fixture
def root(tmp_path):
    _seed(tmp_path, [_role(i) for i in range(1, 6)])
    return tmp_path


# --- table ------------------------------------------------------------------------------

def test_table_lists_every_pending_row_numbered_by_score(root):
    out = rdw.table(root, DATE)
    assert out["rows"] == 5
    frozen = json.loads((root / rdw.day_dir_rel(DATE) / "decision-table.json").read_text())
    assert [r["n"] for r in frozen["rows"]] == [1, 2, 3, 4, 5]
    scores = [r["score"] for r in frozen["rows"]]
    assert scores == sorted(scores, reverse=True)
    md = (root / rdw.day_dir_rel(DATE) / "decision-table.md").read_text()
    assert "a, s or o" in md
    for r in frozen["rows"]:
        assert r["url"] in md and r["company"] in md


def test_table_freezes_every_apply_rows_field_but_the_mark(root):
    rdw.table(root, DATE)
    frozen = json.loads((root / rdw.day_dir_rel(DATE) / "decision-table.json").read_text())
    need = set(rdw.APPLY_ROW_FIELDS) - {"decision", "words", "decided_at"}
    for r in frozen["rows"]:
        assert need <= set(r)


# (stored extra keys, text that must appear in the table markdown)
CELL_CASES = [
    pytest.param({}, "career-scan", id="pre-S2-source-shown"),
    pytest.param({"source": "newsletter:ali-rohde"}, "newsletter:ali-rohde", id="source-shown"),
    pytest.param({"secondary_locations": ["Remote (US)"]}, "Remote (US)", id="secondary-shown"),
    pytest.param({"posted_pay": "$180-275K"}, "$180-275K", id="pay-shown"),
    pytest.param({"family_match": "Family A"}, "Family A", id="fit-shown"),
    pytest.param({"title": "Ops | Strategy"}, "Ops \\| Strategy", id="pipe-escaped"),
    pytest.param({"previously_closed": "Rejected, 2026-07-01"},
                 "(previously: Rejected, 2026-07-01)", id="previously-closed-shown"),
]


@pytest.mark.parametrize("extra,text", CELL_CASES)
def test_table_cells(tmp_path, extra, text):
    _seed(tmp_path, [_role(1, **extra)])
    rdw.table(tmp_path, DATE)
    assert text in (tmp_path / rdw.day_dir_rel(DATE) / "decision-table.md").read_text()


def test_table_does_not_touch_queue(root):
    before = _pending_keys(root)
    rdw.table(root, DATE)
    assert _pending_keys(root) == before


def test_table_refuses_missing_queue(tmp_path):
    with pytest.raises(rdw.Refused, match="queue"):
        rdw.table(tmp_path, DATE)


def test_table_replace_allowed_before_any_mark(root):
    rdw.table(root, DATE)
    assert rdw.table(root, DATE, replace=True)["rows"] == 5


# (replace?, mark first?, error fragment): Fable r2 F2, a second table run must not renumber
REWRITE_CASES = [
    pytest.param(False, False, "already exists", id="second-run-no-mark-refused"),
    pytest.param(False, True, "already exists", id="second-run-after-mark-refused"),
    pytest.param(True, True, "marks are already recorded", id="replace-after-mark-refused"),
]


@pytest.mark.parametrize("replace,mark,frag", REWRITE_CASES)
def test_table_rewrite_refusals(root, replace, mark, frag):
    rdw.table(root, DATE)
    if mark:
        rdw.decide(root, DATE, 1, "apply", "yes, in lane")
    before = (root / rdw.day_dir_rel(DATE) / "decision-table.json").read_text()
    with pytest.raises(rdw.Refused, match=frag):
        rdw.table(root, DATE, replace=replace)
    assert (root / rdw.day_dir_rel(DATE) / "decision-table.json").read_text() == before


def test_second_run_after_new_scan_keeps_the_numbers_the_owner_read(root):
    rdw.table(root, DATE)
    shown = json.loads((root / rdw.day_dir_rel(DATE) / "decision-table.json").read_text())
    _seed(root, [_role(0, score=99)] + [_role(i) for i in range(1, 6)])  # a scan adds a top row
    with pytest.raises(rdw.Refused):
        rdw.table(root, DATE)
    rdw.decide(root, DATE, 1, "apply", "yes")
    assert _records(root)[0]["role_key"] == shown["rows"][0]["role_key"]


# --- decide -----------------------------------------------------------------------------

def test_decide_three_rows_records_three_and_acks_only_those(root):
    rdw.table(root, DATE)
    frozen = json.loads((root / rdw.day_dir_rel(DATE) / "decision-table.json").read_text())
    keys = {r["n"]: r["role_key"] for r in frozen["rows"]}
    rdw.decide(root, DATE, 1, "apply", "apply, strong fit")
    rdw.decide(root, DATE, 3, "skip", "skip, sales quota")
    rdw.decide(root, DATE, 4, "outreach", "ask a current strategist first")
    recs = _records(root)
    assert [(r["n"], r["decision"], r["words"]) for r in recs] == [
        (1, "apply", "apply, strong fit"), (3, "skip", "skip, sales quota"),
        (4, "outreach", "ask a current strategist first")]
    assert all(r["role_key"] == keys[r["n"]] and r["date"] == DATE and r["decided_at"]
               for r in recs)
    assert set(_pending_keys(root)) == {keys[2], keys[5]}


# (row, decision, words, supersede, error fragment)
REFUSE_CASES = [
    pytest.param(9, "apply", "yes", False, "not in", id="row-not-in-table"),
    pytest.param(0, "apply", "yes", False, "not in", id="row-zero"),
    pytest.param(-1, "apply", "yes", False, "not in", id="row-negative"),
    pytest.param(1, "apply", "", False, "words", id="empty-words"),
    pytest.param(1, "apply", "   ", False, "words", id="blank-words"),
    pytest.param(1, "maybe", "hm", False, "decision", id="bad-decision"),
    pytest.param(1, "Apply", "yes", False, "decision", id="decision-case-sensitive"),
    pytest.param(1, "apply", "yes", True, "no earlier mark", id="supersede-without-mark"),
]


@pytest.mark.parametrize("row,decision,words,supersede,frag", REFUSE_CASES)
def test_decide_refusals_write_nothing(root, row, decision, words, supersede, frag):
    rdw.table(root, DATE)
    before = _pending_keys(root)
    with pytest.raises(rdw.Refused, match=frag):
        rdw.decide(root, DATE, row, decision, words, supersede=supersede)
    assert _records(root) == []
    assert _pending_keys(root) == before


def test_decide_refuses_without_table(root):
    with pytest.raises(rdw.Refused, match="table"):
        rdw.decide(root, DATE, 1, "apply", "yes")


def test_decide_refuses_second_mark_without_supersede(root):
    rdw.table(root, DATE)
    rdw.decide(root, DATE, 2, "apply", "yes")
    with pytest.raises(rdw.Refused, match="supersede"):
        rdw.decide(root, DATE, 2, "skip", "changed my mind")
    assert len(_records(root)) == 1


def test_decide_supersede_records_and_export_takes_newest(root):
    rdw.table(root, DATE)
    rdw.decide(root, DATE, 2, "apply", "yes")
    rdw.decide(root, DATE, 2, "skip", "changed my mind", supersede=True)
    recs = _records(root)
    assert len(recs) == 2 and recs[1]["supersedes"] is True
    out = rdw.export(root, DATE)
    assert out["apply"] == 0 and out["skip"] == 1


def test_decide_refuses_corrupt_ledger(root):
    rdw.table(root, DATE)
    p = root / rdw.DECISIONS_REL
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("{not json\n")
    with pytest.raises(rdw.Refused, match="unreadable"):
        rdw.decide(root, DATE, 1, "apply", "yes")


def test_marks_on_another_date_do_not_count(root):
    rdw.table(root, DATE)
    rdw.decide(root, DATE, 1, "apply", "yes")
    _seed(root, [_role(i) for i in range(1, 6)])
    rdw.table(root, "2026-12-11")
    rdw.decide(root, "2026-12-11", 1, "skip", "no")  # no supersede needed: other date
    assert rdw.export(root, "2026-12-11")["skip"] == 1


@pytest.mark.parametrize("bad", ["2026-13-01", "12/10/2026", "", "2026-12-1x"])
def test_bad_date_refused(root, bad):
    with pytest.raises(rdw.Refused, match="YYYY-MM-DD, got"):
        rdw.table(root, bad)


# --- export -----------------------------------------------------------------------------

def test_export_writes_apply_and_outreach_rows_in_the_one_format(root):
    rdw.table(root, DATE)
    rdw.decide(root, DATE, 1, "apply", "apply, strong fit")
    rdw.decide(root, DATE, 3, "skip", "skip")
    rdw.decide(root, DATE, 4, "outreach", "ask first")
    out = rdw.export(root, DATE)
    assert (out["apply"], out["outreach"], out["skip"], out["unmarked"]) == (1, 1, 1, 2)
    doc = json.loads((root / rdw.day_dir_rel(DATE) / "apply-rows.json").read_text())
    assert doc["schema"] == rdw.APPLY_ROWS_SCHEMA == "apply-rows/1"
    assert doc["date"] == DATE
    assert [(r["n"], r["decision"]) for r in doc["rows"]] == [(1, "apply"), (4, "outreach")]
    for r in doc["rows"]:
        assert set(r) == set(rdw.APPLY_ROW_FIELDS)
        assert isinstance(r["secondary_locations"], list)
    assert rdw.validate_apply_rows(doc) == []


def test_export_with_no_marks_writes_empty_rows(root):
    rdw.table(root, DATE)
    out = rdw.export(root, DATE)
    assert out["apply"] == out["outreach"] == 0 and out["unmarked"] == 5
    assert json.loads((root / rdw.day_dir_rel(DATE) / "apply-rows.json").read_text())["rows"] == []


def test_export_refuses_without_table(root):
    with pytest.raises(rdw.Refused, match="table"):
        rdw.export(root, DATE)


# (mutation of a valid document, expected problem fragment)
VALIDATE_CASES = [
    pytest.param(lambda d: d.update(schema="apply-rows/2"), "schema", id="wrong-schema"),
    pytest.param(lambda d: d.pop("date"), "date", id="no-date"),
    pytest.param(lambda d: d["rows"][0].update(decision="skip"), "decision", id="skip-row"),
    pytest.param(lambda d: d["rows"][0].pop("url"), "url", id="missing-field"),
    pytest.param(lambda d: d["rows"][0].update(extra=1), "extra", id="unknown-field"),
    pytest.param(lambda d: d.update(rows="x"), "rows", id="rows-not-list"),
]


@pytest.mark.parametrize("mutate,frag", VALIDATE_CASES)
def test_validate_apply_rows_rejects(root, mutate, frag):
    rdw.table(root, DATE)
    rdw.decide(root, DATE, 1, "apply", "yes")
    rdw.export(root, DATE)
    doc = json.loads((root / rdw.day_dir_rel(DATE) / "apply-rows.json").read_text())
    mutate(doc)
    problems = rdw.validate_apply_rows(doc)
    assert problems and any(frag in p for p in problems)


# --- CLI and writer guard --------------------------------------------------------------

def test_cli_round_trip(root):
    def run(*a):
        return subprocess.run([sys.executable, str(REPO / "tools" / "role_decision_write.py"),
                               "--repo-root", str(root), *a],
                              capture_output=True, text=True, env={"PYTHONIOENCODING": "utf-8",
                                                                   "PATH": "/usr/bin:/bin"})
    assert run("table", "--date", DATE).returncode == 0
    again = run("table", "--date", DATE)
    assert again.returncode == 2 and "already exists" in json.loads(again.stdout)["error"]
    assert run("table", "--date", DATE, "--replace").returncode == 0
    assert run("decide", "--date", DATE, "--row", "1", "--decision", "apply",
               "--words", "yes").returncode == 0
    bad = run("decide", "--date", DATE, "--row", "1", "--decision", "skip", "--words", "no")
    assert bad.returncode == 2 and "supersede" in json.loads(bad.stdout)["error"]
    ex = run("export", "--date", DATE)
    assert ex.returncode == 0 and json.loads(ex.stdout)["apply"] == 1


def test_only_one_writer_names_the_ledger():
    hits = sorted(p.name for p in (REPO / "tools").rglob("*.py")
                  if "data/role-decisions.jsonl" in p.read_text(encoding="utf-8", errors="ignore"))
    assert hits == ["role_decision_write.py"]


# (text the /standup new-roles step must carry): the surface the owner runs daily.
SKILL_CASES = ["role_decision_write.py --repo-root . table --date",
               "role_decision_write.py --repo-root . decide --date",
               "role_decision_write.py --repo-root . export --date",
               "`exists: false` is NOT zero", "`is_stale: true`", "`fetch_failures > 0`",
               "`pending_overflow: true`", "BY KEY",
               "a table for <today> already exists", "Never pass `--replace` once he has seen",
               "--words \"$(cat -- <file:words>)\""]


@pytest.mark.parametrize("text", SKILL_CASES)
def test_standup_step_runs_the_table(text):
    assert text in (REPO / ".claude/skills/standup/SKILL.md").read_text(encoding="utf-8")


def test_standup_no_longer_acks_the_top_five():
    skill = (REPO / ".claude/skills/standup/SKILL.md").read_text(encoding="utf-8")
    assert "role_queue_read.py --repo-root . --ack" not in skill


# --- edges the mutation run found unguarded (rule 4 step 2) ----------------------------

@pytest.mark.parametrize("cmd", ["decide", "export"])
def test_bad_date_refused_on_decide_and_export(root, cmd):
    rdw.table(root, DATE)
    call = (lambda: rdw.decide(root, "2026-02-30", 1, "apply", "yes")) if cmd == "decide" \
        else (lambda: rdw.export(root, "2026-02-30"))
    with pytest.raises(rdw.Refused, match="YYYY-MM-DD, got"):
        call()


# (ledger text before the mark, refused?)
LEDGER_CASES = [
    pytest.param("\n\n", False, id="blank-lines-skipped"),
    pytest.param("[1, 2]\n", True, id="non-object-line-refused"),
    pytest.param('"text"\n', True, id="string-line-refused"),
]


@pytest.mark.parametrize("text,refused", LEDGER_CASES)
def test_ledger_lines(root, text, refused):
    rdw.table(root, DATE)
    p = root / rdw.DECISIONS_REL
    p.write_text(text)
    if refused:
        with pytest.raises(rdw.Refused, match="unreadable"):
            rdw.decide(root, DATE, 1, "apply", "yes")
    else:
        rdw.decide(root, DATE, 1, "apply", "yes")
        assert len(_records(root)) == 1


def test_decide_creates_data_dir(tmp_path):
    _seed(tmp_path, [_role(1)])
    rdw.table(tmp_path, DATE)
    import shutil
    shutil.rmtree(tmp_path / "data")
    rdw.decide(tmp_path, DATE, 1, "apply", "yes")
    assert len(_records(tmp_path)) == 1


def test_decide_returns_ack_counts(root):
    rdw.table(root, DATE)
    out = rdw.decide(root, DATE, 2, "apply", "yes")
    assert (out["acknowledged"], out["remaining"]) == (1, 4)
    assert out["recorded"]["n"] == 2


def test_export_refuses_unknown_decision_in_ledger(root):
    rdw.table(root, DATE)
    rdw.decide(root, DATE, 1, "apply", "yes")
    p = root / rdw.DECISIONS_REL
    p.write_text(p.read_text().replace('"apply"', '"Apply"'))
    with pytest.raises(rdw.Refused, match="Apply"):
        rdw.export(root, DATE)


def test_reach_lines_add_up(root):
    t = rdw.table(root, DATE)
    assert "population 5" in t["reach"] and "included 5" in t["reach"]
    rdw.decide(root, DATE, 1, "apply", "yes")
    rdw.decide(root, DATE, 2, "skip", "no")
    e = rdw.export(root, DATE)
    assert "population 5" in e["reach"] and "included 1" in e["reach"]
    assert "skip 1" in e["reach"] and "unmarked 3" in e["reach"]


def test_empty_cells_render_dash_and_no_empty_also(tmp_path):
    _seed(tmp_path, [_role(1, score=None, location="San Francisco")])
    rdw.table(tmp_path, DATE)
    md = (tmp_path / rdw.day_dir_rel(DATE) / "decision-table.md").read_text()
    row = [x for x in md.splitlines() if x.startswith("| 1 |")][0]
    cells = [c.strip() for c in row.strip("|").split("|")]
    assert cells[3] == "San Francisco"           # no "(also: )" without secondaries
    assert cells[4] == "-" and cells[5] == "-"   # posted pay and score absent


def test_secondary_only_location(tmp_path):
    _seed(tmp_path, [_role(1, location="", secondary_locations=["Remote (US)", "NYC"])])
    rdw.table(tmp_path, DATE)
    md = (tmp_path / rdw.day_dir_rel(DATE) / "decision-table.md").read_text()
    assert "| Remote (US); NYC |" in md


def test_failed_write_leaves_no_temp_file(root, monkeypatch):
    def boom(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(rdw.os, "replace", boom)
    with pytest.raises(OSError):
        rdw.table(root, DATE)
    out_dir = root / rdw.day_dir_rel(DATE)
    assert [p.name for p in out_dir.iterdir()] == []


# (document, problem fragment)
SHAPE_CASES = [
    pytest.param([], "not an object", id="doc-is-list"),
    pytest.param({"schema": "apply-rows/1", "date": DATE, "rows": ["x"]}, "row 0: not an object",
                 id="row-is-string"),
    pytest.param({"schema": "apply-rows/1", "date": DATE, "rows": ["x", "y"]}, "row 1: not an object",
                 id="second-row-checked-too"),
]


@pytest.mark.parametrize("doc,frag", SHAPE_CASES)
def test_validate_shapes(doc, frag):
    assert any(frag in p for p in rdw.validate_apply_rows(doc))


# --- Codex r1 F1: a table rewrite interleaved with decide (org ruling: fix, 2026-12-09) ---

def test_table_rewrite_and_decide_are_serialized(root, monkeypatch):
    """The reproduction: a second table run pauses inside its queue read while decide marks
    row 1. Before the fix the mark landed, the paused table then froze the shortened queue
    (old row 2 became row 1) and export sent the mark with the wrong role. Now decide waits
    for the table run to finish and marks the row the finished table holds."""
    import threading
    rdw.table(root, DATE)
    real_read = rdw.read_queue
    entered, release = threading.Event(), threading.Event()

    def paused_read(*a, **k):
        out = real_read(*a, **k)
        entered.set()
        release.wait(5)
        return out
    monkeypatch.setattr(rdw, "read_queue", paused_read)
    errors = []
    t_table = threading.Thread(target=lambda: rdw.table(root, DATE, replace=True))
    t_table.start()
    assert entered.wait(5)

    def mark():
        try:
            rdw.decide(root, DATE, 1, "apply", "apply, strong fit")
        except Exception as exc:  # pragma: no cover - reported below
            errors.append(exc)
    t_decide = threading.Thread(target=mark)
    t_decide.start()
    t_decide.join(0.5)
    assert t_decide.is_alive(), "decide must wait for the table run holding the lock"
    release.set()
    t_table.join(5)
    t_decide.join(5)
    assert not errors
    rec = _records(root)[0]
    frozen = json.loads((root / rdw.day_dir_rel(DATE) / "decision-table.json").read_text())
    assert frozen["rows"][0]["role_key"] == rec["role_key"]
    rdw.export(root, DATE)
    doc = json.loads((root / rdw.day_dir_rel(DATE) / "apply-rows.json").read_text())
    assert [r["url"] for r in doc["rows"]] == [rec["role_key"]]


def test_export_refuses_a_mark_whose_role_left_its_row(root):
    rdw.table(root, DATE)
    rdw.decide(root, DATE, 1, "apply", "yes")
    p = root / rdw.day_dir_rel(DATE) / "decision-table.json"
    frozen = json.loads(p.read_text())
    frozen["rows"][0]["role_key"] = "https://jobs.example/other"
    p.write_text(json.dumps(frozen))
    with pytest.raises(rdw.Refused, match="table changed under the mark"):
        rdw.export(root, DATE)
    assert not (root / rdw.day_dir_rel(DATE) / "apply-rows.json").exists()


@pytest.mark.parametrize("cmd", ["decide", "export"])
def test_replace_is_a_table_only_flag(root, cmd, monkeypatch):
    rdw.table(root, DATE)
    extra = ["--row", "1", "--decision", "apply", "--words", "yes"] if cmd == "decide" else []
    monkeypatch.setattr(sys, "argv", ["role_decision_write.py", "--repo-root", str(root), cmd,
                                      "--date", DATE, *extra, "--replace"])
    with pytest.raises(SystemExit) as exc:
        rdw.main()
    assert exc.value.code == 2
    assert _records(root) == []
