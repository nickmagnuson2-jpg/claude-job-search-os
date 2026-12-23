#!/usr/bin/env python3
"""Generic probe runner for the workstreams registry (`data/workstreams/*.md`).

WHY THIS EXISTS. `tools/handoff_state.py` proved the mechanism -- numbers stop being typed,
a generated block is the source of truth, and a drift test fails when the doc disagrees with
a fresh scan -- but it hardcodes one handoff path, one scan, and one field schema. Every
workstream wants the identical answer to "run my probe, show the number", so the runner is
MECHANISM and belongs in one tested module; what the number MEANS is POLICY and stays in the
per-workstream file.

This module REPLACES handoff_state.py once memory-hygiene state is migrated into its
workstream file. Two generators for the same state is the defect, not the fix.

CONTRACT (output/analysis/091426-workstreams-build-spec.md, D1 and D3):

  * A workstream declares its probe as an argv LIST, or as an OBJECT when the tool needs
    policy attached:
        <!-- PROBE: ["python3", "tools/scan_promotion_candidates.py", "--json"] -->
        <!-- PROBE: {"argv": [...], "field": "violations", "ok_exit": [0, 1]} -->
    An argv list, never a shell string. A free-text command line in Markdown is an
    executable program embedded in data.
  * The probe prints JSON; the workstream declares which field to lift (default `value`).
    `field`, `ok_exit` and `text` are POLICY and live in the workstream file, because the
    real tools share no output convention -- `scoring_probe.py` exits 1 when it finds
    violations, which is its NORMAL state, and `check_hook_warn_tier.py` prints a line
    rather than JSON. A contract that ignored that would have been written against
    fixtures instead of the tools it has to run.
  * An exit code outside `ok_exit`, a timeout, unparseable stdout, a missing field, or
    oversized output are all `error` -- and `error` NEVER collapses to `unchanged` or to 0.
    That collapse is the defect this contract exists to prevent: a broken probe would make
    a workstream go quiet, which reads exactly like a workstream that is fine.
  * A workstream with NO probe is `typed`: distinct from a probe that failed, and since
    2026-10-13 a DEFECT rather than a legitimate state. The owner's rule is that every
    workstream has a probe, so a typed row surfaces every run and the command exits 1.
    Before that it set surfaces=False and could never be seen: six of thirteen
    workstreams sat that way. tools/workstream_probe.py holds four generic readings so
    that wiring one needs a PROBE line, not a new tool.
  * `terminal` is excluded from the count entirely.

  * `changed` ::= current != last_surfaced. The last-surfaced store
    (`data/workstreams/.observations.json`) is advanced ONLY by a successful render, never
    by this module. If a render crashes, the next run re-surfaces: the failure direction is
    "shown twice", never "silently dropped".

BACKLOG (`--backlog`, rubric: output/infra-backlog/110726-workstream-backlog-rubric.md).
Reads headers only: it never runs a probe and never writes. Every non-TERMINAL workstream
carries five rows in its first `| Field | Value |` table (Owner, Value, Size, Blocker,
Files) and a fenced ```json next block between that table and the first heading, holding a
list of {"date": "YYYY-MM-DD", "action": "...", "done_when": "..."} items. done_when states the
observable result that means the item is done (a file exists, a test passes, a page shows X,
a number is read). It is optional before DONE_WHEN_CUTOVER and required on items dated from
it; older items are grandfathered. An entry {"date", "closes", "by"} closes an earlier item
(workstream_write.py done; the form is defined there): the backlog shows and ranks open items
only, while the newest date still comes from every item, closed or not. check_workstream() returns the
reasons a file is refused; backlog() ranks the valid ones (free before blocked, then Value
descending, Size ascending, OLDEST next date, slug) and lists overlapping Files. Staleness
compares the NEWEST next date with the newest heading that STARTS with a date
(`## YYYY-MM-DD ...`); updates written as bullets under an older heading, or headings like
`## Fixed 2026-09-14`, do not count. The default scan does not check these rows.
The queue, the board and the main checkout come from decision_write.py, imported lazily.

Usage:
  PYTHONIOENCODING=utf-8 python3 tools/workstream_state.py            # report, no writes
  PYTHONIOENCODING=utf-8 python3 tools/workstream_state.py --render   # update STATE-BLOCKs
  PYTHONIOENCODING=utf-8 python3 tools/workstream_state.py --json
  PYTHONIOENCODING=utf-8 python3 tools/workstream_state.py --backlog [--json]
"""
from __future__ import annotations

import argparse
import datetime as _dt
import importlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_guard_edit_approval import is_guarded  # noqa: E402  (read-only import)

REPO_ROOT = Path(__file__).resolve().parents[1]
REGISTRY = REPO_ROOT / "data" / "workstreams"
OBSERVATIONS = ".observations.json"

BEGIN = "<!-- STATE-BLOCK:BEGIN -- generated by tools/workstream_state.py, do not hand-edit -->"
END = "<!-- STATE-BLOCK:END -->"

