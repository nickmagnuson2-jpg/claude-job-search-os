#!/usr/bin/env python3
"""phrase_overlap.py: report every 4-word phrase a public file shares with an owner-fact file.

WHY
    A denylist matches tokens it already knows; a semantic reviewer judges. Neither sees an
    owner's sentence copied into a test fixture with the names taken out: in one swarm, four
    semantic PII passes kept five such phrase groups as "an echo of the shape", and a
    mechanical comparison of every 4-word phrase found all five. This is that comparison.

WHAT IT DOES
    Every 4-word window of each public file (or assembled review prompt) is compared with
    every 4-word window of the owner-fact files. Consecutive matching windows join into one
    group. A group whose every window is made only of FUNCTION_WORDS is dropped; that table is
    the only filter. The scan reports and decides nothing: the session opens each group in the
    private file and either rewrites the public text or keeps it with --keep and a reason.

    Output names a group by location and hash only, never by its words:
        PUBLIC_FILE:LINE  OWNER_FILE:LINE  words=N  hash=XXXXXXXX
    The hash is the first 8 hex of sha256 over the group's words joined by single spaces.

OWNER FILES
    By default data/projects/*.md, data/profile.md and data/goals.md under the MAIN checkout
    (a linked worktree has no data/), plus each --owner-file. They are read at run time only.
    A missing default file is an error, never a silent skip.

USAGE
    PYTHONIOENCODING=utf-8 python3 tools/phrase_overlap.py --changed
    ... --public a.py b.md [--owner-file output/x/NEEDS-OWNER.md] [--json]
    ... --prompt-file /tmp/prompt.txt        # an assembled review prompt
    ... --keep tests/x.py:12:1a2b3c4d          # suppress one reviewed group

    --changed is the /audit-pii Step 1 public-file set: files added or modified against
    origin/main...HEAD plus every path `git status --porcelain` lists, each kept only when git
    does not ignore it and it exists.

EXIT CODES
    0  no group (every group kept)
    1  at least one group
    2  usage error, an unreadable or missing owner or public file, no origin/main for
       --changed, or zero files scanned (an empty scan is never read as clean)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from vault_paths import main_checkout  # noqa: E402

WINDOW = 4
WORD_RE = re.compile(r"(?:[^\W_]|[$%])+")
DEFAULT_OWNER_GLOB = "data/projects/*.md"
DEFAULT_OWNER_FILES = ("data/profile.md", "data/goals.md")
BASE_REF = "origin/main"

# A window made only of these words is not evidence of copied text. One row per word.
FUNCTION_WORDS = frozenset("""
a
about
after
all
also
am
an
and
any
are
as
at
be
been
before
being
but
by
can
could
did
do
does
for
from
had
has
have
he
her
him
his
how
i
if
in
into
is
it
its
just
may
me
more
most
my
no
not
of
on
one
only
or
our
out
over
s
she
so
some
than
that
the
their
them
then
there
these
they
this
those
to
up
us
was
we
were
what
when
where
which
while
who
will
with
would
you
your
""".split())


class ScanError(Exception):
    """A condition that makes the scan's answer untrustworthy: exit 2."""


def words_with_lines(text: str) -> list[tuple[str, int]]:
    """Each lowercased word with the 1-based line it starts on."""
    out = []
    line = 1
    pos = 0
    for m in WORD_RE.finditer(text.lower()):
        line += text.count("\n", pos, m.start())
        pos = m.start()
        out.append((m.group(), line))
    return out


def _read(path: Path) -> str | None:
    """File text, or None for a file that is not UTF-8 text (binary)."""
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return None


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)


def repo_root(cwd: Path) -> Path:
    r = _git(cwd, "rev-parse", "--show-toplevel")
    return Path(r.stdout.strip()) if r.returncode == 0 else cwd


