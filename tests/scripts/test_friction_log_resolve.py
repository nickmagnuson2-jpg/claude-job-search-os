"""Tests for `friction_log.py resolve` — mark a ledger row resolved without
inflating its occurrence count or hand-editing the file.

Resolution lives in the Fix cell ("RESOLVED <date>: <note>"); the count and the
historical promotion signal are left untouched. `list --unresolved` filters rows
whose Fix cell is not yet a RESOLVED marker. This closes the doc-vs-tool staleness
trap: before `resolve` existed, a fixed friction could only be marked done by
hand-editing (forbidden by the ledger header) or re-appending (inflates the count).
"""
import json
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "tools" / "friction_log.py"
sys.path.insert(0, str(SCRIPT.parent))
import friction_log as fl  # noqa: E402
import learning_state as ls  # noqa: E402

LEDGER_SEED = """# Friction Log

## Entries

| Date | Surface | Nature | Fix | Occurrences | Promotion |
|---|---|---|---|---|---|
| 2026-06-02 | pipeline_staleness.py | command not found: python interpreter missing | [auto-logged; update once resolved] | 5 | script-patch (mandatory) |
| 2026-06-02 | check_voice_pure.py | source footer over 100 chars blocks the write | restructured footer | 1 | — |
"""


def _run(ledger: Path, *args):
    r = subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True, text=True,
        env={"FRICTION_LEDGER": str(ledger), "PYTHONIOENCODING": "utf-8", "PATH": "/usr/bin:/bin"},
    )
    last = (r.stdout or "").strip().splitlines()
    payload = json.loads(last[-1]) if last else {}
    return r.returncode, payload


@pytest.fixture
def ledger(tmp_path):
    p = tmp_path / "friction-log.md"
    p.write_text(LEDGER_SEED, encoding="utf-8")
    return p


def test_resolve_updates_fix_without_incrementing_count(ledger):
    code, payload = _run(ledger, "resolve", "pipeline_staleness.py",
                          "command not found python interpreter",
                          "--note", "doc sweep to python3 + hook built, d2c659e0")
    assert code == 0
    assert payload["status"] == "ok"
    assert payload["action"] == "resolved"
    text = ledger.read_text(encoding="utf-8")
    # Count is preserved (still 5), Fix now carries a RESOLVED marker.
    assert "| 5 |" in text
    assert "RESOLVED" in text
    assert "doc sweep to python3 + hook built" in text


def test_resolve_no_match_errors(ledger):
    code, payload = _run(ledger, "resolve", "nonexistent.py", "totally unrelated nature words",
                         "--note", "x")
    assert code != 0
    assert payload["status"] == "error"


def test_resolve_ambiguous_does_not_write(ledger):
    # Two distinct natures both share weak keywords; a vague query must refuse
    # rather than resolve the wrong row.
    before = ledger.read_text(encoding="utf-8")
    code, payload = _run(ledger, "resolve", "pipeline_staleness.py", "python", "--note", "x")
    # Either a clean single match or an explicit ambiguous refusal — but if it
    # refuses, the file must be unchanged.
    if payload.get("action") == "ambiguous":
        assert ledger.read_text(encoding="utf-8") == before
        assert len(payload["rows"]) >= 2


def test_list_unresolved_excludes_resolved_rows(ledger):
    _run(ledger, "resolve", "pipeline_staleness.py",
         "command not found python interpreter", "--note", "fixed in d2c659e0")
    code, payload = _run(ledger, "list", "--unresolved")
    assert code == 0
    natures = [r["nature"] for r in payload["rows"]]
    # The resolved python row is gone; the unresolved voice-pure row remains.
    assert not any("command not found" in n for n in natures)
    assert any("footer" in n for n in natures)


def test_resolve_accepts_a_verbatim_excerpt_of_a_long_nature(tmp_path):
    """A short exact quote from a long row scored under the Jaccard threshold, so the
    most precise query available returned 'no row matches' (2026-10-22)."""
    long_nature = ("False positive on a compound Bash call: the hook saw a flag in a second "
                   "command segment and blocked the whole call; " + " ".join(
                       f"padding{i}word" for i in range(40)))
    p = tmp_path / "friction-log.md"
    # The surface is a real tool and the note a real commit that changed it: the closure
    # contract (RULING Q122) refuses a resolve whose sha does not change the surface file.
    p.write_text(LEDGER_SEED + f"| 2026-09-17 | friction_log.py | {long_nature} | split calls | 3 | — |\n",
                 encoding="utf-8")
    code, payload = _run(p, "resolve", "friction_log.py", "False positive on a compound Bash call",
                         "--note", "fixed in 2f8839f6")
    assert code == 0 and payload["action"] == "resolved"
    assert "friction_log.py" in payload["matched"]
    assert "RESOLVED" in p.read_text(encoding="utf-8").splitlines()[-1]


