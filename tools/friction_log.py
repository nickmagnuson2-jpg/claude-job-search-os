#!/usr/bin/env python3
"""friction_log.py — append/query the friction ledger.

Ledger of small script/hook/template errors that burned a turn. One row per
logical friction: `append` updates the matching row in place (increment count,
extend the first..last date range) rather than adding a duplicate. `dedup`
collapses any legacy duplicate rows and drops false-positive auto-logged rows.
Counts occurrences across (surface, nature-keyword) matches and signals
promotion when threshold crossed.

Promotion ladder:
  1st fire  → row logged, no promotion
  2nd fire  → promotion_action="memory" (create feedback_<slug>.md)
  3rd fire  → promotion_action="script-patch" (mandatory structural fix)
              (a block:, tool: or bash: surface gets "model-habit" instead: no script to patch)

Usage:
  friction_log.py append <surface> <nature> [--fix <description>] [--kind <kind>]
  friction_log.py resolve <surface> <nature> [--note <text>]  # close a row, no count change
  friction_log.py list [--surface <name>] [--unpromoted] [--unresolved]
  friction_log.py query <text>     # fuzzy search nature/surface
  friction_log.py dedup [--dry-run]  # collapse duplicate rows + drop FP rows
  friction_log.py migrate-kinds --dry-run              # plan a Kind for every legacy row
  friction_log.py migrate-kinds --apply --expect-sha H  # apply the approved plan

EVENT KIND (7th column, 2026-11-22, B2 of the learning-loop build). Every row carries one
kind from learning_state.FRICTION_KINDS. Only the kinds in learning_state.COUNTING_KINDS
count toward the ladder; the others (a hook that blocked as designed, a harness event,
an entry that was not a friction) keep their history and stop counting. `append` writes
the kind into the row: --kind, else the kind its own markers state (a `block:<hook>`
surface is block-as-designed, a `harness:<kind>` surface is harness, an "FP:" nature is
false-positive-block; the auto-loggers write these markers), else "friction". A legacy row with an
empty Kind cell is a defect until `migrate-kinds` assigns one; the migration applies only
the plan whose SHA-256 the caller passes back, so the ledger cannot change between the
report the user approved and the write.

Examples:
  friction_log.py append living_log_append.py "rejects multi-line text" \\
      --fix "flattened newlines manually"
  friction_log.py list --surface check_voice_pure.py
  friction_log.py query "blockquote"

JSON-only output on stdout. Atomic write. Single-file ledger at
memory/friction-log.md, table after the "## Entries" marker.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from collections import Counter
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import friction_surface as fs  # shared surface/nature derivation (single source of truth)
from inbox_lock import LockTimeout, file_lock  # noqa: E402
import learning_state as ls  # the closed set of event kinds (single source of truth)

REPO_ROOT = Path(__file__).resolve().parents[1]
LEDGER = Path(os.environ.get(
    "FRICTION_LEDGER", str(REPO_ROOT / "memory" / "friction-log.md")))
ENTRIES_MARKER = "## Entries"
# Every writing command is a read-modify-write of LEDGER, run by two auto-logging hooks
# as well as by hand, so concurrent runs used to lose rows while each printed ok (MERGED
# item 7; 20 parallel appends kept 18, 14 and 15 rows on 2026-11-27). The lock is
# inbox_lock.file_lock keyed on the ledger's own path. Its timeout stays under the 10 s
# subprocess timeout log_tool_failure.py gives this script, so a held lock ends in a clean
# error rather than a killed process.
LEDGER_LOCK_TIMEOUT_S = 5.0
WRITING_COMMANDS = {"append", "resolve", "dedup", "migrate-kinds", "close-stale"}

# A "row" is a markdown table row.
# Schema:
#   | Date | Surface | Nature | Fix | Occurrences | Promotion | Kind |
# Kind was added 2026-11-22. A legacy 6-cell row reads with kind "" (a defect until
# migrate-kinds runs), and every write emits this 7-column header.
HEADER = (
    "| Date | Surface | Nature | Fix | Occurrences | Promotion | Kind |\n"
    "|---|---|---|---|---|---|---|"
)

# What `append` starts from when there is no ledger (a new user's first entry).
NEW_LEDGER_TEXT = (
    "# Friction Log\n\n"
    "> Ledger of small script, hook and template errors that cost a turn. One row per logical\n"
    "> friction; `tools/friction_log.py append` adds a row or bumps the matching one.\n\n"
    + ENTRIES_MARKER + "\n\n" + HEADER + "\n"
)

# Stopwords stripped before keyword overlap; tuned for tech-error text.
STOPWORDS = {
    "the", "a", "an", "and", "or", "but", "on", "in", "for", "with", "of",
    "to", "is", "it", "that", "this", "be", "was", "are", "as", "at", "by",
    "not", "no", "from", "if", "then", "else", "when", "where", "which",
    "who", "what", "how", "why", "got", "get", "gets", "fix", "fixed",
    "error", "errors", "issue", "issues", "bug", "bugs",
}


def fail(msg: str, code: int = 1) -> "None":
    sys.stdout.write(json.dumps({"status": "error", "message": msg}) + "\n")
    sys.exit(code)


def ambiguous(reason: str, rows: list) -> "None":
    """A resolve that cannot pick one row changes nothing, so it exits 1 (swarm-120626c S1:
    an exit 0 here let a script of resolves pass on a row it never closed)."""
    sys.stdout.write(json.dumps({"status": "error", "action": "ambiguous", "reason": reason,
                                 "rows": rows}) + "\n")
    sys.exit(1)


def ok(payload: dict) -> "None":
    payload = {"status": "ok", **payload}
    sys.stdout.write(json.dumps(payload) + "\n")
    sys.exit(0)


# Path segments common to nearly every absolute path this ledger will ever see
# (repo root + macOS home-dir scaffolding). Left untouched, these tokenize as
# ordinary "significant" keywords and dominate the Jaccard similarity between
# two UNRELATED "file not found" errors that merely happen to live under the
# same repo — e.g. two different missing scripts under tools/ can hit Jaccard
# 0.75, well past DEDUP_THRESHOLD (0.6), silently merging distinct frictions
# into one inflated row. Stripped before tokenizing so only the distinguishing
# tail (the actual filename/subpath) drives matching. Origin: 2026-07-08
# friction-log audit — the bash:ls "career_scanner test path missing" row (17
# occurrences) traced back to exactly this over-clustering.
# Derived from REPO_ROOT (not hand-typed) so a relocated checkout can't
# silently desync the regex from the actual path — a hardcoded literal here
# would stop matching if the repo ever moved, quietly reintroducing the very
# over-clustering bug this fix exists to prevent, with no test catching it.
_PATH_NOISE_RE = re.compile(re.escape(str(REPO_ROOT)) + "/", re.IGNORECASE)

# The auto-capture wrapper text every PreToolUse-hook-block row shares
# verbatim, regardless of which specific thing was blocked: the "[auto]"/
# "[auto-stop]" provenance tag and the "PreToolUse:<Tool> hook error:
# [python3 .../check_X.py]:" invocation preamble. Left untouched, this
# boilerplate tokenizes into a dozen "significant" keywords (pretooluse, hook,
# error, python3, write, blocked, ...) shared by EVERY hook-block row, which
# is enough on its own to push two block events for DIFFERENT targets (e.g.
# check_voice_pure.py blocking two unrelated reflection files) to Jaccard 0.75
# — past DEDUP_THRESHOLD — over-merging distinct frictions into one inflated
# row. Same failure class as _PATH_NOISE_RE, different noise source. Origin:
# 2026-07-08 friction-log audit — the check_voice_pure.py row (25 occurrences)
# traced back to this.
_BOILERPLATE_NOISE_RE = re.compile(
    r"^\[auto[^\]]*\]\s*"
    r"|PreToolUse:\w+ hook error:\s*"
    r"|\[python3?\b[^\]]*\]:?",
    re.IGNORECASE,
)


def keywords(text: str) -> set[str]:
    """Lowercased significant words (len>=4, not in stopwords). Repo-root path
    scaffolding and hook-wrapper boilerplate are stripped first — see
    _PATH_NOISE_RE / _BOILERPLATE_NOISE_RE docstrings."""
    text = _PATH_NOISE_RE.sub(" ", text)
    text = _BOILERPLATE_NOISE_RE.sub(" ", text)
    tokens = re.findall(r"[a-z0-9_]+", text.lower())
    return {t for t in tokens if len(t) >= 4 and t not in STOPWORDS}


def normalize_surface(s: str) -> str:
    return s.strip().lower()


def atomic_write(path: Path, content: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".friction_log_")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(content)
        if path.exists():   # mkstemp makes 0600; keep the ledger's own mode
            os.chmod(tmp, path.stat().st_mode & 0o7777)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_ledger() -> tuple[str, str, list[str], str]:
    """Return (preamble, header_line, data_rows, trailing).

    Splits the ledger on the '## Entries' marker. Inserts header table if
    missing. data_rows are the raw '| ... |' lines after the header.
    """
    if not LEDGER.exists():
        fail(f"ledger not found: {LEDGER} (create it with the header block first)")

    raw = LEDGER.read_text(encoding="utf-8")
    if ENTRIES_MARKER not in raw:
        fail(f"ledger missing '{ENTRIES_MARKER}' marker")

    pre, post = raw.split(ENTRIES_MARKER, 1)
    pre = pre + ENTRIES_MARKER + "\n"

    # Find header table in post; if absent, plant it just below the marker.
    lines = post.splitlines()
    # Strip leading blank/comment lines up to first table-or-EOF
    header_idx = None
    for i, ln in enumerate(lines):
        if ln.startswith("| Date "):
            header_idx = i
            break
    if header_idx is None:
        return pre, HEADER, [], ""

    # Header row + separator row + data rows
    # The stored header is replaced by HEADER on every write, so the first write after the
    # Kind column was added upgrades a 6-column legacy header without touching any row.
    header_block = HEADER
    data_rows: list[str] = []
    trailing_lines: list[str] = []
    in_data = True
    for ln in lines[header_idx + 2:]:
        if in_data and ln.startswith("|"):
            data_rows.append(ln)
        else:
            in_data = False
            trailing_lines.append(ln)
    trailing = "\n".join(trailing_lines)
    return pre, header_block, data_rows, trailing


def parse_row(row: str) -> dict:
    cells = [c.strip() for c in row.strip().strip("|").split("|")]
    if len(cells) < 6:
        return {}
    return {
        "date": cells[0],
        "surface": cells[1],
        "nature": cells[2],
        "fix": cells[3],
        "occurrences": cells[4],
        "promotion": cells[5],
        "kind": cells[6] if len(cells) > 6 else "",
        "_raw": row,
    }


def format_row(d: dict) -> str:
    return (
        f"| {d['date']} | {d['surface']} | {d['nature']} | "
        f"{d['fix']} | {d['occurrences']} | {d['promotion']} | {d.get('kind', '')} |"
    )


# A friction's identity is its NATURE (the error produced), not which script
# surfaced it. When two rows' natures are near-identical (e.g. "command not found:
# python" on different scripts) they are the SAME logical friction even on a
# different surface. Same-surface rows still match at the looser find_matches
# threshold; cross-surface only counts when the nature is near-identical.
CROSS_SURFACE_MATCH = 0.6


def match_score(existing: dict, surface: str, nature_kw: set[str]) -> float:
    """0..1 match between an existing row and a candidate (surface, nature_kw)."""
    ex_kw = keywords(existing["nature"])
    if not ex_kw or not nature_kw:
        return 0.0
    overlap = len(ex_kw & nature_kw)
    if overlap == 0:
        return 0.0
    jac = overlap / len(ex_kw | nature_kw)  # Jaccard
    if normalize_surface(existing["surface"]) == normalize_surface(surface):
        return jac
    # Never across surfaces (RULING Q10, 2026-11-16): a near-identical nature on another
    # surface moved occurrences onto the wrong promotion count, e.g. an auto-mode classifier
    # timeout counted 12 times against check_public_pii.py. Each surface keeps its own count.
    return 0.0


def find_matches(rows: list[dict], surface: str, nature: str, threshold: float = 0.25):
    nature_kw = keywords(nature)
    scored = []
    for r in rows:
        s = match_score(r, surface, nature_kw)
        if s >= threshold:
            scored.append((s, r))
    scored.sort(key=lambda x: -x[0])
    return scored


# --- data-quality helpers (dedup / FP purge / promotion recompute) ---------

DEDUP_THRESHOLD = 0.6  # higher than append's match threshold: only collapse
                       # near-identical natures, keep distinct error messages apart.

# A row whose (auto-tag-stripped) nature matches any of these is NOT a real
# tool/script friction — it is test-runner output or success stdout that the
# auto-log hook captured by mistake. dedup drops these and reports each one.
FP_PATTERNS = [
    r"test session starts",
    r"\.\.\.\s*(ok|FAIL|ERROR|skipped)\b",  # unittest result line (with or without the (module) prefix)
    r"ResourceWarning",
    r"^Total messages:",
    r"^PDF written to\b",
    r"^-rw-",                 # `ls -l` listing line
    r"^[\w.\-/]+\.md$",       # bare filename echoed to stdout
    # echoed shell scaffolding the auto-log hook captured by mistake — not frictions:
    r"={3,}",                 # `echo "=== section header ==="`
    r"^\.{3,}",               # pytest progress dots (".........")
    r"\[\s*\d{1,3}%\]",       # pytest percent marker ("[100%]")
    r'^\s*"""',               # docstring / cat'd source first line
    r"^\?\?\s",               # `git status --porcelain` untracked line
    r"^\d+\s+/",              # `wc -l <path>` line ("151 /path/file")
    r"^\d+$",                 # bare count (e.g. `grep -c` → 0)
    r"Cancelled: parallel tool call",  # sibling-cancellation cascade, not its own friction
    r"unittest\.loader\._FailedTest",  # pytest collection-error node id, not a friction
]

