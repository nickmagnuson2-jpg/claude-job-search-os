"""tools/swarm_events.py: the one writer of swarm launch, gate and landing events (RULING Q121),
the launch backfill from transcripts (Q123) and the Rulings trailer reader."""
from __future__ import annotations

import json
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import launch_swarm  # noqa: E402
import swarm_events as se  # noqa: E402
import swarm_retro as sr  # noqa: E402

LAUNCH = dict(stem="120626d", section="S1", session="u-1", prompt_sha="ab", source="launch", branch="b",
              prompt_path="p.txt", brief_path="brief.md", rulings=["Q1"], opened=True)
BACKFILL = dict(stem="120626d", section="S1", session="u-1", prompt_sha="ab", source="backfill",
                transcript="t.jsonl", line=6, at_source="2026-12-06T10:00:00Z")


def _git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True)


OPENING = dict(stem="122026", outgoing="proj-org", successor="proj-org-2", session="s", prompt_sha="0" * 64,
               prompt_path="p", result="open", waited_s=0)


# ------------------------------------------------------------------ the writer
@pytest.mark.parametrize("kind,fields", [
    ("gate", dict(stem="120626", via="workflow")),
    ("launch", LAUNCH),
    ("launch", {**LAUNCH, "rulings": [], "opened": False}),
    ("launch", BACKFILL),
    ("landed", dict(base="a", tip="b", branches=[{"branch": "x", "tip": "b"}])),
    ("landed", dict(base="a", tip="b", branches=[])),
    ("opening", OPENING),
    ("opening", {**OPENING, "result": "not open", "why": "no process"}),
])
def test_a_complete_row_is_appended_with_its_stamps(tmp_path, kind, fields):
    row = se.append(tmp_path, kind, **fields)
    assert se.read(tmp_path) == [row]
    assert row["kind"] == kind and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00", row["at"])
    assert {k: row[k] for k in fields} == fields
    if fields.get("source") == "backfill":
        assert "head" not in row and "tree" not in row
    else:
        assert "head" in row and "tree" in row


def test_head_and_tree_are_the_calling_checkouts(tmp_path):
    _git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "f").write_text("x")
    _git(tmp_path, "add", "f")
    _git(tmp_path, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "c")
    row = se.append(tmp_path, "gate", stem="120626", via="workflow")
    assert row["head"] == _git(tmp_path, "rev-parse", "HEAD").stdout.strip()
    assert row["tree"] == _git(tmp_path, "rev-parse", "HEAD^{tree}").stdout.strip()


