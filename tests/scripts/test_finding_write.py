"""Invariants for tools/finding_write.py, the cross-model finding drain.

The bug class this guards: the ledger is the only record of what a second model found,
it is append-only, and it is read by the pre-push gate. A writer that drops a row,
writes on an error path, or silently flips a recorded decision destroys the record it
exists to maintain. Measured origin (2026-09-06): 90 findings, 90 open, no writer.

Every test here is written to FAIL if the behavior breaks, not merely to exercise it.
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import TOOLS_DIR

sys.path.insert(0, str(TOOLS_DIR))
import finding_write as fw  # noqa: E402
import workstream_write as ww  # noqa: E402


ROW_1 = {
    "recorded": "2026-09-03T16:52:25+00:00",
    "target": "the gate",
    "report": "output/analysis/r1.md",
    "paths": ["tools/cross_model_gate.py"],
    "findings": [
        {"id": "F1", "severity": "P0", "summary": "hookless path", "disposition": None},
        {"id": "F2", "severity": "P1", "summary": "loop overwrites", "disposition": None},
    ],
    "waived": False,
}
ROW_2 = {
    "recorded": "2026-09-04T10:00:00+00:00",
    "target": "something else",
    "report": "output/analysis/r2.md",
    "paths": ["tools/other.py"],
    "findings": [
        {"id": "F1", "severity": "P2", "summary": "already done",
         "disposition": "fixed", "why": "prior pass"},
    ],
    "waived": False,
}
MALFORMED = "{this is not json"

# A park names its root cause and an open next item (2026-12-23), so each fixture repo has one.
NEXT = {"date": "2026-01-02", "action": "Repair the reader that let the fault through.",
        "done_when": "a test fails on the old reader and passes on the new one"}
ITEM = ww.item_id(NEXT)
CAUSE = "the reader takes any text"
PARK = {"root_cause": CAUSE, "next_item": ITEM}
PARK_ARGS = ("--root-cause", CAUSE, "--next-item", ITEM)


def _workstream(root: Path, items, name="example.md") -> Path:
    p = root / "data" / "workstreams" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("# Workstream: example\n\n| Field | Value |\n|---|---|\n| **Status** | OPEN |\n\n"
                 "```json next\n" + json.dumps(items, indent=2) + "\n```\n", encoding="utf-8")
    return p


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    (tmp_path / "tools").mkdir()
    lines = [json.dumps(ROW_1), MALFORMED, json.dumps(ROW_2)]
    (tmp_path / "tools" / fw.LEDGER_NAME).write_text(
        "\n".join(lines) + "\n", encoding="utf-8")
    _workstream(tmp_path, [NEXT])
    return tmp_path


def ledger_lines(repo: Path) -> list[str]:
    return fw.ledger_path(repo).read_text(encoding="utf-8").splitlines()


# --- addressing -----------------------------------------------------------------

@pytest.mark.parametrize("addr,expected", [("1.F3", (1, "F3")), ("12.F10", (12, "F10"))])
def test_parse_addr_accepts_valid(addr, expected):
    assert fw.parse_addr(addr) == expected


@pytest.mark.parametrize("addr", ["F3", "1", "1.", ".F3", "0.F1", "-1.F1", "a.F1", ""])
def test_parse_addr_rejects_invalid(addr):
    with pytest.raises(ValueError):
        fw.parse_addr(addr)


# --- the data-loss guard --------------------------------------------------------

def test_malformed_line_survives_a_write(repo):
    """A rewrite must not drop a row it could not parse. This is the one that
    turns a bad edit into permanent data loss."""
    before = ledger_lines(repo)
    fw.set_disposition(repo, "1.F1", "fixed", "verified at path:line")
    after = ledger_lines(repo)
    assert len(after) == len(before) == 3
    assert after[1] == MALFORMED


def test_untouched_rows_are_semantically_identical(repo):
    fw.set_disposition(repo, "1.F1", "fixed", "verified")
    after = ledger_lines(repo)
    assert json.loads(after[2]) == ROW_2
    # the sibling finding in the SAME row must not be touched
    row1 = json.loads(after[0])
    f2 = [f for f in row1["findings"] if f["id"] == "F2"][0]
    assert f2["disposition"] is None
    assert "why" not in f2


# --- writes happen, and only on success -----------------------------------------

def test_set_disposition_records_all_three_fields(repo):
    out = fw.set_disposition(repo, "1.F2", "parked", "needs a decision from the owner", **PARK)
    stored = [f for f in json.loads(ledger_lines(repo)[0])["findings"]
              if f["id"] == "F2"][0]
    assert stored["disposition"] == "parked"
    assert stored["why"] == "needs a decision from the owner"
    assert stored["dispositioned"].endswith("+00:00")
    assert out["disposition"] == "parked"


@pytest.mark.parametrize("addr,disposition,why", [
    ("1.F1", "done", "bad disposition value"),
    ("1.F1", "fixed", ""),
    ("1.F1", "fixed", "   "),
    ("9.F1", "fixed", "no such run"),
    ("1.F9", "fixed", "no such finding"),
    ("2.F1", "fixed", "row 2 is malformed and cannot be edited"),
])
def test_error_paths_write_nothing(repo, addr, disposition, why):
    before = fw.ledger_path(repo).read_text(encoding="utf-8")
    with pytest.raises((KeyError, ValueError)):
        fw.set_disposition(repo, addr, disposition, why)
    assert fw.ledger_path(repo).read_text(encoding="utf-8") == before


def test_no_tmp_file_left_behind(repo):
    fw.set_disposition(repo, "1.F1", "fixed", "verified")
    assert list((repo / "tools").glob("*.tmp")) == []


# --- overwriting a recorded decision --------------------------------------------

def test_existing_disposition_requires_force(repo):
    with pytest.raises(ValueError, match="already dispositioned"):
        fw.set_disposition(repo, "3.F1", "rejected", "changed my mind")
    assert json.loads(ledger_lines(repo)[2])["findings"][0]["disposition"] == "fixed"


def test_force_overwrites(repo):
    fw.set_disposition(repo, "3.F1", "rejected", "re-verified as a false positive",
                       force=True)
    stored = json.loads(ledger_lines(repo)[2])["findings"][0]
    assert stored["disposition"] == "rejected"
    assert stored["why"] == "re-verified as a false positive"


# --- listing --------------------------------------------------------------------

def test_collect_addresses_by_run_number_not_by_parsed_index(repo):
    """Row 3 is the third LINE even though line 2 is unparseable. If addressing
    counted parsed rows instead, '3.F1' would silently point at the wrong finding."""
    addrs = [f["addr"] for f in fw.collect(repo)]
    assert addrs == ["1.F1", "1.F2", "3.F1"]


def test_collect_open_filter_excludes_dispositioned(repo):
    assert [f["addr"] for f in fw.collect(repo, only_open=True)] == ["1.F1", "1.F2"]


def test_collect_severity_filter(repo):
    assert [f["addr"] for f in fw.collect(repo, severity="P0")] == ["1.F1"]


def test_collect_on_missing_ledger_is_empty_not_an_error(tmp_path):
    (tmp_path / "tools").mkdir()
    assert fw.collect(tmp_path) == []


# --- CLI contract ---------------------------------------------------------------

def run_cli(repo: Path, *args) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(TOOLS_DIR / "finding_write.py"),
         "--repo-root", str(repo), *args],
        capture_output=True, text=True, encoding="utf-8")


def test_cli_set_then_list_open_shrinks(repo):
    before = json.loads(run_cli(repo, "list", "--open").stdout)["count"]
    assert run_cli(repo, "set", "1.F1", "--disposition", "fixed",
                   "--why", "verified").returncode == 0
    after = json.loads(run_cli(repo, "list", "--open").stdout)["count"]
    assert after == before - 1


def test_cli_bad_address_exits_2_with_json_error(repo):
    proc = run_cli(repo, "set", "9.F1", "--disposition", "fixed", "--why", "x")
    assert proc.returncode == 2
    assert "error" in json.loads(proc.stderr)


def test_cli_rejects_unknown_disposition(repo):
    proc = run_cli(repo, "set", "1.F1", "--disposition", "done", "--why", "x")
    assert proc.returncode != 0


# --- survivors from the 2026-09-06 mutation run ---------------------------------
# Each test below exists because a specific mutant survived: the code could be broken
# at that line with the suite still green. Killing a mutant is the point, not coverage.

@pytest.fixture()
def repo_weird(tmp_path: Path) -> Path:
    """Rows that are valid JSON but the wrong SHAPE. Distinct from MALFORMED, which
    fails to parse at all -- these reach the isinstance guards."""
    (tmp_path / "tools").mkdir()
    lines = [
        json.dumps([1, 2]),                       # line 1: valid JSON, not an object
        json.dumps({"findings": ["not a dict",    # line 2: findings holds a scalar
                                 {"id": "F1", "severity": "P1", "summary": "real",
                                  "disposition": None}]}),
    ]
    (tmp_path / "tools" / fw.LEDGER_NAME).write_text(
        "\n".join(lines) + "\n", encoding="utf-8")
    return tmp_path


def test_parse_addr_names_the_problem_for_a_non_numeric_run():
    """int('a') would raise ValueError anyway; the isdigit guard exists so the message
    says WHICH input was wrong. Without it the caller gets a bare int() error."""
    with pytest.raises(ValueError, match="positive integer"):
        fw.parse_addr("a.F1")


def test_collect_skips_a_non_object_row(repo_weird):
    """A JSON array on a line must not be treated as a row."""
    addrs = [f["addr"] for f in fw.collect(repo_weird)]
    assert addrs == ["2.F1"]


def test_collect_skips_a_non_dict_finding(repo_weird):
    """A scalar inside findings[] must not produce an addressable finding."""
    found = fw.collect(repo_weird)
    assert len(found) == 1
    assert found[0]["summary"] == "real"


def test_set_disposition_refuses_a_non_object_row(repo_weird):
    before = fw.ledger_path(repo_weird).read_text(encoding="utf-8")
    with pytest.raises(KeyError, match="not an object"):
        fw.set_disposition(repo_weird, "1.F1", "fixed", "should not land")
    assert fw.ledger_path(repo_weird).read_text(encoding="utf-8") == before


def test_cli_set_prints_the_updated_finding(repo):
    """The set path must report what it wrote. A silent success is indistinguishable
    from a no-op to anything reading stdout."""
    proc = run_cli(repo, "set", "1.F1", "--disposition", "fixed", "--why", "verified")
    out = json.loads(proc.stdout)
    assert out["addr"] == "1.F1"
    assert out["disposition"] == "fixed"
    assert out["why"] == "verified"


# --- the location field ----------------------------------------------------------

def test_collect_surfaces_the_location(tmp_path):
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / fw.LEDGER_NAME).write_text(json.dumps({
        "recorded": "2026-09-06T10:00:00+00:00", "paths": [],
        "findings": [
            {"id": "F1", "severity": "P0", "location": "tools/x.py:5",
             "summary": "located", "disposition": None},
            {"id": "F2", "severity": "P1", "summary": "unlocated",
             "disposition": None}]}) + "\n", encoding="utf-8")
    got = {f["addr"]: f["location"] for f in fw.collect(tmp_path)}
    assert got == {"1.F1": "tools/x.py:5", "1.F2": None}


def test_unlocated_filter_selects_only_findings_with_no_path_line(tmp_path):
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / fw.LEDGER_NAME).write_text(json.dumps({
        "recorded": "2026-09-06T10:00:00+00:00", "paths": [],
        "findings": [
            {"id": "F1", "severity": "P0", "location": "tools/x.py:5",
             "summary": "located", "disposition": None},
            {"id": "F2", "severity": "P1", "summary": "unlocated",
             "disposition": None},
            {"id": "F3", "severity": "P2", "location": "   ",
             "summary": "blank", "disposition": None}]}) + "\n", encoding="utf-8")
    assert [f["addr"] for f in fw.collect(tmp_path, unlocated_only=True)] == \
        ["1.F2", "1.F3"]


def test_cli_unlocated_flag(repo):
    out = json.loads(run_cli(repo, "list", "--unlocated").stdout)
    assert out["count"] == 3      # the fixture rows predate the field entirely


# ---------------------------------------------------------------------------
# Concurrency. Found by adversarial cross-model verification 2026-09-06 (F1, P0):
# the whole-ledger read-modify-write was unlocked, so a concurrent disposition or an
# appended audit row was silently restored away by a stale snapshot, with both
# commands reporting success.
# ---------------------------------------------------------------------------
import os                                                        # noqa: E402
import threading                                                 # noqa: E402
import time                                                      # noqa: E402

sys.path.insert(0, str(TOOLS_DIR))
import inbox_lock  # noqa: E402
import cross_model_gate as cmg  # noqa: E402


def _hold_lock_in_another_thread(path, release):
    """file_lock is RE-ENTRANT PER THREAD, so a same-thread hold proves nothing -- the
    call under test would simply re-enter and pass. Contention has to come from a
    different thread (or process)."""
    holding = threading.Event()

    def holder():
        with inbox_lock.file_lock(path):
            holding.set()
            release.wait(timeout=10)

    t = threading.Thread(target=holder, daemon=True)
    t.start()
    assert holding.wait(timeout=10), "holder never took the lock"
    return t


def test_set_disposition_waits_for_the_ledger_lock(repo):
    path = fw.ledger_path(repo)
    release = threading.Event()
    t = _hold_lock_in_another_thread(path, release)
    threading.Timer(0.3, release.set).start()
    start = time.time()
    fw.set_disposition(repo, "1.F1", "fixed", "why")
    elapsed = time.time() - start
    t.join(timeout=10)
    assert elapsed >= 0.25, (
        f"set_disposition returned in {elapsed:.3f}s while another thread held the "
        f"ledger lock, so it is not taking it")


def test_append_row_waits_for_the_same_lock(repo):
    """Both sides must take it. Locking only the rewriter still loses the append."""
    path = cmg.ledger_path(repo)
    release = threading.Event()
    t = _hold_lock_in_another_thread(path, release)
    threading.Timer(0.3, release.set).start()
    start = time.time()
    cmg.append_row(repo, {"recorded": "x", "target": "t", "report": None,
                          "paths": [], "findings": [], "waived": False})
    elapsed = time.time() - start
    t.join(timeout=10)
    assert elapsed >= 0.25, (
        f"append_row returned in {elapsed:.3f}s under a held lock, so it is not taking it")


def test_an_append_during_a_disposition_is_not_erased(repo, monkeypatch):
    """THE P0, end to end, with the race FORCED rather than hoped for.

    The old code read the whole ledger then replaced it; a row appended in between was
    absent from the snapshot and was deleted by the replace, with both commands printing
    success. Slowing the commit while holding the lock guarantees the appender actually
    contends -- without that the two can finish microseconds apart and the test passes
    while proving nothing.
    """
    before = len(fw.read_lines(fw.ledger_path(repo)))
    real_write = inbox_lock._write_atomic

    def slow_write(path, text):
        time.sleep(0.4)
        return real_write(path, text)

    monkeypatch.setattr(inbox_lock, "_write_atomic", slow_write)

    errors, appended = [], threading.Event()

    def appender():
        try:
            time.sleep(0.05)
            cmg.append_row(repo, {"recorded": "2026-09-06T00:00:00+00:00",
                                  "target": "APPENDED-DURING-WRITE",
                                  "report": None, "paths": [], "findings": [],
                                  "waived": False})
            appended.set()
        except Exception as exc:
            errors.append(exc)

    t = threading.Thread(target=appender, daemon=True)
    t.start()
    fw.set_disposition(repo, "1.F1", "fixed", "closed under concurrency")
    t.join(timeout=30)
    assert not errors, errors
    assert appended.is_set(), "the appender never completed"

    lines = fw.read_lines(fw.ledger_path(repo))
    assert any("APPENDED-DURING-WRITE" in ln for ln in lines), (
        "the appended audit row was erased by the whole-ledger rewrite")
    assert len(lines) == before + 1

    disp = [f for f in fw.collect(repo) if f["addr"] == "1.F1"][0]
    assert disp["disposition"] == "fixed", "the disposition was lost"


def test_a_duplicate_finding_id_is_refused_rather_than_shadowed(repo, tmp_path):
    """F2. Nothing rejects duplicate ids at ingest, so a first-match write pins the
    earlier one forever and the later one can never be selected. Fail loudly instead:
    the address genuinely does not identify one record."""
    path = fw.ledger_path(repo)
    rows = fw.read_lines(path)
    dup = json.dumps({
        "recorded": "2026-09-06T00:00:00+00:00", "target": "dupes", "report": None,
        "paths": [], "waived": False,
        "findings": [
            {"id": "D1", "severity": "P0", "summary": "first", "disposition": None},
            {"id": "D1", "severity": "P1", "summary": "second", "disposition": None},
        ]})
    path.write_text("\n".join(rows + [dup]) + "\n", encoding="utf-8")
    n = len(fw.read_lines(path))

    with pytest.raises(KeyError) as exc:
        fw.set_disposition(repo, f"{n}.D1", "fixed", "should refuse")
    assert "does not identify one record" in str(exc.value)

    after = fw.read_lines(path)
    assert after[n - 1] == dup, "the ledger must be untouched on the error path"


def test_parked_filter_selects_only_deferred_debts(tmp_path):
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / fw.LEDGER_NAME).write_text(json.dumps({
        "recorded": "2026-09-07T10:00:00+00:00", "paths": [],
        "findings": [
            {"id": "F1", "severity": "P0", "summary": "deferred",
             "disposition": "parked", "why": "design call"},
            {"id": "F2", "severity": "P1", "summary": "done",
             "disposition": "fixed", "why": "shipped"},
            {"id": "F3", "severity": "P2", "summary": "untouched",
             "disposition": None}]}) + "\n", encoding="utf-8")
    assert [f["addr"] for f in fw.collect(tmp_path, parked_only=True)] == ["1.F1"]


def test_cli_parked_flag(repo):
    out = json.loads(run_cli(repo, "list", "--parked").stdout)
    assert out["count"] == 0        # the fixture has fixed and open, no parked


def test_importable_as_a_package_module_from_the_repo_root():
    """cross_model_gate imports this module from inside the pre-push hook. Imported as
    `tools.finding_write`, its sibling `inbox_lock` resolves only through the module's
    own sys.path insert, so dropping that insert must break the import."""
    repo = Path(TOOLS_DIR).parent
    r = subprocess.run([sys.executable, "-c", "import tools.finding_write"],
                       cwd=repo, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


# --- accept: Nick's decision that a parked P0 may ship (2026-10-14) -------------------

def _finding(repo: Path, run: int, fid: str) -> dict:
    row = json.loads(ledger_lines(repo)[run - 1])
    return next(f for f in row["findings"] if f["id"] == fid)


def test_accept_records_all_three_fields_on_a_parked_P0(repo):
    fw.set_disposition(repo, "1.F1", "parked", "deferred", **PARK)
    out = fw.accept(repo, "1.F1", "ship the debt")
    f = _finding(repo, 1, "F1")
    assert f["accepted_by"] == "owner" and f["accepted_why"] == "ship the debt"
    assert f["accepted_at"] and out["accepted_at"] == f["accepted_at"]
    assert f["disposition"] == "parked"


@pytest.mark.parametrize("prep, addr", [
    (None, "1.F1"),                       # open P0: park it first
    ("fixed", "1.F1"),                    # closed P0: nothing to accept
    ("parked-P1", "1.F2"),                # a P1 never blocks
])
def test_accept_refuses_anything_but_a_parked_P0_and_writes_nothing(repo, prep, addr):
    if prep == "fixed":
        fw.set_disposition(repo, "1.F1", "fixed", "done")
    if prep == "parked-P1":
        fw.set_disposition(repo, "1.F2", "parked", "later", **PARK)
    before = ledger_lines(repo)
    with pytest.raises(ValueError):
        fw.accept(repo, addr, "why")
    assert ledger_lines(repo) == before


def test_accept_requires_a_reason(repo):
    fw.set_disposition(repo, "1.F1", "parked", "deferred", **PARK)
    before = ledger_lines(repo)
    with pytest.raises(ValueError):
        fw.accept(repo, "1.F1", "   ")
    assert ledger_lines(repo) == before


def test_accept_twice_is_refused(repo):
    fw.set_disposition(repo, "1.F1", "parked", "deferred", **PARK)
    fw.accept(repo, "1.F1", "first")
    with pytest.raises(ValueError):
        fw.accept(repo, "1.F1", "second")
    assert _finding(repo, 1, "F1")["accepted_why"] == "first"


def test_any_new_disposition_clears_the_acceptance(repo):
    """An acceptance was given for one decision. Re-parking must need a fresh one, or
    the agent could re-park an accepted finding with a new reason and ship on the old
    acceptance."""
    fw.set_disposition(repo, "1.F1", "parked", "deferred", **PARK)
    fw.accept(repo, "1.F1", "ok")
    fw.set_disposition(repo, "1.F1", "parked", "a different reason", **PARK, force=True)
    f = _finding(repo, 1, "F1")
    for k in fw.ACCEPT_FIELDS:
        assert k not in f


def test_collect_reports_the_acceptor(repo):
    fw.set_disposition(repo, "1.F1", "parked", "deferred", **PARK)
    fw.accept(repo, "1.F1", "ok")
    got = [f for f in fw.collect(repo) if f["addr"] == "1.F1"][0]
    assert got["accepted_by"] == "owner"


def test_cli_accept(repo):
    fw.set_disposition(repo, "1.F1", "parked", "deferred", **PARK)
    r = run_cli(repo, "accept", "1.F1", "--why", "ship")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["accepted_by"] == "owner"


def test_cli_accept_on_an_open_P0_exits_2(repo):
    r = run_cli(repo, "accept", "1.F1", "--why", "ship")
    assert r.returncode == 2 and "Park it first" in r.stderr


# --- RULING Q20 (2026-11-16): a disposition written in a linked worktree also reaches the
# mirrored row in the MAIN checkout's ledger, so it survives `git worktree remove`. -------

import codex_verify as cv  # noqa: E402  (the same module object finding_write imports)

_REAL_RUN = subprocess.run
W_ROW = {
    "recorded": "2026-11-16T12:00:00+00:00", "model": "codex", "target": "t",
    "report": "output/analysis/111626-codex-x-r1.md", "paths": ["tools/x.py"],
    "findings": [
        {"id": "F1", "severity": "P0", "summary": "a P0", "disposition": "parked", "why": "later"},
        {"id": "F2", "severity": "P1", "summary": "a P1", "disposition": None},
    ],
    "waived": False,
}
MAIN_OWN = {**ROW_1, "model": "codex"}       # main's own review: no worktree field


def _git(cwd, *args):
    _REAL_RUN(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True)


def _write_ledger(root: Path, rows) -> Path:
    p = root / "tools" / fw.LEDGER_NAME
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return p


@pytest.fixture()
def mirrored(tmp_path):
    """A real git main checkout and linked worktree. The worktree's ledger holds W_ROW;
    main's holds its own review and the mirror of W_ROW (as codex_verify writes it)."""
    main = tmp_path / "main"
    (main / "tools").mkdir(parents=True)
    (main / "tools" / "x.py").write_text("x = 1\n", encoding="utf-8")
    _git(main.parent, "init", "-q", "-b", "main", str(main))
    _git(main, "add", "-A")
    _git(main, "-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-q", "-m", "one")
    wt = tmp_path / "wt"
    _git(main, "worktree", "add", "-q", "-b", "feature", str(wt))
    main, wt = main.resolve(), wt.resolve()
    _workstream(main, [NEXT])               # only main has data/, as in the real repo
    _write_ledger(wt, [W_ROW])
    _write_ledger(main, [MAIN_OWN, {**W_ROW, "worktree": str(wt)}])
    return main, wt


