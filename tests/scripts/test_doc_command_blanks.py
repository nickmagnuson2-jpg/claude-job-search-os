"""No tracked template outside .claude/skills shows a shell command with a value from outside in it.

Origin: SECURITY P0, org job-search-org-121326-55, 2026-12-20. test_skill_note_commands.py checks
the skills. The same shape sat in framework/, docs/, tools/ notes and CLAUDE.md: a command line such
as `warm_path.py "<Company>"` that a session fills with a company or person name, so the text
reaches the shell inside double quotes. A blank inside a command is refused here unless it is the
file form "$(cat -- <file:NAME>)" or a row of ALLOW_DOCS covers it.

A row is (file, blank as written, program the blank is given to, reason). Valid reasons: a branch,
sha, tool name, hook name, job name or file path the session or the owner made; a fixed choice; text
that is not a command. Never valid: a company, person, role, URL, page text, or a slug built from one.
The checking functions are imported from test_skill_note_commands, not copied.
"""
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_skill_note_commands as skill_check  # noqa: E402

ROOTS = ("framework/", "docs/", "tools/", "examples/", "plugins/", "coaching/", ".claude/workflows/")
TOP = ("CLAUDE.md", "README.md")
SKIP_NAMES = ("docs/data-file-conventions.md",)

NOT_A_COMMAND = "not a command: a word in a comment, a tree listing or prose that the check reads as a blank"
USAGE = "usage line of a slash command the user types into Claude; no shell runs it"

ALLOW_DOCS = [
    ("CLAUDE.md", "{pushed_at}", "gh", "jq field name written in the command itself, the same on every run"),
    ("CLAUDE.md", "<file>", "mutation_check.py", "path of a source file the session or owner names"),
    ("CLAUDE.md", "<surface>", "friction_log.py", "name of the script or hook that failed"),
    ("CLAUDE.md", "<label>", "", "launchd job label"),
    ("CLAUDE.md", "<entry-slug>", "grep", "file name of a memory entry the owner or session made"),
    ("CLAUDE.md", "BLOCKS", "promotion_schema.py", NOT_A_COMMAND),
    ("CLAUDE.md", "PDF", "", NOT_A_COMMAND),
    ("README.md", "PDF", "", NOT_A_COMMAND),
    ("docs/faq.md", "<job>", "bash", "launchd job name"),
    ("docs/guardrails/check_bare_python.md", "<script>", "", "tool name"),
    ("docs/guardrails/check_network_git.md", "<dir>", "git", "folder path the session names"),
    ("docs/guardrails/check_network_git.md", "<path>", "git", "file path in the repository"),
    ("docs/hooks.md", "PATH", "cat", "names the path value-path printed, in a sentence describing the file form"),
    ("docs/maintaining.md", "<name>", "", "tool name"),
    ("docs/maintaining.md", "<name>", "check_", "hook name"),
    ("docs/maintaining.md", "<base>", "git", "branch or sha"),
    ("docs/maintaining.md", "<tip>", "git", "branch or sha"),
    ("docs/maintaining.md", "<branch>", "suite_record.py", "branch name"),
    ("docs/maintaining.md", "<file>", "land_branch.py", "file the session writes the push line to"),
    ("docs/maintaining.md", "<b1>", "land_branch.py", "branch name"),
    ("docs/maintaining.md", "<b2>", "land_branch.py", "branch name"),
    ("docs/methodology.md", "{install|uninstall|status}", "bash", "fixed choice of three words"),
    ("docs/mutation-baseline-runbook.md", "<tool>", "mutation_check.py", "tool name"),
    ("docs/privacy.md", "<file>", "git", "file path in the repository"),
    ("docs/tools-reference.md", "<quoted path>", "cat", "names the path value-path printed, in a sentence describing the file form"),
    ("docs/tools-reference.md", "{install|uninstall|status}", "bash", "fixed choice of three words"),
    ("docs/tools-reference.md", "<branch>", "land_branch.py", "branch name"),
    ("docs/usage.md", "<topic>", "", USAGE),
    ("docs/usage.md", "<paths>", "--comprehensive]", USAGE),
    ("framework/application-workflow.md", "<slug1>", "projects_to_yaml.py", "name of a file in data/projects the owner made"),
    ("framework/application-workflow.md", "<slug2>", "projects_to_yaml.py", "name of a file in data/projects the owner made"),
    ("framework/deck-rubric.md", "<deck.html>", "check_deck_craft.py", "path of the deck file the session built"),
    ("framework/multi-model-architecture.md", "<base>", "git", "branch or sha"),
    ("framework/multi-model-architecture.md", "<paths>", "git", "file paths in the repository"),
    ("framework/multi-model-architecture.md", "<head>", "git", "branch or sha"),
    ("framework/multi-model-architecture.md", "<why>", "", "the owner types this line, never the session; the reason is the owner's own text"),
    ("framework/templates/build-log.md", "<slug>", "frame:", "a field line of the build-log template, not a command; names a file path"),
    ("framework/templates/overnight-brief.md", "ENTRY_FILE", "workstream_write.py", "path of the entry file the session wrote"),
    ("framework/templates/swarm-retro.md", "<MMDD>", "swarm_lessons_write.py", "the session's own date"),
    ("framework/templates/swarm-retro.md", "<name>", "swarm_lessons_write.py", "the session's own name"),
    ("tools/HOOK_AUTHORING.md", "<hook>", "friction_log.py", "hook name"),
    ("tools/HOOK_AUTHORING.md", "EOF", "git", "heredoc end marker in an example of a pattern a hook strips; never run"),
    ("tools/HOOK_SPEC_status_query_verification.md", "<relative>", "cd", "names the command shape a hook looks for; never run"),
]

