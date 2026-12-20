#!/usr/bin/env python3
"""
check_scope_claim.py -- Stop hook for Claude Code.

Catches a COUNT RATIO stated in chat that nothing in the session counted: "34 of 41
entries are in backticks", "none of the 9 tools is in a plist", "All 16 failures are the
same import error". Memory: feedback_name_the_scope_before_stating_the_conclusion
(CLAUDE.md Hard Rule, 55 fires). Such a number reads exactly like a measurement, and when
it was estimated, recalled or miscounted it propagates into files a later session trusts.
The cure is cheap: count it with a command and quote what the command printed, with its
denominator.

Sibling of tools/check_derived_ratio.py, which takes the shapes where arithmetic happened
in the reply ("12 of 40 (30%)"). This hook takes the bare count shapes and imports that
hook's text and evidence helpers, so the two cannot disagree on what is noise or evidence.
A span check_derived_ratio judges is skipped here, so one claim is never blocked twice.

WHAT IT CATCHES (after stripping fenced code, inline code, blockquotes, quoted spans and
URLs; per sentence)
  S1  N of M / N out of M         "34 of 41 entries", "3 out of the 12 files"
  S2  N/M before a count noun     "17/17 pass", "3/5 files"
  S3  all|each of|none of|zero of|every one of M     "all 16 failures", "none of the 9"
It blocks unless ONE evidence text in the session prints every operand: N and M for S1
and S2, M for S3. Evidence is a tool result, a user message, or text the harness
attached (a queued command's prompt: a subagent hand-back or a cross-session message; an
attached file; an edited file's snippet; a Read truncation banner), which
check_derived_ratio.evidence_texts does not read; see attachment_texts. The assistant's own text is never
evidence: a number Claude wrote earlier is still Claude's number.

WHAT IT DOES NOT CATCH (by design; reach is narrow)
  Not judged: sentences that open as a hypothetical ("If 3 of 10 fail"), questions, a
  target ("the target is 30 of 40"), an ordinal ("step 7 of 22", "round 2 of 3", "day 3
  of 5"), N greater than M, a score ("5 out of 10 points"), dates and line ranges.
  Not caught at all: a scope narrower than the claim when the narrow numbers WERE printed
  (64 files scanned, a corpus-wide conclusion), an unchecked premise, a cause inferred
  from a count, and every claim without a number. Those are most of the rule's fires: of
  about 45 quotable fires, this text check reaches about 4-6 (S12 research, 2026-11-29).
  A pass here is not evidence that a scope was named.

EXIT CODES
  0 -- no count ratio, or every one was printed by a tool, the user or a queued command.
  2 -- at least one with no printed source (an exit-0 warning is invisible in Claude
       Code; tools/HOOK_AUTHORING.md). One correction: count it with a command and quote
       the output with its denominator, or drop the number.

Override for one turn: SCOPE_CLAIM_OVERRIDE=1
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hook_runtime import last_assistant_text, read_payload  # noqa: E402
from check_derived_ratio import (  # noqa: E402
    HYPOTHETICAL, INT, TARGET_BEFORE, _num, _sentences, evidence_texts, find_derived,
    numbers_in, strip_noise)

OVERRIDE_ENV = "SCOPE_CLAIM_OVERRIDE"

# Not glued to a word, a decimal, a separator, a path or a range on the left.
LEFT = r"(?<![\w.,/:#-])"
# A count followed by %, a range dash, a slash or a colon is not a count of M.
RIGHT_STOP = r"(?!\s*(?:%|[-/:]|\.\d))"
ORDINAL = (r"(?:step|steps|phase|part|page|round|item|question|slide|chunk|row|line|day|"
           r"week|wave|batch|claim|fire|rule|chapter|section|stage|level|pass|attempt|"
           r"session|turn|tick|iteration|check|task|commit|sheet|turn)")
SCORE_AFTER = re.compile(r"^\s+(?:points?|stars?|scale|rating|score)\b", re.I)
ORD_BEFORE = re.compile(rf"\b{ORDINAL}\s*#?\s*$", re.I)

N_OF_M = re.compile(
    rf"{LEFT}(?P<n>{INT})\s+(?:of|out\s+of)\s+(?:the\s+)?(?P<m>{INT})\b{RIGHT_STOP}")
N_SLASH_M = re.compile(
    rf"{LEFT}(?P<n>{INT})/(?P<m>{INT})(?![\w/.%-])"
    r"(?=\s+(?:pass(?:ed|ing)?|tests?|files?|rows?|checks?|killed|mutants?|clean|done|"
    r"green|items?|tools?|sessions?|turns?)\b)", re.I)
ALL_M = re.compile(
    rf"\b(?:all|each\s+of|none\s+of|zero\s+of|every\s+one\s+of)\s+"
    rf"(?:the\s+|these\s+|those\s+)?(?P<m>{INT})\b{RIGHT_STOP}", re.I)


def find_claims(text: str) -> list[dict]:
    """Every count ratio in the reply that this hook judges."""
    clean = strip_noise(text)
    owned = [(h["start"], h["end"]) for h in _derived_spans(clean)]
    out = []
    for start, sent in _sentences(clean):
        if not sent.strip() or "?" in sent or HYPOTHETICAL.match(sent):
            continue
        for kind, rx in (("n_of_m", N_OF_M), ("n_slash_m", N_SLASH_M), ("all_m", ALL_M)):
            for m in rx.finditer(sent):
                a, b = start + m.start(), start + m.end()
                if any(s < b and a < e for s, e in owned):
                    continue                       # check_derived_ratio judges this one
                before = sent[:m.start()]
                if TARGET_BEFORE.search(before):
                    continue
                if kind == "all_m":
                    ops = [m.group("m")]
                else:
                    n, mm = m.group("n"), m.group("m")
                    if _num(n) > _num(mm) or ORD_BEFORE.search(before):
                        continue
                    if SCORE_AFTER.match(sent[m.end():]):
                        continue
                    ops = [n, mm]
                out.append({"kind": kind, "operands": ops, "match": m.group(0).strip(),
                            "sentence": sent.strip()[:200]})
    return out


def _derived_spans(clean: str) -> list[dict]:
    """Spans check_derived_ratio would judge, as offsets into the stripped text."""
    spans = []
    for h in find_derived(clean):
        i = clean.find(h["match"])
        if i >= 0:
            spans.append({"start": i, "end": i + len(h["match"])})
    return spans


def attachment_texts(rec: dict) -> list[str]:
    """Text the harness showed the model in an attachment record, which
    check_derived_ratio.evidence_texts does not read:
      queued_command          .prompt   subagent hand-backs, task notifications,
                                        cross-session messages
      file                    .content.file.content   a file the harness attached
      edited_text_file        .snippet  a changed file re-shown after an edit
      read_truncation_notice  .banner   "showing lines 1-331 of 532 total"
    The last two were measured (S12 replay, 2026-11-29): two flagged replies took their
    numbers from them."""
    if not isinstance(rec, dict) or rec.get("type") != "attachment":
        return []
    att = rec.get("attachment")
    if not isinstance(att, dict):
        return []
    kind = att.get("type")
    if kind == "queued_command":
        p = att.get("prompt")
        if isinstance(p, str):
            return [p]
        if isinstance(p, list):
            return [x.get("text") or "" for x in p if isinstance(x, dict)]
        return []
    if kind == "file":
        c = att.get("content")
        f = c.get("file") if isinstance(c, dict) else None
        text = f.get("content") if isinstance(f, dict) else None
        return [text] if isinstance(text, str) else []
    field_name = {"edited_text_file": "snippet", "read_truncation_notice": "banner"}.get(kind)
    text = att.get(field_name) if field_name else None
    return [text] if isinstance(text, str) else []


def evidence_sets(transcript_path: str) -> list[set[float]]:
    """One set of printed numbers per evidence text, kept per text (see `vouched`)."""
    sets: list[set[float]] = []
    try:
        with open(transcript_path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                for t in evidence_texts(rec) + attachment_texts(rec):
                    nums = {_num(s) for s in numbers_in(t)}
                    if nums:
                        sets.append(nums)
    except OSError:
        return []
    return sets


def vouched(claim: dict, evidence) -> bool:
    """True when ONE evidence text prints every operand. Pooling numbers across the
    session clears almost anything by coincidence (check_derived_ratio, round-3 replay)."""
    ops = [_num(o) for o in claim["operands"]]
    return any(all(o in nums for o in ops) for nums in evidence)


def unsourced(text: str, evidence) -> list[dict]:
    return [c for c in find_claims(text) if not vouched(c, evidence)]


def main() -> int:
    if os.environ.get(OVERRIDE_ENV) == "1":
        return 0
    p = read_payload()
    if not p.ok:
        return 0          # fail open: an unreadable payload is not evidence of a claim
    if p.stop_hook_active:
        return 0          # never re-enter our own stop chain
    transcript = p.data.get("transcript_path") or ""
    text = last_assistant_text(transcript)
    claims = find_claims(text) if text else []
    if not claims:
        return 0
    evidence = evidence_sets(transcript)
    bad = [c for c in claims if not vouched(c, evidence)]
    if not bad:
        return 0
    listing = "\n".join(f"  - \"{c['match']}\"  in: {c['sentence']}" for c in bad)
    sys.stderr.write(
        "BLOCKED check_scope_claim: your reply states a count that nothing in this "
        "session counted. No single tool output, user message or queued message printed "
        "these numbers together:\n"
        f"{listing}\n\n"
        "Count it with a command and quote what it printed, with the denominator and how "
        "the denominator was obtained (tools/count_report.py prints a scope line), or drop "
        "the number. If the numbers came from a source this hook cannot see, say where.\n"
        "If this is a false positive, log it:\n"
        "  PYTHONIOENCODING=utf-8 python3 tools/friction_log.py append "
        'check_scope_claim.py "$(cat -- <file:reason>)"\n  (<file:reason> is a path: write the reason, starting with FP:, to a file, then use the path outside_text.py value-path prints for it)\n'
        f"Override for this turn: {OVERRIDE_ENV}=1\n")
    return 2


if __name__ == "__main__":
    sys.exit(main())
