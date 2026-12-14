#!/usr/bin/env python3
"""Compare two saved job descriptions: title, capture metadata and body sentences, separately.

Usage:
  PYTHONIOENCODING=utf-8 python3 tools/jd_diff.py OLD.md NEW.md [--json]

Why: a raw line diff of a structured capture against a markdown capture reports most lines as
new when only the title and the pay changed. Captures differ in format (markdown bullets,
bold keys, fenced ATS output, wrapped lines), so the comparison must strip format first.

What it does:
  * splits each file into the TITLE heading (the first `# ` line), the capture METADATA (every
    line before the JD body: Last updated, Captured by, Source, Fetched by, key-value lines in
    any of the spellings `- key: v`, `key: v`, `- **Key:** v` (several per line, joined by
    ` · `), fenced `key v` for the ATS keys, and up to two bare short lines, read as title
    then location), and the JD BODY;
  * strips markdown bullets, emphasis, headings, fences and line wraps from the body, splits it
    into sentences and compares them in order;
  * prints three sections: title, metadata by key, and changed body sentences with counts over
    each side's total.

Writes nothing. Exit 0 on a comparison (changed or not), 2 when a file cannot be read.
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from count_report import format_line  # noqa: E402  every printed count states its reach

# Keys an ATS capture writes as `key value` (no colon) inside a fenced block (ats_board.py).
SPACE_KEYS = ("url", "live", "live_method", "posted", "published", "location", "dept",
              "team", "remote")
PREFIX_KEYS = {"captured by": "captured_by"}   # prose-shaped metadata lines, no colon
# Keys a capture header writes as `Key: value`. Only these make a colon line metadata: a body
# line such as "Responsibilities: ..." or "About Acme: ..." is a sentence (Q155, review 2729.F1).
# The list is the brief's capture keys plus the header keys the real JD captures under output/
# used on 2026-12-09, minus the "About ...:" lines among them, which were body text.
COLON_KEYS = frozenset(SPACE_KEYS) | {
    "last_updated", "source", "fetched_by", "fetched", "captured", "captured_by", "found_via",
    "company", "role", "apply", "apply_url", "posting_url", "website", "hm", "batch",
    "comp", "compensation", "equity", "min_exp", "created", "team_size",
    "department", "employment_type", "type", "timeline_note"}
# Bold `**Key:**` header spellings: COLON_KEYS plus the 21 bold spellings measured as capture
# header fields over 166 saved captures on 2026-12-13 (swarm 121326 S8,
# output/swarm-121326/s8-scratch/saved/scripts/bold_meta_keys.py), keyed with any trailing
# parenthetical removed: "Salary (YC field)" is "salary". A bold body line such as
# "- **Responsibilities:** own the rollout." is a sentence (2743.F1).
BOLD_KEYS = COLON_KEYS | {
    "department_/_team", "status", "title", "compensation_field", "role_family", "salary",
    "min_experience", "hiring_manager", "founders", "live_check", "list_url", "retrieved",
    "hiring_contact", "workplace_type", "industries", "functions", "company_type", "skill_level"}
PAREN_TAIL_RE = re.compile(r"\s*\([^()]*\)\s*$")
BARE_KEYS = ("title", "location")              # bare short lines before the body, in order
BARE_MAX_WORDS = 7

FENCE_RE = re.compile(r"```[\w-]*")
HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+")
BULLET_RE = re.compile(r"^\s*(?:[-*+•]|\d+[.)])\s+")
EMPHASIS_RE = re.compile(r"(\*\*|__|\*|(?<!\w)_(?=\S)|(?<=\S)_(?!\w))")
BOLD_KV_RE = re.compile(r"\*\*([^*:]{1,40}):\*\*\s*([^·]*)")
COLON_KV_RE = re.compile(r"^(?:[-*]\s+)?([A-Za-z][A-Za-z _-]{0,30}):\s+(\S.*)$")
FRONT_KV_RE = re.compile(r"^([A-Za-z][\w -]{0,30}):\s*(.*)$")
SPACE_KV_RE = re.compile(r"^(" + "|".join(SPACE_KEYS) + r")\s+(\S.*)$", re.I)
SENT_SPLIT_RE = re.compile(r"(?<=[.!?])[\"”')\]]*\s+(?=[A-Z0-9\"“(\[])")
BLANK_CHARS = " ​﻿"


def _key(name: str) -> str:
    return re.sub(r"[\s-]+", "_", name.strip().lower())


def _clean(line: str) -> str:
    """One line with fences removed and odd blanks (nbsp, zero-width) treated as space."""
    line = FENCE_RE.sub("", line)
    for ch in BLANK_CHARS:
        line = line.replace(ch, " ")
    return line.rstrip()


def _meta_pairs(line: str) -> list | None:
    """(key, value) pairs a metadata line carries, or None when it is not a metadata line."""
    s = line.strip()
    bold = BOLD_KV_RE.findall(s)
    if bold and re.match(r"^(?:[-*+]\s+)?\*\*", s):
        pairs = [(_key(PAREN_TAIL_RE.sub("", k)), v.strip().rstrip("·").strip()) for k, v in bold]
        return pairs if all(k in BOLD_KEYS for k, _ in pairs) else None
    low = s.lower()
    for prefix, key in PREFIX_KEYS.items():
        if low.startswith(prefix + " "):
            return [(key, s[len(prefix):].strip())]
    m = COLON_KV_RE.match(s)
    if m and _key(m.group(1)) in COLON_KEYS:
        return [(_key(m.group(1)), m.group(2).strip())]
    m = SPACE_KV_RE.match(s)
    if m:
        return [(_key(m.group(1)), m.group(2).strip())]
    return None


def _is_bare(line: str) -> bool:
    s = line.strip()
    return (0 < len(s.split()) <= BARE_MAX_WORDS and not s.endswith((".", "!", "?", ":"))
            and not HEADING_RE.match(s) and not BULLET_RE.match(s))


def _front_matter(lines: list, meta: dict) -> int:
    """Read a leading `---` front-matter block into `meta`, every `key: value` line in it, any
    key (COLON_KEYS limits only the header lines after it); return the index after its closing
    `---`. No block, or one never closed, reads nothing and returns 0."""
    first = next((n for n, ln in enumerate(lines) if ln.strip()), None)
    if first is None or lines[first].strip() != "---":
        return 0
    close = next((n for n in range(first + 1, len(lines)) if lines[n].strip() == "---"), None)
    if close is None:
        return 0
    for ln in lines[first + 1:close]:
        m = FRONT_KV_RE.match(ln.strip())
        if m:
            meta.setdefault(_key(m.group(1)), []).append(m.group(2).strip())
    return close + 1


def parse(text: str) -> dict:
    """{"title": str|None, "meta": {key: [values]}, "body": [sentences]}."""
    lines = [_clean(ln) for ln in text.splitlines()]
    title, meta, bare_used = None, {}, 0
    i = _front_matter(lines, meta)
    while i < len(lines):
        s = lines[i].strip()
        if not s or set(s) <= set("-=*_ "):
            i += 1
            continue
        if title is None and re.match(r"^#\s+", s):
            title = re.sub(r"^#\s+", "", s).strip()
            i += 1
            continue
        pairs = _meta_pairs(s)
        if pairs is not None:
            for k, v in pairs:
                meta.setdefault(k, []).append(v)
            i += 1
            continue
        if bare_used < len(BARE_KEYS) and _is_bare(s):
            meta.setdefault(BARE_KEYS[bare_used], []).append(s)
            bare_used += 1
            i += 1
            continue
        break
    return {"title": title, "meta": meta, "body": sentences(lines[i:])}


def _plain(line: str) -> str:
    line = HEADING_RE.sub("", line)
    line = BULLET_RE.sub("", line)
    line = EMPHASIS_RE.sub("", line)
    return re.sub(r"\s+", " ", line).strip()


def sentences(lines: list) -> list:
    """Body sentences: paragraphs re-joined across wraps, then split at sentence ends.
    A heading or a bullet starts its own paragraph; a blank line ends one."""
    # An empty paragraph splits to no sentence below, so a paragraph is closed without an
    # emptiness check (such a check could be removed with no change in output).
    paras, cur = [], []
    for raw in lines:
        raw = _clean(raw)
        heading = bool(HEADING_RE.match(raw))
        if not raw.strip() or heading or BULLET_RE.match(raw):
            paras.append(" ".join(cur))
            cur = []
        text = _plain(raw)
        if text:
            cur.append(text)
        if heading:
            paras.append(" ".join(cur))
            cur = []
    paras.append(" ".join(cur))
    out = []
    for p in paras:
        out += [s.strip() for s in SENT_SPLIT_RE.split(p) if s.strip()]
    return out


def compare(old_text: str, new_text: str) -> dict:
    a, b = parse(old_text), parse(new_text)
    meta = []
    for k in sorted(set(a["meta"]) | set(b["meta"])):
        va, vb = a["meta"].get(k), b["meta"].get(k)
        if va == vb:
            continue
        kind = "only_old" if vb is None else "only_new" if va is None else "changed"
        meta.append({"key": k, "kind": kind, "old": va, "new": vb})
    changed, removed, added = [], [], []
    sm = difflib.SequenceMatcher(a=a["body"], b=b["body"], autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        olds, news = a["body"][i1:i2], b["body"][j1:j2]
        pairs = min(len(olds), len(news)) if tag == "replace" else 0
        changed += [{"old": o, "new": n} for o, n in zip(olds[:pairs], news[:pairs])]
        removed += olds[pairs:]
        added += news[pairs:]
    return {
        "title": {"old": a["title"], "new": b["title"], "changed": a["title"] != b["title"]},
        "meta": meta,
        "body": {"old_total": len(a["body"]), "new_total": len(b["body"]),
                 "changed": changed, "removed": removed, "added": added},
    }


def render(r: dict, old: str, new: str) -> str:
    t, body = r["title"], r["body"]
    out = [f"OLD {old}", f"NEW {new}", "", "## Title heading"]
    if t["changed"]:
        out += [f"- old: {t['old']}", f"+ new: {t['new']}"]
    else:
        out.append(f"unchanged: {t['old']}")
    out += ["", f"## Capture metadata ({len(r['meta'])} key(s) differ)"]
    for m in r["meta"]:
        out.append(f"{m['key']} [{m['kind']}]: old={m['old']} new={m['new']}")
    n_ch, n_rm, n_add = len(body["changed"]), len(body["removed"]), len(body["added"])
    out += ["", "## Body sentences",
            format_line(f"body sentences of OLD {old}", body["old_total"],
                        body["old_total"] - n_ch - n_rm, {"changed": n_ch, "removed": n_rm}),
            format_line(f"body sentences of NEW {new}", body["new_total"],
                        body["new_total"] - n_ch - n_add, {"changed": n_ch, "added": n_add})]
    for c in body["changed"]:
        out += [f"- {c['old']}", f"+ {c['new']}"]
    out += [f"- (removed) {s}" for s in body["removed"]]
    out += [f"+ (added) {s}" for s in body["added"]]
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("old")
    ap.add_argument("new")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        old_text = Path(a.old).read_text(encoding="utf-8")
        new_text = Path(a.new).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        print(f"jd_diff: cannot read: {e}", file=sys.stderr)
        return 2
    r = compare(old_text, new_text)
    if a.json:
        print(json.dumps(r, indent=2, ensure_ascii=False))
    else:
        sys.stdout.write(render(r, a.old, a.new))
    return 0


if __name__ == "__main__":
    sys.exit(main())
