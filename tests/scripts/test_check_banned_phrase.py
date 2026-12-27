"""Tests for tools/check_banned_phrase.py — the banned-phrase Write|Edit content hook.

The hook blocks (exit 2) when the load/bearing compound appears in content being
written to a prose surface Nick reads, and stays clean (exit 0) for fixtures, for
writes that document the ban, for code files, and for the `old_string` half of an
Edit (so an existing violation can be edited away).

The ORIGIN case is pinned below: the verbatim heading from
output/acme/050526-partner-call-prep.md, one of the Sunday-Monday prep docs Nick was
reading on 2026-05-25 when he banned the phrase.
"""
import atexit
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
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


def _script_under_test() -> Path:
    """The hook these tests judge: the repo's own, or a staged candidate.

    A guard change is staged outside tools/ until its owner installs it (brief rule 5).
    With STAGED_HOOKS_DIR set, the repo's tools/ is copied into a throwaway temp tree
    and every check_*.py in that directory replaces its copy there, so the staged hook
    runs beside the same table and shared modules it will run beside once installed.
    The repo's tools/ is never written. A staged mannered-phrases.txt replaces the
    shipped table too.

    The tree is built in every run, staged or not: the hook reads its private table
    from the main checkout's data/ (DATA_ROOT), so run from the repo it would judge by
    the owner's real private rows, and in a fresh clone by none. In a temp tree (not a
    git worktree) DATA_ROOT is the tree's root, which holds the fixture rows below.
    """
    root = Path(tempfile.mkdtemp(prefix="banned-phrase-hooks-"))
    atexit.register(shutil.rmtree, root, ignore_errors=True)
    tree = root / "tools"
    _copy_tools(REPO_TOOLS, tree)
    staged = os.environ.get("STAGED_HOOKS_DIR")
    if staged:
        for pattern in ("check_*.py", "mannered-phrases.txt"):
            for candidate in Path(staged).glob(pattern):
                shutil.copyfile(candidate, tree / candidate.name)
    (root / "data").mkdir()
    shutil.copyfile(PRIVATE_FIXTURE, root / "data" / "mannered-phrases.txt")
    return tree / "check_banned_phrase.py"


# The rows the shipped table held before the owner's rows moved to his private table
# (owner ruling 2026-11-29). They are this file's test policy, loaded as the PRIVATE
# table, so every mechanism test below also exercises the private-table path.
PRIVATE_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "banned-phrase-private-table.txt"
SCRIPT = _script_under_test()

# Import the hook as a module so the two pure functions can be asserted directly.
# Importing it must NOT execute main(): main() reads stdin, so an import-time run
# would blow up collection. That is exactly what pins the __main__ guard.
_spec = importlib.util.spec_from_file_location("check_banned_phrase", SCRIPT)
hook = importlib.util.module_from_spec(_spec)
_saved_path = list(sys.path)
_saved_modules = set(sys.modules)
_spec.loader.exec_module(hook)  # kills IF_TRUE on `if __name__ == "__main__":` (L187)
# The hook puts its own (temp) tools/ first on sys.path; undo it so later test files
# do not see a second tools/ (test_no_tool_name_shadows_a_stdlib_or_installed_module).
sys.path[:] = _saved_path
# Modules the hook loaded from the temp tree (hook_runtime, vault_paths) go too: a later
# test file in this process that imports one would get the copy, not the repo's file.
for _name in set(sys.modules) - _saved_modules:
    if (getattr(sys.modules[_name], "__file__", None) or "").startswith(str(SCRIPT.parent)):
        del sys.modules[_name]

# The fixture rows, loaded the way the hook loads a table (loader-added \b). The
# shipped table now holds no rows; test_the_shipped_table_* below pin that.
TABLE = hook.load_table(PRIVATE_FIXTURE)

# Verbatim line from an origin-era prep doc (output/acme/050526-partner-call-prep.md).
ORIGIN_LINE = (
    "## The two answers that need sharpening (load-bearing — see "
    "[050526-casey-prep-soft-answers.md](050526-casey-prep-soft-answers.md) for full prep)"
)
ORIGIN_PATH = "output/acme/050526-partner-call-prep.md"


def _run(tool_name: str, tool_input: dict):
    payload = json.dumps({"tool_name": tool_name, "tool_input": tool_input})
    r = subprocess.run([sys.executable, str(SCRIPT)],
                       input=payload, capture_output=True, text=True)
    return r.returncode, r.stderr


def _write(path: str, content: str):
    return _run("Write", {"file_path": path, "content": content})


# --- the blocking verdict, asserted with named expectations ------------------
# Deliberately FIRST in the file. The mutation harness runs pytest with `-x`, so the
# first failing test is the one that classifies the kill, and a bare `assert code == 2`
# renders under `--tb=line` as `file:52: assert 0 == 2` — the word "AssertionError"
# never appears, so a real assertion kill is reported as a weak (crash) kill. Carrying
# a message on each assert makes the failure say WHICH property of the verdict broke.

def test_blocking_verdict_reports_exit_code_count_line_and_reason():
    code, err = _write("output/acme/082526-prep.md",
                       "intro line\nthe load-bearing claim\n")
    assert code == 2, f"expected BLOCK (exit 2), got exit {code}; stderr={err!r}"
    assert "BLOCKED (banned phrase)" in err, f"verdict header missing from stderr: {err!r}"
    assert "1 occurrence(s)" in err, f"occurrence count wrong in stderr: {err!r}"
    assert "line 2:" in err, f"line number of the hit missing from stderr: {err!r}"
    assert "'load-bearing'" in err, f"matched text missing from stderr: {err!r}"
    assert "the thing that matters" in err, f"replacement missing from stderr: {err!r}"
    assert "output/acme/082526-prep.md" in err, f"target path missing from stderr: {err!r}"


def test_clean_prose_produces_no_verdict_at_all():
    code, err = _write("output/acme/082526-prep.md",
                       "intro line\nthe claim that matters is pricing\n")
    assert code == 0, f"expected CLEAN (exit 0), got exit {code}; stderr={err!r}"
    assert err == "", f"a clean write must print nothing to stderr, got {err!r}"


# --- ORIGIN: the incident that created the rule -----------------------------

