"""Tests for tools/launch_swarm.py --frame: sections derived from a frame.yaml, launched only after a
Codex and a Grok review of the frame's exact text, and, outside --dry-run, only on an owner RULING
that resolves to a `RULING Q<n> |` line in data/workstreams/*.md.

Design: data/workstreams/analysis-method.md 2026-12-14 14:46 and 14:59 (owner rulings); swarm-121426
brief section S5; org ruling on --owner-yes (2026-12-14 17:3x). Every frame, org and ruling here is
a placeholder. Derivation itself is tested in tests/scripts/test_frame_sections.py; here it is
replaced by fixed results so each row tests the launcher.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import frame_sections as fs  # noqa: E402
import launch_swarm as ls  # noqa: E402
import swarm_events  # noqa: E402

FRAME_TEXT = "schema_version: 3\nengagement: placeholder-exercise\nunknowns: {}\n"
LOG = "data/workstreams/placeholder.md"


def res(rule, state, offenders=()):
    return {"rule": rule, "state": state, "detail": f"{rule} {state}", "offenders": list(offenders)}


DEFAULT_RESULTS = [res("F1a", "PASS"), res("F8b", "CANNOT_RUN"), res("F9", "CANNOT_RUN"),
                   res("F14", "CANNOT_RUN"), res("F15", "CANNOT_RUN")]
DEFAULT_FRAME = {"elements": [], "unknowns": {
    "q1": {"text": "which band first?", "disposition": "question", "owner": "Owner Name"},
    "a1": {"text": "rates hold", "disposition": "assumption", "owner": "claude", "basis": "b", "sensitivity": "s"},
    "d1": {"text": "the vendor file", "disposition": "data_request", "owner": "Owner Name", "due": "2026-01-02"}}}


@pytest.fixture
def repo(tmp_path, monkeypatch):
    (tmp_path / "output" / "swarm-010126" / "prompts").mkdir(parents=True)
    (tmp_path / "output" / "placeholder").mkdir(parents=True)
    (tmp_path / "output" / "placeholder" / "frame.yaml").write_text(FRAME_TEXT)
    ws = tmp_path / "data" / "workstreams"
    ws.mkdir(parents=True)
    (ws / "placeholder.md").write_text("# placeholder\n\nRULING Q900 | option: a | reason: launch the frame\n"
                                       "```\nRULING Q901 | option: a | inside a fence\n```\n")
    monkeypatch.setattr(ls, "retro_problems", lambda brief, root: [])
    monkeypatch.setattr(ls, "lesson_problems", lambda brief, root: [])
    monkeypatch.setattr(ls, "unowned_security_problems", lambda text, root: [])
    monkeypatch.setattr(ls, "pause", lambda s: None)
    set_results(monkeypatch, DEFAULT_RESULTS, DEFAULT_FRAME)
    return tmp_path


def set_results(monkeypatch, results, frame=None):
    frame = frame if frame is not None else {"elements": [], "unknowns": {}}
    monkeypatch.setattr(ls.frame_sections, "derive_file",
                        lambda path, deck_sections_launched=0, schema=None:
                        fs.derive(frame, results, deck_sections_launched))


@pytest.fixture
def opened(monkeypatch):
    out = []
    monkeypatch.setattr(ls, "open_window", lambda cmd: out.append(cmd))
    return out


def frame_path(repo: Path) -> Path:
    return repo / "output" / "placeholder" / "frame.yaml"


def add_row(repo: Path, text: str, model: str, family: str, start="===FRAME START===",
            end="===FRAME END===", ask=None, target=None, **extra) -> int:
    """A ledger row. Its target opens with the frame review ask the printed command uses, unless
    `ask` or a whole `target` is given."""
    f = repo / "tools" / ".cross-model-ledger.jsonl"
    f.parent.mkdir(parents=True, exist_ok=True)
    ask = ls.FRAME_REVIEW_ASK if ask is None else ask
    row = {"recorded": "2026-01-01T00:00:00+00:00", "target": target or f"{ask} {start}{text}{end}",
           "paths": [], "findings": [], "waived": False, "model": model, "family": family, "rc": 0,
           "report_written": True, "verified": True, "tree": None}
    row.update(extra)
    with f.open("a") as fh:
        fh.write(json.dumps(row) + "\n")
    return len([ln for ln in f.read_text().splitlines() if ln.strip()])


def reviewed(repo: Path, text: str = FRAME_TEXT) -> None:
    add_row(repo, text, "codex", "openai")
    add_row(repo, text, "grok", "xai")


def run(repo: Path, *extra, dry=True, owner_yes=None, log=LOG, run_dir="output/swarm-010126"):
    argv = ["--frame", str(frame_path(repo)), "--org", "proj-org", "--repo", str(repo)]
    if run_dir is not None:
        argv += ["--run", str(repo / run_dir)]
    if log is not None:
        argv += ["--log-file", log]
    if dry:
        argv.append("--dry-run")
    if owner_yes:
        argv += ["--owner-yes", owner_yes]
    return ls.main(argv + list(extra))


def plans(repo: Path) -> list:
    return sorted((repo / "output" / "swarm-010126").glob("frame-plan-*.md"))


# ------------------------------------------------------------------ what a dry run prints
def test_a_reviewed_dry_run_prints_sections_waiting_and_queue_items(repo, opened, capsys):
    reviewed(repo)
    assert run(repo) == 0
    out = capsys.readouterr().out
    for want in ("S1", "F8b", "S2", "F14", "S3", "F15", "waiting: F9", "decision queue: q1",
                 "waiting on Owner Name: d1", "assumptions (open nothing): a1"):
        assert want in out, want
    assert "F1a" not in out
    assert opened == []


def test_a_dry_run_writes_the_plan_and_one_prompt_per_section(repo, opened):
    reviewed(repo)
    assert run(repo) == 0
    assert len(plans(repo)) == 1
    prompts = sorted((repo / "output" / "swarm-010126" / "prompts").glob("S*.txt"))
    assert [p.name.split("-")[0] for p in prompts] == ["S1", "S2", "S3"]


def test_the_prompt_starts_with_the_launch_sentence_naming_the_plan(repo, opened):
    reviewed(repo)
    run(repo)
    p = sorted((repo / "output" / "swarm-010126" / "prompts").glob("S1-*.txt"))[0].read_text()
    m = swarm_events.LAUNCH_RE.match(p)
    assert m and m.group("section") == "S1" and m.group("org") == "proj-org"
    assert m.group("brief").endswith(plans(repo)[0].name)
    assert LOG in p and ls.LOGGING_BLOCK_MARK in p


# ------------------------------------------------------------------ the plan file
def test_the_plan_carries_the_frame_rule_subset_verbatim(repo, opened):
    reviewed(repo)
    run(repo)
    plan = plans(repo)[0].read_text()
    rules = ls._rule_lines(plan)
    template = ls._rule_lines(ls.TEMPLATE.read_text())
    assert sorted(rules) == list(ls.FRAME_RULES)
    assert all(rules[n] == template[n] for n in ls.FRAME_RULES)


@pytest.mark.parametrize("n", [4, 5, 10, 14, 16, 17])
def test_the_code_rules_are_left_out(n):
    assert n not in ls.FRAME_RULES


def test_the_plan_sections_parse_as_brief_sections(repo, opened):
    reviewed(repo)
    run(repo)
    b = ls.parse_brief(plans(repo)[0].read_text())
    assert [s.id for s in b.sections] == ["S1", "S2", "S3"]
    assert all(s.log_file == LOG and s.owns and s.done_when for s in b.sections)
    deck = [s.id for s in b.sections if ls._field(s.body, ls.TOUCHES_DECK_FIELD) == "yes"]
    assert deck == ["S3"]


def test_no_section_owns_the_frame_or_a_deck_file(repo, opened):
    reviewed(repo)
    run(repo)
    for s in ls.parse_brief(plans(repo)[0].read_text()).sections:
        assert all(p.endswith("-scratch/") for p in ls.owned_paths(s.owns)), s.owns


# ------------------------------------------------------------------ the frame-content review gate
@pytest.mark.parametrize("rows,missing", [
    ([], ["codex", "grok"]),
    ([("codex", "openai")], ["grok"]),
    ([("grok", "xai")], ["codex"]),
])
def test_both_frame_reviews_are_required(repo, opened, capsys, rows, missing):
    for m, f in rows:
        add_row(repo, FRAME_TEXT, m, f)
    assert run(repo) == 2
    err = capsys.readouterr().err
    for m in missing:
        assert f"no {m} review" in err
    assert opened == [] and plans(repo) == []


def test_a_review_of_an_earlier_frame_text_does_not_count(repo, opened, capsys):
    reviewed(repo, FRAME_TEXT + "version: 1\n")
    assert run(repo) == 2


def test_a_review_framed_as_a_brief_does_not_cover_a_frame(repo, opened):
    add_row(repo, FRAME_TEXT, "codex", "openai", "===BRIEF START===", "===BRIEF END===")
    add_row(repo, FRAME_TEXT, "grok", "xai", "===BRIEF START===", "===BRIEF END===")
    assert run(repo) == 2


_FRAMED = f"===FRAME START==={FRAME_TEXT}===FRAME END==="


@pytest.mark.parametrize("target", [
    # a brief review whose brief quotes the current frame between FRAME markers
    f"{ls.REVIEW_ASK} ===BRIEF START===# Brief\n{_FRAMED}\n===BRIEF END===",
    # FRAME markers with no frame review ask
    f"Frame review. {_FRAMED}",
    # the frame review ask, but the target also carries a brief block
    f"{ls.FRAME_REVIEW_ASK} {_FRAMED} ===BRIEF START===x===BRIEF END===",
    # the ask with only one BRIEF marker, start or end
    f"{ls.FRAME_REVIEW_ASK} ===BRIEF START=== {_FRAMED}",
    f"{ls.FRAME_REVIEW_ASK} {_FRAMED} ===BRIEF END===",
    # the ask not at the start of the target
    f"Plan review. {ls.FRAME_REVIEW_ASK} {_FRAMED}",
], ids=["brief-quotes-frame", "no-ask", "ask-plus-brief-block", "ask-plus-brief-start",
        "ask-plus-brief-end", "ask-not-first"])
def test_only_a_frame_review_ask_with_no_brief_marker_covers_a_frame(repo, opened, capsys, target):
    add_row(repo, FRAME_TEXT, "codex", "openai", target=target)
    add_row(repo, FRAME_TEXT, "grok", "xai", target=target)
    assert run(repo) == 2
    err = capsys.readouterr().err
    assert "no codex review" in err and "no grok review" in err


def test_a_frame_review_row_with_the_bar_appended_still_covers(repo, opened):
    target = f"{ls.FRAME_REVIEW_ASK} {_FRAMED}\n\nBAR (threat model): x"
    add_row(repo, FRAME_TEXT, "codex", "openai", target=target)
    add_row(repo, FRAME_TEXT, "grok", "xai", target=target)
    assert run(repo) == 0


def test_brief_mode_still_counts_a_brief_row_without_the_ask(tmp_path):
    text = "# Brief\nbody\n"
    f = tmp_path / "tools" / ".cross-model-ledger.jsonl"
    f.parent.mkdir(parents=True)
    for model, fam in (("codex", "openai"), ("grok", "xai")):
        f.open("a").write(json.dumps({"recorded": "2026-01-01T00:00:00+00:00",
                                      "target": f"Plan review. ===BRIEF START==={text}===BRIEF END===",
                                      "paths": [], "findings": [], "waived": False, "model": model,
                                      "family": fam, "rc": 0, "report_written": True, "verified": True,
                                      "tree": None}) + "\n")
    assert ls.review_check(text, tmp_path) == []


def test_an_open_finding_on_a_frame_review_refuses(repo, opened, capsys):
    add_row(repo, FRAME_TEXT, "codex", "openai", findings=[{"id": "F1", "severity": "P1", "summary": "x"}])
    add_row(repo, FRAME_TEXT, "grok", "xai")
    assert run(repo) == 2
    assert "open finding 1.F1" in capsys.readouterr().err


def test_a_waived_frame_review_does_not_count(repo, opened):
    add_row(repo, FRAME_TEXT, "codex", "openai", waived=True)
    add_row(repo, FRAME_TEXT, "grok", "xai")
    assert run(repo) == 2


def test_the_refusal_prints_the_frame_review_command(repo, opened, capsys):
    run(repo)
    err = capsys.readouterr().err
    assert "===FRAME START===$(cat" in err and "===FRAME END===" in err


def test_the_printed_frame_review_command_frames_what_the_check_reads():
    cmd = ls.frame_review_command("x/frame.yaml", "codex")
    assert ls.FRAME_REVIEW_RE.search(cmd.replace("$(cat x/frame.yaml)", FRAME_TEXT)).group(1) == FRAME_TEXT


def test_the_printed_frame_review_command_writes_a_target_frame_mode_counts():
    cmd = ls.frame_review_command("x/frame.yaml", "codex")
    target = cmd.split('--target "', 1)[1].rsplit('"', 1)[0].replace("$(cat x/frame.yaml)", FRAME_TEXT)
    assert ls.frame_reviews({"target": target}, ls.FRAME_REVIEW_RE) == [FRAME_TEXT.strip()]


# ------------------------------------------------------------------ derivation refusals
def test_a_cut_surface_naming_a_deck_path_refuses(repo, opened, capsys, monkeypatch):
    reviewed(repo)
    set_results(monkeypatch, [res("F1b", "FAIL", ["e1"])],
                {"elements": [{"id": "e1", "name_surface": "deck.html"}], "unknowns": {}})
    assert run(repo) == 2
    assert "deck path" in capsys.readouterr().err and plans(repo) == []


def test_a_second_deck_section_in_the_same_run_refuses(repo, opened, capsys):
    reviewed(repo)
    assert run(repo, dry=False, owner_yes="Q900") == 0      # S3 touches the deck, launched
    assert run(repo) == 2
    assert "one deck-touching section per run" in capsys.readouterr().err
    assert len(plans(repo)) == 1


def test_a_dry_run_does_not_use_the_runs_deck_slot(repo, opened):
    """Grok r1 F2 (P0): dry run then launch is the intended order; the dry run's plan is no
    launch, so the real launch that follows in the same run folder opens every section."""
    reviewed(repo)
    assert run(repo) == 0 and len(plans(repo)) == 1
    assert run(repo, dry=False, owner_yes="Q900") == 0
    assert len(opened) == 3


def test_a_launch_event_for_a_section_that_does_not_touch_the_deck_leaves_the_slot(repo, opened, monkeypatch):
    reviewed(repo)
    set_results(monkeypatch, [res("F14", "CANNOT_RUN")])
    assert run(repo, dry=False, owner_yes="Q900") == 0
    set_results(monkeypatch, [res("F15", "CANNOT_RUN")])
    assert run(repo, dry=False, owner_yes="Q900") == 0
    assert len(opened) == 2


def _launch_row(repo: Path, **fields) -> None:
    base = dict(stem="010126", section="S1", session="00000000-0000-0000-0000-000000000000",
                prompt_sha="0" * 64, source="launch", branch="none", prompt_path="x.txt",
                rulings=["Q900"], opened=True)
    base.update(fields)
    swarm_events.append(repo, "launch", **base)


def test_a_launch_row_whose_plan_was_deleted_is_skipped_not_fatal(repo, opened):
    reviewed(repo)
    _launch_row(repo, brief_path="output/swarm-010126/frame-plan-20260101T000000-gone.md")
    assert run(repo, dry=False, owner_yes="Q900") == 0
    assert len(opened) == 3


@pytest.mark.parametrize("brief_path", [None, ""])
def test_a_launch_row_with_no_brief_path_is_skipped_not_fatal(repo, opened, brief_path):
    """The writer requires brief_path (no real launch row lacks one, 2026-12-15), but the
    reader returns a hand-edited row as it is; the deck count must skip it, not crash the launch."""
    reviewed(repo)
    ev = repo / "output" / "swarm-events.jsonl"
    with ev.open("a") as fh:
        fh.write(json.dumps({"kind": "launch", "stem": "010126", "section": "S3",
                             "brief_path": brief_path}) + "\n")
    assert run(repo, dry=False, owner_yes="Q900") == 0
    assert len(opened) == 3


def test_a_deck_launch_in_another_run_folder_leaves_this_runs_slot(repo, opened):
    reviewed(repo)
    (repo / "output" / "swarm-010226").mkdir()
    assert run(repo, dry=False, owner_yes="Q900", run_dir="output/swarm-010226") == 0
    assert run(repo, dry=False, owner_yes="Q900") == 0
    assert len(opened) == 6


@pytest.mark.parametrize("old,new", [
    ("Organizer: **alpha**\n", "Organizer: **beta**\n"),
    ("Org address: alpha [abc123]\n", "Org address: beta [def456]\n"),
])
def test_a_frame_edit_on_an_organizer_or_org_address_line_voids_its_reviews(repo, opened, capsys, old, new):
    """Codex r1 F1 (P0): brief mode blanks the org's name on these lines; frame mode compares the
    frame's exact stripped text, so an edit there is an edit."""
    reviewed(repo, FRAME_TEXT + old)
    frame_path(repo).write_text(FRAME_TEXT + new)
    assert run(repo) == 2
    assert "no codex review" in capsys.readouterr().err


