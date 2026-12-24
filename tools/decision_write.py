#!/usr/bin/env python3
"""decision_write.py -- the question queue: route each open question for Nick to the window
of the session that will act on it.

Why this exists: approvals do not relay between sessions (Nick, 2026-11-05), so when the
organizer collects an answer another session will act on, Nick says it twice or the relayed
answer goes stale. Three fires on 2026-11-06. Nick: "I don't really want to have to say things
twice to the organizer and the child agent." This is part 1 of the run manifest (workstream
orchestration, formerly overnight-swarm). Spec and threat model: output/question-queue-1106/110626-spec-threat-model.md.

What it holds and what it does not:
  - OPEN questions, as append-only events in data/run-manifest/questions.jsonl. A question is
    open when it has an "asked" event and no "resolved" one.
  - Rulings live ONLY in the owner's workstream file, as one line:
        RULING Q12 | option: b | reason: <why> | window: <session Nick answered in>
    `resolve` reads that line and binds to it by hash; it never takes the answer as a flag.
  - The organizer's prediction, committed at `add`, lives in data/run-manifest/predictions.jsonl.
    Only `resolve` opens that file, after the ruling is checked, so no listing can show it
    while the question is open (the blind log the trust ladder's R1 needs; D6 decides the
    outcome: a different option is a correction, the only outcome that counts).
  - Big items (spend of $5 or more, live data, guarded edits, pushes, waivers) are ROUTED,
    never approved: every "resolved" event carries approval "none". The gates that approve
    (Touch ID on push, guarded-edit approval in the editing window) are unchanged.
    approval_payload() is the exact v2 signing payload; nothing signs it in v1.

The prior-ruling gate (Build Q, 2026-11-21; Nick: "where have I answered the same question
before", "make sure all decisions are backed in data"). `add` refuses a question Nick already
answered and prints the answering line, unless --why-not-answered records why that ruling does not
cover it. A lexical matcher over the ruling prose was measured on 90 real questions and rejected:
the wide corpus flagged 30 with about 4 real, the marked-lines corpus flagged 1, wrongly. So the
gate matches TOPICS, not prose:
  - Curated topics, append-only in data/run-manifest/ruling-topics.jsonl: regex patterns (case-
    insensitive; an acronym opts out with (?-i:PE)) plus a cite
    (a file and an anchor substring found on exactly one line, resolved to its CURRENT line number
    at match time). Made by `topic-add`, or by `resolve --topic` so the next asking of a question
    Nick just answered is caught.
  - Company topics, derived: every terminal row of data/job-pipeline.md (stage_vocab), matched by
    the company's canonical name and its data/companies.yaml aliases, whole word, case-sensitive.
    Never guessed: a company known by a name not in that file is not matched.
The learning ladder, as data: every refusal appends a "cited" event to questions.jsonl; `check`
lists a curated topic whose cite is outside data/goals.md as PROMOTE on its 3rd citation (a policy
candidate for goals.md that Nick approves), and counts overrides per topic (a topic overridden
often is too broad).

Every path comes from the MAIN checkout, so a worktree never reads or writes its own copy of
the queue, the workstream files or the swarm briefs.

Routing (Q53, Nick 2026-11-28, superseding R7 of 11-06). A question routes to the session named
in its workstream file's own Owner row (the first `| Field | Value |` table, read with
workstream_state.read_header); an org question routes to org. A missing file, no Owner row, more
than one, "unheld", or a value that is not a session name is "UNROUTED: <reason>". The sessions
board (output/overnight-merge-back/SESSIONS.md) is no longer read for routing: it went stale on
11-27 and left 6 of 6 open questions UNROUTED. `takeover` reads the Organizer line of the newest
swarm brief instead (newest_brief; S8, 2026-12-22).

Usage:
  PYTHONIOENCODING=utf-8 python3 tools/decision_write.py add --owner <workstream|org> \
      --class <class> --question "..." --option "a: ..." --option "b: ..." --acts "..." \
      --predict a --predict-reason "..." [--usd N|unknown] [--commitment] [--by <session>] \
      [--lean "a: <why>" (shown) | --blind (the default)] --rests-on <path>:<line> [--rests-on ...] --if-nothing "..." \
      --group time-bound|role|policy [--by-date YYYY-MM-DD (time-bound only)]
      [--why-not-answered "<why the cited ruling does not cover this>"] \
      [--plain "<the question in plain words>" (required in a live swarm)] [--urgent "<reason>"]
  PYTHONIOENCODING=utf-8 python3 tools/decision_write.py topic-add --key <slug> --pattern <regex> \
      [--pattern ...] --file <repo-relative path> --anchor "<text on exactly one line>" [--replace]
  PYTHONIOENCODING=utf-8 python3 tools/decision_write.py list [--owner X] [--json]
  PYTHONIOENCODING=utf-8 python3 tools/decision_write.py resolve Q12 [--same-reason|--new-reason] \
      [--topic <slug> --pattern <regex> ...]
  PYTHONIOENCODING=utf-8 python3 tools/decision_write.py resolve Q12 [--same-reason|--new-reason] \
      --option <label|none> --reason "..." --window <session>   (writes the RULING line itself)
  PYTHONIOENCODING=utf-8 python3 tools/decision_write.py takeover --org <session>
  PYTHONIOENCODING=utf-8 python3 tools/decision_write.py check
  PYTHONIOENCODING=utf-8 python3 tools/decision_write.py show Q12
  PYTHONIOENCODING=utf-8 python3 tools/decision_write.py pick Q12 <label|none> --window <session> [--unseen]
  PYTHONIOENCODING=utf-8 python3 tools/decision_write.py resolve Q12 --why "<one line>"   (correction)
  PYTHONIOENCODING=utf-8 python3 tools/decision_write.py close-candidate Q12 --to <where the rule went> --close-kind KIND
  PYTHONIOENCODING=utf-8 python3 tools/decision_write.py set-close-outcome Q12 --close-kind KIND

Rulings become work and rules (S6, overnight 2026-11-29). Before it, 3 of the 11-28 rulings read
"Nick chose the queue's recorded lean, shown to him", a ruling that rejected every option could
not be recorded (Q23, Q24, Q36), and resolve wrote no work for anyone, routed or not.
  - TWO-STEP, THE DEFAULT (Q54, Nick 2026-11-28): `show`, `list`, `takeover` and listing() (what
    the morning page renders) withhold an open question's lean, lean_label and rests_on until
    its first pick; `pick` records Nick's first pick as a sealed "picked" event and only then
    prints the lean. resolve copies the pick and its outcome against the hidden prediction onto
    the resolved event, and the ladder scores that first pick as a BLIND item (agree climbs,
    correction resets to R1) even when the resolve shows lean_shown True, unless a chat-box
    capture showed the lean at or before the pick. `add` still prints the lean back to the
    session that wrote it.
  - ATTESTED, FAIL CLOSED (Fable r2 F1, P0; org 11 approved 2026-11-29, in NEEDS-NICK so Nick
    can overturn it): a pick feeds the rung only when recorded with `--unseen`. Pass --unseen
    ONLY when nothing about this question, a paraphrase included, was shown to Nick before the
    pick: no chat-box ask, no "(Recommended)" option, no lean in a message. If you asked him in
    the chat box first, omit it. Without --unseen the pick is counted (first_picks) and never
    feeds the rung, because a paraphrased chat-box ask cannot be tied to its question by text.
  - NEXT ITEM: resolve appends a next item to the question's OWN workstream (owner_file), never to
    a route, so an UNROUTED question still produces work. If that file refuses, the item goes to
    the organizer's file naming the intended file and the refusal; if that refuses too, as a dated
    section there; if everything refuses, the resolve still lands, the item is printed, and
    `check` lists it under unwritten_next. Written BEFORE the resolved event, so a crash between
    them leaves a duplicate item on retry, never a ruling without one. When resolve writes the
    RULING line itself and that line is refused, a "next-item" event records the item already
    written, so the rerun does not repeat it.
  - WHY: a correction (or new direction) refuses without `--why "<one line>"` and stores it, with
    the prediction it overturned, on the resolved event. That event IS the rule candidate (one
    append, so no second event can fail to land: Grok r1 F3); `close-candidate` records where the
    rule went. learning_ledger.py reads these as its rulings lane.
  - NONE: `RULING Q12 | option: none | ...` records a ruling that rejects every option (outcome
    new-direction, a correction on the ladder). `none` is reserved: add refuses it as a label.

Blind questions of any class (S26, overnight 2026-11-29). The owner's rule that night: questions
for him are asked "blind, options only". Before, only a BLIND_CLASSES class could be asked with no
lean, so a design question asked blind had to be filed under the wrong class, where it counted in
that class's R1 measure. `add --blind` stores no lean (lean and lean_label None, lean_shown False)
on any class and keeps the class as given; every reader already reads lean_shown False as blind,
so the ruling counts as a blind ruling of its own class. --blind with --lean is refused. A question
whose lean was already shown is never re-asked blind: --blind refuses (lean_already_shown) when the
queue holds an asked event, open or resolved, under ANY owner (the owner saw the lean whoever asked),
with the same question text under norm() (lowercased, whitespace runs collapsed, ends stripped) and
a lean that was shown: stamped lean_shown True, shown by a chat-box capture, or not provably hidden
(a lean or lean_label stored, or a record hash that no longer matches: fail closed). A reworded
re-ask passes that check; a chat-box capture that showed a lean still makes the ruling count shown
(seen_stamps), and the sealed record hash catches a hand-edited stamp.

Blind by default (2026-12-03, the org's 07:45 note in orchestration.md, "From now on the org
registers a question (add --blind --predict) before asking it in chat", and G2, which names "blind
by default in decision_write add" as the forward fix). `add` with no --lean registers the question
blind on any class, exactly as --blind does (lean_required is gone); --lean is the flag that says
otherwise. --blind stays as an explicit, accepted spelling, and every check above applies to the
default path: a blank --lean is refused, and a question whose lean was shown is not re-asked blind.

The question limit (S8, swarm 122326): open questions to Nick were the longest measured wait.
While a swarm is live (live_swarm), `add` refuses a non-urgent question when IN_FLIGHT_CAP of them,
registered since the swarm's first launch, are still open. `--urgent "<reason>"` passes and takes
no place. In a live swarm `--plain "<text>"` is also required: the question in plain words, shown by
every listing. `check` reports an open question of the live swarm that its NEEDS-OWNER.md and
MORNING.md do not name. No command refuses by the hour: Nick ruled on 2026-12-23 that every open
question is shown whenever he writes in the organizer window. A question asked only in a chat box
does not pass through here, so the limit does not reach it.
"""
import argparse
import hashlib
import json
import math
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import inbox_lock  # noqa: E402
from count_report import report  # noqa: E402
from stage_vocab import is_terminal_stage  # noqa: E402
from vault_paths import main_checkout  # noqa: E402