@pytest.mark.parametrize("kind,fields,needle", [
    ("nope", dict(stem="x"), "unknown kind"),
    ("gate", dict(stem="x"), "missing via"),
    ("gate", dict(stem="x", via=None), "missing via"),
    ("gate", dict(stem="x", via="w", extra=1), "unknown field(s) extra"),
    ("gate", dict(stem="x", via="w", at="2026"), "stamped here"),
    ("gate", dict(stem="x", via="w", head="h"), "stamped here"),
    ("gate", dict(stem="x", via="w", tree="t"), "stamped here"),
    ("launch", {k: v for k, v in LAUNCH.items() if k != "source"}, "source None is not one of"),
    ("launch", {**LAUNCH, "source": "other"}, "source 'other' is not one of"),
    ("launch", {**LAUNCH, "source": ["launch"]}, "is not one of"),
    ("launch", {k: v for k, v in LAUNCH.items() if k != "branch"}, "missing branch"),
    ("launch", {k: v for k, v in LAUNCH.items() if k != "opened"}, "missing opened"),
    ("launch", {k: v for k, v in LAUNCH.items() if k != "session"}, "missing session"),
    ("launch", {**LAUNCH, "transcript": "t"}, "refuses transcript"),
    ("launch", {**LAUNCH, "rulings": "Q1"}, "rulings must be a list"),
    ("launch", {**LAUNCH, "rulings": ["Q1", "x"]}, "rulings must be a list"),
    ("launch", {k: v for k, v in BACKFILL.items() if k != "at_source"}, "missing at_source"),
    ("launch", {k: v for k, v in BACKFILL.items() if k != "line"}, "missing line"),
    ("launch", {**BACKFILL, "branch": "b"}, "refuses branch"),
    ("launch", {**BACKFILL, "rulings": []}, "refuses rulings"),
    ("launch", {**BACKFILL, "prompt_path": "p"}, "refuses prompt_path"),
    ("launch", {**BACKFILL, "brief_path": "b"}, "refuses brief_path"),
    ("launch", {**BACKFILL, "opened": True}, "refuses opened"),
    ("landed", dict(base="a", tip="b"), "missing branches"),
    ("landed", dict(base="a", tip="b", branches=[{"branch": "x"}]), "branches must be"),
    ("landed", dict(base="a", tip="b", branches=[{"branch": "", "tip": "t"}]), "branches must be"),
    ("landed", dict(base="a", tip="b", branches="x"), "branches must be"),
    ("opening", {**OPENING, "result": "opened"}, "result 'opened' is not one of"),
    ("opening", {**OPENING, "why": "x"}, "refuses why"),
    ("opening", {**OPENING, "result": "not open"}, "missing why"),
    *(("opening", {k: v for k, v in OPENING.items() if k != f}, f"missing {f}")
      for f in ("stem", "outgoing", "successor", "session", "prompt_sha", "prompt_path", "waited_s")),
])
def test_an_incomplete_or_unknown_row_raises_and_writes_nothing(tmp_path, kind, fields, needle):
    with pytest.raises(se.EventError) as e:
        se.append(tmp_path, kind, **fields)
    assert needle in str(e.value)
    assert not (tmp_path / se.EVENTS).exists()


def test_a_linked_worktree_writes_and_reads_the_main_checkouts_file(tmp_path):
    main = tmp_path / "main"
    (main / ".git" / "worktrees" / "wt").mkdir(parents=True)
    wt = tmp_path / "wt"
    wt.mkdir()
    (wt / ".git").write_text(f"gitdir: {main / '.git' / 'worktrees' / 'wt'}\n")
    row = se.append(wt, "gate", stem="120626", via="workflow")
    assert (main / se.EVENTS).is_file() and not (wt / se.EVENTS).exists()
    assert se.read(main) == [row] == se.read(wt)


def test_read_filters_by_kind_and_stem_and_skips_bad_lines(tmp_path):
    a = se.append(tmp_path, "gate", stem="1", via="w")
    b = se.append(tmp_path, "launch", **{**LAUNCH, "stem": "2"})
    with open(tmp_path / se.EVENTS, "a") as f:
        f.write("not json\n[1]\n")
    c = se.append(tmp_path, "gate", stem="2", via="w")
    assert se.read(tmp_path) == [a, b, c]
    assert se.read(tmp_path, "gate") == [a, c] and se.read(tmp_path, stem="2") == [b, c]
    assert se.read(tmp_path, "gate", "2") == [c] and se.read(tmp_path / "none") == []


def test_only_swarm_events_names_the_events_file():
    """One definition: no other tool names the file, so no other tool can write it."""
    hits = [p.name for p in (ROOT / "tools").glob("*.py") if "swarm-events.jsonl" in p.read_text()]
    assert hits == ["swarm_events.py"]


def test_launch_time_reads_at_source_only_for_backfill():
    assert se.launch_time({"source": "launch", "at": "A", "at_source": "S"}) == "A"
    assert se.launch_time({"source": "backfill", "at": "A", "at_source": "S"}) == "S"


