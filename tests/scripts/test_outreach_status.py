"""W1 — send-state derives from data/outreach-log.md, split sent/delivered, per-artifact.

The defect these lock down: a prep doc asserted "CV already sent, do
not re-offer it" on the sole basis that a draft file existed under output/. The CV had
bounced and was never delivered. The suppressive half is the damaging half — it told
Nick not to fix it.

Two regressions matter more than the rest and are called out by name below:
  * test_bounce_regression          — transmission is not receipt
  * test_artifact_scope_regression  — receipt is per-artifact, not per-recipient

Identities here are placeholders only (Jane Doe / John Smith / Jane Smith / Robin /
Acme Corp / Northwind Inc). This file is public.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import FIXTURES_DIR, run_script_raw, write_fixture

SAMPLE = FIXTURES_DIR / "w1" / "outreach-log-sample.md"

HEADER = """\
# Outreach Log

> Manual edits are fine. Status values: `Drafted` | `Sent` | `Replied` | `No reply` | `Bounced` | `Delivered` | `Delivery unknown`

| Date | Skill | Channel | Recipient | Company | Subject / Summary | Status |
| --- | --- | --- | --- | --- | --- | --- |
"""


def make_log(tmp_path: Path, rows: list[str], name: str = "log.md") -> Path:
    """Build a minimal log whose table shape matches the live file."""
    return write_fixture(tmp_path, name, HEADER + "".join(r.rstrip() + "\n" for r in rows))


def query(*args) -> tuple[int, dict]:
    proc = run_script_raw("outreach_status.py", *args)
    assert proc.stdout.strip(), f"no stdout; stderr={proc.stderr}"
    return proc.returncode, json.loads(proc.stdout)


# --------------------------------------------------------------- core state


def test_drafted_only_is_not_sent(tmp_path):
    log = make_log(tmp_path, [
        "| 2026-01-05 | cold-outreach | email | Jane Doe | Acme Corp | Draft only, nothing attached | Drafted |",
    ])
    code, out = query("--recipient", "Jane Doe", "--log", log)
    assert code == 0
    assert out["sent"] is False
    assert out["delivered"] == "unknown"


def test_sent_only_awaits_reply(tmp_path):
    log = make_log(tmp_path, [
        "| 2026-01-05 | cold-outreach | email | Jane Doe | Acme Corp | Cold intro | Sent |",
    ])
    code, out = query("--recipient", "Jane Doe", "--log", log)
    assert code == 0
    assert (out["sent"], out["delivered"], out["awaiting_reply"]) == (True, "unknown", True)


def test_replied_on_cv_row_is_delivered(tmp_path):
    log = make_log(tmp_path, [
        "| 2026-01-20 | follow-up | email | Jane Doe | Acme Corp | Tailored CV attached (012026-placeholder.pdf) | Replied |",
    ])
    code, out = query("--recipient", "Jane Doe", "--artifact", "cv", "--log", log)
    assert code == 0
    assert out["delivered"] is True
    assert out["artifact"] == "cv"


def test_no_reply_still_counts_as_sent(tmp_path):
    """OQ1: `No reply` is a transmission with no receipt evidence — never a suppression."""
    log = make_log(tmp_path, [
        "| 2026-01-05 | cold-outreach | email | Jane Doe | Acme Corp | Cold intro | No reply |",
    ])
    code, out = query("--recipient", "Jane Doe", "--log", log)
    assert code == 0
    assert (out["sent"], out["delivered"], out["awaiting_reply"]) == (True, "unknown", True)


def test_bounce_regression(tmp_path):
    """THE regression: sent is true, delivered is false. A bounce is still a transmission."""
    log = make_log(tmp_path, [
        "| 2026-02-16 | follow-up | email | Jane Doe | Acme Corp | CV attached (021626-placeholder.pdf) | Sent |",
        "| 2026-02-19 | follow-up | email | Jane Doe | Acme Corp | CV attached (021626-placeholder.pdf) - address bounced | Bounced |",
    ])
    code, out = query("--recipient", "Jane Doe", "--artifact", "cv", "--log", log)
    assert code == 0
    assert out["sent"] is True
    assert out["delivered"] is False, "a bounced CV must never read as delivered"


def test_monotonic_not_latest_wins(tmp_path):
    """A later Drafted row does not un-send an earlier Sent row."""
    log = make_log(tmp_path, [
        "| 2026-01-01 | cold-outreach | email | Jane Doe | Acme Corp | Cold intro | Sent |",
        "| 2026-01-05 | follow-up | email | Jane Doe | Acme Corp | Second note, still drafting | Drafted |",
    ])
    code, out = query("--recipient", "Jane Doe", "--log", log)
    assert code == 0
    assert out["sent"] is True


def test_same_date_tie_resolves_to_file_order(tmp_path):
    log = make_log(tmp_path, [
        "| 2026-02-02 | cold-outreach | email | John Smith | Northwind Inc | Cold note re: the ops role | Sent |",
        "| 2026-02-02 | follow-up | email | John Smith | Northwind Inc | Same-day bump on the ops role | No reply |",
    ])
    code, out = query("--recipient", "John Smith", "--log", log)
    assert code == 0
    assert out["latest_status"] == "No reply", "the later row in file order wins the tie"


# --------------------------------------------------------------- resolution


def test_multi_name_cell_resolves_each_person_exactly():
    for name in ("Jane Doe", "John Smith"):
        code, out = query("--recipient", name, "--log", SAMPLE)
        assert code == 0, name
        assert out["resolution"] == "exact", name
        joint = [r for r in out["matched_rows"] if "+" in r["recipient"]]
        assert joint, f"{name} should match the joint 'Jane Doe + John Smith' row"


def test_single_token_recipient():
    code, out = query("--recipient", "Robin", "--log", SAMPLE)
    assert code == 0 and out["resolution"] == "exact"

    code, out = query("--recipient", "Robin Jones", "--log", SAMPLE)
    assert code == 0 and out["resolution"] == "not_found", "a two-token query must not claim Robin"


def test_shared_surname_is_ambiguous_never_a_guess():
    code, out = query("--recipient", "Smith", "--log", SAMPLE)
    assert code == 2
    assert out["resolution"] == "ambiguous"
    assert {"john smith", "jane smith"} <= set(out["candidates"])
    assert out["matched_rows"] == [], "an ambiguous query must not report state"


def test_company_filter_tolerates_company_drift():
    """`Acme Corp (Northwind Inc)` and `Acme Corp` are the same company for filtering."""
    code, out = query("--recipient", "Jane Doe", "--company", "acme", "--log", SAMPLE)
    assert code == 0
    companies = {r["company"] for r in out["matched_rows"]}
    assert "Acme Corp" in companies and "Acme Corp (Northwind Inc)" in companies


def test_as_of_before_only_row_is_not_found():
    code, out = query("--recipient", "Robin", "--as-of", "2026-02-01", "--log", SAMPLE)
    assert code == 0
    assert out["resolution"] == "not_found"
    assert out["sent"] is False


# --------------------------------------------------------------- artifact scope


def test_artifact_scope_regression(tmp_path):
    """THE second regression: a Replied on an UNRELATED thread must not deliver the CV."""
    log = make_log(tmp_path, [
        "| 2026-01-12 | follow-up | email | Jane Doe | Acme Corp | Scheduling thread, nothing attached | Replied |",
        "| 2026-01-20 | follow-up | email | Jane Doe | Acme Corp | Tailored CV attached (012026-placeholder.pdf) | Sent |",
    ])
    code, scoped = query("--recipient", "Jane Doe", "--artifact", "cv", "--log", log)
    assert code == 0
    assert scoped["delivered"] == "unknown", "the reply was on a different thread"

    code, bare = query("--recipient", "Jane Doe", "--log", log)
    assert code == 0
    assert bare["delivered"] == "unknown"


def test_no_artifact_can_never_report_delivered(tmp_path):
    """A recipient-level query must never license an artifact-level suppression."""
    log = make_log(tmp_path, [
        "| 2026-01-20 | follow-up | email | Jane Doe | Acme Corp | CV attached (012026-placeholder.pdf) | Delivered |",
    ])
    code, out = query("--recipient", "Jane Doe", "--log", log)
    assert code == 0
    assert out["artifact"] == "none"
    assert out["delivered"] == "unknown"


def test_named_but_not_sent_is_not_receipt_evidence(tmp_path):
    """Live-data regression: an OFFERED CV on a Replied row is not a delivered CV.

    Found on 2026-08-12 by running --validate-local against the real log, where this
    shape returned delivered:true and re-authorized the historical claim. The rows below
    are invented to reproduce the shape — the real cells are private — but they keep the
    two negative markers ("offered", "promised") that do the actual work.
    """
    log = make_log(tmp_path, [
        "| 2026-02-03 | cold-outreach | email | Jane Doe | Acme Corp | Intro call scheduling; offered to send a CV if useful | Replied |",
        "| 2026-02-11 | follow-up | email | John Smith | Acme Corp | Notes from the call; CV promised once the role is posted | Replied |",
    ])
    for name in ("Jane Doe", "John Smith"):
        code, out = query("--recipient", name, "--artifact", "cv", "--log", log)
        assert code == 0, name
        assert out["delivered"] == "unknown", f"{name}: naming an artifact is not sending it"


def test_unknown_artifact_token_lists_the_valid_set(tmp_path):
    log = make_log(tmp_path, [
        "| 2026-01-05 | cold-outreach | email | Jane Doe | Acme Corp | Cold intro | Sent |",
    ])
    proc = run_script_raw("outreach_status.py", "--recipient", "Jane Doe",
                          "--artifact", "hologram", "--log", log)
    assert proc.returncode == 4
    out = json.loads(proc.stdout)
    assert "cv" in out["valid_tokens"] and "cover-letter" in out["valid_tokens"]


# --------------------------------------------------------------- hygiene


def test_unrecognized_status_is_never_silently_coerced(tmp_path):
    log = make_log(tmp_path, [
        "| 2026-01-05 | cold-outreach | email | Jane Doe | Acme Corp | Cold intro | Ghosted |",
    ])
    code, out = query("--recipient", "Jane Doe", "--log", log)
    assert code == 3
    assert out["unrecognized_statuses"] == ["Ghosted"]
    assert out["sent"] is False, "an unrecognized status must not count as sent"


def test_stamp_matches_the_frozen_v2_format(tmp_path):
    log = make_log(tmp_path, [
        "| 2026-01-20 | follow-up | email | Jane Doe | Acme Corp | CV attached (012026-placeholder.pdf) | Replied |",
    ])
    proc = run_script_raw("outreach_status.py", "--recipient", "Jane Doe",
                          "--artifact", "cv", "--as-of", "2026-02-01",
                          "--stamp", "--log", log)
    assert proc.returncode == 0
    assert re.fullmatch(
        r"<!-- outreach_status: recipient=jane doe artifact=cv "
        r"delivered=true as_of=2026-02-01 tool_version=2 -->",
        proc.stdout.strip(),
    ), proc.stdout


# --------------------------------------------------------------- writer


def test_set_status_round_trip(tmp_path):
    log = make_log(tmp_path, [
        "| 2026-02-16 | follow-up | email | Jane Doe | Acme Corp | CV attached (021626-placeholder.pdf) | Sent |",
        "| 2026-02-17 | follow-up | email | John Smith | Northwind Inc | Unrelated thread | Sent |",
    ])
    before = log.read_text(encoding="utf-8")

    code, out = query("--set-status", "--recipient", "Jane Doe", "--date", "2026-02-16",
                      "--artifact", "cv", "--status", "Bounced", "--log", log)
    assert code == 0, out
    assert out["ok"] is True and out["before"] == "Sent" and out["after"] == "Bounced"

    after = log.read_text(encoding="utf-8")
    assert len(before.splitlines()) == len(after.splitlines()), "line count must not change"
    changed = [i for i, (a, b) in enumerate(zip(before.splitlines(), after.splitlines())) if a != b]
    assert len(changed) == 1, f"exactly one line may change, got {changed}"

    code, out = query("--recipient", "Jane Doe", "--artifact", "cv", "--log", log)
    assert code == 0
    assert out["delivered"] is False


def test_set_status_refuses_an_ambiguous_target(tmp_path):
    log = make_log(tmp_path, [
        "| 2026-02-16 | follow-up | email | Jane Doe | Acme Corp | CV attached (a.pdf) | Sent |",
        "| 2026-02-16 | follow-up | email | Jane Doe | Acme Corp | CV attached again (b.pdf) | Sent |",
    ])
    before = log.read_bytes()

    code, out = query("--set-status", "--recipient", "Jane Doe", "--date", "2026-02-16",
                      "--artifact", "cv", "--status", "Bounced", "--log", log)
    assert code == 2
    assert out["ok"] is False and len(out["candidates"]) == 2
    assert log.read_bytes() == before, "an ambiguous write must leave the file byte-identical"


def test_set_status_without_artifact_addresses_the_row_by_recipient_and_date(tmp_path):
    """A plain LinkedIn DM carries no artifact. Marking it Replied must not require one."""
    log = make_log(tmp_path, [
        "| 2026-10-21 | cold-outreach | linkedin | Jane Doe | Acme Corp | Peer DM, compare notes | Sent |",
        "| 2026-10-21 | cold-outreach | linkedin | John Smith | Northwind Inc | Peer DM | Sent |",
        "| 2026-10-20 | cold-outreach | linkedin | Jane Doe | Acme Corp | Earlier connect note | Sent |",
    ])
    before = log.read_text(encoding="utf-8").splitlines()

    code, out = query("--set-status", "--recipient", "Jane Doe", "--date", "2026-10-21",
                      "--status", "Replied", "--log", log)
    assert code == 0, out
    assert out["ok"] is True and out["before"] == "Sent" and out["after"] == "Replied"

    after = log.read_text(encoding="utf-8").splitlines()
    changed = [i for i, (a, b) in enumerate(zip(before, after)) if a != b]
    assert len(changed) == 1, f"exactly one line may change, got {changed}"
    assert "Jane Doe" in after[changed[0]] and "2026-10-21" in after[changed[0]]
    assert after[changed[0]].rstrip().endswith("| Replied |")


def test_set_status_without_artifact_refuses_two_rows_on_the_same_date(tmp_path):
    log = make_log(tmp_path, [
        "| 2026-10-21 | cold-outreach | linkedin | Jane Doe | Acme Corp | Connect note | Sent |",
        "| 2026-10-21 | follow-up | email | Jane Doe | Acme Corp | CV attached (a.pdf) | Sent |",
    ])
    before = log.read_bytes()

    code, out = query("--set-status", "--recipient", "Jane Doe", "--date", "2026-10-21",
                      "--status", "Replied", "--log", log)
    assert code == 2
    assert out["ok"] is False and len(out["candidates"]) == 2
    assert "--artifact" in out["reason"], "the refusal must say how to disambiguate"
    assert log.read_bytes() == before, "an ambiguous write must leave the file byte-identical"


def test_set_status_with_no_row_on_that_date_writes_nothing(tmp_path):
    log = make_log(tmp_path, [
        "| 2026-10-20 | cold-outreach | linkedin | Jane Doe | Acme Corp | Connect note | Sent |",
    ])
    before = log.read_bytes()

    code, out = query("--set-status", "--recipient", "Jane Doe", "--date", "2026-10-21",
                      "--status", "Replied", "--log", log)
    assert code == 2 and out["ok"] is False and out["candidates"] == []
    assert "--artifact" not in out["reason"], "no row to narrow, so no --artifact hint"
    assert log.read_bytes() == before


def test_set_status_to_the_current_value_is_a_clean_no_op(tmp_path):
    """Re-applying the status a row already has must succeed without writing, not report
    a failed write. Found 2026-10-21 on the real log: it returned ok:false, rolled_back."""
    log = make_log(tmp_path, [
        # Hand-edited padding: a rewrite would normalize it, so byte identity proves no write.
        "| 2026-10-21 | cold-outreach | linkedin | Jane Doe | Acme Corp | Peer DM |  Replied  |",
    ])
    before = log.read_bytes()

    code, out = query("--set-status", "--recipient", "Jane Doe", "--date", "2026-10-21",
                      "--status", "Replied", "--log", log)
    assert code == 0, out
    assert out["ok"] is True and out["before"] == out["after"] == "Replied"
    assert log.read_bytes() == before


# ------------------------------------------------- latest open row (shared writer)


def test_latest_picks_the_newest_open_row_and_skips_closed_ones(tmp_path):
    log = make_log(tmp_path, [
        "| 2026-10-01 | cold-outreach | email | Jane Doe | Acme Corp | First note | Sent |",
        "| 2026-10-05 | follow-up | email | Jane Doe | Acme Corp | Nudge | Sent |",
        "| 2026-10-09 | follow-up | email | Jane Doe | Acme Corp | Already answered | Replied |",
    ])
    code, out = query("--set-status", "--latest", "--recipient", "Jane Doe",
                      "--status", "Replied", "--log", log)
    assert code == 0, out
    assert out["row"]["date"] == "2026-10-05" and out["before"] == "Sent"
    lines = log.read_text(encoding="utf-8").splitlines()
    assert [l.rstrip().endswith("| Replied |") for l in lines[-3:]] == [False, True, True]


def test_latest_breaks_a_same_date_tie_by_position_since_the_log_is_chronological(tmp_path):
    log = make_log(tmp_path, [
        "| 2026-10-21 | cold-outreach | linkedin | Jane Doe | Acme Corp | Morning DM | Sent |",
        "| 2026-10-21 | follow-up | email | Jane Doe | Acme Corp | Afternoon email | Sent |",
    ])
    code, out = query("--set-status", "--latest", "--recipient", "Jane Doe",
                      "--status", "Replied", "--log", log)
    assert code == 0, out
    assert out["row"]["summary"] == "Afternoon email"


def test_latest_with_no_open_row_writes_nothing(tmp_path):
    log = make_log(tmp_path, [
        "| 2026-10-21 | cold-outreach | linkedin | Jane Doe | Acme Corp | DM | Replied |",
    ])
    before = log.read_bytes()
    code, out = query("--set-status", "--latest", "--recipient", "Jane Doe",
                      "--status", "Replied", "--log", log)
    assert code == 2 and out["ok"] is False
    assert log.read_bytes() == before


def test_latest_and_date_are_mutually_exclusive(tmp_path):
    log = make_log(tmp_path, [
        "| 2026-10-21 | cold-outreach | linkedin | Jane Doe | Acme Corp | DM | Sent |",
    ])
    code, out = query("--set-status", "--latest", "--date", "2026-10-21",
                      "--recipient", "Jane Doe", "--status", "Replied", "--log", log)
    assert code == 2 and "error" in out
    code, out = query("--set-status", "--recipient", "Jane Doe",
                      "--status", "Replied", "--log", log)
    assert code == 2 and "--date" in out["error"], "without --latest, --date is required"


@pytest.mark.parametrize("address", [["--latest"], ["--date", "2026-10-21"]])
def test_set_status_refuses_an_ambiguous_name_on_both_paths(tmp_path, address):
    """The shared matcher refuses rather than guesses; neither row may change."""
    log = make_log(tmp_path, [
        "| 2026-10-21 | cold-outreach | email | Jane Doe | Acme Corp | Note | Sent |",
        "| 2026-10-21 | cold-outreach | email | Mark Doe | Northwind Inc | Note | Sent |",
    ])
    before = log.read_bytes()
    code, out = query("--set-status", *address, "--recipient", "Doe",
                      "--status", "Replied", "--log", log)
    assert code == 2 and out["reason"] == "ambiguous recipient"
    assert out["candidates"] == ["jane doe", "mark doe"]
    assert log.read_bytes() == before


def test_status_cell_write_keeps_the_column_aligned(tmp_path):
    """Only the status cell changes, padded like every other cell."""
    log = make_log(tmp_path, [
        "| 2026-10-21 | cold-outreach | linkedin | Jane Doe | Acme Corp | DM | Sent |",
    ])
    query("--set-status", "--latest", "--recipient", "Jane Doe",
          "--status", "No reply", "--log", log)
    assert log.read_text(encoding="utf-8").splitlines()[-1] == (
        "| 2026-10-21 | cold-outreach | linkedin | Jane Doe | Acme Corp | DM | No reply |")


def _function_calls(path: Path, func: str) -> set[str]:
    """Names of every call made inside one top-level function of a tool."""
    import ast
    tree = ast.parse(path.read_text(encoding="utf-8"))
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == func)
    names = set()
    for node in ast.walk(fn):
        if isinstance(node, ast.Call):
            f = node.func
            names.add(f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", ""))
    return names


@pytest.mark.parametrize("tool,func", [
    ("networking_write.py", "update_outreach_status"),
    ("remember_apply.py", "apply_outreach_reply"),
])
def test_reply_callers_call_set_latest_open_and_no_write_function_directly(tool, func):
    """Regression test for the two copies removed 2026-10-21: each caller must call
    set_latest_open and must make no direct write call in its own body. It inspects only
    that body, so a write moved into a helper would pass; it does not prove that
    write_status is the only writer in tools/."""
    calls = _function_calls(TOOLS / tool, func)
    assert "set_latest_open" in calls, calls
    assert not calls & {"write_text", "write_atomic", "open", "replace"}, calls


def test_no_other_tool_writes_a_status_literal_into_a_cell():
    """Backstop for a copy elsewhere, in the shape both old copies used."""
    writers = sorted(p.name for p in TOOLS.glob("*.py")
                     if STATUS_LITERAL_INTO_CELL.search(p.read_text(encoding="utf-8")))
    assert writers == [], writers


TOOLS = Path(__file__).resolve().parents[2] / "tools"
STATUS_LITERAL_INTO_CELL = re.compile(
    r"\w+\[\d+\]\s*=\s*f?[\"'][^\"']*\b(Replied|No reply|Bounced|Delivered|Sent)\b")


def test_the_literal_guard_catches_the_old_copies():
    assert STATUS_LITERAL_INTO_CELL.search('    cols[6] = "Replied"\n')
    assert not STATUS_LITERAL_INTO_CELL.search('    cells[7] = f" {new_status} "\n')


# ------------------------------------------------- write_status, called directly


def _parse_text(text, allow_empty=False):
    """The log's rows as the writers address them: structure checked, rows from sends()."""
    w = _writer()
    w.check_structure(text, allow_empty)
    return w.log_records(text)