def _rows(root):
    return [json.loads(ln) for ln in fw.read_lines(fw.ledger_path(root))]


def _cli(capsys, root, *args):
    rc = fw.main(["--repo-root", str(root), *args])
    cap = capsys.readouterr()
    return rc, (json.loads(cap.out) if cap.out.strip() else None), cap.err


def test_set_in_a_worktree_updates_the_mirrored_row_in_main(mirrored, capsys):
    main, wt = mirrored
    before_main_own = fw.read_lines(fw.ledger_path(main))[0]
    rc, out, err = _cli(capsys, wt, "set", "1.F2", "--disposition", "parked", "--why", "freeze", *PARK_ARGS)
    assert rc == 0 and out["mirrored"] is True
    w = _rows(wt)[0]["findings"][1]
    m = _rows(main)[1]["findings"][1]
    assert (m["disposition"], m["why"], m["dispositioned"]) == ("parked", "freeze", w["dispositioned"])
    assert fw.read_lines(fw.ledger_path(main))[0] == before_main_own       # main's own row untouched
    assert _rows(main)[1]["findings"][0] == W_ROW["findings"][0]           # the other finding untouched


def test_accept_in_a_worktree_reaches_main_and_a_later_set_clears_it_there(mirrored, capsys):
    main, wt = mirrored
    rc, out, _ = _cli(capsys, wt, "accept", "1.F1", "--why", "ship it")
    assert rc == 0 and out["mirrored"] is True
    w, m = _rows(wt)[0]["findings"][0], _rows(main)[1]["findings"][0]
    for k in fw.ACCEPT_FIELDS:
        assert m[k] == w[k]
    rc, out, _ = _cli(capsys, wt, "set", "1.F1", "--disposition", "fixed", "--why", "done", "--force")
    assert rc == 0 and out["mirrored"] is True
    m = _rows(main)[1]["findings"][0]
    assert m["disposition"] == "fixed" and not any(k in m for k in fw.ACCEPT_FIELDS)


