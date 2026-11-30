#!/usr/bin/env python3
"""Tests for check_zuora_principal_title.py (PreToolUse Write|Edit|MultiEdit|Bash).

Structure mirrors tests/scripts/test_check_bare_python.py: every case pipes a real
hook JSON payload through the script as a subprocess and asserts the exit code.

The key case is `test_blocks_origin_input`: a CV content file in the shape
that created the rule (the stale title rendered in several places), and the corrected
version of the same file that must stay clean.

The rule is the user's own (gitignored data/hook-config.json, second-user audit SU-7), so
every case runs against FICTIONAL_RULE below through JOBSEARCH_HOOK_CONFIG: a made-up title
("Lead Gardener - Orchards" is the stale form of "Master Orchardist" at the made-up
Globex). The SU-7 section at the end covers a missing config.
"""
from pathlib import Path
import importlib.util
import json
import os
import shutil
import subprocess
import sys

import pytest

HOOK = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))), "tools", "check_zuora_principal_title.py")

# The Bash branch imports extract_write_targets/split_command_segments from the
# sibling check_public_pii.py. In the repo they sit in the same directory; from the
# staging dir we point PYTHONPATH at tools/ so the same import resolves.
REPO_TOOLS = os.environ.get(
    "ZUORA_HOOK_SIBLING_DIR",
    str(Path(__file__).resolve().parents[2] / "tools"),
)


FICTIONAL_RULE = {"title_rule": {
    "stale_patterns": [
        r"lead\s+gardener\s*(?:-|,|:|/)\s*orchards?\b",
        r"deputy\s+to\s+(?:the\s+)?(?:globex'?s\s+)?lead\s+gardener",
        r"globex'?s\s+lead\s+gardener",
    ],
    "self_correcting": r"master\s+orchardist",
    "message": ("Fix: render it as `Deputy to the Master Orchardist`.\n"
                "Reference: FICTIONAL-RULE-REFERENCE."),
}}


@pytest.fixture(autouse=True)
def _fictional_config(tmp_path_factory, monkeypatch):
    """Every run (subprocess or in-process import) reads the fictional rule, never the
    user's own data/hook-config.json."""
    cfg = tmp_path_factory.mktemp("titlecfg") / "hook-config.json"
    cfg.write_text(json.dumps(FICTIONAL_RULE), encoding="utf-8")
    monkeypatch.setenv("JOBSEARCH_HOOK_CONFIG", str(cfg))
    return cfg


def _proc(payload: dict) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONPATH"] = REPO_TOOLS + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run(
        [sys.executable, HOOK],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=env,
    )


def _run(payload: dict) -> int:
    return _proc(payload).returncode


def _write(path: str, content: str) -> int:
    return _run({"tool_name": "Write",
                 "tool_input": {"file_path": path, "content": content}})


def _bash(command: str) -> int:
    return _run({"tool_name": "Bash", "tool_input": {"command": command}})


# --------------------------------------------------------------------------
# Named-outcome smoke test, deliberately FIRST in the file.
#
# It asserts the two ends of the Write branch as outcomes (exit code AND the
# stderr the user actually sees), each with an explicit assertion message.
#
# The message is not decoration. mutation_check.py classifies a kill by
# scraping pytest's `--tb=line` output, and pytest renders a bare
# `assert a == b` as `path:N: assert 0 == 2` -- the token it captures is
# "assert", which is not in _ASSERTION_KINDS {"AssertionError", "Failed"}, so
# a real assertion kill is filed as a weak "error" kill. With a message pytest
# renders `path:N: AssertionError: <msg>` and the same kill classifies
# correctly. Keeping this case first (pytest runs with -x) means the mutants
# that break the core Write path are judged by an assertion, not by whichever
# unrelated structural test happened to explode first.
# --------------------------------------------------------------------------
def test_write_branch_blocks_and_passes_with_named_outcomes():
    bad = _proc({"tool_name": "Write", "tool_input": {
        "file_path": "output/acme-corp/091026-casey-doe.md",
        "content": "position: Deputy to Lead Gardener - Orchards",
    }})
    assert bad.returncode == 2, (
        f"stale title must BLOCK with exit 2, got {bad.returncode}; "
        f"stderr={bad.stderr[:200]!r}")
    assert "BLOCKED (check_zuora_principal_title.py)" in bad.stderr, (
        f"a block must name itself on stderr; stderr={bad.stderr[:200]!r}")
    assert f"Deputy to the {'Master Orchardist'}" \
        in bad.stderr, (
        f"the block must name the canonical fix; stderr={bad.stderr[:400]!r}")

    good = _proc({"tool_name": "Write", "tool_input": {
        "file_path": "output/acme-corp/091026-casey-doe.md",
        "content": "position: Deputy to the Master Orchardist",
    }})
    assert good.returncode == 0, (
        f"canonical title must pass with exit 0, got {good.returncode}; "
        f"stderr={good.stderr[:200]!r}")
    assert good.stderr == "", (
        f"a clean write must be silent; stderr={good.stderr[:200]!r}")


