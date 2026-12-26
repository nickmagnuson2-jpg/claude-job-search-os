"""tools/workstream_archive.py: the old entries of a live workstream file move to the archive
folder unchanged, and the entries a tool still looks up stay (2026-12-26)."""
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import workstream_archive  # noqa: E402

FIXED = datetime(2026, 11, 21, 18, 47, tzinfo=timezone(timedelta(hours=-8)))


@pytest.fixture
def wa(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBSEARCH_LOCK_DIR", str(tmp_path / "locks"))
    monkeypatch.setattr(workstream_archive.ww, "_now", lambda: FIXED)
    return workstream_archive


@pytest.fixture
def reg(tmp_path):
    d = tmp_path / "repo" / "data" / "workstreams"
    d.mkdir(parents=True)
    return d


def _call(wa, capsys, *argv):
    code = wa.main(list(argv))
    return code, json.loads(capsys.readouterr().out.strip().splitlines()[-1])


HEAD = ("# Log\n\n| Field | Value |\n|---|---|\n| **Status** | ACTIVE |\n\n```json next\n"
        '[{"date": "2026-11-21", "action": "Keep the log short enough to read", '
        '"done_when": "old entries are in the archive"}]\n```\n\n## Standing\nundated\n\n')
OLD1 = "## 2026-11-01 10:00 by `date` | S1: a\n- caf\u00e9\n\n\n"
UNDATED = "## Notes\n- takes the date of the entry before it\n\n"
QLINE = "## 2026-11-02 10:00 by `date` | org: ruled\nRULING Q7 | option b\n\n"
OWNER_RULING = "## 2026-11-03 10:00 by `date` | org\n- **RULING (Nick):** yes\n\n"
OLD2 = "## 2026-11-10 10:00 by `date` | S2: b\n- two\n\n"
NEW1 = "## 2026-11-15 10:00 by `date` | S3: c\n- on the day of the cutoff\n"


@pytest.fixture
def log(reg):
    f = reg / "log.md"
    f.write_text(HEAD + OLD1 + UNDATED + QLINE + OWNER_RULING + OLD2 + NEW1, encoding="utf-8")
    return f


def _archived(reg, before):
    text = (reg / "archive" / f"log-before-{before}.md").read_text(encoding="utf-8")
    title, moved = text.split("\n\n", 1)
    assert title == f"# Archive of log.md: entries dated before {before}"
    return moved


def test_archive_before_moves_old_entries_unchanged_and_keeps_rulings(wa, reg, log, capsys):
    code, out = _call(wa, capsys, str(log), "--before", "2026-11-15")
    assert code == 0 and (out["moved"], out["stayed"]) == (3, 4), out
    assert out.get("archive", "").endswith("/archive/log-before-2026-11-15.md"), out
    assert "message" not in out, out
    assert _archived(reg, "2026-11-15") == OLD1 + UNDATED + OLD2
    live = log.read_text(encoding="utf-8")
    assert live.startswith(HEAD + "> 3 entries dated before 2026-11-15 moved unchanged")
    assert live.endswith("\n\n" + QLINE + OWNER_RULING + NEW1)
    assert live.count("\n> ") == 1


def test_archive_before_works_again_with_a_later_date(wa, reg, log, capsys):
    _call(wa, capsys, str(log), "--before", "2026-11-05")
    first = (reg / "archive" / "log-before-2026-11-05.md").read_bytes()
    assert _archived(reg, "2026-11-05") == OLD1 + UNDATED
    code, out = _call(wa, capsys, str(log), "--before", "2026-11-16")
    assert code == 0 and out["moved"] == 2, out
    assert _archived(reg, "2026-11-16") == OLD2 + NEW1
    assert (reg / "archive" / "log-before-2026-11-05.md").read_bytes() == first
    live = log.read_text(encoding="utf-8")
    assert live.count("\n> ") == 2 and live.endswith("\n\n" + QLINE + OWNER_RULING)


def test_archive_before_with_nothing_old_enough_changes_nothing_and_says_so(wa, reg, log, capsys):
    before = log.read_bytes()
    code, out = _call(wa, capsys, str(log), "--before", "2026-11-01")
    assert code == 0 and out["moved"] == 0 and "nothing was changed" in out["message"]
    assert log.read_bytes() == before and not (reg / "archive").exists()


def test_archive_before_never_replaces_an_archive_file(wa, reg, log, capsys):
    before = log.read_bytes()
    (reg / "archive").mkdir()
    dest = reg / "archive" / "log-before-2026-11-15.md"
    dest.write_text("first\n", encoding="utf-8")
    code, out = _call(wa, capsys, str(log), "--before", "2026-11-15")
    assert code == 1 and out["code"] == "exists"
    assert dest.read_text() == "first\n" and log.read_bytes() == before
    assert [p.name for p in (reg / "archive").iterdir()] == [dest.name]


def test_archive_before_writes_the_archive_first_and_a_stopped_run_can_be_repeated(
        wa, reg, log, capsys, monkeypatch):
    import inbox_lock
    before = log.read_bytes()

    def stop(path, text):
        raise KeyboardInterrupt

    with monkeypatch.context() as m:
        m.setattr(inbox_lock, "_write_atomic", stop)
        with pytest.raises(KeyboardInterrupt):
            wa.archive_before(log, "2026-11-15")
    assert log.read_bytes() == before
    assert _archived(reg, "2026-11-15") == OLD1 + UNDATED + OLD2
    code, out = _call(wa, capsys, str(log), "--before", "2026-11-15")
    assert code == 0 and out["moved"] == 3


def test_archive_before_keeps_the_entry_that_holds_the_state_block(wa, reg, log, capsys):
    held = OLD2.replace("- two\n", f"{wa._ws.BEGIN}\nstate\n{wa._ws.END}\n")
    log.write_text(HEAD + OLD1 + held + NEW1, encoding="utf-8")
    code, out = _call(wa, capsys, str(log), "--before", "2026-11-15")
    assert code == 0 and _archived(reg, "2026-11-15") == OLD1
    assert log.read_text(encoding="utf-8").endswith("\n\n" + held + NEW1)


def test_archive_before_refuses_a_split_that_changes_the_state_block_read(wa, reg, log, capsys):
    quoting = OLD1.rstrip("\n") + f" quotes {wa._ws.BEGIN} in a line\n\n"
    held = NEW1 + f"{wa._ws.BEGIN}\nstate\n{wa._ws.END}\n"
    log.write_text(HEAD + quoting + held, encoding="utf-8")
    before = log.read_bytes()
    code, out = _call(wa, capsys, str(log), "--before", "2026-11-15")
    assert code == 1 and out["code"] == "archive_unverified", out
    assert log.read_bytes() == before and not (reg / "archive").exists()


def test_archive_before_refuses_a_split_that_changes_what_the_registry_reads(wa, reg, log, capsys):
    log.write_text("# Log\n\n" + OLD1 + HEAD.removeprefix("# Log\n\n") + NEW1,
                   encoding="utf-8")
    before = log.read_bytes()
    code, out = _call(wa, capsys, str(log), "--before", "2026-11-15")
    assert code == 1 and out["code"] == "archive_unverified"
    assert log.read_bytes() == before and not (reg / "archive").exists()


@pytest.mark.parametrize("quoted", [OLD1, NEW1])
@pytest.mark.parametrize("fence, close", [
    ("```\n", "```\n"), ("```\n", ""), ("~~~markdown\n", "~~~\n"),
    ("````\n```\n", "````\n"),    # a longer fence that quotes a shorter one
    ("~~~\n```\n", "~~~\n"),      # one kind that quotes the other
])
def test_a_dated_heading_inside_a_fence_never_cuts_an_entry(
        wa, reg, log, capsys, quoted, fence, close):
    recent = NEW1 + fence + quoted + close + "- tail\n"
    log.write_text(HEAD + OLD1 + recent, encoding="utf-8")
    code, out = _call(wa, capsys, str(log), "--before", "2026-11-15")
    assert code == 0 and out["moved"] == 1 and _archived(reg, "2026-11-15") == OLD1
    assert log.read_text(encoding="utf-8").endswith("\n\n" + recent)


@pytest.mark.parametrize("fence", ["```\n", "~~~\n"])
def test_an_old_entry_that_quotes_a_recent_heading_stays(wa, reg, log, capsys, fence):
    held = OLD2 + fence + NEW1 + fence
    log.write_text(HEAD + OLD1 + held + NEW1, encoding="utf-8")
    assert _call(wa, capsys, str(log), "--before", "2026-11-15")[1]["moved"] == 1
    assert log.read_text(encoding="utf-8").endswith("\n\n" + held + NEW1)


def test_archive_before_refuses_a_split_that_changes_the_date_of_a_ruling(wa, reg, log, capsys):
    # The ruling's own heading has no clock time, so its stamp is that of the entry above it.
    ruled = NEW1[:13] + " no clock time\n- RULING (Nick): yes\n\n"
    log.write_text(HEAD + OLD1 + ruled + NEW1, encoding="utf-8")
    before = log.read_bytes()
    code, out = _call(wa, capsys, str(log), "--before", "2026-11-15")
    assert code == 1 and out["code"] == "archive_unverified"
    assert log.read_bytes() == before and not (reg / "archive").exists()


def test_a_blocked_archive_folder_is_reported_as_json(wa, reg, log, capsys):
    (reg / "archive").write_text("a file, not a folder\n")
    before = log.read_bytes()
    code, out = _call(wa, capsys, str(log), "--before", "2026-11-15")
    assert code == 1 and out["code"] == "io" and log.read_bytes() == before


def test_a_moved_entry_can_still_be_cited(wa, reg, log, capsys):
    import brief_write
    import design_write
    _call(wa, capsys, str(log), "--before", "2026-11-15")
    (reg / "archive" / "log-other.md").write_text(OLD1.replace("2026-11-01", "2026-10-01"))
    assert wa.live_and_archived(log) == [log, reg / "archive" / "log-before-2026-11-15.md"]
    assert wa.live_and_archived(reg / "gone.md") == []
    for entry, there in ((OLD1, True), (NEW1, True),
                         (OLD1.replace("2026-11-01", "2026-10-01"), False)):
        stamp = entry[3:19]
        assert brief_write._ref_exists(f"data/workstreams/log.md {stamp}", reg.parents[1]) is there
        assert design_write.heading_resolves(reg.parents[1], f"log.md ## {stamp}") is there


def test_archive_before_replays_the_split_before_writing(wa, reg, log, capsys, monkeypatch):
    real = wa._split_entries

    def loses_the_last_entry(text, cut, ruling_lines):
        parts = real(text, cut, ruling_lines)
        return parts[:-1] + [(parts[-1][0], "")]

    monkeypatch.setattr(wa, "_split_entries", loses_the_last_entry)
    before = log.read_bytes()
    code, out = _call(wa, capsys, str(log), "--before", "2026-11-15")
    assert code == 1 and out["code"] == "archive_unverified"
    assert log.read_bytes() == before and not (reg / "archive").exists()


def test_archive_before_refuses_carriage_returns(wa, log, capsys):
    log.write_bytes(log.read_bytes().replace(b"- two\n", b"- two\r\n"))
    before = log.read_bytes()
    code, out = _call(wa, capsys, str(log), "--before", "2026-11-15")
    assert code == 1 and out["code"] == "carriage_return" and log.read_bytes() == before


@pytest.mark.parametrize("date", ["2026-11-22", "2026-13-01", "2026-1-01", "yesterday", ""])
def test_archive_before_refuses_a_bad_or_future_date(wa, log, capsys, date):
    before = log.read_bytes()
    code, out = _call(wa, capsys, str(log), "--before", date)
    assert code == 1 and out["code"] == "bad_date" and log.read_bytes() == before


@pytest.mark.parametrize("extra", [[], ["--before"], ["--before", "2026-11-15", "--reason", "r"]])
def test_archive_before_needs_a_date_and_takes_nothing_else(wa, log, extra):
    before = log.read_bytes()
    with pytest.raises(SystemExit) as e:
        wa.main([str(log), *extra])
    assert e.value.code == 2 and log.read_bytes() == before


def test_the_file_run_as_a_script_reports_and_exits_1(tmp_path):
    r = subprocess.run([sys.executable, workstream_archive.__file__, str(tmp_path / "x.md"),
                        "--before", "2026-11-15"], capture_output=True, text=True, timeout=60)
    assert r.returncode == 1, r.stderr
    assert json.loads(r.stdout)["code"] == "not_a_workstream"
