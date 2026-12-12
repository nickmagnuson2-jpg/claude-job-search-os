#!/usr/bin/env python3
"""The org's watch: every section's newest log heading with its age, the suite lock, and the
latest capacity row, in one tracked command (S10, overnight 2026-11-29).

Why: the org copied a watch script into each run's folder (watch1127, watch1128, watch1129),
each with typed DAYS and LABELS that had to be edited per run. This reads the labels from the
brief's `## Sections` block through launch_swarm.parse_brief and takes the run's start time as an argument, so a heading from
an earlier run under the same label does not count.

The heading pattern is built from tools/workstream_write.py's own HEADING_FMT and STAMP_FMT
(imported, not copied): every section logs through that writer, and a change to its format
reaches this reader with no second copy to keep in sync.

Usage:
  PYTHONIOENCODING=utf-8 python3 tools/swarm_watch.py --brief output/<run>/brief.md \
      --since "2026-11-28 12:00" [--org "ORG 9f"] [--live S1 S2 ...] \
      [--stale-min 30] [--org-stale-min 45] [--capacity output/<run>/lane-capacity.tsv] [--json]

Flags per label: ok / STALE (live, newest heading at or past its threshold, or none at all) /
idle (not live, has a heading) / idle-none (not live, no heading). --live defaults to every
section in the brief. --org labels are always live.

--heartbeat PATH (repeatable) with --org-id TEXT writes '<YYYY-MM-DD HH:MM:SS TZ> TEXT' to each
PATH from the real clock, before the watch runs, so the org's tick is one call (swarm-120126 L7c).

Exit: 0 nothing live is stale; 1 a live label is stale; 2 usage error (unknown --live label,
unreadable brief, bad time, --heartbeat without --org-id) or a heartbeat that could not be written.
With --closeout SESSION-REF..., exit 1 also when a close-out step fails for any named session.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import workstream_write as _ww  # noqa: E402  (HEADING_FMT / STAMP_FMT: the writer's format)
import launch_swarm as _ls  # noqa: E402  (parse_brief: the launcher's own section parser)
import vault_paths as _vp  # noqa: E402  (main_checkout: the one resolver)

# strftime directives the writer's STAMP_FMT may use, as regex pieces.
_DIRECTIVES = {"%Y": r"\d{4}", "%m": r"\d{2}", "%d": r"\d{2}", "%H": r"\d{2}", "%M": r"\d{2}", "%S": r"\d{2}"}


@dataclass(frozen=True)
class Heading:
    ts: datetime
    file: str
    title: str


def section_labels(brief_text: str) -> list[str]:
    """Section ids in brief order, read by launch_swarm.parse_brief (the launcher's parser:
    the `## Sections` block only, HTML comments stripped, S and L ids), so the watch sees
    exactly the lanes the launcher opened (Grok r1 F2)."""
    seen: list[str] = []
    for sec in _ls.parse_brief(brief_text).sections:
        if sec.id not in seen:
            seen.append(sec.id)
    return seen


def stamp_regex(fmt: str) -> str:
    """A capture group matching what strftime(fmt) writes, built from the writer's STAMP_FMT
    (Grok r1 F4: no second copy of the stamp shape)."""
    out, i = [], 0
    while i < len(fmt):
        tok = fmt[i:i + 2]
        if tok in _DIRECTIVES:
            out.append(_DIRECTIVES[tok])
            i += 2
        elif fmt[i] == "%":
            raise ValueError(f"STAMP_FMT directive {tok!r} has no pattern here")
        else:
            out.append(re.escape(fmt[i]))
            i += 1
    return "(" + "".join(out) + ")"


def heading_regex(labels: list[str]) -> re.Pattern:
    """The writer's heading format with the stamp and a label-prefixed title as groups."""
    fmt = _ww.HEADING_FMT
    pre, rest = fmt.split("{stamp}", 1)
    mid, _ = rest.split("{title}", 1)
    alts = "|".join(re.escape(l) for l in sorted(labels, key=len, reverse=True))
    return re.compile("^" + re.escape(pre) + stamp_regex(_ww.STAMP_FMT) + re.escape(mid) + r"((" + alts + r"):.*)$")


