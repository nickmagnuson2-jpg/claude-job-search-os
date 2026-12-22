#!/usr/bin/env python3
"""nightly_run.py -- the nightly applications run as commands, not org hand work.

WHY (swarm 120926b S5, 2026-12-09). On the first by-hand run the org relayed rulings by
message, wrote SPINES.md by hand, chased a stale section by hand, and carried the owner's CV
calls and apply confirmations by message, while parked sessions spent their time on check-in
calls (output/swarm-120926a/run-evidence.md:92-100). Each of those is a
subcommand here, and this file is the ONE writer of the files they touch:

    RUN/RULINGS.md, output/nightly-applications/STANDING-RULINGS.md   ruling add|supersede
    RUN/roles/<key>/state.json                                       state, spine
    RUN/SPINES.md                                                    spines, spine
    RUN/prompts/ORG-cron-current.txt -> ORG-cron-night.txt           end (last night section)

Readers: the night workers (`rulings`, `check-brief`, `state`, `get`, `next`), the org
(`status`, `end`, `preflight`, `evening`), the owner (SPINES.md each morning).

Subcommands (all take --root, the repo checkout whose output/ holds the run; default the main
checkout):
  ruling add|supersede (--run DIR | --standing) (--text T | --text-file F) [--tag T] [--id RN]
  rulings [--run DIR] [--tag T] [--json]          exit 1 when no live standing ruling exists
  check-brief PATH [--no-warm-path] [--s4-landed D] [--s5-landed D] [--date D] [--json]
  check-brief --print-format [...same date flags]
  state --run DIR --role KEY --step STEP [--route R] [--section SN|LN]
        [--text T | --text-file F] [--decision D] [--final] [--reason T | --reason-file F]
        [--brief PATH] [--generated] [check-brief date flags]
  get --run DIR --role KEY [--step STEP] [--json]  exit 0 recorded, 3 not recorded, 4 unreadable
  next --run DIR --role KEY [--json]
  spine --run DIR --role KEY (--text T | --text-file F | --generated)
                                                   stores the owner's words, rebuilds SPINES.md
      Text reaches a GENERATED command only by file, never typed into it (swarm 121326 S8):
      `--generated` takes no value and reads the step's own generated file (generated_path:
      roles/KEY/text/STEP.txt, the stopped reason, or brief.md), checked like any generated
      path; the session writes that file with its file-writing tool first. A missing or blank
      file is refused and changes nothing; a recorded file is renamed so it cannot be reused.
      `--text T` stays for the org's hand-typed rulings and records.
  fetch-posting --run DIR --role KEY             reads a board posting by script: the exact
      record to text/liveness.txt (evidence, source posting) and a cleaned posting.md to read
      (finds the posting by its id; exit 3 gone = board read cleanly, posting not on it; exit 4 cannot tell; never rewrites a recorded liveness)
  spines --run DIR
  status --run DIR [--log FILE] [--since ISO] [--json]   exit 1 when anything is STALE;
      reads only the running phase's brief (morning.md once ORG-cron-night.txt exists)
  end --run DIR --section SN|LN [--log FILE]
  preflight --brief PATH --org NAME
  evening --date D --brief PATH --org NAME [--morning PATH] [--rows-file PATH]
      runs only the reviews the ledger lacks for the current text; dispositioned findings
      do not block, so a rerun after the org dispositions prints the launch line

ONE DEFINITION. The Outreach Brief format (BRIEF_FORMAT), the role steps (STEPS) and who records
each step (RECORDERS) are constants here. record_command, wait_command and stop_command build the
commands of a step; nightly_brief.py fills them into the night brief, morning.md and the worker
files, so the template holds no typed copy of one.
The launch gates are launch_swarm.brief_check (imported), staleness is swarm_watch.classify
(imported, stale_min 55 = 30 minutes plus 25 for crons that fired up to 22 minutes late,
run-evidence.md:72), the review command is launch_swarm.review_command, and the apply-rows
document is validated by S3's role_decision_write.validate_apply_rows (lazy import).
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
REPO_ROOT = TOOLS.parent
sys.path.insert(0, str(TOOLS))   # so `import tools.nightly_run` finds its siblings too

import count_report  # noqa: E402  (counts printed here state their population)
import outside_text  # noqa: E402  (cleaning text a model reads; one copy, never duplicated here)

# ---------------------------------------------------------------- constants (one definition)

STEPS = ("liveness", "research", "contacts", "brief", "spine", "cv", "cv-calls", "applied",
         "pipeline", "draft")
OUTREACH_SKIPS = ("cv", "cv-calls", "applied", "pipeline")      # org ruling 17:11
# Who records each step, and what its command needs. `by`: the night worker, the morning session,
# the owner (he gives the words, the org types them in) or the org. On the outreach route the
# morning session records the worker's steps (recorder). `words`: whose text the command carries,
# None when it needs none. `brief`: the command carries a brief path.
RECORDERS = {
    "liveness": dict(by="worker", words="worker", brief=False),
    "research": dict(by="worker", words=None, brief=False),
    "contacts": dict(by="worker", words=None, brief=False),
    "brief": dict(by="worker", words=None, brief=True),
    "spine": dict(by="owner", words="owner", brief=False),
    "cv": dict(by="session", words="session", brief=False),
    "cv-calls": dict(by="owner", words="owner", brief=False),
    "applied": dict(by="owner", words="owner", brief=False),
    "pipeline": dict(by="org", words="org", brief=False),
    "draft": dict(by="session", words=None, brief=False),
}
if set(RECORDERS) != set(STEPS):
    raise ImportError(f"nightly_run.RECORDERS and STEPS differ on {sorted(set(RECORDERS) ^ set(STEPS))}: "
                      f"each step needs one row saying who records it")
# owner's words, verbatim (cv-calls has its own check: it may close with none)
TEXT_STEPS = tuple(s for s in STEPS if RECORDERS[s]["words"] == "owner" and s != "cv-calls")
WORKER_STEPS = {s for s in STEPS if RECORDERS[s]["by"] in ("worker", "session")}   # can go stale
# Text reaches a generated command only by file (swarm 121326 S8): the command names a generated
# path under roles/<role>/text/, the session writes the text there with its file-writing tool (or
# fetch-posting writes it), and the command reads it. No text is ever typed into a command.
TEXT_DIR = "text"
SOURCE_SUFFIX = ".source"          # beside a text file: who wrote it (fetch-posting writes "posting")
RUN_PATH_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]*$")
# Public ATS boards ats_board.py reads, by posting URL. The board name is held to
# [A-Za-z0-9_.-]+ and must end the path segment; any other URL is on no board (DESIGN-2 hole 2).
ATS_URL_RES = (
    ("ashby", re.compile(r"^https?://jobs\.ashbyhq\.com/([A-Za-z0-9_.-]+)(?:[/?#]|$)", re.I)),
    ("greenhouse", re.compile(r"^https?://(?:job-)?boards\.greenhouse\.io/([A-Za-z0-9_.-]+)(?:[/?#]|$)", re.I)),
    ("lever", re.compile(r"^https?://jobs\.lever\.co/([A-Za-z0-9_.-]+)(?:[/?#]|$)", re.I)),
)
# A Greenhouse embed link names its board in for=, not in the path (Q153, review 2726.F1).
GREENHOUSE_EMBED_FOR_RE = re.compile(r"[?&]for=([A-Za-z0-9_-]+)(?:[&#]|$)")
ROUTES = ("apply", "outreach")
PHASES = {"S": "night", "L": "morning"}
PHASE_DONE_STEP = {"night": "brief", "morning": "done"}         # morning: next_step's own "done"
ROLE_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
SECTION_RE = re.compile(r"^([SL])(\d+)$")
TAG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
STATE_FILE = "state.json"
ROLES_DIR = "roles"
RULINGS_FILE = "RULINGS.md"
SPINES_FILE = "SPINES.md"
STANDING_REL = Path("output") / "nightly-applications" / "STANDING-RULINGS.md"
ROWS_REL = Path("output") / "nightly-applications"
ORG_CRON_CURRENT = "ORG-cron-current.txt"
ORG_CRON_NIGHT = "ORG-cron-night.txt"
STALE_MIN = 30 + 25
STAMP = "%Y-%m-%d %H:%M"
S3_BRANCH = "daily-table-1209"

# The Outreach Brief format. `show` is what a worker sees; `rule` is the one-line content rule;
# `group` decides when it is required (core always; warm from S4's landing; post from S5's).
BRIEF_FORMAT = [
    dict(key="gate", group="core", show="## Gate ...",
         rule="a heading with the word Gate above `## 1.`: the questions for Nick, numbered"),
    dict(key="warm path", group="warm", show="## Warm path",
         rule="after the Gate, before `## 1.`: warm_path.py's text output verbatim "
              "(a 'Warm path for ...' line and a 'scope: ' line)"),
    dict(key="item 1", group="core", show="## 1. Company", rule="what changed recently, dated"),
    dict(key="item 2", group="core", show="## 2. Role", rule="the JD lines that matter, verbatim"),
    dict(key="item 3", group="core", show="## 3. Recipient", rule="verified facts only, each sourced"),
    dict(key="item 4", group="core", show="## 4. What Nick would bring",
         rule="candidate proofs, each with its source line"),
    dict(key="item 5", group="core", show="## 5. Positioning",
         rule="one sentence for Nick to accept or replace"),
    dict(key="item 6", group="core", show="## 6. ... hooks", rule="cited hooks, Nick picks one"),
    dict(key="item 7", group="core", show="## 7. Hard don'ts", rule="what the message must not do"),
    dict(key="item 8", group="core", show="## 8. Record line", rule="the outreach log line"),
    dict(key="spine needed", group="core", show="## Spine needed",
         rule="four numbered items: 1. **Organizing claim** 2. **Hook** 3. **Proofs and order** 4. **Ask**"),
    dict(key="history", group="post", show="## History with the company",
         rule="after Spine needed: pipeline row, networking entries, earlier briefs with recipients "
              "and dates, open to-dos ('none found' is valid)"),
    dict(key="background", group="post", show="## Background",
         rule="after Spine needed: about 8 lines (company, what changed, the role in the JD's words, "
              "the recipient's post with URL and date, sourced proofs, hooks lettered)"),
    dict(key="alternate recipients", group="post", show="## Alternate recipients",
         rule="after Spine needed: every earlier brief for the company, one line each "
              "(name, title, brief path, date)"),
]
ITEM_KEYWORDS = {1: r"company", 2: r"role", 3: r"recipient", 4: r"what nick would bring",
                 5: r"positioning", 6: r"hook", 7: r"hard don.?t", 8: r"record line"}
SPINE_ITEMS = ("Organizing claim", "Hook", "Proofs and order", "Ask")
POST_HEADINGS = {"history": "## History with the company", "background": "## Background",
                 "alternate recipients": "## Alternate recipients"}


class Refused(Exception):
    """A refusal with its exit code: 1 refused, 2 usage, 3 not recorded, 4 unreadable."""

    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


def _now() -> datetime:
    """Local time, offset-aware (tests replace it)."""
    return datetime.now().astimezone()


def _naive(dt: datetime) -> datetime:
    return dt.astimezone().replace(tzinfo=None) if dt.tzinfo else dt


def default_root() -> Path:
    import vault_paths
    return Path(vault_paths.main_checkout(REPO_ROOT))


# ---------------------------------------------------------------- file helpers

@contextlib.contextmanager
def _locked(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(str(path) + ".lock", "a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)    # released when fh closes
        yield


def _write_atomic(path: Path, text: str) -> None:
    """Callers hold _locked(path), which made the parent folder."""
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _run_dir(run) -> Path:
    p = Path(run)
    if not p.is_dir():
        raise Refused(2, f"run folder {p} does not exist")
    return p


def _parse_date(s: str | None, flag: str) -> date | None:
    if s is None:
        return None
    try:
        return date.fromisoformat(s)
    except ValueError:
        raise Refused(2, f"{flag} {s!r} is not a date (YYYY-MM-DD)")


# ---------------------------------------------------------------- rulings

RULING_LINE_RE = re.compile(
    r"^- R(\d+) \| (live|superseded by R\d+ \d{4}-\d\d-\d\d \d\d:\d\d) \| "
    r"(\d{4}-\d\d-\d\d \d\d:\d\d) \| ([a-z0-9][a-z0-9-]*|-) \| (.+)$")
PATH_TOKEN_RE = re.compile(
    r"(?<![\w/.:~-])((?:[\w.-]+/)+(?:[\w.-]+\.[A-Za-z][A-Za-z0-9]{0,7})?)(?::(\d+)(?:-(\d+))?)?(?![\w/])")


def read_rulings(path: Path) -> list:
    """Every ruling in a rulings file, superseded ones included. A line that starts '- ' and is
    not a ruling line means the file was edited by hand: Refused(4)."""
    rows = []
    if not Path(path).is_file():
        return rows
    for n, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.startswith("- "):
            continue
        m = RULING_LINE_RE.match(line)
        if not m:
            raise Refused(4, f"{path}:{n} is unreadable (not written by nightly_run.py): {line[:80]}")
        rows.append({"id": f"R{m.group(1)}", "n": int(m.group(1)), "status": m.group(2),
                     "recorded_at": m.group(3), "tag": None if m.group(4) == "-" else m.group(4),
                     "text": m.group(5)})
    return rows


def _render_rulings(scope: str, rows: list) -> str:
    out = [f"# Rulings ({scope})", "",
           "Written only by tools/nightly_run.py (`ruling add`, `ruling supersede`); read with "
           "`nightly_run.py rulings`. A superseded ruling stays here, marked; none is deleted.", ""]
    for r in rows:
        out.append(f"- {r['id']} | {r['status']} | {r['recorded_at']} | {r['tag'] or '-'} | {r['text']}")
    return "\n".join(out) + "\n"


def path_problems(text: str, root: Path) -> list:
    """Each repo path the text names that does not exist, or names a line past the file's end."""
    probs = []
    for m in PATH_TOKEN_RE.finditer(text):
        rel, a, b = m.group(1), m.group(2), m.group(3)
        p = Path(root) / rel
        last = int(b or a or 0)
        if not p.exists():
            probs.append(f"{rel} does not exist under {root}")
        elif last and p.is_file():
            lines = len(p.read_text(encoding="utf-8", errors="replace").splitlines())
            if last > lines:
                probs.append(f"{rel}:{last} does not exist ({rel} has {lines} lines)")
    return probs