def test_resolve_excerpt_only_matches_its_own_surface(tmp_path):
    """The excerpt shortcut must not cross surfaces: a short quote of another script's
    long row (too little word overlap for the fuzzy matcher) must not resolve it."""
    long_nature = "False positive on a compound Bash call " + " ".join(
        f"padding{i}word" for i in range(40))
    p = tmp_path / "friction-log.md"
    p.write_text(LEDGER_SEED + f"| 2026-09-17 | check_x.py | {long_nature} | split | 3 | — |\n",
                 encoding="utf-8")
    code, payload = _run(p, "resolve", "other_script.py", "False positive on a compound Bash call",
                         "--note", "x")
    assert code != 0 and "RESOLVED" not in p.read_text(encoding="utf-8")


def test_resolve_lone_row_on_a_surface_still_needs_the_query_to_match(ledger):
    """One row on a surface is not a license to close it with any query."""
    before = ledger.read_text(encoding="utf-8")
    code, _ = _run(ledger, "resolve", "check_voice_pure.py", "unrelated words entirely",
                   "--note", "x")
    assert code != 0 and ledger.read_text(encoding="utf-8") == before


def test_resolve_excerpt_shared_by_several_rows_refuses_without_writing(tmp_path):
    """An excerpt found in two rows must refuse, not fall back to fuzzy scoring and close one."""
    p = tmp_path / "friction-log.md"
    p.write_text(LEDGER_SEED
                 + "| 2026-09-17 | check_x.py | blocked a heredoc writing to output/ | a | 2 | — |\n"
                 + "| 2026-09-18 | check_x.py | blocked a heredoc writing to coaching/ | b | 2 | — |\n",
                 encoding="utf-8")
    before = p.read_text(encoding="utf-8")
    code, payload = _run(p, "resolve", "check_x.py", "blocked a heredoc writing", "--note", "x")
    assert payload["action"] == "ambiguous" and len(payload["rows"]) == 2
    assert p.read_text(encoding="utf-8") == before


# ---- Grok 2578.F1: append --fix runs the closure contract on a closing Fix cell -------------

FIXED_FRICTION_LOG = "6774595b"   # a branch commit that changed tools/friction_log.py


@pytest.mark.parametrize("surface,fix,ok", [
    ("friction_log.py", "used the Edit tool instead", True),                 # not a close
    ("friction_log.py", f"RESOLVED 2026-12-07: fixed in {FIXED_FRICTION_LOG}", True),
    ("friction_log.py", "RESOLVED 2026-12-07: works now", False),            # no sha
    ("pipe_write.py", f"RESOLVED 2026-12-07: fixed in {FIXED_FRICTION_LOG}", False),  # other file
    ("friction_log.py", "RESOLVED 2026-12-07: fixed in 0000000", False),     # sha git cannot find
])
def test_append_with_a_closing_fix_runs_the_contract(tmp_path, surface, fix, ok):
    ledger = tmp_path / "friction-log.md"
    ledger.write_text(LEDGER_SEED, encoding="utf-8")
    before = ledger.read_text(encoding="utf-8")
    code, out = _run(ledger, "append", surface, "an invented failure for this test", "--fix", fix)
    if ok:
        assert code == 0, out
    else:
        assert code != 0 and "closure contract" in json.dumps(out), out
        assert ledger.read_text(encoding="utf-8") == before


# ---- Codex 2580.F1, Grok 2581.F1/F2: no command writes the stale form ------------------
# append --fix used to classify any "RESOLVED <x> (stale:" cell as a stale close, and the stale
# contract is that form's regex alone, so append could close a due row with no half-life check.

STALE_FORMS = [
    "RESOLVED 2026-12-07 (stale: half-life MACHINERY 60d, last fire 2026-08-01)",  # production
    "RESOLVED 2026-12-07 (stale: half-life MACHINERY 60d, no dated fire)",        # production
    "RESOLVED 2026-12-07 (stale: fabricated",                                     # malformed
    f"RESOLVED {FIXED_FRICTION_LOG} (stale: x)",       # a surface-changing sha in the date slot
    "   RESOLVED 2026-12-07 (stale: leading spaces)",                             # whitespace
]