def _assert_written_not_mirrored(rc, out, err):
    """A worktree write whose mirror failed: exit 3 (not 0, not 2), the code on stdout and
    stderr, and the instruction to rerun the mirror (Fable 2251497cb6 F2, org 2026-12-02)."""
    assert rc == 3 and out["mirrored"] is False and out["code"] == "written_not_mirrored"
    assert "stands" in out["warning"] and "mirror must be rerun" in out["warning"]
    tail = json.loads(err.strip().splitlines()[-1])
    assert tail == {"code": "written_not_mirrored", "warning": out["warning"]}


def _main_unchanged_after_set(capsys, main, wt, expect_in_err):
    before = fw.ledger_path(main).read_bytes() if fw.ledger_path(main).exists() else None
    rc, out, err = _cli(capsys, wt, "set", "1.F2", "--disposition", "parked", "--why", "w", *PARK_ARGS)
    _assert_written_not_mirrored(rc, out, err)
    assert _rows(wt)[0]["findings"][1]["disposition"] == "parked"          # the worktree write stands
    after = fw.ledger_path(main).read_bytes() if fw.ledger_path(main).exists() else None
    assert after == before
    for s in expect_in_err:
        assert s in err


def test_no_mirrored_row_warns_with_the_rows_identity_and_changes_nothing(mirrored, capsys):
    main, wt = mirrored
    _write_ledger(main, [MAIN_OWN])
    _main_unchanged_after_set(capsys, main, wt,
                              [W_ROW["report"], W_ROW["model"], W_ROW["recorded"]])


def test_mains_own_review_with_the_same_identity_is_never_overwritten(mirrored, capsys):
    main, wt = mirrored
    _write_ledger(main, [MAIN_OWN, dict(W_ROW)])                           # no worktree field
    _main_unchanged_after_set(capsys, main, wt, [W_ROW["report"]])


def test_another_worktrees_mirror_is_not_touched(mirrored, capsys, tmp_path):
    main, wt = mirrored
    _write_ledger(main, [MAIN_OWN, {**W_ROW, "worktree": str(tmp_path / "other")}])
    _main_unchanged_after_set(capsys, main, wt, [W_ROW["report"]])


def test_two_matching_mirrors_are_ambiguous_and_change_nothing(mirrored, capsys):
    main, wt = mirrored
    mirror = {**W_ROW, "worktree": str(wt)}
    _write_ledger(main, [MAIN_OWN, mirror, mirror])
    _main_unchanged_after_set(capsys, main, wt, [W_ROW["report"]])


def test_a_mirror_without_that_finding_id_changes_nothing(mirrored, capsys):
    main, wt = mirrored
    _write_ledger(main, [MAIN_OWN, {**W_ROW, "worktree": str(wt),
                                    "findings": [W_ROW["findings"][0]]}])
    _main_unchanged_after_set(capsys, main, wt, ["F2"])


def test_a_missing_main_ledger_is_not_created(mirrored, capsys):
    main, wt = mirrored
    fw.ledger_path(main).unlink()
    _main_unchanged_after_set(capsys, main, wt, [W_ROW["report"]])
    assert not fw.ledger_path(main).exists()


def test_a_worktree_recorded_through_a_symlink_still_matches(mirrored, capsys, tmp_path):
    main, wt = mirrored
    link = tmp_path / "wt-link"
    link.symlink_to(wt)
    _write_ledger(main, [MAIN_OWN, {**W_ROW, "worktree": str(link)}])
    rc, out, _ = _cli(capsys, wt, "set", "1.F2", "--disposition", "parked", "--why", "w", *PARK_ARGS)
    assert rc == 0 and out["mirrored"] is True
    assert _rows(main)[1]["findings"][1]["disposition"] == "parked"


def test_outside_a_worktree_no_resolver_runs_and_mirrored_is_null(repo, capsys, monkeypatch):
    def boom(root):
        raise AssertionError("resolver called outside a worktree")
    monkeypatch.setattr(cv, "_main_checkout", boom)
    rc, out, _ = _cli(capsys, repo, "set", "1.F2", "--disposition", "parked", "--why", "w", *PARK_ARGS)
    assert rc == 0 and out["mirrored"] is None


def test_a_resolver_failure_warns_and_the_worktree_write_stands(mirrored, capsys, monkeypatch):
    main, wt = mirrored
    def boom(root):
        raise RuntimeError("cannot find the main checkout")
    monkeypatch.setattr(cv, "_main_checkout", boom)
    _main_unchanged_after_set(capsys, main, wt, ["cannot find the main checkout"])