# --------------------------------------------------------------------------
# ORIGIN INPUT: a fictional CV content file built on a stale baseline, which
# renders the stale title in 4 places. The clean variant is the same text with
# "Master Orchardist".
# --------------------------------------------------------------------------
ORIGIN_PATH = "output/acme-corp/010126-sample.content.yaml"

ORIGIN_INPUT = """\
sections:
  SUMMARY:
    - "Operator who keeps planning and follow-through on track for busy teams. \
Most recently Deputy to the Lead Gardener - \
Orchards at Globex, running weekly reviews and the team calendar \
for a mid-sized group."
  EXPERIENCE:
    - company: GLOBEX
      position: Deputy to the Lead Gardener - Orchards
      highlights:
        - Supported the Lead Gardener - Orchards \
on quarterly planning, collecting inputs from several teams.
        - Built a shared status tracker, \
reviewed weekly with the Lead Gardener - Orchards.
"""

CLEAN_VARIANT = ORIGIN_INPUT.replace(
    "Lead Gardener - Orchards", "Master Orchardist"
)


def test_blocks_origin_input():
    assert _write(ORIGIN_PATH, ORIGIN_INPUT) == 2


def test_allows_corrected_origin_input():
    assert _write(ORIGIN_PATH, CLEAN_VARIANT) == 0


# --------------------------------------------------------------------------
# BLOCK cases — the stale title asserted in a new artifact
# --------------------------------------------------------------------------
@pytest.mark.parametrize("content", [
    "*Deputy to Lead Gardener - Orchards*",
    "Deputy to the Lead Gardener, Orchards at Globex",
    "position: Deputy to Lead Gardener: Orchard",
    "I'm Deputy to Globex's Lead Gardener - Orchards, running planning.",
    "- Partner with the Lead Gardener/Orchards on FY planning",
    "> \"I finished as Deputy to the lead gardener: orchard at Globex.\"",
    "LEAD GARDENER - ORCHARDS",
    "Deputy to the Lead Gardener",          # bare, but tied to the reporting line
    "Reported to Globex's lead gardener.",           # possessive, Globex-linked
])
def test_blocks_stale_title(content):
    assert _write("output/acme-corp/091026-casey-doe.md", content) == 2


# --------------------------------------------------------------------------
# CLEAN cases — the false-positive surface this check must not touch
# --------------------------------------------------------------------------
@pytest.mark.parametrize("content", [
    # canonical rendering
    "Deputy to the Master Orchardist",
    "position: Deputy to the Master Orchardist",
    # other people's ordinary titles that merely share words with the rule
    "| Jordan Lee | Northwind | Lead Gardener (startup) | peer |",
    "Build named personas - Hiring Manager, CEO, Lead Gardener, Recruiter.",
    "They just hired a Lead Gardener from Stripe.",
    # self-correcting line: documents the error alongside the canonical title
    "Baseline inherited \"Lead Gardener - Orchards\" (wrong; Master Orchardist).",
    "Do NOT write Lead Gardener, Orchards; it is Master Orchardist.",
    "",
])
def test_allows_clean_content(content):
    assert _write("output/acme-corp/091026-casey-doe.md", content) == 0


@pytest.mark.parametrize("path", [
    "memory/feedback_example_title_rule.md",
    "memory/canonical-sidecar/archive-2026-07.md",
    "/Users/x/.claude/projects/p/memory/index-outreach.md",
    "inbox/_archive-2026-06-backfill/20260218-t22-reaching-out.md",
    "data/networking.md",
    "data/job-todos.md",
    "coaching/pressure-points.md",
    "tests/scripts/test_check_zuora_principal_title.py",
    "tests/fixtures/cv/stale-title.md",
])
def test_exempt_paths_allow_the_stale_string(path):
    """Frozen records, the rule's own file, and fixtures stay writable."""
    assert _write(path, "Deputy to the Lead Gardener, Orchards") == 0


def test_non_exempt_sibling_of_an_exempt_file_still_blocks():
    """data/networking.md is exempt; data/profile.md is not."""
    assert _write("data/profile.md",
                  "Role: Deputy to Lead Gardener - Orchards") == 2


# --------------------------------------------------------------------------
# Other write surfaces
# --------------------------------------------------------------------------
def test_edit_blocks():
    assert _run({"tool_name": "Edit", "tool_input": {
        "file_path": "output/acme-corp/cover-letter.md",
        "old_string": "x",
        "new_string": "Deputy to Globex's Lead Gardener - Orchards",
    }}) == 2