TODAY = date(2026, 12, 7)
# Every spelling of a swarm folder name: swarm_events.folder_key is the one parser, and
# swarm_retro imports it (Grok 2586.F1 = Codex 2585.F1: two parsers disagreed on these).
FOLDERS = [
    ("swarm-120626d", "120626d"), ("overnight-112626", "112626"), ("swarm-120226", "120226"),
    ("Swarm-120526", "120526"), ("SWARM-120526", "120526"), ("swarm-120626D", "120626d"),
    ("swarm-120526-night", "120526"), ("swarm-120526b_x", "120526b"), ("overnight-120526.y", "120526"),
    ("swarm-1205", "120526"), ("swarm-1231", "123125"), ("swarm-1205b-late", "120526b"),
    ("swarm-123126", "123126"), ("swarm-133126", None), ("swarm-0230", None),
    ("swarm-12062", None), ("swarm-120626dx", None), ("swarmy-120626", None),
    ("plain", None), ("", None),
]


@pytest.mark.parametrize("name,stem", FOLDERS)
def test_stem_of_brief(name, stem):
    brief = f"output/{name}/brief.md" if name else "brief.md"
    assert se.stem_of_brief(brief, TODAY) == stem
    assert se.stem_of_brief("/abs/" + brief, TODAY) == stem


@pytest.mark.parametrize("name,stem", FOLDERS)
def test_swarm_retro_and_swarm_events_never_disagree_on_a_folder(name, stem):
    k = sr._folder_key(name, TODAY)
    assert (sr.stem_of(k) if k else None) == se.stem_of_brief(f"output/{name}/brief.md", TODAY)


def test_swarm_retro_imports_the_one_folder_parser():
    assert (sr._folder_key, sr.parse_stem, sr.stem_of) == (se.folder_key, se.parse_stem, se.stem_of)
    src = (ROOT / "tools" / "swarm_retro.py").read_text()
    assert not re.search(r"re\.compile\([^)]*overnight", src)


def test_a_four_digit_folder_takes_the_year_of_the_day_given():
    assert se.stem_of_brief("output/swarm-1231/brief.md", date(2027, 1, 2)) == "123126"
    assert se.stem_of_brief("output/swarm-1231/brief.md", date(2026, 12, 31)) == "123126"


# ------------------------------------------------------------------ the launch prompt round trip
def test_section_prompt_is_parsed_back_by_launch_re():
    sec = launch_swarm.Section(id="S12", title="t", moves="speed", owns=None, log_file="log.md",
                               done_when=None, body="", workarounds="w")
    text = launch_swarm.section_prompt(sec, "job-search-70", "output/swarm-120626d/brief.md")
    m = se.LAUNCH_RE.match(text)
    assert m and m.group("section", "org", "brief") == ("S12", "job-search-70", "output/swarm-120626d/brief.md")


# The opening of a real launch prompt, as transcript 004caf83 line 6 carries it (2026-12-03).
REAL = ("You are L4 in the swarm. Org is job-search-70. Read output/swarm-120226/brief.md: the rules, "
        "then section L4. Check in with job-search-70 now.\n\nLOGGING IS MANDATORY. Keep your log current")


def _rec(content, ts="2026-12-03T06:14:28.258Z", sid="sess-1", **kw):
    return {"type": "user", "timestamp": ts, "sessionId": sid, "origin": {"kind": "human"},
            "message": {"role": "user", "content": content}, **kw}


def _transcript(d: Path, name: str, records: list) -> Path:
    p = d / f"{name}.jsonl"
    p.write_text("".join((r if isinstance(r, str) else json.dumps(r)) + "\n" for r in records))
    return p


def _meta(ts="2026-12-03T06:14:20Z"):
    return {"type": "user", "isMeta": True, "timestamp": ts, "message": {"content": "<caveat>"}}


