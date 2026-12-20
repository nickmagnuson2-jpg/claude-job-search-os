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
import shlex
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
    ("checkout", "<id>", "granola_cli.py pull", "meeting id printed by tools/granola_cli.py in the list the skill just showed"),
    ("standup", "<id>", "source_check.py mark", "source id printed in the table by tools/source_check.py"),
    ("standup", "<today>", "--set-status", "today's date, computed by the skill"),
    ("standup", "{t}", "print(f'", "python f-string field filled by python when it runs, not by the skill"),
    ("standup", "{c}", "print(f'", "python f-string field filled by python when it runs, not by the skill"),
    ("standup", "{e}", "print(f'", "python f-string field filled by python when it runs, not by the skill"),
    ("standup", "{kind}", "print(f'", "python f-string field filled by python when it runs, not by the skill"),
    ("learn", "<desc>", "--audience", "a flag the user types to /learn itself; no shell command runs it"),
]

# ALL-CAPS blanks in a command that are NOT free text (G-F5): (skill, word, text the command holds,
# phrase the skill text must hold to say it is a closed list, reason). The phrase is checked in the
# skill file, so a row whose skill stopped saying "one of ..." goes stale and fails.
CAPS_ALLOW = [
    ("pipe", "VERDICT", "pipe_write.py", "`VERDICT` is one of `fit`, `not-fit`, `neutral`, `unknown`", "closed list of four words"),
    ("pipe", "STAGE", "pipe_write.py", "`STAGE` is `Withdrawn`, `Rejected` or `Accepted`", "closed list of three words"),
    ("todo", "PRIORITY", "todo_write.py", "`PRIORITY` is `High`, `Med` or `Low`", "closed list of three words"),
    ("personal-todo", "PRIORITY", "personal_todo_write.py", "`PRIORITY` is `High`, `Med` or `Low`", "closed list of three words"),
    ("standup", "DECISION", "role_decision_write.py", "`DECISION` is `apply`, `skip` or `outreach`", "closed list of three words"),
    ("wispr", "LOG", "living_log_append.py", "`LOG` is one of `garden`, `practice`, `coffee`, `farmers-market`", "closed list of four words"),
    ("new-guard", "KIND", "new_guard.py scaffold", "`KIND` is `content` or `command`", "closed list of two words"),
    ("new-guard", "TOOLS", "new_guard.py replay", "`TOOLS` is `Write,Edit,MultiEdit` for a content hook or `Bash` for a command hook", "closed list of two values"),
    ("prep-interview", "ARTIFACT", "outreach_status.py", "`ARTIFACT` is one of `cv`, `cover-letter`, `deck`, `portfolio`, `writeup`, `link`", "closed list of six words"),
    ("audit-pii", "HEAD", "git rev-parse HEAD", "git rev-parse HEAD", "git's own name for the current commit, not a value"),
]

SHELL_LABELS = frozenset("bash sh zsh shell console shell-session terminal sh-session".split())
WRAPPERS = frozenset("sudo env time nohup exec command builtin nice then do else".split())
_LEAD = re.compile(r"^(?:\s+|`+|>+|[-*+]\s+|\d+[.)]\s+|[$%]\s+)")
_CHAIN = re.compile(r"&&|\|\||\$\(|[;|&()]")
_CAPS_WORD = re.compile(r"[A-Z][A-Z0-9_]{2,}")


def _strip_lead(text):
    """Drop what can sit in front of a command: spaces, backticks, quote marks, list marks,
    a numbered-list mark, a prompt ($ or %)."""
    while True:
        m = _LEAD.match(text)
        if not m:
            return text
        text = text[m.end():]


def _first_word(command):
    words = _strip_lead(command).split()
    while words and (re.fullmatch(r"[A-Za-z_]\w*=\S*", words[0]) or words[0] in WRAPPERS):
        words.pop(0)
    return words[0] if words else ""


def _is_command_word(word):
    base = word.rsplit("/", 1)[-1]
    return base in SHELL_WORDS or base.endswith(".py") or word.startswith("tools/")


def looks_like_command(command):
    """A command, however it is introduced: any segment of a chain (&& || ; | ( ) $( `) whose
    first word, after list marks, a prompt, env assignments and wrappers (sudo, env, time),
    is a shell word or a .py script. A fragment that starts with a flag and holds a quoted value
    (`--found "<x>"`) is a piece of a command: the quotes show it is meant to be typed."""
    if not outside_text.FILE_FORM.sub("", command).strip(" \t`"):
        return False  # a value alone ("$(cat -- <file:x>)"), the text of a command, not a command
    quoted = '"' in command or "'" in command
    return any(_is_command_word(_first_word(seg)) or (quoted and _first_word(seg).startswith("--"))
               for seg in _CHAIN.split(command))