@pytest.mark.parametrize("fix", STALE_FORMS)
def test_append_refuses_a_stale_form_fix_on_a_new_row(tmp_path, fix):
    ledger = tmp_path / "friction-log.md"
    ledger.write_text(LEDGER_SEED, encoding="utf-8")
    before = ledger.read_text(encoding="utf-8")
    code, out = _run(ledger, "append", "friction_log.py", "an invented failure for this test",
                     "--fix", fix)
    assert code != 0 and "stale close" in json.dumps(out), out
    assert ledger.read_text(encoding="utf-8") == before


@pytest.mark.parametrize("fix", STALE_FORMS)
def test_append_refuses_a_stale_form_fix_on_a_matched_row(tmp_path, fix):
    """The re-fire path: the open seed row would be updated in place and closed."""
    ledger = tmp_path / "friction-log.md"
    ledger.write_text(LEDGER_SEED, encoding="utf-8")
    before = ledger.read_text(encoding="utf-8")
    code, out = _run(ledger, "append", "pipeline_staleness.py",
                     "command not found: python interpreter missing", "--fix", fix)
    assert code != 0 and "stale close" in json.dumps(out), out
    assert ledger.read_text(encoding="utf-8") == before


def test_append_refuses_a_stale_form_fix_on_a_missing_ledger(tmp_path):
    """A refused append does not create the ledger either."""
    ledger = tmp_path / "friction-log.md"
    code, out = _run(ledger, "append", "friction_log.py", "an invented failure for this test",
                     "--fix", STALE_FORMS[0])
    assert code != 0 and "stale close" in json.dumps(out), out
    assert not ledger.exists()


@pytest.mark.parametrize("fix", [
    "RESOLVED 2026-12-07: fixed in 6774595b (stale: no)",   # resolve form, sha changed the file
    "used the old command (stale: later)",                      # not a close at all
])
def test_append_accepts_a_fix_that_is_not_the_stale_form(tmp_path, fix):
    ledger = tmp_path / "friction-log.md"
    ledger.write_text(LEDGER_SEED, encoding="utf-8")
    code, out = _run(ledger, "append", "friction_log.py", "an invented failure for this test",
                     "--fix", fix)
    assert code == 0, out


# ---- swarm-120726a S1 Do (3): resolve --reclose re-closes an already-resolved row ----------
# The new note must pass close_defects and differ from the old Fix cell; the old text is kept.

# The current 7-column schema: a write upgrades a legacy 6-column header to it, which would
# show as extra changed lines in the one-cell test below.
RECLOSE_SEED = (
    "# Friction Log\n\n## Entries\n\n"
    "| Date | Surface | Nature | Fix | Occurrences | Promotion | Kind |\n"
    "|---|---|---|---|---|---|---|\n"
    "| 2026-06-02 | pipeline_staleness.py | command not found: python interpreter missing | "
    "[auto-logged; update once resolved] | 5 | script-patch (mandatory) | friction |\n"
    "| 2026-11-20 | friction_log.py | an invented failure closed with no commit | "
    "RESOLVED 2026-11-25 (stale: half-life MACHINERY 60d, last fire 2026-11-20) | 3 | "
    "script-patch (mandatory) | friction |\n")
OLD_FIX = "RESOLVED 2026-11-25 (stale: half-life MACHINERY 60d, last fire 2026-11-20)"
GOOD_NOTE = f"fixed in {FIXED_FRICTION_LOG}"


@pytest.fixture
def reclose_ledger(tmp_path):
    p = tmp_path / "friction-log.md"
    p.write_text(RECLOSE_SEED, encoding="utf-8")
    return p


def test_reclose_rewrites_only_the_fix_cell_and_keeps_the_old_text(reclose_ledger):
    before = reclose_ledger.read_text(encoding="utf-8").splitlines()
    code, out = _run(reclose_ledger, "resolve", "friction_log.py", "closed with no commit",
                     "--reclose", "--note", GOOD_NOTE)
    assert code == 0 and out["action"] == "reclosed", out
    after = reclose_ledger.read_text(encoding="utf-8").splitlines()
    (old_row, new_row), = [(a, b) for a, b in zip(before, after) if a != b]
    o, n = old_row.split("|"), new_row.split("|")
    assert o[:4] == n[:4] and o[5:] == n[5:]
    fix = n[4].strip()
    assert fix.startswith("RESOLVED ") and GOOD_NOTE in fix
    assert fix.endswith(f"(re-closed; was: {OLD_FIX})")