def changed_public_files(root: Path) -> list[str]:
    """The /audit-pii Step 1 set: committed (added or modified) against origin/main plus
    every path git status lists, kept when it exists, is a file and git does not ignore it."""
    if _git(root, "rev-parse", "--verify", "--quiet", BASE_REF).returncode != 0:
        raise ScanError(f"--changed needs {BASE_REF}; it does not resolve here")
    diff = _git(root, "diff", "--name-only", "--diff-filter=AM", f"{BASE_REF}...HEAD")
    if diff.returncode != 0:
        raise ScanError(f"git diff against {BASE_REF} failed: {diff.stderr.strip()}")
    paths = [p for p in diff.stdout.splitlines() if p]
    status = _git(root, "status", "--porcelain", "-z", "--untracked-files=all")
    if status.returncode != 0:
        raise ScanError(f"git status failed: {status.stderr.strip()}")
    entries = status.stdout.split("\0")
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if len(entry) < 4:
            continue
        code, path = entry[:2], entry[3:]
        paths.append(path)
        if "R" in code or "C" in code:
            i += 1          # -z puts a rename's source path in the next field
    seen: dict[str, None] = {}
    for p in paths:
        if p not in seen and (root / p).is_file():
            seen[p] = None
    candidates = list(seen)
    if not candidates:
        return []
    ign = subprocess.run(["git", "check-ignore", "--stdin", "-z"], cwd=root,
                         input="\0".join(candidates) + "\0", capture_output=True, text=True)
    if ign.returncode not in (0, 1):
        raise ScanError(f"git check-ignore failed: {ign.stderr.strip()}")
    ignored = set(ign.stdout.split("\0"))
    return [p for p in candidates if p not in ignored]


def owner_paths(main: Path, extra: list[str]) -> list[Path]:
    projects = sorted(main.glob(DEFAULT_OWNER_GLOB))
    if not projects:
        raise ScanError(f"no owner file matches {main / DEFAULT_OWNER_GLOB}")
    paths = projects + [main / rel for rel in DEFAULT_OWNER_FILES]
    paths += [Path(p) for p in extra]
    for p in paths:
        if not p.is_file():
            raise ScanError(f"owner file missing or unreadable: {p}")
    return paths


def owner_index(paths: list[Path]) -> tuple[dict[tuple[str, ...], tuple[str, int]], int]:
    """Each owner 4-word window -> the first (file, line) it appears at; and the window count."""
    index: dict[tuple[str, ...], tuple[str, int]] = {}
    count = 0
    for p in paths:
        try:
            text = _read(p)
        except OSError as e:
            raise ScanError(f"owner file unreadable: {p}: {e}") from e
        if text is None:
            raise ScanError(f"owner file is not UTF-8 text: {p}")
        ws = words_with_lines(text)
        for i in range(len(ws) - WINDOW + 1):
            count += 1
            key = tuple(w for w, _ in ws[i:i + WINDOW])
            index.setdefault(key, (str(p), ws[i][1]))
    return index, count


def scan_text(label: str, text: str, index) -> tuple[list[dict], int]:
    """Groups of consecutive matching windows in one public text; and its window count."""
    ws = words_with_lines(text)
    n = max(len(ws) - WINDOW + 1, 0)
    hits = [tuple(w for w, _ in ws[i:i + WINDOW]) in index for i in range(n)]
    groups = []
    i = 0
    while i < n:
        if not hits[i]:
            i += 1
            continue
        j = i
        while j + 1 < n and hits[j + 1]:
            j += 1
        windows = [tuple(w for w, _ in ws[k:k + WINDOW]) for k in range(i, j + 1)]
        if not all(set(win) <= FUNCTION_WORDS for win in windows):
            words = [w for w, _ in ws[i:j + WINDOW]]
            owner_file, owner_line = index[windows[0]]
            groups.append({
                "public": label,
                "public_line": ws[i][1],
                "owner": owner_file,
                "owner_line": owner_line,
                "words": len(words),
                "hash": hashlib.sha256(" ".join(words).encode("utf-8")).hexdigest()[:8],
            })
        i = j + 1
    return groups, n