AUTO_TAG_RE = re.compile(r"^\[auto[^\]]*\]\s*")


def strip_auto_tag(nature: str) -> str:
    return AUTO_TAG_RE.sub("", nature).strip()


def is_false_positive(nature: str, fix: str = "") -> bool:
    body = strip_auto_tag(nature)
    if any(re.search(p, body) for p in FP_PATTERNS):
        return True
    # Masked-benign PostToolUseFailure: exit code unresolved ("exit=?" in the
    # auto-logged fix text) AND the captured nature has no error signal —
    # almost always an earlier stage's successful stdout in a chained/piped
    # bash command. See friction_surface.looks_like_real_error and the
    # 2026-07-08 friction-log audit (On branch main / shebang-line / markdown
    # header rows all matched this shape). log_tool_failure.py now guards this
    # at capture time too; this is the retroactive-cleanup half via dedup.
    if "exit=?" in (fix or "") and not fs.looks_like_real_error(body):
        return True
    return False


def _dates_in(cell: str) -> list[str]:
    return re.findall(r"\d{4}-\d{2}-\d{2}", cell)


def _occ_int(cell: str) -> int:
    """Parse a row's running occurrence count; default 1 if unparseable."""
    m = re.search(r"\d+", cell or "")
    return int(m.group()) if m else 1