def test_inside_a_test_run_a_real_main_ledger_is_never_written(mirrored, capsys, monkeypatch):
    main, wt = mirrored
    monkeypatch.setattr(cv, "_real_ledger_roots", lambda: {main})
    _main_unchanged_after_set(capsys, main, wt, ["real ledger"])


def test_a_failed_worktree_write_never_reaches_main(mirrored, capsys):
    main, wt = mirrored
    before = fw.ledger_path(main).read_bytes()
    rc, out, err = _cli(capsys, wt, "set", "1.F9", "--disposition", "parked", "--why", "w", *PARK_ARGS)
    assert rc == 2 and out == json.loads(err)
    assert fw.ledger_path(main).read_bytes() == before


def test_a_resolver_that_finds_no_main_checkout_means_no_mirror(mirrored, capsys, monkeypatch):
    """codex_verify's mirror treats a None main checkout as 'nothing to mirror' (None, no
    warning); the disposition sync agrees."""
    main, wt = mirrored
    before = fw.ledger_path(main).read_bytes()
    monkeypatch.setattr(cv, "_main_checkout", lambda root: None)
    rc, out, err = _cli(capsys, wt, "set", "1.F2", "--disposition", "parked", "--why", "w", *PARK_ARGS)
    assert rc == 0 and out["mirrored"] is None and err == ""
    assert fw.ledger_path(main).read_bytes() == before


def test_a_malformed_main_line_after_the_mirror_is_kept_and_does_not_double_match(mirrored, capsys):
    main, wt = mirrored
    p = fw.ledger_path(main)
    p.write_text(p.read_text(encoding="utf-8") + MALFORMED + "\n", encoding="utf-8")
    rc, out, _ = _cli(capsys, wt, "set", "1.F2", "--disposition", "parked", "--why", "w", *PARK_ARGS)
    assert rc == 0 and out["mirrored"] is True
    assert fw.read_lines(p)[-1] == MALFORMED
    assert json.loads(fw.read_lines(p)[1])["findings"][1]["disposition"] == "parked"


def test_duplicate_finding_ids_in_mains_mirror_are_never_resolved_first_match(mirrored, capsys):
    """The same rule _edit_finding keeps: two findings with one id do not identify a record."""
    main, wt = mirrored
    dup = W_ROW["findings"][1]
    _write_ledger(main, [MAIN_OWN, {**W_ROW, "worktree": str(wt),
                                    "findings": [W_ROW["findings"][0], dup, dict(dup)]}])
    # Main's findings differ from the worktree row's, so the signature does not match: the
    # set warns and writes nothing, never picking the first F2.
    _main_unchanged_after_set(capsys, main, wt, ["0 mirrored rows"])



# --- Codex findings-durable r1 (2026-11-16): F1 and F2 -------------------------------------

def test_the_worktree_lock_is_held_while_main_is_updated(mirrored, capsys, monkeypatch):
    """F1: the worktree lock was released before the main update, so two sessions could
    interleave and an older captured disposition could win in main. The worktree write and
    the main update now happen under one hold of the worktree ledger's lock."""
    import contextlib
    import inbox_lock
    main, wt = mirrored
    held, seen = [], []
    real_lock, real_update = inbox_lock.file_lock, inbox_lock.atomic_update

    @contextlib.contextmanager
    def tracking_lock(path, *a, **k):
        with real_lock(path, *a, **k):
            held.append(Path(path).resolve())
            try:
                yield
            finally:
                held.remove(Path(path).resolve())

    def tracking_update(path, transform, *a, **k):
        seen.append((Path(path).resolve(), list(held)))
        return real_update(path, transform, *a, **k)
    monkeypatch.setattr(inbox_lock, "file_lock", tracking_lock)
    monkeypatch.setattr(inbox_lock, "atomic_update", tracking_update)
    rc, out, _ = _cli(capsys, wt, "set", "1.F2", "--disposition", "parked", "--why", "w", *PARK_ARGS)
    assert rc == 0 and out["mirrored"] is True
    main_updates = [h for p, h in seen if p == fw.ledger_path(main).resolve()]
    assert main_updates and fw.ledger_path(wt).resolve() in main_updates[0]


def _two_runs(wt, main, s1, s2, mirror_both=True):
    r1 = {**W_ROW, "findings": [{"id": "F1", "severity": "P1", "summary": s1, "disposition": None}]}
    r2 = {**W_ROW, "findings": [{"id": "F1", "severity": "P1", "summary": s2, "disposition": None}]}
    _write_ledger(wt, [r1, r2])
    mirrors = [{**r1, "worktree": str(wt)}] + ([{**r2, "worktree": str(wt)}] if mirror_both else [])
    _write_ledger(main, [MAIN_OWN] + mirrors)


def test_runs_sharing_a_key_each_reach_only_their_own_mirror(mirrored, capsys):
    """F2: two runs with one (report, model, recorded) are told apart by their findings."""
    main, wt = mirrored
    _two_runs(wt, main, "first", "second")
    rc, out, _ = _cli(capsys, wt, "set", "2.F1", "--disposition", "parked", "--why", "run two", *PARK_ARGS)
    assert rc == 0 and out["mirrored"] is True
    rows = _rows(main)
    assert rows[1]["findings"][0].get("disposition") is None          # run one untouched
    assert rows[2]["findings"][0]["why"] == "run two"


def test_a_set_never_lands_on_another_runs_mirror_with_the_same_key(mirrored, capsys):
    """F2, Codex's reproduction: main holds only run one's mirror (as the old dedupe left
    it). A set on run two must not be written onto run one's finding."""
    main, wt = mirrored
    _two_runs(wt, main, "first", "second", mirror_both=False)
    _main_unchanged_after_set_addr(capsys, main, wt, "2.F1", [W_ROW["report"]])


def test_two_runs_with_identical_findings_are_ambiguous(mirrored, capsys):
    main, wt = mirrored
    _two_runs(wt, main, "same", "same")
    _main_unchanged_after_set_addr(capsys, main, wt, "2.F1", ["2 mirrored rows"])


def test_a_disposition_on_one_run_leaves_the_other_runs_match_intact(mirrored, capsys):
    """b2's edge case (ii): dispositions are not in the signature, so after run one is
    dispositioned (in both copies) run two still matches only its own mirror, and run one
    still matches its own on a later --force."""
    main, wt = mirrored
    _two_runs(wt, main, "first", "second")
    for args in (("1.F1", "parked", "one"), ("2.F1", "parked", "two"), ("1.F1", "fixed", "one again")):
        park = PARK_ARGS if args[1] == "parked" else ()
        rc, out, _ = _cli(capsys, wt, "set", args[0], "--disposition", args[1], "--why", args[2],
                          *park, "--force")
        assert rc == 0 and out["mirrored"] is True
    rows = _rows(main)
    assert (rows[1]["findings"][0]["why"], rows[2]["findings"][0]["why"]) == ("one again", "two")


def _main_unchanged_after_set_addr(capsys, main, wt, addr, expect_in_err):
    before = fw.ledger_path(main).read_bytes()
    rc, out, err = _cli(capsys, wt, "set", addr, "--disposition", "parked", "--why", "w", *PARK_ARGS)
    _assert_written_not_mirrored(rc, out, err)
    assert fw.ledger_path(main).read_bytes() == before
    for s in expect_in_err:
        assert s in err


# --- Part B amendment 2 (org, 2026-11-16): mirrors carry worktree_run; fail closed ---------

def _pos_mirror(wt, row, run):
    return {**row, "worktree": str(wt), "worktree_run": run}


def test_a_positioned_mirror_is_matched_by_its_run_number(mirrored, capsys):
    main, wt = mirrored
    _write_ledger(main, [MAIN_OWN, _pos_mirror(wt, W_ROW, 1)])
    rc, out, _ = _cli(capsys, wt, "set", "1.F2", "--disposition", "parked", "--why", "w", *PARK_ARGS)
    assert rc == 0 and out["mirrored"] is True
    assert _rows(main)[1]["findings"][1]["disposition"] == "parked"


def test_a_legacy_mirror_without_worktree_run_still_syncs_by_identity(mirrored, capsys):
    """Rows mirrored before amendment 2 (main row 951 on 2026-11-16) have no worktree_run;
    they keep the identity-only match."""
    main, wt = mirrored
    assert "worktree_run" not in _rows(main)[1]
    rc, out, _ = _cli(capsys, wt, "set", "1.F2", "--disposition", "parked", "--why", "w", *PARK_ARGS)
    assert rc == 0 and out["mirrored"] is True


def test_two_colliding_legacy_mirrors_still_warn_and_write_nothing(mirrored, capsys):
    """Defensive: two legacy mirrors with one identity (no position to tell them apart)."""
    main, wt = mirrored
    m = {**W_ROW, "worktree": str(wt)}
    _write_ledger(main, [MAIN_OWN, m, m])
    _main_unchanged_after_set(capsys, main, wt, ["2 mirrored rows"])


def test_a_position_past_the_end_of_the_worktree_ledger_refuses(mirrored, capsys):
    """Fail closed: a mirror pointing past the worktree ledger means positions shifted."""
    main, wt = mirrored
    _write_ledger(main, [MAIN_OWN, _pos_mirror(wt, W_ROW, 1), _pos_mirror(wt, W_ROW, 5)])
    _main_unchanged_after_set(capsys, main, wt, ["REFUSED", "past the end"])


def test_a_position_whose_identity_differs_refuses(mirrored, capsys):
    main, wt = mirrored
    other = {**W_ROW, "report": "output/analysis/someone-else.md"}
    _write_ledger(main, [MAIN_OWN, _pos_mirror(wt, other, 1)])
    _main_unchanged_after_set(capsys, main, wt, ["REFUSED", "identity"])


def test_this_runs_identity_at_another_position_refuses(mirrored, capsys):
    """The run's identity is mirrored, but at run 2 while the address is run 1: a shift."""
    main, wt = mirrored
    _write_ledger(wt, [W_ROW, dict(ROW_2)])
    _write_ledger(main, [MAIN_OWN, _pos_mirror(wt, W_ROW, 2)])
    _main_unchanged_after_set(capsys, main, wt, ["REFUSED", "run 2"])