def _parse_log(path):
    return _parse_text(Path(path).read_text(encoding="utf-8"))


def _writer():
    sys.path.insert(0, str(TOOLS))
    import outreach_status
    return outreach_status


def _other_writer_before_replace(monkeypatch, os_, edit, times):
    """Simulate another process writing the log after write_status read it and before it
    replaces it: the dangerous order, where a stale whole-file write would erase the edit."""
    real = os_.tempfile.mkstemp
    calls = {"n": 0}

    def mkstemp(*a, **k):
        if calls["n"] < times:
            calls["n"] += 1
            edit(calls["n"])
        return real(*a, **k)

    monkeypatch.setattr(os_.tempfile, "mkstemp", mkstemp)


def test_write_status_keeps_a_concurrent_edit_to_another_row(tmp_path, monkeypatch):
    os_ = _writer()
    log = make_log(tmp_path, [
        "| 2026-10-21 | cold-outreach | email | Jane Doe | Acme Corp | Note | Sent |",
        "| 2026-10-21 | cold-outreach | email | John Smith | Northwind Inc | Note | Sent |",
    ])

    def bounce_john(_):
        log.write_text(log.read_text(encoding="utf-8").replace(
            "| John Smith | Northwind Inc | Note | Sent |",
            "| John Smith | Northwind Inc | Note | Bounced |"), encoding="utf-8")

    _other_writer_before_replace(monkeypatch, os_, bounce_john, times=1)
    code, out = os_.set_status(log, "Jane Doe", "2026-10-21", None, "Replied")
    assert code == 0, out
    lines = log.read_text(encoding="utf-8").splitlines()
    assert lines[-2].endswith("| Replied |") and lines[-1].endswith("| Bounced |")
    assert list(tmp_path.glob("*.tmp")) == []


