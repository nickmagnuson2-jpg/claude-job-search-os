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

# Rows for blanks that are not outside text: (skill, blank as written, the program it is given to,
# the words straight before it, reason). A row covers only that argument of that program.
# Each row must still match a command in its skill, or the stale-row test fails.
ALLOW = [
    ("networking", "<id>", "draft_capture.py", "confirm", "capture id printed by draft_capture.py, never typed from outside"),
    ("networking", "<id>", "networking_write.py", "mark-sent --capture", "capture id printed by draft_capture.py"),
    ("remember", "<id>", "draft_capture.py", "confirm", "capture id printed by draft_capture.py"),
    ("remember", "<id>", "networking_write.py", "mark-sent --capture", "capture id printed by draft_capture.py"),
    ("draft-email", "<capture-id>", "draft_capture.py", "outreach-row", "capture id printed by draft_capture.py"),
    ("follow-up", "<capture-id>", "draft_capture.py", "outreach-row", "capture id printed by draft_capture.py"),
    ("networking", "<commitments|owed|touchpoints>", "person_write.py", "--section", "one of three fixed section names"),
    ("networking", "<in|none>", "networking_write.py", "--direction", "fixed choice of direction"),
    ("prep-interview", "<doc date YYYY-MM-DD>", "outreach_status.py", "--as-of", "date of the document, the skill's own today"),
    ("verify", "<epoch>", "cross_model_gate.py", "--since", "epoch of the newest commit, read from git by the skill"),
    ("verify", "<tip sha>", "cross_model_gate.py", "--tip", "commit id printed by git"),
    ("verify", "<addr>", "finding_write.py", "set", "finding address printed by the findings tool"),
    ("verify", "<id>", "finding_write.py", "--next-item", "item id printed by workstream_write.py"),
    ("standup", "<today>", "role_decision_write.py", "--date", "today's date, computed by the skill"),
    ("standup", "<N>", "role_decision_write.py", "--row", "row number printed in the table the skill showed"),
    ("standup", "<newest_id>", "daily_stoic.py", "--mark-prompted", "id printed by tools/daily_stoic.py"),
    ("scan-contacts", "<count>", "contact_finder.py", "--num", "number of contacts the skill chooses"),
    ("outreach-batch", "<count>", "contact_finder.py", "--num", "number of contacts the skill chooses"),
    ("checkout", "<D>", "todo_write.py", "_morning-starter-", "logical date printed by tools/todo_read.py --logical-date"),
    ("checkout", "<yesterday>", "git", "--since=", "date the skill computes from today"),
    ("checkout", "<id>", "granola_cli.py", "pull", "meeting id printed by tools/granola_cli.py in the list the skill just showed"),
    ("standup", "<id>", "source_check.py", "mark", "source id printed in the table by tools/source_check.py"),
    ("standup", "<today>", "outreach_status.py", "--date", "today's date, computed by the skill"),
    ("standup", "{t}", "f'", "f", "python f-string field filled by python when it runs, not by the skill"),
    ("standup", "{c}", "f'", "nights=", "python f-string field filled by python when it runs, not by the skill"),
    ("standup", "{e}", "f'", "elapsed=", "python f-string field filled by python when it runs, not by the skill"),
    ("standup", "{kind}", "f'", "elapsed={e}", "python f-string field filled by python when it runs, not by the skill"),
    ("learn", "<desc>", "--audience", "--audience", "a flag the user types to /learn itself; no shell command runs it"),
]

