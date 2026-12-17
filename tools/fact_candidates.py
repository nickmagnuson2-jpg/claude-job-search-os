#!/usr/bin/env python3
"""fact_candidates.py: transcripts -> typed operator messages -> candidate facts with provenance.

RESEARCH TOOL, run by hand: no skill, hook or launchd job invokes it. It was carried to main
(owner ruling Q-J, 2026-12-11) so the knowledge-base plan can measure transcript extraction.
Messages the owner queued while a session was busy are not extracted or counted: the loader
returns typed user lines only.

FOUR STAGES, each a subcommand, each writing JSONL and printing a JSON summary:

  messages   Typed operator messages from Claude Code transcripts. The sealed filter runs
             FIRST, inside the imported loader (run_metrics), never in this file: a message
             in or within 5 typed turns of a sealed touch is dropped, and the summary reports
             how many were dropped and why. Text of dropped messages is never written.
  requests   Message Batches request lines. The instruction block is frozen text, the same
             in every request. It is not marked for prompt caching: at about 300 tokens it is
             under the minimum length the API reuses (review finding 10). NO MODEL CALL HERE.
  parse      Batch results -> candidate records. Each record gets provenance from the message
             row (session, line, uuid, date) and source_rank. A record whose source_span is not
             a literal substring of its message, or whose value has a word (other than a short
             list of function words) missing from that span, or no such word at all, is
             REJECTED and counted, never repaired: the span is the only check that the model
             did not invent the fact. The check is word containment, not their order: a
             span holding the value's words in another order, or a negation in the quote
             that the value drops, still passes (Fable r3 F2, an owner question).
             NONE and SENSITIVE records carry no fact and skip both checks (both are
             blanked on output).
  score      Candidates vs a gold set: precision, recall, F1, with the matcher written out.

WHAT STAYS WITH THE CALLER: which transcript folders, the date window, the model, the output
paths. Output paths inside the repo must be gitignored (operator text is personal data and
this repo is public): run_metrics.check_out_path enforces it.

Exit codes: 0 ok | 1 bad input | 2 refused output path.
"""
from __future__ import annotations

import argparse
import collections
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import count_report  # noqa: E402
import extract_decisions  # noqa: E402  (shared transcript machinery prefixes)
import run_metrics  # noqa: E402  (sealed-filtered loader + check_out_path)

SOURCE_RANK = "operator-typed"
TYPES = ("role_title", "role_dates", "education", "employment_status", "comp", "location",
         "target_roles", "story", "person", "company_context", "position", "preference",
         "ruling", "other_fact", "NONE", "SENSITIVE")
FIELDS = ("type", "subject", "attribute", "value", "form", "source_span", "valid_from",
          "supersedes")
MIN_CHARS = 15
MATCH_THRESHOLD = 0.35
MAX_TOKENS = 4096   # a 1024 cap cut off fact-dense replies, which then lost every record
# NONE has no content; SENSITIVE is blank by design, so it can never match. Both are left out
# of precision and recall, and score() reports how many there were (Fable r1 F1).
UNSCORED = ("NONE", "SENSITIVE")

INSTRUCTIONS = """You extract durable facts from one message a user typed to a coding agent.
A record is something a future agent should be able to look up and rely on next week. Skip
instructions that only apply to the current moment, questions and acknowledgements. If the
message holds nothing durable, return [{"type": "NONE"}].

Atomic: one subject, one attribute, one value per record.

Return ONLY a JSON array of objects with keys:
type (one of: """ + ", ".join(TYPES) + """),
subject, attribute, value (plain words; keep names, numbers and titles verbatim),
form (only if the message gives more than one correct wording or says which wording suits
which audience; else ""), source_span (the shortest EXACT substring of the message that
supports the record; every word of value except words like "the", "of", "a" must appear in
source_span, so copy the value from it and do not paraphrase: a record that breaks this is
discarded), valid_from (YYYY-MM-DD the fact starts to hold if stated; else the
message date), supersedes (what earlier statement it replaces, if the message says so; else "").

Therapy, family relationships, health or mental health: return type SENSITIVE with every other
field "". Do not invent facts the message does not state."""