PROBE_RE = re.compile(r"<!--\s*PROBE:\s*([\[{].*?[\]}])\s*-->", re.S)
STATUS_RE = re.compile(r"\|\s*\*\*Status\*\*\s*\|\s*([A-Za-z-]+)", re.I)

DEFAULT_TIMEOUT = 120.0
DEFAULT_MAX_BYTES = 256 * 1024
STALE_DAYS = 30


class MarkerError(RuntimeError):
    """The STATE-BLOCK markers are missing a partner, or duplicated."""


def _parse_probe(text: str) -> dict | None:
    """Parse a PROBE declaration into a spec dict, or None if absent/malformed.

    Two accepted forms. The list form is the common case:

        <!-- PROBE: ["python3", "tools/scoring_probe.py", "--json"] -->

    The object form carries the POLICY a given tool needs, because the real tools do not
    share one output convention and pretending they do was the defect (2026-09-14: the
    first contract required a `value` field and exit 0, which `scoring_probe.py` violates
    by design -- it exits 1 when it finds violations, which is its NORMAL state):

        <!-- PROBE: {"argv": [...], "field": "violations", "ok_exit": [0, 1]} -->

      field    dotted path to lift from the JSON. Default "value".
      ok_exit  exit codes that mean the probe RAN. Default [0]. Anything else is `error`.
      text     true if the probe prints a line rather than JSON; the line becomes the value.
    """
    m = PROBE_RE.search(text)
    if not m:
        return None
    try:
        raw = json.loads(m.group(1))
    except json.JSONDecodeError:
        return None
    if isinstance(raw, list):
        raw = {"argv": raw}
    if not isinstance(raw, dict):
        return None
    argv = raw.get("argv")
    if not isinstance(argv, list) or not argv or not all(isinstance(a, str) for a in argv):
        return None
    ok_exit = raw.get("ok_exit", [0])
    if not isinstance(ok_exit, list) or not all(isinstance(c, int) for c in ok_exit):
        return None
    field = raw.get("field", "value")
    if not isinstance(field, str) or not field:
        return None          # not a usable declaration: the row is `typed`, not a crash
    return {"argv": argv, "field": field,
            "ok_exit": ok_exit, "text": bool(raw.get("text", False))}


def _lift(data, path: str):
    """Lift a dotted path out of parsed JSON. Raises KeyError if absent."""
    cur = data
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            raise KeyError(path)
        cur = cur[part]
    return cur


def _parse_status(text: str) -> str:
    m = STATUS_RE.search(text)
    return (m.group(1) if m else "ACTIVE").upper()


def _run_probe(spec: dict, repo_root: Path, timeout: float, max_bytes: int) -> dict:
    """Run one probe under the D3 contract. Never raises; returns a state dict."""
    argv = [sys.executable if a == "python3" else a for a in spec["argv"]]
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    try:
        proc = subprocess.run(
            argv, cwd=str(repo_root), capture_output=True, text=True,
            timeout=timeout, env=env,
        )
    except subprocess.TimeoutExpired:
        return {"state": "error", "error": f"probe exceeded {timeout}s"}
    except (OSError, ValueError) as exc:
        return {"state": "error", "error": f"probe could not start: {exc}"}
    if proc.returncode not in spec["ok_exit"]:
        return {"state": "error",
                "error": f"exit {proc.returncode} (ok_exit={spec['ok_exit']}): "
                         f"{(proc.stderr or '').strip()[:240]}"}
    out = proc.stdout or ""
    if len(out.encode("utf-8", "replace")) > max_bytes:
        return {"state": "error", "error": f"probe output exceeded {max_bytes} bytes"}
    if spec["text"]:
        line = out.strip().splitlines()[0] if out.strip() else ""
        if not line:
            return {"state": "error", "error": "probe declared text mode but printed nothing"}
        return {"state": "ok", "value": line}
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        return {"state": "error", "error": f"probe stdout is not JSON: {out.strip()[:200]}"}
    try:
        return {"state": "ok", "value": _lift(data, spec["field"])}
    except KeyError:
        return {"state": "error",
                "error": f"probe JSON has no `{spec['field']}` (schema changed?)"}


