#!/usr/bin/env python3
"""ask_capture.py -- every question put to the owner in the chat box, and the answer, as one sealed row.

Why this exists (S16, overnight 2026-11-29; output/overnight-112926/S16-ladder-redteam.md): the
decision ladder learned nothing because recording a ruling was a second step an organizer had to
remember. 229 chat-box questions were asked from 11-16 to 11-28 against 56 queue entries; none of
the 20 where the owner went against the "(Recommended)" option was ever queued. Yet the session
transcript already holds every question, the options as displayed, and the owner's answer. This tool
reads that record instead of asking anyone to write a second one.

Two ways in, one row format:
  - `hook`: a PostToolUse hook on AskUserQuestion (wiring staged, not live). It writes rows only
    when tool_response carries an answers map; that payload shape is undocumented (Step 0,
    2026-11-28), so with no map it writes nothing and leaves the question to the backfill.
    It never exits non-zero: a capture failure must never block the owner's answer.
  - `backfill`: reads transcripts (*.jsonl in a project folder) and pairs each AskUserQuestion
    tool_use with its toolUseResult, whose shape is confirmed on 111 of 111 calls.
Rows are keyed by (session, tool_use_id, question index): hook and backfill of one call share a
key and never double count, and a re-ask is always a new row (Grok r1 F1). With no tool_use_id
the key falls back to (session, question, options, answer, index).

What a row says: the options in displayed order; `shown_lean`, the option whose label carries
"(Recommended)" (the lean the owner actually saw, not one stamped when a question was filed); the
picks; and an outcome against the shown lean: agree, extend (the lean plus more), overturn,
free-text (typed answer, never auto-scored), unscored (no lean shown) or no-answer.

Usage:
  PYTHONIOENCODING=utf-8 python3 tools/ask_capture.py hook            (stdin: hook payload)
  PYTHONIOENCODING=utf-8 python3 tools/ask_capture.py backfill [--transcripts DIR ...] [--ledger PATH]
      (no --transcripts: this project's transcript folder plus its worktree session folders)
  PYTHONIOENCODING=utf-8 python3 tools/ask_capture.py report [--ledger PATH]
The ledger defaults to the MAIN checkout's data/run-manifest/asks.jsonl; ASK_CAPTURE_LEDGER
overrides it (tests point it at a tmp path).
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import decision_write as dw  # noqa: E402  (one sealing scheme and one append for every queue file)
import inbox_lock  # noqa: E402

TOOL = "AskUserQuestion"
ASKS_REL = Path("data/run-manifest/asks.jsonl")
LEDGER_ENV = "ASK_CAPTURE_LEDGER"
# A parenthetical that ENDS in "recommended" or "lean": the three markers in real labels since
# 11-16 are "(Recommended)" 153, "(queue lean)" 15 and "(lean)" 4. Reading only the first stamped
# Q23 and Q24's first asks blind (S16, 11-28). Ordinary words ("Approve the recommendations",
# "Keep it lean") are not markers, and neither is a negated one ("(not recommended)", "(no
# lean)": Fable r1 F3, which would make the anti-lean the shown lean).
LEAN_RE = re.compile(r"\((?![^()]*\b(?:not|no|non)\b)[^()]*\b(?:recommended|lean)\)", re.I)
QID_RE = re.compile(r"\bQ(\d+)\b")


def ledger_path(root: Path) -> Path:
    env = os.environ.get(LEDGER_ENV)
    if env:
        return Path(env)
    return dw.resolve_main(Path(root)) / ASKS_REL


def split_picks(answer: str, labels: list) -> list:
    """The labels an answer names, in order, or [] when it is free text. A multi-select answer
    is the chosen labels joined by ", "; labels may themselves contain commas, so the longest
    label that matches at each position wins."""
    rest, picks = answer, []
    ordered = sorted(set(labels), key=len, reverse=True)
    while rest:
        hit = next((l for l in ordered if rest == l or rest.startswith(l + ", ")), None)
        if hit is None:
            return []
        picks.append(hit)
        rest = rest[len(hit) + 2:] if rest != hit else ""
    return picks


def outcome_of(answer, picks: list, shown_lean) -> str:
    if answer is None:
        return "no-answer"
    if not picks:
        return "free-text"
    if shown_lean is None:
        return "unscored"
    if shown_lean not in picks:
        return "overturn"
    return "agree" if picks == [shown_lean] else "extend"


def rows_from(payload: dict, source: str, at: str | None = None) -> list:
    """One row per question in an AskUserQuestion payload (hook input, or a transcript pair
    shaped the same way). [] for another tool, or when the response has no answers map."""
    if payload.get("tool_name") != TOOL:
        return []
    resp = payload.get("tool_response")
    answers = resp.get("answers") if isinstance(resp, dict) else None
    if not isinstance(answers, dict):
        return []
    questions = (payload.get("tool_input") or {}).get("questions") or resp.get("questions") or []
    session = payload.get("session_id")
    rows = []
    for i, q in enumerate(questions):
        text = q.get("question", "")
        labels = [o.get("label", "") for o in q.get("options", [])]
        shown = next((l for l in labels if LEAN_RE.search(l)), None)
        answer = answers.get(text)
        picks = split_picks(answer, labels) if isinstance(answer, str) else []
        qids = sorted({f"Q{n}" for n in QID_RE.findall(text + " " + q.get("header", ""))},
                      key=lambda s: int(s[1:]))
        tid = payload.get("tool_use_id")
        ident = [session, tid, i] if tid else [session, text, labels, answer, i]
        row = {"type": "ask", "key": dw.sha(dw.canonical(ident)),
               "source": source, "at": at or dw.now(), "session_id": session,
               "tool_use_id": payload.get("tool_use_id"), "index": i, "header": q.get("header"),
               "question": text, "options": labels, "multi": bool(q.get("multiSelect")),
               "shown_lean": shown, "answer": answer, "picks": picks,
               "outcome": outcome_of(answer, picks, shown), "qids": qids}
        rows.append(dw.sealed(row))
    return rows


def capture(ledger: Path, rows: list) -> int:
    """Append each row whose key is not already in the ledger. Returns how many were added."""
    added = 0
    with inbox_lock.file_lock(ledger):
        seen = {r.get("key") for r in dw.read_lines(ledger)[0]}
        for r in rows:
            if r["key"] in seen:
                continue
            dw.append(ledger, r)
            seen.add(r["key"])
            added += 1
    return added


def transcript_payloads(path: Path):
    """(payload, timestamp) for each AskUserQuestion tool_use in one transcript that has a
    toolUseResult. Unreadable lines are skipped: a transcript is not ours to validate."""
    uses, out = {}, []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            o = json.loads(line)
        except ValueError:
            continue
        if not isinstance(o, dict):
            continue
        content = (o.get("message") or {}).get("content")
        if not isinstance(content, list):
            continue
        for b in content:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "tool_use" and b.get("name") == TOOL:
                uses[b.get("id")] = b.get("input") or {}
            elif b.get("type") == "tool_result" and b.get("tool_use_id") in uses:
                res = o.get("toolUseResult")
                if isinstance(res, dict):
                    out.append(({"tool_name": TOOL, "tool_use_id": b["tool_use_id"],
                                 "session_id": o.get("sessionId") or o.get("session_id"),
                                 "tool_input": uses[b["tool_use_id"]], "tool_response": res},
                                o.get("timestamp")))
    return out


def _folder_cwds(folder: Path, files: int = 3, lines: int = 60) -> set:
    """The working directories a session folder's transcripts recorded (first `cwd` per file)."""
    out = set()
    for f in sorted(folder.glob("*.jsonl"))[:files]:
        try:
            with f.open(encoding="utf-8", errors="replace") as fh:
                for _, line in zip(range(lines), fh):
                    try:
                        o = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(o, dict) and o.get("cwd"):
                        out.add(str(o["cwd"]))
                        break
        except OSError:
            continue
    return out


