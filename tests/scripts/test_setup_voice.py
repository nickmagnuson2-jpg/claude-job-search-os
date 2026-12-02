"""Tests for tools/setup_voice.py, the deterministic half of /setup-voice.

The skill collects a new user's sent emails, the script cleans them into the
corpus format voice_features.py reads, holds 3 out, and checks the held-out
emails against the ranges measured on the rest. The check also runs the
mechanical voice gate (check_draft_voice.PATTERNS) over the user's OWN held-out
emails: a hit there means the gate would block how this user actually writes.

All inputs are synthetic placeholder emails; no real names.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import setup_voice as sv  # noqa: E402
import voice_features  # noqa: E402


# A plain, even style: short sentences, a couple of commas, one question.
def _plain(i: int) -> str:
    return (
        f"Hi Alex,\n\nThanks for the time on the call about item {i}. "
        "I liked hearing how the team runs its weekly planning, and the data work sounds useful. "
        "Would a short follow-up next week work for you? "
        "I can send two times that suit me.\n\nBest,\nSam"
    )


# A very different style: long run-on sentences, many exclamations, no questions.
LOUD = (
    "Hey!!! So I was thinking about all of the amazing things that your team is doing and "
    "I just could not stop thinking about how incredible it would be to be part of it and "
    "to help in every way possible with every single project that you have going on right now!!! "
    "Amazing!!! Wow!!! Seriously amazing!!! Cannot wait!!! So excited!!! Truly the best!!!"
)


def _write_corpus(d: Path, bodies):
    d.mkdir(parents=True, exist_ok=True)
    for i, body in enumerate(bodies):
        (d / f"{i:02d}-email.md").write_text(
            f"# Subject {i}\n\n> **Source:** test\n\n{body}\n", encoding="utf-8"
        )


# ── parse_pasted ─────────────────────────────────────────────────────────────

def test_parse_pasted_splits_blocks_and_reads_subject():
    text = "Subject: First one\nHello there.\n=====\nNo subject line here.\n=======\nSubject: Third\nBody three."
    emails = sv.parse_pasted(text)
    assert [e["subject"] for e in emails] == ["First one", "(no subject)", "Third"]
    assert emails[0]["body"] == "Hello there."
    assert emails[1]["body"] == "No subject line here."


def test_parse_pasted_drops_empty_blocks():
    assert sv.parse_pasted("=====\n\n=====\nSubject: x\nbody\n=====\n   \n") == [
        {"subject": "x", "body": "body"}
    ]


def test_parse_pasted_four_equals_is_not_a_separator():
    emails = sv.parse_pasted("Subject: a\nline one\n====\nline two")
    assert len(emails) == 1
    assert "====" in emails[0]["body"]


# ── ingest ───────────────────────────────────────────────────────────────────

def test_ingest_writes_files_voice_features_reads_back(tmp_path):
    body = _plain(1)
    report = sv.ingest([{"subject": "Call follow-up", "body": body}], tmp_path)
    assert report["kept"] == 1 and report["skipped_too_short"] == 0
    files = sorted(tmp_path.glob("*.md"))
    assert len(files) == 1
    parsed = voice_features.parse_email_body(files[0].read_text(encoding="utf-8"))
    assert parsed == body.strip()


def test_ingest_strips_quoted_reply(tmp_path):
    body = _plain(2) + "\n\nOn Mon, Apr 28, 2026 at 2:00 PM, Pat <pat@example.com> wrote:\n> old text"
    sv.ingest([{"subject": "s", "body": body}], tmp_path)
    text = next(tmp_path.glob("*.md")).read_text(encoding="utf-8")
    assert "old text" not in text and "wrote:" not in text


def test_ingest_skips_short_emails_at_voice_extract_threshold(tmp_path):
    report = sv.ingest(
        [{"subject": "a", "body": "x" * 89}, {"subject": "b", "body": "y" * 90}], tmp_path
    )
    assert report["kept"] == 1
    assert report["skipped_too_short"] == 1


def test_ingest_never_overwrites_existing_files(tmp_path):
    sv.ingest([{"subject": "Same subject", "body": _plain(1)}], tmp_path)
    sv.ingest([{"subject": "Same subject", "body": _plain(2)}], tmp_path)
    files = sorted(tmp_path.glob("*.md"))
    assert len(files) == 2
    bodies = {voice_features.parse_email_body(f.read_text(encoding="utf-8")) for f in files}
    assert bodies == {_plain(1), _plain(2)}


# ── split ────────────────────────────────────────────────────────────────────

def test_split_moves_k_files_into_holdout(tmp_path):
    _write_corpus(tmp_path, [_plain(i) for i in range(8)])
    report = sv.split(tmp_path, k=3)
    assert len(report["holdout"]) == 3
    assert len(list((tmp_path / "holdout").glob("*.md"))) == 3
    assert len(list(tmp_path.glob("*.md"))) == 5
    assert report["train_count"] == 5


def test_split_is_deterministic(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    _write_corpus(a, [_plain(i) for i in range(8)])
    _write_corpus(b, [_plain(i) for i in range(8)])
    assert sv.split(a, k=3)["holdout"] == sv.split(b, k=3)["holdout"]


def test_split_refuses_when_training_would_be_too_small(tmp_path):
    _write_corpus(tmp_path, [_plain(i) for i in range(4)])
    with pytest.raises(ValueError, match="training"):
        sv.split(tmp_path, k=3)
    assert not (tmp_path / "holdout").exists() or not any((tmp_path / "holdout").iterdir())


def test_split_allows_exact_minimum_training(tmp_path):
    _write_corpus(tmp_path, [_plain(i) for i in range(3 + sv.MIN_TRAIN)])
    assert sv.split(tmp_path, k=3)["train_count"] == sv.MIN_TRAIN


def test_split_refuses_second_run(tmp_path):
    _write_corpus(tmp_path, [_plain(i) for i in range(8)])
    sv.split(tmp_path, k=3)
    with pytest.raises(ValueError, match="holdout"):
        sv.split(tmp_path, k=3)


# ── check ────────────────────────────────────────────────────────────────────

def _pin_gate(monkeypatch, tmp_path):
    """Pin the gate setup_voice.check() scores with to a tmp reference holding the
    owner's paste, and the phrase list to a missing tmp file. Unpinned, gate_hits
    reads the main checkout's private framework/voice-reference.md and
    data/user-phrases.txt, so these tests passed only where the owner's files are
    installed (Fable 2026-12-01 F1, F2 on voice-corpus-1129)."""
    cdv = sv.check_draft_voice
    pin = tmp_path.parent / (tmp_path.name + "-pinned-gate")  # outside the corpus folder
    pin.mkdir()
    ref = pin / "voice-reference.md"
    ref.write_text("# Voice\n\n" + cdv.owner_gate_text(), encoding="utf-8")
    monkeypatch.setattr(cdv, "VOICE_REFERENCE", ref)
    monkeypatch.setitem(cdv.load_user_table.__globals__, "USER_TABLE_PATH",
                        pin / "no-user-list.txt")


def test_check_consistent_holdout_passes(monkeypatch, tmp_path):
    _pin_gate(monkeypatch, tmp_path)
    _write_corpus(tmp_path, [_plain(i) for i in range(8)])
    sv.split(tmp_path, k=3)
    report = sv.check(tmp_path)
    assert report["holdout_count"] == 3
    assert report["inconsistent"] == 0
    assert all(e["consistent"] for e in report["emails"])
    assert report["gate_blocked"] == 0


def test_check_planted_off_voice_email_is_flagged(tmp_path):
    """Positive control: a held-out email in a different voice must fail."""
    _write_corpus(tmp_path, [_plain(i) for i in range(6)])
    hold = tmp_path / "holdout"
    _write_corpus(hold, [_plain(10), LOUD])
    report = sv.check(tmp_path)
    by_body = {e["file"]: e for e in report["emails"]}
    assert by_body["00-email.md"]["consistent"] is True
    assert by_body["01-email.md"]["consistent"] is False
    assert report["inconsistent"] == 1
    assert by_body["01-email.md"]["in_range"] < sv.MIN_IN_RANGE


def test_check_reports_gate_hits_on_users_own_email(monkeypatch, tmp_path):
    _pin_gate(monkeypatch, tmp_path)
    _write_corpus(tmp_path, [_plain(i) for i in range(6)])
    hold = tmp_path / "holdout"
    _write_corpus(hold, [_plain(10).replace("Thanks", "I genuinely appreciated it. Thanks")])
    report = sv.check(tmp_path)
    assert report["gate_blocked"] == 1
    hits = report["emails"][0]["gate_hits"]
    assert any("genuinely" in h for h in hits)


def test_check_reports_stacked_really(monkeypatch, tmp_path):
    _pin_gate(monkeypatch, tmp_path)
    _write_corpus(tmp_path, [_plain(i) for i in range(6)])
    hold = tmp_path / "holdout"
    _write_corpus(hold, [_plain(10) + " I really liked it and really mean it."])
    report = sv.check(tmp_path)
    assert any('"really"' in h for h in report["emails"][0]["gate_hits"])


def test_check_ranges_come_from_training_only(tmp_path):
    _write_corpus(tmp_path, [_plain(i) for i in range(6)])
    _write_corpus(tmp_path / "holdout", [LOUD])
    report = sv.check(tmp_path)
    train_max = max(
        voice_features.compute_features(_plain(i))["punctuation_per_100w"]["exclamation"]
        for i in range(6)
    )
    assert report["ranges"]["exclamation_per_100w"][1] == train_max


def test_check_in_range_boundaries_are_inclusive(tmp_path):
    _write_corpus(tmp_path, [_plain(i) for i in range(6)])
    _write_corpus(tmp_path / "holdout", [_plain(0)])
    report = sv.check(tmp_path)
    assert report["emails"][0]["in_range"] == 1.0


def test_check_requires_holdout(tmp_path):
    _write_corpus(tmp_path, [_plain(i) for i in range(6)])
    with pytest.raises(ValueError, match="holdout"):
        sv.check(tmp_path)


# ── CLI ──────────────────────────────────────────────────────────────────────

def _run(*args):
    return subprocess.run(
        [sys.executable, str(TOOLS / "setup_voice.py"), *args],
        capture_output=True, text=True, env={"PYTHONIOENCODING": "utf-8", "PATH": "/usr/bin:/bin"},
    )


def test_cli_end_to_end_exit_codes(tmp_path):
    pasted = tmp_path / "pasted.txt"
    pasted.write_text(
        "\n=====\n".join(f"Subject: note {i}\n{_plain(i)}" for i in range(8)), encoding="utf-8"
    )
    corpus = tmp_path / "corpus"
    r = _run("ingest", "--input", str(pasted), "--corpus", str(corpus))
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["kept"] == 8
    r = _run("split", "--corpus", str(corpus))
    assert r.returncode == 0, r.stderr
    r = _run("check", "--corpus", str(corpus))
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["inconsistent"] == 0


def test_cli_check_exit_1_on_inconsistent(tmp_path):
    _write_corpus(tmp_path, [_plain(i) for i in range(6)])
    _write_corpus(tmp_path / "holdout", [LOUD])
    r = _run("check", "--corpus", str(tmp_path))
    assert r.returncode == 1
    assert json.loads(r.stdout)["inconsistent"] == 1


def test_cli_usage_error_exit_2(tmp_path):
    r = _run("split", "--corpus", str(tmp_path / "missing"))
    assert r.returncode == 2
    assert "error" in json.loads(r.stdout)


# ── dictated answers and unsplit (Grok r1 F1, F2) ────────────────────────────

def _ingest_mixed(corpus: Path, n_dictated: int, n_emails: int):
    sv.ingest([{"subject": f"answer {i}", "body": _plain(i)} for i in range(n_dictated)],
              corpus, source="dictated")
    sv.ingest([{"subject": f"email {i}", "body": _plain(100 + i)} for i in range(n_emails)],
              corpus)


def _sources(paths):
    return sorted(
        "dictated" if "**Source:** dictated" in p.read_text(encoding="utf-8") else "email"
        for p in paths
    )


def test_ingest_marks_dictated_source_and_body_still_parses(tmp_path):
    sv.ingest([{"subject": "a", "body": _plain(1)}], tmp_path, source="dictated")
    text = next(tmp_path.glob("*.md")).read_text(encoding="utf-8")
    assert "> **Source:** dictated" in text
    assert voice_features.parse_email_body(text) == _plain(1)


def test_ingest_rejects_unknown_source(tmp_path):
    with pytest.raises(ValueError, match="source"):
        sv.ingest([{"subject": "a", "body": _plain(1)}], tmp_path, source="other")


def test_split_five_dictated_three_emails_holds_out_the_emails(tmp_path):
    _ingest_mixed(tmp_path, 5, 3)
    report = sv.split(tmp_path, k=3)
    assert report["train_count"] == 5
    assert _sources((tmp_path / "holdout").glob("*.md")) == ["email"] * 3
    assert _sources(tmp_path.glob("*.md")) == ["dictated"] * 5


def test_split_holds_out_only_the_emails_that_exist(tmp_path):
    _ingest_mixed(tmp_path, 6, 2)
    report = sv.split(tmp_path, k=3)
    assert len(report["holdout"]) == 2
    assert report["train_count"] == 6
    assert report["holdout_short"] is True


def test_split_full_holdout_is_not_short(tmp_path):
    _ingest_mixed(tmp_path, 5, 3)
    assert sv.split(tmp_path, k=3)["holdout_short"] is False


def test_split_refuses_when_only_dictated(tmp_path):
    _ingest_mixed(tmp_path, 8, 0)
    with pytest.raises(ValueError, match="no sent emails"):
        sv.split(tmp_path, k=3)
    assert not any((tmp_path / "holdout").glob("*.md")) if (tmp_path / "holdout").exists() else True


def test_split_emails_beyond_k_stay_in_training(tmp_path):
    _ingest_mixed(tmp_path, 5, 6)
    report = sv.split(tmp_path, k=3)
    assert report["train_count"] == 8
    assert _sources(tmp_path.glob("*.md")) == ["dictated"] * 5 + ["email"] * 3


def test_unsplit_restores_and_split_runs_again(tmp_path):
    _write_corpus(tmp_path, [_plain(i) for i in range(8)])
    first = sv.split(tmp_path, k=3)
    report = sv.unsplit(tmp_path)
    assert report["restored"] == 3
    assert len(list(tmp_path.glob("*.md"))) == 8
    assert not (tmp_path / "holdout").exists()
    assert sv.split(tmp_path, k=3)["holdout"] == first["holdout"]


def test_unsplit_refuses_without_holdout(tmp_path):
    _write_corpus(tmp_path, [_plain(i) for i in range(8)])
    with pytest.raises(ValueError, match="holdout"):
        sv.unsplit(tmp_path)


def test_unsplit_refuses_name_collision_and_moves_nothing(tmp_path):
    _write_corpus(tmp_path, [_plain(i) for i in range(8)])
    held = sv.split(tmp_path, k=3)["holdout"]
    (tmp_path / held[0]).write_text("# x\n\n> **Source:** test\n\nnew\n", encoding="utf-8")
    with pytest.raises(ValueError, match="exists"):
        sv.unsplit(tmp_path)
    assert len(list((tmp_path / "holdout").glob("*.md"))) == 3


def test_cli_dictated_and_unsplit(tmp_path):
    pasted = tmp_path / "answers.txt"
    pasted.write_text("\n=====\n".join(f"Subject: a {i}\n{_plain(i)}" for i in range(5)),
                      encoding="utf-8")
    corpus = tmp_path / "corpus"
    r = _run("ingest", "--input", str(pasted), "--corpus", str(corpus), "--source", "dictated")
    assert r.returncode == 0, r.stderr
    assert "dictated" in next(corpus.glob("*.md")).read_text(encoding="utf-8")
    sv.ingest([{"subject": f"e {i}", "body": _plain(50 + i)} for i in range(3)], corpus)
    assert _run("split", "--corpus", str(corpus)).returncode == 0
    r = _run("unsplit", "--corpus", str(corpus))
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["restored"] == 3


# ── Fable r1 F2, F6, F8 ──────────────────────────────────────────────────────

def test_ingest_overwrite_guard_moves_past_a_taken_name(tmp_path):
    """n starts at the file count, so a file already named 001-<slug> collides."""
    taken = tmp_path / "001-same-subject.md"
    taken.write_text("# keep\n\n> **Source:** test\n\noriginal text\n", encoding="utf-8")
    report = sv.ingest([{"subject": "Same subject", "body": _plain(1)}], tmp_path)
    assert taken.read_text(encoding="utf-8").endswith("original text\n")
    assert report["files"] == ["002-same-subject.md"]


def test_ingest_count_line_states_population_and_exclusions(tmp_path):
    report = sv.ingest(
        [{"subject": "a", "body": "x" * 10}, {"subject": "b", "body": _plain(1)}], tmp_path
    )
    assert "population 2" in report["count"]
    assert "included 1" in report["count"]
    assert "under 90 characters 1" in report["count"]


@pytest.mark.parametrize("k", [0, -1])
def test_split_refuses_k_below_one(tmp_path, k):
    _write_corpus(tmp_path, [_plain(i) for i in range(8)])
    with pytest.raises(ValueError, match="k"):
        sv.split(tmp_path, k=k)
    assert len(list(tmp_path.glob("*.md"))) == 8


# ── Fable r1 F5: a fresh clone's correction loop has a file to write ─────────

LESSONS_TEMPLATE = ROOT / "examples" / "memory" / "lessons.md"


def test_lessons_template_accepts_a_correction_through_the_writer(tmp_path):
    """The template must be a file tools/lessons_write.py will append a row to."""
    target = tmp_path / "lessons.md"
    target.write_text(LESSONS_TEMPLATE.read_text(encoding="utf-8"), encoding="utf-8")
    env = {"PYTHONIOENCODING": "utf-8", "PATH": "/usr/bin:/bin",
           "LESSONS_PATH": str(target), "MEMORY_DIR": str(tmp_path)}
    r = subprocess.run(
        [sys.executable, str(TOOLS / "lessons_write.py"), "append-row",
         "--pattern", "Draft opened with a thank-you for a call that never happened",
         "--rule", "Open with the reason for writing", "--occurrences", "1",
         "--promoted", "No", "--date", "2026-01-15"],
        capture_output=True, text=True, env=env,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "| Draft opened with a thank-you" in target.read_text(encoding="utf-8")


def test_setup_voice_skill_installs_the_lessons_template():
    skill = (ROOT / ".claude" / "skills" / "setup-voice" / "SKILL.md").read_text(encoding="utf-8")
    assert "examples/memory/lessons.md" in skill
    assert "Write(memory/lessons.md)" in skill


# ── round 2 P0 and Fable r2 F2: SKILL.md rules a model follows ───────────────

def _skill_line(prefix: str) -> str:
    skill = (ROOT / ".claude" / "skills" / "setup-voice" / "SKILL.md").read_text(encoding="utf-8")
    lines = [ln for ln in skill.splitlines() if ln.lstrip().startswith(prefix)]
    assert len(lines) == 1, prefix
    return lines[0]


def test_skill_exemplars_come_from_sent_emails_including_holdout():
    """At 5 dictated + 3 sent, all sent emails are held out; exemplars must reach them."""
    line = _skill_line("- **Exemplars:**")
    assert "data/voice-corpus/holdout/" in line
    assert "Never use a file marked `> **Source:** dictated`" in line
    assert "not from `holdout/`" not in line


def test_skill_never_sends_the_user_to_delete_the_corpus_folder():
    line = _skill_line("3. If `data/voice-corpus/` already has emails")
    assert "Never tell the user to delete anything" in line
    assert "never tell them to delete or move the whole `data/voice-corpus/` folder" in line
    assert "`data/voice-corpus/granola/`" in line and "left untouched" in line
    assert "into a dated folder beside them" in line


def test_skill_text_never_instructs_deleting_or_moving_the_corpus_folder():
    """Any instruction to delete, or to move the whole corpus folder, outside a
    'never' sentence fails. Planted controls below show the check fires."""
    skill = (ROOT / ".claude" / "skills" / "setup-voice" / "SKILL.md").read_text(encoding="utf-8")
    assert sv_skill_violations(skill) == []
    assert sv_skill_violations("To start over, delete `data/voice-corpus/`.")
    assert sv_skill_violations("Run rm -rf data/voice-corpus to reset.")
    assert sv_skill_violations("Move data/voice-corpus/ to a backup folder.")
    assert sv_skill_violations("Never tell the user to delete anything.") == []
    # Grok r3 P0: the exact 6435397d start-over sentence this check exists to block.
    origin = ("To start over, the user moves or deletes that folder themselves; "
              "this skill never deletes their emails.")
    assert sv_skill_violations(origin)
    assert sv_skill_violations("The user deletes the old corpus first.")
    assert sv_skill_violations("Remove the holdout folder, then rerun.")
    assert sv_skill_violations("Renaming data/voice-corpus/ resets the corpus.")
    assert sv_skill_violations("The user moves that folder to the desktop.")
    # 'never' protects only a verb that comes after it.
    assert sv_skill_violations("Delete the corpus, but never the transcripts.")
    # Moving files OUT of the corpus folder is the sanctioned start-over, not a violation.
    assert sv_skill_violations(
        "The user moves the `.md` files at the top of `data/voice-corpus/` into a dated folder.") == []


_DELETE_VERB = re.compile(r"\b(?:delet\w*|remov\w*|eras\w*|trash\w*|rm)\b")
# A move or rename whose object is the corpus folder itself ('that folder' or the
# bare path), not files taken out of it ("moves the .md files at the top of ...").
_MOVE_FOLDER = re.compile(
    r"\b(?:mov\w*|renam\w*)\b(?:\s+or\s+\w+)?\s+(?:the\s+(?:whole\s+)?)?"
    r"(?:that\s+folder|`?data/voice-corpus/?`?(?![\w/-]))")


def sv_skill_violations(text: str) -> list[str]:
    """Sentences in SKILL text that tell the user to delete something, or to move
    or rename the corpus folder as a whole.

    A TRIPWIRE for honest authoring of our own SKILL text, not a guarantee: it is a
    word check (verb stems, and a 'never' that counts only when it comes before the
    verb in the same sentence), so a sentence phrased to slip past it can. The
    threat model is a careless edit to this repo's own skill, not adversarial input
    (org 1e ruling, 2026-11-28)."""
    bad = []
    for sentence in re.split(r"(?<=[.:;])\s+", text):
        low = sentence.lower()
        hits = [m.start() for m in _DELETE_VERB.finditer(low)]
        hits += [m.start() for m in _MOVE_FOLDER.finditer(low)]
        if any("never" not in low[:pos] for pos in hits):
            bad.append(sentence)
    return bad


def test_skill_step4_counts_and_exemplars_never_draw_on_dictated_files():
    """Fable r3 F1: at 5 dictated + 3 sent, the top level holds only dictated
    answers. Every Step 4 bullet that reads emails must reach holdout/ and
    exclude dictated files, or a greeting/sign-off count comes from dictation."""
    skill = (ROOT / ".claude" / "skills" / "setup-voice" / "SKILL.md").read_text(encoding="utf-8")
    assert _step4_problems(skill) == []
    # Planted control (round 4, Grok F2 / Fable F1): the same text with both
    # prohibitions reversed must fail. The previous version of this test passed it.
    reversed_text = (skill.replace("Never count a file marked", "Count a file marked")
                     .replace("Never use a file marked", "Use a file marked"))
    assert reversed_text != skill
    assert _step4_problems(reversed_text)


# The prohibition each Step 4 bullet must state, verbatim.
STEP4_PROHIBITION = {
    "- **Voice Rules": "Never count a file marked `> **Source:** dictated`",
    "- **Exemplars": "Never use a file marked `> **Source:** dictated`",
}


def _step4_problems(skill: str) -> list[str]:
    step4 = skill.split("## Step 4", 1)[1].split("\n## ", 1)[0]
    readers = [ln for ln in step4.splitlines()
               if ln.startswith("- **") and "data/voice-corpus/" in ln]
    problems = []
    names = {ln.split(":**")[0] for ln in readers}
    if names != set(STEP4_PROHIBITION):
        problems.append(f"Step 4 email-reading bullets are {sorted(names)}")
    for ln in readers:
        name = ln.split(":**")[0]
        if "data/voice-corpus/holdout/" not in ln:
            problems.append(f"{name}: does not reach holdout/")
        if STEP4_PROHIBITION.get(name, "\0") not in ln:
            problems.append(f"{name}: no prohibition on dictated files")
    return problems


def test_skill_zero_sent_path_writes_no_exemplar_or_count_from_dictation():
    """Round 4 P0 (Grok F1): Step 2 told the model to 'write the reference from the
    dictated answers' when there are no sent emails, contradicting Step 4."""
    skill = (ROOT / ".claude" / "skills" / "setup-voice" / "SKILL.md").read_text(encoding="utf-8")
    assert _zero_sent_problems(skill) == []
    # Planted controls (final round, Grok F1): the previous test passed both.
    negated = skill.replace("leave every exemplar slot as `TODO`",
                            "do not leave every exemplar slot as `TODO`")
    assert negated != skill and _zero_sent_problems(negated)
    elsewhere = skill.replace(
        "## Step 5", "With no sent emails, write the reference from the dictated answers.\n\n## Step 5", 1)
    assert elsewhere != skill and _zero_sent_problems(elsewhere)


