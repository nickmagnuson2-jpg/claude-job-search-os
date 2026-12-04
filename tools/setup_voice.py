#!/usr/bin/env python3
"""
setup_voice.py - the deterministic half of /setup-voice.

A new user's sent emails become a voice corpus, 3 are held out, and the held-out
emails are checked against what the rest measure. Builds on the existing voice
tools by import and changes none of them:
  - voice_extract.clean_body       cleans each email (HTML, quoted reply, signature)
  - voice_features.compute_features measures each email
  - check_draft_voice.PATTERNS      the mechanical voice gate, run over the user's
                                    OWN held-out emails: a hit means the gate would
                                    block how this user actually writes

Subcommands (each prints JSON to stdout):
  ingest --input FILE --corpus DIR [--source pasted|dictated]
                                     pasted emails or dictated answers, blocks separated
                                     by a line of 5+ '=' ; optional first line 'Subject: ...'
  split  --corpus DIR [--k 3]        move up to k SENT emails (never dictated answers),
                                     chosen by filename hash, into DIR/holdout/
  unsplit --corpus DIR               move the held-out emails back, so split can rerun
  check  --corpus DIR                held-out emails vs the training emails' ranges

Exit codes: 0 ok (check: every held-out email consistent and no gate hits);
1 check found an inconsistent email or a gate hit; 2 usage error.

Usage:
  PYTHONIOENCODING=utf-8 python3 tools/setup_voice.py ingest --input /path/pasted.txt --corpus data/voice-corpus
  PYTHONIOENCODING=utf-8 python3 tools/setup_voice.py split --corpus data/voice-corpus
  PYTHONIOENCODING=utf-8 python3 tools/setup_voice.py check --corpus data/voice-corpus
"""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from slug import slugify  # noqa: E402
from count_report import format_line  # noqa: E402
from voice_extract import MIN_CHARS, clean_body, too_short  # noqa: E402
import voice_features  # noqa: E402
import check_draft_voice  # noqa: E402

MIN_TRAIN = 5           # fewest training emails a range is computed from
MIN_IN_RANGE = 0.6      # share of features a held-out email must keep in range
HOLDOUT_DIR = "holdout"
SOURCES = ("pasted", "dictated")
DICTATED_MARK = "> **Source:** dictated"
SEPARATOR = re.compile(r"^={5,}\s*$", re.MULTILINE)
SUBJECT = re.compile(r"^Subject:\s*(.*)$", re.IGNORECASE)

# (report name, getter over voice_features.compute_features output)
FEATURES = [
    ("sentence_length_mean", lambda f: f["sentence_length_mean"]),
    ("word_count", lambda f: f["word_count"]),
    ("comma_per_100w", lambda f: f["punctuation_per_100w"]["comma"]),
    ("question_per_100w", lambda f: f["punctuation_per_100w"]["question"]),
    ("exclamation_per_100w", lambda f: f["punctuation_per_100w"]["exclamation"]),
    ("em_dash_per_100w", lambda f: f["punctuation_per_100w"]["em_dash"]),
    ("I_per_100w", lambda f: f["pronoun_ratio_per_100w"]["I"]),
    ("you_per_100w", lambda f: f["pronoun_ratio_per_100w"]["you"]),
]


def parse_pasted(text: str) -> list[dict]:
    """Split pasted text into emails. Empty blocks are dropped."""
    emails = []
    for block in SEPARATOR.split(text):
        block = block.strip()
        if not block:
            continue
        lines = block.split("\n")
        m = SUBJECT.match(lines[0])
        if m:
            subject, body = m.group(1).strip(), "\n".join(lines[1:]).strip()
        else:
            subject, body = "(no subject)", block
        emails.append({"subject": subject, "body": body})
    return emails


def ingest(emails: list[dict], corpus: Path, source: str = "pasted") -> dict:
    """Clean each email and write it in the format voice_features reads.
    Never overwrites: a taken name moves to the next free number. A dictated
    answer is marked so split never holds it out in place of a sent email."""
    if source not in SOURCES:
        raise ValueError(f"unknown source {source!r}; one of {', '.join(SOURCES)}")
    corpus = Path(corpus)
    corpus.mkdir(parents=True, exist_ok=True)
    kept, short, files = 0, 0, []
    n = len(list(corpus.glob("*.md")))
    for e in emails:
        cleaned = clean_body(e["body"])
        if too_short(cleaned):
            short += 1
            continue
        slug = slugify(e["subject"], 40, "email")
        # Bounded: N folder entries can block at most N of N+1 consecutive names,
        # so a free name always turns up within N+1 tries. Count every entry, not
        # just '*.md': on a case-insensitive volume 'NNN-x.MD' blocks 'NNN-x.md'.
        # Running out means the folder check itself is broken: stop, never hang.
        for _ in range(len(list(corpus.iterdir())) + 1):
            path = corpus / f"{n:03d}-{slug}.md"
            n += 1
            if not path.exists():
                break
        else:
            raise ValueError(f"no free file name for {slug!r} in {corpus}")
        path.write_text(
            f"# {e['subject']}\n\n> **Source:** {source}\n\n{cleaned}\n", encoding="utf-8"
        )
        kept += 1
        files.append(path.name)
    count = format_line(f"blocks in the {source} input", population=len(emails),
                        included=kept, excluded={"under 90 characters": short})
    return {"kept": kept, "skipped_too_short": short, "files": files,
            "corpus": str(corpus), "count": count}


def _key(name: str) -> str:
    return hashlib.sha256(name.encode("utf-8")).hexdigest()


