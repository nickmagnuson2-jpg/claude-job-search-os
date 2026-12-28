"""attention.py aggregates every review queue that currently dead-ends.

WHY. Measured 2026-08-13: four producers write review-gated items and none is consumed on a
cadence. The weekly promotion scan writes memory/promotion-backlog.md (in a directory 94% of
which has never been read) and files a Low-priority todo (where PARKED items from May still
sit). data/inbox.md holds 157 live items and grows ~158 lines/day. The queues work; the
surface does not exist.

The two properties these tests exist to protect, both learned the hard way today:

1. **A skipped queue must be loud.** A missing source file that silently drops out of the
   report turns "nothing needs attention" into a lie. Every skip is counted and named.
2. **Every count carries its denominator.** A bare "12" is not a finding. This is the
   CLAUDE.md scope hard rule applied to the tool's own output.

Read-only by construction: it takes no lock because it never writes, so it cannot corrupt
data/inbox.md while a parallel drain session holds it.
"""
import json
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "tools" / "attention.py"


def run(repo_root, expect=0):
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--repo-root", str(repo_root),
         "--memory-dir", str(Path(repo_root) / "memory"), "--json"],
        capture_output=True, text=True)
    assert proc.returncode == expect, f"rc={proc.returncode}\n{proc.stdout}\n{proc.stderr}"
    return json.loads(proc.stdout)


def make_repo(tmp_path, todos=None, inbox=None):
    (tmp_path / "data").mkdir(parents=True, exist_ok=True)
    (tmp_path / "tools").mkdir(parents=True, exist_ok=True)
    if todos is not None:
        (tmp_path / "data" / "job-todos.md").write_text(todos, encoding="utf-8")
    if inbox is not None:
        (tmp_path / "data" / "inbox.md").write_text(inbox, encoding="utf-8")
    return tmp_path


TODOS = """# Job To-Dos

## Active

| Task | Priority | Due | Status | Notes |
| --- | --- | --- | --- | --- |
| Overdue high thing | High | 2026-01-01 | Pending | x |
| Overdue med thing | Med | 2026-02-01 | Pending | x |
| No due date | Low | — | Pending | x |
| Already done | High | 2026-01-01 | Done | x |
"""

INBOX = """# Inbox

## 2026-08-01 | Capture one
body

## 2026-08-02 | Capture two
body
"""


def test_every_queue_reports_a_denominator(tmp_path):
    """A bare count is not a finding -- the CLAUDE.md scope rule, applied to this tool."""
    r = run(make_repo(tmp_path, todos=TODOS, inbox=INBOX))
    assert r["queues"], "no queues reported"
    for q in r["queues"]:
        assert "count" in q and "denominator" in q, q
        assert "status" in q and "source" in q, q


def test_missing_source_is_a_loud_skip_not_a_zero(tmp_path):
    """The failure this tool exists to prevent, one level down: absence reading as all-clear."""
    r = run(make_repo(tmp_path, todos=TODOS))  # no inbox.md
    inbox = [q for q in r["queues"] if q["name"] == "inbox"][0]
    assert inbox["status"] == "SKIPPED", inbox
    assert inbox["reason"], "a skip with no reason is unauditable"
    assert inbox["count"] is None, "a skipped queue must NOT report 0"
    assert r["skipped_count"] >= 1
    assert r["complete"] is False, "a report with a skipped queue is not complete"


def test_all_sources_present_reports_complete(tmp_path):
    r = run(make_repo(tmp_path, todos=TODOS, inbox=INBOX))
    todos = [q for q in r["queues"] if q["name"] == "todos"][0]
    assert todos["status"] == "ok"
    assert todos["count"] == 2, "two overdue Pending rows; Done and no-due excluded"
    assert todos["denominator"] == 4, "denominator is all Active data rows"


def test_inbox_count_uses_the_census_not_a_naive_scan(tmp_path):
    """A naive '## ' scan miscounts: a long HTML comment hides headers. Census is the oracle."""
    hidden = INBOX + "\n<!--\n## 2026-08-03 | Hidden in a comment\n-->\n"
    r = run(make_repo(tmp_path, todos=TODOS, inbox=hidden))
    inbox = [q for q in r["queues"] if q["name"] == "inbox"][0]
    assert inbox["count"] == 2, f"commented header must not count: {inbox}"


def test_is_read_only(tmp_path):
    """It must be safe to run while a parallel session holds data/inbox.md."""
    repo = make_repo(tmp_path, todos=TODOS, inbox=INBOX)
    before = {p: p.read_bytes() for p in (repo / "data").glob("*.md")}
    run(repo)
    for p, b in before.items():
        assert p.read_bytes() == b, f"{p} was modified by a read-only tool"


def test_empty_repo_does_not_claim_all_clear(tmp_path):
    """Zero queues readable must never render as 'nothing needs attention'."""
    r = run(make_repo(tmp_path))
    assert r["complete"] is False
    assert r["skipped_count"] == len(r["queues"])
    assert r["total_open"] is None, "an all-skipped run has no meaningful total"


