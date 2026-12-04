#!/usr/bin/env python3
"""Tests for tools/check_email_block_in_chat.py, the Stop hook that blocks an email body
drafted inline in any assistant message since the user's last typed prompt (P17; CLAUDE.md Hard Rule: never draft email bodies
inline; ruled as a Stop hook 2026-12-02 14:33).

Block and clean pairs per tools/HOOK_AUTHORING.md. Names are generic placeholders (public
repo). The signature line uses the owner name because the imported shape requires it.
"""
import ast
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import check_email_block_in_chat as h  # noqa: E402
import check_email_via_skill as twin  # noqa: E402

DRAFT = "Hi Sam,\n\nThanks for the call today. Happy to send the deck by Friday.\n\nBest,\nNick"
SUBJECT_DRAFT = "Subject: Quick follow-up\n\nThe deck is attached.\n\nThanks,\nNick"
PENDING = "/repo/tools/.pending-draft.txt"
ARCHIVE = "/repo/output/acme/120226-follow-up-sam.md"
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


def _transcript(tmp_path, records):
    p = tmp_path / "t.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
    return str(p)


def _env(extra=None):
    env = {k: v for k, v in os.environ.items() if k != h.OVERRIDE_ENV}
    env.update(extra or {})
    env["PYTHONPATH"] = os.pathsep.join([os.path.dirname(h.__file__),
                                         os.path.dirname(twin.__file__)])
    return env


def _hook(stdin, env_extra=None):
    r = subprocess.run([sys.executable, h.__file__], input=stdin, capture_output=True,
                       text=True, env=_env(env_extra), timeout=30)
    return r.returncode, r.stderr


def _run(tmp_path, records, env_extra=None, payload_extra=None):
    payload = {"transcript_path": _transcript(tmp_path, records), "hook_event_name": "Stop"}
    payload.update(payload_extra or {})
    return _hook(json.dumps(payload), env_extra)


def _heredoc(path, body):
    return f"cd /repo && cat > {path} <<'EOF'\nTO: sam@example.com\nBODY:\n{body}\nEOF"


# ---- block cases -------------------------------------------------------------------

def test_blocks_inline_greeting_draft(tmp_path):
    rc, err = _run(tmp_path, [_assistant("Here is a draft:\n\n" + DRAFT)])
    assert rc == 2
    assert "BLOCKED check_email_block_in_chat" in err
    assert "Hi Sam," in err


def test_blocks_inline_subject_draft(tmp_path):
    rc, _ = _run(tmp_path, [_assistant(SUBJECT_DRAFT)])
    assert rc == 2


def test_blocks_fenced_draft_with_no_draft_file(tmp_path):
    rc, _ = _run(tmp_path, [_assistant("```\n" + DRAFT + "\n```")])
    assert rc == 2


def test_blocks_inline_draft_repeated_in_two_final_messages(tmp_path):
    """Org control 2026-12-02: text shown in an earlier message is never evidence."""
    first = [_user("draft it"), _assistant(DRAFT)]
    rc1, _ = _run(tmp_path, first)
    rc2, _ = _run(tmp_path, first + [_user("again"), _assistant(DRAFT)])
    assert (rc1, rc2) == (2, 2)


@pytest.mark.parametrize("path", ["/repo/output/notes.md", "/repo/data/networking.md",
                                  "/repo/inbox/x.md"])
def test_blocks_draft_written_to_a_non_draft_path(tmp_path, path):
    # networking.md and inbox/ are on the twin's write allowlist but are not draft files
    recs = [_use("w1", "Write", {"file_path": path, "content": DRAFT}), _assistant(DRAFT)]
    rc, _ = _run(tmp_path, recs)
    assert rc == 2


def test_blocks_draft_that_differs_from_the_staged_file(tmp_path):
    staged = DRAFT.replace("Friday", "Monday")
    recs = [_use("w1", "Write", {"file_path": PENDING, "content": staged}),
            _assistant("### Message\n" + DRAFT)]
    rc, _ = _run(tmp_path, recs)
    assert rc == 2


def test_blocks_heredoc_to_a_non_draft_path(tmp_path):
    recs = [_use("b1", "Bash", {"command": _heredoc("output/notes.md", DRAFT)}),
            _assistant(DRAFT)]
    rc, _ = _run(tmp_path, recs)
    assert rc == 2