# ALL-CAPS blanks in a command that are NOT free text (G-F5): (skill, word, the program it is
# given to, the words straight before it, phrase the skill text must hold to say it is a closed list, reason). The phrase is checked in the
# skill file, so a row whose skill stopped saying "one of ..." goes stale and fails.
CAPS_ALLOW = [
    ("pipe", "VERDICT", "pipe_write.py", "[--fit-verdict", "`VERDICT` is one of `fit`, `not-fit`, `neutral`, `unknown`", "closed list of four words"),
    ("pipe", "STAGE", "pipe_write.py", "--stage", "`STAGE` is `Withdrawn`, `Rejected` or `Accepted`", "closed list of three words"),
    ("todo", "PRIORITY", "todo_write.py", "add form", "`PRIORITY` is `High`, `Med` or `Low`", "closed list of three words"),
    ("personal-todo", "PRIORITY", "personal_todo_write.py", "add form", "`PRIORITY` is `High`, `Med` or `Low`", "closed list of three words"),
    ("standup", "DECISION", "role_decision_write.py", "--decision", "`DECISION` is `apply`, `skip` or `outreach`", "closed list of three words"),
    ("wispr", "LOG", "living_log_append.py", "tools/living_log_append.py", "`LOG` is one of `garden`, `practice`, `coffee`, `farmers-market`", "closed list of four words"),
    ("new-guard", "KIND", "new_guard.py", "--kind", "`KIND` is `content` or `command`", "closed list of two words"),
    ("new-guard", "TOOLS", "new_guard.py", "--tools", "`TOOLS` is `Write,Edit,MultiEdit` for a content hook or `Bash` for a command hook", "closed list of two values"),
    ("prep-interview", "ARTIFACT", "outreach_status.py", "--artifact", "`ARTIFACT` is one of `cv`, `cover-letter`, `deck`, `portfolio`, `writeup`, `link`", "closed list of six words"),
    ("audit-pii", "HEAD", "git", "rev-parse", "git rev-parse HEAD", "git's own name for the current commit, not a value"),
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


def full_command(text, slot):
    """The whole command a slot came from. A Slot keeps 200 characters; a blank can sit later."""
    if len(slot.command) < 200:
        return slot.command
    whole = {c for _, _, c in code_units(text) if c.startswith(slot.command)}
    return whole.pop() if len(whole) == 1 else slot.command


_SEPARATOR = re.compile(r"&&|\|\||\$\(|[;|&()`]")


def blank_places(command, blank):
    """(program, text before the blank) for each place the blank stands in the command. The
    program is the script or tool of the chain segment that holds the blank; the text before it
    runs from the program's first argument to the blank, file forms written as `form`."""
    plain = outside_text.FILE_FORM.sub("form", command)
    pattern = re.escape(blank) if not blank.isalpha() else rf"(?<![\w-]){re.escape(blank)}(?![\w-])"
    places = []
    for m in re.finditer(pattern, plain):
        words = _SEPARATOR.split(plain[:m.start()])[-1]
        parts = words.split(None)
        while parts and (re.fullmatch(r"[A-Za-z_]\w*=\S*", parts[0]) or parts[0] in ("python3", "python")):
            parts.pop(0)
        program = parts[0].rsplit("/", 1)[-1] if parts else ""
        places.append((program, words.rstrip("\"' ")))
    return places


def _comes_after(before, words):
    """True when `before` ends with exactly `words`: whole words, or the tail of a word when
    `words` ends in = or - (a value glued to its flag or file name)."""
    return before.endswith(words) if words[-1] in "=-" else f" {before}".endswith(f" {words}")


def row_fits(row, slot, text):
    """An allow row covers a slot only when every place the blank stands in is an argument of the
    row's own program and comes straight after the row's own words (a flag or a subcommand).
    Finding 3286.F2: matching a piece of text anywhere let a row cover an unrelated command."""
    if row[1] != slot.placeholder:
        return False
    places = blank_places(full_command(text, slot), slot.placeholder)
    return bool(places) and all(program == row[2] and _comes_after(before, row[3])
                                for program, before in places)


def _allowed(skill, slot, text):
    if any(r[0] == skill and row_fits(r, slot, text) for r in ALLOW):
        return True
    said = _skill_text(skill)
    return any(r[0] == skill and r[4] in said and row_fits(r, slot, text) for r in CAPS_ALLOW)


def _skill_text(skill):
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted((SKILLS / skill).glob("*.md")))


def violations(skill, text):
    return [(s.line, s.placeholder, s.command[:90]) for s in command_slots(text)
            if not _allowed(skill, s, text)]


def _skill_files():
    return sorted(SKILLS.glob("*/*.md"))


@pytest.mark.parametrize("path", _skill_files(), ids=lambda p: f"{p.parent.name}/{p.name}")
def test_no_command_holds_outside_text_directly(path):
    text = path.read_text(encoding="utf-8")
    assert violations(path.parent.name, text) == []


def test_every_allow_row_still_matches_a_command():
    texts = {}
    stale = []
    for row in ALLOW:
        skill, blank, program, before, reason = row
        assert reason.strip() and before.strip(), f"allow row {row[:4]} has no reason or no words"
        if skill not in texts:
            texts[skill] = "\n".join(p.read_text(encoding="utf-8")
                                     for p in sorted((SKILLS / skill).glob("*.md")))
        if not any(row_fits(row, s, texts[skill]) for s in command_slots(texts[skill])):
            stale.append(row[:4])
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
    for row in CAPS_ALLOW:
        skill, word, program, before, phrase, reason = row
        assert reason.strip() and phrase.strip(), f"caps row {(skill, word)} has no reason or phrase"
        text = _skill_text(skill)
        hit = any(row_fits(row, s, text) for s in caps_slots(text))
        if not (hit and phrase in text):
            stale.append(row[:4])
    assert stale == []


def test_a_caps_word_is_refused_when_its_row_names_another_command():
    text = "```bash\npython3 tools/other.py add \"VERDICT\"\n```\n"
    assert violations("pipe", text) != []


def test_a_caps_row_needs_the_phrase_in_the_skill():
    # pipe's VERDICT row holds only while pipe/SKILL.md says the closed list; the phrase is checked
    # in the skill text, so a skill without it gets no exemption.
    row = next(r for r in CAPS_ALLOW if r[:2] == ("pipe", "VERDICT"))
    assert row[4] in _skill_text("pipe")
    assert row[4] not in _skill_text("todo")


# ---- An allow row covers one argument of one program, nothing else (review 2c round 2, F2) ----

@pytest.mark.parametrize("skill, command", [
    ("networking", 'python3 tools/other.py mark-sent "<id>"'),
    ("networking", 'python3 tools/other.py mark-sent --capture "<id>"'),
    ("networking", "python3 tools/draft_capture.py outreach-row <id>"),
    ("networking", "draft_capture.py confirm <id> && open <id>"),
    ("networking", "draft_capture.py confirm <id> --note <id>"),
    ("networking", "draft_capture.py confirm x; python3 tools/other.py confirm <id>"),
    ("prep-interview", "python3 tools/other.py --as-of <doc date YYYY-MM-DD>"),
    ("checkout", 'open "data/workbooks/_morning-starter-<D>.md"'),
    ("checkout", 'git log --grep="<yesterday>"'),
    ("standup", "python3 tools/source_check.py add <id>"),
    ("pipe", 'python3 tools/pipe_write.py --repo-root . add "VERDICT"'),
    ("todo", 'python3 tools/todo_write.py add "PRIORITY"'),
])
def test_an_allow_row_does_not_cover_another_command_or_argument(skill, command):
    assert violations(skill, f"```bash\n{command}\n```\n") != []