def test_a_low_coverage_promotion_scan_is_an_unread_queue_not_a_short_one(tmp_path, monkeypatch):
    """Review 309: the scan prints a full report at exit 3, and its partial due_count
    was reported as the queue depth."""
    sys.path.insert(0, str(SCRIPT.parent))
    import attention
    mem = tmp_path / "memory"
    mem.mkdir()
    low = {"status": "LOW_COVERAGE", "due_count": 1,
           "reason": "the scan can see 10.0% of feedback rules (3 of 30); the floor is 95.0%",
           "schema_coverage": {"feedback_visible": 3}}
    monkeypatch.setattr(attention, "_run_json", lambda argv, cwd: (low, None))
    q = attention.queue_promotion(tmp_path, mem)
    assert q["status"] == "SKIPPED" and q["count"] is None
    assert "10.0% of feedback rules" in q["reason"]
    monkeypatch.setattr(attention, "_run_json",
                        lambda argv, cwd: ({"status": "ODD", "due_count": 4}, None))
    assert attention.queue_promotion(tmp_path, mem)["reason"] == "scan status 'ODD'"
    ok = {"status": "ok", "due_count": 7, "not_due_count": 2, "gate_no_number_count": 1,
          "schema_coverage": {"feedback_visible": 30}, "promotion_candidates": []}
    monkeypatch.setattr(attention, "_run_json", lambda argv, cwd: (ok, None))
    q = attention.queue_promotion(tmp_path, mem)
    assert (q["status"], q["count"], q["denominator"]) == ("ok", 7, 30)
    assert q["detail"]["not_due"] == 2 and q["detail"]["gate_no_number"] == 1


PIPELINE_HEADER = ("| Company | Role | Stage | Date Updated | Next Action | CV Used | Notes | URL |\n"
                   "| --- | --- | --- | --- | --- | --- | --- | --- |\n")
PIPELINE_ROW = "| Acme | Analyst | Applied | 2026-01-01 | - | - | - | - |\n"


def _pipeline(tmp_path, text):
    repo = make_repo(tmp_path)
    (repo / "data" / "job-pipeline.md").write_text("# Pipeline\n\n" + text, encoding="utf-8")
    return [q for q in run(repo)["queues"] if q["name"] == "pipeline"][0]


@pytest.mark.parametrize("header", [
    PIPELINE_HEADER.replace("Role | Stage", "Stage | Role"),
    PIPELINE_HEADER.replace("Date Updated", "Updated"),
    PIPELINE_HEADER.replace(" Notes |", ""),
])
def test_a_pipeline_the_staleness_tool_refuses_is_skipped_not_zero(tmp_path, header):
    """pipeline_staleness.py prints valid JSON with status error on schema drift; that was
    read as a pipeline with nothing stalled."""
    q = _pipeline(tmp_path, header + PIPELINE_ROW)
    assert q["status"] == "SKIPPED" and q["count"] is None, q
    assert q["reason"].startswith("Schema drift detected"), q


@pytest.mark.parametrize("rows,count,denominator", [("", 0, 0), (PIPELINE_ROW, 1, 1)])
def test_a_readable_pipeline_still_reports_its_counts(tmp_path, rows, count, denominator):
    q = _pipeline(tmp_path, PIPELINE_HEADER + rows)
    assert (q["status"], q["count"], q["denominator"]) == ("ok", count, denominator)
    # The age comes from the staleness tool's own field; a wrong name read as "no age".
    assert (q["oldest_age_days"] or 0) >= 300 * count and (q["oldest_age_days"] is None) == (count == 0)


def _queue(name, tmp_path, payload, monkeypatch):
    sys.path.insert(0, str(SCRIPT.parent))
    import attention
    repo = make_repo(tmp_path, inbox=INBOX)
    (repo / "data" / "job-pipeline.md").write_text("x", encoding="utf-8")
    (repo / "memory").mkdir()
    monkeypatch.setattr(attention, "_run_json", lambda argv, cwd: (payload, None))
    if name == "promotion":
        return attention.queue_promotion(repo, repo / "memory")
    if name == "pipeline":
        return attention.queue_pipeline(repo, date(2026, 3, 1))
    return getattr(attention, f"queue_{name}")(repo)


@pytest.mark.parametrize("name", ["inbox", "promotion", "pipeline"])
@pytest.mark.parametrize("payload", [
    {"status": "error", "code": "schema_drift", "message": "drifted"},
    {"status": "error"},
    {"status": "ok"},
    {},
])
def test_a_sibling_payload_without_a_count_is_an_unread_queue(name, payload, tmp_path,
                                                              monkeypatch):
    """One rule for every queue read from another tool: a refusal, or a payload that lacks
    the number, is a skip. It is never a count and never a crash of the whole report."""
    q = _queue(name, tmp_path, payload, monkeypatch)
    assert q["status"] == "SKIPPED" and q["count"] is None and q["reason"], q


