#!/usr/bin/env python3
"""draft_capture.py - keep the exact first draft, and what was actually sent, under one ID.

WHY THIS EXISTS (2026-10-06). The question "how much does the user have to fix a draft before
he sends it" could not be answered from anything on disk:

  * tools/.pending-draft.txt is ONE file. open_draft.py renamed it `.sent` the moment Gmail
    compose opened, before any edit and with no evidence of a send, and the next draft
    overwrote it.
  * The drafting skills archive the approved draft, then quote that same text into
    data/networking.md, so the two records that looked like "draft" and "sent" were the
    draft twice.
  * The Gmail fetch reads inbound mail only.

A plan to evaluate the drafting skills from historical draft-and-sent pairs failed review by
three models for exactly this reason. What all of them asked for first is this file: record
the draft at the moment it leaves, and record what was sent when the user says so.

WHAT IT RECORDS. One directory per draft under output/draft-captures/ (private, gitignored,
in the nightly backup):

    <id>/draft-v0.txt   the pending draft, byte for byte, as it was when compose opened
    <id>/meta.json      id, kind, skill, recipient, subject, opened_at, status, and after
                        confirmation: confirmed_at, how the sent text was obtained, how
                        much of the draft changed, and for `edited` the word-level edits
                        ([{op, draft, sent}]) that are the diff to show the user
    <id>/sent.txt       the text the user sent, only when it differs from the draft
    <id>/gmail-sent.txt the text found in Gmail Sent when `unchanged` was refused because it
                        differs from the draft; ready for `edited --body-file`

STATUS. `opened` means compose was opened and nothing else is known. It is NOT evidence of a
send. Only `confirm` moves it: `unchanged`, `edited` or `not-sent`.

THE NETWORKING ENTRY BECOMES A SEND ONLY HERE (2026-11-04, the user's option (a); findings 8.F1,
4.F3, 5.F3). The drafting skills log a draft's entry in data/networking.md PLAIN, with
`networking_write.py log --direction none --capture <id>`, which records the entry's name,
date, type and summary under `networking` in this capture's meta. `confirm <id> unchanged`
or `edited` then marks that entry `(outbound)` through `networking_write.py mark-sent`, the
only writer of that file; `not-sent` leaves it plain (and a forced `not-sent` after a send
puts it back to plain). Logging it `(outbound)` at draft time closed the contact's open reply
before anything was sent, so the same reply could be logged twice. If the one linked entry
cannot be found, or is now a reply, confirm fails and records nothing.

THE ENTRY HOLDS WHAT WAS SENT (2026-12-27). The entry is written when the draft opens, so it
quotes the draft. `edited` replaces that quote with the sent text, and a send taken back gets
the draft again; a quote that is no longer the draft (a note made by hand) is left alone and the
result says `entry_text: left`. `unchanged` compares the draft with the message found in Gmail
Sent and refuses when the words differ; with no match there it says `body: not_compared`. A
confirmed send also prints the pipeline rows of that company with their Next Action, which may
still name the message that has just gone out.

USAGE
    PYTHONIOENCODING=utf-8 python3 tools/draft_capture.py pending
    PYTHONIOENCODING=utf-8 python3 tools/draft_capture.py confirm latest unchanged
    PYTHONIOENCODING=utf-8 python3 tools/draft_capture.py confirm <id> edited --body-file sent.txt --screenshot shot.png
    PYTHONIOENCODING=utf-8 python3 tools/draft_capture.py confirm <id> not-sent
    PYTHONIOENCODING=utf-8 python3 tools/draft_capture.py cv output/<slug>/MMDDYY-<cv_stem>.content.yaml

THE OUTREACH-LOG ROW IS WRITTEN HERE, ONCE (2026-12-17, owner ruling Q280 a). A confirmed send of
an email linked to its networking entry writes one data/outreach-log.md row through
outreach_status.append_row, the one row writer: the entry's date, the capture's skill, the
entry's type as channel, the roster name and that contact's roster company (`—` when blank),
the subject (or the entry summary), Status `Sent`, and the Artifact cell `log --capture
--artifact` stored on the link. The roster name and company are read by networking_write.py
when it makes the link. The row goes through `outreach_status.py --append` as a subprocess, as
the networking entry goes through `networking_write.py mark-sent`: each file keeps its one
writer, and this module (which a guard library imports) imports neither. It is written when the capture is BOTH sent and linked: at
`confirm` when the entry was logged first, or at `networking_write.py log --capture` when the
send was confirmed first (the /draft-email multi-round order). The drafting skills no longer
append a row of their own: that second step was the one skipped (some confirmed sends) or
written as Sent before any send (workstream record). Every check the
row needs runs before anything is written; a write that still fails after the send is
recorded is reported (exit 1), and `outreach-row <id>` writes it. A forced `not-sent` whose row
could not be set to Drafted also exits 1; the same command run again finishes it. A link made before this
date carries no artifact, and its send already has a skill-appended row, so it writes none.

    PYTHONIOENCODING=utf-8 python3 tools/draft_capture.py outreach-row <id>

A REVISED EMAIL IS NOT RECORDED AS SENT UNTIL ITS EDITS ARE LEARNED FROM (2026-10-22). An email
is revised when the sent text differs from the draft, or when earlier drafts to the same
recipient and subject were replaced the same day (the edits the user asked for in chat before
compose opened). `confirm` then refuses unless it is given one of:

    --lesson "<text that appears in a memory/lessons.md table row>"   checked, not trusted
    --no-lesson "<why there is nothing to learn>"                     recorded in meta

The audit that produced this found 5 of last week's sends with real edits and no lessons
row; the only session that wrote one did so because the user asked. `unlearned` lists revised
sends confirmed without either flag (all of them, from before this gate existed).

    PYTHONIOENCODING=utf-8 python3 tools/draft_capture.py confirm <id> edited --body-file sent.txt --lesson "Casey Doe / Acme, 2026-10-22"
    PYTHONIOENCODING=utf-8 python3 tools/draft_capture.py unlearned

`--screenshot` records where the sent text came from. The user's habit is to screenshot the sent
mail; the body file is then a transcription of that image, and the record says so, because
a transcription is weaker evidence than a paste.
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import eic_review  # noqa: E402
import learning_state  # noqa: E402  the lessons row validator (state matrix, 2026-11-22)
from hook_runtime import claude_project_dir  # noqa: E402
from vault_paths import main_checkout  # noqa: E402

DRAFT_NAME = "draft-v0.txt"
SENT_NAME = "sent.txt"
GMAIL_SENT_NAME = "gmail-sent.txt"
META_NAME = "meta.json"
OUTCOMES = ("unchanged", "edited", "not-sent")
# Kinds whose revisions must reach the lessons log. A CV is corrected in place by review
# passes, so its edits are not the user's voice corrections and are not held here.
LESSON_KINDS = ("email",)
# A reference shorter than this matches too many rows to mean one of them.
MIN_LESSON_REF = 8


def store_dir() -> Path:
    """Where captures live: the MAIN checkout's output/draft-captures, so a draft opened from a
    worktree is seen from main and the reverse (G77 d, 3255.F9). DRAFT_CAPTURE_DIR overrides it
    for tests. No realpath pin or tool-location check: the store is advisory."""
    override = os.environ.get("DRAFT_CAPTURE_DIR")
    return Path(override) if override else main_checkout(REPO_ROOT) / "output" / "draft-captures"


def lessons_path() -> Path:
    """The lessons log a --lesson reference is checked against. LESSONS_PATH overrides it,
    so a test never reads the real one."""
    override = os.environ.get("LESSONS_PATH")
    return Path(override) if override else REPO_ROOT / "memory" / "lessons.md"


def _write_meta(directory: Path, meta: dict) -> None:
    tmp = directory / (META_NAME + ".tmp")
    tmp.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, directory / META_NAME)


def read_meta(capture_id: str) -> dict:
    return json.loads((store_dir() / capture_id / META_NAME).read_text(encoding="utf-8"))


def _header(text: str, name: str) -> str:
    """A `NAME: value` line from the part of a pending draft that precedes BODY:."""
    for line in text.split("\n"):
        if line.startswith("BODY:"):
            break
        if line.startswith(name + ":"):
            return line[len(name) + 1:].strip()
    return ""


def body_of(draft_text: str) -> str:
    """The message body of a pending draft: everything after `BODY:`, or the whole text
    when there is no such line (a CV, or a body pasted on its own)."""
    lines = draft_text.split("\n")
    for i, line in enumerate(lines):
        if line.startswith("BODY:"):
            return "\n".join([line[5:].strip()] + lines[i + 1:]).strip()
    return draft_text.strip()


def capture(draft_text: str, kind: str = "email", skill: str = "", source: str = "",
            now: float | None = None, contact: str | None = None, channel: str | None = None,
            mode: str | None = None, cc: str | None = None, to: str | None = None) -> str:
    """Record a draft exactly as given and return its ID. Never overwrites a capture.

    `to` is the address stored in meta; when None it is the draft's TO: line as written.
    open_draft.py passes the contact's roster Email (G80), so the stored address is the
    roster's, not the draft's text."""
    if now is None:
        now = time.time()
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
    digest = hashlib.sha1(draft_text.encode("utf-8")).hexdigest()[:6]
    base = f"{stamp}-{digest}"
    root = store_dir()
    capture_id, n = base, 1
    while True:
        try:
            (root / capture_id).mkdir(parents=True, exist_ok=False)
            break
        except FileExistsError:
            n += 1
            capture_id = f"{base}-{n}"
    directory = root / capture_id
    (directory / DRAFT_NAME).write_text(draft_text, encoding="utf-8")
    form = {k: v for k, v in (("contact", contact), ("channel", channel), ("mode", mode),
                              ("cc", cc)) if v is not None}
    _write_meta(directory, {**form,
        "id": capture_id, "kind": kind, "skill": skill, "source": source,
        "to": _header(draft_text, "TO") if to is None else to, "subject": _header(draft_text, "SUBJECT"),
        "opened_at": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now)),
        # opened_at is to the second; this orders two captures inside one second.
        "opened_ns": int(now * 1e9),
        "status": "opened",
    })
    return capture_id


def capture_file_once(path: Path, kind: str, skill: str) -> tuple[str, bool]:
    """Capture a file the FIRST time it is seen, and never again. (id, was_new).

    For artifacts that are rewritten in place: a CV's content file is saved once and then
    corrected by review passes and by the user, at the same path. The first version to pass
    through here is the only one that can be compared with what is finally sent, so a
    later call for the same path returns the existing capture and stores nothing.
    """
    source = str(Path(path).resolve())
    for meta in captures():
        if meta.get("kind") == kind and meta.get("source") == source:
            return meta["id"], False
    return capture(Path(path).read_text(encoding="utf-8"), kind=kind, skill=skill,
                   source=source), True


def captures() -> list[dict]:
    """Every capture's meta, oldest first. A directory with no readable meta is skipped.

    Ordered by when compose opened, not by directory name: ids inside one second differ
    only by a content hash, so name order put `latest` on the wrong draft (650.F4).
    """
    found = []
    root = store_dir()
    if not root.is_dir():
        return found
    for d in sorted(root.iterdir()):
        try:
            found.append(json.loads((d / META_NAME).read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
    return sorted(found, key=_opened_key)       # stable: name order breaks a full tie


def pending(kind: str | None = None) -> list[dict]:
    """Captures nobody has confirmed: compose was opened and that is all that is known."""
    return [m for m in captures()
            if m.get("status") == "opened" and (kind is None or m.get("kind") == kind)]


def rebuild_log_values(capture_id: str) -> dict:
    """What `log --capture` must be given for this capture: the values open_draft.py --log
    rebuilds from the stored draft-v0.txt and meta. date is the capture's opened_at date."""
    meta = read_meta(capture_id)
    draft = (store_dir() / capture_id / DRAFT_NAME).read_text(encoding="utf-8")
    return {"date": str(meta.get("opened_at", ""))[:10], "type": meta.get("channel") or "",
            "summary": _header(draft, "SUMMARY"), "content": body_of(draft),
            "followup": _header(draft, "FOLLOWUP")}