def test_edit_ignores_old_string():
    """Removing the stale title must not be blocked."""
    assert _run({"tool_name": "Edit", "tool_input": {
        "file_path": "output/acme-corp/cover-letter.md",
        "old_string": "Deputy to Lead Gardener - Orchards",
        "new_string": "Deputy to the Master Orchardist",
    }}) == 0


def test_multiedit_blocks():
    assert _run({"tool_name": "MultiEdit", "tool_input": {
        "file_path": "output/acme-corp/cover-letter.md",
        "edits": [
            {"old_string": "a", "new_string": "clean line"},
            {"old_string": "b",
             "new_string": "Deputy to the Lead Gardener, Orchards"},
        ],
    }}) == 2


# --------------------------------------------------------------------------
# Bash: heredoc / redirect writes are gated; reads and greps are not
# --------------------------------------------------------------------------
@pytest.mark.parametrize("command", [
    "cat > output/acme-corp/cv.md <<'EOF'\n"
    "*Deputy to Lead Gardener - Orchards*\nEOF",
    "echo 'position: Deputy to the Lead Gardener - Orchards' "
    ">> output/acme-corp/cv.yaml",
    "printf '%s\\n' \"Deputy to Globex's Lead Gardener, Orchards\" "
    "| tee output/acme-corp/cv.md",
])
def test_bash_write_blocks(command):
    assert _bash(command) == 2


@pytest.mark.parametrize("command", [
    # the audit sweep you run to VERIFY this rule must stay clean
    "grep -rin 'lead gardener - orchards' output/ data/",
    "/usr/bin/grep -rn \"Deputy to the Lead Gardener\" .",
    "rg 'lead gardener, orchards' --glob '*.md'",
    "ls output/acme-corp/",
    # writes with the canonical title
    "cat > output/acme-corp/cv.md <<'EOF'\n"
    "*Deputy to the Master Orchardist*\nEOF",
    # write to an exempt path
    "echo 'Deputy to Lead Gardener - Orchards' >> data/networking.md",
])
def test_bash_allows(command):
    assert _bash(command) == 0


# --------------------------------------------------------------------------
# Fail-open
# --------------------------------------------------------------------------
def test_malformed_json_fails_open():
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run([sys.executable, HOOK], input="not json{",
                          capture_output=True, text=True, env=env)
    assert proc.returncode == 0


def test_unknown_tool_fails_open():
    assert _run({"tool_name": "Read",
                 "tool_input": {"file_path": "output/x/y.md"}}) == 0


# --------------------------------------------------------------------------
# The BLOCK message itself. Exit 2 with no explanation is a hook that stops a
# write and tells nobody why — the reason the print() is load-bearing.
# --------------------------------------------------------------------------
def test_block_prints_the_offending_line_and_the_canonical_fix():
    # kills DROP_CALL on the print(...) in judge() (line 178)
    proc = _proc({"tool_name": "Write", "tool_input": {
        "file_path": "output/acme-corp/091026-casey-doe.md",
        "content": "position: Deputy to Lead Gardener - Orchards",
    }})
    assert proc.returncode == 2
    err = proc.stderr
    assert "BLOCKED (check_zuora_principal_title.py)" in err
    assert "output/acme-corp/091026-casey-doe.md" in err
    # the offending line is echoed back
    assert "position: Deputy to Lead Gardener - Orchards" in err
    # and the canonical title is named as the fix
    assert "Master Orchardist" in err
    assert "FICTIONAL-RULE-REFERENCE" in err
    assert "data/hook-config.json" in err


# --------------------------------------------------------------------------
# NotebookEdit is a fourth write surface and must be judged like the others.
# --------------------------------------------------------------------------
def test_notebook_edit_blocks():
    # kills IF_FALSE on `elif tool_name == "NotebookEdit"` (219) and
    # DROP_CALL on the judge(...) inside it (220)
    assert _run({"tool_name": "NotebookEdit", "tool_input": {
        "notebook_path": "output/acme-corp/analysis.ipynb",
        "new_source": "# Deputy to the Lead Gardener - Orchards",
    }}) == 2


def test_notebook_edit_allows_canonical_title():
    assert _run({"tool_name": "NotebookEdit", "tool_input": {
        "notebook_path": "output/acme-corp/analysis.ipynb",
        "new_source": "# Deputy to the Master Orchardist",
    }}) == 0


def test_notebook_edit_reads_new_source_not_the_path():
    """An exempt notebook path stays writable even with the stale string."""
    assert _run({"tool_name": "NotebookEdit", "tool_input": {
        "notebook_path": "memory/scratch.ipynb",
        "new_source": "Deputy to the Lead Gardener - Orchards",
    }}) == 0


# --------------------------------------------------------------------------
# Dispatch is exact-match on tool_name. A tool this hook is NOT registered for
# must not be routed through the Bash branch just because it carries a
# `command` field (MCP shells, SlashCommand, and friends all do).
# --------------------------------------------------------------------------
def test_unregistered_tool_with_a_command_field_is_not_judged_as_bash():
    # kills IF_TRUE on `elif tool_name == "Bash"` (221)
    assert _run({"tool_name": "mcp__shell__exec", "tool_input": {
        "command": "echo 'Deputy to Lead Gardener - Orchards' "
                   "> output/acme-corp/cv.md",
    }}) == 0