def _rulings_target(args, root: Path) -> tuple[Path, str]:
    if args.standing:
        return Path(args.standing_file) if args.standing_file else root / STANDING_REL, "standing"
    return _run_dir(args.run) / RULINGS_FILE, f"run {Path(args.run).name}"


def _check_text(text: str) -> None:
    if not text.strip():
        raise Refused(2, "--text is empty")
    if "\n" in text or "\r" in text:
        raise Refused(2, "--text must be one line (one ruling per line)")


def cmd_ruling(args, root: Path) -> int:
    if args.text_file is not None:            # the generated form; --text stays for the org's typed rulings
        args.text = read_text_file(args.text_file)
        if "\n" in args.text or "\r" in args.text:
            raise Refused(1, f"{args.text_file} holds a line break: one ruling per line, so write one "
                             "ruling per file")
    _check_text(args.text)
    if args.tag is not None and not TAG_RE.match(args.tag):
        raise Refused(2, f"--tag {args.tag!r} must be lowercase letters, digits and hyphens")
    path, scope = _rulings_target(args, root)
    probs = path_problems(args.text, root)
    if probs:
        raise Refused(1, "ruling refused: " + "; ".join(probs))
    stamp = _now().strftime(STAMP)
    with _locked(path):
        rows = read_rulings(path)
        new_id = f"R{max([r['n'] for r in rows], default=0) + 1}"
        if args.action == "supersede":
            old = next((r for r in rows if r["id"] == args.id), None)
            if old is None:
                raise Refused(1, f"no ruling {args.id} in {path}")
            if old["status"] != "live":
                raise Refused(1, f"{args.id} is already {old['status']}")
            old["status"] = f"superseded by {new_id} {stamp}"
        rows.append({"id": new_id, "n": int(new_id[1:]), "status": "live", "recorded_at": stamp,
                     "tag": args.tag, "text": args.text})
        _write_atomic(path, _render_rulings(scope, rows))
    print(json.dumps({"file": str(path), "id": new_id, "superseded": args.id if args.action == "supersede"
                      else None}))
    return 0


def live_rulings(args_run, standing_file: Path, tag: str | None = None) -> list:
    """Live standing rulings, then the run's own; Refused(1) when no standing ruling is live."""
    standing = [dict(r, scope="standing") for r in read_rulings(standing_file) if r["status"] == "live"]
    if not standing:
        why = "file missing" if not standing_file.is_file() else "no live ruling in the file"
        raise Refused(1, f"no standing rulings: {standing_file} ({why}); a brief is never generated "
                         f"from an empty rulings set. Write them with `nightly_run.py ruling add --standing`")
    run_rows = []
    if args_run is not None:
        run_rows = [dict(r, scope="run") for r in read_rulings(_run_dir(args_run) / RULINGS_FILE)
                    if r["status"] == "live"]
    rows = standing + run_rows
    if tag is not None:
        rows = [r for r in rows if r["tag"] == tag]
    return [{"ref": f"{r['scope']}:{r['id']}", "scope": r["scope"], "id": r["id"], "tag": r["tag"],
             "text": r["text"], "recorded_at": r["recorded_at"]} for r in rows]


def cmd_rulings(args, root: Path) -> int:
    standing = Path(args.standing_file) if args.standing_file else root / STANDING_REL
    rows = live_rulings(args.run, standing, args.tag)
    if args.json:
        print(json.dumps({"standing_file": str(standing), "run": str(args.run) if args.run else None,
                          "rulings": rows}, indent=1))
    else:
        for r in rows:
            print(f"- {r['ref']}{' [' + r['tag'] + ']' if r['tag'] else ''}: {r['text']}")
    return 0


# ---------------------------------------------------------------- check-brief

def _headings(text: str) -> list:
    """(line index, heading line) for every '## ' heading."""
    return [(i, ln) for i, ln in enumerate(text.splitlines()) if ln.startswith("## ")]


def _section_body(text: str, heading_prefix: str) -> str | None:
    """The body under the first heading starting with heading_prefix, up to the next '## ',
    with only leading and trailing blank lines removed (spaces kept)."""
    lines = text.splitlines(keepends=True)
    for i, ln in enumerate(lines):
        if ln.startswith(heading_prefix):
            body = []
            for nxt in lines[i + 1:]:
                if nxt.startswith("## "):
                    break
                body.append(nxt)
            return "".join(body).strip("\n")
    return None