def pending_for(contact: str, exclude: str | None = None) -> list[dict]:
    """Captures of kind email, status opened, whose contact equals `contact` (case folded),
    whatever their opened_at and whether linked or not. A store directory with no readable
    meta.json raises CaptureError naming it: the scan fails closed. A store that does not exist
    is an empty store. A capture with no contact key never counts (G77 b)."""
    root = store_dir()
    if not root.is_dir():
        return []
    want, found = " ".join(contact.split()).casefold(), []
    for d in sorted(root.iterdir()):
        if not d.is_dir():
            continue
        try:
            meta = json.loads((d / META_NAME).read_text(encoding="utf-8"))
            if not isinstance(meta, dict):
                raise ValueError("not an object")
        except (OSError, ValueError):
            raise CaptureError(f"capture_store_unreadable: {d} has no readable meta.json")
        if (meta.get("kind") == "email" and meta.get("status") == "opened"
                and meta.get("contact") and meta.get("id") != exclude
                and " ".join(str(meta["contact"]).split()).casefold() == want):
            found.append(meta)
    return found


def _words(text: str) -> list[str]:
    return re.findall(r"\S+", text)


def changed_word_ratio(draft: str, sent: str) -> float:
    """Share of words that differ between the draft and what was sent, 0.0 to 1.0.

    Words that survive in order count as kept; the ratio is taken over the longer text, so
    adding a paragraph and deleting one both register. 0.0 is sent as drafted. 1.0 is a
    rewrite with nothing kept. Whitespace and line breaks are not edits.
    """
    a, b = _words(draft), _words(sent)
    if not a and not b:
        return 0.0
    kept = sum(block.size for block in _matcher(a, b).get_matching_blocks())
    return round(1.0 - kept / max(len(a), len(b)), 4)