def test_a_run_without_an_earlier_deck_section_allows_one(repo, opened, monkeypatch):
    reviewed(repo)
    set_results(monkeypatch, [res("F14", "CANNOT_RUN")])
    assert run(repo) == 0
    set_results(monkeypatch, [res("F15", "CANNOT_RUN")])
    assert run(repo) == 0


def test_a_frame_that_opens_no_section_launches_nothing(repo, opened, capsys, monkeypatch):
    reviewed(repo)
    set_results(monkeypatch, [res("F1a", "PASS"), res("F9", "CANNOT_RUN")])
    assert run(repo) == 0
    assert "no section" in capsys.readouterr().out and opened == []


# ------------------------------------------------------------------ the owner's yes
@pytest.mark.parametrize("dry,owner_yes,code,windows", [
    (True, None, 0, 0),           # --dry-run without the flag passes
    (False, None, 2, 0),          # a launch without the flag refuses
    (False, "Q999", 2, 0),        # well-formed, no matching line: refuse
    (False, "Q901", 2, 0),        # the only matching line is inside a code fence: refuse
    (False, "approve", 2, 0),     # not an id
    (False, "Q900", 0, 3),        # a matching RULING line: launch
    (True, "Q999", 2, 0),         # a flag given on a dry run is still checked
])
def test_owner_yes_must_resolve_to_a_ruling_line(repo, opened, dry, owner_yes, code, windows):
    reviewed(repo)
    assert run(repo, dry=dry, owner_yes=owner_yes) == code
    assert len(opened) == windows


