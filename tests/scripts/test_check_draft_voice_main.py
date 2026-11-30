"""check_draft_voice.py: the helpers and the main() decision path, observed directly.

Before this file the content patterns were well tested (t10, hedged_time_ask) but the
code that decides WHETHER they run was not: the 2026-10-05 sweep recorded 68 of 84
mutants surviving, almost all in read_hook_command, check_provenance, extract_body,
load_personal_recipients, check_stacked_really and main(). A mutant there can turn the
gate into a no-op (skip provenance, swallow the BLOCKED message, exit 0 on a bad draft)
while every pattern test stays green.

Every path a test writes is under tmp_path. The hook's real tools/.pending-draft.txt is
never touched: module constants are monkeypatched in-process, and the one subprocess test
runs a COPY of the hook from a temp directory, where Path(__file__).parent is that
directory.
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

import _voice_hooks_under_test as vh

TOOLS = vh.tools_dir()   # the repo's tools/, or the staged set (STAGED_HOOKS_DIR)
SCRIPT = TOOLS / "check_draft_voice.py"
_spec = importlib.util.spec_from_file_location("check_draft_voice_main_t", SCRIPT)
cdv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cdv)

INVOKE = "PYTHONIOENCODING=utf-8 python3 tools/open_draft.py"


class _FakePayload:
    def __init__(self, ok, data=None):
        self.ok = ok
        self.data = data if data is not None else {}


# --- read_hook_command ---------------------------------------------------------------

def test_unreadable_payload_reads_as_none(monkeypatch):
    monkeypatch.setattr(cdv, "read_payload", lambda: _FakePayload(False))
    assert cdv.read_hook_command() is None


def test_payload_command_is_returned(monkeypatch):
    monkeypatch.setattr(cdv, "read_payload",
                        lambda: _FakePayload(True, {"tool_input": {"command": INVOKE}}))
    assert cdv.read_hook_command() == INVOKE


@pytest.mark.parametrize("data", [{}, {"tool_input": None}, {"tool_input": {"command": None}}])
def test_payload_without_a_command_reads_as_empty_string(monkeypatch, data):
    monkeypatch.setattr(cdv, "read_payload", lambda: _FakePayload(True, data))
    assert cdv.read_hook_command() == ""


def test_unknown_command_is_treated_as_an_invocation():
    # Fail conservative: when the command cannot be read, the check runs.
    assert cdv.is_open_draft_invocation(None) is True
    assert cdv.is_open_draft_invocation("") is False


# --- check_stacked_really ------------------------------------------------------------

@pytest.mark.parametrize("body", ["", "No filler here.", "I really liked it."])
def test_one_really_or_none_is_allowed(body):
    assert cdv.check_stacked_really(body) == []


def test_two_reallys_are_flagged_with_the_count():
    out = cdv.check_stacked_really("Really good. I really liked it. Really.")
    assert len(out) == 1
    assert '"really" appears 3 times' in out[0]


# --- extract_body ------------------------------------------------------------------

def test_body_is_the_text_after_the_marker_stripped():
    content = "TO: a@example.com\nSUBJECT: hi\nBODY:\n\n  Hello there.  \n\n"
    assert cdv.extract_body(content) == "Hello there."


def test_no_marker_returns_the_whole_content_unchanged():
    content = "  no headers at all  \n"
    assert cdv.extract_body(content) == content


def test_marker_at_the_very_start_is_found():
    assert cdv.extract_body("BODY:hello") == "hello"


# --- load_personal_recipients ------------------------------------------------------

def test_missing_allowlist_file_is_an_empty_set(monkeypatch, tmp_path):
    monkeypatch.setattr(cdv, "PERSONAL_RECIPIENTS_FILE", tmp_path / "absent.txt")
    got = cdv.load_personal_recipients()
    assert isinstance(got, set) and got == set()


def test_unreadable_allowlist_file_is_an_empty_set(monkeypatch, tmp_path):
    d = tmp_path / "is-a-directory.txt"
    d.mkdir()
    monkeypatch.setattr(cdv, "PERSONAL_RECIPIENTS_FILE", d)
    got = cdv.load_personal_recipients()
    assert isinstance(got, set) and got == set()


def test_allowlist_file_is_lowercased_without_comments_or_blanks(monkeypatch, tmp_path):
    f = tmp_path / "personal.txt"
    f.write_text("# family\n\n  Spouse@Example.com \nfriend@example.com\n   # note\n",
                 encoding="utf-8")
    monkeypatch.setattr(cdv, "PERSONAL_RECIPIENTS_FILE", f)
    assert cdv.load_personal_recipients() == {"spouse@example.com", "friend@example.com"}


# --- check_provenance ----------------------------------------------------------------

def _marker(tmp_path, text="follow-up\n", age=0.0):
    src = tmp_path / ".pending-draft.source"
    src.write_text(text, encoding="utf-8")
    if age:
        t = time.time() - age
        os.utime(src, (t, t))
    return src


def test_missing_marker_names_the_skills(monkeypatch, tmp_path):
    monkeypatch.setattr(cdv, "SOURCE_FILE", tmp_path / ".pending-draft.source")
    out = cdv.check_provenance(INVOKE)
    assert len(out) == 1
    assert out[0].startswith("No skill provenance marker")


@pytest.mark.parametrize("skill", sorted(cdv.ALLOWED_SKILLS))
def test_fresh_marker_for_an_allowed_skill_is_clean(monkeypatch, tmp_path, skill):
    monkeypatch.setattr(cdv, "SOURCE_FILE", _marker(tmp_path, skill + "\nextra line\n"))
    assert cdv.check_provenance() == []


def test_marker_a_little_under_the_age_limit_is_clean(monkeypatch, tmp_path):
    monkeypatch.setattr(cdv, "SOURCE_FILE",
                        _marker(tmp_path, age=cdv.SOURCE_MAX_AGE_SECONDS - 30))
    assert cdv.check_provenance() == []


def test_marker_past_the_age_limit_is_stale(monkeypatch, tmp_path):
    monkeypatch.setattr(cdv, "SOURCE_FILE",
                        _marker(tmp_path, age=cdv.SOURCE_MAX_AGE_SECONDS + 60))
    out = cdv.check_provenance()
    assert len(out) == 1 and out[0].startswith("Stale provenance marker")


def test_marker_slightly_in_the_future_is_within_the_grace(monkeypatch, tmp_path):
    monkeypatch.setattr(cdv, "SOURCE_FILE", _marker(tmp_path, age=-5))
    assert cdv.check_provenance() == []


def test_marker_far_in_the_future_is_rejected(monkeypatch, tmp_path):
    monkeypatch.setattr(cdv, "SOURCE_FILE", _marker(tmp_path, age=-120))
    out = cdv.check_provenance()
    assert len(out) == 1 and "future timestamp" in out[0]


def test_empty_marker_is_unreadable(monkeypatch, tmp_path):
    monkeypatch.setattr(cdv, "SOURCE_FILE", _marker(tmp_path, ""))
    assert cdv.check_provenance() == [
        "Unreadable provenance marker. Re-invoke the drafting skill."]


def test_marker_naming_an_unknown_skill_is_rejected(monkeypatch, tmp_path):
    monkeypatch.setattr(cdv, "SOURCE_FILE", _marker(tmp_path, "inline-chat\n"))
    out = cdv.check_provenance()
    assert len(out) == 1 and 'unknown skill "inline-chat"' in out[0]


# --- main() ------------------------------------------------------------------------

def _setup(monkeypatch, tmp_path, body="Thanks for the note.", to="casey@example.com",
           marker="follow-up\n", command=INVOKE, personal=(), gate=None):
    # Pinned, never the real files: run from the repo, VOICE_REFERENCE and the user list
    # resolve to the main checkout's private copies (S7 r3 note), so these tests would
    # judge by the owner's own gate. gate="owner" writes the owner's paste (owner_gate_text).
    voice_ref = tmp_path / "voice-reference.md"
    if gate == "owner":
        voice_ref.write_text("# Voice\n\n" + cdv.owner_gate_text(), encoding="utf-8")
    elif gate is not None:
        voice_ref.write_text(gate, encoding="utf-8")
    monkeypatch.setattr(cdv, "VOICE_REFERENCE", voice_ref)
    monkeypatch.setitem(cdv.load_user_table.__globals__, "USER_TABLE_PATH",
                        tmp_path / "no-user-list.txt")
    draft = tmp_path / ".pending-draft.txt"
    draft.write_text(f"TO: {to}\nSUBJECT: Re: hello\nBODY:\n{body}\n", encoding="utf-8")
    source = tmp_path / ".pending-draft.source"
    if marker is not None:
        source.write_text(marker, encoding="utf-8")
    allow = tmp_path / ".personal-recipients.txt"
    allow.write_text("".join(a + "\n" for a in personal), encoding="utf-8")
    monkeypatch.setattr(cdv, "DRAFT_FILE", draft)
    monkeypatch.setattr(cdv, "SOURCE_FILE", source)
    monkeypatch.setattr(cdv, "PERSONAL_RECIPIENTS_FILE", allow)
    monkeypatch.setattr(cdv, "read_hook_command", lambda: command)
    # Isolate from the owner's live files: a `## Voice Gate` in the real
    # framework/voice-reference.md replaces the built-in rules (D8), and a real
    # data/user-phrases.txt adds rows. These tests pin the built-in rules.
    monkeypatch.setattr(cdv, "VOICE_REFERENCE", tmp_path / "absent-voice-reference.md")
    monkeypatch.setitem(cdv.load_user_table.__globals__, "USER_TABLE_PATH",
                        tmp_path / "absent-user-phrases.txt")
    monkeypatch.delenv("DRAFT_OVERRIDE", raising=False)
    return draft


def _main(capsys):
    with pytest.raises(SystemExit) as exc:
        cdv.main()
    return exc.value.code, capsys.readouterr().err


def test_clean_draft_exits_zero_explicitly(monkeypatch, tmp_path, capsys):
    _setup(monkeypatch, tmp_path)
    code, err = _main(capsys)
    assert code == 0 and err == ""


def test_voice_violation_blocks_with_line_match_and_fix(monkeypatch, tmp_path, capsys):
    _setup(monkeypatch, tmp_path, body="First line.\nI genuinely enjoyed it.", gate="owner")
    code, err = _main(capsys)
    assert code == 2
    assert err.startswith("BLOCKED: tools/.pending-draft.txt contains voice anti-patterns.")
    assert "Line 2:" in err and "genuinely" in err and "(your Voice Gate)" in err
    assert "Match:" in err and "Fix:" in err


def test_stacked_really_blocks_end_to_end_under_the_owners_gate(monkeypatch, tmp_path, capsys):
    _setup(monkeypatch, tmp_path, body="Really good call. I really liked the plan.",
           gate="owner")
    code, err = _main(capsys)
    assert code == 2
    assert 'keep at most one "really" per email' in err


def test_one_really_passes_under_the_owners_gate(monkeypatch, tmp_path, capsys):
    _setup(monkeypatch, tmp_path, body="I really liked the plan.", gate="owner")
    code, err = _main(capsys)
    assert code == 0, err


# --- no fallback to the owner's rules (owner ruling 2026-11-29, 20:07/20:12) ---------

OWNER_ONLY = "I genuinely enjoyed it — the plan; I really, really liked it."


def test_with_no_voice_gate_the_owners_rules_do_not_run(monkeypatch, tmp_path, capsys):
    _setup(monkeypatch, tmp_path, body=OWNER_ONLY)
    code, err = _main(capsys)
    assert code == 0, f"a user with no Voice Gate was judged by the owner's rules: {err!r}"


def test_a_voice_reference_without_a_gate_section_runs_no_owner_rules(monkeypatch, tmp_path, capsys):
    _setup(monkeypatch, tmp_path, body=OWNER_ONLY,
           gate="# Voice\n\n## Voice Rules\n\n- Short sentences.\n")
    code, err = _main(capsys)
    assert code == 0, err


def test_with_no_voice_gate_their_phrase_list_still_blocks(monkeypatch, tmp_path, capsys):
    _setup(monkeypatch, tmp_path, body="Per my last note, here it is.")
    user_list = tmp_path / "user-phrases.txt"
    user_list.write_text("\\bper my last\\b\tall\task again plainly\n", encoding="utf-8")
    monkeypatch.setitem(cdv.load_user_table.__globals__, "USER_TABLE_PATH", user_list)
    code, err = _main(capsys)
    assert code == 2 and "ask again plainly" in err, err


def test_in_process_tests_never_read_the_real_voice_reference(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    assert Path(cdv.VOICE_REFERENCE).resolve().is_relative_to(tmp_path.resolve())
    assert Path(cdv.load_user_table.__globals__["USER_TABLE_PATH"]).resolve().is_relative_to(
        tmp_path.resolve())


def test_body_violations_without_gate_rows_judges_by_the_user_list_only():
    assert cdv.body_violations(OWNER_ONLY, None, []) == []
    assert cdv.body_violations(OWNER_ONLY, [], []) == []


# --- the owner's paste: his former rules as his own Voice Gate -------------------------

def _owner_gate_rows(tmp_path):
    ref = tmp_path / "owner-voice-reference.md"
    ref.write_text("# Voice\n\n## Voice Rules\n\n- x\n\n" + cdv.owner_gate_text(), encoding="utf-8")
    return ref, cdv.load_voice_gate(ref)


def test_owner_gate_rows_equal_patterns_row_for_row(tmp_path):
    import re
    _ref, rows = _owner_gate_rows(tmp_path)
    assert len(rows) == len(cdv.PATTERNS) + 1
    for (rx, _desc, fix), (gate_rx, scope, rep) in zip(cdv.PATTERNS, rows):
        assert gate_rx.pattern == rx.pattern and rep == fix and scope == "all"
        if not rx.flags & re.IGNORECASE:
            # Gate rows compile case-insensitively; equal only for a letter-free pattern.
            assert not re.search(r"[A-Za-z]", rx.pattern), rx.pattern
    assert rows[-1][0].pattern == cdv.STACKED_REALLY_ROW[0]


def test_owner_gate_blocks_every_former_owner_rule_end_to_end(monkeypatch, tmp_path, capsys):
    body = ("I genuinely and truly, honestly, structurally — liked it; just wanted to say it.\n"
            "Circling back, just checking in. The load-bearing part stuck with me.\n")
    _setup(monkeypatch, tmp_path, body=body, gate="owner")
    code, err = _main(capsys)
    assert code == 2
    for needle in ("genuinely", "truly", "honestly", "structurally", "—", ";",
                   "just wanted to", "circl", "just checking in", "load", "stuck"):
        assert needle in err, needle


def test_owner_gate_text_does_not_ungate_his_voice_reference(tmp_path):
    """A file naming the banned-phrase rule or its checkers is exempt from
    check_banned_phrase as a whole (FILE_MARKER); the paste must not make his voice
    reference such a file."""
    cbp = cdv.load_user_table.__globals__
    assert not cbp["FILE_MARKER"].search(cdv.owner_gate_text())


def test_owner_gate_text_carries_the_pleasantry_opt_in(tmp_path):
    ref, _rows = _owner_gate_rows(tmp_path)
    assert cdv.pleasantry_opted_in(ref) is True


# --- the pleasantry opt-in reader (one definition, used by check_draft_pleasantry) ----

@pytest.mark.parametrize("text,expected", [
    ("## Voice Gate\n\npleasantry-check: on\n", True),
    ("## Voice Gate\n\nPleasantry-Check:  ON \n", True),
    ("## Voice Gate (mine)\n\n   pleasantry-check: on\n```\n\\bx\\b\tall\ty\n```\n", True),
    ("## Voice Gate\n\npleasantry-check: off\n", False),
    ("## Voice Gate\n\npleasantry-check: on please\n", False),
    ("## Voice Gate\n\n    pleasantry-check: on\n", False),
    ("## Voice Gate\n\n```\npleasantry-check: on\n```\n", False),
    ("## Voice Rules\n\npleasantry-check: on\n\n## Voice Gate\n\nnone\n", False),
    ("## Voice Gate\n\nx\n\n## Exemplars\n\npleasantry-check: on\n", False),
    ("pleasantry-check: on\n", False),
    ("# Voice\n\n", False),
])
def test_pleasantry_opt_in_is_read_only_from_the_voice_gate_section(tmp_path, text, expected):
    ref = tmp_path / "voice-reference.md"
    ref.write_text(text, encoding="utf-8")
    assert cdv.pleasantry_opted_in(ref) is expected


def test_pleasantry_opt_in_is_false_for_a_missing_or_unreadable_file(tmp_path):
    assert cdv.pleasantry_opted_in(tmp_path / "absent.md") is False
    d = tmp_path / "a-directory.md"
    d.mkdir()
    assert cdv.pleasantry_opted_in(d) is False


def test_pleasantry_opt_in_ignores_a_malformed_gate_row(tmp_path):
    ref = tmp_path / "voice-reference.md"
    ref.write_text("## Voice Gate\n\npleasantry-check: on\n\n```\nnot a row\n```\n", encoding="utf-8")
    assert cdv.pleasantry_opted_in(ref) is True


def test_pleasantry_opt_in_reads_the_hooks_voice_reference_by_default(monkeypatch, tmp_path):
    ref = tmp_path / "voice-reference.md"
    ref.write_text("## Voice Gate\n\npleasantry-check: on\n", encoding="utf-8")
    monkeypatch.setattr(cdv, "VOICE_REFERENCE", ref)
    assert cdv.pleasantry_opted_in() is True


def test_override_bypasses_a_blocking_draft(monkeypatch, tmp_path, capsys):
    _setup(monkeypatch, tmp_path, body="I genuinely enjoyed it.", marker=None, gate="owner")
    monkeypatch.setenv("DRAFT_OVERRIDE", "1")
    code, _ = _main(capsys)
    assert code == 0


def test_override_other_than_one_does_not_bypass(monkeypatch, tmp_path, capsys):
    _setup(monkeypatch, tmp_path, body="I genuinely enjoyed it.", gate="owner")
    monkeypatch.setenv("DRAFT_OVERRIDE", "yes")
    code, _ = _main(capsys)
    assert code == 2


def test_unrelated_bash_command_is_not_checked(monkeypatch, tmp_path, capsys):
    _setup(monkeypatch, tmp_path, body="I genuinely enjoyed it.", marker=None,
           command="ls tools/")
    code, err = _main(capsys)
    assert code == 0 and err == ""


def test_no_draft_file_fails_open(monkeypatch, tmp_path, capsys):
    draft = _setup(monkeypatch, tmp_path, marker=None)
    draft.unlink()
    code, err = _main(capsys)
    assert code == 0 and err == ""


def test_unreadable_draft_fails_open(monkeypatch, tmp_path, capsys):
    _setup(monkeypatch, tmp_path, marker=None)
    d = tmp_path / "draft-is-a-directory"
    d.mkdir()
    monkeypatch.setattr(cdv, "DRAFT_FILE", d)
    code, err = _main(capsys)
    assert code == 0 and err == ""


def test_missing_provenance_blocks_before_content(monkeypatch, tmp_path, capsys):
    _setup(monkeypatch, tmp_path, body="I genuinely enjoyed it.", marker=None)
    code, err = _main(capsys)
    assert code == 2
    assert err.startswith(
        "BLOCKED: tools/.pending-draft.txt was created outside an approved drafting skill.")
    assert "No skill provenance marker" in err
    assert "voice anti-patterns" not in err


def test_personal_recipient_skips_provenance_but_not_voice(monkeypatch, tmp_path, capsys):
    _setup(monkeypatch, tmp_path, to="spouse@example.com", marker=None,
           personal=("spouse@example.com",))
    code, err = _main(capsys)
    assert code == 0, err
    _setup(monkeypatch, tmp_path, to="spouse@example.com", marker=None,
           personal=("spouse@example.com",), body="See you at six; bring the map.",
           gate="owner")
    code, err = _main(capsys)
    assert code == 2 and '";"' in err


def test_mixed_recipients_stay_gated(monkeypatch, tmp_path, capsys):
    _setup(monkeypatch, tmp_path, to="spouse@example.com, casey@example.com", marker=None,
           personal=("spouse@example.com",))
    code, err = _main(capsys)
    assert code == 2 and "No skill provenance marker" in err


def test_empty_body_exits_zero(monkeypatch, tmp_path, capsys):
    _setup(monkeypatch, tmp_path, body="   \n  ")
    code, err = _main(capsys)
    assert code == 0 and err == ""


# --- the script entry point ----------------------------------------------------------

def test_running_the_script_blocks_a_bad_draft(tmp_path):
    """`python3 tools/check_draft_voice.py` must reach main(). Runs a COPY from tmp_path,
    so its DRAFT_FILE and SOURCE_FILE are the temp ones, never the real pending draft.
    The copy sits in tmp_path/tools/, so its voice reference is tmp_path/framework/'s,
    which holds the owner's paste: the draft is judged by that gate, not the real one."""
    tools = tmp_path / "tools"
    tools.mkdir()
    for name in ("check_draft_voice.py", "check_banned_phrase.py", "hook_command_lint.py",
                 "hook_runtime.py", "shell_tokens.py", "vault_paths.py"):
        shutil.copy(TOOLS / name, tools / name)
    (tmp_path / "framework").mkdir()
    (tmp_path / "framework" / "voice-reference.md").write_text(
        "# Voice\n\n" + cdv.owner_gate_text(), encoding="utf-8")
    (tools / ".pending-draft.txt").write_text(
        "TO: casey@example.com\nSUBJECT: hi\nBODY:\nI genuinely enjoyed it.\n",
        encoding="utf-8")
    (tools / ".pending-draft.source").write_text("follow-up\n", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k != "DRAFT_OVERRIDE"}
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": INVOKE}})
    r = subprocess.run([sys.executable, str(tools / "check_draft_voice.py")],
                       input=payload, capture_output=True, text=True, env=env, timeout=60)
    assert r.returncode == 2, r.stderr
    assert "voice anti-patterns" in r.stderr


