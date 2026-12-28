#!/usr/bin/env python3
"""warm_path.py: the one warm-path search for an Outreach Brief, printed with its scope.

Searches, case-insensitive and whole-word (a short name inside a longer word is not a hit):
  - data/networking.md, every line
  - every data/people/*.md, every line
  - the newest data/linkedin-export/<date>/Connections.csv, its Company column and the
    person's "First Last" name only (a word in Position is not a tie to that company)

Each hit prints as path:line, and one count_report line per source names what was searched,
how many lines (or CSV rows) that was, and how many had a hit, so "0 hits" always says what was
searched. A missing source is named as missing in its scope line and in the headline, which
never reads "0 hits" while any source is missing; with every source missing the headline says
the search did not happen and the exit is 3 (org ruling 2026-12-09: a linked worktree has no
data/, and an all-missing run once printed a false "0 hits"). The data/ tree is read from the
main checkout (vault_paths.main_checkout), so a run from a worktree searches the real files.
Reads only; writes nothing and copies nothing out of the gitignored files it reads.

Usage:
    PYTHONIOENCODING=utf-8 python3 tools/warm_path.py "Acme AI" [--name "Jordan Lee" ...] [--json]

Exit: 0 on a search (hits or not), 2 on an empty company, 3 when every source is missing.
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
from vault_paths import main_checkout  # noqa: E402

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


def connections(path: Path) -> list[tuple[int, str, str, str]] | None:
    """(file line, "First Last" name, company, position) per row of a Connections.csv; None when
    the file has no header row. The one reader of that file: records_lookup.py calls it too."""
    lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    start = next((i for i, l in enumerate(lines) if l.startswith(CSV_HEADER_START)), None)
    if start is None:
        return None
    reader = csv.DictReader(io.StringIO("\n".join(lines[start:])))
    rows = []
    for row in reader:
        name = f"{(row.get('First Name') or '').strip()} {(row.get('Last Name') or '').strip()}".strip()
        # header is file line start+1; DictReader.line_num counts from the header line
        rows.append((start + reader.line_num, name, (row.get("Company") or "").strip(),
                     (row.get("Position") or "").strip()))
    return rows


def _csv_hits(path: Path, rel: str, pats: list[tuple[str, re.Pattern]]) -> tuple[list[dict], int]:
    rows = connections(path) or []
    hits = []
    for line, name, company, position in rows:
        matched = [t for t, p in pats if p.search(company) or p.search(name)]
        if matched:
            hits.append({"path": rel, "line": line, "terms": matched,
                         "text": f"{name} | {company} | {position}"})
    return hits, len(rows)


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

    missing = [s["source"] for s in scope if s["missing"]]
    return {"company": company, "names": terms[1:], "hits": hits, "scope": scope, "missing": missing}


def data_root(root: Path) -> Path:
    """Where data/ lives: the main checkout when `root` is a linked worktree, else `root`."""
    return main_checkout(Path(root))


def headline(res: dict) -> str:
    terms = ", ".join([res["company"], *res["names"]])
    n, missing, total = len(res["hits"]), res["missing"], len(res["scope"])
    if len(missing) == total:
        return f"Warm path for {terms}: not searched: all {total} sources missing"
    if missing:
        found = "no hits" if n == 0 else f"{n} hit{'' if n == 1 else 's'}"
        return (f"Warm path for {terms}: {found} in the sources present; "
                f"{len(missing)} of {total} sources missing: {', '.join(missing)}")
    return f"Warm path for {terms}: {n} hits"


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
    out = [headline(res)]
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
    res = search(data_root(Path(a.repo_root)), a.company.strip(), a.name)
    print(json.dumps(res, indent=2) if a.json else render(res))
    return 3 if len(res["missing"]) == len(res["scope"]) else 0


if __name__ == "__main__":
    sys.exit(main())