def test_a_launch_writes_one_event_per_section_stamped_with_the_ruling(repo, opened):
    reviewed(repo)
    assert run(repo, dry=False, owner_yes="Q900") == 0
    rows = [json.loads(x) for x in (repo / "output" / "swarm-events.jsonl").read_text().splitlines()]
    assert [r["section"] for r in rows] == ["S1", "S2", "S3"]
    assert all(r["rulings"] == ["Q900"] and r["branch"] == "none" and r["stem"] == "010126" for r in rows)
    assert all(r["brief_path"].startswith("output/swarm-010126/frame-plan-") for r in rows)


def test_a_dry_run_writes_no_event(repo, opened):
    reviewed(repo)
    run(repo)
    assert not (repo / "output" / "swarm-events.jsonl").exists()


# ------------------------------------------------------------------ launch-level gates, shared with brief mode
@pytest.mark.parametrize("gate", ["retro_problems", "lesson_problems", "unowned_security_problems"])
def test_each_launch_gate_refuses_a_frame_launch_and_leaves_no_plan(repo, opened, monkeypatch, gate, capsys):
    reviewed(repo)
    monkeypatch.setattr(ls, gate, lambda *a: [f"{gate} said no"])
    assert run(repo) == 2
    assert f"{gate} said no" in capsys.readouterr().err
    assert plans(repo) == [] and opened == []