RECLOSE_REFUSALS = [
    # (id, nature query, extra args, message fragment)
    ("open-row", "command not found python interpreter", ("--note", GOOD_NOTE), "is open"),
    ("no-note", "closed with no commit", (), "needs --note"),
    ("no-sha", "closed with no commit", ("--note", "works now"), "closure contract"),
    ("sha-other-file", "closed with no commit", ("--note", "fixed in f8e1d762"),
     "closure contract"),
    ("unknown-sha", "closed with no commit", ("--note", "fixed in 0000000"), "closure contract"),
    ("same-note", "closed with no commit", ("--note", "last fire 2026-11-20"),
     "already carries"),
]


@pytest.mark.parametrize("query,extra,frag", [r[1:] for r in RECLOSE_REFUSALS],
                         ids=[r[0] for r in RECLOSE_REFUSALS])
def test_reclose_refusals_leave_the_ledger_unchanged(reclose_ledger, query, extra, frag):
    surface = ("pipeline_staleness.py" if query.startswith("command") else "friction_log.py")
    before = reclose_ledger.read_bytes()
    code, out = _run(reclose_ledger, "resolve", surface, query, "--reclose", *extra)
    assert code != 0 and frag in json.dumps(out), out
    assert reclose_ledger.read_bytes() == before


def test_plain_resolve_still_refuses_a_resolved_row(reclose_ledger):
    before = reclose_ledger.read_bytes()
    code, out = _run(reclose_ledger, "resolve", "friction_log.py", "closed with no commit",
                     "--note", GOOD_NOTE)
    assert code != 0 and "already resolved" in json.dumps(out), out
    assert reclose_ledger.read_bytes() == before


def test_plain_resolve_takes_the_plain_path_not_the_reclose_path(ledger):
    """Mutation survivor cmd_resolve :605 (`if reclose:` forced true): a plain resolve of an
    open row writes "RESOLVED <date>: <note>" alone, reports "resolved", and carries no
    re-close text."""
    code, payload = _run(ledger, "resolve", "pipeline_staleness.py",
                         "command not found python interpreter", "--note", "fixed in d2c659e0")
    assert code == 0, payload
    assert payload["action"] == "resolved"
    text = ledger.read_text(encoding="utf-8")
    assert "(re-closed; was:" not in text
    assert ": fixed in d2c659e0 |" in text


# ---- a re-fire reopens a closed row, and the stale marker (moved from the close-stale tests) ---

STALE_FIX = "RESOLVED 2026-11-25 (stale: half-life MACHINERY 60d, last fire 2026-07-01)"
REOPEN_LEDGER = f"""# Friction Log

## Entries

| Date | Surface | Nature | Fix | Occurrences | Promotion | Kind |
|---|---|---|---|---|---|---|
| 2026-05-21..2026-07-01 | widget_write.py | widget parse failed on empty input | {STALE_FIX} | 9 | script-patch | friction |
| 2026-06-01..2026-11-20 | sprocket_write.py | sprocket row not found | [auto-logged] | 4 | script-patch | friction |
| 2026-06-04 | gear_write.py | gear write refused | RESOLVED 2026-07-01: fixed | 6 | script-patch | friction |
"""


@pytest.fixture
def reopen_ledger(tmp_path):
    p = tmp_path / "friction-log.md"
    p.write_text(REOPEN_LEDGER, encoding="utf-8")
    return p


def _row(ledger, nature):
    rows = [fl.parse_row(r) for r in ledger.read_text(encoding="utf-8").splitlines()
            if r.startswith("| 20")]
    return next(r for r in rows if r["nature"] == nature)


def test_auto_logged_refire_reopens_a_stale_closed_row(reopen_ledger):
    code, out = _run(reopen_ledger, "append", "widget_write.py",
                     "widget parse failed on empty input", "--fix", "[auto-logged at error time]")
    assert code == 0 and out["action"] == "updated", out
    row = _row(reopen_ledger, "widget parse failed on empty input")
    assert row["occurrences"] == "10"
    assert not ls.is_resolved(row["fix"])