def _matcher(a: list[str], b: list[str]) -> difflib.SequenceMatcher:
    return difflib.SequenceMatcher(None, a, b, autojunk=False)


def word_edits(draft: str, sent: str) -> list[dict]:
    """Each change between the draft and what was sent, as {op, draft, sent}, in order.

    This is the draft-vs-sent diff Claude presents and logs on a sent confirmation. It is
    computed here so that it is never described from memory, which once missed an edit and
    once was offered only after the user asked (feedback_show_computed_draft_vs_sent_diff).
    `op` is replace, delete or insert. Whitespace and line breaks are not edits.
    """
    a, b = _words(draft), _words(sent)
    return [{"op": op, "draft": " ".join(a[i1:i2]), "sent": " ".join(b[j1:j2])}
            for op, i1, i2, j1, j2 in _matcher(a, b).get_opcodes() if op != "equal"]


def _thread_subject(subject: str) -> str:
    # Every leading Re:/Fw:/Fwd:, not just the first: "Re: Re: Intro" is the same thread
    # (final review 596.F3).
    return re.sub(r"^\s*(?:(?:re|fwd?):\s*)+", "", subject or "", flags=re.I).strip().lower()


def earlier_versions(meta: dict) -> list[dict]:
    """Drafts replaced before this one: same kind, recipient and thread, opened earlier the
    same day, never sent, and worded differently. Each is a revision the user asked for before
    compose opened. Re-opening the same text (to copy it again) is not a revision."""
    if not meta.get("to"):
        return []
    day = (meta.get("opened_at") or "")[:10]
    return [m for m in captures()
            if m.get("id") != meta.get("id") and m.get("kind") == meta.get("kind")
            and m.get("to") == meta.get("to")
            and _thread_subject(m.get("subject", "")) == _thread_subject(meta.get("subject", ""))
            and (m.get("opened_at") or "")[:10] == day
            and _opened_key(m) < _opened_key(meta)
            and m.get("status") in ("opened", "not-sent")
            and _body_of_capture(m["id"]) != _body_of_capture(meta["id"])]


