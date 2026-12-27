"""
open_draft.py — Open a pending email draft in Gmail compose.

Usage:
    python3 tools/open_draft.py

Reads tools/.pending-draft.txt (written automatically by /cold-outreach,
/follow-up, /draft-email, /apply) and opens a Gmail compose window in your
browser with the subject and body pre-filled.

The To field is pre-filled only if the draft file contains a TO: line.
Otherwise leave it blank and fill it in yourself.

Optional ATTACH: lines (one per file, absolute paths) copy the file(s) to
the macOS clipboard so you can press Cmd+V in the Gmail compose window to
attach. Gmail compose URLs do not support attachments directly; clipboard
paste is the workaround. Multiple ATTACH lines are supported but only the
last file ends up on the clipboard (paste it, then update and re-run for
the next).

Every ATTACH: file is also copied into a staging folder (~/Documents/to-send
by default, OPEN_DRAFT_STAGING_DIR to override) after the folder is emptied,
and Finder opens with the staged copy selected. The folder then holds only
the file(s) for this draft, so the one to drag in is the only one there.

An ARTIFACT: line (`ARTIFACT: output/<slug>/BUILD-LOG.md` or `ARTIFACT: none (<reason>)`)
is read by tools/check_draft_artifact.py before this script runs and is never sent: like
any header line this parser does not name, it is dropped.

A `Re:` draft opens only when this session has read its thread in the last hours with
`gmail_fetch.py --search ... --body` (gmail_fetch.thread_was_read); otherwise it is refused
(exit 2) with the command to run. A message that arrives after that read is not seen.

CONTACT:, SUMMARY:, CHANNEL:, FOLLOWUP: and LOG-ARTIFACT: lines (page DP-121326-S7-1 v582,
G79, G80) make this the one writer of a draft-time entry in data/networking.md. Form A: one
CONTACT: naming a roster row, a SUMMARY:, a CHANNEL: (email, linkedin or text), optional
FOLLOWUP: and LOG-ARTIFACT:. Form B: CONTACT: none and only personal recipients, which writes
no entry. Anything else is refused (exit 2) before anything opens. `open_draft.py --log ID`
writes the entry for a capture whose log step failed.

A BLURBS: line names a role-brief blurb file (tools/role_brief.py) that the body carries.
For a recipient listed in the gitignored data/introducers.txt (one address per line, an agent
or person who forwards the owner's blurbs), the draft is refused unless it has a BLURBS: line,
that file passes `role_brief.py check --send`, and every blurb in it appears in the body as
written. Like ARTIFACT:, the line is never sent.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import time
import webbrowser
from datetime import date
from email.utils import getaddresses
from pathlib import Path
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import draft_capture  # noqa: E402
import gmail_fetch  # noqa: E402
import networking_write  # noqa: E402  the one roster rule (find_contact_row)
import outside_text  # noqa: E402
import role_brief  # noqa: E402
from vault_paths import main_checkout  # noqa: E402

DRAFT_FILE = os.path.join(os.path.dirname(__file__), ".pending-draft.txt")
SOURCE_MARKER = os.path.join(os.path.dirname(__file__), ".pending-draft.source")
STALE_AFTER_SECONDS = 120
# The staging file is renamed once compose has been OPENED. Until 2026-10-06 the suffix
# was `.sent`, which nothing here ever observed: opening a compose window is not sending.
OPENED_SUFFIX = ".opened"
# CVs are all named MMDDYY-<cv_stem>.pdf, so two different ones look the same in a file
# picker. On 2026-10-08 the previous day's CV went out on a reply for that reason.
DEFAULT_STAGING_DIR = os.path.join("~", "Documents", "to-send")
# Only a folder carrying this marker is ever emptied, so pointing the override at an
# ordinary folder cannot delete what is in it.
STAGING_MARKER = ".open-draft-staging"
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INTRODUCERS_FILE = os.path.join(REPO_ROOT, "data", "introducers.txt")
# A problem string that STARTS with this means the files were staged and only the Finder
# step failed. Matched by prefix, so a path that happens to contain the words cannot trip it.
FINDER_FAILED = "staged, but Finder could not be opened"


def record_draft(form=None, mode=None, cc=None):
    """Keep the exact draft under an ID before it leaves, and say how to confirm it.

    Returns the capture id, or None when the capture failed. Never stops the draft from
    opening: a capture that fails is reported and skipped. `form` (from classify) puts the
    contact, channel, mode and cc in the capture's meta, and the roster Email as its address.
    """
    try:
        with open(DRAFT_FILE, "r", encoding="utf-8") as f:
            text = f.read()
        skill = ""
        if os.path.exists(SOURCE_MARKER):
            with open(SOURCE_MARKER, "r", encoding="utf-8") as f:
                skill = (f.read().splitlines() or [""])[0].strip()
        extra = {}
        if form is not None:
            extra = {"contact": form["contact"], "channel": form["channel"], "mode": mode,
                     "cc": cc or "", "to": form["stored_to"]}
        capture_id = draft_capture.capture(text, kind="email", skill=skill, **extra)
        waiting = len(draft_capture.pending(kind="email"))
    except Exception as exc:
        print(f"\nWARNING: draft was NOT captured ({exc}). It still opens; there will be "
              f"no record to compare with what gets sent.")
        return None
    print(f"\nDraft captured as {capture_id}.")
    print("After the user sends it (or decides not to), record which, in ONE of these forms:")
    print(f"  PYTHONIOENCODING=utf-8 python3 tools/draft_capture.py confirm {capture_id} unchanged")
    print(f"  PYTHONIOENCODING=utf-8 python3 tools/draft_capture.py confirm {capture_id} edited "
          f"--body-file <file with the sent text> [--screenshot <image>]")
    print(f"  PYTHONIOENCODING=utf-8 python3 tools/draft_capture.py confirm {capture_id} not-sent")
    print("If he shares a screenshot of the sent mail, transcribe its body to a file exactly, "
          "then use `edited` with --screenshot.")
    print("If the email was revised (edited at send, or earlier drafts replaced in chat), "
          "confirm refuses until you add the edits to memory/lessons.md Section 2 and pass "
          "--lesson \"<text from that row>\", or pass --no-lesson \"<why nothing was learned>\".")
    if waiting > 1:
        print(f"NOTE: {waiting - 1} earlier draft(s) are still unconfirmed "
              f"(`draft_capture.py pending`). Ask the user what happened to them.")
    return capture_id


def consume_draft():
    """Rename the staging file so the next run needs a fresh draft."""
    opened_path = DRAFT_FILE + OPENED_SUFFIX
    try:
        os.replace(DRAFT_FILE, opened_path)
        print(f"\nDraft consumed. File renamed to {os.path.basename(opened_path)}. "
              f"That means compose was opened, not that anything was sent.")
        print("Next run requires a fresh tools/.pending-draft.txt.")
    except OSError as e:
        print(f"\nWARNING: could not rename draft file ({e}). Delete it manually before next run.")


def parse_draft(path):
    with open(path, "r", encoding="utf-8") as f:
        content = f.read()

    to = ""
    cc = ""
    subject = ""
    attachments = []
    body_lines = []
    in_body = False

    for line in content.split("\n"):
        if not in_body:
            if line.startswith("TO:"):
                to = line[3:].strip()
            elif line.startswith("CC:"):
                cc = line[3:].strip()
            elif line.startswith("SUBJECT:"):
                subject = line[8:].strip()
            elif line.startswith("ATTACH:"):
                path_value = line[7:].strip()
                if path_value:
                    attachments.append(path_value)
            elif line.startswith("BODY:"):
                in_body = True
                remainder = line[5:].strip()
                if remainder:
                    body_lines.append(remainder)
        else:
            body_lines.append(line)

    while body_lines and not body_lines[-1].strip():
        body_lines.pop()

    return to, cc, subject, attachments, "\n".join(body_lines)


def parse_blurb_lines(path):
    """BLURBS: header values, in order. Read apart from parse_draft, whose shape callers rely on."""
    out = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f.read().split("\n"):
            if line.startswith("BODY:"):
                break
            if line.startswith("BLURBS:") and line[7:].strip():
                out.append(line[7:].strip())
    return out


# ---- the two forms (G80) and the one writer's log call (G79) -------------------------------------

FORM_LINES = ("CONTACT", "SUMMARY", "CHANNEL", "FOLLOWUP", "LOG-ARTIFACT")
FORMS_TEXT = ("Form A (a roster contact): one CONTACT: <name in data/networking.md>, one SUMMARY:, "
              "a CHANNEL: (email, or linkedin or text for a paste-mode draft), optional "
              "FOLLOWUP: and LOG-ARTIFACT:, and a TO: that is blank or the contact's roster Email. "
              "Form B (personal): CONTACT: none and a TO: that holds only personal recipients.")


class FormError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code, self.message = code, message


def header_values(path):
    """{NAME: [values]} for the five form lines above BODY:, by the rule parse_draft uses."""
    found = {name: [] for name in FORM_LINES}
    with open(path, "r", encoding="utf-8") as f:
        for line in f.read().split("\n"):
            if line.startswith("BODY:"):
                break
            for name in FORM_LINES:
                if line.startswith(name + ":"):
                    found[name].append(line[len(name) + 1:].strip())
    return found


def draft_mode(to, cc, subject):
    if is_reply(subject):
        return "reply"
    return "compose" if (to or cc or subject) else "paste"


def networking_path():
    return main_checkout(Path(REPO_ROOT)) \
        / "data" / "networking.md"


def roster_email(contact):
    """(found, Email cell or "") for the row `contact` names, by networking_write's roster rule."""
    try:
        _, lines = networking_write.load_lines(networking_path())
    except OSError as exc:
        raise FormError("roster_unreadable", f"data/networking.md could not be read ({exc})")
    row = networking_write.find_contact_row(lines, contact)
    if row < 0:
        return False, ""
    cols = (networking_write.parse_cols(lines[row]) + ["—"] * 7)[:7]
    email = cols[6].strip()
    return True, "" if email in ("—", "-") else email