def test_blocks_bash_that_names_a_draft_path_without_writing_it(tmp_path):
    cmd = "echo '" + DRAFT + "' > /dev/null; ls tools/.pending-draft.txt"
    rc, _ = _run(tmp_path, [_use("b1", "Bash", {"command": cmd}), _assistant(DRAFT)])
    assert rc == 2


@pytest.mark.parametrize("tool,inp", [
    ("Read", {"file_path": ARCHIVE}),
    ("Bash", {"command": "cat tools/.pending-draft.txt"}),
])
def test_blocks_draft_only_read_back_not_staged(tmp_path, tool, inp):
    recs = [_use("r1", tool, inp), _result("r1", DRAFT), _assistant(DRAFT)]
    rc, _ = _run(tmp_path, recs)
    assert rc == 2


def test_blocks_second_block_when_only_the_first_is_staged(tmp_path):
    other = DRAFT.replace("Sam", "Alex").replace("deck", "memo")
    recs = [_use("w1", "Write", {"file_path": PENDING, "content": DRAFT}),
            _assistant(DRAFT + "\n\nAnd one more:\n\n" + other)]
    rc, err = _run(tmp_path, recs)
    assert rc == 2
    assert "Hi Alex," in err


def test_blocks_source_read_marker_without_an_image_read(tmp_path):
    block = "```\n--- source-read: Screenshot 1.png ---\n" + DRAFT + "\n```"
    rc, _ = _run(tmp_path, [_assistant(block)])
    assert rc == 2


def test_blocks_source_read_marker_when_the_image_was_read_in_an_earlier_turn(tmp_path):
    block = "```\n--- source-read: Screenshot 9.png ---\n" + DRAFT + "\n```"
    recs = [_use("r1", "Read", {"file_path": SHOT}), _result("r1", "img"),
            _user("now write to Sam"), _assistant(block)]
    rc, _ = _run(tmp_path, recs)
    assert rc == 2


@pytest.mark.parametrize("name, inp", [
    ("Read", {"file_path": "/repo/tools/check_email_via_skill.py"}),
    ("Read", {"file_path": "/repo/output/acme/notes.md"}),
    ("Grep", {"pattern": "Hi Sam", "path": "/repo/output"}),
    ("Glob", {"pattern": "*.png", "path": "/Users/x/Documents/screenshots"}),
])
def test_only_an_image_read_opens_the_ss_exemption(tmp_path, name, inp):
    """Mutation m070 (P1 r2, 2026-12-02): with any tool_use counted as an image read, a
    fenced draft behind a source-read marker was exempted after a Read of a .py file."""
    block = "```\n--- source-read: Screenshot 1.png ---\n" + DRAFT + "\n```"
    recs = [_user("write to Sam"), _use("r1", name, inp), _result("r1", "x"), _assistant(block)]
    rc, _ = _run(tmp_path, recs)
    assert rc == 2


def test_a_list_content_user_prompt_closes_the_image_window(tmp_path):
    """Mutation m045 (P1 r2): Claude Code records a typed prompt as a LIST of text blocks
    as well as a string. A list-content prompt must end the turn that read the image, as a
    string prompt does (test above)."""
    block = "```\n--- source-read: Screenshot 9.png ---\n" + DRAFT + "\n```"
    prompt = {"type": "user", "message": {"role": "user", "content": [
        {"type": "text", "text": "now write to Sam"}]}}
    recs = [_use("r1", "Read", {"file_path": SHOT}), _result("r1", "img"), prompt,
            _assistant(block)]
    rc, _ = _run(tmp_path, recs)
    assert rc == 2


def test_clean_ss_transcription_of_a_resized_scratch_copy(tmp_path):
    block = "```\n--- source-read: Screenshot 2026-10-13 at 12.17.37 PM.png ---\n" + DRAFT + "\n```"
    recs = [_user("/ss"), _use("r1", "Read", {"file_path": "/tmp/scratchpad/ss-1217.png"}),
            _result("r1", "img"), _assistant(block)]
    rc, _ = _run(tmp_path, recs)
    assert rc == 0


def test_blocks_source_read_marker_outside_a_fence(tmp_path):
    text = "--- source-read: Screenshot 2026-11-16 at 10.17.15 AM.png ---\n" + DRAFT
    rc, _ = _run(tmp_path, [_use("r1", "Read", {"file_path": SHOT}), _assistant(text)])
    assert rc == 2


def test_blocks_a_draft_in_the_final_message(tmp_path):
    rc, _ = _run(tmp_path, [_assistant("ok"), _assistant(DRAFT)])
    assert rc == 2