def test_write_status_gives_up_when_the_log_keeps_changing(tmp_path, monkeypatch):
    os_ = _writer()
    log = make_log(tmp_path, [
        "| 2026-10-21 | cold-outreach | email | Jane Doe | Acme Corp | Note | Sent |",
    ])

    def append_row(n):
        with log.open("a", encoding="utf-8") as fh:
            fh.write(f"| 2026-10-2{n} | follow-up | email | John Smith | Northwind Inc | Row {n} | Sent |\n")

    _other_writer_before_replace(monkeypatch, os_, append_row, times=99)
    code, out = os_.set_latest_open(log, "Jane Doe", "Replied")
    assert code == 1 and out["ok"] is False and "changed" in out["reason"]
    text = log.read_text(encoding="utf-8")
    assert "| Jane Doe | Acme Corp | Note | Sent |" in text, "our write must not land"
    assert text.count("| John Smith |") == os_.WRITE_ATTEMPTS, "every other write is kept"
    assert list(tmp_path.glob("*.tmp")) == []


def test_bare_validate_local_parses():
    """--validate-local must be a valid zero-argument invocation (no argparse exit 2)."""
    proc = run_script_raw("outreach_status.py", "--validate-local")
    assert proc.returncode != 2, proc.stderr
    payload = json.loads(proc.stdout)
    assert "status" in payload
    if payload["status"] == "NO_CASES":
        assert proc.returncode == 3 and "absent" in payload["reason"]
    else:
        assert payload["status"] == "PASS" and proc.returncode == 0, payload