def _opened_key(meta: dict) -> tuple[str, int]:
    """Open order. A capture made before opened_ns existed sorts first in its second."""
    return (meta.get("opened_at") or "", meta.get("opened_ns") or 0)


def _body_of_capture(capture_id: str) -> str:
    try:
        return body_of((store_dir() / capture_id / DRAFT_NAME).read_text(encoding="utf-8"))
    except OSError:
        return ""


def memory_dir() -> Path:
    """The live memory folder of the main checkout, where a lessons row's `merged into
    <file>` pointer must resolve (Grok r1 F2, 2026-11-22). MEMORY_DIR overrides it."""
    override = os.environ.get("MEMORY_DIR")
    return Path(override) if override else claude_project_dir(main_checkout(REPO_ROOT)) / "memory"


def _lesson_row_problem(ref: str) -> str | None:
    """None when `ref` appears inside a VALID Section 2 lessons row; else why not.

    Valid means learning_state.parse_lessons_row reads exactly 5 cells and
    learning_state.lessons_state finds no defect (a known Promoted token with its pointer,
    a numeric Occurrences cell, a dated Date cell). A send may not cite a malformed row:
    the row it cites is the record that the lesson was learned (2026-11-22, B2)."""
    try:
        text = lessons_path().read_text(encoding="utf-8")
    except OSError:
        return f"not found: {lessons_path()} cannot be read"
    rows = [line for line in text.split("\n") if line.startswith("| ") and ref in line]
    if not rows:
        return f"not found in a table row of {lessons_path()}; write the row first"
    problems = []
    for row in rows:
        cells, defect = learning_state.parse_lessons_row(row)
        if cells is None:
            problems.append(defect or "not a lessons row")
            continue
        _disp, _due, defects = learning_state.lessons_state(cells, memory_dir=memory_dir(),
                                                            repo_root=main_checkout(REPO_ROOT))
        if not defects:
            return None
        problems.extend(defects)
    return (f"is in a lessons row that fails validation ({'; '.join(problems)}); "
            f"repair it with tools/lessons_write.py first")


class CaptureError(Exception):
    """A confirmation that cannot be recorded as asked. `code` and `reason` carry the writer's
    refusal (send_unconfirmed and its reason) for the command line."""

    def __init__(self, message, code=None, reason=None):
        super().__init__(message)
        self.code, self.reason = code, reason


SENT_OUTCOMES = ("unchanged", "edited")


CLAIM_NAME = "networking.claim"


def link_networking(capture_id: str, link: dict) -> None:
    """Record which data/networking.md entry this draft was logged as. Called by
    networking_write.py `log --capture` right BEFORE it saves the entry, so a link that
    cannot be made leaves no entry (round 5, 9.F2). One entry per capture: the claim is a
    directory made with mkdir, which only one caller can create, so two logs racing for the
    same capture cannot both pass even before either has written the meta."""
    directory = store_dir() / capture_id
    meta = read_meta(capture_id)
    if meta.get("networking"):
        raise CaptureError(f"{capture_id} is already linked to a networking entry "
                           f"({meta['networking']})")
    try:
        (directory / CLAIM_NAME).mkdir()
    except FileExistsError:
        raise CaptureError(f"{capture_id} is already linked: another log holds its claim")
    meta["networking"] = dict(link)
    try:
        _write_meta(directory, meta)
    except OSError:
        (directory / CLAIM_NAME).rmdir()
        raise


def unlink_networking(capture_id: str) -> None:
    """Undo link_networking, when the entry it described could not be saved."""
    directory = store_dir() / capture_id
    meta = read_meta(capture_id)
    meta.pop("networking", None)
    _write_meta(directory, meta)
    try:
        (directory / CLAIM_NAME).rmdir()
    except FileNotFoundError:
        pass


def _record_networking(capture_id: str, link: dict, outcome: str, undo: bool,
                       sent_message_id=None, screenshots=None, service=None, tty=None,
                       draft_body=None, text=None) -> dict:
    """Mark the linked entry outbound on proof (or, with undo, plain), IN PROCESS through
    networking_write.record_sent: no child process, no captured stdout (G75, 3255.F2). Returns
    record_sent's result; raises CaptureError with its code when it cannot, never a quiet skip."""
    import networking_write
    kw = dict(repo_root=link["repo_root"], service=service, tty=tty,
              sent_message_id=sent_message_id, outcome=outcome if outcome in SENT_OUTCOMES
              else "unchanged", screenshot=(screenshots or [None])[0], undo=undo,
              draft_body=draft_body, text=text)
    res = networking_write.record_sent(link["name"], {"capture": capture_id}, **kw)
    if res.get("code") == "capture_has_no_entry":     # a link made before the capture marker
        res = networking_write.record_sent(
            link["name"], {"date": link["date"], "type": link["type"],
                           "summary": link["summary"]}, **kw)
    if res.get("code") == "sent_text_differs":
        path = store_dir() / capture_id / GMAIL_SENT_NAME
        path.write_text(res["sent_text"] + "\n", encoding="utf-8")
        raise CaptureError(f"{res['message']}. Nothing was recorded. The sent text is in {path}; "
                           f"read it, then run `draft_capture.py confirm {capture_id} edited "
                           f"--body-file` with that path", code=res["code"])
    if res.get("status") != "ok":
        raise CaptureError(f"the networking entry for this draft was not marked "
                           f"({res.get('code')}): {res.get('message')}. Nothing was recorded.",
                           code=res.get("code"), reason=res.get("reason"))
    return res