def stored_to(to_header, roster, channel="email"):
    """The address the capture stores for a form-A draft (RULING Q342 b, G89): the contact's
    roster Email read now, for an email draft whose TO is blank or equal to it. Blank (`to -`
    in the marker) for a contact with no roster Email and for a paste-mode draft (CHANNEL
    linkedin or text), which is not in Gmail Sent. The one place that decides it."""
    return roster if channel == "email" else ""


def only_personal(to):
    """The hook's own test (check_draft_voice), so the hook and this tool agree on who is personal."""
    import check_draft_voice
    return check_draft_voice.recipients_all_personal(to, check_draft_voice.load_personal_recipients())


def classify(path, to, cc, subject):
    """Decide form A or form B, or raise FormError (exit 2 before anything happens)."""
    h = header_values(path)
    for name in FORM_LINES:
        if len(h[name]) > 1:
            raise FormError("duplicate_line", f"the draft has {len(h[name])} {name}: lines; "
                            f"each may appear once. {FORMS_TEXT}")
    if not h["CONTACT"]:
        raise FormError("no_contact_line", f"the draft has no CONTACT: line. {FORMS_TEXT}")
    contact = h["CONTACT"][0]
    if contact.casefold() == "none":
        if not only_personal(to):
            raise FormError("not_personal", f"CONTACT: none needs a TO: of only personal "
                            f"recipients (.personal-recipients.txt). {FORMS_TEXT}")
        return {"form": "B", "contact": None, "channel": "email", "mode": draft_mode(to, cc, subject),
                "stored_to": None}
    found, roster = roster_email(contact)
    if not contact or not found:
        raise FormError("unknown_contact", f"CONTACT: {contact!r} names no row of the Contacts "
                        f"table in data/networking.md. {FORMS_TEXT}")
    summary = h["SUMMARY"][0] if h["SUMMARY"] else ""
    if not summary:
        raise FormError("no_summary", f"form A needs a non-empty SUMMARY: line. {FORMS_TEXT}")
    mode = draft_mode(to, cc, subject)
    channel = (h["CHANNEL"][0] if h["CHANNEL"] else "").casefold()
    if mode == "paste":
        if channel not in ("linkedin", "text"):
            raise FormError("channel_required", f"a paste-mode draft (no TO, CC or SUBJECT) needs "
                            f"CHANNEL: linkedin or text. {FORMS_TEXT}")
    elif channel not in ("", "email"):
        raise FormError("channel_mismatch", f"CHANNEL: {channel} is for a paste-mode draft; this "
                        f"one has a TO, CC or SUBJECT. {FORMS_TEXT}")
    channel = channel or "email"
    if to.strip():
        addrs = networking_write._split_addresses(to)
        if len(addrs) != 1 or not roster or addrs[0].lower() != roster.lower():
            raise FormError("to_not_roster_email", f"TO: {to!r} is not the Email cell of "
                            f"{contact}'s row ({roster or 'blank'}). Leave TO: blank or use the "
                            f"roster Email; a different address is a different person. {FORMS_TEXT}")
    return {"form": "A", "contact": contact, "summary": summary, "channel": channel, "mode": mode,
            "followup": h["FOLLOWUP"][0] if h["FOLLOWUP"] else "",
            "artifact": h["LOG-ARTIFACT"][0] if h["LOG-ARTIFACT"] else "none",
            "stored_to": stored_to(to, roster, channel)}


