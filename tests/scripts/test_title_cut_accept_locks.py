"""title_cut_ruling.accept shares a lock with every writer of the files it rebuilds from.

S3c (2026-11-25; S5 F1(a), org b7's plan approval). accept rebuilds its list from three
files: the role queue (career_scanner), the cut-scan store (funnel_state.record_scan) and
scan-targets.yaml (act_apply's target commands). Each writer now holds a file_lock on its
own file, and accept holds all three (then the rulings and accepts locks) in one fixed
order. A writer mid-change makes accept refuse; accept running makes a writer wait; the
page render waits at most its lock timeout (2 s), then degrades.

Never observed in the friction log or the funnel-intake log; fixed on severity (it corrupts
accept's view of its inputs). Fixtures only: every root is a tmp_path, never data/.
"""
import contextlib
import json
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tools"))
from tools import title_cut_ruling as tcr  # noqa: E402
from tools import funnel_state as fs  # noqa: E402
from tools.career_scanner import scanner as sc  # noqa: E402
import act_apply as aa  # noqa: E402

NOW = datetime(2026, 1, 7, 15, 0, tzinfo=timezone.utc)
SCAN = "2026-01-06T16:30:00+00:00"
PREV = "2026-01-05T16:30:00+00:00"
FIRST = "2026-01-04T16:30:00+00:00"
SALES = "title in out-of-lane family 'sales'"


def _cut(n):
    return {"company": "Acme Corp", "title": f"Sales Manager {n}", "location": "San Francisco, CA",
            "url": f"https://jobs.example.com/acme/s{n}", "rule": "title_filter", "reason": SALES}


@pytest.fixture
def root(tmp_path, monkeypatch):
    """A root where the morning page has shown SCAN. Sidecar locks go to tmp_path."""
    monkeypatch.setenv("JOBSEARCH_LOCK_DIR", str(tmp_path / "locks"))
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / ".role-queue.json").write_text(
        json.dumps({"scanned_at": SCAN, "cut_at_fetch": [_cut(1), _cut(2)]}))
    (tmp_path / "data" / "calibration").mkdir(parents=True)
    (tmp_path / "data" / "scan-targets.yaml").write_text(
        "companies:\n  - name: Acme Corp\n  - name: Beta Inc\n")
    store = {FIRST: [], PREV: [], SCAN: sorted(c["role_key"] for c in tcr.load_cuts(tmp_path)["cuts"])}
    fs.scans_path(tmp_path).write_text(json.dumps(store))
    return tmp_path


@contextlib.contextmanager
def held_by_another_thread(enter):
    """Hold a writer's lock in a second thread until the block ends. `enter()` returns the
    writer's own lock context, so the test uses each writer's real lock call."""
    got, release = threading.Event(), threading.Event()

    def run():
        with enter():
            got.set()
            release.wait(20)
    t = threading.Thread(target=run)
    t.start()
    assert got.wait(5), "the writer's lock was never taken"
    try:
        yield
    finally:
        release.set()
        t.join(10)


WRITER_LOCKS = {
    "scanner (role queue)": lambda r: sc._queue_lock(r, timeout=5),
    "record_scan (cut-scan store)": lambda r: fs.file_lock(fs.scans_path(r), timeout=5),
    "act_apply (scan-targets)": lambda r: aa._targets_locked(r / "data" / "scan-targets.yaml", False),
}


# --- accept refuses while a writer holds its file -------------------------------------

@pytest.mark.parametrize("writer", sorted(WRITER_LOCKS))
def test_accept_refuses_while_a_writer_holds_an_input(root, writer):
    """Red before S3c: accept read the three inputs unlocked and recorded (exit 0)."""
    with held_by_another_thread(lambda: WRITER_LOCKS[writer](root)):
        code, out = tcr.accept(root, SCAN, now=NOW, lock_timeout=0.3)
    assert code == 2, out
    assert "nothing recorded" in out["error"]
    assert not tcr.accepts_path(root).exists(), "a refused accept must write nothing"