# --- No cases is a failure, not a skip (2026-10-13) ---------------------------

def _validate_local_in(cwd):
    import subprocess as _sp
    import sys as _sys
    from pathlib import Path as _P
    script = _P(__file__).resolve().parents[2] / "tools" / "outreach_status.py"
    r = _sp.run([_sys.executable, str(script), "--validate-local"], cwd=str(cwd),
                capture_output=True, text=True)
    return r.returncode, json.loads(r.stdout)


def test_validate_local_with_no_validators_file_is_exit_3(tmp_path):
    code, payload = _validate_local_in(tmp_path)
    assert code == 3 and payload["status"] == "NO_CASES" and "absent" in payload["reason"]


def test_validate_local_with_a_file_holding_no_cases_for_this_tool_is_exit_3(tmp_path):
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / ".local-validators.json").write_text(
        json.dumps({"other": [{"x": 1}], "w1": []}), encoding="utf-8")
    code, payload = _validate_local_in(tmp_path)
    assert code == 3 and payload["status"] == "NO_CASES"
    assert "no 'w1' cases" in payload["reason"]


def test_validate_local_with_a_case_runs_it_instead_of_reporting_no_cases(tmp_path):
    """Hermetic: the case points at something that is not there, so it must FAIL. What
    matters is that a file WITH cases is judged, and a broken case is exit 1, not 3."""
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / ".local-validators.json").write_text(
        json.dumps({"w1": [{"recipient": "Casey Doe", "expect": {"state": "replied"}}]}), encoding="utf-8")
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "outreach-log.md").write_text(
        "# Outreach Log\n\n| Date | Skill | Channel | Recipient | Company | Subject / Summary "
        "| Status |\n|---|---|---|---|---|---|---|\n"
        "| 2026-09-01 | follow-up | email | Jordan Sample | Acme | subj | Sent |\n",
        encoding="utf-8")
    code, payload = _validate_local_in(tmp_path)
    assert payload["status"] == "FAIL" and code == 1, payload
    assert len(payload["results"]) == 1 and payload["results"][0]["pass"] is False


# --- The eighth column, Artifact (2026-10-26) ---------------------------------

WIDE_HEADER = """\
# Outreach Log

> Manual edits are fine. Status values: `Drafted` | `Sent` | `Replied` | `No reply` | `Bounced` | `Delivered` | `Delivery unknown`

| Date | Skill | Channel | Recipient | Company | Subject / Summary | Status | Artifact |
| --- | --- | --- | --- | --- | --- | --- | --- |
"""

NARROW_ROWS = [
    "| 2026-10-01 | cold-outreach | email | Casey Doe | Acme | Cold intro | Sent |",
    "| 2026-10-03 | follow-up | email | Casey Doe | Acme | Re: intro, CV attached (100326-placeholder.pdf) | Replied |",
    "| 2026-10-04 | cold-outreach | linkedin | Jane Doe | Northwind Inc | DM | No reply |",
    "| 2026-10-05 | draft-email | email | John Smith | Northwind Inc | Draft only | Drafted |",
]


def widen(row: str, artifact: str = "") -> str:
    return row + f" {artifact} |" if artifact else row + " |"


def make_wide_log(tmp_path: Path, rows: list[str], name: str = "wide.md") -> Path:
    return write_fixture(tmp_path, name, WIDE_HEADER + "".join(r.rstrip() + "\n" for r in rows))


def _parse(text: str):
    return _parse_text(text)


def test_eight_column_log_parses_and_reads_the_artifact_cell():
    rows = _parse(WIDE_HEADER + widen(NARROW_ROWS[0], "page:acme.example.com") + "\n"
                  + widen(NARROW_ROWS[1]) + "\n" + widen(NARROW_ROWS[2], "none") + "\n")
    assert [r["artifact"] for r in rows] == ["page:acme.example.com", "", "none"]
    assert [r["status"] for r in rows] == ["Sent", "Replied", "No reply"]
    assert rows[0]["_line"] == 7


def test_seven_column_log_reads_an_empty_artifact():
    rows = _parse(HEADER + "".join(r + "\n" for r in NARROW_ROWS))
    assert [r["artifact"] for r in rows] == ["", "", "", ""]
    assert rows[-1]["status"] == "Drafted"


def test_header_and_separator_are_skipped_before_the_artifact_cell_is_checked():
    """`Artifact` and `---` are not tokens; validating them first raised on every parse."""
    rows = _parse(WIDE_HEADER + widen(NARROW_ROWS[0]) + "\n")
    assert len(rows) == 1


@pytest.mark.parametrize("cell,needle", [
    ("banana:x", "unknown artifact type 'banana'"),
    ("page", "needs a ref"),
])
def test_bad_artifact_cell_is_a_log_error_naming_the_line(cell, needle):
    os_ = _writer()
    with pytest.raises(os_.LogError, match=r"bad Artifact cell at line 7: .*" + re.escape(needle)):
        _parse_text(WIDE_HEADER + widen(NARROW_ROWS[0], cell) + "\n")


@pytest.mark.parametrize("cells", [6, 9])
def test_any_other_width_is_malformed(cells):
    row = "| " + " | ".join(["2026-10-01"] + ["x"] * (cells - 1)) + " |"
    os_ = _writer()
    with pytest.raises(os_.LogError, match=f"{cells} columns, expected 7 or 8"):
        _parse_text(row + "\n")


def test_a_half_migrated_log_is_malformed():
    """Header widened, one row not: fail loudly instead of a mix of recorded and not."""
    os_ = _writer()
    text = WIDE_HEADER + widen(NARROW_ROWS[0]) + "\n" + NARROW_ROWS[1] + "\n"
    with pytest.raises(os_.LogError, match="line 8: 7 columns, the header has 8"):
        _parse_text(text)


def test_cli_query_reads_an_eight_column_log(tmp_path):
    log = make_wide_log(tmp_path, [widen(r) for r in NARROW_ROWS])
    code, out = query("--recipient", "Casey Doe", "--artifact", "cv", "--log", log)
    assert code == 0 and out["delivered"] is True and out["sent"] is True


def test_set_status_on_an_eight_column_log_writes_the_status_cell_not_the_artifact(tmp_path):
    log = make_wide_log(tmp_path, [widen(NARROW_ROWS[0], "page:acme.example.com")])
    code, out = query("--set-status", "--latest", "--recipient", "Casey Doe",
                      "--status", "Replied", "--log", log)
    assert code == 0 and out["before"] == "Sent"
    assert log.read_text(encoding="utf-8").splitlines()[-1] == (
        "| 2026-10-01 | cold-outreach | email | Casey Doe | Acme | Cold intro | Replied "
        "| page:acme.example.com |")


def test_seven_and_eight_column_logs_give_the_same_metric_counts(tmp_path):
    """Parity: the migration adds a cell and must not move a single count."""
    sys.path.insert(0, str(TOOLS))
    import conversations_metric as cm
    import outreach_metrics as om
    from datetime import date
    narrow = make_log(tmp_path, NARROW_ROWS, name="narrow.md")
    wide = make_wide_log(tmp_path, [widen(r, "none") for r in NARROW_ROWS])
    today = date(2026, 10, 6)
    net = tmp_path / "net.md"
    net.write_text("", encoding="utf-8")
    n, w = cm.count_outreach(narrow, today, net), cm.count_outreach(wide, today, net)
    assert n["counts"] == w["counts"]
    assert n["counts"]["7d"] == 3, n  # Drafted is not a send
    n_rows = om.parse_rows(narrow.read_text(encoding="utf-8"))
    w_rows = om.parse_rows(wide.read_text(encoding="utf-8"))
    import outreach_read
    assert ([{k: r[k] for k in outreach_read.COLUMNS} for r in n_rows]
            == [{k: r[k] for k in outreach_read.COLUMNS} for r in w_rows]) and len(n_rows) == 4
    os_ = _writer()
    assert ([{k: r[k] for k in os_.COLUMNS} for r in _parse_log(narrow)]
            == [{k: r[k] for k in os_.COLUMNS} for r in _parse_log(wide)])