def test_blocks_the_origin_prep_doc_line():
    code, err = _write(ORIGIN_PATH, "# Partner call prep\n\n" + ORIGIN_LINE + "\n")
    assert code == 2
    assert "BLOCKED (banned phrase)" in err
    assert "the thing that matters" in err


def test_allows_the_origin_line_rewritten():
    clean = ORIGIN_LINE.replace("(load-bearing — see", "(the two that matter — see")
    code, _ = _write(ORIGIN_PATH, "# Partner call prep\n\n" + clean + "\n")
    assert code == 0


# --- should BLOCK (exit 2) --------------------------------------------------

@pytest.mark.parametrize("content", [
    'The load-bearing claim is the pricing one.',
    'This is a load bearing assumption.',          # space form (Nick's spelling)
    'That paragraph is Load-Bearing for the case.',  # casing
    'the load_bearing constraint',                 # underscore
    'a loadbearing risk',                          # no separator
    'X is load-bearing.',                          # predicate form
    'ok line\nanother ok line\nthe load-bearing insight is here',  # not first line
])
def test_blocks_banned_compound(content):
    code, err = _write("output/acme/082526-prep.md", content)
    assert code == 2, err


def test_blocks_memory_write():
    code, _ = _write(
        "/Users/x/.claude/projects/p/memory/reference_thing.md",
        "The load-bearing part of the argument is section 3.",
    )
    assert code == 2


def test_blocks_edit_new_string():
    code, _ = _run("Edit", {
        "file_path": "framework/analysis-method.md",
        "old_string": "the key insight",
        "new_string": "the load-bearing insight",
    })
    assert code == 2


def test_blocks_multiedit_second_edit():
    code, _ = _run("MultiEdit", {
        "file_path": "docs/usage.md",
        "edits": [
            {"old_string": "a", "new_string": "clean text"},
            {"old_string": "b", "new_string": "the load-bearing step"},
        ],
    })
    assert code == 2


def test_reports_every_occurrence_and_line_numbers():
    code, err = _write(
        "output/acme/082526-prep.md",
        "the load-bearing claim\nfine line\nthe load-bearing risk\n",
    )
    assert code == 2
    assert "2 occurrence(s)" in err
    assert "line 1:" in err and "line 3:" in err


# --- should stay CLEAN (exit 0) ---------------------------------------------

@pytest.mark.parametrize("path,content", [
    # the rewrite the rule prescribes
    ("output/acme/082526-prep.md", "The claim that matters is the pricing one."),
    ("output/acme/082526-prep.md", "The binding constraint is headcount."),
    # near-miss words must not trip a substring matcher
    ("output/acme/082526-prep.md", "download bearings for the rig"),
    ("output/acme/082526-prep.md", "overload bearingless designs"),
    ("output/acme/082526-prep.md", "the load balancer bearing the traffic"),
    # non-prose surfaces are judged elsewhere
    ("tools/check_draft_voice.py", 'r"\\bload[\\s-]?bearing\\b"'),
    ("data/pipeline.json", '{"note": "load-bearing"}'),
    # fixtures carry the bad pattern on purpose
    ("tests/fixtures/prep/bad.md", "the load-bearing claim"),
    ("tests/scripts/test_check_draft_voice_t10.py.md", "load-bearing"),
    # the rule file itself
    ("memory/feedback_no_load_bearing_vocabulary.md", "load-bearing anywhere"),
])
def test_allows(path, content):
    code, err = _write(path, content)
    assert code == 0, err


@pytest.mark.parametrize("content", [
    'Do not use "load-bearing" — it is an LLM-tell.',
    '"load-bearing" is banned across the vocabulary.',
    "Never use load-bearing in prose Nick reads.",
])
def test_allows_lines_documenting_the_ban(content):
    code, err = _write("memory/index-outreach.md", content)
    assert code == 0, err


def test_allows_whole_file_that_cites_the_rule():
    code, err = _write(
        "output/analysis/082526-voice-audit.md",
        "Per feedback_no_load_bearing_vocabulary, the sweep found "
        "'load-bearing' in 3 prep docs and 'load-bearing' in one handoff.",
    )
    assert code == 0, err


def test_allows_edit_that_removes_an_existing_violation():
    code, err = _run("Edit", {
        "file_path": "output/acme/082526-prep.md",
        "old_string": "the load-bearing insight",
        "new_string": "the key insight",
    })
    assert code == 0, err


# --- fail-open surfaces -----------------------------------------------------

@pytest.mark.parametrize("payload", [
    "not json at all",
    "[]",
    '{"tool_name": "Write", "tool_input": {}}',
    '{"tool_name": "Write", "tool_input": {"file_path": "a.md"}}',
    '{"tool_name": "Bash", "tool_input": {"command": "grep load-bearing ."}}',
    '{"tool_name": "Write", "tool_input": "notadict"}',
])
def test_fails_open(payload):
    r = subprocess.run([sys.executable, str(SCRIPT)],
                       input=payload, capture_output=True, text=True)
    assert r.returncode == 0


# --- which tools contribute content -----------------------------------------

def test_unhandled_tool_contributes_no_content():
    """A tool the hook does not handle yields an empty list, never None."""
    assert hook.new_contents("Bash", {"command": 'echo "load-bearing"'}) == []


def test_edits_payload_from_a_non_multiedit_tool_is_ignored():
    """Only MultiEdit's edits list is read; another tool carrying `edits` is not."""
    payload = {"file_path": "notes.md",
               "edits": [{"old_string": "a", "new_string": "the load-bearing cell"}]}
    assert hook.new_contents("NotebookEdit", payload) == []
    code, err = _run("NotebookEdit", payload)
    assert code == 0, err


# --- violations() returns a LIST on every clean path ------------------------
# Each of these reaches a different early `return []`. `None == []` is False, so
# asserting the empty list (not just falsiness) kills RETURN_NONE on that line —
# main() does `len(hits)` on this value, so the list type is the real contract.

def test_violations_empty_inputs_return_empty_list():
    # kills RETURN_NONE on the empty path/content guard (violations L123).
    assert hook.violations("", "the load-bearing claim", TABLE) == []
    assert hook.violations("output/acme/082526-prep.md", "", TABLE) == []


def test_violations_non_text_suffix_returns_empty_list():
    # kills RETURN_NONE on the suffix guard (violations L125).
    assert hook.violations("tools/check_draft_voice.py", "the load-bearing claim", TABLE) == []


