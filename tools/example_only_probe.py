#!/usr/bin/env python3
"""example_only_probe.py -- open review findings that named one input, not the class.

Why: RULING Q278 a asks a design-page reviewer to name the CLASS of input a check lets
through. codex_verify records a finding with no stated class as example_only, and
design_write status lists it per page, but nothing read that list across pages (Fable
4.F3). RULING Q298 b: /standup prints one line from this probe. Read-only, exit 0.

A finding counts when its ledger row marks example_only true and its disposition is blank.

Usage: PYTHONIOENCODING=utf-8 python3 tools/example_only_probe.py --repo-root . [--json]
Output (text): `example_only findings open: N` then one `addr severity location` line each.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import finding_write as fw  # noqa: E402


def probe(root: Path) -> dict:
    rows = []
    for i, _row, f in fw._findings(root):
        if f.get("example_only") is not True or (f.get("disposition") or "").strip():
            continue
        rows.append({"addr": f"{i}.{f.get('id')}", "severity": f.get("severity"),
                     "location": f.get("location")})
    return {"open_count": len(rows), "open": rows}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo-root", default=".")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    out = probe(Path(a.repo_root).resolve())
    if a.json:
        print(json.dumps(out))
    else:
        print(f"example_only findings open: {out['open_count']}")
        for r in out["open"]:
            print(f"{r['addr']} {r['severity']} {r['location'] or 'no location'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