def _is_dictated(path: Path) -> bool:
    return DICTATED_MARK in path.read_text(encoding="utf-8")


def split(corpus: Path, k: int = 3) -> dict:
    """Move up to k sent emails into corpus/holdout/. Dictated answers always
    stay in training: the check is whether the reference fits what the user
    actually sent. Refuses a second split, a corpus with no sent emails, and a
    training set under MIN_TRAIN."""
    if k < 1:
        raise ValueError(f"k must be at least 1, got {k}")
    corpus = Path(corpus)
    if not corpus.is_dir():
        raise ValueError(f"corpus directory not found: {corpus}")
    hold = corpus / HOLDOUT_DIR
    if hold.exists() and any(hold.glob("*.md")):
        raise ValueError(f"holdout already split: {hold}")
    files = sorted(corpus.glob("*.md"), key=lambda p: _key(p.name))
    sent = [p for p in files if not _is_dictated(p)]
    if not sent:
        raise ValueError("no sent emails to hold out; the reference cannot be checked")
    chosen = sent[:k]
    if len(files) - len(chosen) < MIN_TRAIN:
        raise ValueError(
            f"{len(files)} emails leaves {len(files) - len(chosen)} for training; "
            f"need {MIN_TRAIN}"
        )
    hold.mkdir(exist_ok=True)
    for p in chosen:
        p.rename(hold / p.name)
    return {
        "holdout": sorted(p.name for p in chosen),
        "train_count": len(files) - len(chosen),
        "holdout_short": len(chosen) < k,
    }


def unsplit(corpus: Path) -> dict:
    """Move every held-out email back to the corpus top level. Refuses a
    name collision before moving anything."""
    hold = Path(corpus) / HOLDOUT_DIR
    held = sorted(hold.glob("*.md")) if hold.is_dir() else []
    if not held:
        raise ValueError(f"no holdout emails in {hold}")
    taken = [p.name for p in held if (Path(corpus) / p.name).exists()]
    if taken:
        raise ValueError(f"already exists in the corpus: {', '.join(taken)}")
    for p in held:
        p.rename(Path(corpus) / p.name)
    if not any(hold.iterdir()):
        hold.rmdir()
    return {"restored": len(held)}


def _measure(path: Path) -> tuple[str, dict]:
    body = voice_features.parse_email_body(path.read_text(encoding="utf-8"))
    return body, voice_features.compute_features(body)


def gate_hits(body: str) -> list[str]:
    """What the mechanical voice gate would say about this text. Once S7's staged
    check_draft_voice is installed, the gate reads the USER's own voice table
    (body_violations over load_voice_gate and load_user_table); until then it is the
    built-in PATTERNS list."""
    if hasattr(check_draft_voice, "body_violations"):
        return list(check_draft_voice.body_violations(
            body, check_draft_voice.load_voice_gate(), check_draft_voice.load_user_table()))
    hits = [desc for rx, desc, _fix in check_draft_voice.PATTERNS if rx.search(body)]
    return hits + check_draft_voice.check_stacked_really(body)


def check(corpus: Path) -> dict:
    """Held-out emails against the per-feature [min, max] of the training emails."""
    corpus = Path(corpus)
    hold = corpus / HOLDOUT_DIR
    held = sorted(hold.glob("*.md")) if hold.is_dir() else []
    if not held:
        raise ValueError(f"no holdout emails in {hold}; run split first")
    train = sorted(corpus.glob("*.md"))
    if len(train) < MIN_TRAIN:
        raise ValueError(f"{len(train)} training emails; need {MIN_TRAIN}")
    train_feats = [_measure(p)[1] for p in train]
    ranges = {}
    for name, get in FEATURES:
        values = [get(f) for f in train_feats]
        ranges[name] = [min(values), max(values)]
    emails = []
    for p in held:
        body, f = _measure(p)
        out = [name for name, get in FEATURES
               if not ranges[name][0] <= get(f) <= ranges[name][1]]
        share = round((len(FEATURES) - len(out)) / len(FEATURES), 3)
        emails.append({
            "file": p.name,
            "in_range": share,
            "out_of_range": out,
            "consistent": share >= MIN_IN_RANGE,
            "gate_hits": gate_hits(body),
        })
    return {
        "train_count": len(train),
        "holdout_count": len(held),
        "min_in_range": MIN_IN_RANGE,
        "ranges": ranges,
        "inconsistent": sum(1 for e in emails if not e["consistent"]),
        "gate_blocked": sum(1 for e in emails if e["gate_hits"]),
        "emails": emails,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("ingest")
    a.add_argument("--input", required=True)
    a.add_argument("--corpus", required=True)
    a.add_argument("--source", choices=SOURCES, default="pasted")
    s = sub.add_parser("split")
    s.add_argument("--corpus", required=True)
    s.add_argument("--k", type=int, default=3)
    u = sub.add_parser("unsplit")
    u.add_argument("--corpus", required=True)
    c = sub.add_parser("check")
    c.add_argument("--corpus", required=True)
    args = ap.parse_args(argv)
    try:
        if args.cmd == "ingest":
            text = Path(args.input).read_text(encoding="utf-8")
            result = ingest(parse_pasted(text), Path(args.corpus), source=args.source)
        elif args.cmd == "split":
            result = split(Path(args.corpus), k=args.k)
        elif args.cmd == "unsplit":
            result = unsplit(Path(args.corpus))
        else:
            result = check(Path(args.corpus))
    except (ValueError, OSError) as exc:
        print(json.dumps({"error": str(exc)}))
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if args.cmd == "check" and (result["inconsistent"] or result["gate_blocked"]):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