def test_violations_exempt_path_returns_empty_list():
    # kills RETURN_NONE on the EXEMPT_PATH guard (violations L127).
    assert hook.violations("tests/fixtures/prep/bad.md", "the load-bearing claim", TABLE) == []


def test_violations_no_covering_rows_returns_empty_list():
    """kills RETURN_NONE on the `if not rows` guard -- the FIFTH clean path.

    The four tests above cover the four early guards. This one covers the guard
    the series missed, and it was missed for a structural reason worth naming:
    it is UNREACHABLE with the live TABLE. scope_covers() returns True for every
    "all"-scoped row, and the real table has those, so `rows` is never empty no
    matter what path you pass. Reaching it needs a table of ONLY "authored" rows
    plus a path inside AUTHORED_EXEMPT, which is what this builds.

    That is the same trap as an input that fails for a second independent
    reason: a test written with the live fixture cannot observe this guard, and
    no amount of varying the path or content fixes it. The fixture is the thing
    that has to change.
    """
    authored_only = [row for row in TABLE if row[1] == "authored"]
    assert authored_only, "fixture guard: the live table must still carry authored rows"
    # data/reflections/<date>... is inside AUTHORED_EXEMPT, so scope_covers() is
    # False for every row above and the covering set comes out empty.
    assert hook.violations(
        "data/reflections/2026-01-01-note.md",
        "the load-bearing claim",
        authored_only,
    ) == []


def test_violations_ban_documentation_file_returns_empty_list():
    # kills RETURN_NONE on the FILE_MARKER guard (violations L129).
    content = "check_banned_phrase.py flags 'load-bearing' wherever it appears."
    assert hook.violations("output/analysis/082526-audit.md", content, TABLE) == []


def test_violations_reports_line_number_matched_text_and_reason():
    """The blocking path returns one (line_no, matched_text, why) triple per hit."""
    hits = hook.violations("output/acme/082526-prep.md",
                           "clean line\nthe load-bearing claim\n", TABLE)
    assert hits == [(2, "load-bearing", 'the thing that matters')]


# --- the >10 truncation footer ----------------------------------------------

def test_truncates_after_ten_hits_and_counts_the_remainder():
    """11 hits: 10 are listed, and the footer names the 1 that was not."""
    # kills NEGATE_CMP on `len(hits) <= 10` (main L162) — flipped, the footer vanishes.
    code, err = _write("output/acme/082526-prep.md",
                       "".join(f"hit {i} is load-bearing\n" for i in range(1, 12)))
    assert code == 2
    assert "11 occurrence(s)" in err
    assert "line 10:" in err
    assert "line 11:" not in err
    assert "... and 1 more" in err


def test_no_truncation_footer_at_exactly_ten_hits():
    """10 hits is the boundary: every hit is listed and no footer is printed."""
    # kills NEGATE_CMP on `len(hits) <= 10` (main L162) — flipped, "and -0 more" appears.
    code, err = _write("output/acme/082526-prep.md",
                       "".join(f"hit {i} is load-bearing\n" for i in range(1, 11)))
    assert code == 2
    assert "10 occurrence(s)" in err
    assert "line 10:" in err
    assert "more\n" not in err.split("Rewrite, do not reword")[0]


# =============================================================================
# The 2026-09-03 generalization: a scoped table, not one hardcoded phrase.
#
# Every test below names the finding it pins. They came out of a cross-model
# review (output/analysis/090326-codex-*.md) that marked six of eight claims in
# the build plan wrong. A test here that stops failing when its behavior breaks
# is worse than no test, so each asserts the SHIPPED CLI exit code, not a helper.
# =============================================================================

MANNERED_PATH = "output/acme/090326-prep.md"


def test_mannered_phrase_blocks_on_an_authored_surface():
    """A listed mannered phrase in output/ blocks, and names its replacement."""
    code, err = _write(MANNERED_PATH, "The connective tissue here is obvious.\n")
    assert code == 2, f"expected BLOCK, got exit {code}; stderr={err!r}"
    assert "connective tissue" in err, f"matched text missing: {err!r}"
    assert "what actually connects them" in err, f"replacement missing: {err!r}"


def test_north_star_is_deliberately_not_banned():
    """Nick kept 'north star' on 2026-09-03 (94 corpus hits). Pins that decision.

    If someone adds it to the table, this fails and they must re-ask Nick.
    """
    code, err = _write(MANNERED_PATH, "Our north star metric is retention.\n")
    assert code == 0, f"expected clean, got exit {code}; stderr={err!r}"


def test_scope_all_is_not_narrowed_by_the_authored_exemptions():
    """F1: generalizing must not shrink the older load/bearing rule.

    data/voice-corpus/ is exempt for mannered prose. The load/bearing row carries
    scope=all and must still fire there. If a future edit drops per-row scope and
    applies one shared exemption list, this is the test that dies.
    """
    code, err = _write("data/voice-corpus/granola/2026-09-03-call.md",
                       "He said the claim was load-bearing.\n")
    assert code == 2, f"scope=all was narrowed; got exit {code}; stderr={err!r}"


def test_mannered_phrase_is_exempt_on_a_verbatim_transcript():
    """The same path is clean for a scope=authored row: it is someone else's words."""
    code, err = _write("data/voice-corpus/granola/2026-09-03-call.md",
                       "He said it was table stakes for the role.\n")
    assert code == 0, f"expected clean, got exit {code}; stderr={err!r}"


def test_captures_tree_is_exempt_for_authored_scope():
    """captures/ holds other people's verbatim words; a scope=authored row must not fire.

    Origin 2026-09-03: freezing a third party's ChatGPT-written call summary into
    a sibling repo's captures/ tree was blocked on 'force multiplier' inside that person's
    own text. Paraphrasing to satisfy the gate would corrupt the capture, which is
    what a verbatim tree exists to prevent. If a future edit drops the captures/
    alternative from AUTHORED_EXEMPT, this test dies.
    """
    code, err = _write("captures/2026-09-03-call-summary.md",
                       "She called it a long-term growth force multiplier.\n")
    assert code == 0, f"expected clean, got exit {code}; stderr={err!r}"