# CLAUDE.md is the owner's file and is not edited here. These blanks stand where a search word or
# free text is typed, and no valid reason covers them. They are listed so the test stays honest:
# the table may hold CLAUDE.md rows only and may not grow. Each is open for the owner.
OWNER_OPEN = [
    ("CLAUDE.md", "<term>", "grep", "OPEN: a search term; it can be a company or person name"),
    ("CLAUDE.md", "<term>", "xargs", "OPEN: a search term; it can be a company or person name"),
    ("CLAUDE.md", "<vendor/technique>", "grep", "OPEN: a vendor name"),
    ("CLAUDE.md", "<function>", "grep", "OPEN: a search word"),
    ("CLAUDE.md", "<signature>", "audit_rule_violations.py", "OPEN: a pattern the session writes from a correction"),
    ("CLAUDE.md", "<nature>", "friction_log.py", "OPEN: free text describing a failure"),
    ("CLAUDE.md", "<what you did instead>", "friction_log.py", "OPEN: free text"),
]

# The exact text, before the fix, of each line that took an outside value.
OLD_LINES = [
    ('docs/tools-reference.md', 392, '| `warm_path.py` | One warm-path search for an Outreach Brief: `warm_path.py "<Company>" [--name "<Person>" ...] [--json]` searches `data/networking.md`, every `data/people/*.md` and the newest LinkedIn `Connections.csv` (Company and name columns only), read from the main checkout even when run from a worktree, case-insensitive and whole-word (a short name inside a longer word is not a hit, unlike `records_lookup.py`\'s substring match), prints each hit as path:line and one `count_report.py` `scope:` line per source (lines or rows searched, lines with a hit). A missing source is named in the headline, which never reads "0 hits" while any source is missing; with all three missing it says "not searched" and exits 3. Reads only. |'),
    ('framework/application-workflow.md', 65, '2. **Count pages.** `PYTHONIOENCODING=utf-8 python3 -c "from pypdf import PdfReader; print(len(PdfReader(\'output/<slug>/MMDDYY-<cv_stem>.pdf\').pages))"`. For the candidate this must be 1; trim per Length & One-Page Verification if over. **Delete the PDF before each render** (`rm -f output/<slug>/MMDDYY-<cv_stem>.pdf`): a failed render writes no PDF, and a leftover one from the previous run then counts as a pass.'),
    ('framework/application-workflow.md', 66, '3. **Clean up** `rm -rf output/<slug>/rendercv_output/` once verified.'),
    ('framework/linkedin-post-readout-runbook.md', 48, '3. **Build.** Run `python3 -I tools/linkedin_post_readout.py build output/<company>/readout-config.json <export.xlsx> output/<company>/MMDDYY-linkedin-post-readout.html --vercel-dir output/<company>/<vercel-folder>`.'),
]