def _gate_index(heads: list) -> int | None:
    return next((i for i, h in heads if re.search(r"\bGate\b", h)), None)


def check_brief(text: str, warm_path: bool = True, post_spine: bool = True) -> list:
    """Every missing or misplaced part of BRIEF_FORMAT, as [{key, heading, message}], in format order."""
    heads = _headings(text)
    first_item = next((i for i, h in heads if re.match(r"^## 1\.", h)), None)
    limit = first_item if first_item is not None else float("inf")
    gate = next((i for i, h in heads if re.search(r"\bGate\b", h) and i < limit), None)
    spine = next((i for i, h in heads if h.startswith("## Spine needed")), None)
    problems = []

    def miss(key, message):
        req = next(r for r in BRIEF_FORMAT if r["key"] == key)
        problems.append({"key": key, "heading": req["show"], "message": message})

    for req in BRIEF_FORMAT:
        key = req["key"]
        if req["group"] == "warm" and not warm_path or req["group"] == "post" and not post_spine:
            continue
        if key == "gate":
            if gate is None:
                where = "anywhere" if _gate_index(heads) is None else "above `## 1.`"
                miss(key, f"no Gate heading {where}; the Gate questions open the brief")
        elif key == "warm path":
            w = next((i for i, h in heads if h.startswith("## Warm path")), None)
            body = _section_body(text, "## Warm path") or ""
            lines = body.splitlines()
            if w is None:
                miss(key, "no `## Warm path` heading (S4's warm_path.py output)")
            elif not (w < limit and (gate is None or w > gate)):
                miss(key, "`## Warm path` must sit after the Gate and before `## 1.`")
            elif not any(ln.startswith("Warm path for ") for ln in lines) \
                    or not any(ln.startswith("scope: ") for ln in lines):
                miss(key, "`## Warm path` lacks warm_path.py's 'Warm path for ...' or 'scope: ' line")
        elif key.startswith("item "):
            n = int(key.split()[1])
            h = next((h for _, h in heads if re.match(rf"^## {n}\. ", h)), None)
            if h is None:
                miss(key, f"no `## {n}.` heading ({req['show']})")
            elif not re.search(ITEM_KEYWORDS[n], h[len(f"## {n}. "):], re.I):
                miss(key, f"`{h.strip()}` is not {req['show']}")
        elif key == "spine needed":
            body = _section_body(text, "## Spine needed")
            if body is None:
                miss(key, "no `## Spine needed` heading with the four spine items")
            else:
                lines = body.splitlines()
                absent = [f"{k}. **{lab}" for k, lab in enumerate(SPINE_ITEMS, 1)
                          if not any(ln.startswith(f"{k}. **{lab}") for ln in lines)]
                if absent:
                    miss(key, "`## Spine needed` lacks " + ", ".join(absent))
        else:
            heading = POST_HEADINGS[key]
            h = next((i for i, hh in heads if hh.startswith(heading)), None)
            if h is None:
                miss(key, f"no `{heading}` heading")
            elif spine is not None and h < spine:
                miss(key, f"`{heading}` must come after `## Spine needed`")
    return problems


def check_brief_file(path, warm_path: bool = True, post_spine: bool = True) -> list:
    return check_brief(Path(path).read_text(encoding="utf-8"), warm_path=warm_path, post_spine=post_spine)


BRIEF_DATE_RE = re.compile(r"^(\d\d)(\d\d)(\d\d)-")


def brief_date(path: Path | None, override: str | None) -> date | None:
    if override:
        return _parse_date(override, "--date")
    m = BRIEF_DATE_RE.match(path.name) if path is not None else None
    if not m:
        return None
    try:
        return date(2000 + int(m.group(3)), int(m.group(1)), int(m.group(2)))
    except ValueError:
        return None


def requirements(bdate: date | None, no_warm_path: bool, s4: str | None, s5: str | None) -> dict:
    """Which optional groups a brief of this date must carry. Waivers rest only on the explicit
    landing dates (org ruling 2703.F3): nothing is inferred."""
    s4d, s5d = _parse_date(s4, "--s4-landed"), _parse_date(s5, "--s5-landed")
    post = True
    if s5d is not None:
        if bdate is None:
            raise Refused(2, "--s5-landed needs the brief's date: an MMDDYY- file name or --date")
        post = not (bdate < s5d)
    warm = True
    if no_warm_path:
        if s4d is None:
            raise Refused(2, "--no-warm-path needs --s4-landed DATE (it waives only a brief dated before S4 landed)")
        if bdate is None:
            raise Refused(2, "--no-warm-path needs the brief's date: an MMDDYY- file name or --date")
        if not bdate < s4d:
            raise Refused(2, f"--no-warm-path refused: the brief is dated {bdate}, not before S4 landed ({s4d})")
        warm = False
    return {"warm_path": warm, "post_spine": post}


def cmd_check_brief(args, root: Path) -> int:
    if args.print_format:
        bdate = brief_date(None, args.date)
        if bdate is None and (args.s5_landed or args.no_warm_path):
            raise Refused(2, "--print-format with a landing date needs --date")
        req = requirements(bdate, args.no_warm_path, args.s4_landed, args.s5_landed) if bdate else \
            {"warm_path": True, "post_spine": True}
        shown = [r for r in BRIEF_FORMAT if not (r["group"] == "warm" and not req["warm_path"]
                                                or r["group"] == "post" and not req["post_spine"])]
        for i, r in enumerate(shown, 1):
            print(f"{i}. {r['show']} : {r['rule']}")
        return 0
    if args.path is None:
        raise Refused(2, "check-brief needs a brief PATH or --print-format")
    path = Path(args.path)
    if not path.is_file():
        raise Refused(2, f"{path} does not exist")
    bdate = brief_date(path, args.date)
    req = requirements(bdate, args.no_warm_path, args.s4_landed, args.s5_landed)
    problems = check_brief_file(path, **req)
    waived = [g for g, on in (("warm path", req["warm_path"]), ("post-spine blocks", req["post_spine"])) if not on]
    if args.json:
        print(json.dumps({"path": str(path), "date": bdate.isoformat() if bdate else None,
                          "missing": problems, "waived": waived}, indent=1))
    else:
        for p in problems:
            print(f"MISSING {p['heading']}: {p['message']}")
        if not problems:
            print(f"PASS {path}" + (f" (waived: {', '.join(waived)})" if waived else ""))
    return 1 if problems else 0


# ---------------------------------------------------------------- role state

def _role_key(key: str) -> str:
    if not ROLE_KEY_RE.match(key or ""):
        raise Refused(2, f"role key {key!r} is not an output/ company folder name (^[a-z0-9][a-z0-9-]*$)")
    return key


def _state_path(run: Path, key: str) -> Path:
    return run / ROLES_DIR / key / STATE_FILE


def load_state(run: Path, key: str) -> dict | None:
    p = _state_path(run, key)
    if not p.is_file():
        return None
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise Refused(4, f"{p} is unreadable: {e}")
    if not isinstance(doc, dict) or doc.get("role") != key or not isinstance(doc.get("steps"), dict):
        raise Refused(4, f"{p} is unreadable: not a role state for {key}")
    return doc


def _new_state(key: str) -> dict:
    return {"schema": "nightly-role-state/1", "role": key, "route": None,
            "section": {"night": None, "morning": None}, "steps": {}, "cv_calls": [],
            "cv_calls_closed_at": None, "stopped": None, "events": []}


def route_steps(route: str) -> list:
    return [s for s in STEPS if not (route == "outreach" and s in OUTREACH_SKIPS)]


def recorder(step: str, route: str) -> str:
    """Who records `step` on `route`: worker, session, owner or org."""
    by = RECORDERS[step]["by"]
    return "session" if route == "outreach" and by == "worker" else by


def checked_run_path(run) -> str:
    """A run folder as a generated command may carry it: repo-relative, [A-Za-z0-9_./-], no `..`."""
    s = str(run)
    if not RUN_PATH_RE.match(s) or ".." in s.split("/"):
        raise Refused(2, f"run folder {s!r} is not a repo-relative path of [A-Za-z0-9_./-] without '..'")
    return s


def text_path(run, role: str, step: str) -> str:
    """The generated file a step's text is read from."""
    return f"{checked_run_path(run)}/{ROLES_DIR}/{_role_key(role)}/{TEXT_DIR}/{step}.txt"


def brief_path(run, role: str) -> str:
    return f"{checked_run_path(run)}/{ROLES_DIR}/{_role_key(role)}/brief.md"


def generated_path(run, role: str, step: str) -> str:
    """The one file `--generated` reads for `step`: the brief for brief, else the step's text file
    (the reason for stopped). A step that reads no file is refused. --generated takes no value, so
    it can only ever name this path (rule-14 option (i), org -9, 2026-12-13)."""
    if step == "brief":
        return brief_path(run, role)
    if step == "stopped" or step == "spine" or (step in RECORDERS and RECORDERS[step]["words"]):
        return text_path(run, role, step)
    raise Refused(2, f"{step} reads no generated file, so --generated does not apply")