def parse_keep(entry: str) -> tuple[str, int, str]:
    parts = entry.rsplit(":", 2)
    if len(parts) != 3 or not parts[1].isdigit() or not re.fullmatch(r"[0-9a-f]{8}", parts[2]):
        raise ScanError(f"--keep wants FILE:LINE:HASH (8 hex), got {entry!r}")
    return parts[0], int(parts[1]), parts[2]


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="Report 4-word phrases shared by public files and owner-fact files "
                    "(file:line and a hash only, never the words).")
    ap.add_argument("--public", nargs="+", metavar="FILE", default=[],
                    help="public files to scan")
    ap.add_argument("--changed", action="store_true",
                    help="scan the /audit-pii Step 1 public-file set of this checkout")
    ap.add_argument("--prompt-file", action="append", metavar="FILE", default=[],
                    help="an assembled review prompt to scan (repeatable)")
    ap.add_argument("--owner-file", action="append", metavar="FILE", default=[],
                    help="an owner-fact file to compare against, besides the defaults "
                         "(repeatable)")
    ap.add_argument("--keep", action="append", metavar="FILE:LINE:HASH", default=[],
                    help="suppress one reviewed group, matched on all three (repeatable)")
    ap.add_argument("--json", action="store_true", help="print one JSON object")
    return ap


def run(args, cwd: Path) -> dict:
    keeps = [parse_keep(k) for k in args.keep]
    root = repo_root(cwd)
    owners = owner_paths(main_checkout(root), args.owner_file)
    index, owner_windows = owner_index(owners)

    targets: list[tuple[str, Path]] = []
    if args.changed:
        targets += [(p, root / p) for p in changed_public_files(root)]
    for f in [*args.public, *args.prompt_file]:
        p = Path(f)
        if not p.is_file():
            raise ScanError(f"file to scan missing: {f}")
        targets.append((f, p))

    groups, kept, scanned, skipped = [], [], [], []
    public_windows = 0
    for label, path in targets:
        try:
            text = _read(path)
        except OSError as e:
            raise ScanError(f"file to scan unreadable: {label}: {e}") from e
        if text is None:
            skipped.append(label)
            continue
        scanned.append(label)
        found, n = scan_text(label, text, index)
        public_windows += n
        groups += found
    if not scanned:
        raise ScanError("zero files scanned; an empty scan is not a clean result")

    used = set()
    reported = []
    for g in groups:
        key = (g["public"], g["public_line"], g["hash"])
        if key in keeps:
            kept.append(g)
            used.add(key)
        else:
            reported.append(g)
    unused = [k for k, parsed in zip(args.keep, keeps) if parsed not in used]
    return {
        "groups": reported,
        "kept": kept,
        "keep_unused": unused,
        "public_files": scanned,
        "skipped_binary": skipped,
        "files_scanned": len(scanned),
        "public_windows": public_windows,
        "owner_files": len(owners),
        "owner_windows": owner_windows,
    }


def main(argv: list[str] | None = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    if not (args.public or args.changed or args.prompt_file):
        ap.error("give --changed, --public FILE... or --prompt-file FILE")
    try:
        result = run(args, Path.cwd())
    except ScanError as e:
        print(f"phrase_overlap: {e}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        for g in result["groups"]:
            print(f"{g['public']}:{g['public_line']}  {g['owner']}:{g['owner_line']}  "
                  f"words={g['words']}  hash={g['hash']}")
        for k in result["keep_unused"]:
            print(f"phrase_overlap: --keep matched no group: {k}", file=sys.stderr)
    print(f"scope: files scanned {result['files_scanned']} | 4-word windows compared "
          f"{result['public_windows']} | owner files {result['owner_files']} "
          f"(windows {result['owner_windows']}) | groups {len(result['groups'])} | "
          f"kept {len(result['kept'])} | skipped binary {len(result['skipped_binary'])}",
          file=sys.stderr)
    return 1 if result["groups"] else 0


if __name__ == "__main__":
    sys.exit(main())