# --- r1b.F2: an unclosed fence must not hide the Voice Gate silently ------------------
# A fence opened above `## Voice Gate` and never closed swallowed the section: no rules
# and no message, where the old hook fell back to the owner's rules. Now it blocks.

# A ~~~ fence is closed only by ~~~, so the ``` block below stays inside it: the
# '## Voice Gate' heading and its rows are all hidden in a fence that never closes.
UNCLOSED_ABOVE_GATE = ("# Voice\n\n## Voice Rules\n\n~~~\nan example never closed\n\n"
                       "## Voice Gate\n\npleasantry-check: on\n\n```\n\\bawesome\\b\tall\tx\n```\n")


def test_an_unclosed_fence_hiding_the_voice_gate_raises(tmp_path):
    ref = tmp_path / "voice-reference.md"
    ref.write_text(UNCLOSED_ABOVE_GATE, encoding="utf-8")
    with pytest.raises(cdv.TableError) as exc:
        cdv.load_voice_gate(ref)
    assert "fence" in str(exc.value) and "Voice Gate" in str(exc.value)


def test_an_unclosed_fence_hiding_the_voice_gate_blocks_the_draft(monkeypatch, tmp_path, capsys):
    _setup(monkeypatch, tmp_path, body="Thanks for the note.", gate=UNCLOSED_ABOVE_GATE)
    code, err = _main(capsys)
    assert code == 2, err
    assert "cannot read your rules" in err and "fence" in err, err