def first_seen(cell: str) -> str:
    ds = _dates_in(cell)
    return ds[0] if ds else cell.strip()


def date_cell(first: str, last: str) -> str:
    return first if first == last else f"{first}..{last}"


MODEL_HABIT_RUNG = "model-habit (rewrite or teach; not a hook patch)"

# Surfaces with no script to patch, so they top out at the model-habit rung: a hook that
# blocked as designed (`block:`, RULING Q9), a harness validation error on the model's own
# tool call (`tool:`), and a shell word misused (`bash:`). The last two: Nick, 2026-12-02
# 14:22, item 3 (data/workstreams/orchestration.md); 12 tool:* records with 496 occurrences
# sat on a script-patch rung nothing could satisfy (learning-friction-due.md C3).
MODEL_HABIT_PREFIXES = ("block:", "tool:", "bash:")


def is_model_habit_surface(surface: str) -> bool:
    return (surface or "").startswith(MODEL_HABIT_PREFIXES)


def promotion_for(occurrences: int, surface: str = "", kind: str = "") -> str:
    """The ladder rung for a row. A `block:<hook>` row is a hook that blocked AS DESIGNED, so
    it rides the model-habit ladder and never demands a patch to the hook (RULING Q9).
    A row whose kind does not count (learning_state.COUNTING_KINDS) never climbs: it keeps
    "—" however often it fires (Codex r1 F2, 2026-11-22). A legacy row with no kind yet
    keeps the old ladder until migrate-kinds assigns one."""
    if not_counting(kind) or occurrences <= 1:
        return "—"
    if occurrences == 2:
        return "memory (do now)"
    if is_model_habit_surface(surface):
        return MODEL_HABIT_RUNG
    return "script-patch (mandatory)"


DEFAULT_KIND = "friction"


def not_counting(kind: str) -> bool:
    """True for a known kind that does not count toward the ladder. An empty (legacy) or
    unknown kind is not claimed here: the reader reports those as defects."""
    return kind in ls.FRICTION_KINDS and not ls.counts(kind)


def resolve_kind(surface: str, nature: str, given: str | None) -> str:
    """The kind an appended event is stored with. An explicit `given` must be in
    FRICTION_KINDS and wins. Otherwise the event's own markers decide, because the
    auto-loggers (scan_transcript_failures, check_script_error_logged) never pass --kind:
    an "FP:" nature (HOOK_AUTHORING's manual false-positive form) is false-positive-block,
    a `block:<hook>` surface (friction_surface.derive_surface: a hook blocked) is
    block-as-designed, a `harness:<kind>` surface is harness. Anything else is a friction."""
    if given is not None:
        if given not in ls.FRICTION_KINDS:
            fail(f"--kind {given!r} is not one of {list(ls.FRICTION_KINDS)}")
        return given
    if nature.lstrip().upper().startswith("FP:"):
        return "false-positive-block"
    if surface.startswith("block:"):
        return "block-as-designed"
    if surface.startswith("harness:"):
        return "harness"
    return DEFAULT_KIND