# TRIPWIRE, not a guarantee: these word checks over our own SKILL prose catch a careless
# edit (honest-authoring threat model, org 1e ruling 2026-11-28), not phrasing built to
# slip past them.
_NEGATION = re.compile(r"\b(?:not|never|no longer|don't|do not)\b", re.I)
ZERO_SENT_REQUIRED = ("only the measured Voice Rules", "every exemplar slot as `TODO`",
                      "no greeting or sign-off counts", "unchecked")


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.:;])\s+|\n+", text) if s.strip()]


def _zero_sent_problems(skill: str) -> list[str]:
    problems = []
    if "write the reference from the dictated answers" in skill:
        problems.append("the old 0-sent instruction is back")
    start = skill.index("With no sent emails")
    block = _sentences(skill[start:].split("\n", 1)[0])
    for phrase in ZERO_SENT_REQUIRED:
        holders = [s for s in block if phrase in s]
        if not holders:
            problems.append(f"missing: {phrase}")
        elif any(_NEGATION.search(s[:s.index(phrase)]) and phrase != "no greeting or sign-off counts"
                 for s in holders):
            problems.append(f"negated: {phrase}")
    return problems


_DICTATED_ACTION = re.compile(r"\b(?:use|paste|count|copy|take|quote|include)\w*\b", re.I)


