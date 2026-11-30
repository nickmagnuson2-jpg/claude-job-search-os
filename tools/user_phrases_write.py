#!/usr/bin/env python3
"""user_phrases_write.py: the one writer of a user's own phrase list, data/user-phrases.txt.

WHAT THE LIST IS. A phrase you have corrected twice becomes a row here, and from then
on two hooks block it: check_banned_phrase.py (every prose file the assistant writes)
and check_draft_voice.py (every email draft). The list is gitignored with the rest of
data/, so it is yours and travels with your clone, not with the public repo. The
shipped table, tools/mannered-phrases.txt, stays the same for everyone.

WHY ONE WRITER. Both hooks fail closed on a malformed list: one bad row blocks every
write. So every row is built here and checked with the hooks' own loader
(check_banned_phrase.load_user_table) before the file is replaced, and the
banned-phrase hook refuses a hand Write or Edit of the file.

Subcommands:
  add --phrase TEXT --replacement TEXT [--scope authored|all] [--lesson REF]
      Add a row for a literal phrase. The phrase is escaped, so it matches as written,
      case-insensitively, with any run of spaces matching any whitespace. Word
      boundaries are added only where the phrase starts or ends with a letter or digit,
      so punctuation rows (a dash, a semicolon) work. scope "authored" (default) stands
      down on verbatim trees such as transcripts and other people's email; "all" does
      not. --lesson names the lessons.md row the correction came from, kept as a comment.
      Refused: an empty phrase or replacement, a tab or newline in either, a phrase
      already listed, or a row the loader rejects.
  remove --phrase TEXT
      Remove the row for that literal phrase and its comment line.
  list
      Print the rows.
  check
      Load the file with the hooks' loader and report the first bad line, if any.

The file is <main checkout>/data/user-phrases.txt; USER_PHRASES_PATH overrides it (tests,
dry runs on a copy). Output: one JSON object on stdout. Exit 0 done, 1 refused (nothing
written; `reasons` says why), 2 usage error.
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import json
import os
import re
import stat
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_banned_phrase as cbp  # noqa: E402
import inbox_lock  # noqa: E402
from vault_paths import main_checkout  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent
LOCK_TIMEOUT = 10.0
SCOPES = ("authored", "all")
HEADER = (
    "# Your own phrase list: phrases you corrected twice. Both draft and prose hooks\n"
    "# block them. Written ONLY by tools/user_phrases_write.py (a hand edit is refused).\n"
    "# Format: pattern<TAB>scope<TAB>replacement. Each pattern is a complete regex.\n"
)


class Refused(Exception):
    def __init__(self, reasons: list[str]):
        super().__init__("; ".join(reasons))
        self.reasons = reasons


def list_path() -> Path:
    override = os.environ.get("USER_PHRASES_PATH")
    return Path(override) if override else main_checkout(REPO_ROOT) / "data" / "user-phrases.txt"


def literal_pattern(phrase: str) -> str:
    """A regex that matches the literal phrase, as the hooks compile it (no added \\b)."""
    words = phrase.split()
    body = r"\s+".join(re.escape(w) for w in words)
    start = r"\b" if re.match(r"\w", words[0]) else ""
    end = r"\b" if re.search(r"\w$", words[-1]) else ""
    return f"{start}{body}{end}"


def _validate(phrase: str, replacement: str, scope: str) -> list[str]:
    reasons = []
    if not phrase.strip():
        reasons.append("the phrase is empty")
    if not replacement.strip():
        reasons.append("the replacement is empty: say what to write instead")
    for name, value in (("phrase", phrase), ("replacement", replacement)):
        if "\t" in value or "\n" in value or "\r" in value:
            reasons.append(f"the {name} holds a tab or a newline")
    if scope not in SCOPES:
        reasons.append(f"scope must be one of {SCOPES}, got {scope!r}")
    return reasons


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""


def _write(path: Path, text: str) -> None:
    """Check the new text with the hooks' loader, then replace the file atomically."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".user-phrases-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        try:
            cbp.load_user_table(Path(tmp))
        except cbp.TableError as exc:
            raise Refused([f"the hooks would reject the result: {exc}"]) from None
        if path.exists():
            os.chmod(tmp, stat.S_IMODE(path.stat().st_mode))
        os.replace(tmp, path)
    except BaseException:
        # Every raise above happens before os.replace, so tmp still exists; suppress only
        # guards the impossible case instead of a condition no input can make false.
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise


def _row_lines(text: str) -> list[tuple[int, str]]:
    return [(i, line) for i, line in enumerate(text.splitlines())
            if line.strip() and not line.lstrip().startswith("#")]


def add(path: Path, phrase: str, replacement: str, scope: str = "authored",
        lesson: str | None = None, today: str | None = None) -> dict:
    reasons = _validate(phrase, replacement, scope)
    if lesson is not None and ("\n" in lesson or "\r" in lesson):
        reasons.append("the lesson reference holds a newline")
    if reasons:
        raise Refused(reasons)
    pattern = literal_pattern(phrase)
    with inbox_lock.file_lock(path, timeout=LOCK_TIMEOUT):
        text = _read(path)
        if any(line.split("\t")[0].casefold() == pattern.casefold()
               for _i, line in _row_lines(text)):
            raise Refused([f"already listed: {phrase!r}"])
        if not text:
            text = HEADER
        elif not text.endswith("\n"):
            text += "\n"
        date = today or dt.date.today().isoformat()
        note = f"# added {date}" + (f" from {lesson}" if lesson else "") + f": {phrase.strip()}\n"
        row = f"{pattern}\t{scope}\t{replacement.strip()}\n"
        _write(path, text + note + row)
    return {"status": "written", "path": str(path), "pattern": pattern, "scope": scope,
            "replacement": replacement.strip()}


def remove(path: Path, phrase: str) -> dict:
    if not phrase.strip():
        raise Refused(["the phrase is empty"])
    pattern = literal_pattern(phrase)
    with inbox_lock.file_lock(path, timeout=LOCK_TIMEOUT):
        lines = _read(path).splitlines()
        hits = [i for i, line in enumerate(lines)
                if line.strip() and not line.lstrip().startswith("#")
                and line.split("\t")[0].casefold() == pattern.casefold()]
        if not hits:
            raise Refused([f"not listed: {phrase!r}"])
        i = hits[0]
        drop = {i, i - 1} if i > 0 and lines[i - 1].startswith("# added ") else {i}
        _write(path, "".join(line + "\n" for n, line in enumerate(lines) if n not in drop))
    return {"status": "removed", "path": str(path), "pattern": pattern}


def list_rows(path: Path) -> dict:
    rows = [line.split("\t") for _i, line in _row_lines(_read(path))]
    return {"status": "ok", "path": str(path),
            "rows": [{"pattern": r[0], "scope": r[1] if len(r) > 1 else "",
                      "replacement": r[2] if len(r) > 2 else ""} for r in rows]}


def check(path: Path) -> dict:
    try:
        rows = cbp.load_user_table(path)
    except cbp.TableError as exc:
        raise Refused([str(exc)]) from None
    return {"status": "ok", "path": str(path), "rows": len(rows)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_add = sub.add_parser("add")
    p_add.add_argument("--phrase", required=True)
    p_add.add_argument("--replacement", required=True)
    p_add.add_argument("--scope", default="authored")
    p_add.add_argument("--lesson")
    p_rm = sub.add_parser("remove")
    p_rm.add_argument("--phrase", required=True)
    sub.add_parser("list")
    sub.add_parser("check")
    args = parser.parse_args(argv)

    path = list_path()
    try:
        if args.cmd == "add":
            out = add(path, args.phrase, args.replacement, args.scope, args.lesson)
        elif args.cmd == "remove":
            out = remove(path, args.phrase)
        elif args.cmd == "list":
            out = list_rows(path)
        else:
            out = check(path)
    except Refused as exc:
        print(json.dumps({"status": "refused", "path": str(path), "reasons": exc.reasons}))
        return 1
    except inbox_lock.LockTimeout as exc:
        print(json.dumps({"status": "refused", "path": str(path),
                          "reasons": [f"the list is locked by another writer: {exc}"]}))
        return 1
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