# ------------------------------------------------------------------ arguments
@pytest.mark.parametrize("run_dir", ["output/placeholder", "output/swarm-notadate", "output/swarm-020226"])
def test_the_run_folder_must_be_an_existing_swarm_folder(repo, opened, run_dir):
    reviewed(repo)
    if run_dir != "output/swarm-020226":
        (repo / run_dir).mkdir(parents=True, exist_ok=True)     # exists, but is no swarm folder
    assert run(repo, run_dir=run_dir) == 2


def test_frame_mode_needs_a_run_folder_and_a_log_file(repo, opened):
    reviewed(repo)
    assert run(repo, run_dir=None) == 2
    assert run(repo, log=None) == 2


def test_a_brief_and_a_frame_together_refuse(repo, opened):
    reviewed(repo)
    with pytest.raises(SystemExit):
        ls.main(["brief.md", "--frame", str(frame_path(repo)), "--org", "proj-org"])


def test_neither_a_brief_nor_a_frame_refuses():
    with pytest.raises(SystemExit):
        ls.main(["--org", "proj-org"])


# ------------------------------------------------------------------ rows added before the mutation run
def test_a_missing_frame_file_refuses(repo, opened, capsys):
    frame_path(repo).unlink()
    assert run(repo) == 2
    assert "is not a file" in capsys.readouterr().err