# --- S4b (overnight 2026-11-24): a disposition of a worktree's run, set from MAIN, refuses
# with the command to run in the worktree. L2 set its Codex dispositions from main; main's
# mirror changed, the worktree copy did not, and the pre-push gate run from the worktree
# refused with '1 unresolved P0: 1.F1'. open_p0_against(wt, ...) below is that gate's read.

import cross_model_gate as cmg  # noqa: E402

W_OPEN = {**W_ROW, "findings": [
    {"id": "F1", "severity": "P0", "summary": "a P0", "disposition": None},
    {"id": "F2", "severity": "P1", "summary": "a P1", "disposition": None},
]}
TOOL = "PYTHONIOENCODING=utf-8 python3 tools/finding_write.py"


@pytest.fixture()
def l2(mirrored):
    main, wt = mirrored
    _write_ledger(wt, [W_OPEN])
    _write_ledger(main, [MAIN_OWN, {**W_OPEN, "worktree": str(wt), "worktree_run": 1}])
    return main, wt


def _bytes(root):
    return fw.ledger_path(root).read_bytes()


def _normalized(rows):
    """Ledger rows with the write's clock fields blanked, so two writes a second apart compare."""
    out = json.loads(json.dumps(rows))
    for r in out:
        for f in r.get("findings") or []:
            for k in ("dispositioned", "accepted_at", "mirrored_at"):
                if k in f:
                    f[k] = "<time>"
    return out


# drain-1203 (friction row 2026-11-25..2026-12-02, 28 fires): from main, a run whose worktree
# is live AND whose position there is recorded is written by running the command the S4b
# refusal printed, in that worktree. The S4b reason (no second row matcher writing the
# worktree copy from main) still holds: the write goes through the worktree's own path.

def test_l2_set_from_main_runs_the_printed_command_in_the_worktree(l2, capsys):
    main, wt = l2
    assert cmg.open_p0_against(wt, {"tools/x.py"})             # the gate refuses today
    rc, out, err = _cli(capsys, main, "set", "2.F1", "--disposition", "fixed", "--why", "done")
    assert rc == 0, err
    assert out["ran_in_worktree"] == str(wt) and out["worktree_addr"] == "1.F1"
    assert out["mirrored"] is True and out["disposition"] == "fixed"
    assert not cmg.open_p0_against(wt, {"tools/x.py"})         # the worktree's gate now passes
    assert _rows(wt)[0]["findings"][0]["disposition"] == "fixed"
    assert _rows(main)[1]["findings"][0]["disposition"] == "fixed"
    assert _rows(main)[0] == MAIN_OWN                             # main's own row untouched


@pytest.mark.parametrize("verb", [
    ["set", "{a}", "--disposition", "fixed", "--why", "done"],
    ["set", "{a}", "--disposition", "fixed", "--why", "w", "--force"],
])
def test_the_rerun_writes_exactly_what_the_pasted_command_writes(mirrored, capsys, tmp_path, verb):
    """Two identical pairs: one written from main, one by the pasted command in the
    worktree. Both ledgers, in both checkouts, end equal (clock fields aside)."""
    import shutil
    main, wt = mirrored
    _write_ledger(wt, [W_OPEN])
    _write_ledger(main, [MAIN_OWN, {**W_OPEN, "worktree": str(wt), "worktree_run": 1}])
    snap = {r: _rows(r) for r in (main, wt)}
    rc_a, _, err_a = _cli(capsys, main, *[v.format(a="2.F1") for v in verb])
    after_main = {r: _rows(r) for r in (main, wt)}
    for r, rows in snap.items():                                   # reset, then paste
        _write_ledger(r, rows)
    rc_b, _, err_b = _cli(capsys, wt, *[v.format(a="1.F1") for v in verb])
    after_paste = {r: _rows(r) for r in (main, wt)}
    assert rc_a == rc_b == 0, (err_a, err_b)
    assert {r: _normalized(v) for r, v in after_main.items()} == \
        {r: _normalized(v) for r, v in after_paste.items()}
    assert after_main[wt] != snap[wt]                              # something was written


def test_accept_from_main_runs_in_the_worktree(l2, capsys):
    main, wt = l2
    _cli(capsys, wt, "set", "1.F1", "--disposition", "parked", "--why", "later", *PARK_ARGS)
    rc, out, err = _cli(capsys, main, "accept", "2.F1", "--why", "ship")
    assert rc == 0, err
    assert out["ran_in_worktree"] == str(wt) and out["worktree_addr"] == "1.F1"
    assert _rows(wt)[0]["findings"][0]["accepted_why"] == "ship"
    assert _rows(main)[1]["findings"][0]["accepted_why"] == "ship"


def test_an_error_in_the_worktree_is_reported_and_writes_nothing(l2, capsys):
    """The worktree write refuses (already dispositioned, no --force): rc 2, nothing changes
    in either checkout."""
    main, wt = l2
    _cli(capsys, wt, "set", "1.F1", "--disposition", "parked", "--why", "later", *PARK_ARGS)
    before = (_bytes(main), _bytes(wt))
    rc, out, err = _cli(capsys, main, "set", "2.F1", "--disposition", "fixed", "--why", "w")
    assert rc == 2 and out == json.loads(err) and "already dispositioned" in json.loads(err)["error"]
    assert (_bytes(main), _bytes(wt)) == before


def test_a_library_caller_still_gets_the_refusal(l2):
    main, wt = l2
    before = (_bytes(main), _bytes(wt))
    with pytest.raises(ValueError) as exc:
        fw.set_disposition(main, "2.F1", "parked", "w", **PARK)
    assert isinstance(exc.value, fw.WorktreeRun) and exc.value.addr == "1.F1"
    assert "nothing was written" in str(exc.value)
    assert (_bytes(main), _bytes(wt)) == before


def test_set_from_main_without_a_recorded_position_points_to_list(mirrored, capsys):
    main, wt = mirrored                    # main's mirror has a worktree but no worktree_run
    before = _bytes(main)
    rc, _, err = _cli(capsys, main, "set", "2.F2", "--disposition", "parked", "--why", "w", *PARK_ARGS)
    msg = json.loads(err)["error"]
    assert rc == 2 and _bytes(main) == before
    assert f"cd {wt} && {TOOL} list" in msg and W_ROW["report"] in msg
    assert msg.endswith(f"cd {wt} && {TOOL} set <run>.F2 --disposition parked --why w "
                        f"--root-cause '{CAUSE}' --next-item {ITEM}")


def test_set_from_main_on_a_gone_worktrees_row_writes_main(l2, capsys):
    import shutil
    main, wt = l2
    shutil.rmtree(wt)
    rc, out, _ = _cli(capsys, main, "set", "2.F1", "--disposition", "parked", "--why", "w", *PARK_ARGS)
    assert rc == 0 and out["mirrored"] is None
    assert _rows(main)[1]["findings"][0]["disposition"] == "parked"


def test_set_from_main_on_a_row_naming_a_plain_directory_writes_main(mirrored, capsys, tmp_path):
    main, wt = mirrored
    plain = tmp_path / "plain"
    (plain / ".git").mkdir(parents=True)          # a directory, not a linked worktree's file
    _write_ledger(main, [MAIN_OWN, {**W_OPEN, "worktree": str(plain), "worktree_run": 1}])
    rc, _, _ = _cli(capsys, main, "set", "2.F1", "--disposition", "parked", "--why", "w", *PARK_ARGS)
    assert rc == 0 and _rows(main)[1]["findings"][0]["disposition"] == "parked"


def test_set_from_main_on_mains_own_row_is_unchanged(l2, capsys):
    main, _wt = l2
    rc, _, _ = _cli(capsys, main, "set", "1.F1", "--disposition", "parked", "--why", "w", *PARK_ARGS)
    assert rc == 0 and _rows(main)[0]["findings"][0]["disposition"] == "parked"


@pytest.mark.parametrize("bad", [None, "", 7, ["x"]])
def test_live_worktree_ignores_a_missing_or_non_string_field(bad):
    assert fw.live_worktree({"worktree": bad}) is None


def test_a_boolean_worktree_run_is_not_taken_for_a_position(l2, capsys):
    main, wt = l2
    _write_ledger(main, [MAIN_OWN, {**W_OPEN, "worktree": str(wt), "worktree_run": True}])
    rc, _, err = _cli(capsys, main, "set", "2.F1", "--disposition", "parked", "--why", "w", *PARK_ARGS)
    assert rc == 2 and "<run>.F1" in json.loads(err)["error"]


def test_a_keyerror_message_is_printed_without_its_quotes(repo, capsys):
    rc, _, err = _cli(capsys, repo, "set", "9.F1", "--disposition", "fixed", "--why", "w")
    assert rc == 2 and json.loads(err)["error"].startswith("no run 9")


def _printed_commands(msg):
    """Every command the refusal prints: each starts where the tool is named."""
    import re
    return [m.start() for m in re.finditer(re.escape(TOOL), msg)]


@pytest.mark.parametrize("positioned", [False])
@pytest.mark.parametrize("verb", [["set", "2.F1", "--disposition", "fixed", "--why", "w"],
                                  ["accept", "2.F1", "--why", "w"]])
def test_every_command_the_refusal_prints_starts_with_the_cd(l2, capsys, positioned, verb):
    """Org b7 (S4b Grok r1 F1, ruled a P0 in effect): run numbers differ per ledger, so a
    printed command without the cd, pasted from main, dispositions main's row at that
    number. Each command the refusal prints must carry it."""
    main, wt = l2
    row = {**W_OPEN, "worktree": str(wt)}
    if positioned:
        row["worktree_run"] = 1
    _write_ledger(main, [MAIN_OWN, row])
    rc, _, err = _cli(capsys, main, *verb)
    msg = json.loads(err)["error"]
    starts = _printed_commands(msg)
    assert rc == 2 and len(starts) == (1 if positioned else 2)
    prefix = f"cd {wt} && "
    for at in starts:
        assert msg[:at].endswith(prefix), msg


def test_the_positioned_refusal_text_still_starts_every_command_with_the_cd(l2):
    """b7 on the positioned refusal, now carried by WorktreeRun for library callers."""
    main, wt = l2
    with pytest.raises(fw.WorktreeRun) as exc:
        fw.accept(main, "2.F1", "w")
    msg = str(exc.value)
    starts = _printed_commands(msg)
    assert len(starts) == 1 and msg[:starts[0]].endswith(f"cd {wt} && ")
    assert msg.endswith(f"cd {wt} && {TOOL} accept 1.F1 --why w")