@pytest.mark.parametrize("skill, command", [
    ("networking", "draft_capture.py confirm <id> unchanged|edited"),
    ("networking", 'cd x && python3 tools/networking_write.py mark-sent --capture "<id>"'),
    ("checkout", 'git log --since="<yesterday> 12:00"'),
])
def test_an_allow_row_covers_its_own_argument(skill, command):
    assert violations(skill, f"```bash\n{command}\n```\n") == []


def test_a_blank_past_the_first_200_characters_is_still_matched_to_its_row():
    pad = "--pad " + "x" * 220
    text = f"```bash\npython3 tools/networking_write.py {pad} --direction <in|none>\n```\n"
    assert violations("networking", text) == []
    assert violations("networking", text.replace("--direction", "--summary")) != []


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


# ---- Round 2c-4: default deny. Every argument of every shell command must be accounted for. ----
# The checks above look for blanks they recognise (`<x>`, `$X`, ALL CAPS). They cannot see an
# example value such as "Candidate One". This check names what IS allowed and flags the rest, so a
# new shape of value cannot get past it by looking like nothing in particular.
#
# An argument of a command is allowed when it is:
#   1. the file form alone, or joined to fixed path text around it;
#   2. a flag name, the program or script path, the subcommand word (one plain lower-case word: the
#      first word that is not a flag and not straight after a flag), or the path of a file that
#      exists in the repository. A flag or subcommand counts only when the program has it: a script
#      names it in its own source, any other program has it in WORDS;
#   3. covered by an ALLOW or CAPS_ALLOW row (the same rule as row_fits, applied to this argument);
#   4. listed in FIXED: the same text on every run, for one program and the words straight before it.
# Nothing else is. There is no "looks like a blank" test in this check.

import hashlib  # noqa: E402

import shell_tokens  # noqa: E402

_MARK = "@@FILEFORM@@"
_PATHISH = re.compile(r"[A-Za-z0-9_./:=@%+,~-]*")
_FLAG = re.compile(r"-{1,2}[A-Za-z][\w-]*|-[0-9]+|-")
_SUBCMD = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*")
_REPO_PATH = re.compile(r"(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+/?")
_SCRIPT = re.compile(r"(?:[\w.-]+/)*[\w.-]+\.(?:py|sh)")
_PYTHONS = frozenset({"python", "python3"})
_STRICT_CHAIN = re.compile(r"&&|\|\||\$\(|[;|`]")


def _is_program_word(word):
    base = word.rsplit("/", 1)[-1]
    return base in SHELL_WORDS or base.endswith((".py", ".sh")) or (
        word.startswith("tools/") and word.endswith((".py", ".sh")))


def looks_like_command_strict(command):
    """looks_like_command, but a command word must be a program: prose that only names a folder
    (`tools/`, `output/<slug>`) is not a command. A fragment that starts with a flag and holds a
    quoted value stays one."""
    if not outside_text.FILE_FORM.sub("", command).strip(" \t`"):
        return False
    quoted = '"' in command or "'" in command
    return any(_is_program_word(_first_word(seg.lstrip("( "))) or (quoted and _first_word(seg).startswith("--"))
               for seg in _STRICT_CHAIN.split(command))


class Unit:
    """One command as the shell reads it: line, the program word, the argument words (raw text,
    blanks restored), or why it could not be split."""
    def __init__(self, line, prog="", args=(), unreadable=None, text="", redirs=()):
        self.line, self.prog, self.args, self.unreadable, self.text = line, prog, list(args), unreadable, text
        self.redirs = list(redirs)


def _units_of(src, line0):
    """Read src as the shell would. Blanks (<x>, $X, [CAPS]) are swapped for one word each before
    reading, because `<x>` is a redirection to the shell; the argument keeps the blank's own text."""
    swaps = {}

    def swap(m):
        key = f"@@B{len(swaps)}@@"
        swaps[key] = m.group(0)
        return key
    marked = outside_text.BLANK.sub(swap, outside_text.FILE_FORM.sub(f'"{_MARK}"', src))

    def back(raw):
        for k, v in swaps.items():
            raw = raw.replace(k, v)
        return raw
    r = shell_tokens.read(marked)
    if isinstance(r, shell_tokens.Unreadable):
        return [Unit(line0, unreadable=r.construct, text=src.strip()[:160])]
    out = []
    for c in r.commands:
        words = [back(w.raw) for w in c.words]
        redirs = [back(x.target.raw) for x in c.redirects if x.target is not None and x.op not in ("<<", "<<-")]
        line = line0 + marked.count("\n", 0, c.span[0])
        pi = c.program_index
        if pi is None:
            out.append(Unit(line, "", words, text=src.strip()[:160], redirs=redirs))
        else:
            out.append(Unit(line, words[pi], words[:pi] + words[pi + 1:], text=src.strip()[:160], redirs=redirs))
    return out