def test_a_window_that_fails_to_open_is_logged_and_the_rest_still_open(repo, monkeypatch, capsys):
    reviewed(repo)
    calls = []

    def flaky(cmd):
        calls.append(cmd)
        if len(calls) == 1:
            raise RuntimeError("no terminal")
    monkeypatch.setattr(ls, "open_window", flaky)
    assert run(repo, dry=False, owner_yes="Q900") == 0
    assert len(calls) == 3 and "S1 did not open" in capsys.readouterr().err
    rows = [json.loads(x) for x in (repo / "output" / "swarm-events.jsonl").read_text().splitlines()]
    assert [r["opened"] for r in rows] == [False, True, True]


def test_the_plan_records_the_ruling_waiting_queue_and_assumptions(repo, opened):
    reviewed(repo)
    assert run(repo, dry=False, owner_yes="Q900") == 0
    plan = plans(repo)[0].read_text()
    for want in ("Organizer: **proj-org**", "Owner yes: RULING Q900", "- F9:", "- q1 (Owner Name):",
                 "- d1 (Owner Name):", "- a1:", "frame_write.py --json", "reports F8b PASS"):
        assert want in plan, want


def test_a_dry_run_plan_says_no_ruling(repo, opened):
    reviewed(repo)
    run(repo)
    assert "Owner yes: none (dry run)" in plans(repo)[0].read_text()