def test_captures_tree_does_not_narrow_scope_all():
    """captures/ is exempt for mannered prose only. scope=all must still fire there."""
    code, err = _write("captures/2026-09-03-call-summary.md",
                       "He said the assumption was load-bearing.\n")
    assert code == 2, f"scope=all was narrowed by the captures exemption; exit {code}; stderr={err!r}"


def test_captures_must_be_a_path_segment_not_a_substring():
    """A file merely named '...captures...' is not a verbatim tree and stays gated."""
    code, err = _write("output/analysis/what-captures-attention.md",
                       "It was table stakes for the role.\n")
    assert code == 2, f"substring match leaked an exemption; exit {code}; stderr={err!r}"


def test_claude_authored_synthesis_inside_coaching_is_gated():
    """F3: coaching/progress/ holds debriefs Claude writes, so it is NOT exempt.

    Exempting the whole tree would let mannered prose land in a debrief and be
    copied into a gated prep artifact later.
    """
    code, err = _write("coaching/progress/2026-09-03-1000-acme-debrief.md",
                       "Clearing the bar is table stakes.\n")
    assert code == 2, f"laundering path is open; got exit {code}; stderr={err!r}"


def test_synthesized_reflection_is_gated_but_nicks_dated_one_is_not():
    """The underscore prefix is the Claude-voice marker in data/reflections/.

    _longitudinal.md carries `voice: cloud-generated`; a dated file is Nick's.
    """
    synth, err_s = _write("data/reflections/_longitudinal.md", "It moves the needle.\n")
    assert synth == 2, f"_-prefixed synthesis not gated; exit {synth}; stderr={err_s!r}"
    dated, err_d = _write("data/reflections/2026-09-01.md", "It moves the needle for me.\n")
    assert dated == 0, f"Nick's own reflection was gated; exit {dated}; stderr={err_d!r}"


def test_synthesized_person_dossier_is_gated():
    """data/people/ holds synthesized relationship judgments, not quoted words."""
    code, err = _write("data/people/jane-doe.md", "Trust here is table stakes.\n")
    assert code == 2, f"expected BLOCK, got exit {code}; stderr={err!r}"


def test_interaction_log_and_nicks_own_files_are_exempt():
    """networking.md quotes correspondence in full; goals.md is Nick's own writing."""
    for path in ("data/networking.md", "data/goals.md", "data/job-pipeline.md"):
        code, err = _write(path, "She called it table stakes.\n")
        assert code == 0, f"{path} was gated; exit {code}; stderr={err!r}"


def test_the_table_itself_can_be_edited():
    """The denylist must be writable, or the phrases cannot be maintained."""
    code, err = _write("tools/mannered-phrases.txt", "table stakes\tauthored\tthe minimum\n")
    assert code == 0, f"the table blocked its own edit; exit {code}; stderr={err!r}"


def test_block_message_disclaims_semantic_detection():
    """F7: the overclaim must be refused on the operational surface, not only in a docstring.

    A reader who sees a clean exit must not conclude the prose is good.
    """
    _code, err = _write(MANNERED_PATH, "The connective tissue here is obvious.\n")
    assert "NOT a mannered-prose" in err, f"scope disclaimer missing: {err!r}"
    assert "no regex can certify" in err, f"semantic disclaimer missing: {err!r}"


# --- the failure contract (F6): a bad table BLOCKS, never passes, never exits 1 --

def _run_with_table(tmp_path, table_text):
    """Copy the hook beside a controlled table so the shipped one is untouched.

    TABLE_PATH resolves next to the script, which is the injection seam. The
    shipped CLI path stays non-overridable from the payload.
    """
    script = tmp_path / "check_banned_phrase.py"
    script.write_bytes(SCRIPT.read_bytes())
    if table_text is not None:
        (tmp_path / "mannered-phrases.txt").write_bytes(table_text)
    payload = json.dumps({"tool_name": "Write",
                          "tool_input": {"file_path": MANNERED_PATH,
                                         "content": "ordinary sentence\n"}})
    # The copy lives outside tools/, so its sibling-directory `sys.path.insert` finds
    # nothing and the shared `hook_runtime` import fails with exit 1 -- which this
    # helper would report as "the table was rejected", a false pass on 12 tests. The
    # injection seam being tested is TABLE_PATH (still resolved next to the script, in
    # tmp_path); the module search path is not part of it. PYTHONPATH keeps the seam
    # intact and generalises to any future shared module. Found 2026-09-07 when
    # hook_runtime was adopted.
    env = {**os.environ, "PYTHONPATH": str(SCRIPT.parent)}
    r = subprocess.run([sys.executable, str(script)],
                       input=payload, capture_output=True, text=True, env=env)
    return r.returncode, r.stderr


@pytest.mark.parametrize("label,table", [
    ("missing file", None),
    ("no tab separator", b"foo bar baz\n"),
    ("too many fields", b"foo\tall\tbar\tbaz\n"),
    ("unknown scope", b"foo\tsideways\tbar\n"),
    ("empty pattern", b"\tall\tbar\n"),
    ("empty replacement", b"foo\tall\t\n"),
    ("invalid regex", b"foo(\tall\tbar\n"),
    ("invalid utf-8", b"\xff\xfe\x00bad\n"),
])
def test_unusable_table_blocks_with_exit_2(tmp_path, label, table):
    """F6: every load failure is a deliberate exit 2, not 0 and not an uncaught 1.

    Exit 1 is what an uncaught FileNotFoundError or re.error would produce, and it
    is not the documented blocking verdict. Exit 0 would mean a gate that passes
    every write the moment its own policy file breaks.
    """
    code, err = _run_with_table(tmp_path, table)
    assert code == 2, f"{label}: expected exit 2, got {code}; stderr={err!r}"
    assert "mannered-phrases.txt" in err, f"{label}: error does not name the table: {err!r}"


def test_unusable_table_error_does_not_dump_the_table_contents(tmp_path):
    """Name the file, not its rows: the diagnostic must not become a phrase leak."""
    code, err = _run_with_table(tmp_path, b"seekrit-phrase-xyz\tall\tbar\nfoo(\tall\tbar\n")
    assert code == 2
    assert "seekrit-phrase-xyz" not in err, f"table contents leaked into stderr: {err!r}"