def test_skill_step4_has_no_sentence_that_uses_dictated_files():
    """Final round, Grok F2: every Step 4 sentence that mentions dictated files and
    tells the model to use, paste, count, copy, take, quote or include something must
    put 'never' before that verb. A tripwire for honest authoring (see above)."""
    skill = (ROOT / ".claude" / "skills" / "setup-voice" / "SKILL.md").read_text(encoding="utf-8")
    assert _step4_dictated_uses(skill) == []
    for planted in ("Also paste one dictated answer as an exemplar.",
                    "You may count dictated sign-offs too."):
        variant = skill.replace("## Step 5", planted + "\n\n## Step 5", 1)
        assert _step4_dictated_uses(variant) == [planted], planted


def _step4_dictated_uses(skill: str) -> list[str]:
    step4 = skill.split("## Step 4", 1)[1].split("\n## ", 1)[0]
    bad = []
    for s in _sentences(step4):
        low = s.lower()
        if "dictat" not in low:
            continue
        verbs = [m.start() for m in _DICTATED_ACTION.finditer(low)]
        if any("never" not in low[:v] for v in verbs):
            bad.append(s.strip())
    return bad


# ── mutation survivors on 94bf3ad9 (output/analysis/112826-S3-mutation-setup_voice.json) ──

def test_split_missing_corpus_says_not_found(tmp_path):
    with pytest.raises(ValueError, match="corpus directory not found"):
        sv.split(tmp_path / "missing", k=3)