def test_a_closed_fence_holding_a_voice_gate_line_still_does_not_switch(tmp_path):
    ref = tmp_path / "voice-reference.md"
    ref.write_text("## Voice Rules\n\n```\n## Voice Gate\n```\n", encoding="utf-8")
    assert cdv.load_voice_gate(ref) is None


def test_an_unclosed_fence_with_no_voice_gate_inside_it_is_not_an_error(tmp_path):
    ref = tmp_path / "voice-reference.md"
    ref.write_text("## Voice Rules\n\n```\nnever closed, no gate below\n", encoding="utf-8")
    assert cdv.load_voice_gate(ref) is None


# --- r2.F1: the realistic shape. A stray ``` above a real Voice Gate is "closed" by the
# gate's own ``` row opener, and the gate's closer then opens a fence to end of file.
# The r1b fix reset its flag on that close and returned "no rules" silently.

STRAY_BACKTICKS_ABOVE_GATE = ("# Voice\n\n## Voice Rules\n\n```\na stray example never closed\n\n"
                              "## Voice Gate\n\npleasantry-check: on\n\n```\n"
                              "\\bawesome\\b\tall\tx\n```\n")


def test_a_stray_backtick_fence_hiding_the_voice_gate_raises(tmp_path):
    ref = tmp_path / "voice-reference.md"
    ref.write_text(STRAY_BACKTICKS_ABOVE_GATE, encoding="utf-8")
    with pytest.raises(cdv.TableError) as exc:
        cdv.load_voice_gate(ref)
    assert "fence" in str(exc.value) and "Voice Gate" in str(exc.value)


def test_a_stray_backtick_fence_hiding_the_voice_gate_blocks_the_draft(monkeypatch, tmp_path,
                                                                        capsys):
    _setup(monkeypatch, tmp_path, body="Thanks for the note.", gate=STRAY_BACKTICKS_ABOVE_GATE)
    code, err = _main(capsys)
    assert code == 2, err
    assert "cannot read your rules" in err and "fence" in err, err


def test_a_closed_fence_with_a_gate_line_then_a_real_gate_still_loads(tmp_path):
    """A documentation example (closed fence) above a real Voice Gate: the file ends
    closed, so the example is text and the real section's rows load."""
    ref = tmp_path / "voice-reference.md"
    ref.write_text("## Voice Rules\n\n```\n## Voice Gate\n```\n\n## Voice Gate\n\n"
                   "```\n\\bawesome\\b\tall\tx\n```\n", encoding="utf-8")
    rows = cdv.load_voice_gate(ref)
    assert [rx.pattern for rx, _s, _r in rows] == ["\\bawesome\\b"]