def shell_units(text):
    """Every command in the file. A fence labelled bash/sh/zsh/shell/console is read whole (lines
    after a trailing backslash, quoted strings that run over lines and heredoc bodies belong to their
    command). In other fences and in spans a line is read when it looks like a command (strict),
    with the lines a trailing backslash or an open quote continues."""
    out, body = [], heredoc_body_lines(text)
    parser = outside_text._parser()
    for tok in parser.parse(text):
        if tok.type == "fence":
            label, prose = _prose_label(tok)
            first = tok.map[0] + 2
            if label in SHELL_LABELS:
                out += _units_of(tok.content, first)
                continue
            lines = tok.content.split("\n")
            k = 0
            while k < len(lines):
                raw = lines[k]
                cmd = _strip_lead(raw).strip()
                if (first + k) in body or cmd.startswith("#") or not cmd or "`" in raw \
                        or not looks_like_command_strict(cmd):
                    k += 1
                    continue
                j, chunk = k, _strip_lead(raw)
                while j + 1 < len(lines):
                    probe = shell_tokens.read(outside_text.FILE_FORM.sub(f'"{_MARK}"', chunk))
                    if not (chunk.rstrip().endswith("\\")
                            or (isinstance(probe, shell_tokens.Unreadable) and "quote" in probe.construct)):
                        break
                    j += 1
                    chunk += "\n" + lines[j]
                out += _units_of(chunk, first + k)
                k = j + 1
            for inner in parser.parse(tok.content):
                for c in inner.children or []:
                    if c.type == "code_inline" and looks_like_command_strict(_typed(c.content)):
                        out += _units_of(_typed(c.content), first + (inner.map[0] if inner.map else 0))
        elif tok.type == "code_block":
            for k, line in enumerate(tok.content.split("\n")):
                if looks_like_command_strict(line):
                    out += _units_of(_strip_lead(line), tok.map[0] + 1 + k)
        else:
            for c in tok.children or []:
                if c.type == "code_inline" and looks_like_command_strict(_typed(c.content)):
                    out += _units_of(_typed(c.content), tok.map[0] + 1 if tok.map else 1)
    return out


