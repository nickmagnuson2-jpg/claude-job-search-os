#!/usr/bin/env python3
"""finding_write.py -- disposition a cross-model finding, atomically.

Why this exists: codex_verify.py writes every finding with "disposition": None, and
cross_model_gate.open_findings() reads that field to decide what /standup keeps
surfacing. Nothing ever WROTE one. Measured 2026-09-06: 90 findings across 12 runs,
90 of them open, zero dispositioned -- and two of the five P0s had already been fixed
in the code on 2026-09-03 while still reporting as open. A queue with no drain is not
a backlog, it is noise that costs credibility every time it is read.

That is the same defect the ledger was built to avoid: for three weeks the career
scanner scored roles a night into a file nothing read.

Addressing: "<run>.<finding id>", 1-based run number as shown by `list`, e.g. "1.F3".
The ledger is append-only, so a run number is stable.

Usage:
  PYTHONIOENCODING=utf-8 python3 tools/finding_write.py list [--open] [--severity P0]
  PYTHONIOENCODING=utf-8 python3 tools/finding_write.py parked-debt
  PYTHONIOENCODING=utf-8 python3 tools/finding_write.py example-only
  PYTHONIOENCODING=utf-8 python3 tools/finding_write.py set 1.F3 \
      --disposition fixed --why "cross_model_gate.py:236 now requires full coverage"

A PARK NAMES ITS ROOT CAUSE AND ITS NEXT ITEM, so a deferred finding always has a cause on
record and an owner for the repair. `set --disposition parked` also needs --root-cause (one
sentence: what produced the fault, not what the fault is) and --next-item (the id of an open
next item in the main checkout's data/workstreams/, as workstream_write.py add-next and
`done FILE --list` print it). Both are kept on the row as root_cause and next_item; a later
fixed or rejected removes them. Rows parked before this have neither and stay valid.

A P0 IS REJECTED ONLY WHEN THE OTHER MODEL FAMILY AGREES (RULING Q111; built 2026-12-26).
`set --disposition rejected` on a P0 also needs --agreed-by RUN.CLAIM: a claim, sent with
`codex_verify.py --claim`, that a review of another family marked RIGHT. The wording is fixed
(rejection_claim) and the refusal prints it. RUN is the number in the MAIN checkout's ledger
from any checkout, because every review is mirrored there. The row keeps agreed_by and
agreed_family. Before this, parking a P0 needed the user and rejecting it needed any reason: 4
of 12 rejected P0s were true. Known, chosen or less serious is a reason to park. Limit: the
reviewer judges the tree it reads, which may be newer than the one the finding was raised on.

A disposition ALWAYS carries a reason. An allowlist without justification is how a
gate decays back into "green means done", so --why is required and may not be blank.

ACCEPTING A PARKED P0 (2026-10-14). A parked P0 keeps blocking every push to its paths
until the user accepts it:
  ! PYTHONIOENCODING=utf-8 python3 tools/finding_write.py accept 1.F3 --why "..."

Until this existed, `parked` unblocked a P0 exactly as `fixed` did, so parking became
the routine way past the gate: 102 parked P0s by 2026-10-14. Parking is still how the
agent records "real, deferred"; accepting is the separate decision that the debt may
ship, and it is the user's. Nothing local stops the agent from running `accept`: a hook that
tried (2026-10-14) was bypassed in three straight review rounds and deleted. The control
is that every push needs the user's Touch ID (2026-10-15), so `accept` is workflow state he
sees at push time, not a lock. Changing a finding's disposition clears any acceptance,
so a re-park needs a fresh one.

A DISPOSITION WRITTEN IN A LINKED WORKTREE ALSO REACHES MAIN (RULING Q20, 2026-11-16). A
worktree's ledger is gitignored and is deleted with the worktree. codex_verify mirrors each
review row into the main checkout's ledger with a "worktree" field (mirror_to_main), but a
disposition written later stayed in the worktree, so main kept the finding open forever
(main rows 946/947: 5 findings open in main, parked in their worktree). After a successful
worktree write, `set` and `accept` copy the finding's resolved fields onto the matching
mirrored row in main. The match is the row identity (report, model, recorded) plus the
finding id (codex_verify.row_identity: the key plus the findings' unchanging fields, so two
runs sharing a whole-second key stay apart), and only a main row whose "worktree" names THIS
worktree: never the run number,
which differs per ledger, and never main's own review. No match, an ambiguous match or any
error warns on stderr and leaves the worktree write standing; the result carries
"mirrored": true, false, or null outside a linked worktree.
EXIT CODES (2026-12-02): 0 written (and mirrored where there is a mirror); 2 nothing written;
3 written in the worktree but main's mirror NOT updated, code "written_not_mirrored", with the
command that reruns the mirror on stdout and stderr. Before, case 3 exited 0 with
mirrored:false, which read as success.

A DISPOSITION OF A WORKTREE'S RUN IS WRITTEN FROM THAT WORKTREE (2026-11-24, S4b). Run from
the main checkout on a mirrored row whose worktree still exists, `set` and `accept` refuse,
write nothing, and print the command to run there: that path writes the worktree's copy,
which the pre-push gate run from the worktree reads, and mirrors it to main. Before this, a
set from main changed main's mirror only, and the worktree's gate kept refusing on an "open"
P0 (L2, overnight 2026-11-24). It refuses instead of writing the worktree's copy from main,
because that would be a second row matcher, run in reverse, that has to agree with
mirror_to_main. A row whose worktree is gone is written in main as before.

THE CLI RUNS THAT COMMAND ITSELF (drain-1203, 2026-12-02). When main records the run's number
in the worktree (worktree_run), `set` and `accept` from main write through the worktree's own
path at that number, as the printed command does, and report "ran_in_worktree" and
"worktree_addr"; 28 refusals were pasted back by hand before this. With no recorded number the
refusal stands (the address in the worktree is unknown). A library caller still gets the
refusal, as WorktreeRun (a ValueError).
"""
import argparse
import json
import os
import shlex
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import inbox_lock  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]
LEDGER_NAME = ".cross-model-ledger.jsonl"

