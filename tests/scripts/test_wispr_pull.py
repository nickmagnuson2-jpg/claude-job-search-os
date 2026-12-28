"""tools/wispr_pull.py names a note by the local day it was spoken, and never archives it twice.

The archive, the database and the state file are stand-ins in tmp_path. Every text is invented.
"""
import json
import sqlite3
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))
import wispr_pull  # noqa: E402

PACIFIC, INDIA, UTC = "PST8PDT,M3.2.0,M11.1.0", "IST-5:30", "UTC0"
EVENING = "2026-03-06 04:30:05.120 +00:00"  # 20:30 on March 5 in the Pacific zone
TEXT = "The raised bed needs more compost before spring"
SLUG = "the-raised-bed-needs-more-compost-before"


@pytest.fixture
def pull(tmp_path, monkeypatch, capsys):
    """Run the tool on a note list; returns (printed text, {file name: text})."""
    box, db = tmp_path / "box", tmp_path / "flow.sqlite"
    box.mkdir()
    monkeypatch.setattr(wispr_pull, "WISPR_DB", db)
    monkeypatch.setattr(wispr_pull, "VAULT_INBOX", box)
    monkeypatch.setattr(wispr_pull, "STATE_FILE", tmp_path / "state.json")

    def run(notes, *flags, zone=PACIFIC):
        monkeypatch.setenv("TZ", zone)
        time.tzset()
        db.unlink(missing_ok=True)
        conn = sqlite3.connect(db)
        conn.execute("CREATE TABLE Notes (id, title, content, createdAt, modifiedAt, isDeleted)")
        conn.executemany("INSERT INTO Notes VALUES (?, '', ?, ?, ?, 0)", [(i, t, c, c) for i, t, c in notes])
        conn.commit()
        conn.close()
        monkeypatch.setattr(sys, "argv", ["wispr_pull.py", *flags])
        assert wispr_pull.main() == 0
        return capsys.readouterr().out, {p.name: p.read_text(encoding="utf-8") for p in box.iterdir()}

    run.box, run.state = box, tmp_path / "state.json"
    yield run
    monkeypatch.undo()
    time.tzset()


@pytest.mark.parametrize("zone,created,stamp,day,header", [
    (PACIFIC, EVENING, "2026-03-05-203005", "2026-03-05", "2026-03-05 20:30 PST"),
    (PACIFIC, "2026-07-02 04:30:05.120 +00:00", "2026-07-01-213005", "2026-07-01", "2026-07-01 21:30 PDT"),
    (INDIA, "2026-03-05 20:30:05.120 +00:00", "2026-03-06-020005", "2026-03-06", "2026-03-06 02:00 IST"),
    (UTC, EVENING, "2026-03-06-043005", "2026-03-06", "2026-03-06 04:30 UTC"),
], ids=["winter evening", "summer evening", "east", "utc"])
def test_a_note_carries_the_local_day_and_the_header_names_the_zone(pull, zone, created, stamp, day, header):
    out, files = pull([("a1", TEXT, created)], "--all", "--print", zone=zone)
    ((name, text),) = files.items()
    assert name == f"wispr-{stamp}-{SLUG}.md"
    lines = text.splitlines()
    assert f"date: {day}" in lines
    # The exact moment stays as Wispr stored it.
    assert f"created: {created.replace(' +', '000+').replace(' ', 'T')}" in lines
    assert f"--- {header} | {TEXT}" in out


OLD = f"wispr-2026-03-06-043005-{SLUG}.md"
OLD_TEXT = f"---\ncreated: 2026-03-06T04:30:05.120000+00:00\ndate: 2026-03-06\nwispr_id: a1\n---\n\n# x\n\n{TEXT}\n"


@pytest.mark.parametrize("body", [OLD_TEXT, f"{TEXT}\n"], ids=["with its fields", "without its fields"])
def test_a_note_archived_under_its_utc_name_is_not_written_again(pull, body):
    (pull.box / OLD).write_text(body, encoding="utf-8")
    out, files = pull([("a1", TEXT, EVENING)], "--all")
    assert files == {OLD: body}
    assert f"file exists: {OLD}" in out and "Imported: 0" in out


