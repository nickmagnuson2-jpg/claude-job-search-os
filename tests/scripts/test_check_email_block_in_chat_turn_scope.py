"""P17: check_email_block_in_chat judges every assistant message since the last user prompt.

Origin: Fable run 14 F1 on P1 (2026-12-02). The P1 hook judged only the final assistant
message, so a draft written earlier in the turn, followed by a tool call and a short closing
message, reached the user and exited 0. Red-first: test_blocks_a_draft_earlier_in_the_turn
fails on the P1 copy (sha 52bf9c96) and passes on the P17 copy. The other tests are controls
and pass on both.
"""
import json
import os
import subprocess
import sys

import pytest

import check_email_block_in_chat as h
import check_email_via_skill as twin

DRAFT = "Hi Sam,\n\nThanks for the call today. Happy to send the deck by Friday.\n\nBest,\nNick"
SHOT = "/Users/x/Documents/screenshots/Screenshot 2026-11-16 at 10.17.15 AM.png"


def _assistant(text):
    return {"type": "assistant", "message": {"role": "assistant",
                                             "content": [{"type": "text", "text": text}]}}


def _use(uid, name, inp):
    return {"type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "tool_use", "id": uid, "name": name, "input": inp}]}}


def _result(uid, text):
    return {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": uid, "content": text}]}}


def _user(text):
    return {"type": "user", "message": {"role": "user", "content": text}}


def _run(tmp_path, records):
    p = tmp_path / "t.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k != h.OVERRIDE_ENV}
    env["PYTHONPATH"] = os.pathsep.join([os.path.dirname(h.__file__),
                                         os.path.dirname(twin.__file__)])
    r = subprocess.run([sys.executable, h.__file__],
                       input=json.dumps({"transcript_path": str(p), "hook_event_name": "Stop"}),
                       capture_output=True, text=True, env=env, timeout=30)
    return r.returncode, r.stderr


def test_blocks_a_draft_earlier_in_the_turn(tmp_path):
    """The P1 gap: draft, then a tool call, then a short closing message."""
    recs = [_user("write to Sam"), _assistant(DRAFT),
            _use("r1", "Bash", {"command": "ls"}), _result("r1", "ok"),
            _assistant("Done.")]
    rc, err = _run(tmp_path, recs)
    assert rc == 2
    assert "Hi Sam," in err


def test_a_draft_in_an_earlier_turn_is_not_judged_again(tmp_path):
    """Messages before the last user prompt belong to a turn whose own Stop hook judged them."""
    recs = [_user("write to Sam"), _assistant(DRAFT), _user("never mind, what time is it?"),
            _assistant("It is 5pm.")]
    rc, _ = _run(tmp_path, recs)
    assert rc == 0


def test_a_tool_result_does_not_end_the_turn(tmp_path):
    """A tool result rides on a user record but is not a user prompt."""
    recs = [_user("go"), _assistant(DRAFT), _result("r1", "ok"), _assistant("Done.")]
    rc, _ = _run(tmp_path, recs)
    assert rc == 2


def test_an_opener_and_a_signoff_in_two_messages_do_not_form_a_block(tmp_path):
    """Each message is judged on its own (the docstring's 'a draft split across two
    messages' is still out of reach, so no span is invented across messages)."""
    recs = [_user("go"), _assistant("Hi Sam,\n\nNotes below."),
            _assistant("Status is fine.\n\nBest,\nNick")]
    rc, _ = _run(tmp_path, recs)
    assert rc == 0


def test_a_staged_draft_shown_earlier_in_the_turn_is_exempt(tmp_path):
    """Exemption 1 still applies to every message, not only the last."""
    body = DRAFT
    stage = f"cd /repo && cat > /repo/tools/.pending-draft.txt <<'EOF'\nTO: sam@example.com\nBODY:\n{body}\nEOF"
    recs = [_user("draft to Sam"), _use("b1", "Bash", {"command": stage}), _result("b1", ""),
            _assistant("### Message\n\n" + body), _use("r1", "Bash", {"command": "ls"}),
            _result("r1", "ok"), _assistant("Staged above.")]
    rc, _ = _run(tmp_path, recs)
    assert rc == 0


def test_a_ss_transcription_earlier_in_the_turn_is_exempt(tmp_path):
    """Exemption 2 still applies to every message in the turn."""
    block = "```\n--- source-read: Screenshot 1.png ---\n" + DRAFT + "\n```"
    recs = [_user("/ss"), _use("r1", "Read", {"file_path": SHOT}), _result("r1", "img"),
            _assistant(block), _use("r2", "Bash", {"command": "ls"}), _result("r2", "ok"),
            _assistant("That is the email you received.")]
    rc, _ = _run(tmp_path, recs)
    assert rc == 0


def _meta(text):
    return {"type": "user", "isMeta": True, "message": {"role": "user", "content": text}}


def _notification(text):
    return {"type": "user", "origin": {"kind": "task-notification"},
            "message": {"role": "user", "content": text}}


def _compact(text):
    return {"type": "user", "isCompactSummary": True, "message": {"role": "user", "content": text}}


def _human(text):
    return {"type": "user", "origin": {"kind": "human"}, "message": {"role": "user", "content": text}}


@pytest.mark.parametrize("injected", [
    _meta("<system-reminder>a reminder</system-reminder>"),
    _notification("<task-notification>done</task-notification>"),
    _compact("This session is being continued from a previous conversation."),
], ids=["isMeta", "task-notification", "compact-summary"])
def test_an_injected_record_mid_turn_does_not_end_the_turn(tmp_path, injected):
    """Fable run 15 F1 (P0): the harness appends user records the user did not type. They
    are not prompts (tools/run_metrics.py is_typed), so a draft before one still blocks."""
    recs = [_human("write to Sam"), _assistant(DRAFT), injected, _assistant("Done.")]
    rc, err = _run(tmp_path, recs)
    assert rc == 2
    assert "Hi Sam," in err


@pytest.mark.parametrize("injected", [
    _meta("<system-reminder>a reminder</system-reminder>"),
    _notification("<task-notification>done</task-notification>"),
], ids=["isMeta", "task-notification"])
def test_an_injected_record_after_the_final_text_does_not_let_a_draft_pass(tmp_path, injected):
    """Org ruling 2026-12-02: run against BOTH the P1 and the P17 copy. An injected record
    landing after the final assistant text and before Stop must not hide the draft."""
    recs = [_human("write to Sam"), _assistant(DRAFT), injected]
    rc, err = _run(tmp_path, recs)
    assert rc == 2
    assert "Hi Sam," in err


def test_a_typed_human_prompt_still_ends_the_turn(tmp_path):
    """Control for the narrower boundary: a record with origin.kind human is a prompt."""
    recs = [_human("write to Sam"), _assistant(DRAFT), _human("never mind"), _assistant("OK.")]
    rc, _ = _run(tmp_path, recs)
    assert rc == 0


def test_a_sidechain_assistant_message_is_not_judged(tmp_path):
    """Fable run 15 F4: a subagent's own text, inline as isSidechain, is not the main
    agent's chat, as in check_derived_ratio and run_metrics."""
    side = _assistant(DRAFT)
    side["isSidechain"] = True
    recs = [_human("research Sam"), side, _assistant("Here is the summary.")]
    rc, _ = _run(tmp_path, recs)
    assert rc == 0


SS_BLOCK = "```\n--- source-read: Screenshot 1.png ---\n" + DRAFT + "\n```"


@pytest.mark.parametrize("injected", [
    _meta("<system-reminder>a reminder</system-reminder>"),
    _notification("<task-notification>done</task-notification>"),
], ids=["isMeta", "task-notification"])
def test_an_injected_record_does_not_close_the_image_window(tmp_path, injected):
    """Codex row 2285 F1 (P0): /ss, image Read, an injected record, then the transcription.
    The injected record is not a prompt, so the /ss exemption still applies (exit 0)."""
    recs = [_human("/ss"), _use("r1", "Read", {"file_path": SHOT}), _result("r1", "img"),
            injected, _assistant(SS_BLOCK)]
    rc, _ = _run(tmp_path, recs)
    assert rc == 0


def test_a_typed_prompt_still_closes_the_image_window(tmp_path):
    """Control: an image read in an earlier typed turn does not exempt a later turn."""
    recs = [_human("/ss"), _use("r1", "Read", {"file_path": SHOT}), _result("r1", "img"),
            _assistant("Read it."), _human("now write it out"), _assistant(SS_BLOCK)]
    rc, _ = _run(tmp_path, recs)
    assert rc == 2


def test_a_sidechain_image_read_does_not_open_the_image_window(tmp_path):
    """Codex row 2287 F1 (P0): a subagent's image Read is not the main agent reading it, so a
    main-chat source-read block holding a draft still blocks."""
    side = _use("r1", "Read", {"file_path": SHOT})
    side["isSidechain"] = True
    side_result = _result("r1", "img")
    side_result["isSidechain"] = True
    recs = [_human("write to Sam"), side, side_result, _assistant(SS_BLOCK)]
    rc, err = _run(tmp_path, recs)
    assert rc == 2
    assert "Hi Sam," in err


def test_a_sidechain_staged_draft_still_exempts(tmp_path):
    """Control, org ruling 2026-12-02: the 2287 fix is images only. A draft a subagent staged
    is still staged, so showing it in the main chat stays exempt."""
    stage = f"cd /repo && cat > /repo/tools/.pending-draft.txt <<'EOF'\nTO: sam@example.com\nBODY:\n{DRAFT}\nEOF"
    side = _use("b1", "Bash", {"command": stage})
    side["isSidechain"] = True
    recs = [_human("draft to Sam"), side, _assistant("### Message\n\n" + DRAFT)]
    rc, _ = _run(tmp_path, recs)
    assert rc == 0


def test_turn_texts_reads_each_message_since_the_last_prompt(tmp_path):
    p = tmp_path / "t.jsonl"
    recs = [_user("a"), _assistant("one"), _user("b"), _assistant("two"),
            _use("x", "Bash", {"command": "ls"}), _result("x", "ok"), _assistant("three")]
    p.write_text("\n".join(json.dumps(r) for r in recs) + "\n{not json\n", encoding="utf-8")
    assert h.turn_texts(str(p)) == ["two", "three"]
    assert h.turn_texts(str(tmp_path / "missing.jsonl")) == []
    assert h.turn_texts("") == []


# --- P17 mutation r1 survivors (org rule 2026-12-02: a killing test per test-gap survivor) ---
# Each test names the r1 mutant it kills; r2 is the red-first record. m021 (L216, the continue
# after a user record) is equivalent at turn_texts' boundary: without it, `if role != "assistant":
# continue` fires for role "user" and the loop continues the same way.

def _turn(tmp_path, records):
    p = tmp_path / "t.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
    return h.turn_texts(str(p))


def test_is_typed_prompt_returns_false_not_none():
    """m002 (L176) and m005 (L178): the boundary is a bool, not a falsy None."""
    tool_result = [{"type": "tool_result", "tool_use_id": "x", "content": "ok"}]
    assert h._is_typed_prompt({"type": "user"}, tool_result) is False
    assert h._is_typed_prompt({"type": "user", "isMeta": True}, "a reminder") is False
    assert h._is_typed_prompt({"type": "user"}, "typed") is True


def test_turn_texts_with_no_path_returns_empty_without_opening():
    """m008 (L195): None and "" return [] before open(); open(None) would raise TypeError."""
    assert h.turn_texts(None) == []
    assert h.turn_texts("") == []


def test_a_non_assistant_record_with_text_is_not_read(tmp_path):
    """m022 (L217) and m025 (L218): a system record holding a draft is not an assistant text."""
    recs = [_user("hi"), {"type": "system", "message": {"role": "system", "content": DRAFT}}]
    assert _turn(tmp_path, recs) == []


def test_an_assistant_record_with_string_content_is_read(tmp_path):
    """m026 (L219): string content is the message text."""
    recs = [_user("hi"), {"type": "assistant", "message": {"role": "assistant", "content": "plain"}}]
    assert _turn(tmp_path, recs) == ["plain"]


def test_content_that_is_neither_string_nor_list_adds_nothing(tmp_path):
    """m029 (L221: None iterated, TypeError) and m031 (L225: the previous text re-appended)."""
    recs = [_user("hi"), _assistant("first"),
            {"type": "assistant", "message": {"role": "assistant", "content": None}},
            {"type": "assistant", "message": {"role": "assistant", "content": {"k": 1}}}]
    assert _turn(tmp_path, recs) == ["first"]


def test_a_turn_with_no_block_never_reads_session_evidence(tmp_path, monkeypatch):
    """m044 (L303) and m046 (L305): main()'s rule that the transcript is read again only when
    a block is present. In process, so the monkeypatch reaches the hook."""
    import hook_runtime
    p = tmp_path / "t.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in [_user("hi"), _assistant("It is 5pm.")]) + "\n",
                 encoding="utf-8")
    monkeypatch.delenv(h.OVERRIDE_ENV, raising=False)
    monkeypatch.setattr(h, "read_payload", lambda: hook_runtime.Payload(
        ok=True, data={"transcript_path": str(p), "hook_event_name": "Stop"}))

    def _boom(_path):
        raise AssertionError("session_evidence read for a turn with no email block")
    monkeypatch.setattr(h, "session_evidence", _boom)
    assert h.main() == 0


def test_the_in_process_harness_still_blocks_a_draft(tmp_path, monkeypatch):
    """Control for the test above: the same in-process main() blocks a real draft, so its exit 0
    is the early return and not a harness that can never block."""
    import hook_runtime
    p = tmp_path / "t.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in [_user("hi"), _assistant(DRAFT)]) + "\n",
                 encoding="utf-8")
    monkeypatch.delenv(h.OVERRIDE_ENV, raising=False)
    monkeypatch.setattr(h, "read_payload", lambda: hook_runtime.Payload(
        ok=True, data={"transcript_path": str(p), "hook_event_name": "Stop"}))
    assert h.main() == 2