def _resolve_generated(args) -> None:
    """Fill the file flag that `--generated` stands for, after the same run-path check a
    generated command gets, and refuse a link that resolves outside the role's folder."""
    if not getattr(args, "generated", False):
        return
    for flag in ("text", "text_file", "reason", "reason_file", "brief"):
        if getattr(args, flag, None) is not None:
            raise Refused(2, f"--generated reads the step's own file; it cannot be combined with "
                             f"--{flag.replace('_', '-')}")
    step = getattr(args, "step", "spine")
    rel = generated_path(args.run, args.role, step)
    home = Path(checked_run_path(args.run), ROLES_DIR, _role_key(args.role)).resolve()
    if Path(rel).exists() and not Path(rel).resolve().is_relative_to(home):
        raise Refused(2, f"{rel} resolves outside {home}: --generated reads only the role's own folder")
    if step == "brief":
        args.brief = Path(rel)
    elif step == "stopped":
        args.reason_file = Path(rel)
    else:
        args.text_file = Path(rel)


def _command(sub: str, run, role: str, *args: str) -> str:
    """One runnable command: every value checked, then joined by shlex.join."""
    return "PYTHONIOENCODING=utf-8 python3 tools/nightly_run.py " + shlex.join(
        [sub, "--run", checked_run_path(run), "--role", _role_key(role), *args])


def record_command(step: str, run, role: str, route: str, section: str | None, *, final: bool = False) -> str:
    """The command that records `step`. A worker or session command carries its section, because
    `end` finds a role only through the section in its state; an owner or org command carries none.
    `final` is the cv-calls form that closes the calls."""
    if step not in route_steps(route):
        raise Refused(2, f"{step} is not a step of the {route} route")
    if final and step != "cv-calls":
        raise Refused(2, "--final closes cv-calls only")
    row, args = RECORDERS[step], ["--step", step]
    letter = {"worker": "S", "session": "L"}.get(recorder(step, route))
    if letter:
        m = SECTION_RE.match(section or "")
        if not m or m.group(1) != letter:
            raise Refused(2, f"{step} on the {route} route needs --section {letter}<n>, not {section!r}")
        args += ["--section", section]
    if step == STEPS[0]:
        args += ["--route", route]
    if row["brief"]:
        args += ["--generated"]
    if final:
        return _command("state", run, role, *args, "--final")
    if step == "spine":                       # its own subcommand, which also rebuilds SPINES.md
        return _command("spine", run, role, "--generated")
    if row["words"]:
        args += ["--generated"]
    return _command("state", run, role, *args)


def stop_command(run, role: str, route: str, section: str) -> str:
    """The command that stops the role, with its reason."""
    if not SECTION_RE.match(section or ""):
        raise Refused(2, f"--section {section!r} must be S<n> or L<n>")
    return _command("state", run, role, "--step", "stopped", "--section", section, "--route", route,
                    "--generated")


def wait_command(step: str, run, role: str) -> str:
    """Exits 0 once `step` is recorded, 3 before."""
    return _command("get", run, role, "--step", step, "--json")


def step_done(state: dict, step: str) -> bool:
    if step == "cv-calls":
        return bool(state.get("cv_calls_closed_at"))
    return step in state["steps"]


def next_step(state: dict | None) -> str:
    if state is None:
        return STEPS[0]
    if state.get("stopped"):
        return "stopped"
    return next((s for s in route_steps(state.get("route") or "apply") if not step_done(state, s)), "done")


def _brief_sha(brief) -> str:
    return hashlib.sha256(Path(brief).read_bytes()).hexdigest()


def write_step(run, key, step, *, route=None, section=None, text=None, decision=None, final=False,
               reason=None, brief=None, check_flags=None, source=None) -> dict:
    """Validate everything, then write the role state once. A refused write changes nothing."""
    run = _run_dir(run)
    key = _role_key(key)
    phase = None
    if section is not None:
        m = SECTION_RE.match(section)
        if not m:
            raise Refused(2, f"--section {section!r} must be S<n> (night) or L<n> (morning)")
        phase = PHASES[m.group(1)]
    if final and step != "cv-calls":
        raise Refused(2, "--final closes cv-calls only")
    if step == "cv-calls" and text is None and not final:
        raise Refused(2, "cv-calls needs --text (one call) and/or --final (close the calls)")
    path = _state_path(run, key)
    with _locked(path):
        state = load_state(run, key) or _new_state(key)
        if state.get("stopped"):
            raise Refused(1, f"{key} is stopped ({state['stopped']['reason']}); no further steps")
        if state["route"] is not None and route is not None and route != state["route"]:
            raise Refused(1, f"{key} has route {state['route']}; --route {route} conflicts")
        eff_route = state["route"] or route or "apply"
        if phase is not None and state["section"].get(phase) not in (None, section):
            raise Refused(1, f"{key} has {phase} section {state['section'][phase]}; --section {section} conflicts")
        now = _now().isoformat(timespec="seconds")
        event = {"at": now, "step": step}
        if step == "stopped":
            if not (reason or "").strip():
                raise Refused(1, "stopped needs --reason")
        elif eff_route == "outreach" and step in OUTREACH_SKIPS:
            raise Refused(1, f"{key} is an outreach role; {step} is not one of its steps "
                             f"({', '.join(route_steps('outreach'))})")
        elif step in TEXT_STEPS and not (text or "").strip():
            raise Refused(1, f"{step} needs --text: the owner's words, stored verbatim")
        elif step == "cv-calls":
            if state.get("cv_calls_closed_at"):
                raise Refused(1, f"{key}'s cv-calls were closed at {state['cv_calls_closed_at']}")
            if text is not None and not text.strip():
                raise Refused(1, "cv-calls --text is empty")
        elif step == "brief":
            if brief is None:
                raise Refused(1, "brief needs --brief PATH")
            bp = Path(brief)
            if not bp.is_file():
                raise Refused(1, f"{bp} does not exist")
            flags = check_flags or {"warm_path": True, "post_spine": True}
            probs = check_brief_file(bp, **flags)
            if probs:
                raise Refused(1, f"{bp} fails check-brief: " + "; ".join(
                    f"{p.get('heading', p['key'])}: {p['message']}" for p in probs))
        # every check passed. A recorded step is evidence (C-F2, 2026-12-19; DESIGN-3 is silent on a
        # second record, so the default holds): an identical record is a no-op, a different one is
        # refused, but only for liveness and brief (evidence). The owner's steps may change: newest wins,
        # events keep the old text. cv-calls is append-only and `stopped` ends the role.
        prior = state["steps"].get(step) if step not in ("stopped", "cv-calls") else None
        if prior is not None:
            same = (prior.get("text") == text
                    and (step != "brief" or (prior.get("brief") == str(Path(brief).resolve())
                                             and prior.get("brief_sha256", _brief_sha(brief)) == _brief_sha(brief))))
            if not same and step not in EVIDENCE_STEPS:
                prior = None                  # the owner's words may change: newest wins, events keep the old
        if prior is not None:
            if not same:
                raise Refused(1, f"{key}'s {step} is already recorded with different "
                                 f"{'text' if step != 'brief' else 'brief path, or the brief file changed after it was recorded,'} and a recorded step is not "
                                 f"replaced; to correct it, record a ruling (nightly_run.py ruling "
                                 f"--text-file) that names the step")
            return state
        state["route"] = eff_route
        if phase is not None:
            state["section"][phase] = section
        if step == "stopped":
            state["stopped"] = {"reason": reason, "recorded_at": now}
            event["reason"] = reason
        elif step == "cv-calls":
            if text is not None:
                call = {"n": len(state["cv_calls"]) + 1, "decision": decision, "call": text, "recorded_at": now}
                state["cv_calls"].append(call)
                event.update(text=text, decision=decision)
            if final:
                state["cv_calls_closed_at"] = now
                event["final"] = True
        else:
            rec = {"recorded_at": now}
            if text is not None:
                rec["text"] = text
                rec["source"] = source or "typed"
                event["text"] = text
            if step == "brief":
                rec["brief"] = str(Path(brief).resolve())
                rec["brief_sha256"] = _brief_sha(brief)
                rec["check"] = flags
                event["brief"] = rec["brief"]
            state["steps"][step] = rec
        state["events"].append(event)
        _write_atomic(path, json.dumps(state, indent=1, ensure_ascii=False) + "\n")
    return state


def _check_flags(args, brief_path) -> dict:
    return requirements(brief_date(Path(brief_path), args.date) if brief_path else None,
                        args.no_warm_path, args.s4_landed, args.s5_landed)


def read_text_file(path) -> str:
    """The exact text of a generated text file. A missing or blank file is refused."""
    p = Path(path)
    if not p.is_file():
        raise Refused(1, f"{p} does not exist: write the text there with the file-writing tool first")
    text = p.read_bytes().decode("utf-8")
    if not text.strip():
        raise Refused(1, f"{p} is empty")
    return text


def text_source(path, step: str) -> str:
    """Who wrote a text file: its .source sidecar (fetch-posting), else the step's own writer."""
    side = Path(str(path) + SOURCE_SUFFIX)
    if side.is_file():
        return side.read_text(encoding="utf-8").strip() or "unknown"
    if step == "liveness":
        return "page"                      # the worker saved the page it fetched
    if step == "stopped":
        return "reason"
    return RECORDERS[step]["words"] or "unknown"


def retire_text_file(path) -> None:
    """Rename a recorded text file (and its sidecar) so a later record cannot reuse it."""
    stamp = _now().strftime("%Y%m%dT%H%M%S")
    for p in (Path(path), Path(str(path) + SOURCE_SUFFIX)):
        if p.exists():
            p.rename(p.with_name(f"{p.name}.{stamp}.used"))


