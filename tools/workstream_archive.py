#!/usr/bin/env python3
"""workstream_archive.py -- move the old entries of a live workstream file to the archive folder.

    PYTHONIOENCODING=utf-8 python3 tools/workstream_archive.py FILE --before YYYY-MM-DD

launch_swarm.py runs archive_before on orchestration.md at each real launch. A whole closed
workstream is archived with `workstream_write.py archive`.

This is its own module because it asks ruling_action_probe which entries hold an owner ruling.
check_workstream_heading_time.py imports workstream_write, so what that module imports is on a
guard's path; nothing here is. The target check, the clock, the error type and the lock are
workstream_write's and inbox_lock's own.

Output: JSON. ok -> {"status": "ok", "file", "moved", "stayed", "archive" or "message"} exit 0;
error -> {"status": "error", "code", "message"} exit 1 (usage errors exit 2 via argparse).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ruling_action_probe as rap  # noqa: E402
import workstream_state as _ws  # noqa: E402
import workstream_write as ww  # noqa: E402
from context_file_audit import _fence_mask  # noqa: E402
from inbox_lock import ConcurrentModification, LockTimeout, atomic_update  # noqa: E402

DATED_ENTRY = re.compile(r"^## (\d{4}-\d{2}-\d{2})")
RULING_LINE = re.compile(r"^RULING Q\d+ \|")


def _split_entries(text: str, cut: str, ruling_lines: set) -> list[tuple[bool, str]]:
    """[(stays, text)] in file order; the texts joined are `text`. The first one is everything
    before the first dated heading. An undated heading after it takes the date of the entry
    before it. A heading inside a code fence starts no entry; its date counts for the entry
    around it, and the newest date decides, so a fence left open holds entries back."""
    lines = text.splitlines(keepends=True)
    fenced = _fence_mask([line.rstrip("\n") for line in lines])[0]
    entries, date, start = [], None, 0
    for i, line in enumerate(lines):
        if fenced[i]:
            m = DATED_ENTRY.match(line)
            if m and date:
                date = max(date, m.group(1))
        elif line.startswith("## "):
            m = DATED_ENTRY.match(line)
            if m or date:
                entries.append((start, i, date))
                start = i
                if m:
                    date = m.group(1)
    entries.append((start, len(lines), date))
    return [(d is None or d >= cut or any(n in ruling_lines for n in range(a + 1, b + 1))
             or any(RULING_LINE.match(x) or x.strip() == _ws.BEGIN for x in lines[a:b]),
             "".join(lines[a:b]))
            for a, b, d in entries]


def _registry_parts(text: str, today) -> tuple:
    """What the registry reads from a workstream file: header rows, next items, STATE-BLOCK."""
    header = _ws.read_header(text)
    items = (_ws._read_next(_ws._visible_lines(text), header["end"], today)[0]
             if header["table"] else [])
    state = text[text.find(_ws.BEGIN):text.rfind(_ws.END)] if _ws.BEGIN in text else ""
    return header["rows"], items, state


def _rulings(text: str, name: str) -> list[tuple]:
    """The owner rulings ruling_action_probe reads from `text` as the live file `name`."""
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp) / rap.WORKSTREAMS_REL
        folder.mkdir(parents=True)
        (folder / name).write_text(text, encoding="utf-8")
        return [(r["key"], r["at"], r["line"], r["text"]) for r in rap.workstream_rulings(Path(tmp))]


def live_and_archived(path: Path) -> list[Path]:
    """The files that can hold an entry of the live workstream file `path`: itself, then the
    archive files archive_before wrote for it."""
    found = [path, *sorted((path.parent / ww.ARCHIVE_DIR).glob(
        f"{path.stem}-before-[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]{path.suffix}"))]
    return [p for p in found if p.is_file()]


def _write_once(path: Path, data: bytes) -> None:
    """Create `path` with `data`, complete or not at all. A file already there is never replaced;
    one that holds exactly `data` (a run stopped after this step) is accepted."""
    path.parent.mkdir(exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.link(tmp, path)
    except FileExistsError:
        pass
    finally:
        os.unlink(tmp)
    if path.read_bytes() != data:
        raise ww.WriteError("exists", f"{path} already exists with other content; nothing was moved")


def archive_before(path: Path, before: str) -> dict:
    """Move the entries dated before `before` to archive/<slug>-before-<before>.md.

    Entries move byte for byte and in order. These stay: the text before the first dated entry,
    entries dated `before` or later, an older entry holding the generated STATE-BLOCK (it is
    rewritten in place), and older entries holding a ruling that a tool looks up in the live
    folder (a RULING Q<n> line, or an owner ruling as ruling_action_probe reads it).
    One pointer line per run goes just above the first dated entry, in the part that never
    moves, so a later run with a later date leaves it in place. The archive file is written
    first; a stop between the two writes leaves a second copy, never a loss. Nothing old enough:
    nothing is written and `moved` is 0."""
    target = ww.check_target(path)
    today = ww._now().date()
    try:
        valid = datetime.strptime(before, "%Y-%m-%d").strftime("%Y-%m-%d") == before
    except ValueError:
        valid = False
    if not valid or before > today.isoformat():
        raise ww.WriteError("bad_date", f"--before {before!r} is not a YYYY-MM-DD date up to today")
    dest = target.parent / ww.ARCHIVE_DIR / f"{target.stem}-before-{before}.md"
    seen = {}

    def transform(text: str) -> str:
        if b"\r" in target.read_bytes():
            raise ww.WriteError("carriage_return", f"{target} holds carriage returns, which a "
                             "rewrite would change; nothing was moved")
        rulings = _rulings(text, target.name)
        parts = _split_entries(text, before, {line for _, _, line, _ in rulings})
        moved = "".join(t for stays, t in parts if not stays)
        count = sum(not stays for stays, _ in parts)
        seen.update(moved=count, stayed=len(parts) - count)
        if not count:
            return text
        sha = hashlib.sha256(moved.encode("utf-8")).hexdigest()
        head = parts[0][1]
        kept = "".join(t for stays, t in parts if stays)
        pointer = (f"> {count} entries dated before {before} moved unchanged to "
                   f"`{(rap.WORKSTREAMS_REL / ww.ARCHIVE_DIR / dest.name).as_posix()}` (sha256 of "
                   f"the moved text: {sha[:16]}). Older entries that hold a ruling stayed here.\n\n")
        new = head + pointer + kept[len(head):]
        # Replay: the two results, taken in the old order, give the old text back with nothing
        # left over.
        left = {True: new[:len(head)] + new[len(head) + len(pointer):], False: moved}
        at, back = {True: 0, False: 0}, []
        for stays, t in parts:
            back.append(left[stays][at[stays]:at[stays] + len(t)])
            at[stays] += len(t)
        if ("".join(back) != text or any(at[k] != len(left[k]) for k in left)
                or _registry_parts(new, today) != _registry_parts(text, today)
                or [(k, when, t) for k, when, _, t in _rulings(new, target.name)]
                != [(k, when, t) for k, when, _, t in rulings]):
            raise ww.WriteError("archive_unverified", "the split does not give the old file back, "
                             "or would change its header, next list, STATE-BLOCK or a "
                             "ruling's date; nothing was moved")
        _write_once(dest, f"# Archive of {target.name}: entries dated before {before}\n\n"
                          f"{moved}".encode("utf-8"))
        return new

    try:
        atomic_update(target, transform, timeout=ww.LOCK_TIMEOUT_S)
    except LockTimeout as e:
        raise ww.WriteError("lock_timeout", str(e)) from None
    except ConcurrentModification as e:
        raise ww.WriteError("concurrent_modification", str(e)) from None
    if not seen["moved"]:
        return {"status": "ok", "file": str(target), **seen,
                "message": f"no entry dated before {before} can move; nothing was changed"}
    return {"status": "ok", "file": str(target), **seen, "archive": str(dest)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Move a workstream file's old entries to the archive.")
    ap.add_argument("file")
    ap.add_argument("--before", required=True, metavar="YYYY-MM-DD",
                    help="move the entries dated before this day")
    args = ap.parse_args(argv)
    try:
        result = archive_before(Path(args.file), args.before)
    except (ww.WriteError, OSError, UnicodeDecodeError) as e:
        print(json.dumps({"status": "error", "code": getattr(e, "code", "io"), "message": str(e)},
                         ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