# --- parked-debt: how many parked P0s rest on which acceptance (N7, 2026-11-29) ------------

def _p0(fid, disposition="parked", accepted_by=None, severity="P0"):
    f = {"id": fid, "severity": severity, "summary": f"s {fid}",
         "disposition": disposition, "why": "w" if disposition else None}
    if accepted_by:
        f.update(accepted_by=accepted_by, accepted_at="2026-10-14T00:00:00+00:00",
                 accepted_why="because")
    return f


DEBT_ROW = {
    "recorded": "2026-11-20T09:00:00+00:00", "model": "codex", "target": "t",
    "report": "output/analysis/debt-r1.md", "paths": ["tools/x.py"], "waived": False,
    "findings": [
        _p0("F1", accepted_by="owner"),                        # finding-specific
        _p0("F2", accepted_by=fw.LEGACY_ACCEPTOR),             # blanket only
        _p0("F3"),                                             # not accepted
        _p0("F4", severity="P1"),                              # parked P1: not counted
        _p0("F5", disposition=None),                           # open P0: not counted
        _p0("F6", disposition="fixed"),                        # fixed P0: not counted
    ],
}
OTHER_DEBT_ROW = {
    "recorded": "2026-11-21T09:00:00+00:00", "model": "grok", "target": "t2",
    "report": "output/analysis/debt-r2.md", "paths": ["tools/y.py"], "waived": False,
    "findings": [_p0("F1"), _p0("F2", accepted_by=fw.LEGACY_ACCEPTOR)],
}


@pytest.fixture()
def debt_repo(tmp_path):
    root = tmp_path / "debt"
    # The same run twice: main's mirror of a worktree run appended a second time (the
    # second carries worktree_run, the first predates it). One finding, counted once.
    _write_ledger(root, [
        DEBT_ROW, MALFORMED_ROW_SENTINEL, OTHER_DEBT_ROW,
        {**OTHER_DEBT_ROW, "worktree": "/gone/wt"},
        {**OTHER_DEBT_ROW, "worktree": "/gone/wt", "worktree_run": 4},
    ])
    return root


MALFORMED_ROW_SENTINEL = {"not": "a review row"}      # no findings: contributes nothing


def test_parked_debt_splits_parked_P0s_into_three_buckets(debt_repo):
    out = fw.parked_debt(debt_repo)
    assert out["specific"] == 1
    assert out["legacy_only"] == 2
    assert out["not_accepted"] == 2
    assert out["total"] == 5
    assert out["ledger"] == str(fw.ledger_path(debt_repo))


def test_parked_debt_counts_a_mirrored_duplicate_once(debt_repo):
    out = fw.parked_debt(debt_repo)
    assert out["duplicates_skipped"] == 4            # 2 parked P0s x 2 extra copies
    assert (out["specific"], out["legacy_only"], out["not_accepted"]) == (1, 2, 2)


@pytest.mark.parametrize("accepted_first", [True, False])
def test_parked_debt_duplicate_copies_that_disagree_count_in_the_less_accepted_bucket(
        tmp_path, accepted_first):
    """A copy accepted in one row and not in its duplicate is still debt: never understate."""
    root = tmp_path / "r"
    accepted = {**OTHER_DEBT_ROW, "findings": [_p0("F1", accepted_by="owner"),
                                                OTHER_DEBT_ROW["findings"][1]]}
    # row_identity ignores acceptance fields, so these two rows are one run.
    rows = [accepted, {**OTHER_DEBT_ROW, "worktree": "/gone/wt"}]
    _write_ledger(root, rows if accepted_first else rows[::-1])
    out = fw.parked_debt(root)
    assert (out["specific"], out["legacy_only"], out["not_accepted"]) == (0, 1, 1)


def test_parked_debt_has_no_list_option(debt_repo, capsys):
    with pytest.raises(SystemExit) as exc:
        fw.main(["--repo-root", str(debt_repo), "parked-debt", "--list"])
    assert exc.value.code == 2 and "--list" in capsys.readouterr().err


def test_parked_debt_on_a_missing_ledger_is_zero(tmp_path):
    out = fw.parked_debt(tmp_path)
    assert (out["total"], out["specific"], out["legacy_only"], out["not_accepted"]) == (0, 0, 0, 0)


def test_cli_parked_debt_is_read_only_and_exits_0(debt_repo, capsys):
    before = fw.ledger_path(debt_repo).read_bytes()
    rc, out, _ = _cli(capsys, debt_repo, "parked-debt")
    assert rc == 0
    assert out["total"] == 5 and "addresses" not in out
    assert fw.ledger_path(debt_repo).read_bytes() == before


def test_parked_debt_agrees_with_list_parked_before_dedup(debt_repo):
    """One reader: the rows parked-debt sees are the rows `list --parked` prints."""
    listed = [f for f in fw.collect(debt_repo, parked_only=True, severity="P0")]
    out = fw.parked_debt(debt_repo)
    assert len(listed) == out["total"] + out["duplicates_skipped"]


# --- B6 (drain-1203): an error prints its JSON on stdout too, exit stays 2 -------------------
# Friction row 2026-11-26..2026-12-01 (20 fires): callers parsing stdout of a refused set got
# an empty string. pipe_write's contract since 5f22a203.

@pytest.mark.parametrize("argv", [
    ["set", "9.F1", "--disposition", "fixed", "--why", "w"],
    ["set", "1.F1", "--disposition", "fixed", "--why", " "],
    ["accept", "9.F1", "--why", "w"],
])
def test_an_error_prints_the_same_json_on_stdout_and_stderr_with_exit_2(repo, capsys, argv):
    rc, out, err = _cli(capsys, repo, *argv)
    assert rc == 2
    assert out is not None and set(out) == {"error"} and out["error"]
    assert out == json.loads(err)


