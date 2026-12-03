#!/usr/bin/env python3
"""profile_ready.py: is the candidate's own context filled in? The profile guard, executable.

CLAUDE.md's profile guard: before any generative or research skill, data/profile.md and
data/goals.md must exist with real content, not TODOs; when either is missing or all TODOs,
stop and send the user to /import-cv (profile) or framework/templates/goals.md (goals).
Skills call this instead of restating that test, so there is one definition of "real".

A file is ready when it has at least one REAL line. A line is not real when it is:
  - blank, a heading, a blockquote, an unchecked box, or a table rule;
  - inside an HTML comment (a comment holding TODO marks its line as TODO);
  - a "Last reviewed:" date line;
  - carrying the word TODO (any case);
  - verbatim a line of the file's template (framework/templates/goals.md for goals,
    examples/data/profile.md for the profile), so an unedited copy is still a placeholder.
The template rule matters: the shipped goals template has dozens of lines without TODO.
A missing or unreadable template is status "template_missing", not ready: without it an
unedited copy would pass (fail closed, Codex 2210.F1).

Usage:  python3 tools/profile_ready.py [--repo-root DIR]
Exit 0 both ready, 2 either not ready. Output: one JSON object on stdout.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

# (data file, its template, what to tell the user when it is not ready)
FILES = (
    ("data/profile.md", "examples/data/profile.md", "run /import-cv to build data/profile.md"),
    ("data/goals.md", "framework/templates/goals.md",
     "copy framework/templates/goals.md to data/goals.md and fill it in"),
)

_SKIP = re.compile(
    r"^(\#|>|[-*+]\s+\[\s\]|\|?[\s:|-]*-{3,}[\s:|-]*\|?$|last reviewed\s*:)", re.IGNORECASE)
_TODO = re.compile(r"\btodo\b", re.IGNORECASE)


def _uncommented(text: str) -> list[str]:
    """The text's lines with every <!-- ... --> span removed (spans may cross lines).

    A comment holding TODO becomes the word TODO on its first line instead of vanishing:
    import-cv writes a missing field as `- **Mobile:** <!-- TODO: Add phone number -->`,
    and dropping the comment left a bare label that read as content (Fable 19f559ca F2)."""
    def _drop(m: re.Match) -> str:
        return " TODO " if _TODO.search(m.group(0)) else ""
    text = re.sub(r"<!--.*?-->", _drop, text, flags=re.DOTALL)
    text = re.sub(r"<!--.*\Z", _drop, text, flags=re.DOTALL)   # an unclosed comment runs to EOF
    return [ln.strip() for ln in text.splitlines()]


def real_lines(text: str, template: str = "") -> list[str]:
    known = {ln for ln in _uncommented(template) if ln}
    return [ln for ln in _uncommented(text)
            if ln and not _SKIP.match(ln) and not _TODO.search(ln) and ln not in known]


def _status(root: Path, rel: str, template_rel: str) -> dict:
    path = root / rel
    if not path.exists():
        return {"path": rel, "status": "missing", "real_lines": 0}
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return {"path": rel, "status": "unreadable", "real_lines": 0, "error": str(exc)}
    try:
        template = (root / template_rel).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        # Fail closed (Codex 2210.F1): without the template an unedited copy of it would
        # read as filled in, so the check cannot run and the file is not ready.
        return {"path": rel, "status": "template_missing", "real_lines": 0,
                "error": f"{template_rel}: {exc}"}
    n = len(real_lines(text, template))
    return {"path": rel, "status": "ready" if n else "placeholder", "real_lines": n}


def check(root: Path | str = REPO_ROOT) -> dict:
    root = Path(root)
    files, fixes = [], []
    for rel, template_rel, fix in FILES:
        st = _status(root, rel, template_rel)
        files.append(st)
        if st["status"] == "template_missing":
            fixes.append(f"{template_rel} is missing or unreadable, so {rel} cannot be checked "
                         f"against it: restore it with `git checkout -- {template_rel}`")
        elif st["status"] != "ready":
            fixes.append(f"{rel} is {st['status']}: {fix}")
    ready = not fixes
    message = ("profile and goals are filled in" if ready else
               "STOP: " + "; ".join(fixes) + ". Never fall back to generic candidate context.")
    return {"ready": ready, "files": files, "message": message}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Exit 0 when data/profile.md and data/goals.md "
                                             "hold real content, 2 when either does not.")
    ap.add_argument("--repo-root", default=str(REPO_ROOT))
    args = ap.parse_args(argv)
    result = check(args.repo_root)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ready"] else 2


if __name__ == "__main__":
    sys.exit(main())