def refuse_pending(contact):
    """G77 c: a contact whose earlier draft is pending gets no second draft. Exit 2."""
    try:
        pending = draft_capture.pending_for(contact)
    except draft_capture.CaptureError as exc:
        print(f"ERROR: {exc}. Nothing was opened.")
        sys.exit(2)
    if pending:
        print(f"ERROR: {contact} already has a pending draft: "
              f"{', '.join(m['id'] for m in pending)}. Nothing was opened.")
        print("Settle it first, then run this again:")
        for cid in [m["id"] for m in pending][:1]:
            print(f"  draft_capture.py confirm {cid} unchanged   (it was sent as drafted)")
            print(f"  draft_capture.py confirm {cid} edited ...  (it was sent, revised)")
            print(f"  draft_capture.py confirm {cid} not-sent    (it was replaced or dropped)")
        sys.exit(2)


def refuse_unread_thread(subject):
    """A reply is refused until this session has read the thread it answers. Exit 2."""
    if gmail_fetch.thread_was_read(subject):
        return
    print("ERROR: thread_not_read: this session has not read the thread of this reply in the last "
          f"{gmail_fetch.MAIL_READ_HOURS} hours, so newer messages in it may be unanswered.")
    print("Nothing was opened, captured or written, and the draft file was not consumed.")
    print("Search for the thread by its subject without Re:, with the query put in by file:")
    print('  PYTHONIOENCODING=utf-8 python3 tools/gmail_fetch.py --all-mail '
          '--search "$(cat -- <file:query>)" --body')
    print("Read what it prints, correct the draft if the thread has moved on, then run this again.")
    sys.exit(2)


