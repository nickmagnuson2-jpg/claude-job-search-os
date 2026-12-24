"""land_branch --hand-over (swarm 122326 S3): the owner gets the push line from one command, the
wait starts there and ends at the push; and the grants of the suites land_branch starts."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import heavy_grant as hg  # noqa: E402
import land_branch as lb  # noqa: E402
import run_metrics  # noqa: E402
import swarm_events as se  # noqa: E402
from test_land_branch import (  # noqa: E402,F401
    branch, built_chain, gh_landed, mp, ready_branch, repo, run_mp, sh,
)
from test_land_branch_push_ready import _record_file, pushed_at  # noqa: E402

DAY = datetime(2026, 1, 5, 12, 0)
UTC = timezone.utc


@pytest.fixture(autouse=True)
def desk(monkeypatch):
    """The clipboard and the notifier, replaced: no test touches the real ones."""
    d = {"clip": [], "sent": [], "copy_ok": True, "notify": None}
    monkeypatch.setattr(lb, "copy_line", lambda line: d["clip"].append(line) or d["copy_ok"])
    monkeypatch.setattr(lb, "notify", lambda *a: d["sent"].append(a) or d["notify"])
    return d


@pytest.fixture
def line(mp, tmp_path):
    """A built chain whose line is saved to a file, as --push-line-file saves it."""
    rep = built_chain(mp, shown=False)
    f = tmp_path / "push-line.txt"
    f.write_text(rep["push_line"] + "\n")
    return {**mp, "file": f, "rep": rep, "tip": rep["chain_tip"]}


def rows(mp, kind):
    return se.read(mp["root"], kind)


def give(line, **kw):
    kw.setdefault("now", DAY)
    return lb.hand_over(line["root"], line["file"], **kw)


def verify(line):
    return lb.verify_landed(line["root"], f"{line['base']}..{line['tip']}",
                            gh=gh_landed(line["tip"], {}))


# These two go first: mutation_check stops at the first failure, and a start() that ignores the
# gate, or an end() that never stops the renewals, makes every landing below slow or hang.
def test_with_the_gate_off_start_reads_and_writes_nothing(mp, monkeypatch):
    read = []
    monkeypatch.setattr(lb, "capacity_reading", lambda: read.append(1) or {
        "slots": 2, "mem_free_pct": 60, "load1": 1.0})
    g = lb.SuiteGrant(mp["root"], mp["root"], "x")
    assert g.start() is None
    assert read == [] and hg.read_grants(mp["root"]) == []


def test_end_stops_the_renewals_and_returns(gated):
    g = lb.SuiteGrant(gated["root"], gated["root"], "x")
    assert g.start() is None
    assert len(hg.in_force(gated["root"], "suite")) == 1
    t = threading.Thread(target=g.end, daemon=True)
    t.start()
    t.join(20)
    assert not t.is_alive()
    assert hg.in_force(gated["root"], "suite") == []


# ---------------------------------------------------------------- the hand-over
def test_hand_over_copies_records_and_notifies_once(line, desk):
    res = give(line)
    assert res["ok"] and res["warnings"] == [], res
    assert desk["clip"] == [line["rep"]["push_line"]]
    (row,) = rows(line, "push_line_shown")
    assert (row["base"], row["tip"]) == (line["base"], line["tip"])
    assert [b["branch"] for b in row["branches"]] == res["branches"] == ["one", "two"]
    assert "owner_asked" not in row and res["shown_at"] == row["at"]
    ((title, text),) = desk["sent"]
    assert title == "Push line ready" and "one, two" in text and "clipboard" in text


def _unknown(line, desk):
    line["file"].write_text(line["rep"]["push_line"] + " --force\n")


def _empty(line, desk):
    line["file"].write_text("\n")


def _missing(line, desk):
    line["file"].unlink()


def _copy_fails(line, desk):
    desk["copy_ok"] = False


@pytest.mark.parametrize("spoil,kw,want", [
    (_unknown, {}, "no push_line_built row has this text"),
    (_empty, {}, "no push_line_built row has this text"),
    (_missing, {}, "push line file not readable"),
    (_copy_fails, {}, "the clipboard does not hold the push line"),
    (lambda *a: None, {"now": DAY.replace(hour=6, minute=59)}, "07:00 to 22:00"),
    (lambda *a: None, {"now": DAY.replace(hour=22, minute=0)}, "07:00 to 22:00"),
    (lambda *a: None, {"now": DAY.replace(hour=23), "owner_asked": " "}, "a reason"),
    (lambda *a: None, {"owner_asked": ""}, "a reason"),
], ids=["edited", "empty", "missing", "clipboard", "06:59", "22:00", "blank reason at 23:00",
        "blank reason at noon"])
def test_a_refused_hand_over_records_and_announces_nothing(line, desk, spoil, kw, want):
    spoil(line, desk)
    res = give(line, **kw)
    assert not res["ok"] and want in res["problems"][0]
    assert rows(line, "push_line_shown") == [] and desk["sent"] == []
    assert desk["clip"] == ([line["rep"]["push_line"]] if spoil is _copy_fails else [])


@pytest.mark.parametrize("hour,minute", [(7, 0), (21, 59)])
def test_the_push_hours_include_their_edges(line, hour, minute):
    assert give(line, now=DAY.replace(hour=hour, minute=minute))["ok"]


def test_a_line_the_owner_asked_for_goes_out_at_night_with_the_reason(line):
    assert give(line, now=DAY.replace(hour=23), owner_asked=" he is at the desk ")["ok"]
    (row,) = rows(line, "push_line_shown")
    assert row["owner_asked"] == "he is at the desk"


def test_a_row_that_cannot_be_written_is_not_announced(line, desk, monkeypatch):
    def refuse(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(se, "append", refuse)
    res = give(line)
    assert not res["ok"] and "row was not written: disk full" in res["problems"][0]
    assert desk["sent"] == []


def test_a_failed_notification_is_a_warning(line, desk):
    desk["notify"] = "not allowed"
    res = give(line)
    assert res["ok"] and "not allowed" in res["warnings"][0]
    assert len(rows(line, "push_line_shown")) == 1


@pytest.mark.parametrize("rc,err,want", [(0, "", None), (1, "no access", "no access"),
                                         (1, "", "osascript rc 1")])
def test_notify_passes_its_text_as_arguments(monkeypatch, rc, err, want):
    monkeypatch.undo()      # the real notify, with the process replaced
    seen = []
    monkeypatch.setattr(lb, "run", lambda cmd, **k: seen.append(cmd) or (rc, "", err))
    assert lb.notify("Title", 'x" & (do shell script "id")') == want
    (cmd,) = seen
    assert cmd[0] == "osascript" and cmd[-3:] == ["--", "Title", 'x" & (do shell script "id")']
    assert "display notification (item 2 of argv) with title (item 1 of argv)" in cmd


def test_notify_returns_why_the_process_did_not_run(monkeypatch):
    monkeypatch.undo()

    def missing(cmd, **k):
        raise OSError("no osascript")
    monkeypatch.setattr(lb, "run", missing)
    assert lb.notify("Title", "text") == "no osascript"


def test_copy_line_is_open_drafts_clipboard_check(monkeypatch):
    monkeypatch.undo()
    import open_draft
    monkeypatch.setattr(open_draft, "copy_text_to_clipboard", lambda text: text == "! x")
    assert lb.copy_line("! x") is True and lb.copy_line("! y") is False


@pytest.mark.parametrize("extra,rc,want", [([], 0, "HANDED OVER at "), (["--json"], 0, '"ok": true'),
                                           (["--owner-asked", " "], 1, "NOT HANDED OVER:")])
def test_cli_hand_over(line, monkeypatch, capsys, extra, rc, want):
    monkeypatch.setattr(lb, "PUSH_HOURS", (0, 24))
    argv = ["--hand-over", str(line["file"]), "--repo-root", str(line["root"]), *extra]
    assert lb.main(argv) == rc
    assert want in capsys.readouterr().out


def test_cli_prints_the_warning(line, desk, monkeypatch, capsys):
    monkeypatch.setattr(lb, "PUSH_HOURS", (0, 24))
    desk["notify"] = "not allowed"
    assert lb.main(["--hand-over", str(line["file"]), "--repo-root", str(line["root"])]) == 0
    assert "warning: no notification was sent (not allowed)" in capsys.readouterr().out


def test_cli_owner_asked_needs_hand_over(mp, capsys):
    assert lb.main(["--owner-asked", "x", "--repo-root", str(mp["root"])]) == 2
    assert "--owner-asked needs --hand-over" in capsys.readouterr().err


# ---------------------------------------------------------------- the wait
def _clock(monkeypatch, when):
    """swarm_events stamps rows from this time."""
    class Fixed(datetime):
        @classmethod
        def now(cls, tz=None):
            return when.astimezone(tz)
    monkeypatch.setattr(se, "datetime", Fixed)


def test_wait_starts_when_the_line_is_handed_over(line, monkeypatch):
    """Built at one time and handed over 73 minutes later: the later time is recorded."""
    (built,) = rows(line, "push_line_built")
    handed = datetime.fromisoformat(built["at"]) + timedelta(minutes=73)
    _clock(monkeypatch, handed)
    assert give(line)["ok"]
    pushed_at(line, line["tip"], handed + timedelta(minutes=5))
    _record_file(line)
    assert verify(line)["ok"]
    (pushed,) = rows(line, "pushed")
    assert pushed["shown_at"] == handed.isoformat(timespec="seconds")
    assert pushed["wait_s"] == 300


def test_wait_ends_at_the_push_not_at_the_check(line, monkeypatch):
    t = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)
    _clock(monkeypatch, t)
    give(line)
    pushed_at(line, line["tip"], t + timedelta(minutes=10))
    _record_file(line)
    waits = []
    for check in (t + timedelta(minutes=10), t + timedelta(minutes=40)):
        _clock(monkeypatch, check)
        assert verify(line)["ok"]
        p = se.events_path(line["root"])
        waits.append(rows(line, "pushed")[0]["wait_s"])
        p.write_text("".join(x + "\n" for x in p.read_text().splitlines()
                             if json.loads(x)["kind"] != "pushed"))
    assert waits == [600, 600]


@pytest.mark.parametrize("subject,offset,has_push,want", [
    (None, 0, False, "has no 'update by push' reflog entry"),
    ("fetch origin: fast-forward", 600, False, "has no 'update by push' reflog entry"),
    ("update by push", -60, True, "the push is earlier than the hand-over"),
], ids=["no entry", "fetched, not pushed here", "pushed before the hand-over"])
def test_an_unknown_push_time_records_no_wait_and_says_so(line, monkeypatch, subject, offset,
                                                          has_push, want):
    t = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)
    _clock(monkeypatch, t)
    give(line)
    if subject:
        pushed_at(line, line["tip"], t + timedelta(seconds=offset), subject)
    _record_file(line)
    assert verify(line)["ok"]
    (pushed,) = rows(line, "pushed")
    assert "wait_s" not in pushed and want in pushed["no_wait_reason"]
    assert ("pushed_at" in pushed) is has_push


def test_the_first_push_of_the_tip_counts_and_other_pushes_do_not(line):
    t = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)
    for sha, minute in ((line["base"], 1), (line["tip"], 2), (line["base"], 3), (line["tip"], 4)):
        pushed_at(line, sha, t + timedelta(minutes=minute))
    assert run_metrics.push_wait(line["root"], line["tip"], t.isoformat())["wait_s"] == 120


# ---------------------------------------------------------------- suite grants
GRANT_STUB = r'''import json, os, sys, time
a = sys.argv[1:]
if a == ["run", "--help"]:
    print("options:\n  --wait WAIT"); sys.exit(0)
if a[0] == "check":
    done = os.environ["LB_DONE"]
    sys.exit(0 if os.path.exists(done) and a[a.index("--tip") + 1] in open(done).read() else 1)
if a[0] == "status":
    sys.exit(0)
time.sleep(float(os.environ.get("LB_SLEEP", "0.3")))
sys.path.insert(0, os.environ["LB_REAL_TOOLS"])
import heavy_grant as hg
b = a[a.index("--branch") + 1]
open(os.environ["LB_SEEN"], "a").write(json.dumps(
    {"b": b, "held": [r["worktree"] for r in hg.in_force(".", "suite")]}) + "\n")
if os.environ.get("LB_FAIL"):
    sys.exit(1)
open(os.environ["LB_DONE"], "a").write(json.loads(os.environ.get("LB_TIPS", "{}")).get(b, b) + "\n")
sys.exit(0)
'''


@pytest.fixture
def gated(mp, monkeypatch, tmp_path):
    """The real heavy_grant file in the fixture repo, with the organizer's gate on."""
    root = mp["root"]
    (root / "tools" / "suite_record.py").write_text(GRANT_STUB)
    sh(root, "commit", "-qam", "checkers: grant stub")
    mp["base"] = sh(root, "rev-parse", "HEAD")
    sh(root, "update-ref", "refs/remotes/origin/main", mp["base"])
    monkeypatch.setenv("LB_REAL_TOOLS", str(Path(lb.__file__).resolve().parent))
    monkeypatch.setenv("LB_SEEN", str(tmp_path / "seen.jsonl"))
    monkeypatch.setenv("LB_DONE", str(tmp_path / "done.txt"))
    for k in ("LB_FAIL", "LB_SLEEP"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(lb, "SUITE_POLL_S", 0.05)
    monkeypatch.setattr(lb, "capacity_reading",
                        lambda: {"slots": 2, "mem_free_pct": 60, "load1": 1.0})
    hg.gate_on(root, until=hg._now() + timedelta(hours=2), by="org")
    mp["seen"] = lambda: [json.loads(x) for x in (tmp_path / "seen.jsonl").read_text().splitlines()]
    return mp


def _landing(gated, monkeypatch):
    wt, tip = ready_branch(gated, "one", {"one.py": "x = 1\n"})
    monkeypatch.setenv("LB_TIPS", json.dumps({"one": tip}))
    return str(Path(wt).resolve()), str(gated["root"].resolve())


@pytest.mark.parametrize("fails", [False, True])
def test_a_suite_holds_its_grant_until_it_ends_and_leaves_none(gated, monkeypatch, fails):
    wt, root = _landing(gated, monkeypatch)
    if fails:
        monkeypatch.setenv("LB_FAIL", "1")
    rep = run_mp(gated, ["one"])
    assert rep["ok"] is not fails
    held = [s["held"] for s in gated["seen"]()]
    assert held == ([[wt]] if fails else [[wt], [root]])      # the branch suite, then the chain's
    assert hg.in_force(root, "suite") == []
    assert all(r["minutes"] == hg.MAX_MINUTES for r in hg.read_grants(root) if "minutes" in r)


def test_a_branch_grant_ends_before_the_next_suite_starts(gated, monkeypatch):
    one, tip1 = ready_branch(gated, "one", {"one.py": "x = 1\n"})
    two, tip2 = ready_branch(gated, "two", {"two.py": "y = 2\n"})
    monkeypatch.setenv("LB_TIPS", json.dumps({"one": tip1, "two": tip2}))
    rep = run_mp(gated, ["one", "two"], jobs=1)
    assert rep["ok"], rep
    assert [s["held"] for s in gated["seen"]()] == [
        [str(Path(d).resolve())] for d in (one, two, gated["root"])]


def test_no_grant_is_written_while_the_gate_is_off(gated, monkeypatch):
    _, root = _landing(gated, monkeypatch)
    hg.gate_off(root, by="org")
    assert run_mp(gated, ["one"])["ok"]
    assert hg.read_grants(root) == []


def _others(root, tmp_path, n):
    for i in range(n):
        d = tmp_path / f"other{i}"
        sh(root, "worktree", "add", "-q", "--detach", str(d))
        hg.grant("suite", d, mem_free_pct=60, load1=1.0, by="org")


def test_a_full_cap_starts_no_chain_suite(gated, monkeypatch, tmp_path):
    _, root = _landing(gated, monkeypatch)
    monkeypatch.setattr(lb, "start_branch_suites", lambda *a, **k: {})
    _others(gated["root"], tmp_path, hg.MAX_CONCURRENT)
    rep = run_mp(gated, ["one"])
    assert rep["push_line"] is None
    assert "the limit is 2 at once for suite" in rep["refusals"][0]
    assert not Path(os.environ["LB_SEEN"]).exists()
    assert len(hg.in_force(root, "suite")) == 2         # the other holders' grants are untouched


def test_an_interrupt_ends_the_suite_before_its_grant(gated, monkeypatch):
    wt, root = _landing(gated, monkeypatch)
    monkeypatch.setenv("LB_SLEEP", "30")
    polls, suites, ended = [], [], []

    class Popen(subprocess.Popen):
        def __init__(self, args, *a, **k):
            super().__init__(args, *a, **k)
            if "run" in args and "--branch" in args:
                suites.append(self)
    release = hg.release
    monkeypatch.setattr(subprocess, "Popen", Popen)
    monkeypatch.setattr(hg, "release", lambda *a, **k: ended.append(
        [p.poll() is not None for p in suites]) or release(*a, **k))

    def stop():
        polls.append(hg.in_force(root, "suite"))
        raise KeyboardInterrupt
    monkeypatch.setattr(lb, "poll_sleep", stop)
    with pytest.raises(KeyboardInterrupt):
        run_mp(gated, ["one"])
    assert [r["worktree"] for r in polls[0]] == [wt]
    assert ended == [[True]]                             # the suite had exited at the release
    assert hg.in_force(root, "suite") == []


def _wait_for(cond, secs=10):
    end = time.monotonic() + secs
    while not cond():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.02)


