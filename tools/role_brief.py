#!/usr/bin/env python3
"""role_brief.py -- mine the owner's own sent words, and check a role-type blurb against them.

WHY THIS EXISTS. A blurb that someone forwards on the owner's behalf (an introduction
agent, a connector) speaks in the owner's first person. The rule for it is that every
sentence is one the owner already wrote or said, and any other wording is a marked edit
the owner approves. Written down, that rule was followed by hand; this script is the
check a gate reads (CLAUDE.md enforcement tier: "a check a gate reads").

  mine ROLE_TYPE [--since YYYY-MM-DD]
      Every first-person sentence from the owner's sent messages that matches the role
      type's keywords, newest first. The keyword table below is the only place role types
      are defined.

  check BLURB_FILE [--send] [--approved RUNS_JSONL] [--source PATH]...
      A blurb file may name its own sources in a comment,
      <!-- role-brief-sources: path, path -->, relative to the repo root; a source that does
      not exist is exit 1. With no --approved, blurb-runs.jsonl beside the file is read.
      For each blurb (a "## " section whose blockquote lines are the blurb), classify every
      sentence:
        verbatim  found word for word in the owner's sent corpus
        approved  not verbatim, but recorded as approved in RUNS_JSONL
                  ({"event": "edit-approved", "sentence": "..."})
        pending   preceded by a marker such as [EDIT ...:], [ASK ...] or [OPTIONAL ...]
        unsourced none of the above
      and run the guardrails (a money figure, an em dash, a banned title, a denylisted
      name). Draft mode fails only on unsourced sentences and guardrail hits. --send also
      fails on any pending sentence or remaining marker: nothing leaves with an open edit.

The corpus: blockquoted bodies under outbound and two-way entries in data/networking.md,
LinkedIn messages.csv rows whose FROM is exactly the account holder named in that export's
Profile.csv (no Profile.csv is exit 1), the "Me:" lines of any transcript passed with
--source, and any other --source file whole. A two-way blockquote can hold the other
person's words too; that is a known width of the corpus, not a sentence-level attribution.

gate(root, blurb_file, body) is what tools/open_draft.py calls before staging a draft to an
address listed in data/introducers.txt: check --send must pass, and every blurb must appear
in the body as written.

Output is one JSON object on stdout. Exit 0 = pass, 2 = fail, 1 = could not run.
"""
from __future__ import annotations

import argparse
import csv
import glob
import json
import re
import sys
from pathlib import Path

ROLE_TYPES = {
    "enterprise-deployment": r"deploy|forward[- ]deployed|legacy|way of working|adopt|implementation|AI[- ]native|build(ing)? with AI",
    "founder-ops": r"founder|chief of staff|bizops|biz ops|business operations|strategy and op|strategy & op|operating side|work(ing)? directly with",
    "subcontracting": r"project|consult|contract|subcontract|independent|change management|one-off|fractional|advisory",
    "recruiters": r"desk|I'm looking for|I am looking for|what I'm looking for|deployment-style|deployment strategist",
}
FIRST_PERSON = re.compile(r"\b(I|I'm|I've|I'd|My|me)\b")
LOGISTICS = re.compile(r"^(Thanks|Thank you|Hope|Looking forward|Let me know|Happy to|Great|I applied|I just applied|I saw)\b", re.I)
OUT_ENTRY = re.compile(r"outbound|two-way|\(out\b", re.I)

MARKER = re.compile(r"\[(EDIT|ASK|OPTIONAL)\b[^\]]*\]:?", re.I)
GUARDRAILS = [
    ("money", re.compile(r"\$\s?\d|\b\d{2,3}\s?[kK]\b|/hr\b|per hour", re.I)),
    ("em-dash", re.compile("—")),
    ("title", re.compile(r"\bengagement manager\b", re.I)),
]
SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[\"'A-Z\[])")


def norm(s: str) -> str:
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"\s+", " ", s).strip().lower()


def split_sentences(text: str) -> list[str]:
    return [p.strip() for p in SENT_SPLIT.split(text.strip()) if p.strip()]


# ------------------------------------------------------------------ corpus

def networking_sends(path: Path) -> list[tuple[str, str, str]]:
    """(date, contact, body) for each blockquote under an outbound or two-way entry."""
    out, contact, entry = [], "", ""
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("### "):
            contact = line[4:].split("—")[0].strip()
        elif line.startswith("#### "):
            entry = line[5:].strip()
        elif line.startswith("> ") and entry and OUT_ENTRY.search(entry):
            out.append((entry[:10], contact, line[2:].strip()))
    return out


class CorpusError(Exception):
    pass