# Decision classes, codified (Nick, 2026-11-07: "The decision class should be codified here").
# A new class is a reviewed code change; there is no catch-all.
CLASSES = {
    "spend": "spend",              # big or design by amount, see kind_of()
    "live-data-write": "big",
    "guarded-edit": "big",
    "push": "big",
    "waiver": "big",
    "scope": "design",
    "design-shape": "design",
    "order": "design",
    "assignment": "design",
    "workstream-status": "design",
    "finding-rule": "design",
    "fact-check": "design",
    # A branch past land_branch's review-round cap (RULING Q104/Q105): land_branch reads a
    # resolved question of this class as the owner's grant (round-cap-grant-1207).
    "round-cap": "design",
}
# Classes asked BLIND: no lean is shown or stored, so their rulings feed the trust ladder's R1
# measure (D2). Overnight brief 2026-11-24, rule 7 exception: workstream-status first, as the
# class with the longest blind record. Adding a class is a reviewed code change, like CLASSES.
BLIND_CLASSES = {"workstream-status"}
# The trust ladder's thresholds, from the rulings only (output/codify-ui-102726/03-plan.md):
# D2 "A class climbs R1 to R2 only on a held-out sample of 20 of its items with zero corrections";
# D1(4) "A rung lapses after 30 days without a fresh audited sample".
CLIMB_AT = 20
LAPSE_DAYS = 30
# Whether a correction made AFTER a shown lean demotes the class (S16 P2, D-1 for the owner). Off is
# the 03-plan rule as built: shown rulings are counted apart and never move the rung. The owner,
# 2026-11-28: "when I have those recommended ones and then I do correct, those corrections should
# be weighted maybe even more". This switch is the ONLY place that rule lives; tests run both.
SHOWN_CORRECTION_DEMOTES = False
# Non-urgent questions of a live swarm that may be open at once (NEEDS-OWNER row 3 of swarm 122326).
IN_FLIGHT_CAP = 3
# review_rounds.ASK_COMMAND prints an add for this class with no --plain; remove the exemption when
# that command carries the flag.
PLAIN_EXEMPT = {"round-cap"}
OWNER_PAGES = ("NEEDS-OWNER.md", "MORNING.md")   # where a live swarm's questions reach Nick
SPEND_THRESHOLD_USD = 5.0          # Nick, 2026-11-07: the total a decision commits
ORG = "org"
ORG_FILE = "orchestration"         # the organizer's rulings live in its own workstream
LEGACY_ORG_FILE = "overnight-swarm"  # its name before 2026-11-16; read while it is the only one
ORG_NAMES = (ORG, ORG_FILE, LEGACY_ORG_FILE)  # every owner name that means the organizer
SIGNING_NAMESPACE = "decision-approval"   # v2: approval_signing namespace for big items

QUESTIONS_REL = Path("data/run-manifest/questions.jsonl")
PREDICTIONS_REL = Path("data/run-manifest/predictions.jsonl")
TOPICS_REL = Path("data/run-manifest/ruling-topics.jsonl")
ASKS_REL = Path("data/run-manifest/asks.jsonl")   # tools/ask_capture.py: what the owner saw, per question
GOALS_REL = Path("data/goals.md")
PIPELINE_REL = Path("data/job-pipeline.md")
COMPANIES_REL = Path("data/companies.yaml")
PROMOTE_AT = 3                     # Build Q spec: PROMOTE on a ruling's 3rd citation
TOPIC_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
COMPANY_PREFIX = "company:"
WORKSTREAMS_REL = Path("data/workstreams")
ORG_FILE_RELS = {(WORKSTREAMS_REL / f"{n}.md").as_posix() for n in (ORG_FILE, LEGACY_ORG_FILE)}

OPTION_RE = re.compile(r"^([A-Za-z0-9]+):\s*(\S.*)$")
REST_RE = re.compile(r"^([^\s:][^:]*):([1-9]\d*)$")
GROUPS = ("time-bound", "role", "policy")  # how the morning page orders what is waiting on Nick
# Org c0, 2026-11-21: every new question showed Nick a lean. A shown lean anchors him, so the
# asked event says so (lean_shown) and resolve copies the stamp onto the resolved event; R1's
# blind measure reads only questions with lean_shown false. Since 2026-12-03 a question is blind
# by default and only --lean stores a shown lean (lean_fields).
LEAN_FIELDS = ("lean", "lean_label", "lean_shown", "rests_on", "if_nothing", "group", "by_date")
RULING_RE = re.compile(r"^RULING (Q\d+) \| option: *(\S+) *\| reason: *(.*?) *\| window: *(.*?) *$")
NONE_OPTION = "none"          # a ruling that rejects every option (S6); reserved as a label
CORRECTING = ("correction", "new-direction")   # outcomes that need a why and file a candidate
TRANSIENT_WRITE = ("lock_timeout", "concurrent_modification")   # retried once, not refusals
FIRST_PICKS_NOTE = ("first picks feed the rung as blind items (Q54, ruled 2026-11-28): list, show, "
                    "takeover and the morning page withhold an open question's lean until its "
                    "first pick; a pick feeds only when recorded with --unseen (nothing about the "
                    "question, paraphrase included, was shown before the pick) and no chat-box "
                    "capture showed the lean at or before it; an unattested pick is counted only")
SHOW_HIDDEN = ("lean", "lean_label", "rests_on")   # what every surface withholds until the first pick


class Refusal(Exception):
    def __init__(self, code: str, message: str, **extra):
        self.code = code
        self.message = message
        self.extra = extra


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha(data) -> str:
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode("utf-8")).hexdigest()


def canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


# ---------------------------------------------------------------- paths
def resolve_main(root: Path) -> Path:
    """The main checkout for `root`. main_checkout() falls back to its input, so refuse unless
    the result holds a .git DIRECTORY: a worktree must never use its own copies."""
    main = main_checkout(Path(root).resolve())
    if not (main / ".git").is_dir():
        raise Refusal("no_main_checkout", f"{root} is not a main checkout or a worktree of one")
    return main


def paths(main: Path) -> dict:
    return {"main": main, "questions": main / QUESTIONS_REL, "predictions": main / PREDICTIONS_REL,
            "workstreams": main / WORKSTREAMS_REL,
            "topics": main / TOPICS_REL, "pipeline": main / PIPELINE_REL,
            "companies": main / COMPANIES_REL, "asks": main / ASKS_REL}


def org_file(p: dict) -> Path:
    """The organizer's workstream file. Renamed overnight-swarm -> orchestration (Nick,
    2026-11-16); the code landed before the data file moved, so the old name is read while it is
    the only one. Both present is refused: rulings must never split across two files."""
    new = p["workstreams"] / f"{ORG_FILE}.md"
    old = p["workstreams"] / f"{LEGACY_ORG_FILE}.md"
    if new.exists() and old.exists():
        raise Refusal("org_file_split", f"both {new.name} and {old.name} exist in {p['workstreams']}; "
                      f"merge {old.name} into {new.name} and remove it")
    return old if old.exists() else new


def canonical_owner(owner: str) -> str:
    """Every organizer name is stored and matched as org, and org routes to the organizer
    (owner_row_route), never through a workstream file."""
    return ORG if owner in ORG_NAMES else owner


def owner_file(p: dict, owner: str) -> Path:
    """The owner's workstream file, refused if it resolves outside data/workstreams."""
    f = org_file(p) if owner in ORG_NAMES else p["workstreams"] / f"{owner}.md"
    if not f.resolve().is_relative_to(p["workstreams"].resolve()):
        raise Refusal("owner_file_outside", f"{f} resolves outside {p['workstreams']}")
    return f


# ---------------------------------------------------------------- the event file
def read_lines(path: Path) -> tuple[list, list]:
    """(events, problems). A line that is not a JSON object is a problem, never skipped."""
    if not path.exists():
        return [], []
    events, problems = [], []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            problems.append(f"{path.name} line {n}: not JSON")
            continue
        if not isinstance(ev, dict):
            problems.append(f"{path.name} line {n}: not an object")
            continue
        events.append(ev)
    return events, problems


def load_events(path: Path) -> list:
    events, problems = read_lines(path)
    if problems:
        raise Refusal("corrupt_queue", f"{problems[0]}; run `check`")
    return events


def open_questions(events: list) -> dict:
    asked = {e["id"]: e for e in events if e.get("type") == "asked"}
    done = {e["id"] for e in events if e.get("type") == "resolved"}
    return {i: q for i, q in asked.items() if i not in done}


def append(path: Path, row: dict) -> None:
    line = json.dumps(row, ensure_ascii=False) + "\n"      # atomic_update creates the folder
    inbox_lock.atomic_update(path, lambda text: text + line)


# ---------------------------------------------------------------- hashes and the v2 seam
BOUND = ("id", "owner", "class", "question", "options", "acts", "usd")


def question_hash(q: dict) -> str:
    return sha(canonical({k: q.get(k) for k in BOUND}))


def prediction_hash(pred: dict) -> str:
    """The whole prediction record: a change to any field, `at` and `blind` included, shows."""
    return sha(canonical(pred))


def record_hash(event: dict) -> str:
    """Every field of an event but this one, so `check` sees any edit made outside the tool,
    including an `approval` changed from "none"."""
    return sha(canonical({k: v for k, v in event.items() if k != "record_hash"}))


def sealed(event: dict) -> dict:
    return dict(event, record_hash=record_hash(event))


def record_sealed(event: dict) -> bool:
    """The event is as the tool wrote it: its record_hash verifies. One seal rule, shared by
    `check`, open_question, resolved_ids and land_branch's round-cap grant."""
    return record_hash(event) == event.get("record_hash")


def question_sealed(q: dict) -> bool:
    """An asked event's BOUND fields (options included) are as they were asked."""
    return question_hash(q) == q.get("question_hash")


def approval_payload(q: dict, ruling: dict) -> bytes:
    """The exact bytes a v2 Touch ID signature would cover. The namespace is inside the payload,
    so a signature made for this purpose can never verify as an inbox or calendar approval."""
    return canonical({"namespace": SIGNING_NAMESPACE, "question_hash": q["question_hash"],
                      "option": ruling["option"], "owner": q["owner"], "window": ruling["window"]})


# ---------------------------------------------------------------- routing
def owner_row_route(p: dict, owner: str) -> str:
    """The route for one owner, from that workstream file's own Owner row (Q53, Nick 2026-11-28:
    "route from each workstream header's own Owner row ... a session claims a workstream by its
    Owner row"). The organizer routes to org. The row is read with workstream_state.read_header,
    the parser the backlog check uses, so the two can never read the header differently: only
    the FIRST `| Field | Value |` table counts. Anything that does not name exactly one session
    is "UNROUTED: <reason>", never a guess."""
    import workstream_state as wss                         # lazy: it imports this module lazily
    if owner in ORG_NAMES:
        return ORG
    try:
        f = owner_file(p, owner)
    except Refusal as r:
        return f"UNROUTED: {r.message}"
    rel = (p["workstreams"] / f"{owner}.md").relative_to(p["main"]).as_posix()
    if not f.is_file():
        return f"UNROUTED: no workstream file {rel}"
    header = wss.read_header(f.read_text(encoding="utf-8"))
    if "Owner" in header["duplicates"]:
        return f"UNROUTED: {owner} has more than one Owner row"
    value = header["rows"].get("Owner")
    if value is None:
        return f"UNROUTED: {owner} has no Owner row"
    if value == "unheld":
        return f"UNROUTED: {owner} Owner row is unheld"
    if not wss.OWNER_RE.fullmatch(value):
        return f"UNROUTED: {owner} Owner row {value!r} is not a session name"
    return value


def routing(p: dict):
    """THE ownership lookup: (owner -> route, source status). Every route shown anywhere comes from
    here. The source is each workstream file's Owner row (owner_row_route); the sessions board is
    not read (Q53). The status says whether the workstreams folder exists."""
    status = (f"ok: each workstream's Owner row in {WORKSTREAMS_REL.as_posix()}"
              if p["workstreams"].is_dir() else f"missing: no {WORKSTREAMS_REL.as_posix()} folder")
    return (lambda owner: owner_row_route(p, owner)), status


# ---------------------------------------------------------------- views
def public_view(q: dict) -> dict:
    """The only form in which a question is ever printed. No prediction field exists here."""
    return {k: q.get(k) for k in ("id", "owner", "class", "kind", "question", "options", "acts",
                                  "usd", "at", "by", *LEAN_FIELDS, "not_answered", "plain",
                                  "urgent")}