# --- --append, the one row writer ---------------------------------------------

APPEND_ARGS = {
    "--date": "2026-10-06", "--skill": "cold-outreach", "--channel": "email",
    "--recipient": "Casey Doe", "--company": "Acme", "--summary": "Playbook page link",
    "--status": "Drafted", "--artifact": "page:acme-playbook.example.com",
}  # Sent is refused on the command line (send_unproven, test_append_with_status_sent...)


def append(log, **overrides):
    args = dict(APPEND_ARGS)
    for key, value in overrides.items():
        flag = "--" + key
        if value is None:
            args.pop(flag)
        else:
            args[flag] = value
    flat = [x for kv in args.items() for x in kv]
    return query("--append", *flat, "--log", log)


def test_append_writes_one_row_at_the_end_and_prints_its_pointer(tmp_path):
    log = make_wide_log(tmp_path, [widen(r) for r in NARROW_ROWS])
    before = log.read_text(encoding="utf-8")
    code, out = append(log)
    assert code == 0 and out["ok"] is True
    lines = log.read_text(encoding="utf-8").splitlines()
    assert lines[-1] == ("| 2026-10-06 | cold-outreach | email | Casey Doe | Acme "
                         "| Playbook page link | Drafted | page:acme-playbook.example.com |")
    assert out["line"] == len(lines) == 11
    assert out["pointer"] == f"{log}:11"
    assert out["row"]["artifact"] == "page:acme-playbook.example.com"
    assert log.read_text(encoding="utf-8").startswith(before)
    assert list(tmp_path.glob("*.tmp")) == []
    rows = _parse_log(log)
    assert rows[-1]["_line"] == 11 and rows[-1]["recipient"] == "Casey Doe"


def test_append_inserts_a_backdated_row_in_date_order(tmp_path):
    log = make_wide_log(tmp_path, [widen(r) for r in NARROW_ROWS])
    code, out = append(log, date="2026-10-03", recipient="Robin")
    assert code == 0 and out["line"] == 9
    lines = log.read_text(encoding="utf-8").splitlines()
    assert lines[7].startswith("| 2026-10-03 | follow-up |"), "same day: after the earlier row"
    assert lines[8].startswith("| 2026-10-03 | cold-outreach | email | Robin |")
    assert lines[9].startswith("| 2026-10-04 |")


def test_append_before_every_row_lands_under_the_separator(tmp_path):
    log = make_wide_log(tmp_path, [widen(r) for r in NARROW_ROWS])
    code, out = append(log, date="2026-01-01")
    assert code == 0 and out["line"] == 7
    lines = log.read_text(encoding="utf-8").splitlines()
    assert lines[5] == "| --- | --- | --- | --- | --- | --- | --- | --- |"
    assert lines[6].startswith("| 2026-01-01 |") and lines[7].startswith("| 2026-10-01 |")


def test_append_to_a_file_with_no_final_newline_keeps_rows_apart(tmp_path):
    log = make_wide_log(tmp_path, [widen(r) for r in NARROW_ROWS])
    log.write_text(log.read_text(encoding="utf-8").rstrip("\n"), encoding="utf-8")
    code, _ = append(log)
    assert code == 0
    lines = log.read_text(encoding="utf-8").splitlines()
    assert lines[-2].endswith("| Drafted | |") and lines[-1].startswith("| 2026-10-06 |")


def test_append_cleans_a_pipe_and_a_newline_out_of_a_value(tmp_path):
    log = make_wide_log(tmp_path, [widen(NARROW_ROWS[0])])
    code, out = append(log, summary="Re: intro | part two\nsecond line")
    assert code == 0 and out["row"]["summary"] == "Re: intro / part two second line"
    assert _parse_log(log)[-1]["summary"] == "Re: intro / part two second line"


@pytest.mark.parametrize("missing", ["date", "skill", "channel", "recipient", "company",
                                     "summary", "status", "artifact"])
def test_append_refuses_a_missing_value_and_writes_nothing(tmp_path, missing):
    log = make_wide_log(tmp_path, [widen(NARROW_ROWS[0])])
    before = log.read_text(encoding="utf-8")
    code, out = append(log, **{missing: None})
    assert code == 2 and out["ok"] is False
    assert f"--{missing}" in out["reason"] and "--artifact none" in out["reason"]
    assert log.read_text(encoding="utf-8") == before


def test_append_refuses_a_blank_value(tmp_path):
    log = make_wide_log(tmp_path, [widen(NARROW_ROWS[0])])
    code, out = append(log, summary="   ")
    assert code == 2 and out["reason"].startswith("--append requires: --summary")


def test_append_refuses_a_bad_date(tmp_path):
    log = make_wide_log(tmp_path, [widen(NARROW_ROWS[0])])
    code, out = append(log, date="10/06/2026")
    assert code == 2 and "YYYY-MM-DD" in out["reason"]
    code, out = append(log, date="2026-10-06x")
    assert code == 2


def test_append_refuses_an_unknown_status(tmp_path):
    log = make_wide_log(tmp_path, [widen(NARROW_ROWS[0])])
    before = log.read_text(encoding="utf-8")
    code, out = append(log, status="sent")
    assert code == 3 and out["valid_statuses"] == sorted(_writer().KNOWN_STATUSES)
    assert log.read_text(encoding="utf-8") == before


@pytest.mark.parametrize("artifact", ["banana:x", "resume:cv.pdf", "page"])
def test_append_refuses_an_unknown_artifact_token(tmp_path, artifact):
    log = make_wide_log(tmp_path, [widen(NARROW_ROWS[0])])
    before = log.read_text(encoding="utf-8")
    code, out = append(log, artifact=artifact)
    assert code == 4 and out["ok"] is False and "takehome" in out["valid_tokens"]
    assert log.read_text(encoding="utf-8") == before


def test_append_accepts_none(tmp_path):
    log = make_wide_log(tmp_path, [widen(NARROW_ROWS[0])])
    code, out = append(log, artifact="none")
    assert code == 0 and log.read_text(encoding="utf-8").splitlines()[-1].endswith("| Drafted | none |")


def test_append_refuses_a_seven_column_log(tmp_path):
    log = make_log(tmp_path, NARROW_ROWS)
    before = log.read_text(encoding="utf-8")
    code, out = append(log)
    assert code == 1 and "run the Artifact migration first" in out["reason"]
    assert log.read_text(encoding="utf-8") == before


def test_append_and_set_status_are_mutually_exclusive(tmp_path):
    log = make_wide_log(tmp_path, [widen(NARROW_ROWS[0])])
    code, out = query("--append", "--set-status", "--log", log)
    assert code == 2 and "mutually exclusive" in out["error"]


def test_append_redoes_from_a_concurrent_write(tmp_path, monkeypatch):
    os_ = _writer()
    log = make_wide_log(tmp_path, [widen(NARROW_ROWS[0])])
    real = os_.insert_row
    calls = {"n": 0}

    def insert_then_someone_writes(text, values):
        result = real(text, values)
        if calls["n"] == 0:
            calls["n"] += 1
            with log.open("a", encoding="utf-8") as fh:
                fh.write(widen(NARROW_ROWS[2]) + "\n")
        return result

    monkeypatch.setattr(os_, "insert_row", insert_then_someone_writes)
    code, out = os_.append_row(log, {k[2:]: v for k, v in APPEND_ARGS.items()})
    assert code == 0, out
    text = log.read_text(encoding="utf-8")
    assert "| Jane Doe |" in text, "the other write is kept"
    assert out["line"] == 9 and text.splitlines()[-1].startswith("| 2026-10-06 |")