# Arguments that are the same on every run: (skill or "*", the argument as written (a python -c
# program: "sha256:" and the hex digest of its text), the program (the script's name for python),
# the words straight before it ("" for the first argument), reason). A row covers that argument
# of that program in that place only; "*" covers every skill. Each row must still match an
# argument, or the stale-row test fails. Text that Claude or the user chooses at run time never
# belongs here: the skill passes it by file.
FIXED = [
    # shared pairs
    ("analyze", "view", "gh", "repo", "the second word of the gh command"),
    ("*", ".", "*", "--repo-root", "the repository root, the same on every run"),
    ("*", "/dev/null", "*", ">", "output thrown away"),
    ("*", "form", "skill_cmd.py", "ashby-posting form form", "the action's own word for the application-form query"),
    # the program's own fixed choice words
    ("act", "inbound email", "act_apply.py", "--context", "a fixed label for where the note came from"),
    ("scan-contacts", "possible outreach options, scan-contacts", "act_apply.py", "--context", "a fixed label for where the note came from"),
    ("audit-pii", "{print $2}", "awk", "", "awk program that prints the second column of git status"),
    ("audit-pii", "$msgs", "scan_commit_messages.py", "--messages-out", "the shell variable the previous line set from mktemp"),
    ("audit-pii", 'msgs="$(mktemp -t audit-pii-messages)"', "", "", "a temp file made by mktemp for the scanner's output"),
    ("audit-pii", "--diff-filter=AM", "git", "diff --name-only", "git's own filter letters"),
    ("audit-pii", "origin/main...HEAD", "git", "diff --name-only --diff-filter=AM", "the two refs this skill compares"),
    ("audit-pii", "origin/main", "git", "ls-tree -r", "the remote's main branch, named the same on every run"),
    ("checkout", "$(PYTHONIOENCODING=utf-8 python3 tools/todo_read.py --logical-date)", "todo_daily_metrics.py", "--target-date", "the logical date printed by todo_read.py"),
    ("checkout", '[{"type":"accomplishment"}]', "remember_apply.py", "--destinations", "one fixed destination list"),
    ("checkout", "--date=format:'%H:%M'", "git", 'log --since="<yesterday> 12:00" --pretty="%h %ad %s"', "git's own date format"),
    ("checkout", '--pretty="%h %ad %s"', "git", 'log --since="<yesterday> 12:00"', "git's own output format"),
    ("checkout", "24", "granola_cli.py", "list --hours", "the look-back window, the same on every run"),
    ("checkout", "json", "granola_cli.py", "list --hours 24 --format", "output format"),
    ("cold-outreach", "Yes", "lessons_write.py", "set-promoted form", "the promoted flag the skill sets after approval"),
    ("debrief", "12", "filler_baseline.py", "--top", "how many rows the report shows"),
    ("debrief", "coaching/", "cp", "-Rn examples/coaching/.", "the folder the examples are copied into"),
    ("extract-identity", "data/professional-identity.md", "cp", "-nv", "the identity file that is copied before the write"),
    ("extract-identity", "data/professional-identity-before-$(date +%Y%m%d-%H%M%S).md", "cp", "-nv data/professional-identity.md", "the copy; only the clock fills the blank"),
    ("discover-companies", "25", "company_queue.py", "read --top", "how many queue rows to show"),
    ("standup", "25", "company_queue.py", "read --top", "how many queue rows to show"),
    ("discover-companies", "company", "agent_discover.py", "--entity", "the entity kind of this run"),
    ("discover-companies", "data/job-pipeline.md", "agent_discover.py", "--exclude-names-from data/scan-targets.yaml", "the second file of names to exclude"),
    ("discover-companies", "data/scan-targets.yaml", "agent_discover.py", "--exclude-names-from", "the first file of names to exclude"),
    ("discover-companies", "lane-a", "agent_discover.py", "--preset", "the default preset"),
    ("discover-companies", "lane-a", "company_queue.py", "--preset", "the default preset"),
    ("discover-companies", "markdown", "pipeline_reconcile.py", "--format", "output format"),
    ("research-company", "markdown", "pipeline_reconcile.py", "--format", "output format"),
    ("draft-email", "25", "gmail_fetch.py", "--max", "how many messages to fetch"),
    ("follow-up", "25", "gmail_fetch.py", "--max", "how many messages to fetch"),
    ("*", "peer", "networking_write.py", "--relationship", "a closed list of relationships"),
    ("*", "unchanged", "draft_capture.py", "confirm form", "closed choice: unchanged or edited"),
    ("*", "unchanged", "draft_capture.py", "confirm <id>", "closed choice: unchanged or edited"),
    ("follow-up", "email", "networking_write.py", "--type", "closed list of interaction types"),
    ("follow-up", "linkedin", "networking_write.py", "--type", "closed list of interaction types"),
    ("follow-up", "text", "networking_write.py", "--type", "closed list of interaction types"),
    ("follow-up", "in", "networking_write.py", "--direction", "closed choice of direction"),
    ("generate-cv", "/tmp/cv-experience-stubs.yaml", "projects_to_yaml.py", "--out", "a fixed scratch file the next step reads"),
    ("learn", "—", "grep", "-c", "the em dash character the check counts"),
    ("networking", "Med", "todo_write.py", "add form", "the priority this skill always gives a follow-up"),
    ("cold-outreach", "Med", "todo_write.py", "add form", "the priority this skill always gives a follow-up"),
    ("draft-email", "Med", "todo_write.py", "add form", "the priority this skill always gives a follow-up"),
    ("follow-up", "Med", "todo_write.py", "add form", "the priority this skill always gives a follow-up"),
    ("prep-interview", "High", "todo_write.py", "add form", "the priority this skill always gives an interview to-do"),
    ("networking", "touchpoints", "person_write.py", "--section", "one of the three section names"),
    ("new-guard", "30", "new_guard.py", "--days", "the look-back window, the same on every run"),
    ("research-company", "research_subagent_model", "user_settings.py", "get", "a settings key named in the skill"),
    ("research-industry", "research_subagent_model", "user_settings.py", "get", "a settings key named in the skill"),
    ("scan-jobs", "Researching", "pipe_write.py", "--stage", "the stage every scanned job starts in"),
    ("scan-jobs", "output/scan-jobs/ads.json", "scan_jobs.py", ">", "the fixed file the ads were written to"),
    ("scan-jobs", "output/scan-jobs/new.json", "scan_jobs.py", ">", "the fixed file the assessed ads were written to"),
    ("setup-goals", "data/goals.md", "cp", "-nv", "the goals file that is copied before the write"),
    ("setup-goals", "data/goals-before-$(date +%Y%m%d-%H%M%S).md", "cp", "-nv data/goals.md", "the copy; only the clock fills the blank"),
    ("setup-goals", "Remote", "company_scorer.py", "--check", "the one location word every check includes"),
    ("setup-goals", "drop", "company_scorer.py", "--remote", "the remote-roles policy the skill writes"),
    ("start", "drop", "company_scorer.py", "--remote", "the remote-roles policy the skill writes"),
    ("start", "data/location.yaml", "cp", "-n examples/data/location.yaml", "the file the example is copied to"),
    ("setup-goals", "sha256:709d922aea063856030ee50498eaf0c13bb3e68e66fd356f62a90071c7dc2f7d", "python3", "-c", "python program that reads data/goals.md, the same on every run"),
    ("setup-voice", "data/voice-corpus", "*", "--corpus", "the corpus folder"),
    ("setup-voice", "data/voice-features-report.md", "voice_features.py", "--output-md", "the report file"),
    ("setup-voice", "data/voice-features.json", "voice_features.py", "--output-json", "the features file"),
    ("setup-voice", "dictated", "setup_voice.py", "--source", "the source label of the dictated answers"),
    ("setup-voice", "files/my-answers.txt", "setup_voice.py", "--input", "the file the user saves the answers to"),
    ("setup-voice", "files/my-emails.txt", "setup_voice.py", "--input", "the file the user saves the emails to"),
    ("standup", "$sweep_plist", "[", "-n", "the shell variable set on the line above"),
    ("standup", "", "[", "-n $sweep_plist", "the closing bracket of the test"),
    ("standup", 'sweep_plist=$(ls tools/launchd/*.mutation-sweep.plist 2>/dev/null | head -1)', "", "", "a fixed glob over the repository's launchd files"),
    ("standup", 'gui/$(id -u)/"$(basename "$sweep_plist" .plist)"', "launchctl", "print", "launchd's name for the job found above"),
    ("standup", "1", "launchctl", ">", "stderr sent to stdout"),
    ("standup", "sweep_armed=$?", "echo", "", "reports the exit code of the line above"),
    ("standup", "Interesting thoughts", "fetch_source_email.py", "--label", "the Gmail label this step reads"),
    ("standup", "40", "fetch_source_email.py", "--max", "how many messages to fetch"),
    ("standup", "READ FIRST: data/workbooks/_morning-starter-$(date +%Y-%m-%d).md", "todo_write.py", "done", "the title of today's starter to-do, built from the date"),
    ("standup", "^README", "grep", "-v", "the one file name to leave out"),
    ("standup", "overnight $(date +%Y-%m-%d)", "mutation_trend.py", "record --note", "a label built from the date"),
    ("standup", "40", "fetch_source_email.py", "--max", "how many messages to fetch"),
    ("standup", "coaching/coached-answers/*.md", "ls", "-lt", "the folder the step lists"),
    ("standup", "data/conviction.md", "ls", "-lt data/professional-identity.md", "the file the step lists"),
    ("standup", "data/professional-identity.md", "ls", "-lt", "the file the step lists"),
    ("standup", "data/projects/*.md", "ls", "-t", "the folder the step lists"),
    ("standup", "data/reflections/*.md", "ls", "-lt", "the folder the step lists"),
    ("standup", "data/reflections/[0-9]*.md", "ls", "", "the folder the step lists"),
    ("standup", "inbox/", "ls", "", "the inbox folder"),
    ("standup", "Closed", "outreach_status.py", "--status", "the one status the step sets"),
    ("standup", "sha256:e923fc585d140a5911c4c91535c16e44c3e82405dceff05417359dc6e4a049c3", "python3", "-c", "python program, the same on every run"),
    ("standup", "sha256:30275b7762065bdf97a8c64dce1dbf026d54580284c951a42449db21536f367c", "python3", "-c", "python program, the same on every run"),
    ("standup", "sha256:3e9f30200c673871885aa60c9d1d5ed3d660182a4632b677b6e7554add33ac39", "python3", "-c", "python program, the same on every run"),
    ("standup", "sha256:7e1c3a32ae17975658513d9d2280d49a789b45b00822eecd147ed5120346b7b9", "python3", "-c", "python program, the same on every run"),
    ("todo", "-", "todo_write.py", "add form PRIORITY form", "the dash that means no notes"),
    ("verify", "parked", "finding_write.py", "--disposition", "the disposition this step sets"),
    ("wispr", "data/inbox.md", "inbox_lock.py", "--inbox", "the inbox file"),
]


