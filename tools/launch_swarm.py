#!/usr/bin/env python3
"""launch_swarm.py - open one Terminal window per overnight-swarm section, but only from a
brief that passes brief_check.

WHY. Across 9 overnight runs, about 12-14 failures came from what the brief left out:
no ranked backlog, no file ownership, no standby org, rules sent by message after launch
(DECISIONS.md row C1, 2026-11-21). On 2026-11-23 the same shape fired three times before
any section had worked an hour: the brief named a previous org while the launch named
another; no section had a log file and the logging rules arrived after launch; rules
12-18 were added to the brief after all sessions had read it. A template alone is prose.
This launcher is the step every swarm already goes through, so the template's
requirements are checked here, before any window opens.

WHAT brief_check REQUIRES (framework/templates/overnight-brief.md is the shape):
  * an `Organizer: **<name>**` line equal to --org, a `Standby org: **<name>**` line and a
    `Needs owner:` line (or the legacy label built from the owner's first name, see
    needs_legacy), and output/<run>/NEEDS-OWNER.md (or the legacy file) next to the brief;
  * a `Job-search output: <what the run produces that the search uses>` line above the first
    heading, not none and not a placeholder (owner ruling, 2026-11-29);
  * the headings Ranked backlog, Rules for every session, Sections and Close-out: run
    metrics, with the backlog before the sections;
  * one `Ends at:` line above the first heading (end_problems); main also refuses to launch once
    that time has passed (launch_end_problems), and main refuses a text that brief_write.py did
    not record, unless the swarm has launched already (brief_record_problems);
  * rules numbered 1 to RULE_COUNT under Rules for every session, equal to the template's, or on a
    reopen the rules this swarm first launched with (launched_text);
  * a tier tag at the end of each rule under a 'Swarm rules ...' heading (tier_problems), and a
    number in the Limits table's child-agent row (agent_cap);
  * at most one section owning guard files, and no other tools/ file beside them (guard_problems);
    staging paths in rule 5's form (staging_problems); a Branch line's main sha named by the
    Clean base line (base_problems);
  * at least one `### <ID>: <title> | moves: <...>` section, each with Owns, Log file
    (a backticked path) and Done when lines; no two sections owning the same backticked path;
  * each section's Outcome, Baseline, Target, Needs owner, Governing workstream, Requires and
    Requirements lines (SECTION_FIELDS); every Requirements item cites a RULING id, a row slug of
    the brief's rules-checked table, or a path:line (requirements_problems);
  * no unfilled `<...>` placeholder in the header lines, the backlog, the rules-checked
    table or the sections. (Placeholders inside the shared rules and in fenced code are
    meant to stay.)

  * a Codex (family openai) AND a Grok (family xai) review of the brief's CURRENT text in
    tools/.cross-model-ledger.jsonl, with every finding on those rows dispositioned
    (review_check, below). While the gate's Grok-outage stand-in is active
    (cross_model_gate.FABLE_STANDIN_UNTIL), a Fable row fills the one missing slot, Grok's or
    Codex's (with_standin). While the sole-reviewer window is active
    (cross_model_gate.FABLE_SOLE_UNTIL, owner ruling 2026-11-29, until 2026-12-05), a Fable row
    fills both slots.

THE REVIEW CHECK. On 2026-11-24 a brief passed every check above while Codex and Grok had
both found the same P0 in it (ledger 1323/1324 F1); the checks read form, not substance.
A ledger row covers the brief when the row is usable, not a waiver, and its `target` holds
a block `===BRIEF START===` ... `===BRIEF END===` whose stripped text EQUALS the brief's
stripped current text. Every brief review in the ledger so far (1323-1332) is framed this
way. Equality, not containment: containment let a reviewed brief launch after text was cut
from its start or end (Codex, S1 r1 F1, P0). Matching is on the text, not a git tree
(the push gate's key), because briefs live in gitignored output/; and codex_verify refuses
gitignored --paths, so a brief review inlines the brief in --target. Rows are read and
numbered exactly as cross_model_gate and finding_write read them, so a refusal names
addresses `finding_write.py set` accepts. Known limits, accepted by the org 2026-11-24:
  * a review fed an excerpt, or a target without the markers, never matches (fails closed);
  * open findings on rows that reviewed an EARLIER text of the brief do not block once
    both families have reviewed the current text. Mitigation: any such row whose framed
    brief carries the same title line and has an open P0 is printed as a WARNING with its
    address, so the org sees it.

THE PROMPT each window starts with is written here (section_prompt), including the logging
block, so that text has one copy.

THE RETRO CHECK (2026-12-04). Every earlier swarm since swarm_retro.RETRO_REQUIRED_FROM must
have an output/swarm-MMDDYY[x]/RETRO.md that passes `tools/swarm_retro.py check`
(framework/templates/swarm-retro.md is its shape). retro_problems() calls
swarm_retro.launch_problems; only a brief dated today (or yesterday before noon), or one whose
swarm is launched and inside swarm_retro.SWARM_MAX_HOURS of its first launch (a reopen, RULING
Q368 a), excuses its own swarm, so an old or impossible folder name excuses nothing.

THE UNOWNED SECURITY CHECK (swarm 121326 S9). An open to-do whose task names SECURITY P0, or
whose task or notes name the next overnight batch, refuses the launch unless a section of this
brief, or of a launched brief whose swarm has no RETRO.md, carries it on a line
`- **Carries to-do:** <exact task text>`. A Carries line naming no open to-do refuses too, and so
does a to-do list that exists but cannot be read (unowned_security_problems). Origin: on
2026-12-12 a SECURITY P0 ruled into "the next overnight batch" sat open all night because no
brief carried it.

ADOPTION: a swarm opened by hand skips all of this. A swarm launched with the Workflow tool
skipped it on 2026-12-03 (swarm-120326: no brief, no review, 95 undisposed lessons of 1202).
tools/check_swarm_retro.py is the Workflow hook that runs the same gate (swarm_retro.py gate); it
is on this branch but is wired only once the owner applies the staged settings.patch, and only in
checkouts whose .claude/settings.json carries it. Agent fan-out and headless `claude -p` launches
are not covered (swarm_retro.py STATED SCOPE).

Usage:
  PYTHONIOENCODING=utf-8 python3 tools/launch_swarm.py output/overnight-<MMDDYY>/brief.md --org <name> [--dry-run] [SECTION ...]
  PYTHONIOENCODING=utf-8 python3 tools/launch_swarm.py --frame output/<slug>/frame.yaml --run output/swarm-<MMDDYY>/ \
      --log-file data/workstreams/<file>.md --org <name> (--dry-run | --owner-yes Q<n>)   # FRAME MODE, below
Exit 0: every section asked for runs. 1: a session does not run (each section is named; frame mode does
not wait). 2: refused, nothing opened.
"""
from __future__ import annotations

import argparse
import fnmatch
import glob
import json
import os
import re
import shlex
import subprocess
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # so `import tools.<name>` finds siblings too (S2b, 2026-11-25)
import cross_model_gate as cmg  # tools/ is sys.path[0] when this runs as a script
from finding_write import read_lines
from vault_paths import main_checkout
from stage_vocab import is_closed_todo_status  # closed to-do: one definition
import design_checklist  # the 13 items: one definition, read at launch and at landing
import swarm_events  # the one event writer; LAUNCH_SENTENCE is the prompt's first sentence
from check_guard_edit_approval import is_guarded  # what a guard file is: one definition
import frame_sections  # the closable table and the derivation, one definition (frame mode)

REQUIRED_HEADINGS = ("Ranked backlog", "Rules for every session", "Sections", "Close-out: run metrics")
RULE_COUNT = 20
LOGGING_BLOCK_MARK = "LOGGING IS MANDATORY"
SECTION_RE = re.compile(r"^### ([SL]\d+): (.*?)\s*$", re.M)
PLACEHOLDER_RE = re.compile(r"<[^<>\n]+>")
MOVES = {"conversations", "applications", "speed"}
# Outcome-first (owner ruling, 2026-11-27, knowledge-base.md next item; S5 2026-11-28). A section must
# say what it moves, how that was measured before, and what it must reach. These are fields a
# schema demands: brief_check refuses the launch without them.
# The owner label (ORG 11, 2026-11-29: owner tokens leave the public template). NEEDS_FIELD and
# NEEDS_FILE are the one definition. Briefs written before the rename used a label built from
# the owner's first name; needs_legacy() builds that spelling at run time from the gitignored
# profile (facts.owner_first, as calibration and run_metrics do), so this file names no owner.
# With no profile (a fresh clone) there is no legacy label. A later run removes the alias.
NEEDS_FIELD = "Needs owner"
NEEDS_FILE = "NEEDS-OWNER.md"


def needs_legacy(root: Path | None = None) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """(legacy labels, legacy file names), built from the profile under `root` (default: this
    repo). Both empty when the profile or its Name line is missing."""
    import facts  # noqa: PLC0415 (read at call time; facts reads the gitignored profile)
    first = facts.owner_first(Path(LEDGER_ROOT if root is None else root))
    if not first:
        return (), ()
    return (f"Needs {first.capitalize()}",), (f"NEEDS-{first.upper()}.md",)


def needs_labels_re(root: Path | None = None) -> str:
    """The Needs header labels a brief may use, as a regex alternation."""
    return "|".join(re.escape(x) for x in (NEEDS_FIELD,) + needs_legacy(root)[0])


SECTION_FIELDS = ("Outcome", "Baseline", "Target", NEEDS_FIELD, "Governing workstream", "Requires",
                  "Requirements")
# The section is the design doc (output/analysis/120426-ready-by-morning-design.md §3, Nick
# 2026-12-04). Its Requirements line names what the section must keep, and every item on it
# cites a source, or the launch is refused (design §8a, Grok r2 F5): a RULING id, a row slug of
# this brief's "Rules checked against this plan" table, or a path:line. Items are separated by
# ';' or ',' outside parentheses.
from swarm_events import RULING_ID_RE  # noqa: E402  one definition, beside the trailer reader
PATH_LINE_RE = re.compile(r"(?<![\w/.-])[\w.-]+(?:/[\w.-]+)*\.[A-Za-z0-9]+:\d+(?![\w.])")
# Every brief names the job-search output its run produces (owner ruling, 2026-11-29). One
# run-level line above the first
# heading; brief_check refuses it missing, empty, a placeholder, or none.
JOB_OUTPUT_FIELD = "Job-search output"
JOB_OUTPUT_NONE_RE = re.compile(r"^\s*(?:none|n/?a|nothing|-+)(?![\w/])", re.I)
# The value may not start with "(": "`cmd` = (run 2026-01-01)" has a date and no value (Codex S5 r1 1.F2).
# Any command whose value starts with "(" is refused, so a later well-formed fragment cannot
# carry a malformed one (Codex S5 r2 F2). Not anchored to the first command: a real Baseline
# may open with a command and prose ("`cmd`, run from the main checkout: lists 10 of 12").
BASELINE_RE = re.compile(r"`[^`]+`\s*=\s*[^\s(]")
BASELINE_BAD_RE = re.compile(r"`[^`]+`\s*=\s*\(")
DATE_RE = re.compile(r"\b\d{4}-\d\d-\d\d\b")
WORKSTREAM_RE = re.compile(r"`(data/workstreams/[^`]+\.md)`")
PREMISE_RE = re.compile(r"^`([^`]+)`\s*=\s*(.+?)\s*$")
# Absolute program paths a Premise may call: /usr/bin/grep is how this repo bypasses the
# gitignore-blind grep wrapper (CLAUDE.md), so programs are allowed and data paths are not.
PROGRAM_DIRS = ("/bin/", "/usr/bin/", "/usr/local/bin/", "/opt/homebrew/bin/")
PREMISE_TIMEOUT = 30          # seconds; a Premise is a quick count, not a job
PREMISE_OUTPUT_CAP = 2000     # characters of output kept for the comparison and the message
# The token scan is lexical; /bin/sh follows symlinks, $(...), $HOME and cd at run time, so the
# Premise runs under a kernel profile, and no Premise runs without one (Codex S5 r1 1.F1).
SANDBOX_EXEC = "/usr/bin/sandbox-exec"
# Reads of file DATA are denied by default and allowed only here, plus the root and its git
# common dir (Codex S5 r2 F1: a deny list of four trees left /etc readable). Metadata stays
# readable so paths resolve. /bin/sh aborts (rc 134) without "/" and /private/var/select.
SANDBOX_READ_DATA = (("literal", "/"), ("subpath", "/usr"), ("subpath", "/bin"),
                     ("subpath", "/sbin"), ("subpath", "/System"), ("subpath", "/Library"),
                     ("subpath", "/opt/homebrew"), ("subpath", "/dev"),
                     ("subpath", "/private/var/db/dyld"), ("subpath", "/private/var/select"),
                     ("subpath", "/private/var/db/timezone"),
                     ("literal", "/private/etc/localtime"))
