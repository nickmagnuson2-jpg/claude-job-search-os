"""tools/open_successor.py: a handover refuses without a lesson or none row (swarm 122026 S4, P5).

Origin: organizers -30 to -44 handed over without one lesson row (output/swarm-121326/audit/
REPORT.md:45); the step was prose and 15 consecutive organizers skipped it (REPORT.md:57).
Every case is a row of one table; brief_write's Organizer change runs the same table through
its own entry point in test_brief_write_handover.py.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import decision_write  # noqa: E402
import open_successor as osu  # noqa: E402
import swarm_lessons_write as slw  # noqa: E402

STEM, SWARM, ORG, OTHER = "122026", "1220", "proj-org-122026", "proj-standby-122026"
LAUNCH, TAKEOVER = "2026-12-20T20:00:00+00:00", "2026-12-21T02:00:00+00:00"
BEFORE_LAUNCH, BETWEEN, AFTER = "2026-12-20T19:00:00+00:00", "2026-12-21T01:00:00+00:00", "2026-12-21T03:00:00+00:00"
TEXT = "Guessed a time in a log entry instead of running date."


def _append(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")


def launch(root: Path, at: str = LAUNCH, stem: str = STEM) -> None:
    _append(root / "output" / "swarm-events.jsonl",
            {"kind": "launch", "at": at, "stem": stem, "section": "S1", "session": "x",
             "prompt_sha": "0" * 64, "source": "launch"})


def takeover(root: Path, org: str, at: str = TAKEOVER, seal: bool = True) -> None:
    ev = {"type": "takeover", "id": None, "at": at, "org": org}
    _append(decision_write.paths(root)["questions"], decision_write.sealed(ev) if seal else ev)


def lesson(root: Path, session: str, at: str, kind: str = "mistake", text: str = TEXT,
           swarm: str = SWARM, field_swarm: str | None = None) -> None:
    _append(slw.path_for(root, swarm),
            {"at": at, "swarm": field_swarm or swarm, "session": session, "kind": kind, "lesson": text})


def linked_worktree(main: Path) -> Path:
    """A linked worktree of `main`: its .git is a FILE naming main's .git/worktrees/<name>."""
    (main / ".git" / "worktrees" / "wt").mkdir(parents=True, exist_ok=True)
    wt = main.parent / "wt"
    wt.mkdir(exist_ok=True)
    (wt / ".git").write_text(f"gitdir: {main / '.git' / 'worktrees' / 'wt'}\n")
    return wt


def check(root: Path, org: str = ORG) -> list:
    return osu.handover_problems(root, STEM, org)


# ---- the red table: (setup, refused?) -------------------------------------------------------
# Each setup builds a tree; the takeover rows hand ORG its tenure at TAKEOVER.