@pytest.mark.parametrize("payload,reason", [
    ({"status": "error", "code": "schema_drift", "message": "drifted"}, "drifted"),
    ({"status": "error", "code": "schema_drift"}, "schema_drift"),
    ({}, "staleness payload has no stalled_entries list"),
    # A refusal stays a refusal when the payload also carries the rows it did read.
    ({"status": "error", "message": "partial", "stalled_entries": [], "active_entries": []},
     "partial"),
])
def test_a_skipped_pipeline_names_the_best_reason_it_was_given(payload, reason, tmp_path, monkeypatch):
    q = _queue("pipeline", tmp_path, payload, monkeypatch)
    assert (q["status"], q["count"], q["reason"]) == ("SKIPPED", None, reason)


@pytest.mark.parametrize("today", ["2026-01-31", "2026-03-01"])
def test_the_pipeline_age_is_counted_from_the_report_day(tmp_path, today):
    """The queue asked pipeline_staleness.py without a day, so it used the calendar day while
    the report used its own; after midnight the two differ. The second row shows that the
    oldest age is taken."""
    repo = make_repo(tmp_path)
    (repo / "data" / "job-pipeline.md").write_text(
        "# Pipeline\n\n" + PIPELINE_HEADER + PIPELINE_ROW.replace("2026-01-01", "2026-01-11")
        + PIPELINE_ROW.replace("Acme", "Example Co"), encoding="utf-8")
    p = subprocess.run([sys.executable, str(SCRIPT), "--repo-root", str(repo), "--memory-dir",
                        str(repo / "memory"), "--json", "--today", today],
                       capture_output=True, text=True, check=True)
    q = [q for q in json.loads(p.stdout)["queues"] if q["name"] == "pipeline"][0]
    sibling = subprocess.run([sys.executable, str(SCRIPT.with_name("pipeline_staleness.py")),
                              "--repo-root", str(repo), "--target-date", today],
                             capture_output=True, text=True, check=True)
    ages = [e["days_since_update"] for e in json.loads(sibling.stdout)["stalled_entries"]]
    assert len(set(ages)) == 2 and q["count"] == 2
    assert q["oldest_age_days"] == max(ages) == (date.fromisoformat(today) - date(2026, 1, 1)).days


@pytest.mark.parametrize("stdout,code,payload,error", [
    ('{"status": "ok", "n": 1}', 0, {"status": "ok", "n": 1}, None),
    ('{"n": 1}', 0, {"n": 1}, None),
    # A refusal that names itself reaches the queue, which reports its reason.
    ('{"status": "error", "message": "m"}', 1, {"status": "error", "message": "m"}, None),
    ('{"status": "LOW_COVERAGE"}', 3, {"status": "LOW_COVERAGE"}, None),
    # A failed run that calls itself ok, or says nothing, is not a result.
    ('{"status": "ok", "n": 1}', 1, None, "sib.py exited 1 without a reason"),
    ('{"n": 1}', 2, None, "sib.py exited 2 without a reason"),
    ("", 1, None, "sib.py produced no output (rc=1)"),
    ("", 0, None, "sib.py produced no output (rc=0)"),
    ("oops", 0, None, "sib.py output was not JSON (rc=0)"),
    # JSON that is not an object crashed the whole report.
    ("[1]", 0, None, "sib.py output was not a JSON object (rc=0)"),
    ("null", 0, None, "sib.py output was not a JSON object (rc=0)"),
    ("3", 1, None, "sib.py output was not a JSON object (rc=1)"),
])
def test_a_sibling_run_is_a_payload_or_a_reason(tmp_path, stdout, code, payload, error):
    sys.path.insert(0, str(SCRIPT.parent))
    import attention
    sib = tmp_path / "sib.py"
    sib.write_text(f"print({stdout!r})\nraise SystemExit({code})\n", encoding="utf-8")
    assert attention._run_json([str(sib)], tmp_path) == (payload, error)


def _report(*queues):
    qs = [{"name": f"q{i}", "status": "ok", "count": c, "denominator": d,
           "oldest_age_days": None, "detail": None} for i, (c, d) in enumerate(queues)]
    return {"date": "2026-01-07", "complete": True, "skipped_count": 0, "queues": qs,
            "total_open": sum(c for c, _ in queues) if queues else None}


@pytest.mark.parametrize("queues,line", [
    ([(2, 5), (1, 3)], "  total open: 3 (scope: entries of the 2 readable queues | population 8"
                       " | included 3 | excluded: not open 5)"),
    ([(2, 2)], "  total open: 2 (scope: entries of the 1 readable queues | population 2"
               " | included 2 | excluded: not open 0)"),
    # A queue without a usable population: the total stands alone, and the report goes on.
    ([(2, None), (1, 3)], "  total open: 3 (population unknown)"),
    ([(4, 3)], "  total open: 4 (population unknown)"),
    ([], "  total open: UNKNOWN (no queue was readable)"),
])
def test_the_total_names_its_population(queues, line):
    sys.path.insert(0, str(SCRIPT.parent))
    import attention
    assert attention.render(_report(*queues)).splitlines()[-1] == line


def test_the_tool_has_no_count_report_exemption():
    allow = json.loads((SCRIPT.parent / "count-report-allow.json").read_text(encoding="utf-8"))
    assert "tools/attention.py" not in allow