@pytest.mark.parametrize("records,launch", [
    ([_meta(), _rec(REAL)], True),                                                    # the real shape
    ([_rec([{"type": "text", "text": REAL}])], True),                                 # list content
    ([{"type": "summary", "timestamp": "2026-12-03T06:00:00Z"}, _rec(REAL)], True),
    ([_rec(REAL, origin={"kind": "task-notification"}), _rec("hi")], False),          # not typed
    ([_rec(REAL, isSidechain=True), _rec("hi")], False),
    ([_rec(REAL, isCompactSummary=True), _rec("hi")], False),
    ([_rec([{"type": "tool_result", "content": REAL}]), _rec("hi")], False),
    ([_rec("hi"), _rec(REAL)], False),                                                # launch not first
    ([_rec("  " + REAL)], False),
    ([_rec(REAL.replace("then section L4", "then section L5"))], False),              # ids disagree
    ([{"type": "assistant", "timestamp": "2026-12-03T06:00:00Z", "message": {"content": REAL}}], False),
])
def test_backfill_reads_the_first_typed_prompt_only(tmp_path, records, launch):
    proj = tmp_path / "proj"
    proj.mkdir()
    _transcript(proj, "s", records)
    res = se.backfill_launches(tmp_path, date(2026, 12, 1), proj)
    assert (res["transcripts_read"], res["launches_found"], res["not_a_launch"]) == (1, int(launch), int(not launch))
    rows = se.read(tmp_path, "launch")
    assert len(rows) == int(launch)