# --------------------------------------------------------------------------
# Sibling import. The Bash branch is only alive because the hook puts its own
# directory on sys.path before importing check_public_pii — it must not depend
# on the caller's PYTHONPATH or on Python adding the script dir for it.
# --------------------------------------------------------------------------
BASH_STALE_WRITE = {"tool_name": "Bash", "tool_input": {
    "command": "echo 'Deputy to Lead Gardener - Orchards' "
               "> output/acme-corp/cv.md",
}}


def _run_isolated(script: str, payload: dict) -> subprocess.CompletedProcess:
    """Run `script` with no PYTHONPATH and no implicit script-dir on sys.path."""
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env.pop("PYTHONPATH", None)
    env["PYTHONSAFEPATH"] = "1"
    return subprocess.run(
        [sys.executable, script],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=env,
    )


def test_bash_branch_works_without_pythonpath():
    # kills DROP_CALL on sys.path.insert(...) (line 105): without it the
    # check_public_pii import fails, split_command_segments is None, and every
    # heredoc/redirect write silently stops being gated.
    proc = _run_isolated(HOOK, BASH_STALE_WRITE)
    assert proc.returncode == 2
    assert "BLOCKED (check_zuora_principal_title.py)" in proc.stderr


def test_a_copy_without_its_siblings_fails_loudly_not_silently(tmp_path):
    """Replaces test_missing_sibling_degrades_silently, dropped 2026-09-08.

    The old contract was that a missing sibling degrades quietly rather than printing on
    every Bash call, and the hook carried a `split_command_segments is None` guard to do it.
    With hook_runtime imported unconditionally a detached copy cannot reach that guard at
    all, so the guard was dead weight and was deleted with the property. Failing loudly is
    correct for a hook only ever invoked from tools/.
    """
    solo = tmp_path / "check_zuora_principal_title.py"
    shutil.copy(HOOK, solo)
    proc = _run_isolated(str(solo), BASH_STALE_WRITE)
    assert proc.returncode != 0, "a detached copy must not silently run"
    assert "hook_runtime" in proc.stderr, proc.stderr


# --------------------------------------------------------------------------
# Importing the hook must be inert: it is a module other tools can import for
# is_exempt/offending_lines, and importing it must not consume stdin or exit.
# --------------------------------------------------------------------------
def test_import_does_not_run_main():
    # kills IF_TRUE on `if __name__ == "__main__":` (line 232)
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONPATH"] = REPO_TOOLS + os.pathsep + env.get("PYTHONPATH", "")
    proc = subprocess.run(
        [sys.executable, "-c", "import check_zuora_principal_title"],
        input=json.dumps({"tool_name": "Write", "tool_input": {
            "file_path": "output/acme-corp/cv.md",
            "content": "Deputy to Lead Gardener - Orchards",
        }}),
        capture_output=True,
        text=True,
        env=env,
    )
    assert proc.returncode == 0
    assert "BLOCKED" not in proc.stderr


# --------------------------------------------------------------------------
# Fail-open on an internal error must SAY SO on stderr. A hook that swallows its
# own crash silently is indistinguishable from a hook that ran and passed.
# --------------------------------------------------------------------------
def test_internal_error_fails_open_loudly():
    # kills DROP_CALL on the print(...) in the module-level except (line 238)
    proc = _proc({"tool_name": "Write", "tool_input": ["not-a-dict"]})
    assert proc.returncode == 0
    assert "check_zuora_principal_title.py error (allowing through)" in proc.stderr


# --------------------------------------------------------------------------
# is_exempt as a unit: the test_-prefixed basename rule, and the bool contract.
# --------------------------------------------------------------------------
def _load_module():
    spec = importlib.util.spec_from_file_location("_zuora_hook_under_test", HOOK)
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, REPO_TOOLS)
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(REPO_TOOLS)
    return mod


def test_test_prefixed_file_outside_tests_dir_is_exempt():
    # kills IF_FALSE on `if os.path.basename(p).startswith("test_")` (155) and
    # RETURN_NONE on its `return True` (156): a fixture named test_*.md living
    # outside tests/ would start being blocked.
    assert _write("output/acme-corp/test_stale_title_fixture.md",
                  "Deputy to the Lead Gardener, Orchards") == 0


def test_is_exempt_returns_real_booleans():
    # kills RETURN_NONE on `return False` at 148 (empty path) and at 157 (fallthrough)
    mod = _load_module()
    assert mod.is_exempt("") is False
    assert mod.is_exempt(None) is False
    assert mod.is_exempt("output/acme-corp/091026-casey-doe.md") is False
    assert mod.is_exempt("memory/index-outreach.md") is True
    assert mod.is_exempt("data/networking.md") is True
    assert mod.is_exempt("output/acme-corp/test_fixture.md") is True