def _branches(main: Path) -> set:
    import subprocess
    try:
        r = subprocess.run(["git", "-C", str(main), "for-each-ref", "--format=%(refname:short)",
                            "refs/heads"], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return set()
    return set(r.stdout.split()) if r.returncode == 0 else set()


def default_transcript_dirs(root: Path) -> list:
    """The main checkout's project folder plus the worktree session folders OF THIS REPO (their
    transcripts live under their own project folders, Fable r1 F4 of 11-28). A folder belongs
    when a transcript's recorded cwd is inside the main checkout, is a live worktree of it, or no
    longer exists and is named for one of its local branches. A worktree of any other repository
    is left out (Fable r1 F4, 2026-11-29: the old glob took every repo's). Resolved here so
    /checkout, a public skill, never names one machine's home path (S6, 2026-11-29b)."""
    from hook_runtime import claude_project_dir
    from vault_paths import main_checkout
    main = dw.resolve_main(Path(root)).resolve()
    main_dir = claude_project_dir(main)
    dirs = [main_dir] if main_dir.is_dir() else []
    branches = None
    for d in sorted(main_dir.parent.glob("*claude-worktrees*")):
        if not d.is_dir() or d == main_dir:
            continue
        for cwd in _folder_cwds(d):
            c = Path(cwd)
            if c.exists():
                ok = (c.resolve() == main or main in c.resolve().parents
                      or main_checkout(c).resolve() == main)
            else:
                if branches is None:
                    branches = _branches(main)
                ok = main in c.parents or c.name in branches
            if ok:
                dirs.append(d)
                break
    return dirs


def backfill(transcripts, ledger: Path) -> dict:
    """Every *.jsonl in one folder or a list of folders (worktree sessions write under their own
    project folder, Fable r1 F4)."""
    dirs = [transcripts] if isinstance(transcripts, (str, Path)) else list(transcripts)
    files = sorted(f for d in dirs for f in Path(d).glob("*.jsonl"))
    asks = added = 0
    for f in files:
        for payload, ts in transcript_payloads(f):
            asks += 1
            added += capture(ledger, rows_from(payload, source="backfill", at=ts))
    return {"files": len(files), "asks": asks, "added": added}


def report(ledger: Path) -> dict:
    rows, problems = dw.read_lines(ledger)
    outcomes = {}
    for r in rows:
        outcomes[r.get("outcome")] = outcomes.get(r.get("outcome"), 0) + 1
    edited = sum(1 for r in rows if dw.record_hash(r) != r.get("record_hash"))
    return {"ledger": str(ledger), "rows": len(rows), "outcomes": dict(sorted(outcomes.items())),
            "edited": edited, "problems": problems}


def hook() -> int:
    from hook_runtime import read_payload
    try:
        p = read_payload()
        if not p.ok:
            return 0                       # fail open: an unreadable payload records nothing
        # p.tool_name, not p.data: it raises on an unread payload, so the check above is observable
        rows = rows_from({**p.data, "tool_name": p.tool_name}, source="hook")
        if rows:
            capture(ledger_path(Path(p.cwd or ".")), rows)
    except Exception as e:                 # never block the owner's answer on a capture failure
        print(f"ask_capture: not recorded ({type(e).__name__}: {e}); the nightly backfill "
              "will pick it up", file=sys.stderr)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("hook")
    bf = sub.add_parser("backfill")
    bf.add_argument("--transcripts", nargs="+", default=None,
                    help="transcript folders (default: this project's and its worktrees')")
    bf.add_argument("--ledger", default=None)
    rp = sub.add_parser("report")
    rp.add_argument("--ledger", default=None)
    a = ap.parse_args(argv)
    if a.cmd == "hook":
        return hook()
    led = Path(a.ledger) if a.ledger else ledger_path(Path.cwd())
    if a.cmd == "backfill":
        dirs = ([Path(x) for x in a.transcripts] if a.transcripts
                else default_transcript_dirs(Path.cwd()))
        out = backfill(dirs, led)
    else:
        out = report(led)
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