def test_a_backfill_row_names_its_transcript_line_and_time(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    t = _transcript(proj, "004caf83", [_meta(), {"type": "x"}, "not json", _rec(REAL, sid="004caf83")])
    se.backfill_launches(tmp_path, date(2026, 12, 2), proj)
    (row,) = se.read(tmp_path, "launch")
    assert {k: row[k] for k in ("stem", "section", "session", "source", "transcript", "line", "at_source")} == {
        "stem": "120226", "section": "L4", "session": "004caf83", "source": "backfill",
        "transcript": str(t), "line": 4, "at_source": "2026-12-03T06:14:28.258Z"}
    assert row["prompt_sha"] == se.prompt_sha(REAL)
    assert not {"branch", "rulings", "brief_path", "prompt_path", "opened", "head", "tree"} & set(row)


def test_backfill_session_falls_back_to_the_file_name(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    rec = _rec(REAL)
    del rec["sessionId"]
    _transcript(proj, "abcd", [rec])
    se.backfill_launches(tmp_path, date(2026, 12, 1), proj)
    assert [r["session"] for r in se.read(tmp_path, "launch")] == ["abcd"]


def test_backfill_counts_add_up_lists_unmatched_and_reruns_write_nothing(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    _transcript(proj, "a", [_rec(REAL, sid="a")])
    _transcript(proj, "b", [_rec(REAL.replace("L4", "L5"), sid="b")])
    _transcript(proj, "c", [_rec("just a question", sid="c")])
    _transcript(proj, "d", [_rec(REAL.replace("output/swarm-120226/", "output/plain/"), sid="d")])
    _transcript(proj, "old", [_rec(REAL, ts="2026-11-20T23:59:00Z", sid="old")])
    _transcript(proj, "undated", [{"type": "user", "message": {"content": REAL}}])
    (proj / "notes.txt").write_text(REAL)
    res = se.backfill_launches(tmp_path, date(2026, 11, 21), proj)
    # "undated" is a launch with no timestamp: read, found, skipped (Grok 2596.F2).
    assert (res["transcripts_read"], res["launches_found"], res["not_a_launch"], res["written"]) == (5, 3, 2, 2)
    assert [Path(x["transcript"]).name for x in res["skipped"]] == ["undated.jsonl"]
    assert res["launches_found"] + res["not_a_launch"] == res["transcripts_read"]
    assert [(Path(u["transcript"]).name, u["line"]) for u in res["unmatched"]] == [("d.jsonl", 1)]
    assert "no swarm-/overnight- folder" in res["unmatched"][0]["reason"]
    again = se.backfill_launches(tmp_path, date(2026, 11, 21), proj)
    assert (again["written"], again["already_present"]) == (0, 2) and len(se.read(tmp_path, "launch")) == 2


@pytest.mark.parametrize("since,n", [("2026-12-03", 1), ("2026-12-02", 1), ("2026-12-04", 0)])
def test_backfill_since_is_the_transcripts_local_date(tmp_path, monkeypatch, since, n):
    import time
    monkeypatch.setenv("TZ", "America/Los_Angeles")
    time.tzset()
    proj = tmp_path / "proj"
    proj.mkdir()
    _transcript(proj, "a", [_rec(REAL, ts="2026-12-04T06:14:28Z")])     # 12-03 22:14 local
    try:
        assert se.backfill_launches(tmp_path, date.fromisoformat(since), proj)["transcripts_read"] == n
    finally:
        monkeypatch.undo()
        time.tzset()


def test_backfill_cli_prints_its_counts(tmp_path, capsys):
    proj = tmp_path / "proj"
    proj.mkdir()
    _transcript(proj, "a", [_rec(REAL)])
    assert se.main(["--root", str(tmp_path), "backfill-launches", "--since", "2026-11-21",
                    "--project-dir", str(proj), "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert (out["transcripts_read"], out["launches_found"], out["not_a_launch"]) == (1, 1, 0)
    assert se.main(["--root", str(tmp_path), "read", "--kind", "launch", "--json"]) == 0
    assert [r["section"] for r in json.loads(capsys.readouterr().out)] == ["L4"]


def test_backfill_stamps_a_suffixed_or_capital_folder_with_the_retro_stem(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    _transcript(proj, "a", [_rec(REAL.replace("output/swarm-120226/", "output/Swarm-120226-night/"), sid="a")])
    _transcript(proj, "b", [_rec(REAL.replace("output/swarm-120226/", "output/swarm-1202/"), sid="b")])
    res = se.backfill_launches(tmp_path, date(2026, 12, 1), proj)
    assert (res["launches_found"], res["written"], res["unmatched"]) == (2, 2, [])
    rows = se.read(tmp_path, "launch")
    assert [r["stem"] for r in rows] == ["120226", "120226"]
    assert sr.launched(tmp_path) == {("2026-12-02", "")}


def test_backfill_skips_a_launch_prompt_with_no_timestamp_and_goes_on(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    bad = _rec(REAL, sid="a")
    del bad["timestamp"]
    _transcript(proj, "a", [{"type": "summary", "timestamp": "2026-12-03T06:00:00Z"}, bad])
    _transcript(proj, "b", [_rec(REAL.replace("L4", "L5"), sid="b")])
    res = se.backfill_launches(tmp_path, date(2026, 12, 1), proj)
    assert (res["transcripts_read"], res["launches_found"], res["not_a_launch"], res["written"]) == (2, 2, 0, 1)
    assert res["launches_found"] + res["not_a_launch"] == res["transcripts_read"]
    assert res["skipped"] == [{"transcript": str(proj / "a.jsonl"), "line": 2,
                               "reason": "launch prompt has no timestamp"}]
    assert [r["section"] for r in se.read(tmp_path, "launch")] == ["L5"]
    # A launch seen and not written fails the command, after its counts are printed.
    assert se.main(["--root", str(tmp_path), "backfill-launches", "--since", "2026-12-01",
                    "--project-dir", str(proj), "--json"]) == 1


@pytest.mark.parametrize("head", [
    "not json",                                  # _first_date skips an unparseable line
    {"type": "summary"},                         # and a record with no timestamp
    {"type": "summary", "timestamp": ""},        # or an unreadable one
])
@pytest.mark.parametrize("since,n", [("2026-12-03", 1), ("2026-12-04", 0)])
def test_a_non_launch_transcript_is_dated_by_its_first_readable_timestamp(tmp_path, head, since, n):
    """mutation 9dc76889: _first_date's two `continue`s; dropping either reads a stale or unbound
    record instead of going on to the first timestamp that parses."""
    proj = tmp_path / "proj"
    proj.mkdir()
    t = _transcript(proj, "a", [head, _rec("just a question", ts="2026-12-03T12:00:00Z")])
    assert se._first_date(t) is not None
    res = se.backfill_launches(tmp_path, date.fromisoformat(since), proj)
    assert (res["transcripts_read"], res["not_a_launch"]) == (n, n)


def test_a_non_launch_transcript_with_no_timestamp_is_not_read(tmp_path):
    """mutation 9dc76889: `if d is None and not m: continue` in backfill_launches. An undated
    transcript whose first prompt is no launch is passed over, not counted as read."""
    proj = tmp_path / "proj"
    proj.mkdir()
    _transcript(proj, "a", [{"type": "summary"}, {"type": "user", "message": {"content": "just a question"}}])
    _transcript(proj, "b", [_rec("just a question", sid="b")])
    res = se.backfill_launches(tmp_path, date(2026, 12, 1), proj)
    assert (res["transcripts_read"], res["launches_found"], res["not_a_launch"]) == (1, 0, 1)
    assert res["unmatched"] == [] and res["skipped"] == []


# ------------------------------------------------------------------ the rulings reader
def _commit(repo, msg):
    (repo / "f").write_text(msg)
    _git(repo, "add", "f")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", msg)
    return _git(repo, "rev-parse", "HEAD").stdout.strip()


def test_rulings_reads_every_rulings_line_on_main(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    a = _commit(repo, "land a\n\nRulings: Q121, Q122\n")
    b = _commit(repo, "land b\n\nbody\n\nRulings: Q121\n\n---\nfooter after the description")
    _commit(repo, "no trailer\n\nmentions Q999 in prose\nnot Rulings: Q998 at line start")
    c = _commit(repo, "ff commit\n\nRulings:Q7,Q8")
    _git(repo, "checkout", "-qb", "side")
    _commit(repo, "off main\n\nRulings: Q500")
    _git(repo, "checkout", "-q", "main")
    assert se.rulings(repo) == [
        {"ruling": "Q7", "commits": [c]}, {"ruling": "Q8", "commits": [c]},
        {"ruling": "Q121", "commits": [b, a]}, {"ruling": "Q122", "commits": [a]}]


def test_rulings_of_a_missing_ref_is_an_error(tmp_path, capsys):
    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _commit(repo, "x")
    with pytest.raises(se.EventError):
        se.rulings(repo, "nope")
    assert se.main(["--root", str(repo), "rulings", "--ref", "nope", "--json"]) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "error"


# ------------------------------------------------------------------ the retro Window check (Do 8)
@pytest.mark.parametrize("window,launch_at,ok", [
    ("2026-12-05T08:00:00-08:00 to 2026-12-05T20:00:00-08:00", "2026-12-06T03:00:00+00:00", True),   # ends after
    ("2026-12-05T08:00:00-08:00 to 2026-12-05T20:00:00-08:00 (note)", "2026-12-06T04:00:00+00:00", True),  # equal
    ("2026-12-05T08:00:00-08:00 to 2026-12-05T09:10:00-08:00", "2026-12-06T03:00:00+00:00", False),  # ends before
    (None, "2026-12-06T03:00:00+00:00", False),
    ("<since> to <until>", "2026-12-06T03:00:00+00:00", False),
])
def test_a_retro_window_must_reach_the_last_launch(tmp_path, window, launch_at, ok):
    text = "Swarm: 1205\n" + (f"Window: {window}\n" if window else "")
    se.append(tmp_path, "launch", **{**BACKFILL, "stem": "120526", "at_source": launch_at})
    probs = sr.check_text(text, "1205", tmp_path, tmp_path, ("2026-12-05", ""))
    assert (not any("Window" in p for p in probs)) is ok, probs


def test_a_retro_before_any_launch_event_has_no_window_problem(tmp_path):
    se.append(tmp_path, "gate", stem="120526", via="workflow")         # a gate row is not a launch
    probs = sr.check_text("Swarm: 1205\n", "1205", tmp_path, tmp_path, ("2026-12-05", ""))
    assert not any("Window" in p for p in probs)


def test_the_last_launch_is_the_newest_of_the_swarms_own(tmp_path):
    se.append(tmp_path, "launch", **{**BACKFILL, "stem": "120526", "at_source": "2026-12-05T10:00:00Z"})
    se.append(tmp_path, "launch", **{**BACKFILL, "stem": "120526", "section": "S2", "at_source": "2026-12-05T12:00:00Z"})
    se.append(tmp_path, "launch", **{**BACKFILL, "stem": "120626", "at_source": "2026-12-06T12:00:00Z"})
    se.append(tmp_path, "launch", **{**LAUNCH, "stem": "120526", "section": "S3"})    # at = now
    got = sr.last_launch(tmp_path, ("2026-12-05", ""))
    assert got is not None and got.year >= 2026 and got > sr.record_time("2026-12-06T12:00:00Z")
    assert sr.last_launch(tmp_path, ("2026-12-04", "")) is None


# ------------------------------------------------------------------ mutation-found rows (e619e452)
def test_unreadable_lines_and_timestamps_before_the_prompt_are_skipped(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    _transcript(proj, "a", ["not json", {"type": "x", "timestamp": "garbage"}, {"type": "x"},
                            _rec(REAL, sid="a")])
    res = se.backfill_launches(tmp_path, date(2026, 12, 1), proj)
    assert (res["transcripts_read"], res["launches_found"]) == (1, 1)
    assert [r["line"] for r in se.read(tmp_path, "launch")] == [4]


def test_two_transcripts_with_one_session_write_one_row(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    _transcript(proj, "a", [_rec(REAL, sid="same")])
    _transcript(proj, "b", [_rec(REAL, sid="same")])
    res = se.backfill_launches(tmp_path, date(2026, 12, 1), proj)
    assert (res["launches_found"], res["written"], res["already_present"]) == (2, 1, 1)


def test_backfill_defaults_to_the_main_checkouts_transcript_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    import hook_runtime
    proj = hook_runtime.claude_project_dir(root)
    proj.mkdir(parents=True)
    _transcript(proj, "a", [_rec(REAL)])
    res = se.backfill_launches(root, date(2026, 12, 1))
    assert res["project_dirs"] == [str(proj)] and res["launches_found"] == 1


def test_backfill_default_reads_every_project_folder_of_this_repo(tmp_path, monkeypatch):
    """Grok 2596.F1: a launch whose transcript sits in a linked worktree's project folder is
    read by default; the folders come from ask_capture.default_transcript_dirs, the one lister."""
    import ask_capture
    main_dir, wt_dir = tmp_path / "main", tmp_path / "wt"
    main_dir.mkdir()
    wt_dir.mkdir()
    _transcript(main_dir, "a", [_rec(REAL, sid="a")])
    _transcript(wt_dir, "b", [_rec(REAL.replace("L4", "L5"), sid="b")])
    seen = []
    monkeypatch.setattr(ask_capture, "default_transcript_dirs", lambda root: seen.append(root) or [main_dir, wt_dir])
    res = se.backfill_launches(tmp_path, date(2026, 12, 1))
    assert seen == [tmp_path]
    assert res["project_dirs"] == [str(main_dir), str(wt_dir)]
    assert sorted(r["section"] for r in se.read(tmp_path, "launch")) == ["L4", "L5"]


def test_a_launch_is_dated_by_its_own_prompt_not_the_files_first_record(tmp_path):
    """Grok 2596.F2 (1 of 2): a summary dated before --since does not hide a later launch."""
    proj = tmp_path / "proj"
    proj.mkdir()
    _transcript(proj, "a", [{"type": "summary", "timestamp": "2026-11-20T00:00:00Z"}, _rec(REAL, sid="a")])
    _transcript(proj, "old", [_rec(REAL.replace("L4", "L6"), ts="2026-11-20T01:00:00Z", sid="old")])
    res = se.backfill_launches(tmp_path, date(2026, 12, 1), proj)
    assert (res["transcripts_read"], res["launches_found"], res["not_a_launch"], res["written"]) == (1, 1, 0, 1)
    assert [r["section"] for r in se.read(tmp_path, "launch")] == ["L4"]


def test_a_launch_in_a_file_with_no_timestamp_is_skipped_and_fails(tmp_path):
    """Grok 2596.F2 (2 of 2): no usable timestamp anywhere in the file still reaches skipped."""
    proj = tmp_path / "proj"
    proj.mkdir()
    bad = _rec(REAL, sid="a")
    bad["timestamp"] = "not a time"
    _transcript(proj, "a", [bad])
    res = se.backfill_launches(tmp_path, date(2026, 12, 1), proj)
    assert (res["transcripts_read"], res["launches_found"], res["not_a_launch"], res["written"]) == (1, 1, 0, 0)
    assert res["launches_found"] + res["not_a_launch"] == res["transcripts_read"]
    assert [s["reason"] for s in res["skipped"]] == ["launch prompt has no timestamp"]
    assert se.main(["--root", str(tmp_path), "backfill-launches", "--since", "2026-12-01",
                    "--project-dir", str(proj), "--json"]) == 1


def test_read_prints_one_row_per_line_or_one_json_list(tmp_path, capsys):
    a = se.append(tmp_path, "gate", stem="1", via="w")
    b = se.append(tmp_path, "gate", stem="2", via="w")
    assert se.main(["--root", str(tmp_path), "read"]) == 0
    assert capsys.readouterr().out == json.dumps(a) + "\n" + json.dumps(b) + "\n"
    assert se.main(["--root", str(tmp_path), "read", "--json"]) == 0
    assert capsys.readouterr().out == json.dumps([a, b]) + "\n"


def test_rulings_prints_rows_as_lines_or_indented_json(tmp_path, capsys):
    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    a = _commit(repo, "x\n\nRulings: Q1")
    want = [{"ruling": "Q1", "commits": [a]}]
    assert se.main(["--root", str(repo), "rulings"]) == 0
    assert capsys.readouterr().out == json.dumps(want[0]) + "\n"
    assert se.main(["--root", str(repo), "rulings", "--json"]) == 0
    assert capsys.readouterr().out == json.dumps(want, indent=1) + "\n"


def test_the_script_runs_as_a_command_from_anywhere(tmp_path):
    """The module puts its own folder on sys.path, so it runs with no PYTHONPATH from any cwd."""
    import os
    se.append(tmp_path, "gate", stem="1", via="w")
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "swarm_events.py"), "--root", str(tmp_path),
                        "read", "--json"], cwd=tmp_path, capture_output=True, text=True, timeout=60, env=env)
    assert r.returncode == 0 and [x["stem"] for x in json.loads(r.stdout)] == ["1"], r.stderr


def test_imports_as_a_package_member_from_the_repo_root():
    """`import tools.swarm_events` from the root finds inbox_lock and vault_paths: the module puts
    its own folder on sys.path (the mutation survivor at the sys.path line, d236281d)."""
    import os
    r = subprocess.run([sys.executable, "-c", "import tools.swarm_events as m; print(m.EVENTS)"],
                       cwd=ROOT, capture_output=True, text=True, timeout=60,
                       env={k: v for k, v in os.environ.items() if k != "PYTHONPATH"})
    assert r.returncode == 0 and r.stdout.strip() == "output/swarm-events.jsonl", r.stderr