def _prose_label(tok):
    label = tok.info.strip().split()[0].lower() if tok.info.strip() else ""
    return label, label in outside_text.PROSE_LABELS


def code_units(text):
    """(line, context, command) for every code line and span, prose fences included: a fence
    labelled text or markdown holds the commands a skill tells Claude to run, and the old check
    skipped them (G-F6). Inside a prose fence, backticked spans are read, and a bare line counts
    when it looks like a command."""
    parser = outside_text._parser()
    out = []
    for tok in parser.parse(text):
        if tok.type == "fence":
            label, prose = _prose_label(tok)
            ctx = f"fence:{label}" if label else "fence"
            first = tok.map[0] + 2
            for k, line in enumerate(tok.content.split("\n")):
                if not prose or ("`" not in line and looks_like_command(line)):
                    out.append((first + k, ctx, line.strip()))
            if prose:
                for inner in parser.parse(tok.content):
                    for c in inner.children or []:
                        if c.type == "code_inline":
                            out.append((first + (inner.map[0] if inner.map else 0), "inline",
                                        c.content.strip()))
        elif tok.type == "code_block":
            for k, line in enumerate(tok.content.split("\n")):
                out.append((tok.map[0] + 1 + k, "indented", line.strip()))
        else:
            for c in tok.children or []:
                if c.type == "code_inline":
                    out.append((tok.map[0] + 1 if tok.map else 1, "inline", c.content.strip()))
    return out


def heredoc_body_lines(text):
    """Line numbers inside a heredoc body in a fence. The body is data fed to a program, not a
    command; blanks in it are the end-marker check's business (test_outside_text.py pins them)."""
    body = set()
    for tok in outside_text._parser().parse(text):
        if tok.type not in ("fence", "code_block"):
            continue
        first = tok.map[0] + (2 if tok.type == "fence" else 1)
        delim = None
        for k, line in enumerate(tok.content.split("\n")):
            if delim is not None:
                if line.lstrip("\t") == delim:
                    delim = None
                else:
                    body.add(first + k)
                continue
            m = outside_text._HEREDOC.search(line)
            if m:
                delim = m.group(3) or m.group(4) or m.group(5)
    return body


def _arguments(command):
    """The words of a command as the shell reads them: a quoted string is one word."""
    plain = outside_text.FILE_FORM.sub("form", command)
    try:
        return shlex.split(plain)
    except ValueError:
        return plain.split()  # unbalanced quotes: every piece is a word (fail closed)


def caps_slots(text):
    """ALL-CAPS words standing alone as an argument of a command (G-F5): `"NEW_STAGE"`, `VERDICT`.
    They are blanks the skill fills with free text, however they are spelled. Env assignments
    (NAME=value), flags and $VARIABLES are not words standing alone."""
    found = []
    body = heredoc_body_lines(text)
    for line, ctx, command in code_units(text):
        if line in body or command.startswith("#") or not looks_like_command(command):
            continue
        for tok in _arguments(command):
            word = tok.strip("\"'[]()`,.;")
            if _CAPS_WORD.fullmatch(word):
                found.append(outside_text.Slot(line, word, ctx, command[:200]))
    return found


def command_slots(text):
    """Blanks in a shell command. A code line or span is a command when any segment of it
    starts with a shell word or a .py script, however it is introduced (list mark, prompt, env
    assignment, `cd x &&`); every line of a fence labelled bash/sh/zsh/shell/console is one
    (fail closed); a line after a trailing backslash continues one. Prose fences are read too.
    Usage text and prose in an unlabelled fence (`Usage: ...`, output samples) are not commands."""
    lines = text.split("\n")
    found = []
    pool = list(outside_text.find_shell_slots(text))
    parser = outside_text._parser()
    for tok in parser.parse(text):
        if tok.type == "fence" and _prose_label(tok)[1]:
            first = tok.map[0] + 2
            for s in outside_text.find_shell_slots(tok.content):
                pool.append(outside_text.Slot(first + s.line - 1, s.placeholder, s.context, s.command))
            # A bare line in a prose fence is not code to the parser; read it as a command line.
            have = {(s.line, s.placeholder) for s in pool}
            for k, line in enumerate(tok.content.split("\n")):
                if "`" in line or not looks_like_command(line):
                    continue  # a backticked span is read as a span, not as a bare line
                code = line.strip()
                if outside_text._form_allowed(code):
                    code = outside_text.FILE_FORM.sub("", code)
                for m in outside_text.BLANK.finditer(code):
                    if (first + k, m.group(0)) not in have:
                        pool.append(outside_text.Slot(first + k, m.group(0), "fence:prose",
                                                      line.strip()[:200]))
    body = heredoc_body_lines(text)
    for s in pool:
        if s.command.startswith("#") or s.line in body:
            continue
        label = s.context.split(":", 1)[1] if s.context.startswith("fence:") else ""
        is_cmd = looks_like_command(s.command) or label in SHELL_LABELS
        if not is_cmd and s.context.startswith("fence") and s.line >= 2:
            is_cmd = lines[s.line - 2].rstrip().endswith("\\")
        if is_cmd:
            found.append(s)
    return found + caps_slots(text)