# Arguments that hold an ALLOW blank with other fixed text around it, whole. Any other text beside
# the blank is unaccounted for.
AROUND = frozenset({
    ("checkout", "READ FIRST: data/workbooks/_morning-starter-<D>.md"),
    ("checkout", '--since="<yesterday> 12:00"'),
})


def _typed(span):
    """The command in a span, with the tool-call form `Bash(...)` taken off: it runs what it holds."""
    m = re.fullmatch(r"\s*Bash\((.*)\)\s*", span, re.S)
    return _strip_lead(m.group(1) if m else span)


def _bare(raw):
    return raw.strip("[]")


def _dequote(raw):
    w = _bare(raw)
    if len(w) >= 2 and w[0] == w[-1] and w[0] in "\"'":
        return w[1:-1]
    return w


def _repo_file(word):
    return bool(_REPO_PATH.fullmatch(word)) and not re.search(r"[<>{}$*@]", word) and \
        (REPO / word.rstrip("/")).exists()


def _before_ok(shown, words):
    return shown.strip() == "" if not words else _comes_after(shown, words)


def _shown(raw):
    d = _dequote(raw)
    return "form" if d == _MARK else d


# Subcommands of programs that are not scripts of this repository.
WORDS = {"gh": {"api", "repo"}, "launchctl": {"print"}, "ls": {"xargs"}, "ps": {"aux"}, "rendercv": {"render"},
         "git": {"add", "clone", "diff", "filter-repo", "grep", "log", "ls-remote", "ls-tree", "push", "rev-list",
                 "rev-parse", "status"}}
_SOURCES = {"x.py": "'add' 'log' 'list' '--name' '--format' '--days' '--role' '--note' '--dry-run' '--out'"}  # x.py: tests


def _knows(prog, word, flag):
    """True when the program has this flag or subcommand. Without this, a lower-case company name
    in first place passes as a subcommand (review 2c round 3: codex F2, grok F3)."""
    if not prog.endswith(".py"):
        return flag or word in WORDS.get(prog, ())
    if prog not in _SOURCES:
        _SOURCES[prog] = "\n".join(p.read_text(encoding="utf-8", errors="replace")
                                   for top in ("tools", ".claude/skills") for p in sorted((REPO / top).rglob(prog)))
    return f"'{word}'" in _SOURCES[prog] or f'"{word}"' in _SOURCES[prog]


_USED = set()


def _fixed_hit(rows, skill_name, keys, prog, before):
    hit = False
    for r in rows:
        if r[0] in (skill_name, "*") and r[1] in keys and r[2] in (prog, "*") and _before_ok(before, r[3]) \
                and (r[2] != "*" or r[3]):
            _USED.add(id(r))
            hit = True
    return hit


