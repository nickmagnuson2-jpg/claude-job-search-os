"""No skill prints a shell command with a value from outside placed directly in it.

Origin: reviews of 2026-12-19. Two P0 findings: a pasted email holding $(...) ran as code,
because /remember and /networking showed the text inside double quotes on the command line.
Part 2c extends the check to every .claude/skills/*/*.md and to commands other than tools/
scripts (finding 3279.F1: cover-letter/SKILL.md:273 `open -R output/<company-slug>/...`).

A command in a skill takes a name, company, role, address, URL, phrase, path or a slug built
from any of them only by file: "$(cat -- <file:NAME>)". Other commands (open, rm, ls, grep,
git, gh, curl) cannot take the file form, so a skill uses a Claude tool step or a tools/ script.
"""
import re
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))

import outside_text  # noqa: E402

SKILLS = REPO / ".claude" / "skills"

# First words that make a code line or span a shell command. Anything ending in .py counts too.
SHELL_WORDS = frozenset(
    "python3 python bash sh zsh open mkdir cp mv rm ls cat grep egrep rg git gh curl wget pdftotext "
    "lpr ffmpeg whisper-cli rendercv wc head tail sed awk find echo touch xargs yt-dlp cd chmod "
    "pbcopy osascript diff jq npx npm pip test printf tee ln rmdir stat file mdfind unzip tar".split())

# Rows for blanks that are not outside text: (skill, blank as written, text the command holds, reason).
# Each row must still match a command in its skill, or the stale-row test fails.
ALLOW = [
    # An id a tool made (a capture id printed by draft_capture.py).
    ("networking", "<id>", "draft_capture.py confirm", "capture id printed by draft_capture.py, never typed from outside"),
    ("networking", "<id>", "mark-sent", "capture id printed by draft_capture.py"),
    ("remember", "<id>", "draft_capture.py confirm", "capture id printed by draft_capture.py"),
    ("remember", "<id>", "mark-sent", "capture id printed by draft_capture.py"),
    ("draft-email", "<capture-id>", "outreach-row", "capture id printed by draft_capture.py"),
    ("follow-up", "<capture-id>", "outreach-row", "capture id printed by draft_capture.py"),
    # A fixed choice.
    ("networking", "<commitments|owed|touchpoints>", "person_write.py", "one of three fixed section names"),
    ("networking", "<in|none>", "networking_write.py", "fixed choice of direction"),
    # A date the skill computes.
    ("prep-interview", "<doc date YYYY-MM-DD>", "--as-of", "date of the document, the skill's own today"),
    ("verify", "<epoch>", "cross_model_gate.py", "epoch of the newest commit, read from git by the skill"),
    ("verify", "<tip sha>", "cross_model_gate.py", "commit id printed by git"),
    ("verify", "<addr>", "finding_write.py", "finding address printed by the findings tool"),
    ("standup", "<today>", "role_decision_write.py", "today's date, computed by the skill"),
    ("standup", "<N>", "--row <N>", "row number printed in the table the skill showed"),
    ("standup", "<newest_id>", "daily_stoic.py", "id printed by tools/daily_stoic.py"),
    ("scan-contacts", "<count>", "contact_finder.py", "number of contacts the skill chooses"),
    ("outreach-batch", "<count>", "contact_finder.py", "number of contacts the skill chooses"),
    ("checkout", "<D>", "_morning-starter-", "logical date printed by tools/todo_read.py --logical-date"),
    ("checkout", "<yesterday>", "git log --since", "date the skill computes from today"),
]

# Commands that still hold outside text because no tools/ script takes the value as an argument
# and no Claude tool does the job. Each row is a case for the org: the reason names the smallest
# fix. Delete a row when the fix lands; the stale-row test then keeps the table honest.
PENDING = [
    ("analyze", "<owner>", "gh ", "no tools/ script wraps gh repo view / gh api; fix: tools/repo_probe.py OWNER REPO (file form)"),
    ("analyze", "<repo>", "gh ", "same as above"),
    ("analyze", "<owner>", "git clone", "no tools/ script clones a repo; fix: the same script with a clone subcommand into a folder it names"),
    ("analyze", "<repo>", "git clone", "same as above"),
    ("analyze", "<slug>", "git clone", "same as above; the script also removes the clone, so the rm -rf line goes"),
    ("analyze", "<slug>", "rm -rf /tmp/analyze-", "same as above"),
    ("analyze-stream", "<media>", "ffmpeg", "no stream_pipeline.py subcommand cuts a clip; fix: a repost-check subcommand that cuts and transcribes the first two minutes"),
    ("analyze-stream", "<media>", "whisper-cli", "same as above"),
    ("apply", "<org>", "-d '{", "no tools/ script fetches one Ashby posting; fix: ats_board.py ashby posting ORG ID, or a sibling script"),
    ("apply", "<id>", "-d '{", "same as above"),
    ("audit-pii", "<owner>", "gh api", "owner and repo are this repo's own remote; fix: a no-argument tools/ script that reads the remote and lists branches and PR heads"),
    ("audit-pii", "<repo>", "gh api", "same as above"),
    ("audit-pii", "<path>", "git check-ignore", "no tools/ script answers 'is this path ignored'; fix: sweep.py or a small script taking the path by file"),
    ("generate-cv", "<company-slug>", "rm -f output/", "no tools/ script deletes a generated PDF; fix: tools/render_cv.py YAML_PATH (file form) that deletes, renders, counts pages and cleans up"),
    ("generate-cv", "<cv_stem>", "rm -f output/", "same as above"),
    ("generate-cv", "<company-slug>", "rendercv render", "same as above"),
    ("generate-cv", "<cv_stem>", "rendercv render", "same as above"),
    ("generate-cv", "<cv_stem>", "--pdf-path", "same as above"),
    ("generate-cv", "<cv_stem>", "--markdown-path", "same as above"),
    ("generate-cv", "<company-slug>", "PdfReader", "same as above (page count)"),
    ("generate-cv", "<cv_stem>", "PdfReader", "same as above (page count)"),
    ("generate-cv", "<company-slug>", "rm -rf output/", "same as above (cleanup)"),
    ("trim-context-file", "<target>", "trim_context_gate.sh", "a .sh script cannot take the file form; fix: a tools/ .py wrapper or a Python port of the gate"),
]