def picked_ids(events: list) -> set:
    """Ids with a sealed, unedited first pick. An edited pick event does not count, so its lean
    stays withheld (fail closed)."""
    return {e.get("id") for e in events if e.get("type") == "picked"
            and record_hash(e) == e.get("record_hash")}


def asked_view(q: dict, picked: bool) -> dict:
    """The form every surface Nick reads uses for an OPEN question (Q54, Nick 2026-11-28: the
    two-step is the default). Before the first pick the lean, its label and the data it rests on
    are withheld (show_view); after it, the full public view. lean_withheld says which."""
    view = public_view(q) if picked else show_view(q)
    return dict(view, lean_withheld=not picked)


def emit(obj: dict) -> None:
    # An error is one line, so a reader that takes the first line (the friction auto-logger)
    # gets the code and the message, not '"status": "error",' (swarm-120626c S1).
    indent = None if obj.get("status") == "error" else 2
    print(json.dumps(obj, ensure_ascii=False, indent=indent))


def norm(text: str) -> str:
    return " ".join(text.lower().split())


# ---------------------------------------------------------------- prior rulings (Build Q)
def compile_patterns(patterns: list) -> list:
    if not patterns:
        raise Refusal("no_pattern", "a topic needs at least one --pattern")
    out = []
    for pat in patterns:
        try:
            rx = re.compile(pat, re.IGNORECASE)   # an acronym opts out: (?-i:PE)
        except re.error as exc:
            raise Refusal("bad_pattern", f"{pat!r} is not a valid regex: {exc}") from None
        if rx.search(""):
            raise Refusal("bad_pattern", f"{pat!r} matches empty text, so it would match every question")
        out.append(rx)
    return out


def cite_path(p: dict, rel: str) -> Path:
    f = (p["main"] / rel).resolve()
    if not f.is_relative_to(p["main"].resolve()):
        raise Refusal("cite_outside", f"{rel} resolves outside the main checkout")
    if not f.is_file():
        raise Refusal("cite_missing", f"no file {rel} in the main checkout")
    return f


def locate(p: dict, rel: str, anchor: str) -> tuple:
    """(line number, line text) of the ONE line holding `anchor`, read now, so a cite follows its
    line when lines move. Zero or several lines is a refusal: a cite must never guess."""
    lines = cite_path(p, rel).read_text(encoding="utf-8").splitlines()
    hits = [(n, l) for n, l in enumerate(lines, 1) if anchor in l]
    if not hits:
        raise Refusal("anchor_not_found", f"no line in {rel} holds {anchor!r}")
    if len(hits) > 1:
        raise Refusal("anchor_ambiguous",
                      f"{len(hits)} lines in {rel} hold {anchor!r} ({', '.join(str(n) for n, _ in hits)})")
    return hits[0]


def curated_topics(p: dict) -> dict:
    """key -> the latest topic event for that key (a --replace supersedes, never edits)."""
    return {e["key"]: e for e in load_events(p["topics"]) if e.get("type") == "topic"}


def company_topics(p: dict) -> tuple[list, list]:
    """(topics, warnings). One topic per company whose EVERY pipeline row is terminal (a company
    with one closed role and one live role is still in play: 3 such companies on 2026-11-21).
    Rows are grouped by canonical company through data/companies.yaml, so a live row written
    under an alias keeps the company live. Each topic is (key, names, rel, [(line number, line
    text) of each terminal row]); rows come from pipe_read's parser and are mapped back to their
    lines by their company, role and stage cells. The company file is read only when some row is
    terminal; if it cannot be loaded, companies match by their pipeline spelling only and a
    warning says so (the same as a missing file, but visible)."""
    if not p["pipeline"].is_file():
        return [], []
    from datetime import date
    from pipe_read import parse_all_rows            # lazy: only the gate needs it
    text = p["pipeline"].read_text(encoding="utf-8")
    rows = parse_all_rows(text, date.today())
    if not any(is_terminal_stage(r["stage"]) for r in rows):
        return [], []
    dim, warnings = None, []
    if p["companies"].is_file():
        import company_dim
        try:
            dim = company_dim.load(p["companies"])
        except Exception as exc:                    # yaml, schema or read error: degrade, visibly
            warnings.append(f"{COMPANIES_REL.as_posix()} unreadable ({exc}); companies matched by "
                            "their pipeline spelling only, aliases ignored")
    groups = {}
    for row in rows:
        entry = dim.resolve(row["company"]) if dim else None
        key = entry["canonical"] if entry else row["company"]
        g = groups.setdefault(key, {"entry": entry, "rows": []})
        g["rows"].append(row)
    cells_at = [(n, l, [c.strip() for c in l.strip().strip("|").split("|")])
                for n, l in enumerate(text.splitlines(), 1) if l.startswith("|")]
    out = []
    for key, g in groups.items():
        if not all(is_terminal_stage(r["stage"]) for r in g["rows"]):
            continue
        keys = {(r["company"], r["role"], r["stage"]) for r in g["rows"]}
        where = [(n, l) for n, l, c in cells_at if len(c) >= 3 and (c[0], c[1], c[2]) in keys]
        entry = g["entry"]
        names = {r["company"] for r in g["rows"]} | (
            {entry["canonical"], *(entry.get("aliases") or [])} if entry else set())
        out.append((COMPANY_PREFIX + key, sorted(names), PIPELINE_REL.as_posix(), where))
    return out, warnings


def prior_rulings(p: dict, question: str) -> tuple[list, list]:
    """(answers, warnings): every ruling the question repeats, with the answering line as it
    reads now."""
    answers = []
    for key, t in curated_topics(p).items():
        if not any(rx.search(question) for rx in compile_patterns(t["patterns"])):
            continue
        try:
            n, text = locate(p, t["file"], t["anchor"])
        except Refusal as r:
            raise Refusal("topic_cite_stale", f"topic {key} matches but its cite is stale: {r.message}; "
                          f"fix it with topic-add --replace") from None
        answers.append({"topic": key, "file": t["file"], "line": n, "text": text})
    companies, warnings = company_topics(p)
    for key, names, rel, where in companies:
        if any(re.search(rf"(?<!\w){re.escape(nm)}(?!\w)", question) for nm in names):
            answers += [{"topic": key, "file": rel, "line": n, "text": text} for n, text in where]
    return answers, warnings


def topic_event(p: dict, key: str, patterns: list, rel: str, anchor: str, by: str, replace: bool,
                existing: dict) -> dict:
    if not TOPIC_KEY_RE.match(key or ""):
        raise Refusal("bad_topic_key", f"a topic key is lowercase letters, digits and hyphens, got {key!r}")
    compile_patterns(patterns)
    n, text = locate(p, rel, anchor)
    # Stored as the resolved repo-relative path, so data/x/../goals.md is data/goals.md
    # everywhere a cite path is compared (Codex r1 F2).
    rel = cite_path(p, rel).relative_to(p["main"].resolve()).as_posix()
    if key in existing and not replace:
        raise Refusal("topic_exists", f"topic {key} exists; pass --replace to supersede it")
    return sealed({"type": "topic", "key": key, "at": now(), "by": by, "patterns": list(patterns),
                   "file": rel, "anchor": anchor, "line_at_add": n,
                   "line_hash_at_add": sha(text)})


def cmd_topic_add(p: dict, a) -> dict:
    with inbox_lock.file_lock(p["topics"]):
        ev = topic_event(p, a.key, a.pattern, a.file, a.anchor, a.by, a.replace, curated_topics(p))
        append(p["topics"], ev)
    return {"status": "ok", "topic": {"key": ev["key"], "file": ev["file"], "line": ev["line_at_add"],
                                      "patterns": ev["patterns"]}}


# ---------------------------------------------------------------- commands
def kind_of(cls: str, usd, commitment: bool) -> str:
    if CLASSES[cls] != "spend":
        return CLASSES[cls]
    return "big" if (usd is None or commitment or usd >= SPEND_THRESHOLD_USD) else "design"


def parse_usd(cls: str, raw):
    if cls != "spend":
        if raw is not None:
            raise Refusal("usd_not_spend", "--usd applies only to class spend")
        return None
    if raw is None:
        raise Refusal("usd_required", "a spend question needs --usd <total> or --usd unknown")
    if raw == "unknown":
        return None
    try:
        usd = float(raw)
    except ValueError:
        raise Refusal("bad_usd", f"--usd must be a number or 'unknown', got {raw!r}") from None
    if not math.isfinite(usd) or usd < 0:
        raise Refusal("bad_usd", f"--usd must be a finite amount of 0 or more, got {raw!r}")
    return usd


def live_swarm(p: dict) -> dict | None:
    """The swarm running now: its folder and the time of its first launch, else None. Of the briefs
    whose end is ahead and that have a launch row, it is the one that ends last. The next swarm's
    brief is written while this one runs and has no launch row yet, so it does not count."""
    import launch_swarm                                    # lazy, as newest_brief
    import swarm_events
    at = _instant(now())
    found = []
    for f in sorted((p["main"] / "output").glob("swarm-*/brief.md")):
        end, _ = launch_swarm.brief_end(f.read_text(encoding="utf-8"))
        if end is None or at >= swarm_events.parse_end(end):
            continue
        stem = swarm_events.stem_of_brief(f"output/{f.parent.name}/brief.md")
        times = [_instant(swarm_events.launch_time(r))
                 for r in swarm_events.read(p["main"], "launch", stem)] if stem else []
        times = [t for t in times if t is not None]
        if times:
            found.append((swarm_events.parse_end(end), f.parent.name, min(times)))
    if not found:
        return None
    _, folder, since = max(found, key=lambda x: x[0])
    return {"folder": folder, "since": since}


def asked_since(events: list, since: datetime) -> list:
    """The open questions registered at or after `since`, in file order."""
    return [q for q in open_questions(events).values()
            if (at := _instant(q.get("at"))) is not None and at >= since]


def refuse_over_cap(events: list, live: dict) -> None:
    held = [q["id"] for q in asked_since(events, live["since"]) if not q.get("urgent")]
    if len(held) >= IN_FLIGHT_CAP:
        raise Refusal("too_many_open", f"{len(held)} non-urgent questions of {live['folder']} are "
                      f"still open ({', '.join(held)}); the limit is {IN_FLIGHT_CAP}. Next step: "
                      f"write this question and its default in output/{live['folder']}/"
                      f"{OWNER_PAGES[0]}, go on with the default, and register it when a place "
                      "frees up. If it cannot wait, pass --urgent \"<why>\"", open=held)