# --- Codex review of the hook wiring (run 15, 2026-09-07), F3 -----------------

STALE_LINE = "position: Deputy to the Lead Gardener\n"


def _bash_in(command: str, cwd: str) -> int:
    return _run({"tool_name": "Bash", "cwd": cwd, "tool_input": {"command": command}})


@pytest.mark.parametrize("command", [
    "cp src.md output/acme-corp/new-cv.md",
    "cp -f src.md output/acme-corp/",
    "cp -t output/acme-corp src.md",
    "mv src.md output/acme-corp/new-cv.md",
    "install -m 644 src.md output/acme-corp/new-cv.md",
    "cat src.md > output/acme-corp/new-cv.md",
    "cat header.md src.md >> output/acme-corp/new-cv.md",
])
def test_copying_a_stale_file_into_an_artifact_blocks(tmp_path, command):
    """`cp /tmp/source.md output/new-cv.md` passed: only the command TEXT was judged,
    not the bytes it writes."""
    (tmp_path / "src.md").write_text(STALE_LINE, encoding="utf-8")
    (tmp_path / "header.md").write_text("# CV\n", encoding="utf-8")
    (tmp_path / "output" / "acme-corp").mkdir(parents=True)
    assert _bash_in(command, str(tmp_path)) == 2, command


@pytest.mark.parametrize("command", [
    "cp clean.md output/acme-corp/new-cv.md",
    "cp src.md data/networking.md",                   # an exempt destination
    "cat src.md | grep Head",                          # no write
    "cp missing.md output/acme-corp/new-cv.md",        # unreadable source
])
def test_clean_or_exempt_copies_pass(tmp_path, command):
    (tmp_path / "src.md").write_text(STALE_LINE, encoding="utf-8")
    (tmp_path / "clean.md").write_text("position: Operations Lead\n", encoding="utf-8")
    (tmp_path / "output" / "acme-corp").mkdir(parents=True)
    assert _bash_in(command, str(tmp_path)) == 0, command


def test_a_copy_and_a_write_to_the_same_path_agree(tmp_path):
    """The hook judges every non-exempt destination; a copy must not differ from a
    Write of the same bytes (both block for /tmp)."""
    (tmp_path / "src.md").write_text(STALE_LINE, encoding="utf-8")
    assert _write("/tmp/scratch.md", STALE_LINE) == 2
    assert _bash_in("cp src.md /tmp/scratch.md", str(tmp_path)) == 2


def test_copies_of_an_exempt_source_pass(tmp_path):
    """data/ and other exempt files hold the phrase legitimately (a transcript, a
    contact log). A byte copy states nothing new; the replay of this change found 5
    such backups and review-source copies, all of which would have been blocked."""
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "networking.md").write_text(STALE_LINE, encoding="utf-8")
    (tmp_path / "output" / "acme-corp").mkdir(parents=True)
    assert _bash_in("cp data/networking.md /tmp/networking.bak.md", str(tmp_path)) == 0
    assert _bash_in("cp data/networking.md output/acme-corp/", str(tmp_path)) == 0
    assert _bash_in("cat data/networking.md > output/acme-corp/notes.md", str(tmp_path)) == 0


# --- mutation-driven coverage of the copy branch (2026-10-01) ----------------

def _copy_repo(tmp_path):
    (tmp_path / "src.md").write_text(STALE_LINE, encoding="utf-8")
    (tmp_path / "output" / "acme-corp").mkdir(parents=True)
    (tmp_path / "data").mkdir()
    (tmp_path / "memory").mkdir()
    return str(tmp_path)


@pytest.mark.parametrize("command", [
    "LC_ALL=C cp src.md output/acme-corp/new-cv.md",           # leading assignment
    "cp --target-directory=output/acme-corp src.md",
    "cat missing.md src.md > output/acme-corp/new-cv.md",      # a missing source too
])
def test_more_copy_forms_block(tmp_path, command):
    assert _bash_in(command, _copy_repo(tmp_path)) == 2, command


@pytest.mark.parametrize("command", [
    "diff src.md output/acme-corp/new-cv.md",                  # not a copy
    "cp src.md data/networking.md -v",                         # trailing option
    "cp src.md memory",                                        # exempt dir, no slash
    "grep -c Head src.md > output/acme-corp/count.txt",        # grep is not cat
])
def test_non_copies_and_exempt_destinations_pass(tmp_path, command):
    assert _bash_in(command, _copy_repo(tmp_path)) == 0, command