# Matches the vocabulary in .claude/skills/verify/SKILL.md: a finding stays open
# until someone marks it fixed, rejected with a reason, or parked with a reason.
DISPOSITIONS = ("fixed", "rejected", "parked")

# The fields an acceptance writes. Listed once so set_disposition clears exactly these.
ACCEPT_FIELDS = ("accepted_by", "accepted_at", "accepted_why")
# accepted_by for the P0s that were parked before acceptance existed, grandfathered
# in one pass on the user's decision (2026-10-14) so core files did not all start blocking.
LEGACY_ACCEPTOR = "legacy-2026-10-14"
# What set/accept write on a finding: copied verbatim onto main's mirror, never recomputed,
# so the two copies cannot differ by a timestamp. A field absent here is removed there.
PARK_FIELDS = ("root_cause", "next_item")      # only on a park
AGREE_FIELDS = ("agreed_by", "agreed_family")  # only on a rejected P0
MIRRORED_FIELDS = (("disposition", "why", "dispositioned") + PARK_FIELDS + AGREE_FIELDS
                   + ACCEPT_FIELDS)


def ledger_path(repo_root: Path) -> Path:
    return repo_root / "tools" / LEDGER_NAME


def read_lines(path: Path) -> list[str]:
    """Raw lines, kept verbatim.

    Deliberately NOT json-parsed here. cross_model_gate.read_ledger() silently skips a
    malformed row; a writer that did the same would DELETE it on rewrite. Unparseable
    lines are passed through untouched.
    """
    if not path.is_file():
        return []
    return [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]


def parse_addr(addr: str) -> tuple[int, str]:
    """'1.F3' -> (1, 'F3'). Raises ValueError on anything else."""
    run, sep, fid = addr.partition(".")
    if not sep or not run.strip() or not fid.strip():
        raise ValueError(f"address must be '<run>.<finding id>', got {addr!r}")
    if not run.strip().isdigit():
        raise ValueError(f"run number must be a positive integer, got {run!r}")
    n = int(run.strip())
    if n < 1:
        raise ValueError(f"run number is 1-based, got {n}")
    return n, fid.strip()


def _findings(repo_root: Path):
    """(run number, row, finding) for every finding dict in this checkout's ledger.

    The one reader behind `list`, `parked-debt` and `example-only`. Run numbers count every non-blank
    line, parsed or not, so an address stays the same when a row is unreadable.
    """
    for i, line in enumerate(read_lines(ledger_path(repo_root)), start=1):
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(row, dict):
            continue
        for f in row.get("findings") or []:
            if isinstance(f, dict):
                yield i, row, f


def collect(repo_root: Path, only_open: bool = False,
            severity: str | None = None,
            unlocated_only: bool = False,
            parked_only: bool = False) -> list[dict]:
    """Every finding, addressed. Malformed rows contribute nothing but are not lost."""
    out = []
    for i, row, f in _findings(repo_root):
        disp = (f.get("disposition") or "").strip()
        if only_open and disp:
            continue
        if severity and str(f.get("severity") or "") != severity:
            continue
        if unlocated_only and (f.get("location") or "").strip():
            continue
        if parked_only and disp != "parked":
            continue
        out.append({
            "addr": f"{i}.{f.get('id')}",
            "run": i,
            "recorded": row.get("recorded"),
            "target": row.get("target"),
            "paths": list(row.get("paths") or []),
            "report": row.get("report"),
            "severity": f.get("severity"),
            # None on every row written before 2026-09-06. A finding with no
            # location cannot be verified at path:line, which is what the review
            # protocol requires before anything acts on it.
            "location": f.get("location"),
            "summary": f.get("summary"),
            "disposition": disp or None,
            "why": f.get("why"),
            "root_cause": f.get("root_cause"),
            "next_item": f.get("next_item"),
            "accepted_by": f.get("accepted_by"),
            "agreed_by": f.get("agreed_by"),
        })
    return out


# parked-debt buckets, least accepted first. A duplicate copy keeps the less accepted one.
DEBT_BUCKETS = ("not_accepted", "legacy_only", "specific")


