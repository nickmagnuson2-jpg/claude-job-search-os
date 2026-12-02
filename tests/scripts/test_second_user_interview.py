"""A second user's interview loop (/prep-interview, /debrief) runs on her own clone.

Each test pins one row of output/swarm-112926b/second-user-audit.md (SU-15 to SU-18,
SU-24) or a same-class finding (SI-A, SI-B). The owner's own coaching files and goals are
gitignored, so a fresh clone has none of them; the skills must either seed generic copies
from examples/ or say plainly that a file is optional.
"""
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DEBRIEF = REPO / ".claude" / "skills" / "debrief" / "SKILL.md"
PREP = REPO / ".claude" / "skills" / "prep-interview" / "SKILL.md"
SEED = REPO / "examples" / "coaching"
sys.path.insert(0, str(REPO / "tools"))


def _text(p):
    return p.read_text(encoding="utf-8")


def _body(p):
    """The skill text after its frontmatter (allowed-tools also names commands)."""
    t = _text(p)
    return t.split("\n---\n", 1)[1] if t.startswith("---\n") else t


# --- SU-15: the coaching files /debrief must read ship as generic seeds -------------------

DEBRIEF_LEDGERS = ["debrief-rubric.md", "hypotheses.md", "anti-pattern-tracker.md",
                   "progress/_summary.md"]


def test_every_coaching_file_debrief_reads_is_seeded_in_examples():
    named = set(re.findall(r"`coaching/([\w./-]+\.md)`", _text(DEBRIEF)))
    named = {n for n in named if "<" not in n}
    for rel in DEBRIEF_LEDGERS:
        assert rel in named or rel.split("/")[-1] in {n.split("/")[-1] for n in named}
        assert (SEED / rel).is_file(), f"examples/coaching/{rel} missing"


def test_debrief_seeds_coaching_without_clobbering():
    t = _text(DEBRIEF)
    assert "cp -Rn examples/coaching/. coaching/" in t
    # The seed step comes before the first step that writes coaching/progress/.
    assert t.index("cp -Rn examples/coaching/. coaching/") < t.index("### Step 0.5")


def test_the_seed_copy_never_overwrites_an_existing_file(tmp_path):
    """The command the skill gives is the one tested: an owner's own rubric survives it."""
    (tmp_path / "examples").mkdir()
    subprocess.run(["cp", "-R", str(SEED), str(tmp_path / "examples" / "coaching")], check=True)
    (tmp_path / "coaching").mkdir()
    (tmp_path / "coaching" / "debrief-rubric.md").write_text("OWN RUBRIC\n")
    subprocess.run("cp -Rn examples/coaching/. coaching/", shell=True, cwd=tmp_path)
    assert (tmp_path / "coaching" / "debrief-rubric.md").read_text() == "OWN RUBRIC\n"
    assert (tmp_path / "coaching" / "progress" / "_summary.md").is_file()


def test_seeded_rubric_names_the_five_dimensions_the_skill_scores():
    dims = re.findall(r"^> \d\. ([A-Z][\w ]+):$", _text(DEBRIEF), re.M)
    assert len(dims) == 5
    rubric = _text(SEED / "debrief-rubric.md")
    for d in dims:
        assert d in rubric, d


def test_seeded_summary_holds_the_trend_table_coaching_metrics_reads():
    import coaching_metrics
    summary = _text(SEED / "progress" / "_summary.md")
    header = next(l for l in summary.splitlines() if l.startswith("| Date |"))
    cells = [c.strip() for c in header.strip("|").split("|")]
    assert len(cells) == 10
    dims = re.findall(r"^> \d\. ([A-Z][\w ]+):$", _text(DEBRIEF), re.M)
    for col in coaching_metrics.DIMENSIONS:
        assert cells[col] == dims[col - 3], (col, cells[col])
    assert cells[coaching_metrics.OVERALL_COL] == "Overall"
    assert cells[coaching_metrics.SIGNAL_COL] == "Signal"
    assert coaching_metrics.parse_trend(summary) == []
    # One scored row in the seeded shape parses into all five dimensions.
    row = "| 2026-01-05 | Example call | screen | 3 | 3.5 | 4 | 3 | 4 | 3.5 | med (Claude) / med (me) |"
    parsed = coaching_metrics.parse_trend(summary + "\n" + row + "\n")
    assert len(parsed) == 1 and all(v is not None for v in parsed[0]["scores"].values())
    for heading in ("Session Index", "Anti-Pattern Scorecard", "Update Log"):
        assert f"## {heading}" in summary