def _load_observations(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def evaluate(ws_path: Path, *, repo_root: Path = REPO_ROOT, observations: dict | None = None,
             timeout: float = DEFAULT_TIMEOUT, max_bytes: int = DEFAULT_MAX_BYTES) -> dict:
    """Evaluate ONE workstream. Pure with respect to the ack store -- never writes it."""
    name = ws_path.stem
    text = ws_path.read_text(encoding="utf-8")
    status = _parse_status(text)
    row: dict = {"name": name, "path": str(ws_path), "status": status}

    if status == "TERMINAL":
        return {**row, "state": "terminal", "surfaces": False}

    spec = _parse_probe(text)
    if spec is None:
        row["state"] = "typed"
        row["surfaces"] = True   # no probe is a defect to fix, shown until it is fixed
        return row

    result = _run_probe(spec, repo_root, timeout, max_bytes)
    if result["state"] == "error":
        return {**row, "state": "error", "error": result["error"], "surfaces": True}

    if observations is None:
        observations = _load_observations(ws_path.parent / OBSERVATIONS)
    prior = (observations or {}).get(name)
    value = result["value"]
    changed = prior is None or prior.get("value") != value
    return {**row, "state": "changed" if changed else "unchanged",
            "value": value, "previous": (prior or {}).get("value"),
            "surfaces": changed}


def state_block(row: dict) -> str:
    stamp = _dt.date.today().isoformat()
    lines = [BEGIN, f"generated: {stamp} by tools/workstream_state.py",
             f"state: {row['state']}"]
    if "value" in row:
        lines.append(f"value: {json.dumps(row['value'])}")
    if row.get("error"):
        lines.append(f"error: {row['error']}")
    lines.append(END)
    return "\n".join(lines)


def _splice(text: str, block: str) -> str:
    begins, ends = text.count(BEGIN), text.count(END)
    if begins != ends or begins > 1:
        raise MarkerError(f"expected 0 or 1 matched STATE-BLOCK pair, found {begins}/{ends}")
    if begins == 0:
        return text.rstrip("\n") + "\n\n" + block + "\n"
    head, rest = text.split(BEGIN, 1)
    _, tail = rest.split(END, 1)
    return head + block + tail


def _atomic_write(path: Path, text: str) -> None:
    """Temp file + replace, keeping the file's mode. Called for .observations.json here and,
    for the STATE-BLOCK, by workstream_write.write_state_block under the file's lock."""
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        if path.exists():   # mkstemp makes 0600; a write must not change the file's mode
            os.chmod(tmp, path.stat().st_mode & 0o7777)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def render(ws_path: Path, *, repo_root: Path = REPO_ROOT, **kw) -> dict:
    """Evaluate one workstream and write its STATE-BLOCK. Does NOT advance the ack.

    The write is workstream_write.write_state_block's (single-writer-1205): it holds the
    file's lock, the one add-section and add-next take, from read to replace, and keeps the
    file's mode. Imported here, not at the top: workstream_write imports this module."""
    import workstream_write as ww
    row = evaluate(ws_path, repo_root=repo_root, **kw)
    ww.write_state_block(ws_path, state_block(row))
    return row


def acknowledge(obs_path: Path, values: dict) -> None:
    """Advance last-surfaced. Called ONLY after a successful render to a human."""
    now = _dt.datetime.now().isoformat(timespec="seconds")
    data = _load_observations(obs_path)
    for name, value in values.items():
        data[name] = {"value": value, "at": now}
    _atomic_write(obs_path, json.dumps(data, indent=2, sort_keys=True) + "\n")


def scan_registry(registry: Path = REGISTRY, *, repo_root: Path = REPO_ROOT, **kw) -> list[dict]:
    files = sorted(p for p in registry.glob("*.md") if not p.name.startswith("."))
    observations = kw.pop("observations", None)
    if observations is None:
        observations = _load_observations(registry / OBSERVATIONS)
    return [evaluate(p, repo_root=repo_root, observations=observations, **kw) for p in files]


def summary(rows: list[dict]) -> dict:
    surfacing = [r for r in rows if r.get("surfaces")]
    return {
        "total": len(rows),
        "surfacing": len(surfacing),
        "changed": sum(1 for r in rows if r["state"] == "changed"),
        "error": sum(1 for r in rows if r["state"] == "error"),
        "typed": sum(1 for r in rows if r["state"] == "typed"),
        "terminal": sum(1 for r in rows if r["state"] == "terminal"),
        "names": [r["name"] for r in surfacing],
    }

# ---------------------------------------------------------------- backlog header

FIELD_VALUE_RE = re.compile(r"^\|\s*Field\s*\|\s*Value\s*\|$")
SEPARATOR_RE = re.compile(r"^\|[\s|:-]+\|$")
HEADER_ROW_RE = re.compile(r"^\|\s*\*\*([^*|]+)\*\*\s*\|(.*)\|$")
HEADING_RE = re.compile(r"^#{1,6} ")
DATED_HEADING_RE = re.compile(r"^## (\d{4}-\d{2}-\d{2})")
# The heading's clock time, when it carries one (`## YYYY-MM-DD HH:MM ...`, the writer's form).
TIMED_HEADING_RE = re.compile(r"^## (\d{4}-\d{2}-\d{2})(?: (\d{2}:\d{2}))?")

# MIDNIGHT GRACE (L45, owner-approved 2026-11-29, swarm 112926b S8): a section stamped before
# this time is judged against the previous day's next items. Without it, every section logged
# just after midnight was refused with stale_next (3 fires in the 11-28 lessons). ONE
# definition: workstream_write's stale_next check and check_workstream below both call
# next_due_date, so the writer never accepts a section the suite then refuses.
GRACE_UNTIL = "00:30"


def next_due_date(day: _dt.date, hhmm: str | None) -> _dt.date:
    """The date a section stamped `day` at `hhmm` requires the newest next item to reach:
    the day before when hhmm is before GRACE_UNTIL, else `day`. No time, no grace."""
    if hhmm is not None and hhmm < GRACE_UNTIL:
        return day - _dt.timedelta(days=1)
    return day
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
NEXT_FENCE = "```json next"
VALUE_RE = re.compile(r"^(V[1-4])(?:\s*\|\s*evidence:(.*))?$")
BLOCKER_RE = re.compile(r"^(?:question:Q[1-9]\d*|branch:[A-Za-z0-9._/-]+)$")
FILE_RE = re.compile(r"^`(new:)?([^`\s]+)`$")
OWNER_RE = re.compile(r"^[A-Za-z0-9_-]+$")

REQUIRED_ROWS = ("Owner", "Value", "Size", "Blocker", "Files")
VALUES = ("V1", "V2", "V3", "V4")
SIZES = ("S", "M", "L")
SIZE_MAX_FILES = {"S": 3, "M": 10}
MIN_ACTION = 15
# Next items dated on or after this day must carry done_when (owner ruling, 2026-11-17). Items dated
# before it are grandfathered, so the live registry stayed valid on the day this shipped.
DONE_WHEN_CUTOVER = _dt.date(2026, 11, 18)
NEXT_KEYS, NEXT_OPTIONAL = {"date", "action"}, {"done_when"}
MAIN_BRANCH = "main"

# Migration (rubric section 6 rule 1). The exemption list lives in the registry as
# backlog-exempt.json, {"cutover": "YYYY-MM-DD", "exempt": [slug, ...]}, gitignored with the
# rest of data/ because some slugs name real organisations and this repo is public.
# SHRINK-ONLY: never add a slug. backlog() reports an exempt workstream that gains a
# `## YYYY-MM-DD` heading dated after the cutover while still invalid, an exempt one that
# became valid, and a listed slug with no workstream file. No file means no exemptions.
# The data file is mutable, so the list's LENGTH is pinned here, in tracked code, without
# naming any slug: a list longer or shorter than EXEMPT_CEILING is a problem. Removing a
# slug therefore means lowering this number in the same change. A swap (one slug out, one
# in) keeps the length and is not caught here; the private data backup shows it.
EXEMPT_FILE = "backlog-exempt.json"
EXEMPT_CEILING = 6  # 10 -> 6 on 2026-12-04: four exempt workstreams archived (workstream_write.py archive)


class ExemptFileError(ValueError):
    """backlog-exempt.json exists but is not the documented shape."""


def _today() -> _dt.date:
    return _dt.date.today()


def _visible_lines(text: str) -> list[str]:
    """The file's lines with the STATE-BLOCK (markers included) blanked, so a row or a
    next block inside it is never read and line numbers still match the file."""
    out, inside = [], False
    for line in text.splitlines():
        if line.strip() == BEGIN:
            inside = True
        out.append("" if inside else line)
        if inside and line.strip() == END:
            inside = False
    return out


def read_header(text: str) -> dict:
    """Rows of the FIRST `| Field | Value |` table, which ends at the first line that does
    not start with `|`. Only rows whose first cell is bold are rows. A backslash-escaped
    pipe in a cell is a literal pipe. `line` is 1-based; `end` is the 0-based index just after the table."""
    lines = _visible_lines(text)
    out = {"table": False, "rows": {}, "duplicates": [], "line": {}, "end": None}
    for i, line in enumerate(lines):
        if not FIELD_VALUE_RE.match(line.strip()):
            continue
        out["table"] = True
        j = i + 1
        while j < len(lines) and lines[j].lstrip().startswith("|"):
            m = HEADER_ROW_RE.match(lines[j].strip())
            if m:
                name, value = m.group(1).strip(), m.group(2).strip().replace("\\|", "|")
                if name in out["rows"]:
                    if name not in out["duplicates"]:
                        out["duplicates"].append(name)
                else:
                    out["rows"][name] = value
                    out["line"][name] = j + 1
            j += 1
        out["end"] = j
        break
    return out


def _date(value) -> _dt.date | None:
    if not isinstance(value, str) or not DATE_RE.fullmatch(value):
        return None
    try:
        return _dt.date.fromisoformat(value)
    except ValueError:
        return None


def _strict_object(pairs):
    keys = [k for k, _ in pairs]
    if len(keys) != len(set(keys)):
        raise ValueError("duplicate key in an object")
    return dict(pairs)


def _no_constant(name):
    raise ValueError(f"{name} is not strict JSON")


def _read_next(lines: list[str], table_end: int, today: _dt.date) -> tuple[list, list]:
    """(entries, reasons) for the ```json next block: next items, and the closing entries
    workstream_write.done appends. Their form is defined in workstream_write, imported here
    and not at the top because it imports this module."""
    import workstream_write as ww
    starts = [i for i, line in enumerate(lines) if line.strip() == NEXT_FENCE]
    if not starts:
        return [], ["missing next block (```json next under the header table)"]
    if len(starts) > 1:
        return [], ["more than one next block"]
    start = starts[0]
    first_heading = next((i for i in range(table_end, len(lines))
                          if HEADING_RE.match(lines[i])), len(lines))
    if not table_end <= start < first_heading:
        return [], ["next block must sit between the header table and the first ## heading"]
    close = next((k for k in range(start + 1, len(lines)) if lines[k].strip() == "```"), None)
    if close is None:
        return [], ["next block is not closed"]
    try:
        items = json.loads("\n".join(lines[start + 1:close]),
                           object_pairs_hook=_strict_object, parse_constant=_no_constant)
    except ValueError as exc:
        return [], [f"next block is not strict JSON: {exc}"]
    if not isinstance(items, list):
        return [], ["next block must be a JSON list of {date, action, done_when} objects"]
    if not items:
        return [], ["next block must hold at least one item"]
    reasons = []
    bad_close = ww.walk_next(items)[1]
    for n, item in enumerate(items, 1):
        if n - 1 in bad_close:
            reasons.append(f"next item {n}: {bad_close[n - 1]}")
            continue
        closing = ww.is_close(item)
        if not closing and (not isinstance(item, dict)
                            or not NEXT_KEYS <= set(item) <= NEXT_KEYS | NEXT_OPTIONAL):
            reasons.append(f"next item {n}: must be an object with date and action, "
                           "and optionally done_when")
            continue
        d = _date(item["date"])
        if d is None:
            reasons.append(f"next item {n}: date {item['date']!r} is not YYYY-MM-DD")
        elif d > today:
            reasons.append(f"next item {n}: date {d} is after today ({today})")
        if closing:
            continue
        action = item["action"]
        if not isinstance(action, str) or len(action.strip()) < MIN_ACTION:
            reasons.append(f"next item {n}: action must be at least {MIN_ACTION} characters")
        if "done_when" in item:
            done = item["done_when"]
            if not isinstance(done, str) or len(done.strip()) < MIN_ACTION:
                reasons.append(f"next item {n}: done_when must be at least {MIN_ACTION} "
                               "characters stating the observable result")
        elif d is not None and d >= DONE_WHEN_CUTOVER:
            reasons.append(f"next item {n}: done_when is required for items dated from "
                           f"{DONE_WHEN_CUTOVER} (the observable result that means done)")
    return items, reasons


def _check_files(value: str, root: Path) -> tuple[list[str], list[str]]:
    """(paths without the new: prefix, reasons)."""
    if not value:
        return [], ["Files is empty"]
    paths, reasons = [], []
    for entry in (e.strip() for e in value.split(",")):
        m = FILE_RE.fullmatch(entry)
        if not m:
            reasons.append(f"Files entry {entry!r} is not one backticked path")
            continue
        new, path = bool(m.group(1)), m.group(2)
        if path.startswith(("/", "~")) or ".." in path.split("/"):
            reasons.append(f"Files entry {path} must be repo-relative (no absolute path, ~ or ..)")
            continue
        paths.append(path)
        target, is_dir = root / path, path.endswith("/")
        if new:
            if target.exists():
                reasons.append(f"Files entry new:{path} already exists; drop the new: prefix")
        elif not target.exists():
            reasons.append(f"Files entry {path} does not exist; prefix new: if not created yet")
        elif is_dir != target.is_dir():
            reasons.append(f"Files entry {path} is not a directory" if is_dir
                           else f"Files entry {path} is a directory; end it with /")
    return paths, reasons


def _header_status(header: dict, text: str) -> str:
    """Status from the header table's own Status row. Only a file with no Field|Value table
    falls back to the first Status row anywhere (the table-less legacy form); a header
    without a Status row is ACTIVE whatever later tables say."""
    if not header["table"]:
        return _parse_status(text)
    m = re.match(r"[A-Za-z-]+", header["rows"].get("Status", ""))
    return m.group(0).upper() if m else "ACTIVE"


def check_workstream(slug: str, text: str, *, today: _dt.date, root: Path,
                     question_state, branch_state) -> dict:
    """Check one workstream's backlog header. `reasons` empty means valid.

    question_state(id) and branch_state(name) return "open", "resolved"/"merged", or None
    for an id or branch that does not exist. They are injected so tests need no git and no
    queue file."""
    lines = _visible_lines(text)
    heading_dates = [d for d in (_date(m.group(1)) for m in map(DATED_HEADING_RE.match, lines)
                                 if m) if d]
    newest_heading = max(heading_dates).isoformat() if heading_dates else None
    # What the newest next item must reach: each heading's date after the midnight grace.
    due = [next_due_date(d, m.group(2)) for m in map(TIMED_HEADING_RE.match, lines) if m
           for d in [_date(m.group(1))] if d]
    newest_due = max(due).isoformat() if due else None
    header = read_header(text)
    r = {"slug": slug, "terminal": _header_status(header, text) == "TERMINAL", "reasons": [],
         "newest_heading": newest_heading, "value": None, "evidence": None, "size": None,
         "files": [], "next": [], "oldest": None, "newest": None, "blockers": [],
         "stale_blockers": [], "owner": None}
    if r["terminal"]:
        return r
    if not header["table"]:
        r["reasons"] = ["no-header-table"]
        return r
    rows, reasons = header["rows"], r["reasons"]
    reasons += [f"duplicate row: {name}" for name in header["duplicates"]]
    reasons += [f"missing row: {name}" for name in REQUIRED_ROWS if name not in rows]
    if "Next" in rows:
        reasons.append("Next is a json next block under the header table, not a table row")

    items, next_reasons = _read_next(lines, header["end"], today)
    reasons += next_reasons
    if not next_reasons:
        import workstream_write as ww
        r["next"] = ww.open_items(items)
        r["newest"] = ww.newest_item_date(items)
        r["oldest"] = min((i["date"] for i in r["next"]), default=r["newest"])
        if newest_due and r["newest"] < newest_due:
            reasons.append(f"newest next item {r['newest']} is older than the newest "
                           f"dated section ({newest_heading})")

    if "Owner" in rows:
        r["owner"] = rows["Owner"]
        if not OWNER_RE.fullmatch(rows["Owner"]):
            reasons.append(f"Owner {rows['Owner']!r} is not a session name or unheld")

    if "Value" in rows:
        m = VALUE_RE.fullmatch(rows["Value"])
        if not m:
            reasons.append(f"Value {rows['Value']!r} is not one of V1..V4 "
                           "(V3 and V4 as 'V4 \\| evidence: <pointer>')")
        else:
            r["value"], r["evidence"] = m.group(1), (m.group(2) or "").strip() or None
            if r["value"] in ("V3", "V4") and not r["evidence"]:
                reasons.append(f"Value {r['value']} needs an evidence pointer")

    if "Files" in rows:
        r["files"], file_reasons = _check_files(rows["Files"], root)
        reasons += file_reasons

    if "Size" in rows:
        size = rows["Size"]
        if size not in SIZES:
            reasons.append(f"Size {size!r} is not one of S, M, L")
        else:
            r["size"] = size
            limit = SIZE_MAX_FILES.get(size)
            if limit is not None and len(r["files"]) > limit:
                reasons.append(f"Size {size} allows at most {limit} Files entries, "
                               f"found {len(r['files'])}")
            for path in r["files"]:
                if size != "L" and is_guarded(path):
                    reasons.append(f"Files entry {path} is guarded, so Size must be L")

    if "Blocker" in rows:
        value = rows["Blocker"]
        parts = [] if value == "none" else value.split(", ")
        if value != "none" and not all(BLOCKER_RE.fullmatch(p) for p in parts):
            reasons.append(f"Blocker {value!r}: each entry is question:Q<n> or "
                           "branch:<name>, joined by ', ', or the word none")
            parts = []
        for part in parts:
            kind, name = part.split(":", 1)
            state = question_state(name) if kind == "question" else branch_state(name)
            if state is None:
                reasons.append(f"Blocker {part}: {name} was never allocated" if kind == "question"
                               else f"Blocker {part}: branch {name} does not exist")
            elif state in ("resolved", "merged"):
                r["stale_blockers"].append(part)
            else:
                r["blockers"].append(part)
    return r


def load_exemptions(registry: Path) -> tuple[_dt.date | None, set[str]]:
    """(cutover, exempt slugs) from the registry's backlog-exempt.json. A missing file is
    (None, set()), so every invalid workstream counts. Raises ExemptFileError otherwise."""
    path = registry / EXEMPT_FILE
    if not path.exists():
        return None, set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"),
                          object_pairs_hook=_strict_object, parse_constant=_no_constant)
    except (OSError, ValueError) as exc:
        raise ExemptFileError(f"{EXEMPT_FILE} is not strict JSON: {exc}") from None
    if not isinstance(data, dict) or set(data) != {"cutover", "exempt"}:
        raise ExemptFileError(f"{EXEMPT_FILE} must be an object with exactly cutover and exempt")
    cutover = _date(data["cutover"])
    if cutover is None:
        raise ExemptFileError(f"{EXEMPT_FILE}: cutover {data['cutover']!r} is not YYYY-MM-DD")
    slugs = data["exempt"]
    if (not isinstance(slugs, list) or not all(isinstance(x, str) and x for x in slugs)
            or len(set(slugs)) != len(slugs)):
        raise ExemptFileError(f"{EXEMPT_FILE}: exempt must be a list of distinct non-empty "
                              "slug strings")
    return cutover, set(slugs)