def parked_debt(repo_root: Path) -> dict:
    """Count the parked P0s in this checkout's ledger by what they rest on. Read-only.

    Buckets: "specific" (accepted with a reason for that finding), "legacy_only" (accepted
    only by the 2026-10-14 blanket pass, LEGACY_ACCEPTOR) and "not_accepted" (still
    blocking pushes to its paths). Before this, the split was counted by hand each time.

    It reads the same ledger as `list --parked`, through the same reader. A run that
    appears more than once in that ledger (main can hold a worktree run's mirror twice, one
    copy from before worktree_run existed) is one run by codex_verify.row_identity, so each
    finding is counted once; when the copies disagree, the less accepted copy decides the
    bucket, so the debt is never understated. From a linked worktree this counts the
    worktree's own ledger only, as `list` does; run it from the main checkout for the
    ledger every worktree mirrors into.
    """
    import codex_verify as cv     # its row identity; no second copy of it
    chosen: dict = {}             # (row identity, finding id) -> bucket rank
    seen = 0
    for _, row, f in _findings(repo_root):
        if (f.get("disposition") or "").strip() != "parked":
            continue
        if str(f.get("severity") or "") != "P0":
            continue
        seen += 1
        by = f.get("accepted_by")
        bucket = ("legacy_only" if by == LEGACY_ACCEPTOR
                  else "specific" if by else "not_accepted")
        rank = DEBT_BUCKETS.index(bucket)
        key = (cv.row_identity(row), str(f.get("id")))
        chosen[key] = min(rank, chosen.get(key, rank))
    ranks = list(chosen.values())
    return {"ledger": str(ledger_path(repo_root)), "total": len(chosen),
            **{b: ranks.count(n) for n, b in enumerate(DEBT_BUCKETS)},
            "duplicates_skipped": seen - len(chosen)}


def example_only(repo_root: Path) -> dict:
    """Open findings that name one input a check lets through, not the class of input
    (codex_verify marks them example_only, RULING Q278 a). /standup prints one line from this
    through standup_collect (RULING Q298 b). Read-only."""
    rows = [{"addr": f"{i}.{f.get('id')}", "severity": f.get("severity"),
             "location": f.get("location")} for i, _, f in _findings(repo_root)
            if f.get("example_only") is True and not (f.get("disposition") or "").strip()]
    return {"open_count": len(rows), "open": rows}


def live_worktree(row: dict) -> Path | None:
    """The linked worktree a mirrored row came from, while it still exists, else None."""
    wt = row.get("worktree")
    if not wt or not isinstance(wt, str):
        return None
    path = Path(wt)
    return path if (path / ".git").is_file() else None


class WorktreeRun(ValueError):
    """The refusal for a run whose worktree is live and whose position there is recorded.
    Its message is the paste-ready command; main() runs that command's write itself
    (drain-1203, friction row 2026-11-25..2026-12-02, 28 fires). The S4b reason for
    refusing still holds: nothing here writes the worktree's copy from main's row; the
    write goes through the worktree's own ledger path, exactly as the pasted command does.
    A library caller still gets the ValueError."""

    def __init__(self, message: str, worktree: Path, addr: str, run: int = 0,
                 identity: tuple = ()):
        super().__init__(message)
        self.worktree = worktree
        self.addr = addr
        self.run = run                  # the run's number in the worktree's ledger
        self.identity = identity        # codex_verify.row_identity of main's row


def same_repository(a: Path, b: Path) -> bool:
    """True when both paths are checkouts of one repository: they resolve to the same main
    checkout through vault_paths.main_checkout, the one definition of that lookup. A
    directory whose .git file points nowhere valid resolves to itself, so it never matches
    another checkout (Codex 2336.F1)."""
    from vault_paths import main_checkout
    return main_checkout(Path(a)).resolve() == main_checkout(Path(b)).resolve()


def rerun_refusal(root: Path, moved: "WorktreeRun") -> dict | None:
    """Why main must not rerun this write in the worktree, or None when it may.
    (1) The directory must be a worktree of THIS repository (Codex 2336.F1): a row can name
    any directory holding a .git file. (2) The worktree's run at the recorded number must be
    the run main's row mirrors (Fable 2251497cb6 F1): a stale row whose worktree path was
    reused would otherwise disposition a different run's finding there."""
    import codex_verify as cv
    if not same_repository(root, moved.worktree):
        return {"error": f"{moved.worktree} is not a worktree of this repository (its git "
                         f"common dir differs); nothing was written.",
                "code": "worktree_not_this_repo"}
    if cv.worktree_runs(moved.worktree).get(moved.run) != moved.identity:
        return {"error": f"run {moved.run} in {moved.worktree} is not the run main's row "
                         f"mirrors (different report, model, time or findings); nothing was "
                         f"written. Find the run with: cd {shlex.quote(str(moved.worktree))} "
                         f"&& PYTHONIOENCODING=utf-8 python3 tools/finding_write.py list",
                "code": "worktree_row_mismatch"}
    return None


def worktree_command(row: dict, fid: str, verb_args: list[str]) -> str:
    """The refusal text: where to run this write instead, as a command to paste."""
    wt = live_worktree(row)
    # EVERY printed command starts with the cd (org b7, S4b Grok r1 F1): run numbers differ
    # per ledger, so a command pasted without it, from main, edits main's row at that number.
    here = f"cd {shlex.quote(str(wt))} && PYTHONIOENCODING=utf-8 python3 tools/finding_write.py"
    rest = " ".join(shlex.quote(a) for a in verb_args[1:])
    run = row.get("worktree_run")
    if isinstance(run, int) and not isinstance(run, bool):
        return (f"this run belongs to the worktree {wt}, whose own ledger copy the pre-push "
                f"gate reads; nothing was written. Run it there (it mirrors to main): "
                f"{here} {verb_args[0]} {run}.{fid} {rest}")
    return (f"this run belongs to the worktree {wt}, whose own ledger copy the pre-push gate "
            f"reads; nothing was written. Main does not record the run's number there, so "
            f"find it with: {here} list (report={row.get('report')!r}, "
            f"recorded={row.get('recorded')!r}), then run: {here} {verb_args[0]} "
            f"<run>.{fid} {rest}")