def test_append_gives_up_when_the_log_keeps_changing(tmp_path, monkeypatch):
    os_ = _writer()
    log = make_wide_log(tmp_path, [widen(NARROW_ROWS[0])])
    real = os_.insert_row

    def always_someone_writes(text, values):
        result = real(text, values)
        with log.open("a", encoding="utf-8") as fh:
            fh.write(widen(NARROW_ROWS[2]) + "\n")
        return result

    monkeypatch.setattr(os_, "insert_row", always_someone_writes)
    code, out = os_.append_row(log, {k[2:]: v for k, v in APPEND_ARGS.items()})
    assert code == 1 and "changed" in out["reason"]
    assert "Casey Doe | Acme | Playbook" not in log.read_text(encoding="utf-8")


# --- Survivors of the 2026-10-26 mutation run, killed -------------------------


def test_a_table_with_no_data_rows_is_a_log_error():
    os_ = _writer()
    with pytest.raises(os_.LogError, match="no data rows"):
        _parse_text(WIDE_HEADER)


def test_table_width_reads_the_first_table_row():
    os_ = _writer()
    assert os_._table_width(WIDE_HEADER) == 10
    assert os_._table_width(HEADER) == 9
    assert os_._table_width("# no table\n") == 0


def test_company_filter_excludes_another_company(tmp_path):
    log = make_log(tmp_path, ["| 2026-01-05 | cold-outreach | email | Jane Doe | Acme Corp | Cold intro | Sent |"])
    code, out = query("--recipient", "Jane Doe", "--company", "Northwind", "--log", log)
    assert code == 0 and out["resolution"] == "not_found"


def test_an_empty_candidate_never_matches_an_empty_query():
    os_ = _writer()
    rows = _parse_text(HEADER + "| 2026-01-05 | cold-outreach | email | Jane Doe + . | Acme | x | Sent |\n")
    assert os_.resolve_recipient(rows, ".", None)[0] == "not_found"


@pytest.mark.parametrize("cell,q", [("Jane Doe", "Jane"), ("Jane", "Jane Smith"),
                                    ("Lee", "Sam")])  # one token each, different names
def test_a_first_name_alone_does_not_resolve_a_different_person(cell, q):
    os_ = _writer()
    rows = _parse_text(HEADER + f"| 2026-01-05 | cold-outreach | email | {cell} | Acme | x | Sent |\n")
    assert os_.resolve_recipient(rows, q, None)[0] == "not_found"


def test_a_row_naming_the_person_twice_is_matched_once():
    os_ = _writer()
    rows = _parse_text(HEADER + "| 2026-01-05 | cold-outreach | email | Jane Doe + Jane Doe | Acme | x | Sent |\n")
    resolution, matched, _ = os_.resolve_recipient(rows, "Jane Doe", None)
    assert resolution == "exact" and len(matched) == 1


def test_set_status_refuses_an_unknown_status_and_writes_nothing(tmp_path):
    log = make_log(tmp_path, ["| 2026-01-05 | cold-outreach | email | Jane Doe | Acme | x | Sent |"])
    before = log.read_text(encoding="utf-8")
    code, out = query("--set-status", "--latest", "--recipient", "Jane Doe",
                      "--status", "Ghosted", "--log", log)
    assert code == 3 and out["error"] == "unrecognized status: Ghosted"
    assert out["valid_statuses"] == sorted(_writer().KNOWN_STATUSES)
    assert log.read_text(encoding="utf-8") == before


def test_a_query_without_a_recipient_is_exit_2(tmp_path):
    log = make_log(tmp_path, ["| 2026-01-05 | cold-outreach | email | Jane Doe | Acme | x | Sent |"])
    code, out = query("--log", log)
    assert code == 2 and "--recipient is required" in out["error"]


def test_a_query_on_a_malformed_log_is_exit_1(tmp_path):
    log = write_fixture(tmp_path, "bad.md", "| a | b |\n")
    code, out = query("--recipient", "Jane Doe", "--log", log)
    assert code == 1 and "malformed table row at line 1" in out["error"]


# --- the Artifact cell is the record for artifact-scoped queries (review, 2026-10-26) ---

def _eight_col_log(tmp_path, rows):
    p = tmp_path / "outreach-log.md"
    p.write_text("| Date | Skill | Channel | Recipient | Company | Subject / Summary | Status | Artifact |\n"
                 "| --- | --- | --- | --- | --- | --- | --- | --- |\n" + "".join(rows), encoding="utf-8")
    return p


def test_a_page_send_is_found_through_the_artifact_cell(tmp_path):
    log = _eight_col_log(tmp_path, [
        "| 2026-03-02 | cold-outreach | email | Casey Doe | Acme | a short note | Delivered | page:output/acme/BUILD-LOG.md |\n"])
    code, out = _writer().query_status(log, "Casey Doe", None, "page", None)
    assert out["delivered"] is True and len(out["artifact_rows"]) == 1
    assert out["artifact_rows"][0]["artifact"] == "page:output/acme/BUILD-LOG.md"


def test_a_filled_cell_wins_over_the_summary_text(tmp_path):
    """The Summary mentions a deck; the cell says a CV went. A deck query finds nothing."""
    log = _eight_col_log(tmp_path, [
        "| 2026-03-02 | cold-outreach | email | Casey Doe | Acme | sent my deck | Delivered | cv:output/acme/x.pdf |\n"])
    _, out = _writer().query_status(log, "Casey Doe", None, "deck", None)
    assert out["artifact_rows"] == [] and out["delivered"] == "unknown"


def test_an_empty_cell_falls_back_to_the_summary(tmp_path):
    log = _eight_col_log(tmp_path, [
        "| 2026-03-02 | cold-outreach | email | Casey Doe | Acme | sent my CV | Delivered | |\n"])
    _, out = _writer().query_status(log, "Casey Doe", None, "cv", None)
    assert len(out["artifact_rows"]) == 1


# --- review round 12 (2026-10-26) ------------------------------------------------------

@pytest.mark.parametrize("bad", ["2026-13-40", "2026-02-30", "2026-1-05"])
def test_append_refuses_a_date_that_does_not_exist(tmp_path, bad):
    log = _eight_col_log(tmp_path, [])
    code, out = _writer().append_row(log, {"date": bad, "skill": "cold-outreach", "channel": "email",
                                           "recipient": "Casey Doe", "company": "Acme",
                                           "summary": "x", "status": "Sent", "artifact": "none"})
    assert code == 2 and "date" in out["reason"]


def test_set_status_finds_a_row_by_its_artifact_cell(tmp_path):
    """An --append row whose Summary is a bare subject is still addressable by --artifact."""
    log = _eight_col_log(tmp_path, [
        "| 2026-03-02 | cold-outreach | email | Casey Doe | Acme | Quick note | Sent | page:output/acme/BUILD-LOG.md |\n"])
    code, _ = _writer().set_status(log, "Casey Doe", "2026-03-02", "page", "Bounced")
    assert code == 0
    assert "| Bounced |" in log.read_text(encoding="utf-8")



def test_closed_is_a_known_terminal_sent_status():
    """Todo #120: a resolved thread can be marked Closed, and Closed counts as sent."""
    import outreach_status as _os
    assert "Closed" in _os.KNOWN_STATUSES and "Closed" in _os.SENT_STATUSES
    assert "Closed" not in _os.RECEIPT_STATUSES and "Closed" not in _os.OPEN_STATUSES


def test_a_closed_thread_awaits_nothing(tmp_path):
    """10a review 849.F1: Closed is terminal, so awaiting_reply is False."""
    log = make_log(tmp_path, [
        "| 2026-01-05 | cold-outreach | email | Jane Doe | Acme Corp | Cold intro | Closed |",
    ])
    code, out = query("--recipient", "Jane Doe", "--log", log)
    assert code == 0 and (out["sent"], out["awaiting_reply"]) == (True, False)


def test_a_later_send_reopens_a_closed_thread(tmp_path):
    log = make_log(tmp_path, [
        "| 2026-01-05 | cold-outreach | email | Jane Doe | Acme Corp | Cold intro | Closed |",
        "| 2026-02-05 | follow-up | email | Jane Doe | Acme Corp | New angle | Sent |",
    ])
    code, out = query("--recipient", "Jane Doe", "--log", log)
    assert code == 0 and out["awaiting_reply"] is True


# A Replied or Closed row ends that loop; a later send opens a new one (review
# 2026-10-29: "a Replied anywhere" meant one reply in May cleared every later send).