# A Done when that writes these needs the owner (rule 3, hard limits): it must name a Needs owner row.
OWNER_ONLY_RE = re.compile(r"(?<![\w/])(?:data|memory)/|\binstall", re.I)
TEMPLATE = Path(__file__).resolve().parents[1] / "framework" / "templates" / "overnight-brief.md"
LEDGER_ROOT = Path(__file__).resolve().parents[1]
REVIEW_FAMILIES = {"openai": "codex", "xai": "grok"}  # family -> the /verify model that supplies it
# Greedy, first START to last END: the brief itself may contain the marker text (the template's
# own HOW TO USE comment does), and review_command puts no marker before or after the frame.
# A target with two frames is read as one and covers nothing (fails closed). Codex S1 r2 F1.
BRIEF_FRAME_RE = re.compile(r"===BRIEF START===(.*)===BRIEF END===", re.S)
REVIEW_ASK = ("Plan review of this overnight swarm brief (shape: framework/templates/overnight-brief.md). "
              "A finding must show a section that cannot reach its Done-when, a claim false against the "
              "named code, a violated constraint, two sections editing one tracked file, a misstated "
              "number, or a part of a section that could be removed, or merged with existing code, while "
              "still meeting that section's Requirements. Severity P0/P1/P2.")


def review_command(brief: str | Path, model: str, repo: Path | None = None) -> str:
    """The one review command whose ledger row covers this brief: the brief's file is inlined
    between the frame markers by $(cat), so the row carries exactly its text. The template's
    HOW TO USE block prints this same command (test-enforced)."""
    cd = f"cd {shlex.quote(str(repo))} && " if repo else ""
    return (f"{cd}PYTHONIOENCODING=utf-8 python3 tools/codex_verify.py --model {model} "
            f"--target \"{REVIEW_ASK} ===BRIEF START===$(cat {shlex.quote(str(brief))})===BRIEF END===\"")
BACKLOG_ROW_RE = re.compile(r"^\|\s*\d+\s*\|", re.M)


@dataclass
class Section:
    id: str
    title: str
    moves: str | None
    owns: str | None
    log_file: str | None
    done_when: str | None
    body: str
    workarounds: str | None = None


@dataclass
class Brief:
    org: str | None
    standby: str | None
    needs_owner: str | None
    job_output: str | None
    headings: list
    sections: list
    text: str
    needs_label: str = NEEDS_FIELD   # the label this brief used (new, or a legacy one)


def _strip_comments(text: str) -> str:
    return re.sub(r"<!--.*?-->", "", text, flags=re.S)


def _field(body: str, name: str) -> str | None:
    # [ \t]*, not \s*: \s crossed the newline, so an empty field read the next line (Fable r2 F1).
    # A line in a fenced example is not the field (Grok 3745.F1); a found line is never fenced, so
    # its text is the original's.
    m = re.search(rf"^- \*\*{re.escape(name)}:\*\*[ \t]*(.*)$", _blank_fenced(body), re.M)
    return m.group(1).strip() if m and m.group(1).strip() else None


def _blank_fenced(text: str) -> str:
    """`text` with every line inside a code fence blanked to spaces, same length, so a match
    found here slices the original at the same offsets. A heading-shaped line in a fenced
    example is not a heading (Codex P0 on c2b5e3de: a fenced '### S2:' opened a section whose
    carry line counted). Where a fence starts and ends is context_file_audit's one CommonMark
    definition, imported; an unclosed fence runs to the end of the text."""
    from context_file_audit import _fence_mask  # noqa: PLC0415  one definition of a fence
    lines = text.split("\n")
    mask, _ = _fence_mask(lines)
    return "\n".join(" " * len(line) if fenced else line for line, fenced in zip(lines, mask))


def _h2_block(text: str, heading: str) -> str:
    """The text under '## <heading>' up to the next '## ', with headings inside fences ignored."""
    plain = _blank_fenced(text)
    m = re.search(rf"^## {re.escape(heading)}\s*$", plain, re.M)
    if not m:
        return ""
    n = re.search(r"^## ", plain[m.end():], re.M)
    return text[m.end(): m.end() + n.start()] if n else text[m.end():]


def parse_brief(text: str) -> Brief:
    text = _strip_comments(text)
    org = re.search(r"^Organizer: \*\*([^*]+)\*\*", text, re.M)
    standby = re.search(r"^Standby org: \*\*([^*]+)\*\*", text, re.M)
    needs = re.search(rf"^({needs_labels_re()}): `([^`]+)`", text, re.M)
    head = text.split("\n## ", 1)[0]   # run-level lines sit above the first heading
    job = re.search(rf"^{re.escape(JOB_OUTPUT_FIELD)}:[ \t]*(.*)$", head, re.M)
    headings = re.findall(r"^## (.+?)\s*$", _blank_fenced(text), re.M)
    sections_block = _h2_block(text, "Sections")
    sections = []
    # Split on the blanked copy (same offsets), so a fenced '### S<n>:' never opens a section.
    matches = list(SECTION_RE.finditer(_blank_fenced(sections_block)))
    for i, m in enumerate(matches):
        body = sections_block[m.end(): matches[i + 1].start() if i + 1 < len(matches) else len(sections_block)]
        head = m.group(2)
        title, _, moves = head.partition("| moves:")
        log = _field(body, "Log file")
        log_path = re.fullmatch(r"`([^`]+)`", log or "")
        sections.append(Section(
            id=m.group(1), title=title.strip(), moves=moves.strip() or None,
            owns=_field(body, "Owns"), log_file=log_path.group(1) if log_path else None,
            done_when=_field(body, "Done when"), body=body,
            workarounds=_field(body, "Workarounds")))
    return Brief(org=org.group(1).strip() if org else None,
                 standby=standby.group(1).strip() if standby else None,
                 needs_owner=needs.group(2) if needs else None,
                 needs_label=needs.group(1) if needs else NEEDS_FIELD,
                 job_output=job.group(1).strip() if job else None,
                 headings=headings, sections=sections, text=text)


ENDS_AT_FIELD = "Ends at"
ENDS_AT_FORM = f"{ENDS_AT_FIELD}: YYYY-MM-DDTHH:MM-08:00"
ENDS_AT_RE = re.compile(rf"^{ENDS_AT_FIELD}:[ \t]*(.*?)[ \t]*$", re.M)
# A run-level line meant as the end in another spelling. Read as "no end", it would switch the
# review and mutation refusals off without a word, so it is refused instead.
# Any case, separator or leading mark, and "End at" (round 1: 3345.F1, 3346.F4).
ENDS_AT_LOOSE_RE = re.compile(r"^(?:[^\w\n]|[\d_])*ends?(?:[^\w\n]|_)*at(?![^\W_]).*$", re.M | re.I)


def brief_end(text: str) -> tuple:
    """(end, problems): the swarm's end as the brief's one run-level 'Ends at:' line gives it,
    or None when it has none. swarm_events.parse_end is the one definition of a readable end.
    Comments and fenced lines do not count."""
    plain = _blank_fenced(_strip_comments(text))
    head, _, rest = plain.partition("\n## ")
    probs = []
    if ENDS_AT_RE.search(rest):
        probs.append(f"an '{ENDS_AT_FIELD}:' line sits below a heading; put it above the first heading")
    exact = ENDS_AT_RE.findall(head)
    loose = ENDS_AT_LOOSE_RE.findall(head)
    if len(loose) > len(exact):
        odd = next(x for x in loose if not ENDS_AT_RE.match(x))
        probs.append(f"{odd.strip()!r} looks like the swarm's end but is not read; write it as "
                     f"'{ENDS_AT_FORM}'")
    if len(exact) > 1:
        probs.append(f"{len(exact)} '{ENDS_AT_FIELD}' lines; the swarm has one end")
    if probs or not exact:
        return None, probs
    end = exact[0].strip("`")
    try:
        swarm_events.parse_end(end)
    except swarm_events.EventError as exc:
        return None, [str(exc)]
    return end, []


def end_problems(text: str) -> list:
    """Every fault of the brief's end line, a missing one included: without it no launch row
    carries ends_at, and codex_verify and mutation_check never refuse a run after the window."""
    end, probs = brief_end(text)
    if end is None and not probs:
        probs = [f"no '{ENDS_AT_FORM}' line above the first heading: the swarm needs an end"]
    return probs


def now() -> datetime:
    """The launch clock, a function of its own so a test can set it."""
    return datetime.now(timezone.utc)


def launch_end_problems(end: str | None) -> list:
    """[] while the swarm's window is open; a missing end is brief_check's refusal. Asked at launch
    and not in brief_check, which also runs on briefs that are only being edited or generated
    (brief_write, nightly_brief)."""
    if end is None or now() < swarm_events.parse_end(end):
        return []
    return [f"the swarm's window has ended ({ENDS_AT_FIELD}: {end}), so no section starts; file the "
            f"unfinished work as a dated next item, or move the end in the brief and review it again"]


def _rule_lines(text: str) -> dict:
    block = _h2_block(_strip_comments(text), "Rules for every session")
    return {int(m.group(1)): m.group(0).strip() for m in re.finditer(r"^(\d+)\. .*$", block, re.M)}


def template_rules(template: Path = TEMPLATE) -> dict:
    """The template's rules, each as a pattern in which its <placeholders> match any text.
    The template is the one copy of the shared rules; a brief carries them verbatim."""
    out = {}
    for n, line in _rule_lines(template.read_text()).items():
        parts = PLACEHOLDER_RE.split(line)
        out[n] = re.compile(".+?".join(re.escape(x) for x in parts) + r"\Z")
    return out


def launched_text(brief: Path, root: Path) -> str:
    """The brief this swarm first launched with, "" when it has not launched or the copy cannot be
    read. The first launch row names that copy, which passed the checks of its time, so a later edit
    of the template or a new check does not refuse a running swarm's reopens (org ruling 2026-12-22)."""
    stem = swarm_events.stem_of_brief(Path(brief).resolve())
    if stem is None:   # read(stem=None) would return every swarm's rows
        return ""
    main_root = Path(main_checkout(Path(root)))
    for row in swarm_events.read(main_root, "launch", stem):
        rel = row.get("brief_path")
        if row.get("source") != "launch" or not rel or Path(rel).match(FRAME_PLAN_GLOB):
            continue
        try:
            return (main_root / rel).read_text()   # an absolute rel replaces main_root
        except OSError:
            return ""
    return ""


def brief_record_problems(brief: Path, root: Path) -> list:
    """A brief whose text its writer did not record, unless its swarm has launched already. The launch
    asks this, not brief_check: an edit checks a temp file, which has no row of its own."""
    import brief_write   # here, because it imports this module
    brief = Path(brief).resolve()
    stem = swarm_events.stem_of_brief(brief)
    rows = swarm_events.read(Path(main_checkout(Path(root))), "launch", stem) if stem else []
    launched = any(r.get("source") == "launch" and not Path(r.get("brief_path") or "").match(FRAME_PLAN_GLOB)
                   for r in rows)
    if launched or brief_write.recorded(brief):
        return []
    return [f"{brief.name}: tools/brief_write.py did not record this text, so it was made or edited by hand; "
            "move it aside and make it again with `brief_write.py new FILE --input FILE`, then edit it only "
            "with the other commands of brief_write.py"]


def _h2_starting(b: "Brief", prefix: str) -> str:
    """The text under the first '## ' heading that starts with `prefix`, or ''."""
    return next((_h2_block(b.text, h) for h in b.headings if h.startswith(prefix)), "")


RUN_RULES_HEADING = "Swarm rules"
_RUN_RULE_RE = re.compile(r"^(?:[-*+]|\d+[.)])[ \t]+(.*(?:\n(?![-*+][ \t]|\d+[.)][ \t]|[ \t]*$).*)*)", re.M)
TIER_TAG_RE = re.compile(r"\((?:gate|schema|record|import|prose)\b[^()]*(?:\([^()]*\)[^()]*)*\)\.?\s*\Z")
_TOOL_FILE_RE = re.compile(r"(?<![\w/.-])(?:[\w.-]+/)*[\w-]+\.(?:py|sh)\b")


def tier_problems(b: "Brief", root: Path) -> list:
    """Each run rule ends in a tag naming what enforces it (CLAUDE.md, "name the tier"), and a
    script the tag names exists; a bare name is read under tools/."""
    out = []
    for rule in _RUN_RULE_RE.findall(_h2_starting(b, RUN_RULES_HEADING)):
        tag = TIER_TAG_RE.search(rule)
        if not tag:
            out.append(f"run rule {rule[:60]!r} does not end in a tier tag: (gate: <tool>), (schema), "
                       f"(record), (import) or (prose)")
            continue
        for name in _TOOL_FILE_RE.findall(tag.group(0)):
            if not (root / (name if "/" in name else f"tools/{name}")).is_file():
                out.append(f"run rule {rule[:60]!r}: its tier tag names {name}, which does not exist")
    return out


LIMITS_HEADING = "Limits"
AGENT_CAP_ROW = "Child agents per section at once"
_AGENT_CAP_RE = re.compile(rf"^\|\s*{AGENT_CAP_ROW}\s*\|\s*(\d+)\b", re.M | re.I)


def agent_cap(b: "Brief") -> int | None:
    """The number in the Limits table's child-agent row, or None."""
    m = _AGENT_CAP_RE.search(_h2_starting(b, LIMITS_HEADING))
    return int(m.group(1)) if m else None