def test_a_second_pull_from_another_zone_writes_nothing(pull):
    note = [("a1", TEXT, EVENING)]
    _, first = pull(note, "--all")
    _, second = pull(note, "--all", zone=INDIA)
    assert second == first and len(first) == 1


def test_the_same_dictation_stored_twice_by_the_app_is_one_file(pull):
    _, files = pull([("a1", TEXT, EVENING), ("a2", TEXT, EVENING)], "--all")
    assert len(files) == 1


@pytest.mark.parametrize("other", [
    ("a2", TEXT, "2026-03-06 04:30:06.120 +00:00"),
    ("a2", "Order " + TEXT, EVENING),
], ids=["a second later", "other words"])
def test_another_note_is_written_beside_the_archived_one(pull, other):
    (pull.box / OLD).write_text(OLD_TEXT, encoding="utf-8")
    _, files = pull([other], "--all")
    assert len(files) == 2 and files[OLD] == OLD_TEXT


@pytest.mark.parametrize("texts,held", [
    ((TEXT, TEXT + " and then the fence"), 2),
    ((TEXT + " and then the fence", TEXT), 1),
    ((TEXT, TEXT.replace(" needs", "  needs")), 1),
], ids=["the second one says more", "the second one says less", "only the spacing differs"])
def test_two_copies_of_one_dictation_keep_every_word(pull, texts, held):
    """The app stores some dictations twice; words are then added to one of the two only."""
    notes = [(i, t, EVENING) for i, t in zip(("a1", "a2"), texts)]
    _, files = pull(notes, "--all")
    assert len(files) == held
    assert all(any(" ".join(t.split()) in " ".join(f.split()) for f in files.values()) for t in texts)
    out, again = pull(notes, "--all")
    assert again == files and "Imported: 0" in out


def test_a_note_edited_later_is_not_archived_again(pull):
    _, first = pull([("a1", TEXT, EVENING)], "--all")
    _, second = pull([("a1", TEXT + " and then the fence", EVENING)], "--all")
    assert second == first


def test_a_file_without_fields_from_another_moment_does_not_hide_a_note(pull):
    (pull.box / OLD).write_text(TEXT, encoding="utf-8")
    _, files = pull([("a2", TEXT, "2026-03-09 18:00:00.000 +00:00")], "--all")
    assert len(files) == 2 and files[OLD] == TEXT


def test_a_file_of_another_note_is_never_written_over(pull):
    """An old UTC name can equal the local name of a later note with the same words."""
    (pull.box / OLD).write_text(OLD_TEXT, encoding="utf-8")
    later = [("a2", TEXT, "2026-03-06 12:30:05.120 +00:00")]
    _, files = pull(later, "--all")
    assert files[OLD] == OLD_TEXT
    assert len(files) == 2 and TEXT in files[OLD.replace(".md", "-a2.md")]
    out, again = pull(later, "--all")
    assert again == files and "Imported: 0" in out


def test_a_preview_shows_an_archived_note_and_writes_nothing(pull):
    (pull.box / OLD).write_text(OLD_TEXT, encoding="utf-8")
    out, files = pull([("a1", TEXT, EVENING)], "--all", "--dry-run", "--print")
    assert files == {OLD: OLD_TEXT} and f"--- 2026-03-05 20:30 PST | {TEXT}" in out
    assert not pull.state.exists()


def test_a_plain_pull_starts_after_the_last_one(pull):
    pull.state.write_text(json.dumps({"last_modified_at": "2026-03-05T00:00:00+00:00", "imported_ids": []}))
    _, files = pull([("a0", "An older note about the fence", "2026-03-01 04:30:05.120 +00:00"), ("a1", TEXT, EVENING)])
    assert list(files) == [f"wispr-2026-03-05-203005-{SLUG}.md"]
    assert json.loads(pull.state.read_text())["last_modified_at"] == "2026-03-06T04:30:05.120000+00:00"