def cmd_add(p: dict, a) -> dict:
    owner = canonical_owner(a.owner)
    if not owner_file(p, owner).is_file() and owner != ORG:
        names = sorted(x.stem for x in p["workstreams"].glob("*.md"))
        raise Refusal("unknown_owner", f"no workstream file for {owner!r}; --owner is the workstream "
                                       f"that rules (one of: {', '.join(names)}) or 'org'")
    if a.cls not in CLASSES:
        raise Refusal("unknown_class", f"{a.cls!r} is not a codified class; pass --class one of: "
                                       f"{', '.join(CLASSES)}")
    checks = [("question", a.question), ("acts", a.acts), ("predict-reason", a.predict_reason)]
    checks += [(name, val) for name, val in (("why-not-answered", a.why_not_answered),
                                             ("plain", a.plain), ("urgent", a.urgent))
               if val is not None]
    for name, val in checks:
        if not val.strip():
            raise Refusal("blank_field", f"--{name} is blank")
    labels = []
    for opt in a.option:
        m = OPTION_RE.match(opt.strip())
        if not m:
            raise Refusal("bad_option", f"an option is '<label>: <text>' with a label of letters and "
                                        f"digits only (no space or hyphen), e.g. 'a: <text>', got {opt!r}")
        if m.group(1).lower() == NONE_OPTION:
            raise Refusal("reserved_option", f"{m.group(1)!r} is reserved for a ruling that "
                                             "rejects every option; use another label")
        labels.append(m.group(1))
    if len(labels) < 2:
        raise Refusal("too_few_options", "a question needs at least two options (Claim 143): pass "
                                         "--option '<label>: <text>' at least twice")
    if len(set(labels)) != len(labels):
        raise Refusal("duplicate_option", "option labels must be distinct")
    if a.predict not in labels:
        m = OPTION_RE.match(a.predict.strip())
        hint = (f"; pass the label before the colon: --predict {m.group(1)}"
                if m and m.group(1) in labels else "")
        raise Refusal("bad_prediction", f"--predict must be one of {labels}{hint}")
    usd = parse_usd(a.cls, a.usd)
    lean = lean_fields(p, a, labels)
    live = live_swarm(p)
    if live and a.plain is None and a.cls not in PLAIN_EXEMPT:
        raise Refusal("plain_required", "a question asked during a swarm needs --plain \"<the "
                                        "question in plain words, as Nick will read it>\"")

    # A corrupt queue refuses every add before anything is matched or written, the citing path
    # included (T8; Grok r1 F1: the refusal path appended cited events past a corrupt line).
    load_events(p["questions"])
    answers, warnings = prior_rulings(p, a.question)
    if answers and a.why_not_answered is None:
        refusal = Refusal(
            "already_answered",
            "already answered at " + "; ".join(f"{x['file']}:{x['line']} (topic {x['topic']})"
                                               for x in answers)
            + ". The ruling text is in `answers`. If it does not cover this question, re-run with "
              "--why-not-answered \"<why>\"; the reason is recorded.",
            answers=answers, **({"warnings": warnings} if warnings else {}))
        if not a.dry_run:
            with inbox_lock.file_lock(p["questions"]):
                for x in answers:
                    append(p["questions"], sealed({
                        "type": "cited", "id": None, "at": now(), "by": a.by, "topic": x["topic"],
                        "file": x["file"], "line": x["line"], "line_hash": sha(x["text"]),
                        "question": a.question.strip()}))
        raise refusal
    # One entry per topic, however many rows it cites (Grok r1 F2: a two-row company counted twice).
    not_answered = ({"topics": list(dict.fromkeys(x["topic"] for x in answers)),
                     "reason": a.why_not_answered.strip()} if answers else None)

    def build(events: list, preds: list) -> tuple[dict, dict]:
        for q in open_questions(events).values():
            if q["owner"] == owner and norm(q["question"]) == norm(a.question):
                raise Refusal("duplicate_question", f"{q['id']} already asks this", existing=q["id"])
        if lean["lean_shown"] is False:
            captures, _problems = read_lines(p["asks"]) if "asks" in p else ([], [])
            shown = shown_before(events, a.question, captures)
            if shown is not None:
                raise Refusal("lean_already_shown", f"{shown} asked this with a shown lean; a question "
                                                    "whose lean was shown is never re-asked blind",
                              existing=shown)
        if live and a.urgent is None:
            refuse_over_cap(events, live)
        # Ids come from BOTH files: an add interrupted between its two appends leaves a prediction
        # with no question, and its id must never be handed out again.
        used = [e["id"] for e in events if e.get("type") == "asked"] + [x.get("id") for x in preds]
        n = 1 + max([int(i[1:]) for i in used if isinstance(i, str) and re.fullmatch(r"Q\d+", i)],
                    default=0)
        q = {"type": "asked", "id": f"Q{n}", "at": now(), "by": a.by, "owner": owner,
             "class": a.cls, "kind": kind_of(a.cls, usd, a.commitment), "question": a.question.strip(),
             "options": [o.strip() for o in a.option], "acts": a.acts.strip(), "usd": usd}
        q["question_hash"] = question_hash(q)
        pred = {"id": q["id"], "at": q["at"], "option": a.predict, "reason": a.predict_reason.strip(),
                "blind": True, "question_hash": q["question_hash"]}
        q["prediction_hash"] = prediction_hash(pred)
        q.update(lean)
        if not_answered:
            q["not_answered"] = not_answered
        q.update({k: v.strip() for k, v in (("plain", a.plain), ("urgent", a.urgent))
                  if v is not None})
        return sealed(q), pred

    extra = {**({"not_answered": not_answered} if not_answered else {}),
             **({"warnings": warnings} if warnings else {})}
    if a.dry_run:
        q, _ = build(load_events(p["questions"]), load_events(p["predictions"]))
        return {"status": "ok", "dry_run": True, "question": public_view(q), **extra}
    with inbox_lock.file_lock(p["questions"]):
        q, pred = build(load_events(p["questions"]), load_events(p["predictions"]))
        append(p["predictions"], pred)          # first, so an asked event never lacks one
        append(p["questions"], q)
    return {"status": "ok", "question": public_view(q), **extra}


def capture_shown_ids(captures: list | None) -> set:
    """Question ids a chat-box capture SHOWED a lean for, at any time: a sealed, unedited ask row
    with an answer and a shown lean, about one question (primary_qid), as seen_stamps reads it."""
    out = set()
    for c in captures or []:
        if (isinstance(c, dict) and c.get("type") == "ask" and c.get("answer") is not None
                and c.get("shown_lean") and record_hash(c) == c.get("record_hash")):
            qid = primary_qid(c)
            if qid is not None:
                out.add(qid)
    return out


def lean_was_shown(e: dict, via_box: set) -> bool:
    """Whether an asked event's lean may have reached the owner. Fails closed (Grok r1 F2): a lean
    or lean_label stored, or an edited record, counts as shown, so a hand-flipped stamp never opens
    a blind re-ask."""
    return (e.get("lean_shown") is True or e.get("id") in via_box
            or e.get("lean") is not None or e.get("lean_label") is not None
            or record_hash(e) != e.get("record_hash"))


def shown_before(events: list, question: str, captures: list | None = None):
    """The id of an asked event, open or resolved, under any owner (Fable r1 F1), with the same
    question under norm() whose lean was shown (lean_was_shown), else None; the first such event
    wins. Captures are the chat-box rows (capture_shown_ids)."""
    via_box = capture_shown_ids(captures)
    for e in events:
        if (e.get("type") == "asked" and norm(e.get("question") or "") == norm(question)
                and lean_was_shown(e, via_box)):
            return e.get("id")
    return None


def lean_fields(p: dict, a, labels: list) -> dict:
    """The fields rule 8 requires on every new question: the data lines it rests on (each must
    exist in the main checkout), what happens if Nick does nothing, and the group (time-bound
    needs a date; no other group takes one), plus the lean (an option label and why) when one is
    given. A question is blind by default (2026-12-03, the org's 07:45 note and G2 in
    orchestration.md): with no --lean it stores no lean and lean_shown False, on any class; --lean
    is the only way to store a shown lean. A class in BLIND_CLASSES, or any class with --blind,
    refuses a lean, so a shown lean can never be stored on a question asked as blind. A blank
    --lean is refused, never read as blind. The other fields are context and stay."""
    if (a.cls in BLIND_CLASSES or getattr(a, "blind", False)) and a.lean is not None:
        why = "BLIND_CLASSES" if a.cls in BLIND_CLASSES else "--blind"
        raise Refusal("lean_on_blind_class", f"{a.cls} is asked blind here ({why}): drop --lean")
    blind = a.lean is None   # blind by default (2026-12-03): only --lean makes a question shown
    for name, val in (("lean", a.lean), ("if-nothing", a.if_nothing)):
        if val is not None and not val.strip():
            raise Refusal("blank_field", f"--{name} is blank")
    m = None
    if not blind:
        m = OPTION_RE.match(a.lean.strip())
        if not m or m.group(1) not in labels:
            raise Refusal("bad_lean", f"--lean is '<option label>: <why>' with a label in {labels}, "
                                      f"got {a.lean!r}")
    rests = []
    for cite in a.rests_on:
        cite = cite.strip()
        rm = REST_RE.match(cite)
        rel = Path(rm.group(1)) if rm else None
        if not rm or rel.is_absolute() or ".." in rel.parts:
            raise Refusal("bad_rests_on", f"--rests-on is '<repo-relative path>:<line>', e.g. "
                                          f"data/goals.md:12, one per flag; a finding id or prose goes "
                                          f"in --predict-reason; got {cite!r}")
        main = p["main"].resolve()
        f = (main / rel).resolve()                 # follows symlinks: the TARGET must be inside
        if not f.is_relative_to(main):
            raise Refusal("bad_rests_on", f"{cite}: resolves outside the main checkout")
        n = int(rm.group(2))
        try:
            lines = f.read_text(encoding="utf-8").splitlines() if f.is_file() else []
        except UnicodeDecodeError:
            raise Refusal("rests_on_unreadable", f"{cite}: not a UTF-8 text file") from None
        if not f.is_file():
            raise Refusal("rests_on_missing", f"{cite}: no such file in the main checkout")
        if len(lines) < n:
            raise Refusal("rests_on_missing", f"{cite}: no such line in the main checkout (the file "
                                              f"ends at line {len(lines)})")
        rests.append(cite)
    by_date = None
    if a.group == "time-bound":
        if not a.by_date:
            raise Refusal("by_date_required", "a time-bound question needs --by-date YYYY-MM-DD")
        try:
            by_date = datetime.strptime(a.by_date, "%Y-%m-%d").date().isoformat()
        except ValueError:
            raise Refusal("bad_by_date", f"--by-date is YYYY-MM-DD, got {a.by_date!r}") from None
    elif a.by_date:
        raise Refusal("by_date_not_time_bound", f"--by-date is only for --group time-bound, not {a.group}")
    return {"lean": None if blind else a.lean.strip(), "lean_label": None if blind else m.group(1),
            "lean_shown": not blind,
            "rests_on": rests, "if_nothing": a.if_nothing.strip(), "group": a.group,
            "by_date": by_date}


def listing(p: dict) -> tuple[list, str]:
    """The open questions as list, takeover and the morning page show them: each in asked_view, so
    the lean is withheld until the first pick (Q54), with its route (routing)."""
    events = load_events(p["questions"])
    to, status = routing(p)
    picked = picked_ids(events)
    return [dict(asked_view(q, q["id"] in picked), route=to(q["owner"]))
            for q in open_questions(events).values()], status


def cmd_list(p: dict, a) -> None:
    every, source = listing(p)
    qs = [q for q in every if not a.owner or q["owner"] == canonical_owner(a.owner)]
    if a.json:
        emit({"status": "ok", "routing": source, "open": qs})
        return
    qs.sort(key=lambda q: not q["route"].startswith("UNROUTED"))
    for q in qs:
        where = (q["route"] if q["route"].startswith("UNROUTED")
                 else f"answer in {q['route']}'s window" + (f" only (big: {q['class']})"
                                                            if q["kind"] == "big" else ""))
        print(f"{q['id']} [{q['class']}] {q['question']} -> {where}")
        if q["plain"]:
            print(f"    plain: {q['plain']}")
        for opt in q["options"]:
            print(f"    {opt}")
    print(f"routing: {source}")
    report(f"open questions in {QUESTIONS_REL.as_posix()}", population=len(every), included=len(qs),
           excluded={f"owner is not {a.owner}": len(every) - len(qs)} if a.owner else {})