def test_a_valid_injected_table_is_actually_used(tmp_path):
    """Pins that the failure tests above prove something.

    Without this, every parametrized case could pass because the copied script is
    broken for an unrelated reason. A clean table must produce a clean exit, and
    its own rows must fire.
    """
    ok, _ = _run_with_table(tmp_path, b"zzz-unlikely-token\tall\treplacement text\n")
    assert ok == 0, "a valid injected table should let an ordinary write through"

    script = tmp_path / "check_banned_phrase.py"
    payload = json.dumps({"tool_name": "Write",
                          "tool_input": {"file_path": MANNERED_PATH,
                                         "content": "contains zzz-unlikely-token here\n"}})
    r = subprocess.run([sys.executable, str(script)],
                       input=payload, capture_output=True, text=True,
                       env={**os.environ, "PYTHONPATH": str(SCRIPT.parent)})
    assert r.returncode == 2, "the injected table's own row did not fire"
    assert "replacement text" in r.stderr


def test_shipped_table_parses_and_carries_both_scopes():
    """The real table must load, and must still contain the load/bearing row.

    A table that lost scope=all entirely would leave the older rule unenforced
    while every mannered-prose test still passed.
    """
    scopes = {scope for _pat, scope, _rep in TABLE}
    assert scopes == {"all", "authored"}, f"shipped table scopes are {scopes}"
    assert any(pat.search("this is load-bearing") for pat, scope, _ in TABLE if scope == "all"), \
        "the load/bearing row is gone from the shipped table"


# =============================================================================
# Figurative role-substitutions (feedback_no_shape_of_role_phrasing), 2026-10-22.
#
# Three table rows, scope=authored. The "shape of the role" band was already
# BLOCKed by check_draft_voice.py, but only on tools/.pending-draft.txt; the 2nd
# fire ("the role rhymes with chief-of-staff") landed in a company note, which no
# gate judged. These rows extend the existing table to every authored surface.
# Permitted literal and adjectival forms are pinned as clean so a widened regex
# that starts eating them fails here.
# =============================================================================

@pytest.mark.parametrize("path, content, replacement", [
    ("data/company-notes/acme.md", "The role rhymes with chief-of-staff.\n",
     "is essentially a X role"),
    ("output/acme/102226-prep.md", "Honestly the shape of the role lines up.\n",
     "the role / the seat / what you described"),
    ("output/acme/102226-prep.md", "It is the shape I like most.\n",
     "name the attribute: scope, team, stage"),
])
def test_figurative_role_substitution_blocks(path, content, replacement):
    code, err = _write(path, content)
    assert code == 2, f"expected BLOCK, got exit {code}; stderr={err!r}"
    assert replacement in err, f"replacement missing: {err!r}"


@pytest.mark.parametrize("content", [
    "It is the same shape as the work I did at Acme.\n",
    "This is a CoS-shaped role.\n",
    "## What is the role shape?\n",
    "The first-month shape is a listening tour.\n",
    "The role is essentially a chief-of-staff role.\n",
    # Hyphenated compound: the noun is "role-title error", not "role". Replay
    # 2026-10-22 found this form in two real dossiers; `\b` alone matched it.
    "This is the exact shape of the role-title error from last week.\n",
    # "work" and "job" were dropped from row 1 (Nick's call, 2026-10-23): here they name
    # the form of the work, not a stand-in for the role.
    "The shape of the work is mostly async writing.\n",
    "The shape of this job changes after the first quarter.\n",
])
def test_permitted_role_comparisons_stay_clean(content):
    code, err = _write("output/acme/102226-prep.md", content)
    assert code == 0, f"permitted form blocked; exit {code}; stderr={err!r}"


def test_figurative_role_substitution_is_exempt_in_interaction_log():
    """networking.md quotes other people's words; scope=authored stands down there."""
    code, err = _write("data/networking.md", "The role rhymes with chief-of-staff.\n")
    assert code == 0, f"interaction log was gated; exit {code}; stderr={err!r}"


# --- N26 addendum (Nick, 2026-11-28): the user's own words in voice-reference exemplars ---
VOICE_REF = "framework/voice-reference.md"


def _voice_ref(exemplar_line: str, rules_line: str = "- Short sentences, 12 words on average.") -> str:
    return ("# Voice Reference\n\n## Voice Rules\n\n" + rules_line + "\n\n"
            "## Exemplars (the generative spine)\n\n### Cold outreach (first contact)\n"
            "> " + exemplar_line + "\n\n## Notes\n\nnothing here\n")


def test_scope_all_phrase_inside_a_verbatim_exemplar_passes():
    content = _voice_ref("That point was the load-bearing part of my pitch.")
    assert hook.violations(VOICE_REF, content, TABLE) == []
    code, _ = _write(VOICE_REF, content)
    assert code == 0, "a user's own email, pasted as an exemplar, must not block the Write"


def test_same_phrase_outside_the_exemplars_still_blocks():
    phrase = "That point was the load-bearing part of my pitch."
    # control: another file
    assert hook.violations("output/analysis/note.md", phrase, TABLE)
    # the Voice Rules section of the same file is written by the model, not the user
    assert hook.violations(VOICE_REF, _voice_ref("Thanks for the call.", "- " + phrase), TABLE)
    # a section after Exemplars is judged again
    after = _voice_ref("Thanks for the call.").replace("nothing here", phrase)
    assert [h[0] for h in hook.violations(VOICE_REF, after, TABLE)] == [len(after.splitlines())]


def test_exemplar_headings_and_other_paths_named_voice_reference_are_judged():
    heading = _voice_ref("Thanks for the call.").replace(
        "### Cold outreach (first contact)", "### The load-bearing outreach")
    assert hook.violations(VOICE_REF, heading, TABLE)
    elsewhere = _voice_ref("That point was the load-bearing part of my pitch.")
    assert hook.violations("output/drafts/voice-reference-notes.md", elsewhere, TABLE)


# --- N26 review fixes (Fable run 1 on n26-voice-exempt-1129 e0caeb9a, 1.F1-1.F5) ---
EXEMPLAR_PHRASE = "That point was the load-bearing part of my pitch."


def test_public_template_named_voice_reference_is_judged():
    """1.F1: only <repo root>/framework/voice-reference.md is the user's own file.

    The public template examples/framework/voice-reference.md is model prose; a
    suffix match exempted its Exemplars section.
    """
    content = _voice_ref(EXEMPLAR_PHRASE)
    assert hook.violations("examples/framework/voice-reference.md", content, TABLE)
    absolute = str(hook.REPO_ROOT / "examples" / "framework" / "voice-reference.md")
    assert hook.violations(absolute, content, TABLE)
    code, err = _write("examples/framework/voice-reference.md", content)
    assert code == 2, f"template exemplar passed the hook; stderr={err!r}"