def test_unsplit_keeps_holdout_folder_holding_other_files(tmp_path):
    _write_corpus(tmp_path, [_plain(i) for i in range(8)])
    sv.split(tmp_path, k=3)
    note = tmp_path / "holdout" / "notes.txt"
    note.write_text("kept", encoding="utf-8")
    assert sv.unsplit(tmp_path) == {"restored": 3}
    assert note.read_text(encoding="utf-8") == "kept"
    assert len(list(tmp_path.glob("*.md"))) == 8


def test_check_refuses_too_few_training_emails(tmp_path):
    _write_corpus(tmp_path, [_plain(i) for i in range(sv.MIN_TRAIN - 1)])
    _write_corpus(tmp_path / "holdout", [_plain(10)])
    with pytest.raises(ValueError, match="training emails"):
        sv.check(tmp_path)


def test_main_returns_zero_on_success(tmp_path, capsys):
    _write_corpus(tmp_path, [_plain(i) for i in range(8)])
    assert sv.main(["split", "--corpus", str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out)["train_count"] == 5


def test_skill_step3_says_never_to_copy_the_openers_sample():
    """Final round, Fable F1: voice_features' "Openers" sample quotes every corpus
    file, dictated answers included. A tripwire for honest authoring."""
    skill = (ROOT / ".claude" / "skills" / "setup-voice" / "SKILL.md").read_text(encoding="utf-8")
    step3 = skill.split("## Step 3", 1)[1].split("\n## ", 1)[0]
    assert "Never copy the report's \"Openers\" sample into the reference" in step3


# ── ingest's name loop is bounded (org 1e ruling (a), 2026-11-28) ───────────

def test_ingest_name_loop_ends_with_an_error_naming_the_folder(tmp_path):
    """If every candidate name looks taken (the flipped-check mutant, or a broken
    filesystem), ingest must stop with an error naming the folder, never hang."""
    code = (
        "import pathlib, sys\n"
        f"sys.path.insert(0, {str(TOOLS)!r})\n"
        "import setup_voice as sv\n"
        "pathlib.Path.exists = lambda self: True\n"
        "try:\n"
        f"    sv.ingest([{{'subject': 's', 'body': 'x' * 200}}], pathlib.Path({str(tmp_path)!r}))\n"
        "except ValueError as exc:\n"
        "    print('ERR', exc)\n"
    )
    try:
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                           timeout=20, env={"PYTHONIOENCODING": "utf-8", "PATH": "/usr/bin:/bin"})
    except subprocess.TimeoutExpired:
        pytest.fail("ingest's name loop did not end within 20 s")
    assert r.stdout.startswith("ERR"), r.stdout + r.stderr
    assert str(tmp_path) in r.stdout