def _write_jsonl(path: Path, rows) -> int:
    n = 0
    with open(path, "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
            n += 1
    return n


def _read_jsonl(path: Path) -> list[dict]:
    rows = []
    with open(path, encoding="utf-8") as fh:
        for ln, line in enumerate(fh, 1):
            if line.strip():
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError as e:
                    raise SystemExit(f"fact_candidates: {path}:{ln}: bad JSON ({e})") from None
    return rows


# ---------------------------------------------------------------- requests

_ID_BAD = re.compile(r"[^A-Za-z0-9_-]")


def custom_id(mid: str) -> str:
    """The Message Batches id for a message: the API allows ^[a-zA-Z0-9_-]{1,64}$ only."""
    cid = _ID_BAD.sub("_", mid)
    if not 1 <= len(cid) <= 64:
        raise ValueError(f"custom_id out of range for {mid!r}")
    return cid


def build_request(msg: dict, model: str, max_tokens: int = MAX_TOKENS) -> dict:
    return {
        "custom_id": custom_id(msg["mid"]),
        "params": {
            "model": model,
            "max_tokens": max_tokens,
            "system": [{"type": "text", "text": INSTRUCTIONS}],
            "messages": [{"role": "user",
                          "content": f"Message date: {msg['date']}\n\nMessage:\n{msg['text']}"}],
        },
    }


# ---------------------------------------------------------------- parse

_DECODER = json.JSONDecoder()


def parse_model_text(text: str) -> list | None:
    """The first complete JSON array of objects in a model reply; failing that, the first
    complete JSON array; None if there is none. Each `[` is tried in turn, so brackets in the
    prose around the reply do not discard it (review finding 4)."""
    text = text or ""
    first = None
    i = text.find("[")
    while i != -1:
        try:
            val, _ = _DECODER.raw_decode(text, i)    # from a `[`, only ever a list
        except json.JSONDecodeError:
            pass
        else:
            if val and all(isinstance(v, dict) for v in val):
                return val
            if first is None:
                first = val
        i = text.find("[", i + 1)
    return first


def check_record(rec, msg_text: str) -> str | None:
    """Rejection reason, or None if the record is usable."""
    if not isinstance(rec, dict):
        return "not_object"
    t = rec.get("type")
    if t not in TYPES:
        return "bad_type"
    if t in ("NONE", "SENSITIVE"):
        return None
    if any(not isinstance(rec.get(k) or "", str) for k in FIELDS):
        return "bad_field_type"   # untrusted reply: a wrong JSON type is counted, never fatal
    span = rec.get("source_span") or ""
    if not span.strip():
        return "empty_span"
    if span not in msg_text:
        return "span_not_in_message"
    if not str(rec.get("value") or "").strip():
        return "empty_value"
    need = _words(rec.get("value")) - _STOPWORDS
    if not need:
        return "value_has_no_content_word"   # only function words or punctuation: uncheckable
    if not need <= _words(span):
        return "value_not_in_span"   # every content word of the value must be in the quote
    return None


def candidates_from(results: list[dict], messages: dict[str, dict]) -> tuple[list[dict], dict]:
    out, counts = [], collections.Counter()
    by_cid = {custom_id(k): v for k, v in messages.items()}
    if len(by_cid) != len(messages):
        raise ValueError("two message ids map to one custom_id")
    for res in results:
        msg = by_cid.get(res.get("custom_id"))
        mid = msg["mid"] if msg else None
        if msg is None:
            counts["unknown_message"] += 1
            continue
        body = res.get("result") or {}
        if body.get("type") != "succeeded":
            counts["request_" + str(body.get("type"))] += 1
            continue
        reply = body.get("message") or {}
        if reply.get("stop_reason") == "max_tokens":
            counts["truncated_reply"] += 1     # re-request with a larger --max-tokens
            continue
        content = reply.get("content")
        blocks = content if isinstance(content, list) else []
        text = "".join(t for b in blocks if isinstance(b, dict)
                       for t in [b.get("text")] if isinstance(t, str))   # Codex r3 F1
        recs = parse_model_text(text)
        if recs is None:
            counts["unparseable_reply"] += 1
            continue
        if not recs:                       # [] instead of [{"type": "NONE"}]: still counted
            counts["empty_reply"] += 1
        for rec in recs:
            why = check_record(rec, msg["text"])
            if why:
                counts["rejected_" + why] += 1
                continue
            row = {k: (rec.get(k) or "") for k in FIELDS}
            if row["type"] in UNSCORED:        # NONE and SENSITIVE carry no fact: blank
                row = {"type": row["type"], **{k: "" for k in FIELDS if k != "type"}}
            elif not row["valid_from"]:
                row["valid_from"] = msg["date"]
            row.update({"mid": mid, "session": msg["session"], "line": msg["line"],
                        "uuid": msg["uuid"], "date": msg["date"], "source_rank": SOURCE_RANK})
            out.append(row)
            counts["kept_" + row["type"]] += 1
    return out, dict(counts)


# ---------------------------------------------------------------- score

# Words a value may hold without the quote holding them. Owner ruling 2026-12-17 ("all content
# words"): every OTHER word of the value must be in source_span, so this list only ever excuses
# a word, and a word missing from it is checked, never let through. Negations (no, not) are left
# out on purpose, so a negation in the value must be quoted. A negation in the quote that the
# value drops is NOT checked (Fable r3 F2/F3; see the module docstring).
_STOPWORDS = frozenset((
    "a", "an", "and", "as", "at", "be", "by", "for", "from", "i", "in", "is", "it", "my",
    "of", "on", "or", "that", "the", "this", "to", "was", "we", "with"))


def _words(s) -> set:
    """Lowercased words in any script, for the value-in-span check. No "$" token: a bare "$"
    matched any other dollar amount (Fable r2 F2). A figure is ONE word with its commas,
    points, unit letters and "%" (150,000 | 1.5 | 150k | 20%), so $10 is not supported by
    $10,000 (Fable r3 F1). Scoring keeps _tok, so figures stay comparable with earlier runs."""
    return set(re.findall(r"\d(?:[\d,.]*\d)?[^\W\d_]*%?|[^\W_]+", str(s or "").lower()))


def _tok(s) -> set:
    return set(re.findall(r"[a-z0-9$]+", str(s or "").lower()))


def _jac(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a | b else 0.0


def similarity(x: dict, y: dict) -> float:
    """max(token Jaccard of subject+attribute+value, overlap of the two source spans)."""
    key = lambda r: _tok(" ".join(str(r.get(k) or "") for k in ("subject", "attribute", "value")))
    a, b = str(x.get("source_span") or "").lower(), str(y.get("source_span") or "").lower()
    if a and b and (a in b or b in a):
        span = min(len(a), len(b)) / max(len(a), len(b))
    else:
        span = _jac(_tok(a), _tok(b))
    return max(_jac(key(x), key(y)), span)


def match_key(mid) -> str:
    """The message uuid in a `mid`. The session-file prefix names whichever copy of a message
    sorted first, which changes when a resumed or forked session is added, so pairing on it
    would turn identical extractions into misses."""
    return str(mid).rsplit(":", 1)[-1]


def match(gold: list[dict], cand: list[dict], threshold: float = MATCH_THRESHOLD):
    """Greedy one-to-one pairing within each message. Both sides carry `mid`
    (<session-file prefix>:<message uuid>, the id parse emits and the gold set carries) and
    are paired on its uuid (match_key). A row without `mid` is an error, never a silent
    non-match (Codex r1 F1)."""
    def by_msg(rows):
        d = collections.defaultdict(list)
        for r in rows:
            if r.get("type") not in TYPES:   # left out or miscounted silently (finding 5)
                raise ValueError(f"record without a known type: {r.get('type')!r}, "
                                 f"keys {sorted(r)[:6]}")
            if r.get("type") in UNSCORED:
                continue
            if not r.get("mid"):
                raise ValueError(f"record without mid: {sorted(r)[:6]}")
            d[match_key(r["mid"])].append(r)
        return d
    G, C = by_msg(gold), by_msg(cand)
    pairs = []
    for k in set(G) | set(C):
        g, c = G.get(k, []), C.get(k, [])
        ranked = sorted(((similarity(x, y), i, j) for i, x in enumerate(g)
                         for j, y in enumerate(c)), reverse=True)
        used_g, used_c = set(), set()
        for s, i, j in ranked:
            if s < threshold:
                break
            if i in used_g or j in used_c:
                continue
            used_g.add(i)
            used_c.add(j)
            pairs.append((g[i], c[j], s))
    n_gold = sum(len(v) for v in G.values())
    n_cand = sum(len(v) for v in C.values())
    return pairs, n_gold, n_cand


def score(gold: list[dict], cand: list[dict], threshold: float = MATCH_THRESHOLD) -> dict:
    pairs, ng, nc = match(gold, cand, threshold)
    m = len(pairs)
    p = m / nc if nc else 0.0
    r = m / ng if ng else 0.0
    sens = lambda rows: sum(1 for r in rows if r.get("type") == "SENSITIVE")
    return {"gold_records": ng, "candidate_records": nc, "matched": m,
            "sensitive_gold": sens(gold), "sensitive_candidates": sens(cand),
            "precision": round(p, 3), "recall": round(r, 3),
            "f1": round(2 * p * r / (p + r), 3) if p + r else 0.0,
            "type_agreement_on_matched": round(
                sum(1 for x, y, _ in pairs if x.get("type") == y.get("type")) / m, 3) if m else 0.0,
            "matcher": f"greedy one-to-one per message, similarity >= {threshold}"}


# ---------------------------------------------------------------- messages
# The gold set was drawn with a stricter "typed" rule than run_metrics' default: machine-made
# user records (peer messages, task notifications, bash echo, skill bodies) are not the
# operator's words, and injected blocks are stripped before length is measured. That rule is
# POLICY for this extractor, so it lives here and is passed to the loader as is_typed.

# The harness markers both transcript readers drop come from extract_decisions, so the two
# lists cannot drift (review finding 9). The extras are this extractor's stricter rule.
EXTRA_MACHINE_PREFIX = ("<task-notification", "Another Claude session", "<bash-",
                        "<local-command", "Caveat:", "This session is being continued",
                        "Base directory for this skill", "<system-reminder", "<tick",
                        "<scheduled", "<user-prompt-submit-hook", "<cross-session-message")
MACHINE_PREFIX = extract_decisions.NOISE_PREFIXES + tuple(
    p for p in EXTRA_MACHINE_PREFIX if p not in extract_decisions.NOISE_PREFIXES)
_STRIP = [re.compile(p, re.S) for p in (
    r"<system-reminder>.*?</system-reminder>",
    r"<pasted_content[^>]*>.*?</pasted_content[^>]*>",
    r"\[Pasted text #\d+[^\]]*\]",
    r"<local-command-stdout>.*?</local-command-stdout>")]
_CMD_ARGS = re.compile(r"<command-args>(.*?)</command-args>", re.S)


def clean_text(text: str) -> str:
    """The operator's own words: slash commands reduce to their args, injected blocks go."""
    if "<command-name>" in text:
        m = _CMD_ARGS.search(text)
        text = m.group(1) if m else ""
    for p in _STRIP:
        text = p.sub("", text)
    return text.strip()


def _content_text(rec: dict) -> str:
    c = (rec.get("message") or {}).get("content")
    if isinstance(c, str):
        return c
    if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in c or []):
        return ""
    return "\n".join(b.get("text", "") for b in c or []
                     if isinstance(b, dict) and b.get("type") == "text")


def is_operator_typed(rec: dict) -> bool:
    if rec.get("type") != "user" or rec.get("isMeta") or rec.get("isSidechain"):
        return False
    if rec.get("isCompactSummary") or rec.get("toolUseResult") is not None:
        return False
    if rec.get("entrypoint") == "sdk-cli":
        return False
    origin = rec.get("origin")
    if isinstance(origin, dict) and origin.get("kind") not in (None, "human"):
        return False
    t = clean_text(_content_text(rec))
    return bool(t) and not t.startswith(MACHINE_PREFIX)


def collect_messages(transcript_dirs: list[Path], since: str | None, min_chars: int):
    """Typed operator messages with the sealed filter applied by run_metrics.
    Returns (rows, summary)."""
    rows, excluded, touches = [], collections.Counter(), collections.Counter()
    typed_total, seen, sealed, loaded = 0, set(), set(), []
    # Pass 1: every file's sealed scan. A resumed or forked session copies history under the
    # same uuids into a file whose own scan need not seal them (a subagent's read is found only
    # beside the original file), so a uuid sealed in ANY file is dropped from all of them.
    for d in transcript_dirs:        # a wrong path would read as zero messages (finding 7)
        if not Path(d).is_dir():
            raise ValueError(f"--transcripts is not a folder: {d}")
        if not any(Path(d).glob("*.jsonl")):
            raise ValueError(f"--transcripts has no *.jsonl transcripts: {d}")
    for d in transcript_dirs:
        for path in sorted(Path(d).glob("*.jsonl")):
            res = run_metrics.nick_messages(path, is_typed=is_operator_typed)
            typed_total += res.typed_total
            excluded["sealed_window"] += res.excluded
            touches.update(res.touches_by_class)
            sealed.update(u for u in res.excluded_uuids if u)
            loaded.append((path, res.kept))
    for path, kept in loaded:
        for m in kept:
            if not m["uuid"]:              # no id to carry an exclusion across copies: fail closed
                excluded["no_uuid"] += 1
                continue
            if m["uuid"] in sealed:
                excluded["sealed_in_another_copy"] += 1
                continue
            if m["uuid"] in seen:          # resumed/forked sessions copy history
                excluded["duplicate_uuid"] += 1
                continue
            seen.add(m["uuid"])
            text = clean_text(m["text"])
            date = str(m.get("ts") or "")[:10]
            if since and date < since:
                excluded["before_since"] += 1
                continue
            if len(text) < min_chars:
                excluded[f"under_{min_chars}_chars"] += 1
                continue
            rows.append({"mid": f"{path.stem[:8]}:{m['uuid']}", "session": path.stem,
                         "line": m.get("line"), "uuid": m["uuid"], "date": date,
                         "text": text})
    return rows, {"typed_total": typed_total, "kept": len(rows),
                  "excluded": dict(excluded), "sealed_touches_by_class": dict(touches)}


# ---------------------------------------------------------------- CLI

def _guard(out: Path, repo: Path) -> None:
    try:
        run_metrics.check_out_path(out, repo)
    except SystemExit as e:
        print(str(e), file=sys.stderr)
        raise SystemExit(2) from None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[1])
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("messages")
    a.add_argument("--transcripts", type=Path, action="append", required=True)
    a.add_argument("--since")
    a.add_argument("--min-chars", type=int, default=MIN_CHARS)
    a.add_argument("--out", type=Path, required=True)
    b = sub.add_parser("requests")
    b.add_argument("--messages", type=Path, required=True)
    b.add_argument("--model", required=True)
    b.add_argument("--out", type=Path, required=True)
    b.add_argument("--max-tokens", type=int, default=MAX_TOKENS)
    c = sub.add_parser("parse")
    c.add_argument("--messages", type=Path, required=True)
    c.add_argument("--results", type=Path, required=True)
    c.add_argument("--out", type=Path, required=True)
    d = sub.add_parser("score")
    d.add_argument("--gold", type=Path, required=True)
    d.add_argument("--candidates", type=Path, required=True)
    d.add_argument("--threshold", type=float, default=MATCH_THRESHOLD)
    args = ap.parse_args(argv)

    if args.cmd == "score":
        try:
            result = score(_read_jsonl(args.gold), _read_jsonl(args.candidates), args.threshold)
        except ValueError as e:
            print(f"fact_candidates: {e}", file=sys.stderr)
            return 1
        print(json.dumps(result, indent=1))
        return 0
    _guard(args.out, args.repo_root)
    if args.cmd == "messages":
        try:
            rows, summary = collect_messages(args.transcripts, args.since, args.min_chars)
        except ValueError as e:
            print(f"fact_candidates: {e}", file=sys.stderr)
            return 1
        _write_jsonl(args.out, rows)
        count_report.report("typed operator turns in --transcripts", summary["typed_total"],
                            summary["kept"], summary["excluded"])
        print(json.dumps(summary, indent=1))
    elif args.cmd == "requests":
        msgs = _read_jsonl(args.messages)
        n = _write_jsonl(args.out, (build_request(m, args.model, args.max_tokens) for m in msgs))
        print(json.dumps({"requests": n, "model": args.model, "max_tokens": args.max_tokens,
                          "instruction_chars": len(INSTRUCTIONS),
                          "message_chars": sum(len(m["text"]) for m in msgs)}, indent=1))
    else:  # parse
        msgs = {m["mid"]: m for m in _read_jsonl(args.messages)}
        cands, counts = candidates_from(_read_jsonl(args.results), msgs)
        n = _write_jsonl(args.out, cands)
        rejected = {k: v for k, v in counts.items() if k.startswith("rejected_")}
        count_report.report("records in model replies", n + sum(rejected.values()), n, rejected)
        print(json.dumps({"candidates": n, "counts": counts}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
