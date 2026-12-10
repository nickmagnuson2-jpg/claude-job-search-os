#!/usr/bin/env python3
"""warm_path.py: the one warm-path search for an Outreach Brief, printed with its scope.

Searches, case-insensitive and whole-word (a short name inside a longer word is not a hit):
  - data/networking.md, every line
  - every data/people/*.md, every line
  - the newest data/linkedin-export/<date>/Connections.csv, its Company column and the
    person's "First Last" name only (a word in Position is not a tie to that company)

Each hit prints as path:line, and one count_report line per source names what was searched,
how many lines (or CSV rows) that was, and how many had a hit, so "0 hits" always says what was
searched. A missing source is named as missing, not an error.
Reads only; writes nothing and copies nothing out of the gitignored files it reads.

Usage:
    PYTHONIOENCODING=utf-8 python3 tools/warm_path.py "Acme AI" [--name "Jordan Lee" ...] [--json]

Exit: 0 on a search (hits or not), 2 on an empty company.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from count_report import format_line  # noqa: E402  (one reach line per source)

REPO_ROOT = Path(__file__).resolve().parents[1]
NETWORKING = "data/networking.md"
PEOPLE_GLOB = "data/people/*.md"
EXPORT_GLOB = "data/linkedin-export/*/Connections.csv"
CSV_HEADER_START = "First Name,"


def term_pattern(term: str) -> re.Pattern:
    """Whole-word match on both ends; inner whitespace matches any run of whitespace."""
    words = [re.escape(w) for w in term.split()]
    return re.compile(r"(?<!\w)" + r"\s+".join(words) + r"(?!\w)", re.IGNORECASE)


def _line_hits(path: Path, rel: str, pats: list[tuple[str, re.Pattern]]) -> tuple[list[dict], int]:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    hits = []
    for i, line in enumerate(lines, 1):
        matched = [t for t, p in pats if p.search(line)]
        if matched:
            hits.append({"path": rel, "line": i, "terms": matched, "text": line.strip()})
    return hits, len(lines)


def newest_export(root: Path) -> Path | None:
    found = sorted(root.glob(EXPORT_GLOB), key=lambda p: p.parent.name)
    return found[-1] if found else None


def _csv_hits(path: Path, rel: str, pats: list[tuple[str, re.Pattern]]) -> tuple[list[dict], int]:
    lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    start = next((i for i, l in enumerate(lines) if l.startswith(CSV_HEADER_START)), None)
    if start is None:
        return [], 0
    reader = csv.DictReader(io.StringIO("\n".join(lines[start:])))
    hits, n = [], 0
    for row in reader:
        n += 1
        name = f"{(row.get('First Name') or '').strip()} {(row.get('Last Name') or '').strip()}".strip()
        company = (row.get("Company") or "").strip()
        matched = [t for t, p in pats if p.search(company) or p.search(name)]
        if matched:
            # header is file line start+1; DictReader.line_num counts from the header line
            hits.append({"path": rel, "line": start + reader.line_num, "terms": matched,
                         "text": f"{name} | {company} | {(row.get('Position') or '').strip()}"})
    return hits, n


def search(root: Path, company: str, names: list[str] | None = None) -> dict:
    terms = [company] + [n for n in (names or []) if n.strip()]
    pats = [(t, term_pattern(t)) for t in terms]
    hits: list[dict] = []
    scope: list[dict] = []

    nw = root / NETWORKING
    if nw.is_file():
        h, n = _line_hits(nw, NETWORKING, pats)
        hits += h
        scope.append({"source": NETWORKING, "lines": n, "hits": len(h), "missing": False})
    else:
        scope.append({"source": NETWORKING, "lines": 0, "hits": 0, "missing": True})

    people = sorted(root.glob(PEOPLE_GLOB))
    ph = pl = 0
    for p in people:
        h, n = _line_hits(p, p.relative_to(root).as_posix(), pats)
        hits += h
        ph += len(h)
        pl += n
    scope.append({"source": PEOPLE_GLOB, "files": len(people), "lines": pl, "hits": ph,
                  "missing": not people})

    ex = newest_export(root)
    if ex is not None:
        rel = ex.relative_to(root).as_posix()
        h, n = _csv_hits(ex, rel, pats)
        hits += h
        scope.append({"source": rel, "rows": n, "hits": len(h), "missing": False,
                      "columns": "Company, First Name + Last Name"})
    else:
        scope.append({"source": EXPORT_GLOB, "rows": 0, "hits": 0, "missing": True})

    return {"company": company, "names": terms[1:], "hits": hits, "scope": scope}


def _scope_line(s: dict) -> str:
    """One count_report line: population = lines (or CSV rows) searched, included = with a hit."""
    if s["missing"]:
        return format_line(f"{s['source']} (missing), lines", 0, 0)
    if "rows" in s:
        label, n = f"{s['source']}, rows ({s['columns']})", s["rows"]
    elif "files" in s:
        label, n = f"{s['source']} ({s['files']} files), lines", s["lines"]
    else:
        label, n = f"{s['source']}, lines", s["lines"]
    return format_line(label, n, s["hits"], {"no match": n - s["hits"]})


def render(res: dict) -> str:
    terms = ", ".join([res["company"], *res["names"]])
    out = [f"Warm path for {terms}: {len(res['hits'])} hits"]
    for h in res["hits"]:
        out.append(f"  {h['path']}:{h['line']}  {h['text']}")
    out += [_scope_line(s) for s in res["scope"]]
    out.append("Match: whole-word, case-insensitive; CSV: Company and First + Last Name only.")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("company")
    ap.add_argument("--name", action="append", default=[], help="a person to search for (repeatable)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--repo-root", default=str(REPO_ROOT))
    a = ap.parse_args(argv)
    if not a.company.strip():
        print("warm_path: empty company", file=sys.stderr)
        return 2
    res = search(Path(a.repo_root), a.company.strip(), a.name)
    print(json.dumps(res, indent=2) if a.json else render(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