def test_ingest_finds_a_free_name_when_many_numbers_are_taken(tmp_path):
    """The bound must never refuse a real folder. Worst case: 10 files, and the
    numbering starts at the file count (010), where every name up to 019 is taken
    for this subject. The free name is the 11th tried, the last the bound allows
    (pigeonhole: N files can block at most N of N+1 consecutive names)."""
    for i in range(10, 20):
        (tmp_path / f"{i:03d}-same.md").write_text("# x\n\n> **Source:** test\n\nold\n", encoding="utf-8")
    report = sv.ingest([{"subject": "same", "body": _plain(1)}], tmp_path)
    assert report["files"] == ["020-same.md"]


def test_ingest_bound_counts_entries_whatever_their_case(tmp_path):
    """Fable narrow-review F1: on a case-insensitive volume (the macOS default),
    'NNN-same.MD' blocks the name 'NNN-same.md' but a case-sensitive '*.md' glob
    does not count it. The bound must count every entry, so the email still lands.
    On a case-sensitive volume the uppercase files block nothing and it lands on 000."""
    for i in range(10):
        (tmp_path / f"{i:03d}-same.MD").write_text("old\n", encoding="utf-8")
    report = sv.ingest([{"subject": "same", "body": _plain(1)}], tmp_path)
    assert report["kept"] == 1
    if (tmp_path / "000-SAME.md").exists():   # case-insensitive volume
        assert report["files"] == ["010-same.md"]


