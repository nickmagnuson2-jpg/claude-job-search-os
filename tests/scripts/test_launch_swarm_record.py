"""tools/launch_swarm.py main(): each launched section writes one launch event through
swarm_events (events-s1-1206), a dry run writes none, and the event carries the section's own
Branch and Rulings lines. Helpers come from tests/scripts/test_launch_swarm.py."""
from __future__ import annotations

import hashlib
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_launch_swarm as T  # noqa: E402

ls = T.ls
import swarm_events  # noqa: E402  tools/ is on sys.path via test_launch_swarm
import swarm_retro as sr  # noqa: E402


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    monkeypatch.setattr(ls, "retro_problems", lambda brief, root: [])
    monkeypatch.setattr(ls, "open_window", lambda cmd: None)
    monkeypatch.setattr(ls, "pause", lambda s: None)
    monkeypatch.setattr(ls, "now", lambda: swarm_events.parse_end("2026-12-22T15:59-08:00"))


def _folder(tmp_path, name):
    d = tmp_path / "output" / name
    d.mkdir(parents=True)
    (d / "NEEDS-OWNER.md").write_text("# Needs owner\n")
    ws = tmp_path / "data" / "workstreams"
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "filled.md").write_text("# filled\n")
    return d


def _two_sections(text: str) -> str:
    block = text[text.index("### S1:"):text.index("## Org work")]
    s2 = block.replace("### S1:", "### S2:").replace("filled", "other", 1)
    s2 = s2.replace("- **Branch:** events-x", "- **Branch:** events-y")
    s2 = s2.replace("- **Rulings:** Q121, Q122", "- **Rulings:** Q7")
    return text.replace(block, block + s2)


def test_a_launch_writes_one_event_per_section(tmp_path):
    d = _folder(tmp_path, "overnight-010126")
    p = T.write_brief(d, _two_sections(T.filled_template()))
    assert ls.main([str(p), "--org", "proj-org", "--repo", str(tmp_path)]) == 0
    rows = swarm_events.read(tmp_path, "launch")
    assert [(r["stem"], r["section"], r["branch"], r["rulings"], r["source"], r["opened"]) for r in rows] == [
        ("010126", "S1", "events-x", ["Q121", "Q122"], "launch", True),
        ("010126", "S2", "events-y", ["Q7"], "launch", True)]
    for r in rows:
        prompt = tmp_path / r["prompt_path"]
        assert re.fullmatch(rf"{r['section']}-\d{{8}}T\d{{6}}-{r['session'][:8]}\.txt", prompt.name)
        assert r["prompt_sha"] == hashlib.sha256(prompt.read_text().encode()).hexdigest()
        assert (tmp_path / r["brief_path"]).read_text() == p.read_text()
    assert rows[0]["session"] != rows[1]["session"] and rows[0]["brief_path"] == rows[1]["brief_path"]