def pipeline_actions(link: dict) -> list[dict]:
    """The open pipeline rows of the company this message went to, with their Next Action.
    Read only: whether the action is done is the reader's call. [] when there is no company or
    no readable pipeline, because the send is already recorded when this runs."""
    company = link.get("company")       # a dash matches no row in same_company
    if not company:
        return []
    from datetime import date
    from company_key import same_company
    from pipe_read import parse_all_rows
    try:
        text = (Path(link["repo_root"]) / "data" / "job-pipeline.md").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    return [{k: r[k] for k in ("company", "role", "stage", "date_updated", "next_action")}
            for r in parse_all_rows(text, date.today())
            if not r["archived"] and not r["missing_action"]
            and same_company(company, r["company"])]


OUTREACH_LOG = "data/outreach-log.md"
ROW_STATUS = "Sent"
NO_SKILL = "unrecorded"
# Cell order of a row, each passed to outreach_status.py --append as the flag of that name.
ROW_FIELDS = ("date", "skill", "channel", "recipient", "company", "summary", "status",
              "artifact")


def outreach_row_values(meta: dict) -> dict | None:
    """The outreach-log row this capture's send writes, or None when it writes none: not an
    email, not sent, not linked, or linked before 2026-12-17 (no artifact on the link)."""
    link = meta.get("networking")
    if (meta.get("kind") != "email" or meta.get("status") not in SENT_OUTCOMES
            or not link or "artifact" not in link):
        return None
    return {"date": link["date"], "skill": meta.get("skill") or NO_SKILL,
            "channel": link["type"], "recipient": link.get("recipient") or link["name"],
            "company": link.get("company") or "—",
            "summary": meta.get("subject") or link["summary"],
            "status": ROW_STATUS, "artifact": link["artifact"]}


def _append(link: dict, values: dict, check: bool) -> dict:
    """The outreach-log row, IN PROCESS: --check validates only; the write takes the proof from
    the entry in data/networking.md (outreach_status.append_sent_row). Raises CaptureError with
    the writer's reason when it refuses."""
    import outreach_status
    root = Path(link["repo_root"])
    try:
        if check:
            code, out = outreach_status.check_row(root / OUTREACH_LOG, values)
        else:
            code, out = outreach_status.append_sent_row(
                root / OUTREACH_LOG, root / "data" / "networking.md", values)
    except outreach_status.LogError as exc:
        raise CaptureError(str(exc))
    if code != 0 or not out.get("ok"):
        raise CaptureError(out.get("reason") or out.get("error") or "refused")
    return out


def check_outreach_row(meta: dict) -> None:
    """Refuse, before anything is written, a send whose row could not be written: a bad
    cell, or a log that cannot be read or has no Artifact column."""
    if meta.get("outreach_row"):
        return
    values = outreach_row_values(meta)
    if values is None:
        return
    try:
        _append(meta["networking"], values, check=True)
    except CaptureError as exc:
        raise CaptureError(f"the outreach-log row would be refused ({exc}); nothing was "
                           f"recorded")


def write_outreach_row(capture_id: str) -> dict | None:
    """Write this capture's outreach-log row if it has not been written. Returns the row's
    record ({pointer, line, date}), or None when the capture writes none. Idempotent: the
    record is kept in meta, so a second call (or a forced re-confirm) writes nothing."""
    meta = read_meta(capture_id)
    if meta.get("outreach_row"):
        # A row set to Drafted by a forced not-sent goes back to Sent on a forced re-send,
        # and only then: a row since moved to Replied is left alone.
        if meta["outreach_row"].get("reverted"):
            result = _set_row_status(meta, ROW_STATUS)
            if result.startswith("ERROR"):
                raise CaptureError(result.removeprefix("ERROR: "))
            meta["outreach_row"] = {k: v for k, v in meta["outreach_row"].items()
                                    if k != "reverted"}
            _write_meta(store_dir() / capture_id, meta)
        return meta["outreach_row"]
    values = outreach_row_values(meta)
    if values is None:
        return None
    try:
        out = _append(meta["networking"], values, check=False)
    except CaptureError as exc:
        raise CaptureError(f"the outreach-log row was not written ({exc})")
    meta["outreach_row"] = {"pointer": f"{OUTREACH_LOG}:{out['line']}",
                            "line": out["line"], "date": values["date"]}
    _write_meta(store_dir() / capture_id, meta)
    return meta["outreach_row"]