def test_seeded_hypothesis_log_takes_the_rows_step_7_appends():
    """F2: a hypothesis written in the seed's format, with one row in Step 7's shape, is
    read by coaching_metrics --ledger with no missing header and no width mismatch."""
    import coaching_metrics
    seed = _text(SEED / "hypotheses.md")
    block = seed.split("```markdown\n", 1)[1].split("```", 1)[0].replace("## H<n>:", "## H1:")
    step7 = re.search(r"`(\| <date> \| <call> \|[^`]+)`", _text(DEBRIEF)).group(1)
    n_step7 = len(step7.replace("Support|Refute|Inconclusive", "verdict").strip().strip("|").split("|"))
    assert n_step7 == 7
    row = "| 2026-01-05 | Example call | screen | 3 | 4 | Support | bridged once |"
    assert len(row.strip("|").split("|")) == n_step7
    ledger = coaching_metrics.compute_ledger(block + row + "\n")
    assert ledger["hypotheses"]["H1"]["rows"] == 1, ledger
    assert ledger["tables_missing_columns"] == [] and ledger["malformed_rows"] == [], ledger


def test_seeded_ledgers_hold_no_entries():
    assert not re.search(r"^##\s+H\d+", _text(SEED / "hypotheses.md"), re.M)
    assert not re.search(r"^\|\s*\d{4}-\d{2}-\d{2}", _text(SEED / "progress" / "_summary.md"), re.M)


# --- SI-A / SI-B: gitignored framework files are optional, said plainly ------------------

def _ignored(rel):
    r = subprocess.run(["git", "check-ignore", "-q", rel], cwd=REPO)
    assert r.returncode in (0, 1), f"git check-ignore failed ({r.returncode}); test cannot judge"
    return r.returncode == 0


def test_the_gitignore_probe_sees_a_known_ignored_path():
    """F5: a planted positive control, so the gitignore tests cannot pass vacuously."""
    assert _ignored("data/goals.md") is True
    assert _ignored("framework/templates/goals.md") is False


def test_debrief_does_not_mandate_a_gitignored_framework_file():
    t = _text(DEBRIEF)
    for rel in re.findall(r"`(framework/[\w./-]+\.md)`", t):
        if _ignored(rel):
            for line in (l for l in t.splitlines() if rel in l):
                assert "if present" in line or "skip if absent" in line, line


def test_prep_does_not_require_a_gitignored_framework_file():
    t = _text(PREP)
    for rel in re.findall(r"`(framework/[\w./-]+\.md)`", t):
        if _ignored(rel):
            for line in (l for l in t.splitlines() if rel in l):
                assert "if present" in line or "skip if absent" in line, line


def test_prep_reads_of_owner_only_coaching_files_are_optional():
    t = _text(PREP)
    for rel in ("coaching/pressure-points.md", "coaching/coached-answers/"):
        line = next(l for l in t.splitlines() if f"`{rel}`" in l or f"**`{rel}`**" in l)
        assert "if present" in line, line


# --- SU-16: the fit screen reads the user's own non-negotiables --------------------------

def _nn_table_rows(t):
    i = t.index("| Non-Negotiable | Status |")
    rows = []
    for l in t[i:].splitlines()[2:]:
        if not l.startswith("|"):
            break
        rows.append(l)
    return rows


def test_debrief_nn_example_rows_are_placeholders():
    rows = _nn_table_rows(_text(DEBRIEF))
    assert rows and all(r.startswith("| <") for r in rows), rows


def test_debrief_hard_codes_no_count_of_non_negotiables():
    assert not re.search(r"\ball \d+ NN", _text(DEBRIEF))


def test_goals_template_and_example_carry_non_negotiables():
    for p in (REPO / "framework" / "templates" / "goals.md", REPO / "examples" / "data" / "goals.md"):
        t = _text(p)
        assert "## Non-Negotiables" in t, p
        body = t.split("## Non-Negotiables", 1)[1].split("\n## ", 1)[0]
        assert len(re.findall(r"^- ", body, re.M)) >= 3, p


# --- SU-17: pasting is the default; no owner-only skill, no dead variable -----------------

def test_debrief_names_no_owner_only_skill_or_dead_variable():
    t = _text(DEBRIEF)
    assert "/granola-pull" not in t
    assert "DEBRIEF_NO_RAW" not in t


def test_debrief_granola_save_command_parses_with_the_real_cli():
    t = _body(DEBRIEF)
    cmds = re.findall(r"python3 tools/granola_save\.py ([^`\n]+)", t)
    assert cmds, "the paste path must name the real save command"
    for c in cmds:
        assert c.split()[0] == "write" and "--output" in c, c
        assert "--transcript" not in c and "--slug" not in c, c


