"""check_draft_voice.py: whose rules judge a draft (D8) and the user's own phrase list (E4).

D8 (owner ruling 2026-11-29): a second user's drafts are judged against their own voice
reference, not the owner's rules. The switch is a `## Voice Gate` section in
<repo root>/framework/voice-reference.md. Without one, the owner's rules run as before.
E4: rows of data/user-phrases.txt block in drafts too, read through the one loader in
check_banned_phrase.py.

Every case runs the hook as a subprocess inside a fixture clone (a temp tree holding a
copy of tools/), so the clone's own framework/ and data/ are the ones read and the real
repo's files are never touched. With STAGED_HOOKS_DIR set, the staged check_*.py files
replace their copies in the clone (brief rule 5: a guard change is tested before install).
"""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO_TOOLS = Path(__file__).resolve().parents[2] / "tools"


def _copy_tools(src, dest):
    """Tracked files only (tools/new_guard.copy_tracked_tools): never gitignored tokens."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("new_guard_copy", REPO_TOOLS / "new_guard.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.copy_tracked_tools(Path(src), Path(dest))
INVOKE = "PYTHONIOENCODING=utf-8 python3 tools/open_draft.py"

OWNER_ONLY_BODY = "Thanks for the time today — it helped; I will send the deck Friday.\n"
GATE = (
    "## Voice Gate\n\n"
    "Rows my drafts must not contain. One per line: pattern, scope, replacement.\n\n"
    "```\n"
    "\\bawesome\\b\tall\tsay what was good about it\n"
    "\\bper my last\\b\tall\task the question again plainly\n"
    "```\n"
)


def _clone(tmp_path, *, voice_reference=None, user_list=None):
    root = tmp_path / "clone"
    tools = root / "tools"
    _copy_tools(REPO_TOOLS, tools)
    staged = os.environ.get("STAGED_HOOKS_DIR")
    if staged:
        for pattern in ("check_*.py", "mannered-phrases.txt"):
            for candidate in Path(staged).glob(pattern):
                shutil.copyfile(candidate, tools / candidate.name)
    for leftover in (".pending-draft.txt", ".pending-draft.source", ".personal-recipients.txt"):
        (tools / leftover).unlink(missing_ok=True)
    if voice_reference is not None:
        (root / "framework").mkdir()
        (root / "framework" / "voice-reference.md").write_text(voice_reference, encoding="utf-8")
    if user_list is not None:
        (root / "data").mkdir()
        (root / "data" / "user-phrases.txt").write_text(user_list, encoding="utf-8")
    return root


def _draft(root, body):
    (root / "tools" / ".pending-draft.txt").write_text(
        "TO: someone@example.com\nSUBJECT: Hello\nBODY:\n" + body, encoding="utf-8")
    source = root / "tools" / ".pending-draft.source"
    source.write_text("cold-outreach\n", encoding="utf-8")
    os.utime(source, (time.time(), time.time()))
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": INVOKE}})
    env = {k: v for k, v in os.environ.items() if k != "DRAFT_OVERRIDE"}
    r = subprocess.run([sys.executable, str(root / "tools" / "check_draft_voice.py")],
                       input=payload, capture_output=True, text=True, cwd=root, env=env)
    return r.returncode, r.stderr


def _voice_ref(gate=""):
    return ("# Voice Reference\n\n## Voice Rules\n\n- Short sentences.\n\n" + gate
            + "\n## Exemplars\n\n### Cold outreach\n> Hi there.\n")


# --- no fallback to the owner's rules (owner ruling 2026-11-29, 20:07/20:12) ----------
# A user's voice rules come from that user's own email corpus. Without a Voice Gate
# only the user's own phrase list judges their drafts; the owner keeps his rules as his
# own gate.

def test_without_a_voice_gate_the_owners_rules_do_not_run(tmp_path):
    root = _clone(tmp_path, voice_reference=_voice_ref())
    code, err = _draft(root, OWNER_ONLY_BODY)
    assert code == 0, f"judged by the owner's rules without a Voice Gate: {err!r}"


def test_without_a_voice_reference_file_the_owners_rules_do_not_run(tmp_path):
    root = _clone(tmp_path)
    assert _draft(root, OWNER_ONLY_BODY)[0] == 0


def test_without_a_voice_gate_their_phrase_list_still_blocks(tmp_path):
    root = _clone(tmp_path, user_list="\\bper my last\\b\tall\task the question again plainly\n")
    code, err = _draft(root, "Per my last note, here it is.\n")
    assert code == 2 and "ask the question again plainly" in err, err


def _owner_paste():
    """owner_gate_text() of the hook under test, from a throwaway clone's tools/."""
    import importlib.util
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        root = _clone(Path(d))
        spec = importlib.util.spec_from_file_location(
            "cdv_paste", root / "tools" / "check_draft_voice.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod.owner_gate_text()


def test_the_owners_paste_keeps_his_rules(tmp_path):
    root = _clone(tmp_path, voice_reference=_voice_ref(_owner_paste()))
    code, err = _draft(root, OWNER_ONLY_BODY)
    assert code == 2, err
    assert "—" in err and ";" in err and "(your Voice Gate)" in err, err
    assert _draft(root, "Thanks for the time today. I will send the deck Friday.\n")[0] == 0


# --- D8: their own Voice Gate replaces the owner's rules ------------------------------

def test_users_voice_gate_replaces_the_owners_rules(tmp_path):
    """A user whose sent mail uses dashes and semicolons; the owner's rules would block it."""
    root = _clone(tmp_path, voice_reference=_voice_ref(GATE))
    code, err = _draft(root, OWNER_ONLY_BODY)
    assert code == 0, f"the user's own punctuation was judged by the owner's rules: {err!r}"


def test_users_voice_gate_rows_block_with_their_replacement(tmp_path):
    root = _clone(tmp_path, voice_reference=_voice_ref(GATE))
    code, err = _draft(root, "That launch was awesome.\n")
    assert code == 2, err
    assert "say what was good about it" in err and "your Voice Gate" in err, err


def test_the_stacked_really_count_is_the_owners_gate_row_only(tmp_path):
    body = "I really liked it and really want to help.\n"
    assert _draft(_clone(tmp_path / "a", voice_reference=_voice_ref()), body)[0] == 0
    assert _draft(_clone(tmp_path / "b", voice_reference=_voice_ref(GATE)), body)[0] == 0
    owner = _clone(tmp_path / "c", voice_reference=_voice_ref(_owner_paste()))
    assert _draft(owner, body)[0] == 2
    assert _draft(owner, "I really liked it.\n")[0] == 0


def test_an_empty_voice_gate_means_only_their_phrase_list(tmp_path):
    root = _clone(tmp_path, voice_reference=_voice_ref("## Voice Gate\n\nNothing yet.\n"))
    assert _draft(root, OWNER_ONLY_BODY)[0] == 0


def test_a_malformed_voice_gate_row_blocks_and_says_where(tmp_path):
    bad = "## Voice Gate\n\n```\nawesome\tsay what was good\n```\n"
    root = _clone(tmp_path, voice_reference=_voice_ref(bad))
    code, err = _draft(root, "Hello.\n")
    assert code == 2, err
    assert "cannot read your rules" in err and "Voice Gate" in err, err


def test_rows_outside_a_fence_and_other_sections_are_not_rules(tmp_path):
    text = ("## Voice Rules\n\n```\n\\bhello\\b\tall\tnope\n```\n\n"
            "## Voice Gate\n\nawesome\tall\tthis line is prose, not a row\n\n"
            "```\n\\bawesome\\b\tall\tsay what was good\n```\n\n"
            "## Exemplars\n\n```\n\\bthanks\\b\tall\tnope\n```\n")
    root = _clone(tmp_path, voice_reference=text)
    assert _draft(root, "Hello, and thanks.\n")[0] == 0
    assert _draft(root, "That was awesome.\n")[0] == 2


def test_a_fenced_voice_gate_heading_does_not_switch_the_rules(tmp_path):
    # A fenced '## Voice Gate' line is text, not a heading: the fenced row after it is
    # not a gate row, so "awesome" passes.
    text = "## Voice Rules\n\n```\n## Voice Gate\n```\n\n```\n\\bawesome\\b\tall\tx\n```\n"
    root = _clone(tmp_path, voice_reference=text)
    assert _draft(root, "That launch was awesome.\n")[0] == 0


# --- E4: their phrase list blocks under either rule set --------------------------------

USER_LIST = "# my corrections\n\\bI\\ read\\ how\\b\tauthored\tstate what you read and why\n"


@pytest.mark.parametrize("gate", ["", GATE])
def test_users_phrase_list_blocks_in_drafts(tmp_path, gate):
    root = _clone(tmp_path, voice_reference=_voice_ref(gate), user_list=USER_LIST)
    code, err = _draft(root, "I read how you scaled support.\n")
    assert code == 2, err
    assert "state what you read and why" in err and "corrected twice" in err, err


def test_a_malformed_phrase_list_blocks_and_names_the_writer(tmp_path):
    root = _clone(tmp_path, user_list="only one field\n")
    code, err = _draft(root, "Hello.\n")
    assert code == 2, err
    assert "user_phrases_write.py" in err, err


def test_both_hooks_share_one_loader():
    """One definition: the draft hook imports the banned-phrase hook's loader."""
    root = REPO_TOOLS
    staged = os.environ.get("STAGED_HOOKS_DIR")
    text = (Path(staged) if staged else root).joinpath("check_draft_voice.py").read_text()
    assert "from check_banned_phrase import TableError, load_user_table, parse_rows" in text
    assert "def load_user_table" not in text and "def parse_rows" not in text


def test_the_template_voice_gate_section_switches_the_rules(tmp_path):
    """framework/templates/private-layer/voice-gate-section.md, pasted as written, works."""
    sample = (REPO_TOOLS.parent / "framework" / "templates" / "private-layer"
              / "voice-gate-section.md").read_text(encoding="utf-8")
    section = sample[sample.index("## Voice Gate"):]
    root = _clone(tmp_path, voice_reference=_voice_ref(section))
    assert _draft(root, OWNER_ONLY_BODY)[0] == 0
    code, err = _draft(root, "Great to meet you!\n")
    assert code == 2 and "end the sentence with a period" in err, err
    assert _draft(root, "I will circle  back next week.\n")[0] == 2


# --- Fable round 1 on da4adb16: 1.F3 (worktree), 1.F6 (heading suffix) ---------------

def test_a_voice_gate_heading_with_a_suffix_still_switches_the_rules(tmp_path):
    """1.F6: '## Voice Gate (my rows)' fell back to the owner's rules silently."""
    gate = GATE.replace("## Voice Gate\n", "## Voice Gate (my rows)\n")
    root = _clone(tmp_path, voice_reference=_voice_ref(gate))
    assert _draft(root, OWNER_ONLY_BODY)[0] == 0
    assert _draft(root, "That launch was awesome.\n")[0] == 2


def test_a_heading_that_only_starts_with_voice_gate_does_not_switch(tmp_path):
    root = _clone(tmp_path, voice_reference=_voice_ref(GATE.replace("## Voice Gate\n",
                                                                    "## Voice Gateway notes\n")))
    assert _draft(root, "That launch was awesome.\n")[0] == 0   # its rows are not gate rows


def test_in_a_linked_worktree_the_hook_reads_the_main_checkouts_files(tmp_path):
    """1.F3: data/ and framework/voice-reference.md are gitignored and live in the main checkout."""
    main = _clone(tmp_path)
    g = ["-c", "user.email=t@example.com", "-c", "user.name=t"]
    for args in (["init", "-q"], g + ["add", "tools"], g + ["commit", "-qm", "x"],
                 ["worktree", "add", "-q", str(tmp_path / "wt")]):
        subprocess.run(["git", *args], cwd=main, check=True, capture_output=True)
    (main / "framework").mkdir()
    (main / "framework" / "voice-reference.md").write_text(_voice_ref(GATE), encoding="utf-8")
    (main / "data").mkdir()
    (main / "data" / "user-phrases.txt").write_text(USER_LIST, encoding="utf-8")
    wt = tmp_path / "wt"
    assert _draft(wt, OWNER_ONLY_BODY)[0] == 0, "the user's Voice Gate in the main checkout was not read"
    code, err = _draft(wt, "I read how you scaled support.\n")
    assert code == 2 and "state what you read and why" in err, err