def _edit_finding(repo_root: Path, addr: str, apply, verb_args: list[str] | None = None) -> dict:
    """Resolve `addr` to exactly one finding and let `apply(finding, row)` change it in place,
    under the ledger lock. `apply` raises to abort; nothing is written on any error.
    Returns {"row": a copy of the edited row, "lines": the ledger's run count}, from which
    the mirror reads the run's identity and checks main's recorded positions.
    """
    run_no, fid = parse_addr(addr)
    path = ledger_path(repo_root)

    # LOCK-GUARDED READ-MODIFY-WRITE.
    #
    # The original rewrote the whole ledger from an unlocked snapshot. os.replace makes the
    # RENAME atomic for readers; it does NOT make the read-modify-write atomic against
    # other writers, and this file is append-only shared state. Two effects, both silent:
    #
    #   1. Two dispositions read version V, each changes a different finding, and the
    #      second replacement restores its stale copy of the first one. Both print success.
    #   2. A cross_model_gate.append_row() landing between the read and the replace is
    #      absent from the snapshot and is DELETED by it -- an audit row destroyed by a
    #      command that reports success.
    #
    # It also used a SHARED temp path (`<ledger>.tmp`), so two overlapping writers could
    # have one install the other's bytes and then report its own in-memory result -- a
    # disposition printed for finding A while the file records a change to B.
    #
    # atomic_update closes all of it: it holds the advisory lock across read/transform/
    # write, re-stats immediately before committing so a writer that does NOT take the
    # lock is detected rather than clobbered, and writes through a UNIQUE mkstemp temp in
    # the same directory with fsync before replace.
    #
    # Reusing inbox_lock rather than adding a third lock: its docstring already describes
    # exactly this defect for data/inbox.md, and a second implementation of the same
    # primitive is how the two drift apart.
    # Found by adversarial cross-model verification 2026-09-06 (F1, P0):
    # output/analysis/090626-codex-tools-finding-write-py-does-it-atomical.md

    def _transform(text: str) -> str:
        # Deliberately re-derived from `text` on EVERY call, not closed over from an
        # earlier read: atomic_update may invoke this more than once (it retries when it
        # detects an external write), and reusing a stale parse is the bug being fixed.
        lines = [ln for ln in text.splitlines() if ln.strip()]
        if run_no > len(lines):
            raise KeyError(f"no run {run_no}: the ledger has {len(lines)} row(s)")

        line = lines[run_no - 1]
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise KeyError(f"run {run_no} is not valid JSON and cannot be edited") from exc
        if not isinstance(row, dict):
            raise KeyError(f"run {run_no} is not an object")
        if verb_args is not None and from_main and live_worktree(row) is not None:
            msg = worktree_command(row, fid, verb_args)
            run = row.get("worktree_run")
            if isinstance(run, int) and not isinstance(run, bool):
                raise WorktreeRun(msg, live_worktree(row), f"{run}.{fid}", run,
                                  cv.row_identity(row))
            raise ValueError(msg)

        # EXACTLY ONE match, never "the first". (F2, P1.) Nothing rejects duplicate ids at
        # ingest, so a model emitting two findings called F1 makes `collect()` advertise
        # both at the same address while a first-match write silently pins the earlier one
        # forever: after it is dispositioned the second can never be selected, and --force
        # just rewrites the first again. Failing loudly is the only honest answer, because
        # the address genuinely does not identify one record.
        matches = [f for f in (row.get("findings") or [])
                   if isinstance(f, dict) and str(f.get("id")) == fid]
        if not matches:
            raise KeyError(f"run {run_no} has no finding {fid!r}")
        if len(matches) > 1:
            raise KeyError(
                f"run {run_no} has {len(matches)} findings with id {fid!r}, so {addr!r} "
                f"does not identify one record. Fix the duplicate ids in the ledger row "
                f"before dispositioning it.")
        apply(matches[0], row)
        ident["row"] = json.loads(json.dumps(row))      # a copy: the identity is read later
        ident["lines"] = len(lines)
        lines[run_no - 1] = json.dumps(row, ensure_ascii=False)
        return "\n".join(lines) + "\n"

    import codex_verify as cv     # its worktree test; no second copy of it
    from_main = not cv._is_linked_worktree(Path(repo_root).resolve())
    ident: dict = {}
    inbox_lock.atomic_update(path, _transform)
    return ident


def set_args(disposition: str, why: str, fields: dict) -> list[str]:
    """The options of a `set`, for a command that is printed to be run again."""
    args = ["--disposition", disposition, "--why", why]
    for flag, key in (("--root-cause", "root_cause"), ("--next-item", "next_item"),
                      ("--agreed-by", "agreed_by")):
        if fields.get(key):
            args += [flag, fields[key]]
    return args


