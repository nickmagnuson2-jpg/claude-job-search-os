#!/usr/bin/env python3
"""doc_probe.py -- re-measure typed status claims that a document pinned to a probe.

WHY THIS EXISTS (S12, 2026-11-29). feedback_a_typed_status_block_is_a_probe_you_failed_to_write
fired 22 times: a count or state typed into a document was true when written and went stale
while the document kept asserting it. Decision Q24 was ruled option a on 2026-11-28 (no gate),
so this tool never blocks. It reports drift, and /standup prints it (tools/standup_collect.py).

Two checks, both of which can only report what they measured:

  check    Every `<!-- PROBE: {..., "claim": X} -->` declaration in the scanned documents is run
           through the workstream registry's own parser and runner (tools/workstream_state.py,
           imported, never copied), and the value it returns is compared with the typed claim.
           A PROBE with no "claim" key belongs to the registry and is not judged here.
           Pin a claim next to the sentence that types it:

               The live tier holds 1495 files.
               <!-- PROBE: {"argv": ["python3", "tools/workstream_probe.py", "count-lines",
                    "memory:MEMORY.md", "."], "claim": 1495} -->

  install  Every staging INSTALL.md row that names a file inside its own staging folder and
           carries a sha256 is compared with the sha256 of that file now (fire 21, 2026-11-28:
           an INSTALL.md kept the pre-change test hash). Rows naming files outside the staging
           folder (base hashes, repo paths) are counted as unresolved, never judged.

  all      Both.

An error (a probe that failed, a malformed pinned declaration, an unreadable file) is reported
as an error row and exits 1. It never reads as "no drift". Scanning zero files exits 2: an
empty sweep is not a pass (feedback_guard_must_hard_abort_on_empty_input).

Usage (from the repo root):
    PYTHONIOENCODING=utf-8 python3 tools/doc_probe.py check [PATH ...] [--repo-root DIR]
        [--memory-dir DIR] [--json]
    PYTHONIOENCODING=utf-8 python3 tools/doc_probe.py install [PATH ...] [--repo-root DIR]
        [--days N] [--json]
    PYTHONIOENCODING=utf-8 python3 tools/doc_probe.py all [--repo-root DIR] [--json]

Exit: 0 nothing drifted, 1 drift or error rows, 2 usage error or nothing scanned.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from count_report import format_line  # noqa: E402
from workstream_state import (  # noqa: E402  (the one PROBE format; never copied)
    DEFAULT_MAX_BYTES, DEFAULT_TIMEOUT, PROBE_RE, _parse_probe, _run_probe,
)

DEFAULT_DOCS = ("CLAUDE.md", "README.md")
DEFAULT_DOC_DIRS = ("docs", "framework", "data/workstreams")
SHA_RE = re.compile(r"(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])")
TICK_RE = re.compile(r"`([^`\s]+)`")
TOKEN_RE = re.compile(r"[^\s`|()\[\],;]+")
DEFAULT_INSTALL_DAYS = 14


def same(claim, value) -> bool:
    """A typed claim matches a measured value: numerically when both are numbers."""
    def num(x):
        if isinstance(x, bool):
            return None
        if isinstance(x, (int, float)):
            return float(x)
        if isinstance(x, str):
            try:
                return float(x.strip().replace(",", ""))
            except ValueError:
                return None
        return None
    a, b = num(claim), num(value)
    if a is not None and b is not None:
        return a == b
    return str(claim).strip() == str(value).strip()


FENCE_RE = re.compile(r"^(```|~~~).*?^\1[ \t]*$", re.S | re.M)


def _blank_fences(text: str) -> str:
    """Code-fenced text is an example, not a declaration; keep line numbers stable."""
    return FENCE_RE.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), text)


def pinned_claims(text: str) -> list[tuple[int, str, dict]]:
    """Every PROBE declaration that carries a "claim" key: (line, declaration, raw).

    A declaration quoted in inline code (`<!-- PROBE: ... -->`) or a code fence is
    documentation of the syntax, not a pinned claim, and is skipped."""
    out = []
    text = _blank_fences(text)
    for m in PROBE_RE.finditer(text):
        if m.start() > 0 and text[m.start() - 1] == "`":
            continue
        try:
            raw = json.loads(m.group(1))
        except json.JSONDecodeError:
            # A malformed declaration only counts here if it visibly tried to pin a claim.
            if '"claim"' in m.group(1):
                out.append((text.count("\n", 0, m.start()) + 1, m.group(0), {}))
            continue
        if isinstance(raw, dict) and "claim" in raw:
            out.append((text.count("\n", 0, m.start()) + 1, m.group(0), raw))
    return out


def check_doc(path: Path, rel: str, repo_root: Path, timeout: float, max_bytes: int) -> list[dict]:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return [{"kind": "error", "file": rel, "line": 0, "error": f"unreadable: {exc}"}]
    rows = []
    for line, decl, raw in pinned_claims(text):
        spec = _parse_probe(decl)
        if spec is None or not raw:
            rows.append({"kind": "error", "file": rel, "line": line,
                         "error": "malformed pinned PROBE declaration"})
            continue
        result = _run_probe(spec, repo_root, timeout, max_bytes)
        if result["state"] != "ok":
            rows.append({"kind": "error", "file": rel, "line": line,
                         "claim": raw["claim"], "error": result["error"]})
        elif same(raw["claim"], result["value"]):
            rows.append({"kind": "ok", "file": rel, "line": line,
                         "claim": raw["claim"], "value": result["value"]})
        else:
            rows.append({"kind": "drift", "file": rel, "line": line,
                         "claim": raw["claim"], "value": result["value"]})
    return rows


def default_docs(repo_root: Path, memory_dir: Path | None) -> list[Path]:
    docs = [repo_root / d for d in DEFAULT_DOCS if (repo_root / d).is_file()]
    for d in DEFAULT_DOC_DIRS:
        base = repo_root / d
        if base.is_dir():
            docs += sorted(p for p in base.rglob("*.md") if p.is_file())
    if memory_dir is not None and (memory_dir / "MEMORY.md").is_file():
        docs.append(memory_dir / "MEMORY.md")
    return docs


def _rel(path: Path, repo_root: Path) -> str:
    try:
        return str(path.resolve().relative_to(repo_root.resolve()))
    except ValueError:
        return str(path)


def resolve_staged(token: str, staging: Path, repo_root: Path) -> Path | None:
    """The file a row names, only when it lies inside this staging folder."""
    token = token.strip().strip("`'\"")
    if not token or token.startswith("-"):
        return None
    candidates = []
    if "/" in token:
        candidates += [staging / token, repo_root / token]
    else:
        candidates.append(staging / token)
        found = [p for p in staging.rglob(token) if p.is_file()]
        if len(found) == 1:
            candidates.append(found[0])
    root = staging.resolve()
    for c in candidates:
        try:
            if c.is_file() and c.resolve().is_relative_to(root):
                return c
        except OSError:
            continue
    return None


def check_install(path: Path, rel: str, repo_root: Path) -> tuple[list[dict], int]:
    """Rows judged, and how many sha-bearing lines named nothing inside the staging folder."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return [{"kind": "error", "file": rel, "line": 0, "error": f"unreadable: {exc}"}], 0
    staging = path.parent
    rows, unresolved = [], 0
    for n, line in enumerate(text.splitlines(), 1):
        sha = SHA_RE.search(line)
        if not sha:
            continue
        head = line[:sha.start()]
        tokens = TICK_RE.findall(head) + TOKEN_RE.findall(head)
        target = next((t for t in (resolve_staged(tok, staging, repo_root) for tok in tokens)
                       if t is not None), None)
        if target is None:
            unresolved += 1
            continue
        actual = hashlib.sha256(target.read_bytes()).hexdigest()
        # Tables differ in column order (base before staged, or staged alone), so the row
        # is judged by whether the staged file's hash appears anywhere in it. A row whose
        # every hash differs from the file is drift: the file changed after the table.
        typed = SHA_RE.findall(line)
        # Current anywhere in this INSTALL.md (another table may name the file by its
        # install path) means the document states the file as it is.
        kind = "ok" if (actual in typed or actual in text) else "drift"
        rows.append({"kind": kind, "file": rel, "line": n,
                     "staged": _rel(target, repo_root),
                     "claim": typed[-1], "value": actual})
    # One verdict per staged file. A later round's table in the same INSTALL.md that carries
    # the current hash supersedes an earlier row; drift means NO row states the file as it is.
    by_file: dict[str, list[dict]] = {}
    for r in rows:
        by_file.setdefault(r["staged"], []).append(r)
    judged = []
    for staged, group in by_file.items():
        hit = next((r for r in group if r["kind"] == "ok"), None)
        judged.append(hit if hit is not None else group[-1])
    return judged, unresolved