def _shared(a: list[str], b: list[str]) -> list[str]:
    """Paths two Files lists share. A directory entry (ending in /) covers paths under it."""
    out = set()
    for pa in a:
        for pb in b:
            if pa == pb or (pa.endswith("/") and pb.startswith(pa)):
                out.add(pb)
            elif pb.endswith("/") and pa.startswith(pb):
                out.add(pa)
    return sorted(out)


def backlog(registry: Path, *, today: _dt.date, root: Path, question_state, branch_state,
            board_owner, exempt_ceiling: int | None = None) -> dict:
    """The backlog report over one registry. Reads only; runs no probe; writes nothing."""
    files = sorted(p for p in registry.glob("*.md") if not p.name.startswith("."))
    cutover, exempt_slugs = load_exemptions(registry)
    terminal, invalid, ranked, problems = [], [], [], []
    ceiling = EXEMPT_CEILING if exempt_ceiling is None else exempt_ceiling
    if cutover is not None and len(exempt_slugs) != ceiling:
        n = len(exempt_slugs)
        problems.append(f"{EXEMPT_FILE} lists {n} slugs but EXEMPT_CEILING is {ceiling}; "
                        "the list only shrinks, so "
                        + ("a slug was added" if n > ceiling else
                           f"lower EXEMPT_CEILING in tools/workstream_state.py to {n}"))
    for p in files:
        r = check_workstream(p.stem, p.read_text(encoding="utf-8"), today=today, root=root,
                             question_state=question_state, branch_state=branch_state)
        slug = r["slug"]
        exempt = slug in exempt_slugs
        if r["terminal"]:
            terminal.append(slug)
            if exempt:      # closing a workstream is when its exemption slot retires
                problems.append(f"{slug}: workstream is terminal; remove it from {EXEMPT_FILE}")
            continue
        if r["reasons"]:
            invalid.append({"slug": slug, "reasons": r["reasons"], "exempt": exempt})
            if not exempt:
                problems.append(f"{slug}: header is invalid and the workstream is not exempt")
            elif r["newest_heading"] and r["newest_heading"] > cutover.isoformat():
                problems.append(f"{slug}: dated section {r['newest_heading']} is after the "
                                f"cutover ({cutover}); fill the backlog rows")
            continue
        if exempt:
            problems.append(f"{slug}: header is valid; remove it from {EXEMPT_FILE}")
        # board_owner None: no second record of who holds a workstream (Q53 made the Owner row
        # the one routing source), so there is nothing to drift from.
        board = board_owner(slug) if board_owner is not None else None
        drift = board is not None and not (
            r["owner"] == board or (r["owner"] == "unheld" and board.startswith("UNROUTED")))
        ranked.append({
            "slug": slug, "group": "blocked" if r["blockers"] else "free",
            "value": r["value"], "evidence": r["evidence"], "size": r["size"],
            "next": r["next"], "oldest": r["oldest"], "newest": r["newest"],
            "blockers": r["blockers"], "stale_blockers": r["stale_blockers"],
            "files": r["files"], "owner": r["owner"], "board_owner": board,
            "owner_drift": drift})
    problems += [f"{slug}: listed in {EXEMPT_FILE} but has no workstream file; remove it"
                 for slug in sorted(exempt_slugs - {p.stem for p in files})]
    ranked.sort(key=lambda i: (i["group"] != "free", -VALUES.index(i["value"]),
                               SIZES.index(i["size"]), i["oldest"], i["slug"]))
    overlaps = []
    for x, a in enumerate(ranked):
        for b in ranked[x + 1:]:
            shared = _shared(a["files"], b["files"])
            if shared:
                lo, hi = sorted((a, b), key=lambda i: i["slug"])
                overlaps.append({"a": lo["slug"], "b": hi["slug"], "shared": shared,
                                 "blocked": "blocked" in (a["group"], b["group"])})
    overlaps.sort(key=lambda o: (o["a"], o["b"]))
    return {"status": "invalid" if problems else "ok", "today": today.isoformat(),
            "registry": str(registry), "terminal": terminal, "invalid": invalid,
            "ranked": ranked, "overlaps": overlaps,
            "value_counts": {v: sum(1 for i in ranked if i["value"] == v) for v in VALUES},
            "problems": problems}