def latest_headings(files: list[Path], labels: list[str], since: datetime,
                    bad: list[str] | None = None) -> dict[str, Heading]:
    """Newest heading per label at or after `since`, across `files`. A heading whose stamp has
    the right shape but is not a real time (2026-13-40 99:99) is skipped and named in `bad`
    as file:line, never fatal (Grok r1 F3)."""
    if not labels:
        return {}
    pat = heading_regex(labels)
    latest: dict[str, Heading] = {}
    for f in files:
        try:
            text = f.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):  # unreadable or not UTF-8: skip the file (Grok r2 F2)
            continue
        for n, line in enumerate(text.splitlines(), 1):
            m = pat.match(line)
            if not m:
                continue
            try:
                ts = datetime.strptime(m.group(1), _ww.STAMP_FMT)
            except ValueError:
                if bad is not None:
                    bad.append(f"{f.name}:{n}")
                continue
            if ts < since:
                continue
            lab = m.group(3)
            if lab not in latest or ts > latest[lab].ts:
                latest[lab] = Heading(ts, f.name, m.group(2))
    return latest


# A finished section (org ruling, swarm-120126 2026-12-01): its newest heading's title, after
# '<X>:', starts with DONE or close-out. A later word 'done' ("unit 2 done") does not count.
# Case matters for DONE (Fable 2171.F1): 'Done-when check' and 'done with unit 2' are live work.
FINISHED_RE = re.compile(r"^[^:]+:\s*(DONE\b|[Cc]lose-?out\b|CLOSE-?OUT\b)")


def finished_labels(latest: dict[str, Heading], sections: list[str], done: list[str]) -> list[str]:
    """Sections that are finished, in brief order: named by --done, or newest heading DONE/close-out."""
    return [s for s in sections
            if s in done or (s in latest and FINISHED_RE.match(latest[s].title))]


def classify(latest: dict[str, Heading], sections: list[str], live: set[str], org_labels: list[str],
             now: datetime, stale_min: float, org_stale_min: float) -> list[dict]:
    rows = []
    for lab in list(sections) + list(org_labels):
        is_org = lab in org_labels
        is_live = is_org or lab in live
        limit = org_stale_min if is_org else stale_min
        h = latest.get(lab)
        if h is None:
            rows.append({"label": lab, "flag": "STALE" if is_live else "idle-none", "ts": None,
                         "age_min": None, "file": None, "title": None, "limit_min": limit})
            continue
        age = (now - h.ts).total_seconds() / 60
        flag = ("STALE" if age >= limit else "ok") if is_live else "idle"
        rows.append({"label": lab, "flag": flag, "ts": h.ts.strftime(_ww.STAMP_FMT),
                     "age_min": age, "file": h.file, "title": h.title, "limit_min": limit})
    return rows