def _set_row_status(meta: dict, status: str) -> str:
    """Set the status of the row this capture wrote, in process. Returns the status that the
    row has now, or an ERROR string when it could not be changed. Sent needs the entry's proof
    line. A row that moved on (Replied, Bounced) is left alone: that is right for a re-send,
    and an ERROR for a send taken back, because the row still counts as a send."""
    import outreach_status
    link = meta.get("networking") or {}
    row = meta.get("outreach_row") or {}
    if not link or "artifact" not in link or not row.get("date"):
        return "ERROR: no link or row date to find the outreach-log row by"
    root = Path(link["repo_root"])
    who = link.get("recipient") or link["name"]
    try:
        if status == ROW_STATUS:
            code, out = outreach_status.set_sent_with_proof(
                root / OUTREACH_LOG, root / "data" / "networking.md", link["name"], row["date"])
        else:
            # set_status matches the type of the Artifact cell, not the whole `type:ref`.
            kind = link["artifact"].split(":", 1)[0]
            code, out = outreach_status.set_status(root / OUTREACH_LOG, who, row["date"],
                                                   kind, status, True)
    except outreach_status.LogError as exc:
        return f"ERROR: the outreach-log row could not be set to {status} ({exc})"
    if code != 0 or not out.get("ok"):
        return (f"ERROR: the outreach-log row could not be set to {status} "
                f"({out.get('reason') or 'refused'})")
    if status != ROW_STATUS and out["after"] != status:
        return f"ERROR: the outreach-log row says {out['after']}, so it was left alone"
    return out["after"]


def _row_failure(capture_id: str, exc: Exception) -> str:
    return (f"ERROR: the send is recorded but its outreach-log row is not ({exc}). Run "
            f"`draft_capture.py outreach-row {capture_id}` to write it.")


def _revert_failure(capture_id: str, problem: str) -> str:
    return (f"{problem}. The capture is recorded as not-sent. When the row can be changed, run "
            f"`draft_capture.py confirm {capture_id} not-sent --force` again to finish.")


def resolve(capture_id: str) -> str:
    """`latest` is the most recently opened capture that is still unconfirmed."""
    if capture_id != "latest":
        if not (store_dir() / capture_id / META_NAME).is_file():
            raise CaptureError(f"no capture with id {capture_id!r}")
        return capture_id
    waiting = pending()
    if not waiting:
        raise CaptureError("no unconfirmed capture; name an id to change a confirmed one")
    return waiting[-1]["id"]