def _git_branch_state(main: Path, name: str) -> str | None:
    """"open", "merged" (an ancestor of main), or None when no such local branch exists."""
    ref = f"refs/heads/{name}"
    found = subprocess.run(["git", "-C", str(main), "for-each-ref", "--format=%(refname)", ref],
                           capture_output=True, text=True)
    if found.returncode != 0 or found.stdout.strip() != ref:
        return None
    merged = subprocess.run(["git", "-C", str(main), "merge-base", "--is-ancestor", ref,
                             MAIN_BRANCH], capture_output=True, text=True)
    return "merged" if merged.returncode == 0 else "open"


def backlog_sources(repo_root: Path, dw=None) -> dict:
    """The main checkout's registry, queue and board, through decision_write.py, so a
    worktree reads the main checkout's files and never its own. Raises dw.Refusal."""
    if dw is None:
        dw = importlib.import_module("decision_write")
    main = dw.resolve_main(repo_root)
    p = dw.paths(main)
    events = dw.load_events(p["questions"])
    open_ids = set(dw.open_questions(events))
    asked = {e.get("id") for e in events if e.get("type") == "asked"}
    # No board_owner: decision_write.routing() reads this same Owner row since Q53 (2026-11-28),
    # so comparing the two compared the row with itself.
    return {"main": main, "registry": p["workstreams"],
            "question_state": lambda q: ("open" if q in open_ids
                                         else "resolved" if q in asked else None),
            "branch_state": lambda b: _git_branch_state(main, b),
            "board_owner": None}