def test_a_data_request_section_is_done_when_the_frame_records_it(repo, opened, monkeypatch):
    reviewed(repo)
    set_results(monkeypatch, [], {"unknowns": {"u1": {"text": "t", "disposition": "data_request",
                                                      "owner": "claude"}}})
    assert run(repo) == 0
    assert "the frame records what data request u1 found" in plans(repo)[0].read_text()


def test_the_launch_writes_the_org_cron_once(repo, opened):
    reviewed(repo)
    run(repo)
    cron = repo / "output" / "swarm-010126" / "prompts" / ls.ORG_CRON_FILE
    assert cron.exists() and "frame-plan-" in cron.read_text()


def test_dry_run_prints_each_window_command(repo, opened, capsys):
    reviewed(repo)
    run(repo)
    assert capsys.readouterr().out.count("[dry-run] S") == 3


def test_a_surface_list_is_printed(repo, opened, capsys, monkeypatch):
    reviewed(repo)
    set_results(monkeypatch, [res("F1b", "FAIL", ["e1"])],
                {"elements": [{"id": "e1", "name_surface": "slide-7"}], "unknowns": {}})
    assert run(repo) == 0
    assert "surfaces slide-7" in capsys.readouterr().out


# ------------------------------------------------------------------ rows for the 9 survivors of the 08d64b32 run
@pytest.mark.parametrize("noun,placeholder", [("brief", "<brief.md>"), ("frame", "<frame>")])
def test_a_review_command_with_no_path_names_a_placeholder_for_its_noun(tmp_path, noun, placeholder):
    probs = ls.review_check("text with no review", tmp_path, None, ls.FRAME_REVIEW_RE, noun,
                            lambda path, model, root=None: f"REVIEW {path} WITH {model}")
    cmds = [p for p in probs if "REVIEW " in p]
    assert cmds and all(f"REVIEW {placeholder} WITH" in p for p in cmds)


