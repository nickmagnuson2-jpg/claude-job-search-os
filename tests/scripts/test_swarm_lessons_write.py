"""swarm_lessons_write.py: the one writer of output/lessons-<swarm>/lessons.jsonl (S6, 2026-11-29b).

Before it, swarm sessions wrote lessons as free markdown that nothing read (0 readers of
output/lessons-*, measured 2026-11-28). learning_ledger reads the JSONL this tool writes as
part of the swarm-lessons lane, and a row without the schema is refused here, at write time.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "tools" / "swarm_lessons_write.py"
sys.path.insert(0, str(REPO / "tools"))


def run(args, root: Path):
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    p = subprocess.run([sys.executable, str(SCRIPT), "--root", str(root), *args],
                       capture_output=True, text=True, env=env, timeout=60)
    try:
        out = json.loads(p.stdout) if p.stdout.strip() else None
    except json.JSONDecodeError:
        out = None
    return p.returncode, out, p


GOOD = ["add", "--swarm", "1129b", "--session", "proj-a1-abc123", "--kind", "mistake",
        "--lesson", "Guessed a time in a log entry instead of running date."]


def rows(root, swarm="1129b"):
    f = root / "output" / f"lessons-{swarm}" / "lessons.jsonl"
    return [json.loads(l) for l in f.read_text(encoding="utf-8").splitlines() if l.strip()]


def test_add_appends_one_schema_row(tmp_path):
    code, out, p = run(GOOD + ["--rule", "feedback_log_timestamps_from_date_not_estimates.md"], tmp_path)
    assert code == 0, p.stdout + p.stderr
    (r,) = rows(tmp_path)
    assert r["swarm"] == "1129b" and r["session"] == "proj-a1-abc123" and r["kind"] == "mistake"
    assert r["rule"] == "feedback_log_timestamps_from_date_not_estimates.md"
    assert r["at"][:4].isdigit() and "T" in r["at"]
    assert out["action"] == "added" and out["line"] == 1


def test_a_second_add_appends_and_never_rewrites(tmp_path):
    run(GOOD, tmp_path)
    run(GOOD[:-1] + ["A second lesson, different words entirely."], tmp_path)
    assert len(rows(tmp_path)) == 2


@pytest.mark.parametrize("bad,needle", [
    (["--kind", "oops"], "kind"),
    (["--swarm", "nov29"], "swarm"),
    (["--lesson", "short"], "lesson"),
    (["--session", " "], "session"),
    (["--rule", "not_a_rule.txt"], "rule"),
])
def test_a_row_without_the_schema_is_refused_and_nothing_is_written(tmp_path, bad, needle):
    args = list(GOOD)
    flag = bad[0]
    if flag in args:
        args[args.index(flag) + 1] = bad[1]
    else:
        args += bad
    code, out, _ = run(args, tmp_path)
    assert code == 1
    assert any(needle in r for r in out["reasons"])
    assert not (tmp_path / "output" / "lessons-1129b" / "lessons.jsonl").exists()


def test_the_rule_may_be_given_without_the_extension(tmp_path):
    code, _, _ = run(GOOD + ["--rule", "feedback_x_rule"], tmp_path)
    assert code == 0
    assert rows(tmp_path)[0]["rule"] == "feedback_x_rule.md"


def test_check_passes_a_file_this_tool_wrote(tmp_path):
    run(GOOD, tmp_path)
    code, out, _ = run(["check"], tmp_path)
    assert code == 0 and out["defects"] == [] and out["rows"] == 1


def test_check_refuses_a_hand_written_row_without_the_schema(tmp_path):
    d = tmp_path / "output" / "lessons-1129b"
    d.mkdir(parents=True)
    (d / "lessons.jsonl").write_text('{"lesson": "no kind or session"}\nnot json\n', encoding="utf-8")
    code, out, _ = run(["check"], tmp_path)
    assert code == 1
    assert len(out["defects"]) == 2


def test_the_ledger_reads_what_the_writer_wrote(tmp_path):
    import learning_ledger as ll
    run(GOOD, tmp_path)
    mem = tmp_path / "mem"
    mem.mkdir()
    recs = ll.read_swarm_lessons(tmp_path, mem)
    assert len(recs) == 1 and recs[0]["what"].startswith("Guessed a time")


def test_one_validator_is_shared_with_check():
    import swarm_lessons_write as sw
    assert sw.validate({"swarm": "1129b", "session": "S6", "kind": "mistake",
                        "lesson": "long enough lesson text", "at": "2026-11-29T00:00:00+00:00"}) == []


# ---- S6 mutation survivors (11-29)
GOOD_ROW = {"swarm": "1129b", "session": "S6", "kind": "mistake",
            "lesson": "long enough lesson text", "at": "2026-11-29T00:00:00+00:00"}


def test_imports_as_a_package_from_the_repo_root_with_no_path_help():
    """Kills swarm_lessons_write.py:36 DROP_CALL (tools.<name> import cannot find inbox_lock)."""
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    r = subprocess.run([sys.executable, "-c", "import tools.swarm_lessons_write as m; print(m.KINDS[0])"],
                       cwd=str(REPO), env=env, text=True, capture_output=True, timeout=20)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "mistake"


def test_a_row_that_is_not_an_object_is_refused_by_name():
    """Kills swarm_lessons_write.py:50 IF_FALSE and :51 RETURN_NONE."""
    import swarm_lessons_write as sw
    assert sw.validate(["a", "list"]) == ["row: not a JSON object"]


def test_an_at_that_is_not_iso_is_refused():
    """Kills swarm_lessons_write.py:62 IF_FALSE and :63 DROP_CALL."""
    import swarm_lessons_write as sw
    assert sw.validate(dict(GOOD_ROW, at="yesterday")) == ["at: not an ISO timestamp"]


def test_add_refuses_with_exit_1_when_the_lock_is_held(tmp_path, monkeypatch, capsys):
    """Kills swarm_lessons_write.py:97 RETURN_NONE (lock timeout returned None, exit 0)."""
    import swarm_lessons_write as sw

    def held(*a, **k):
        raise sw.inbox_lock.LockTimeout("held")
    monkeypatch.setattr(sw.inbox_lock, "file_lock", held)
    assert sw.main(["--root", str(tmp_path), *GOOD]) == 1
    assert "locked by another writer" in json.loads(capsys.readouterr().out)["reasons"][0]


def test_check_of_a_swarm_with_no_file_is_clean(tmp_path):
    """Kills swarm_lessons_write.py:106 IF_FALSE and :107 DROP_CONTINUE (reads a missing file)."""
    code, out, p = run(["check", "--swarm", "1130"], tmp_path)
    assert code == 0, p.stderr
    assert out["rows"] == 0 and out["defects"] == []


def test_check_skips_a_blank_line(tmp_path):
    """Kills swarm_lessons_write.py:109 IF_FALSE and :110 DROP_CONTINUE (blank line as a defect)."""
    run(GOOD, tmp_path)
    f = tmp_path / "output" / "lessons-1129b" / "lessons.jsonl"
    f.write_text(f.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    code, out, _ = run(["check"], tmp_path)
    assert code == 0 and out["defects"] == [] and out["rows"] == 1


# ---- swarm-120126 L7 U8: --session is the session name plus its 6-hex ref ---------------------
# Old-form keys seen in practice: a lane label alone, a lane label with a hex suffix, or a name plus a lane label, for the brief's
# '<session>-<ref>', so swarm_watch --closeout (exact key) could not find a lane's lessons.

@pytest.mark.parametrize("key", ["S6", "L6", "L5-abcd1234", "proj-a1-L4",
                                 "proj-a1 [abc123]", "proj-a1-abc123-L7", "abc123"])
def test_add_refuses_a_session_key_that_is_not_name_ref(tmp_path, key):
    code, out, p = run(["add", "--swarm", "1201", "--session", key, "--kind", "mistake",
                        "--lesson", "A lesson that is long enough to pass."], tmp_path)
    assert code == 1 and out["action"] == "refused"
    assert any("session" in r and "name-ref" in r for r in out["reasons"]), out
    assert not (tmp_path / "output" / "lessons-1201" / "lessons.jsonl").exists()


@pytest.mark.parametrize("key", ["proj-a1-abc123", "proj-org-0f9e8d", "proj-b-abc123"])
def test_add_takes_a_name_ref_key(tmp_path, key):
    code, out, p = run(["add", "--swarm", "1201", "--session", key, "--kind", "validated",
                        "--lesson", "A lesson that is long enough to pass."], tmp_path)
    assert code == 0, p.stdout + p.stderr


@pytest.mark.parametrize("typed", ["proj-A1-abc123", "proj-a1-ABC123", " PROJ-A1-ABC123 "])
def test_add_stores_a_key_with_capitals_in_lowercase_and_reports_it(tmp_path, typed):
    """Sections are launched under names with capitals; their complete keys were refused."""
    args = list(GOOD)
    args[args.index("--session") + 1] = typed
    code, out, p = run(args, tmp_path)
    assert code == 0, p.stdout + p.stderr
    assert rows(tmp_path)[0]["session"] == out["session"] == "proj-a1-abc123"


def test_dispose_stores_a_key_with_capitals_in_lowercase_too(tmp_path):
    run(GOOD, tmp_path)
    code, out, p = run(["dispose", "--swarm", "1129b", "--line", "1", "--session",
                        "Proj-A1-ABC123", "--disposition", "drop", "--detail",
                        "an invented reason to drop this"], tmp_path)
    assert code == 0, p.stdout + p.stderr
    event = rows(tmp_path)[1]
    assert event["session"] == event["disposition"]["session"] == "proj-a1-abc123"


@pytest.mark.parametrize("typed,value", [
    ("Proj-A1", "--session proj-a1-REF,"), ("L6", "--session l6-REF,"),
    ("proj-a1-abcd1234", "--session proj-a1-abcd1234-REF,"),
    ("proj-a1 [abc123]", None), ("Not A Session", None), ("proj_a1", None), ("proj-", None),
])
def test_a_key_without_a_ref_is_refused_with_the_value_to_pass(tmp_path, typed, value):
    args = list(GOOD)
    args[args.index("--session") + 1] = typed
    code, out, _ = run(args, tmp_path)
    assert code == 1 and len(out["reasons"]) == 1 and "name-ref" in out["reasons"][0], out
    if value:
        assert value in out["reasons"][0] and "ListAgents" in out["reasons"][0]
    else:
        assert "REF" not in out["reasons"][0]
    assert not (tmp_path / "output").exists()


def test_check_reports_bad_keys_since_the_rule_and_rewrites_nothing(tmp_path):
    d = tmp_path / "output" / "lessons-1201"
    d.mkdir(parents=True)
    old = dict(GOOD_ROW, session="S6", at="2026-11-29T00:00:00+00:00")       # before the rule: exempt
    new_bad = dict(GOOD_ROW, swarm="1201", session="proj-a1-L4", at="2026-12-02T06:03:22+00:00")
    new_ok = dict(GOOD_ROW, swarm="1201", session="proj-a1-abc123", at="2026-12-02T06:10:00+00:00")
    text = "\n".join(json.dumps(r) for r in (old, new_bad, new_ok)) + "\n"
    (d / "lessons.jsonl").write_text(text, encoding="utf-8")
    code, out, p = run(["check"], tmp_path)
    assert code == 1
    assert out["defects"] == []          # the schema itself holds on every row
    assert out["session_form"] == [{"file": str(d / "lessons.jsonl"), "line": 2, "session": "proj-a1-L4"}]
    assert (d / "lessons.jsonl").read_text(encoding="utf-8") == text


def test_the_ledger_still_reads_a_row_whose_key_is_the_old_form(tmp_path):
    """The key form is not the schema: learning_ledger drops a row validate() refuses, and a lesson
    with an old-form key still carries a lesson worth reading."""
    import swarm_lessons_write as sw
    assert sw.validate(dict(GOOD_ROW, session="proj-a1-L4", at="2026-12-02T06:03:22+00:00")) == []



def test_learning_ledger_reads_an_old_form_key_row_as_a_lesson(tmp_path):
    """2171.F10: read through learning_ledger itself, not only validate()."""
    import learning_ledger as ll
    d = tmp_path / "output" / "lessons-1201"
    d.mkdir(parents=True)
    row = dict(GOOD_ROW, swarm="1201", session="proj-a1-L4", at="2026-12-02T06:03:22+00:00",
               lesson="An old-form key still carries a lesson worth reading.")
    (d / "lessons.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
    mem = tmp_path / "mem"
    mem.mkdir()
    (rec,) = [r for r in ll.read_swarm_lessons(tmp_path, mem) if r["ref"].endswith("lessons.jsonl:1")]
    assert rec["occurrences"] == 1 and "row defect" not in rec["evidence"]
    assert rec["what"].startswith("An old-form key")


# --- L3 unit 3 (swarm 120226): new_rule, disposition, dispose, open. Nick 2026-12-02 14:22
# item 5: a disposition for every lesson at swarm close-out. Old rows are defined by swarm id
# (before 1202), never by the field being absent (org note 2199.F12). ---

NEW = ["add", "--swarm", "1202", "--session", "proj-a1-abc123", "--kind", "mistake",
       "--lesson", "Reported a count without its denominator in a log entry."]


def test_add_carries_new_rule(tmp_path):
    code, out, _ = run(NEW + ["--new-rule", "feedback_count_needs_denominator"], tmp_path)
    assert code == 0, out
    assert rows(tmp_path, "1202")[0]["new_rule"] == "feedback_count_needs_denominator.md"


def test_add_refuses_a_bad_new_rule(tmp_path):
    code, out, _ = run(NEW + ["--new-rule", "Not A Rule"], tmp_path)
    assert code == 1 and any("new_rule" in r for r in out["reasons"])


def test_add_with_a_disposition_seals_it(tmp_path):
    import learning_ledger as ll
    code, out, _ = run(NEW + ["--disposition", "drop", "--detail",
                              "one-off: the branch it named was deleted"], tmp_path)
    assert code == 0, out
    d = rows(tmp_path, "1202")[0]["disposition"]
    assert ll.sealed_disposition(d) is not None


@pytest.mark.parametrize("disp,detail", [("bump", "not a rule"), ("fixed", "it got fixed"),
                                         ("drop", "short"), ("nope", "whatever detail")])
def test_add_refuses_an_invalid_disposition(tmp_path, disp, detail):
    code, out, p = run(NEW + ["--disposition", disp, "--detail", detail], tmp_path)
    assert code != 0


def test_open_lists_a_1202_row_without_a_disposition_and_not_an_older_swarm(tmp_path):
    assert run(GOOD, tmp_path)[0] == 0          # swarm 1129b: exempt by swarm id
    assert run(NEW, tmp_path)[0] == 0           # swarm 1202: needs one
    code, out, _ = run(["open"], tmp_path)
    assert code == 1
    assert out["undisposed"] == 1 and out["rows"][0]["swarm"] == "1202"


def test_dispose_closes_the_row_and_open_goes_clean(tmp_path):
    run(NEW, tmp_path)
    code, out, _ = run(["dispose", "--swarm", "1202", "--line", "1", "--session",
                        "proj-a1-abc123", "--disposition", "fixed", "--detail",
                        "fixed by 4d59c267 in tools/friction_surface.py:200"], tmp_path)
    assert code == 0, out
    assert out["reads_as"] == "terminal"
    assert rows(tmp_path, "1202")[1]["type"] == "dispose"      # appended, never rewritten
    assert run(["open"], tmp_path)[0] == 0
    assert run(["check"], tmp_path)[0] == 0


def test_dispose_refuses_a_second_time_without_replace(tmp_path):
    run(NEW, tmp_path)
    mem = tmp_path / "mem"
    mem.mkdir()
    # A bump disposition needs the rule body to record the fire (2244.F1, org ruling 2026-12-02).
    (mem / "feedback_x.md").write_text("fire: output/lessons-1202/lessons.jsonl:1\n",
                                       encoding="utf-8")
    args = ["--memory-dir", str(mem), "dispose", "--swarm", "1202", "--line", "1",
            "--session", "proj-a1-abc123", "--disposition", "bump", "--detail", "feedback_x.md"]
    assert run(args, tmp_path)[0] == 0
    assert run(args, tmp_path)[0] == 1
    assert run(args + ["--replace"], tmp_path)[0] == 0


def test_dispose_refuses_a_line_that_is_not_a_lesson(tmp_path):
    run(NEW, tmp_path)
    code, out, _ = run(["dispose", "--swarm", "1202", "--line", "7", "--session",
                        "proj-a1-abc123", "--disposition", "drop", "--detail",
                        "no such line exists here"], tmp_path)
    assert code == 1


def test_a_hand_edited_disposition_reads_open(tmp_path):
    """Writer guard: a disposition added by hand (no seal, or a forged seal) is ignored."""
    run(NEW, tmp_path)
    f = tmp_path / "output" / "lessons-1202" / "lessons.jsonl"
    row = json.loads(f.read_text(encoding="utf-8").splitlines()[0])
    row["disposition"] = {"kind": "drop", "detail": "closed by hand without the writer",
                          "session": "x", "at": "2026-12-02T00:00:00+00:00", "seal": "0" * 64}
    f.write_text(json.dumps(row) + "\n", encoding="utf-8")
    code, out, _ = run(["open"], tmp_path)
    assert code == 1 and out["undisposed"] == 1


def test_an_event_whose_lesson_text_changed_does_not_apply(tmp_path):
    run(NEW, tmp_path)
    run(["dispose", "--swarm", "1202", "--line", "1", "--session", "proj-a1-abc123",
         "--disposition", "drop", "--detail", "duplicate of an earlier lesson row"], tmp_path)
    f = tmp_path / "output" / "lessons-1202" / "lessons.jsonl"
    lines = f.read_text(encoding="utf-8").splitlines()
    row = json.loads(lines[0])
    row["lesson"] = "A different lesson text written over the old one."
    f.write_text(json.dumps(row) + "\n" + lines[1] + "\n", encoding="utf-8")
    assert run(["open"], tmp_path)[0] == 1


def test_the_vocabulary_is_imported_not_redefined():
    """One definition: swarm_lessons_write takes DISPOSITION_KINDS from learning_ledger."""
    import learning_ledger as ll
    import swarm_lessons_write as sw
    assert sw.ll.DISPOSITION_KINDS is ll.DISPOSITION_KINDS
    text = SCRIPT.read_text(encoding="utf-8")
    for word in ('"bump"', '"new-rule"', '"drop"', '"fixed"'):
        assert word not in text, f"{word} redefined in swarm_lessons_write"


def test_dispose_refuses_an_empty_session_instead_of_writing_an_unreadable_event(tmp_path):
    """L3 (b), 2026-12-02: dispose() with session '' appended an event validate_event rejects,
    so every reader skipped it and the lesson stayed undisposed with no error."""
    import swarm_lessons_write as sw
    import learning_ledger as ll
    f = tmp_path / "output" / "lessons-1202" / "lessons.jsonl"
    f.parent.mkdir(parents=True)
    f.write_text(json.dumps({"at": "2026-12-02T22:00:00+00:00", "swarm": "1202",
                             "session": "proj-a1-abc123", "kind": "mistake",
                             "lesson": "An example lesson."}) + "\n", encoding="utf-8")
    before = f.read_text(encoding="utf-8")
    out = sw.dispose(tmp_path, "1202", 1, "", "drop", "x" * ll.MIN_DROP_REASON)
    assert out["action"] == "refused" and any("session" in r for r in out["reasons"])
    assert f.read_text(encoding="utf-8") == before


def test_an_impossible_at_date_fails_validation():
    """Fable diff F6 (2026-12-02): '2026-13-45T...' passed the regex, so swarm_date returned ''
    and the row was exempt from the disposition gate instead of refused as invalid."""
    import swarm_lessons_write as sw
    row = {"at": "2026-13-45T00:00:00+00:00", "swarm": "1202", "session": "proj-a1-abc123",
           "kind": "mistake", "lesson": "An example lesson long enough to pass."}
    assert any(r.startswith("at:") for r in sw.validate(row))


# --- Mutation survivors (batch A, 2026-12-02): direct checks of the schema and reader. ---

def _event(**over):
    import learning_ledger as ll
    at = "2026-12-02T10:00:00+00:00"
    ev = {"type": "dispose", "at": at, "swarm": "1202", "session": "proj-a1-abc123",
          "line": 1, "lesson_sha": "abc123",
          "disposition": ll.make_disposition("drop", "a recurrence of an existing rule",
                                             "proj-a1-abc123", at)}
    ev.update(over)
    return ev


def test_a_valid_dispose_event_validates_clean_through_validate():
    import swarm_lessons_write as sw
    assert sw.validate(_event()) == []


@pytest.mark.parametrize("line", [0, -1, "1", None, 1.0, True, False])
def test_a_dispose_event_line_must_be_a_positive_integer(line):
    import swarm_lessons_write as sw
    assert sw.validate(_event(line=line)) == ["line: not a positive integer"]


def test_a_dispose_event_with_a_broken_seal_is_invalid():
    import swarm_lessons_write as sw
    ev = _event()
    ev["disposition"] = dict(ev["disposition"], detail="edited after sealing")
    assert sw.validate(ev) == ["disposition: missing, invalid, or its seal does not match"]
    assert sw.validate(_event(disposition=None)) == [
        "disposition: missing, invalid, or its seal does not match"]


@pytest.mark.parametrize("at", ["2026-12-02", "20261202T100000", "2026-13-45T00:00:00"])
def test_a_lesson_at_needs_a_dated_iso_timestamp_with_a_time(at):
    import swarm_lessons_write as sw
    row = {"at": at, "swarm": "1202", "session": "proj-a1-abc123", "kind": "mistake",
           "lesson": "Reported a count without its denominator in a log entry."}
    assert "at: not an ISO timestamp" in sw.validate(row)


def test_read_rows_on_a_missing_file_is_an_empty_list(tmp_path):
    import swarm_lessons_write as sw
    assert sw.read_rows(tmp_path / "nope" / "lessons.jsonl") == []


def test_read_rows_skips_blank_lines_and_keeps_physical_numbers(tmp_path):
    import swarm_lessons_write as sw
    f = tmp_path / "lessons.jsonl"
    f.write_text('{"a": 1}\n\n   \nnot json\n{"b": 2}\n', encoding="utf-8")
    assert sw.read_rows(f) == [(1, {"a": 1}), (4, None), (5, {"b": 2})]


# --- Mutation survivors (swarm_lessons_write at 32b38507, 2026-12-02): dispose() and the bump
# evidence check called directly, each refusal asserted by its reason and an unchanged file. ---

def _seeded(tmp_path):
    assert run(GOOD, tmp_path)[0] == 0
    return tmp_path / "output" / "lessons-1129b" / "lessons.jsonl"


def _dispose_direct(root, **over):
    import swarm_lessons_write as sw
    args = dict(swarm="1129b", line=1, session="proj-a1-abc123", kind="drop",
                detail="a recurrence of an existing rule")
    args.update(over)
    return sw.dispose(root, **args)


@pytest.mark.parametrize("over,reason", [
    ({"session": "Not A Session"}, "session: 'Not A Session' is not name-ref"),
    ({"swarm": "bad swarm"}, "swarm: 'bad swarm' is not a folder suffix like 1129b"),
    ({"kind": "closed"}, "disposition: 'closed' is not one of"),
])
def test_dispose_refuses_a_bad_argument_by_name(tmp_path, over, reason):
    f = _seeded(tmp_path)
    before = f.read_bytes()
    out = _dispose_direct(tmp_path, **over)
    assert out["action"] == "refused" and any(reason in r for r in out["reasons"]), out
    assert f.read_bytes() == before


def test_dispose_refuses_a_swarm_with_no_lessons_file(tmp_path):
    out = _dispose_direct(tmp_path, swarm="1201")
    assert out == {"action": "refused", "reasons": [
        f"no lessons file: {tmp_path / 'output' / 'lessons-1201' / 'lessons.jsonl'}"]}


def test_dispose_refuses_a_line_that_is_an_event_or_missing(tmp_path):
    f = _seeded(tmp_path)
    assert _dispose_direct(tmp_path)["action"] == "disposed"       # line 2 is now an event
    for line in (2, 9):
        before = f.read_bytes()
        assert _dispose_direct(tmp_path, line=line) == {
            "action": "refused", "reasons": [f"line {line} is not a valid lesson row"]}
        assert f.read_bytes() == before


def test_dispose_twice_without_replace_is_refused_by_reason(tmp_path):
    f = _seeded(tmp_path)
    assert _dispose_direct(tmp_path)["action"] == "disposed"
    before = f.read_bytes()
    assert _dispose_direct(tmp_path, detail="another reason for dropping it") == {
        "action": "refused",
        "reasons": ["line 1 already has a disposition; pass --replace to supersede"]}
    assert f.read_bytes() == before


def test_dispose_refuses_when_the_lessons_lock_times_out(tmp_path, monkeypatch):
    import contextlib
    import inbox_lock
    f = _seeded(tmp_path)
    before = f.read_bytes()

    @contextlib.contextmanager
    def busy(*a, **k):
        raise inbox_lock.LockTimeout("held by a test")
        yield

    monkeypatch.setattr(inbox_lock, "file_lock", busy)
    assert _dispose_direct(tmp_path) == {
        "action": "refused", "reasons": ["locked by another writer: held by a test"]}
    assert f.read_bytes() == before


def test_a_bump_on_a_missing_rule_file_is_refused(tmp_path):
    import swarm_lessons_write as sw
    why = sw.bump_evidence_defect(tmp_path, "feedback_missing.md",
                                  "output/lessons-1129b/lessons.jsonl:1")
    assert why == f"disposition bump: rule file {tmp_path / 'feedback_missing.md'} is missing"


def test_the_default_memory_dir_is_memory_writes(monkeypatch, tmp_path):
    import memory_write
    import swarm_lessons_write as sw
    monkeypatch.setattr(memory_write, "default_memory_dir", lambda: tmp_path / "live")
    assert sw._default_memory_dir() == tmp_path / "live"


def test_add_accepts_a_bump_whose_fire_is_recorded(tmp_path):
    mem = tmp_path / "mem"
    mem.mkdir()
    (mem / "feedback_x.md").write_text("fire: output/lessons-1129b/lessons.jsonl:1\n",
                                       encoding="utf-8")
    code, out, p = run(["--memory-dir", str(mem)] + GOOD + ["--disposition", "bump",
                                                            "--detail", "feedback_x.md"],
                       tmp_path)
    assert code == 0 and out["action"] == "added", p.stdout + p.stderr
    (r,) = rows(tmp_path)
    assert r["disposition"]["kind"] == "bump"


# --- retro-1204 (red team P1 1): a new-rule disposition is refused until the rule file exists, so
# a GAP cannot read as closed while no rule was written. ---
def test_dispose_new_rule_needs_the_rule_file(tmp_path):
    run(NEW, tmp_path)
    mem = tmp_path / "mem"
    mem.mkdir()
    args = ["--memory-dir", str(mem), "dispose", "--swarm", "1202", "--line", "1",
            "--session", "proj-a1-abc123", "--disposition", "new-rule", "--detail",
            "feedback_count_needs_denominator.md"]
    code, out, _ = run(args, tmp_path)
    assert code == 1 and "does not exist" in out["reasons"][0]
    (mem / "feedback_count_needs_denominator.md").write_text("rule\n", encoding="utf-8")
    assert run(args, tmp_path)[0] == 0


def test_add_with_a_new_rule_disposition_needs_the_rule_file(tmp_path):
    mem = tmp_path / "mem"
    mem.mkdir()
    args = ["--memory-dir", str(mem)] + GOOD + ["--disposition", "new-rule", "--detail",
                                                "feedback_new_thing.md"]
    code, out, _ = run(args, tmp_path)
    assert code == 1 and any("does not exist" in r for r in out["reasons"])
    (mem / "feedback_new_thing.md").write_text("rule\n", encoding="utf-8")
    assert run(args, tmp_path)[0] == 0


# --- retro-1204 landing round: mutation survivors of swarm_lessons_write against its own tests
# (740f2c62): the uncited-bump refusals on both write paths, a lesson's own sealed disposition,
# and invalid_rows. ---
def _uncited_rule(tmp_path):
    mem = tmp_path / "mem"
    mem.mkdir()
    (mem / "feedback_x.md").write_text("fire: some other lesson\n", encoding="utf-8")
    return mem


def test_add_refuses_a_bump_whose_fire_is_not_recorded(tmp_path):
    mem = _uncited_rule(tmp_path)
    code, out, p = run(["--memory-dir", str(mem)] + GOOD + ["--disposition", "bump",
                                                            "--detail", "feedback_x.md"], tmp_path)
    assert code == 1 and out["action"] == "refused", p.stdout + p.stderr
    (why,) = out["reasons"]
    assert why.startswith("disposition bump: feedback_x.md does not record a fire of "
                          "output/lessons-1129b/lessons.jsonl:1")
    assert not (tmp_path / "output" / "lessons-1129b" / "lessons.jsonl").exists() or rows(tmp_path) == []


def test_dispose_refuses_a_bump_whose_fire_is_not_recorded(tmp_path):
    import swarm_lessons_write as sw
    f = _seeded(tmp_path)
    before = f.read_bytes()
    out = _dispose_direct(tmp_path, kind="bump", detail="feedback_x.md",
                          memory_dir=_uncited_rule(tmp_path))
    assert out["action"] == "refused" and len(out["reasons"]) == 1
    assert out["reasons"][0].startswith("disposition bump: feedback_x.md does not record a fire "
                                        "of output/lessons-1129b/lessons.jsonl:1")
    assert f.read_bytes() == before
    assert sw.bump_evidence_defect(tmp_path / "mem", "feedback_x.md",
                                   "output/lessons-1129b/lessons.jsonl:1") == out["reasons"][0]


def test_a_lessons_own_sealed_disposition_counts(tmp_path):
    import swarm_lessons_write as sw
    assert run(NEW + ["--disposition", "drop", "--detail",
                      "one-off: the branch it named was deleted"], tmp_path)[0] == 0
    f = tmp_path / "output" / "lessons-1202" / "lessons.jsonl"
    done = sw.dispositions(sw.read_rows(f))
    assert list(done) == [1] and done[1]["kind"] == "drop"
    assert sw.undisposed(tmp_path) == []


def test_invalid_rows_names_each_bad_line_and_skips_good_ones(tmp_path):
    import swarm_lessons_write as sw
    f = _seeded(tmp_path)
    with f.open("a", encoding="utf-8") as fh:
        fh.write("not json\n")
        fh.write(json.dumps({"swarm": "1129b"}) + "\n")
    got = sw.invalid_rows(tmp_path)
    assert [(r["line"], r["swarm"], r["file"]) for r in got] == [(2, "1129b", str(f)),
                                                                 (3, "1129b", str(f))]
    assert got[0]["reason"] == "not a JSON object"
    assert got[1]["reason"] == "; ".join(sw.validate({"swarm": "1129b"}))
    assert sw.invalid_rows(tmp_path, "1129b") == got
    assert sw.invalid_rows(tmp_path, "1201") == []


# ---- swarm-120626c S1 Do (7): the two refusals that burned turns print the form to use --------

@pytest.mark.parametrize("over,needle", [
    (["--session", "L9 851615"], "lowercase letters, digits and hyphens"),
    (["--rule", "Any staged patch line uses -F 0; its failure test alters a context line..md"],
     "put the rule text in --lesson"),
    (["--new-rule", "Rule text that is not a file name"], "put the rule text in --lesson"),
])
def test_s1_refusal_prints_the_form_to_use(tmp_path, over, needle):
    argv = list(GOOD)
    if over[0] in argv:
        i = argv.index(over[0])
        argv[i + 1] = over[1]
    else:
        argv += over
    code, out, p = run(argv, tmp_path)
    assert code == 1 and out["action"] == "refused", p.stdout + p.stderr
    assert any(needle in r for r in out["reasons"]), out


def test_s1_dispose_runs_the_contract_only_on_a_well_formed_disposition(tmp_path):
    # mutation survivor at 0d26dc50 (dispose, `if not reasons:`): a malformed disposition is
    # refused for its form alone; the closure contract's reasons are not added on top.
    _seeded(tmp_path)
    out = _dispose_direct(tmp_path, session="Not A Session", kind="skill",
                          detail='.claude/skills/nope/SKILL.md "some step text that is long"')
    assert out["action"] == "refused"
    assert len(out["reasons"]) == 1 and "name-ref" in out["reasons"][0], out


# ---- Grok 2576.F1: `add --disposition` runs the closure contract, as dispose does ------------

@pytest.mark.parametrize("disp,detail,ok", [
    ("skill", "standup step 4", False),                                    # token, no SKILL.md
    ("skill", '.claude/skills/demo/SKILL.md "Read the notes before drafting" (L5)', False),
    ("skill", '.claude/skills/demo/SKILL.md "Read the notes before drafting"', True),
    ("fixed", "tools/x.py:12", False),                                     # line-number pointer
    ("fixed", "0000000", False),                                           # sha git cannot resolve
    ("drop", "one-off: the branch it named was deleted", True),
])
def test_add_with_a_disposition_runs_the_close_contract(tmp_path, disp, detail, ok):
    skill = tmp_path / ".claude" / "skills" / "demo" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("# Demo\n\n1. Read the notes before drafting any message.\n",
                     encoding="utf-8")
    code, out, p = run(NEW + ["--disposition", disp, "--detail", detail], tmp_path)
    if ok:
        assert code == 0, p.stdout + p.stderr
    else:
        assert code == 1 and out["action"] == "refused", p.stdout + p.stderr
        f = tmp_path / "output" / "lessons-1202" / "lessons.jsonl"
        assert not f.exists() or not f.read_text(encoding="utf-8").strip()


def test_add_keeps_the_form_reason_when_the_form_is_bad(tmp_path):
    # mutation survivor at 6774595b (cmd_add, `if not bad:`): the contract runs only on a
    # well-formed disposition, so a malformed one is refused for its form, by name.
    code, out, p = run(NEW + ["--disposition", "bump", "--detail", "x"], tmp_path)
    assert code == 1 and any(r.startswith("disposition bump:") for r in out["reasons"]), out


# --- swarm 122026 S4 (audit P5): the none kind. A none row records that a session had no lesson,
# with its reason; it asks nobody for anything, so the writer closes it as a drop when it writes it.

NONE_ROW = ["add", "--swarm", "1220", "--session", "proj-org-abc123", "--kind", "none", "--lesson"]


@pytest.mark.parametrize("reason", ["no lesson: a 20 minute tenure, one dispatch",
                                    "nothing new; feedback_x.md already covers the one slip"],
                         ids=["plain", "names_a_rule"])
def test_a_none_row_is_written_closed_and_is_never_a_fire(tmp_path, reason):
    import learning_ledger as ll
    mem = tmp_path / "mem"
    mem.mkdir()
    (mem / "feedback_x.md").write_text(
        "---\nname: feedback_x\nmetadata:\n  type: feedback\n  occurrences: 1\n"
        "  reopen_at: 3\n---\nbody\n", encoding="utf-8")
    code, out, p = run(["--memory-dir", str(mem), *NONE_ROW, reason], tmp_path)
    assert code == 0, p.stdout + p.stderr
    (r,) = rows(tmp_path, "1220")
    assert r["kind"] == "none" and r["lesson"] == reason
    assert ll.sealed_disposition(r["disposition"])["kind"] == "drop"
    assert r["disposition"]["detail"] == reason
    assert run(["open"], tmp_path)[0] == 0          # never blocks the next launch
    assert run(["check"], tmp_path)[0] == 0
    (rec,) = ll.classify_swarm_lessons(ll.read_swarm_lessons(tmp_path, mem), mem)
    assert rec["state"] == "dropped" and rec["due"] is False


def test_an_explicit_disposition_on_a_none_row_is_kept(tmp_path):
    code, out, _ = run([*NONE_ROW, "no lesson: a 20 minute tenure", "--disposition", "drop",
                        "--detail", "a reason of its own, given by the caller"], tmp_path)
    assert code == 0, out
    assert rows(tmp_path, "1220")[0]["disposition"]["detail"] == "a reason of its own, given by the caller"


def test_a_detail_without_a_disposition_is_still_refused_on_a_none_row(tmp_path):
    code, out, _ = run([*NONE_ROW, "no lesson: a 20 minute tenure", "--detail", "a stray detail value"],
                       tmp_path)
    assert code == 1 and any("disposition" in r for r in out["reasons"]), out


def test_only_a_none_row_is_closed_by_the_writer(tmp_path):
    assert run(NEW, tmp_path)[0] == 0
    assert "disposition" not in rows(tmp_path, "1202")[0]


# --- --surface: the file a fix would change (S11, 2026-12-24) --------------------------------

def _add_at(monkeypatch, capsys, root, at, swarm, *extra, kind="mistake"):
    """add in-process with the clock set: swarm_date takes the year from the row's date."""
    import datetime as dt
    import swarm_lessons_write as slw

    class Clock(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.fromisoformat(at).astimezone(tz)
    monkeypatch.setattr(slw, "datetime", Clock)
    code = slw.main(["--root", str(root), "add", "--swarm", swarm, "--session", "proj-a1-abc123",
                     "--kind", kind, "--lesson", "A lesson text long enough.", *extra])
    return code, json.loads(capsys.readouterr().out)


@pytest.mark.parametrize("at,swarm,kind,refused", [
    ("2026-12-24T12:00:00+00:00", "1223", "mistake", False),
    ("2026-12-28T12:00:00+00:00", "1225", "mistake", False),
    ("2026-12-26T12:00:00+00:00", "1226", "mistake", True),
    ("2026-12-26T12:00:00+00:00", "1226b", "friction", True),
    ("2027-01-03T12:00:00+00:00", "0102", "mistake", True),
    ("2027-01-03T12:00:00+00:00", "0102", "none", False),
])
def test_lesson_without_surface_refused_from_start_date(tmp_path, monkeypatch, capsys, at, swarm,
                                                        kind, refused):
    code, out = _add_at(monkeypatch, capsys, tmp_path, at, swarm, kind=kind)
    assert (code, out["action"]) == ((1, "refused") if refused else (0, "added")), out
    if refused:
        (reason,) = out["reasons"]
        assert '--surface "$(cat -- <file:surface>)"' in reason
        assert not (tmp_path / "output").exists()


@pytest.mark.parametrize("surface,ok", [
    ("tools/x.py", True), ("none: no file could stop it", True),
    ("none", False), ("none:", False), ("none: ", False), ("tools/missing.py", False),
    ("tools", False), ("./tools/x.py", False), ("tools/../tools/x.py", False), ("{root}/tools/x.py", False),
])
def test_a_surface_is_an_existing_repo_file_or_a_reason(tmp_path, monkeypatch, capsys, surface, ok):
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "x.py").write_text("", encoding="utf-8")
    surface = surface.format(root=tmp_path)
    code, out = _add_at(monkeypatch, capsys, tmp_path, "2026-12-26T12:00:00+00:00", "1226",
                        "--surface", surface)
    assert code == (0 if ok else 1), out
    if ok:
        assert rows(tmp_path, "1226")[0]["surface"] == surface
    else:
        assert "surface" in out["reasons"][0]


def test_the_surface_is_checked_only_on_a_row_that_is_otherwise_valid(tmp_path, monkeypatch, capsys):
    code, out = _add_at(monkeypatch, capsys, tmp_path, "2026-12-26T12:00:00+00:00", "1226",
                        "--lesson", "short")
    assert (code, out["action"]) == (1, "refused")
    (reason,) = out["reasons"]
    assert reason.startswith("lesson")