def test_a_send_after_an_old_reply_awaits_again(tmp_path):
    log = make_log(tmp_path, [
        "| 2026-05-07 | follow-up | email | Jane Doe | Acme Corp | First note | Replied |",
        "| 2026-10-07 | follow-up | email | Jane Doe | Acme Corp | Re-engagement | Sent |",
    ])
    _, out = query("--recipient", "Jane Doe", "--log", log)
    assert out["awaiting_reply"] is True


def test_a_reply_after_the_last_send_still_clears_it(tmp_path):
    log = make_log(tmp_path, [
        "| 2026-10-07 | follow-up | email | Jane Doe | Acme Corp | Re-engagement | Sent |",
        "| 2026-10-09 | follow-up | email | Jane Doe | Acme Corp | Her answer | Replied |",
    ])
    _, out = query("--recipient", "Jane Doe", "--log", log)
    assert out["awaiting_reply"] is False


@pytest.mark.parametrize("value", ["20260105", "2026-01-05T00:00", "2026-W01-1"])
def test_real_date_requires_the_dashed_form(value):
    """Mutation 2026-10-30: date.fromisoformat also accepts compact and week forms, so the
    YYYY-MM-DD shape check is what refuses them."""
    assert _writer()._real_date(value) is False


def test_a_reply_closes_the_newest_delivered_row(tmp_path):
    """Delivered is open (MERGED item 4): a receipt is not a reply, so "they replied"
    must close the newest Delivered row, not skip it for an older Sent row."""
    os_ = _writer()
    log = make_log(tmp_path, [
        "| 2026-10-01 | cold-outreach | email | Jane Doe | Acme Corp | First | Sent |",
        "| 2026-10-20 | follow-up | email | Jane Doe | Acme Corp | Second | Delivered |",
    ])
    code, out = os_.set_latest_open(log, "Jane Doe", "Replied")
    assert code == 0, out
    lines = log.read_text(encoding="utf-8").splitlines()
    assert lines[-2].endswith("| First | Sent |")
    assert lines[-1].endswith("| Second | Replied |")


def test_readers_share_the_open_vocabulary():
    os_ = _writer()
    import outreach_sends as osd
    assert "Delivered" in os_.OPEN_STATUSES
    # One vocabulary (outreach_sends.OPEN_STATUSES); no second, lower-cased set with "pending".
    assert os_.OPEN_STATUSES is osd.OPEN_STATUSES and os_.is_unresolved_read is osd.is_unresolved_read
    assert not hasattr(os_, "UNRESOLVED_READ_STATUSES")


def test_append_starts_the_log_on_a_new_users_first_send(tmp_path):
    """A fresh clone has no data/outreach-log.md: the first --append (the auto-log of
    /cold-outreach, /draft-email, /follow-up) creates it with the 8-column header and the
    row (SU-8). Before, it exited 1 and the user's first send went unlogged."""
    log = tmp_path / "data" / "outreach-log.md"
    code, out = append(log)
    assert code == 0 and out["ok"] is True, out
    assert out.get("created_file") is True
    text = log.read_text(encoding="utf-8")
    assert text.startswith("# Outreach Log\n")
    assert ("| Date | Skill | Channel | Recipient | Company | Subject / Summary | Status "
            "| Artifact |") in text
    rows = _parse_log(log)
    assert len(rows) == 1 and rows[0]["recipient"] == "Casey Doe"
    code, out = append(log, recipient="Robin Roe")
    assert code == 0 and out.get("created_file") is False
    assert [r["recipient"] for r in _parse_log(log)] == ["Casey Doe", "Robin Roe"]


def test_append_to_a_header_only_log_with_a_compact_separator(tmp_path):
    """A header-only log whose separator is written `|---|---|...` (no spaces) still takes its
    first row under the separator. The separator is found with the parser's own test (cells
    all '-' or space), not by the `| ---` spelling, which raised ValueError on this shape."""
    log = write_fixture(tmp_path, "compact.md", (
        "# Outreach Log\n\n"
        "| Date | Skill | Channel | Recipient | Company | Subject / Summary | Status | Artifact |\n"
        "|---|---|---|---|---|---|---|---|\n"))
    code, out = append(log)
    assert code == 0 and out["ok"] is True, out
    lines = log.read_text(encoding="utf-8").splitlines()
    assert lines[-2] == "|---|---|---|---|---|---|---|---|"
    assert lines[-1].startswith("| 2026-10-06 | cold-outreach |")


def test_a_backdated_row_stays_with_the_table_when_a_blank_line_follows_the_separator(tmp_path):
    """A hand-edited log can have a blank line between the separator and the first row; the
    parser skips it (only '|' lines are rows). A row dated before every existing row goes
    directly above the first data row, so it stays in the same markdown table. Under the
    separator, above the blank line, the blank line would split the existing rows off."""
    log = write_fixture(tmp_path, "gap.md", WIDE_HEADER + "\n"
                        + "".join(widen(r).rstrip() + "\n" for r in NARROW_ROWS))
    code, out = append(log, date="2026-09-01", recipient="Robin Roe")
    assert code == 0 and out["ok"] is True, out
    lines = log.read_text(encoding="utf-8").splitlines()
    i = next(n for n, ln in enumerate(lines) if "Robin Roe" in ln)
    assert lines[i + 1].startswith("| 2026-10-01 |"), "the new row must sit right above the first data row"
    assert lines[i - 1] == "", "the blank line stays above the new row, not inside the table"
    assert [r["recipient"] for r in _parse_log(log)][:2] == ["Robin Roe", "Casey Doe"]


@pytest.mark.parametrize("line,expected", [
    ("| --- | --- |", True),
    ("|---|---|", True),
    ("  | -- | -- |", True),
    ("-- | --", False),             # dashes and pipes, but not a table row: no leading '|'
    ("--- | ---", False),
    ("-- | -- | --", False),        # two pipes, dash cells between them, still no leading '|'
    ("note | --- | more", False),
    ("| Date | Skill |", False),
    ("| | |", False),               # empty cells: no dash
    ("", False),
])
def test_is_separator_returns_exactly_true_or_false(line, expected):
    """_is_separator places a new user's first row; it must accept only '|' rows whose cells
    are dashes, and return a real bool (mutation survivors at its leading-'|' guard)."""
    assert _writer()._is_separator(line) is expected


# --- --append --check: the row writer's checks, writing nothing (Q280 a, 2026-12-17) ----------
# draft_capture.py runs it before it records a send, so a row that would be refused stops the
# confirm before the networking entry or the capture changes.

def test_append_check_passes_a_good_row_and_writes_nothing(tmp_path):
    log = make_wide_log(tmp_path, [widen(r) for r in NARROW_ROWS])
    before = log.read_text(encoding="utf-8")
    code, out = query("--append", "--check", *[x for kv in APPEND_ARGS.items() for x in kv],
                      "--log", log)
    assert (code, out) == (0, {"action": "append", "ok": True, "checked": True})
    assert log.read_text(encoding="utf-8") == before


def test_append_check_refuses_what_append_refuses(tmp_path):
    log = make_wide_log(tmp_path, [widen(r) for r in NARROW_ROWS])
    args = {**APPEND_ARGS, "--status": "Maybe"}
    code, out = query("--append", "--check", *[x for kv in args.items() for x in kv], "--log", log)
    assert code == 3 and out["ok"] is False


def test_append_check_refuses_a_log_with_no_artifact_column(tmp_path):
    log = make_log(tmp_path, NARROW_ROWS)
    before = log.read_text(encoding="utf-8")
    code, out = query("--append", "--check", *[x for kv in APPEND_ARGS.items() for x in kv],
                      "--log", log)
    assert code == 1 and "Artifact" in out["reason"]
    assert log.read_text(encoding="utf-8") == before


def test_append_check_passes_when_there_is_no_log_yet(tmp_path):
    log = tmp_path / "none.md"
    code, out = query("--append", "--check", *[x for kv in APPEND_ARGS.items() for x in kv],
                      "--log", log)
    assert code == 0 and out["checked"] is True and not log.exists()


# ---- 7.F3 (2026-12-18): a status with a note reads as its status, here as everywhere --------

def test_a_noted_send_status_is_sent_and_awaiting(tmp_path):
    log = make_log(tmp_path, [
        "| 2026-01-05 | cold-outreach | email | Jane Doe | Acme Corp | Intro | Sent 11:39 AM + resume attached |",
    ])
    code, out = query("--recipient", "Jane Doe", "--log", log)
    assert code == 0
    assert (out["sent"], out["awaiting_reply"], out["unrecognized_statuses"]) == (True, True, [])