# ---- clean cases -------------------------------------------------------------------

def test_clean_unfenced_skill_display_of_heredoc_staged_draft(tmp_path):
    recs = [_use("b1", "Bash", {"command": _heredoc("tools/.pending-draft.txt", DRAFT)}),
            _result("b1", ""),
            _assistant("## Follow-Up Draft\n\n### Message\n" + DRAFT + "\n\n---\n**Quality Gate:** ok")]
    rc, _ = _run(tmp_path, recs)
    assert rc == 0


def test_clean_display_of_written_archive_draft(tmp_path):
    recs = [_use("w1", "Write", {"file_path": ARCHIVE, "content": "# Brief\n\n" + DRAFT}),
            _assistant(DRAFT)]
    rc, _ = _run(tmp_path, recs)
    assert rc == 0


def test_clean_fenced_quote_of_written_draft(tmp_path):
    recs = [_use("w1", "Write", {"file_path": PENDING,
                                 "content": "TO: sam@example.com\nBODY:\n" + DRAFT}),
            _assistant("Staged draft:\n\n```\n" + DRAFT + "\n```")]
    rc, _ = _run(tmp_path, recs)
    assert rc == 0


def test_clean_display_after_edit_of_draft(tmp_path):
    recs = [_use("e1", "Edit", {"file_path": PENDING, "old_string": "x", "new_string": DRAFT}),
            _assistant(DRAFT)]
    rc, _ = _run(tmp_path, recs)
    assert rc == 0


def test_clean_ss_transcription_of_a_sent_email(tmp_path):
    block = ("Here is its text:\n\n```\n--- source-read: Screenshot 2026-11-16 at 10.17.15 AM.png ---\n"
             "From: Nick to Sam 10:17 AM\n" + DRAFT + "\n```")
    rc, _ = _run(tmp_path, [_use("r1", "Read", {"file_path": SHOT}), _assistant(block)])
    assert rc == 0


@pytest.mark.parametrize("text", [
    "Hi Sam,\nBest,\nNick",                       # opener and signoff, no body
    "I said Hi Sam, on the call.\n\nBest,\nNick",  # greeting not on its own line
    "Thanks for the update. I will send the deck.",
    "Hi Sam,\n\nThe deck is attached.",            # no signoff
    "The subject line should be short.\n\nBest,\nNick",
    "",
])
def test_clean_non_email_shapes(tmp_path, text):
    rc, _ = _run(tmp_path, [_assistant(text)])
    assert rc == 0


def test_blocks_a_draft_in_an_earlier_message_of_the_same_turn(tmp_path):
    """P17 (2026-12-02): flipped from test_clean_draft_in_earlier_message_only, which pinned
    the P1 gap (Fable run 14 F1). Both messages are in one turn, so both reached the user."""
    rc, _ = _run(tmp_path, [_assistant(DRAFT), _assistant("Sent to the skill instead.")])
    assert rc == 2


def test_override_and_stop_hook_active(tmp_path):
    rc, _ = _run(tmp_path, [_assistant(DRAFT)], env_extra={h.OVERRIDE_ENV: "1"})
    assert rc == 0
    rc, _ = _run(tmp_path, [_assistant(DRAFT)], payload_extra={"stop_hook_active": True})
    assert rc == 0


def test_fail_open_on_bad_payload():
    rc, _ = _hook("not json")
    assert rc == 0


@pytest.mark.parametrize("inp", [
    {"file_path": 7, "content": DRAFT},
    {"file_path": ["/repo/tools/.pending-draft.txt"], "content": DRAFT},
    {"file_path": PENDING, "content": 12},
    {"file_path": PENDING, "content": None, "new_string": {"x": 1}},
])
def test_non_string_tool_fields_do_not_crash(tmp_path, inp):
    """Codex r1b F1 (P0): a non-string file_path crashed the hook (exit 1). Such a field
    is absent: the draft is not staged, so the block still exits 2."""
    rc, err = _run(tmp_path, [_use("w1", "Write", inp), _assistant(DRAFT)])
    assert rc == 2, err


@pytest.mark.parametrize("cmd", [5, None, ["cat > tools/.pending-draft.txt"]])
def test_non_string_bash_command_does_not_crash(tmp_path, cmd):
    rc, err = _run(tmp_path, [_use("b1", "Bash", {"command": cmd}), _assistant(DRAFT)])
    assert rc == 2, err