def guard_problems(sections: list) -> list:
    """One lane at most holds guard files, since each needs the owner's approval of its diff, and
    that lane holds no other tools/ file: a branch mixing them waits whole for the approval."""
    out, lanes = [], []
    for s in sections:
        paths = [p.removeprefix("./") for p in owned_paths(s.owns)]
        # A glob is judged by a name it matches: tools/check_*.py owns guards.
        guards = [p for p in paths if is_guarded(re.sub(r"[*?]+", "x", p))]
        if not guards:
            continue
        lanes.append(f"{s.id} ({', '.join(guards)})")
        other = [p for p in paths if p.startswith("tools/") and p not in guards]
        if other:
            out.append(f"{s.id}: Owns mixes guard files ({', '.join(guards)}) with other tools/ files "
                       f"({', '.join(other)}); give each kind its own section and branch")
    if len(lanes) > 1:
        out.append(f"more than one section owns a guard file: {'; '.join(lanes)}; a swarm has one guard lane")
    return out


_OUTPUT_PATH_RE = re.compile(r"(?<![\w.-])output/[\w./-]+")
_STAGING_PART_RE = re.compile(r"(?:[\w-]+-)?staging(?:-[\w-]+)?")
_STAGING_OK_RE = re.compile(r"output/overnight-\d{6}[a-z]?/[A-Za-z0-9-]+-staging(?:/|\Z)")


def staging_problems(s: "Section") -> list:
    """Staging folders outside rule 5's form, which check_build_log_present blocks once the section
    is already running (swarm 122026, S5). An Input line only cites paths, so it is not read."""
    body = re.sub(r"^- \*\*Input:\*\*.*$", "", s.body, flags=re.M)
    paths = dict.fromkeys(p.rstrip("./") for p in _OUTPUT_PATH_RE.findall(body))
    return [f"{s.id}: staging path {p} is not in rule 5's form output/overnight-<MMDDYY>/<section>-staging/"
            for p in paths if any(_STAGING_PART_RE.fullmatch(x) for x in p.split("/"))
            and not _STAGING_OK_RE.match(p)]


_SHA = r"(?=[0-9a-f]*\d)[0-9a-f]{7,40}\b"
_MAIN_SHA_RE = re.compile(rf"\bmain\b[\s`(]*(?:at\b[\s`(]*)?({_SHA})")


def base_problems(b: "Brief") -> list:
    """A 'main <sha>' on a Branch line that the run's Clean base line does not name."""
    m = re.search(r"^Clean base:.*$", b.text.split("\n## ", 1)[0], re.M)
    known = re.findall(rf"\b{_SHA}", m.group(0)) if m else []
    return [f"{s.id}: Branch is cut from main {sha}, which the Clean base line does not name"
            for s in b.sections for sha in _MAIN_SHA_RE.findall(_field(s.body, "Branch") or "")
            if not any(k.startswith(sha) or sha.startswith(k) for k in known)]


def _moves_ok(moves: str) -> bool:
    values = [v.strip().lower() for v in re.split(r"[,+/]|\band\b", moves) if v.strip()]
    return bool(values) and all(v in MOVES for v in values)


def _ledger_rows(ledger_root: Path) -> tuple[list, int]:
    """(run number, row) pairs numbered as finding_write numbers them, plus unreadable lines."""
    rows, corrupt = [], 0
    for n, line in enumerate(read_lines(cmg.ledger_path(ledger_root)), start=1):
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            row = None
        if isinstance(row, dict):
            rows.append((n, row))
        else:
            corrupt += 1
    return rows, corrupt


def _open(row: dict) -> list:
    """Findings with a blank disposition: cross_model_gate.open_findings' definition."""
    return [f for f in row.get("findings") or []
            if isinstance(f, dict) and not (f.get("disposition") or "").strip()]


# The lines an org change rewrites. A review of the brief still covers it when only these
# differ, since brief_check checks the Organizer line against --org on its own (evidence report
# 112826, friction: every org change voided the reviews and L6 was opened by hand). Standby is
# NOT here: a standby line can carry handover content (org 9f ruling, 2026-11-28).
# Only the org's NAME is exempt, never the rest of the line: deleting the whole line let text
# appended to it, or a new Org address line, launch unreviewed (Grok r1 F3, 2026-11-28).
ORGANIZER_NAME_RE = re.compile(r"^(Organizer: \*\*)[^*\n]+(\*\*)", re.M)
ORG_ADDRESS_LINE_RE = re.compile(r"^Org address:.*$", re.M)
ORG_TOKEN_RE = re.compile(r"(?:\S+ )?\[[0-9a-f]{6}\]")


def review_text(text: str) -> str:
    """The brief text a review is matched on: stripped, with the org's name on the Organizer
    line and its session tokens on an Org address line replaced by ORG. Everything else on
    those lines, and any added line, is still compared."""
    t = ORGANIZER_NAME_RE.sub(r"\1ORG\2", text.strip())
    t = ORG_ADDRESS_LINE_RE.sub(lambda m: ORG_TOKEN_RE.sub("ORG", m.group(0)), t)
    return t.strip()


def framed_briefs(row: dict, marker_re: re.Pattern = BRIEF_FRAME_RE, normalize=review_text) -> list:
    """The text a review row carries between its START/END markers, if any, as `normalize` reads
    it. marker_re is BRIEF_FRAME_RE in brief mode and FRAME_REVIEW_RE in frame mode."""
    m = marker_re.search(row.get("target") or "")
    return [normalize(m.group(1))] if m else []


def frame_reviews(row: dict, marker_re: re.Pattern, normalize=str.strip) -> list:
    """framed_briefs for frame mode: a row counts only when its target opens with FRAME_REVIEW_ASK
    and carries no BRIEF marker, so a review of a brief never covers a frame, even one that
    quotes the frame between FRAME markers (Grok S5 r2 F1)."""
    target = row.get("target") or ""
    if (not target.startswith(FRAME_REVIEW_ASK)
            or "===BRIEF START===" in target or "===BRIEF END===" in target):
        return []
    return framed_briefs(row, marker_re, normalize)


def with_standin(have: set) -> set:
    """The families a brief's reviews count as, with the gate's outage stand-in applied.

    One rule for briefs and pushes (cross_model_gate.families_cover): while
    cmg.fable_standin_active() (the owner's dated ruling), a Fable (author-family) row fills ONE
    missing review slot, Grok's (11-26) or Codex's (11-28, "let fable fill in for codex as
    well"), and only when the other review family is present. While cmg.fable_sole_active()
    (owner ruling 2026-11-29, L1 c: Codex and Grok both out, until 2026-12-05), a Fable row fills
    every missing slot, so Fable alone clears a brief; on 2026-12-06 the one-slot rule
    returns."""
    if cmg.AUTHOR_FAMILY not in have:
        return have
    missing = set(REVIEW_FAMILIES) - have
    # Sole-reviewer window (cmg.FABLE_SOLE_UNTIL, owner ruling 2026-11-29: Codex and Grok out):
    # Fable fills every missing slot. Off on 2026-12-06, when the one-slot rule below holds.
    if cmg.fable_sole_active():
        return have | missing
    if not cmg.fable_standin_active():
        return have
    if len(missing) == 1:
        return have | missing
    return have


def standin_slot(have: set) -> str | None:
    """The model(s) whose slot Fable filled for this set of families, or None. Two filled
    slots (sole window) name both, in a fixed order (Fable standin-1205 F5)."""
    filled = with_standin(have) - have
    return " and ".join(REVIEW_FAMILIES[f] for f in sorted(filled)) if filled else None


def review_check(text: str, ledger_root: Path, brief_path: Path | None = None,
                 marker_re: re.Pattern = BRIEF_FRAME_RE, noun: str = "brief", command=None,
                 normalize=review_text, row_text=framed_briefs) -> list:
    """Every reason the ledger does not show this text reviewed and dispositioned. Brief mode
    reads ===BRIEF START/END===; frame mode passes FRAME_REVIEW_RE, noun 'frame',
    frame_review_command, normalize=str.strip and row_text=frame_reviews, so a review of one
    kind never covers the other and a frame is matched on its exact text (brief mode's Organizer/Org address exemptions are
    for a brief's standby lines; a frame has none, Codex S5 r1 F1)."""
    command = command or review_command
    body = normalize(text)
    rows, corrupt = _ledger_rows(ledger_root)
    if corrupt:
        return [f"{cmg.ledger_path(ledger_root)} has {corrupt} unreadable line(s); "
                f"a corrupt ledger cannot show the {noun} was reviewed"]
    covering = [(n, r) for n, r in rows
                if body and body in row_text(r, marker_re, normalize)
                and not r.get("waived") and cmg.row_is_usable(r)]
    problems = []
    have = with_standin({cmg.row_model(r) for _, r in covering})
    for fam, model in REVIEW_FAMILIES.items():
        if fam not in have:
            problems.append(f"no {model} review (family {fam}) in the cross-model ledger covers this {noun}'s "
                            f"current text (an edit after a review voids it). Review it with:\n      "
                            f"{command(brief_path or ('<brief.md>' if noun == 'brief' else f'<{noun}>'), model, ledger_root)}")
    for n, r in covering:
        for f in _open(r):
            problems.append(f"open finding {n}.{f.get('id')} ({f.get('severity', '?')}, {r.get('model', '?')}) "
                            f"on a review of this {noun}; disposition it with finding_write.py set")
    return problems


def review_warnings(text: str, ledger_root: Path) -> list:
    """Open P0s on reviews of an EARLIER text of this brief (same title line). Not blocking."""
    body = review_text(text)
    title = next((ln for ln in body.splitlines() if ln.startswith("# ")), None)  # None matches no line
    out = []
    for n, r in _ledger_rows(ledger_root)[0]:
        framed = framed_briefs(r)
        if body not in framed and any(title in fb.splitlines() for fb in framed):
            for f in _open(r):
                if f.get("severity") == "P0":
                    out.append(f"open P0 {n}.{f.get('id')} ({r.get('model', '?')}) on a review of an earlier "
                               f"text of this brief: {f.get('summary', '')[:160]}")
    have = {cmg.row_model(r) for _, r in _ledger_rows(ledger_root)[0]
            if body and body in framed_briefs(r) and not r.get("waived") and cmg.row_is_usable(r)}
    slot = standin_slot(have)
    if slot and " and " in slot:
        out.append(f"Fable filled both review slots on this brief (Codex and Grok out; sole-reviewer "
                   f"ruling, cross_model_gate.FABLE_SOLE_UNTIL = {cmg.FABLE_SOLE_UNTIL})")
    elif slot:
        out.append(f"Fable stood in for {slot.capitalize()} on this brief ({slot.capitalize()}-outage ruling, "
                   f"cross_model_gate.FABLE_STANDIN_UNTIL = {cmg.FABLE_STANDIN_UNTIL})")
    return out


def repo_root_of(brief: Path, fallback: Path) -> Path:
    """The checkout the brief lives in: the nearest ancestor holding a .git entry (a linked
    worktree has a .git FILE). A worktree copy of this tool then still checks the main
    checkout's data/ and branches, where the brief is. `fallback` when none is found."""
    for d in Path(brief).resolve().parents:
        if (d / ".git").exists():
            return d
    return Path(fallback)


def _branches(root: Path) -> set:
    r = subprocess.run(["git", "-C", str(root), "for-each-ref", "--format=%(refname:short)",
                        "refs/heads"], capture_output=True, text=True, env=_git_env())
    return set(r.stdout.split()) if r.returncode == 0 else set()


def _git_env() -> dict:
    # Every GIT_* of the caller removed, so an exported GIT_DIR cannot point the check at
    # another repository.
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def _requires_problems(sid: str, requires: str, root: Path) -> list:
    """Requires: clauses split on ';', each 'none' or naming branches that must already be on main.
    A dependency only a later part of the section needs goes on its Do line: an unchecked clause
    here idled a section for 3 h 10 min (swarm 121326, orchestration.md 2026-12-20)."""
    first, *rest = requires.split(";")
    known = _branches(root)
    return [p for c in [first] + [c for c in rest if c.strip()]
            for p in _clause_problems(sid, c, known, root)]


def _clause_problems(sid: str, clause: str, known: set, root: Path) -> list:
    if re.fullmatch(r"\s*none\.?\s*", clause, re.I):
        return []
    # Trailing sentence punctuation is not part of a branch name ("a and b." checks b; Fable
    # S5 r1 F1). A misspelled name is still dropped (parked: name branches in backticks).
    words = [w.rstrip(".,;:") for w in re.findall(r"[A-Za-z0-9][\w./-]*", clause)]
    named = [w for w in words if w in known and w != "main"]
    if not named:
        return [f"{sid}: Requires names no local branch and is not 'none' ({clause.strip()!r}); "
                f"name the branches that must be on main, or write none"]
    out = []
    for b in named:
        r = subprocess.run(["git", "-C", str(root), "merge-base", "--is-ancestor", b, "main"],
                           capture_output=True, env=_git_env())
        if r.returncode != 0:
            out.append(f"{sid}: Requires names {b}, which is not an ancestor of main")
    return out


def _premise_refusal(cmd: str, root: Path) -> str | None:
    """Why a Premise command may not run, or None. It runs through a subprocess, where no
    PreToolUse guard sees it (org 2f, 2026-11-27), so the guards' boundaries are applied
    here: never the sealed sibling, never an env file, never a path outside the repo."""
    if re.search(r"sealed", cmd, re.I):
        return "names the sealed directory"
    if re.search(r"(^|[\s/'\"=])\.env", cmd):
        return "names an env file"
    for tok in re.findall(r"[^\s'\";|&<>()]+", cmd):
        if tok.startswith("~") or ".." in tok.split("/"):
            return f"names a path outside the repo ({tok})"
        if tok.startswith("/") and not tok.startswith(PROGRAM_DIRS):
            try:
                Path(tok).resolve().relative_to(root.resolve())
            except ValueError:
                return f"names a path outside the repo ({tok})"
    return None