def find_ruling(p: dict, q: dict, line_no: int | None = None) -> dict:
    f = owner_file(p, q["owner"])
    lines = f.read_text(encoding="utf-8").splitlines() if f.is_file() else []
    hits = [(n, l) for n, l in enumerate(lines, 1) if l.startswith(f"RULING {q['id']} |")]
    if not hits:
        raise Refusal("no_ruling", f"no 'RULING {q['id']} |' line in {f}; write it there first as "
                                   f"'RULING {q['id']} | option: <label> | reason: <why> | window: "
                                   f"<session>'")
    if line_no is not None:
        # --ruling-line N picks one of several RULING lines for this id (Q121 has two); a line
        # that is not a well-formed RULING for this id is refused below or here.
        hits = [(n, l) for n, l in hits if n == line_no]
        if not hits:
            raise Refusal("bad_ruling_line", f"{f}:{line_no} is not a 'RULING {q['id']} |' line")
    if len(hits) > 1:
        lines_at = ", ".join(str(n) for n, _ in hits)
        raise Refusal("ambiguous_ruling", f"{len(hits)} 'RULING {q['id']}' lines in {f} (lines "
                                          f"{lines_at}); pass --ruling-line N for the one that "
                                          "rules")
    n, line = hits[0]
    m = RULING_RE.match(line)
    labels = [OPTION_RE.match(o).group(1) for o in q["options"]]
    if not m or m.group(2) not in [*labels, NONE_OPTION] or not m.group(3) or not m.group(4):
        raise Refusal("bad_ruling", f"{f}:{n} needs 'RULING {q['id']} | option: <one of {labels}, "
                                    f"or {NONE_OPTION}> | reason: <why> | window: <session>'")
    # Stored relative to the main checkout, so `check` reads the same file from any checkout.
    return {"file": f.relative_to(p["main"]).as_posix(), "line": n, "line_hash": sha(line), "option": m.group(2),
            "reason": m.group(3), "window": m.group(4)}


def ruling_file(p: dict, e: dict) -> Path:
    """The workstream file a resolved event's RULING line lives in, refused unless it resolves
    under the MAIN checkout's data/workstreams/: an absolute path, a `..` or a symlink out would
    otherwise supply the line from a worktree or anywhere else (round-grant r1 F2)."""
    rel = Path(e["file"])
    f = org_file(p) if rel.as_posix() in ORG_FILE_RELS else p["main"] / rel
    # org_file: a sealed event names the file it read; the rename moved it.
    if rel.is_absolute() or not f.resolve().is_relative_to(p["workstreams"].resolve()):
        raise Refusal("ruling_outside", f"{e['file']} resolves outside {p['workstreams']}")
    return f


def intact_ruling_line(p: dict, e: dict) -> str | None:
    """The `RULING <id> |` line a resolved event sealed, if it still hashes to its line_hash;
    None when it changed or is missing. Found by prefix and hash, not by `line`: rows are
    inserted above it in the org file. One rule, shared by `check` and land_branch's
    round-cap grant."""
    f = ruling_file(p, e)
    lines = f.read_text(encoding="utf-8").splitlines() if f.is_file() else []
    return next((l for l in lines
                 if l.startswith(f"RULING {e['id']} |") and sha(l) == e.get("line_hash")), None)


def find_prediction(p: dict, q: dict) -> dict:
    mine = [x for x in load_events(p["predictions"]) if x.get("id") == q["id"]]
    if not mine:
        raise Refusal("prediction_missing", f"{q['id']}: no prediction recorded")
    if len(mine) > 1:
        raise Refusal("prediction_duplicate", f"{q['id']}: {len(mine)} predictions recorded; run `check`")
    if prediction_hash(mine[0]) != q.get("prediction_hash"):
        raise Refusal("prediction_changed", f"{q['id']}: the prediction changed after it was made")
    return mine[0]


def open_question(events: list, qid: str) -> dict:
    """The open asked event for `qid`, checked unedited, or a refusal naming why not."""
    asked = {e["id"]: e for e in events if e.get("type") == "asked"}
    if qid not in asked:
        raise Refusal("unknown_question", f"no question {qid}")
    q = open_questions(events).get(qid)
    if q is None:
        raise Refusal("already_resolved", f"{qid} is already resolved")
    if not question_sealed(q):
        raise Refusal("question_changed", f"{qid} was edited after it was asked")
    if not record_sealed(q):
        # The lean_shown stamp is copied onto the resolved event; copying a hand-edited one
        # would seal a false blind stamp for R1 (Codex r1 F1, Build M).
        raise Refusal("question_record_edited", f"{qid}'s asked event was edited outside the tool")
    return q


def labels_of(q: dict) -> list:
    return [OPTION_RE.match(o).group(1) for o in q["options"]]


def show_view(q: dict) -> dict:
    """The question as Nick sees it BEFORE his first pick: no lean, no data it rests on."""
    return {k: v for k, v in public_view(q).items() if k not in SHOW_HIDDEN}


def cmd_show(p: dict, a) -> dict:
    events = load_events(p["questions"])
    q = open_question(events, a.id)
    picked = a.id in picked_ids(events)
    return {"status": "ok", "question": asked_view(q, picked), "route": routing(p)[0](q["owner"]),
            "next": ("the first pick is recorded; the lean is shown" if picked else
                     f"record Nick's first pick with `pick {a.id} <label|{NONE_OPTION}> --window "
                     "<session>`; the lean prints after it")}


def find_pick(events: list, qid: str):
    picks = [e for e in events if e.get("type") == "picked" and e.get("id") == qid]
    if not picks:
        return None
    if record_hash(picks[0]) != picks[0].get("record_hash"):
        raise Refusal("pick_record_edited", f"{qid}'s picked event was edited outside the tool")
    return picks[0]


def cmd_pick(p: dict, a) -> dict:
    if not (a.window or "").strip():
        raise Refusal("blank_field", "--window is blank")
    with inbox_lock.file_lock(p["questions"]):
        events = load_events(p["questions"])
        q = open_question(events, a.id)
        if find_pick(events, a.id) is not None:
            raise Refusal("already_picked", f"{a.id} already has a first pick; only the first counts")
        if a.label not in [*labels_of(q), NONE_OPTION]:
            raise Refusal("bad_pick", f"a pick is one of {labels_of(q)} or {NONE_OPTION}, got {a.label!r}")
        append(p["questions"], sealed({"type": "picked", "id": a.id, "at": now(),
                                       "option": a.label, "window": a.window.strip(),
                                       "unseen": bool(a.unseen)}))
    lean_label = q.get("lean_label")
    return {"status": "ok", "id": a.id, "pick": a.label, "lean": q.get("lean"),
            "lean_label": lean_label, "rests_on": q.get("rests_on"),
            "matches_lean": None if lean_label is None else a.label == lean_label}


def next_item_text(q: dict, ruling: dict, intended: str) -> tuple[str, str]:
    """(action, done_when) for the next item a ruling creates, from the question's own record."""
    qid = q["id"]
    if ruling["option"] == NONE_OPTION:
        action = (f"{qid} ruled none of the options ({ruling['reason']}); redesign from the ruling "
                  f"before acting. The question's acts were: {q['acts']}")
    else:
        chosen = next(o for o in q["options"] if OPTION_RE.match(o).group(1) == ruling["option"])
        action = f"{qid} ruled {chosen} ({ruling['reason']}). Act: {q['acts']}"
    done_when = (f"a dated section in {intended} reports {qid}'s ruling carried out, "
                 f"or a new question supersedes {qid}")
    return action, done_when


def write_next_item(p: dict, q: dict, ruling: dict) -> dict:
    """Append the ruling's next item to the question's OWN workstream file, whatever the route
    (22 of 46 resolutions were UNROUTED on 2026-11-28). Org 9f condition: a refusal must not
    lose the work, so it falls back to the organizer's file naming the intended file and the
    refusal, then to a dated section there, then to the printed item (status unwritten)."""
    import workstream_write as ww                          # lazy: only resolve writes items
    main = p["main"].resolve()
    target = owner_file(p, q["owner"])
    intended = target.resolve().relative_to(main).as_posix() if target.exists() else \
        (p["workstreams"] / f"{q['owner']}.md").relative_to(p["main"]).as_posix()
    action, done_when = next_item_text(q, ruling, intended)
    rec = {"intended": intended, "action": action, "done_when": done_when, "refusal": None}
    # A lock held by another writer is not a refusal of the file: retry once before falling
    # back, or a 30 s contention misfiles the item into the org file for good (Fable r2 3.F7).
    for attempt in (1, 2):
        try:
            ww.add_next(target, action, done_when)
            # A cleared transient error is not a refusal of the file (Fable r3 F2).
            return dict(rec, status="written", file=intended, refusal=None)
        except ww.WriteError as e:
            rec["refusal"] = e.code
            if e.code not in TRANSIENT_WRITE or attempt == 2:
                break
    refusals = [rec["refusal"]]
    try:
        org = org_file(p)
    except Refusal as r:                    # both org files exist: no single fallback file
        return dict(rec, status="unwritten", file=None, refusals=refusals + [r.code])
    org_rel = org.resolve().relative_to(main).as_posix() if org.exists() else None
    fb_action = f"[for {intended}: add_next refused {rec['refusal']}] {action}"
    if org.resolve() != target.resolve():       # the org file's add_next already refused above
        try:
            ww.add_next(org, fb_action, done_when)
            return dict(rec, status="fallback", file=org_rel, action=fb_action)
        except ww.WriteError as e:
            refusals.append(e.code)
    # A dated section in the org file, for every owner, the org included (Grok r1 F2).
    body = (f"- next item for {intended} (refused: {', '.join(refusals)})\n"
            f"- action: {action}\n- done when: {done_when}")
    try:
        ww.add_section(org, f"{q['id']} ruling: next item for {intended}", body)
        return dict(rec, status="fallback-section", file=org_rel)
    except ww.WriteError as e:
        refusals.append(e.code)
    return dict(rec, status="unwritten", file=None, refusals=refusals)


def rule_candidates(events: list) -> list:
    """Every rule candidate, in file order: a resolved event carrying a why (a correction or new
    direction since S6), with its question's owner and class, whether a candidate-closed event
    names it, and where the rule went."""
    asked = {e["id"]: e for e in events if e.get("type") == "asked"}
    closed = {e["id"]: e.get("to") for e in events if e.get("type") == "candidate-closed"}
    # The close kind sits next to `to` (swarm-120626c S1, RULING Q122): written only by a sealed
    # candidate-outcome event; close-candidate now requires one, and a close from before that
    # rule has none and reads as unclassified, never as promoted (learning_ledger.read_rulings).
    # An event whose seal does not verify is not counted.
    kinds = {e["id"]: e.get("close_kind") for e in events
             if e.get("type") == "candidate-outcome" and record_hash(e) == e.get("record_hash")}
    return [{"id": e["id"], "at": e.get("at"), "why": e["why"], "option": e.get("option"),
             "predicted": e.get("predicted"), "outcome": e.get("outcome"),
             "owner": asked.get(e["id"], {}).get("owner"), "class": asked.get(e["id"], {}).get("class"),
             "closed": e["id"] in closed, "to": closed.get(e["id"]),
             "close_kind": kinds.get(e["id"])}
            for e in events if e.get("type") == "resolved" and e.get("why")]


def _close_outcome_event(p: dict, qid: str, to: str, kind: str) -> dict:
    """The sealed candidate-outcome event for a close of kind `kind` going to `to`, after
    learning_ledger.close_defects accepts it (the one closure contract); Refusal otherwise."""
    import learning_ledger as ll   # lazy: learning_ledger imports this module lazily too
    import memory_write
    if kind not in ll.RULINGS_CLOSE_KINDS:
        raise Refusal("bad_close_kind", f"--close-kind {kind!r} is not one of "
                                        f"{'|'.join(ll.RULINGS_CLOSE_KINDS)}")
    why = ll.close_defects("rulings", kind, {"detail": to}, repo_root=p["main"],
                           memory_dir=memory_write.default_memory_dir())
    if why:
        raise Refusal("close_contract", f"{qid} close {kind} to {to!r}: " + "; ".join(why))
    return sealed({"type": "candidate-outcome", "id": qid, "at": now(), "close_kind": kind})