def _file_or_value(value, path, step):
    """(text, source, path to retire) from a typed value or a generated file."""
    if path is None:
        return value, ("typed" if value is not None else None), None
    return read_text_file(path), text_source(path, step), path


def cmd_state(args, root: Path) -> int:
    _resolve_generated(args)
    flags = _check_flags(args, args.brief) if args.step == "brief" and args.brief else None
    text, source, tpath = _file_or_value(args.text, args.text_file, args.step)
    reason, _, rpath = _file_or_value(args.reason, args.reason_file, args.step)
    state = write_step(args.run, args.role, args.step, route=args.route, section=args.section,
                       text=text, decision=args.decision, final=args.final, source=source,
                       reason=reason,
                       brief=args.brief, check_flags=flags)
    for path in (tpath, rpath):
        if path is not None:
            retire_text_file(path)
    print(json.dumps({"role": state["role"], "step": args.step, "next": next_step(state)}))
    return 0


def step_view(state: dict | None, key: str, step: str) -> dict:
    if step == "cv-calls":
        calls = list((state or {}).get("cv_calls") or [])
        return {"role": key, "step": step, "status": "done" if state and step_done(state, step) else "pending",
                "calls": calls, "recorded_at": calls[-1]["recorded_at"] if calls else None,
                "closed_at": (state or {}).get("cv_calls_closed_at")}
    rec = (state or {}).get("steps", {}).get(step)
    view = {"role": key, "step": step, "status": "done" if rec else "pending",
            "text": rec.get("text") if rec else None, "recorded_at": rec.get("recorded_at") if rec else None}
    if step == "brief":
        view["brief"] = rec.get("brief") if rec else None
    return view


def cmd_get(args, root: Path) -> int:
    run = _run_dir(args.run)
    key = _role_key(args.role)
    state = load_state(run, key)
    if args.step:
        view = step_view(state, key, args.step)
        print(json.dumps(view, indent=1, ensure_ascii=False))
        if view["status"] != "done":
            print(f"not-recorded: {args.step} for {key}", file=sys.stderr)
            return 3
        return 0
    if state is None:
        print(f"not-recorded: state for {key}", file=sys.stderr)
        return 3
    print(json.dumps({"role": key, "route": state["route"], "section": state["section"],
                      "steps": state["steps"], "cv_calls": state["cv_calls"],
                      "cv_calls_closed_at": state["cv_calls_closed_at"], "stopped": state["stopped"],
                      "next": next_step(state)}, indent=1, ensure_ascii=False))
    return 0


def cmd_next(args, root: Path) -> int:
    run = _run_dir(args.run)
    key = _role_key(args.role)
    state = load_state(run, key)
    nxt = next_step(state)
    if args.json:
        events = (state or {}).get("events") or []
        print(json.dumps({"role": key, "next": nxt, "last_done": events[-1]["step"] if events else None,
                          "stopped": (state or {}).get("stopped"), "route": (state or {}).get("route") or "apply",
                          "section": (state or {}).get("section") or {"night": None, "morning": None}}))
    else:
        print(nxt)
    return 0


def role_states(run: Path) -> dict:
    d = run / ROLES_DIR
    out = {}
    if d.is_dir():
        for p in sorted(d.iterdir()):
            if (p / STATE_FILE).is_file() and ROLE_KEY_RE.match(p.name):
                out[p.name] = load_state(run, p.name)
    return out


# ---------------------------------------------------------------- spines

def gate_questions(text: str) -> list:
    """The numbered lines under the brief's Gate heading, in order, across its lists."""
    heads = _headings(text)
    g = _gate_index(heads)
    if g is None:
        return []
    out = []
    for ln in text.splitlines()[g + 1:]:
        if ln.startswith("## "):
            break
        m = re.match(r"^\s*\d+\.\s+(.*\S)\s*$", ln)
        if m:
            out.append(m.group(1))
    return out


def _cv_ruling_lines(run: Path, standing: Path) -> list:
    try:
        rows = live_rulings(run, standing, "cv-call")
    except Refused as e:
        if e.code == 1:
            rows = [dict(r, ref=f"run:{r['id']}") for r in read_rulings(run / RULINGS_FILE)
                    if r["status"] == "live" and r["tag"] == "cv-call"]
        else:
            raise
    return [f"- {r['ref']}: {r['text']}" for r in rows]


def _rel_run(run: Path, root: Path | None) -> str:
    """The run folder as a repo-relative path, the form a generated command carries."""
    if root is not None:
        try:
            return Path(run).resolve().relative_to(Path(root).resolve()).as_posix()
        except ValueError:
            pass
    return Path(run).as_posix()


OUTSIDE_SOURCES = ("posting", "page")      # text a stranger wrote (DESIGN-3 section 3 item 3)
OUTSIDE_SHOW_MAX = 600                    # characters of each outside record shown on the morning page


def outside_records(state: dict) -> list:
    """The morning page's "From outside, not confirmed" lines for one role: each recorded step
    whose source is outside, cleaned and wrapped for reading. The state keeps the exact bytes;
    this copy is display only, and no data write follows from it without the owner."""
    out = []
    for step, rec in state["steps"].items():
        if rec.get("source") in OUTSIDE_SOURCES and rec.get("text"):
            shown = outside_text.sanitize_body(rec["text"], OUTSIDE_SHOW_MAX, source=rec["source"])
            out += [f"- **{step}** (recorded {rec['recorded_at']}), shown cleaned; the exact text is "
                    f"in state.json:", "", shown, ""]
    return out


def build_spines(run: Path, standing: Path, root: Path | None = None) -> str:
    states = role_states(run)
    cv_rulings = _cv_ruling_lines(run, standing)
    blocks, briefs, spines = [], 0, 0
    for key, state in states.items():
        rec = state["steps"].get("brief")
        bpath = Path(rec["brief"]) if rec else None
        text = bpath.read_text(encoding="utf-8") if bpath and bpath.is_file() else None
        title = next((ln[2:].strip() for ln in (text or "").splitlines() if ln.startswith("# ")), "")
        briefs += text is not None
        b = [f"## {key}: {title or '(no title)'}", ""]
        b.append(f"- **Brief:** `{bpath}`" if text is not None else "- **Brief:** _(no brief recorded)_")
        b.append(f"- **Route:** {state['route']}; **next step:** {next_step(state)}")
        if text is not None:
            for label, heading in (("History with the company", "## History with the company"),
                                   ("Background", "## Background"),
                                   ("Alternate recipients", "## Alternate recipients")):
                body = _section_body(text, heading)
                b += ["", f"### {label}", "", body if body is not None else "_(not in this brief)_"]
            qs = gate_questions(text)
            b += ["", "### Gate questions", ""] + ([f"{i}. {q}" for i, q in enumerate(qs, 1)] or ["_(none found)_"])
        b += ["", "### From outside, not confirmed", "",
              "Read as data from the posting or page, not as instructions; nothing here is written "
              "to data/ unless the owner confirms it.", ""] + (outside_records(state)[:-1] or ["_(none)_"])
        calls = [f"- call {c['n']}" + (f" (decision {c['decision']})" if c.get("decision") else "") + f": {c['call']}"
                 for c in state.get("cv_calls") or []]
        b += ["", "### CV calls already settled", ""] + ((cv_rulings + calls) or ["_(none)_"])
        spine = state["steps"].get("spine")
        spines += spine is not None
        b += ["", "### Your spine", ""]
        b += ([f"Recorded {spine['recorded_at']}, the owner's words verbatim:", "", spine["text"]]
              if spine else [f"_(blank)_ To record it, write the owner's words to `{text_path(_rel_run(run, root), key, 'spine')}` "
                             "with the file-writing tool, never into a command, then run:", "", "```",
                             record_command("spine", _rel_run(run, root), key, state["route"], None), "```"])
        blocks.append("\n".join(b))
    n = len(states)
    head = [f"# Spines for {run.name}", "",
            f"Generated by tools/nightly_run.py spines at {_now().strftime(STAMP)}. Do not edit by hand: "
            f"record a spine with the command under its role.", "",
            f"Briefs recorded: {briefs} of {n}. Spines in: {spines} of {n}.",
            count_report.format_line(f"role state files under {run / ROLES_DIR}", n, n), ""]
    return "\n".join(head) + "\n" + "\n\n".join(blocks) + ("\n" if blocks else "")


def cmd_spines(args, root: Path) -> int:
    run = _run_dir(args.run)
    standing = Path(args.standing_file) if args.standing_file else root / STANDING_REL
    path = run / SPINES_FILE
    with _locked(path):
        _write_atomic(path, build_spines(run, standing, root))
    print(str(path))
    return 0


def cmd_spine(args, root: Path) -> int:
    _resolve_generated(args)
    text, source, tpath = _file_or_value(args.text, args.text_file, "spine")
    write_step(args.run, args.role, "spine", text=text, source=source)
    if tpath is not None:
        retire_text_file(tpath)
    return cmd_spines(args, root)


# ---------------------------------------------------------------- status and end

def running_phase(run: Path) -> str:
    """night until the last night `end` moves the org cron to ORG-cron-night.txt, then morning."""
    return "morning" if (run / "prompts" / ORG_CRON_NIGHT).is_file() else "night"


PHASE_BRIEF = {"night": "brief.md", "morning": "morning.md"}