class QueueUnreadable(ValueError):
    """decision_write refused to read the queue; `code` is its refusal code."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def resolved_rulings(repo_root: Path) -> set:
    """The question ids the MAIN checkout's queue records as resolved, for workstream_write
    done. A linked worktree's own copy is never read, and only events decision_write sealed
    count, so a hand-written one does not."""
    dw = importlib.import_module("decision_write")
    try:
        return dw.resolved_ids(dw.load_events(dw.paths(dw.resolve_main(repo_root))["questions"]))
    except dw.Refusal as exc:
        raise QueueUnreadable(exc.code, exc.message) from None


def _backlog_error(as_json: bool, code: str, message: str) -> int:
    if as_json:
        print(json.dumps({"status": "error", "code": code, "message": message}, indent=2))
    else:
        print(f"backlog: error {code}: {message}")
    return 2


def _print_backlog(rep: dict) -> None:
    print(f"backlog {rep['today']} from {rep['registry']}")
    print(f"\ninvalid ({len(rep['invalid'])}):")
    for i in rep["invalid"]:
        print(f"  {i['slug']}{' [exempt]' if i['exempt'] else ''}: {'; '.join(i['reasons'])}")
    print(f"\nranked ({len(rep['ranked'])}):")
    for n, i in enumerate(rep["ranked"], 1):
        print(f"  {n:2}. {i['slug']}  {i['value']} {i['size']} {i['group']}"
              + (f"  blockers: {', '.join(i['blockers'])}" if i["blockers"] else "")
              + (f"  stale blocker: {', '.join(i['stale_blockers'])}"
                 if i["stale_blockers"] else "")
              + (f"  owner-drift: row {i['owner']}, board {i['board_owner']}"
                 if i["owner_drift"] else f"  owner {i['owner']}"))
        if i["evidence"]:
            print(f"      evidence: {i['evidence']}")
        for item in i["next"]:
            print(f"      next {item['date']}: {item['action']}")
            if "done_when" in item:
                print(f"        done when: {item['done_when']}")
    print(f"\noverlaps ({len(rep['overlaps'])}):")
    for o in rep["overlaps"]:
        print(f"  {o['a']} and {o['b']}: {', '.join(o['shared'])}"
              + (" [blocked]" if o["blocked"] else ""))
    print(f"\nterminal ({len(rep['terminal'])}): {', '.join(rep['terminal'])}")
    print("values: " + ", ".join(f"{v} {c}" for v, c in rep["value_counts"].items()))
    print(f"problems ({len(rep['problems'])}):")
    for p in rep["problems"]:
        print(f"  {p}")


def run_backlog(repo_root: Path, as_json: bool) -> int:
    """--backlog: exit 0 when no problems, 1 when any, 2 when the sources or the exemption
    file are unreadable."""
    try:
        dw = importlib.import_module("decision_write")
    except ImportError as exc:
        return _backlog_error(as_json, "decision_write_missing", str(exc))
    try:
        src = backlog_sources(repo_root, dw)
    except dw.Refusal as exc:
        return _backlog_error(as_json, exc.code, exc.message)
    try:
        rep = backlog(src["registry"], today=_today(), root=src["main"],
                      question_state=src["question_state"], branch_state=src["branch_state"],
                      board_owner=src["board_owner"])
    except ExemptFileError as exc:
        return _backlog_error(as_json, "bad_exempt_file", str(exc))
    if as_json:
        print(json.dumps(rep, indent=2))
    else:
        _print_backlog(rep)
    return 1 if rep["problems"] else 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--render", action="store_true", help="write each STATE-BLOCK in place")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--backlog", action="store_true",
                    help="check backlog headers and rank (main checkout registry; no probes)")
    ap.add_argument("--registry", type=Path, default=REGISTRY)
    ap.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    args = ap.parse_args(argv)

    if args.backlog:
        return run_backlog(args.repo_root, args.json)
    if args.render:
        files = sorted(p for p in args.registry.glob("*.md") if not p.name.startswith("."))
        rows = [render(p, repo_root=args.repo_root) for p in files]
    else:
        rows = scan_registry(args.registry, repo_root=args.repo_root)

    s = summary(rows)
    if args.json:
        print(json.dumps({"summary": s, "rows": rows}, indent=2))
    else:
        for r in rows:
            extra = r.get("error") or (f"value={r.get('value')}" if "value" in r else "")
            print(f"  {r['state']:9} {r['name']:32} {extra}")
        print(f"\n{s['surfacing']} of {s['total']} surfacing "
              f"(changed {s['changed']}, error {s['error']}, "
              f"typed {s['typed']}, terminal {s['terminal']})")
    return 1 if (s["error"] or s["typed"]) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