def _allowed(skill, slot):
    if any(r[0] == skill and r[1] == slot.placeholder and r[2] in slot.command for r in ALLOW):
        return True
    text = _skill_text(skill)
    return any(r[0] == skill and r[1] == slot.placeholder and r[2] in slot.command and r[3] in text
               for r in CAPS_ALLOW)


def _skill_text(skill):
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted((SKILLS / skill).glob("*.md")))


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
    for skill, blank, needle, reason in ALLOW:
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


# ---- Round 2c-3: the check fails closed (C-F1, G-F5, G-F6) ----

STANDUP_ORIGIN = (
    "```markdown\n"
    "### Awaiting Response\n\n"
    "A thread Nick says is resolved (no reply coming, or the loop closed elsewhere) leaves this list\n"
    "when its row is marked `Closed`, the terminal status (2026-10-29, todo #120). Only on his word:\n"
    "`PYTHONIOENCODING=utf-8 python3 tools/outreach_status.py --recipient \"<name>\" --set-status "
    "--date <YYYY-MM-DD> --status Closed`.\n"
    "```\n")


def test_the_check_sees_the_standup_command_inside_a_markdown_fence():
    """C-F1, the origin line (standup/SKILL.md:869), verbatim, inside the fence that hid it."""
    assert [s.placeholder for s in command_slots(STANDUP_ORIGIN)] == ["<name>", "<YYYY-MM-DD>"]


def test_the_check_sees_the_standup_command_without_its_fence():
    line = STANDUP_ORIGIN.split("\n")[5] + "\n"
    assert [s.placeholder for s in command_slots(line)] == ["<name>", "<YYYY-MM-DD>"]


@pytest.mark.parametrize("line", [
    "`python3 tools/x.py add \"<name>\"`",
    "- python3 tools/x.py add \"<name>\"",
    "* `python3 tools/x.py add \"<name>\"`",
    "1. python3 tools/x.py add \"<name>\"",
    "$ python3 tools/x.py add \"<name>\"",
    "> python3 tools/x.py add \"<name>\"",
    "PYTHONIOENCODING=utf-8 FOO=1 python3 tools/x.py add \"<name>\"",
    "cd tools && python3 x.py add \"<name>\"",
    "cd /tmp; open \"<name>\"",
    "true || git grep \"<name>\"",
    "echo hi | grep \"<name>\"",
    "sudo rm -rf \"<name>\"",
    "env X=1 python3 tools/x.py add \"<name>\"",
    "time python3 tools/x.py add \"<name>\"",
    "( cd x && rm \"<name>\" )",
])
def test_a_command_cannot_hide_behind_a_lead_in(line):
    for text in (f"```bash\n{line}\n```\n", f"```markdown\n{line}\n```\n", f"```\n{line}\n```\n",
                 f"```text\n{line}\n```\n"):
        assert command_slots(text), text


@pytest.mark.parametrize("line", ["foo --bar \"<name>\"", "xyzzy \"<name>\""])
def test_every_line_in_a_bash_fence_is_a_command(line):
    assert [s.placeholder for s in command_slots(f"```bash\n{line}\n```\n")] == ["<name>"]


def test_prose_in_a_markdown_fence_is_not_a_command():
    text = "```markdown\nSend a note to <name> about <topic>.\nUsage: tools/x.py <name>\n```\n"
    assert command_slots(text) == []


def test_an_all_caps_blank_in_a_command_is_a_raw_value():
    """G-F5, the origin line (pipe/SKILL.md:93)."""
    line = ("```bash\nPYTHONIOENCODING=utf-8 python3 tools/pipe_write.py --repo-root . update "
            "\"$(cat -- <file:company>)\" \"NEW_STAGE\" [--role \"$(cat -- <file:role>)\"]\n```\n")
    assert [s.placeholder for s in command_slots(line)] == ["NEW_STAGE"]