def default_installs(repo_root: Path, days: float) -> list[Path]:
    base = repo_root / "output"
    if not base.is_dir():
        return []
    cutoff = time.time() - days * 86400
    return sorted(p for p in base.rglob("INSTALL.md")
                  if p.is_file() and p.stat().st_mtime >= cutoff)


def run(mode: str, paths: list[str], repo_root: Path, memory_dir: Path | None,
        days: float, timeout: float = DEFAULT_TIMEOUT,
        max_bytes: int = DEFAULT_MAX_BYTES) -> dict:
    rows: list[dict] = []
    scanned = {"check": 0, "install": 0}
    unresolved = 0
    explicit = [Path(p) if Path(p).is_absolute() else repo_root / p for p in paths]

    if mode in ("check", "all"):
        docs = explicit if (explicit and mode == "check") else default_docs(repo_root, memory_dir)
        for d in docs:
            if not d.is_file():
                rows.append({"kind": "error", "file": _rel(d, repo_root), "line": 0,
                             "error": "no such file"})
                continue
            scanned["check"] += 1
            rows += check_doc(d, _rel(d, repo_root), repo_root, timeout, max_bytes)

    if mode in ("install", "all"):
        installs = explicit if (explicit and mode == "install") else default_installs(repo_root, days)
        for f in installs:
            if not f.is_file():
                rows.append({"kind": "error", "file": _rel(f, repo_root), "line": 0,
                             "error": "no such file"})
                continue
            scanned["install"] += 1
            got, skipped = check_install(f, _rel(f, repo_root), repo_root)
            rows += got
            unresolved += skipped

    drift = [r for r in rows if r["kind"] == "drift"]
    errors = [r for r in rows if r["kind"] == "error"]
    ok = [r for r in rows if r["kind"] == "ok"]
    judged = len(rows) - sum(1 for r in errors if r.get("line") == 0)
    scope = format_line(
        f"doc_probe {mode}: pinned claims and staged hashes in "
        f"{scanned['check']} doc(s) and {scanned['install']} INSTALL.md file(s)",
        population=judged + unresolved, included=judged,
        excluded={"INSTALL.md hash lines naming no staged file": unresolved} if unresolved else None,
    )
    return {"mode": mode, "files_scanned": scanned, "judged": judged,
            "ok_count": len(ok), "drift_count": len(drift), "error_count": len(errors),
            "unresolved_install_lines": unresolved, "scope": scope,
            "drift": drift, "errors": errors}