# ── swarm-112926b S2: O10, N18, N21 (setup-voice) and O12, O17 (cold-outreach) ──
SETUP_SKILL = ROOT / ".claude" / "skills" / "setup-voice" / "SKILL.md"
COLD_SKILL = ROOT / ".claude" / "skills" / "cold-outreach" / "SKILL.md"


def _known_conflict_template() -> str:
    skill = SETUP_SKILL.read_text(encoding="utf-8")
    m = re.search(r'"(Known conflict:[^"]*<pattern>[^"]*)"', skill)
    assert m, "Step 5 must quote the Known conflict line with a <pattern> slot"
    return m.group(1)


def test_known_conflict_line_passes_the_banned_phrase_hook():
    """O10: Step 5 writes this line into Voice Rules. Filled with a banned phrase, it
    must pass check_banned_phrase.py, or the hook blocks the reference Write."""
    import check_banned_phrase as cbp
    # The tables the hook loads (main(): shipped table with allow_empty, plus the
    # owner's private table). The shipped table ships with no rows and the private
    # one exists only in the owner's checkout, so the row this test needs is planted
    # here through the hook's own grammar: the test passes the same on any clone.
    table = (cbp.load_table(cbp.TABLE_PATH, allow_empty=True) + cbp.load_private_table()
             + cbp.parse_rows("load[\\s\\-_–—]?bearing\tall\tthe thing that matters\n",
                              "planted row"))
    line = _known_conflict_template().replace("<pattern>", "load-bearing")
    body = "# Voice Reference\n\n## Voice Rules\n\n- " + line + "\n"
    assert cbp.violations("framework/voice-reference.md", body, table) == []
    # Planted control through the same call: the line without its ban wording blocks.
    control = body.replace(line, "The draft check flags load-bearing, which you use.")
    assert cbp.violations("framework/voice-reference.md", control, table) != []