def s_zero_rows(r):                       takeover(r, ORG); launch(r)
def s_one_lesson(r):                      takeover(r, ORG); lesson(r, f"{ORG}-4c791f", AFTER)
def s_lesson_bare_name(r):                takeover(r, ORG); lesson(r, ORG, AFTER)
def s_row_before_takeover(r):             launch(r); takeover(r, ORG); lesson(r, f"{ORG}-4c791f", BETWEEN)
def s_row_at_takeover(r):                 takeover(r, ORG); lesson(r, f"{ORG}-4c791f", TAKEOVER)
def s_launch_org_row_before_launch(r):    launch(r); lesson(r, f"{ORG}-4c791f", BEFORE_LAUNCH)
def s_launch_org_row_after_launch(r):     launch(r); lesson(r, f"{ORG}-4c791f", BETWEEN)
def s_launch_earliest_row_wins(r):        launch(r, AFTER); launch(r); lesson(r, f"{ORG}-4c791f", BETWEEN)
def s_other_lane_after_takeover(r):       takeover(r, ORG); lesson(r, "proj-s4-abc123", AFTER)
def s_prefix_trick(r):                    takeover(r, ORG); lesson(r, f"{ORG}x-4c791f", AFTER)
def s_longer_ref(r):                      takeover(r, ORG); lesson(r, f"{ORG}-4c791f0", AFTER)
def s_upper_hex_ref(r):                   takeover(r, ORG); lesson(r, f"{ORG}-4C791F", AFTER)
def s_no_start_at_all(r):                 lesson(r, f"{ORG}-4c791f", AFTER)
def s_other_orgs_takeover_only(r):        takeover(r, OTHER); lesson(r, f"{ORG}-4c791f", AFTER)
def s_newest_takeover_wins(r):            takeover(r, ORG, LAUNCH); takeover(r, ORG); lesson(r, f"{ORG}-4c791f", BETWEEN)
def s_unsealed_takeover_ignored(r):       takeover(r, ORG, AFTER, seal=False); lesson(r, f"{ORG}-4c791f", AFTER)
def s_other_swarm_launch_ignored(r):      launch(r, stem="121326"); lesson(r, f"{ORG}-4c791f", AFTER)
def s_row_bad_schema(r):                  takeover(r, ORG); lesson(r, f"{ORG}-4c791f", AFTER, kind="opinion")
def s_row_short_text(r):                  takeover(r, ORG); lesson(r, f"{ORG}-4c791f", AFTER, text="short")
def s_row_naive_time(r):                  takeover(r, ORG); lesson(r, f"{ORG}-4c791f", "2026-12-21T03:00:00")
def s_row_other_swarm_file(r):            takeover(r, ORG); lesson(r, f"{ORG}-4c791f", AFTER, swarm="1213")
def s_row_swarm_field_mismatch(r):      takeover(r, ORG); lesson(r, f"{ORG}-4c791f", AFTER, field_swarm="9999")
def s_dispose_event_only(r):
    """The org disposed another lane's lesson: a valid event under its own session, no lesson of its own."""
    takeover(r, ORG); lesson(r, "proj-s4-abc123", AFTER)
    out = slw.dispose(r, SWARM, 1, f"{ORG}-4c791f", "drop", "duplicate of an earlier lesson row", memory_dir=r)
    assert out["action"] == "disposed", out


def s_validated_kind(r):                  takeover(r, ORG); lesson(r, f"{ORG}-4c791f", AFTER, kind="validated")


TABLE = [
    (s_zero_rows, True), (s_one_lesson, False), (s_lesson_bare_name, False),
    (s_row_before_takeover, True), (s_row_at_takeover, False),
    (s_launch_org_row_before_launch, True), (s_launch_org_row_after_launch, False),
    (s_launch_earliest_row_wins, False),
    (s_other_lane_after_takeover, True), (s_prefix_trick, True), (s_longer_ref, True),
    (s_upper_hex_ref, True), (s_no_start_at_all, True), (s_other_orgs_takeover_only, True),
    (s_newest_takeover_wins, True), (s_unsealed_takeover_ignored, True),
    (s_other_swarm_launch_ignored, True), (s_row_bad_schema, True), (s_row_short_text, True),
    (s_row_naive_time, True), (s_row_other_swarm_file, True), (s_validated_kind, False),
    (s_row_swarm_field_mismatch, True),  # Codex r1 F2
    (s_dispose_event_only, True),        # Grok r1 F1
]


@pytest.mark.parametrize("setup,refused", TABLE, ids=[s.__name__[2:] for s, _ in TABLE])
def test_handover_table(tmp_path, setup, refused):
    setup(tmp_path)
    problems = check(tmp_path)
    assert bool(problems) is refused, problems


# ---- a successor org with no takeover event (decision_write takeover refuses it while the swarm
# keeps no SESSIONS.md board; org 122026-2, 2026-12-20): its start falls back to the launch row,
# and only its own session's rows count, never its predecessor's.