@pytest.mark.parametrize("path", [
    "output/drafts/framework/voice-reference.md",
    "../framework/voice-reference.md",
    "data/framework/voice-reference.md",
])
def test_prefixed_paths_ending_in_the_voice_reference_are_judged(path):
    """1.F5: a prefix before framework/ is a different file."""
    assert hook.violations(path, _voice_ref(EXEMPLAR_PHRASE), TABLE), path


def test_repo_root_voice_reference_is_exempt_by_absolute_and_relative_path():
    content = _voice_ref(EXEMPLAR_PHRASE)
    for path in (str(hook.REPO_ROOT / "framework" / "voice-reference.md"),
                 "framework/voice-reference.md", "./framework/voice-reference.md"):
        assert hook.violations(path, content, TABLE) == [], path


@pytest.mark.parametrize("closer", [
    "# Appendix",          # level-1 ATX heading
    "##\tNotes",           # tab-separated level-2 heading
    "##",                  # bare level-2 heading
    "   ## Notes",         # indented up to three spaces
    "Notes\n-----",        # setext level 2
    "Notes\n=====",        # setext level 1
])
def test_any_level_one_or_two_heading_closes_the_exemplars_section(closer):
    """1.F2: only '## ' closed the section; anything else left the rest exempt."""
    content = ("## Exemplars\n\n> Thanks for the call.\n\n" + closer + "\n\n"
               + EXEMPLAR_PHRASE + "\n")
    last = len(content.splitlines())
    assert [h[0] for h in hook.violations(VOICE_REF, content, TABLE)] == [last], closer


def test_setext_heading_text_is_judged_and_closes_the_section():
    content = "## Exemplars\n\n> hi\n\nThe load-bearing notes\n---\n\n" + EXEMPLAR_PHRASE + "\n"
    assert [h[0] for h in hook.violations(VOICE_REF, content, TABLE)] == [5, 8]


def test_a_fenced_exemplars_heading_does_not_open_the_section():
    """1.F4: a fence holds text, not structure."""
    content = "## Voice Rules\n\n```\n## Exemplars\n```\n\n" + EXEMPLAR_PHRASE + "\n"
    assert [h[0] for h in hook.violations(VOICE_REF, content, TABLE)] == [7]


def test_a_fenced_heading_inside_the_section_does_not_close_it():
    content = ("## Exemplars\n\n~~~\n## Notes\n" + EXEMPLAR_PHRASE + "\n~~~\n\n"
               + EXEMPLAR_PHRASE + "\n")
    assert hook.violations(VOICE_REF, content, TABLE) == []


def test_level_three_heading_inside_the_section_is_judged_but_does_not_close_it():
    content = "## Exemplars\n\n###\tThe load-bearing one\n\n" + EXEMPLAR_PHRASE + "\n"
    assert [h[0] for h in hook.violations(VOICE_REF, content, TABLE)] == [3]


def test_each_multiedit_new_string_is_judged_on_its_own():
    """1.F3: joined, an edit opening an Exemplars section exempted the later edits."""
    payload = {"file_path": VOICE_REF, "edits": [
        {"old_string": "a", "new_string": "## Exemplars\n\n> Thanks for the call."},
        {"old_string": "b", "new_string": EXEMPLAR_PHRASE},
    ]}
    assert hook.new_contents("MultiEdit", payload) == [
        "## Exemplars\n\n> Thanks for the call.", EXEMPLAR_PHRASE]
    code, err = _run("MultiEdit", payload)
    assert code == 2, f"second edit passed under the first edit's heading; stderr={err!r}"


# --- E4: the user's own phrase list (data/user-phrases.txt) -------------------------

USER_ROW = "\\bI\\ read\\ how\\b\tauthored\tstate what you read and why it matters\n"


def _fixture_clone(tmp_path, user_list: "bytes | None"):
    """A clone tree: tools/ copied from the hook under test, data/ holding the list and
    the fixture private table (the owner's case: his rows live in data/)."""
    tools = tmp_path / "clone" / "tools"
    _copy_tools(SCRIPT.parent, tools)
    (tools.parent / "data").mkdir()
    shutil.copyfile(PRIVATE_FIXTURE, tools.parent / "data" / "mannered-phrases.txt")
    if user_list is not None:
        (tools.parent / "data" / "user-phrases.txt").write_bytes(user_list)
    return tools / "check_banned_phrase.py"


def _run_clone(script, tool_name, tool_input):
    payload = json.dumps({"tool_name": tool_name, "tool_input": tool_input})
    r = subprocess.run([sys.executable, str(script)], input=payload,
                       capture_output=True, text=True, cwd=script.parent.parent)
    return r.returncode, r.stderr


def test_a_users_listed_phrase_blocks_with_their_replacement(tmp_path):
    script = _fixture_clone(tmp_path, b"# my corrections\n" + USER_ROW.encode())
    code, err = _run_clone(script, "Write", {"file_path": "output/acme/draft.md",
                                             "content": "I read how you scaled support.\n"})
    assert code == 2, err
    assert "state what you read and why it matters" in err


def test_no_user_list_behaves_as_before(tmp_path):
    script = _fixture_clone(tmp_path, None)
    write = {"file_path": "output/acme/draft.md", "content": "I read how you scaled support.\n"}
    assert _run_clone(script, "Write", write)[0] == 0
    banned = {"file_path": "output/acme/draft.md", "content": "the load-bearing part\n"}
    assert _run_clone(script, "Write", banned)[0] == 2


@pytest.mark.parametrize("label,body", [
    ("two fields", b"foo\tbar\n"),
    ("unknown scope", b"foo\tsideways\tbar\n"),
    ("invalid regex", b"foo(\tall\tbar\n"),
    ("matches empty text", b"x?\tall\tbar\n"),
])
def test_a_malformed_user_list_blocks_and_names_the_writer(tmp_path, label, body):
    script = _fixture_clone(tmp_path, body)
    code, err = _run_clone(script, "Write", {"file_path": "output/a.md", "content": "hello\n"})
    assert code == 2, f"{label}: {err!r}"
    assert "your phrase list is unreadable" in err and "user_phrases_write.py" in err, err
    assert "user-phrases.txt" in err, err