def cmd_append(args: argparse.Namespace) -> None:
    surface = args.surface.strip()
    nature = args.nature.strip()
    fix = (args.fix or "—").strip().replace("\n", " ")
    if not surface or not nature:
        fail("surface and nature required")
    if "|" in surface or "|" in nature or "|" in fix:
        fail("'|' not allowed in fields (breaks table); use '/' or ';'")
    kind = resolve_kind(surface, nature, args.kind)
    # Only close-stale writes the stale form: it runs the half-life plan and the --expect-plan
    # digest, and the cell carries neither, so append cannot mint one (Codex 2580.F1, Grok
    # 2581.F1). Checked before anything is written, so a refusal leaves no ledger behind.
    if args.fix and is_stale_close(fix):
        fail("closure contract: a stale close is written only by close-stale. append --fix "
             "with a RESOLVED (stale: cell would close the row with no half-life check; run "
             "close-stale, or name the commit that changed the surface file")

    # Non-friction guard (D2-H1, 2026-06-01): test-runner output and success
    # stdout get swept in by the auto-log hooks (log_tool_failure.py on a failing
    # `pytest` exit; scan_transcript_failures.py on an is_error tool_result). A
    # failing test is dev signal, not a tool friction. Reject at this single
    # chokepoint — every logger (auto + manual + backfill) funnels through here —
    # reusing the same is_false_positive() the dedup pass uses.
    # A new user's first entry (SU-10a, 2026-11-29): memory/ is gitignored, so a fresh clone
    # has no ledger. Only append starts it; every other command still reports it absent.
    created = not LEDGER.exists()

    if is_false_positive(nature, fix):
        ok({"action": "skipped",
            "reason": "non-friction (test-runner or stdout output)",
            "surface": surface, "nature": nature[:120]})

    if created:
        atomic_write(LEDGER, NEW_LEDGER_TEXT)
    pre, header_block, data_rows, trailing = read_ledger()
    parsed = [parse_row(r) for r in data_rows]
    parsed = [p for p in parsed if p]

    # A row of another kind is a different event: never merge into it. A legacy row with no
    # kind yet takes this event's kind.
    matches = [m for m in find_matches(parsed, surface, nature)
               if m[1].get("kind", "") in ("", kind)]
    today = str(date.today())

    if matches:
        # Update the matched row IN PLACE: increment its running count and
        # extend its date range, instead of prepending a duplicate row. This
        # keeps the ledger at one row per logical friction.
        best = matches[0][1]
        # FL1 (L3 1202): the reader's parser, so a free-text count cell cannot stop appends.
        occurrences = _occ_int(best.get("occurrences", "1")) + 1
        new_row = {
            "date": date_cell(first_seen(best["date"]), today),
            "surface": best["surface"],
            "nature": best["nature"],
            "fix": fix if args.fix else reopened_fix(best["fix"], today),
            "occurrences": str(occurrences),
            "promotion": promotion_for(occurrences, best["surface"], kind),
            "kind": kind,
        }
        # Drop the old matched row, re-add the updated one at the top.
        new_rows = [format_row(new_row)] + [r for r in data_rows if r != best["_raw"]]
        matched_raw = [best["_raw"]]
    else:
        occurrences = 1
        new_row = {
            "date": today,
            "surface": surface,
            "nature": nature,
            "fix": fix,
            "occurrences": "1",
            "promotion": promotion_for(1, surface, kind),
            "kind": kind,
        }
        new_rows = [format_row(new_row)] + data_rows
        matched_raw = []
    if args.fix and ls.is_resolved(new_row["fix"]):
        # A closing Fix cell passes the closure contract, as resolve does (Grok 2578.F1).
        import learning_ledger as ll
        why = ll.close_defects("friction", "resolve", {"detail": new_row["fix"],
                                                        "surface": new_row["surface"]},
                               repo_root=REPO_ROOT)
        if why:
            fail("closure contract: " + "; ".join(why) + ". append --fix with a RESOLVED cell "
                 "closes the row: name the commit that changed the surface file, or log the "
                 "row open and close it with resolve")

    body = pre + "\n" + header_block + "\n" + "\n".join(new_rows)
    if trailing.strip():
        body += "\n" + trailing
    if not body.endswith("\n"):
        body += "\n"

    atomic_write(LEDGER, body)

    # Same ladder as the stored Promotion cell: a block:<hook> row tops out at model-habit, so
    # the consumer is never told to patch a hook that worked (Codex r3 F2, P0, 2026-11-16).
    promotion_action = (
        "none" if occurrences == 1 or not ls.counts(kind)
        else "memory" if occurrences == 2
        else "model-habit" if is_model_habit_surface(new_row["surface"])
        else "script-patch"
    )
    ok({
        "action": "updated" if matches else "appended",
        "occurrences": occurrences,
        "kind": kind,
        "counts": ls.counts(kind),
        "promotion_action": promotion_action,
        "matched_rows": matched_raw,
        "row": format_row(new_row),
        "created_file": created,
    })


RESOLVED_PREFIX = "RESOLVED"
REOPENED_PREFIX = "REOPENED"


def is_resolved(fix: str) -> bool:
    return fix.strip().startswith(RESOLVED_PREFIX)


def reopened_fix(fix: str, today: str) -> str:
    """The Fix cell after a re-fire that passed no --fix. A RESOLVED row reopens, keeping its
    old text: a re-fire means the friction is not fixed. Before 2026-11-25 a manual append on
    a RESOLVED row kept the marker, so the count rose while the row still read closed (the
    auto-loggers pass --fix and never hit this). Any other Fix is kept as is."""
    if not is_resolved(fix):
        return fix
    return f"{REOPENED_PREFIX} {today}; was: {fix.strip()}"


def cmd_resolve(args: argparse.Namespace) -> None:
    """Mark the row matching (surface, nature-query) resolved.

    Resolution is recorded in the Fix cell as "RESOLVED <date>: <note>". The
    occurrence count and promotion signal are left untouched — resolving a
    friction does not erase its history, it just stops it reading as open. This
    is the only sanctioned way to close a row: the ledger header forbids
    hand-editing entries, and `append` would inflate the count. If the query is
    ambiguous (top two matches within a small margin), refuse and list the
    candidates rather than resolve the wrong row.
    """
    surface = args.surface.strip()
    query = args.nature.strip()
    note = (args.note or "").strip().replace("\n", " ")
    if "|" in note:
        fail("'|' not allowed in note (breaks table); use '/' or ';'")
    if not surface or not query:
        fail("surface and nature-query required")

    pre, header_block, data_rows, trailing = read_ledger()
    parsed = [p for p in (parse_row(r) for r in data_rows) if p]

    # A verbatim excerpt of one row's nature is the most precise query there is, but a
    # short excerpt of a long row scores under the Jaccard threshold. Take it first.
    exact = [r for r in parsed
             if normalize_surface(r["surface"]) == normalize_surface(surface)
             and query.lower() in r["nature"].lower()]
    if len(exact) > 1:
        ambiguous("the excerpt appears in several rows on this surface; quote more of one",
                  exact[:5])
    matches = ([(1.0, exact[0])] if exact
               else find_matches(parsed, surface, query, threshold=0.4))
    if not matches:
        fail(f"no row matches surface={surface!r} nature~={query!r}")
    if len(matches) > 1 and (matches[0][0] - matches[1][0]) < 0.15:
        # too close to call — don't guess which row to close
        ambiguous("multiple rows match closely; narrow the nature query",
                  [m[1] for m in matches[:5]])

    best = matches[0][1]
    if is_resolved(best["fix"]):
        fail(f"the row is already resolved, so resolve would change nothing: {best['fix'][:80]}")
    today = str(date.today())
    resolved_fix = f"{RESOLVED_PREFIX} {today}: {note}" if note else f"{RESOLVED_PREFIX} {today}"
    import learning_ledger as ll   # the closure contract (RULING Q122)
    why = ll.close_defects("friction", "resolve", {"detail": resolved_fix,
                                                   "surface": best["surface"]},
                           repo_root=REPO_ROOT)
    if why:
        fail("closure contract: " + "; ".join(why) + ". Resolve with --note naming the commit "
             "that fixed the surface file, e.g. --note 'fixed in <sha>'; a row with no code fix "
             "leaves by an owner-approved kind change (migrate-kinds --retag-file), never by "
             "resolve")
    updated = {k: v for k, v in best.items() if not k.startswith("_")}
    updated["fix"] = resolved_fix

    new_rows = [format_row(updated) if r == best["_raw"] else r for r in data_rows]
    body = pre + "\n" + header_block + "\n" + "\n".join(new_rows)
    if trailing.strip():
        body += "\n" + trailing
    if not body.endswith("\n"):
        body += "\n"
    atomic_write(LEDGER, body)

    ok({"action": "resolved", "matched": best["_raw"], "row": format_row(updated)})