SUCCESSOR = f"{ORG}-2"
SUCCESSOR_TABLE = [
    ("predecessor_row_only", [(f"{ORG}-4c791f", AFTER)], True),
    ("predecessor_bare_name_row", [(ORG, AFTER)], True),
    ("own_session_row", [(f"{SUCCESSOR}-abc123", AFTER)], False),
    ("own_bare_name_row", [(SUCCESSOR, AFTER)], False),
    ("both_rows", [(f"{ORG}-4c791f", AFTER), (f"{SUCCESSOR}-abc123", AFTER)], False),
    ("own_row_before_launch", [(f"{SUCCESSOR}-abc123", BEFORE_LAUNCH)], True),
]


@pytest.mark.parametrize("rows,refused", [(r, x) for _, r, x in SUCCESSOR_TABLE],
                         ids=[n for n, _, _ in SUCCESSOR_TABLE])
def test_successor_without_a_takeover_event(tmp_path, rows, refused):
    launch(tmp_path)
    for session, at in rows:
        lesson(tmp_path, session, at)
    problems = osu.handover_problems(tmp_path, STEM, SUCCESSOR)
    assert bool(problems) is refused, problems
    if refused:
        assert "since its launch at 2026-12-20T20:00:00+00:00" in problems[0]


def test_the_predecessor_still_passes_on_its_own_row(tmp_path):
    """The same tree: the predecessor's row lets the predecessor go and not the successor."""
    launch(tmp_path); lesson(tmp_path, f"{ORG}-4c791f", AFTER)
    assert osu.handover_problems(tmp_path, STEM, ORG) == []
    assert osu.handover_problems(tmp_path, STEM, SUCCESSOR)


# ---- the data lives in the main checkout (Codex r1 F1) ----------------------------------------

@pytest.mark.parametrize("setup,refused", [(s_one_lesson, False), (s_zero_rows, True),
                                           (s_row_before_takeover, True)],
                         ids=["lesson", "zero_rows", "row_before_takeover"])
def test_a_linked_worktree_root_reads_the_main_checkout(tmp_path, setup, refused):
    main = tmp_path / "main"
    (main / ".git").mkdir(parents=True)
    setup(main)
    wt = linked_worktree(main)
    problems = osu.handover_problems(wt, STEM, ORG)
    assert bool(problems) is refused, problems
    if refused:
        assert "since its takeover" in problems[0]


# ---- the none row ----------------------------------------------------------------------------

NONE_REASON = "no lesson: a 20 minute tenure, one dispatch"


def add_none(root: Path, reason: str) -> int:
    """The writer's own CLI, the command the refusal prints."""
    return slw.main(["--root", str(root), "add", "--swarm", SWARM, "--session", f"{ORG}-4c791f",
                     "--kind", "none", "--lesson", reason])


def test_a_none_row_with_a_reason_lets_the_handover_go(tmp_path):
    takeover(tmp_path, ORG)
    assert check(tmp_path)
    assert add_none(tmp_path, NONE_REASON) == 0
    assert check(tmp_path) == []


@pytest.mark.parametrize("reason", ["", "   ", "too short"])
def test_the_writer_refuses_a_none_row_without_a_reason(tmp_path, capsys, reason):
    """Through cmd_add (Grok r1 F2): refused, nothing written, and the handover stays refused."""
    takeover(tmp_path, ORG)
    assert add_none(tmp_path, reason) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["action"] == "refused" and any(r.startswith("lesson: ") for r in out["reasons"]), out
    assert not slw.path_for(tmp_path, SWARM).exists()
    assert check(tmp_path)


def test_a_none_row_with_an_empty_reason_never_counts(tmp_path):
    takeover(tmp_path, ORG)
    lesson(tmp_path, f"{ORG}-4c791f", AFTER, kind="none", text="")
    assert check(tmp_path)


# ---- the refusal names its fix ---------------------------------------------------------------