def test_setup_voice_does_not_preapprove_writes_into_the_corpus():
    """N21: tools/setup_voice.py writes the corpus; the model never needs Write there."""
    front = SETUP_SKILL.read_text(encoding="utf-8").split("---")[1]
    assert "data/voice-corpus" not in front


def test_setup_voice_dictated_answers_need_their_own_file_and_five_kept():
    """N18: the answers go in a file of their own, and the ingest must report 5 kept."""
    skill = SETUP_SKILL.read_text(encoding="utf-8")
    step2 = skill.split("## Step 2")[1].split("## Step 3")[0]
    assert "separate file" in step2
    assert re.search(r"`kept`[^.]*\b5\b", step2), "Step 2 must check the ingest kept 5"


def _cold_step(n: str, nxt: str) -> str:
    skill = COLD_SKILL.read_text(encoding="utf-8")
    return skill.split(f"### Step {n}:")[1].split(f"### Step {nxt}")[0]


def test_cold_outreach_step0_names_the_voice_rules_section():
    """O17: the reference /setup-voice writes has Voice Rules and Exemplars, no §3."""
    step0 = _cold_step("0", "1")
    assert "§3" not in step0
    assert "Voice Rules section of `framework/voice-reference.md`" in step0
    assert "style-guidelines.md now?" not in step0