def _print_text(result: dict) -> None:
    print(result["scope"])
    for r in result["drift"]:
        print(f"DRIFT {r['file']}:{r['line']}: typed {r['claim']!r}, measured {r['value']!r}"
              + (f" ({r['staged']})" if "staged" in r else ""))
    for r in result["errors"]:
        print(f"ERROR {r['file']}:{r['line']}: {r['error']}")
    if not result["drift"] and not result["errors"]:
        print(f"no drift: {result['ok_count']} claim(s) re-measured and matched")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("mode", choices=("check", "install", "all"))
    ap.add_argument("paths", nargs="*")
    ap.add_argument("--repo-root", default=".")
    ap.add_argument("--memory-dir", default=None)
    ap.add_argument("--days", type=float, default=DEFAULT_INSTALL_DAYS)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    if args.mode == "all" and args.paths:
        ap.error("`all` scans the default sets; pass paths to `check` or `install`")
    repo_root = Path(args.repo_root).resolve()
    memory_dir = Path(args.memory_dir) if args.memory_dir else None
    result = run(args.mode, args.paths, repo_root, memory_dir, args.days)

    if args.json:
        print(json.dumps(result, indent=2, default=str))
    else:
        _print_text(result)
    if sum(result["files_scanned"].values()) == 0:
        print("doc_probe: scanned 0 files; an empty sweep is not a pass", file=sys.stderr)
        return 2
    if result["ok_count"] + result["drift_count"] + result["error_count"] == 0:
        # Files were read but no claim or staged hash was found in them: nothing was
        # re-measured, which is not "no drift" (Fable r1 F2, 2026-11-29).
        print(f"doc_probe: scanned {sum(result['files_scanned'].values())} file(s) but "
              "re-measured 0 claims; nothing was checked", file=sys.stderr)
        return 2
    return 1 if (result["drift_count"] or result["error_count"]) else 0


if __name__ == "__main__":
    sys.exit(main())