def test_the_refusal_prints_both_writer_commands_in_the_by_file_form(tmp_path):
    takeover(tmp_path, ORG)
    problems = check(tmp_path)
    cmds = [p for p in problems if "swarm_lessons_write.py add" in p]
    assert len(cmds) == 2
    assert all('--swarm "$(cat -- <file:mmdd>)"' in c and "<file:session>" in c for c in cmds)
    assert any("--kind none" in c for c in cmds)
    assert "since its takeover at 2026-12-21T02:00:00+00:00" in problems[0]


def test_a_row_under_a_shortened_org_name_is_refused_and_the_refusal_names_the_session(tmp_path):
    """Swarm 122026's orgs 5 and 6 keyed their rows '122026-org5-<ref>', not by their own name."""
    takeover(tmp_path, ORG); lesson(tmp_path, "122026-org5-4c791f", AFTER)
    assert f"under the session {ORG}-<6-hex ref>" in check(tmp_path)[0]


def test_the_launching_org_refusal_names_the_launch(tmp_path):
    launch(tmp_path)
    assert "since its launch at 2026-12-20T20:00:00+00:00" in check(tmp_path)[0]


@pytest.mark.parametrize("org,stem,reason", [
    ("", STEM, "no outgoing org named"), ("   ", STEM, "no outgoing org named"),
    (ORG, "nonsense", "is not a swarm stem"), (ORG, "", "is not a swarm stem")])
def test_bad_inputs_refuse_with_their_reason(tmp_path, org, stem, reason):
    takeover(tmp_path, ORG); lesson(tmp_path, f"{ORG}-4c791f", AFTER)
    assert reason in osu.handover_problems(tmp_path, stem, org)[0]


def test_an_empty_org_never_matches_a_bare_ref_session(tmp_path):
    launch(tmp_path); lesson(tmp_path, "-4c791f", AFTER)
    assert osu.handover_problems(tmp_path, STEM, "") == ["no outgoing org named"]


def test_a_corrupt_decision_queue_refuses(tmp_path):
    p = decision_write.paths(tmp_path)["questions"]
    p.parent.mkdir(parents=True)
    p.write_text("not json\n")
    lesson(tmp_path, f"{ORG}-4c791f", AFTER)
    assert "cannot be read" in check(tmp_path)[0]


@pytest.mark.parametrize("stem,swarm", [("122026", "1220"), ("122026b", "1220b"), ("1220", None),
                                        ("133026", None), ("x", None)])
def test_lessons_swarm(stem, swarm):
    assert osu.lessons_swarm(stem) == swarm


# ---- the CLI opens nothing while refused ------------------------------------------------------

def _cli_tree(tmp_path):
    d = tmp_path / "output" / "swarm-122026" / "prompts"
    d.mkdir(parents=True)
    (d / "ORG-successor-current.txt").write_text("You are the organizer.\n")
    return tmp_path / "output" / "swarm-122026"


def _main(tmp_path, capsys, monkeypatch, *extra, successor="proj-org-122026b"):
    opened = []
    monkeypatch.setattr(osu.launch_swarm, "open_window", lambda cmd: opened.append(cmd))
    code = osu.main(["--root", str(tmp_path), "--swarm-dir", str(_cli_tree(tmp_path)),
                     "--outgoing", ORG, "--successor", successor, *extra])
    return code, json.loads(capsys.readouterr().out.strip().splitlines()[-1]), opened


def test_cli_refuses_and_opens_nothing(tmp_path, capsys, monkeypatch):
    takeover(tmp_path, ORG)
    code, out, opened = _main(tmp_path, capsys, monkeypatch)
    assert code == 1 and out["status"] == "refused" and opened == []


def test_cli_opens_the_successor_with_the_swarm_prompt(tmp_path, capsys, monkeypatch):
    takeover(tmp_path, ORG); lesson(tmp_path, f"{ORG}-4c791f", AFTER)
    code, out, opened = _main(tmp_path, capsys, monkeypatch)
    assert code == 0 and out["status"] == "opened" and len(opened) == 1
    assert "-n proj-org-122026b" in opened[0]
    assert "swarm-122026/prompts/ORG-successor-current.txt" in opened[0]
    assert opened[0].startswith(osu.launch_swarm.CLEAN_ENV)