def argument_checks(skill_name, text, fixed=None, allow=None, caps=None):
    """[(line, argument, program, words before it, how it was accounted for or "")] for every
    argument of every command; how == "" means nothing accounts for it."""
    fixed = FIXED if fixed is None else fixed
    allow = ALLOW if allow is None else allow
    caps = CAPS_ALLOW if caps is None else caps
    said = {}
    res = []
    for u in shell_units(text):
        if u.unreadable:
            res.append((u.line, f"<command cannot be split: {u.unreadable}> {u.text}", "", "", ""))
            continue
        python = u.prog.rsplit("/", 1)[-1] in _PYTHONS
        prog = prog_of(u, python)
        shown, positional, prev_flag, prev_c, script_seen = [], 0, False, False, False
        for i, a in enumerate(u.args):
            w = _bare(a)
            d = _dequote(a)
            keys = [w, d]
            if prev_c:
                keys.append("sha256:" + hashlib.sha256(d.encode()).hexdigest())
            before = " ".join(shown)
            how = ""
            if _MARK in w:
                how = "file form" if _PATHISH.fullmatch(w.replace(f'"{_MARK}"', "")) else ""
            elif w == "PYTHONIOENCODING=utf-8":
                how = "env"
            elif _FLAG.fullmatch(w) and _knows(prog, w, True):
                how = "flag"
            elif python and not script_seen and _SCRIPT.fullmatch(d) and not prev_flag:
                how, script_seen = "script", True
            elif _SUBCMD.fullmatch(w) and a == w and not prev_flag and positional < 1 \
                    and _knows(prog, w, False):
                how = "subcommand"
            elif _repo_file(d):
                how = "repo file"
            # A path that exists only in a checkout that holds data/ is accepted above as a repo
            # file. Its FIXED row is still marked used, so the stale-row test gives the same answer
            # in a checkout without data/ and in one with it.
            if (not how or how == "repo file") and _fixed_hit(fixed, skill_name, keys, prog, before):
                how = how or "FIXED"
            if not how:
                for r in allow:
                    if r[0] == skill_name and r[2] == prog and (r[1] == d or (r[1] in d and (skill_name, d) in AROUND)):
                        head = w.split(r[1], 1)[0]
                        pres = [(before + " " + head).rstrip("\"' ") or " ",
                                (u.prog + " " + " ".join(_shown(x) for x in u.args[:i]) + " " + head).rstrip("\"' ")]
                        if any(_comes_after(pr, r[3]) for pr in pres):
                            how = "ALLOW"
                            break
            if not how:
                for r in caps:
                    if r[0] == skill_name and r[1] == d and r[2] == prog:
                        if skill_name not in said:
                            said[skill_name] = _skill_text(skill_name)
                        pres = [before or " ", (u.prog + " " + " ".join(_shown(x) for x in u.args[:i])).rstrip(),
                                " ".join(u.args[:i])]
                        if r[4] in said[skill_name] and any(_comes_after(pr, r[3]) for pr in pres):
                            how = "CAPS_ALLOW"
                            break
            res.append((u.line, w, prog, before, how))
            if how in ("script", "env"):
                continue
            shown.append(_shown(a))
            is_flag = how == "flag" or (bool(_FLAG.fullmatch(w)) and _MARK not in w)
            if not is_flag and not prev_flag:
                positional += 1
            prev_c = w == "-c"
            prev_flag = is_flag
        for t in u.redirs:
            how = "file form" if _MARK in t and _PATHISH.fullmatch(t.replace(f'"{_MARK}"', "")) else ""
            if not how and _fixed_hit(fixed, skill_name, [_dequote(t)], prog, ">"):
                how = "FIXED"
            res.append((u.line, _dequote(t), prog, ">", how))
    return res


def prog_of(u, python):
    """The name a row uses for the program: the script's own name when python runs a script."""
    if python:
        for a in u.args:
            if _SCRIPT.fullmatch(_dequote(a)):
                return _dequote(a).rsplit("/", 1)[-1]
    return u.prog.rsplit("/", 1)[-1]


def argument_violations(skill_name, text, **tables):
    return [(line, arg, prog, before) for line, arg, prog, before, how in argument_checks(skill_name, text, **tables)
            if not how]


# ---- the default-deny tests ----

@pytest.mark.parametrize("skill, text", [
    ("pipe", "```bash\npython3 tools/pipe_write.py acme\n```\n"),
    ("pipe", "```bash\npython3 tools/pipe_write.py --danger\n```\n"),
    ("pipe", "```bash\npython3 tools/no_such_tool.py add\n```\n"),
    ("analyze", "```bash\ngit acme\n```\n"),
    ("act", "delete it with `Bash(rm inbox/[filename])`."),
    ("act", "delete it with `Bash(rm inbox/notes.txt)`."),
    ("pipe", "```bash\npython3 tools/pipe_write.py remove acme\n```\n"),
    ("networking", "```bash\npython3 tools/draft_capture.py confirm \"<id> acme\"\n```\n"),
    ("networking", "```bash\npython3 tools/draft_capture.py confirm \"acme <id>\"\n```\n"),
    ("checkout", "```bash\npython3 tools/todo_write.py done \"acme _morning-starter-<D>.md\"\n```\n"),
])
def test_text_beside_an_allowed_word_or_inside_a_tool_call_is_not_accounted_for(skill, text):
    assert argument_violations(skill, text) != []


@pytest.mark.parametrize("path", _skill_files(), ids=lambda p: f"{p.parent.name}/{p.name}")
def test_every_argument_of_every_command_is_accounted_for(path):
    assert argument_violations(path.parent.name, path.read_text(encoding="utf-8")) == []