def test_non_utf8_transcript_does_not_crash(tmp_path):
    p = tmp_path / "t.jsonl"
    p.write_bytes(b"\xff\xfe garbage\n" + (json.dumps(_assistant(DRAFT)) + "\n").encode())
    rc, err = _hook(json.dumps({"transcript_path": str(p)}))
    assert rc in (0, 2), err


def test_missing_transcript_is_clean(tmp_path):
    rc, _ = _hook(json.dumps({"transcript_path": str(tmp_path / "absent.jsonl")}))
    assert rc == 0


# ---- units -------------------------------------------------------------------------

@pytest.mark.parametrize("cmd,expected", [
    ("cat > tools/.pending-draft.txt <<'EOF'", True),
    ("cat>/repo/tools/.pending-draft.txt", True),
    ("printf x >> 'tools/.pending-draft.txt'", True),
    ("printf x | tee -a output/acme/120226-cold-outreach-sam.md", True),
    ("cat tools/.pending-draft.txt", False),
    ("python3 tools/open_draft.py", False),
    ("cat > output/acme/notes.md", False),
    ("cat > data/networking.md", False),
])
def test_stages_draft(cmd, expected):
    assert h.stages_draft(cmd) is expected


def test_split_fences_unclosed_fence_runs_to_end():
    outside, blocks = h.split_fences("a\n```\nHi Sam,\nbody")
    assert "Hi Sam" not in outside
    assert blocks == ["Hi Sam,\nbody"]


def test_split_fences_mismatched_closer_does_not_close():
    outside, blocks = h.split_fences("```\nx\n~~~\ny\n```\nz")
    assert blocks == ["x\n~~~\ny"]
    assert outside.endswith("z")


# ---- one definition ----------------------------------------------------------------

def test_shapes_and_draft_paths_are_the_twins_objects():
    twin_shapes = {pat for pat, _ in twin.EMAIL_SHAPE_PATTERNS}
    for p in (h.SUBJECT, h.GREETING, h.SIGNOFF):
        assert p in twin_shapes
    assert all(any(p is q for q in twin.ALLOWLIST_PATTERNS) for p in h.DRAFT_PATHS)
    assert len(h.DRAFT_PATHS) == 2


# The hook's ONLY regex sources: none of them describes an email or a draft path.
_ALLOWED_PATTERNS = {
    r"^(?:[ \t]*(?:>[ \t]?|[-*+][ \t]+|\d{1,3}[.)][ \t]+))*[ \t]*",  # Markdown line container
    r"\*\*|__",                                                 # bold markers
    r"^ {0,3}(`{3,}|~{3,})",                                   # fence opener
    r"(?:>>?|\btee\b(?:\s+-a)?)\s*['\"]?([^\s'\";&|<>()]+)",   # shell redirect target
    r"^--- source-read: (.+?) ---[ \t]*$",                     # /ss marker
    r"\.(?:png|jpe?g|gif|webp|heic)$",                         # image extension
}
# String literals allowed to name email or draft words: the labels and selectors that
# PICK the twin's own pattern objects. Anything else is a local definition.
_ALLOWED_SELECTORS = {"Subject:", "Hi <Name>", "Best/Thanks", "pending-draft", "cold-outreach"}
_EMAIL_WORDS = ("subject", "hi ", "hey", "dear", "hello", "best", "thanks", "regards",
                "cheers", "nick", "pending-draft", "follow-up", "cold-outreach",
                "draft-email", "cover-letter", "body:")
_RE_FUNCS = {"compile", "search", "match", "fullmatch", "finditer", "findall", "sub",
             "subn", "split"}


def _hook_tree():
    return ast.parse(Path(h.__file__).read_text(encoding="utf-8"))


def test_hook_regexes_are_exactly_its_four_non_email_patterns():
    """1.F1 (Codex r1, 2026-12-02): scanning re.compile for chosen words let a local
    matcher through. Every regex literal in the hook must be one of the four allowed."""
    found = set()
    for node in ast.walk(_hook_tree()):
        if isinstance(node, ast.Call) and getattr(node.func, "attr", None) in _RE_FUNCS \
                and getattr(getattr(node.func, "value", None), "id", None) == "re" \
                and node.args and isinstance(node.args[0], ast.Constant) \
                and isinstance(node.args[0].value, str):
            found.add(node.args[0].value)
    assert found == _ALLOWED_PATTERNS