def confirm(capture_id: str, outcome: str, sent_text: str | None = None,
            screenshots: list[str] | None = None, force: bool = False,
            now: float | None = None, lesson_ref: str | None = None,
            no_lesson: str | None = None, sent_message_id: str | None = None,
            service=None, tty=None) -> dict:
    """Record what happened to a draft. Returns the updated meta."""
    if outcome not in OUTCOMES:
        raise CaptureError(f"outcome must be one of {', '.join(OUTCOMES)}")
    capture_id = resolve(capture_id)
    directory = store_dir() / capture_id
    meta = read_meta(capture_id)
    if meta.get("status") != "opened" and not force:
        raise CaptureError(f"{capture_id} is already confirmed as {meta.get('status')!r}; "
                           f"pass --force to replace that")
    if outcome == "edited" and not (sent_text or "").strip():
        raise CaptureError("an edited send needs the text that was sent (--body-file)")
    if outcome != "edited" and sent_text is not None:
        raise CaptureError(f"a body was given but the outcome is {outcome!r}; "
                           f"use `edited` if the text changed")

    draft_body = body_of((directory / DRAFT_NAME).read_text(encoding="utf-8"))
    sent_file = directory / SENT_NAME
    edits = word_edits(draft_body, body_of(sent_text)) if outcome == "edited" else []
    revised = 0
    # A forced replacement starts from no lesson provenance: the superseded outcome's
    # lesson_ref / no_lesson_reason no longer describes this record (615.F2).
    meta.pop("lesson_ref", None)
    meta.pop("no_lesson_reason", None)
    if meta.get("kind") in LESSON_KINDS and outcome in ("edited", "unchanged"):
        revised = len(earlier_versions(meta))
        edit = (changed_word_ratio(draft_body, body_of(sent_text))
                if outcome == "edited" else 0.0)
        if revised or edit > 0:
            _check_lesson(revised, edit, lesson_ref, no_lesson, edits)
            if lesson_ref is not None:
                meta["lesson_ref"] = lesson_ref
            else:
                meta["no_lesson_reason"] = no_lesson.strip()
    # The outreach-log row is checked with the other checks, before any write (Q280 a).
    # check_outreach_row passes a not-sent outcome: it writes no row.
    check_outreach_row({**meta, "status": outcome})
    # The networking entry goes last among the checks and first among the writes: if it
    # cannot be marked, nothing below is written and the capture stays as it was.
    # If a write below then fails, the mark is undone and sent.txt put back, so networking
    # and the capture still agree (round 5, 9.F3).
    # rollback: the undo flag that reverses what was marked, or None when nothing changed.
    # The entry's quoted text follows the same path: the sent text for `edited`, else the draft.
    link, rollback, proof = meta.get("networking"), None, None
    prev_sent = sent_file.read_text(encoding="utf-8") if sent_file.exists() else None
    new_text = body_of(sent_text) if outcome == "edited" else draft_body
    text = {"new": new_text, "known": [draft_body] + ([body_of(prev_sent)] if prev_sent else [])}
    res = {}
    if link:
        if outcome in SENT_OUTCOMES:
            res = _record_networking(capture_id, link, outcome, False, sent_message_id,
                                     screenshots, service, tty, draft_body, text)
            proof = res.get("proof")
            rollback = True if res.get("changed") else None
        elif meta.get("status") in SENT_OUTCOMES:
            res = _record_networking(capture_id, link, outcome, True, text=text)
            rollback = False if res.get("changed") else None
    try:
        _write_confirmation(directory, meta, outcome, sent_text, draft_body, edits, revised,
                            screenshots, now)
    except OSError as exc:
        if prev_sent is None:
            sent_file.unlink(missing_ok=True)
        else:
            sent_file.write_text(prev_sent, encoding="utf-8")
        if rollback is False:
            # The send was retracted. A retracted proof's message id cannot prove a send again
            # (G73), so the entry is not put back to outbound by this call. Say so, and name the
            # one command that finishes it: confirm not-sent --force is safe to repeat.
            raise CaptureError(f"the capture could not be written ({exc}) AFTER the send was "
                               f"retracted in data/networking.md, so the entry is plain and the "
                               f"capture still says sent. Run `draft_capture.py confirm "
                               f"{capture_id} not-sent --force` again to finish; to keep it as "
                               f"sent, confirm it again with proof")
        # A send whose text alone changed keeps its older proof, so it is put back with undo
        # False: undo True would retract that proof. An entry that was plain stays plain.
        if rollback is not None or res.get("entry_text") == "replaced":
            before = ({"new": res["text_before"], "known": [new_text]}
                      if res.get("entry_text") == "replaced" else None)
            _record_networking(capture_id, link, "edited",
                               undo=bool(rollback) or outcome == "not-sent",
                               service=service, tty=tty, text=before)
        raise CaptureError(f"the capture could not be written ({exc}); the networking entry "
                           f"and sent.txt were rolled back, so nothing changed")
    # The row is written after the send is recorded, so it is never written for a send that
    # was not. A failure here is reported (the CLI exits 1), and outreach-row writes it.
    extra = {k: res[k] for k in ("entry_text", "body", "body_note") if k in res}
    if link and outcome in SENT_OUTCOMES:
        actions = pipeline_actions(link)
        if actions:
            extra["pipeline_next_actions"] = actions
    if outcome in SENT_OUTCOMES:
        try:
            row = write_outreach_row(capture_id)
        except (CaptureError, OSError) as exc:
            row = _row_failure(capture_id, exc)
        if row is not None:
            extra["outreach_row"] = row
            meta = {**meta, **({"outreach_row": row} if isinstance(row, dict) else {})}
    elif meta.get("outreach_row"):
        # A send corrected to not sent keeps its row (removing a row is not this tool's to
        # do) but the row stops saying Sent, so no metric counts it (Q302 a, 2026-12-18).
        extra["outreach_row_left"] = meta["outreach_row"]["pointer"]
        extra["outreach_row_status"] = _set_row_status(meta, "Drafted")
        if extra["outreach_row_status"] == "Drafted":
            stored = read_meta(capture_id)
            stored["outreach_row"] = {**stored["outreach_row"], "reverted": True}
            _write_meta(store_dir() / capture_id, stored)
    meta = {**meta, **extra}
    # A sent email to the EIC opens a review that only her reply can close, and a send
    # corrected to not sent cancels it (tools/eic_review.py). Reported in the result, not
    # stored in the capture. It runs after the capture and the networking entry are both
    # written, so its own failure is reported and rolls nothing back.
    try:
        if _open_review(meta, now, proof):
            return {**meta, "eic_review": "opened"}
        if eic_review.cancel_for(meta, now=now):
            return {**meta, "eic_review": "cancelled"}
    except OSError as exc:
        return {**meta, "eic_review": f"ERROR: could not update the EIC review: {exc}"}
    return meta


def _open_review(meta: dict, now, proof) -> bool:
    """Open the EIC review for this confirm, passing record_sent's returned proof (`gmail` or
    `owner`) when eic_review.open_for takes it (page G82: a review opens only on that proof). An
    open_for that has no `proof` parameter is the version before the guard edit is installed;
    it is called as before, so confirm works both before and after the install."""
    import inspect
    params = inspect.signature(eic_review.open_for).parameters
    if "proof" in params or any(p.kind is p.VAR_KEYWORD for p in params.values()):
        return eic_review.open_for(meta, now=now, proof=proof)
    return eic_review.open_for(meta, now=now)


def _write_confirmation(directory: Path, meta: dict, outcome: str, sent_text: str | None,
                        draft_body: str, edits: list[dict], revised: int,
                        screenshots: list[str] | None, now: float | None) -> None:
    sent_file = directory / SENT_NAME
    if outcome == "edited":
        sent_file.write_text(sent_text, encoding="utf-8")
        ratio = changed_word_ratio(draft_body, body_of(sent_text))
        meta["sent_words"] = len(_words(body_of(sent_text)))
        meta["edits"] = edits
    else:
        # A replaced confirmation must not leave an older sent.txt beside a record that
        # now says unchanged or not sent.
        sent_file.unlink(missing_ok=True)
        meta.pop("sent_words", None)
        meta.pop("edits", None)
        ratio = 0.0 if outcome == "unchanged" else None
    meta.update({
        "status": outcome,
        "revised_versions": revised,
        "confirmed_at": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now)),
        "draft_words": len(_words(draft_body)),
        "changed_word_ratio": ratio,
        # How the sent text reached this record. A transcription of a screenshot is weaker
        # evidence than pasted text, and a later reader has to be able to tell.
        "sent_source": ("screenshot-transcription" if screenshots
                        else "pasted" if outcome == "edited" else None),
        "screenshots": list(screenshots or []),
    })
    _write_meta(directory, meta)