def test_copied_content_contract(tmp_path):
    mod = _load_module()
    cwd = _copy_repo(tmp_path)
    assert mod.copied_content("cp --help", cwd) == []
    assert mod.copied_content("cp src.md", cwd) == []
    assert mod.copied_content("cp src.md out.md", cwd) == [("out.md", STALE_LINE)]
    assert mod.catted_content("cat missing.md src.md", cwd) == "\n" + STALE_LINE


def test_read_skips_large_and_missing_files(tmp_path, monkeypatch):
    mod = _load_module()
    cwd = _copy_repo(tmp_path)
    assert mod._read("missing.md", cwd) == ""
    assert mod._read("src.md", cwd) == STALE_LINE
    monkeypatch.setattr(mod, "_MAX_SOURCE_BYTES", 5)
    assert mod._read("src.md", cwd) == ""


def test_cat_with_an_exempt_or_unreadable_source_still_judges_the_rest(tmp_path):
    cwd = _copy_repo(tmp_path)
    (tmp_path / "data" / "networking.md").write_text(STALE_LINE, encoding="utf-8")
    assert _bash_in("cat data/networking.md src.md > output/acme-corp/cv.md", cwd) == 2
    locked = tmp_path / "locked.md"
    locked.write_text("x\n", encoding="utf-8")
    locked.chmod(0)
    try:
        assert _bash_in("cat locked.md src.md > output/acme-corp/cv.md", cwd) == 2
    finally:
        locked.chmod(0o644)


# --- round-five review of 663a887 (Codex run 251, Grok run 252) ---------------

@pytest.mark.parametrize("command", [
    'src=src.md; cp "$src" output/acme-corp/new-cv.md',          # variable source
    'D=output/acme-corp; cp src.md "$D/new-cv.md"',               # variable destination
    'src=src.md; cat "$src" > output/acme-corp/new-cv.md',
    "cat < src.md > output/acme-corp/new-cv.md",                  # cat reads stdin
    "LC_ALL=C cat src.md > output/acme-corp/new-cv.md",           # leading assignment
    "rsync -t src.md output/acme-corp/new-cv.md",                 # rsync -t keeps times
])
def test_round_five_copy_forms_block(tmp_path, command):
    assert _bash_in(command, _copy_repo(tmp_path)) == 2, command


# --- round-six review of 7f43845 (Codex run 254, Grok run 255) ----------------

@pytest.mark.parametrize("command", [
    'dest=output/acme-corp/new-cv.md; cat src.md > "$dest"',
    'src=src.md; dest=output/acme-corp/new-cv.md; cat "$src" > "$dest"',
    'dest=output/acme-corp/new-cv.md; echo "position: Deputy to the Lead Gardener" > "$dest"',
    'files="other.md src.md"; cp $files output/acme-corp/',           # unquoted: two operands
])
def test_round_six_variable_forms_block(tmp_path, command):
    cwd = _copy_repo(tmp_path)
    (tmp_path / "other.md").write_text("clean\n", encoding="utf-8")
    assert _bash_in(command, cwd) == 2, command


def test_cat_of_an_unquoted_variable_splits_into_files(tmp_path):
    """Codex review of 197a070, F2: `cat $files > out` read one path "a b"."""
    cwd = _copy_repo(tmp_path)
    (tmp_path / "other.md").write_text("clean\n", encoding="utf-8")
    assert _bash_in('files="other.md src.md"; cat $files > output/acme-corp/cv.md', cwd) == 2
    assert _bash_in('f="src.md"; cat "$f" > output/acme-corp/cv.md', cwd) == 2


# --------------------------------------------------------------------------
# SU-7 (second-user audit): with no rule configured the hook judges nothing,
# and its message never carries a hard-coded title, employer or name.
# --------------------------------------------------------------------------
STALE = "position: Deputy to Lead Gardener - Orchards"


def _with_config(monkeypatch, tmp_path, body) -> None:
    cfg = tmp_path / "custom-hook-config.json"
    cfg.write_text(body if isinstance(body, str) else json.dumps(body), encoding="utf-8")
    monkeypatch.setenv("JOBSEARCH_HOOK_CONFIG", str(cfg))


def test_no_config_file_allows_every_write(monkeypatch, tmp_path):
    monkeypatch.setenv("JOBSEARCH_HOOK_CONFIG", str(tmp_path / "absent.json"))
    proc = _proc({"tool_name": "Write", "tool_input": {
        "file_path": "output/acme-corp/cv.md", "content": STALE}})
    assert proc.returncode == 0 and proc.stderr == "", proc.stderr
    assert _bash("echo 'Deputy to Lead Gardener - Orchards' > out.md") == 0


def test_a_common_real_title_passes_without_a_rule(monkeypatch, tmp_path):
    """The audit's case: a second user's own ordinary title, with no rule configured."""
    monkeypatch.setenv("JOBSEARCH_HOOK_CONFIG", str(tmp_path / "absent.json"))
    assert _write("output/my-cv/cv.md",
                  "Operations Manager, Initech (2022-2025)") == 0