def cmd_close_candidate(p: dict, a) -> dict:
    if not (a.to or "").strip():
        raise Refusal("blank_field", "--to is blank")
    if not a.close_kind:   # every close goes through the contract (Grok 2576.F2)
        raise Refusal("missing_close_kind",
                      f"close-candidate needs --close-kind; the form is: close-candidate {a.id} "
                      f"--to <where the rule went> --close-kind "
                      f"{{{'|'.join(_rulings_close_kinds())}}}")
    with inbox_lock.file_lock(p["questions"]):
        cands = [c for c in rule_candidates(load_events(p["questions"])) if c["id"] == a.id]
        if not cands:
            raise Refusal("no_candidate", f"no rule candidate for {a.id}")
        if cands[0]["closed"]:
            raise Refusal("candidate_already_closed", f"{a.id}'s candidate went to {cands[0]['to']}")
        outcome = _close_outcome_event(p, a.id, a.to.strip(), a.close_kind)
        ev = sealed({"type": "candidate-closed", "id": a.id, "at": now(), "to": a.to.strip()})
        append(p["questions"], ev)
        append(p["questions"], outcome)
    return {"status": "ok", "id": a.id, "to": ev["to"], "close_kind": outcome["close_kind"]}


def _rulings_close_kinds() -> tuple:
    import learning_ledger as ll   # lazy: learning_ledger imports this module lazily too
    return tuple(ll.RULINGS_CLOSE_KINDS)


def cmd_set_close_outcome(p: dict, a) -> dict:
    """Record the close kind of a closed rule candidate: the one place a close kind is written
    (RULING Q122). Refuses a candidate with no close, a second close kind, and a close the
    contract refuses."""
    with inbox_lock.file_lock(p["questions"]):
        cands = [c for c in rule_candidates(load_events(p["questions"])) if c["id"] == a.id]
        if not cands:
            raise Refusal("no_candidate", f"no rule candidate for {a.id}")
        if not cands[0]["closed"]:
            raise Refusal("no_close", f"{a.id}'s candidate has no close; run close-candidate "
                                      f"{a.id} --to <where the rule went> --close-kind KIND")
        if cands[0]["close_kind"]:
            raise Refusal("close_kind_already_set",
                          f"{a.id} already closed as {cands[0]['close_kind']}")
        ev = _close_outcome_event(p, a.id, cands[0]["to"], a.close_kind)
        append(p["questions"], ev)
    return {"status": "ok", "id": a.id, "to": cands[0]["to"], "close_kind": ev["close_kind"]}


def check_why(why, outcome: str):
    if why is not None and ("\n" in why or "\r" in why):
        raise Refusal("bad_why", "--why is one line")
    if outcome in CORRECTING:
        if why is None or not why.strip():
            raise Refusal("why_required", f"a {outcome} needs --why \"<one line>\": the why becomes "
                                          "a rule candidate")
        return why.strip()
    if why is not None:
        raise Refusal("why_on_agreement", f"--why files a rule candidate only on a correction; "
                                          f"this ruling is {outcome}")
    return None


def ruling_to_write(p: dict, q: dict, a) -> dict | None:
    """The ruling given on the command line, checked in full before anything is written; None
    when none was given (resolve then reads the line already in the workstream file)."""
    given = (a.option, a.reason, a.window)
    if given == (None, None, None):
        return None
    if None in given or a.topic or a.ruling_line is not None:
        raise Refusal("ruling_flags", "--option, --reason and --window go together, and not with "
                                      "--topic (use topic-add after) or --ruling-line")
    option, reason, window = (x.strip() for x in given)
    line = f"RULING {q['id']} | option: {option} | reason: {reason} | window: {window}"
    labels = [OPTION_RE.match(o).group(1) for o in q["options"]]
    m = RULING_RE.match(line)
    # Read back as find_ruling will: a newline or a field mark inside a value changes the groups.
    if (len(line.splitlines()) != 1 or not reason or not window or "| window:" in window
            or option not in [*labels, NONE_OPTION]
            or not m or m.groups() != (q["id"], option, reason, window)):
        raise Refusal("bad_ruling", f"--option is one of {labels} or {NONE_OPTION}; --reason and "
                                    "--window are one non-empty line each, with no '| window:'")
    f = owner_file(p, q["owner"])
    lines = f.read_text(encoding="utf-8").splitlines() if f.is_file() else []
    if any(l.startswith(f"RULING {q['id']} |") for l in lines):
        raise Refusal("ruling_exists", f"{f} already has a 'RULING {q['id']} |' line; run resolve "
                                       "without --option, --reason and --window to record it")
    return {"option": option, "reason": reason, "window": window, "text": line}


def recorded_next_item(events: list, q: dict, ruling: dict) -> dict | None:
    """The next item an earlier resolve of this same ruling wrote before its RULING line was
    refused, so a rerun does not write a second one."""
    return next((e["next_item"] for e in reversed(events) if e.get("type") == "next-item"
                 and (e.get("id"), e.get("option"), e.get("reason"))
                 == (q["id"], ruling["option"], ruling["reason"])), None)


def write_ruling(p: dict, q: dict, ruling: dict, nxt: dict, recorded: bool) -> dict:
    """Append the RULING line through workstream_write and read it back as find_ruling does.
    Called after the next item: add_section refuses a file with no next item dated today."""
    import workstream_write as ww
    try:
        ww.add_section(owner_file(p, q["owner"]), f"{q['id']} ruled {ruling['option']}",
                       ruling["text"])
    except ww.WriteError as e:
        if not recorded and nxt["status"] != "unwritten":
            append(p["questions"], sealed({"type": "next-item", "id": q["id"], "at": now(),
                                           "option": ruling["option"], "reason": ruling["reason"],
                                           "next_item": nxt}))
        raise Refusal("ruling_not_written", f"the RULING line was refused ({e.code}: {e}); "
                                            f"{q['id']} is still open. Run the same resolve again "
                                            "once that is cleared; its next item is not repeated"
                      ) from None
    return find_ruling(p, q)


def cmd_resolve(p: dict, a) -> dict:
    if a.pattern and not a.topic:
        raise Refusal("pattern_without_topic", "--pattern on resolve needs --topic")
    with inbox_lock.file_lock(p["questions"]):
        events = load_events(p["questions"])
        q = open_question(events, a.id)
        to_write = ruling_to_write(p, q, a)
        ruling = to_write or find_ruling(p, q, a.ruling_line)
        pred = find_prediction(p, q)
        pick = find_pick(events, a.id)
        if ruling["option"] == NONE_OPTION or ruling["option"] != pred["option"]:
            if a.same_reason or a.new_reason:
                raise Refusal("reason_flag_on_correction", "a different option is a correction: drop "
                                                           "--same-reason and --new-reason (they "
                                                           "compare reasons on the same option only)")
            outcome = "new-direction" if ruling["option"] == NONE_OPTION else "correction"
        elif a.same_reason:
            outcome = "agree"
        elif a.new_reason:
            outcome = "amendment"
        else:
            raise Refusal("reason_comparison_required",
                          "same option as predicted: pass --same-reason or --new-reason (D6)")
        why = check_why(a.why, outcome)
        topic = None
        if a.topic:                              # validated in full before the resolved event,
                                                 # so a bad topic refuses with nothing written
            anchor = f"RULING {a.id} |"
            with inbox_lock.file_lock(p["topics"]):
                topic = topic_event(p, a.topic, a.pattern, ruling["file"], anchor, "resolve",
                                    False, curated_topics(p))
        first_pick = pick["option"] if pick else None
        recorded = recorded_next_item(events, q, ruling)
        nxt = recorded or write_next_item(p, q, ruling)   # before the resolved event: docstring
        if to_write:
            ruling = write_ruling(p, q, ruling, nxt, recorded is not None)
        payload = approval_payload(q, ruling)
        # The window is what the ruling line says; it is recorded beside the route the Owner row
        # gave at that moment, never checked against it: a typed session name is not evidence.
        append(p["questions"], sealed({
            "type": "resolved", "id": a.id, "at": now(), "option": ruling["option"],
            "reason": ruling["reason"], "window": ruling["window"], "route_at_resolve": routing(p)[0](q["owner"]),
            "file": ruling["file"], "line": ruling["line"], "line_hash": ruling["line_hash"],
            "outcome": outcome, "lean_shown": q.get("lean_shown") is True,
            "lean_label": q.get("lean_label"),
            "first_pick": first_pick,
            "first_pick_outcome": (None if pick is None
                                   else "agree" if first_pick == pred["option"] else "correction"),
            "why": why, "predicted": pred["option"] if why is not None else None,
            "next_item": nxt,
            "approval": "none", "payload_hash": sha(payload), "signature": None}))
        if topic:
            with inbox_lock.file_lock(p["topics"]):
                append(p["topics"], topic)
    note = (f"routed only, not an approval: act only under the existing gate ({q['class']})"
            if q["kind"] == "big" else "design call recorded")
    out = {"status": "ok", "summary": f"{a.id} resolved: {note}", "question": public_view(q),
           "ruling": ruling, "prediction": {"option": pred["option"], "reason": pred["reason"]},
           "outcome": outcome, "lean_shown": q.get("lean_shown") is True, "approval": "none",
           "first_pick": first_pick, "next_item": nxt}
    if why is not None:
        out["rule_candidate"] = {"id": a.id, "why": why}
    if topic:
        out["topic"] = {"key": topic["key"], "file": topic["file"], "line": topic["line_at_add"],
                        "patterns": topic["patterns"]}
    return out


def newest_brief(p: dict) -> tuple:
    """(folder name, organizer, end) of the swarm brief whose 'Ends at' is the latest, or None.
    A folder name (MMDDYY) does not sort by date across a year end. launch_swarm reads both
    lines, and brief_write keeps the Organizer line current on a handover. A brief with no
    readable end is not counted."""
    import launch_swarm                                    # lazy: only takeover reads briefs
    import swarm_events
    found = []
    for f in sorted((p["main"] / "output").glob("swarm-*/brief.md")):
        text = f.read_text(encoding="utf-8")
        end, _ = launch_swarm.brief_end(text)
        if end is not None:
            found.append((f.parent.name, launch_swarm.parse_brief(text).org,
                          swarm_events.parse_end(end)))
    return max(found, key=lambda x: x[2]) if found else None


def cmd_takeover(p: dict, a) -> dict:
    brief = newest_brief(p)
    if brief is None:
        raise Refusal("no_brief", "no output/swarm-*/brief.md has a readable 'Ends at' line, so no "
                                  "brief names the organizer")
    if a.org != brief[1]:
        raise Refusal("brief_disagrees", f"the newest brief, output/{brief[0]}/brief.md, names "
                                         f"{brief[1]!r} as Organizer, not {a.org!r}; change it with "
                                         "brief_write.py first")
    qs, _ = listing(p)                     # refuses a corrupt queue before anything is written
    append(p["questions"], sealed({"type": "takeover", "id": None, "at": now(), "org": a.org}))
    return {"status": "ok", "org": a.org,
            "org_questions": [q for q in qs if q["owner"] == ORG],
            "unrouted": [q for q in qs if q["route"].startswith("UNROUTED")]}


QID_RE = re.compile(r"\bQ(\d+)\b")
LEADING_QID_RE = re.compile(r"^\s*(Q\d+)\s*:")


def primary_qid(c: dict):
    """The one question a capture is about: the only Q id in its header, else a leading "Qn:" in
    its text, else its only Q id. A capture citing another question ("Q51: ... (see Q23)") is
    still Q51's (Grok r1 F2); anything else ambiguous is None."""
    head = sorted(set(QID_RE.findall(c.get("header") or "")))
    if len(head) == 1:
        return f"Q{head[0]}"
    m = LEADING_QID_RE.match(c.get("question") or "")
    if m:
        return m.group(1)
    qids = c.get("qids") or []
    return qids[0] if len(qids) == 1 else None