def cmd_list(args: argparse.Namespace) -> None:
    _, _, data_rows, _ = read_ledger()
    parsed = [parse_row(r) for r in data_rows]
    parsed = [p for p in parsed if p]
    out = parsed
    if args.surface:
        out = [r for r in out if normalize_surface(r["surface"]) == normalize_surface(args.surface)]
    if args.unpromoted:
        # A row is "unpromoted" when it HAS a promotion action due (memory or
        # script-patch — i.e. the promotion field is set, meaning it crossed
        # the 2nd/3rd-fire threshold) AND that action hasn't been executed yet
        # (no RESOLVED marker in the Fix cell). The inverse of this — filtering
        # to rows where promotion is EMPTY — silently hid every row with a real
        # promotion due, breaking the promotion loop end to end. Origin: 2026-07-08.
        out = [
            r for r in out
            if r["promotion"].strip() not in ("—", "-", "")
            and not is_resolved(r["fix"])
            and not not_counting(r.get("kind", ""))
        ]
    if getattr(args, "unresolved", False):
        out = [r for r in out if not is_resolved(r["fix"])]
    # Scope, stated next to the conclusion (2026-08-19). `--surface ""` is falsy, so the
    # filter was silently skipped and a scoped query returned all 257 rows looking exactly
    # like a 1-row answer. The ladder counts fires PER SURFACE, so an unfiltered read
    # misstates a rung. Additive only: status and exit codes are unchanged.
    ok({
        "count": len(out),
        "total_rows": len(parsed),
        "filters_applied": {
            # Mirrors the EXACT condition the filter above uses, deliberately.
            # An earlier version reported .strip()-emptiness, which meant
            # `--surface "   "` filtered (to zero rows) while the report said no
            # filter ran -- a report that lies about its own scope is worse than
            # the silent-skip it was meant to fix.
            "surface": args.surface if args.surface else None,
            "unpromoted": bool(args.unpromoted),
            "unresolved": bool(getattr(args, "unresolved", False)),
        },
        "rows": out,
    })


def cmd_query(args: argparse.Namespace) -> None:
    _, _, data_rows, _ = read_ledger()
    parsed = [parse_row(r) for r in data_rows]
    parsed = [p for p in parsed if p]
    q_kw = keywords(args.text)
    if not q_kw:
        fail("query needs at least one significant word (len>=4)")
    scored = []
    for r in parsed:
        kw = keywords(r["surface"]) | keywords(r["nature"]) | keywords(r["fix"])
        overlap = len(kw & q_kw)
        if overlap:
            scored.append((overlap, r))
    scored.sort(key=lambda x: (-x[0], x[1]["date"]))
    ok({"count": len(scored), "rows": [r for _, r in scored[:20]]})


def cmd_dedup(args: argparse.Namespace) -> None:
    """Collapse the ledger to one row per logical friction.

    - Drops false-positive rows (test-runner output / success stdout the
      auto-log hook captured by mistake) and reports each.
    - Groups remaining rows by (surface, nature-keyword Jaccard >= threshold).
    - Each group becomes one row: occurrences = group size (true total),
      Date = first-seen..last-seen, promotion recomputed from the count.
    - --dry-run reports the plan without writing.
    """
    pre, header_block, data_rows, trailing = read_ledger()
    parsed = [p for p in (parse_row(r) for r in data_rows) if p]

    dropped, kept = [], []
    for p in parsed:
        (dropped if is_false_positive(p["nature"], p.get("fix", "")) else kept).append(p)

    # Cluster on nature similarity WITHIN one surface (RULING Q10, 2026-11-16). This used
    # to cluster across surfaces, so dedup summed occurrences onto one representative
    # surface and its promotion ladder: the same cross-surface merge Q10 removed from
    # append (Codex + Grok P0 on 1a6c4750). Each surface keeps its own count.
    # DEDUP_THRESHOLD (0.6) is strict enough that distinct errors stay apart.
    clusters: list[dict] = []  # {"rows": [...], "kw": set, "surface": str}
    for p in kept:
        p_kw = keywords(p["nature"])
        placed = False
        for c in clusters:
            if normalize_surface(c["surface"]) != normalize_surface(p["surface"]):
                continue
            if c["kind"] != p.get("kind", ""):
                continue   # different events never merge (Kind column, 2026-11-22)
            if not p_kw or not c["kw"]:
                continue
            jac = len(p_kw & c["kw"]) / len(p_kw | c["kw"])
            if jac >= DEDUP_THRESHOLD:
                c["rows"].append(p)
                placed = True
                break
        if not placed:
            clusters.append({"rows": [p], "kw": p_kw, "surface": p["surface"],
                             "kind": p.get("kind", "")})

    collapsed = []
    for c in clusters:
        rows = c["rows"]
        # Sum the rows' running counts — a row may already carry occurrences>1 from
        # prior in-place appends; counting rows alone would silently deflate it.
        occ = sum(_occ_int(r["occurrences"]) for r in rows)
        dates = sorted(d for r in rows for d in _dates_in(r["date"]))
        first = dates[0] if dates else rows[0]["date"]
        last = dates[-1] if dates else rows[0]["date"]
        nat_counts = Counter(strip_auto_tag(r["nature"]) for r in rows)
        rep_nature = sorted(nat_counts.items(), key=lambda kv: (-kv[1], -len(kv[0])))[0][0]
        # Representative surface = most common across the cluster (cross-surface
        # frictions like the python error pick whichever script hit it most).
        surf_counts = Counter(r["surface"] for r in rows)
        rep_surface = surf_counts.most_common(1)[0][0]
        real_fixes = [
            r["fix"] for r in rows
            if r["fix"] and not r["fix"].startswith("[auto") and r["fix"] not in ("—", "-")
        ]
        rep_fix = max(real_fixes, key=len) if real_fixes else rows[0]["fix"]
        collapsed.append({
            "date": date_cell(first, last),
            "surface": rep_surface,
            "nature": rep_nature,
            "fix": rep_fix,
            "occurrences": str(occ),
            "promotion": promotion_for(occ, rep_surface, c["kind"]),
            "kind": c["kind"],
            "_occ": occ,
            "_last": last,
        })

    collapsed.sort(key=lambda d: d["_last"], reverse=True)
    collapsed.sort(key=lambda d: d["_occ"], reverse=True)

    # Reconciliation invariant: every source row is either dropped as FP or lands
    # in exactly one cluster. If this is False the rebuild lost or double-counted
    # rows — caller should NOT trust the result. (Origin: 2026-06-02 dedup audit.)
    rows_clustered = sum(len(c["rows"]) for c in clusters)
    reconciles = (len(dropped) + rows_clustered == len(parsed))

    report = {
        "rows_before": len(parsed),
        "rows_after": len(collapsed),
        "dropped_fp": len(dropped),
        "reconciles": reconciles,
        "dropped_samples": [strip_auto_tag(d["nature"])[:90] for d in dropped],
        "clusters": [
            {"surface": d["surface"], "occurrences": d["_occ"],
             "promotion": d["promotion"], "nature": d["nature"][:70]}
            for d in collapsed
        ],
    }

    if args.dry_run:
        ok({"action": "dry-run", **report})
        return

    new_rows = [
        format_row({k: v for k, v in d.items() if not k.startswith("_")})
        for d in collapsed
    ]
    body = pre + "\n" + header_block + "\n" + "\n".join(new_rows)
    if trailing.strip():
        body += "\n" + trailing
    if not body.endswith("\n"):
        body += "\n"
    atomic_write(LEDGER, body)
    ok({"action": "rebuilt", **report})