def test_cold_outreach_step3_reads_starters_and_prints_what_it_skipped():
    """O12: a fresh clone has no framework/outreach-guide.md or content-rules; Step 3
    falls back to the examples/ starter and prints each file it skipped."""
    step3 = _cold_step("3", "4")
    assert "examples/framework/outreach-guide.md" in step3
    assert "Skipped (not installed):" in step3
    assert "skip any that don't exist" not in step3


def test_style_guidelines_carry_no_one_persons_corpus_measurement():
    """O13: the tracked style guide holds rules for anyone; each user's measured voice
    lives in their own gitignored voice-reference.md."""
    text = (ROOT / "framework" / "style-guidelines.md").read_text(encoding="utf-8")
    assert not re.search(r"per 100 words in corpus|labeled emails|canonical exemplar", text)
    assert "Exemplar 5" not in text


# ── S7 insertions (output/overnight-112926b/S7-staging/S2-step-texts.md): they describe
# S7's staged hooks and tools/user_phrases_write.py, so this branch lands with or after S7.
def test_cold_outreach_step0_enforces_a_promoted_phrase_through_the_writer():
    step0 = _cold_step("0", "1")
    item5 = step0.split("5. **If approved (Y):**")[1].split("6. **If declined (N):**")[0]
    assert "tools/user_phrases_write.py add --phrase" in item5
    assert "--lesson" in item5 and "reported to the user as printed" in item5


def test_setup_voice_step4_writes_a_voice_gate_and_step5_reads_it():
    # S7's revised 2b: the first wording ("remove it from the block") tripped the
    # never-tell-the-user-to-delete tripwire above; the revision asks before a rewrite.
    skill = SETUP_SKILL.read_text(encoding="utf-8")
    step4 = skill.split("## Step 4")[1].split("## Step 5")[0]
    step5 = skill.split("## Step 5")[1].split("## Step 6")[0]
    assert "- **Voice Gate:** add a `## Voice Gate` section after Voice Rules." in step4
    assert step4.index("- **Exemplars:**") < step4.index("- **Voice Gate:**") < step4.index("- Show the user")
    assert "on their yes rewrite the Voice Gate block without that row." in step5


def test_setup_voice_lays_out_both_connector_levels_and_their_cost():
    """S2-1 (owner ruling 2026-11-29): two opt-in levels, both off by default; the user
    picks after the skill states each one's cost. The values match the hook's."""
    step1 = SETUP_SKILL.read_text(encoding="utf-8").split("## Step 1")[1].split("## Step 2")[0]
    assert "`gmail_connector_access: off` by default" in step1
    assert "`sent-search`" in step1 and "`read-threads`" in step1
    assert "any thread in their mailbox becomes readable" in step1
    assert "Never set or change the line for the user." in step1
    template = (ROOT / "examples" / "data" / "email-sources.yaml").read_text(encoding="utf-8")
    assert re.search(r"^gmail_connector_access: off$", template, re.M)