def _first_word(command):
    words = command.split()
    while words and (re.fullmatch(r"[A-Za-z_]\w*=\S*", words[0]) or words[0] == "$"):
        words.pop(0)
    return words[0] if words else ""


def command_slots(text):
    """Blanks in a shell command: a code line or span that starts with a shell word or a .py
    script, or continues a command after a trailing backslash. Usage text and prose in a
    fence (`Usage: ...`, output samples) are not commands."""
    lines = text.split("\n")
    found = []
    for s in outside_text.find_shell_slots(text):
        if s.command.startswith("#"):
            continue
        word = _first_word(s.command)
        base = word.rsplit("/", 1)[-1]
        is_cmd = base in SHELL_WORDS or base.endswith(".py") or word.startswith("tools/")
        if not is_cmd and s.context.startswith("fence") and s.line >= 2:
            is_cmd = lines[s.line - 2].rstrip().endswith("\\")
        if is_cmd:
            found.append(s)
    return found


def _allowed(skill, slot):
    return any(r[0] == skill and r[1] == slot.placeholder and r[2] in slot.command
               for r in ALLOW + PENDING)


def violations(skill, text):
    return [(s.line, s.placeholder, s.command[:90]) for s in command_slots(text)
            if not _allowed(skill, s)]


def _skill_files():
    return sorted(SKILLS.glob("*/*.md"))


@pytest.mark.parametrize("path", _skill_files(), ids=lambda p: f"{p.parent.name}/{p.name}")
def test_no_command_holds_outside_text_directly(path):
    text = path.read_text(encoding="utf-8")
    assert violations(path.parent.name, text) == []


def test_every_allow_row_still_matches_a_command():
    texts = {}
    stale = []
    for skill, blank, needle, reason in ALLOW + PENDING:
        assert reason.strip(), f"allow row {(skill, blank, needle)} has no reason"
        if skill not in texts:
            texts[skill] = "\n".join(p.read_text(encoding="utf-8")
                                     for p in sorted((SKILLS / skill).glob("*.md")))
        if not any(s.placeholder == blank and needle in s.command
                   for s in command_slots(texts[skill])):
            stale.append((skill, blank, needle))
    assert stale == []


def test_the_check_sees_the_two_reported_commands():
    note = "```bash\npython3 tools/remember_classify.py --note \"[escaped $ARGUMENTS]\"\n```\n"
    log = "```bash\npython3 tools/networking_write.py log \"<name>\" --type note\n```\n"
    assert [s.placeholder for s in command_slots(note)] == ["$ARGUMENTS"]
    assert [s.placeholder for s in command_slots(log)] == ["<name>"]


def test_the_check_sees_the_cover_letter_open_command():
    """Finding 3279.F1: the origin line, verbatim."""
    line = ("> Generated `output/<company-slug>/MMDDYY-cover-letter.pdf`. Run `open -R "
            "output/<company-slug>/MMDDYY-cover-letter.pdf` to reveal in Finder (per "
            "memory/feedback_finder_open_for_attachment, drag-from-Finder is your application workflow).\n")
    assert [s.placeholder for s in command_slots(line)] == ["<company-slug>"]


@pytest.mark.parametrize("command", [
    "rm -rf /tmp/analyze-<slug>", "ls data/voice-corpus/granola/*<slug>*.md", "git grep -n <name>",
    "gh repo view <owner>/<repo>", "grep -i \"<Company>\" data/networking.md",
    "curl -s -d '{\"id\":\"<id>\"}' https://example.test", "mkdir -p output/<slug>",
])
def test_the_check_sees_other_shell_commands(command):
    assert command_slots(f"Run `{command}` now.\n"), command


def test_a_continuation_line_of_a_command_is_checked():
    text = "```bash\npython3 tools/x.py add \"$(cat -- <file:a>)\" \\\n  --role \"<role>\"\n```\n"
    assert "<role>" in [s.placeholder for s in command_slots(text)]


def test_the_file_form_passes_on_a_tools_line_only():
    ok = "```bash\nPYTHONIOENCODING=utf-8 python3 tools/x.py add \"$(cat -- <file:name>)\"\n```\n"
    bad = "```bash\nopen -R \"$(cat -- <file:name>)\"\n```\n"
    assert command_slots(ok) == []
    assert command_slots(bad)