def test_cli_dry_run_opens_nothing(tmp_path, capsys, monkeypatch):
    takeover(tmp_path, ORG); lesson(tmp_path, f"{ORG}-4c791f", AFTER)
    code, out, opened = _main(tmp_path, capsys, monkeypatch, "--dry-run")
    assert code == 0 and out["status"] == "dry_run" and opened == []


@pytest.mark.parametrize("name", ["", "a b", "x;rm", "$(id)", "a'b"])
def test_cli_refuses_a_successor_name_outside_the_safe_set(tmp_path, capsys, monkeypatch, name):
    takeover(tmp_path, ORG); lesson(tmp_path, f"{ORG}-4c791f", AFTER)
    code, out, opened = _main(tmp_path, capsys, monkeypatch, successor=name)
    assert code == 1 and opened == []


def test_cli_refuses_a_missing_prompt(tmp_path, capsys, monkeypatch):
    takeover(tmp_path, ORG); lesson(tmp_path, f"{ORG}-4c791f", AFTER)
    opened = []
    monkeypatch.setattr(osu.launch_swarm, "open_window", lambda cmd: opened.append(cmd))
    (tmp_path / "output" / "swarm-122026").mkdir(parents=True)
    code = osu.main(["--root", str(tmp_path), "--swarm-dir", str(tmp_path / "output" / "swarm-122026"),
                     "--outgoing", ORG, "--successor", "x"])
    assert code == 1 and opened == []
    assert "does not exist" in capsys.readouterr().out


def test_cli_takes_a_swarm_dir_relative_to_the_root(tmp_path, capsys, monkeypatch):
    takeover(tmp_path, ORG); lesson(tmp_path, f"{ORG}-4c791f", AFTER)
    _cli_tree(tmp_path)
    opened = []
    monkeypatch.setattr(osu.launch_swarm, "open_window", lambda cmd: opened.append(cmd))
    code = osu.main(["--root", str(tmp_path), "--swarm-dir", "output/swarm-122026",
                     "--outgoing", ORG, "--successor", "x", "--dry-run"])
    assert code == 0, capsys.readouterr().out


def test_cli_refuses_a_folder_that_is_no_swarm(tmp_path, capsys, monkeypatch):
    takeover(tmp_path, ORG); lesson(tmp_path, f"{ORG}-4c791f", AFTER)
    d = tmp_path / "output" / "notes" / "prompts"
    d.mkdir(parents=True)
    (d / "ORG-successor-current.txt").write_text("x\n")
    code = osu.main(["--root", str(tmp_path), "--swarm-dir", str(d.parent),
                     "--outgoing", ORG, "--successor", "x", "--dry-run"])
    assert code == 1 and "is not a swarm folder" in capsys.readouterr().out


def test_the_script_runs_as_a_program(tmp_path):
    """Run as a file, not imported: the tools path and the exit code are its own."""
    takeover(tmp_path, ORG)
    _cli_tree(tmp_path)
    import os
    import subprocess
    p = subprocess.run([sys.executable, str(ROOT / "tools" / "open_successor.py"), "--root", str(tmp_path),
                        "--swarm-dir", "output/swarm-122026", "--outgoing", ORG, "--successor", "x",
                        "--dry-run"], capture_output=True, text=True, cwd=str(tmp_path),
                       env=dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONPATH=""), timeout=60)
    assert p.returncode == 1, p.stderr
    assert json.loads(p.stdout)["status"] == "refused"


# ---- one definition ------------------------------------------------------------------------

def test_one_definition_of_the_handover_check():
    """handover_problems lives in open_successor only; brief_write imports it, no copy."""
    hits = [p.name for p in (ROOT / "tools").glob("*.py") if "def handover_problems" in p.read_text()]
    assert hits == ["open_successor.py"]
    bw = (ROOT / "tools" / "brief_write.py").read_text()
    assert "import open_successor" in bw and "handover_problems" in bw