def _sandbox_profile(root: Path) -> str:
    """File data readable only in system program trees, the root and its git common dir;
    never an env file; no writes except /dev/null. A rule on a specific operation beats a
    file-read* rule whatever the order, so every read rule here names file-read-data."""
    real = root.resolve()
    allow = [real]
    # The common git dir, from the one main-checkout resolver (test_main_checkout_single_source).
    common = main_checkout(real) / ".git"
    if common.is_dir():
        allow.append(common.resolve())
    q = lambda s: '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'
    reads = [f"({kind} {q(path)})" for kind, path in SANDBOX_READ_DATA]
    reads += [f"(subpath {q(a)})" for a in allow]
    return ("(version 1)(allow default)"
            "(deny file-read-data)"
            f"(allow file-read-data {' '.join(reads)})"
            '(deny file-read-data (regex #"/\\.env[^/]*$"))'
            "(deny file-write*)"
            '(allow file-write* (literal "/dev/null"))')


def run_premise_command(cmd: str, root: Path) -> tuple:
    """Run a command the way a Premise runs: its refusals first, then sandbox-exec with the
    premise profile, read-only git, a timeout. Returns (kind, value): ("refused", the reason),
    ("no_sandbox", None), ("timeout", None) or ("ran", the CompletedProcess). Shared with
    tools/design_write.py, whose page searches run in this sandbox (3123.F13)."""
    why = _premise_refusal(cmd, root)
    if why:
        return "refused", why
    if not os.access(SANDBOX_EXEC, os.X_OK):
        return "no_sandbox", None
    env = dict(_git_env(), GIT_CONFIG_GLOBAL="/dev/null")
    try:
        r = subprocess.run([SANDBOX_EXEC, "-p", _sandbox_profile(root), "/bin/sh", "-c", cmd],
                           cwd=str(root.resolve()), capture_output=True, text=True,
                           timeout=PREMISE_TIMEOUT, env=env)
    except subprocess.TimeoutExpired:
        return "timeout", None
    return "ran", r


def _premise_problems(sid: str, premise: str, root: Path) -> list:
    m = PREMISE_RE.match(premise)
    if not m:
        return [f"{sid}: Premise must read '`<command>` = <value>' ({premise!r})"]
    cmd, want = m.group(1), m.group(2).strip()
    kind, r = run_premise_command(cmd, root)
    if kind == "refused":
        return [f"{sid}: Premise not run: the command {r}"]
    if kind == "no_sandbox":
        return [f"{sid}: Premise not run: {SANDBOX_EXEC} is missing, and a Premise runs only "
                f"inside the sandbox"]
    if kind == "timeout":
        return [f"{sid}: Premise command timed out after {PREMISE_TIMEOUT}s: {cmd}"]
    got = (r.stdout or "")[:PREMISE_OUTPUT_CAP].strip()
    if got != want:
        return [f"{sid}: Premise claims {want!r} but the command prints {got[:200]!r}: {cmd}"]
    return []


def rules_table_slugs(text: str) -> set:
    """The first cell of each row of the brief's '## Rules checked against this plan' table,
    without backticks: the rule slugs a Requirements item may cite."""
    rows = [ln for ln in _h2_block(_strip_comments(text), "Rules checked against this plan").splitlines()
            if ln.strip().startswith("|")]
    return {c for c in (ln.strip().strip("|").split("|")[0].strip().strip("`").strip()
                        for ln in rows[2:]) if c}


def _requirement_items(value: str) -> list:
    """The items of a Requirements line: split on ';' and ',' outside parentheses."""
    items, depth, cur = [], 0, ""
    for ch in value:
        depth += (ch == "(") - (ch == ")")
        if ch in ";," and depth <= 0:
            items.append(cur)
            cur = ""
        else:
            cur += ch
    return [i.strip() for i in items + [cur] if i.strip()]


def requirements_problems(sid: str, value: str, slugs: set) -> list:
    """One problem naming every Requirements item that cites no source, or []."""
    def cites(item: str) -> bool:
        return bool(RULING_ID_RE.search(item) or PATH_LINE_RE.search(item)
                    or any(re.search(rf"(?<![\w-]){re.escape(s)}(?![\w-])", item) for s in slugs))
    bad = [i for i in _requirement_items(value) if not cites(i)]
    if not bad:
        return []
    return [f"{sid}: Requirements item(s) {'; '.join(repr(b) for b in bad)} cite no source; "
            f"each item cites a RULING id (Q104), a row slug of this brief's 'Rules checked "
            f"against this plan' table, or a path:line"]


def section_field_problems(s: "Section", root: Path, slugs: set = frozenset()) -> list:
    """The Outcome-first fields of one section (S5, 2026-11-28)."""
    out = []
    values = {name: _field(s.body, name) for name in SECTION_FIELDS}
    for old in needs_legacy()[0]:
        values[NEEDS_FIELD] = values[NEEDS_FIELD] or _field(s.body, old)
    for name, v in values.items():
        if not v:
            out.append(f"{s.id}: no '- **{name}:**' line")
    base = values["Baseline"]
    if base and (BASELINE_BAD_RE.search(base) or not (BASELINE_RE.search(base)
                                                   and DATE_RE.search(base))):
        out.append(f"{s.id}: Baseline needs a backticked command, the value it printed and the "
                   f"date it ran ('`<cmd>` = <value> (run YYYY-MM-DD ...)')")
    ws = values["Governing workstream"]
    if ws:
        paths = WORKSTREAM_RE.findall(ws)
        if not paths:
            out.append(f"{s.id}: Governing workstream names no `data/workstreams/<file>.md`")
        for rel in paths:
            if not (root / rel).is_file():
                out.append(f"{s.id}: Governing workstream {rel} does not exist")
    if values["Requires"]:
        out += _requires_problems(s.id, values["Requires"], root)
    if values["Requirements"]:
        out += requirements_problems(s.id, values["Requirements"], slugs)
    owner = values[NEEDS_FIELD]
    if s.done_when and owner and re.fullmatch(r"\s*none\.?\s*", owner, re.I) \
            and OWNER_ONLY_RE.search(s.done_when):
        out.append(f"{s.id}: Done when names data/, memory/ or an install, which needs the "
                   f"owner, but {NEEDS_FIELD} is none")
    premise = _field(s.body, "Premise")
    if len(re.findall(r"^- \*\*Premise:\*\*", s.body, re.M)) > 1:
        # _field reads the first line only, so a second claim would go unchecked (Fable S5 r1 F2).
        out.append(f"{s.id}: more than one Premise line; one Premise per section")
    elif premise:
        out += _premise_problems(s.id, premise, root)
    return out


# ---------------------------------------------------------------- lesson dispositions
# L3 unit 7 (swarm 120226; Nick 2026-12-02 14:22 item 5): the next swarm cannot launch while an
# EARLIER swarm left a lesson with no disposition. "Earlier" is by date: the lesson's swarm id
# (learning_ledger.swarm_date) against the launching brief's folder date, so Run 2 of a swarm is
# never blocked by its own Run 1 lessons (org job-search-70, 2026-12-02). Rows of swarms dated before
# learning_ledger.DISPOSITION_REQUIRED_FROM are exempt by id (org note 2199.F12). The vocabulary
# and the reader are imported, never copied.
# A same-day second swarm takes a letter (swarm-112926b, lessons-1129b): Fable diff F1.
_BRIEF_FOLDER_RE = re.compile(r"^(?:swarm|overnight)-(\d{2})(\d{2})(\d{2})([a-z]?)$")


def swarm_key(date: str, letter: str = "") -> tuple:
    """The order of swarms: by date, then by letter, with no letter first (1203 < 1203b <
    1203c). Comparing dates alone let a same-day lettered swarm launch past the unlettered
    swarm's undisposed rows (Fable 2222.F1, P0, org ruling 2026-12-02)."""
    return (date, letter)


def _id_letter(swarm_id: str) -> str:
    m = re.fullmatch(r"\d{4}([a-z]?)", str(swarm_id or ""))
    return m.group(1) if m else ""


# A path on an Owns line: every backticked one, and every bare FILE path (a name with an
# extension, with or without folders). Parenthesized notes are dropped first, so "(the rows for
# it only)" names nothing (Grok 2537.F1, 2539.F9: bare paths were skipped, so two sections could
# own one file unnoticed). A bare folder is not read: "their tests under tests/scripts/" is
# where files sit, not a claim on the folder (swarm-120626c S6-S8, checked on 17 briefs).
OWNED_PATH_RE = re.compile(r"(?<![\w/.-])(?:[\w.-]+/)*[\w-][\w.-]*\.[A-Za-z][A-Za-z0-9]{1,7}(?![\w/])")


def owned_paths(owns: str | None) -> list:
    """Every path an Owns line names, backticked or not, in order, without repeats."""
    out = []
    text = owns or ""
    for p in re.findall(r"`([^`]+)`", text):
        out.append(p.strip())
    text = re.sub(r"`[^`]*`", " ", text)
    for _ in range(text.count("(")):   # innermost first; one pass per "(" empties every nest
        text = re.sub(r"\([^()]*\)", " ", text)
    out += OWNED_PATH_RE.findall(text)
    return list(dict.fromkeys(x.rstrip(".,;") for x in out if x.strip()))


# ---------------------------------------------------------------- the outside check
# Rulings Q392 and Q393 (swarm 122726 S2): a section that builds code or changes records names who
# checks its result from outside. The form of the line lives here; swarm_retro.py (the rows) and
# land_branch.py (the landing) import it.
OUTSIDE_FIELD = "Outside check"
OUTSIDE_KINDS = ("run", "reader", "owner")
OUTSIDE_FORM = (f"- **{OUTSIDE_FIELD}:** run|reader|owner `<command, reader or {NEEDS_FIELD} row>` "
                f"against `<input>`; pass: <result> (owner has no against)")
_OUTSIDE_RE = re.compile(r"(\w+)\s+`([^`]+)`(?:\s+against\s+`([^`]+)`)?\s*;\s*pass:\s*(\S.*)")
_OUTSIDE_NONE_RE = re.compile(r"none\.?", re.I)
_FOLDER_PATH_RE = re.compile(r"(?<![\w/.*-])[\w.*-]+(?:/[\w.*-]*)+")
# The section's own tests, started directly or through a tool that runs pytest.
_OWN_TESTS_RE = re.compile(r"\bpy\.?test\b|(?<![\w-])tests/|\b(?:suite_record|mutation_check|mutation_sweep)\.py\b")


def outside_lines(s: "Section") -> list:
    """The value of each Outside check line of the section, lines inside a code fence left out."""
    return [v.strip() for v in re.findall(rf"^- \*\*{OUTSIDE_FIELD}:\*\*[ \t]*(.*)$",
                                          _blank_fenced(s.body), re.M)]


def has_outside_line(s: "Section") -> bool:
    """Does the section name an outside check ("none" names none)? Then it owes a row."""
    return any(v and not _OUTSIDE_NONE_RE.fullmatch(v) for v in outside_lines(s))


def _owned_places(owns: str | None) -> list:
    """owned_paths plus every bare folder or glob, normalized."""
    return [os.path.normpath(p) for p in owned_paths(owns) + _FOLDER_PATH_RE.findall(owns or "")]


def needs_outside_check(s: "Section") -> bool:
    """False only when nothing outside output/ can change: no branch, every owned path under
    output/, and no state writer. One of the three alone is not enough (L1 and L4 of 122726)."""
    places = _owned_places(s.owns)
    return not (re.match(r"none\b", (_field(s.body, "Branch") or "").strip("` "), re.I)
                and places and all(f"{p}/".startswith("output/") for p in places)
                and design_checklist.NA_RE.match(_field(s.body, "Writer") or ""))


def outside_check_problems(s: "Section", root: Path, folder: Path) -> list:
    """Every reason the section's Outside check line does not count. `folder` is the swarm's own."""
    lines = outside_lines(s)
    if len(lines) > 1:
        return [f"{s.id}: more than one {OUTSIDE_FIELD} line; one per section"]
    if not has_outside_line(s):
        return [f"{s.id}: no '- **{OUTSIDE_FIELD}:**' line; it builds code or changes records. "
                f"Form: {OUTSIDE_FORM}"] if needs_outside_check(s) else []
    m = _OUTSIDE_RE.fullmatch(lines[0])
    if not m or m.group(1) not in OUTSIDE_KINDS:
        return [f"{s.id}: {OUTSIDE_FIELD} does not have the form {OUTSIDE_FORM}"]
    kind, who, given, _ = m.groups()
    who = " ".join(who.split())
    if kind == "owner":
        owner = " ".join(" ".join(_field(s.body, f) or "" for f in (NEEDS_FIELD, *needs_legacy()[0])).split())
        out = [f"{s.id}: {OUTSIDE_FIELD} owner takes no against"] if given else []
        if not re.search(rf"(?<!\w){re.escape(who)}(?!\w)", owner):
            out.append(f"{s.id}: {OUTSIDE_FIELD} names owner row {who!r}, which is not on the "
                       f"{NEEDS_FIELD} line")
        return out
    out = []
    if kind == "run":
        baseline = [" ".join(c.split()) for c in re.findall(r"`([^`]+)`", _field(s.body, "Baseline") or "")]
        if who in baseline:
            out.append(f"{s.id}: {OUTSIDE_FIELD} runs the Baseline command, the section's own measure")
        if _OWN_TESTS_RE.search(who):
            out.append(f"{s.id}: {OUTSIDE_FIELD} runs tests, which the section writes itself")
    if not given:
        return out + [f"{s.id}: {OUTSIDE_FIELD} {kind} names no input (against `<input>`)"]
    main_root = Path(main_checkout(Path(root))).resolve()
    given = re.sub(r":\d+$", "", given.strip())
    found = [Path(p).resolve() for p in glob.glob(str(main_root / given), recursive=True)]
    if not found:
        out.append(f"{s.id}: {OUTSIDE_FIELD} input {given} does not exist")
    for p in found:
        rel = os.path.relpath(p, main_root)
        if any(q == "." or rel == q or rel.startswith(q + "/") or fnmatch.fnmatch(rel, q)
               for q in _owned_places(s.owns)):
            out.append(f"{s.id}: {OUTSIDE_FIELD} input {rel} is on the section's own Owns line")
        elif p.is_relative_to(Path(folder).resolve()):
            out.append(f"{s.id}: {OUTSIDE_FIELD} input {rel} is in this swarm's own folder")
    return out