def _grants(root):
    return [r for r in hg.read_grants(root) if "granted_at" in r]


def test_a_renewed_grant_is_one_slot_and_still_counts_toward_the_cap(gated, monkeypatch, tmp_path):
    root = gated["root"]
    monkeypatch.setattr(lb, "GRANT_RENEW_S", 0.05)
    g = lb.SuiteGrant(root, root, "chain")
    assert g.start() is None
    try:
        _wait_for(lambda: len(_grants(root)) >= 3)
        _others(root, tmp_path, 1)                       # our renewals fill one slot, not three
        with pytest.raises(hg.GrantError) as e:
            hg.grant("suite", sh_worktree(root, tmp_path / "third"), mem_free_pct=60, load1=1.0,
                     by="org")
        assert e.value.code == "cap_reached"
        n = len(_grants(root))
        _wait_for(lambda: len(_grants(root)) > n)        # and the full cap does not stop them
    finally:
        g.end()
    n = len(hg.read_grants(root))
    time.sleep(0.3)
    assert len(hg.read_grants(root)) == n                # no renewal after the end
    assert len(hg.in_force(root, "suite")) == 1          # only the other holder's


def sh_worktree(root, d):
    sh(root, "worktree", "add", "-q", "--detach", str(d))
    return d


def test_the_end_waits_for_a_renewal_in_progress(gated, monkeypatch):
    root, grant = gated["root"], hg.grant
    monkeypatch.setattr(lb, "GRANT_RENEW_S", 0.05)
    g = lb.SuiteGrant(root, root, "chain")
    assert g.start() is None
    inside, go = threading.Event(), threading.Event()

    def slow(*a, **k):
        inside.set()
        go.wait(20)
        return grant(*a, **k)
    monkeypatch.setattr(hg, "grant", slow)
    assert inside.wait(20)
    t = threading.Thread(target=g.end, daemon=True)
    t.start()
    t.join(0.5)
    waited = t.is_alive()
    go.set()
    t.join(20)
    assert waited and not t.is_alive()
    assert hg.in_force(root, "suite") == []              # not written again after the release