@pytest.mark.parametrize("body", [
    "{}", '{"title_rule": null}', '{"title_rule": {}}',
    '{"title_rule": {"stale_patterns": []}}',
    '{"title_rule": {"stale_patterns": null}}',
])
def test_a_config_with_no_rule_allows_every_write(monkeypatch, tmp_path, body):
    _with_config(monkeypatch, tmp_path, body)
    assert _write("output/acme-corp/cv.md", STALE) == 0


@pytest.mark.parametrize("body", [
    "{not json", '{"title_rule": {"stale_patterns": ["a"],}}', "\ufeff{}", "[1, 2]", "7",
    '{"title_rule": "x"}', '{"title_rule": ["x"]}',
    '{"title_rule": {"stale_patterns": "lead gardener"}}',
    '{"title_rule": {"stale_patterns": {"a": "lead gardener"}}}',
    '{"title_rule": {"stale_patterns": 3}}',
])
def test_a_config_of_the_wrong_shape_blocks_and_names_the_config(monkeypatch, tmp_path, body):
    """Fable coverage round on e88715f1, F1/F2: a config that exists but cannot be used is
    never a silent pass; the message names the config file to fix."""
    _with_config(monkeypatch, tmp_path, body)
    proc = _proc({"tool_name": "Write", "tool_input": {
        "file_path": "output/acme-corp/cv.md", "content": "an ordinary clean line"}})
    assert proc.returncode == 2, proc.stderr
    assert "data/hook-config.json" in proc.stderr and "cannot be read" in proc.stderr, proc.stderr
    assert _write("data/hook-config.json", json.dumps(FICTIONAL_RULE)) == 0


def test_a_directory_at_the_config_path_blocks(monkeypatch, tmp_path):
    cfg = tmp_path / "custom-hook-config.json"
    cfg.mkdir()
    monkeypatch.setenv("JOBSEARCH_HOOK_CONFIG", str(cfg))
    assert _write("output/acme-corp/cv.md", "an ordinary clean line") == 2


@pytest.mark.parametrize("bad", ["(unclosed", 7])
def test_a_pattern_that_does_not_compile_blocks_and_names_itself(monkeypatch, tmp_path, bad):
    """ORG 85 ruling on Fable r2 F1: a rule the hook cannot read is never a silent pass."""
    rule = json.loads(json.dumps(FICTIONAL_RULE))
    rule["title_rule"]["stale_patterns"].insert(0, bad)
    _with_config(monkeypatch, tmp_path, rule)
    proc = _proc({"tool_name": "Write", "tool_input": {
        "file_path": "output/acme-corp/cv.md", "content": "an ordinary clean line"}})
    assert proc.returncode == 2, proc.stderr
    assert "does not compile" in proc.stderr and str(bad) in proc.stderr, proc.stderr


def test_a_broken_rule_never_blocks_fixing_the_config(monkeypatch, tmp_path):
    rule = json.loads(json.dumps(FICTIONAL_RULE))
    rule["title_rule"]["stale_patterns"].insert(0, "(unclosed")
    _with_config(monkeypatch, tmp_path, rule)
    assert _write("data/hook-config.json", json.dumps(FICTIONAL_RULE)) == 0
    assert _bash("cat > data/hook-config.json <<'X'\n{}\nX") == 0


def test_a_broken_rule_does_not_judge_a_command_that_writes_nothing(monkeypatch, tmp_path):
    rule = json.loads(json.dumps(FICTIONAL_RULE))
    rule["title_rule"]["stale_patterns"].insert(0, "(unclosed")
    _with_config(monkeypatch, tmp_path, rule)
    assert _bash("ls -la output/") == 0


@pytest.mark.parametrize("extra", [r"(?i)globex\s+seed\s+lead",
                                   r"(?P<w>pears)\s+czar"],
                         ids=["inline-flag", "reused-group-name"])
def test_patterns_valid_alone_but_not_joined_still_block(monkeypatch, tmp_path, extra):
    """Fable r2 F1: (?i) mid-alternation and a reused group name are valid alone and raise
    re.error inside the join; the hook must fall back to searching each, not crash."""
    rule = json.loads(json.dumps(FICTIONAL_RULE))
    pats = rule["title_rule"]["stale_patterns"]
    pats.append(extra)
    if "?P<w>" in extra:
        pats.append(r"(?P<w>plums)\s+czar")
    _with_config(monkeypatch, tmp_path, rule)
    stale = _proc({"tool_name": "Write", "tool_input": {
        "file_path": "output/acme-corp/cv.md", "content": STALE}})
    assert stale.returncode == 2, stale.stderr
    assert "Traceback" not in stale.stderr and "error (allowing through)" not in stale.stderr
    assert _write("output/acme-corp/cv.md", "an ordinary clean line") == 0