def test_load_user_table_missing_or_header_only_is_empty(tmp_path):
    assert hook.load_user_table(tmp_path / "absent.txt") == []
    header = tmp_path / "header.txt"
    header.write_text("# nothing corrected yet\n\n")
    assert hook.load_user_table(header) == []


def test_user_rows_are_compiled_as_written_so_punctuation_rows_match(tmp_path):
    f = tmp_path / "u.txt"
    f.write_text("—\tauthored\ta comma or a period\n")
    [(pattern, scope, replacement)] = hook.load_user_table(f)
    assert pattern.search("one — two") and scope == "authored"
    assert replacement == "a comma or a period"


def test_shipped_table_row_matching_empty_text_is_refused(tmp_path):
    f = tmp_path / "t.txt"
    f.write_text("(?:x)?\tall\tbar\n")
    with pytest.raises(hook.TableError, match="matches empty text"):
        hook.load_table(f, word_bound=False)


def test_a_row_with_an_empty_pattern_is_refused(tmp_path):
    # Without this check "" becomes \b\b, which matches at every word boundary.
    f = tmp_path / "t.txt"
    f.write_text("\tall\tbar\n")
    with pytest.raises(hook.TableError, match="empty pattern"):
        hook.load_table(f)


@pytest.mark.parametrize("tool_name,tool_input", [
    ("Write", {"file_path": "data/user-phrases.txt", "content": "x\tall\ty\n"}),
    ("Edit", {"file_path": "/home/u/repo/data/user-phrases.txt",
              "old_string": "x\tall\ty", "new_string": ""}),
    ("MultiEdit", {"file_path": "data/user-phrases.txt",
                   "edits": [{"old_string": "a", "new_string": "b"}]}),
])
def test_a_hand_edit_of_the_user_list_is_refused(tool_name, tool_input):
    code, err = _run(tool_name, tool_input)
    assert code == 2, err
    assert "one writer" in err and "user_phrases_write.py add" in err, err


@pytest.mark.parametrize("tool_name,tool_input", [
    ("Write", {"file_path": "tests/fixtures/clone/data/user-phrases.txt", "content": "x\tall\ty\n"}),
    ("Write", {"file_path": "data/user-phrases.txt.md", "content": "notes\n"}),
    ("Bash", {"command": "cat data/user-phrases.txt"}),
])
def test_fixtures_other_names_and_other_tools_are_not_the_user_list(tool_name, tool_input):
    assert _run(tool_name, tool_input)[0] == 0


# --- Fable round 1 on da4adb16: 1.F3 (worktree), 1.F5 (signatures and separators) -------

@pytest.mark.parametrize("tail", [
    "> Best,\n> Sam\n-- \nSam Lee, Acme\n",                 # plain-text signature delimiter
    "> Best,\n> Sam\n--\n",                                 # bare two dashes
    "Thanks again for the time.\nBest,\nSam\n=====\n",       # separator between pasted emails
    "Thanks again for the time.\nBest,\nSam\n-----\n",       # dashed separator
    "> Thanks for the time.\n-----\n",                       # under a quote line
])
def test_a_signature_or_separator_under_exemplar_text_does_not_close_the_section(tail):
    """1.F5: the user's own pasted mail stays verbatim after a '-- ' or a rule line."""
    content = ("## Exemplars\n\n### Cold outreach\n" + tail
               + "\n### Post-call thank-you\n" + EXEMPLAR_PHRASE + "\n")
    assert hook.violations(VOICE_REF, content, TABLE) == [], tail


def test_a_one_line_paragraph_over_a_rule_still_closes_the_section():
    """2023.F2 still holds: a real setext heading (one-line paragraph) closes Exemplars."""
    content = "## Exemplars\n\n> hi\n\nNotes\n=====\n\n" + EXEMPLAR_PHRASE + "\n"
    assert [h[0] for h in hook.violations(VOICE_REF, content, TABLE)] == [8]


def _git(*args, cwd):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def test_in_a_linked_worktree_the_hook_reads_the_main_checkouts_user_list(tmp_path):
    """1.F3: the writer writes <main checkout>/data/user-phrases.txt; a worktree has no data/."""
    main = tmp_path / "main"
    (main / "tools").mkdir(parents=True)
    _copy_tools(SCRIPT.parent, main / "tools")
    _git("init", "-q", cwd=main)
    _git("-c", "user.email=t@example.com", "-c", "user.name=t", "add", "tools", cwd=main)
    _git("-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-qm", "x", cwd=main)
    _git("worktree", "add", "-q", str(tmp_path / "wt"), cwd=main)
    (main / "data").mkdir()
    (main / "data" / "user-phrases.txt").write_text(USER_ROW)
    script = tmp_path / "wt" / "tools" / "check_banned_phrase.py"
    code, err = _run_clone(script, "Write", {"file_path": "output/acme/draft.md",
                                             "content": "I read how you scaled support.\n"})
    assert code == 2 and "state what you read and why it matters" in err, err


# --- mutation job 3 survivors (output/analysis/112926-mutation-s7-check_banned_phrase-6e6a33b4) ---

def test_relative_voice_reference_path_is_judged_from_the_repo_not_the_cwd(tmp_path, monkeypatch):
    """is_repo_voice_reference::IF_TRUE: a relative payload path names the repo's file
    even when the hook's cwd is elsewhere."""
    monkeypatch.chdir(tmp_path)
    assert hook.is_repo_voice_reference("framework/voice-reference.md") is True
    assert hook.violations(VOICE_REF, _voice_ref(EXEMPLAR_PHRASE), TABLE) == []


def test_setext_heading_text_check_returns_booleans():
    """_is_setext_heading_text::RETURN_NONE: the helper's contract is True/False."""
    quote = ["## Exemplars", "> quoted line", "-----"]
    blank = ["## Exemplars", "", "-----"]
    heading = ["## Exemplars", "", "Notes", "-----"]
    assert hook._is_setext_heading_text(quote, 3) is False
    assert hook._is_setext_heading_text(blank, 3) is False
    assert hook._is_setext_heading_text(heading, 4) is True