def park_command(addr: str) -> str:
    """The whole command for a park, with the file form for each text value."""
    where = shlex.quote(addr)
    return (f"PYTHONIOENCODING=utf-8 python3 tools/finding_write.py set {where} "
            f'--disposition parked --why "$(cat -- <file:why>)" '
            f'--root-cause "$(cat -- <file:root_cause>)" --next-item <id>')


def check_park(repo_root: Path, addr: str, root_cause: str | None, next_item: str | None) -> dict:
    """The PARK_FIELDS of a park, or ValueError with the command to use.

    The item is looked up in the main checkout: a linked worktree has no data/."""
    from vault_paths import main_checkout
    import workstream_write as ww
    folder = Path(main_checkout(Path(repo_root))).resolve() / "data" / "workstreams"
    how = (f"The items are in {folder}. Use: {park_command(addr)} . The id of an existing item: "
           "PYTHONIOENCODING=utf-8 python3 tools/workstream_write.py done FILE --list . A new "
           "item: tools/workstream_write.py add-next, which prints its id.")
    cause, item = (root_cause or "").strip(), (next_item or "").strip()
    if not cause or len(cause.splitlines()) > 1:
        raise ValueError(f"a park needs --root-cause, one sentence on one line that says what "
                         f"produced the fault. {how}")
    if not item:
        raise ValueError(f"a park needs --next-item, the open next item that will fix the root "
                         f"cause. {how}")
    unread = []
    for path in sorted(folder.glob("*.md")):
        try:
            if any(i["id"] == item for i in ww.list_open(path)["open"]):
                return {"root_cause": cause, "next_item": item}
        except (ww.WriteError, OSError, UnicodeDecodeError):
            unread.append(path.name)       # a closed workstream has no next block
    raise ValueError(f"{item!r} is the id of no open next item in {folder}. {how}"
                     + (f" No readable next block in: {', '.join(unread)}" if unread else ""))


def rejection_claim(row: dict, finding: dict) -> str:
    """The one claim whose RIGHT verdict lets this P0 be rejected, on one line.

    It names the review as well as the defect, so an answer about one finding is never read
    as an answer about another. The second sentence is there because 4 rejected P0s were
    true and had been called known, chosen or already on main."""
    text = (f"The defect described here does not exist. It would still exist if it were known, "
            f"chosen, already on main or less serious than P0. The defect: "
            f"{finding.get('location') or 'no location'}: {finding.get('summary')} "
            f"(finding {finding.get('id')} of {row.get('report')}, {row.get('recorded')})")
    return " ".join(text.split())


def check_agreement(repo_root: Path, addr: str, row: dict, finding: dict,
                    agreed_by: str | None) -> dict:
    """The AGREE_FIELDS of a rejected P0, or ValueError with both ways out.

    Families are read through cross_model_gate, so this and the push gate count one provider
    the same way, and the family that wrote the work agrees only in its stand-in window."""
    import cross_model_gate as gate
    from vault_paths import main_checkout
    claim = rejection_claim(row, finding)

    def refuse(problem: str) -> ValueError:
        return ValueError(
            f"{addr} is a P0: {problem}. Rejecting it needs --agreed-by <run>.<claim number>: "
            f"the run in the main checkout's ledger of a review by another model family that "
            f"marked the claim below RIGHT. Ask for it with:\n"
            f"PYTHONIOENCODING=utf-8 python3 tools/codex_verify.py --model <codex|grok> "
            f'--target "$(cat -- <file:target>)" --paths "$(cat -- <file:path>)" '
            f'--claim "$(cat -- <file:claim>)"\n'
            f"If the defect is real, park it with:\n{park_command(addr)}\nThe claim: {claim}")

    if agreed_by is None:
        raise refuse("no agreeing review was named")
    try:
        run_no, number = parse_addr(agreed_by)
    except ValueError as exc:
        raise refuse(f"--agreed-by: {exc}") from exc
    lines = read_lines(ledger_path(Path(main_checkout(Path(repo_root)))))
    try:
        review = json.loads(lines[run_no - 1])
    except (IndexError, json.JSONDecodeError):
        review = None
    if not isinstance(review, dict):
        raise refuse(f"the main ledger has no readable review at run {run_no}")
    asked = next((c for c in review.get("claims") or [] if str(c.get("claim")) == number), None)
    if asked is None:
        raise refuse(f"run {run_no} was asked no claim {number}")
    if not gate.row_is_usable(review):
        raise refuse(f"the review at run {run_no} did not finish")
    family = gate.row_model(review)
    if family == gate.row_model(row):
        raise refuse(f"run {run_no} is by {family}, the same model family that raised it")
    if family == gate.AUTHOR_FAMILY and not gate.fable_standin_active():
        raise refuse(f"run {run_no} is by {family}, the family that wrote the work")
    if " ".join(str(asked.get("text")).split()) != claim:
        raise refuse(f"claim {agreed_by} is not the claim about this finding")
    if asked.get("verdict") != "RIGHT":
        raise refuse(f"claim {agreed_by} was answered {asked.get('verdict') or 'with no verdict'}")
    return {"agreed_by": f"{run_no}.{number}", "agreed_family": family}