@pytest.mark.parametrize("writer", sorted(WRITER_LOCKS))
def test_accept_waits_for_a_writer_then_records(root, writer):
    def release_soon():
        with WRITER_LOCKS[writer](root):
            time.sleep(0.3)
    t = threading.Thread(target=release_soon)
    t.start()
    time.sleep(0.05)
    code, out = tcr.accept(root, SCAN, now=NOW, lock_timeout=10)
    t.join(10)
    assert code == 0, out
    assert out["accepted"] == 2


# --- writers wait while accept holds the locks ------------------------------------------

@contextlib.contextmanager
def accept_paused_inside(root):
    """Run accept in a thread and hold it inside its locks (after the rebuild)."""
    inside, release = threading.Event(), threading.Event()
    real = tcr.load_rulings
    result = {}

    def pause(r):
        out = real(r)
        inside.set()
        release.wait(20)
        return out
    tcr.load_rulings = pause
    t = threading.Thread(target=lambda: result.update(
        r=tcr.accept(root, SCAN, now=NOW, lock_timeout=5)))
    t.start()
    try:
        assert inside.wait(5)
        yield result
    finally:
        release.set()
        t.join(10)
        tcr.load_rulings = real


def test_record_scan_skips_recording_while_accept_holds_the_store(root):
    """The page render waits at most its lock timeout for an accept (org ruling; Codex s3c
    F2), then degrades: it records nothing for this render and still returns the previous
    scan's keys."""
    later = "2026-01-07T16:30:00+00:00"
    before = fs.scans_path(root).read_text()
    with accept_paused_inside(root) as result:
        t0 = time.monotonic()
        got = fs.record_scan(root, later, ["k1"], lock_timeout=0.2)
        waited = time.monotonic() - t0
    assert waited < 2, "the page render must not wait out accept"
    assert "did not record" in got["error"]
    assert got["previous"] == set(json.loads(before)[SCAN])
    assert later not in json.loads(fs.scans_path(root).read_text())
    assert result["r"][0] == 0
    # The next render, with no accept running, records it.
    assert fs.record_scan(root, later, ["k1"])["error"] is None
    assert later in json.loads(fs.scans_path(root).read_text())


def test_a_target_command_refuses_while_accept_holds_scan_targets(root, monkeypatch, capsys):
    targets = root / "data" / "scan-targets.yaml"
    before = targets.read_text()
    monkeypatch.setattr(aa, "TARGETS_LOCK_TIMEOUT", 0.2)
    monkeypatch.setattr(sys, "argv", ["act_apply.py", "--repo-root", str(root),
                                      "target-add", "Gamma LLC"])
    with accept_paused_inside(root):
        with pytest.raises(SystemExit) as e:
            aa.main()
    assert e.value.code == 1
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])["code"] == "locked"
    assert targets.read_text() == before


def test_a_target_dry_run_takes_no_lock(root, monkeypatch, capsys):
    monkeypatch.setattr(aa, "TARGETS_LOCK_TIMEOUT", 0.2)
    monkeypatch.setattr(sys, "argv", ["act_apply.py", "--repo-root", str(root), "--dry-run",
                                      "target-add", "Gamma LLC"])
    with accept_paused_inside(root):
        with contextlib.suppress(SystemExit):
            aa.main()
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])["status"] == "ok"


# --- no deadlock: accept and all three writers at once, 200 times -----------------------