@pytest.mark.parametrize("closer,closes", [
    ("```", True),          # same fence
    ("`````", True),        # a longer fence of the same character closes
    ("```  ", True),        # trailing spaces allowed
    ("   ```", True),       # indented up to three spaces
    ("``", False),          # shorter: still inside
    ("~~~", False),         # other character: still inside
    ("    ```", False),     # four spaces: code, not a fence
    ("```python", False),   # an info string makes it an opener, not a closer
])
def test_fence_closing_rules(closer, closes):
    """_closes_fence: every comparison in the closing rule is pinned."""
    assert hook._closes_fence(closer, "```") is closes, closer


def test_a_closed_fence_lets_the_next_heading_close_the_section():
    """verbatim_exemplar_lines IF_FALSE / _closes_fence RETURN_NONE: a fence that never
    closed would swallow the '## Notes' heading and keep everything after it exempt."""
    content = ("## Exemplars\n\n```\nsome code\n```\n\n## Notes\n\n" + EXEMPLAR_PHRASE + "\n")
    assert [h[0] for h in hook.violations(VOICE_REF, content, TABLE)] == [9]


def test_a_fence_does_not_close_on_an_ordinary_line():
    """verbatim_exemplar_lines IF_TRUE: inside a fence in Voice Rules, a plain line must not
    close it, or the fenced '## Exemplars' after it would open the exemption."""
    content = ("## Voice Rules\n\n```\nplain text\n## Exemplars\n```\n\n" + EXEMPLAR_PHRASE + "\n")
    assert [h[0] for h in hook.violations(VOICE_REF, content, TABLE)] == [8]


def test_nothing_to_judge_exits_zero_even_with_a_broken_table(tmp_path):
    """main::IF_FALSE on `if not path or not contents`: an empty Edit is not judged, so a
    broken table must not turn it into a block."""
    script = tmp_path / "check_banned_phrase.py"
    script.write_bytes(SCRIPT.read_bytes())
    (tmp_path / "mannered-phrases.txt").write_bytes(b"broken row\n")
    env = {**os.environ, "PYTHONPATH": str(SCRIPT.parent)}
    for payload in ({"tool_name": "Edit", "tool_input": {"file_path": "output/a.md",
                                                         "old_string": "x", "new_string": ""}},
                    {"tool_name": "Write", "tool_input": {"file_path": "", "content": "text"}}):
        r = subprocess.run([sys.executable, str(script)], input=json.dumps(payload),
                           capture_output=True, text=True, env=env)
        assert r.returncode == 0, (payload, r.stderr)
    control = {"tool_name": "Write", "tool_input": {"file_path": "output/a.md", "content": "text\n"}}
    r = subprocess.run([sys.executable, str(script)], input=json.dumps(control),
                       capture_output=True, text=True, env=env)
    assert r.returncode == 2, "control: with content to judge, the broken table blocks"


# --- the owner's rows move to his private table (owner ruling 2026-11-29) ------------
# A user's phrase rules come from that user's own writing. The shipped table keeps only
# rows every user should have and ships with none; the owner's rows live in the
# gitignored data/mannered-phrases.txt of his main checkout, same grammar and loader.

SHIPPED_TABLE = SCRIPT.parent / "mannered-phrases.txt"


def test_the_shipped_table_holds_no_rows():
    assert hook.load_table(SHIPPED_TABLE, allow_empty=True) == []


def test_the_shipped_table_loads_with_no_rows_and_a_clean_write_passes(tmp_path):
    for label, table in (("empty file", b""), ("comments only", b"# a comment\n")):
        code, err = _run_with_table(tmp_path, table)
        assert code == 0, f"{label}: a row-free shipped table must load; stderr={err!r}"


def test_a_row_free_table_still_raises_where_rows_are_required(tmp_path):
    table = tmp_path / "t.txt"
    table.write_text("# only a comment\n", encoding="utf-8")
    with pytest.raises(hook.TableError):
        hook.load_table(table)
    assert hook.load_table(table, allow_empty=True) == []


def test_a_missing_shipped_table_still_raises_with_allow_empty(tmp_path):
    with pytest.raises(hook.TableError):
        hook.load_table(tmp_path / "absent.txt", allow_empty=True)


def test_the_private_table_is_the_main_checkouts_data_file():
    assert hook.PRIVATE_TABLE_PATH == hook.DATA_ROOT / "data" / "mannered-phrases.txt"


def test_a_missing_private_table_is_no_rows(tmp_path):
    assert hook.load_private_table(tmp_path / "absent.txt") == []


def test_private_table_rows_carry_the_loader_word_boundary(tmp_path):
    table = tmp_path / "p.txt"
    table.write_text("linchpin\tauthored\tthe key part\n", encoding="utf-8")
    (rx, scope, rep), = hook.load_private_table(table)
    assert rx.search("the linchpin of it") and not rx.search("linchpins")
    assert (scope, rep) == ("authored", "the key part")


def test_a_private_row_blocks_a_write_through_the_hook():
    """The fixture rows sit ONLY in the temp tree's private table; the shipped table in
    that tree is the branch's (no rows once installed), so this block comes from data/."""
    code, err = _write("output/acme/112926-note.md", "the linchpin of the plan\n")
    assert code == 2, err
    assert "'linchpin'" in err, err


def test_a_malformed_private_table_blocks_and_names_it(tmp_path):
    root = tmp_path / "clone"
    tree = root / "tools"
    _copy_tools(SCRIPT.parent, tree)
    (root / "data").mkdir()
    (root / "data" / "mannered-phrases.txt").write_text("broken row\n", encoding="utf-8")
    payload = json.dumps({"tool_name": "Write", "tool_input": {
        "file_path": "output/a.md", "content": "ordinary sentence\n"}})
    r = subprocess.run([sys.executable, str(tree / "check_banned_phrase.py")],
                       input=payload, capture_output=True, text=True)
    assert r.returncode == 2, r.stderr
    assert "data/mannered-phrases.txt" in r.stderr, r.stderr


def test_the_block_message_names_both_tables_and_no_person():
    code, err = _write("output/acme/112926-note.md", "the linchpin of the plan\n")
    assert code == 2
    assert "tools/mannered-phrases.txt" in err and "data/mannered-phrases.txt" in err, err
    assert "Mannered prose:" in err, err