@pytest.mark.parametrize("word", ["STAGE", "NEW_STAGE", "VERDICT", "NAME", "ROLE"])
def test_an_all_caps_word_standing_alone_is_a_blank(word):
    assert [s.placeholder for s in command_slots(f"Run `python3 tools/x.py add {word}`\n")] == [word]
    assert [s.placeholder for s in command_slots(f"```bash\npython3 tools/x.py add \"{word}\"\n```\n")] == [word]


def test_env_names_and_flags_are_not_all_caps_blanks():
    text = ("```bash\nPYTHONIOENCODING=utf-8 python3 tools/x.py add --flag \"$HOME\" "
            "--dry-run --kind=DM\n```\n")
    assert command_slots(text) == []


def test_every_caps_allow_row_still_matches_and_the_skill_still_says_closed_list():
    stale = []
    for skill, word, needle, phrase, reason in CAPS_ALLOW:
        assert reason.strip() and phrase.strip(), f"caps row {(skill, word)} has no reason or phrase"
        text = _skill_text(skill)
        hit = any(s.placeholder == word and needle in s.command for s in caps_slots(text))
        if not (hit and phrase in text):
            stale.append((skill, word, needle))
    assert stale == []


def test_a_caps_word_is_refused_when_its_row_names_another_command():
    text = "```bash\npython3 tools/other.py add \"VERDICT\"\n```\n"
    assert violations("pipe", text) != []


def test_a_caps_row_needs_the_phrase_in_the_skill():
    # pipe's VERDICT row holds only while pipe/SKILL.md says the closed list; the phrase is checked
    # in the skill text, so a skill without it gets no exemption.
    row = next(r for r in CAPS_ALLOW if r[:2] == ("pipe", "VERDICT"))
    assert row[3] in _skill_text("pipe")
    assert row[3] not in _skill_text("todo")


# ---- Round 2c-3 item 5: a skill that uses the file form must be allowed to run value-path ----

VALUE_PATH_ALLOW = "Bash(PYTHONIOENCODING=utf-8 python3 tools/outside_text.py value-path:*)"

# Skills that use the file form and have an allowed-tools line with no Write entry at all: the
# value source file (the Write step before value-path) has no grant to land under, so each
# value file asks the user first. Pinned so a new skill cannot join silently (round 2c-3 item 5).
NO_WRITE_GRANT = frozenset({"audit-pii", "check", "new-guard", "personal-todo", "pipe",
                            "scan-contacts", "start", "todo"})


def _allowed_tools_line(text):
    m = re.search(r"^allowed-tools:[ \t]*(.*)$", text, re.MULTILINE)
    return m.group(1) if m else None


def _unrestricted(entries, tool):
    return re.search(rf"(?<![\w(]){tool}(?![\w(])", entries) is not None


def _file_form_skills():
    out = []
    for p in sorted(SKILLS.glob("*/SKILL.md")):
        text = p.read_text(encoding="utf-8")
        if "<file:" in text and _allowed_tools_line(text) is not None:
            out.append((p.parent.name, _allowed_tools_line(text)))
    return out


@pytest.mark.parametrize("skill,entries", _file_form_skills(), ids=lambda v: v if isinstance(v, str) and len(v) < 40 else "")
def test_a_skill_using_the_file_form_allows_value_path(skill, entries):
    assert VALUE_PATH_ALLOW in entries or _unrestricted(entries, "Bash"), skill


def test_the_value_path_check_sees_a_skill_that_lacks_it():
    entries = "Read(*), Write(output/**), Bash(PYTHONIOENCODING=utf-8 python3 tools/skill_cmd.py:*)"
    assert not (VALUE_PATH_ALLOW in entries or _unrestricted(entries, "Bash"))
    assert _unrestricted("Read(*), Bash", "Bash")
    assert not _unrestricted("Read(*), Bash(ls:*)", "Bash")


def test_skills_with_no_write_grant_are_the_pinned_list():
    lacking = {s for s, entries in _file_form_skills() if not _unrestricted(entries, "Write")
               and "Write(" not in entries}
    assert lacking == NO_WRITE_GRANT


# ---- Follow-up: a heredoc whose body takes a value is the original P0 shape ----
# A line of the filled body equal to the delimiter ends the heredoc and the shell runs the rest.