def test_a_malformed_owner_yes_is_named_as_not_a_ruling_id(repo, opened, capsys):
    reviewed(repo)
    assert run(repo, dry=False, owner_yes="approve") == 2
    assert "'approve' is not a RULING id" in capsys.readouterr().err


def test_the_plan_carries_the_template_workarounds_field(repo, opened):
    want = ls._field(ls.TEMPLATE.read_text(), "Workarounds")
    assert want and ls._workarounds() == want
    reviewed(repo)
    run(repo)
    assert f"- **Workarounds:** {want}" in plans(repo)[0].read_text()


def test_a_refusal_starts_with_the_frame_refusal_line(repo, opened, capsys):
    assert run(repo) == 2                                   # no review rows
    assert capsys.readouterr().err.startswith("launch_swarm: refusing to launch from the frame:\n")


def test_a_brief_and_a_frame_together_say_which_to_drop(repo, opened, capsys):
    with pytest.raises(SystemExit) as e:
        ls.main(
            ["brief.md", "--frame", str(frame_path(repo)), "--org", "proj-org", "--repo", str(repo)])
    assert e.value.code == 2
    assert "give a brief or --frame, not both" in capsys.readouterr().err


@pytest.mark.parametrize("frame,shown", [
    ({"elements": [], "unknowns": {}}, False),
    ({"elements": [], "unknowns": {"a1": {"text": "rates hold", "disposition": "assumption"}}}, True),
])
def test_the_assumptions_line_prints_only_when_there_are_assumptions(repo, opened, capsys, monkeypatch,
                                                                    frame, shown):
    reviewed(repo)
    set_results(monkeypatch, [res("F8b", "CANNOT_RUN")], frame)
    assert run(repo) == 0
    assert ("assumptions (open nothing)" in capsys.readouterr().out) is shown


def test_a_run_folder_without_a_prompts_folder_gets_one(repo, opened):
    (repo / "output" / "swarm-010126" / "prompts").rmdir()
    reviewed(repo)
    assert run(repo) == 0
    assert sorted((repo / "output" / "swarm-010126" / "prompts").glob("S*.txt"))


def test_a_launch_prints_each_opened_section_and_waits_between_windows(repo, opened, capsys, monkeypatch):
    sleeps = []
    monkeypatch.setattr(ls, "pause", lambda s: sleeps.append(s))
    reviewed(repo)
    assert run(repo, dry=False, owner_yes="Q900") == 0
    out = capsys.readouterr().out
    assert [ln for ln in out.splitlines() if ln.startswith("opened ")] == ["opened S1", "opened S2", "opened S3"]
    assert sleeps == [2, 2, 2]


@pytest.mark.parametrize("dry", [True, False])
def test_only_a_real_frame_launch_archives_the_log(repo, opened, monkeypatch, dry):
    reviewed(repo)
    ruling = repo / "data" / "workstreams" / "rulings.md"
    ruling.parent.mkdir(parents=True, exist_ok=True)
    ruling.write_text("RULING Q901 | option yes\n")
    calls = []
    monkeypatch.setattr(ls, "archive_log", calls.append)
    monkeypatch.setattr(ls, "pause", lambda s: None)
    assert run(repo, dry=dry, owner_yes="Q901") == 0
    assert calls == ([] if dry else [repo.resolve()])