def _check_lesson(revised: int, edit: float, lesson_ref: str | None,
                  no_lesson: str | None, edits: list[dict]) -> None:
    """Refuse a revised send that names no lesson, a lesson that is not in the log, or an
    empty reason for having none. Raised before anything is written."""
    if lesson_ref is not None:
        if len(lesson_ref.strip()) < MIN_LESSON_REF:
            raise CaptureError(f"--lesson must be at least {MIN_LESSON_REF} characters "
                               f"of text from one lessons row")
        problem = _lesson_row_problem(lesson_ref)
        if problem:
            raise CaptureError(f"--lesson {lesson_ref!r} {problem}")
        return
    if no_lesson is not None and no_lesson.strip():
        return
    why = []
    if revised:
        why.append(f"{revised} earlier draft{'s' if revised != 1 else ''} to this thread "
                   f"were replaced")
    if edit > 0:
        why.append(f"{edit:.0%} of the words changed at send")
    raise CaptureError(
        "this email was revised (" + "; ".join(why) + "). Add the edits to "
        "memory/lessons.md Section 2 and pass --lesson \"<text from that row>\", "
        "or pass --no-lesson \"<why there is nothing to learn>\""
        + (". Edits: " + json.dumps(edits, ensure_ascii=False) if edits else ""))


def unlearned() -> list[dict]:
    """Revised sends confirmed with neither a lesson nor a reason for having none."""
    return [m for m in captures()
            if m.get("kind") in LESSON_KINDS and m.get("status") in ("edited", "unchanged")
            and ((m.get("changed_word_ratio") or 0) > 0 or (m.get("revised_versions") or 0) > 0
                 or (m.get("status") == "unchanged" and "revised_versions" not in m
                     and earlier_versions(m)))
            and not m.get("lesson_ref") and not m.get("no_lesson_reason")]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("pending", help="list captures that have not been confirmed")
    c = sub.add_parser("confirm", help="record what happened to a draft")
    c.add_argument("id", help="a capture id, or `latest`")
    c.add_argument("outcome", choices=OUTCOMES)
    c.add_argument("--body-file", type=Path, help="the text that was sent (for `edited`)")
    c.add_argument("--screenshot", action="append", default=[],
                   help="image the sent text was transcribed from; repeatable")
    c.add_argument("--force", action="store_true", help="replace an existing confirmation")
    c.add_argument("--lesson", help="text from the memory/lessons.md row these edits produced")
    c.add_argument("--no-lesson", help="why a revised email taught nothing")
    c.add_argument("--sent-message-id", dest="sent_message_id",
                   help="with edited: the Gmail message to test against the entry's stored "
                        "addresses (subject not compared)")
    sub.add_parser("unlearned", help="list revised sends confirmed without a lesson")
    r = sub.add_parser("outreach-row", help="write a confirmed send's outreach-log row if it "
                                            "was not written (idempotent)")
    r.add_argument("id")
    v = sub.add_parser("cv", help="capture the first generated version of a CV")
    v.add_argument("path", type=Path)
    args = ap.parse_args(argv)

    try:
        if args.cmd == "pending":
            print(json.dumps({"status": "ok", "pending": pending()}, indent=2))
            return 0
        if args.cmd == "unlearned":
            print(json.dumps({"status": "ok", "unlearned": unlearned()}, indent=2))
            return 0
        if args.cmd == "outreach-row":
            print(json.dumps({"status": "ok", "outreach_row": write_outreach_row(args.id)}))
            return 0
        if args.cmd == "cv":
            cid, was_new = capture_file_once(args.path, kind="cv", skill="generate-cv")
            print(json.dumps({"status": "ok", "id": cid, "new": was_new}))
            return 0
        sent = None
        if args.body_file is not None:
            sent = args.body_file.read_text(encoding="utf-8")
        if args.sent_message_id and args.outcome != "edited":
            raise CaptureError("--sent-message-id goes with the outcome edited")
        meta = confirm(args.id, args.outcome, sent_text=sent,
                       screenshots=args.screenshot, force=args.force,
                       lesson_ref=args.lesson, no_lesson=args.no_lesson,
                       sent_message_id=args.sent_message_id)
        if isinstance(meta.get("outreach_row"), str):
            # The send is recorded; its row is not. Say so and fail, never a quiet success.
            print(json.dumps({**meta, "status": "error", "capture_status": meta["status"],
                              "message": meta["outreach_row"]}, indent=2))
            return 1
        if str(meta.get("outreach_row_status", "")).startswith("ERROR"):
            # The capture says not sent; its row still says Sent and would count as a send.
            print(json.dumps({**meta, "status": "error", "capture_status": meta["status"],
                              "message": _revert_failure(meta["id"],
                                                         meta["outreach_row_status"])}, indent=2))
            return 1
        print(json.dumps({"status": "ok", **meta}, indent=2))
        return 0
    except (CaptureError, OSError) as exc:
        extra = {k: v for k, v in (("code", getattr(exc, "code", None)),
                                   ("reason", getattr(exc, "reason", None))) if v}
        print(json.dumps({"status": "error", "message": str(exc), **extra}))
        return 1


if __name__ == "__main__":
    sys.exit(main())