def test_accept_and_all_three_writers_at_once_never_deadlock(root, monkeypatch):
    """The lock-order argument (title_cut_ruling.accept docstring) run for real: one
    multi-lock holder in a fixed order plus three single-lock writers. Each writer rewrites
    its file with the same content, so accept's list never changes and every accept
    returns 0 (the first) or 1 (already accepted). Any deadlock shows as a thread that
    does not finish."""
    queue_body = json.loads((root / "tools" / ".role-queue.json").read_text())
    targets = root / "data" / "scan-targets.yaml"
    targets_body = targets.read_text()
    errors, codes = [], []
    # The store writes the page makes: _record_scan(write=True) on a scan not yet present.
    store_writes = []
    real_record = fs._record_scan

    def counting(root_, scanned_at, keys, carry, write):
        got = real_record(root_, scanned_at, keys, carry, write)
        if write and not got["present"]:
            store_writes.append(scanned_at)
        return got
    monkeypatch.setattr(fs, "_record_scan", counting)

    def scanner():
        for _ in range(200):
            with sc._queue_lock(root, timeout=30):
                sc.write_queue_payload(root, queue_body)

    def page():
        try:
            for i in range(200):
                # An older scan not yet in the store each time (Codex 2026-12-03 F1:
                # recording SCAN again found it present and never wrote). Not present, so
                # record_scan writes under the store lock; KEEP_SCANS prunes the old key
                # again, so SCAN's previous scan (PREV) and accept's list never change.
                old = f"2025-{1 + i // 28:02d}-{1 + i % 28:02d}T00:00:00+00:00"
                got = fs.record_scan(root, old, [], lock_timeout=30)
                if got["error"]:
                    errors.append(got["error"])
        except Exception as e:  # a thread's exception does not fail the test by itself
            errors.append(repr(e))

    # A rewrite moves the file's mtime past the store's, and accept then refuses, rightly,
    # with "scan-targets.yaml changed after the page showed this scan". So the writer puts
    # the mtime back INSIDE its lock: accept can only ever see the restored state if the
    # lock really excludes it. A leaked intermediate state shows as an exit 2 below.
    stamp = targets.stat().st_mtime

    def target_writer():
        for _ in range(200):
            with aa._targets_locked(targets, False):
                targets.write_text(targets_body)
                import os
                os.utime(targets, (stamp, stamp))

    refusals = []

    def accepter():
        for _ in range(200):
            code, out = tcr.accept(root, SCAN, now=NOW, lock_timeout=30)
            codes.append(code)
            if code == 2:
                refusals.append(out.get("error", "")[:160])

    threads = [threading.Thread(target=f) for f in (scanner, page, target_writer, accepter)]
    t0 = time.monotonic()
    for t in threads:
        t.start()
    for t in threads:
        t.join(120)
    assert not any(t.is_alive() for t in threads), "a thread never finished: deadlock"
    assert not errors, errors[:3]
    assert not refusals, refusals[:3]
    assert len(codes) == 200 and codes[0] == 0 and set(codes[1:]) == {1}, sorted(set(codes))
    lines = [json.loads(ln) for ln in tcr.accepts_path(root).read_text().splitlines()]
    assert sum(ln["ruling"] == tcr.RECEIPT for ln in lines) == 1
    assert set(json.loads(fs.scans_path(root).read_text())) == {FIRST, PREV, SCAN}
    assert len(store_writes) == 200, len(store_writes)
    assert time.monotonic() - t0 < 120


# --- Codex s3c F1 (P1): record_scan never writes without the store lock ------------

def test_record_scan_does_not_write_when_the_lock_cannot_be_made(root, monkeypatch):
    """A non-timeout lock failure used to fall back to an UNLOCKED write, which could change
    accept's input inside accept's locked window. Now it degrades like a timeout: the page
    still gets the previous keys, and nothing is written."""
    later = "2026-01-07T16:30:00+00:00"
    before = fs.scans_path(root).read_text()

    @contextlib.contextmanager
    def unmakeable(path, timeout=None):
        raise PermissionError("lock dir not writable")
        yield  # pragma: no cover
    monkeypatch.setattr(fs, "file_lock", unmakeable)
    got = fs.record_scan(root, later, ["k1"])
    assert "lock unavailable" in got["error"] and "did not record" in got["error"]
    assert got["previous"] == set(json.loads(before)[SCAN])
    assert fs.scans_path(root).read_text() == before, "must not write without the lock"