def test_debrief_names_every_key_granola_save_requires(tmp_path):
    """The skill's JSON recipe, built with exactly the keys it names, saves a transcript."""
    import json
    tool = _text(REPO / "tools" / "granola_save.py")
    required = set(re.findall(r"""data\[['"]([a-z_]+)['"]\]""", tool)) - {"speaker_note", "private_notes"}
    assert {"transcript", "summary", "meeting_id"} <= required
    line = next(l for l in _text(DEBRIEF).splitlines() if l.startswith("To save a pasted"))
    named = set(re.findall(r"`([a-z_]+)`", line))
    assert required <= named, required - named
    payload = {k: "x" for k in named}
    payload.update({k: v for k, v in dict(
        meeting_id="pasted-2026-01-05-1000-example", captured="2026-01-05 10:00",
        transcript="Me: hello\nThem: hi", summary="", type="recruiter").items() if k in named})
    (tmp_path / "t.json").write_text(json.dumps(payload))
    out = tmp_path / "data" / "voice-corpus" / "granola" / "2026-01-05-1000-example.md"
    r = subprocess.run([sys.executable, str(REPO / "tools" / "granola_save.py"), "write",
                        "--output", str(out), "--input", str(tmp_path / "t.json")],
                       capture_output=True, text=True, env={"PYTHONIOENCODING": "utf-8", "PATH": "/usr/bin:/bin"})
    assert r.returncode == 0, r.stderr
    assert out.is_file()


def test_debrief_save_recipe_skips_a_repeat_meeting(tmp_path):
    """F1: the recipe's command carries --no-overwrite, under which a second save of the same
    meeting_id to another filename is skipped, as the recipe says."""
    import json
    cmd = re.search(r"python3 tools/granola_save\.py (write [^\n`]+)", _body(DEBRIEF)).group(1)
    assert "--no-overwrite" in cmd.split()
    payload = {"meeting_id": "pasted-2026-01-05-1000-example", "title": "t", "session_desc": "s",
               "captured": "2026-01-05 10:00", "transcript": "Me: hi\nThem: hi", "summary": "",
               "type": "recruiter"}
    (tmp_path / "t.json").write_text(json.dumps(payload))
    d = tmp_path / "g"
    outs = []
    for name in ("a.md", "b.md"):
        r = subprocess.run([sys.executable, str(REPO / "tools" / "granola_save.py"), "write",
                            "--output", str(d / name), "--input", str(tmp_path / "t.json"),
                            "--no-overwrite"], capture_output=True, text=True,
                           env={"PYTHONIOENCODING": "utf-8", "PATH": "/usr/bin:/bin"})
        outs.append(json.loads(r.stdout)["status"])
    assert outs == ["ok", "skip"]


def test_debrief_paste_recipe_names_the_speaker_labels_the_parser_reads():
    """F8: a paste must use labels split_transcript_turns recognizes, or it parses to 0 turns."""
    from meeting_vocab import split_transcript_turns
    t = _body(DEBRIEF)
    assert "`Me:`" in t and "`Them:`" in t
    assert len(split_transcript_turns("Me: I led the redesign.\nThem: Tell me more.")) >= 2


def test_debrief_paste_is_the_default_and_granola_needs_a_connector():
    t = _text(DEBRIEF)
    assert re.search(r"[Pp]aste.{0,80}default", t)
    assert re.search(r"Granola.{0,120}connector", t)


# --- SU-18, SU-24, pronouns --------------------------------------------------------------

def test_prep_next_action_carries_no_owner_reminder():
    assert "Hold geography + comp discipline" not in _text(PREP)


def test_anti_patterns_model_answer_uses_the_users_city():
    t = _text(REPO / "framework" / "answering-strategies" / "anti-patterns.md")
    assert "I'm based in [your city]" in t


def test_interview_skills_refer_to_the_user_as_they():
    for p in (DEBRIEF, PREP):
        hits = [l for l in _text(p).splitlines() if re.search(r"\b(he|him|his|himself)\b", l)]
        assert not hits, (p.name, hits[:3])



def test_prep_check_7_holds_under_any_check_prep_doc():
    """Check 7's text must be true whichever check_prep_doc.py is installed: the one on main
    (fixed sources, a fixed marker) or a configurable one. So it names no config key, no
    marker spelling and no source, and defers to the failure message, which prints the
    exact marker (each checker's message was run and followed in a scratch copy). The
    sources are the user's own, read through the checker's own loader: the fixed list left
    check_prep_doc.py in SU-21 (second-user-hooks-1129). A config that cannot be read
    fails this test: the checker would fail check 7 on every doc, and "no sources" would
    hide that (Fable run 8 F6)."""
    import check_prep_doc
    dated, bad = check_prep_doc.dated_re(check_prep_doc.hook_config())
    assert not bad, f"the hook config cannot be read, so check 7 cannot be judged: {bad}"
    dated = dated or []
    t = _text(PREP)
    lines = [l for l in t.splitlines() if "(check 7)" in l or l.startswith("| 7 |")]
    assert len(lines) == 2, lines
    for l in lines:
        assert "failure message" in l, l
        for banned in ("dated_proof_sources", "hook-config", "proof_override", "DATED_PROOF_SOURCES"):
            assert banned not in l, (banned, l)
        for rx in dated:
            assert not rx.search(l), l