def set_disposition(repo_root: Path, addr: str, disposition: str, why: str,
                    force: bool = False, root_cause: str | None = None,
                    next_item: str | None = None, agreed_by: str | None = None) -> dict:
    """Write one disposition. Returns the updated finding.

    Raises KeyError if the address does not resolve, ValueError on a bad input or on
    an already-dispositioned finding without force. Nothing is written on any error.
    """
    if disposition not in DISPOSITIONS:
        raise ValueError(f"disposition must be one of {', '.join(DISPOSITIONS)}, "
                         f"got {disposition!r}")
    if not why or not why.strip():
        raise ValueError("--why is required and may not be blank")
    if disposition == "parked":
        park = check_park(repo_root, addr, root_cause, next_item)
    elif root_cause is not None or next_item is not None:
        raise ValueError("--root-cause and --next-item go with --disposition parked only")
    else:
        park = {}
    captured: dict = {}

    def _apply(target: dict, row: dict) -> None:
        existing = (target.get("disposition") or "").strip()
        if existing and not force:
            accepted = (f" It is ACCEPTED by {target.get('accepted_by')}: --force also "
                        f"clears that acceptance." if target.get("accepted_by") else "")
            raise ValueError(
                f"{addr} is already dispositioned {existing!r}; pass --force to change it."
                f"{accepted} "
                "Silently flipping a recorded decision is how the record stops meaning "
                "anything.")
        agree = {}
        if disposition == "rejected" and str(target.get("severity") or "") == "P0":
            agree = check_agreement(repo_root, addr, row, target, agreed_by)
        elif agreed_by is not None:
            raise ValueError("--agreed-by goes with --disposition rejected on a P0 only")

        target["disposition"] = disposition
        target["why"] = why.strip()
        target["dispositioned"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        # An acceptance was given for the decision it was given on. Any new decision,
        # including parking again, needs a new one.
        for k in ACCEPT_FIELDS + PARK_FIELDS + AGREE_FIELDS:
            target.pop(k, None)
        target.update({**park, **agree})
        captured["fields"] = {k: target[k] for k in MIRRORED_FIELDS if k in target}
        captured["result"] = {
            "addr": addr, "severity": target.get("severity"),
            "summary": target.get("summary"), "disposition": disposition,
            "why": target["why"], **park, **agree,
            "dispositioned": target["dispositioned"]}

    # One hold of this ledger's lock across the write AND the main update (Codex
    # findings-durable r1 F1): otherwise a second session can write and mirror in between,
    # and this call's older fields then overwrite main. The lock is reentrant, and only
    # this path nests a main lock inside a worktree lock, so the order is always the same.
    verb = ["set", *set_args(disposition, why.strip(), {**park, "agreed_by": agreed_by}),
            *(["--force"] if force else [])]
    with inbox_lock.file_lock(ledger_path(repo_root)):
        return _with_mirror(repo_root, addr, _edit_finding(repo_root, addr, _apply, verb),
                            captured)


def accept(repo_root: Path, addr: str, why: str, by: str = "owner") -> dict:
    """Accept a PARKED P0 so it stops blocking pushes. Returns the updated finding.

    Only a parked P0 can be accepted. An open P0 must be parked first, so the reason for
    deferring it and the decision to ship it are two separate records. Raises KeyError
    if the address does not resolve, ValueError otherwise. Nothing is written on error.
    """
    if not why or not why.strip():
        raise ValueError("--why is required and may not be blank")
    captured: dict = {}

    def _apply(target: dict, _row: dict) -> None:
        if str(target.get("severity") or "") != "P0":
            raise ValueError(f"{addr} is {target.get('severity')!r}; only a P0 blocks, "
                             "so only a P0 needs accepting")
        disp = (target.get("disposition") or "").strip()
        if disp != "parked":
            raise ValueError(f"{addr} is {disp or 'open'!r}, not parked. Park it first "
                             f"with: {park_command(addr)}")
        if target.get("accepted_by"):
            raise ValueError(f"{addr} is already accepted by {target['accepted_by']!r}")
        target["accepted_by"] = by
        target["accepted_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        target["accepted_why"] = why.strip()
        captured["fields"] = {k: target[k] for k in MIRRORED_FIELDS if k in target}
        captured["result"] = {
            "addr": addr, "severity": target.get("severity"),
            "summary": target.get("summary"), "disposition": disp,
            **{k: target[k] for k in ACCEPT_FIELDS}}

    # One hold of this ledger's lock across the write AND the main update (Codex
    # findings-durable r1 F1): otherwise a second session can write and mirror in between,
    # and this call's older fields then overwrite main. The lock is reentrant, and only
    # this path nests a main lock inside a worktree lock, so the order is always the same.
    verb = ["accept", "--why", why.strip()]
    with inbox_lock.file_lock(ledger_path(repo_root)):
        return _with_mirror(repo_root, addr, _edit_finding(repo_root, addr, _apply, verb),
                            captured)


class _NotMirrored(Exception):
    """The main checkout has no single mirrored row and finding to update."""


def _with_mirror(repo_root: Path, addr: str, edited: dict, captured: dict) -> dict:
    """Mirror the worktree write to main and add what happened to the result."""
    run_no, fid = parse_addr(addr)
    row = edited["row"]
    return {**captured["result"],
            "row": {k: row.get(k) for k in ("report", "model", "recorded")},
            "mirrored": mirror_to_main(repo_root, row, fid, captured["fields"],
                                       run_no=run_no, wt_runs=edited["lines"])}


class _PositionMismatch(_NotMirrored):
    """Main's recorded worktree_run disagrees with this worktree's ledger: fail closed."""


def mirror_to_main(repo_root: Path, wt_row: dict, fid: str, fields: dict,
                   run_no: int | None = None, wt_runs: int | None = None) -> bool | None:
    """Copy a worktree finding's resolved fields onto main's mirror of the same row.

    None: `repo_root` is not a linked worktree, so there is no other copy. True: main's
    mirror was updated. False: it was not, and stderr says why. Never raises, because the
    worktree write has already happened and stands on its own.
    """
    import codex_verify as cv     # its resolver and test interlock; no second copy of either
    root = Path(repo_root).resolve()
    if not cv._is_linked_worktree(root):
        return None
    ident = cv.row_identity(wt_row)
    report, model, recorded = ident[:3]
    where = f"report={report!r} model={model!r} recorded={recorded!r} finding {fid}"
    try:
        main = cv._main_checkout(root)
        if main is None:
            return None
        main = Path(main).resolve()
        if os.environ.get("PYTEST_CURRENT_TEST") and main in cv._real_ledger_roots():
            raise _NotMirrored("not writing a real ledger inside a test run; "
                               "use a tmp main checkout")

        def _transform(text: str) -> str:
            lines = [ln for ln in text.splitlines() if ln.strip()]
            ours = []                     # every mirror row from THIS worktree
            for i, line in enumerate(lines):
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if (isinstance(row, dict) and row.get("worktree")
                        and Path(row["worktree"]).resolve() == root):
                    ours.append((i, row))
            # Part B amendment 2: a mirror made since then records its run's position in this
            # worktree's ledger (worktree_run), the only thing that tells apart two runs with
            # identical content (Codex findings-durable r2 F1). A position that disagrees
            # with this ledger means positions shifted, so the sync fails closed.
            placed = [(i, r) for i, r in ours if r.get("worktree_run") is not None]
            past = [r["worktree_run"] for _, r in placed if r["worktree_run"] > wt_runs]
            if past:
                raise _PositionMismatch(f"main records worktree_run {past[0]}, past the end "
                                        f"of this worktree's {wt_runs}-run ledger")
            at_run = [(i, r) for i, r in placed if r["worktree_run"] == run_no]
            if at_run:
                if len(at_run) > 1 or cv.row_identity(at_run[0][1]) != ident:
                    raise _PositionMismatch(f"main's mirror at run {run_no} has a different "
                                            f"identity from this worktree's run {run_no}")
                hits = at_run
            else:
                moved = [r["worktree_run"] for _, r in placed if cv.row_identity(r) == ident]
                if moved:
                    raise _PositionMismatch(f"main records this run at run {moved[0]}, but "
                                            f"the address is run {run_no}")
                hits = [(i, r) for i, r in ours
                        if r.get("worktree_run") is None and cv.row_identity(r) == ident]
            if len(hits) != 1:
                raise _NotMirrored(f"{len(hits)} mirrored rows from this worktree match in "
                                   f"main's ledger (rows reviewed before the mirror have none)")
            i, row = hits[0]
            # Exactly one finding has this id: the match required main's findings to equal
            # the worktree row's (same ids, in order), and the worktree write has already
            # refused an id that is missing or duplicated there.
            target = next(f for f in row["findings"]
                          if isinstance(f, dict) and str(f.get("id")) == fid)
            for k in MIRRORED_FIELDS:
                if k in fields:
                    target[k] = fields[k]
                else:
                    target.pop(k, None)
            lines[i] = json.dumps(row, ensure_ascii=False)
            return "\n".join(lines) + "\n"

        inbox_lock.atomic_update(ledger_path(main), _transform)
        return True
    except _PositionMismatch as exc:
        print(f"finding_write: REFUSED: main's mirror not updated, its recorded position "
              f"disagrees with this worktree ({where}): {exc}. Nothing written to main; "
              f"the worktree write stands.", file=sys.stderr)
        return False
    except Exception as exc:      # the worktree write stands; only main's copy is stale
        print(f"finding_write: warning: disposition not mirrored to the main checkout "
              f"({where}): {exc}", file=sys.stderr)
        return False


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo-root", default=str(REPO_ROOT))
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_list = sub.add_parser("list", help="show findings and their addresses")
    p_list.add_argument("--open", action="store_true", dest="only_open",
                        help="only findings nobody has dispositioned")
    p_list.add_argument("--severity", default=None, help="filter, e.g. P0")
    p_list.add_argument("--unlocated", action="store_true", dest="unlocated_only",
                        help="only findings with no path:line (unverifiable as written)")
    p_list.add_argument("--parked", action="store_true", dest="parked_only",
                        help="only findings verified real and deliberately deferred")

    p_set = sub.add_parser("set", help="disposition one finding")
    p_set.add_argument("addr", help="'<run>.<finding id>', e.g. 1.F3")
    p_set.add_argument("--disposition", required=True, choices=DISPOSITIONS)
    p_set.add_argument("--why", required=True,
                       help="the reason, recorded alongside the disposition")
    p_set.add_argument("--root-cause", default=None,
                       help="parked only, required: one sentence on what produced the fault")
    p_set.add_argument("--next-item", default=None,
                       help="parked only, required: the id of the open next item that fixes it")
    p_set.add_argument("--agreed-by", default=None,
                       help="rejected P0 only, required: <run>.<claim number> in the main ledger, "
                            "the claim another model family marked RIGHT")
    p_set.add_argument("--force", action="store_true",
                       help="overwrite an existing disposition")

    p_acc = sub.add_parser("accept", help="the user only: let a parked P0 stop blocking pushes")
    p_acc.add_argument("addr", help="'<run>.<finding id>', e.g. 1.F3")
    p_acc.add_argument("--why", required=True,
                       help="why this debt may ship unpaid, recorded on the finding")

    sub.add_parser("parked-debt", help="read-only: count parked P0s by what accepted them")
    sub.add_parser("example-only",
                   help="read-only: open findings that name one input, not the class")

    args = ap.parse_args(argv)
    root = Path(args.repo_root).resolve()

    if args.cmd == "list":
        found = collect(root, only_open=args.only_open, severity=args.severity,
                        unlocated_only=args.unlocated_only,
                        parked_only=args.parked_only)
        print(json.dumps({"count": len(found), "findings": found}, indent=2))
        return 0
    if args.cmd == "parked-debt":
        print(json.dumps(parked_debt(root), indent=2))
        return 0
    if args.cmd == "example-only":
        print(json.dumps(example_only(root)))
        return 0

    def _write(at: Path, addr: str) -> dict:
        if args.cmd == "accept":
            return accept(at, addr, args.why)
        return set_disposition(at, addr, args.disposition, args.why, force=args.force,
                               root_cause=args.root_cause, next_item=args.next_item,
                               agreed_by=args.agreed_by)

    try:
        try:
            result = _write(root, args.addr)
        except WorktreeRun as moved:
            # The command the refusal printed, run here: the worktree's ledger at the
            # worktree's own run number, which mirrors to main. Only for a worktree of THIS
            # repository (Codex 2336.F1): a row can name any directory with a .git file.
            refusal = rerun_refusal(root, moved)
            if refusal:
                err = json.dumps(refusal)
                print(err)
                print(err, file=sys.stderr)
                return 2
            result = _write(moved.worktree.resolve(), moved.addr)
            result["ran_in_worktree"] = str(moved.worktree)
            result["worktree_addr"] = moved.addr
    except (KeyError, ValueError) as exc:
        # args[0], not str(exc): str() of a KeyError wraps it in quotes, and stripping them
        # also cut the closing quote off a refusal's command (S4b).
        # On stdout AND stderr, exit 2 (drain-1203 B6). stderr alone left stdout empty, and a
        # caller parsing stdout got "Expecting value: line 1 column 1" instead of the reason
        # (friction row 2026-11-26..2026-12-01, 20 fires). pipe_write's contract since
        # 5f22a203. The exit code, not the stream, says it failed.
        err = json.dumps({"error": str(exc.args[0]) if exc.args else str(exc)})
        print(err)
        print(err, file=sys.stderr)
        return 2
    if result.get("mirrored") is False:
        # Not silent (Fable 2251497cb6 F2, unparked by the org 2026-12-02): exit 0 with
        # mirrored:false read as success while main kept the old disposition. Exit 3 is not
        # exit 2: the worktree write HAPPENED and stands; only main's copy is behind.
        where = result.get("worktree_addr") or args.addr
        wt = result.get("ran_in_worktree") or str(root)
        rerun = (f"cd {shlex.quote(wt)} && PYTHONIOENCODING=utf-8 python3 tools/finding_write.py "
                 f"set {where} "
                 + shlex.join(set_args(str(result.get("disposition")),
                                       str(result.get("why") or ""), result)) + " --force"
                 if args.cmd == "set" else None)
        if rerun is None:
            # accept (Fable 2304089870 F1): no command re-mirrors an acceptance, and `set`
            # pops ACCEPT_FIELDS, so a set "rerun" would delete the acceptance here too.
            row = result.get("row") or {}
            main_row = (args.addr if result.get("ran_in_worktree") else
                        f"the main-ledger mirror of report={row.get('report')!r} "
                        f"model={row.get('model')!r} recorded={row.get('recorded')!r}, "
                        f"finding {parse_addr(where)[1]}")
            result["code"] = "written_not_mirrored"
            result["warning"] = (f"the acceptance in {wt} ({where}) stands, but main's mirror was "
                                 f"NOT updated. No command re-mirrors an acceptance: do NOT run "
                                 f"set (it clears the acceptance). For Nick: main's row "
                                 f"{main_row} still lacks the acceptance.")
            print(json.dumps(result, indent=2))
            print(json.dumps({"code": "written_not_mirrored", "warning": result["warning"]}),
                  file=sys.stderr)
            return 3
        result["code"] = "written_not_mirrored"
        result["warning"] = (f"the write in {wt} stands, but main's mirror was NOT updated; the "
                             f"mirror must be rerun: {rerun}")
        print(json.dumps(result, indent=2))
        print(json.dumps({"code": "written_not_mirrored", "warning": result["warning"]}),
              file=sys.stderr)
        return 3
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