def launch_key(brief: Path) -> tuple | None:
    """swarm_key of the brief's folder (output/swarm-MMDDYY[x]/ or output/overnight-MMDDYY[x]/),
    else None. The path is resolved, so a relative brief.md still reads its folder (F2)."""
    m = _BRIEF_FOLDER_RE.match(Path(brief).resolve().parent.name)
    if not m:
        return None
    import datetime as _dt
    try:
        d = _dt.date(2000 + int(m.group(3)), int(m.group(1)), int(m.group(2))).isoformat()
    except ValueError:
        return None
    return swarm_key(d, m.group(4))


def launch_date(brief: Path) -> str | None:
    """ISO date of the brief's folder, else None."""
    k = launch_key(brief)
    return k[0] if k else None


# A section names the lesson row it fixes with one line per row, in exactly this form:
#   - **Fixes lesson:** lessons-1209b/lessons.jsonl:18
# That row does not refuse THIS brief; every other undisposed row still does, and the row stays
# undisposed everywhere else (learning_ledger, /standup) until the org disposes it as fixed with
# the commit. Owner ruling 2026-12-10, data/workstreams/funnel-intake.md "RULINGS swarm 121026:
# lesson gate": a swarm that fixes lessons could not launch, because `fixed` needs the fix's
# commit. Fail closed: a Fixes lesson line in any other form names nothing and is itself a
# problem, and so is a target that matches no undisposed row (a typo must not pass silently).
FIXES_LESSON_FIELD = "Fixes lesson"
_FIXES_LESSON_LINE_RE = re.compile(rf"^- \*\*{FIXES_LESSON_FIELD}:\*\*[ \t]*(.*)$", re.M)
FIXES_LESSON_TARGET_RE = re.compile(r"lessons-\d{4}[a-z]?/lessons\.jsonl:[1-9]\d*")


def _folder_id(row: dict) -> str:
    """The swarm id of the folder a lesson row sits in (lessons-<id>), the id dispose takes."""
    return Path(row["file"]).parent.name[len("lessons-"):]


def lesson_row_ref(row: dict) -> str:
    """The name a Fixes lesson line uses for an undisposed row: <folder>/lessons.jsonl:<line>."""
    return f"{Path(row['file']).parent.name}/lessons.jsonl:{row['line']}"


def lesson_targets(text: str) -> tuple:
    """({row ref: [section ids]}, problems) from the brief's '- **Fixes lesson:**' lines."""
    targets, problems = {}, []
    for s in parse_brief(text).sections:
        for value in _FIXES_LESSON_LINE_RE.findall(s.body):
            v = value.strip()
            if FIXES_LESSON_TARGET_RE.fullmatch(v):
                targets.setdefault(v, []).append(s.id)
            else:
                problems.append(f"{s.id}: '- **{FIXES_LESSON_FIELD}:** {v}' names no lesson row; "
                                f"the only form is '- **{FIXES_LESSON_FIELD}:** "
                                f"lessons-<MMDD[x]>/lessons.jsonl:<line>', one row per line")
    return targets, problems


def exempt_lessons(brief: Path, root: Path) -> list:
    """(row ref, [section ids]) for each undisposed row this brief names as a section's target,
    so the launch can tell the org which rows to dispose as fixed when those sections land."""
    import swarm_lessons_write as sw
    targets, _ = lesson_targets(Path(brief).read_text())
    refs = {lesson_row_ref(r) for r in sw.undisposed(root)}
    return [(t, ids) for t, ids in targets.items() if t in refs]


def fixed_lessons(root: Path, targets) -> set:
    """The rows among `targets` (row refs) that are disposed as fixed. Read through the lessons
    writer's own reader, so a row's own field and a later dispose event both count."""
    import learning_ledger as ll
    import swarm_lessons_write as sw
    out = set()
    for t in targets:
        folder, _, line = t.partition("/lessons.jsonl:")
        done = sw.dispositions(sw.read_rows(sw.path_for(Path(root), folder[len("lessons-"):])))
        if done.get(int(line), {}).get("kind") == ll.DISPOSITION_FIXED:
            out.add(t)
    return out


def lesson_problems(brief: Path, root: Path) -> list:
    """One problem naming every undisposed lesson of an earlier swarm, or []. A row a section
    names on a Fixes lesson line does not count for this brief (see FIXES_LESSON_FIELD); such a line
    may also name a row already disposed as fixed, and any other target is a problem."""
    import learning_ledger as ll
    import swarm_lessons_write as sw
    key = launch_key(brief)
    when = key[0] if key else None
    targets, problems = lesson_targets(Path(brief).read_text())
    undone = sw.undisposed(root)
    refs = {lesson_row_ref(r) for r in undone}
    # A row disposed as fixed is one its section has landed, as the launcher tells the org to do;
    # refusing it blocked every later reopen of the same brief (2026-12-22).
    known = refs | fixed_lessons(root, set(targets) - refs)
    for t, ids in targets.items():
        if t not in known:
            problems.append(f"{', '.join(ids)}: '- **{FIXES_LESSON_FIELD}:** {t}' matches no lesson "
                            f"row that is undisposed or disposed as fixed; check the folder and line number")
    # Dated by the FOLDER, as the row is named (lesson_row_ref) and as invalid rows are dated
    # below: a row's swarm field is not bound to its folder (Codex round 2 F1, Fable 1220 F1).
    rows = [r for r in undone
            if lesson_row_ref(r) not in targets
            and (key is None
                 or swarm_key(ll.swarm_date(_folder_id(r), r["at"]), _id_letter(_folder_id(r))) < key)]
    # Fail closed (Codex 2207.F1, org ruling 2026-12-02): a row nobody can read cannot show a
    # disposition, so an earlier swarm's corrupt row refuses the launch like an undisposed one.
    # The swarm is the FOLDER's id, dated against the launch (or today, for an undated brief).
    import datetime as _dt
    ref_day = when or _dt.date.today().isoformat()
    bad = []
    for r in sw.invalid_rows(root):
        d = ll.swarm_date(r["swarm"], ref_day)
        # A folder id nobody can date (lessons-1302) cannot be shown to be exempt, so it
        # refuses too (Fable diff F4): fail closed, as for the row itself.
        if not d or (d >= ll.DISPOSITION_REQUIRED_FROM
                      and (key is None or swarm_key(d, _id_letter(r["swarm"])) < key)):
            bad.append(r)
    if bad:
        where = "; ".join(f"lessons-{r['swarm']}/lessons.jsonl:{r['line']} ({r['reason'][:80]})"
                          for r in bad[:5])
        problems.append(f"{len(bad)} lesson row(s) are unreadable or invalid, so their "
                        f"disposition cannot be read: {where}. The file is append-only: do not "
                        f"edit it (a changed lesson line also detaches its dispose events). "
                        f"Run PYTHONIOENCODING=utf-8 python3 tools/swarm_lessons_write.py "
                        f"check and take each line to the swarm's org or to Nick")
    if not rows:
        return problems
    # Named by the FOLDER, as lesson_row_ref does: a Fixes lesson line and dispose both key on it,
    # and validate() does not bind a row's swarm field to its folder (Fable 1220 F1).
    swarms = sorted({_folder_id(r) for r in rows})
    first = "; ".join(f"{lesson_row_ref(r)} ({r['session']})" for r in rows[:5])
    scope = ("the brief folder has no date (swarm-MMDDYY), so every swarm since "
             f"{ll.DISPOSITION_REQUIRED_FROM} is checked" if when is None
             else f"swarms before {when}{key[1]}")
    return problems + [f"{len(rows)} lesson row(s) of {', '.join(swarms)} have no disposition ({scope}): "
            f"{first}. Dispose each: PYTHONIOENCODING=utf-8 python3 tools/swarm_lessons_write.py "
            f"dispose --swarm <S> --line <N> --session <name-ref> --disposition "
            f"<{'|'.join(ll.DISPOSITION_KINDS)}> --detail \"$(cat -- <file:detail>)\" "
            f"(or tools/learning_ledger.py dispose for a markdown lesson). A row that a section "
            f"of this brief fixes: add '- **{FIXES_LESSON_FIELD}:** lessons-<MMDD[x]>/lessons.jsonl:"
            f"<line>' to that section, and dispose it as fixed when the section lands"]


# ---------------------------------------------------------------- unowned security work
# Swarm 121326 S9 (orchestration.md next item 2026-12-13; memory
# feedback_a_ruling_that_defers_to_the_next_batch_needs_a_named_brief): on 2026-12-12 the owner
# ruled a SECURITY P0 (Q184, Q185) into "the next overnight batch". No brief carried it as a
# section, so it stayed open all night while other swarms ran. A brief that only CITES the
# record (as a rule telling sections to avoid the hazard) does not carry the fix, so matching is
# on an explicit line, one open to-do per line, in exactly this form:
#   - **Carries to-do:** <the to-do's task text, exactly as todo_write.py list prints it>
# An open to-do of either kind below refuses the launch unless this brief, or a launched brief
# whose swarm has no RETRO.md yet, carries it. Fail closed: a Carries line naming no open to-do
# is a problem (a typo must not pass), and so is a to-do list that cannot be read.
CARRIES_TODO_FIELD = "Carries to-do"
_CARRIES_TODO_LINE_RE = re.compile(rf"^- \*\*{CARRIES_TODO_FIELD}:\*\*[ \t]*(.*)$", re.M)
SECURITY_P0_RE = re.compile(r"security\s+p0", re.I)
NEXT_BATCH_RE = re.compile(r"next\s+overnight\s+batch", re.I)


def carried_todos(text: str) -> dict:
    """{task text: [section ids]} from a brief's '- **Carries to-do:**' lines. A line inside a
    code fence is an example, not a carrier (Codex r3 F1): _blank_fenced, the same fence rule
    parse_brief splits sections with, so an unclosed fence runs to the end of the section."""
    out = {}
    for s in parse_brief(text).sections:
        for value in _CARRIES_TODO_LINE_RE.findall(_blank_fenced(s.body)):
            # An empty line is kept as "", which names no open to-do and so refuses (fail closed).
            out.setdefault(value.strip(), []).append(s.id)
    return out