# ---------------------------------------------------------------- migrate-kinds

# Rules for a legacy row with no Kind, in order; the first that matches wins. Each is named
# in the dry-run report, so the user approves the rule set and its counts, not row by row.
# Source: design v4 section 3 and org 68's rulings of 2026-11-22.
MIGRATION_RULES = (
    ("block-surface", "block-as-designed",
     lambda r: r["surface"].startswith("block:")),
    ("retag-hook-blocked-as-designed", "block-as-designed",
     lambda r: "retag 2026-11-22: hook blocked as designed" in r["fix"]),
    ("retag-not-friction", "not-friction",
     lambda r: "retag 2026-11-22: misattributed: not friction" in r["fix"]),
    ("fp-nature", "false-positive-block",
     lambda r: r["nature"].lstrip().upper().startswith("FP:")),
)
DEFAULT_RULE = ("default-friction", DEFAULT_KIND)


def assemble(pre: str, header_block: str, rows: list[str], trailing: str) -> str:
    """The ledger text from its parts, ending in one newline."""
    body = pre + "\n" + header_block + "\n" + "\n".join(rows)
    if trailing.strip():
        body += "\n" + trailing
    return body if body.endswith("\n") else body + "\n"


def ledger_sha256() -> str:
    import hashlib
    return hashlib.sha256(LEDGER.read_bytes()).hexdigest()


def plan_kinds(parsed: list[dict]) -> list[dict]:
    """One entry per row: its current kind, the planned kind and the rule that chose it.
    A row that already has a valid kind keeps it; one with an unrecognized kind is left
    alone and reported."""
    plan = []
    for r in parsed:
        current = r.get("kind", "")
        if current in ls.FRICTION_KINDS:
            plan.append({"row": r, "rule": "already-set", "kind": current})
            continue
        if current:
            plan.append({"row": r, "rule": "unrecognized-kind", "kind": current})
            continue
        for name, kind, test in MIGRATION_RULES:
            if test(r):
                plan.append({"row": r, "rule": name, "kind": kind})
                break
        else:
            plan.append({"row": r, "rule": DEFAULT_RULE[0], "kind": DEFAULT_RULE[1]})
    return plan


def only_kind_changed(old: str, new: str) -> bool:
    """True when `new` is `old` with only its Kind cell set to a known kind."""
    a, b = parse_row(old), parse_row(new)
    return (bool(a) and bool(b)
            and all(a[k] == b[k] for k in ("date", "surface", "nature", "fix",
                                            "occurrences", "promotion"))
            and b["kind"] in ls.FRICTION_KINDS)


def with_kind(raw: str, kind: str) -> str:
    """The raw row with its Kind cell set, every other byte unchanged."""
    cells = raw.strip().strip("|").split("|")
    body = raw.rstrip()[:-1].rstrip()       # drop the closing pipe
    if len(cells) > 6:                      # 7-cell row: also drop its empty Kind cell
        body = body[: body.rfind("|")].rstrip()
    return f"{body} | {kind} |"


def load_retags(path: Path) -> list[dict]:
    """The retag list: one JSON object per line, {"date", "surface", "nature", "from", "to"},
    naming a row by its exact Date, Surface and Nature cells, its current kind and the kind it
    becomes. Every line must parse and name two kinds in FRICTION_KINDS."""
    out = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            r = json.loads(line)
        except ValueError:
            fail(f"{path}:{n} is not one JSON object")
        keys = ("date", "surface", "nature", "from", "to")
        if not isinstance(r, dict) or any(not isinstance(r.get(k), str) for k in keys):
            fail(f"{path}:{n} needs string fields {', '.join(keys)}")
        if r["from"] not in ls.FRICTION_KINDS or r["to"] not in ls.FRICTION_KINDS:
            fail(f"{path}:{n}: from and to must be one of {'|'.join(ls.FRICTION_KINDS)}")
        out.append(r)
    if not out:
        fail(f"{path} lists no row to retag")
    return out


def retag_rows(args: argparse.Namespace) -> None:
    """migrate-kinds --retag-file: retag each listed row whose current kind equals its listed
    from-kind. A dry run reports the plan and the ledger hash; --apply needs --expect-sha and
    exits nonzero when no row changed or any listed row was not applied (RULING Q122: an apply
    that changes nothing must not report success)."""
    pre, header_block, data_rows, trailing = read_ledger()
    retags = load_retags(Path(args.retag_file))
    sha = ledger_sha256()
    parsed = [(r, parse_row(r)) for r in data_rows]
    changes, unapplied = {}, []
    for t in retags:
        hits = [raw for raw, p in parsed if p and p["date"] == t["date"]
                and p["surface"] == t["surface"] and p["nature"] == t["nature"]]
        if len(hits) != 1:
            unapplied.append({**t, "why": f"{len(hits)} rows match its date, surface and nature"})
            continue
        current = parse_row(hits[0]).get("kind", "")
        if current != t["from"]:
            unapplied.append({**t, "why": f"its kind is {current!r}, not {t['from']!r}"})
            continue
        new = with_kind(hits[0], t["to"])
        if new != hits[0]:      # a retag to the kind it already has changes nothing
            changes[hits[0]] = new
    report = {"ledger": str(LEDGER), "sha256": sha, "listed": len(retags),
              "would_change": len(changes), "unapplied": unapplied}
    if args.dry_run:
        ok({"action": "retag-dry-run", **report})
    if not args.expect_sha:
        fail("--apply needs --expect-sha <sha256 from the approved dry run>")
    if args.expect_sha != sha:
        fail(f"ledger changed since the approved dry run: sha256 is {sha}, expected "
             f"{args.expect_sha}; re-run --dry-run and get it approved again")
    if unapplied:
        fail(f"{len(unapplied)} listed row(s) cannot be applied, so nothing was written: "
             + json.dumps(unapplied)[:400])
    if not changes:
        fail("no row would change: the apply would report success for nothing")
    new_rows = [changes.get(r, r) for r in data_rows]
    broken = [o for o, n in zip(data_rows, new_rows) if o != n and not only_kind_changed(o, n)]
    if broken:
        fail(f"refusing: rewriting a row changed more than its Kind: {broken[0][:120]}")
    atomic_write(LEDGER, assemble(pre, header_block, new_rows, trailing))
    ok({"action": "retagged", "changed": sum(o != n for o, n in zip(data_rows, new_rows)),
        **report})