def test_manual_refire_without_fix_reopens_a_stale_closed_row(reopen_ledger):
    code, out = _run(reopen_ledger, "append", "widget_write.py",
                     "widget parse failed on empty input")
    assert code == 0 and out["action"] == "updated", out
    row = _row(reopen_ledger, "widget parse failed on empty input")
    assert row["occurrences"] == "10"
    assert ls.friction_state(row["kind"], row["fix"], row["occurrences"]) == "due"
    # The prior Fix text is kept, not erased.
    assert row["fix"].startswith("REOPENED ") and row["fix"].endswith(f"; was: {STALE_FIX}")


def test_manual_refire_reopens_any_resolved_row_keeping_its_fix(reopen_ledger):
    """A manual append matching a RESOLVED row once kept the marker, so the count rose while
    the row read closed."""
    code, out = _run(reopen_ledger, "append", "gear_write.py", "gear write refused")
    assert code == 0 and out["action"] == "updated", out
    row = _row(reopen_ledger, "gear write refused")
    assert row["occurrences"] == "7"
    assert not ls.is_resolved(row["fix"])
    assert row["fix"].endswith("; was: RESOLVED 2026-07-01: fixed")


def test_manual_append_on_an_open_row_keeps_its_fix(reopen_ledger):
    _run(reopen_ledger, "append", "sprocket_write.py", "sprocket row not found")
    assert _row(reopen_ledger, "sprocket row not found")["fix"] == "[auto-logged]"


PLACEHOLDER = "[auto-logged at error time, exit=1; update via friction_log.py append once resolved]"
TODAY = str(date.today())


@pytest.mark.parametrize("old, given, want", [
    # The auto-logger's placeholder fills a cell that holds no record ...
    ("\u2014", PLACEHOLDER, PLACEHOLDER),
    ("", PLACEHOLDER, PLACEHOLDER),
    ("[auto-logged from transcript scan; update later]", PLACEHOLDER, PLACEHOLDER),
    # ... and never replaces one.
    ("quote the glob", PLACEHOLDER, "quote the glob"),
    ("[auto-logged at error time] quote the glob", PLACEHOLDER,
     "[auto-logged at error time] quote the glob"),
    ("RESOLVED 2026-07-01: fixed", PLACEHOLDER,
     f"REOPENED {TODAY}; was: RESOLVED 2026-07-01: fixed"),
    ("REOPENED 2026-07-02; was: RESOLVED 2026-07-01: fixed", PLACEHOLDER,
     "REOPENED 2026-07-02; was: RESOLVED 2026-07-01: fixed"),
    # A fix written by hand still replaces every cell.
    ("quote the glob", "pass the path by file", "pass the path by file"),
    ("RESOLVED 2026-07-01: fixed", "pass the path by file", "pass the path by file"),
    ("quote the glob", "[auto-logged at error time] pass the path by file",
     "[auto-logged at error time] pass the path by file"),
])
def test_the_placeholder_never_replaces_a_recorded_fix(tmp_path, old, given, want):
    """43 fixes were lost this way in 40 rows from 2026-06-11 to 2026-12-27."""
    ledger = tmp_path / "friction-log.md"
    head = REOPEN_LEDGER.split("| 2026-05-21")[0]
    ledger.write_text(f"{head}| 2026-06-04 | lever_write.py | lever write refused | {old} "
                      "| 2 | memory (do now) | friction |\n", encoding="utf-8")
    code, out = _run(ledger, "append", "lever_write.py", "lever write refused", "--fix", given)
    assert code == 0 and out["action"] == "updated", out
    row = _row(ledger, "lever write refused")
    assert (row["fix"], row["occurrences"]) == (want, "3")


def test_stale_marker_is_distinct_from_a_fix():
    assert fl.is_stale_close(STALE_FIX)
    assert not fl.is_stale_close("RESOLVED 2026-07-01: fixed in abc123")
    assert not fl.is_stale_close("[auto-logged] stale cache")


def test_close_stale_is_an_unknown_command(reopen_ledger):
    r = subprocess.run([sys.executable, str(SCRIPT), "close-stale", "--dry-run"],
                       capture_output=True, text=True,
                       env={"FRICTION_LEDGER": str(reopen_ledger), "PYTHONIOENCODING": "utf-8",
                            "PATH": "/usr/bin:/bin"})
    assert r.returncode == 2 and "invalid choice: 'close-stale'" in r.stderr, r.stderr