def doc_files():
    out = subprocess.run(["git", "ls-files", "-z", "*.md"], cwd=REPO, capture_output=True, timeout=60)
    assert out.returncode == 0
    names = [n for n in out.stdout.decode("utf-8").split("\0") if n]
    return sorted(n for n in names
                  if (n.startswith(ROOTS) or n in TOP) and "CHANGELOG" not in n.upper() and n not in SKIP_NAMES)


def _rows(allow):
    return ALLOW_DOCS + OWNER_OPEN if allow is None else allow


def blank_violations(path, text, allow=None):
    """(line, blank, command) for each blank in a command that no row covers. A row covers a blank
    only when every place the blank stands is an argument of the row's program."""
    rows = _rows(allow)
    bad = []
    for slot in skill_check.command_slots(text):
        places = skill_check.blank_places(skill_check.full_command(text, slot), slot.placeholder)
        covered = bool(places) and all(
            any(r[0] == path and r[1] == slot.placeholder and r[2] == program for r in rows)
            for program, _ in places)
        if not covered:
            bad.append((slot.line, slot.placeholder, slot.command[:90]))
    return bad


@pytest.mark.parametrize("path", doc_files())
def test_no_command_in_a_template_holds_outside_text_directly(path):
    assert blank_violations(path, (REPO / path).read_text(encoding="utf-8")) == []


def test_every_allow_row_still_matches_a_command():
    stale = []
    for row in _rows(None):
        assert len(row) == 4 and row[3].strip(), f"row {row[:3]} has no reason"
        path, blank, program, _ = row
        text = (REPO / path).read_text(encoding="utf-8")
        hit = False
        for s in skill_check.command_slots(text):
            places = skill_check.blank_places(skill_check.full_command(text, s), s.placeholder)
            if s.placeholder == blank and any(p == program for p, _ in places):
                hit = True
        if not hit:
            stale.append(row[:3])
    assert stale == []


def test_the_open_table_holds_claude_md_only_and_is_pinned():
    assert {r[0] for r in OWNER_OPEN} == {"CLAUDE.md"}
    assert len(OWNER_OPEN) == 7
    assert all(r[3].startswith("OPEN:") for r in OWNER_OPEN)


def test_the_scope_names_the_tracked_files_it_means_to():
    files = doc_files()
    for must in ("CLAUDE.md", "README.md", "docs/tools-reference.md", "framework/application-workflow.md"):
        assert must in files
    assert not any("CHANGELOG" in f.upper() for f in files)


@pytest.mark.parametrize("path,line,text", OLD_LINES, ids=[f"{p}:{n}" for p, n, _ in OLD_LINES])
def test_the_old_text_of_each_fixed_line_is_refused(path, line, text):
    assert blank_violations(path, text + "\n") != []


@pytest.mark.parametrize("text", [
    '```bash\npython3 tools/tool.py "<Company>"\n```\n',
    'Run `PYTHONIOENCODING=utf-8 python3 tools/tool.py "<Company>" --name "<Person>"` now.\n',
    '```\ntool.py "<Company>"\n```\n',
])
def test_a_made_up_new_file_with_a_company_in_a_command_is_refused(text):
    assert blank_violations("docs/made-up-new-file.md", text) != []


def test_the_file_form_passes_and_a_row_covers_only_its_own_file_blank_and_program():
    ok = '```bash\nPYTHONIOENCODING=utf-8 python3 tools/tool.py "$(cat -- <file:company>)"\n```\n'
    assert blank_violations("docs/new.md", ok) == []
    row = [("docs/new.md", "<branch>", "land_branch.py", "branch name")]
    text = "```bash\npython3 tools/land_branch.py <branch>\n```\n"
    assert blank_violations("docs/new.md", text, allow=row) == []
    assert blank_violations("docs/other.md", text, allow=row) != []
    assert blank_violations("docs/new.md", text.replace("land_branch", "other"), allow=row) != []
    assert blank_violations("docs/new.md", text.replace("<branch>", "<company>"), allow=row) != []
