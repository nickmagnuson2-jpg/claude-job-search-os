#!/usr/bin/env python3
"""
check_email_block_in_chat.py -- Stop hook for Claude Code.

Blocks an email body drafted inline in any chat message of the current turn. CLAUDE.md Hard Rule
"Never draft email bodies inline in chat": every outgoing email goes through
/draft-email, /cold-outreach or /follow-up, whose voice gate (check_draft_voice.py)
runs only on the tool-call surface. A draft typed straight into chat bypasses that gate
entirely, and no PreToolUse hook can see chat text. Ruled by Nick 2026-12-02 14:33 (3).

ONE DEFINITION. The email shape is NOT defined here. The Subject:, greeting and signoff
regexes, and the draft-file path patterns, are imported from check_email_via_skill (the
PreToolUse twin over file writes), so the two hooks cannot disagree on what an email or
a draft file looks like. tests/scripts/test_check_email_block_in_chat.py asserts this
file compiles no email regex of its own and that the objects are the twin's.

WHAT IT CATCHES (every assistant message since the last user prompt, fenced and unfenced
text alike; each message judged on its own)
  A block where an opener line (a "Subject:" line or a "Hi <Name>," line) comes before a
  signoff ("Best,"/"Thanks," then the signature line), with at least one non-empty body
  line between them.
  Scope widened from the final message only (P17, 2026-12-02; Fable run 14 F1 on P1): a
  draft written earlier in the turn, followed by a tool call and a short closing message,
  reached the user and passed. Messages before the last user prompt were judged by the
  Stop hook of their own turn, so they are not judged again.

WHAT IT DOES NOT CATCH (by design; reach is narrow)
  Openers and signoffs outside the imported shapes ("Hey Sam", "Cheers"); a body with no
  opener or no signoff; a draft split across two messages. The narrow shape is the
  restraint the PreToolUse twin chose.

EXEMPT (only these two; text Claude wrote in chat is never evidence)
  1. A block whose text, whitespace-normalized, is in a DRAFT FILE this session staged:
     the content of a Write or Edit to a draft path, or a Bash command that redirects
     (>, >>, tee) into one (the skills stage tools/.pending-draft.txt with a heredoc).
     Draft paths are the twin's .pending-draft.txt and skill-archive patterns only, not
     its wider allowlist (networking.md, inbox/). The drafting skills print the staged
     draft UNFENCED under "### Message": the replay of 2026-12-02 found that all 34
     flags of a fenced-only design were that display. A Read or cat of a draft file does
     not exempt; neither does the same text shown in an earlier message.
  2. A fenced /ss transcription: the block's first line is "--- source-read: NAME ---"
     and an image was Read since the last user prompt (an email already sent, read back
     from a screenshot). NAME is not matched to the path, because /ss reads a resized
     scratch copy under another name.

EXIT CODES
  0 -- no email block, an exempt block, stop_hook_active, unreadable payload, override.
  2 -- an email block neither exemption covers (an exit-0 warning is invisible in
       Claude Code; tools/HOOK_AUTHORING.md).

Override for one turn: EMAIL_BLOCK_OVERRIDE=1
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hook_runtime import read_payload  # noqa: E402
from check_email_via_skill import ALLOWLIST_PATTERNS, EMAIL_SHAPE_PATTERNS  # noqa: E402

OVERRIDE_ENV = "EMAIL_BLOCK_OVERRIDE"


def _shape(label_start: str):
    for pattern, name in EMAIL_SHAPE_PATTERNS:
        if name.startswith(label_start):
            return pattern
    raise LookupError(f"check_email_via_skill has no shape named {label_start!r}")


SUBJECT = _shape("Subject:")
GREETING = _shape("Hi <Name>")
SIGNOFF = _shape("Best/Thanks")
DRAFT_PATHS = [p for p in ALLOWLIST_PATTERNS
               if "pending-draft" in p.pattern or "cold-outreach" in p.pattern]
if len(DRAFT_PATHS) != 2:
    raise LookupError("check_email_via_skill draft-path patterns changed shape")

_FENCE_OPEN = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_REDIRECT_TARGET = re.compile(r"(?:>>?|\btee\b(?:\s+-a)?)\s*['\"]?([^\s'\";&|<>()]+)")
_SOURCE_READ = re.compile(r"^--- source-read: (.+?) ---[ \t]*$")
_IMAGE = re.compile(r"\.(?:png|jpe?g|gif|webp|heic)$", re.IGNORECASE)
# Markdown line containers: indentation, blockquote markers, list markers, repeated.
_LINE_CONTAINER = re.compile(r"^(?:[ \t]*(?:>[ \t]?|[-*+][ \t]+|\d{1,3}[.)][ \t]+))*[ \t]*")
_EMPHASIS = re.compile(r"\*\*|__")


def unwrap(text: str) -> str:
    """Text with Markdown line containers and bold markers removed, so a draft shown in a
    blockquote, list, indented block or bold reads as the bare lines the twin's patterns
    anchor on (Fable r1 F1, P0: all four exited 0). Fences are left for split_fences."""
    return "\n".join(_EMPHASIS.sub("", _LINE_CONTAINER.sub("", line, count=1))
                     for line in text.split("\n"))


def _norm(text: str) -> str:
    return " ".join(text.split())


def _str(value) -> str:
    """A transcript field as text: anything that is not a string counts as absent
    (Codex r1b F1: a non-string file_path crashed the hook with exit 1)."""
    return value if isinstance(value, str) else ""


def is_draft_path(path: str) -> bool:
    path = path if path.startswith("/") else "/" + path
    return any(p.search(path) for p in DRAFT_PATHS)


def split_fences(text: str) -> tuple[str, list[str]]:
    """Return (text with fenced blocks blanked out, list of fenced block bodies).

    An unclosed fence runs to the end of the message, as Markdown renders it."""
    outside, blocks, cur, fence = [], [], [], None
    for line in text.split("\n"):
        m = _FENCE_OPEN.match(line)
        if fence is None:
            if m:
                fence, cur = m.group(1), []
                outside.append("")
            else:
                outside.append(line)
        elif m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) \
                and not line.strip()[len(m.group(1)):].strip():
            blocks.append("\n".join(cur))
            fence = None
            outside.append("")
        else:
            cur.append(line)
            outside.append("")
    if fence is not None:
        blocks.append("\n".join(cur))
    return "\n".join(outside), blocks


def email_blocks(text: str) -> list[str]:
    """Every opener..signoff span with a body line between, in opener order."""
    spans = []
    for opener in (SUBJECT, GREETING):
        for om in opener.finditer(text):
            line_end = text.find("\n", om.start())
            if line_end == -1:
                continue
            for sm in SIGNOFF.finditer(text, line_end):
                if text[line_end:sm.start()].strip():
                    spans.append(text[om.start():sm.end()])
                break
    return spans


def stages_draft(command: str) -> bool:
    """True when a shell command redirects or tees into a draft path."""
    return any(is_draft_path(m.group(1)) for m in _REDIRECT_TARGET.finditer(command))


def _is_user_prompt(content) -> bool:
    """A real user message, not a tool result riding on a user record."""
    if isinstance(content, str):
        return True
    return isinstance(content, list) and not any(
        isinstance(c, dict) and c.get("type") == "tool_result" for c in content)


def _is_typed_prompt(rec: dict, content) -> bool:
    """A prompt the user typed: what starts a turn for turn_texts.

    The harness also appends user records the user did not type: system reminders (isMeta),
    task notifications and peer messages (origin.kind other than "human"), and compaction
    summaries (isCompactSummary). They arrive mid-turn and are not prompts (Fable 15.F1).
    This is tools/run_metrics.py is_typed, except that a record with no origin also counts
    as typed here, since older transcripts carry none; is_typed requires origin.kind human.
    """
    if not _is_user_prompt(content):
        return False
    if rec.get("isMeta") or rec.get("isCompactSummary") or rec.get("isSidechain"):
        return False
    origin = rec.get("origin")
    kind = origin.get("kind") if isinstance(origin, dict) else None
    return kind in (None, "human")


def turn_texts(transcript_path: str) -> list[str]:
    """The text of each assistant message since the last user prompt, in order.

    One entry per assistant record that carries text: a string content, or the text blocks
    of a list content joined by newlines. A record with only tool calls adds nothing. A
    prompt the user typed (_is_typed_prompt: not a tool result, not a harness-injected record)
    starts the list again; isSidechain records are skipped. Bytes that are
    not UTF-8 are replaced; a line that is not a JSON object is skipped; a missing or
    unreadable file returns []. Each message is judged on its own, so an opener in one
    message and a signoff in another never form a block."""
    texts: list[str] = []
    if not isinstance(transcript_path, str) or not transcript_path:
        return texts
    try:
        fh = open(transcript_path, encoding="utf-8", errors="replace")
    except OSError:
        return texts
    with fh:
        for line in fh:
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(rec, dict) or rec.get("isSidechain"):
                continue          # a subagent's own records are not this chat (Fable F4)
            msg = rec.get("message")
            msg = msg if isinstance(msg, dict) else {}
            content = msg.get("content")
            role = rec.get("type") or msg.get("role")
            if role == "user":
                if _is_typed_prompt(rec, content):
                    texts = []
                continue
            if role != "assistant":
                continue
            if isinstance(content, str):
                text = content
            elif isinstance(content, list):
                text = "\n".join(c["text"] for c in content if isinstance(c, dict)
                                 and c.get("type") == "text" and isinstance(c.get("text"), str))
            else:
                continue
            if text:
                texts.append(text)
    return texts


def session_evidence(transcript_path: str) -> tuple[list[str], list[str]]:
    """(normalized texts of draft files this session staged, paths of images Read since
    the last user prompt)."""
    drafts, images = [], []
    try:
        fh = open(transcript_path, encoding="utf-8", errors="replace")
    except OSError:
        return drafts, images
    with fh:
        for line in fh:
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            msg = rec.get("message") if isinstance(rec, dict) else None
            content = msg.get("content") if isinstance(msg, dict) else None
            if isinstance(rec, dict) and rec.get("type") == "user" and _is_typed_prompt(rec, content):
                images = []       # an image counts only within the turn that read it
            if not isinstance(content, list):
                continue
            for c in content:
                if not isinstance(c, dict) or c.get("type") != "tool_use":
                    continue
                inp = c.get("input") if isinstance(c.get("input"), dict) else {}
                name, path = c.get("name"), _str(inp.get("file_path"))
                if name in ("Write", "Edit") and path and is_draft_path(path):
                    body = _str(inp.get("content")) or _str(inp.get("new_string"))
                    if body:
                        drafts.append(_norm(body))
                elif name == "Bash" and stages_draft(_str(inp.get("command"))):
                    drafts.append(_norm(_str(inp.get("command"))))
                elif name == "Read" and _IMAGE.search(path) and not rec.get("isSidechain"):
                    images.append(path)   # a subagent's image Read is not the main agent's (2287.F1)
    return drafts, images


def is_ss_transcription(block: str, images: list[str]) -> bool:
    """A fenced block that opens with the /ss source-read marker, in a turn that Read an
    image. The marker's name is not matched to the path: /ss reads a resized scratch copy
    (ss-1217.png for "Screenshot ... 12.17.37 PM.png"; replay 2026-12-02)."""
    first = block.lstrip("\n").split("\n", 1)[0].strip()
    return bool(_SOURCE_READ.match(first)) and bool(images)


def violation(text: str, drafts: list[str], images: list[str]) -> "str | None":
    """The first email block, fenced or not, that no exemption covers."""
    # Fences are parsed on the RAW text, and unwrap() applies only to what is matched. An
    # unwrap before the parse turned an indented block (Markdown: literal code) holding a
    # ``` line and a source-read marker into a real fence, which the /ss exemption then
    # excused (Codex via L10, row 2218 F1, P0).
    outside, fenced = split_fences(text)
    parts = [unwrap(outside)] + [unwrap(b) for b in fenced
                                 if not is_ss_transcription(b, images)]
    for part in parts:
        for hit in email_blocks(part):
            if not any(_norm(hit) in d for d in drafts if d):
                return hit
    return None


def main() -> int:
    if os.environ.get(OVERRIDE_ENV) == "1":
        return 0
    p = read_payload()
    if not p.ok:
        return 0          # fail open: an unreadable payload is not evidence of a draft
    if p.stop_hook_active:
        return 0          # never re-enter our own stop chain
    transcript = p.data.get("transcript_path") or ""
    candidates = []
    for text in turn_texts(transcript):
        outside, fenced = split_fences(text)
        if any(email_blocks(unwrap(part)) for part in [outside] + fenced):
            candidates.append(text)
    if not candidates:
        return 0          # the transcript is read again only when a block is present
    evidence = session_evidence(transcript)
    hit = next((h for h in (violation(t, *evidence) for t in candidates) if h), None)
    if not hit:
        return 0
    excerpt = hit if len(hit) <= 300 else hit[:300] + " ..."
    sys.stderr.write(
        "BLOCKED check_email_block_in_chat: your reply drafts an email inline (an opener, "
        "a body and a signoff) that no draft file staged this session contains:\n\n"
        f"{excerpt}\n\n"
        "CLAUDE.md Hard Rule: outgoing email goes through /draft-email, /cold-outreach or "
        "/follow-up, so the voice gate runs. Remove the draft from the reply and invoke "
        "the skill. If you are showing a staged draft, quote it exactly as the draft file "
        "holds it.\n"
        "If this is a false positive, log it:\n"
        "  PYTHONIOENCODING=utf-8 python3 tools/friction_log.py append "
        'check_email_block_in_chat.py "$(cat -- <file:reason>)"\n  (<file:reason> is a path: write the reason, starting with FP:, to a file, then use the path outside_text.py value-path prints for it)\n'
        f"Override for this turn: {OVERRIDE_ENV}=1\n")
    return 2


if __name__ == "__main__":
    sys.exit(main())