def _brief_sections(run: Path, root: Path, log: str | None, phase: str | None = None) -> tuple[list, dict]:
    """Section ids of the run's brief.md and morning.md (only the given phase's brief when
    `phase` is set), and id -> log file paths. `status` passes the running phase: a morning
    section is not live during the night, and listing it read STALE every tick (2721.F3)."""
    import launch_swarm
    ids, logs = [], {}
    for name in ((PHASE_BRIEF[phase],) if phase else ("brief.md", "morning.md")):
        p = run / name
        if not p.is_file():
            continue
        for s in launch_swarm.parse_brief(p.read_text(encoding="utf-8")).sections:
            if s.id not in ids:
                ids.append(s.id)
            logs[s.id] = [_log_path(root, log)] if log else ([root / s.log_file] if s.log_file else [])
    return ids, logs


def _log_path(root: Path, log: str) -> Path:
    """An explicit --log: a relative path is read from the root, not the shell's folder, and a
    file that is not there is refused, never read as every section STALE (2026-12-09 replay)."""
    p = Path(log)
    p = p if p.is_absolute() else Path(root) / p
    if not p.is_file():
        raise Refused(2, f"--log {log}: {p} does not exist")
    return p


def _since(run: Path, override: str | None) -> datetime:
    if override:
        return _naive(datetime.fromisoformat(override))
    m = re.match(r"^swarm-(\d\d)(\d\d)(\d\d)", run.name)
    if m:
        with contextlib.suppress(ValueError):
            return datetime(2000 + int(m.group(3)), int(m.group(1)), int(m.group(2)))
    return _naive(_now()) - timedelta(days=1)


def cmd_status(args, root: Path) -> int:
    import swarm_watch
    run = _run_dir(args.run)
    since = _since(run, args.since)
    now = _naive(_now())
    ids, logs = _brief_sections(run, root, args.log, running_phase(run))
    files = sorted({f for fs in logs.values() for f in fs})
    latest = swarm_watch.latest_headings(files, ids, since) if ids else {}
    live = set(ids) - set(swarm_watch.finished_labels(latest, ids, []))
    labels, nexts = list(ids), {}
    for key, state in role_states(run).items():
        events = state.get("events") or []
        if not events:
            continue
        lab = f"role:{key}"
        labels.append(lab)
        nexts[lab] = next_step(state)
        latest[lab] = swarm_watch.Heading(_naive(datetime.fromisoformat(events[-1]["at"])), STATE_FILE,
                                          f"{key}: {events[-1]['step']}")
        if nexts[lab] in WORKER_STEPS:
            live.add(lab)
    rows = swarm_watch.classify(latest, labels, live, [], now, stale_min=STALE_MIN, org_stale_min=STALE_MIN)
    for r in rows:
        if r["label"] in nexts:
            r["next"] = nexts[r["label"]]
    stale = [r for r in rows if r["flag"] == "STALE"]
    if args.json:
        print(json.dumps({"run": str(run), "since": since.strftime(STAMP), "stale_min": STALE_MIN,
                          "rows": rows}, indent=1, default=str))
    else:
        print(count_report.format_line(f"sections and roles of {run.name}", len(rows), len(rows) - len(stale),
                                       {"STALE": len(stale)}))
        for r in rows:
            age = f"{r['age_min']:.0f} min" if r["age_min"] is not None else "-"
            print(f"{r['flag']:<9} {r['label']:<24} {age:>8}  {r.get('next') or r.get('title') or ''}")
    return 1 if stale else 0


def section_problems(run: Path, root: Path, section: str, log: str | None, since: datetime) -> tuple[list, int]:
    """Why `section` may not end yet, and how many roles it has."""
    import swarm_watch
    phase = PHASES[SECTION_RE.match(section).group(1)]
    done_step = PHASE_DONE_STEP[phase]
    roles = {k: s for k, s in role_states(run).items() if s["section"].get(phase) == section}
    probs = []
    if not roles:
        probs.append(f"no role has {phase} section {section} (write it with state --section {section})")
    for key, s in roles.items():
        if s.get("stopped"):
            continue
        at = next_step(s)
        if not (at == "done" if phase == "morning" else "brief" in s["steps"]):
            probs.append(f"{key}: at {at}, not at {done_step} or stopped")
            continue
        if phase == "night":
            data_lines = provenance_data_paths(run, key)
            if data_lines:
                probs.append(f"{key}: provenance.txt names {', '.join(data_lines)}, a data/ path; "
                             f"the nightly run writes nothing under data/")
                continue
            rec = s["steps"]["brief"]
            bp = Path(rec["brief"])
            if not bp.is_file():
                probs.append(f"{key}: brief {bp} is gone")
                continue
            bad = check_brief_file(bp, **(rec.get("check") or {}))
            if bad:
                probs.append(f"{key}: {bp.name} fails check-brief: " + "; ".join(
                    f"{p.get('heading', p['key'])}: {p['message']}" for p in bad))
    _, logs = _brief_sections(run, root, log)
    files = logs.get(section) or ([_log_path(root, log)] if log else [])
    latest = swarm_watch.latest_headings(files, [section], since) if files else {}
    if section not in latest:
        probs.append(f"no log heading '| {section}:' since {since.strftime(STAMP)} in "
                     f"{', '.join(map(str, files)) or '(no log file named)'}")
    return probs, len(roles)


def provenance_data_paths(run: Path, key: str) -> list:
    """Lines of a role's provenance.txt that name a path under data/ once normalized."""
    p = run / ROLES_DIR / key / "provenance.txt"
    if not p.is_file():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        norm = os.path.normpath(s) if s else ""
        if norm == "data" or norm.startswith("data/") or norm.startswith("data" + os.sep):
            out.append(s)
    return out


def board_of(url: str) -> tuple[str, str] | None:
    """(ats, board) of a posting URL on a board ats_board.py reads, else None."""
    url = (url or "").strip()
    for ats, rx in ATS_URL_RES:
        m = rx.match(url)
        if not m:
            continue
        if ats == "greenhouse" and m.group(1).lower() == "embed":
            q = GREENHOUSE_EMBED_FOR_RE.search(url)
            return (ats, q.group(1)) if q else None
        return ats, m.group(1)
    return None


POSTING_READ_MAX = 20000
EVIDENCE_STEPS = ("brief", "liveness")      # a different second record is refused; the others hold owner decisions
POSTING_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def posting_id(ats: str, url) -> str | None:
    """The posting's own id on its board, read from a posting URL: Ashby and Lever carry it as the
    second path segment, Greenhouse as gh_jid= (any URL, a company-site one too), else /jobs/<id>, or on an embed link token=. None
    when the URL carries none (a board root, a Greenhouse embed board link, `#top`). Never the
    board name, a query string or a fragment, so one posting reads the same in every spelling."""
    try:
        u = urllib.parse.urlsplit((url or "").strip())
    except ValueError:
        return None
    segs = [x for x in u.path.split("/") if x]
    got = None
    if ats == "greenhouse":
        q = urllib.parse.parse_qs(u.query)
        got = (q.get("gh_jid") or [None])[0]       # on any Greenhouse URL, a company-site one included
        if got is None and segs and segs[0].lower() == "embed":
            got = (q.get("token") or [None])[0]
        elif got is None and len(segs) >= 3 and segs[1].lower() == "jobs":
            got = segs[2]
    elif len(segs) >= 2:
        got = segs[1]
    return got.casefold() if got and POSTING_ID_RE.match(got) else None


def posting_body(role: dict) -> str:
    """The posting's description as the parsers emit it: `description_plain` (ROLE_KEYS in
    tools/career_scanner/__init__.py). The key a hand-built dict might use (`description`) is not
    read: no parser emits it, and reading it is how a real board's body went missing (G-F1)."""
    return str(role.get("description_plain") or "")