def cmd_migrate_kinds(args: argparse.Namespace) -> None:
    if getattr(args, "retag_file", None):
        retag_rows(args)
    pre, header_block, data_rows, trailing = read_ledger()
    parsed = [p for p in (parse_row(r) for r in data_rows) if p]
    plan = plan_kinds(parsed)
    counts = Counter(e["rule"] for e in plan)
    by_kind = Counter(e["kind"] for e in plan if e["rule"] != "unrecognized-kind")
    order = [DEFAULT_RULE[0]] + [n for n, _, _ in MIGRATION_RULES] + ["already-set",
                                                                      "unrecognized-kind"]
    sha = ledger_sha256()
    report = {
        "ledger": str(LEDGER),
        "sha256": sha,
        "rows": len(parsed),
        "rules": [{"rule": n, "rows": counts.get(n, 0),
                   "kind": (DEFAULT_RULE[1] if n == DEFAULT_RULE[0]
                            else next((k for m, k, _ in MIGRATION_RULES if m == n), None))}
                  for n in order],
        "kinds_after": dict(by_kind),
        "unrecognized": [e["row"]["_raw"][:160] for e in plan if e["rule"] == "unrecognized-kind"],
    }
    if args.dry_run:
        ok({"action": "dry-run", **report})
    if not args.expect_sha:
        fail("--apply needs --expect-sha <sha256 from the approved dry run>")
    if args.expect_sha != sha:
        fail(f"ledger changed since the approved dry run: sha256 is {sha}, "
             f"expected {args.expect_sha}; re-run --dry-run and get it approved again")
    changes = {e["row"]["_raw"]: with_kind(e["row"]["_raw"], e["kind"])
               for e in plan if e["rule"] not in ("already-set", "unrecognized-kind")}
    new_rows = [changes.get(r, r) for r in data_rows]
    # Conservation: every changed row keeps every field except Kind. with_kind() cannot
    # violate this; the check stands guard against a future edit to it (only_kind_changed
    # is unit-tested directly, since no CLI input can reach the refusal).
    broken = [o for o, n in zip(data_rows, new_rows) if o != n and not only_kind_changed(o, n)]
    if broken:
        fail(f"refusing: rewriting a row changed more than its Kind: {broken[0][:120]}")
    changed = sum(o != n for o, n in zip(data_rows, new_rows))
    if not changed:     # RULING Q122: an apply that changes nothing exits nonzero
        fail("no row would change: every row already has a kind; nothing was written")
    atomic_write(LEDGER, assemble(pre, header_block, new_rows, trailing))
    # Rows, not distinct texts: the live ledger holds identical duplicate rows.
    ok({"action": "applied", "changed": changed, **report})


# ------------------------------------------------------------------ close-stale
# A counting, unresolved row whose last fire is past the half-life is closed as stale.
# The half-life is never read here: learning_state.freshness_state decides, with tool
# friction as kind MACHINERY (owner ruling, 2026-11-25: "the same method so the half live";
# ruled 2026-11-22 07:03 in data/workstreams/memory-hygiene.md). The close is the RESOLVED
# marker with a "(stale:" tag, so it counts as closed everywhere and reads apart from a fix;
# a re-fire reopens it (reopened_fix, or the auto-loggers' --fix).
STALE_KIND = "MACHINERY"
STALE_TAG = "(stale:"
STALE_SCOPES = {"due": ("due",), "open": ("open",), "both": ("due", "open")}


def is_stale_close(fix: str) -> bool:
    """True for a Fix cell written by close-stale."""
    return bool(re.match(rf"\s*{RESOLVED_PREFIX} \S+ \(stale:", fix or ""))


def stale_fix(as_of: date, last: date | None) -> str:
    h = ls.HALF_LIFE_DAYS[STALE_KIND]
    when = f"last fire {last}" if last else "no dated fire"
    return f"{RESOLVED_PREFIX} {as_of} {STALE_TAG} half-life {STALE_KIND} {h}d, {when})"


def stale_plan(parsed: list[dict], as_of: date) -> dict:
    """{"due": [...], "open": [...], "window": (start, end)}.

    Every due/open row (learning_state.friction_state) is judged; there is no unjudged
    bucket. A row goes in its list when learning_state.freshness_state calls it
    "unverified", with "_last" set to its last fire. A row with no date has no observed
    fire, so freshness_state gets last_entry=None and the shared rule decides it. The
    window runs from the earliest date in the ledger to as_of. A due/open row whose last
    fire is after as_of raises ValueError: the run refuses rather than skip the row.
    """
    dated = [d for r in parsed for d in _dates_in(r["date"])]
    start = min((date.fromisoformat(d) for d in dated), default=as_of)
    start = min(start, as_of)
    out = {"due": [], "open": [], "window": (start, as_of)}
    late = []
    for r in parsed:
        state = ls.friction_state(r.get("kind", ""), r["fix"], r["occurrences"])
        if state not in ("due", "open"):
            continue
        ds = _dates_in(r["date"])
        last = max(date.fromisoformat(d) for d in ds) if ds else None
        if last and last > as_of:
            late.append(last)
            continue
        if ls.freshness_state(STALE_KIND, last, start, as_of) == "unverified":
            out[state].append({**r, "_last": last})
    if late:
        raise ValueError(f"{len(late)} due/open row(s) fired after --as-of {as_of}, the "
                         f"latest on {max(late)}; use an --as-of on or after {max(late)}")
    return out


def _public(r: dict) -> dict:
    return {k: (str(v) if k == "_last" and v is not None else v)
            for k, v in r.items() if k != "_raw"}


def with_fix(raw: str, fix: str) -> str:
    """The raw row with only its Fix cell (the 4th) replaced; every other byte unchanged.
    No cell can hold a '|' (append refuses one), so splitting on it is exact."""
    parts = raw.split("|")
    parts[4] = f" {fix} "
    return "|".join(parts)