def capacity_last_row(path: Path) -> dict | None:
    """Last data row of a capacity tsv as {column: value}; None if missing or header-only. A row
    whose field count differs from the header's carries `_error` instead of being cut to fit
    (Fable coverage F4)."""
    try:
        lines = [l for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    except OSError:
        return None
    if len(lines) < 2:
        return None
    header, last = lines[0].split("\t"), lines[-1].split("\t")
    if len(last) != len(header):
        return {"_error": f"last row has {len(last)} fields, header has {len(header)}"}
    return dict(zip(header, last))


def capacity_note(path: Path) -> str:
    """Where the reprinted probe counts' population lives (Grok coverage 9.F2): the probe writes
    its count_report scope line to JSON and stderr, not to the tsv, so the watch cannot show it."""
    return f"from {path}; the counts' population is in the probe's scope line, not shown"


def suite_status(repo_root: Path) -> dict:
    """`suite_record.py status` as {rc, state, detail}. state: free (rc 0), held (rc 1 with a
    JSON answer saying held), lock not found (rc 2), else error (a crash also exits 1, and
    must not read as held; Fable r2 F3).

    The caller's environment is passed on minus GIT_* (Fable r2 F2): suite_record locates its
    lock through inbox_lock, which honours JOBSEARCH_LOCK_DIR, so a rebuilt environment would
    probe a different lock than the one `run` holds and print free while a suite runs."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["PYTHONIOENCODING"] = "utf-8"
    r = subprocess.run([sys.executable, str(Path(__file__).resolve().parent / "suite_record.py"), "status"],
                       capture_output=True, text=True, cwd=repo_root, env=env)
    try:
        detail = json.loads(r.stdout)
    except ValueError:
        detail = {"raw": r.stdout.strip()[:300], "stderr": r.stderr.strip()[:300]}
    answered = isinstance(detail, dict) and detail.get("status")
    if r.returncode == 0 and answered == "free":
        state = "free"
    elif r.returncode == 1 and answered == "held":
        state = "held"
    elif r.returncode == 2:
        state = "lock not found"
    else:
        state = "error"
    return {"rc": r.returncode, "state": state, "detail": detail}


HEAVY_SCRIPTS = ("mutation_check", "suite_record", "codex_verify")


def _ps_output() -> str | None:
    """ps text, or None when ps failed: an empty table from a failed ps must not read as 'no
    heavy process' (Fable 2171.F5)."""
    try:
        r = subprocess.run(["ps", "-axo", "pid=,etime=,command="], capture_output=True, text=True)
    except OSError:
        return None
    return r.stdout if r.returncode == 0 else None


def heavy_processes(ps_text: str, scripts: tuple = HEAVY_SCRIPTS) -> list[dict]:
    """Heavy jobs from `ps -axo pid=,etime=,command=` text: a process whose script (argv[0], after an optional
    `timeout N` and a python interpreter of any case) is one of HEAVY_SCRIPTS. A grep or an editor that only
    mentions the name is not one. Display only: whether the suite slot is held stays
    suite_record.py status's answer (brief rule 16)."""
    rows = []
    for line in ps_text.splitlines():
        parts = line.split(None, 2)
        if len(parts) < 3 or not parts[0].isdigit():
            continue
        argv = parts[2].split()
        kind, at = _script_kind(argv, scripts)
        if kind:
            rows.append({"pid": int(parts[0]), "etime": parts[1], "kind": kind, "command": parts[2],
                         "args": " ".join(argv[at:])})
    return rows


_PY_OPTS_WITH_VALUE = {"-W", "-X", "-Q"}


def _script_kind(argv: list[str], scripts: tuple) -> tuple[str | None, int]:
    """(the heavy script this argv runs or None, the index its args start at). Accepts a leading `timeout [opts] N`, `env
    [VAR=val ...]`, a python interpreter of any case (macOS framework Python is .../MacOS/Python),
    interpreter options (-X utf8, -W ignore, -I, -u, ...) and `-m [pkg.]<script>`. Without them a
    job started as 'python3 -X utf8 tools/mutation_check.py' ran unseen and --closeout said OK
    (Fable P0-only round 2, F2). capacity_probe.classify_argv walks the same options; one shared
    classifier is the parked source fix."""
    i = 0
    if i < len(argv) and Path(argv[i]).name == "timeout":
        i += 1
        while i < len(argv) and argv[i].startswith("-"):
            i += 2 if argv[i] in ("-k", "-s") else 1
        i += 1  # the duration
    if i < len(argv) and Path(argv[i]).name == "env":
        i += 1
        while i < len(argv) and ("=" in argv[i] or argv[i].startswith("-")):
            i += 1
    if i < len(argv) and Path(argv[i]).name.lower().startswith("python"):
        i += 1
        while i < len(argv):
            a = argv[i]
            if a.startswith("-m") and not a.startswith("--"):
                # `-m mod` or the attached form `-mmod` (org R8, as capacity_probe.classify_argv)
                mod = (a[2:] or (argv[i + 1] if i + 1 < len(argv) else "")).rsplit(".", 1)[-1]
                return (mod, i) if mod in scripts else (None, 0)
            if a == "-c":
                return None, 0
            if a in _PY_OPTS_WITH_VALUE:
                i += 2
                continue
            if a.startswith("-"):
                i += 1
                continue
            break
    if i >= len(argv):
        return None, 0
    name = Path(argv[i]).name
    return next((k for k in scripts if name == f"{k}.py"), None), i


CLOSEOUT_SCRIPTS = HEAVY_SCRIPTS + ("capacity_probe",)
_RUN_SUFFIX_RE = re.compile(r"(\d{4})\d{2}([a-z]?)$")


def default_lessons_path(run_dir: Path) -> Path:
    """output/swarm-120126 -> output/lessons-1201/lessons.jsonl (swarm_lessons_write's --swarm takes
    the 4-digit folder suffix plus an optional letter: 112926b -> 1129b)."""
    m = _RUN_SUFFIX_RE.search(run_dir.name)
    suffix = (m.group(1) + m.group(2)) if m else run_dir.name
    return run_dir.parent / f"lessons-{suffix}" / "lessons.jsonl"


def closeout(run_dir: Path, lessons: Path, sessions: list[str], ps_text: str | None,
             suite_state: str = "free") -> dict:
    """The brief's close-out steps per session: (1) at least one lessons row whose session field is
    exactly the key, (2) saved/<key>/README.md exists; and (3) for the run, no capacity_probe,
    mutation_check, suite_record or codex_verify process left (ps cannot say whose, so any one
    fails the close-out), a failed ps fails it too (Fable 2171.F5), and the suite lock must be
    free, since a suite's pytest can outlive suite_record.py while holding it (2171.F3).
    Rule 18's /lessons-learned file, <lessons dir>/<key>.md, is reported as INFO only and never
    fails the run (org ruling on 2171.F4): the jsonl row is the record a script reads."""
    counts: dict[str, int] = {}
    try:
        for line in lessons.read_text(encoding="utf-8").splitlines():
            try:
                s = json.loads(line).get("session")
            except (ValueError, AttributeError):
                continue
            counts[s] = counts.get(s, 0) + 1
    except OSError:
        pass
    rows = []
    for spec in sessions:
        # KEY or KEY=ALIAS[,ALIAS...]: rows and saved folders written under an old-form key count
        # for the session without editing the append-only lessons file (swarm-120126 L7 U8).
        key, _, al = spec.partition("=")
        aliases = [x for x in al.split(",") if x]
        names = [key] + aliases
        n = sum(counts.get(k, 0) for k in names)
        readme = any((run_dir / "saved" / k / "README.md").is_file() for k in names)
        row = {"session": key}
        if aliases:
            row["aliases"] = aliases
        row.update({"lessons": n, "saved_readme": readme, "ok": n >= 1 and readme})
        if not any((lessons.parent / f"{k}.md").is_file() for k in names):
            row["info"] = f"has no /lessons-learned file {lessons.parent / (key + '.md')}"
        rows.append(row)
    if ps_text is None:
        left = ["ps failed"]
    else:
        left = [f"{r['pid']} {r['kind']}" for r in heavy_processes(ps_text, CLOSEOUT_SCRIPTS)]
    return {"lessons_file": str(lessons), "sessions": rows, "processes_left": left,
            "suite_lock": suite_state,
            "ok": all(r["ok"] for r in rows) and not left and suite_state == "free"}


def write_heartbeat(paths: list[Path], org_id: str) -> list[str]:
    """Write '<YYYY-MM-DD HH:MM:SS TZ> <org_id>' to each path (the line the standby reads; its age
    decides a takeover). The stamp is the real clock, never --now. Each file is replaced
    atomically (temp file in the same folder, then os.replace), so a reader never sees half a
    line. Returns the paths that could not be written."""
    line = f"{datetime.now().astimezone().strftime('%Y-%m-%d %H:%M:%S %Z')} {org_id}\n"
    failed = []
    for p in paths:
        tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")
        try:
            tmp.write_text(line, encoding="utf-8")
            os.replace(tmp, p)
        except OSError:
            failed.append(str(p))
            try:
                tmp.unlink()
            except OSError:
                pass
    return failed


def text_lines(rows, finished, show_all, suite, procs, cap_path, cap, bad, since, now,
               ps_failed: bool = False) -> list[str]:
    """The tick's text view: printed to stdout, and the body of --write-state."""
    out = []
    for r in rows:
        if r["ts"] is None:
            out.append(f"{r['label']:7} NONE {'':>11} {r['flag']}")
        else:
            out.append(f"{r['label']:7} {r['ts'][11:]} {r['age_min']:5.0f} min {r['flag']:9} {r['file']}  "
                       f"{r['title'][:70]}")
    if finished and not show_all:
        out.append("finished (hidden, --all shows): " + " ".join(finished))
    if suite is not None:
        out.append(f"suite: rc {suite['rc']} ({suite['state']}) {json.dumps(suite['detail'])[:160]}")
    if ps_failed:
        out.append("proc: ps failed")
    elif procs is not None:
        for pr in procs:
            out.append(f"proc: {pr['pid']} {pr['kind']} {pr['etime']}  {pr['args'][:110]}")
        if not procs:
            out.append("proc: none of " + ", ".join(HEAVY_SCRIPTS))
    if cap_path:
        if not cap:
            out.append(f"capacity: no data row in {cap_path}")
        elif "_error" in cap:
            out.append(f"capacity: {cap['_error']} ({cap_path})")
        else:
            out.append("capacity: " + "\t".join(cap.values()) + f" ({capacity_note(cap_path)})")
    if bad:
        out.append(f"bad heading stamps (skipped): {', '.join(bad)}")
    out.append(f"since {since:%Y-%m-%d %H:%M}  now {now:%Y-%m-%d %H:%M:%S}")
    return out


STATE_BANNER = ("<!-- GENERATED by tools/swarm_watch.py --write-state on every org tick; do not edit. "
                "The org's own notes live in org-state.md, which this tool never writes. -->")


def write_state(path: Path, lines: list[str]) -> str | None:
    """Replace `path` atomically with the banner, a heading and the tick's text view in a code
    block. Returns an error string, or None when written."""
    body = "\n".join([STATE_BANNER, "", "# Org watch", "", "```", *lines, "```", ""])
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(body, encoding="utf-8")
        os.replace(tmp, path)
    except OSError as e:
        try:
            tmp.unlink()
        except OSError:
            pass
        return f"{path}: {e.strerror or e}"
    return None


def main_checkout() -> Path:
    """The main checkout (data/ lives there, not in a worktree), from vault_paths.main_checkout:
    the one definition (test_main_checkout_single_source), a file read with no git subprocess."""
    return _vp.main_checkout(Path(__file__).resolve().parent.parent)


def _time(s: str) -> datetime:
    try:
        return datetime.strptime(s, _ww.STAMP_FMT)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected 'YYYY-MM-DD HH:MM', got {s!r}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--brief", required=True, type=Path, help="run brief; labels from its ### S<n>: headings")
    ap.add_argument("--since", required=True, type=_time,
                    help="run start 'YYYY-MM-DD HH:MM'; earlier headings do not count")
    ap.add_argument("--live", nargs="+", default=None,
                    help="live section ids, at least one (omit the flag for every section)")
    ap.add_argument("--org", action="append", default=[], help="org label, e.g. 'ORG 9f' (always live)")
    ap.add_argument("--stale-min", type=float, default=30.0)
    ap.add_argument("--org-stale-min", type=float, default=45.0)
    ap.add_argument("--workstreams", type=Path, default=None, help="default: <main checkout>/data/workstreams")
    ap.add_argument("--capacity", type=Path, default=None, help="capacity tsv; its last row is shown")
    ap.add_argument("--no-suite", action="store_true", help="skip the suite_record.py status call")
    ap.add_argument("--now", type=_time, default=None, help=argparse.SUPPRESS)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--done", nargs="+", default=[],
                    help="sections the org has closed, whatever their newest heading says")
    ap.add_argument("--all", action="store_true", help="show finished sections too (flag 'done')")
    ap.add_argument("--processes", action="store_true",
                    help="list running mutation_check / suite_record / codex_verify processes (display only)")
    ap.add_argument("--write-state", type=Path, default=None,
                    help="write the tick's text view to this generated file (never org-state.md)")
    ap.add_argument("--closeout", nargs="+", default=None, metavar="SESSION-REF",
                    help="check the close-out steps for these session keys (lessons row, saved README, no heavy process); "
                         "KEY=ALIAS,ALIAS also counts rows and saved folders under old-form keys")
    ap.add_argument("--lessons", type=Path, default=None,
                    help="lessons.jsonl for --closeout (default: from the brief's run folder name)")
    ap.add_argument("--heartbeat", action="append", type=Path, default=[],
                    help="write the org heartbeat line here (repeatable); needs --org-id")
    ap.add_argument("--org-id", default=None,
                    help="text after the stamp in the heartbeat, e.g. 'proj-org [abc123] ORG <run>'")
    a = ap.parse_args(argv)
    # casefold: APFS is case-insensitive, so Org-State.md IS org-state.md (Fable 2171.F9)
    if a.write_state is not None and a.write_state.name.casefold() == "org-state.md":
        ap.error("--write-state never writes org-state.md (the org's own notes); use org-watch.md")
    # A heartbeat path is replaced whole each tick; org-state.md is the org's own notes (2.F1).
    if any(p.name.casefold() == "org-state.md" for p in a.heartbeat):
        ap.error("--heartbeat never writes org-state.md (the org's own notes); use org-heartbeat.txt")
    if a.heartbeat and not a.org_id:
        ap.error("--heartbeat needs --org-id (the session the standby would take over from)")

    try:
        sections = section_labels(a.brief.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as e:
        ap.error(f"cannot read brief: {e}")
    if not sections:
        ap.error(f"no sections in the '## Sections' block of {a.brief}")
    live = set(sections if a.live is None else a.live)
    unknown = sorted(live - set(sections))
    if unknown:
        ap.error(f"--live names labels not in the brief: {', '.join(unknown)}")
    unknown_done = sorted(set(a.done) - set(sections))
    if unknown_done:
        ap.error(f"--done names labels not in the brief: {', '.join(unknown_done)}")

    # The heartbeat goes first: it says the org's tick ran, whatever the watch then finds.
    hb_failed = write_heartbeat(a.heartbeat, a.org_id) if a.heartbeat else []

    root = main_checkout()
    wsdir = a.workstreams or root / "data" / "workstreams"
    if not wsdir.is_dir():  # a file or a missing path read as "no headings": every section STALE (Grok r2 F1)
        ap.error(f"--workstreams is not a directory: {wsdir}")
    now = a.now or datetime.now()
    bad: list[str] = []
    latest = latest_headings(sorted(wsdir.glob("*.md")), sections + a.org, a.since, bad=bad)
    finished = finished_labels(latest, sections, a.done)
    rows = classify(latest, sections, live - set(finished), a.org, now, a.stale_min, a.org_stale_min)
    for r in rows:
        if r["label"] in finished:
            r["flag"] = "done"
    if not a.all:
        rows = [r for r in rows if r["label"] not in finished]
    suite = None if a.no_suite else suite_status(root)
    cap = capacity_last_row(a.capacity) if a.capacity else None
    stale = any(r["flag"] == "STALE" for r in rows)
    ps_text = _ps_output() if (a.processes or a.closeout) else ""
    procs = heavy_processes(ps_text) if (a.processes and ps_text is not None) else None
    co = None
    if a.closeout:
        run_dir = a.brief.resolve().parent
        lock = (suite if suite is not None else suite_status(root))["state"]
        co = closeout(run_dir, a.lessons or default_lessons_path(run_dir), a.closeout, ps_text, lock)

    if a.json:
        print(json.dumps({"now": now.strftime("%Y-%m-%d %H:%M:%S"), "since": a.since.strftime(_ww.STAMP_FMT),
                          "workstreams": str(wsdir), "stale": stale, "labels": rows, "finished": finished, "suite": suite,
                          "bad_headings": bad, "processes": procs, "closeout": co, "capacity": cap, "capacity_file": str(a.capacity) if a.capacity else None,
                          "capacity_note": capacity_note(a.capacity) if a.capacity else None}, indent=1))
    lines = text_lines(rows, finished, a.all, suite, procs, a.capacity, cap, bad, a.since, now,
                       ps_failed=a.processes and ps_text is None)
    if co is not None:
        for r in co["sessions"]:
            lines.append(f"closeout: {r['session']} lessons {r['lessons']} readme "
                         f"{'yes' if r['saved_readme'] else 'NO'} {'ok' if r['ok'] else 'FAIL'}")
        for r in co["sessions"]:
            if r.get("info"):
                lines.append(f"closeout: INFO {r['session']} {r['info']} (rule 18; does not fail)")
        if co["processes_left"]:
            lines.append("closeout: processes left: " + ", ".join(co["processes_left"]))
        if co["suite_lock"] != "free":
            lines.append(f"closeout: suite lock {co['suite_lock']}")
        lines.append(f"closeout: {'OK' if co['ok'] else 'FAIL'} (lessons from {co['lessons_file']})")
    if not a.json:
        print("\n".join(lines))
    state_failed = write_state(a.write_state, lines) if a.write_state else None
    if state_failed:
        print(f"state not written: {state_failed}", file=sys.stderr)
        return 2
    if hb_failed:
        print("heartbeat not written: " + ", ".join(hb_failed), file=sys.stderr)
        return 2
    return 1 if stale or (co is not None and not co["ok"]) else 0


if __name__ == "__main__":
    sys.exit(main())
