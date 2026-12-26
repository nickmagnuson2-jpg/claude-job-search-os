#!/usr/bin/env python3
"""tools/workstream_write.py add-section: a dated workstream section whose time comes from the
clock, appended without rewriting the file.

Origin (C3, output/overnight-112126/DECISIONS.md): on 2026-11-21 a hand-typed heading read
"18:12" when the clock read 18:47 (data/workstreams/hooks.md), and two sessions racing on one
workstream file could drop each other's sections. The writer takes no time argument at all.
"""
import importlib
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "tools"
TOOL = TOOLS / "workstream_write.py"
FIXED = datetime(2026, 11, 21, 18, 47, tzinfo=timezone(timedelta(hours=-8)))


@pytest.fixture
def ww(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBSEARCH_LOCK_DIR", str(tmp_path / "locks"))
    sys.path.insert(0, str(TOOLS))
    try:
        mod = importlib.import_module("workstream_write")
    finally:
        sys.path.remove(str(TOOLS))
    monkeypatch.setattr(mod, "_now", lambda: FIXED)
    return mod


@pytest.fixture
def ws(tmp_path):
    d = tmp_path / "repo" / "data" / "workstreams"
    d.mkdir(parents=True)
    f = d / "hooks.md"
    f.write_text("# Hooks\n\n## 2026-11-20 10:00 by `date` | earlier\n- old entry\n",
                 encoding="utf-8")
    return f


def _call(ww, capsys, *argv):
    code = ww.main(list(argv))
    return code, json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def test_appends_a_clock_stamped_section_and_keeps_every_prior_byte(ww, ws, capsys):
    before = ws.read_bytes()
    code, out = _call(ww, capsys, "add-section", str(ws), "--title", "S5: C2 committed",
                      "--body", "- Changed: x\n- Next: y")
    assert code == 0, out
    after = ws.read_bytes()
    assert after.startswith(before)
    added = after[len(before):].decode("utf-8")
    assert added == "\n## 2026-11-21 18:47 by `date` | S5: C2 committed\n- Changed: x\n- Next: y\n"
    assert out["status"] == "ok"
    assert out["heading"] == "## 2026-11-21 18:47 by `date` | S5: C2 committed"
    assert out["bytes"] == len(added.encode("utf-8"))
    assert out["file"] == str(ws.resolve())


def test_the_heading_matches_the_org_cron_reader_shape(ww, ws, capsys):
    _call(ww, capsys, "add-section", str(ws), "--title", "S5: start", "--body", "x")
    last = [ln for ln in ws.read_text(encoding="utf-8").splitlines() if ln.startswith("## ")][-1]
    import re
    assert re.fullmatch(r"## \d{4}-\d{2}-\d{2} \d{2}:\d{2} by `date` \| S5: .+", last)


def test_a_file_without_a_final_newline_gets_one_before_the_section(ww, ws, capsys):
    ws.write_text("# Hooks\n- no newline at end", encoding="utf-8")
    _call(ww, capsys, "add-section", str(ws), "--title", "t", "--body", "b")
    assert ws.read_text(encoding="utf-8") == (
        "# Hooks\n- no newline at end\n\n## 2026-11-21 18:47 by `date` | t\nb\n")


def test_an_empty_file_gets_the_section_without_a_stray_newline_first(ww, ws, capsys):
    ws.write_text("", encoding="utf-8")
    _call(ww, capsys, "add-section", str(ws), "--title", "t", "--body", "b")
    assert ws.read_text(encoding="utf-8") == "\n## 2026-11-21 18:47 by `date` | t\nb\n"


def test_an_empty_body_writes_the_heading_only(ww, ws, capsys):
    before = ws.read_text(encoding="utf-8")
    code, _ = _call(ww, capsys, "add-section", str(ws), "--title", "t", "--body", "")
    assert code == 0
    assert ws.read_text(encoding="utf-8") == before + "\n## 2026-11-21 18:47 by `date` | t\n"


def test_blank_line_puts_one_blank_line_between_heading_and_body(ww, ws):
    """land_branch.py --verify-landed's layout (single-writer-1205); add-section --blank-line
    sets it from the CLI, for repairing a refused landing record."""
    before = ws.read_text(encoding="utf-8")
    ww.add_section(ws, "t", "- a\n- b", blank_line=True)
    assert ws.read_text(encoding="utf-8") == (
        before + "\n## 2026-11-21 18:47 by `date` | t\n\n- a\n- b\n")


def test_the_cli_blank_line_flag_matches_the_landing_record_layout(ww, ws, capsys):
    before = ws.read_text(encoding="utf-8")
    code, _ = _call(ww, capsys, "add-section", str(ws), "--title", "t", "--body", "- a",
                    "--blank-line")
    assert code == 0
    assert ws.read_text(encoding="utf-8") == before + "\n## 2026-11-21 18:47 by `date` | t\n\n- a\n"


def test_blank_line_with_an_empty_body_writes_the_heading_only(ww, ws):
    before = ws.read_text(encoding="utf-8")
    ww.add_section(ws, "t", "", blank_line=True)
    assert ws.read_text(encoding="utf-8") == before + "\n## 2026-11-21 18:47 by `date` | t\n"


def test_body_file_and_stdin(ww, ws, capsys, tmp_path, monkeypatch):
    bf = tmp_path / "body.md"
    bf.write_text("- from a file\n", encoding="utf-8")
    assert _call(ww, capsys, "add-section", str(ws), "--title", "a", "--body-file", str(bf))[0] == 0
    import io
    monkeypatch.setattr(sys, "stdin", io.StringIO("- from stdin\n"))
    assert _call(ww, capsys, "add-section", str(ws), "--title", "b", "--body-file", "-")[0] == 0
    text = ws.read_text(encoding="utf-8")
    assert text.endswith("| a\n- from a file\n\n## 2026-11-21 18:47 by `date` | b\n- from stdin\n")


def test_an_unreadable_body_file_is_named(ww, ws, capsys, tmp_path):
    code, out = _call(ww, capsys, "add-section", str(ws), "--title", "a",
                      "--body-file", str(tmp_path / "missing.md"))
    assert code == 1 and out["code"] == "body_unreadable"
    assert "missing.md" in out["message"]


@pytest.mark.parametrize("title", ["2026-11-21 18:12 S5: x", "18:12 S5: x", "~18:1x S5",
                                   "  9:05 thing"])
def test_a_title_that_starts_with_a_typed_stamp_is_refused(ww, ws, capsys, title):
    before = ws.read_bytes()
    code, out = _call(ww, capsys, "add-section", str(ws), "--title", title, "--body", "b")
    assert code == 1 and out["code"] == "typed_stamp_in_title"
    assert "clock" in out["message"]
    assert ws.read_bytes() == before


def test_a_title_with_a_time_later_in_it_is_allowed(ww, ws, capsys):
    code, _ = _call(ww, capsys, "add-section", str(ws), "--title", "S5: reply to the 07:36 ping",
                    "--body", "b")
    assert code == 0


@pytest.mark.parametrize("title,code_", [("   ", "empty_title"), ("a\nb", "multiline_title"),
                                          ("a\rb", "multiline_title")])
def test_bad_titles_are_named(ww, ws, capsys, title, code_):
    code, out = _call(ww, capsys, "add-section", str(ws), "--title", title, "--body", "b")
    assert code == 1 and out["code"] == code_


@pytest.mark.parametrize("body", ["## 2026-11-21 18:12 by `date` | smuggled",
                                  "- a\n  ## 2026-11-21 | indented dated heading",
                                  "x\n##\t2026-01-01 tab"])
def test_a_dated_heading_inside_the_body_is_refused(ww, ws, capsys, body):
    before = ws.read_bytes()
    code, out = _call(ww, capsys, "add-section", str(ws), "--title", "t", "--body", body)
    assert code == 1 and out["code"] == "dated_heading_in_body"
    assert ws.read_bytes() == before


def test_undated_subheadings_in_the_body_are_fine(ww, ws, capsys):
    code, _ = _call(ww, capsys, "add-section", str(ws), "--title", "t",
                    "--body", "### Detail\n## Not dated\n- see 2026-11-21 18:12 in hooks.md")
    assert code == 0


def test_only_files_in_data_workstreams_are_accepted(ww, tmp_path, capsys):
    other = tmp_path / "repo" / "output" / "workstreams"
    other.mkdir(parents=True)
    f = other / "x.md"
    f.write_text("x\n", encoding="utf-8")
    code, out = _call(ww, capsys, "add-section", str(f), "--title", "t", "--body", "b")
    assert code == 1 and out["code"] == "not_a_workstream"
    (tmp_path / "repo" / "data").mkdir()
    g = tmp_path / "repo" / "data" / "notes.md"
    g.write_text("x\n", encoding="utf-8")
    code, out = _call(ww, capsys, "add-section", str(g), "--title", "t", "--body", "b")
    assert code == 1 and out["code"] == "not_a_workstream"
    assert f.read_text(encoding="utf-8") == "x\n" and g.read_text(encoding="utf-8") == "x\n"


def test_a_missing_workstream_is_not_created(ww, ws, capsys):
    new = ws.parent / "new-stream.md"
    code, out = _call(ww, capsys, "add-section", str(new), "--title", "t", "--body", "b")
    assert code == 1 and out["code"] == "no_such_workstream"
    assert "registry" in out["message"]
    assert not new.exists()


def test_a_non_markdown_file_is_refused(ww, ws, capsys):
    j = ws.parent / "backlog-exempt.json"
    j.write_text("{}", encoding="utf-8")
    code, out = _call(ww, capsys, "add-section", str(j), "--title", "t", "--body", "b")
    assert code == 1 and out["code"] == "not_markdown"
    assert j.read_text(encoding="utf-8") == "{}"


def test_there_is_no_time_argument(ww, ws):
    with pytest.raises(SystemExit) as e:
        ww.main(["add-section", str(ws), "--title", "t", "--body", "b", "--time", "18:12"])
    assert e.value.code == 2


def test_body_and_body_file_are_exclusive_and_one_is_required(ww, ws):
    with pytest.raises(SystemExit):
        ww.main(["add-section", str(ws), "--title", "t"])
    with pytest.raises(SystemExit):
        ww.main(["add-section", str(ws), "--title", "t", "--body", "b", "--body-file", "-"])


def test_a_held_lock_times_out_with_a_named_error_and_writes_nothing(ww, ws, capsys,
                                                                     monkeypatch):
    monkeypatch.setattr(ww, "LOCK_TIMEOUT_S", 0.2)
    holder = subprocess.Popen(
        [sys.executable, "-c",
         "import sys,time; sys.path.insert(0, %r)\n"
         "from inbox_lock import file_lock\n"
         "with file_lock(%r, timeout=0):\n"
         "    print('held', flush=True); time.sleep(30)\n" % (str(TOOLS), str(ws.resolve()))],
        stdout=subprocess.PIPE, text=True, env={**os.environ})
    try:
        assert holder.stdout.readline().strip() == "held"
        before = ws.read_bytes()
        code, out = _call(ww, capsys, "add-section", str(ws), "--title", "t", "--body", "b")
    finally:
        holder.kill()
        holder.wait()
    assert code == 1 and out["code"] == "lock_timeout"
    assert ws.read_bytes() == before


def test_a_concurrent_lock_unaware_append_is_never_lost(ww, ws, capsys, monkeypatch):
    # A `cat >>` landing between the stamp and the write must survive: the writer appends,
    # it never rewrites the file from a copy it read earlier.
    real_now = ww._now

    def now_with_interleaved_append():
        with ws.open("a", encoding="utf-8") as f:
            f.write("\n## 2026-11-21 18:46 by `date` | other session via cat >>\n- theirs\n")
        return real_now()

    monkeypatch.setattr(ww, "_now", now_with_interleaved_append)
    _call(ww, capsys, "add-section", str(ws), "--title", "mine", "--body", "- mine")
    text = ws.read_text(encoding="utf-8")
    assert "- theirs" in text and "- mine" in text
    assert text.index("- theirs") < text.index("- mine")


def test_two_writer_processes_both_land(ws, tmp_path):
    env = {**os.environ, "JOBSEARCH_LOCK_DIR": str(tmp_path / "locks"),
           "PYTHONIOENCODING": "utf-8"}
    procs = [subprocess.Popen([sys.executable, str(TOOL), "add-section", str(ws), "--title",
                               f"writer {i}", "--body", f"- body {i}"],
                              stdout=subprocess.PIPE, text=True, env=env) for i in range(6)]
    outs = [json.loads(p.communicate()[0]) for p in procs]
    assert all(o["status"] == "ok" for o in outs)
    text = ws.read_text(encoding="utf-8")
    for i in range(6):
        assert f"| writer {i}\n- body {i}\n" in text


def test_cli_end_to_end_stamps_the_real_clock(ws, tmp_path):
    env = {**os.environ, "JOBSEARCH_LOCK_DIR": str(tmp_path / "locks"),
           "PYTHONIOENCODING": "utf-8"}
    lo = datetime.now().astimezone().replace(second=0, microsecond=0)
    r = subprocess.run([sys.executable, str(TOOL), "add-section", str(ws), "--title", "live",
                        "--body", "b"], capture_output=True, text=True, env=env)
    hi = datetime.now().astimezone()
    assert r.returncode == 0, r.stdout + r.stderr
    out = json.loads(r.stdout)
    stamp = datetime.strptime(out["heading"][3:19], "%Y-%m-%d %H:%M").astimezone()
    assert lo <= stamp <= hi


def test_error_messages_are_the_message_not_the_args_tuple(ww, ws, capsys):
    j = ws.parent / "x.txt"
    j.write_text("x", encoding="utf-8")
    code, out = _call(ww, capsys, "add-section", str(j), "--title", "t", "--body", "b")
    assert out["message"] == f"{j} is not a .md file"


def test_the_file_descriptor_is_closed_after_each_write(ww, ws, capsys):
    def open_fds():
        return len(os.listdir("/dev/fd"))
    _call(ww, capsys, "add-section", str(ws), "--title", "warm", "--body", "b")
    before = open_fds()
    for i in range(40):
        _call(ww, capsys, "add-section", str(ws), "--title", f"t{i}", "--body", "b")
    assert open_fds() - before < 5


def test_a_short_write_is_reported_not_claimed_ok(ww, ws, capsys, monkeypatch):
    real = os.write
    monkeypatch.setattr(ww.os, "write", lambda fd, data: real(fd, data[:5]))
    code, out = _call(ww, capsys, "add-section", str(ws), "--title", "t", "--body", "b")
    monkeypatch.undo()
    assert code == 1 and out["code"] == "short_write"
    assert out["message"].startswith("wrote 5 of ")


# ============================================================================ add-next
# Origin (2026-11-23, org f1 / Nick): S3's suite failed at 07:59 on a header Next date that had
# gone stale, and the repair was a hand-written python edit: a typed date and no lock. add-next
# appends one item to the ```json next block with today's date from the clock, under
# inbox_lock.atomic_update, parsed by workstream_state's own reader so the two cannot disagree.

WS_TEXT = """# Workstream: demo

| Field | Value |
|---|---|
| **Status** | ACTIVE |
| **Owner** | s5 |
| **Value** | V2 |
| **Size** | S |
| **Blocker** | none |
| **Files** | `new:tools/x.py` |

```json next
[
  {
    "date": "2026-11-09",
    "action": "An old grandfathered item with no done_when at all"
  },
  {
    "date": "2026-11-20",
    "action": "Second item, the newest before this test runs",
    "done_when": "a dated section says it is done"
  }
]
```

## 2026-11-21 10:00 by `date` | a section newer than every next item
- body
"""


@pytest.fixture
def wsn(tmp_path):
    d = tmp_path / "repo" / "data" / "workstreams"
    d.mkdir(parents=True)
    f = d / "demo.md"
    f.write_text(WS_TEXT, encoding="utf-8")
    return f


def _state():
    sys.path.insert(0, str(TOOLS))
    try:
        return importlib.import_module("workstream_state")
    finally:
        sys.path.remove(str(TOOLS))


def _check(path):
    st = _state()
    return st.check_workstream("demo", path.read_text(encoding="utf-8"), today=FIXED.date(),
                               root=path.parents[2], question_state=lambda q: None,
                               branch_state=lambda b: None)


def _items(path):
    st = _state()
    text = path.read_text(encoding="utf-8")
    items, reasons = st._read_next(st._visible_lines(text), st.read_header(text)["end"],
                                   FIXED.date())
    assert reasons == []
    return items


NEW = {"action": "Rebase the writer branch on main and rerun the suite",
       "done_when": "a PASS row for the new tip is in tools/.suite-ledger.jsonl"}


def _add(ww, capsys, path, **kw):
    a = {**NEW, **kw}
    return _call(ww, capsys, "add-next", str(path), "--action", a["action"],
                 "--done-when", a["done_when"])


def test_add_next_appends_one_item_dated_today_from_the_clock(ww, wsn, capsys):
    before = _items(wsn)
    code, out = _add(ww, capsys, wsn)
    assert code == 0, out
    after = _items(wsn)
    assert after == before + [{"date": "2026-11-21", **NEW}]
    assert out["status"] == "ok"
    assert out["item"] == {"date": "2026-11-21", **NEW}
    assert out["file"] == str(wsn.resolve())


def test_add_next_never_touches_an_existing_byte(ww, wsn, capsys):
    original = wsn.read_text(encoding="utf-8")
    _add(ww, capsys, wsn)
    new = wsn.read_text(encoding="utf-8")
    inserted = (',\n  {\n    "date": "2026-11-21",\n    "action": "' + NEW["action"] +
                '",\n    "done_when": "' + NEW["done_when"] + '"\n  }')
    assert inserted in new
    assert new.replace(inserted, "", 1) == original


def test_the_written_file_passes_check_workstream(ww, wsn, capsys):
    # Before: the newest next item (11-20) is older than the newest dated section (11-21),
    # the stale-header shape that failed S3's suite. After add-next: no reasons.
    assert any("older than the newest dated section" in r for r in _check(wsn)["reasons"])
    _add(ww, capsys, wsn)
    assert _check(wsn)["reasons"] == []


def test_quotes_backslashes_and_unicode_round_trip(ww, wsn, capsys):
    action = 'Fix the "stale" header \\ in café notes, then rerun'
    code, out = _add(ww, capsys, wsn, action=action)
    assert code == 0, out
    assert _items(wsn)[-1]["action"] == action


def test_a_concurrent_cat_append_during_add_next_survives(ww, wsn, capsys, monkeypatch):
    real_now, fired = ww._now, []

    def now_with_interleaved_append():
        if not fired:
            fired.append(1)
            with wsn.open("a", encoding="utf-8") as f:
                f.write("\n## 2026-11-21 18:46 by `date` | other session via cat >>\n- theirs\n")
        return real_now()

    monkeypatch.setattr(ww, "_now", now_with_interleaved_append)
    code, out = _add(ww, capsys, wsn)
    assert code == 0, out
    text = wsn.read_text(encoding="utf-8")
    assert "- theirs" in text
    assert _items(wsn)[-1]["action"] == NEW["action"]
    assert out["attempts"] == 2


def test_a_writer_that_keeps_changing_the_file_is_refused_by_name(ww, wsn, capsys, monkeypatch):
    real_now = ww._now

    def always_interleave():
        with wsn.open("a", encoding="utf-8") as f:
            f.write("- another lock-unaware line\n")
        return real_now()

    monkeypatch.setattr(ww, "_now", always_interleave)
    code, out = _add(ww, capsys, wsn)
    assert code == 1 and out["code"] == "concurrent_modification"
    assert NEW["action"] not in wsn.read_text(encoding="utf-8")


@pytest.mark.parametrize("mutate,code_,fragment", [
    (lambda t: t.replace("| Field | Value |", "| F | V |"), "no_header_table", "header table"),
    (lambda t: t.replace("```json next", "```json"), "next_block_invalid", "missing next block"),
    (lambda t: t.replace('"Second item', '"Second item\\x'), "next_block_invalid",
     "not strict JSON"),
    (lambda t: t.replace('"2026-11-20"', '"2026-12-31"'), "next_block_invalid",
     "is after today"),
])
def test_a_broken_block_is_refused_and_left_untouched(ww, wsn, capsys, mutate, code_, fragment):
    wsn.write_text(mutate(WS_TEXT), encoding="utf-8")
    before = wsn.read_bytes()
    code, out = _add(ww, capsys, wsn)
    assert code == 1 and out["code"] == code_
    assert fragment in out["message"]
    assert wsn.read_bytes() == before


@pytest.mark.parametrize("field,value", [("action", "too short"), ("done_when", "short"),
                                         ("action", "   " + "x" * 3 + "   ")])
def test_a_short_action_or_done_when_is_refused(ww, wsn, capsys, field, value):
    before = wsn.read_bytes()
    code, out = _add(ww, capsys, wsn, **{field: value})
    assert code == 1 and out["code"] == f"short_{field}"
    assert "15" in out["message"]
    assert wsn.read_bytes() == before


def test_add_next_targets_only_existing_workstream_files(ww, wsn, capsys, tmp_path):
    code, out = _add(ww, capsys, wsn.parent / "missing.md")
    assert code == 1 and out["code"] == "no_such_workstream"
    other = tmp_path / "elsewhere.md"
    other.write_text(WS_TEXT, encoding="utf-8")
    code, out = _add(ww, capsys, other)
    assert code == 1 and out["code"] == "not_a_workstream"
    assert other.read_text(encoding="utf-8") == WS_TEXT


def test_add_next_has_no_date_argument_and_requires_done_when(ww, wsn):
    with pytest.raises(SystemExit) as e:
        ww.main(["add-next", str(wsn), "--action", NEW["action"], "--done-when",
                 NEW["done_when"], "--date", "2026-11-21"])
    assert e.value.code == 2
    with pytest.raises(SystemExit) as e:
        ww.main(["add-next", str(wsn), "--action", NEW["action"]])
    assert e.value.code == 2


def test_every_workstream_state_name_the_writer_imports_still_exists(ww):
    # The writer reuses workstream_state's own parser (private names, by org f1's ruling) so
    # the two cannot disagree. A rename there must fail HERE, by name, not at runtime.
    st = _state()
    assert ww.STATE_NAMES == ("_visible_lines", "read_header", "_read_next", "NEXT_FENCE",
                              "MIN_ACTION", "load_exemptions", "ExemptFileError",
                              "EXEMPT_FILE", "next_due_date", "_splice", "_atomic_write")
    missing = [n for n in ww.STATE_NAMES if not hasattr(st, n)]
    assert not missing, f"workstream_state no longer defines {missing}; workstream_write.py " \
                        "imports them for add-next and write_state_block"


def test_add_next_cli_end_to_end_uses_the_real_date(wsn, tmp_path):
    env = {**os.environ, "JOBSEARCH_LOCK_DIR": str(tmp_path / "locks"),
           "PYTHONIOENCODING": "utf-8"}
    r = subprocess.run([sys.executable, str(TOOL), "add-next", str(wsn), "--action",
                        NEW["action"], "--done-when", NEW["done_when"]],
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    from datetime import date
    assert json.loads(r.stdout)["item"]["date"] == date.today().isoformat()


def test_only_the_done_when_message_asks_for_the_observable_result(ww, wsn, capsys):
    _, out = _add(ww, capsys, wsn, done_when="short")
    assert out["message"] == ("--done-when must be at least 15 characters stating the "
                              "observable result that means done")
    _, out = _add(ww, capsys, wsn, action="short")
    assert out["message"] == "--action must be at least 15 characters"


def test_an_insert_that_does_not_reparse_to_old_plus_new_is_refused(ww, wsn, capsys,
                                                                     monkeypatch):
    # The verification after the text insertion is the last line of defence: if the
    # re-parse ever disagrees with old items + the new one, nothing is written.
    real, calls = ww._ws._read_next, []

    def drops_the_new_item(lines, end, today):
        calls.append(1)
        items, reasons = real(lines, end, today)
        return (items[:-1] if len(calls) == 2 else items), reasons

    monkeypatch.setattr(ww._ws, "_read_next", drops_the_new_item)
    before = wsn.read_bytes()
    code, out = _add(ww, capsys, wsn)
    assert code == 1 and out["code"] == "insert_unverified"
    assert "nothing was written" in out["message"]
    assert wsn.read_bytes() == before


# ============================================================ add-section: stale next block
# Origin (Nick, 2026-11-23, codify #5 via org f1): a dated section written while the header's
# newest json-next item is older than it is the shape that failed S3's 07:59 suite. The guard
# blocks it for cat >>; add-section refuses it itself, since its heading never appears in a
# command for the guard to read.

def test_add_section_refuses_when_the_newest_next_item_is_older_than_today(ww, wsn, capsys):
    before = wsn.read_bytes()  # newest next item 2026-11-20, clock 2026-11-21
    code, out = _call(ww, capsys, "add-section", str(wsn), "--title", "S5: x", "--body", "b")
    assert code == 1 and out["code"] == "stale_next"
    assert out["message"] == (
        f"the newest next item in {wsn.resolve()} is dated 2026-11-20, older than today "
        f"(2026-11-21): run `tools/workstream_write.py add-next {wsn.resolve()} --action ... "
        "--done-when ...` first")
    assert wsn.read_bytes() == before


def test_add_section_passes_after_add_next(ww, wsn, capsys):
    assert _add(ww, capsys, wsn)[0] == 0
    code, out = _call(ww, capsys, "add-section", str(wsn), "--title", "S5: x", "--body", "b")
    assert code == 0, out
    assert _check(wsn)["reasons"] == []


def test_add_section_with_a_next_item_dated_today_passes(ww, wsn, capsys):
    wsn.write_text(WS_TEXT.replace('"2026-11-20"', '"2026-11-21"'), encoding="utf-8")
    assert _call(ww, capsys, "add-section", str(wsn), "--title", "t", "--body", "b")[0] == 0


@pytest.mark.parametrize("mutate", [
    lambda t: t.replace("```json next", "```json"),           # no next block (exempt files)
    lambda t: t.replace("| Field | Value |", "| F | V |"),    # no header table
    lambda t: t.replace('"Second item', '"Second item\\x'),   # broken JSON: not ours to judge
])
def test_add_section_does_not_judge_a_file_without_a_valid_next_block(ww, wsn, capsys, mutate):
    wsn.write_text(mutate(WS_TEXT), encoding="utf-8")
    assert _call(ww, capsys, "add-section", str(wsn), "--title", "t", "--body", "b")[0] == 0


def test_newest_next_date_reads_workstream_state(ww):
    assert ww.newest_next_date(WS_TEXT, FIXED.date()) == "2026-11-20"
    assert ww.newest_next_date(WS_TEXT.replace("```json next", "```json"), FIXED.date()) is None
    assert ww.newest_next_date("no table", FIXED.date()) is None


# ---------------------------------------------------------------- exempt workstreams
# 2026-11-25 20:14 (table-writers): a dated section written into a workstream listed in
# backlog-exempt.json, after its cutover, made workstream_state report a problem and broke
# every suite and the preflight for about 20 minutes. add_section is the only writer path that
# adds a dated heading (add_next inserts a JSON item), so it refuses there.

def _exempt(ws_dir, slugs, cutover="2026-11-08", raw=None):
    (ws_dir / "backlog-exempt.json").write_text(
        raw if raw is not None else json.dumps({"cutover": cutover, "exempt": slugs}),
        encoding="utf-8")


@pytest.fixture
def tw(tmp_path):
    d = tmp_path / "repo" / "data" / "workstreams"
    d.mkdir(parents=True)
    f = d / "table-writers.md"
    f.write_text("# Table writers\n\nfree text, no header table\n", encoding="utf-8")
    return f


def test_a_dated_section_in_an_exempt_workstream_after_the_cutover_is_refused(ww, tw, capsys):
    _exempt(tw.parent, ["table-writers"])
    before = tw.read_bytes()
    code, out = _call(ww, capsys, "add-section", str(tw), "--title", "S9: x", "--body", "- y")
    assert code == 1 and out["code"] == "exempt_workstream"
    assert "table-writers" in out["message"] and "backlog-exempt.json" in out["message"]
    assert tw.read_bytes() == before


def test_a_workstream_not_listed_as_exempt_still_writes(ww, tw, capsys):
    _exempt(tw.parent, ["table-writers"])
    other = tw.parent / "hooks.md"
    other.write_text("# Hooks\n", encoding="utf-8")
    code, out = _call(ww, capsys, "add-section", str(other), "--title", "S9: x", "--body", "- y")
    assert code == 0 and out["status"] == "ok"


def test_no_exempt_file_means_no_exemptions(ww, tw, capsys):
    code, _out = _call(ww, capsys, "add-section", str(tw), "--title", "S9: x", "--body", "- y")
    assert code == 0


@pytest.mark.parametrize("cutover,code_", [("2026-11-21", 0), ("2026-11-20", 1)])
def test_the_refusal_starts_the_day_after_the_cutover(ww, tw, capsys, cutover, code_):
    # FIXED is 2026-11-21: workstream_state flags a heading dated AFTER the cutover only.
    _exempt(tw.parent, ["table-writers"], cutover=cutover)
    code, _out = _call(ww, capsys, "add-section", str(tw), "--title", "S9: x", "--body", "- y")
    assert code == code_


def test_a_malformed_exempt_file_refuses_rather_than_guessing(ww, tw, capsys):
    _exempt(tw.parent, [], raw='{"cutover": "2026-11-08"}')
    before = tw.read_bytes()
    code, out = _call(ww, capsys, "add-section", str(tw), "--title", "S9: x", "--body", "- y")
    assert code == 1 and out["code"] == "exempt_file_invalid"
    assert tw.read_bytes() == before



# ============================================================ add-section: midnight grace (L45)
# Owner-approved 2026-11-29 (swarm 112926b S8): every section logging just after midnight
# was refused with stale_next because the next items were dated the previous day (3 fires
# in the 11-28 lessons). Until 00:30 a next item dated yesterday is accepted, and the suite
# check (workstream_state.check_workstream) applies the same grace through the same function,
# so a section the writer accepts never turns the suite red.

def _at(ww, monkeypatch, hh, mm, day=21):
    monkeypatch.setattr(ww, "_now", lambda: FIXED.replace(day=day, hour=hh, minute=mm))


def test_add_section_accepts_yesterdays_next_item_before_0030(ww, wsn, capsys, monkeypatch):
    # WS_TEXT's own 11-21 10:00 heading is stale by design; this file's last section is the
    # evening before, so the only section after midnight is the one written here.
    wsn.write_text(WS_TEXT.replace("## 2026-11-21 10:00", "## 2026-11-20 22:00"),
                   encoding="utf-8")
    assert _check(wsn)["reasons"] == [], "fixture must start valid"
    _at(ww, monkeypatch, 0, 10)            # next item 2026-11-20, clock 2026-11-21 00:10
    code, out = _call(ww, capsys, "add-section", str(wsn), "--title", "S5: x", "--body", "b")
    assert code == 0, out
    assert out["heading"].startswith("## 2026-11-21 00:10")
    assert _check(wsn)["reasons"] == [], "the suite check must agree with the writer"


def test_add_section_refuses_yesterdays_next_item_from_0030(ww, wsn, capsys, monkeypatch):
    _at(ww, monkeypatch, 0, 30)
    before = wsn.read_bytes()
    code, out = _call(ww, capsys, "add-section", str(wsn), "--title", "S5: x", "--body", "b")
    assert code == 1 and out["code"] == "stale_next", out
    assert wsn.read_bytes() == before


def test_grace_does_not_cover_a_next_item_two_days_old(ww, wsn, capsys, monkeypatch):
    _at(ww, monkeypatch, 0, 5, day=22)     # next item 2026-11-20, clock 2026-11-22 00:05
    code, out = _call(ww, capsys, "add-section", str(wsn), "--title", "S5: x", "--body", "b")
    assert code == 1 and out["code"] == "stale_next", out


# --- L3 unit 6 (swarm 120226): set-field, the writer for one header row. Header rows had no
# writer: the org applied the knowledge-base header's terminal-condition clause and due_total
# probe by hand on 2026-12-02. ---

HEADER_FILE = """# Workstream: example

| Field | Value |
|---|---|
| **Status** | ACTIVE |
| **Owner** | org |
| **Probe** | open items (`x.py`, field `n`; 3 on 2026-12-01) |

```json next
[]
```

<!-- STATE-BLOCK BEGIN -->
| **Status** | inside the state block |
<!-- STATE-BLOCK END -->

## 2026-11-20 10:00 by `date` | earlier
- old entry
"""


@pytest.fixture
def hf(tmp_path):
    d = tmp_path / "repo" / "data" / "workstreams"
    d.mkdir(parents=True)
    f = d / "example.md"
    f.write_text(HEADER_FILE, encoding="utf-8")
    return f


def test_set_field_changes_only_that_row(ww, hf, capsys):
    before = hf.read_text(encoding="utf-8").splitlines(keepends=True)
    code, out = _call(ww, capsys, "set-field", str(hf), "--field", "Probe",
                      "--value", "due records (`learning_ledger.py --summary`; 527 on 2026-12-02)")
    assert code == 0, out
    after = hf.read_text(encoding="utf-8").splitlines(keepends=True)
    diff = [i for i, (a, b) in enumerate(zip(before, after)) if a != b]
    assert len(before) == len(after) and len(diff) == 1
    assert after[diff[0]] == ("| **Probe** | due records (`learning_ledger.py --summary`; "
                              "527 on 2026-12-02) |\n")
    assert out["old"].startswith("open items") and out["field"] == "Probe"


def test_set_field_refuses_an_unknown_field(ww, hf, capsys):
    before = hf.read_bytes()
    code, out = _call(ww, capsys, "set-field", str(hf), "--field", "Colour", "--value", "x")
    assert code == 1 and out["code"] == "unknown_field"
    assert hf.read_bytes() == before


def test_set_field_never_touches_the_state_block(ww, hf, capsys):
    _call(ww, capsys, "set-field", str(hf), "--field", "Status", "--value", "PARKED")
    text = hf.read_text(encoding="utf-8")
    assert "| **Status** | PARKED |" in text
    assert "| **Status** | inside the state block |" in text


def test_set_field_escapes_a_pipe_and_refuses_a_newline(ww, hf, capsys):
    code, out = _call(ww, capsys, "set-field", str(hf), "--field", "Owner", "--value", "a | b")
    assert code == 0, out
    assert "| **Owner** | a \\| b |" in hf.read_text(encoding="utf-8")
    sys.path.insert(0, str(TOOLS))
    import workstream_state as wst
    sys.path.remove(str(TOOLS))
    assert wst.read_header(hf.read_text(encoding="utf-8"))["rows"]["Owner"] == "a | b"
    code, out = _call(ww, capsys, "set-field", str(hf), "--field", "Owner", "--value", "a\nb")
    assert code == 1


def test_set_field_refuses_a_duplicated_row(ww, hf, capsys):
    hf.write_text(HEADER_FILE.replace("| **Owner** | org |",
                                      "| **Owner** | org |\n| **Owner** | other |"),
                  encoding="utf-8")
    code, out = _call(ww, capsys, "set-field", str(hf), "--field", "Owner", "--value", "x")
    assert code == 1 and out["code"] == "duplicate_field"


def test_set_field_refuses_a_file_outside_data_workstreams(ww, tmp_path, capsys):
    f = tmp_path / "elsewhere.md"
    f.write_text(HEADER_FILE, encoding="utf-8")
    code, out = _call(ww, capsys, "set-field", str(f), "--field", "Owner", "--value", "x")
    assert code == 1


# --- Mutation survivors (batch B, 2026-12-02): set-field's refusals, each by its own code. ---

def test_set_field_refuses_a_file_with_no_header_table(ww, hf, capsys):
    hf.write_text("# Workstream: example\n\n## 2026-11-20 10:00 by `date` | e\n- x\n",
                  encoding="utf-8")
    before = hf.read_bytes()
    code, out = _call(ww, capsys, "set-field", str(hf), "--field", "Owner", "--value", "x")
    assert code == 1 and out["code"] == "no_header"
    assert hf.read_bytes() == before


@pytest.mark.parametrize("field,value,want", [
    ("  ", "x", "empty_field"),
    ("Owner", "   ", "empty_value"),
    ("Owner", "a\nb", "multiline_value"),
    ("Owner", "a\rb", "multiline_value"),
])
def test_set_field_names_each_bad_argument(ww, hf, capsys, field, value, want):
    before = hf.read_bytes()
    code, out = _call(ww, capsys, "set-field", str(hf), "--field", field, "--value", value)
    assert code == 1 and out["code"] == want
    assert hf.read_bytes() == before


def test_set_field_writes_nothing_when_the_edit_does_not_reparse(ww, hf, capsys, monkeypatch):
    """The post-edit check: if the edited table re-parses to anything but the old rows with
    only this value changed, refuse and leave the file alone."""
    real = ww._ws.read_header
    calls = []

    def flaky(text):
        h = real(text)
        calls.append(1)
        if len(calls) == 2:                      # the re-parse of the edited text
            h = dict(h, rows={**h["rows"], "Owner": "something else"})
        return h

    monkeypatch.setattr(ww._ws, "read_header", flaky)
    before = hf.read_bytes()
    code, out = _call(ww, capsys, "set-field", str(hf), "--field", "Owner", "--value", "x")
    assert code == 1 and out["code"] == "set_unverified"
    assert hf.read_bytes() == before


# ---------------------------------------------------------------- create / archive (2026-12-04)

CREATE_ARGS = ["--title", "Outreach", "--purpose", "First contacts.", "--category",
               "search: outreach", "--probe-json",
               '["python3", "tools/workstream_probe.py", "count-lines", "data/todos.md", "x"]',
               "--probe-desc", "open tagged rows", "--gated-on", "nothing", "--terminal",
               "every tagged row is closed or kept", "--value", "V1", "--size", "S",
               "--file", "data/todos.md", "--action", "Keep-or-drop pass on every tagged row",
               "--done-when", "every tagged row is closed, withdrawn or re-dated"]


@pytest.fixture
def reg(tmp_path):
    root = tmp_path / "repo"
    d = root / "data" / "workstreams"
    d.mkdir(parents=True)
    (root / "data" / "todos.md").write_text("x\n", encoding="utf-8")
    return d


def test_create_writes_a_file_the_registry_check_accepts(ww, reg, capsys):
    code, out = _call(ww, capsys, "create", str(reg / "outreach.md"), *CREATE_ARGS)
    assert code == 0, out
    text = (reg / "outreach.md").read_text(encoding="utf-8")
    assert "| **Category** | search: outreach |" in text
    assert "| **Opened** | 2026-11-21 |" in text
    assert '<!-- PROBE: {"argv": ["python3"' in text
    res = ww._ws.check_workstream("outreach", text, today=FIXED.date(), root=reg.parent.parent,
                                  question_state=lambda q: None, branch_state=lambda b: None)
    assert res["reasons"] == []
    assert res["next"][0]["date"] == "2026-11-21"


def test_create_never_overwrites(ww, reg, capsys):
    (reg / "outreach.md").write_text("keep me\n", encoding="utf-8")
    code, out = _call(ww, capsys, "create", str(reg / "outreach.md"), *CREATE_ARGS)
    assert code == 1 and out["code"] == "exists"
    assert (reg / "outreach.md").read_text(encoding="utf-8") == "keep me\n"


def test_create_refuses_what_the_registry_check_refuses(ww, reg, capsys):
    args = list(CREATE_ARGS)
    args[args.index("V1")] = "V4"          # V4 without an evidence pointer
    code, out = _call(ww, capsys, "create", str(reg / "outreach.md"), *args)
    assert code == 1 and out["code"] == "invalid_workstream"
    assert not (reg / "outreach.md").exists()


def test_create_refuses_a_slug_in_the_archive(ww, reg, capsys):
    (reg / "archive").mkdir()
    (reg / "archive" / "outreach.md").write_text("old\n", encoding="utf-8")
    code, out = _call(ww, capsys, "create", str(reg / "outreach.md"), *CREATE_ARGS)
    assert code == 1 and out["code"] == "archived"


def test_create_refuses_a_probe_that_is_not_an_argv_list(ww, reg, capsys):
    args = list(CREATE_ARGS)
    args[args.index("--probe-json") + 1] = "python3 tools/x.py"
    code, out = _call(ww, capsys, "create", str(reg / "outreach.md"), *args)
    assert code == 1 and out["code"] == "bad_probe"


def _closed(reg, slug, status):
    f = reg / f"{slug}.md"
    f.write_text(f"# W\n\n| Field | Value |\n|---|---|\n| **Status** | {status} |\n",
                 encoding="utf-8")
    return f


def test_archive_refuses_an_active_workstream(ww, reg, capsys):
    f = _closed(reg, "live", "ACTIVE")
    code, out = _call(ww, capsys, "archive", str(f), "--reason", "done")
    assert code == 1 and out["code"] == "not_closed"
    assert f.is_file()


def test_archive_moves_a_terminal_one_logs_it_and_shrinks_the_exempt_list(ww, reg, capsys):
    f = _closed(reg, "old", "TERMINAL (2026-11-21)")
    (reg / "backlog-exempt.json").write_text(
        json.dumps({"cutover": "2026-11-08", "exempt": ["old", "other"]}), encoding="utf-8")
    code, out = _call(ww, capsys, "archive", str(f), "--reason", "closed per ruling")
    assert code == 0, out
    assert not f.exists() and (reg / "archive" / "old.md").is_file()
    log = [json.loads(l) for l in (reg / "archive" / "_archived.jsonl").read_text().splitlines()]
    assert log == [{"slug": "old", "archived_at": "2026-11-21 18:47", "status": "TERMINAL",
                    "reason": "closed per ruling", "folded_into": None}]
    assert json.loads((reg / "backlog-exempt.json").read_text())["exempt"] == ["other"]
    assert out["exemption_dropped"] is True


def test_archive_folded_into_needs_another_live_workstream(ww, reg, capsys):
    f = _closed(reg, "mining", "ACTIVE")
    code, out = _call(ww, capsys, "archive", str(f), "--reason", "r", "--folded-into", "nope")
    assert code == 1 and out["code"] == "no_such_workstream" and f.is_file()
    _closed(reg, "learning", "ACTIVE")
    code, out = _call(ww, capsys, "archive", str(f), "--reason", "r", "--folded-into",
                      "learning")
    assert code == 0, out
    assert (reg / "archive" / "mining.md").is_file()


def test_archive_never_overwrites_an_archived_file(ww, reg, capsys):
    f = _closed(reg, "old", "PARKED")
    (reg / "archive").mkdir()
    (reg / "archive" / "old.md").write_text("first\n", encoding="utf-8")
    code, out = _call(ww, capsys, "archive", str(f), "--reason", "r")
    assert code == 1 and out["code"] == "exists"
    assert f.is_file() and (reg / "archive" / "old.md").read_text() == "first\n"


@pytest.mark.parametrize("flag,bad,code", [
    ("--title", "", "empty_value"),
    ("--title", "two\nlines", "multiline_value"),
    ("--probe-json", "[]", "bad_probe"),
    ("--probe-json", '["python3", ""]', "bad_probe"),
    ("--probe-json", '"python3"', "bad_probe"),
])
def test_create_refuses_bad_fields_and_writes_nothing(ww, reg, capsys, flag, bad, code):
    args = list(CREATE_ARGS)
    args[args.index(flag) + 1] = bad
    rc, out = _call(ww, capsys, "create", str(reg / "outreach.md"), *args)
    assert rc == 1 and out["code"] == code
    assert not (reg / "outreach.md").exists()


@pytest.mark.parametrize("name,code", [("Outreach.md", "bad_slug"), ("out_reach.md", "bad_slug"),
                                       ("outreach.txt", "not_markdown")])
def test_create_refuses_bad_file_names(ww, reg, capsys, name, code):
    rc, out = _call(ww, capsys, "create", str(reg / name), *CREATE_ARGS)
    assert rc == 1 and out["code"] == code
    assert list(reg.iterdir()) == []


def test_create_refuses_outside_a_registry(ww, tmp_path, capsys):
    other = tmp_path / "data" / "notes"
    other.mkdir(parents=True)
    rc, out = _call(ww, capsys, "create", str(other / "outreach.md"), *CREATE_ARGS)
    assert rc == 1 and out["code"] == "not_a_registry"
    rc, out = _call(ww, capsys, "create", str(tmp_path / "x" / "data" / "workstreams" / "o.md"),
                    *CREATE_ARGS)
    assert rc == 1 and out["code"] == "no_such_registry"


def test_create_refuses_no_files_and_reports_what_it_wrote(ww, reg):
    kw = dict(title="T", purpose="P", category="search: x", probe_json='["python3", "a"]',
              probe_desc="d", gated_on="g", terminal="t", value="V1", size="S",
              action="Keep-or-drop pass on every tagged row",
              done_when="every tagged row is closed or re-dated")
    with pytest.raises(ww.WriteError) as e:
        ww.create(reg / "outreach.md", files=[], **kw)
    assert e.value.code == "no_files"
    res = ww.create(reg / "outreach.md", files=["data/todos.md"], **kw)
    assert res["status"] == "ok" and res["slug"] == "outreach"
    assert res["bytes"] == len((reg / "outreach.md").read_bytes())


def test_archive_reports_no_exemption_dropped_when_none_applies(ww, reg, capsys):
    f = _closed(reg, "old", "TERMINAL")
    rc, out = _call(ww, capsys, "archive", str(f), "--reason", "r")
    assert rc == 0 and out["exemption_dropped"] is False          # no exempt file at all
    (reg / "backlog-exempt.json").write_text(
        json.dumps({"cutover": "2026-11-08", "exempt": ["other"]}), encoding="utf-8")
    g = _closed(reg, "old2", "PARKED")
    rc, out = _call(ww, capsys, "archive", str(g), "--reason", "r")
    assert rc == 0 and out["exemption_dropped"] is False          # listed file, slug absent
    assert json.loads((reg / "backlog-exempt.json").read_text())["exempt"] == ["other"]


# Codex review 2026-12-04 F1-F4 (output/analysis/120426-codex-verify-workstream-create-archive.md)

def test_archive_refuses_to_fold_into_a_closed_workstream(ww, reg, capsys):
    f = _closed(reg, "mining", "ACTIVE")
    _closed(reg, "done", "TERMINAL")
    _closed(reg, "parked", "PARKED (x)")
    for into in ("done", "parked"):
        rc, out = _call(ww, capsys, "archive", str(f), "--reason", "r", "--folded-into", into)
        assert rc == 1 and out["code"] == "fold_target_closed", out
    assert f.is_file() and not (reg / "archive").exists()


def test_archive_moves_nothing_when_the_log_cannot_be_written(ww, reg, capsys):
    f = _closed(reg, "old", "PARKED")
    (reg / "backlog-exempt.json").write_text(
        json.dumps({"cutover": "2026-11-08", "exempt": ["old"]}), encoding="utf-8")
    (reg / "archive" / "_archived.jsonl").mkdir(parents=True)
    rc, out = _call(ww, capsys, "archive", str(f), "--reason", "r")
    assert rc == 1 and out["code"] == "log_unwritable"
    assert f.is_file() and not (reg / "archive" / "old.md").exists()
    assert json.loads((reg / "backlog-exempt.json").read_text())["exempt"] == ["old"]


def test_archive_moves_nothing_when_the_exempt_list_is_malformed(ww, reg, capsys):
    f = _closed(reg, "old", "PARKED")
    (reg / "backlog-exempt.json").write_text("{not json", encoding="utf-8")
    rc, out = _call(ww, capsys, "archive", str(f), "--reason", "r")
    assert rc == 1 and out["code"] == "exempt_file_invalid"
    assert f.is_file() and not (reg / "archive" / "old.md").exists()


def test_archive_holds_the_registry_lock_around_the_exempt_rewrite(ww, reg, capsys, monkeypatch):
    f = _closed(reg, "old", "PARKED")
    ef = reg / "backlog-exempt.json"
    ef.write_text(json.dumps({"cutover": "2026-11-08", "exempt": ["old", "b"]}), encoding="utf-8")
    held, events = [], []
    real_lock, real_write = ww.file_lock, ww._write_exempt

    import contextlib

    @contextlib.contextmanager
    def lock(p, timeout):
        held.append(Path(p).name)
        with real_lock(p, timeout=timeout):
            yield
        held.remove(Path(p).name)

    def write(path, data):
        events.append(list(held))
        real_write(path, data)

    monkeypatch.setattr(ww, "file_lock", lock)
    monkeypatch.setattr(ww, "_write_exempt", write)
    rc, out = _call(ww, capsys, "archive", str(f), "--reason", "r")
    assert rc == 0, out
    assert events == [["backlog-exempt.json"]]
    assert json.loads(ef.read_text())["exempt"] == ["b"]
    assert [p.name for p in reg.iterdir() if p.name.endswith(".tmp")] == []


def test_archive_never_replaces_a_destination_created_after_the_checks(ww, reg, capsys,
                                                                      monkeypatch):
    f = _closed(reg, "old", "PARKED")
    real_link = os.link

    def racing_link(src, dst):
        Path(dst).write_text("written by another process\n", encoding="utf-8")
        real_link(src, dst)

    monkeypatch.setattr(ww.os, "link", racing_link)
    rc, out = _call(ww, capsys, "archive", str(f), "--reason", "r")
    assert rc == 1 and out["code"] == "exists"
    assert f.is_file()
    assert (reg / "archive" / "old.md").read_text() == "written by another process\n"


def test_archive_refuses_to_fold_into_a_file_with_no_registry_header(ww, reg, capsys):
    f = _closed(reg, "mining", "ACTIVE")
    (reg / "bad.md").write_text("just text, no header\n", encoding="utf-8")
    rc, out = _call(ww, capsys, "archive", str(f), "--reason", "r", "--folded-into", "bad")
    assert rc == 1 and out["code"] == "fold_target_invalid"
    assert f.is_file() and not (reg / "archive").exists()


@pytest.mark.parametrize("raw", [
    '{"cutover": "not-a-date", "exempt": ["old"]}',
    '{"cutover": "2026-11-08", "exempt": "old"}',
    '{"cutover": "2026-11-08", "exempt": ["old"], "extra": 1}',
    '{"cutover": "2026-11-08", "exempt": ["old", "old"]}',
])
def test_archive_refuses_an_exempt_list_the_registry_would_reject(ww, reg, capsys, raw):
    f = _closed(reg, "old", "PARKED")
    (reg / "backlog-exempt.json").write_text(raw, encoding="utf-8")
    rc, out = _call(ww, capsys, "archive", str(f), "--reason", "r")
    assert rc == 1 and out["code"] == "exempt_file_invalid"
    assert f.is_file() and not (reg / "archive" / "old.md").exists()
    assert (reg / "backlog-exempt.json").read_text(encoding="utf-8") == raw


# ============================================================================ done (P11)
# Origin (audit P11, owner 2026-12-20): a next item could not be closed at all, so finished
# work stayed on the list and a promise was closed in prose nobody checked. done appends a
# closing entry to the same block, only with a commit on main or a resolved ruling; no item is
# ever rewritten.

FIRST = {"date": "2026-11-09", "action": "An old grandfathered item with no done_when at all"}
SECOND = {"date": "2026-11-20", "action": "Second item, the newest before this test runs",
          "done_when": "a dated section says it is done"}


def _git(repo, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    r = subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com",
                        "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *args],
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.fixture
def closable(wsn):
    """The demo registry in a real repo: one commit on main, one only on a side branch, and a
    decision queue with Q7 resolved and Q8 asked but open."""
    repo = wsn.parents[2]
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "on main")
    on_main = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-q", "-b", "side")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "side only")
    side = _git(repo, "rev-parse", "HEAD")
    tree = _git(repo, "rev-parse", "HEAD^{tree}")
    _git(repo, "tag", "-a", "v1", "-m", "tag", on_main)
    tag = _git(repo, "rev-parse", "v1")
    _git(repo, "branch", "abcdef1", on_main)      # a branch whose name looks like a short sha
    sys.path.insert(0, str(TOOLS))
    try:
        dw = importlib.import_module("decision_write")
    finally:
        sys.path.remove(str(TOOLS))
    queue = dw.paths(repo)["questions"]
    queue.parent.mkdir(parents=True, exist_ok=True)
    queue.write_text("".join(json.dumps(e) + "\n" for e in (
        {"type": "asked", "id": "Q7"}, dw.sealed({"type": "resolved", "id": "Q7", "option": "a"}),
        {"type": "asked", "id": "Q8"}, dw.sealed({"type": "cited", "id": "Q8"}),
        {"type": "resolved", "id": "Q6"})), encoding="utf-8")   # Q6: not written by the tool
    return {"dw": dw, "file": wsn, "main": on_main, "side": side, "tree": tree, "tag": tag,
            "queue": queue}


def _done(ww, capsys, path, item, *proof):
    return _call(ww, capsys, "done", str(path), "--item", ww.item_id(item), *proof)


def _entries(path):
    text = path.read_text(encoding="utf-8")
    return json.loads(text.split("```json next\n", 1)[1].split("```", 1)[0])


@pytest.mark.parametrize("proof,code_", [
    ([], "no_proof"),
    (["--commit", "{main}", "--ruling", "Q7"], "two_proofs"),
    (["--commit", ""], "bad_commit"),
    (["--commit", "main"], "bad_commit"),
    (["--commit", "HEAD"], "bad_commit"),
    (["--commit", "abc123"], "bad_commit"),
    (["--commit", "{main}0"], "bad_commit"),
    (["--commit", "--all"], "usage"),
    (["--commit", "0123456789abcdef0123456789abcdef01234567"], "no_such_commit"),
    (["--commit", "{tree}"], "no_such_commit"),
    (["--commit", "abcdef1"], "no_such_commit"),
    (["--commit", "{tag}"], "no_such_commit"),
    (["--commit", "{side}"], "commit_not_on_main"),
    (["--ruling", ""], "bad_ruling"),
    (["--ruling", "7"], "bad_ruling"),
    (["--ruling", "Q0"], "bad_ruling"),
    (["--ruling", "Q7 b"], "bad_ruling"),
    (["--ruling", "Q7\n"], "bad_ruling"),
    (["--ruling", "Q8"], "ruling_not_resolved"),
    (["--ruling", "Q9"], "ruling_not_resolved"),
    (["--ruling", "Q6"], "ruling_not_resolved"),
])
def test_done_refuses_without_commit_or_ruling(ww, closable, capsys, proof, code_):
    f = closable["file"]
    before = f.read_bytes()
    proof = [p.format(**{k: closable[k] for k in ("main", "side", "tree", "tag")})
             for p in proof]
    if code_ == "usage":
        with pytest.raises(SystemExit) as e:
            ww.main(["done", str(f), "--item", ww.item_id(SECOND), *proof])
        assert e.value.code == 2
    else:
        code, out = _done(ww, capsys, f, SECOND, *proof)
        assert (code, out["code"]) == (1, code_), out
    assert f.read_bytes() == before


@pytest.mark.parametrize("length", [7, 12, 40])
def test_done_with_a_commit_on_main_appends_one_closing_entry(ww, closable, capsys, length):
    f = closable["file"]
    original = f.read_text(encoding="utf-8")
    code, out = _done(ww, capsys, f, SECOND, "--commit", closable["main"][:length].upper())
    assert code == 0, out
    entry = {"date": "2026-11-21", "closes": ww.item_id(SECOND),
             "by": f"commit {closable['main']}"}
    assert out["entry"] == entry and out["item"] == SECOND
    assert out["file"] == str(f.resolve())
    assert _entries(f) == [FIRST, SECOND, entry]
    # Add-only: taking the new entry out gives back the old file, byte for byte.
    inserted = ",\n" + "\n".join("  " + ln for ln in json.dumps(entry, indent=2).splitlines())
    assert f.read_text(encoding="utf-8").replace(inserted, "", 1) == original


def test_done_with_a_resolved_ruling(ww, closable, capsys):
    code, out = _done(ww, capsys, closable["file"], FIRST, "--ruling", "Q7")
    assert code == 0, out
    assert out["entry"]["by"] == "RULING Q7"


def _linked(closable, tmp_path):
    """The demo registry copied into a linked worktree of the same repo."""
    repo = closable["file"].parents[2]
    linked = tmp_path / "linked"
    _git(repo, "worktree", "add", "-q", "--detach", str(linked), "main")
    f = linked / "data" / "workstreams" / "demo.md"
    f.parent.mkdir(parents=True)
    f.write_text(closable["file"].read_text(encoding="utf-8"), encoding="utf-8")
    return linked, f


@pytest.mark.parametrize("own_queue,ruling,code_", [
    (None, "Q7", None),                    # resolved in main's queue, no queue here
    ("Q8", "Q7", None),                    # a queue here without Q7 changes nothing
    ("Q8", "Q8", "ruling_not_resolved"),   # resolved only in the worktree's own copy
])
def test_done_reads_the_main_checkouts_queue_from_a_linked_worktree(
        ww, closable, capsys, tmp_path, own_queue, ruling, code_):
    linked, f = _linked(closable, tmp_path)
    if own_queue:
        q = linked / closable["queue"].relative_to(closable["file"].parents[2])
        q.parent.mkdir(parents=True, exist_ok=True)
        q.write_text(json.dumps(closable["dw"].sealed({"type": "resolved", "id": own_queue}))
                     + "\n", encoding="utf-8")
    code, out = _done(ww, capsys, f, SECOND, "--ruling", ruling)
    assert (code, out.get("code")) == ((1, code_) if code_ else (0, None)), out


def test_done_refuses_a_ruling_when_there_is_no_main_checkout(ww, wsn, capsys):
    code, out = _done(ww, capsys, wsn, SECOND, "--ruling", "Q7")
    assert (code, out["code"]) == (1, "no_main_checkout")


def test_done_asks_the_files_own_repo_whatever_git_dir_says(ww, closable, capsys, tmp_path,
                                                           monkeypatch):
    # A hook can export GIT_DIR, which makes `git -C root` ignore root.
    other = tmp_path / "other"
    other.mkdir()
    _git(other, "init", "-q", "-b", "main")
    _git(other, "commit", "-q", "--allow-empty", "-m", "main of another repo")
    foreign = _git(other, "rev-parse", "HEAD")
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    code, out = _done(ww, capsys, closable["file"], SECOND, "--commit", foreign)
    assert (code, out.get("code")) == (1, "no_such_commit"), out
    code, out = _done(ww, capsys, closable["file"], SECOND, "--commit", closable["main"])
    assert code == 0, out


def test_done_needs_no_queue_for_a_commit(ww, closable, capsys):
    closable["queue"].unlink()
    code, out = _done(ww, capsys, closable["file"], FIRST, "--commit", closable["main"])
    assert code == 0, out
    code, out = _done(ww, capsys, closable["file"], SECOND, "--ruling", "Q7")
    assert (code, out["code"]) == (1, "ruling_not_resolved")


def test_done_reports_a_corrupt_queue_by_its_own_code(ww, closable, capsys):
    closable["queue"].write_text("not json\n", encoding="utf-8")
    code, out = _done(ww, capsys, closable["file"], FIRST, "--ruling", "Q7")
    assert (code, out["code"]) == (1, "corrupt_queue")
    assert out["message"].endswith("; run `check`"), out   # decision_write's own text, alone


def test_done_refuses_an_unknown_item_and_one_already_closed(ww, closable, capsys):
    f = closable["file"]
    code, out = _call(ww, capsys, "done", str(f), "--item", "0" * 12, "--ruling", "Q7")
    assert (code, out["code"]) == (1, "no_such_item")
    assert _done(ww, capsys, f, SECOND, "--ruling", "Q7")[0] == 0
    before = f.read_bytes()
    code, out = _done(ww, capsys, f, SECOND, "--ruling", "Q7")
    assert (code, out["code"]) == (1, "already_closed")
    assert f.read_bytes() == before


def test_done_refuses_a_block_that_is_already_invalid(ww, closable, capsys):
    f = closable["file"]
    f.write_text(f.read_text(encoding="utf-8").replace('"2026-11-09"', '"11-09"'),
                 encoding="utf-8")
    code, out = _done(ww, capsys, f, SECOND, "--ruling", "Q7")
    assert (code, out["code"]) == (1, "next_block_invalid")


def test_done_list_prints_the_open_items_with_their_ids_and_writes_nothing(ww, closable, capsys):
    f = closable["file"]
    _done(ww, capsys, f, FIRST, "--ruling", "Q7")
    before = f.read_bytes()
    code, out = _call(ww, capsys, "done", str(f), "--list")
    assert code == 0
    assert out["open"] == [{"id": ww.item_id(SECOND), **SECOND}]
    assert f.read_bytes() == before


def test_done_needs_an_item_or_list_and_not_both(ww, closable, capsys):
    for extra in ([], ["--list", "--item", "0" * 12]):
        with pytest.raises(SystemExit) as e:
            ww.main(["done", str(closable["file"]), *extra])
        assert e.value.code == 2


def test_done_targets_only_workstream_files(ww, tmp_path, capsys):
    other = tmp_path / "x.md"
    other.write_text(WS_TEXT, encoding="utf-8")
    for extra in (["--list"], ["--item", "0" * 12, "--ruling", "Q7"]):
        code, out = _call(ww, capsys, "done", str(other), *extra)
        assert (code, out["code"]) == (1, "not_a_workstream")


def test_done_reports_a_held_lock(ww, closable, capsys, monkeypatch):
    monkeypatch.setattr(ww, "LOCK_TIMEOUT_S", 0.2)
    with ww.file_lock(closable["file"].resolve(), timeout=5):
        import threading
        got = []
        t = threading.Thread(target=lambda: got.append(
            ww.main(["done", str(closable["file"]), "--item", ww.item_id(FIRST),
                     "--ruling", "Q7"])))
        t.start()
        t.join()
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert got == [1] and out["code"] == "lock_timeout"


def test_done_reports_a_file_that_keeps_changing(ww, closable, capsys, monkeypatch):
    def always(*a, **k):
        raise ww.ConcurrentModification("kept changing")
    monkeypatch.setattr(ww, "atomic_update", always)
    code, out = _done(ww, capsys, closable["file"], FIRST, "--ruling", "Q7")
    assert (code, out["code"]) == (1, "concurrent_modification")


def test_the_item_id_is_the_content_not_the_key_order_or_position(ww):
    a = {"date": "2026-11-20", "action": "x", "done_when": "\ud800 é"}
    assert ww.item_id(a) == ww.item_id(dict(reversed(a.items())))
    assert len(ww.item_id(a)) == 12
    assert len({ww.item_id({**a, k: "z"}) for k in a} | {ww.item_id(a)}) == 4


def test_an_item_added_again_after_its_close_is_open(ww):
    close = {"date": "2026-11-21", "closes": ww.item_id(SECOND), "by": "RULING Q7"}
    assert ww.open_items([FIRST, SECOND, close, SECOND]) == [FIRST, SECOND]
    assert ww.open_items([FIRST, SECOND, close, SECOND, close]) == [FIRST]


def test_an_entry_that_is_not_an_object_is_never_an_open_item(ww):
    # _read_next refuses such a block; walk_next must not offer the entry as an item to close.
    assert ww.walk_next(["text", 7, None, [FIRST], FIRST]) == ([FIRST], {})


def test_stale_next_reads_the_newest_item_never_a_closing_entry(ww, closable, capsys):
    # Closing today does not stand in for a next item dated today, and closing the newest item
    # does not take its date away.
    f = closable["file"]
    assert _done(ww, capsys, f, SECOND, "--ruling", "Q7")[0] == 0
    assert ww.newest_next_date(f.read_text(encoding="utf-8"), FIXED.date()) == "2026-11-20"
    code, out = _call(ww, capsys, "add-section", str(f), "--title", "t", "--body", "b")
    assert (code, out["code"]) == (1, "stale_next")
    _add(ww, capsys, f)
    item = {"date": "2026-11-21", **NEW}
    assert _done(ww, capsys, f, item, "--commit", closable["main"])[0] == 0
    code, out = _call(ww, capsys, "add-section", str(f), "--title", "t", "--body", "b")
    assert code == 0, out
    assert _check(f)["reasons"] == []


def test_add_next_prints_the_id_done_takes(ww, wsn, capsys):
    _, out = _add(ww, capsys, wsn)
    assert out["id"] == ww.item_id(out["item"])


# --- LESSON-FIX items: closed by a passing test, never by a commit alone --------------------

FIX_ACTION = "LESSON-FIX 2: tools/gate.py [rules: feedback_a.md, feedback_b.md] Copied figures are listed"
FIX_TEST = "tests/scripts/test_gate.py::test_it"
# The fix makes blocks(2) true; NEW exists only from the fix on.
HONEST = "import sys\nsys.path.insert(0, 'tools')\n\ndef test_it():\n    import gate\n    assert gate.blocks(2)\n"
NAMES_IT = 'def test_it():\n    """replays the lesson against tools/gate.py"""\n    assert True\n'


def _fix_item(ww, capsys, closable, action=FIX_ACTION, done_when=f"{FIX_TEST} passes on main"):
    code, out = _call(ww, capsys, "add-next", str(closable["file"]), "--action", action,
                      "--done-when", done_when)
    assert code == 0, out
    return out["item"]


def _gate_repo(repo, test_text, merge=False):
    """Commit a broken tools/gate.py on main, then its fix with the test. The fix's sha; with
    `merge`, the sha of the merge commit that brings it to main."""
    gate, t = repo / "tools" / "gate.py", repo / "tests" / "scripts" / "test_gate.py"
    _git(repo, "checkout", "-q", "main")
    gate.parent.mkdir(exist_ok=True)
    gate.write_text("def blocks(x):\n    return False\n", encoding="utf-8")
    _git(repo, "add", "tools")
    _git(repo, "commit", "-q", "-m", "broken")
    if merge:
        _git(repo, "checkout", "-q", "-b", "fix")
        _git(repo, "commit", "-q", "--allow-empty", "-m", "first commit of the branch")
    gate.write_text("NEW = 1\n\n\ndef blocks(x):\n    return x > 1\n", encoding="utf-8")
    if test_text is not None:
        t.parent.mkdir(parents=True, exist_ok=True)
        t.write_text(test_text, encoding="utf-8")
        _git(repo, "add", "tests")
    _git(repo, "commit", "-q", "-am", "fix")
    if merge:
        _git(repo, "commit", "-q", "--allow-empty", "-m", "last commit of the branch")
        _git(repo, "checkout", "-q", "main")
        _git(repo, "merge", "-q", "--no-ff", "-m", "merge", "fix")
    return _git(repo, "rev-parse", "HEAD")


@pytest.mark.parametrize("test_text,why", [
    (None, "does not exist"),
    ("def test_other():\n    assert True\n", "not defined"),
    (HONEST.replace("blocks(2)", "blocks(0)"), "does not pass"),
    ("def test_it():\n    assert True\n", "never reaches the gate"),
    (NAMES_IT, "also passes without the fix"),
    ("def test_it():\n    assert 'tools/gate.py'\n", "also passes without the fix"),
    ("import pathlib\n\ndef test_it():\n    assert pathlib.Path('tools/gate.py').is_file()\n",
     "also passes without the fix"),
    ("import sys\nsys.path.insert(0, 'tools')\nfrom gate import NEW\n\n" + NAMES_IT,
     "did not run at the first parent"),
    ("import pytest\n\n@pytest.fixture\ndef new():\n    import sys\n    sys.path.insert(0, 'tools')\n"
     "    from gate import NEW\n\n" + NAMES_IT.replace("test_it()", "test_it(new)"),
     "did not run at the first parent"),
    ("import sys\nsys.path.insert(0, 'tools')\nimport gate\nimport pytest\n\n"
     "@pytest.mark.skipif(not hasattr(gate, 'NEW'), reason='before the fix')\n" + NAMES_IT,
     "also passes without the fix"),
    (HONEST, None),
])
def test_lesson_fix_item_needs_passing_test(ww, closable, capsys, test_text, why):
    f = closable["file"]
    repo = f.parents[2]
    sha = _gate_repo(repo, test_text)
    item = _fix_item(ww, capsys, closable)
    before = f.read_bytes()
    code, out = _done(ww, capsys, f, item, "--commit", sha)
    if why is None:
        assert code == 0, out
        assert _entries(f)[-1]["closes"] == ww.item_id(item)
    else:
        assert (code, out["code"]) == (1, "lesson_fix_not_proven"), out
        assert why in out["message"]
        assert "Only if the owner dropped this fix, close the item with that ruling" in out["message"]
        assert f.read_bytes() == before
    assert len(_git(repo, "worktree", "list").splitlines()) == 1


@pytest.mark.parametrize("merge", [False, True])
def test_the_commit_given_must_hold_the_fix(ww, closable, capsys, merge):
    """The commit before the fix has no such test; a merge commit covers its whole branch."""
    f = closable["file"]
    sha = _gate_repo(f.parents[2], HONEST, merge=merge)
    item = _fix_item(ww, capsys, closable)
    early = _git(f.parents[2], "rev-parse", f"{sha}^1")
    code, out = _done(ww, capsys, f, item, "--commit", early)
    assert (code, out["code"]) == (1, "lesson_fix_not_proven"), out
    assert f"at {early[:12]}: pytest does not collect it" in out["message"]
    code, out = _done(ww, capsys, f, item, "--commit", sha)
    assert code == 0, out


def test_a_commit_without_a_parent_refuses_and_leaves_no_worktree(ww, closable, capsys):
    repo = closable["file"].parents[2]
    _gate_repo(repo, HONEST)
    _git(repo, "checkout", "-q", "--orphan", "alone")
    _git(repo, "commit", "-q", "-m", "root")
    _git(repo, "branch", "-f", "main", "alone")
    item = _fix_item(ww, capsys, closable)
    code, out = _done(ww, capsys, closable["file"], item, "--commit", _git(repo, "rev-parse", "main"))
    assert (code, out["code"]) == (1, "lesson_fix_not_proven"), out
    assert "did not answer" in out["message"] and "git checkout" in out["message"]
    assert len(_git(repo, "worktree", "list").splitlines()) == 1


@pytest.mark.parametrize("rc,why", [(-1, "could not run at the first parent"), (1, None)])
def test_a_timeout_at_the_parent_is_not_a_failure(ww, closable, rc, why):
    import types
    repo = closable["file"].parents[2]
    sha = _gate_repo(repo, HONEST)
    schema = types.SimpleNamespace(_check_exit1_evidence=lambda *a: [], _pytest_verdict=lambda *a: None,
                                   _pytest=lambda *a: (rc, "timed out\nFAILED x"))
    problems = ww.lesson_fix_problems(schema, repo, "tools/gate.py", FIX_TEST, sha)
    assert problems == [] if why is None else (why in problems[0] and "timed out" in problems[0])


def test_a_dropped_lesson_fix_closes_by_ruling_without_a_test(ww, closable, capsys):
    item = _fix_item(ww, capsys, closable)
    code, out = _done(ww, capsys, closable["file"], item, "--ruling", "Q7")
    assert code == 0, out


def test_the_evidence_is_read_in_the_main_checkout(ww, closable, capsys, tmp_path):
    """The test exists in main's working tree and not in the linked worktree."""
    item = _fix_item(ww, capsys, closable)
    linked, f = _linked(closable, tmp_path)
    sha = _gate_repo(closable["file"].parents[2], HONEST)
    assert not (linked / "tests").exists()
    code, out = _done(ww, capsys, f, item, "--commit", sha)
    assert code == 0, out


@pytest.mark.parametrize("code_text", ["import sys; sys.exit(3)", "print('[]'); raise SystemExit(1)",
                                       "print('not json')", "print('null')"])
def test_an_evidence_check_that_cannot_answer_refuses(ww, closable, capsys, monkeypatch, code_text):
    item = _fix_item(ww, capsys, closable)
    monkeypatch.setattr(ww, "EVIDENCE_CODE", code_text)
    code, out = _done(ww, capsys, closable["file"], item, "--commit", closable["main"])
    assert (code, out["code"]) == (1, "lesson_fix_not_proven"), out


def test_closing_another_item_runs_no_evidence_check(ww, closable, capsys, monkeypatch):
    _fix_item(ww, capsys, closable)
    monkeypatch.setattr(ww, "_check_lesson_fix", lambda *a: pytest.fail("ran"))
    assert _done(ww, capsys, closable["file"], SECOND, "--commit", closable["main"])[0] == 0


@pytest.mark.parametrize("action,done_when", [
    ("LESSON-FIX 2: tools/gate.py no rules are named here", FIX_TEST),
    ("LESSON-FIX 2: tools/gate.py [rules: ] nothing between them", FIX_TEST),
    ("LESSON-FIX 2 tools/gate.py [rules: feedback_a.md] no colon", FIX_TEST),
    ("LESSON-FIX 0: tools/gate.py [rules: feedback_a.md] zero", FIX_TEST),
    ("lesson-fix 2: tools/gate.py [rules: feedback_a.md] lower case", FIX_TEST),
    (" LESSON-FIX 2: tools/gate.py [rules: feedback_a.md] a leading space", FIX_TEST),
    ("LESSON-FIX 2: tools/gate.py [rules: feedback_a.md] ", FIX_TEST),
    ("LESSON-FIX: tools/gate.py [rules: feedback_a.md] no number", FIX_TEST),
    ("LESSON-FIX 2: CLAUDE.md [rules: feedback_a.md] not code", FIX_TEST),
    ("LESSON-FIX 2: tools/hooks/pre-push [rules: feedback_a.md] not Python", FIX_TEST),
    ("LESSON-FIX 2: tools/../x.py [rules: feedback_a.md] outside tools", FIX_TEST),
    ("LESSON-FIX 2: tests/scripts/test_gate.py [rules: feedback_a.md] a test file", FIX_TEST),
    (FIX_ACTION, "tests/scripts/test_gate.py::helper passes"),
    (FIX_ACTION, "the figure is listed and nobody named a test"),
    (FIX_ACTION, f"{FIX_TEST} and tests/scripts/test_b.py::test_two both pass"),
])
def test_add_next_refuses_a_malformed_lesson_fix(ww, closable, capsys, action, done_when):
    before = closable["file"].read_bytes()
    code, out = _call(ww, capsys, "add-next", str(closable["file"]), "--action", action,
                      "--done-when", done_when)
    assert (code, out["code"]) == (1, "bad_lesson_fix"), out
    assert closable["file"].read_bytes() == before


@pytest.mark.parametrize("action", ["Lesson-fix the scan so that it reads both files",
                                    "LESSON-FIXTURES are listed in one place", "LESSON-FIX items need a doc"])
def test_an_ordinary_item_may_start_with_the_words(ww, closable, capsys, action):
    item = _fix_item(ww, capsys, closable, action=action, done_when="a commit on main")
    assert _done(ww, capsys, closable["file"], item, "--commit", closable["main"])[0] == 0


@pytest.mark.parametrize("reopens", [None, "0123456789ab"])
def test_the_lesson_fix_action_reads_back(ww, reopens):
    action = ww.lesson_fix_action(12, "tools/gate.py", ["feedback_a.md", "feedback_b.md"], "text",
                                  reopens=reopens)
    assert ww.parse_lesson_fix({"action": action, "done_when": f"{FIX_TEST} passes"}) == {
        "number": 12, "file": "tools/gate.py", "rules": ["feedback_a.md", "feedback_b.md"],
        "reopens": reopens, "test": FIX_TEST}
    assert ww.parse_lesson_fix(SECOND) is None


def test_closed_lesson_fixes_lists_commit_closes_no_later_item_reopens(ww):
    def item(n, reopens=None):
        return {"date": "2026-11-20", "action": ww.lesson_fix_action(
            n, "tools/gate.py", ["feedback_a.md"], "text", reopens), "done_when": FIX_TEST}

    def close(i, by):
        return {"date": "2026-11-21", "closes": ww.item_id(i), "by": by}
    commit = "commit " + "a" * 40
    one, two, three, still_open = (item(n) for n in (1, 2, 3, 4))
    by_hand = {"date": "2026-11-20", "action": "LESSON-FIX 9 typed by hand", "done_when": "x"}
    # by_hand directly after a valid item: it must not take over that item's data
    items = [SECOND, one, by_hand, two, three, still_open, close(SECOND, commit), close(by_hand, commit),
             close(one, commit), close(two, "RULING Q7"), close(three, commit)]
    assert [(c["number"], c["id"], c["closed"]) for c in ww.closed_lesson_fixes(items)] == [
        (1, ww.item_id(one), "2026-11-21"), (3, ww.item_id(three), "2026-11-21")]
    items.append(item(1, reopens=ww.item_id(one)))
    assert [c["number"] for c in ww.closed_lesson_fixes(items)] == [3]


# ---------------------------------------------------------------- archive --before (2026-12-26)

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


def test_archive_before_moves_old_entries_unchanged_and_keeps_rulings(ww, reg, log, capsys):
    code, out = _call(ww, capsys, "archive", str(log), "--before", "2026-11-15")
    assert code == 0 and (out["moved"], out["stayed"]) == (3, 4), out
    assert _archived(reg, "2026-11-15") == OLD1 + UNDATED + OLD2
    live = log.read_text(encoding="utf-8")
    assert live.startswith(HEAD + "> 3 entries dated before 2026-11-15 moved unchanged")
    assert live.endswith("\n\n" + QLINE + OWNER_RULING + NEW1)
    assert live.count("\n> ") == 1


def test_archive_before_works_again_with_a_later_date(ww, reg, log, capsys):
    _call(ww, capsys, "archive", str(log), "--before", "2026-11-05")
    first = (reg / "archive" / "log-before-2026-11-05.md").read_bytes()
    assert _archived(reg, "2026-11-05") == OLD1 + UNDATED
    code, out = _call(ww, capsys, "archive", str(log), "--before", "2026-11-16")
    assert code == 0 and out["moved"] == 2, out
    assert _archived(reg, "2026-11-16") == OLD2 + NEW1
    assert (reg / "archive" / "log-before-2026-11-05.md").read_bytes() == first
    live = log.read_text(encoding="utf-8")
    assert live.count("\n> ") == 2 and live.endswith("\n\n" + QLINE + OWNER_RULING)


def test_archive_before_with_nothing_old_enough_changes_nothing_and_says_so(ww, reg, log, capsys):
    before = log.read_bytes()
    code, out = _call(ww, capsys, "archive", str(log), "--before", "2026-11-01")
    assert code == 0 and out["moved"] == 0 and "nothing was changed" in out["message"]
    assert log.read_bytes() == before and not (reg / "archive").exists()


def test_archive_before_never_replaces_an_archive_file(ww, reg, log, capsys):
    before = log.read_bytes()
    (reg / "archive").mkdir()
    dest = reg / "archive" / "log-before-2026-11-15.md"
    dest.write_text("first\n", encoding="utf-8")
    code, out = _call(ww, capsys, "archive", str(log), "--before", "2026-11-15")
    assert code == 1 and out["code"] == "exists"
    assert dest.read_text() == "first\n" and log.read_bytes() == before
    assert [p.name for p in (reg / "archive").iterdir()] == [dest.name]


def test_archive_before_writes_the_archive_first_and_a_stopped_run_can_be_repeated(
        ww, reg, log, capsys, monkeypatch):
    import inbox_lock
    before = log.read_bytes()

    def stop(path, text):
        raise KeyboardInterrupt

    with monkeypatch.context() as m:
        m.setattr(inbox_lock, "_write_atomic", stop)
        with pytest.raises(KeyboardInterrupt):
            ww.archive_before(log, "2026-11-15")
    assert log.read_bytes() == before
    assert _archived(reg, "2026-11-15") == OLD1 + UNDATED + OLD2
    code, out = _call(ww, capsys, "archive", str(log), "--before", "2026-11-15")
    assert code == 0 and out["moved"] == 3


def test_archive_before_keeps_the_entry_that_holds_the_state_block(ww, reg, log, capsys):
    held = OLD2.replace("- two\n", f"{ww._ws.BEGIN}\nstate\n{ww._ws.END}\n")
    log.write_text(HEAD + OLD1 + held + NEW1, encoding="utf-8")
    code, out = _call(ww, capsys, "archive", str(log), "--before", "2026-11-15")
    assert code == 0 and _archived(reg, "2026-11-15") == OLD1
    assert log.read_text(encoding="utf-8").endswith("\n\n" + held + NEW1)


def test_archive_before_refuses_a_split_that_changes_what_the_registry_reads(ww, reg, log, capsys):
    log.write_text("# Log\n\n" + OLD1 + HEAD.removeprefix("# Log\n\n") + NEW1,
                   encoding="utf-8")
    before = log.read_bytes()
    code, out = _call(ww, capsys, "archive", str(log), "--before", "2026-11-15")
    assert code == 1 and out["code"] == "archive_unverified"
    assert log.read_bytes() == before and not (reg / "archive").exists()


def test_archive_before_replays_the_split_before_writing(ww, reg, log, capsys, monkeypatch):
    real = ww._split_entries

    def loses_the_last_entry(text, cut, ruling_lines):
        parts = real(text, cut, ruling_lines)
        return parts[:-1] + [(parts[-1][0], "")]

    monkeypatch.setattr(ww, "_split_entries", loses_the_last_entry)
    before = log.read_bytes()
    code, out = _call(ww, capsys, "archive", str(log), "--before", "2026-11-15")
    assert code == 1 and out["code"] == "archive_unverified"
    assert log.read_bytes() == before and not (reg / "archive").exists()


def test_archive_before_refuses_carriage_returns(ww, log, capsys):
    log.write_bytes(log.read_bytes().replace(b"- two\n", b"- two\r\n"))
    before = log.read_bytes()
    code, out = _call(ww, capsys, "archive", str(log), "--before", "2026-11-15")
    assert code == 1 and out["code"] == "carriage_return" and log.read_bytes() == before


@pytest.mark.parametrize("date", ["2026-11-22", "2026-13-01", "2026-1-01", "yesterday", ""])
def test_archive_before_refuses_a_bad_or_future_date(ww, log, capsys, date):
    before = log.read_bytes()
    code, out = _call(ww, capsys, "archive", str(log), "--before", date)
    assert code == 1 and out["code"] == "bad_date" and log.read_bytes() == before


@pytest.mark.parametrize("extra", [[], ["--reason", "r", "--before", "2026-11-15"],
                                   ["--folded-into", "x", "--before", "2026-11-15"]])
def test_archive_takes_either_a_reason_or_a_date(ww, log, extra):
    with pytest.raises(SystemExit) as e:
        ww.main(["archive", str(log), *extra])
    assert e.value.code == 2