def test_a_noted_replied_status_closes_the_loop(tmp_path):
    log = make_log(tmp_path, [
        "| 2026-01-05 | cold-outreach | email | Jane Doe | Acme Corp | Intro | Sent |",
        "| 2026-01-06 | cold-outreach | email | Jane Doe | Acme Corp | Intro | Replied, call set |",
    ])
    code, out = query("--recipient", "Jane Doe", "--log", log)
    assert (out["sent"], out["awaiting_reply"]) == (True, False)


def test_set_latest_open_flips_a_noted_send_row(tmp_path):
    log = make_log(tmp_path, [
        "| 2026-01-05 | cold-outreach | email | Jane Doe | Acme Corp | Intro | Sent 11:39 AM + resume attached |",
    ])
    code, out = _writer().set_latest_open(log, "Jane Doe", "Replied")
    assert code == 0, out
    assert "| Replied |" in log.read_text()


# ---- T31: the log never takes Sent from the command line (page DP-121326-S7-1 v582 b244cac1, G73)

import hashlib as _hl  # noqa: E402


def _t31_log(tmp_path):
    p = tmp_path / "outreach-log.md"
    p.write_text(
        "# Outreach Log\n\n| Date | Skill | Channel | Recipient | Company | Subject / Summary "
        "| Status | Artifact |\n| --- | --- | --- | --- | --- | --- | --- | --- |\n"
        "| 2026-12-01 | cold-outreach | email | Jane Doe | Acme | Intro | Drafted | none |\n",
        encoding="utf-8")
    return p


def test_set_status_sent_is_refused_from_the_command_line(tmp_path):
    from conftest import run_script_raw
    p = _t31_log(tmp_path)
    before = _hl.sha256(p.read_bytes()).hexdigest()
    for extra in (["--date", "2026-12-01"], ["--latest"]):
        proc = run_script_raw("outreach_status.py", "--log", str(p), "--set-status",
                              "--recipient", "Jane Doe", "--status", "Sent", *extra)
        assert proc.returncode != 0 and "send_unproven" in proc.stdout
    assert _hl.sha256(p.read_bytes()).hexdigest() == before


def test_append_with_status_sent_is_refused_from_the_command_line(tmp_path):
    from conftest import run_script_raw
    p = _t31_log(tmp_path)
    before = p.read_bytes()
    proc = run_script_raw("outreach_status.py", "--log", str(p), "--append", "--date",
                          "2026-12-02", "--skill", "cold-outreach", "--channel", "email",
                          "--recipient", "Jane Doe", "--company", "Acme", "--summary", "Again",
                          "--status", "Sent", "--artifact", "none")
    assert proc.returncode != 0 and "send_unproven" in proc.stdout and p.read_bytes() == before


@pytest.mark.parametrize("status", ["Drafted", "Replied", "No reply", "Bounced", "Delivered",
                                    "Delivery unknown"])
def test_other_statuses_behave_as_before(tmp_path, status):
    from conftest import run_script_raw
    p = _t31_log(tmp_path)
    proc = run_script_raw("outreach_status.py", "--log", str(p), "--set-status", "--recipient",
                          "Jane Doe", "--date", "2026-12-01", "--status", status)
    assert proc.returncode == 0, proc.stdout


def test_the_in_process_writer_needs_a_proof_line_in_networking(tmp_path):
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
    import outreach_status as os_mod
    p = _t31_log(tmp_path)
    net = tmp_path / "networking.md"
    net.write_text("## Interaction Log\n\n### Jane Doe — Acme\n\n"
                   "#### 2026-12-01 | email | Intro\n\n**Follow-up:** —\n", encoding="utf-8")
    code, payload = os_mod.set_sent_with_proof(p, net, "Jane Doe", "2026-12-01", "gmail")
    assert code != 0 and "Sent" not in p.read_text().split("Drafted")[0][-40:]
    assert "| Sent |" not in p.read_text()
    net.write_text(net.read_text().replace(
        "#### 2026-12-01 | email | Intro\n",
        "#### 2026-12-01 | email (outbound) | Intro\n"
        "<!-- sent-proof: gmail m1 2026-12-01T10:00:00+00:00 to jane@example.com -->\n"),
        encoding="utf-8")
    code, payload = os_mod.set_sent_with_proof(p, net, "Jane Doe", "2026-12-01", "gmail")
    assert code == 0 and "| Sent |" in p.read_text()


# ------------------------------------------- entry_has_proof / append_sent_row survivors

_PROOF = "<!-- sent-proof: gmail m1 2026-12-01T10:00:00+00:00 to jane@example.com -->\n"


def _net(tmp_path: Path, body: str) -> Path:
    p = tmp_path / "networking.md"
    p.write_text("## Interaction Log\n\n" + body, encoding="utf-8")
    return p


def _os_mod():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
    import outreach_status as os_mod
    return os_mod


def _entry(direction="email (outbound)", date="2026-12-01", under=_PROOF, name="Jane Doe"):
    return (f"### {name} \u2014 Acme\n\n#### {date} | {direction} | Intro\n{under}\n"
            "**Follow-up:** none\n\n")


def test_entry_has_proof_is_false_for_a_missing_file(tmp_path):
    assert _os_mod().entry_has_proof(tmp_path / "absent.md", "Jane Doe", "2026-12-01") is False


@pytest.mark.parametrize("label,body", [
    ("wrong date", _entry(date="2026-12-02")),
    ("inbound", _entry(direction="email (inbound)")),
    ("non-proof comment only", _entry(under="<!-- note: checked by hand -->\n")),
    ("no comment line", _entry(under="")),
    ("another contact", _entry(name="Casey Roe")),
])
def test_entry_has_proof_is_false_without_a_matching_proof(tmp_path, label, body):
    net = _net(tmp_path, body)
    assert _os_mod().entry_has_proof(net, "Jane Doe", "2026-12-01") is False, label


@pytest.mark.parametrize("direction", ["email (outbound)", "email (two-way)"])
def test_entry_has_proof_is_true_for_outbound_and_two_way(tmp_path, direction):
    net = _net(tmp_path, _entry(direction=direction))
    assert _os_mod().entry_has_proof(net, "Jane Doe", "2026-12-01") is True


def test_entry_has_proof_finds_a_proof_line_after_another_comment(tmp_path):
    net = _net(tmp_path, _entry(under="<!-- note: x -->\n" + _PROOF))
    assert _os_mod().entry_has_proof(net, "Jane Doe", "2026-12-01") is True


def test_entry_has_proof_ignores_a_proof_on_a_wrong_dated_entry_beside_a_right_one(tmp_path):
    body = _entry(date="2026-12-02") + _entry(under="")
    assert _os_mod().entry_has_proof(_net(tmp_path, body), "Jane Doe", "2026-12-01") is False


def _sent_values():
    return {"date": "2026-12-01", "skill": "cold-outreach", "channel": "email",
            "recipient": "Jane Doe", "company": "Acme", "summary": "Intro",
            "status": "Sent", "artifact": "none"}


def test_append_sent_row_refuses_without_proof_and_leaves_the_log_alone(tmp_path):
    log = make_wide_log(tmp_path, [widen(NARROW_ROWS[0])])
    before = log.read_bytes()
    net = _net(tmp_path, _entry(under=""))
    code, payload = _os_mod().append_sent_row(log, net, _sent_values())
    assert code == 2
    assert payload["code"] == "send_unproven" and payload["ok"] is False
    assert payload["action"] == "append"
    assert log.read_bytes() == before


def test_append_sent_row_writes_the_row_when_the_entry_holds_proof(tmp_path):
    log = make_wide_log(tmp_path, [widen(NARROW_ROWS[0])])
    net = _net(tmp_path, _entry())
    code, payload = _os_mod().append_sent_row(log, net, _sent_values())
    assert code == 0, payload
    assert "| Sent |" in log.read_text(encoding="utf-8")


def test_networking_is_not_an_option(capsys, monkeypatch):
    """networking.md is always the one beside the log; no caller passed another."""
    import outreach_status
    monkeypatch.setattr(sys, "argv", ["outreach_status.py", "--recipient", "Zed Fake",
                                      "--networking", "x.md"])
    with pytest.raises(SystemExit) as exc:
        outreach_status.main()
    assert exc.value.code == 2 and "--networking" in capsys.readouterr().err
