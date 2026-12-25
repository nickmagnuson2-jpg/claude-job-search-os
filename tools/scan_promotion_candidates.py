#!/usr/bin/env python3
"""scan_promotion_candidates.py — mechanical detector for the memory-tier
promotion/demotion loop. Two deterministic signals, zero LLM judgment calls:

  PROMOTION (push validated/recurring rules OUT to skill/framework files):
    frontmatter `occurrences >= 2` AND `promoted: no` (or missing/false).

  DEMOTION (push stale/unused entries OUT to archive):
    frontmatter `last_cited` older than --stale-days (default 60).

Only scans memory files that have OPTED IN to the schema (i.e. have an
`occurrences:` key in frontmatter). Per the 2026-07-08 scope decision: no
backfill on the pre-existing ~250-file corpus — that corpus was already swept
by hand the same day this script was built (see memory/promotion-backlog-2026-07.md).
This script only prevents the NEXT accumulation.

Frontmatter schema (added under the existing `metadata:` block):
  metadata:
    occurrences: 1          # bump whenever a dated supplement is added (recurrence)
    promoted: no            # or a tier string: skill | hook | principle | hard-rule
    reopen_gate: "<text>"   # free-text promotion criterion, human-readable
    last_cited: 2026-07-08  # stamped by the last_cited PostToolUse hook on Read

Two entry points share this one script (per the 2026-07-08 "no drift" decision):
  - cron mode (--mode cron): headless, regenerates memory/promotion-backlog.md,
    and if new items crossed threshold, adds a Low-priority todo via todo_write.py.
  - interactive mode (--mode interactive, the default): prints a chat-facing
    summary, run by hand (the /memory-refresh skill that used it was archived
    2026-10-29, S8). Same detection logic either way.

Usage:
  PYTHONIOENCODING=utf-8 python3 tools/scan_promotion_candidates.py --memory-dir <path> [--mode cron|interactive] [--stale-days 60] [--repo-root .]
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from promotion_schema import reads_as_unpromoted as _ps_reads_as_unpromoted  # noqa: E402
import learning_state as ls  # noqa: E402  the one definition of due (owner ruling, 2026-11-22)
import memory_frontmatter as mf  # noqa: E402  the one frontmatter reader

FRONTMATTER_RE = re.compile(r"^---\n(.*?)\n---\n", re.DOTALL)
KV_RE = re.compile(r"^(\s*)([A-Za-z_][A-Za-z0-9_]*):\s*(.*)$")


def parse_frontmatter(text: str) -> dict:
    """Minimal flat-key YAML-ish frontmatter parser -- no pyyaml dependency,
    matching this project's zero-dep convention for tools/ scripts. Handles
    only what this schema needs: flat key: value pairs, optionally nested one
    level under `metadata:`. Quoted string values have quotes stripped."""
    m = FRONTMATTER_RE.match(text)
    if not m:
        return {}
    result = {}
    in_metadata = False
    for line in m.group(1).splitlines():
        if not line.strip():
            continue
        kv = KV_RE.match(line)
        if not kv:
            continue
        indent, key, val = kv.groups()
        val = val.strip()
        if val.startswith('"') and val.endswith('"') and len(val) >= 2:
            val = val[1:-1]
        if key == "metadata" and not val:
            in_metadata = True
            continue
        if indent == "" and key != "metadata":
            in_metadata = False
        result[key] = val
    return result


def _is_scannable(name: str) -> bool:
    """Is this a memory RULE file (vs an index, archive, audit, or the router)?"""
    return name != "MEMORY.md" and not any(name.startswith(pfx) for pfx in (
        "MEMORY.backup", "archive-", "archived-", "audit-",
        "promotion-backlog", "index-",
    ))


def iter_candidate_files(memory_dir: Path):
    """Every memory rule file, WITHOUT the schema filter.

    This is the honest denominator. `load_memory_files` below drops files lacking
    `occurrences:`, so any ratio computed inside its loop is 100% by construction --
    the filter pre-selects its own numerator. Coverage must be measured here.
    """
    for p in sorted(memory_dir.glob("*.md")):
        if not _is_scannable(p.name):
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            # Still a rule file, and one the scan cannot see. Dropping it here took it
            # out of the denominator, so an unreadable corpus could pass the coverage
            # floor. Empty frontmatter counts it and leaves it invisible.
            yield p, {}
            continue
        yield p, parse_frontmatter(text)


def schema_coverage(memory_dir: Path) -> dict:
    """How much of the corpus the two signals can actually see.

    An empty candidate list is only interpretable next to this number. On 2026-08-13 the
    scanner returned 1 candidate against 3.5% coverage, which read as an all-clear and was
    really an empty scan.

    Broken out by rule type, because the two signals have different scopes and a blended
    percentage hides that: `occurrences`/`promoted`/`reopen_gate` are only meaningful for
    FEEDBACK rules (a project/reference/user memory is a fact, not a rule that can recur),
    while `last_cited` staleness applies to every type. Backfill scope follows this split.
    """
    total = visible = 0
    fb_total = fb_visible = 0
    cited_total = 0
    for path, fm in iter_candidate_files(memory_dir):
        total += 1
        is_feedback = path.name.startswith("feedback_") or fm.get("type") == "feedback"
        if "occurrences" in fm:
            visible += 1
        if "last_cited" in fm:
            cited_total += 1
        if is_feedback:
            fb_total += 1
            if "occurrences" in fm:
                fb_visible += 1
    return {
        "files": total,
        "visible": visible,
        "invisible": total - visible,
        "pct": round(100 * visible / total, 1) if total else 0.0,
        "feedback_rules": fb_total,
        "feedback_visible": fb_visible,
        "feedback_invisible": fb_total - fb_visible,
        "feedback_pct": round(100 * fb_visible / fb_total, 1) if fb_total else 0.0,
        "with_last_cited": cited_total,
        "note": ("promotion signal covers ONLY feedback rules carrying occurrences:; "
                 "low coverage means an empty candidate list is an empty scan, not an "
                 "all-clear. Backfill scope = feedback_invisible."),
    }


def load_memory_files(memory_dir: Path):
    for p, fm in iter_candidate_files(memory_dir):
        if "occurrences" not in fm:
            continue  # invisible to the signals; counted by schema_coverage(), not here
        yield p, fm


def is_partially_promoted(fm: dict) -> bool:
    """`promoted: partial -- <what's missing>` means enforcement is HALF landed."""
    return str(fm.get("promoted", "")).strip().lower().startswith("partial")


def is_promoted(fm: dict) -> bool:
    """True only when enforcement is COMPLETE.

    `partial` is deliberately NOT promoted. The 2026-08-13 verdict run set 41 files to
    `partial -- <what's missing>` precisely so a half-landed rule would not read as done --
    and this function then counted every one of them as promoted and dropped them from the
    candidate list, hiding exactly the gap the value was invented to expose.

    Measured impact when fixed: 12 candidates -> 35. The 23 recovered included
    feedback_llm_self_policing_fails and feedback_llm_verification_system, both at 5 fires.

    A rule is only out of the backlog when nothing is missing.
    """
    v = str(fm.get("promoted", "no")).strip().lower()
    if v.startswith("partial"):
        return False
    # A value that EXPLAINS why a rule is unpromoted must still read as unpromoted.
    #
    # This branch used to be `v not in ("no", "false", "", "0")`, an exact match, so any
    # annotated value was taken for a promotion tier. The 2026-08-25 adversarial
    # re-verification run wrote `promoted: "no -- CORRECTED ..."` onto rules whose
    # promotion claims it had just REFUTED, and every one of them silently left the
    # backlog: 11 rules at >=2 fires, three at 5, including
    # feedback_verify_the_surface_fires_before_anchoring_to_it, whose own subject is
    # mechanisms that report as landed while being dead. Writing down WHY a rule was
    # unpromoted was the act that hid it.
    #
    # Same defect as the `partial` branch above (2026-08-13, recovered 23 candidates),
    # in a different value shape. Prefix-match both, for the same reason.
    #
    # `\b` keeps this from swallowing a real tier that merely starts with these letters:
    # "none" and "notation" do not match, "no -- reason" and "not promoted" do.
    # The one definition lives in promotion_schema, which I8 reads too, so the backlog and
    # I8 cannot disagree about a value (Grok r6 P1, 2026-11-06).
    if _ps_reads_as_unpromoted(v):
        return False
    # FAILS OPEN, DELIBERATELY, and this was re-checked 2026-09-21 before being changed.
    # An unrecognised value is taken for a promotion TIER, because tier names are
    # open-ended ("skill", "hook", "principle", "hard-rule", and whatever the ladder
    # grows next). Closing it here would drop every bare tier back into the backlog --
    # pinned by test_a_real_tier_reads_as_promoted and the lookalike tests, which exist
    # because a previous tightening swallowed tiers beginning "no".
    #
    # The cost is real: a typo or an off-vocabulary value ("n/a -- reference",
    # "SUPERSEDED ...", 3 live files) reads as a completed promotion and leaves the
    # backlog silently. That is caught at the SCHEMA tier instead, by promotion_schema
    # I5, which names the vocabulary and surfaces a stray for a human rather than
    # reclassifying it here on a guess.
    return True


def is_terminal(fm: dict) -> bool:
    """True for a rule that no artifact can enforce, so promotion is not the right end state.

    The 2026-08-13 corpus audit classified 25 of 230 rules terminal-behavioral: correct as
    written, landed nowhere, and un-promotable in principle (calibration judgments, "match
    the user's read", "don't offer deferral on a pain he just named"). They are not failures of
    the promotion ladder; they are rules whose only possible tier is behavioral.

    Left unmarked they re-surface at every scan forever, and a candidate list padded with
    un-actionable rows trains the reader to skim the actionable ones.

    FAILS OPEN, deliberately: only an explicit truthy mark suppresses, so a typo
    (`terminal: ture`) leaves the rule a candidate rather than silencing it. Suppression is
    never silent -- terminal rules are reported in their own bucket with the stated reason,
    because a filtered row that vanishes is indistinguishable from one the scanner lost.
    """
    return str(fm.get("terminal", "")).strip().lower() in ("true", "yes", "1")


# Always-loaded files pay their size as a per-session tax forever. Thresholds are the ones
# already stated in CLAUDE.md's Memory Hygiene section (~24KB/shard) and the observed
# CLAUDE.md working size; both are advisory, surfaced for judgment, never auto-acted.
SHARD_LIMIT_BYTES = 24 * 1024
CLAUDE_MD_LIMIT_BYTES = 40 * 1024


FROZEN_MARKERS = ("ARCHIVED, NOT MAINTAINED", "FROZEN 2026-08-25")


def is_frozen_shard(path: Path) -> bool:
    """A shard carrying the frozen banner is out of the budget, because nothing loads it.

    The ~24KB shard budget existed to keep a file small enough to be READ. The shards were
    frozen on 2026-08-25 after the channel measured effectively zero consultations in
    ordinary working sessions across 1229 transcripts, so their size is no longer a tax on
    anything. Counting them keeps the headline number tracking a budget nobody is bound by,
    which buries the one file whose bytes still cost something on every single session.
    """
    try:
        head = path.read_text(encoding="utf-8", errors="replace")[:2000]
    except OSError:
        return False
    return any(m in head for m in FROZEN_MARKERS)


def oversized_context_files(memory_dir: Path, repo_root: Path) -> list[dict]:
    """Always-loaded files past their size budget. Reporting only -- never mutates."""
    targets = [(p, SHARD_LIMIT_BYTES) for p in sorted(memory_dir.glob("index-*.md"))
               if not is_frozen_shard(p)]
    mem = memory_dir / "MEMORY.md"
    if mem.is_file():
        targets.append((mem, SHARD_LIMIT_BYTES))
    claude_md = repo_root / "CLAUDE.md"
    if claude_md.is_file():
        targets.append((claude_md, CLAUDE_MD_LIMIT_BYTES))

    out = []
    for path, limit in targets:
        try:
            size = path.stat().st_size
        except OSError:
            continue
        if size > limit:
            out.append({
                "file": path.name,
                "bytes": size,
                "limit": limit,
                "over_by": size - limit,
                "ratio": round(size / limit, 2),
            })
    return sorted(out, key=lambda d: -d["over_by"])


# ---------------------------------------------------------------- rule families
#
# A defect shape written down thirty times under thirty names has thirty counters reading
# 1 or 2 and crosses no threshold, so every new instance reports as a first-timer. Summing
# by FAMILY is what makes it visible. Membership is declared by filename in
# framework/rule-families.yaml -- a stable identifier chosen by the author, never inferred
# by matching prose, per feedback_a_counter_keyed_on_free_text_cannot_count.

FAMILY_THRESHOLD_DEFAULT = 5

# Every way a family's count can be wrong, each with the phrasing a reader acts on.
# ONE list, read by the producer to build `gaps`. Consumers read `gaps`/`fully_covered`
# and never enumerate buckets -- that enumeration is how the cron predicate came to read
# four of the five and drop uncountable-only families off the backlog entirely.
GAP_BUCKETS = (
    ("stale_members", "named but absent on disk"),
    ("invisible_members", "no `occurrences:` key, uncountable"),
    ("unparseable_members", "unreadable occurrence count"),
    ("duplicate_members", "declared more than once"),
)


def load_rule_families(path: Path) -> tuple[list, str]:
    """Return (families, skip_reason). A missing file is skipped LOUDLY, never silently.

    Graceful degradation means working without optional data, not pretending it was read.
    A caller that cannot tell "no families declared" from "the registry failed to load"
    has the same defect this whole module is being extended to catch.
    """
    if not path.exists():
        return [], f"{path} does not exist; no family aggregation performed"
    try:
        import yaml
    except ImportError:
        return [], "PyYAML unavailable; family aggregation skipped"
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception as exc:  # noqa: BLE001
        return [], f"{path} failed to parse: {type(exc).__name__}: {exc}"
    fams = doc.get("families")
    if not isinstance(fams, list):
        return [], f"{path} has no `families:` list"
    return fams, ""


def family_candidates(families: list, fm_by_stem: dict, threshold: int) -> list:
    """Sum occurrences per declared family and surface the ones that cross `threshold`.

    Every family is reported, not just the crossing ones: a family's STALE members (named
    here, absent on disk) and INVISIBLE members (present, but carrying no `occurrences`
    key, so the per-file signal cannot see them either) are registry defects that must not
    wait for a threshold to be surfaced.
    """
    rows = []
    for fam in families:
        if not isinstance(fam, dict):
            rows.append({"canonical": None, "fully_covered": False,
                         "gaps": ["entry is not a mapping"],
                         "error": "family entry is not a mapping"})
            continue
        canonical = fam.get("canonical")
        members = fam.get("members") or []
        if not canonical:
            rows.append({"canonical": None, "fully_covered": False, "gaps": ["no canonical name"],
                         "error": "family declares no `canonical` name"})
            continue
        if not members:
            rows.append({"canonical": canonical, "fully_covered": False,
                         "gaps": ["zero members declared"],
                         "error": "family declares ZERO members; a family of none counts nothing"})
            continue

        # A member declared twice was summed twice, which can FABRICATE a crossing: two
        # entries for one file at 3 fires reported 6. Dedupe, and surface the duplicates
        # rather than quietly collapsing them -- a registry that repeats itself is an
        # authoring defect worth seeing.
        seen, unique, duplicates = set(), [], []
        for m in members:
            key = str(m)
            (duplicates if key in seen else unique).append(key)
            seen.add(key)

        stale, invisible, unparseable = [], [], []
        total = unpromoted_total = 0
        promoted_members = terminal_members = 0
        for m in unique:
            fm = fm_by_stem.get(m)
            if fm is None:
                stale.append(m)
                continue
            if "occurrences" not in fm:
                invisible.append(m)
                continue
            raw = fm.get("occurrences", 0)
            try:
                occ = int(raw)
            except (TypeError, ValueError):
                # Silently becoming 0 is the defect: an unreadable count is an UNKNOWN
                # count, and folding it in as zero reports a measurement that was never
                # made. It also cannot be distinguished from a genuine first fire.
                unparseable.append(f"{m}: occurrences={raw!r} is not an integer")
                continue
            if occ < 0:
                # A negative count can cancel a real one and drive a family under its
                # threshold. There is no such thing as minus-one fire.
                unparseable.append(f"{m}: occurrences={occ} is negative")
                continue
            total += occ
            if is_terminal(fm):
                terminal_members += 1
            elif is_promoted(fm):
                promoted_members += 1
            else:
                unpromoted_total += occ

        rows.append({
            "canonical": canonical,
            "members": len(unique),
            "declared_members": len(members),
            # Declared more than once. Summed once; reported so the registry gets fixed.
            "duplicate_members": duplicates,
            # Present, but whose occurrences value could not be read as a count. NOT
            # folded in as zero: an unreadable count is unknown, not absent.
            "unparseable_members": unparseable,
            "occurrences_total": total,
            "occurrences_unpromoted": unpromoted_total,
            "promoted_members": promoted_members,
            "terminal_members": terminal_members,
            # Named here, absent on disk. A renamed or deleted rule silently shrinks a
            # family's count, which is the failure this registry exists to prevent.
            "stale_members": stale,
            # Present, but with no `occurrences:` key, so neither the per-file signal nor
            # this one can see them. They are members that cannot be counted.
            "invisible_members": invisible,
            "crosses_threshold": unpromoted_total >= threshold,
        })
        # ONE coverage field, derived from EVERY gap bucket here, so no consumer ever
        # enumerates them. The cron predicate read four of the five and an
        # invisible-only family printed "none crossing" and created no todo -- the
        # dimension was measured and the action surface behaved as if it were not.
        # A predicate that enumerates is a predicate that misses the next bucket added.
        row = rows[-1]
        row["gaps"] = sorted(
            f"{label}: {v}"
            for k, label in GAP_BUCKETS
            for v in row.get(k, [])
        )
        row["fully_covered"] = not row["gaps"]
    return rows


# --- is a candidate DUE, by the trigger its own rule file states? --------------------
#
# "Fired twice and not promoted" listed 186 rules on 2026-10-13. Each rule also carries a
# reopen_gate naming the fire that should trigger promotion ("3rd fire", "5th fire"), and
# by those gates 99 were due, 64 were not yet, and 23 had a gate with no number in it.
# A backlog that reads 186 when 99 are due teaches its reader to ignore it.
GATE_STATES = ("due", "not_due", "no_number", "defect")
MIN_COVERAGE_DEFAULT = 95.0
LOW_COVERAGE_EXIT = 3


def _contract_refused(memory_dir: Path, repo_root: Path) -> dict[str, list[str]]:
    """Memory refs whose close learning_ledger.contract_check refuses, with the reasons: the
    same overlay collect() applies to the memory lane when the reader check is on."""
    import learning_ledger as ll
    checks = ll.contract_check(ll.read_memory(memory_dir, repo_root=repo_root), repo_root,
                               memory_dir)
    return {c["ref"]: c["reasons"] for c in checks if c["reasons"]}


def candidates_of(memory_dir: Path, *, contract: bool | None = None,
                  repo_root: Path | None = None) -> list[dict]:
    """The promotion candidates, from learning_state alone: the population is
    learning_state.iter_records (the one the ledger reads) and the state is
    learning_state.memory_state. None of this scanner's own parsing, name filter, or
    promoted / terminal / occurrence predicates decides it (Codex s1 r1-r2 F1, Grok s1 F1;
    parity: tests/scripts/test_due_reader_parity.py).

    A candidate is a record in learning_state's backlog, not terminal, at CANDIDATE_MIN or
    more fires or due (a rule whose own reopen_at is 1 is due at 1 fire). gate_state is
    due | not_due | no_number | defect: a bad reopen_at or occurrences is a defect, and so
    is a record whose frontmatter does not parse (listed, never due)."""
    import learning_ledger as ll
    on = ll.CONTRACT_READER if contract is None else contract
    # Every pointer path, and the contract overlay, is judged against the given repo root
    # (--repo-root), not the checkout this code runs from (Codex 2636.F1; S1 2026-12-08).
    root = Path(repo_root) if repo_root is not None else ll.REPO_ROOT
    refused = _contract_refused(memory_dir, root) if on else {}
    out = []
    for rec in ls.iter_records(memory_dir):
        if rec.fields is not None and rec.path.name in refused:
            # swarm-120726a S1 Do (6a): a close the contract refuses is due, as in collect().
            f = rec.fields
            occ = ls._count(f.get("occurrences"))
            out.append({"file": rec.path.name, "occurrences": occ if occ is not None else 0,
                        "partial": False, "gate_state": "due",
                        "promoted_value": str(f.get("promoted") or ""),
                        "reopen_gate": str(f.get("reopen_gate") or ""),
                        "description": "contract: " + "; ".join(refused[rec.path.name])})
            # No continue (org 15:11): contract_check judges only records _memory_record marks
            # terminal or done, i.e. memory_state terminal or out of the backlog, and the
            # branch below appends only in-backlog, non-terminal records, so it never lists
            # a refused record twice.
        if rec.fields is None:
            out.append({"file": rec.path.name, "occurrences": 0, "partial": False,
                        "gate_state": "defect", "promoted_value": "", "reopen_gate": "",
                        "description": f"frontmatter defect: {rec.defect.code}"})
            continue
        f = rec.fields
        st = ls.memory_state(f, memory_dir=memory_dir, repo_root=root)
        due = st.due if st.due in ("due", "not_due", "no_number") else "defect"
        occ = ls._count(f.get("occurrences"))
        if not (ls.in_backlog(st.disposition) and not st.terminal
                and (due == "due" or (occ is not None and occ >= ls.CANDIDATE_MIN))):
            continue
        out.append({
            "file": rec.path.name,
            "occurrences": occ if occ is not None else 0,
            # `partial` rules are half-landed, not unstarted: flagged so the backlog can be
            # triaged (finish the half-built one vs start a new one).
            "partial": st.disposition.state == "partial",
            "gate_state": due,
            "promoted_value": str(f.get("promoted", "no")),
            "reopen_gate": str(f.get("reopen_gate") or ""),
            "description": str(f.get("description") or ""),
        })
    return out


REFRESH_PREFIX = "Memory refresh:"


def _open_refresh_todo(todo_script: Path, repo_root: Path) -> bool:
    """True when an open "Memory refresh:" to-do already exists, read through the writer.

    WHY (2026-10-25). Each run added a new row, and two tests ran this job in cron mode
    against the real repo, so every test and mutation run added one: 358 such rows in
    the 2026-10-22 backup, 2,009 three days later. The open row already points at
    the backlog, and the current numbers are in the backlog file, so one is enough.
    An unreadable list counts as "none open": a missing reminder is worse than a second.
    """
    r = subprocess.run(["python3", str(todo_script), "--repo-root", str(repo_root), "list",
                        "--status", "Pending", "--grep", REFRESH_PREFIX.lower()],
                       capture_output=True, text=True)
    try:
        entries = json.loads(r.stdout).get("entries", [])
    except (json.JSONDecodeError, AttributeError):
        return False
    return any(e.get("section") == "Active" and e.get("task", "").startswith(REFRESH_PREFIX)
               for e in entries)


def returned_fixes(repo_root: Path, *, write: bool) -> dict:
    """Lessons dated after the day a commit closed a LESSON-FIX item, on the same file.

    A lesson's rule is the one its row names or the one its disposition names (bump, new-rule).
    One whose rule the item names opens a new item in the same workstream file, once per closed
    item: the new item names the closed one, and closed_lesson_fixes leaves a reopened one out. Any
    other lesson on the file is only reported. The new item's test does not exist yet, so `done`
    refuses it until somebody writes that test. Every problem lands in `errors`, never in an
    exception: this runs in the job whose product is the backlog file.
    """
    out = {"reopened": [], "same_file_other_rule": [], "errors": []}
    try:
        import swarm_lessons_write as slw
        import workstream_write as ww
        lessons = []
        for f in sorted((repo_root / "output").glob("lessons-*/lessons.jsonl")):
            rows = slw.read_rows(f)
            disposed = slw.dispositions(rows)
            for n, row in rows:
                if isinstance(row, dict) and row.get("surface") and not slw.validate(row):
                    day = datetime.fromisoformat(row["at"]).astimezone().date().isoformat()
                    d = disposed.get(n, {})
                    rules = {row.get("rule"), row.get("new_rule"),
                             d["detail"] if d.get("kind") in ("bump", "new-rule") else None}
                    lessons.append((day, f"{f.relative_to(repo_root)}:{n}", row["surface"], rules))
        lessons.sort(key=lambda x: x[:2])
    except Exception as exc:
        out["errors"].append(f"lessons: {type(exc).__name__}: {exc}")
        return out
    for path in sorted((repo_root / "data" / "workstreams").glob("*.md")):
        try:
            text = path.read_text(encoding="utf-8")
            if "LESSON-FIX" not in text:
                continue
            for fix in ww.closed_lesson_fixes(ww._next_items(text, date.today())[1]):
                later = [x for x in lessons if x[0] > fix["closed"] and x[2] == fix["file"]]
                hits = [x for x in later if x[3] & set(fix["rules"])]
                out["same_file_other_rule"] += [{"lesson": ref, "closed_item": fix["id"]}
                                                for _, ref, *_ in (x for x in later if x not in hits)]
                if not hits:
                    continue
                day, ref, *_ = hits[0]
                test = f"test_lesson_fix_{fix['number']}_returned_{fix['id']}"
                action = ww.lesson_fix_action(
                    fix["number"], fix["file"], fix["rules"],
                    f"The problem came back: lesson {ref} of {day}, after the fix closed on "
                    f"{fix['closed']}. Find why that fix did not stop it.", reopens=fix["id"])
                done_when = (f"{fix['test'].split('::')[0]}::{test} passes on main; it fails on the "
                             "commit that closed the first item")
                if write:
                    ww.add_next(path, action, done_when)
                out["reopened"].append({"closed_item": fix["id"], "lesson": ref, "file": str(path),
                                        "written": write})
        except Exception as exc:
            out["errors"].append(f"{path.name}: {type(exc).__name__}: {exc}")
    return out


def main(argv: list[str]) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--memory-dir", required=True, help="path to the auto-memory directory")
    ap.add_argument("--repo-root", default=".", help="job-search repo root, for todo_write.py + backlog output")
    ap.add_argument("--mode", choices=["cron", "interactive"], default="interactive")
    ap.add_argument("--stale-days", type=int, default=60)
    ap.add_argument("--dry-run", action="store_true", help="cron mode: compute but don't write backlog/todo")
    ap.add_argument("--min-coverage", type=float, default=MIN_COVERAGE_DEFAULT,
                    help="percent of feedback rules the scan must be able to see; below it "
                         "the status is LOW_COVERAGE and the exit is 3 (default %(default)s)")
    ap.add_argument("--families", default=None,
                    help="path to framework/rule-families.yaml (default: <repo-root>/framework/rule-families.yaml)")
    ap.add_argument("--family-threshold", type=int, default=FAMILY_THRESHOLD_DEFAULT,
                    help="summed UNPROMOTED occurrences at which a family surfaces (default %(default)s)")
    args = ap.parse_args(argv)

    memory_dir = Path(args.memory_dir).resolve()
    repo_root = Path(args.repo_root).resolve()
    today = date.today()

    demotion_candidates = []
    # Post-backfill (2026-08-13) the corpus deliberately carries NO seeded `last_cited`:
    # seeding today would fake freshness, seeding mtime would fake staleness. The
    # last_cited hook stamps it on the first genuine Read. That leaves a third state --
    # visible to the promotion signal, invisible to the demotion signal, forever --
    # and "never cited since backfill" is arguably the strongest demotion evidence there
    # is. It is reported as its own bucket rather than silently skipped.
    never_cited = []
    terminal_rules = []
    needs_review = 0

    promotion_candidates = candidates_of(memory_dir, repo_root=repo_root)

    for path, fm in load_memory_files(memory_dir):
        try:
            occurrences = int(fm.get("occurrences", 0))
        except ValueError:
            occurrences = 0

        terminal = is_terminal(fm)
        if terminal:
            terminal_rules.append({
                "file": path.name,
                "occurrences": occurrences,
                "terminal_reason": fm.get("terminal_reason", ""),
                "description": fm.get("description", ""),
            })

        if str(fm.get("needs_review", "")).strip().lower() in ("true", "yes", "1"):
            needs_review += 1

        last_cited = fm.get("last_cited", "")
        if not last_cited:
            never_cited.append({
                "file": path.name,
                "occurrences": occurrences,
                "needs_review": str(fm.get("needs_review", "")).strip().lower() in ("true", "yes", "1"),
            })
        if last_cited:
            try:
                lc_date = datetime.strptime(last_cited, "%Y-%m-%d").date()
                age_days = (today - lc_date).days
                if age_days >= args.stale_days:
                    demotion_candidates.append({
                        "file": path.name,
                        "last_cited": last_cited,
                        "age_days": age_days,
                    })
            except ValueError:
                pass  # malformed date, skip rather than guess

    families_path = Path(args.families) if args.families else repo_root / "framework" / "rule-families.yaml"
    families, families_skipped = load_rule_families(families_path)
    fm_by_stem = {path.stem: fm for path, fm in iter_candidate_files(memory_dir)}
    fam_rows = family_candidates(families, fm_by_stem, args.family_threshold)

    coverage = schema_coverage(memory_dir)
    oversized = oversized_context_files(memory_dir, repo_root)

    report = {
        "status": "ok",
        "scanned_dir": str(memory_dir),
        "date": today.isoformat(),
        "promotion_candidates": promotion_candidates,
        "demotion_candidates": demotion_candidates,
        "promotion_count": len(promotion_candidates),
        "demotion_count": len(demotion_candidates),
        # Visible to promotion, invisible to demotion: no last_cited has ever been stamped.
        # A count plus a bounded sample -- right after the Phase 1 backfill this is ~383
        # files, and dumping all of them would bury the two live signals above.
        "never_cited_count": len(never_cited),
        "never_cited_sample": never_cited[:10],
        # Files whose occurrences/promoted were backfilled, not counted. A `1` here means
        # "unknown", not "fired once" -- Phase 2 mining is what resolves them.
        "needs_review_count": needs_review,
        # Rules excluded from the promotion signal because no artifact can enforce them.
        # Listed in full, not sampled: this bucket must stay auditable, since every row is a
        # rule someone decided will never be built. It should grow slowly and be re-read.
        "terminal_rules": terminal_rules,
        "terminal_count": len(terminal_rules),
        # An empty candidate list is only meaningful alongside coverage. Read them together.
        "schema_coverage": coverage,
        # The trigger /trim-context-file never had: it was mutation-verified and then never
        # invoked once, because nothing ever pinged that a file had grown. Reporting is not
        # acting -- this surfaces, the merged hygiene skill decides.
        "oversized_context_files": oversized,
        "oversized_count": len(oversized),
        # Families sum occurrences across members so a shape written down under many
        # names can trip the gate its individual files never will.
        "family_candidates": [r for r in fam_rows if r.get("crosses_threshold")],
        "families_all": fam_rows,
        "family_threshold": args.family_threshold,
        # Empty string when the registry loaded. Non-empty means NO aggregation ran --
        "families_skipped": families_skipped,
    }

    by_gate = {state: [c for c in promotion_candidates if c["gate_state"] == state]
               for state in GATE_STATES}
    report["due_count"] = len(by_gate["due"])
    report["not_due_count"] = len(by_gate["not_due"])
    report["gate_no_number_count"] = len(by_gate["no_number"])
    report["gate_defect_count"] = len(by_gate["defect"])

    # A scan that cannot see most of the rules returns a short list that reads as an
    # all-clear (2026-08-13: 1 candidate at 3.5% coverage). Below the floor the result is
    # not a result: the status says so and the exit is non-zero. An empty directory has
    # nothing to cover and is not failed for it.
    low_coverage = (coverage["feedback_rules"] > 0
                    and coverage["feedback_pct"] < args.min_coverage)
    exit_code = LOW_COVERAGE_EXIT if low_coverage else 0
    if low_coverage:
        report["status"] = "LOW_COVERAGE"
        report["reason"] = (f"the scan can see {coverage['feedback_pct']}% of feedback rules "
                            f"({coverage['feedback_visible']} of {coverage['feedback_rules']}); "
                            f"the floor is {args.min_coverage}%")
    report["floor_pct"] = args.min_coverage

    if args.mode == "interactive":
        sys.stdout.write(json.dumps(report, indent=2) + "\n")
        sys.exit(exit_code)

    # --- cron mode: regenerate the living backlog doc + surface a todo ---
    backlog_path = memory_dir / "promotion-backlog.md"
    lines = [
        "# Promotion / Demotion Backlog (living doc)",
        "",
        f"Auto-generated by `tools/scan_promotion_candidates.py` -- last run {today.isoformat()}.",
        "Only covers memory files with an `occurrences:` frontmatter field (opted into the schema, 2026-07-08+).",
        "Pre-2026-07-08 corpus was hand-swept once; see `promotion-backlog-2026-07.md` for that one-time pass.",
        "",
    ]
    if low_coverage:
        lines += [f"**LOW COVERAGE: {report['reason']}. The lists below are incomplete.**", ""]
    sections = (
        ("due", "## Due for promotion (occurrences reached the rule's own reopen_at)"),
        ("no_number", "## Gate needs a number (no reopen_at, so it cannot be judged; set it with memory_write.py set)"),
        ("defect", "## Frontmatter defect (unreadable, or reopen_at / occurrences not a number)"),
        ("not_due", "## Not due yet (fired twice or more, fewer times than its own gate)"),
    )
    for state, heading in sections:
        lines += [heading, ""]
        if by_gate[state]:
            for c in by_gate[state]:
                gate = f" -- gate: {c['reopen_gate']}" if c["reopen_gate"] else ""
                lines.append(f"- `{c['file']}` ({c['occurrences']}x){gate}")
        else:
            lines.append("_none_")
        lines.append("")
    lines.pop()
    lines += ["", "## Demotion candidates (unread >= {}d)".format(args.stale_days), ""]
    if demotion_candidates:
        for c in demotion_candidates:
            lines.append(f"- `{c['file']}` (last cited {c['last_cited']}, {c['age_days']}d ago)")
    else:
        lines.append("_none_")
    # F1, found by adversarial review 2026-09-21: family aggregation was computed and
    # placed in the JSON report, while cron mode built the backlog and the todo trigger
    # from the two per-FILE lists only. A family could cross its threshold and nothing
    # headless would ever say so -- the new dimension was measured and the action surface
    # still behaved as though only the old one existed. That is the defect class this
    # whole feature exists to catch, in the feature itself.
    crossing = [r for r in fam_rows if r.get("crosses_threshold")]
    # Reads ONE field. Adding a sixth gap bucket to the producer surfaces here for free.
    registry_defects = [r for r in fam_rows if not r.get("fully_covered", False)]
    lines += ["", f"## Rule families (summed unpromoted occurrences >= {args.family_threshold})", ""]
    if families_skipped:
        lines.append(f"_NO FAMILY AGGREGATION RAN: {families_skipped}_")
    elif crossing:
        for r in crossing:
            lines.append(
                f"- `{r['canonical']}` -- **{r['occurrences_unpromoted']} unpromoted fires** "
                f"across {r['members']} members ({r['promoted_members']} already promoted)")
    else:
        lines.append("_none crossing_")
    if registry_defects:
        lines += ["", "**Registry defects** (these silently shrink or inflate a family's count):", ""]
        for r in registry_defects:
            bits = []
            if r.get("error"):
                bits.append(r["error"])
            bits.extend(r.get("gaps") or [])
            lines.append(f"- `{r.get('canonical')}` -- " + "; ".join(bits))
    # SCHEMA VIOLATIONS. promotion_schema.py enforces the frontmatter invariants that make
    # a promotion an observable event, and until 2026-09-21 it ran from NOTHING: not a hook,
    # not a launchd job, not a skill -- it appeared in the tree, in one comment, and in a log
    # file. A gate nobody runs is indistinguishable from a gate that passes.
    #
    # It is IMPORTED here rather than copied or scheduled separately, so the invariants
    # cannot drift from their definition and so the violations land in the file this job
    # already writes and the user already reads. Failures are caught: a schema-gate error must
    # not take down the backlog regeneration, which is this job's actual product.
    schema_lines = []
    try:
        import promotion_schema as _ps
        # The SAME grandfather list the CLI uses. Passing {} instead reported 308
        # violations against the CLI's 48 -- a second, stricter answer to the same
        # question, which is how two readings of one gate start disagreeing.
        _rep = _ps.scan(memory_dir, _ps.load_grandfather(_ps.DEFAULT_GRANDFATHER))
        # I8 (an unproven exit1) is two lines per record and arrives in bulk, so it is
        # listed AFTER the other invariants: the 40-line cap below must not hide I1-I7.
        _viol = sorted(_rep.get("violations") or [], key=lambda v: ": I8 " in v)
        schema_lines = [
            "",
            "## Schema violations",
            "",
            f"- `promotion_schema.py`: {len(_viol)} violation(s) across "
            f"{len({v.split(':')[0] for v in _viol})} file(s). A promotion missing its "
            "date or exit path is not an observable event, and a reopen gate naming no "
            "number can never trip on a count.",
        ]
        if "exit1_completed" in _rep:
            schema_lines.append(
                f"- exit1 proven (I8): {_rep['exit1_proven']} of {_rep['exit1_completed']} "
                "completed exit1 records name a gate and a test node that reaches it.")
        schema_lines += [f"  - {v}" for v in _viol[:40]]
        if len(_viol) > 40:
            schema_lines.append(f"  - ...and {len(_viol) - 40} more")
    except Exception as exc:                      # pragma: no cover - defensive
        schema_lines = ["", "## Schema violations", "",
                        f"- could not run promotion_schema: {exc}"]
    lines += schema_lines

    returned = returned_fixes(repo_root, write=not args.dry_run)
    report["returned_fixes"] = returned
    lines += ["", "## Returned lesson fixes", ""]
    lines += ([f"- {label}: {r['closed_item']}, lesson {r['lesson']}"
               for label, key in (("reopened", "reopened"), ("same file, other rule", "same_file_other_rule"))
               for r in returned[key]]
              + [f"- error: {e}" for e in returned["errors"]]) or ["_none_"]

    lines += [
        "",
        "## Signal health",
        "",
        f"- Schema coverage: {coverage['feedback_visible']}/{coverage['feedback_rules']} "
        f"feedback rules visible to the promotion signal ({coverage['feedback_pct']}%).",
        f"- Never cited: {len(never_cited)} visible files have no `last_cited` yet "
        "(the hook stamps it on first genuine Read; until then they cannot go stale).",
        f"- Needs review: {needs_review} files carry backfilled counts -- `occurrences: 1` "
        "there means UNKNOWN, not once.",
        "",
    ]

    if not args.dry_run:
        backlog_path.write_text("\n".join(lines), encoding="utf-8")

    # Crossing families and registry defects are ACTIONABLE and must reach the todo,
    # or the aggregation is a number in a file nobody opens.
    new_total = (len(by_gate["due"]) + len(by_gate["no_number"]) + len(by_gate["defect"])
                 + len(demotion_candidates)
                 + len(crossing) + len(registry_defects))
    if new_total and not args.dry_run:
        todo_script = repo_root / "tools" / "todo_write.py"
        if todo_script.exists() and not _open_refresh_todo(todo_script, repo_root):
            subprocess.run(
                ["python3", str(todo_script), "--repo-root", str(repo_root), "add",
                 (f"{REFRESH_PREFIX} {len(by_gate['due'])} rules due for promotion + "
                  f"{len(by_gate['no_number'])} with no reopen_at + "
                  + (f"{len(by_gate['defect'])} with a frontmatter defect + " if by_gate["defect"] else "")
                  + f"{len(demotion_candidates)} demotion candidates"
                  + (f" + {len(crossing)} rule FAMILY crossing its threshold" if crossing else "")
                  + (f" + {len(registry_defects)} family registry defect(s)" if registry_defects else "")
                  + " -- see memory/promotion-backlog.md"),
                 "Low"],
                capture_output=True, text=True,
            )

    report["backlog_written"] = str(backlog_path) if not args.dry_run else None
    sys.stdout.write(json.dumps(report, indent=2) + "\n")
    sys.exit(exit_code)


if __name__ == "__main__":
    main(sys.argv[1:])