def test_the_grant_is_renewed_before_it_can_expire():
    g = lb.SuiteGrant(Path("."), ".", "x")
    waits = []
    g._over = type("E", (), {"wait": lambda self, s: waits.append(s) or True})()
    g._renew({})
    assert waits == [hg.MAX_MINUTES * 60 / 2]


@pytest.mark.parametrize("sig", ["SIGTERM", "SIGKILL"])
def test_a_killed_land_branch_leaves_no_grant_that_keeps_renewing(gated, sig):
    root = gated["root"]
    code = ("import sys, time; sys.path.insert(0, sys.argv[1]); import land_branch as lb\n"
            "from pathlib import Path\n"
            "lb.GRANT_RENEW_S = 0.05; lb.install_term_handler()\n"
            "g = lb.SuiteGrant(Path(sys.argv[2]), sys.argv[2], 'x')\n"
            "assert g.start({'mem_free_pct': 60, 'load1': 1.0}) is None\n"
            "try:\n    time.sleep(60)\nfinally:\n    g.end()\n")
    p = subprocess.Popen([sys.executable, "-c", code, str(Path(lb.__file__).parent), str(root)])
    try:
        _wait_for(lambda: len(_grants(root)) >= 2)
        p.send_signal(getattr(__import__("signal"), sig))
        p.wait(timeout=20)
    finally:
        p.kill()
        p.wait()
    n = len(hg.read_grants(root))
    time.sleep(0.3)
    assert len(hg.read_grants(root)) == n                # nothing renews it any more
    # SIGTERM releases it; after SIGKILL the last grant ends at its own expiry.
    live = hg.in_force(root, "suite")
    assert len({r["worktree"] for r in live}) == (0 if sig == "SIGTERM" else 1)
    late = hg._now() + timedelta(minutes=hg.MAX_MINUTES, seconds=1)
    assert hg.in_force(root, "suite", late) == []


def test_a_failed_renewal_or_release_is_reported_and_the_run_goes_on(gated, monkeypatch, capfd):
    root = gated["root"]
    monkeypatch.setattr(lb, "GRANT_RENEW_S", 0.05)
    g = lb.SuiteGrant(root, root, "chain")
    assert g.start() is None
    tried = threading.Event()

    def refuse(*a, **k):
        tried.set()
        raise hg.GrantError("x", "no disk")
    monkeypatch.setattr(hg, "grant", refuse)
    monkeypatch.setattr(hg, "release", refuse)
    assert tried.wait(10)
    g.end()
    g.end()                                              # a second end does nothing
    err = capfd.readouterr().err
    assert "was not renewed: no disk" in err and err.count("was not released: no disk") == 1