def _instant(at):
    """An ISO time as an aware datetime, or None. Queue events say "+00:00", transcripts ".000Z";
    compared as strings the same second sorts wrong (Grok r1 F3)."""
    try:
        d = datetime.fromisoformat(str(at).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def usable_captures(events: list, captures: list | None):
    """(question id, instant, capture) for each capture the ladder may use: a sealed, unedited ask
    row with an answer, about one resolved question (primary_qid), timed at or before its resolve."""
    done = {e["id"]: _instant(e.get("at")) for e in events if e.get("type") == "resolved"}
    for c in captures or []:
        if not isinstance(c, dict) or c.get("type") != "ask" or c.get("answer") is None:
            continue
        if record_hash(c) != c.get("record_hash"):
            continue
        qid, at = primary_qid(c), _instant(c.get("at"))
        if qid not in done or at is None or done[qid] is None or at > done[qid]:
            continue
        yield qid, at, c


def seen_stamps(events: list, captures: list | None) -> dict:
    """{question id: "shown" | "bare"} from chat-box captures (S16 P2, tools/ask_capture.py).
    "shown": some capture of that question SHOWED a lean, at any time up to its resolve (asking
    before filing is common: Fable r1 F2); it upgrades the ruling to shown. "bare": the only
    usable captures, between filing and resolve, showed none. Bare is NOT proof the owner was blind
    (the chat box can show a lean without a marker), so ladder() counts it and never lets it move
    a rung; a recorded first pick is the blind evidence (Q54)."""
    filed = {e["id"]: _instant(e.get("at")) for e in events if e.get("type") == "asked"}
    out = {}
    for qid, at, c in usable_captures(events, captures):
        if c.get("shown_lean"):
            out[qid] = "shown"
        elif filed.get(qid) is not None and at >= filed[qid]:
            out.setdefault(qid, "bare")
    return out


_LEAN_MARK_RE = re.compile(r"\s*\([^()]*\b(?:recommended|lean)\)", re.I)
_LEAD_QID_RE = re.compile(r"^\s*Q\d+\s*[:.-]\s*")


def _norm_text(text) -> str:
    return norm(_LEAN_MARK_RE.sub("", _LEAD_QID_RE.sub("", str(text or ""))))


def _option_keys(options) -> set:
    """Each option both whole ("a: owner row") and as its text ("owner row"), lean marks removed."""
    keys = set()
    for o in options or []:
        t = _norm_text(o)
        keys.add(t)
        m = OPTION_RE.match(str(o))
        if m:
            keys.add(_norm_text(m.group(2)))
    return keys


def untied_capture_matches(c: dict, q: dict) -> bool:
    """Whether a capture with no Q id is the same question as asked event `q` (Fable r1 F1, P0):
    the same question text, or the same option set (two or more options, every displayed label
    one of q's options, whole or as its text). Asking in the chat box before `add` allocates an id
    is common, so without this tie a pick made after a shown lean counted blind."""
    if _norm_text(c.get("question")) and _norm_text(c.get("question")) == _norm_text(q.get("question")):
        return True
    labels = [_norm_text(l) for l in c.get("options") or []]
    keys = _option_keys(q.get("options"))
    return len(labels) >= 2 and len(labels) == len(q.get("options") or []) and all(
        l in keys for l in labels)


def first_shown_capture(events: list, captures: list | None) -> dict:
    """{question id: the earliest instant a capture SHOWED that question's lean}: usable captures
    tied by Q id, plus sealed captures with no Q id tied by untied_capture_matches. Used only to
    decide whether a first pick was blind (blind_pick); seen_stamps keeps the Q-id tie alone."""
    out = {}
    for qid, at, c in usable_captures(events, captures):
        if c.get("shown_lean") and (qid not in out or at < out[qid]):
            out[qid] = at
    asked = [e for e in events if e.get("type") == "asked"]
    for c in captures or []:
        if (not isinstance(c, dict) or c.get("type") != "ask" or not c.get("shown_lean")
                or primary_qid(c) is not None or record_hash(c) != c.get("record_hash")):
            continue
        at = _instant(c.get("at"))
        if at is None:
            continue
        for q in asked:
            if untied_capture_matches(c, q) and (q["id"] not in out or at < out[q["id"]]):
                out[q["id"]] = at
    return out


def blind_pick(e: dict, pick_at: dict, shown_at: dict, unseen: dict) -> bool:
    """Whether a resolved event's first pick counts as a blind item (Q54). It needs: a first pick
    scored agree or correction; a sealed picked event carrying the recording session's --unseen
    attestation that nothing about the question was shown to the owner before the pick (Fable r2
    F1, P0: a paraphrased chat-box ask before `add` cannot be tied to its question by any text
    match, so blindness is attested, never inferred; no picked event means no attestation); and
    no tied chat-box capture that showed the lean at or before the pick (the backstop)."""
    if e.get("first_pick") is None or e.get("first_pick_outcome") not in ("agree", "correction"):
        return False
    picked = pick_at.get(e["id"])
    if picked is None or not unseen.get(e["id"]):
        return False
    shown = shown_at.get(e["id"])
    return shown is None or picked < shown


def queue_ladder(p: dict, events: list, now: datetime | None = None) -> dict:
    """ladder() over the queue with the main checkout's capture ledger: the one call `check` and
    the morning page make, so the two never disagree. A missing ledger is the old ladder; an
    unreadable line in it is skipped (the capture is evidence for a stamp, never a gate)."""
    captures, _problems = read_lines(p["asks"]) if "asks" in p else ([], [])
    return ladder(events, now, captures=captures)


def asks_problems(p: dict) -> list:
    """Unreadable or edited capture rows, for `check` to list apart (Fable r1 F6): a skipped row
    silently changes a stamp, but it is evidence, not the queue, so it never fails `check`."""
    if "asks" not in p:
        return []
    rows, problems = read_lines(p["asks"])
    return problems + [f"asks row {str(r.get('key', '?'))[:12]}: edited outside the tool"
                       for r in rows if record_hash(r) != r.get("record_hash")]


def ladder(events: list, now: datetime | None = None, captures: list | None = None,
           shown_correction_demotes: bool | None = None) -> dict:
    """THE trust-ladder count, per class: the one function `check` and the morning page read.
    Rules from the rulings only (output/codify-ui-102726/03-plan.md, closed 2026-10-28):
      D2: a class climbs R1 -> R2 on 20 held-out items with zero corrections; under 20 stays R1.
          Held-out = blind: the resolved event's lean_shown is not True (rows asked before the
          lean field existed count, decision_write's own definition).
      D1: one correction drops the class one rung, "not to R0", so R1 is the floor; a rung is
          restored by the same 20; a lapse (30 days without a fresh sample) is reported, and
          "bites only from R3, since R1 and R2 never act alone", so it does not move R1/R2.
      D6: only a correction (a different option) counts; an amendment counts toward the 20.
    A SAMPLE is D2's 20 held-out items: last_sample_at is when the latest block of 20 blind
    non-corrections since the last correction completed (20th, 40th, ...), never the date of a
    single ruling, so fewer than 20 new rulings cannot postpone a lapse (Codex r1 1331.F1). A
    correction voids it until 20 more. last_ruling_at is the latest blind ruling, for display;
    last_shown_ruling_at is the latest shown-lean one (org 9f, 11-28: the 21 shown-lean rulings
    of that day were invisible in last_ruling_at).
    Shown-lean rulings are counted apart and never feed the rung. A FIRST PICK feeds the rung as a
    BLIND item (Q54, Nick 2026-11-28; FIRST_PICKS_NOTE): every surface withholds an open
    question's lean until its pick, so a resolved event carrying a first pick is a blind ruling
    scored by first_pick_outcome (agree climbs, correction resets to R1), even when the resolve
    shows lean_shown True, because the pick was recorded before the lean was shown. The one
    exception is a chat-box capture that showed the lean at or before the pick (blind_pick);
    that ruling is read as before. first_picks counts every pick, first_picks_fed the ones scored
    blind. A new-direction ruling (option none) is a correction. Order is the resolve time.
    S16 P2: a capture that SHOWED the owner a lean makes the ruling shown, whatever was filed
    (shown_from_capture). A bare capture is counted (bare_first_asks, bare_first_ask_corrections)
    and changes nothing else. stamped_from_capture counts rulings with any usable capture.
    Shown corrections are always counted (shown_corrections); whether they also demote is
    SHOWN_CORRECTION_DEMOTES. Shown agreements never climb under either setting."""
    demotes = SHOWN_CORRECTION_DEMOTES if shown_correction_demotes is None else shown_correction_demotes
    seen = seen_stamps(events, captures)
    shown_at = first_shown_capture(events, captures)
    pick_at, unseen = {}, {}
    for e in events:
        if (e.get("type") == "picked" and e.get("id") not in pick_at
                and record_hash(e) == e.get("record_hash")):
            pick_at[e.get("id")] = _instant(e.get("at"))
            unseen[e.get("id")] = e.get("unseen") is True
    now = now or datetime.now(timezone.utc)
    cls_of = {e["id"]: e.get("class") for e in events if e.get("type") == "asked"}
    res = sorted((e for e in events if e.get("type") == "resolved" and e.get("id") in cls_of),
                 key=lambda e: e.get("at") or "")
    out = {}
    for e in res:
        c = out.setdefault(cls_of[e["id"]], {
            "rung": "R1", "climb_at": CLIMB_AT, "blind_rulings": 0, "shown_rulings": 0, "corrections": 0,
            "amendments": 0, "agreements_since_correction": 0, "last_sample_at": None,
            "days_since_sample": None, "lapsed": False, "last_ruling_at": None,
            "days_since_ruling": None, "first_picks": 0, "first_pick_corrections": 0,
            "first_picks_fed": 0,
            "new_directions": 0, "last_shown_ruling_at": None, "days_since_shown_ruling": None,
            "shown_corrections": 0, "stamped_from_capture": 0, "shown_from_capture": 0,
            "bare_first_asks": 0, "bare_first_ask_corrections": 0})
        outcome = e.get("outcome")
        if e.get("first_pick") is not None:
            c["first_picks"] += 1
            if e.get("first_pick_outcome") == "correction":
                c["first_pick_corrections"] += 1
        if outcome == "new-direction":          # counted shown or blind (Fable r2 3.F6)
            c["new_directions"] += 1
        stamp = seen.get(e["id"])
        if stamp is not None:
            c["stamped_from_capture"] += 1
        if stamp == "bare":
            c["bare_first_asks"] += 1
            if outcome in CORRECTING:
                c["bare_first_ask_corrections"] += 1
        if stamp == "shown" and e.get("lean_shown") is not True:
            c["shown_from_capture"] += 1
        if blind_pick(e, pick_at, shown_at, unseen):
            c["first_picks_fed"] += 1
            outcome = e["first_pick_outcome"]       # the pick is the blind measure, not the ruling
            shown = False
        else:
            shown = stamp == "shown" or e.get("lean_shown") is True
        if shown:
            c["shown_rulings"] += 1
            c["last_shown_ruling_at"] = e.get("at")
            if outcome in CORRECTING:
                c["shown_corrections"] += 1
                if demotes:
                    c["corrections"] += 1
                    c["agreements_since_correction"] = 0
                    c["last_sample_at"] = None
                    c["rung"] = "R1"
            continue
        c["blind_rulings"] += 1
        c["last_ruling_at"] = e.get("at")
        if outcome in CORRECTING:
            c["corrections"] += 1
            c["agreements_since_correction"] = 0
            c["last_sample_at"] = None
            c["rung"] = "R1"
            continue
        if outcome == "amendment":
            c["amendments"] += 1
        c["agreements_since_correction"] += 1
        if c["agreements_since_correction"] % CLIMB_AT == 0:
            c["last_sample_at"] = e.get("at")
        if c["agreements_since_correction"] >= CLIMB_AT:
            c["rung"] = "R2"
    for c in out.values():
        if c["last_ruling_at"]:
            c["days_since_ruling"] = (now - datetime.fromisoformat(c["last_ruling_at"])).days
        if c["last_shown_ruling_at"]:
            c["days_since_shown_ruling"] = (now - datetime.fromisoformat(c["last_shown_ruling_at"])).days
        if c["last_sample_at"]:
            days = (now - datetime.fromisoformat(c["last_sample_at"])).days
            c["days_since_sample"] = days
            c["lapsed"] = days > LAPSE_DAYS
    return dict(sorted(out.items()))


def resolved_ids(events: list) -> set:
    """Ids of the resolved events whose record_hash verifies: the seal check (record_hash) that
    `check` applies to every event and ladder() to picks, so a resolved event
    edited or written by hand is not counted. For a hook that must know which questions are
    truly closed."""
    return {e.get("id") for e in events
            if e.get("type") == "resolved" and record_sealed(e)}


def cmd_check(p: dict) -> tuple[dict, int]:
    org_file(p)     # the two-file split is refused up front, whatever the queue holds
    events, problems = read_lines(p["questions"])
    preds, pred_problems = read_lines(p["predictions"])
    problems += pred_problems
    by_id = {}
    for n, e in enumerate(events, 1):
        if not record_sealed(e):
            problems.append(f"event {n} ({e.get('type')} {e.get('id')}): record edited outside the tool")
        if e.get("type") == "asked":
            if e["id"] in by_id:
                problems.append(f"duplicate id {e['id']}")
            by_id[e["id"]] = e
    pred_ids = [x.get("id") for x in preds]
    for i in sorted({i for i in pred_ids if pred_ids.count(i) > 1}, key=str):
        problems.append(f"{i}: duplicate prediction")
    for i in sorted({i for i in pred_ids if i not in by_id}, key=str):
        problems.append(f"{i}: prediction with no question (an interrupted add)")
    for i, q in by_id.items():
        if not question_sealed(q):
            problems.append(f"{i}: question changed after it was asked")
        mine = [x for x in preds if x.get("id") == i]
        if not mine:
            problems.append(f"{i}: prediction missing")
        elif prediction_hash(mine[0]) != q.get("prediction_hash"):
            problems.append(f"{i}: prediction changed after it was made")
    for e in events:
        if e.get("type") != "resolved":
            continue
        try:
            f, intact = ruling_file(p, e), intact_ruling_line(p, e) is not None
        except Refusal as r:     # a path outside data/workstreams/ is reported, not a crash
            f, intact = r.message, False
        if not intact:
            problems.append(f"{e['id']}: ruling line changed or missing in {f}")
    live = live_swarm(p)
    if live:
        pages = [p["main"] / "output" / live["folder"] / name for name in OWNER_PAGES]
        named = {f"Q{n}" for f in pages if f.is_file()
                 for n in QID_RE.findall(f.read_text(encoding="utf-8"))}
        problems += [f"{q['id']}: open, and not named in {' or '.join(OWNER_PAGES)} of "
                     f"output/{live['folder']}" for q in asked_since(events, live["since"])
                     if q["id"] not in named]
    topics, topic_problems = read_lines(p["topics"])
    problems += topic_problems
    current = {}
    for n, t in enumerate(topics, 1):
        if record_hash(t) != t.get("record_hash"):
            problems.append(f"topic event {n} ({t.get('key')}): record edited outside the tool")
        current[t.get("key")] = t       # the file holds only topic events; the latest per key wins
    for key, t in current.items():
        try:
            locate(p, t["file"], t["anchor"])
        except Refusal as r:
            problems.append(f"topic {key}: anchor stale ({r.message})")
    cited = {}
    for e in events:
        if e.get("type") == "cited":
            cited[e["topic"]] = cited.get(e["topic"], 0) + 1
    promote = [{"topic": k, "citations": cited[k], "file": t["file"], "anchor": t["anchor"]}
               for k, t in sorted(current.items())
               if cited.get(k, 0) >= PROMOTE_AT and Path(t["file"]).as_posix() != GOALS_REL.as_posix()]
    overrides = {}
    for e in events:
        for k in (e.get("not_answered") or {}).get("topics", []):
            overrides[k] = overrides.get(k, 0) + 1
    # A ruling whose next item no file accepted: not a defect of the queue (the ruling is sound),
    # so it is listed apart for a session to carry, never counted as a problem.
    unwritten = [{"id": e["id"], "action": e["next_item"].get("action"),
                  "intended": e["next_item"].get("intended"),
                  "refusals": e["next_item"].get("refusals")}
                 for e in events if e.get("type") == "resolved"
                 and isinstance(e.get("next_item"), dict) and e["next_item"].get("status") == "unwritten"]
    return ({"status": "ok" if not problems else "problems", "problems": problems,
             "promote": promote, "overrides": overrides, "citations": cited,
             "unwritten_next": unwritten, "first_picks": FIRST_PICKS_NOTE,
             "rule_candidates_open": [c["id"] for c in rule_candidates(events) if not c["closed"]],
             "ladder": queue_ladder(p, events), "asks_problems": asks_problems(p)},
            (1 if problems else 0))


# ---------------------------------------------------------------- CLI
def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo-root", default=".")
    sub = ap.add_subparsers(dest="cmd", required=True)
    add = sub.add_parser("add")
    add.add_argument("--owner", required=True,
                     help="a workstream slug (a file stem in data/workstreams/) or 'org', never a "
                          "person; see the slugs with: ls data/workstreams/")
    add.add_argument("--class", dest="cls", required=True,
                     help=f"one of the codified classes: {', '.join(CLASSES)}")
    add.add_argument("--question", required=True)
    add.add_argument("--option", action="append", default=[])
    add.add_argument("--acts", required=True, help="what the owner will do with the answer")
    add.add_argument("--predict", required=True,
                     help="the organizer's option label, the label before the colon "
                          "(e.g. 'a' for --option 'a: <text>'); hidden until resolve")
    add.add_argument("--predict-reason", required=True)
    add.add_argument("--usd", default=None, help="spend only: total USD the decision commits, or 'unknown'")
    add.add_argument("--commitment", action="store_true", help="spend only: credits or a subscription")
    add.add_argument("--by", default="unknown", help="the session adding the question")
    add.add_argument("--dry-run", action="store_true")
    add.add_argument("--lean", default=None,
                     help="'<option label>: <why>', shown to Nick; without it the question is blind "
                          "(no lean stored, lean_shown false); refused with --blind or on a "
                          "BLIND_CLASSES class")
    add.add_argument("--blind", action="store_true",
                     help="ask with NO lean, any class (the class is kept); the default since "
                          "2026-12-03, kept so existing callers work; refused with --lean. Any blind "
                          "add refuses a question already asked with a shown lean")
    add.add_argument("--rests-on", action="append", required=True,
                     help="'<repo-relative path>:<line>' the lean rests on; repeatable")
    add.add_argument("--if-nothing", required=True, help="what happens if Nick does nothing")
    add.add_argument("--group", required=True, choices=GROUPS)
    add.add_argument("--by-date", default=None, help="time-bound only: YYYY-MM-DD")
    add.add_argument("--why-not-answered", default=None,
                     help="why the cited prior ruling does not cover this question (recorded)")
    add.add_argument("--plain", default=None,
                     help="the question in plain words, as Nick will read it; required while a swarm "
                          f"is live (not for class {', '.join(sorted(PLAIN_EXEMPT))})")
    add.add_argument("--urgent", default=None,
                     help="why this cannot wait; passes the limit of "
                          f"{IN_FLIGHT_CAP} open questions in a live swarm")
    ta = sub.add_parser("topic-add")
    ta.add_argument("--key", required=True)
    ta.add_argument("--pattern", action="append", default=[])
    ta.add_argument("--file", required=True, help="repo-relative file holding the ruling")
    ta.add_argument("--anchor", required=True, help="text found on exactly one line of --file")
    ta.add_argument("--replace", action="store_true")
    ta.add_argument("--by", default="unknown")
    ls = sub.add_parser("list")
    ls.add_argument("--owner", default=None)
    ls.add_argument("--json", action="store_true")
    res = sub.add_parser("resolve")
    res.add_argument("id")
    how = res.add_mutually_exclusive_group()
    how.add_argument("--same-reason", action="store_true")
    how.add_argument("--new-reason", action="store_true")
    res.add_argument("--topic", default=None, help="record a topic so the next asking is caught")
    res.add_argument("--pattern", action="append", default=[])
    for flag, what in (("--option", f"an option label, or {NONE_OPTION}"),
                       ("--reason", "why, one line"), ("--window", "the session Nick answered in")):
        res.add_argument(flag, default=None, help=f"{what}; the three together write the RULING "
                                                  "line, so none needs to be in the file first")
    res.add_argument("--ruling-line", type=int, default=None,
                     help="the line number of the RULING line that rules, when the workstream "
                          "file holds more than one for this id")
    res.add_argument("--why", default=None,
                     help="required on a correction or new direction: one line, filed as a rule candidate")
    sh = sub.add_parser("show")
    sh.add_argument("id")
    pk = sub.add_parser("pick")
    pk.add_argument("id")
    pk.add_argument("label", help=f"an option label, or {NONE_OPTION}")
    pk.add_argument("--window", required=True, help="the session Nick picked in")
    pk.add_argument("--unseen", action="store_true",
                    help="attest that nothing about this question (no lean, no paraphrase in the "
                         "chat box) was shown to Nick before this pick; without it the pick is "
                         "counted but never feeds the rung (Fable r2 F1)")
    cc = sub.add_parser("close-candidate")
    cc.add_argument("id")
    cc.add_argument("--to", required=True, help="where the rule went (a memory file, a gate, a ruling)")
    cc.add_argument("--close-kind", default=None,
                    help="skill | gate | pointer | memory | no-rule; checked by "
                         "learning_ledger.close_defects. Required: a close without one is "
                         "refused (Grok 2576.F2); set-close-outcome classes a close from before")
    so = sub.add_parser("set-close-outcome")
    so.add_argument("id")
    so.add_argument("--close-kind", required=True,
                    help="skill | gate | pointer | memory | no-rule (the one place a close kind is "
                         "written)")
    tk = sub.add_parser("takeover")
    tk.add_argument("--org", required=True)
    sub.add_parser("check")
    return ap


def main(argv=None) -> int:
    a = parser().parse_args(argv)
    try:
        p = paths(resolve_main(Path(a.repo_root)))
        if a.cmd == "add":
            emit(cmd_add(p, a))
        elif a.cmd == "list":
            cmd_list(p, a)
        elif a.cmd == "resolve":
            emit(cmd_resolve(p, a))
        elif a.cmd == "topic-add":
            emit(cmd_topic_add(p, a))
        elif a.cmd == "takeover":
            emit(cmd_takeover(p, a))
        elif a.cmd == "show":
            emit(cmd_show(p, a))
        elif a.cmd == "pick":
            emit(cmd_pick(p, a))
        elif a.cmd == "close-candidate":
            emit(cmd_close_candidate(p, a))
        elif a.cmd == "set-close-outcome":
            emit(cmd_set_close_outcome(p, a))
        else:
            result, code = cmd_check(p)
            emit(result)
            return code
    except Refusal as r:
        emit({"status": "error", "code": r.code, "message": r.message, **r.extra})
        return 1
    except Exception as e:   # a bug, not a refusal: one JSON line naming it, exit 2
        emit({"status": "error", "code": "crash", "message": f"{type(e).__name__}: {e}"})
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
