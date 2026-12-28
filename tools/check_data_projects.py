#!/usr/bin/env python3
"""
check_data_projects.py — PreToolUse hook on Write|Edit|MultiEdit to data/projects/*.md.

Refuses (exit 2) a NEW bullet that starts with built, led, shipped, launched or deployed
and does not carry its state:

    - Built the intake form <!-- STATE: live (2026-12-01, the user in chat) -->

States: live, delivered, prototype, in-progress. With prototype or in-progress the verb is
refused too: the line has to say what exists. These files feed CVs, cover letters and
prep, and both origin cases were a prototype written down as finished work
(memory/feedback_project_files_overclaim_vector.md).

The file after the edit is compared with the file on disk. A bullet whose text, without
comments and emphasis, already stood there is not judged, so old lines stay editable around
and a note can be added to them. All headings count, not only Key Achievements.

Exit 0: allowed, not a project file, or a payload that is not a readable write. Exit 2:
refused, or the payload was cut off at the read limit and may be for a project file.
"""
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from check_handoff_producer import apply_edits  # noqa: E402
from hook_runtime import read_payload  # noqa: E402

TARGET = re.compile(r"(?:^|/)data/projects/[^/]+\.md$")
FIXTURE = "/tests/fixtures/"

BULLET = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(?P<text>.*)$")
STRONG = re.compile(r"[*_]*(?:built|led|shipped|launched|deployed)(?![A-Za-z0-9-])", re.I)
COMMENT = re.compile(r"<!--.*?-->", re.S)
STATE = re.compile(r"<!--\s*STATE:\s*(?P<state>live|delivered|prototype|in-progress)\s*"
                   r"\(\s*\d{4}-\d{2}-\d{2}\s*,\s*[^\s)].*?\)\s*-->", re.I)
UNFINISHED = {"prototype", "in-progress"}


def is_project_file(path: str) -> bool:
    norm = path.replace("\\", "/")
    return bool(TARGET.search(norm)) and FIXTURE not in norm


def _claim(text: str) -> str:
    """A bullet's text without comments, emphasis marks and extra spaces."""
    return " ".join(re.sub(r"[*_]+", "", COMMENT.sub(" ", text)).split())


def strong_bullets(text: str) -> list[tuple[str, str | None]]:
    """(claim, state or None) for each bullet that starts with a strong verb. A bullet runs
    to the next bullet, heading or blank line. A bullet inside a comment is no claim."""
    # Only a STATE comment is kept: any other could hold a bullet of its own.
    text = COMMENT.sub(lambda m: m[0] if STATE.fullmatch(m[0]) else " ", text)
    blocks: list[str] = []
    is_open = False
    for line in text.splitlines():
        m = BULLET.match(line)
        if m:
            blocks.append(m["text"])
            is_open = True
        elif not line.strip() or line.startswith("#"):
            is_open = False
        elif is_open:
            blocks[-1] += " " + line.strip()
    out = []
    for block in blocks:
        if STRONG.match(block):
            state = STATE.search(block)
            out.append((_claim(block), state["state"].lower() if state else None))
    return out


def problems(before: str, after: str) -> list[str]:
    known = {claim for claim, _ in strong_bullets(before)}
    out = []
    for claim, state in strong_bullets(after):
        if claim in known:
            continue
        if state is None:
            out.append(f'no state noted: "{claim[:140]}"')
        elif state in UNFINISHED:
            out.append(f'the state is {state}, the verb says finished: "{claim[:140]}"')
    return out


def _before(file_path: str, cwd: str) -> str:
    try:
        return Path(cwd or ".", file_path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def main() -> int:
    p = read_payload()
    if p.truncated:
        # The path may stand in the part that was read. Without it, refuse.
        m = re.search(r'"file_path"\s*:\s*"([^"]+)"', p.raw)
        if m and not is_project_file(m[1]):
            return 0
        print("BLOCKED (check_data_projects): the call was cut off at the read limit, so its "
              "new lines cannot be checked. Write the file in smaller edits.", file=sys.stderr)
        return 2
    if not p.ok or not is_project_file(p.file_path):
        return 0
    before = _before(p.file_path, p.cwd)
    # Without old text an Edit creates the file and its new_string is the whole text.
    whole = "content" in p.tool_input or not before
    after = p.content if whole else apply_edits(before, p.tool_input)
    if not isinstance(after, str):
        return 0
    found = problems(before, after)
    if not found:
        return 0
    print(f"BLOCKED (check_data_projects): {p.file_path}: a new line starts with built, led, "
          "shipped, launched or deployed.\n"
          + "".join(f"  - {f}\n" for f in found)
          + "Project files feed CVs and prep. Say what is true today:\n"
          "  finished work: add <!-- STATE: live|delivered (YYYY-MM-DD, source) --> to the line\n"
          "  prototype or in progress: use a verb that says so (prototyped, drafted, is building)\n"
          "The source is where the user said it. If they have not, ask them; do not guess.",
          file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