def export_owner(export_dir: Path) -> str:
    """The account holder's full name from the export's own Profile.csv.

    A substring match on a surname admitted other senders who share it as the owner
    (cross-model review F1, 2026-12-09).
    The FROM column is compared to this exact name, so no name is hard-coded here.
    """
    prof = export_dir / "Profile.csv"
    if not prof.exists():
        raise CorpusError(f"{export_dir}: messages.csv has no Profile.csv beside it, so the owner is unknown")
    with open(prof, encoding="utf-8", newline="") as f:
        row = next(csv.DictReader(f), None) or {}
    name = f"{(row.get('First Name') or '').strip()} {(row.get('Last Name') or '').strip()}".strip()
    if not name:
        raise CorpusError(f"{prof}: no First Name / Last Name")
    return name


def linkedin_sends(root: Path) -> list[tuple[str, str, str]]:
    out = []
    for p in sorted(glob.glob(str(root / "data/linkedin-export/*/messages.csv"))):
        owner = export_owner(Path(p).parent).lower()
        with open(p, encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                if (r.get("FROM") or "").strip().lower() == owner:
                    out.append(((r.get("DATE") or "")[:10], (r.get("TO") or "")[:40],
                                (r.get("CONTENT") or "").replace("\n", " ")))
    return out


def source_text(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    me = [ln[3:].strip() for ln in text.splitlines() if ln.startswith("Me:")]
    return " ".join(me) if me else text


def corpus(root: Path, sources: list[Path]) -> str:
    parts = [b for _, _, b in networking_sends(root / "data/networking.md")]
    parts += [b for _, _, b in linkedin_sends(root)]
    parts += [source_text(p) for p in sources]
    return norm(" \n ".join(parts))


# ------------------------------------------------------------------ mine

def cmd_mine(root: Path, role_type: str, since: str | None) -> tuple[int, dict]:
    if role_type not in ROLE_TYPES:
        return 1, {"error": f"unknown role type {role_type!r}", "role_types": sorted(ROLE_TYPES)}
    pat = re.compile(ROLE_TYPES[role_type], re.I)
    rows, seen = [], set()
    try:
        sends = networking_sends(root / "data/networking.md") + linkedin_sends(root)
    except CorpusError as e:
        return 1, {"error": str(e)}
    for date, who, body in sorted(sends, key=lambda t: t[0], reverse=True):
        if since and date < since:
            continue
        for s in split_sentences(body):
            if not (40 < len(s) < 400) or not FIRST_PERSON.search(s) or LOGISTICS.search(s):
                continue
            if not pat.search(s):
                continue
            key = norm(s)[:80]
            if key in seen:
                continue
            seen.add(key)
            rows.append({"date": date, "to": who, "sentence": s})
    newest = rows[0]["date"] if rows else None
    return 0, {"role_type": role_type, "count": len(rows), "newest": newest, "sentences": rows}


# ------------------------------------------------------------------ check

def parse_blurbs(text: str) -> list[tuple[str, str]]:
    blurbs, title, quote = [], None, []
    for line in text.splitlines() + ["## END"]:
        if line.startswith("## "):
            if title and quote:
                blurbs.append((title, " ".join(quote)))
            title, quote = line[3:].strip(), []
        elif line.startswith("> ") and title:
            quote.append(line[2:].strip())
    return blurbs


def load_denylist(path: Path) -> list[str]:
    if not path.exists():
        return []
    return [ln.strip() for ln in path.read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.startswith("#") and len(ln.strip()) >= 4]


def load_approved(path: Path | None) -> set[str]:
    out: set[str] = set()
    if not path or not path.exists():
        return out
    for ln in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(ln)
        except json.JSONDecodeError:
            continue
        if row.get("event") == "edit-approved" and row.get("sentence"):
            out.add(norm(row["sentence"]))
    return out


def classify(sentence: str, corp: str, approved: set[str]) -> str:
    if MARKER.search(sentence):
        return "pending"
    core = norm(sentence).rstrip(".!?:;,")
    if core and core in corp:
        return "verbatim"
    if norm(sentence) in approved:
        return "approved"
    return "unsourced"


FILE_SOURCES = re.compile(r"<!--\s*role-brief-sources:\s*(.*?)\s*-->")
RUNS_LOG = "blurb-runs.jsonl"


def declared_sources(root: Path, text: str) -> list[Path]:
    """Source files the blurb file names for itself, so a rerun needs no flags."""
    out = []
    for m in FILE_SOURCES.finditer(text):
        out += [root / p.strip() for p in m.group(1).split(",") if p.strip()]
    return out


def cmd_check(root: Path, blurb_file: Path, send: bool, approved_path: Path | None,
              sources: list[Path], denylist_path: Path, allow: list[str]) -> tuple[int, dict]:
    if not blurb_file.exists():
        return 1, {"error": f"no such file: {blurb_file}"}
    raw = blurb_file.read_text(encoding="utf-8")
    sources = list(sources) + declared_sources(root, raw)
    missing = [str(p) for p in sources if not p.exists()]
    if missing:
        return 1, {"error": "source file(s) not found", "missing": missing}
    if approved_path is None and (blurb_file.parent / RUNS_LOG).exists():
        approved_path = blurb_file.parent / RUNS_LOG
    blurbs = parse_blurbs(raw)
    if not blurbs:
        return 1, {"error": "no blurbs found: expected '## ' sections with '> ' lines"}
    try:
        corp = corpus(root, sources)
    except CorpusError as e:
        return 1, {"error": str(e)}
    if len(corp) < 200:
        return 1, {"error": "sent-message corpus is empty or near empty; check --repo-root"}
    approved = load_approved(approved_path)
    allow_n = {a.lower() for a in allow}
    listed = load_denylist(denylist_path)
    if send and not listed:
        return 1, {"error": f"no name list to check against ({denylist_path} is missing or empty); "
                            "run tools/gen_pii_denylist.py"}
    names = [n for n in listed if n.lower() not in allow_n]
    report, failed = [], False
    for title, text in blurbs:
        sents = [{"text": s, "status": classify(s, corp, approved)} for s in split_sentences(text)]
        bare = MARKER.sub(" ", text)  # marker notes are for the owner and never sent
        hits = [kind for kind, rx in GUARDRAILS if rx.search(bare)]
        low = bare.lower()
        hits += [f"name:{n}" for n in names if re.search(r"(?<![\w-])" + re.escape(n.lower()) + r"(?![\w-])", low)]
        bad = [s for s in sents if s["status"] == "unsourced"]
        pending = [s for s in sents if s["status"] == "pending"]
        ok = not bad and not hits and not (send and pending)
        failed |= not ok
        report.append({"blurb": title, "ok": ok, "guardrail_hits": hits,
                       "counts": {k: sum(1 for s in sents if s["status"] == k)
                                  for k in ("verbatim", "approved", "pending", "unsourced")},
                       "sentences": sents})
    return (2 if failed else 0), {"status": "fail" if failed else "ok", "mode": "send" if send else "draft",
                                  "blurbs": report}


# ------------------------------------------------------------------ gate

def gate(root: Path, blurb_file: Path, body: str, denylist_path: Path | None = None) -> list[str]:
    """Problems that stop a draft carrying these blurbs from being staged; [] means clear.

    Two conditions: the blurb file passes check --send, and every blurb in it appears in
    the body as written, so the text that passed is the text that leaves.
    """
    deny = denylist_path or (root / "tools/.pii-denylist.txt")
    code, out = cmd_check(root, blurb_file, True, None, [], deny, [])
    if code == 1:
        return [f"{blurb_file}: check could not run: {out.get('error')}"]
    problems = []
    for b in out["blurbs"]:
        if not b["ok"]:
            bad = [s["status"] + ": " + s["text"][:80] for s in b["sentences"] if s["status"] in ("unsourced", "pending")]
            problems.append(f"{b['blurb']}: fails check --send {b['guardrail_hits'] + bad}")
    nbody = norm(body)
    for title, text in parse_blurbs(blurb_file.read_text(encoding="utf-8")):
        if norm(text) not in nbody:
            problems.append(f"{title}: this blurb is not in the email body as written")
    return problems


# ------------------------------------------------------------------ main

def main(argv: list[str] | None = None, root: Path | None = None) -> int:
    ap = argparse.ArgumentParser(prog="role_brief.py")
    ap.add_argument("--repo-root", type=Path, default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("mine")
    m.add_argument("role_type")
    m.add_argument("--since")
    c = sub.add_parser("check")
    c.add_argument("blurb_file", type=Path)
    c.add_argument("--send", action="store_true")
    c.add_argument("--approved", type=Path)
    c.add_argument("--source", type=Path, action="append", default=[])
    c.add_argument("--denylist", type=Path)
    c.add_argument("--allow", action="append", default=[],
                   help="a denylisted name that may appear (e.g. the introducer's own name)")
    try:
        a = ap.parse_args(argv)
    except SystemExit as e:
        return 1 if e.code else 0
    root = a.repo_root or root or Path(__file__).resolve().parents[1]
    if a.cmd == "mine":
        code, out = cmd_mine(root, a.role_type, a.since)
    else:
        deny = a.denylist or (root / "tools/.pii-denylist.txt")
        code, out = cmd_check(root, a.blurb_file, a.send, a.approved, a.source, deny, a.allow)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return code


if __name__ == "__main__":
    sys.exit(main())