def networking_log_argv(name, date_, typ, summary, content, followup=None, artifact=None,
                        capture=None, check=False):
    """The log call as an argument list, never a shell string. Values use --flag=value so one
    that starts with a dash is not read as a flag. No address, CC set, hash or time is passed
    (G77): log derives them from the capture and its own clock."""
    argv = [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                         "networking_write.py"),
            "--repo-root", str(main_checkout(Path(REPO_ROOT))),
            "log", name, f"--date={date_}", f"--type={typ}", f"--summary={summary}",
            f"--content={content}"]
    if followup:
        argv.append(f"--followup={followup}")
    if artifact is not None:
        argv.append(f"--artifact={artifact}")
    argv += ["--direction", "none", "--no-todo"]
    if capture:
        argv += ["--capture", capture]
    if check:
        argv.append("--check")
    return argv


def run_log(argv):
    """(ok, code or message) from one networking_write.py call, by its last JSON line."""
    r = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8")
    try:
        out = json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return False, f"log_failed: exit {r.returncode}, no JSON ({r.stderr.strip()[:200]})"
    if r.returncode == 0 and out.get("status") == "ok":
        return True, ""
    return False, f"{out.get('code', 'log_failed')}: {out.get('message', '')}".strip()


def preflight(form, body):
    """G79 step 1: the same log call with --check and without --capture. Every refusal the log
    would give stops the open with nothing written."""
    argv = networking_log_argv(form["contact"], date.today().strftime("%Y-%m-%d"), form["channel"],
                               form["summary"], body, form["followup"], check=True)
    return run_log(argv)