def test_the_cli_error_parses_from_stdout_in_a_subprocess(repo):
    """The failing shape itself: a separate process, stdout read alone."""
    r = subprocess.run([sys.executable, str(Path(fw.__file__)), "--repo-root", str(repo),
                        "set", "9.F1", "--disposition", "fixed", "--why", "w"],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 2
    assert json.loads(r.stdout)["error"].startswith("no run 9")


# --- the rerun's two preconditions (Codex 2336.F1; Fable 2251497cb6 F1, F5) ------------------

def _refusal(capsys, main, *argv):
    rc, out, err = _cli(capsys, main, *argv)
    assert rc == 2 and out == json.loads(err), (rc, out, err)
    return out


def test_rerun_refuses_a_directory_with_a_git_file_that_is_no_worktree(l2, capsys, tmp_path):
    """Codex's repro: a directory holding a regular .git file and a ledger with the finding."""
    main, _wt = l2
    other = tmp_path / "other"
    (other / "tools").mkdir(parents=True)
    (other / ".git").write_text("gitdir: /nonexistent/x\n", encoding="utf-8")
    _write_ledger(other, [W_OPEN])
    _write_ledger(main, [MAIN_OWN, {**W_OPEN, "worktree": str(other), "worktree_run": 1}])
    before = (_bytes(main), _bytes(other))
    out = _refusal(capsys, main, "set", "2.F1", "--disposition", "fixed", "--why", "w")
    assert out["code"] == "worktree_not_this_repo" and "nothing was written" in out["error"]
    assert (_bytes(main), _bytes(other)) == before


def test_rerun_refuses_a_worktree_of_another_repository(l2, capsys, tmp_path):
    main, _wt = l2
    repo2 = tmp_path / "repo2"
    (repo2 / "tools").mkdir(parents=True)
    (repo2 / "tools" / "y.py").write_text("y = 1\n", encoding="utf-8")
    _git(tmp_path, "init", "-q", "-b", "main", str(repo2))
    _git(repo2, "add", "-A")
    _git(repo2, "-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-q", "-m", "one")
    wt2 = tmp_path / "wt2"
    _git(repo2, "worktree", "add", "-q", "-b", "f2", str(wt2))
    _write_ledger(wt2, [W_OPEN])
    _write_ledger(main, [MAIN_OWN, {**W_OPEN, "worktree": str(wt2.resolve()), "worktree_run": 1}])
    before = (_bytes(main), _bytes(wt2))
    out = _refusal(capsys, main, "accept", "2.F1", "--why", "ship")
    assert out["code"] == "worktree_not_this_repo"
    assert (_bytes(main), _bytes(wt2)) == before


def test_rerun_refuses_when_the_worktree_run_is_another_run(l2, capsys):
    """A reused worktree path whose ledger holds a different run at that number."""
    main, wt = l2
    _write_ledger(wt, [{**W_OPEN, "report": "output/analysis/other-run.md"}])
    before = (_bytes(main), _bytes(wt))
    out = _refusal(capsys, main, "set", "2.F1", "--disposition", "fixed", "--why", "w")
    assert out["code"] == "worktree_row_mismatch" and f"cd {wt}" in out["error"]
    assert (_bytes(main), _bytes(wt)) == before


def test_rerun_refuses_when_the_recorded_number_is_past_the_worktree_ledger(l2, capsys):
    main, wt = l2
    _write_ledger(main, [MAIN_OWN, {**W_OPEN, "worktree": str(wt), "worktree_run": 5}])
    before = (_bytes(main), _bytes(wt))
    out = _refusal(capsys, main, "set", "2.F1", "--disposition", "fixed", "--why", "w")
    assert out["code"] == "worktree_row_mismatch"
    assert (_bytes(main), _bytes(wt)) == before


def test_the_positioned_set_refusal_text_starts_with_the_cd(l2):
    """Fable 2251497cb6 F5: the set form of the positioned text, as accept's above."""
    main, wt = l2
    with pytest.raises(fw.WorktreeRun) as exc:
        fw.set_disposition(main, "2.F1", "fixed", "w", force=True)
    msg = str(exc.value)
    starts = _printed_commands(msg)
    assert len(starts) == 1 and msg[:starts[0]].endswith(f"cd {wt} && ")
    assert msg.endswith(f"cd {wt} && {TOOL} set 1.F1 --disposition fixed --why w --force")


def test_the_printed_mirror_rerun_command_brings_main_up_to_date(mirrored, capsys, monkeypatch):
    """The command in the written_not_mirrored warning, run once the cause is gone, mirrors."""
    import shlex
    main, wt = mirrored
    real = cv._main_checkout
    monkeypatch.setattr(cv, "_main_checkout", lambda root: (_ for _ in ()).throw(RuntimeError("x")))
    rc, out, err = _cli(capsys, wt, "set", "1.F2", "--disposition", "parked", "--why", "w y", *PARK_ARGS)
    _assert_written_not_mirrored(rc, out, err)
    monkeypatch.setattr(cv, "_main_checkout", real)
    cmd = out["warning"].split("the mirror must be rerun: ", 1)[1]
    cd_part, tool_part = cmd.split(" && ", 1)
    argv = shlex.split(tool_part)
    assert shlex.split(cd_part) == ["cd", str(wt)] and argv[2] == "tools/finding_write.py"
    rc, out, _ = _cli(capsys, wt, *argv[3:])
    assert rc == 0 and out["mirrored"] is True
    m = _rows(main)[1]["findings"][1]
    assert (m["disposition"], m["why"]) == ("parked", "w y")


def test_a_rerun_from_main_whose_mirror_fails_exits_3(l2, capsys, monkeypatch):
    main, wt = l2
    monkeypatch.setattr(cv, "_main_checkout", lambda root: (_ for _ in ()).throw(RuntimeError("x")))
    rc, out, err = _cli(capsys, main, "set", "2.F1", "--disposition", "fixed", "--why", "done")
    _assert_written_not_mirrored(rc, out, err)
    assert out["ran_in_worktree"] == str(wt) and f"cd {wt} && " in out["warning"]
    assert "set 1.F1" in out["warning"]
    assert _rows(wt)[0]["findings"][0]["disposition"] == "fixed"


# --- an acceptance whose mirror failed gives no set command (Fable 2304089870 F1) ------------

def _boom(monkeypatch):
    monkeypatch.setattr(cv, "_main_checkout",
                        lambda root: (_ for _ in ()).throw(RuntimeError("x")))


def test_an_accept_whose_mirror_fails_names_mains_row_and_never_a_set(mirrored, capsys, monkeypatch):
    main, wt = mirrored
    _boom(monkeypatch)
    rc, out, err = _cli(capsys, wt, "accept", "1.F1", "--why", "ship it")
    assert rc == 3 and out["mirrored"] is False and out["code"] == "written_not_mirrored"
    w = out["warning"]
    assert "No command re-mirrors an acceptance" in w and "do NOT run set" in w
    assert "finding_write.py set" not in w and "--force" not in w
    assert f"recorded={W_ROW['recorded']!r}" in w and "finding F1" in w
    assert json.loads(err.strip().splitlines()[-1]) == {"code": "written_not_mirrored",
                                                        "warning": w}
    assert _rows(wt)[0]["findings"][0]["accepted_why"] == "ship it"     # the acceptance stands


def test_an_accept_from_main_whose_mirror_fails_names_the_main_address(l2, capsys, monkeypatch):
    main, wt = l2
    _cli(capsys, wt, "set", "1.F1", "--disposition", "parked", "--why", "later", *PARK_ARGS)
    _boom(monkeypatch)
    rc, out, _ = _cli(capsys, main, "accept", "2.F1", "--why", "ship")
    assert rc == 3 and "main's row 2.F1 still lacks the acceptance" in out["warning"]
    assert "finding_write.py set" not in out["warning"]


def test_the_already_dispositioned_refusal_says_force_clears_an_acceptance(mirrored, capsys):
    main, wt = mirrored
    _cli(capsys, wt, "accept", "1.F1", "--why", "ship it")
    rc, out, _ = _cli(capsys, wt, "set", "1.F1", "--disposition", "fixed", "--why", "w")
    assert rc == 2 and "--force also clears that acceptance" in out["error"]
    # An unaccepted, dispositioned finding: the refusal says nothing about an acceptance.
    _cli(capsys, wt, "set", "1.F2", "--disposition", "parked", "--why", "p", *PARK_ARGS)
    rc, out, _ = _cli(capsys, wt, "set", "1.F2", "--disposition", "fixed", "--why", "w")
    assert rc == 2 and "already dispositioned" in out["error"]
    assert "acceptance" not in out["error"]


# --- a park names its root cause and an open next item (owner, 2026-12-23) ------------------

def test_a_park_stores_both_fields_and_list_shows_them(repo, capsys):
    rc, out, _ = _cli(capsys, repo, "set", "1.F2", "--disposition", "parked", "--why", "w", *PARK_ARGS)
    assert rc == 0 and (out["root_cause"], out["next_item"]) == (CAUSE, ITEM)
    assert {k: _finding(repo, 1, "F2")[k] for k in PARK} == PARK
    got = [f for f in fw.collect(repo) if f["addr"] == "1.F2"][0]
    assert {k: got[k] for k in PARK} == PARK


@pytest.mark.parametrize("args, says", [
    ((), "--root-cause"),
    (("--next-item", ITEM), "--root-cause"),
    (("--root-cause", "  ", "--next-item", ITEM), "--root-cause"),
    (("--root-cause", "two\nlines", "--next-item", ITEM), "--root-cause"),
    (("--root-cause", CAUSE), "--next-item"),
    (("--root-cause", CAUSE, "--next-item", " "), "--next-item"),
    (("--root-cause", CAUSE, "--next-item", "0" * 12), "no open next item"),
])
def test_a_park_without_both_is_refused_with_the_command_to_use(repo, capsys, args, says):
    before = ledger_lines(repo)
    rc, out, _ = _cli(capsys, repo, "set", "1.F2", "--disposition", "parked", "--why", "w", *args)
    assert rc == 2 and says in out["error"].split("Use:")[0]
    assert fw.park_command("1.F2") in out["error"] and "--list" in out["error"]
    assert ledger_lines(repo) == before


def test_a_closed_item_is_refused_and_an_unreadable_workstream_is_named(repo, capsys):
    closed = {"date": "2026-01-03", "closes": ITEM, "by": "commit " + "a" * 40}
    _workstream(repo, [NEXT, closed])
    (repo / "data" / "workstreams" / "broken.md").write_text("no table\n", encoding="utf-8")
    rc, out, _ = _cli(capsys, repo, "set", "1.F2", "--disposition", "parked", "--why", "w", *PARK_ARGS)
    assert rc == 2 and "no open next item" in out["error"] and "broken.md" in out["error"]
    _workstream(repo, [NEXT], name="other.md")            # open in another file
    rc, _, _ = _cli(capsys, repo, "set", "1.F2", "--disposition", "parked", "--why", "w", *PARK_ARGS)
    assert rc == 0


@pytest.mark.parametrize("disposition", ["fixed", "rejected"])
def test_fixed_and_rejected_take_neither_field_and_clear_an_earlier_parks(repo, disposition):
    fw.set_disposition(repo, "1.F2", "parked", "deferred", **PARK)
    for extra in ({"root_cause": CAUSE}, {"next_item": ITEM}):
        with pytest.raises(ValueError, match="parked only"):
            fw.set_disposition(repo, "1.F2", disposition, "done", force=True, **extra)
    fw.set_disposition(repo, "1.F2", disposition, "done", force=True)
    assert not set(PARK) & set(_finding(repo, 1, "F2"))


def test_the_fields_reach_mains_mirror_and_the_rerun_command_keeps_them(mirrored, capsys):
    main, wt = mirrored
    rc, _, _ = _cli(capsys, wt, "set", "1.F2", "--disposition", "parked", "--why", "w", *PARK_ARGS)
    assert rc == 0 and {k: _rows(main)[1]["findings"][1][k] for k in PARK} == PARK
    _write_ledger(main, [MAIN_OWN])
    rc, out, _ = _cli(capsys, wt, "set", "1.F2", "--disposition", "parked", "--why", "w",
                      *PARK_ARGS, "--force")
    assert rc == 3 and out["warning"].endswith(
        f"set 1.F2 --disposition parked --why w --root-cause '{CAUSE}' --next-item {ITEM} --force")


def test_a_row_parked_before_the_rule_stays_valid_everywhere(mirrored, capsys):
    """W_ROW's F1 is parked with only a why: list, parked-debt, accept and the push gate."""
    main, wt = mirrored
    got = [f for f in fw.collect(wt, parked_only=True)]
    assert [(f["addr"], f["root_cause"], f["next_item"]) for f in got] == [("1.F1", None, None)]
    assert fw.parked_debt(wt)["not_accepted"] == 1
    assert cmg.open_p0_against(wt, {"tools/x.py"})
    rc, _, _ = _cli(capsys, wt, "accept", "1.F1", "--why", "ship")
    assert rc == 0 and not cmg.open_p0_against(wt, {"tools/x.py"})


# --- a P0 is rejected only when the other model family agrees (RULING Q111, S5 122626) --------

RAISED = {**ROW_1, "model": "codex", "family": "openai",
          "findings": [{"id": "F1", "severity": "P0", "location": "tools/x.py:3",
                        "summary": "a miss is\n not seen", "disposition": None},
                       {"id": "F2", "severity": "P1", "location": "tools/x.py:9",
                        "summary": "a P1", "disposition": None}]}


def _review(**over) -> dict:
    """A Grok review that was asked the fixed claim about RAISED's F1 and marked it RIGHT."""
    claim = {"claim": 1, "text": fw.rejection_claim(RAISED, RAISED["findings"][0]),
             "verdict": "RIGHT", "why": "read the code"}
    claim.update(over.pop("claim", {}))
    return {"recorded": "2026-09-05T10:00:00+00:00", "target": "t", "model": "grok",
            "family": "xai", "report": "output/analysis/r3.md", "paths": ["tools/x.py"],
            "findings": [], "waived": False, "rc": 0, "verified": True,
            "claims": [claim], **over}


@pytest.fixture()
def agreed(repo):
    """Run 1 raised the P0; run 2 is the agreeing review."""
    _write_ledger(repo, [RAISED, _review()])
    return repo


def _reject(capsys, root, addr="1.F1", *args):
    return _cli(capsys, root, "set", addr, "--disposition", "rejected", "--why", "false", *args)


def test_a_P0_is_rejected_with_the_agreeing_review_and_the_row_names_it(agreed, capsys):
    rc, out, _ = _reject(capsys, agreed, "1.F1", "--agreed-by", "2.1")
    assert rc == 0 and (out["agreed_by"], out["agreed_family"]) == ("2.1", "xai")
    f = _finding(agreed, 1, "F1")
    assert (f["disposition"], f["agreed_by"], f["agreed_family"]) == ("rejected", "2.1", "xai")
    assert [x["agreed_by"] for x in fw.collect(agreed)] == ["2.1", None]
    assert not cmg.open_p0_against(agreed, {"tools/x.py", "tools/cross_model_gate.py"})


def test_a_P0_without_an_agreeing_review_is_refused_and_told_both_ways_out(agreed, capsys):
    before = _bytes(agreed)
    rc, out, _ = _reject(capsys, agreed)
    assert rc == 2 and "--agreed-by" in out["error"]
    assert fw.rejection_claim(RAISED, RAISED["findings"][0]) in out["error"]
    assert "codex_verify.py" in out["error"] and fw.park_command("1.F1") in out["error"]
    assert _bytes(agreed) == before


@pytest.mark.parametrize("review, address, says", [
    # the same provider, under any spelling of its label or family
    ({"model": "codex", "family": "openai"}, "2.1", "same model family"),
    ({"model": "gpt5", "family": None}, "2.1", "same model family"),
    ({"model": "codex", "family": "OpenAI"}, "2.1", "same model family"),
    # the family that wrote the work
    ({"model": "fable", "family": "anthropic"}, "2.1", "wrote the work"),
    # every verdict that is no agreement
    ({"claim": {"verdict": "WRONG"}}, "2.1", "WRONG"),
    ({"claim": {"verdict": "UNPROVEN"}}, "2.1", "UNPROVEN"),
    ({"claim": {"verdict": "WRONG_REASON"}}, "2.1", "WRONG_REASON"),
    ({"claim": {"verdict": None}}, "2.1", "no verdict"),
    # a claim about something else
    ({"claim": {"text": "The defect is only a P2."}}, "2.1", "not the claim"),
    ({"claim": {"text": ""}}, "2.1", "not the claim"),
    # a review that failed
    ({"verified": False}, "2.1", "did not finish"),
    # no such claim, run or address
    ({"claims": []}, "2.1", "no claim"),
    ({"claims": None}, "2.1", "no claim"),
    ({"waived": True, "claims": None}, "2.1", "no claim"),
    ({}, "2.2", "no claim"),
    ({}, "9.1", "no readable review"),
    ({}, "2", "address"),
    ({}, " ", "address"),
])
def test_a_review_that_does_not_agree_is_refused(repo, capsys, monkeypatch, review, address, says):
    monkeypatch.setattr(cmg, "fable_standin_active", lambda *a: False)
    _write_ledger(repo, [RAISED, _review(**review)])
    before = _bytes(repo)
    rc, out, _ = _reject(capsys, repo, "1.F1", "--agreed-by", address)
    assert rc == 2 and says in out["error"].split("The claim:")[0]
    assert _bytes(repo) == before


def test_an_unreadable_review_line_is_refused(repo, capsys):
    fw.ledger_path(repo).write_text(json.dumps(RAISED) + "\n" + MALFORMED + "\n[1]\n",
                                    encoding="utf-8")
    for address in ("2.1", "3.1"):
        rc, out, _ = _reject(capsys, repo, "1.F1", "--agreed-by", address)
        assert rc == 2 and "no readable review" in out["error"]


def test_the_authors_family_agrees_only_while_its_stand_in_window_is_open(repo, capsys, monkeypatch):
    _write_ledger(repo, [RAISED, _review(model="fable", family="anthropic")])
    monkeypatch.setattr(cmg, "fable_standin_active", lambda *a: True)
    rc, out, _ = _reject(capsys, repo, "1.F1", "--agreed-by", "2.1")
    assert rc == 0 and out["agreed_family"] == "anthropic"


def test_the_claim_is_matched_across_line_breaks_and_names_its_finding(repo, capsys):
    text = fw.rejection_claim(RAISED, RAISED["findings"][0])
    assert "\n" not in text and "a miss is not seen" in text and "tools/x.py:3" in text
    # the same words raised by another review are another finding
    other = {**RAISED, "report": "output/analysis/r9.md"}
    assert fw.rejection_claim(other, other["findings"][0]) != text
    _write_ledger(repo, [RAISED, _review(claim={"text": text.replace(" ", "\n  ")})])
    assert _reject(capsys, repo, "1.F1", "--agreed-by", "2.1")[0] == 0


@pytest.mark.parametrize("addr, disposition", [("1.F1", "fixed"), ("1.F2", "rejected")])
def test_agreed_by_goes_with_a_rejected_P0_only(agreed, capsys, addr, disposition):
    before = _bytes(agreed)
    rc, out, _ = _cli(capsys, agreed, "set", addr, "--disposition", disposition, "--why", "w",
                      "--agreed-by", "2.1")
    assert rc == 2 and "--agreed-by goes with" in out["error"]
    assert _bytes(agreed) == before


def test_a_P1_is_rejected_as_before(agreed, capsys):
    rc, out, _ = _reject(capsys, agreed, "1.F2")
    assert rc == 0 and "agreed_by" not in out and "agreed_by" not in _finding(agreed, 1, "F2")


def test_force_does_not_skip_the_agreement_and_a_later_decision_clears_it(agreed, capsys):
    fw.set_disposition(agreed, "1.F1", "fixed", "done")
    assert _reject(capsys, agreed, "1.F1", "--force")[0] == 2
    assert _reject(capsys, agreed, "1.F1", "--force", "--agreed-by", "2.1")[0] == 0
    fw.set_disposition(agreed, "1.F1", "fixed", "done", force=True)
    assert not {"agreed_by", "agreed_family"} & set(_finding(agreed, 1, "F1"))


def _two_checkouts(main, wt):
    """The P0 is run 1 of the worktree and run 2 of main; the agreeing review is main's run 3."""
    _write_ledger(wt, [RAISED])
    _write_ledger(main, [MAIN_OWN, {**RAISED, "worktree": str(wt), "worktree_run": 1}, _review()])


@pytest.mark.parametrize("from_main, addr", [(False, "1.F1"), (True, "2.F1")])
def test_the_address_is_mains_run_number_from_either_checkout(mirrored, capsys, from_main, addr):
    main, wt = mirrored
    _two_checkouts(main, wt)
    rc, out, err = _reject(capsys, main if from_main else wt, addr, "--agreed-by", "3.1")
    assert rc == 0 and out["mirrored"] is True, err
    for f in (_rows(wt)[0]["findings"][0], _rows(main)[1]["findings"][0]):
        assert (f["disposition"], f["agreed_by"], f["agreed_family"]) == ("rejected", "3.1", "xai")


def test_the_printed_reruns_keep_the_address(mirrored, capsys, monkeypatch):
    main, wt = mirrored
    _two_checkouts(main, wt)
    with pytest.raises(fw.WorktreeRun, match=r"--agreed-by 3\.1"):
        fw.set_disposition(main, "2.F1", "rejected", "false", agreed_by="3.1")
    _boom(monkeypatch)
    rc, out, _ = _reject(capsys, wt, "1.F1", "--agreed-by", "3.1")
    assert rc == 3 and out["warning"].endswith(
        "set 1.F1 --disposition rejected --why false --agreed-by 3.1 --force")


@pytest.mark.parametrize("label", [{"model": "codex", "family": "openai"},
                                   {"model": "gpt5", "family": None}])
def test_the_raising_family_is_refused_also_through_a_mirrored_row(mirrored, capsys, label):
    """The agreeing row is a worktree's run, mirrored into main, and by the family that raised it."""
    main, wt = mirrored
    own = _review(**label)
    _write_ledger(wt, [RAISED, own])
    _write_ledger(main, [MAIN_OWN, {**RAISED, "worktree": str(wt), "worktree_run": 1},
                         {**own, "worktree": str(wt), "worktree_run": 2}])
    before = _bytes(main), _bytes(wt)
    for root, addr in ((wt, "1.F1"), (main, "2.F1")):
        rc, out, _ = _reject(capsys, root, addr, "--agreed-by", "3.1")
        assert rc == 2 and "same model family" in out["error"]
    assert (_bytes(main), _bytes(wt)) == before


# --- example-only: open findings that named one input, not the class (RULING Q298 b) --------

def _eo(fid, example_only, disposition=None):
    return {"id": fid, "severity": "P2", "location": "tools/x.py:1", "summary": "s",
            "example_only": example_only, "disposition": disposition}


def test_only_open_example_only_findings_count(tmp_path):
    _write_ledger(tmp_path, [
        {"findings": [_eo("F1", True), _eo("F2", False), _eo("F3", True, "fixed")]},
        {"findings": [{"id": "F1", "severity": "P1", "summary": "no flag"}, _eo("F2", True, " ")]},
    ])
    assert fw.example_only(tmp_path) == {"open_count": 2, "open": [
        {"addr": "1.F1", "severity": "P2", "location": "tools/x.py:1"},
        {"addr": "2.F2", "severity": "P2", "location": "tools/x.py:1"}]}


def test_example_only_must_be_literally_true(tmp_path):
    _write_ledger(tmp_path, [{"findings": [_eo("F1", "yes"), _eo("F2", 1)]}])
    assert fw.example_only(tmp_path)["open_count"] == 0


def test_example_only_on_a_missing_ledger_is_zero(tmp_path):
    assert fw.example_only(tmp_path) == {"open_count": 0, "open": []}


def test_cli_example_only_prints_the_json_and_writes_nothing(tmp_path, capsys):
    _write_ledger(tmp_path, [{"findings": [_eo("F1", True)]}])
    before = fw.ledger_path(tmp_path).read_bytes()
    rc, out, _ = _cli(capsys, tmp_path, "example-only")
    assert rc == 0 and out["open_count"] == 1 and out["open"][0]["addr"] == "1.F1"
    assert fw.ledger_path(tmp_path).read_bytes() == before