def read_todos(root: Path) -> tuple:
    """(entries, problem or None) from `todo_write.py list` on the main checkout of `root`.
    The list is read through the writer's own reader, never parsed here (one definition)."""
    main_root = Path(main_checkout(Path(root)))
    todos = main_root / "data" / "job-todos.md"
    if not todos.exists() and not todos.is_symlink():
        # data/ is gitignored (public repo), so a fresh clone has no to-do list and so no open
        # to-do. A list that exists but cannot be read refuses below (fail closed); a dangling
        # link is present, not absent, so it reaches the reader and refuses (Codex r1 F1).
        return [], None
    tool = Path(__file__).resolve().parent / "todo_write.py"
    r = subprocess.run([sys.executable, str(tool), "--repo-root", str(main_root), "list"],
                       capture_output=True, text=True, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    try:
        d = json.loads(r.stdout)
    except (json.JSONDecodeError, ValueError):
        d = None
    if r.returncode != 0 or not isinstance(d, dict) or d.get("status") != "ok" \
            or not isinstance(d.get("entries"), list):
        return [], (f"todo_write.py list failed (exit {r.returncode}), so open SECURITY P0 "
                    f"to-dos cannot be checked: {(r.stdout or r.stderr).strip()[:200]}")
    return d["entries"], None


def open_security_todos(entries: list) -> list:
    """Task texts of open to-dos this gate covers: a task naming SECURITY P0, or a task or note
    naming the next overnight batch."""
    out = []
    for e in entries:
        # Closed is stage_vocab's one rule, imported: todo_write.py list stamps Completed rows
        # Done or Withdrawn, and a dated closure left in Active ("Withdrawn 2026-01-02 (...)")
        # is closed too (Grok r1 F1). A malformed entry is skipped.
        if not isinstance(e, dict):
            continue
        if is_closed_todo_status(str(e.get("status", ""))):
            continue
        task, notes = str(e.get("task", "")), str(e.get("notes", ""))
        if SECURITY_P0_RE.search(task) or NEXT_BATCH_RE.search(task) or NEXT_BATCH_RE.search(notes):
            out.append(task.strip())
    return list(dict.fromkeys(out))


def launched_carriers(root: Path) -> dict:
    """{task text: [stem/section]} carried by launched briefs whose swarm has no RETRO.md yet.
    Launches and their brief copies are swarm_events launch rows on the main checkout. "Has a
    RETRO.md" is swarm_retro's one definition: retro_path with the swarm's folders from
    swarm_folders, as swarm_retro.check reads it, so a retro in swarm-<stem>-night/ or
    swarm-<MMDD>/ counts too (Grok r2 F1)."""
    import swarm_retro
    main_root = Path(main_checkout(Path(root)))
    folders = swarm_retro.swarm_folders(main_root)
    out = {}
    for row in swarm_events.read(main_root, "launch"):
        key = swarm_events.parse_stem(row.get("stem"))
        rel = row.get("brief_path")
        if not key or not rel or swarm_retro.retro_path(main_root, key, folders.get(key, [])) is not None:
            continue
        p = Path(rel) if Path(rel).is_absolute() else main_root / rel
        try:
            text = p.read_text()
        except OSError:
            continue
        for task, ids in carried_todos(text).items():
            for sid in ids:
                ref = f"{row.get('stem')}/{sid}"
                if ref not in out.setdefault(task, []):
                    out[task].append(ref)
    return out


def unowned_security_problems(text: str, root: Path) -> list:
    """One problem per open SECURITY P0 / next-overnight-batch to-do that no section carries,
    and one per Carries line that names no open to-do; [] means every such to-do has an owner."""
    entries, problem = read_todos(root)
    if problem:
        return [problem]
    open_tasks = open_security_todos(entries)
    mine = carried_todos(text)
    problems = [f"{', '.join(ids)}: '- **{CARRIES_TODO_FIELD}:** {task}' names no open SECURITY P0 "
                f"or next-overnight-batch to-do; copy the task text exactly as "
                f"PYTHONIOENCODING=utf-8 python3 tools/todo_write.py list prints it"
                for task, ids in mine.items() if task not in open_tasks]
    elsewhere = launched_carriers(root) if any(t not in mine for t in open_tasks) else {}
    for task in open_tasks:
        if task in mine or elsewhere.get(task):
            continue
        problems.append(f"open to-do {task!r} is carried by no section of this brief or of a "
                        f"launched brief whose swarm has no RETRO.md: give the section that fixes "
                        f"it a line '- **{CARRIES_TODO_FIELD}:** {task}' (a rule telling sections "
                        f"to avoid the hazard does not carry the fix), or close the to-do through "
                        f"todo_write.py")
    return problems


def sweep_citation_problems(evidence: str, swarm_date: str, root: Path) -> list:
    """Why a backlog row's Evidence cell cites no row of a recent evidence sweep (RULING Q372); []
    when it does. The row's numbers are not judged: an item with no hits, or one that names no tool,
    passes, so a new request is never refused for want of failures."""
    import learning_ledger
    from datetime import date, timedelta
    how = ("cite evidence-sweep/<file>.json#<row id>; an item with no row first gets a next item "
           "(workstream_write.py add-next), then a new learning_ledger.py sweep")
    refs = learning_ledger.SWEEP_REF_RE.findall(evidence)
    if not refs:
        return [f"its evidence cites no evidence sweep row: {how}"]
    folder = Path(main_checkout(Path(root))) / learning_ledger.SWEEP_DIR_REL
    problems = []
    for name, rid in refs:
        try:
            d = learning_ledger.read_sweep(folder / name)
        except learning_ledger.SweepError as exc:
            problems.append(f"evidence sweep: {exc}")
            continue
        if rid not in {r.get("id") for r in d["rows"] if isinstance(r, dict)}:
            problems.append(f"evidence sweep {name} has no row {rid}: {how}")
        made = datetime.fromisoformat(d["made_at"]).astimezone().date()
        if made < date.fromisoformat(swarm_date) - timedelta(days=learning_ledger.SWEEP_MAX_AGE_DAYS):
            problems.append(f"evidence sweep {name} was made on {made}, more than "
                            f"{learning_ledger.SWEEP_MAX_AGE_DAYS} days before the swarm; run a new one")
    return problems


def brief_check(path: Path, org: str, template: Path = TEMPLATE, ledger_root: Path | None = None) -> list:
    """Every reason this brief may not launch; [] means it may."""
    root = repo_root_of(Path(path), LEDGER_ROOT if ledger_root is None else ledger_root)
    return brief_text_check(path, org, template, ledger_root) + retro_problems(Path(path), root)


def brief_text_check(path: Path, org: str, template: Path = TEMPLATE, ledger_root: Path | None = None) -> list:
    """brief_check without the retros of earlier swarms: what an edit of the brief can fix."""
    import learning_ledger
    path = Path(path)
    raw = path.read_text()
    b = parse_brief(raw)
    problems = []
    root = repo_root_of(path, LEDGER_ROOT if ledger_root is None else ledger_root)

    if b.org is None:
        problems.append("no 'Organizer: **<name>**' line")
    elif b.org != org:
        problems.append(f"Organizer line names {b.org!r} but the launch names --org {org!r}")
    if b.standby is None:
        problems.append("no 'Standby org: **<name>**' line")
    if b.needs_owner is None:
        problems.append(f"no '{NEEDS_FIELD}: `<path>`' line")
    legacy_labels, legacy_files = needs_legacy()
    if not any((path.parent / f).is_file() for f in (NEEDS_FILE,) + legacy_files):
        # Named in the brief's own vocabulary: a legacy-label brief is told its legacy file.
        legacy = b.needs_label in legacy_labels
        want = legacy_files[legacy_labels.index(b.needs_label)] if legacy else NEEDS_FILE
        problems.append(f"{path.parent / want} does not exist; create it before any window opens")
    if b.job_output is None:
        problems.append(f"no '{JOB_OUTPUT_FIELD}: <what this run produces that the search "
                        f"uses>' line above the first heading")
    elif not b.job_output or JOB_OUTPUT_NONE_RE.match(b.job_output) \
            or PLACEHOLDER_RE.search(b.job_output):
        problems.append(f"{JOB_OUTPUT_FIELD} is {b.job_output!r}: name what this run produces "
                        f"that the job search uses (none is refused, owner ruling 2026-11-29)")

    for h in REQUIRED_HEADINGS:
        if h not in b.headings:
            problems.append(f"missing heading '## {h}'")
    if "Ranked backlog" in b.headings and "Sections" in b.headings:
        if b.headings.index("Ranked backlog") > b.headings.index("Sections"):
            problems.append("'## Ranked backlog' must come before '## Sections'")
    backlog = _h2_block(b.text, "Ranked backlog")
    if "Ranked backlog" in b.headings and not BACKLOG_ROW_RE.search(backlog):
        problems.append("'## Ranked backlog' has no ranked row ('| 1 | <item> | ...'); rank the backlog before the sections")
    section_ids = {s.id for s in b.sections}
    sweep_due = (launch_date(path) or "") >= learning_ledger.SWEEP_REQUIRED_FROM
    table = [ln for ln in backlog.splitlines() if ln.strip().startswith("|")]
    # Every table row after the header and separator is an item (Codex r3 F1: a row
    # whose rank is empty or not a number used to skip all row checks).
    for n, line in enumerate(table[2:] if len(table) >= 2 else [], start=1):
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        rank = cells[0] if cells[0].isdigit() else f"#{n}"
        if not cells[0].isdigit():
            problems.append(f"backlog row {rank}: rank {cells[0]!r} is not a number")
        # Rank | Item | Moves | Evidence | Section (Codex r2 F1: each row is checked, not only its presence)
        moves, evidence, section = (cells + ["", "", "", "", ""])[2:5]
        if not _moves_ok(moves):
            problems.append(f"backlog row {rank}: moves {moves!r} is not one or more of conversations, applications, speed")
        if not evidence:
            problems.append(f"backlog row {rank}: no evidence for its rank")
        elif sweep_due:
            problems += [f"backlog row {rank}: {x}"
                         for x in sweep_citation_problems(evidence, launch_date(path), root)]
        named = [x for x in re.split(r"[,/ ]+", section) if x]
        missing = [x for x in named if x not in section_ids]
        if not named or missing:
            problems.append(f"backlog row {rank}: section {section!r} is not a section in this brief"
                            f"{' (' + ', '.join(missing) + ')' if missing else ''}")

    rules = _h2_block(b.text, "Rules for every session")
    numbers = {int(n) for n in re.findall(r"^(\d+)\. ", rules, re.M)}
    want = template_rules(template)
    first_text = launched_text(path, root)
    launched = _rule_lines(first_text)
    have = _rule_lines(b.text)
    for n in range(1, RULE_COUNT + 1):
        if n not in numbers:
            if launched and n not in launched:
                continue   # a rule the template got after this swarm's first launch
            problems.append(f"rule {n} is missing under '## Rules for every session'")
        elif n in launched:
            if have.get(n) != launched[n]:
                problems.append(f"rule {n} differs from the rule this swarm first launched with; restore it")
        elif n in want and not want[n].match(have.get(n, "")):
            problems.append(f"rule {n} does not match the template's rule text ({template.name}); copy it verbatim")

    if not b.sections:
        problems.append("no sections ('### S<n>: <title> | moves: <...>') under '## Sections'")
    owners = {}
    slugs = rules_table_slugs(b.text)
    # A swarm that launched before the outside check existed was never asked for the line.
    ask_outside = not any(needs_outside_check(s) and not has_outside_line(s)
                          for s in parse_brief(first_text).sections)
    for s in b.sections:
        if not s.moves:
            problems.append(f"{s.id}: heading does not name what it moves ('| moves: ...')")
        elif not _moves_ok(s.moves):
            problems.append(f"{s.id}: moves {s.moves!r} is not one or more of conversations, applications, speed")
        if not s.owns:
            problems.append(f"{s.id}: no '- **Owns:**' line")
        if not s.log_file:
            problems.append(f"{s.id}: no '- **Log file:**' line with a backticked path")
        if not s.done_when:
            problems.append(f"{s.id}: no '- **Done when:**' line")
        # A workaround needs a filed source fix in the same report (owner, 2026-11-25: "always
        # fix at the source"). Required here so the line is a gate, not template prose.
        if not s.workarounds:
            problems.append(f"{s.id}: no '- **Workarounds:**' line")
        for p in owned_paths(s.owns):
            owners.setdefault(p, []).append(s.id)
        problems += section_field_problems(s, root, slugs)
        problems += design_checklist.section_problems(s.id, s.body, s.done_when)
        problems += staging_problems(s)
        if ask_outside:
            problems += outside_check_problems(s, root, path.resolve().parent)
    for p, ids in owners.items():
        if len(ids) > 1:
            problems.append(f"{p} is owned by more than one section: {', '.join(ids)}")

    problems += guard_problems(b.sections) + base_problems(b) + tier_problems(b, root)
    if agent_cap(b) is None:
        problems.append(f"no '| {AGENT_CAP_ROW} | <number> |' row under a '## {LIMITS_HEADING}' heading")

    head = b.text.split("\n## ", 1)[0]   # the run-level lines sit above the first heading
    problems += design_checklist.run_problems(head)
    problems += end_problems(raw)

    checked = "\n".join(
        [ln for ln in b.text.splitlines() if re.match(rf"^(# |Organizer:|Standby org:|Handover:|{needs_labels_re()}:|{re.escape(JOB_OUTPUT_FIELD)}:)", ln)]
        + [_h2_block(b.text, h) for h in ("Ranked backlog", "Rules checked against this plan", "Sections")])
    found = sorted(set(PLACEHOLDER_RE.findall(checked)))
    if found:
        problems.append(f"unfilled placeholder(s): {', '.join(found[:8])}")
    problems += review_check(raw, LEDGER_ROOT if ledger_root is None else ledger_root, path.resolve())
    problems += lesson_problems(path, root)
    problems += unowned_security_problems(raw, root)
    return problems


def retro_problems(brief: Path, root: Path) -> list:
    """One problem per earlier swarm (since swarm_retro.RETRO_REQUIRED_FROM) whose RETRO.md is
    missing or fails swarm_retro.check (owner, 2026-12-04: "a codified retro template ... wired
    in correctly"). The check lives in swarm_retro, imported, so the Workflow hook
    (check_swarm_retro.py, via `swarm_retro.py gate`) and this launcher read one definition."""
    import swarm_retro
    # Swarm folders, retros and the launch ledger are gitignored output/ of the MAIN checkout;
    # a brief launched from a linked worktree must still see them (Grok retro-1204 ab8e012e F1).
    return swarm_retro.launch_problems(launch_key(brief), main_checkout(Path(root)))


# A section's check-in cron. An entry one moment younger than the write age at one tick is written at
# the next, so the largest gap is their sum, 25 minutes; the log rule allows 30.
SECTION_TICK_MIN, SECTION_WRITE_AGE_MIN = 10, 15


def section_prompt(section: Section, org: str, brief_rel: str, amended: dict | None = None) -> str:
    """`amended` is swarm_retro.amendments of the brief, so a section that opens after a ruling
    changed its promise gets the text in force."""
    from swarm_retro import amended_text
    x = section.id
    changes = "".join(f"- {field} is now: {amended_text(*v)}\n"
                      for (sid, field), v in (amended or {}).items() if sid == x)
    return (
        swarm_events.LAUNCH_SENTENCE.format(section=x, org=org, brief=brief_rel)
        + f"Check in with {org} now.\n\n"
        f"{LOGGING_BLOCK_MARK}. Keep your log current the whole run:\n"
        f"- Log file: {section.log_file} (other sessions share it). Write to it only through the writer, "
        f"never by hand. Write the entry's lines to a file with your file-writing tool (never type them "
        f"into a command), write the title ('{x}: ' and what happened) to a file the same way, then run "
        f"from the repo root, replacing <file:title> with the path `outside_text.py value-path` prints for "
        f"the title file and ENTRY_FILE with the entry file's path:\n"
        f"PYTHONIOENCODING=utf-8 python3 tools/workstream_write.py add-section {section.log_file} "
        f"--title \"$(cat -- <file:title>)\" --body-file ENTRY_FILE\n"
        f"  It stamps the heading '## YYYY-MM-DD HH:MM by `date` | {x}: <what>' from the clock and "
        f"appends under the file's lock.\n"
        f"- Write a dated section at start, at every commit, "
        f"at every review result, when blocked, when you change plan, and when done. Never longer than 30 minutes "
        f"between entries while you work.\n"
        f"- Time comes from running `date`, never an estimate. Each entry states what changed, the evidence "
        f"(sha, report path, count with its denominator), and what is next.\n"
        f"- Log first, then message {org} with the same facts. {org}'s check-in cron reads your newest "
        f"'| {x}:' heading and chases a gap over 30 minutes.\n"
        f"- At your first check-in register this tick with CronCreate cron '3-59/{SECTION_TICK_MIN} * * * *' "
        f"(every {SECTION_TICK_MIN} minutes; it holds over the interval in rule 12): run `date`; when the newest "
        f"'| {x}:' heading in {section.log_file} is {SECTION_WRITE_AGE_MIN} minutes old or older, write an entry, "
        f"then message the organizer, whose name you read from the 'Organizer:' line of {brief_rel} at each tick. "
        f"A cron fires only while you are idle, so in a long turn write the entry yourself.\n\n"
        + (f"Rulings changed this section after the brief was written; these hold over its text:\n{changes}\n"
           if changes else "") +
        f"Workarounds: {section.workarounds}\n"
    )


# The org's tick (swarm-120126 L7c). Usage budget (Nick, 2026-12-01): the coordination cron runs
# every 30 minutes and logs only on change. Minutes avoid :00/:30 and the standby's :12/:42.
ORG_CRON_MINUTES = (7, 37)
ORG_CRON_FILE = "ORG-cron-current.txt"


def org_cron_prompt(org: str, run: str, run_rel: str, brief_rel: str, since: str,
                    cap: int | None = None) -> str:
    """The org's cron prompt: step 1 is one swarm_watch call that writes the heartbeat the standby
    reads, the generated org-watch.md, and the per-section log ages; the rest is judgment."""
    a, b = ORG_CRON_MINUTES
    from outside_text import Raw, render_command
    call = render_command(["PYTHONIOENCODING=utf-8", "python3", "tools/swarm_watch.py",
                           Raw("--brief"), brief_rel, Raw("--since"), since,
                           Raw("--org-id"), f"{org} {run}",
                           Raw("--heartbeat"), f"{run_rel}/org-heartbeat.txt",
                           Raw("--write-state"), f"{run_rel}/org-watch.md", Raw("--processes")])
    return (
        f"ORG {run} tick ({org}), every 30 minutes, log only on change. Register with CronCreate cron "
        f"'{a},{b} * * * *'. Generated by tools/launch_swarm.py; regenerate, do not hand-edit.\n"
        f"(1) From the repo root, run this one call (it writes the heartbeat first, then the watch):\n"
        f"{call}\n"
        f"    Exit 0: nothing live is stale. Exit 1: a live section is STALE; chase it (over 30 minutes), "
        f"flag it (over 60). Exit 2: usage error or the heartbeat or state file was not written; fix "
        f"that first, since the standby takes over on a stale heartbeat.\n"
        f"(2) Suite slot: `PYTHONIOENCODING=utf-8 python3 tools/suite_record.py status` is the authority "
        f"(the proc lines are display only); memory gate: 3 memory_pressure readings, use the minimum.\n"
        f"(3) Read queued peer messages and answer them.\n"
        f"(4) On any usage or limit error: log it with `date`, put it at the top of {run_rel}/MORNING.md, "
        f"PushNotification Nick, stop heavy jobs, open no new windows.\n"
        f"(5) Update {run_rel}/org-state.md only when something changed (org-watch.md is regenerated "
        f"by step 1; never edit it).\n"
        + ("" if cap is None else f"(6) Limit: at most {cap} child agents per section at once.\n")
    )


def write_org_cron(prompts: Path, org: str, repo: Path, brief_abs: Path, brief_rel: str,
                   cap: int | None = None) -> str:
    """Write prompts/ORG-cron-current.txt unless it exists: a later launch of one window must not
    reset the org's tick (its --since would move past the run's earlier headings)."""
    path = prompts / ORG_CRON_FILE
    if path.exists():
        return f"kept existing {path}"
    run_dir = brief_abs.parent
    try:
        run_rel = str(run_dir.relative_to(repo))
    except ValueError:
        run_rel = str(run_dir)
    since = datetime.now().strftime("%Y-%m-%d %H:%M")
    path.write_text(org_cron_prompt(org, run_dir.name, run_rel, brief_rel, since, cap), encoding="utf-8")
    return f"wrote {path}"


LOG_KEEP_DAYS = 3


def archive_log(main_root: Path) -> None:
    """Move the orchestration log's entries older than LOG_KEEP_DAYS to the archive folder. Called
    once per real launch, before any window opens. A failure is printed and the launch goes on."""
    log = main_root / "data" / "workstreams" / "orchestration.md"
    try:
        import workstream_archive as wa
        before = (wa.ww._now().date() - timedelta(days=LOG_KEEP_DAYS)).isoformat()
        out = wa.archive_before(log, before)
    except Exception as exc:   # housekeeping: whatever fails here, the launch goes on
        print(f"launch_swarm: old entries of {log} were not archived: {exc}. The launch goes on.",
              file=sys.stderr)
        return
    print(out.get("message") or f"archived {out['moved']} log entries dated before {before} to "
                                f"{out['archive']}")


# A Terminal window opened from inside a Claude session inherits that session's env
# (CLAUDECODE, CLAUDE_CODE_CHILD_SESSION, CLAUDE_CODE_SESSION_ID, CLAUDE_PID, AI_AGENT).
# A claude started with them runs as a child session and writes no transcript, so
# run_metrics.py cannot see it (cause measured 2026-11-24, orchestration.md 17:38 S1).
# The names are read at run time, so a CLAUDE* var added later is dropped too.
CLEAN_ENV = "unset $(env | sed -n 's/^\\(CLAUDE[A-Za-z0-9_]*\\)=.*/\\1/p') AI_AGENT;"


def window_command(repo: Path, prompt_path: Path, program: str = "claude", session: str | None = None,
                   name: str | None = None) -> str:
    """The shell line one section window runs: clean env, then claude with the prompt. `session`
    fixes the session id (--session-id), so the launch event names the transcript the window
    will write; `name` is its display name (-n)."""
    from outside_text import Raw, render_command
    flags = (f" {render_command([Raw('--session-id'), session])}" if session else "") + (
        f" {render_command([Raw('-n'), name])}" if name else "")
    # $( ) starts its own quoting, so the prompt path is quoted as in any other command.
    return (f"{CLEAN_ENV} {render_command([Raw('cd'), repo, Raw('&&')])} {program}{flags} "
            f"\"$({render_command(['cat', prompt_path])})\"")


def pause(seconds: float) -> None:
    """The wait between two windows, a function of its own so a test never patches time.sleep for
    the whole process."""
    time.sleep(seconds)


def open_window(cmd: str) -> None:
    subprocess.run(["osascript", "-e", "on run argv", "-e",
                    'tell application "Terminal" to do script (item 1 of argv)', "-e", "end run", cmd],
                   check=True, capture_output=True)


def windows_not_running(repo: Path, windows: dict) -> dict:
    """Section -> why its session does not run, for `windows` (section -> (session, prompt)), after one
    wait for all of them of at most open_successor.WAIT_S (next item 416bbb7a3c29: Terminal reports a
    window as opened even when no session starts in it)."""
    import open_successor   # it imports this module
    began, left, why = time.monotonic(), dict(windows), {}
    for _ in range(open_successor.WAIT_S // open_successor.POLL_S + 1):   # ends even if the clock stands
        why = {x: w for x, (session, text) in left.items()
               if (w := open_successor.running(repo, session, text))}
        left = {x: left[x] for x in why}
        if not left or time.monotonic() - began >= open_successor.WAIT_S:
            break
        pause(open_successor.POLL_S)
    return why


# ================================================================ FRAME MODE (swarm-121426 S5)
# `--frame <frame.yaml> --run output/swarm-MMDDYY[x]/ --log-file <path>` opens sections derived
# from the frame (tools/frame_sections.py) instead of from a brief. Owner rulings,
# data/workstreams/analysis-method.md 2026-12-14 14:46 and 14:59: sections from FAILs, closable
# CANNOT_RUNs and claude-owned data_requests; questions to the decision queue; assumptions open
# nothing; a frame subset of the template rules; the gate is a Codex + Grok review of the frame's
# CONTENT. Outside --dry-run the owner's yes is `--owner-yes Q<n>`, which must resolve to a
# `RULING Q<n> |` line in data/workstreams/*.md (org ruling 2026-12-14: an id's format alone is a
# presence check). The retro, lesson and unowned-security gates are the brief mode's, called on
# the generated plan. Sections write the frame only through frame_write.py --json and own only
# their scratch folder, so no two sections own one file and no section owns the deck.
FRAME_REVIEW_RE = re.compile(r"===FRAME START===(.*)===FRAME END===", re.S)
FRAME_REVIEW_ASK = ("Content review of this analysis frame (shape: framework/frame-schema.yaml) before a "
                    "swarm opens sections from it. A finding must show a fact the frame states that its "
                    "source does not support, an unknown with the wrong disposition or owner, a "
                    "recommendation its facts do not carry, or a number that is not like for like. "
                    "Severity P0/P1/P2.")
# Template rules a frame section keeps, by number. Left out: 4 (code in a worktree), 5 (guard
# files), 10 (READY and landing), 14 (plan before building), 16 (suite slot), 17 (code review
# rounds): a frame section writes no code, only the frame through frame_write.py --json.
FRAME_RULES = (1, 2, 3, 6, 7, 8, 9, 11, 12, 13, 15, 18, 19)
TOUCHES_DECK_FIELD = "Touches deck"
FRAME_PLAN_GLOB = "frame-plan-*.md"


def frame_review_command(frame: str | Path, model: str, repo: Path | None = None) -> str:
    """The review command whose ledger row covers this frame: its text inlined between the
    FRAME markers by $(cat), as review_command does for a brief."""
    cd = f"cd {shlex.quote(str(repo))} && " if repo else ""
    return (f"{cd}PYTHONIOENCODING=utf-8 python3 tools/codex_verify.py --model {model} "
            f"--target \"{FRAME_REVIEW_ASK} ===FRAME START===$(cat {shlex.quote(str(frame))})===FRAME END===\"")


def owner_yes_problems(qid: str | None, root: Path, dry_run: bool) -> list:
    """[] when the owner's yes is a RULING id that resolves to a `RULING Q<n> |` line in the main
    checkout's data/workstreams/*.md (ruling_action_probe.workstream_rulings, the existing
    parser, which skips fenced code); a dry run needs none, but a given id is still checked."""
    if not qid:
        return [] if dry_run else ["a frame launch needs --owner-yes Q<n>, the owner's RULING to launch it"]
    if not RULING_ID_RE.fullmatch(qid):
        return [f"--owner-yes {qid!r} is not a RULING id (Q<number>)"]
    import ruling_action_probe
    found = [r for r in ruling_action_probe.workstream_rulings(Path(main_checkout(Path(root))))
             if r["key"] == qid]
    return [] if found else [f"--owner-yes {qid}: no 'RULING {qid} |' line in data/workstreams/*.md"]


def run_folder_problems(run: Path | None) -> list:
    if run is None:
        return ["frame mode needs --run output/swarm-MMDDYY[x]/ (the run's folder)"]
    if not run.is_dir():
        return [f"--run {run} is not an existing folder"]
    if swarm_events.stem_of_brief(str(run / "x")) is None or launch_key(run / "x") is None:
        return [f"--run {run} is not a swarm folder (swarm-MMDDYY[x])"]
    return []


def deck_sections_launched(run: Path, repo: Path) -> int:
    """Deck-touching sections already LAUNCHED from this run's folder: swarm_events launch rows
    whose plan is a frame plan in `run` and whose section is marked touching the deck there. A dry
    run writes a plan and no launch row, so it uses no slot (Grok S5 r1 F2)."""
    main_root = Path(main_checkout(Path(repo))).resolve()
    n = 0
    for row in swarm_events.read(main_root, "launch"):
        rel = row.get("brief_path")
        if not rel:
            continue
        p = (Path(rel) if Path(rel).is_absolute() else main_root / rel).resolve()
        if p.parent != run.resolve() or not p.match(FRAME_PLAN_GLOB):
            continue
        try:
            sections = {s.id: s for s in parse_brief(p.read_text(encoding="utf-8")).sections}
        except OSError:
            continue
        s = sections.get(row.get("section"))
        if s is not None and _field(s.body, TOUCHES_DECK_FIELD) == "yes":
            n += 1
    return n


def _workarounds() -> str:
    return _field(TEMPLATE.read_text(), "Workarounds") or ""


def frame_plan_text(d, org: str, frame_rel: str, run_rel: str, log_file: str, owner_yes: str | None) -> str:
    """The generated plan each section reads: the frame rule subset (verbatim from the template)
    and one brief-shaped section per derived section."""
    rules = _rule_lines(TEMPLATE.read_text())
    lines = [f"# Frame launch: {frame_rel}", "",
             f"Organizer: **{org}**",
             f"Frame: `{frame_rel}` (sections derived by tools/frame_sections.py; generated, do not edit)",
             f"Owner yes: {('RULING ' + owner_yes) if owner_yes else 'none (dry run)'}", "",
             "## Rules for every session", "",
             f"The frame subset of framework/templates/overnight-brief.md, by number: "
             f"{', '.join(str(n) for n in FRAME_RULES)}.", ""]
    lines += [rules[n] for n in FRAME_RULES]
    lines += ["", "## Sections", ""]
    for s in d.sections:
        lines += [f"### {s.id}: {s.title} | moves: speed", "",
                  f"- **Source:** {s.source} ({s.kind})",
                  f"- **Task:** {s.task}",
                  f"- **Surfaces:** {', '.join(s.surfaces) or 'none'}",
                  f"- **{TOUCHES_DECK_FIELD}:** {'yes' if s.touches_deck else 'no'}",
                  f"- **Owns:** `{run_rel}/{s.id.lower()}-scratch/` (the frame only through frame_write.py --json)",
                  f"- **Log file:** `{log_file}`",
                  (f"- **Done when:** check_frame_integrity.py on `{frame_rel}` reports {s.source} PASS"
                   if s.kind != "data_request" else
                   f"- **Done when:** the frame records what data request {s.source} found"),
                  f"- **Workarounds:** {_workarounds()}", ""]
    lines += ["## Waiting", ""] + [f"- {w.rule}: {w.reason}" for w in d.waiting] + [""]
    lines += ["## Decision queue (register with tools/decision_write.py add)", ""]
    lines += [f"- {q.id} ({q.owner}): {q.text}" for q in d.questions] + [""]
    lines += ["## Data requests waiting on their owner", ""]
    lines += [f"- {u.id} ({u.owner}): {u.text}" for u in d.owner_requests] + [""]
    lines += ["## Assumptions (open nothing)", ""] + [f"- {u.id}: {u.text}" for u in d.assumptions]
    return "\n".join(lines) + "\n"


def _refuse(problems: list) -> int:
    print("launch_swarm: refusing to launch from the frame:", file=sys.stderr)
    for p in problems:
        print(f"  - {p}", file=sys.stderr)
    return 2


def frame_main(a) -> int:
    repo = a.repo.resolve()
    frame = a.frame.resolve()
    if a.brief is not None:
        print("launch_swarm: give a brief or --frame, not both", file=sys.stderr)
        raise SystemExit(2)
    problems = run_folder_problems(a.run.resolve() if a.run else None)
    if not a.log_file:
        problems.append("frame mode needs --log-file <data/workstreams/<file>.md>, the sections' log")
    if not frame.is_file():
        return _refuse(problems + [f"--frame {a.frame} is not a file"])
    if problems:
        return _refuse(problems)
    run = a.run.resolve()
    # Derive and print first, so the org sees what the frame would open even while the gate
    # below refuses; nothing is written and no window opens until every check passes.
    d = frame_sections.derive_file(frame, deck_sections_launched(run, repo))
    frame_rel, run_rel = _rel(frame, repo), _rel(run, repo)

    for s in d.sections:
        where = f" surfaces {', '.join(s.surfaces)}" if s.surfaces else ""
        print(f"section {s.id}: {s.title}{where}{' (touches the deck)' if s.touches_deck else ''}")
    for w in d.waiting:
        print(f"waiting: {w.rule}: {w.reason}")
    for q in d.questions:
        print(f"decision queue: {q.id} ({q.owner}): {q.text}  [register with tools/decision_write.py add]")
    for u in d.owner_requests:
        print(f"waiting on {u.owner}: {u.id}: {u.text}")
    if d.assumptions:
        print(f"assumptions (open nothing): {', '.join(u.id for u in d.assumptions)}")
    text = frame.read_text(encoding="utf-8")
    problems = (d.problems + review_check(text, repo, a.frame, FRAME_REVIEW_RE, "frame", frame_review_command,
                                          normalize=str.strip, row_text=frame_reviews)
                + owner_yes_problems(a.owner_yes, repo, a.dry_run))
    if problems:
        return _refuse(problems)
    if not d.sections:
        print("no section to open")
        return 0

    stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
    sessions = {s.id: str(uuid.uuid4()) for s in d.sections}
    plan_text = frame_plan_text(d, a.org, frame_rel, run_rel, a.log_file, a.owner_yes)
    plan = run / f"frame-plan-{stamp}-{sessions[d.sections[0].id][:8]}.md"
    with open(plan, "x", encoding="utf-8") as fh:
        fh.write(plan_text)
    gates = retro_problems(plan, repo) + lesson_problems(plan, repo) + unowned_security_problems(plan_text, repo)
    if gates:
        plan.unlink()
        return _refuse(gates)

    prompts = run / "prompts"
    prompts.mkdir(exist_ok=True)
    main_root = Path(main_checkout(repo)).resolve()
    plan_rel = _rel(plan, repo)
    print(write_org_cron(prompts, a.org, repo, plan, plan_rel))
    stem = swarm_events.stem_of_brief(plan) or run.name
    parsed = {s.id: s for s in parse_brief(plan_text).sections}
    if not a.dry_run:
        archive_log(main_root)
    for s in d.sections:
        session = sessions[s.id]
        text_p = section_prompt(parsed[s.id], a.org, plan_rel)
        p = prompts / f"{s.id}-{stamp}-{session[:8]}.txt"
        p.write_text(text_p)
        cmd = window_command(repo, p, session=session, name=f"{stem}-{s.id}")
        if a.dry_run:
            print(f"[dry-run] {s.id}: {cmd}")
            continue
        try:
            open_window(cmd)
            opened = True
            print(f"opened {s.id}")
        except Exception as exc:   # one window failing to open must not stop the others
            opened = False
            print(f"launch_swarm: {s.id} did not open: {exc}", file=sys.stderr)
        swarm_events.append(repo, "launch", stem=stem, section=s.id, session=session,
                            prompt_sha=swarm_events.prompt_sha(text_p), source="launch", branch="none",
                            prompt_path=_rel(p, main_root), brief_path=_rel(plan, main_root),
                            rulings=[a.owner_yes], opened=opened)
        pause(2)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("brief", type=Path, nargs="?")
    ap.add_argument("--org", required=True)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    ap.add_argument("--frame", type=Path)
    ap.add_argument("--run", type=Path)
    ap.add_argument("--log-file")
    ap.add_argument("--owner-yes")
    ap.add_argument("sections", nargs="*")
    a = ap.parse_args(argv)
    if a.frame:
        return frame_main(a)
    if a.brief is None:
        ap.error("give a brief, or --frame <frame.yaml>")

    ledger_root = a.repo.resolve()
    for w in review_warnings(a.brief.read_text(), ledger_root):
        print(f"WARNING: {w}", file=sys.stderr)
    ends_at, _ = brief_end(a.brief.read_text())
    problems = (brief_check(a.brief, a.org, ledger_root=ledger_root) or launch_end_problems(ends_at)
                or brief_record_problems(a.brief, ledger_root))
    if problems:
        print("launch_swarm: refusing to launch; fix the brief first:", file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        return 2
    import swarm_retro
    for note in swarm_retro.outside_exempt(main_checkout(ledger_root)):
        print(f"NOTE: {note}", file=sys.stderr)
    b = parse_brief(a.brief.read_text())
    by_id = {s.id: s for s in b.sections}
    wanted = a.sections or list(by_id)
    unknown = [x for x in wanted if x not in by_id]
    if unknown:
        print(f"launch_swarm: no such section(s) in the brief: {', '.join(unknown)}", file=sys.stderr)
        return 2

    for ref, ids in exempt_lessons(a.brief, repo_root_of(a.brief, ledger_root)):
        folder, _, line = ref.partition("/lessons.jsonl:")
        print(f"lesson row {ref} is exempt for this brief only ({', '.join(ids)} names it on a "
              f"'{FIXES_LESSON_FIELD}' line); it is still undisposed. When {', '.join(ids)} lands: "
              f"PYTHONIOENCODING=utf-8 python3 tools/swarm_lessons_write.py dispose "
              f"--swarm {folder[len('lessons-'):]} --line {line} --session <name-ref> "
              f"--disposition fixed --detail \"$(cat -- <file:detail>)\"")

    repo = a.repo.resolve()
    main_root = Path(main_checkout(repo)).resolve()   # where swarm_events writes the rows
    brief_abs = a.brief.resolve()
    try:
        brief_rel = str(brief_abs.relative_to(repo))
    except ValueError:
        brief_rel = str(brief_abs)
    fields, bad = {}, []
    for x in wanted:
        branch, rulings, probs = launch_fields(by_id[x])
        fields[x] = (branch, rulings)
        bad += probs
    try:
        amended = swarm_retro.amendments(brief_abs)
    except ValueError as exc:
        bad.append(str(exc))
    if bad:
        print("launch_swarm: refusing to launch:", file=sys.stderr)
        for p in bad:
            print(f"  - {p}", file=sys.stderr)
        return 2
    stem = swarm_events.stem_of_brief(brief_abs) or brief_abs.parent.name
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
    sessions = {x: str(uuid.uuid4()) for x in wanted}
    prompts = brief_abs.parent / "prompts"
    prompts.mkdir(exist_ok=True)
    print(write_org_cron(prompts, a.org, repo, brief_abs, brief_rel, agent_cap(b)))
    # The brief as launched, once per call, named by the second AND the first section's session,
    # and created exclusively ('x'): a later launch, even in the same second, never overwrites
    # it (Codex 2585.F2, Grok 2586.F2).
    brief_copy = prompts / f"brief-{stamp}-{sessions[wanted[0]][:8]}.md"
    with open(brief_copy, "x", encoding="utf-8") as fh:
        fh.write(a.brief.read_text())
    if not a.dry_run:
        archive_log(main_root)
    asked, dead = {}, {}
    for x in wanted:
        session = sessions[x]
        p = prompts / f"{x}-{stamp}-{session[:8]}.txt"
        text = section_prompt(by_id[x], a.org, brief_rel, amended)
        p.write_text(text)
        cmd = window_command(repo, p, session=session, name=f"{stem}-{x}")
        if a.dry_run:
            print(f"[dry-run] {x}: {cmd}")
            continue
        try:
            open_window(cmd)
            opened = True
            asked[x] = (session, text)
        except Exception as exc:   # one window failing to open must not stop the others
            opened = False
            dead[x] = "its window did not open"
            print(f"launch_swarm: {x} did not open: {exc}", file=sys.stderr)
        branch, rulings = fields[x]
        # The launch event swarm_retro.due reads, so a renamed or removed folder still owes a
        # retro (Grok fix-round F2); written to the main checkout by swarm_events, so its paths
        # are relative to the main checkout, or absolute for a file outside it, such as one in a
        # linked worktree (Codex 2597.F1).
        swarm_events.append(repo, "launch", stem=stem, section=x, session=session,
                            prompt_sha=swarm_events.prompt_sha(text), source="launch", branch=branch,
                            prompt_path=_rel(p, main_root), brief_path=_rel(brief_copy, main_root),
                            rulings=rulings, opened=opened,
                            **({"ends_at": ends_at} if ends_at else {}))
        pause(2)
    # Every launch row is written by now, so a launcher killed in this wait loses none.
    dead.update(windows_not_running(repo, asked) if asked else {})
    if not a.dry_run:
        for x in wanted:
            print(f"{x}: NOT running: {dead[x]}" if x in dead else f"{x}: running")
    return 1 if dead else 0


def _rel(p: Path, repo: Path) -> str:
    try:
        return str(p.relative_to(repo))
    except ValueError:
        return str(p)


def launch_fields(s: Section) -> tuple:
    """(branch, rulings, problems) of a section: the branch from its `- **Branch:**` line, the
    RULING ids from its `- **Rulings:**` line only (a comma list; empty when absent), never from
    prose, so an id cited as a reason is not stamped."""
    probs = []
    branch = _field(s.body, "Branch")
    branch = branch.strip("` ") if branch else None
    if not branch:
        probs.append(f"{s.id}: no '- **Branch:**' line")
    line = _field(s.body, "Rulings") or ""
    rulings = [x.strip() for x in line.split(",") if x.strip()]
    for x in rulings:
        if not RULING_ID_RE.fullmatch(x):
            probs.append(f"{s.id}: Rulings item {x!r} is not a RULING id (Q<number>)")
    return branch, rulings, probs


if __name__ == "__main__":
    sys.exit(main())