WISPR_ORIGIN = (
    "```bash\n"
    "PYTHONIOENCODING=utf-8 python3 \\\n"
    "  tools/inbox_lock.py prepend \\\n"
    "  --inbox data/inbox.md --stdin <<'BLOCK'\n"
    "<the entry below>\n"
    "BLOCK\n"
    "```\n")

DISCOVER_ORIGIN = (
    "```bash\n"
    "PYTHONIOENCODING=utf-8 python3 tools/company_queue.py --repo-root . add --preset lane-a <<'JSON'\n"
    "[{\"name\": \"Acme AI\", \"description\": \"<from the tool>\", \"score\": 9,\n"
    "  \"lane\": \"A\", \"geo_band\": \"home\", \"geo_flag\": false, \"stage_text\": \"Series C\",\n"
    "  \"fit\": \"<one-line fit read>\", \"url\": \"<careers link>\", \"slug_guess\": \"acme-ai\",\n"
    "  \"recommendation\": \"promote\", \"bench\": \"thin\", \"bench_note\": \"<what you found>\",\n"
    "  \"pipeline_note\": \"Previously closed: <stage, date>\"}]\n"
    "JSON\n"
    "```\n")

# Heredocs with a fixed body (no blank): (skill, text of the opener line, reason). Each row must
# still match, or the stale-row test fails.
HEREDOC_ALLOW = [
    ("standup", "python3 - <<'PY'", "fixed program: reads local registry state, no value is typed into its body"),
]


def heredoc_openers(text):
    """(line, delimiter, opener text, body lines) for every heredoc in a code fence, an indented
    block or an inline span (an inline opener's body is filled outside the span: always unsafe)."""
    out = []
    parser = outside_text._parser()
    for tok in parser.parse(text):
        if tok.type in ("fence", "code_block"):
            first = tok.map[0] + (2 if tok.type == "fence" else 1)
            lines = tok.content.split("\n")
            k = 0
            while k < len(lines):
                m = outside_text._HEREDOC.search(lines[k])
                if not m or lines[k].lstrip().startswith("#"):
                    k += 1
                    continue
                delim = m.group(3) or m.group(4) or m.group(5)
                j = k + 1
                while j < len(lines) and lines[j].lstrip("\t" if m.group(1) else "") != delim:
                    j += 1
                out.append((first + k, delim, lines[k].strip(), lines[k + 1:j]))
                k = j + 1
        else:
            for c in tok.children or []:
                if c.type == "code_inline" and outside_text._HEREDOC.search(c.content):
                    out.append((tok.map[0] + 1 if tok.map else 1, "?", c.content.strip(), ["<filled outside the span>"]))
    return out


def heredoc_violations(skill, text):
    bad = []
    for line, delim, opener, body in heredoc_openers(text):
        has_blank = any(outside_text.BLANK.search(b) for b in body) or "<filled outside the span>" in body
        listed = any(r[0] == skill and r[1] in opener for r in HEREDOC_ALLOW)
        if has_blank or not listed:
            bad.append((line, delim, opener[:80]))
    return bad


@pytest.mark.parametrize("origin", [WISPR_ORIGIN, DISCOVER_ORIGIN], ids=["wispr", "discover-companies"])
def test_the_heredoc_check_sees_both_origin_blocks(origin):
    assert heredoc_violations("wispr", origin) != []


def test_a_heredoc_with_a_fixed_body_passes_only_through_an_allow_row():
    text = "```bash\nPYTHONIOENCODING=utf-8 python3 - <<'PY'\nprint(1)\nPY\n```\n"
    assert heredoc_violations("standup", text) == []
    assert heredoc_violations("other", text) != []


def test_a_blank_in_a_listed_heredoc_is_still_a_violation():
    text = "```bash\nPYTHONIOENCODING=utf-8 python3 - <<'PY'\nprint('<name>')\nPY\n```\n"
    assert heredoc_violations("standup", text) != []


def test_an_inline_heredoc_opener_is_a_violation():
    assert heredoc_violations("x", "Run `python3 tools/w.py --body-file - <<'EOF'` then the lines.\n") != []


@pytest.mark.parametrize("path", _skill_files(), ids=lambda p: f"{p.parent.name}/{p.name}")
def test_no_skill_heredoc_takes_a_value(path):
    assert heredoc_violations(path.parent.name, path.read_text(encoding="utf-8")) == []


def test_every_heredoc_allow_row_still_matches():
    stale = [r[:2] for r in HEREDOC_ALLOW
             if not any(r[1] in opener for _, _, opener, _ in heredoc_openers(_skill_text(r[0])))]
    assert stale == [] and all(r[2].strip() for r in HEREDOC_ALLOW)