def log_entry_for_capture(capture_id):
    """G79 step 4 and `--log ID`: write the plain entry and link for a capture, rebuilding the
    call from its stored draft-v0.txt and meta. Returns (ok, code: message). Refuses a capture
    with no contact or one already linked."""
    try:
        meta = draft_capture.read_meta(capture_id)
        want = draft_capture.rebuild_log_values(capture_id)
        stored = (draft_capture.store_dir() / capture_id / draft_capture.DRAFT_NAME).read_text(
            encoding="utf-8")
    except (OSError, ValueError):
        return False, f"capture_not_found: no draft capture {capture_id!r}"
    if not meta.get("contact"):
        return False, f"capture_has_no_contact: capture {capture_id} names no contact"
    if meta.get("networking"):
        return False, f"capture_already_linked: capture {capture_id} is already logged"
    artifact = draft_capture._header(stored, "LOG-ARTIFACT") or "none"
    return run_log(networking_log_argv(meta["contact"], want["date"], want["type"], want["summary"],
                                       want["content"], want["followup"], artifact, capture_id))


def introducer_addresses(path=None):
    path = path or INTRODUCERS_FILE
    if not os.path.exists(path):
        return set()
    with open(path, "r", encoding="utf-8") as f:
        return {ln.strip().lower() for ln in f if ln.strip() and not ln.startswith("#")}


def blurb_gate(to, cc, blurb_paths, body, root=None, introducers=None):
    """Reasons to refuse staging; [] means the draft may open."""
    root = root or REPO_ROOT
    listed = introducer_addresses() if introducers is None else introducers
    recipients = {addr.lower() for _, addr in getaddresses([to or "", cc or ""]) if addr}
    problems = []
    if recipients & listed and not blurb_paths:
        problems.append("this recipient forwards blurbs on the owner's behalf "
                        "(data/introducers.txt), so the draft needs a BLURBS: line naming the blurb file")
    for p in blurb_paths:
        full = p if os.path.isabs(p) else os.path.join(root, p)
        problems += role_brief.gate(role_brief.Path(root), role_brief.Path(full), body)
    return problems