def plan_digest(ledger_sha: str, as_of: date, scope: str, rows: list[dict]) -> str:
    """SHA-256 binding everything an apply acts on: the ledger bytes, the as-of date, the
    kind and its half-life, the scope and the exact rows. A dry run reports one per scope;
    --apply recomputes it and refuses on any difference (Codex r1 F1, P0: a ledger hash
    alone let an apply with a later --as-of close rows the approved dry run never listed)."""
    blob = json.dumps({"ledger": ledger_sha, "as_of": str(as_of), "kind": STALE_KIND,
                       "half_life_days": ls.HALF_LIFE_DAYS[STALE_KIND], "scope": scope,
                       "rows": [r["_raw"] for r in rows]}, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def cmd_close_stale(args: argparse.Namespace) -> None:
    try:
        as_of = date.fromisoformat(args.as_of) if args.as_of else date.today()
    except ValueError:
        fail(f"--as-of must be YYYY-MM-DD, got {args.as_of!r}")
    pre, header_block, data_rows, trailing = read_ledger()
    parsed = [p for p in (parse_row(r) for r in data_rows) if p]
    try:
        plan = stale_plan(parsed, as_of)
    except ValueError as e:
        fail(f"refusing: {e}")
    sha = ledger_sha256()
    start, end = plan["window"]
    chosen_by = {scope: [r for st in states for r in plan[st]]
                 for scope, states in STALE_SCOPES.items()}
    report = {
        "ledger": str(LEDGER),
        "sha256": sha,
        "as_of": str(as_of),
        "plan_sha256": {scope: plan_digest(sha, as_of, scope, rows)
                        for scope, rows in chosen_by.items()},
        "rows": len(parsed),
        "already_stale_closed": sum(is_stale_close(r["fix"]) for r in parsed),
        "kind": STALE_KIND,
        "half_life_days": ls.HALF_LIFE_DAYS[STALE_KIND],
        "window": {"start": str(start), "end": str(end)},
        "due": {"count": len(plan["due"]), "rows": [_public(r) for r in plan["due"]]},
        "open": {"count": len(plan["open"]), "rows": [_public(r) for r in plan["open"]]},
        # Rows with no date that the shared rule judged stale: shown so the user's close list
        # names any row that was swept in without a dated fire.
        "undated": [_public(r) for r in chosen_by["both"] if r["_last"] is None],
    }
    if args.dry_run:
        ok({"action": "dry-run", **report})
    if not args.scope:
        fail(f"--apply needs --scope {'|'.join(STALE_SCOPES)} (no default: the user picks it)")
    if not args.expect_plan:
        fail("--apply needs --expect-plan <plan_sha256[scope] from the approved dry run>")
    chosen = chosen_by[args.scope]
    if args.expect_plan != report["plan_sha256"][args.scope]:
        fail(f"plan changed since the approved dry run (ledger bytes, --as-of {as_of}, "
             f"half-life, scope or rows): plan sha256 is {report['plan_sha256'][args.scope]}, "
             f"expected {args.expect_plan}; re-run --dry-run with the same --as-of and get it "
             "approved again")
    if not chosen:   # an apply that changes nothing fails (Grok 2576.F5, RULING Q122)
        fail(f"close-stale --apply --scope {args.scope}: nothing to close; the plan holds no "
             "stale row, so the ledger is left as it is")
    changes = {r["_raw"]: with_fix(r["_raw"], stale_fix(as_of, r["_last"])) for r in chosen}
    new_rows = [changes.get(r, r) for r in data_rows]
    atomic_write(LEDGER, assemble(pre, header_block, new_rows, trailing))
    ok({"action": "applied", "scope": args.scope,
        "changed": sum(o != n for o, n in zip(data_rows, new_rows)), **report})


def main(argv: list[str]) -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    pa = sub.add_parser("append", help="log a new friction")
    pa.add_argument("surface", help="script/hook/template that fired (e.g. living_log_append.py)")
    pa.add_argument("nature", help="short description of the friction")
    pa.add_argument("--fix", default=None, help="how it was resolved this turn")
    pa.add_argument("--kind", default=None,
                    help=f"event kind, one of {list(ls.FRICTION_KINDS)} (default: friction; "
                         "required for a block: surface or an FP: nature)")
    pa.set_defaults(func=cmd_append)

    pl = sub.add_parser("list", help="list ledger rows")
    pl.add_argument("--surface", default=None)
    pl.add_argument("--unpromoted", action="store_true")
    pl.add_argument("--unresolved", action="store_true",
                    help="only rows whose Fix is not yet a RESOLVED marker")
    pl.set_defaults(func=cmd_list)

    pr = sub.add_parser("resolve", help="mark a row resolved (no count change)")
    pr.add_argument("surface", help="surface of the row to resolve")
    pr.add_argument("nature", help="nature keywords identifying the row")
    pr.add_argument("--note", default=None, help="resolution note for the Fix cell")
    pr.set_defaults(func=cmd_resolve)

    pq = sub.add_parser("query", help="fuzzy search rows")
    pq.add_argument("text", help="search text")
    pq.set_defaults(func=cmd_query)

    pd = sub.add_parser("dedup", help="collapse to one row per friction; drop FP rows")
    pd.add_argument("--dry-run", action="store_true", help="report the plan without writing")
    pd.set_defaults(func=cmd_dedup)

    pm = sub.add_parser("migrate-kinds", help="assign a Kind to every legacy row (hash-bound)")
    mode = pm.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="report the plan and the ledger hash")
    mode.add_argument("--apply", action="store_true", help="apply the plan (needs --expect-sha)")
    pm.add_argument("--expect-sha", default=None,
                    help="SHA-256 of the ledger as reported by the approved dry run")
    pm.add_argument("--retag-file", default=None,
                    help="JSONL of {date, surface, nature, from, to}: retag each listed row whose "
                         "current kind is its from-kind (an owner-approved kind change)")
    pm.set_defaults(func=cmd_migrate_kinds)

    ps = sub.add_parser("close-stale",
                        help="close rows past the friction half-life (hash-bound)")
    smode = ps.add_mutually_exclusive_group(required=True)
    smode.add_argument("--dry-run", action="store_true",
                       help="list stale due and open rows and the ledger hash")
    smode.add_argument("--apply", action="store_true",
                       help="close the approved plan (needs --scope and --expect-plan)")
    ps.add_argument("--scope", choices=list(STALE_SCOPES), default=None,
                    help="which rows --apply closes; no default")
    ps.add_argument("--expect-plan", default=None,
                    help="plan_sha256[scope] as reported by the approved dry run")
    ps.add_argument("--as-of", default=None, help="window end, YYYY-MM-DD (default: today)")
    ps.set_defaults(func=cmd_close_stale)

    args = p.parse_args(argv)
    if args.cmd not in WRITING_COMMANDS:
        args.func(args)
        return
    if args.cmd == "append":
        LEDGER.parent.mkdir(parents=True, exist_ok=True)   # SU-10a: the lock sits beside it
    try:
        with file_lock(LEDGER, timeout=LEDGER_LOCK_TIMEOUT_S):
            args.func(args)
    except LockTimeout:
        fail(f"ledger is locked by another writer (waited {LEDGER_LOCK_TIMEOUT_S:g} s); "
             "nothing written, re-run the command")


if __name__ == "__main__":
    main(sys.argv[1:])
