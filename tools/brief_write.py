#!/usr/bin/env python3
"""brief_write.py - the writer for overnight-swarm briefs (output/overnight-<MMDDYY>/brief.md).

WHY. On 2026-11-28 org 9f edited a backlog row by hand with escaped pipes ('\\|'), and
brief_check refused the brief: its row parser splits on every '|' and does not honor the
escape (output/lessons-1128/ORG-9f-89de00.md item 3). No writer existed for briefs; the owner's
standing rule of 2026-11-28 is that every governed state gets a codified writer.

WHAT IT DOES. Each subcommand builds a candidate brief from fields, runs brief_check on it,
and writes it only when the check passes:
  new FILE --input FILE          make a brief that does not exist yet (next item c2f49db09d4d,
                                 2026-12-27: each planning session wrote its own script). The
                                 input is markdown: the brief without the parts the template
                                 owns. The command adds those from the template: the paragraph on
                                 values by file under the title, 'Rules for every session' before
                                 '## Sections', the Workarounds line of a section that has none,
                                 and Org work and Close-out at the end. An input that brings its
                                 own copy of one of them is refused. brief_check problems of the
                                 text refuse the write; the review, lesson and retro gates belong
                                 to the launch and are printed as launch_gates.
  set-field FILE FIELD VALUE     Organizer, Standby org, Needs Nick or Org address; the line
                                 must exist exactly once. Text after the value is kept.
                                 A new Organizer is a handover: refused while the outgoing
                                 org wrote no lesson or none row since its takeover
                                 (open_successor.handover_problems, swarm 122026 S4).
  add-row / replace-row FILE     a Ranked backlog row from --rank --item --moves --evidence
                                 --section. add refuses a rank already in the table; replace
                                 needs exactly one row with that rank.
  add-section / replace-section  a '### <ID>: <title> | moves: <...>' section from --id
                                 --title --moves and repeatable --field NAME VALUE, rendered
                                 '- **NAME:** VALUE' in the order given. add appends at the
                                 end of '## Sections'; replace swaps that section only.
  amend FILE                     a ruling changed a section's Outcome, Target or Done when:
                                 --section --field --new --ref add one row (old text, new text,
                                 reference) to amendments.jsonl beside the brief. The brief itself
                                 is not changed, so its reviews hold. --ref is 'RULING Q<n>' or
                                 'data/workstreams/<file>.md YYYY-MM-DD HH:MM' (a dated entry), and
                                 must exist. Readers: swarm_retro.amendments, for plan-claims and
                                 for the prompt of a section that opens later.

THE CHECKS, in order, each a refusal that leaves the file byte-identical:
  * a pipe in any row cell, a section title or its moves, escaped or not: brief_check splits
    on every '|';
  * NEW problems: brief_check (imported from launch_swarm, never copied) runs on the current
    file and on the candidate, both with the same empty ledger root, so the review lines are
    identical on both sides and never count. A problem the file already had does not block,
    so an old brief stays editable;
  * voided reviews: when the current text is covered by review rows in the real ledger and
    the candidate is not, the edit is refused unless --void-reviews is passed (org 67 ruling,
    2026-11-28: voiding a reviewed brief is a deliberate act). The JSON names the voided
    families either way. The families are read from launch_swarm.review_check's lines; any
    line this reader cannot place (a corrupt ledger, a reworded message) means coverage is
    unknown, and the write is refused without --void-reviews (fails closed). launch_swarm has
    no function returning the covering families; that refactor is filed for its owner.
  * any unfilled '<...>' placeholder in a value.

THE RECORD. Each write adds {at, command, sha256} of the whole text to brief-writes.jsonl beside
the brief, before the text is written, so a crash can leave a row without a text and never a text
without its row. recorded(brief) is the one reader. An edit of a text that is not recorded (made
by hand, or older than this record) is written and not recorded: otherwise one small edit would
turn a hand-made brief into a recorded one.

WHICH LEDGER. Review coverage is read from the MAIN checkout's ledger
(vault_paths.main_checkout of launch_swarm.LEDGER_ROOT), so a run from a linked worktree
sees the same review rows as a run from main.

The read-modify-write runs under inbox_lock.atomic_update (lock plus temp file and rename).
The candidate is checked as a temp file beside the brief, so brief_check's NEEDS-NICK.md
check sees the real directory; the temp file is removed and its path never appears in output.

Output: one JSON line, {"status": "ok", ...} with rc 0, or {"status": "error", "code", ...}
with rc 1, like workstream_write.py.

Usage:
  PYTHONIOENCODING=utf-8 python3 tools/brief_write.py add-row <brief> --rank 2 --item '...' \\
      --moves speed --evidence '...' --section S2 [--void-reviews]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from inbox_lock import ConcurrentModification, LockTimeout, atomic_update, file_lock  # noqa: E402
import launch_swarm as _ls  # noqa: E402
from workstream_archive import live_and_archived  # noqa: E402
import open_successor  # noqa: E402  (handover_problems: the one handover check, swarm 122026 S4)
import swarm_events  # noqa: E402
import swarm_retro  # noqa: E402  (amendments: the one reader of the rows amend writes)
import vault_paths  # noqa: E402
from launch_swarm import brief_check, review_check  # noqa: E402

LOCK_TIMEOUT_S = 10.0
FIELDS = {  # name -> regex whose group 1 is the value span replaced
    "Organizer": r"^Organizer: \*\*([^*\n]+)\*\*",
    "Standby org": r"^Standby org: \*\*([^*\n]+)\*\*",
    # The decision-list path line, under either label: the legacy one or S11's renamed
    # template field "Needs owner". Either field name sets either line (ORG 11, 2026-11-29).
    "Needs Nick": r"^Needs (?:Nick|owner): `([^`\n]+)`",
    "Needs owner": r"^Needs (?:Nick|owner): `([^`\n]+)`",
    "Org address": r"^Org address: ?(.*)$",
}
FORBIDDEN = {"Organizer": "*", "Standby org": "*", "Needs Nick": "`", "Needs owner": "`"}
SECTION_ID_RE = re.compile(r"[SL]\d+")
PIPE_REASON = ("brief_check splits a backlog row on every '|', escaped ('\\|') or not, so a pipe "
               "breaks the row (the org 9f break); a section heading is split at '| moves:', so a pipe "
               "in a title or moves is refused too; write 'or' or '/' instead")
RECORD = "brief-writes.jsonl"
# The template's paragraph on values by file, or its pointer to the rule that holds that text.
VALUES_LINE_START = ("Values reach commands only by file:", "The rules below reach commands by file:")
TEMPLATE_BLOCKS = ("Rules for every session", "Org work", "Close-out: run metrics")
MISSING_REVIEW_RE = re.compile(r"^no \w+ review \(family (\w+)\)")


class WriteError(Exception):
    def __init__(self, code: str, message: str, **extra):
        super().__init__(message)
        self.code, self.extra = code, extra


# ---- text helpers (pure) -----------------------------------------------------------------

def _masked_lines(text: str) -> list[str]:
    """The text's lines with HTML comments blanked (newlines kept), so line indices match
    the raw text and nothing inside a comment is found. parse_brief strips comments too."""
    masked = re.sub(r"<!--.*?-->", lambda m: re.sub(r"[^\n]", " ", m.group(0)), text, flags=re.S)
    return masked.split("\n")


def _h2_span(masked: list[str], heading: str) -> tuple[int, int]:
    """(index of the '## heading' line, index of the next '## ' line or len)."""
    want = f"## {heading}"
    starts = [i for i, ln in enumerate(masked) if ln.rstrip() == want]
    if not starts:
        raise WriteError("no_match", f"the brief has no '{want}' heading")
    if len(starts) > 1:
        raise WriteError("duplicate", f"the brief has more than one '{want}' heading")
    s = starts[0]
    end = next((i for i in range(s + 1, len(masked)) if masked[i].startswith("## ")), len(masked))
    return s, end


def _line_value(value: str, what: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise WriteError("bad_value", f"{what} is empty")
    if "\n" in value or "\r" in value:
        raise WriteError("bad_value", f"{what} holds a newline; a brief line is one line")
    if _ls.PLACEHOLDER_RE.search(value):
        # Checked per value: brief_check reports placeholders as one string truncated to 8
        # tokens, so a string diff cannot see a 9th (Fable r1 F3).
        raise WriteError("bad_value", f"{what} holds an unfilled placeholder "
                         f"{_ls.PLACEHOLDER_RE.search(value).group(0)!r}")
    return value.strip()


def _cell(value: str, what: str) -> str:
    value = _line_value(value, what)
    if "|" in value:
        raise WriteError("pipe_in_cell", f"{what} {value!r} holds a pipe: {PIPE_REASON}")
    return value


def set_field(text: str, name: str, value: str) -> str:
    if name not in FIELDS:
        raise WriteError("bad_field", f"field {name!r} must be {' or '.join(repr(f) for f in FIELDS)}")
    value = _line_value(value, f"the {name} value")
    bad = FORBIDDEN.get(name)
    if bad and bad in value:
        raise WriteError("bad_value", f"the {name} value may not hold {bad!r} (its delimiter)")
    pat = re.compile(FIELDS[name])
    lines, masked = text.split("\n"), _masked_lines(text)
    hits = [i for i, ln in enumerate(masked) if pat.match(ln)]
    if not hits:
        raise WriteError("no_match", f"the brief has no {name!r} line to set")
    if len(hits) > 1:
        raise WriteError("duplicate", f"the brief has more than one {name!r} line; fix them by hand first")
    i = hits[0]
    m = pat.match(lines[i])
    lines[i] = lines[i][: m.start(1)] + value + lines[i][m.end(1):]
    return "\n".join(lines)


def set_organizer(text: str, value: str, brief: Path) -> str:
    """set_field for the Organizer line, refused while the outgoing org (the line's current
    value) may not hand over: open_successor.handover_problems, imported, never copied. It
    reads the lessons and event files in the main checkout of the checkout holding the brief.
    Setting the same name again is no handover and is not checked."""
    new = set_field(text, "Organizer", value)
    old_org = _ls.parse_brief(text).org
    new_org = _ls.parse_brief(new).org
    if old_org is None or old_org.strip() == (new_org or "").strip():
        return new
    # A brief outside a swarm folder has no stem; handover_problems refuses "" as no swarm stem.
    stem = swarm_events.stem_of_brief(str(brief)) or ""
    root = _ls.repo_root_of(brief, vault_paths.main_checkout(_ls.LEDGER_ROOT))
    problems = open_successor.handover_problems(root, stem, old_org.strip())
    if problems:
        raise WriteError("handover_refused", problems[0], reasons=problems)
    return new


def _render_row(a) -> str:
    rank = _line_value(a.rank, "--rank")
    if not (rank.isascii() and rank.isdigit()):
        raise WriteError("bad_value", f"--rank {rank!r} is not a number")
    cells = [rank] + [_cell(v, f"--{n}") for n, v in
                      (("item", a.item), ("moves", a.moves), ("evidence", a.evidence), ("section", a.section))]
    return "| " + " | ".join(cells) + " |", rank


def edit_row(text: str, a, replace: bool) -> str:
    row, rank = _render_row(a)
    lines, masked = text.split("\n"), _masked_lines(text)
    s, end = _h2_span(masked, "Ranked backlog")
    table = [i for i in range(s + 1, end) if masked[i].lstrip().startswith("|")]
    if len(table) < 2:
        raise WriteError("no_match", "'## Ranked backlog' has no table (header and separator rows)")
    rows = table[2:]
    def rank_of(i: int):
        cell = lines[i].strip().strip("|").split("|")[0].strip()
        return int(cell) if cell.isascii() and cell.isdigit() else cell
    same = [i for i in rows if rank_of(i) == int(rank)]  # '01' is rank 1 (Fable r1 F2)
    if replace:
        if len(same) != 1:
            raise WriteError("no_match" if not same else "duplicate",
                             f"replace-row needs exactly one row with rank {rank}; "
                             + ("there is none" if not same else "there is more than one"))
        lines[same[0]] = row
    else:
        if same:
            raise WriteError("duplicate", f"rank {rank} is already in the backlog; use replace-row")
        lines.insert(table[-1] + 1, row)
    return "\n".join(lines)


def _render_section(a) -> list[str]:
    sid = _line_value(a.id, "--id")
    if not SECTION_ID_RE.fullmatch(sid):
        raise WriteError("bad_value", f"--id {sid!r} is not S<n> or L<n>")
    title, moves = _cell(a.title, "--title"), _cell(a.moves, "--moves")
    out = [f"### {sid}: {title} | moves: {moves}", ""]
    for name, value in a.field or []:
        name = name.strip() if isinstance(name, str) else name
        if not name or re.search(r"[:*`\n\r]", name):
            raise WriteError("bad_value", f"field name {name!r} is empty or holds ':', '*', '`' or a newline")
        _line_value(name, f"field name {name!r}")  # the placeholder check (Grok r2 F3, Fable r2 F2)
        out.append(f"- **{name}:** {_line_value(value, f'field {name!r}')}")
    return out


def edit_section(text: str, a, replace: bool) -> str:
    new = _render_section(a)
    sid = new[0][4:].split(":", 1)[0]
    lines, masked = text.split("\n"), _masked_lines(text)
    s, end = _h2_span(masked, "Sections")
    heads = [i for i in range(s + 1, end) if _ls.SECTION_RE.match(masked[i])]
    mine = [i for i in heads if _ls.SECTION_RE.match(masked[i]).group(1) == sid]
    if replace:
        if len(mine) != 1:
            raise WriteError("no_match" if not mine else "duplicate",
                             f"replace-section needs exactly one section {sid}; "
                             + ("there is none" if not mine else "there is more than one"))
        start = mine[0]
        # The next section heading, parse_brief's own boundary: an inner '### Notes' stays part of
        # the section and is replaced with it (Grok r1 F2, Fable r1 F4).
        stop = next((i for i in heads if i > start), end)
    else:
        if mine:
            raise WriteError("duplicate", f"section {sid} is already in the brief; use replace-section")
        start = stop = end
    while stop > start and not lines[stop - 1].strip():  # keep the blank lines before the next heading
        stop -= 1
    if not replace:
        start = stop
        new = [""] + new
    return "\n".join(lines[:start] + new + lines[stop:])


def compose(source: str, template: str) -> str:
    """The brief text: the input plus the parts the template owns, copied and never retyped."""
    template = _ls._strip_comments(template)
    # A line in a code block is an example, as in parse_brief (Codex r1 F2).
    masked = _ls._blank_fenced("\n".join(_masked_lines(source))).split("\n")
    own = [f"## {h}" for h in TEMPLATE_BLOCKS if any(ln.rstrip() == f"## {h}" for ln in masked)]
    own += [start for start in VALUES_LINE_START if any(ln.startswith(start) for ln in masked)]
    if own:
        raise WriteError("template_part", f"the input holds {', '.join(repr(x) for x in own)}; the template "
                         "owns these parts and this command adds them, so take them out of the input")
    values = next((ln for ln in template.split("\n") if ln.startswith(VALUES_LINE_START)), None)
    workarounds = _ls._field(template, "Workarounds")
    blocks = {h: _ls._h2_block(template, h).strip() for h in TEMPLATE_BLOCKS}
    if not values or not workarounds or not all(blocks.values()):
        raise WriteError("bad_template", "the template lacks a part this command copies: the values "
                         "paragraph, a Workarounds line, or one of " + ", ".join(TEMPLATE_BLOCKS))
    lines = source.split("\n")
    titles = [i for i, ln in enumerate(masked) if ln.startswith("# ")]
    if len(titles) != 1:
        raise WriteError("no_match" if not titles else "duplicate",
                         "the input needs exactly one '# ' title line and has " + ("more than one" if titles else "none"))
    s, end = _h2_span(masked, "Sections")
    if titles[0] > s:
        raise WriteError("no_match", "the '# ' title line must stand above '## Sections'")
    heads = [i for i in range(s + 1, end) if _ls.SECTION_RE.match(masked[i])]
    for start, stop in reversed(list(zip(heads, heads[1:] + [end]))):   # from the end: indices stay valid
        if _ls._field("\n".join(masked[start:stop]), "Workarounds"):
            continue
        while not lines[stop - 1].strip():
            stop -= 1
        lines.insert(stop, f"- **Workarounds:** {workarounds}")
    block = lambda h: ["## " + h, "", *blocks[h].split("\n"), ""]  # noqa: E731
    lines[s:s] = block(TEMPLATE_BLOCKS[0])
    lines[titles[0] + 1:titles[0] + 1] = ["", values]
    text = "\n".join(lines).rstrip() + "\n\n" + "\n".join(block(TEMPLATE_BLOCKS[1]) + block(TEMPLATE_BLOCKS[2]))
    return text.rstrip() + "\n"


# ---- the record --------------------------------------------------------------------------

def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def record(path: Path, text: str, command: str) -> None:
    """One row for a text a writer is about to put at `path`. The caller holds the brief's lock."""
    row = {"at": datetime.now().astimezone().isoformat(timespec="seconds"), "command": command,
           "brief": path.name, "sha256": _sha(text)}
    with open(path.parent / RECORD, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")


def _recorded_hashes(path: Path) -> list[str]:
    """The hashes recorded for this brief, oldest first. A line that is no JSON object proves
    nothing and is passed over."""
    log, out = path.parent / RECORD, []
    for line in log.read_text(encoding="utf-8").splitlines() if log.is_file() else []:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("brief") == path.name:
            out.append(row.get("sha256"))
    return out


def recorded(path: Path) -> bool:
    """True when the text now on disk is the last one a writer recorded for this brief. A hand edit
    after that write is not recorded, also one that restores an older text."""
    path = Path(path).resolve()
    return path.is_file() and _recorded_hashes(path)[-1:] == [_sha(path.read_text(encoding="utf-8"))]


# ---- checks ------------------------------------------------------------------------------

def _org(text: str) -> str:
    return _ls.parse_brief(text).org or ""


def _ledger_root() -> Path:
    """The main checkout's root, whose ledger holds the brief's review rows. From a linked
    worktree, launch_swarm.LEDGER_ROOT is the worktree, whose ledger has no rows for the brief,
    so a void read as 'nothing voided' (Grok and Fable r3 F1, P0)."""
    return vault_paths.main_checkout(_ls.LEDGER_ROOT)


def _review_state(text: str, path: Path) -> tuple[set, list]:
    """(families with no review covering this text, review_check lines this reader cannot place).

    A line that is neither 'no <model> review (family <f>)' nor 'open finding ...' (a corrupt
    ledger, or a reworded message) makes coverage UNKNOWN, and the caller fails closed
    (Grok and Fable r1 F1)."""
    missing, unknown = set(), []
    for p in review_check(text, _ledger_root(), path.resolve()):
        m = MISSING_REVIEW_RE.match(p)
        if m:
            missing.add(m.group(1))
        elif not p.startswith("open finding "):
            unknown.append(p)
    return missing, unknown


@contextmanager
def _candidate(path: Path, text: str):
    """`text` as a temp file beside the brief, so brief_check sees the real folder."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".brief_write-", suffix=".md")
    cand = Path(tmp)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        yield cand
    finally:
        cand.unlink(missing_ok=True)


def _named(problems: list, cand: Path, path: Path) -> list:
    return [p.replace(str(cand.resolve()), str(path)).replace(str(cand), str(path)) for p in problems]


def checked(path: Path, old: str, new: str, void_reviews: bool) -> dict:
    """Run brief_check on both texts; raise WriteError on a new problem or an unflagged
    review void. Returns the old problems and the voided families."""
    with _candidate(path, new) as cand, tempfile.TemporaryDirectory() as empty:
        root = Path(empty)
        # The review lines an empty ledger produces are the same on both sides; drop them
        # (review_check's own output, so no copy of its wording lives here).
        old_rev, new_rev = review_check(old, root, path.resolve()), review_check(new, root, cand.resolve())
        before = [p for p in brief_check(path, _org(old), ledger_root=root) if p not in old_rev]
        after = _named([p for p in brief_check(cand, _org(new), ledger_root=root) if p not in new_rev],
                       cand, path)
    fresh = [p for p in after if p not in set(before)]
    if fresh:
        raise WriteError("new_problems", "the edit adds the brief_check problem(s) in new_problems; nothing written",
                         new_problems=fresh)
    old_missing, old_unknown = _review_state(old, path)
    new_missing, new_unknown = _review_state(new, path)
    # Either side unreadable means coverage is unknown: a reword seen only on the candidate
    # side used to read as 'nothing voided' (Grok r2 F2).
    unknown = old_unknown + [u for u in new_unknown if u not in old_unknown]
    if unknown and not void_reviews:
        raise WriteError("review_coverage_unknown", "cannot tell which reviews cover the current text "
                         f"({'; '.join(u[:200] for u in unknown)}); pass --void-reviews to write anyway",
                         review_lines=unknown)
    voided = sorted(new_missing - old_missing)
    if voided and not void_reviews:
        raise WriteError("voids_reviews", f"the edit voids the {', '.join(voided)} review(s) "
                         "that cover the current text; pass --void-reviews to do it on purpose",
                         voided_reviews=voided)
    return {"old_problems": before, "voided_reviews": voided, "review_coverage_unknown": unknown}


def apply(path: Path, edit, void_reviews: bool, command: str = "edit") -> dict:
    # Resolved first, so the current file and the candidate (mkstemp returns an absolute path)
    # name the same parent in brief_check's strings (Fable r2 F1).
    path = Path(path).resolve()
    if not path.is_file():
        raise WriteError("not_found", f"{path} is not an existing file; make a brief with the new command")
    seen = {}

    def transform(text: str) -> str:
        new = edit(text)
        seen.update(checked(path, text, new, void_reviews) if new != text
                    else {"old_problems": [], "voided_reviews": [], "review_coverage_unknown": []})
        # Any earlier row counts here, not only the last: a crash between the row and the text
        # leaves the old text on disk, and the same edit must be able to run again.
        seen["recorded"] = _sha(text) in _recorded_hashes(path)
        if new != text and seen["recorded"]:
            record(path, new, command)
        return new

    try:
        res = atomic_update(path, transform, timeout=LOCK_TIMEOUT_S)
    except LockTimeout as e:
        raise WriteError("lock_timeout", str(e)) from None
    except ConcurrentModification as e:
        raise WriteError("concurrent_modification", str(e)) from None
    return {"status": "ok", "file": str(path), "changed": res["changed"],
            "attempts": res["attempts"], **seen}


def new_brief(path: Path, source: Path) -> dict:
    path, source = Path(path).resolve(), Path(source)
    if not source.is_file():
        raise WriteError("not_found", f"the input {source} is not an existing file")
    if not path.parent.is_dir():
        raise WriteError("not_found", f"{path.parent} is not an existing folder; create it with its {_ls.NEEDS_FILE}")
    text = compose(source.read_text(encoding="utf-8"), _ls.TEMPLATE.read_text(encoding="utf-8"))
    seen = {}

    def transform(current: str) -> str:
        if current or path.exists():
            raise WriteError("exists", f"{path} is there already; edit it with the other commands")
        with _candidate(path, text) as cand:
            root = _ls.repo_root_of(path, _ledger_root())
            # A wrong Fixes lesson line is a fault of this text, not of the launch (Grok r1 F1).
            lessons = [p for p in _ls.lesson_problems(cand, root)
                       if not p.partition(": ")[2].startswith(f"'- **{_ls.FIXES_LESSON_FIELD}:**")]
            gates = review_check(text, _ledger_root(), cand.resolve()) + lessons + _ls.retro_problems(cand, root)
            problems = [p for p in brief_check(cand, _org(text), ledger_root=_ledger_root()) if p not in gates]
            seen["launch_gates"] = _named(gates, cand, path)
            problems = _named(problems, cand, path)
        if problems:
            raise WriteError("new_problems", "brief_check refuses this text; nothing written", new_problems=problems)
        record(path, text, "new")
        return text

    try:
        atomic_update(path, transform, timeout=LOCK_TIMEOUT_S)
    except LockTimeout as e:
        raise WriteError("lock_timeout", str(e)) from None
    except ConcurrentModification as e:
        raise WriteError("concurrent_modification", str(e)) from None
    return {"status": "ok", "file": str(path), "sha256": _sha(text),
            "sections": len(_ls.parse_brief(text).sections), "recorded": True, **seen}


def _ref_exists(ref: str, root: Path) -> bool:
    if not swarm_retro.AMEND_REF_RE.fullmatch(ref):
        return False
    if ref.startswith("RULING "):
        return swarm_retro._cited(ref, root) is not None
    name, stamp = ref.split(" ", 1)
    return any(ln.startswith(f"## {stamp} ") for p in live_and_archived(root / name)
               for ln in p.read_text().splitlines())


def amend(path: Path, section: str, field: str, new: str, ref: str) -> dict:
    path = Path(path).resolve()
    if not path.is_file():
        raise WriteError("not_found", f"{path} is not an existing file")
    fields = [name for _, name in swarm_retro.PLAN_SECTION_FIELDS]
    if field not in fields:
        raise WriteError("bad_field", f"field {field!r} is not one of {', '.join(fields)}")
    new = _line_value(new, "--new")
    if not _ref_exists(ref, _ls.repo_root_of(path, vault_paths.main_checkout(_ls.LEDGER_ROOT))):
        raise WriteError("bad_ref", f"--ref {ref!r} names no existing 'RULING Q<n>' or "
                         "'data/workstreams/<file>.md YYYY-MM-DD HH:MM' entry")
    out = path.parent / swarm_retro.AMENDMENTS
    try:
        with file_lock(out, timeout=LOCK_TIMEOUT_S):
            try:
                current = swarm_retro.amendments(path).get((section, field))
            except ValueError as e:
                raise WriteError("bad_amendments", str(e)) from None
            s = next((s for s in _ls.parse_brief(path.read_text()).sections if s.id == section), None)
            old = current[0] if current else _ls._field(s.body, field) if s else None
            if old is None:
                raise WriteError("no_match", f"the brief has no section {section} with a {field} line")
            if old == new:
                raise WriteError("no_change", "the new text is the text already in force")
            row = {"section": section, "field": field, "old": old, "new": new, "ref": ref,
                   "at": datetime.now().astimezone().isoformat(timespec="seconds")}
            with open(out, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    except LockTimeout as e:
        raise WriteError("lock_timeout", str(e)) from None
    return {"status": "ok", "file": str(out), **row}


# ---- CLI ---------------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Make or edit an overnight-swarm brief through brief_check.")
    sub = ap.add_subparsers(dest="command", required=True)
    sf = sub.add_parser("set-field")
    sf.add_argument("file")
    sf.add_argument("field")
    sf.add_argument("value")
    for name in ("add-row", "replace-row"):
        p = sub.add_parser(name)
        p.add_argument("file")
        for f in ("rank", "item", "moves", "evidence", "section"):
            p.add_argument(f"--{f}", required=True)
    for name in ("add-section", "replace-section"):
        p = sub.add_parser(name)
        p.add_argument("file")
        p.add_argument("--id", required=True)
        p.add_argument("--title", required=True)
        p.add_argument("--moves", required=True)
        p.add_argument("--field", nargs=2, action="append", metavar=("NAME", "VALUE"))
    for p in sub.choices.values():
        p.add_argument("--void-reviews", action="store_true",
                       help="write even when the edit voids review rows covering the current text")
    am = sub.add_parser("amend")
    am.add_argument("file")
    for f in ("section", "field", "new", "ref"):
        am.add_argument(f"--{f}", required=True)
    nb = sub.add_parser("new")
    nb.add_argument("file")
    nb.add_argument("--input", required=True)
    a = ap.parse_args(argv)
    edits = {
        "set-field": lambda t: (set_organizer(t, a.value, Path(a.file).resolve())
                                if a.field == "Organizer" else set_field(t, a.field, a.value)),
        "add-row": lambda t: edit_row(t, a, replace=False),
        "replace-row": lambda t: edit_row(t, a, replace=True),
        "add-section": lambda t: edit_section(t, a, replace=False),
        "replace-section": lambda t: edit_section(t, a, replace=True),
    }
    try:
        result = (amend(Path(a.file), a.section, a.field, a.new, a.ref) if a.command == "amend"
                  else new_brief(Path(a.file), Path(a.input)) if a.command == "new"
                  else apply(Path(a.file), edits[a.command], a.void_reviews, a.command))
    except WriteError as e:
        print(json.dumps({"status": "error", "code": e.code, "message": str(e), **e.extra},
                         ensure_ascii=False))
        return 1
    print(json.dumps({**result, "command": a.command}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