def copy_file_to_clipboard(file_path):
    """Copy a file (not its contents) to the macOS clipboard so Cmd+V in Gmail compose attaches it."""
    abs_path = os.path.abspath(os.path.expanduser(file_path))
    if not os.path.exists(abs_path):
        return False, f"file not found: {abs_path}"
    # The path goes to osascript as argv, never into the script text (outside_text.osascript_argv).
    result = subprocess.run(
        outside_text.osascript_argv(
            ['tell app "Finder" to set the clipboard to (POSIX file (item 1 of argv))'], abs_path),
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return False, result.stderr.strip() or "osascript failed"
    return True, abs_path


def copy_text_to_clipboard(text):
    """Copy plain text to the macOS clipboard, then read it back.

    pbcopy's exit code is not evidence: a LinkedIn draft once reported success while the
    clipboard still held the previous email (infrastructure-defects D2). Only a pbpaste
    that returns exactly `text` counts.
    """
    if not text.strip():
        return False  # an empty body delivers nothing, so it must not consume the draft
    try:
        if subprocess.run(["pbcopy"], input=text, text=True).returncode != 0:
            return False
        back = subprocess.run(["pbpaste"], capture_output=True, text=True)
    except FileNotFoundError:
        return False
    return back.returncode == 0 and back.stdout == text


def staging_dir():
    return os.path.abspath(os.path.expanduser(
        os.environ.get("OPEN_DRAFT_STAGING_DIR") or DEFAULT_STAGING_DIR))


def reveal_in_finder(path):
    result = subprocess.run(["open", "-R", path], capture_output=True)
    if result.returncode != 0:
        raise OSError(f"open -R exited {result.returncode}")


def stage_attachments(attachments, directory=None, reveal=None):
    """Leave the staging folder holding copies of exactly these files, and nothing else.

    Returns (staged_paths, problems). Never raises: the draft still opens if staging fails.
    """
    directory = directory or staging_dir()
    marker = os.path.join(directory, STAGING_MARKER)
    staged, problems = [], []
    if os.path.islink(directory):
        # Emptying a symlinked folder would delete files in whatever it points at.
        return [], [f"{directory} is a symlink, so nothing was staged. Point "
                    f"OPEN_DRAFT_STAGING_DIR at a real folder."]
    try:
        if not os.path.isdir(directory):
            os.makedirs(directory)
            with open(marker, "w", encoding="utf-8") as f:
                f.write("Emptied and refilled by tools/open_draft.py on every draft.\n")
        elif not os.path.exists(marker):
            if os.listdir(directory):
                return [], [f"{directory} already holds files and was not created by this "
                            f"tool, so nothing was staged. Empty it or set "
                            f"OPEN_DRAFT_STAGING_DIR to another folder."]
            with open(marker, "w", encoding="utf-8") as f:
                f.write("Emptied and refilled by tools/open_draft.py on every draft.\n")
        for name in os.listdir(directory):
            old = os.path.join(directory, name)
            if name != STAGING_MARKER and os.path.isfile(old):
                os.remove(old)
        for i, a in enumerate(attachments):
            src = os.path.abspath(os.path.expanduser(a))
            if not os.path.isfile(src):
                problems.append(f"file not found, not staged: {src}")
                continue
            base = os.path.basename(src)
            name, n = base, i + 1
            while os.path.exists(os.path.join(directory, name)):
                name, n = f"{n}-{base}", n + 1
            dest = os.path.join(directory, name)
            shutil.copy2(src, dest)
            staged.append(dest)
    except OSError as exc:
        problems.append(f"staging failed ({exc})")
    if staged:
        try:
            (reveal or reveal_in_finder)(staged[0])
        except OSError as exc:
            problems.append(f"{FINDER_FAILED} ({exc})")
    return staged, problems


def report_staging(attachments):
    """Stage the draft's attachments and say where they are. Returns the staged paths."""
    staged, problems = stage_attachments(attachments)
    if staged:
        print(f"\nAttachment staged. {os.path.dirname(staged[0])} now holds only:")
        for path in staged:
            print(f"  - {os.path.basename(path)}  ({os.path.getsize(path):,} bytes)")
        if any(problem.startswith(FINDER_FAILED) for problem in problems):
            print("Open that folder yourself and drag from there.")
        else:
            print("Finder is open on it. Drag from there.")
    for problem in problems:
        print(f"  WARNING: {problem}")
    return staged


def is_reply(subject):
    """Detect a reply subject (case-insensitive 'Re:' prefix)."""
    s = subject.strip().lower()
    return s.startswith("re:") or s.startswith("re :")


def thread_search_url(to, subject):
    """A Gmail search URL that lands on the thread this reply belongs to.

    Searches by the subject with its Re:/Fwd: prefixes stripped, narrowed to the
    first recipient address when one parses. Gmail has no escape for a double quote
    inside a quoted phrase, so a subject containing one is searched as its words,
    which is looser but never a different subject.
    """
    base = re.sub(r"^\s*((re|fwd?)\s*:\s*)+", "", subject, flags=re.I).strip()
    if '"' in base:
        words = re.sub(r"[\"()]", " ", base).split()
        query = "subject:(" + " ".join(words) + ")"
    else:
        query = f'subject:"{base}"'
    addresses = [a for _, a in getaddresses([to or ""]) if "@" in a]
    if addresses:
        query += f" (from:{addresses[0]} OR to:{addresses[0]})"
    return "https://mail.google.com/mail/u/0/#search/" + urllib.parse.quote(query, safe="")


def handle_reply(to, subject, body, attachments):
    """
    Reply path: Gmail compose URL doesn't thread into existing conversations
    (only prepends 'Re:' to the subject, opens a new compose window). For replies,
    we pbcopy the body and open a Gmail search for the thread, so the user lands
    on it, hits Reply and pastes. Nothing is ever saved to Gmail Drafts; on
    2026-10-28 the old print-only path read as "the draft is not in Gmail".
    """
    print("REPLY MODE — this draft is not in Gmail Drafts. The body is on your clipboard;")
    print("the thread opens in Gmail: hit Reply on the newest message and paste.")
    print()
    print(f"  Original recipient: {to or '(unset — find by sender)'}")
    print(f"  Subject:            {subject}")
    print(f"  Body:               {len(body)} characters")
    print()

    copied = copy_text_to_clipboard(body)
    if copied:
        url = thread_search_url(to, subject)
        print("Body copied to clipboard (read back and verified). Next steps:")
        print("  1. Gmail opens on a search for the thread (opening now)")
        print("  2. Open the thread and hit Reply on the most recent message")
        print("  3. Cmd+V to paste the body")
        print("  4. Review, then Send")
        print(f"  Search URL: {url}")
        webbrowser.open(url)
    else:
        print_copy_failure(body)

    if attachments:
        print()
        print(f"NOTE: {len(attachments)} attachment(s) listed. Replies-via-paste don't")
        print("auto-attach. After pasting the body, drag the file in. Source:")
        for a in attachments:
            print(f"  - {a}")
        report_staging(attachments)
    return copied


def handle_paste_only(body, attachments):
    """No TO, no CC and no SUBJECT: not an email (a LinkedIn message, or another channel).

    Before this existed such a draft fell into compose mode, opened a Gmail window and put
    nothing on the clipboard (infrastructure-defects D2). Now it opens nothing.
    """
    print("PASTE MODE: no recipient, no CC and no subject, so this is not an email.")
    print(f"  Body: {len(body)} characters")
    print()
    copied = copy_text_to_clipboard(body)
    if copied:
        print("Body copied to clipboard (read back and verified). Paste it into LinkedIn,")
        print("or wherever it is going. Nothing was opened.")
    else:
        print_copy_failure(body)
    if attachments:
        report_staging(attachments)
    return copied


def print_copy_failure(body):
    print("WARNING: the clipboard does not hold this body (pbcopy failed or read back")
    print("different text). The draft is NOT consumed. Body below, copy it manually:")
    print()
    print(body)


def main():
    if not os.path.exists(DRAFT_FILE):
        print("No pending draft found.")
        print("Generate one first with /cold-outreach, /follow-up, /draft-email, or /apply.")
        sys.exit(1)

    age = time.time() - os.path.getmtime(DRAFT_FILE)
    if age > STALE_AFTER_SECONDS:
        print(f"ERROR: .pending-draft.txt is {int(age)}s old (limit: {STALE_AFTER_SECONDS}s).")
        print("This file is likely stale from a previous session. Refusing to send to avoid")
        print("opening the wrong draft. Re-write tools/.pending-draft.txt, then re-run.")
        sys.exit(2)

    to, cc, subject, attachments, body = parse_draft(DRAFT_FILE)

    # G80: the form is decided before the blurb gate and before anything opens.
    try:
        form = classify(DRAFT_FILE, to, cc, subject)
    except FormError as exc:
        print(f"ERROR: {exc.code}: {exc.message}")
        print("Nothing was opened, captured or written, and the draft file was not consumed.")
        sys.exit(2)
    if form["mode"] == "reply":
        refuse_unread_thread(subject)
    if form["form"] == "A":
        refuse_pending(form["contact"])          # G77 c, before the --check call

    problems = blurb_gate(to, cc, parse_blurb_lines(DRAFT_FILE), body)
    if problems:
        print("ERROR: the blurbs in this draft did not pass tools/role_brief.py. Nothing was opened.")
        for p in problems:
            print(f"  - {p}")
        sys.exit(2)

    if form["form"] == "A":                      # G79 step 1: every refusal log would give
        ok, why = preflight(form, body)
        if not ok:
            print(f"ERROR: the log of this draft would be refused ({why}). Nothing was opened, "
                  f"captured or written, and the draft file was not consumed.")
            sys.exit(2)

    mode = form["mode"]
    if mode in ("reply", "paste"):
        if mode == "reply":
            copied = handle_reply(to, subject, body, attachments)
        else:
            copied = handle_paste_only(body, attachments)
        if copied:  # a paste mode delivers nothing until the clipboard holds the body
            finish(form, mode, cc)
        return

    params = {"view": "cm", "fs": "1"}
    if to:
        params["to"] = to
    if cc:
        params["cc"] = cc
    if subject:
        params["su"] = subject
    if body:
        params["body"] = body

    query = urllib.parse.urlencode(params, quote_via=urllib.parse.quote)
    url = f"https://mail.google.com/mail/?{query}"

    print("Opening draft in Gmail...")
    print(f"  To:      {to or '(fill in)'}")
    if cc:
        print(f"  Cc:      {cc}")
    print(f"  Subject: {subject or '(none)'}")
    print(f"  Body:    {len(body)} characters")

    if attachments:
        print(f"  Attach:  {len(attachments)} file(s)")
        for a in attachments:
            print(f"    - {a}")
        last = attachments[-1]
        ok, info = copy_file_to_clipboard(last)
        if ok:
            print()
            print(f"PDF copied to clipboard: {os.path.basename(info)}")
            print("Switch to the Gmail compose tab and press Cmd+V to attach.")
            if len(attachments) > 1:
                print(f"(Note: {len(attachments) - 1} earlier attachment(s) were not copied. "
                      "Attach this one, then re-run with the others or drag from Finder.)")
        else:
            print(f"  WARNING: could not copy to clipboard ({info}). Drag the file in from Finder.")
        report_staging(attachments)

    webbrowser.open(url)

    finish(form, mode, cc)


def finish(form, mode, cc):
    """G79 steps 3 and 4: capture the draft, then write its one plain entry and link."""
    capture_id = record_draft(form if form["form"] == "A" else None, mode, cc)
    if form["form"] == "B":
        consume_draft()
        return
    if capture_id is None:
        consume_draft()
        print("ERROR: the draft was not captured, so no entry was written. The draft is open; "
              "a send made from it is logged as a real send after it happens.")
        sys.exit(1)
    ok, why = log_entry_for_capture(capture_id)
    consume_draft()
    if not ok:
        print(f"ERROR: the draft is captured as {capture_id} but its log entry was refused: {why}")
        print("Recover it with:")
        print(f"  PYTHONIOENCODING=utf-8 python3 tools/open_draft.py --log {capture_id}")
        sys.exit(1)
    print(f"Logged a plain entry for {form['contact']} (capture {capture_id}).")


def recover(capture_id):
    """`open_draft.py --log ID`: write the entry for a capture whose log step failed."""
    ok, why = log_entry_for_capture(capture_id)
    if not ok:
        print(f"ERROR: {why}")
        return 1
    print(f"Logged the entry for capture {capture_id}.")
    return 0


def cli(argv):
    if not argv:
        main()
        return 0
    if len(argv) == 2 and argv[0] == "--log":
        return recover(argv[1])
    print("usage: open_draft.py            open tools/.pending-draft.txt\n"
          "       open_draft.py --log ID   write the entry for a captured draft")
    return 2


if __name__ == "__main__":
    sys.exit(cli(sys.argv[1:]))