def test_hook_has_no_email_literal_outside_selectors_and_messages():
    """A matcher built without re (startswith, in, ==) still needs a literal."""
    tree = _hook_tree()
    skip = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef)) and ast.get_docstring(node):
            skip.add(id(node.body[0].value))
        if isinstance(node, ast.Call) and getattr(node.func, "attr", None) in ("write", "print"):
            skip.update(id(n) for n in ast.walk(node))
        if isinstance(node, ast.Raise):
            skip.update(id(n) for n in ast.walk(node))
    bad = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) \
                and id(node) not in skip and node.value not in _ALLOWED_SELECTORS:
            low = node.value.lower()
            bad += [(node.value, w) for w in _EMAIL_WORDS if w in low]
    assert bad == []


def test_selectors_pick_the_twins_patterns():
    labels = {name for _p, name in twin.EMAIL_SHAPE_PATTERNS}
    for sel in ("Subject:", "Hi <Name>", "Best/Thanks"):
        assert sum(1 for n in labels if n.startswith(sel)) == 1


# ---- Fable r1 F1 (P0): a draft inside a Markdown line container (2026-12-02) ----

def _wrap(prefix):
    return "\n".join(prefix + line if line else prefix.rstrip() for line in DRAFT.split("\n"))


@pytest.mark.parametrize("shown", [
    _wrap("> "),                                     # blockquote
    _wrap("    "),                                   # 4-space indented code block
    _wrap("> > "),                                   # nested blockquote
    DRAFT.replace("Hi Sam,", "**Hi Sam,**"),         # bold opener
    DRAFT.replace("Hi Sam,", "- Hi Sam,").replace("Best,", "- Best,").replace("\nNick", "\n- Nick"),
    DRAFT.replace("Hi Sam,", "1. Hi Sam,"),           # ordered-list opener
])
def test_blocks_a_draft_inside_a_markdown_container(tmp_path, shown):
    """RED before the fix: GREETING and SIGNOFF are column-0 anchored, so every shape exited 0."""
    rc, err = _run(tmp_path, [_user("draft a note to Sam"), _assistant("Here it is:\n\n" + shown)])
    assert rc == 2, err


def test_a_blockquoted_draft_that_was_staged_is_exempt(tmp_path):
    rc, _ = _run(tmp_path, [
        _user("draft a note to Sam"),
        _use("w1", "Write", {"file_path": PENDING, "content": DRAFT}),
        _result("w1", "ok"),
        _assistant("Draft staged:\n\n" + _wrap("> "))])
    assert rc == 0


def test_a_bulleted_list_with_no_email_shape_stays_clean(tmp_path):
    text = "Next steps:\n\n- Hi priority: fix the gate\n- Best effort: the replay\n- Nick reviews"
    rc, _ = _run(tmp_path, [_user("plan"), _assistant(text)])
    assert rc == 0


def test_an_indented_block_is_not_read_as_a_ss_fence(tmp_path):
    """Codex via L10, row 2218 F1 (P0): unwrap ran before fence parsing, so this indented
    code block became a real fence and the /ss exemption excused it. RED on f21500ff."""
    inner = "```\n--- source-read: Screenshot 2026-11-16 at 10.17.15 AM.png ---\n" + DRAFT + "\n```"
    shown = "\n".join("    " + line if line else "    " for line in inner.split("\n"))
    rc, err = _run(tmp_path, [_use("r1", "Read", {"file_path": SHOT}), _assistant(shown)])
    assert rc == 2, err


def test_a_real_ss_fence_after_the_order_fix_is_still_exempt(tmp_path):
    block = "```\n--- source-read: Screenshot 2026-11-16 at 10.17.15 AM.png ---\n" + DRAFT + "\n```"
    rc, _ = _run(tmp_path, [_use("r1", "Read", {"file_path": SHOT}), _assistant(block)])
    assert rc == 0


def test_a_blockquoted_fence_is_judged_not_exempted(tmp_path):
    """A ``` inside a blockquote is not a fence on the raw text, so a /ss marker in it
    earns no exemption; the unwrapped draft is judged."""
    inner = "```\n--- source-read: Screenshot 1.png ---\n" + DRAFT + "\n```"
    shown = "\n".join("> " + line for line in inner.split("\n"))
    rc, _ = _run(tmp_path, [_use("r1", "Read", {"file_path": SHOT}), _assistant(shown)])
    assert rc == 2


def test_unwrap_leaves_bare_text_alone():
    assert h.unwrap(DRAFT) == DRAFT
    assert h.unwrap("--- source-read: a.png ---") == "--- source-read: a.png ---"