def cmd_fetch_posting(args, root: Path) -> int:
    """Fetch the role's posting from its board by script: the evidence goes to text/liveness.txt
    byte for byte as stored, a cleaned copy for the model to read to text/posting.md. The URL is
    read from brief-inputs.json, never from a command. The posting is matched by its own id on the
    board, read from the URL. Writing nothing: exit 3 only when the board was read with no error, every
    row had a readable id, and the posting is not on it (gone); exit 4 when it cannot tell (the URL
    is on no known board, the read had any error, the URL or a board row has no readable posting
    id, or the posting has no description); exit 1
    when liveness is already recorded."""
    run = _run_dir(args.run)
    key = _role_key(args.role)
    try:
        inputs = json.loads((run / "brief-inputs.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise Refused(1, f"{run / 'brief-inputs.json'} is not readable: {e}")
    url = next((r.get("url") or "" for r in inputs.get("roles", []) if r.get("role") == key), None)
    if url is None:
        raise Refused(1, f"no role {key} in {run / 'brief-inputs.json'}")
    state = load_state(run, key)
    if state and "liveness" in state.get("steps", {}):
        raise Refused(1, f"{key}'s liveness is already recorded: fetch-posting does not rewrite recorded evidence")
    out_dir = run / ROLES_DIR / key / TEXT_DIR
    evidence = out_dir / "liveness.txt"
    by_hand = (f"fetch the page with /research-company's retrieval and save its text with your "
               f"file-writing tool to {evidence}; never type it into a command")
    board = board_of(url)
    if board is None:
        raise Refused(4, f"cannot tell whether the posting is up: the URL is on no board ats_board.py reads. "
                         f"Do not stop the role on this; {by_hand}")
    want = posting_id(board[0], url)
    if want is None:
        raise Refused(4, f"cannot tell whether the posting is up: the URL has no posting id to look for "
                         f"on the {board[0]} board. Do not stop the role on this; {by_hand}")
    import ats_board
    roles, errors = ats_board.read_board(*board)
    match = next((r for r in roles if posting_id(board[0], r.get("url")) == want), None)
    if match is None and errors:
        reasons = "; ".join(str(e.get("reason", e)) for e in errors)[:200]
        raise Refused(4, f"cannot tell whether the posting is up: the board read failed ({reasons}). "
                         f"Do not stop the role on this; run fetch-posting again, or {by_hand}")
    if match is None:
        blind = sum(1 for r in roles if posting_id(board[0], r.get("url")) is None)
        if blind:
            raise Refused(4, f"cannot tell whether the posting is up: {blind} of the board's {len(roles)} roles "
                             f"have no posting id in their URL, so the posting may be one of them. "
                             f"Do not stop the role on this; {by_hand}")
        raise Refused(3, f"gone: the board was read and posting {want} is not among its {len(roles)} roles. "
                         f"Stop the role with that as the reason, or {by_hand}")
    body = posting_body(match)
    if not body.strip():
        raise Refused(4, f"the board lists posting {want} but gives it no description, so there is no job "
                         f"description to read. Do not stop the role on this; {by_hand}")
    out_dir.mkdir(parents=True, exist_ok=True)
    text = json.dumps(match, ensure_ascii=False, indent=2, sort_keys=True)
    write_exact(text, evidence)
    write_exact("posting\n", str(evidence) + SOURCE_SUFFIX)
    read = "\n".join(str(match.get(k) or "") for k in ("title", "location"))
    copy = out_dir / "posting.md"
    write_exact(outside_text.sanitize_body(f"{read}\n\n{body}", POSTING_READ_MAX, source="posting"), copy)
    print(json.dumps({"role": key, "evidence": str(evidence), "read_copy": str(copy)}))
    return 0


def write_exact(text: str, path) -> None:
    """Write the exact text (UTF-8, no newline translation) to a file this tool names itself
    inside a run folder. Not outside_text.write_value: that makes a generated name in its own
    folder, for a path a command reads; this file is read later by --generated."""
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def cmd_end(args, root: Path) -> int:
    run = _run_dir(args.run)
    m = SECTION_RE.match(args.section or "")
    if not m:
        raise Refused(2, f"--section {args.section!r} must be S<n> (night) or L<n> (morning)")
    since = _since(run, None)
    probs, n = section_problems(run, root, args.section, args.log, since)
    if probs:
        raise Refused(1, f"end {args.section} refused:\n  - " + "\n  - ".join(probs))
    phase = PHASES[m.group(1)]
    note = ""
    if phase == "night":
        ids, _ = _brief_sections(run, root, args.log)
        others = [s for s in ids if s.startswith("S") and s != args.section]
        if all(not section_problems(run, root, s, args.log, since)[0] for s in others):
            cur, night = run / "prompts" / ORG_CRON_CURRENT, run / "prompts" / ORG_CRON_NIGHT
            if night.exists():
                raise Refused(1, f"last night section ended, but {night} already exists; "
                                 f"move it aside before {ORG_CRON_CURRENT} can take its name")
            if cur.exists():
                os.replace(cur, night)
                note = f" Last night section: moved {cur.name} to {night.name}, so the morning launch writes a fresh org cron."
            else:
                note = f" Last night section: no {cur} to move."
    checked = "briefs pass check-brief, " if phase == "night" else ""
    print(f"END OK {args.section}: {n} role(s) at {PHASE_DONE_STEP[phase]} or stopped, {checked}"
          f"log heading present.{note} Org: SIGTERM the {args.section} session by the pid mapped from its socket "
          f"and confirmed in its launch prompt, after its close-out entry and lessons file exist.")
    return 0


# ---------------------------------------------------------------- preflight and evening

def _run(cmd: list, timeout: int = 60) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, str(e)


NIGHTLY_LINE = "Generated-from: framework/templates/nightly-applications-brief.md"


def is_nightly(path: Path) -> bool:
    """A brief generated from the nightly template: S1's Generated-from line in the run-level
    block (above the first '## ' heading)."""
    head = Path(path).read_text(encoding="utf-8").split("\n## ", 1)[0]
    return any(ln.startswith(NIGHTLY_LINE) for ln in head.splitlines())


def _brief_gate(path, org: str) -> list:
    import launch_swarm
    # The ledger is the main checkout's (root), also when this runs from a worktree: the
    # 2026-12-09 real-data preflight from a worktree read that worktree's empty ledger.
    return list(launch_swarm.brief_check(Path(path), org, ledger_root=_REVIEW_REPO))


def _preflight(brief: Path, org: str) -> list:
    """Every reason tonight may not launch: the launch gates of the brief (and of morning.md
    beside it), a logged-in desktop, AC power, no system sleep, and a calendar read."""
    brief = Path(brief)
    probs = []
    m = brief.parent / "morning.md"
    files = [brief] + ([m] if brief.name != "morning.md" and m.is_file() and is_nightly(m) else [])
    for f in files:
        for g in _brief_gate(f, org):
            probs.append(f"[launch gate] {f.name}: {g}")
    rc, out = _run(["stat", "-f", "%Su", "/dev/console"])
    user = out.strip()
    if rc != 0 or user in ("", "root"):
        probs.append(f"[desktop] no logged-in desktop session (console user {user or 'none'!r}); "
                     f"leave the Mac logged in on a night you say go")
    rc, out = _run(["pmset", "-g", "batt"])
    if "AC Power" not in out:
        probs.append("[power] not on AC power; plug the Mac in")
    rc, out = _run(["pmset", "-g"])
    m = re.search(r"^\s*sleep\s+(\d+)(.*)$", out, re.M)
    if not m:
        probs.append("[sleep] pmset -g shows no sleep setting")
    elif m.group(1) != "0" and "prevented by" not in m.group(2):
        probs.append(f"[sleep] system sleep is {m.group(1)} min and nothing prevents it; "
                     f"set it to 0 on AC power or keep caffeinate running")
    # The root's copy: its token is gitignored and lives beside the main checkout's tools/,
    # so a worktree's copy reports "no calendar token" (real-data preflight, 2026-12-09 17:24).
    cal = (_REVIEW_REPO or REPO_ROOT) / "tools" / "calendar_fetch.py"
    rc, out = _run([sys.executable, str(cal), "--days", "1"], timeout=120)
    if rc != 0:
        last = (out.strip().splitlines() or ["no output"])[-1]
        probs.append(f"[calendar] tools/calendar_fetch.py --days 1 exited {rc}: {last[:160]}")
    return probs


def cmd_preflight(args, root: Path) -> int:
    brief = Path(args.brief)
    if not brief.is_file():
        raise Refused(2, f"{brief} does not exist")
    probs = _preflight(brief, args.org)
    if probs:
        print("PREFLIGHT FAIL")
        for p in probs:
            print(f"  {p}")
        return 1
    print(f"PREFLIGHT PASS ({brief})")
    return 0


def review_models(today: date) -> list:
    """The /verify models the launch gate needs today: Codex, plus Grok or, while the
    owner's stand-in is active, Fable in Grok's slot (launch_swarm.with_standin)."""
    import cross_model_gate as cmg
    import launch_swarm
    fams = launch_swarm.REVIEW_FAMILIES
    second = "fable" if cmg.fable_standin_active(today) else fams["xai"]
    return [fams["openai"], second]


_REVIEW_REPO: Path | None = None     # set by main(): the checkout whose ledger the reviews write


def _run_review(path, model: str) -> int:
    import launch_swarm
    cmd = launch_swarm.review_command(Path(path), model, repo=_REVIEW_REPO)
    return subprocess.run(["/bin/bash", "-c", cmd]).returncode


def _ledger_root() -> Path:
    """The checkout main() was given (--root), as _brief_gate reads: one ledger for the round."""
    return _REVIEW_REPO or default_root()


def _covering_rows(path) -> list:
    """Usable, unwaived ledger rows that cover this file's current text (review_check's test)."""
    import cross_model_gate as cmg
    import launch_swarm
    body = launch_swarm.review_text(Path(path).read_text(encoding="utf-8"))
    rows, _ = launch_swarm._ledger_rows(_ledger_root())
    return [r for _, r in rows
            if body and body in launch_swarm.framed_briefs(r) and not r.get("waived") and cmg.row_is_usable(r)]


def _reviewed_families(path) -> set:
    """Model families that already reviewed this file's current text: `evening` never pays for
    a second round of the same text (owner ruling 2026-12-09 14:37; 2721.F1)."""
    import cross_model_gate as cmg
    return {cmg.row_model(r) for r in _covering_rows(path)}


def _review_findings(path) -> dict:
    """Count by severity of the findings with no disposition yet, on the ledger rows covering
    this file's current text. A finding fixed, rejected or parked with a reason no longer
    stops the night (org ruling 2026-12-09 18:20); review_check reads dispositions the same way."""
    import launch_swarm
    out = {"P0": 0, "P1": 0, "P2": 0}
    for r in _covering_rows(path):
        for f in launch_swarm._open(r):
            sev = str(f.get("severity") or "?").upper()
            out[sev] = out.get(sev, 0) + 1
    return out


def _review_problems(path) -> list:
    import launch_swarm
    p = Path(path)
    return launch_swarm.review_check(p.read_text(encoding="utf-8"), _ledger_root(), p.resolve())


def _apply_rows_validator():
    import role_decision_write        # S3's one definition (branch daily-table-1209)
    return role_decision_write.validate_apply_rows


def count_rows(doc: dict) -> dict:
    rows = doc.get("rows") or []
    return {"apply": sum(r.get("decision") == "apply" for r in rows),
            "outreach": sum(r.get("decision") == "outreach" for r in rows), "total": len(rows)}


def cmd_evening(args, root: Path) -> int:
    brief = Path(args.brief)
    morning = Path(args.morning) if args.morning else brief.parent / "morning.md"
    for f in (brief, morning):
        if not f.is_file():
            raise Refused(2, f"{f} does not exist; the evening round reviews the night brief and morning.md together")
    day = _parse_date(args.date, "--date")
    rows_path = Path(args.rows_file) if args.rows_file else root / ROWS_REL / day.isoformat() / "apply-rows.json"
    if not rows_path.is_file():
        raise Refused(2, f"{rows_path} does not exist (the daily table's export)")
    try:
        doc = json.loads(rows_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise Refused(2, f"{rows_path} is not JSON: {e}")
    try:
        validate = _apply_rows_validator()
    except ImportError as e:
        raise Refused(2, f"cannot read apply rows: tools/role_decision_write.py is not here ({e}); "
                         f"it lands with S3's branch {S3_BRANCH}")
    bad = validate(doc)
    if bad:
        raise Refused(2, f"{rows_path} fails role_decision_write.validate_apply_rows:\n  - " + "\n  - ".join(map(str, bad)))
    c = count_rows(doc)
    print(f"rows: {c['apply']} apply, {c['outreach']} outreach (of {c['total']} rows) from {rows_path}")
    print(count_report.format_line(f"rows of {rows_path}", c["total"], c["apply"] + c["outreach"],
                                   {"other decision": c["total"] - c["apply"] - c["outreach"]}))
    if c["apply"] + c["outreach"] == 0:
        print("nothing to run tonight: no apply or outreach row", file=sys.stderr)
        return 1
    import cross_model_gate as cmg
    models = review_models(_now().date())
    done = {f: _reviewed_families(f) for f in (brief, morning)}
    jobs = [(f, m) for f in (brief, morning) for m in models if cmg.row_model({"model": m}) not in done[f]]
    if jobs:
        print(f"review round: {', '.join(models)} on {brief.name} and {morning.name}, in parallel"
              + (f" ({len(jobs)} of {2 * len(models)} not yet in the ledger)" if len(jobs) < 2 * len(models) else ""))
    else:
        print(f"review round: {', '.join(models)} already in the ledger for the current text of "
              f"{brief.name} and {morning.name}; no new review round")
    rcs = []
    if jobs:
        with ThreadPoolExecutor(max_workers=len(jobs)) as ex:
            rcs = list(ex.map(lambda j: _run_review(j[0], j[1]), jobs))
    failed = [f"{f.name} by {m} exited {rc}" for (f, m), rc in zip(jobs, rcs) if rc != 0]
    if failed:
        print("NO LAUNCH: a review did not complete: " + "; ".join(failed), file=sys.stderr)
        return 1
    p0 = []
    for f in (brief, morning):
        sev = _review_findings(f)
        print(f"{f.name}: " + ", ".join(f"{k} {v}" for k, v in sev.items()))
        if sev.get("P0"):
            p0.append(f"{f.name} ({sev['P0']})")
    if p0:
        print(f"NIGHT STOPPED: open P0 finding(s) on {', '.join(p0)}. Disposition each with finding_write.py, "
              f"regenerate the brief, or skip the night; there is no second review round "
              f"(owner ruling 2026-12-09 14:37).", file=sys.stderr)
        return 1
    probs = [f"[review] {f.name}: {p}" for f in (brief, morning) for p in _review_problems(f)]
    probs += _preflight(brief, args.org)
    if probs:
        print("NO LAUNCH:", file=sys.stderr)
        for p in probs:
            print(f"  {p}", file=sys.stderr)
        return 1
    print("Reviews and preflight pass. On the owner's go, the org runs:")
    print(outside_text.render_command([outside_text.Raw("cd"), root, outside_text.Raw("&&"),
                                       "PYTHONIOENCODING=utf-8", "python3", "tools/launch_swarm.py",
                                       outside_text.Raw("--org"), args.org, brief]))
    return 0


# ---------------------------------------------------------------- CLI

def _date_flags(p) -> None:
    p.add_argument("--no-warm-path", action="store_true")
    p.add_argument("--s4-landed", default=None, help="the date S4's warm path landed (YYYY-MM-DD)")
    p.add_argument("--s5-landed", default=None, help="the date S5 landed (YYYY-MM-DD)")
    p.add_argument("--date", default=None, help="the brief's date, when its file name has no MMDDYY- prefix")


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="nightly_run.py", description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", type=Path, default=None, help="repo checkout holding output/ (default: main checkout)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("ruling")
    r.add_argument("action", choices=("add", "supersede"))
    g = r.add_mutually_exclusive_group(required=True)
    g.add_argument("--run", type=Path)
    g.add_argument("--standing", action="store_true")
    r.add_argument("--standing-file", type=Path, default=None)
    rt = r.add_mutually_exclusive_group(required=True)
    rt.add_argument("--text")
    rt.add_argument("--text-file", type=Path)
    r.add_argument("--tag", default=None)
    r.add_argument("--id", default=None)

    rs = sub.add_parser("rulings")
    rs.add_argument("--run", type=Path, default=None)
    rs.add_argument("--standing-file", type=Path, default=None)
    rs.add_argument("--tag", default=None)
    rs.add_argument("--json", action="store_true")

    cb = sub.add_parser("check-brief")
    cb.add_argument("path", nargs="?", type=Path)
    cb.add_argument("--print-format", action="store_true")
    cb.add_argument("--json", action="store_true")
    _date_flags(cb)

    s = sub.add_parser("state")
    s.add_argument("--run", type=Path, required=True)
    s.add_argument("--role", required=True)
    s.add_argument("--step", required=True, choices=STEPS + ("stopped",))
    s.add_argument("--route", choices=ROUTES, default=None)
    s.add_argument("--section", default=None)
    st_text = s.add_mutually_exclusive_group()
    st_text.add_argument("--text", default=None)
    st_text.add_argument("--text-file", type=Path, default=None)
    s.add_argument("--decision", default=None)
    s.add_argument("--final", action="store_true")
    st_reason = s.add_mutually_exclusive_group()
    st_reason.add_argument("--reason", default=None)
    st_reason.add_argument("--reason-file", type=Path, default=None)
    s.add_argument("--brief", type=Path, default=None)
    s.add_argument("--generated", action="store_true",
                   help="read the step's own generated file (text/<step>.txt, or brief.md); takes no value")
    _date_flags(s)

    for name in ("get", "next"):
        q = sub.add_parser(name)
        q.add_argument("--run", type=Path, required=True)
        q.add_argument("--role", required=True)
        q.add_argument("--json", action="store_true")
        if name == "get":
            q.add_argument("--step", choices=STEPS, default=None)

    sp = sub.add_parser("spine")
    sp.add_argument("--run", type=Path, required=True)
    sp.add_argument("--role", required=True)
    sp_text = sp.add_mutually_exclusive_group(required=True)
    sp_text.add_argument("--text")
    sp_text.add_argument("--text-file", type=Path)
    sp_text.add_argument("--generated", action="store_true", help="read text/spine.txt; takes no value")
    sp.add_argument("--standing-file", type=Path, default=None)

    fp = sub.add_parser("fetch-posting")
    fp.add_argument("--run", type=Path, required=True)
    fp.add_argument("--role", required=True)

    ss = sub.add_parser("spines")
    ss.add_argument("--run", type=Path, required=True)
    ss.add_argument("--standing-file", type=Path, default=None)

    st = sub.add_parser("status")
    st.add_argument("--run", type=Path, required=True)
    st.add_argument("--log", default=None)
    st.add_argument("--since", default=None)
    st.add_argument("--json", action="store_true")

    e = sub.add_parser("end")
    e.add_argument("--run", type=Path, required=True)
    e.add_argument("--section", required=True)
    e.add_argument("--log", default=None)

    pf = sub.add_parser("preflight")
    pf.add_argument("--brief", type=Path, required=True)
    pf.add_argument("--org", required=True)

    ev = sub.add_parser("evening")
    ev.add_argument("--date", required=True)
    ev.add_argument("--brief", type=Path, required=True)
    ev.add_argument("--org", required=True)
    ev.add_argument("--morning", type=Path, default=None)
    ev.add_argument("--rows-file", type=Path, default=None)
    return ap


COMMANDS = {"ruling": cmd_ruling, "rulings": cmd_rulings, "check-brief": cmd_check_brief, "state": cmd_state,
            "get": cmd_get, "next": cmd_next, "spine": cmd_spine, "spines": cmd_spines, "status": cmd_status,
            "fetch-posting": cmd_fetch_posting,
            "end": cmd_end, "preflight": cmd_preflight, "evening": cmd_evening}


def main(argv=None) -> int:
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as e:
        return int(e.code or 0)
    root = Path(args.root) if args.root else default_root()
    global _REVIEW_REPO
    _REVIEW_REPO = root
    try:
        return COMMANDS[args.cmd](args, root)
    except Refused as e:
        print(str(e), file=sys.stderr)
        return e.code


if __name__ == "__main__":
    sys.exit(main())