def test_record_scan_waits_at_most_its_timeout_then_degrades(root):
    """Codex s3c F2: the page waits, boundedly; it does not 'never block'."""
    with accept_paused_inside(root):
        t0 = time.monotonic()
        got = fs.record_scan(root, "2026-01-07T16:30:00+00:00", ["k1"], lock_timeout=0.5)
        waited = time.monotonic() - t0
    assert 0.4 <= waited < 2.0, waited
    assert "busy" in got["error"]


# --- Grok s3c F1 (P1): the page must not lose its record to accept's wait -----------

def test_scan_targets_is_accepts_first_lock(root):
    """accept waits for a target command while holding nothing (org b7 ruling)."""
    assert tcr._input_paths(root)[0] == root / "data" / "scan-targets.yaml"


def test_the_page_records_while_accept_waits_for_a_target_command(root):
    """A target command holds scan-targets; accept starts and waits for it. accept must not
    be holding the store then, so the page records its new scan. Red with the old order
    (queue, store, targets): accept held the store while waiting, the page timed out and
    skipped, then listed cuts that accept refused."""
    later = "2026-01-07T16:30:00+00:00"
    result = {}
    with held_by_another_thread(lambda: WRITER_LOCKS["act_apply (scan-targets)"](root)):
        t = threading.Thread(target=lambda: result.update(
            r=tcr.accept(root, SCAN, now=NOW, lock_timeout=10)))
        t.start()
        time.sleep(0.3)                     # accept is now waiting for the targets lock
        got = fs.record_scan(root, later, ["k1"], lock_timeout=0.5)
    t.join(15)
    assert got["error"] is None, got
    assert later in json.loads(fs.scans_path(root).read_text())
    assert result["r"][0] == 0


def test_a_scan_already_recorded_is_not_an_error_when_the_lock_is_busy(root):
    """The skip only matters when a write was needed: a render of an already-recorded scan
    loses nothing, so it reports no error (Grok s3c F1, defense in depth)."""
    with accept_paused_inside(root):
        got = fs.record_scan(root, SCAN, [], lock_timeout=0.2)
    assert got == {"error": None, "previous": set()}


def test_accept_refusal_for_an_unrecorded_scan_says_to_re_render(root):
    code, out = tcr.accept(root, "2026-01-07T16:30:00+00:00", now=NOW)
    assert code == 2
    assert "re-render the page" in out["error"]


def test_accept_refuses_cleanly_when_a_lock_cannot_be_made(root, monkeypatch):
    """Codex s3c final F1: an unmakeable lock (not a held one) raised an uncaught OSError.
    It is a clean refusal now, and nothing is recorded."""
    @contextlib.contextmanager
    def unmakeable(path, timeout=None):
        raise PermissionError("lock dir not writable")
        yield  # pragma: no cover
    monkeypatch.setattr(tcr, "file_lock", unmakeable)
    code, out = tcr.accept(root, SCAN, now=NOW)
    assert code == 2
    assert "could not be made" in out["error"] and "nothing recorded" in out["error"]
    assert not tcr.accepts_path(root).exists()


def test_targets_lock_refuses_cleanly_when_it_cannot_be_made(tmp_path, monkeypatch, capsys):
    """Codex s3c rebased F1 = Grok s3c last-round F1: _targets_locked caught only LockTimeout,
    so an unmakeable lock (an unwritable lock dir) raised out of target-add/target-reject.
    It refuses with code "locked" now, and the body never runs, so nothing is written."""
    @contextlib.contextmanager
    def unmakeable(path, timeout=None):
        raise PermissionError("lock dir not writable")
        yield  # pragma: no cover
    monkeypatch.setattr(aa, "file_lock", unmakeable)
    targets = tmp_path / "scan-targets.yaml"
    targets.write_text("companies: []\n")
    ran = []
    with pytest.raises(SystemExit) as exc:
        with aa._targets_locked(targets, False):
            ran.append(True)
    assert exc.value.code == 1
    out = json.loads(capsys.readouterr().out)
    assert out["code"] == "locked"
    assert "nothing written" in out["message"]
    assert ran == []
    assert targets.read_text() == "companies: []\n"