def test_every_fixed_row_still_matches_an_argument_and_has_a_reason():
    _USED.clear()
    for p in _skill_files():
        argument_checks(p.parent.name, p.read_text(encoding="utf-8"))
    stale = [r[:4] for r in FIXED if id(r) not in _USED]
    assert stale == []
    assert all(r[4].strip() and len(r) == 5 for r in FIXED)


def test_every_fixed_row_names_its_own_skill_or_is_shared_on_purpose():
    skills = {p.parent.name for p in _skill_files()}
    assert all(r[0] == "*" or r[0] in skills for r in FIXED)
    assert all(r[2] != "*" or r[3] for r in FIXED), "a row for any program needs the words before it"


def _deny(command, skill="x", fence="bash", **tables):
    return argument_violations(skill, f"```{fence}\n{command}\n```\n", **tables)


@pytest.mark.parametrize("command", [
    'python3 tools/x.py add "Candidate One" "Candidate Two"',
    'python3 tools/x.py add --name "Acme Widgets"',
    'python3 tools/x.py add --format acme',
    'python3 tools/x.py --days 30',
    'python3 tools/x.py add acme corp',
    'python3 tools/x.py log [some-company]',
    'python3 tools/x.py log [Some Company]',
    'python3 tools/x.py add "$(cat -- <file:name>)" \\\n  --role engineer',
    'python3 tools/x.py add "$(cat -- <file:name>)" --note "first line\nsecond line\nthird, Acme Widgets"',
    'python3 tools/x.py add "unbalanced',
    "python3 tools/x.py add 'unbalanced",
    'python3 tools/x.py add one two three four',
    'open -R output/acme/cv.pdf',
    'python3 -c "print(1)"',
    'git log --grep=acme',
    'cat notes.md > output/acme.md',
])
def test_the_default_deny_check_refuses_a_value_whatever_it_looks_like(command):
    assert _deny(command), command


@pytest.mark.parametrize("command", [
    'python3 tools/x.py add "$(cat -- <file:name>)" --role "$(cat -- <file:role>)"',
    'python3 tools/x.py add "$(cat -- <file:name>)" \\\n  --role "$(cat -- <file:role>)"',
    'python3 tools/x.py log data/notes/"$(cat -- <file:slug>)".md',
    'python3 tools/x.py list --dry-run',
    'python3 tools/x.py add',
])
def test_the_default_deny_check_passes_the_file_form_flags_and_subcommands(command):
    assert _deny(command) == [], command


def test_a_value_on_a_continuation_line_and_inside_a_multi_line_string_is_read():
    continued = _deny('python3 tools/x.py add "$(cat -- <file:name>)" \\\n  --role "Staff Engineer"')
    assert [v[1] for v in continued] == ['"Staff Engineer"']
    inside = _deny('python3 tools/x.py add --note "first\nsecond Acme Widgets\nthird"')
    assert [v[1] for v in inside] == ['"first\nsecond Acme Widgets\nthird"']


def test_an_unbalanced_quote_is_a_violation_not_a_pass():
    bad = _deny('python3 tools/x.py add "Acme')
    assert bad and "cannot be split" in bad[0][1]


ROW = ("x", "markdown", "x.py", "--format", "output format")


def test_a_fixed_row_covers_only_its_own_skill_program_and_flag():
    cmd = "python3 tools/x.py --format markdown"
    assert _deny(cmd, fixed=[ROW]) == []
    assert _deny(cmd, skill="y", fixed=[ROW]) != [], "another skill"
    assert _deny("python3 tools/z.py --format markdown", fixed=[ROW]) != [], "another program"
    assert _deny("python3 tools/x.py --out markdown", fixed=[ROW]) != [], "another flag"
    assert _deny("python3 tools/x.py --format markdown2", fixed=[ROW]) != [], "another text"
    assert _deny(cmd, skill="y", fixed=[("*",) + ROW[1:]]) == [], "a shared row covers any skill"


def test_a_fixed_row_for_any_program_needs_the_words_before_it():
    row = ("*", ".", "*", "", "root")
    assert _deny("python3 tools/x.py .", fixed=[row]) != []


def test_a_python_c_program_is_pinned_by_the_hash_of_its_text():
    prog = "print(1)"
    row = ("x", "sha256:" + hashlib.sha256(prog.encode()).hexdigest(), "python3", "-c", "one program")
    assert _deny(f'python3 -c "{prog}"', fixed=[row]) == []
    assert _deny('python3 -c "print(2)"', fixed=[row]) != []


def test_a_stale_fixed_row_is_found():
    _USED.clear()
    stale = ("x", "markdown", "x.py", "--format", "never used")
    argument_checks("x", "```bash\npython3 tools/x.py --format json\n```\n", fixed=[stale])
    assert id(stale) not in _USED
    argument_checks("x", "```bash\npython3 tools/x.py --format markdown\n```\n", fixed=[stale])
    assert id(stale) in _USED


def test_prose_that_names_a_folder_or_flag_is_not_read_as_a_command():
    text = "```text\ntools/ holds the scripts\noutput/<slug> is the folder\n```\n\nSee `tools/` and `output/<slug>`.\n"
    assert shell_units(text) == []
    assert shell_units("Run `python3 tools/x.py add form` now.\n") != []


def test_a_fence_labelled_bash_is_always_commands():
    assert _deny("xyzzy Acme", fence="bash") != []
    assert _deny("xyzzy Acme", fence="text") == [], "an unlabelled word is prose in a text fence"