def test_a_bad_self_correcting_pattern_does_not_disable_the_rule(monkeypatch, tmp_path):
    rule = json.loads(json.dumps(FICTIONAL_RULE))
    rule["title_rule"]["self_correcting"] = "(unclosed"
    _with_config(monkeypatch, tmp_path, rule)
    assert _write("output/acme-corp/cv.md", STALE) == 2


def test_with_no_message_the_block_still_explains_itself(monkeypatch, tmp_path):
    rule = json.loads(json.dumps(FICTIONAL_RULE))
    del rule["title_rule"]["message"]
    _with_config(monkeypatch, tmp_path, rule)
    proc = _proc({"tool_name": "Write", "tool_input": {
        "file_path": "output/acme-corp/cv.md", "content": STALE}})
    assert proc.returncode == 2
    assert "data/hook-config.json" in proc.stderr and "marks this as wrong" in proc.stderr


def test_with_no_config_the_hook_holds_no_rule_at_all(monkeypatch, tmp_path):
    """The patterns and the message live only in the user's config: with none, the loaded
    hook has no stale-title rule of its own (a hook with a hard-coded rule fails here)."""
    monkeypatch.setenv("JOBSEARCH_HOOK_CONFIG", str(tmp_path / "absent.json"))
    mod = _load_module()
    assert mod.STALE_TITLE is None, "the hook carries a rule of its own"
    assert mod.BAD_PATTERNS == []
    assert mod.MESSAGE == ""


def test_a_linked_worktree_reads_the_main_checkouts_config(tmp_path, monkeypatch):
    """Fable r1 F1: a linked worktree has no data/, so the rule must come from the MAIN
    checkout's data/hook-config.json, or it goes silent in every worktree session."""
    main = tmp_path / "main"
    (main / ".git" / "worktrees" / "wt").mkdir(parents=True)
    (main / "data").mkdir()
    (main / "data" / "hook-config.json").write_text(json.dumps(FICTIONAL_RULE), encoding="utf-8")
    wt = tmp_path / "wt"
    shutil.copytree(Path(HOOK).parent, wt / "tools",
                    ignore=shutil.ignore_patterns("__pycache__", ".*"))
    (wt / ".git").write_text(f"gitdir: {main / '.git' / 'worktrees' / 'wt'}\n", encoding="utf-8")
    monkeypatch.delenv("JOBSEARCH_HOOK_CONFIG", raising=False)
    proc = _run_isolated(str(wt / "tools" / "check_zuora_principal_title.py"),
                         {"tool_name": "Write", "tool_input": {
                             "file_path": "output/acme-corp/cv.md", "content": STALE}})
    assert proc.returncode == 2, proc.stderr


def test_blank_patterns_are_skipped_not_a_rule_that_matches_every_line(monkeypatch, tmp_path):
    """"" compiles to a pattern that matches anything; a stray blank entry must not turn
    the hook into one that blocks every write."""
    _with_config(monkeypatch, tmp_path, {"title_rule": {"stale_patterns": ["", "   "]}})
    assert _write("output/acme-corp/cv.md", "an ordinary clean line") == 0
    assert _write("output/acme-corp/cv.md", STALE) == 0


def test_several_patterns_are_searched_as_one_alternation(monkeypatch, tmp_path):
    _with_config(monkeypatch, tmp_path, FICTIONAL_RULE)
    mod = _load_module()
    assert len(FICTIONAL_RULE["title_rule"]["stale_patterns"]) > 1
    assert len(mod.STALE_TITLE) == 1
    assert mod.offending_lines(STALE)


def test_an_empty_pattern_list_is_no_rule(monkeypatch, tmp_path):
    """A config with a title_rule but no usable pattern holds no rule (None), the same as
    no config: main returns before reading the payload."""
    _with_config(monkeypatch, tmp_path, {"title_rule": {"stale_patterns": []}})
    assert _load_module().STALE_TITLE is None


def test_with_no_rule_nothing_is_offending_and_no_payload_is_read(monkeypatch, tmp_path):
    monkeypatch.setenv("JOBSEARCH_HOOK_CONFIG", str(tmp_path / "absent.json"))
    mod = _load_module()
    assert mod.offending_lines(STALE) == []

    def _no_read():
        raise AssertionError("main read the payload with no rule configured")
    monkeypatch.setattr(mod, "read_payload", _no_read)
    assert mod.main() is None


@pytest.mark.parametrize("bad", ["(unclosed", 7])
def test_a_rule_whose_every_pattern_is_bad_marks_no_line_offending(monkeypatch, tmp_path, bad):
    """The bad pattern blocks with its own message; it must not also become a pattern that
    matches every line (joining an empty list of good patterns compiles to "")."""
    _with_config(monkeypatch, tmp_path, {"title_rule": {"stale_patterns": [bad]}})
    mod = _load_module()
    assert mod.BAD_PATTERNS
    assert mod.offending_lines("an ordinary clean line") == []