def test_the_window_runs_claude_with_the_events_session_id_and_name(tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(ls, "open_window", lambda cmd: opened.append(cmd))
    d = _folder(tmp_path, "overnight-010126")
    p = T.write_brief(d, T.filled_template())
    assert ls.main([str(p), "--org", "proj-org", "--repo", str(tmp_path)]) == 0
    (row,) = swarm_events.read(tmp_path, "launch")
    assert f"claude --session-id {row['session']} -n 010126-S1 " in opened[0]


def test_a_second_launch_never_overwrites_the_first_prompt_or_brief(tmp_path, monkeypatch):
    d = _folder(tmp_path, "overnight-010126")
    p = T.write_brief(d, T.filled_template())
    stamps = iter(["20260101T000000", "20260101T000001"])

    class _DT:
        @staticmethod
        def now():
            return type("N", (), {"strftime": lambda self, f: next(stamps)})()
    monkeypatch.setattr(ls, "datetime", _DT)
    monkeypatch.setattr(ls, "write_org_cron", lambda *a, **k: "cron")
    for _ in range(2):
        assert ls.main([str(p), "--org", "proj-org", "--repo", str(tmp_path)]) == 0
    rows = swarm_events.read(tmp_path, "launch")
    assert len({r["prompt_path"] for r in rows}) == 2 and len({r["brief_path"] for r in rows}) == 2
    assert all((tmp_path / r["prompt_path"]).is_file() and (tmp_path / r["brief_path"]).is_file() for r in rows)


def test_two_launches_in_one_second_keep_two_brief_snapshots(tmp_path, monkeypatch):
    d = _folder(tmp_path, "overnight-010126")
    p = T.write_brief(d, T.filled_template())

    class _DT:
        @staticmethod
        def now():
            return type("N", (), {"strftime": lambda self, f: "20260101T000000"})()
    monkeypatch.setattr(ls, "datetime", _DT)
    monkeypatch.setattr(ls, "write_org_cron", lambda *a, **k: "cron")
    monkeypatch.setattr(ls, "brief_check", lambda *a, **k: [])   # the edit would void the brief's reviews
    texts = []
    for i in range(2):
        texts.append(p.read_text() + f"\n<!-- edit {i} -->\n")
        p.write_text(texts[-1])
        assert ls.main([str(p), "--org", "proj-org", "--repo", str(tmp_path)]) == 0
    rows = swarm_events.read(tmp_path, "launch")
    assert [(tmp_path / r["brief_path"]).read_text() for r in rows] == texts
    assert all(Path(r["brief_path"]).name == f"brief-20260101T000000-{r['session'][:8]}.md" for r in rows)


@pytest.mark.parametrize("name,stem", [("Swarm-120526-night", "120526"), ("swarm-120526b_x", "120526b")])
def test_a_suffixed_or_capital_swarm_folder_launch_is_one_retro_reads(tmp_path, name, stem):
    d = _folder(tmp_path, name)
    p = T.write_brief(d, T.filled_template())
    assert ls.main([str(p), "--org", "proj-org", "--repo", str(tmp_path)]) == 0
    (row,) = swarm_events.read(tmp_path, "launch")
    assert row["stem"] == stem
    assert sr.parse_stem(stem) in sr.launched(tmp_path)
    assert sr.last_launch(tmp_path, sr.parse_stem(stem)) is not None


def test_a_window_that_fails_to_open_is_recorded_and_the_launch_goes_on(tmp_path, monkeypatch, capsys):
    calls = []

    def boom(cmd):
        calls.append(cmd)
        if len(calls) == 1:
            raise RuntimeError("osascript failed")
    monkeypatch.setattr(ls, "open_window", boom)
    d = _folder(tmp_path, "overnight-010126")
    p = T.write_brief(d, _two_sections(T.filled_template()))
    assert ls.main([str(p), "--org", "proj-org", "--repo", str(tmp_path)]) == 1
    assert [(r["section"], r["opened"]) for r in swarm_events.read(tmp_path, "launch")] == [
        ("S1", False), ("S2", True)]
    assert "launch_swarm: S1 did not open: osascript failed" in capsys.readouterr().err


@pytest.mark.parametrize("line", [None, "- **Branch:**", "- **Branch:**   ", "- **Branch:** ``"])
def test_a_section_without_a_branch_is_refused_and_records_nothing(tmp_path, capsys, line):
    d = _folder(tmp_path, "overnight-010126")
    t = T.filled_template().replace("- **Branch:** events-x\n", "" if line is None else line + "\n")
    p = T.write_brief(d, t)
    for extra in ([], ["--dry-run"]):
        assert ls.main([str(p), "--org", "proj-org", "--repo", str(tmp_path)] + extra) == 2
        err = capsys.readouterr().err
        assert "launch_swarm: refusing to launch:\n  - S1: no '- **Branch:**' line" in err
    assert not (tmp_path / swarm_events.EVENTS).exists()


def test_a_backticked_branch_is_recorded_bare(tmp_path):
    d = _folder(tmp_path, "overnight-010126")
    p = T.write_brief(d, T.filled_template().replace("- **Branch:** events-x", "- **Branch:** `events-x`"))
    assert ls.main([str(p), "--org", "proj-org", "--repo", str(tmp_path)]) == 0
    assert [r["branch"] for r in swarm_events.read(tmp_path, "launch")] == ["events-x"]


@pytest.mark.parametrize("line,want", [
    ("- **Rulings:** Q121, Q122", ["Q121", "Q122"]),
    ("- **Rulings:** Q121,Q122", ["Q121", "Q122"]),
    ("- **Rulings:** Q5", ["Q5"]),
    ("- **Rulings:** Q5,", ["Q5"]),
    ("- **Rulings:**", []),
    (None, []),
])
def test_rulings_come_from_the_rulings_line_only(tmp_path, line, want):
    d = _folder(tmp_path, "overnight-010126")
    t = T.filled_template().replace("- **Rulings:** Q121, Q122\n", "" if line is None else line + "\n")
    t = t.replace("- **Outcome:**", "- **Outcome:** per RULING Q999 and Q998,", 1)   # prose ids: not stamped
    p = T.write_brief(d, t)
    assert ls.main([str(p), "--org", "proj-org", "--repo", str(tmp_path)]) == 0
    assert [r["rulings"] for r in swarm_events.read(tmp_path, "launch")] == [want]


@pytest.mark.parametrize("item", ["Q12a", "q12", "RULING Q12", "12", "Q"])
def test_a_rulings_item_that_is_not_a_ruling_id_is_refused(tmp_path, capsys, item):
    d = _folder(tmp_path, "overnight-010126")
    p = T.write_brief(d, T.filled_template().replace("- **Rulings:** Q121, Q122", f"- **Rulings:** Q1, {item}"))
    assert ls.main([str(p), "--org", "proj-org", "--repo", str(tmp_path)]) == 2
    assert f"Rulings item {item!r}" in capsys.readouterr().err
    assert not (tmp_path / swarm_events.EVENTS).exists()


def test_a_brief_outside_a_swarm_folder_records_its_folder_name(tmp_path):
    d = _folder(tmp_path, "plain")
    p = T.write_brief(d, T.filled_template())
    assert ls.main([str(p), "--org", "proj-org", "--repo", str(tmp_path)]) == 0
    assert [r["stem"] for r in swarm_events.read(tmp_path, "launch")] == ["plain"]


def test_a_brief_outside_the_repo_records_absolute_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(ls, "brief_check", lambda *a, **k: [])   # its checks read the repo's files
    repo = tmp_path / "repo"
    repo.mkdir()
    d = _folder(tmp_path / "elsewhere", "overnight-010126")
    p = T.write_brief(d, T.filled_template())
    assert ls.main([str(p), "--org", "proj-org", "--repo", str(repo)]) == 0
    (row,) = swarm_events.read(repo, "launch")
    assert Path(row["prompt_path"]).is_absolute() and Path(row["prompt_path"]).parent == d / "prompts"
    assert Path(row["brief_path"]).is_absolute() and Path(row["brief_path"]).read_text() == p.read_text()


def test_a_dry_run_records_nothing(tmp_path):
    d = _folder(tmp_path, "overnight-010126")
    p = T.write_brief(d, T.filled_template())
    assert ls.main([str(p), "--org", "proj-org", "--dry-run", "--repo", str(tmp_path)]) == 0
    assert not (tmp_path / swarm_events.EVENTS).exists()
    assert not (tmp_path / "output" / "swarm-launches.jsonl").exists()


def test_a_folder_launched_only_by_launch_swarm_owes_a_retro_and_blocks_the_gate(tmp_path):
    """Org ruling 22:41: launch_swarm writes launch events and no gate row, so the launch events
    alone must make a swarm due and block the next launch while its retro is missing."""
    d = _folder(tmp_path, "swarm-120526")
    p = T.write_brief(d, T.filled_template())
    assert ls.main([str(p), "--org", "proj-org", "--repo", str(tmp_path)]) == 0
    assert [r["kind"] for r in sr.read_launches(tmp_path)] == ["launch"]
    assert not (tmp_path / sr.LAUNCH_LEDGER).exists()
    mem = tmp_path / "mem"
    mem.mkdir()
    assert list(sr.due(tmp_path, mem)) == ["1205"]
    from datetime import datetime, timezone
    now = datetime(2026, 12, 6, 20, 0, tzinfo=timezone.utc)
    probs = sr.gate_problems("120626", tmp_path, mem, now, lessons=False)
    assert len(probs) == 1 and "swarm 1205 has no passing retro" in probs[0]


def _linked_worktree(tmp_path):
    """A main checkout with one commit and a linked worktree of it, as `git worktree add` makes."""
    import subprocess
    main, wt = tmp_path / "main", tmp_path / "wt"
    main.mkdir()
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    subprocess.run(git + ["init", "-q", "-b", "main", str(main)], check=True)
    (main / "README.md").write_text("x\n")
    subprocess.run(git + ["-C", str(main), "add", "README.md"], check=True)
    subprocess.run(git + ["-C", str(main), "commit", "-q", "-m", "init"], check=True)
    subprocess.run(git + ["-C", str(main), "worktree", "add", "-q", "-b", "wt", str(wt)], check=True)
    return main, wt


def test_a_launch_from_a_linked_worktree_records_paths_the_main_checkout_resolves(tmp_path):
    """Codex 2597.F1: the rows land in the main checkout's events file, so their prompt_path and
    brief_path must name, read from the main checkout, the files this launch wrote in the worktree."""
    main, wt = _linked_worktree(tmp_path)
    d = _folder(wt, "overnight-010126")
    (main / "data" / "workstreams").mkdir(parents=True)
    (main / "data" / "workstreams" / "filled.md").write_text("# filled\n")   # the Outside check input
    p = T.write_brief(d, _two_sections(T.filled_template()))
    assert ls.main([str(p), "--org", "proj-org", "--repo", str(wt)]) == 0
    rows = swarm_events.read(main, "launch")
    assert [r["section"] for r in rows] == ["S1", "S2"]
    written = sorted((d / "prompts").glob("S*.txt"))
    assert len(written) == 2
    for r in rows:
        prompt = (main / r["prompt_path"]).resolve()
        assert prompt in [w.resolve() for w in written]
        assert r["prompt_sha"] == hashlib.sha256(prompt.read_text().encode()).hexdigest()
        brief = (main / r["brief_path"]).resolve()
        assert brief.parent == (d / "prompts").resolve() and brief.read_text() == p.read_text()


def test_a_launch_from_a_worktree_of_a_brief_in_the_main_checkout_records_it_relative_to_main(
        tmp_path, monkeypatch):
    monkeypatch.setattr(ls, "brief_check", lambda *a, **k: [])   # its review lookup reads the worktree
    main, wt = _linked_worktree(tmp_path)
    d = _folder(main, "overnight-010126")
    p = T.write_brief(d, T.filled_template())
    assert ls.main([str(p), "--org", "proj-org", "--repo", str(wt)]) == 0
    (row,) = swarm_events.read(main, "launch")
    for key in ("prompt_path", "brief_path"):
        assert not Path(row[key]).is_absolute() and row[key].startswith("output/overnight-010126/prompts/")
        assert (main / row[key]).is_file()


# ---- the swarm's end time (brief 122026 S2): one run-level line, written on every launch row

END = "2026-12-22T16:00-08:00"


def _no_end(text: str) -> str:
    """The filled template without its own end line."""
    out = re.sub(r"^Ends at: .*\n", "", text, flags=re.M)
    assert out != text
    return out


def _with_head_line(text: str, line: str) -> str:
    """`line`, in place of the template's own, above the first heading, where the run-level
    lines sit."""
    text = _no_end(text)
    head, sep, rest = text.partition("\n## ")
    assert sep
    return head.rstrip("\n") + "\n" + line + "\n" + sep + rest


@pytest.mark.parametrize("line", [f"Ends at: {END}", f"Ends at:  {END}  ", f"Ends at: `{END}`"])
def test_the_briefs_end_is_written_on_every_launch_row(tmp_path, line):
    d = _folder(tmp_path, "overnight-010126")
    p = T.write_brief(d, _with_head_line(_two_sections(T.filled_template()), line))
    assert ls.main([str(p), "--org", "proj-org", "--repo", str(tmp_path)]) == 0
    assert [r["ends_at"] for r in swarm_events.read(tmp_path, "launch")] == [END, END]
    # The reader the review and mutation tools use sees it, for each section's branch.
    after = swarm_events.parse_end("2026-12-22T16:00:01-08:00")
    for b in ("events-x", "events-y"):
        assert swarm_events.ended(tmp_path, b, now=after)["ends_at"] == END
        assert swarm_events.ended(tmp_path, b, now=swarm_events.parse_end("2026-12-22T15:59-08:00")) is None


def test_the_templates_own_end_line_is_the_line_the_parser_reads(tmp_path):
    """The template's line, filled, gives the end; left unfilled, it is refused, so a brief
    copied from the template cannot launch with an end nobody set."""
    raw = T.TEMPLATE.read_text()
    blank = f"<{ls.ENDS_AT_FORM.partition(': ')[2]}>"
    assert raw.count(f"\nEnds at: {blank}\n") == 1
    assert ls.brief_end(raw.replace(blank, END)) == (END, [])
    end, probs = ls.brief_end(raw)
    assert end is None and len(probs) == 1 and "is not an ISO 8601 time" in probs[0]


def _refused(tmp_path, d, p, *flags) -> None:
    """main() stops before it writes or opens anything."""
    assert ls.main([str(p), "--org", "proj-org", "--repo", str(tmp_path), *flags]) == 2
    assert not (tmp_path / swarm_events.EVENTS).exists()
    assert not (d / "prompts").exists()


@pytest.mark.parametrize("flags", [[], ["--dry-run"]], ids=["launch", "dry run"])
def test_a_brief_with_a_missing_ends_at_is_refused(tmp_path, capsys, flags):
    d = _folder(tmp_path, "overnight-010126")
    p = T.write_brief(d, _no_end(T.filled_template()))
    _refused(tmp_path, d, p, *flags)
    assert f"no '{ls.ENDS_AT_FORM}' line" in capsys.readouterr().err
    assert len([x for x in ls.brief_check(p, "proj-org", ledger_root=tmp_path) if "Ends at" in x]) == 1


@pytest.mark.parametrize("flags", [[], ["--dry-run"]], ids=["launch", "dry run"])
@pytest.mark.parametrize("clock,refused", [
    ("2026-12-22T15:59:59-08:00", False),
    (END, True),                              # at the end, as swarm_events.ended reads it
    ("2026-12-22T16:00:01-08:00", True),
    ("2026-12-22T23:59:59+00:00", False),     # the same instants in another offset
    ("2026-12-23T00:00:01+00:00", True),
])
def test_a_launch_after_the_ends_at_is_refused(tmp_path, capsys, monkeypatch, clock, refused, flags):
    monkeypatch.setattr(ls, "now", lambda: swarm_events.parse_end(clock))
    d = _folder(tmp_path, "overnight-010126")
    p = T.write_brief(d, _with_head_line(T.filled_template(), f"Ends at: {END}"))
    if not refused:
        assert ls.launch_end_problems(END) == [] and ls.launch_end_problems(None) == []
        assert ls.main([str(p), "--org", "proj-org", "--repo", str(tmp_path), *flags]) == 0
        return
    _refused(tmp_path, d, p, *flags)
    err = capsys.readouterr().err
    assert END in err and "the swarm's window has ended" in err
    # The text is not at fault: a brief can still be checked and edited after its end.
    assert ls.brief_check(p, "proj-org", ledger_root=tmp_path) == []


def test_the_launch_clock_is_the_real_one_with_an_offset(monkeypatch):
    monkeypatch.undo()
    assert abs((ls.now() - datetime.now(timezone.utc)).total_seconds()) < 60


@pytest.mark.parametrize("line,why", [
    ("Ends at:", "is not an ISO 8601 time"),
    ("Ends at: Tue 2026-12-22 16:00 PST", "is not an ISO 8601 time"),
    ("Ends at: 2026-12-22T16:00", "has no UTC offset"),
    (f"Ends at: {END}\nEnds at: 2026-12-23T16:00-08:00", "2 'Ends at' lines"),
    (f"ends at: {END}", "write it as"),
    (f"Ends At: {END}", "write it as"),
    (f"**Ends at:** {END}", "write it as"),
    (f"- Ends at: {END}", "write it as"),
    (f"  Ends at: {END}", "write it as"),
    (f"Ends_at: {END}", "write it as"),
    (f"Ends at {END}", "write it as"),
    (f"Ends  at: {END}", "write it as"),
    (f"Ends\tat: {END}", "write it as"),
    (f"Ends\u00a0at: {END}", "write it as"),
    (f"Ends-at: {END}", "write it as"),
    (f"EndsAt: {END}", "write it as"),
    (f"ends_at: {END}", "write it as"),
    (f"End at: {END}", "write it as"),
    (f"# Ends at: {END}", "write it as"),
    (f"1. Ends at: {END}", "write it as"),
], ids=["empty", "prose_time", "no_offset", "two_lines", "lower", "title", "bold", "bullet",
        "indented", "underscore", "no_colon", "two_spaces", "tab", "no_break_space", "hyphen",
        "joined", "field_name", "end_at", "heading_mark", "numbered"])
def test_an_end_line_nobody_could_read_is_refused(tmp_path, capsys, line, why):
    d = _folder(tmp_path, "overnight-010126")
    p = T.write_brief(d, _with_head_line(T.filled_template(), line))
    for extra in ([], ["--dry-run"]):
        assert ls.main([str(p), "--org", "proj-org", "--repo", str(tmp_path)] + extra) == 2
        assert why in capsys.readouterr().err
    assert not (tmp_path / swarm_events.EVENTS).exists()


@pytest.mark.parametrize("line", ["Ends attached to nothing.", "Endless attempts.",
                                  "Window: ends at 16:00 Tuesday."])
def test_a_line_that_only_resembles_an_end_line_is_neither_an_end_nor_a_fault(line):
    assert ls.brief_end(f"# T\n\n{line}\n\n## Sections\n") == (None, [])


def test_the_end_binds_the_branches_a_prose_branch_line_declares(tmp_path):
    """Writer to reader, with the Branch line real briefs carry (round 1, 3346.F1)."""
    d = _folder(tmp_path, "overnight-010126")
    text = _with_head_line(T.filled_template(), f"Ends at: {END}")
    line = "events-x, then events-z, each cut from main; merges main after events-dep lands"
    text, n = re.subn(r"^- \*\*Branch:\*\* .*$", f"- **Branch:** {line}", text, flags=re.M)
    assert n
    p = T.write_brief(d, text)
    assert ls.main([str(p), "--org", "proj-org", "--repo", str(tmp_path)]) == 0
    assert {r["branch"] for r in swarm_events.read(tmp_path, "launch")} == {line}
    after = swarm_events.parse_end("2026-12-22T16:00:01-08:00")
    got = {b: swarm_events.ended(tmp_path, b, now=after, session="") is not None
           for b in ("events-x", "events-z", "main", "events-dep", "events-x-r2")}
    assert got == {"events-x": True, "events-z": True, "main": False, "events-dep": False,
                   "events-x-r2": False}


def test_an_end_line_below_the_first_heading_is_refused(tmp_path, capsys):
    d = _folder(tmp_path, "overnight-010126")
    p = T.write_brief(d, _no_end(T.filled_template()).rstrip("\n") + f"\nEnds at: {END}\n")
    assert ls.main([str(p), "--org", "proj-org", "--repo", str(tmp_path)]) == 2
    assert "above the first heading" in capsys.readouterr().err


@pytest.mark.parametrize("wrap", ["<!-- Ends at: {} -->", "```\nEnds at: {}\n```"],
                         ids=["comment", "fence"])
def test_an_end_line_in_a_comment_or_fence_is_not_the_end(tmp_path, capsys, wrap):
    d = _folder(tmp_path, "overnight-010126")
    p = T.write_brief(d, _with_head_line(T.filled_template(), wrap.format(END)))
    _refused(tmp_path, d, p)
    assert f"no '{ls.ENDS_AT_FORM}' line" in capsys.readouterr().err
