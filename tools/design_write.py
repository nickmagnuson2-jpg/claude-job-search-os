#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""design_write.py -- the ONLY writer of design pages.

A design page is the spec for a fix that hit its review cap, a repeat P0, or an owner ruling:
every decision lives on it and nowhere else (owner ruling 2026-12-16 16:24, "page is the
spec"). A page is two files in output/<swarm>/<section id>-scratch/:

  DESIGN-<page id>.json   the source of truth
  DESIGN-<page id>.md     rendered from the JSON on every write, never edited

Both are written together under one lock by tools/validated_write.py, the steps frame_write
uses (lock, compare-and-swap on --expect-version, candidate validated before replace,
snapshot DESIGN-<page id>.v<N>.json, atomic replace). tools/check_design_page_write.py
blocks every other writer. The section list is read from framework/templates/design-page.md.

States: `draft` (from `new`, and after ANY write) and `final` (only `finalize`, which runs
every refusal). Review status is derived by `status`, never stored. Page hash = sha256 of
the canonical JSON (validated_write.canonical_hash); any change to the JSON changes it.

COMPUTED, NEVER INPUT: page id, version, state, section, ID numbers, the section-1 ledger
columns (addr, run, model, severity, location, summary, disposition) and the section-2/3
command output, its hash and hits. A caller supplying any of them is refused.

CLI, shaped like frame_write and workstream_write (JSON on stdout; a refusal is
md_table.out_error: status error, exit 1; finalize refusals are status refused, exit 2,
nothing written):
  design_write.py new --swarm-dir output/<swarm> --section S3 --branch B --tip SHA \\
      --trigger cap|repeat-P0|owner --evidence E [--evidence ...] [--cause-class C ...] \\
      [--repo-root DIR]
  design_write.py set-rows   --page P --expect-version N --section K --json FILE|-
  design_write.py run-search --page P --expect-version N --section 2|3 --command "<cmd>"
  design_write.py refresh    --page P --expect-version N [--path P ...] [--addr 12.F3 ...]
  design_write.py add-item   --page P --expect-version N --kind G|D --json FILE|-
  design_write.py supersede  --page P --expect-version N --id D1 --by D2
  design_write.py migrate    --page P --expect-version N
  design_write.py finalize   --page P --expect-version N
  design_write.py status     --page P
  design_write.py render     --page P [--check]
Every subcommand takes --root (default: the main checkout), where the review ledger,
data/workstreams/ and data/run-manifest/ are read.

CHECKS (RULING Q278 a, owner 2026-12-17). Security reviews kept finding P0s that were new
spellings of fixed ones, because checks listed bad spellings. So a schema-2 page answers, in
header `adds_check` (yes or no), whether it adds or changes a check, and section 13 states
for each check the file it lives in, the input class it covers and what it does with input
it does not recognize (`unrecognized`: refuse or allow). `finalize` refuses a security check
that does not refuse, a check in a guard file (check_guard_edit_approval.is_guarded) not
marked security, a refusing check whose refusal test is not a section-11 row pinning a live G
and no section-1 spelling, an allowing check with no reason, and adds_check no on a page whose
live decisions or changed section-2 hits name a guard file. SCHEMA: `new` writes schema 2. A
schema-1 page (from before the ruling) still renders and reports status as before, but
`finalize` refuses it until `migrate` takes it to schema 2 (as a draft, like any write); a
page already final stays final. Any other schema value is refused on every write.

`refresh` and `run-search` take over the S3 scratch scripts (owner consolidation 2,
2026-12-16 16:22): p0_tracker.py (finding history by run with a cause class; its cause list
is the default class list) and build_spec.py (fill the page from script output, never
retype it).
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))
import validated_write as vw  # noqa: E402  (lock, CAS, snapshot + replace; shared with frame_write)
from inbox_lock import file_lock  # noqa: E402
from md_table import JsonArgumentParser, out_ok, out_error, safe_cell, write_atomic  # noqa: E402
from vault_paths import main_checkout  # noqa: E402
import finding_write as fw  # noqa: E402  (the review-ledger reader and address parser)
import cross_model_gate as cmg  # noqa: E402
import launch_swarm as ls  # noqa: E402  (review families, the premise-check sandbox)
from workstream_archive import live_and_archived  # noqa: E402
import decision_write as dq  # noqa: E402  (question queue readers for the waiver)
import check_guard_edit_approval as guards  # noqa: E402  (the repo's one guard-file test)

REPO = TOOLS.parent
TEMPLATE = REPO / "framework" / "templates" / "design-page.md"

# p0_tracker.py's CAUSE_SET (S3, 2026-12-11), the default list; a page extends it in its
# header (3125.F13).
DEFAULT_CAUSE_CLASSES = [
    "claim-about-code-not-read", "input-not-available-at-score-time", "path-not-covered",
    "leakage", "measurement-claim-overstated", "fix-introduced", "other",
]
TRIGGERS = ("cap", "repeat-P0", "owner")
HISTORY_TRIGGERS = ("cap", "repeat-P0")
INPUT_CLASSES = ("fixed", "free text", "outside data", "run-time")
TAGS = ("mechanism", "policy")
SCHEMAS = (1, 2)            # 1: before RULING Q278 a (no section 13); 2: current
ADDS_CHECK = ("yes", "no")
CHECK_KINDS = ("security", "other")
UNRECOGNIZED = ("refuse", "allow")
OPTION_KINDS = ("at-source", "patch")
MARKS = ("changed", "unchanged")

SECTION_RE = re.compile(r"^(?:[SL]\d+[A-Za-z]?|org[A-Za-z0-9-]*)$", re.I)
ID_RE = re.compile(r"^([GD])([1-9]\d*)$")
QID_RE = re.compile(r"^Q[1-9]\d*$")
ADDR_RE = re.compile(r"^[1-9]\d*\.F[1-9]\d*$")
HEADING_EVIDENCE_RE = re.compile(r"^([\w-][\w.-]*\.md) (## .+)$")
PLACEHOLDER_RE = re.compile(r"^\s*<[^<>]+>\s*$")
FUNCTION_RE = re.compile(r"\b([A-Za-z_][\w.]*)\(\)")
PATH_LINE_RE = re.compile(r"^(.+):([1-9]\d*)$")
OUTPUT_CAP = 200_000       # characters of search output a page stores

HEADER_SET = ("branch", "tip", "trigger", "trigger_evidence", "cause_classes", "repo_root",
              "adds_check")
ROW_KEYS = {
    "1": ("addr", "cause_class", "spelling"),
    "4": ("input", "class", "supplier", "consumer", "accepted_form"),
    "5": ("rule", "requires"),
    "6": ("option", "at_source", "tag", "repeats"),
    "9": ("step", "implements"),
    "10": ("line", "proves", "command"),
    "11": ("test", "pins"),
    "13": ("check", "path", "kind", "covers", "unrecognized", "refusal_test", "allow_reason"),
}
LIST_KEYS = {"implements", "proves", "pins"}
MARK_KEYS = ("line", "mark", "reason", "d")
ITEM_KEYS = {"G": ("text",), "D": ("text", "source", "tag", "verified_against")}
ITEM_SECTION = {"G": "7", "D": "8"}


class Refused(vw.Refusal):
    """A refusal naming the page field it is about."""

    def __init__(self, field: str, message: str, **extra):
        super().__init__(message, field=field, **extra)


# ---------------------------------------------------------------- template

def template_placeholders(template: Path = TEMPLATE) -> set:
    """Every `<...>` placeholder the template uses. A page string containing one still holds
    template text, wherever it sits in the cell (Fable r1 B-F10)."""
    return set(re.findall(r"<[^<>\n]+>", template.read_text(encoding="utf-8")))


def section_titles(template: Path = TEMPLATE) -> dict:
    """{"0": "Header", ..., "13": ...} from the template's "## <n>. <title>" headings.
    The template is the schema: a template missing any of 0 to 13 stops the writer."""
    text = template.read_text(encoding="utf-8")
    found = dict(re.findall(r"^## (\d+)\. (.+?)\s*$", text, re.M))
    if sorted(found, key=int) != [str(n) for n in range(14)]:
        out_error(f"{template} must define sections 0 to 13 as '## <n>. <title>' headings; "
                  f"it defines {sorted(found, key=int)}", "template")
    return found


# ---------------------------------------------------------------- the page file

def page_paths(json_path: Path) -> tuple:
    return json_path, json_path.with_suffix(".md")


def load(path: Path) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as e:
        raise Refused("page", f"cannot read the page {path}: {e}")
    except ValueError as e:
        raise Refused("page", f"the page {path} is not JSON: {e}")
    if not isinstance(data, dict) or not isinstance(data.get("header"), dict):
        raise Refused("page", f"the page {path} is not a design page")
    return data


def check_location(path: Path, data: dict) -> None:
    """A page lives at output/<swarm>/<section id lower>-scratch/DESIGN-<page id>.json."""
    want = f"{str(data['header'].get('section') or '').lower()}-scratch"
    if (path.name != f"DESIGN-{data.get('page_id')}.json" or path.parent.name != want
            or path.parent.parent.parent.name != "output"):
        raise Refused("page", f"{path} is not where page {data.get('page_id')} lives "
                      f"(output/<swarm>/{want}/DESIGN-{data.get('page_id')}.json)")


def load_located(path: Path) -> dict:
    d = load(path)
    check_location(path, d)
    return d


def search_record() -> dict:
    return {"command": None, "output": None, "output_sha256": None, "exit": None, "hits": []}


def empty_page(page_id: str, header: dict) -> dict:
    return {
        "schema": 2, "page_id": page_id, "version": 1, "state": "draft", "header": header,
        "sections": {
            "1": {"filter": {"paths": [], "addrs": []}, "rows": []},
            "2": search_record(), "3": search_record(),
            "4": {"rows": []}, "5": {"rows": []},
            "6": {"rows": [], "waiver_question": None},
            "7": {"items": []}, "8": {"items": []},
            "9": {"rows": []}, "10": {"rows": []}, "11": {"rows": []},
            "12": {"text": ""}, "13": {"rows": []},
        },
        "id_counters": {"G": 0, "D": 0},
    }


# ---------------------------------------------------------------- structure (every write)

def _str(v) -> bool:
    return isinstance(v, str)


def checkout_root(value) -> Path:
    """repo_root is where the searches run, and the premise sandbox may read it: an absolute
    path to a checkout's top (it holds .git), never a folder above one, which would let a
    search read a sibling such as the sealed directory into a page that goes to an outside
    model (Fable r2 B-F2), and never empty or relative (B-F3)."""
    root = Path(str(value))
    if not (root.is_absolute() and (root / ".git").exists()):
        raise Refused("section0.repo_root", f"{value!r} is not the top folder of a checkout "
                      "(an absolute path holding .git)")
    return root


def structure_problems(d: dict) -> list:
    """(field, reason) for anything the page schema refuses. Run on every candidate before
    it replaces the live page; completeness is finalize's job, not this one's."""
    out = []
    schema = d.get("schema")
    if not (type(schema) is int and schema in SCHEMAS):    # True == 1; "2" is not 2
        return [("schema", f"schema is one of {SCHEMAS}; {schema!r} is not")]
    h = d.get("header") or {}
    if schema == 1 and "adds_check" in h:
        out.append(("section0.adds_check", "a schema-1 page has no adds_check; run `migrate`"))
    if schema > 1 and h.get("adds_check") not in (None, *ADDS_CHECK):
        out.append(("section0.adds_check", f"adds_check is one of {ADDS_CHECK}"))
    if h.get("trigger") not in TRIGGERS:
        out.append(("section0.trigger", f"trigger must be one of {', '.join(TRIGGERS)}"))
    ev = h.get("trigger_evidence")
    if not isinstance(ev, list):
        out.append(("section0.trigger_evidence", "trigger evidence must be a list"))
    else:
        for i, e in enumerate(ev):
            if not (_str(e) and (QID_RE.match(e) or ADDR_RE.match(e)
                                 or HEADING_EVIDENCE_RE.match(e))):
                out.append((f"section0.trigger_evidence[{i}]",
                            "evidence is a question id (Q12), a finding address (123.F4) or "
                            "a workstream heading ('<file>.md ## <heading start>')"))
    classes = h.get("cause_classes")
    if not (isinstance(classes, list) and all(_str(c) and c.strip() for c in classes)):
        out.append(("section0.cause_classes", "cause classes must be a list of names"))
        classes = []
    for k in ("section", "branch", "tip", "repo_root"):
        if not _str(h.get(k)):
            out.append((f"section0.{k}", f"{k} must be text"))
    S = d.get("sections") or {}
    last = last_section(d)
    if sorted(S, key=int) != [str(n) for n in range(1, last + 1)]:
        return out + [("sections", f"a schema-{schema} page has sections 1 to {last}")]
    for i, r in enumerate(S["1"].get("rows") or []):
        c = r.get("cause_class")
        if c and c not in classes:
            out.append((f"section1.rows[{i}].cause_class",
                        f"{c!r} is not in the header's cause classes"))
    for k in ("2", "3"):
        for i, hit in enumerate(S[k].get("hits") or []):
            if hit.get("mark") not in (None, "", *MARKS):
                out.append((f"section{k}.hits[{i}].mark", "mark is changed or unchanged"))
    enums = {("4", "class"): INPUT_CLASSES, ("6", "at_source"): OPTION_KINDS,
             ("6", "tag"): TAGS, ("13", "kind"): CHECK_KINDS,
             ("13", "unrecognized"): UNRECOGNIZED}
    for (k, key), allowed in enums.items():
        for i, r in enumerate(S.get(k, {}).get("rows") or []):
            if r.get(key) and r.get(key) not in allowed:
                out.append((f"section{k}.rows[{i}].{key}", f"{key} is one of {allowed}"))
    wq = S["6"].get("waiver_question")
    if wq is not None and not (_str(wq) and QID_RE.match(wq)):
        out.append(("section6.waiver_question", "a waiver question is a question id (Q12)"))
    for item in S["8"].get("items") or []:
        if item.get("tag") and item["tag"] not in TAGS:
            out.append((f"section8.{item.get('id')}.tag", f"tag is one of {TAGS}"))
    return out


def last_section(d: dict) -> int:
    """12 on a schema-1 page, 13 (Checks) from schema 2."""
    return 12 if d.get("schema") == 1 else 13


# ---------------------------------------------------------------- render

def _cell(v) -> str:
    if isinstance(v, list):
        v = ", ".join(str(x) for x in v)
    return safe_cell("" if v is None else str(v)).replace("\n", "<br>")


def _table(head: list, rows: list) -> list:
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    return out + ["| " + " | ".join(_cell(c) for c in r) + " |" for r in rows]


def render(d: dict) -> str:
    """The rendered page: the template's sections, in order, from the JSON alone."""
    t = section_titles()
    h, S = d["header"], d["sections"]
    L = [f"# Design page {d['page_id']}", "",
         f"<!-- Rendered by tools/design_write.py from DESIGN-{d['page_id']}.json on every "
         "write. Never edit this file. -->", "",
         f"State: {d['state']}. Version: {d['version']}. "
         f"Page hash: {vw.canonical_hash(d)}.", ""]

    def sec(n):
        L.extend([f"## {n}. {t[n]}", ""])

    def rows(n, keys):
        return [[r.get(k) for k in keys] for r in S[n]["rows"]]
    sec("0")
    L += _table(["Field", "Value"], [
        ["Page id", d["page_id"]], ["Section", h.get("section")],
        ["Branch and tip", f"{h.get('branch')} @ {h.get('tip')}"],
        ["Trigger", h.get("trigger")], ["Trigger evidence", h.get("trigger_evidence")],
        ["Cause classes", h.get("cause_classes")], ["Repo root", h.get("repo_root")]]
        + ([["Adds or changes a check", h.get("adds_check") or "unanswered"]]
           if last_section(d) > 12 else [])) + [""]
    sec("1")
    f = S["1"].get("filter") or {}
    L += [f"From the review ledger by paths {f.get('paths') or []} and addresses "
          f"{f.get('addrs') or []}.", ""]
    L += _table(["Addr", "Model", "Severity", "Location", "Summary", "Disposition",
                 "Cause class", "Spelling"],
                rows("1", ("addr", "model", "severity", "location", "summary", "disposition",
                           "cause_class", "spelling"))) + [""]
    for n in ("2", "3"):
        sec(n)
        s = S[n]
        if s.get("command") is None:
            L += ["(no search run yet)", ""]
            continue
        L += [f"Command: `{s['command']}` (exit {s.get('exit')}, output sha256 "
              f"{s.get('output_sha256')})", "", "```", (s.get("output") or "").rstrip("\n"),
              "```", ""]
        L += _table(["#", "Hit", "Mark", "Reason", "Decision"],
                    [[i, x.get("line"), x.get("mark"), x.get("reason"), x.get("d")]
                     for i, x in enumerate(s.get("hits") or [])]) + [""]
    sec("4")
    L += _table(["Input", "Class", "Supplier", "Consumer", "Accepted form"],
                rows("4", ROW_KEYS["4"])) + [""]
    sec("5")
    L += _table(["Rule", "What it requires"], rows("5", ROW_KEYS["5"])) + [""]
    sec("6")
    L += _table(["Option", "At source or patch", "Mechanism or policy",
                 "Earlier finding a patch repeats"], rows("6", ROW_KEYS["6"]))
    L += ["", f"Waiver question: {S['6'].get('waiver_question') or 'none'}", ""]
    sec("7")
    L += _table(["G", "Guarantee", "Superseded by"],
                [[i.get("id"), i.get("text"), i.get("superseded_by")]
                 for i in S["7"]["items"]]) + [""]
    sec("8")
    L += _table(["D", "Text", "Source", "Mechanism or policy", "Verified against",
                 "Superseded by"],
                [[i.get(k) for k in ("id", "text", "source", "tag", "verified_against",
                                     "superseded_by")] for i in S["8"]["items"]]) + [""]
    sec("9")
    L += _table(["#", "Step", "Implements"],
                [[n + 1, r.get("step"), r.get("implements")]
                 for n, r in enumerate(S["9"]["rows"])]) + [""]
    sec("10")
    L += _table(["Line", "Proves", "Command"], rows("10", ROW_KEYS["10"])) + [""]
    sec("11")
    L += _table(["Test", "Pins"], rows("11", ROW_KEYS["11"])) + [""]
    sec("12")
    L += [S["12"].get("text") or "", ""]
    if last_section(d) > 12:
        sec("13")
        L += _table(["Check", "Path", "Kind", "Input class it covers", "Unrecognized input",
                     "Refusal test", "Why it allows"], rows("13", ROW_KEYS["13"])) + [""]
    return "\n".join(L)


# ---------------------------------------------------------------- the write path

def mutate(path: Path, expect: int, change) -> dict:
    """Apply change(page) to the page re-read under the lock, with compare-and-swap, and
    write the JSON and the rendered page together (validated_write.write)."""
    js, md = page_paths(path)
    cj = js.with_name(f".{js.name}.candidate")
    cm = md.with_name(f".{md.name}.candidate")

    def prepare(current: dict, new: dict) -> None:
        version = new["version"]          # new holds only the computed version here
        new.update(change(copy.deepcopy(current)))
        new["version"] = version

    def validate(new: dict) -> None:
        bad = structure_problems(new)
        if bad:
            raise Refused(bad[0][0], f"candidate page refused: {bad[0][1]}; nothing was "
                          "written", problems=[{"field": f, "reason": r} for f, r in bad])
        cj.write_text(json.dumps(new, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        cm.write_text(render(new), encoding="utf-8")

    new, _none, prior = vw.write(
        js, expect, {}, load=load_located, noun="page", prepare=prepare, validate=validate,
        snapshot_for=lambda v: js.with_name(f"{js.stem}.v{v}.json"),
        candidates=[(cj, js), (cm, md)])
    return {"page": str(js), "page_id": new["page_id"], "version": new["version"],
            "state": new["state"], "snapshot": f"{js.stem}.v{prior}.json",
            "page_hash": vw.canonical_hash(new)}


def drafted(fn):
    """Wrap a change so the page it returns is a draft: only finalize sets final."""
    def change(d):
        d = fn(d)
        d["state"] = "draft"
        return d
    return change


# ---------------------------------------------------------------- new

def cmd_new(a) -> dict:
    swarm = Path(a.swarm_dir).resolve()
    if swarm.parent.name != "output":
        raise Refused("swarm_dir", f"{swarm} is not a run folder under output/")
    if not SECTION_RE.match(a.section):
        raise Refused("section0.section", f"{a.section!r} is not a section id (S3, L2, org)")
    root = checkout_root(Path(a.repo_root).resolve())
    sid = swarm.name[len("swarm-"):] if swarm.name.startswith("swarm-") else swarm.name
    folder = swarm / f"{a.section.lower()}-scratch"
    folder.mkdir(parents=True, exist_ok=True)
    header = {"section": a.section, "branch": a.branch, "tip": a.tip, "trigger": a.trigger,
              "trigger_evidence": list(a.evidence),
              "cause_classes": list(dict.fromkeys(DEFAULT_CAUSE_CLASSES + list(a.cause_class))),
              "repo_root": str(root), "adds_check": None}
    prefix = f"DESIGN-DP-{sid}-{a.section}-"
    with file_lock(folder / "DESIGN-new"):
        taken = [int(m.group(1)) for p in folder.glob(f"{prefix}*.json")
                 if (m := re.fullmatch(re.escape(prefix) + r"([1-9]\d*)\.json", p.name))]
        page_id = f"DP-{sid}-{a.section}-{max(taken, default=0) + 1}"
        data = empty_page(page_id, header)
        bad = structure_problems(data)
        if bad:
            raise Refused(bad[0][0], bad[0][1])
        js, md = page_paths(folder / f"DESIGN-{page_id}.json")
        cand = js.with_name(f".{js.name}.candidate")
        with file_lock(js):
            try:
                cand.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n",
                                encoding="utf-8")
                os.link(cand, js)            # atomic, and refuses to replace an existing page
                try:
                    write_atomic(md, render(data))
                except BaseException:
                    js.unlink(missing_ok=True)   # both files or neither
                    raise
            finally:
                cand.unlink(missing_ok=True)
    return {"page": str(js), "page_id": page_id, "version": 1, "state": "draft",
            "page_hash": vw.canonical_hash(data)}


# ---------------------------------------------------------------- set-rows

def read_json_arg(src: str):
    raw = sys.stdin.read() if src == "-" else Path(src).read_text(encoding="utf-8")
    try:
        return json.loads(raw)
    except ValueError as e:
        raise Refused("json", f"--json did not parse: {e}")


def _only(obj, allowed, where: str) -> None:
    if not isinstance(obj, dict):
        raise Refused(where, f"{where} must be an object")
    for k in obj:
        if k not in allowed:
            raise Refused(f"{where}.{k}", f"`{k}` cannot be set here (allowed: "
                          f"{', '.join(allowed) or 'nothing'}); computed fields and items "
                          "are never input. Nothing was written.")


def _rows(payload, n: str) -> list:
    _only(payload, ("rows",), f"section{n}")
    rows = payload.get("rows")
    if not isinstance(rows, list):
        raise Refused(f"section{n}.rows", "rows must be a list")
    for i, r in enumerate(rows):
        _only(r, ROW_KEYS[n], f"section{n}.rows[{i}]")
        for k in ROW_KEYS[n]:
            v = r.get(k, [] if k in LIST_KEYS else "")
            if not (isinstance(v, list) and all(_str(x) for x in v)
                    if k in LIST_KEYS else _str(v)):
                raise Refused(f"section{n}.rows[{i}].{k}",
                              f"{k} must be {'a list of ids' if k in LIST_KEYS else 'text'}")
    return [{k: r.get(k, [] if k in LIST_KEYS else "") for k in ROW_KEYS[n]} for r in rows]


def set_rows(d: dict, n: str, payload) -> dict:
    S = d["sections"]
    # A schema-1 page's adds_check is refused by structure_problems, which names migrate.
    if n == "13" and last_section(d) < 13:
        raise Refused("section13", "a schema-1 page has no checks section; run `migrate` "
                      "first (RULING Q278 a)")
    if n == "0":
        _only(payload, HEADER_SET, "section0")
        if "repo_root" in payload:
            checkout_root(payload["repo_root"])
        d["header"].update(payload)
    elif n == "1":
        rows = _rows(payload, "1")
        have = {r["addr"]: r for r in S["1"]["rows"]}
        for i, r in enumerate(rows):
            if r["addr"] not in have:
                raise Refused(f"section1.rows[{i}].addr", f"{r['addr']} is not in section 1; "
                              "rows come from the ledger by `refresh`")
            have[r["addr"]].update(cause_class=r["cause_class"], spelling=r["spelling"])
    elif n in ("2", "3"):
        _only(payload, ("marks",), f"section{n}")
        hits = S[n]["hits"]
        for i, m in enumerate(payload.get("marks") or []):
            _only(m, MARK_KEYS, f"section{n}.marks[{i}]")
            for k in MARK_KEYS:
                if not isinstance(m.get(k), (str, type(None))):
                    raise Refused(f"section{n}.marks[{i}].{k}", f"{k} must be text")
            match = [h for h in hits if h["line"] == m.get("line")]
            if not match:
                raise Refused(f"section{n}.marks[{i}].line",
                              "the search did not print that line; a mark names a hit")
            for h in match:
                h.update(mark=m.get("mark"), reason=m.get("reason"), d=m.get("d"))
    elif n in ("4", "5", "9", "10", "11", "13"):
        S[n]["rows"] = _rows(payload, n)
    elif n == "6":
        _only(payload, ("rows", "waiver_question"), "section6")
        S["6"]["rows"] = _rows({"rows": payload.get("rows", S["6"]["rows"])}, "6")
        if "waiver_question" in payload:
            S["6"]["waiver_question"] = payload["waiver_question"]
    elif n == "12":
        _only(payload, ("text",), "section12")
        if not _str(payload.get("text")):
            raise Refused("section12.text", "text must be text")
        S["12"]["text"] = payload["text"]
    else:
        raise Refused(f"section{n}", f"section {n} items are added by `add-item` and "
                      "changed by `supersede`, never set")
    return d


# ---------------------------------------------------------------- run-search / refresh

def run_sandboxed(cmd: str, root: Path) -> tuple:
    """(exit, stdout) of cmd run as launch_swarm runs a Premise command: its refusals first,
    then sandbox-exec with the premise profile (3123.F13). Raises Refused."""
    kind, r = ls.run_premise_command(cmd, root)
    if kind == "refused":
        raise Refused("command", f"the command {r}")
    if kind == "no_sandbox":
        raise Refused("command", f"{ls.SANDBOX_EXEC} is missing; searches run only sandboxed")
    if kind == "timeout":
        raise Refused("command", f"the command timed out after {ls.PREMISE_TIMEOUT}s")
    if len(r.stdout) > OUTPUT_CAP:
        raise Refused("output", f"the command printed {len(r.stdout)} characters; a page "
                      f"stores at most {OUTPUT_CAP}. Narrow it.")
    return r.returncode, r.stdout


def fill_search(d: dict, n: str, cmd: str) -> dict:
    """Store the command, its full output, the output hash and one hit per non-blank line;
    a mark on a line the new output still prints is kept."""
    root = checkout_root(d["header"].get("repo_root") or "")   # Fable r3 B-F5
    try:
        rc, output = run_sandboxed(cmd, root)
    except Refused as e:
        raise Refused(f"section{n}.{e.extra['field']}", e.message)
    old = {h["line"]: h for h in d["sections"][n].get("hits") or []}
    hits = []
    for line in hit_lines(output):
        prev = old.get(line) or {}
        hits.append({"line": line, "mark": prev.get("mark"), "reason": prev.get("reason"),
                     "d": prev.get("d")})
    d["sections"][n] = {"command": cmd, "output": output, "output_sha256": sha(output),
                        "exit": rc, "hits": hits}
    return d


def hit_lines(output: str) -> list:
    return [line for line in output.splitlines() if line.strip()]


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def ledger_rows(root: Path) -> dict:
    """{run number: row} for the review ledger, numbered as finding_write numbers runs."""
    out = {}
    for i, line in enumerate(fw.read_lines(fw.ledger_path(root)), start=1):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            out[i] = row
    return out


def pull_history(d: dict, root: Path) -> dict:
    """Section 1 from the review ledger (finding_write.collect): every finding of a row whose
    paths meet the filter, plus each listed address. Author columns are kept by address."""
    flt = d["sections"]["1"]["filter"]
    want = [p.rstrip("/") for p in flt["paths"]]
    addrs = set(flt["addrs"])
    found = [f for f in fw.collect(root)
             if f["addr"] in addrs
             or any(p == w or p.startswith(w + "/") for p in f["paths"] for w in want)]
    dup = sorted(a for a, c in Counter(f["addr"] for f in found).items() if c > 1)
    if dup:
        raise Refused("section1.rows", f"the ledger holds more than one finding at "
                      f"{', '.join(dup)}; an address must name one finding. Fix the ledger row "
                      "(tools/finding_write.py) before this page can track it")
    missing = sorted(addrs - {f["addr"] for f in found})
    if missing:
        raise Refused("section1.addrs", f"the ledger at {fw.ledger_path(root)} holds no "
                      f"finding {', '.join(missing)}")
    models = {i: r.get("model") for i, r in ledger_rows(root).items()}
    keep = {r["addr"]: r for r in d["sections"]["1"]["rows"]}
    d["sections"]["1"]["rows"] = [
        {"addr": f["addr"], "run": f["run"], "model": models.get(f["run"]),
         "severity": f["severity"], "location": f["location"], "summary": f["summary"],
         "disposition": f["disposition"],
         "cause_class": (keep.get(f["addr"]) or {}).get("cause_class", ""),
         "spelling": (keep.get(f["addr"]) or {}).get("spelling", "")} for f in found]
    return d


LEDGER_COLS = ("addr", "run", "model", "severity", "location", "summary", "disposition")


def _ledger_cols(row: dict) -> tuple:
    return tuple(row.get(k) for k in LEDGER_COLS)


def refresh(d: dict, root: Path, add_paths, add_addrs) -> dict:
    """Re-pull section 1 (adding any new paths and addresses to its filter) and re-run the
    stored section-2 and section-3 commands."""
    flt = d["sections"]["1"]["filter"]
    flt["paths"] = list(dict.fromkeys(flt["paths"] + list(add_paths)))
    flt["addrs"] = list(dict.fromkeys(flt["addrs"] + list(add_addrs)))
    d = pull_history(d, root)
    for n in ("2", "3"):
        if d["sections"][n].get("command"):
            d = fill_search(d, n, d["sections"][n]["command"])
    return d


# ---------------------------------------------------------------- items

def add_item(d: dict, kind: str, payload) -> tuple:
    n = ITEM_SECTION[kind]
    _only(payload, ITEM_KEYS[kind], f"section{n}")
    for k in ITEM_KEYS[kind]:
        if not _str(payload.get(k, "")):
            raise Refused(f"section{n}.{k}", f"{k} must be text")
    d["id_counters"][kind] += 1
    item_id = f"{kind}{d['id_counters'][kind]}"
    d["sections"][n]["items"].append(
        {"id": item_id, **{k: payload.get(k, "") for k in ITEM_KEYS[kind]},
         "superseded_by": None})
    return d, item_id


def items(d: dict) -> dict:
    return {i["id"]: i for n in ("7", "8") for i in d["sections"][n]["items"]}


def live_ids(d: dict) -> set:
    return {k for k, i in items(d).items() if not i.get("superseded_by")}


def supersede(d: dict, old: str, by: str) -> dict:
    all_items = items(d)
    m = ID_RE.match(old)
    field = f"section{ITEM_SECTION[m.group(1)] if m else '8'}.{old}.superseded_by"
    if old not in all_items:
        raise Refused(field, f"no item {old}")
    if all_items[old].get("superseded_by"):
        raise Refused(field, f"{old} is already superseded by {all_items[old]['superseded_by']}")
    if by == old or by not in live_ids(d) or by[0] != old[0]:
        raise Refused(field, f"{by} must be another live {old[0]} item")
    all_items[old]["superseded_by"] = by
    return d


def migrate(d: dict) -> dict:
    """Schema 1 to 2: an unanswered adds_check and an empty section 13 (RULING Q278 a)."""
    if d.get("schema") != 1:
        raise Refused("schema", f"migrate takes a schema-1 page to schema 2; this page is "
                      f"schema {d.get('schema')!r}")
    d["schema"] = 2
    d["header"]["adds_check"] = None
    d["sections"]["13"] = {"rows": []}
    return d


# ---------------------------------------------------------------- finalize

def heading_resolves(root: Path, ev: str) -> bool:
    """`<file>.md ## <heading start>` names a heading in that data/workstreams/ file or in
    the archive files of its old entries."""
    m = HEADING_EVIDENCE_RE.match(ev)
    f = dq.paths(root)["workstreams"] / m.group(1)
    return any(line.startswith(m.group(2)) for p in live_and_archived(f)
               for line in p.read_text(encoding="utf-8").splitlines())


def waiver_problem(d: dict, root: Path, qid: str):
    """Why question `qid` cannot waive the at-source option, or None. Owner ruling
    2026-12-16 16:45 ("your answer only"): a sealed question owned by a workstream, never
    the org, that names this page, is resolved, and is answered by a sealed chat-box
    capture of the owner's own pick (tools/ask_capture.py)."""
    p = dq.paths(root)
    events, problems = dq.read_lines(p["questions"])
    if problems:
        return f"the question queue is unreadable ({problems[0]})"
    asked = [e for e in events if e.get("type") == "asked" and e.get("id") == qid]
    if not asked:
        return f"no question {qid} in {p['questions']}"
    q = asked[-1]
    if not dq.record_sealed(q):
        return f"{qid} was edited outside decision_write (its seal does not verify)"
    owner = q.get("owner") or ""
    if not owner or owner in dq.ORG_NAMES:
        return f"{qid} is owned by {owner or 'no one'}; only a workstream's question waives"
    if not (p["workstreams"] / f"{owner}.md").is_file():
        return f"{qid}'s owner {owner!r} has no file in {p['workstreams']}"
    if not re.search(rf"(?<![\w-]){re.escape(d['page_id'])}(?![\w-])", q.get("question") or ""):
        return f"{qid} does not name page {d['page_id']}"
    done = [e for e in events if e.get("type") == "resolved" and e.get("id") == qid
            and dq.record_sealed(e)]
    if not done:
        return f"{qid} is not resolved"
    # The answer must BE the waiver: the resolved option's text, and the owner's captured
    # pick, both begin "waive" (the template's convention for a waiver question).
    texts = {str(o).split(":", 1)[0].strip(): str(o).split(":", 1)[-1].strip()
             for o in q.get("options") or []}
    if not texts.get(str(done[-1].get("option")), "").lower().startswith("waive"):
        return f"{qid} was resolved to an option that does not waive"
    captures, _bad = dq.read_lines(p["asks"])
    if not any(cq == qid and any(str(x).strip().lower().startswith("waive")
                                 for x in c.get("picks") or [])
               for cq, _at, c in dq.usable_captures(events, captures)):
        return (f"no sealed capture of the owner's own pick of a waiver answers {qid} "
                "(at or before its resolve)")
    return None


def verified_line(root: Path, ref) -> bool:
    """`path:line` names an existing line of a file inside the repo root."""
    m = PATH_LINE_RE.match(ref or "")
    f = (root / m.group(1)).resolve() if m else None
    try:
        return bool(f and f.is_relative_to(root.resolve()) and f.is_file()
                    and int(m.group(2)) <= len(f.read_text(encoding="utf-8").splitlines()))
    except (OSError, UnicodeDecodeError):
        return False


def snapshot_items(js: Path) -> list:
    out = []
    for snap in sorted(js.parent.glob(f"{js.stem}.v*.json")):
        try:
            out.append(items(json.loads(snap.read_text(encoding="utf-8"))))
        except (OSError, ValueError, KeyError, TypeError):
            pass                              # an unreadable snapshot proves nothing
    return out


def authored(n: str, s: dict) -> dict:
    """The author-set part of section n, for the template-text check: what a search printed
    and what the ledger holds are computed, and may quote template text (a search over this
    writer's own source prints <page id>; Fable r3 B-F1)."""
    if n in ("2", "3"):
        return {"command": s.get("command"),
                "hits": [{k: x.get(k) for k in ("mark", "reason", "d")}
                         for x in s.get("hits") or []]}
    # Section 1's ledger columns are computed; no other section's rows use those names.
    return {**s, "rows": [{k: v for k, v in row.items() if k not in LEDGER_COLS}
                          for row in s.get("rows") or []]}


def refusals(d: dict, js: Path, root: Path) -> list:
    """Every reason this page cannot be final, each naming its field."""
    out = []

    def r(field, reason):
        out.append({"field": field, "reason": reason})
    h, S = d["header"], d["sections"]

    held = template_placeholders()

    def walk(v, where):
        if isinstance(v, str):
            if PLACEHOLDER_RE.match(v) or any(t in v for t in held):
                r(where, "still template text")
        elif isinstance(v, dict):
            for k, x in v.items():
                walk(x, f"{where}.{k}")
        elif isinstance(v, list):
            for i, x in enumerate(v):
                walk(x, f"{where}[{i}]")
    walk(h, "section0")
    for n, s in S.items():
        walk(authored(n, s), f"section{n}")

    # 0: header
    for k in ("section", "branch", "tip", "trigger", "trigger_evidence", "cause_classes"):
        if not h.get(k):
            r(f"section0.{k}", "empty")
    asked, _p = dq.read_lines(dq.paths(root)["questions"])
    asked = {e.get("id") for e in asked if e.get("type") == "asked"}
    in_ledger = {f["addr"] for f in fw.collect(root)}
    for i, ev in enumerate(h.get("trigger_evidence") or []):
        if HEADING_EVIDENCE_RE.match(ev) and not heading_resolves(root, ev):
            r(f"section0.trigger_evidence[{i}]", "names no existing heading in "
              "data/workstreams/")
        elif QID_RE.match(ev) and ev not in asked:
            r(f"section0.trigger_evidence[{i}]", f"no question {ev} in the question queue")
        elif ADDR_RE.match(ev) and ev not in in_ledger:
            r(f"section0.trigger_evidence[{i}]", f"no finding {ev} in the review ledger")

    ids, live = items(d), live_ids(d)
    s3 = S["3"].get("output") or ""

    # 1: finding history
    rows1 = S["1"]["rows"]
    if not rows1 and h.get("trigger") in HISTORY_TRIGGERS:
        r("section1.rows", f"empty on a {h.get('trigger')} trigger")
    for row in rows1:
        for k in ("cause_class", "spelling"):
            if not row.get(k):
                r(f"section1.rows[{row['addr']}].{k}", "empty")
    try:
        fresh = pull_history(copy.deepcopy(d), root)["sections"]["1"]["rows"]
    except Refused as e:
        r("section1", f"the ledger cannot be re-read: {e.message}")
    else:
        if [_ledger_cols(x) for x in fresh] != [_ledger_cols(x) for x in rows1]:
            r("section1", "the review ledger changed since the last refresh; run `refresh`")

    # 2, 3: searches, re-run in the premise sandbox
    here = True
    try:
        checkout_root(h.get("repo_root") or "")
    except Refused as e:                # also when the folder is gone (Codex r3 B-F2)
        here = False
        r("section0.repo_root", f"{e.message}; set-rows --section 0 to point it at one")
    for n in ("2", "3"):
        s = S[n]
        if not s.get("command"):
            r(f"section{n}", "no search run")
            continue
        text = s.get("output") or ""
        if s.get("exit") not in (0, 1):
            r(f"section{n}.exit", f"the search failed (exit {s.get('exit')}); fix the command")
        if (s.get("output_sha256") != sha(text)
                or [x.get("line") for x in s.get("hits") or []] != hit_lines(text)):
            r(f"section{n}.hits", "the stored hits or hash do not match the stored output")
        if not here:
            continue
        try:
            again = run_sandboxed(s["command"], Path(h["repo_root"]))
        except Refused as e:
            again = None
            r(f"section{n}.output", f"the re-run was refused: {e.message}")
        if again is not None and again != (s.get("exit"), s.get("output")):
            r(f"section{n}.output", "a re-run prints different output or exit; run `refresh`")
    for i, hit in enumerate(S["2"].get("hits") or []):
        mark = hit.get("mark")
        if not mark:
            r(f"section2.hits[{i}].mark", "unmarked")
        elif mark == "unchanged" and not (hit.get("reason") or "").strip():
            r(f"section2.hits[{i}].reason", "unchanged without a reason")
        elif mark == "changed" and not (hit.get("d") in live and hit["d"].startswith("D")):
            r(f"section2.hits[{i}].d", "changed without a live D")

    # 4: inputs
    if not S["4"]["rows"]:
        r("section4", "empty")
    for i, row in enumerate(S["4"]["rows"]):
        for k in ("input", "class"):
            if not row.get(k):
                r(f"section4.rows[{i}].{k}", "empty")
        if row.get("accepted_form"):
            for k in ("supplier", "consumer"):
                if not row.get(k):
                    r(f"section4.rows[{i}].{k}", "an input with an accepted form needs one")
                elif not re.search(rf"(?<![\w.]){re.escape(row[k])}(?![\w])", s3):
                    r(f"section4.rows[{i}].{k}", f"{row[k]!r} is not in section 3's output")

    # 5, 6: rules, options
    for n in ("5", "6"):
        if not S[n]["rows"]:
            r(f"section{n}", "empty")
        for i, row in enumerate(S[n]["rows"]):
            for k in ROW_KEYS[n]:
                if k != "repeats" and not row.get(k):
                    r(f"section{n}.rows[{i}].{k}", "empty")
    if S["6"]["rows"] and not any(x.get("at_source") == "at-source" for x in S["6"]["rows"]):
        wq = S["6"].get("waiver_question")
        if not wq:
            r("section6", "no at-source option and no waiver question")
        else:
            why = waiver_problem(d, root, wq)
            if why:
                r("section6.waiver_question", why)

    # 7, 8: guarantees, decisions
    for n in ("7", "8"):
        if not S[n]["items"]:
            r(f"section{n}", "empty")
        for item in S[n]["items"]:
            if not item.get("text"):
                r(f"section{n}.{item['id']}.text", "empty")
    for item in S["8"]["items"]:
        if item["id"] not in live:
            continue
        f = f"section8.{item['id']}"
        if not item.get("source"):
            r(f"{f}.source", "empty")
        if item.get("tag") not in TAGS:
            r(f"{f}.tag", f"must be one of {TAGS}")
        if not verified_line(Path(h["repo_root"]), item.get("verified_against")):
            r(f"{f}.verified_against", "names no existing path:line in the repo root")
        for fn in FUNCTION_RE.findall(item.get("text") or ""):
            if fn not in s3:
                r(f"{f}.text", f"names {fn}(), which is not in section 3's output")

    # 9, 10: Do, Done when
    named_by_do = set()
    for n, key in (("9", "implements"), ("10", "proves")):
        if not S[n]["rows"]:
            r(f"section{n}", "empty")
        for i, row in enumerate(S[n]["rows"]):
            for k in ROW_KEYS[n]:
                if k != key and not row.get(k):
                    r(f"section{n}.rows[{i}].{k}", "empty")
            named = set(row.get(key) or []) & live
            if not named:
                r(f"section{n}.rows[{i}].{key}", "names no live G or D")
            if n == "9":
                named_by_do |= named
    for item in S["8"]["items"]:
        if item["id"] in live and item["id"] not in named_by_do:
            r(f"section8.{item['id']}", "no Do step names this live D")

    # 11: red tests
    if not S["11"]["rows"]:
        r("section11", "empty")
    pinned = set()
    for i, row in enumerate(S["11"]["rows"]):
        if not row.get("test"):
            r(f"section11.rows[{i}].test", "empty")
        pinned |= set(row.get("pins") or [])
    for row in rows1:
        if row["addr"] not in pinned:
            r(f"section11.pins.{row['addr']}", "this finding's spelling has no red test")
    for gid in sorted(i for i in live if i.startswith("G")):
        if gid not in pinned:
            r(f"section11.pins.{gid}", "this guarantee has no red test")

    # 12
    if not (S["12"].get("text") or "").strip():
        r("section12", "empty")

    # 13: checks (RULING Q278 a). The ruling binds every page, so a schema-1 page is not
    # finalized (Codex 1.F1, Fable F2); render and status still read it.
    if last_section(d) > 12:
        check_refusals(d, r)
    else:
        r("schema", "a schema-1 page has no checks section (RULING Q278 a); run `migrate`, "
          "answer adds_check, then finalize")

    # IDs: never renumbered, reused or dropped since any earlier version
    for i, c in Counter(i["id"] for n in ("7", "8") for i in S[n]["items"]).items():
        if c > 1:
            r(f"section{ITEM_SECTION[i[0]]}.{i}.id", "the id is used twice")
    reported = set()
    for snap in snapshot_items(js):
        for i, old in snap.items():
            field = f"section{ITEM_SECTION[i[0]]}.{i}.id"
            if field in reported:
                continue
            if i not in ids:
                r(field, "an id from an earlier version is gone")
                reported.add(field)
            elif ids[i].get("text") != old.get("text"):
                r(field, "the id now names different text than in an earlier version")
                reported.add(field)
    return out


def guard_paths(d: dict) -> list:
    """Guard files (check_guard_edit_approval.is_guarded) the page says it changes: the path
    of a live D's verified_against, or of a section-2 hit marked changed."""
    live = live_ids(d)
    refs = [i.get("verified_against") for i in d["sections"]["8"]["items"] if i["id"] in live]
    refs += [x.get("line") for x in d["sections"]["2"].get("hits") or []
             if x.get("mark") == "changed"]
    return sorted({p for p in (str(ref or "").split(":", 1)[0] for ref in refs)
                   if guards.is_guarded(p)})


def filled(v) -> bool:
    return bool(str(v or "").strip())


def check_refusals(d: dict, r) -> None:
    """A page says whether it adds or changes a check; each check states its file, the input
    class it covers and what it does with input it does not recognize, and a security check
    refuses it, shown by a section-11 test pinning a live G (recognize-or-refuse)."""
    h, S = d["header"], d["sections"]
    rows = S["13"]["rows"]
    answer = h.get("adds_check")
    touched = guard_paths(d)
    if answer not in ADDS_CHECK:
        r("section0.adds_check", "unanswered: say yes or no to whether this page adds or "
          "changes a check (set-rows --section 0)")
    elif answer == "no" and touched:
        r("section0.adds_check", f"the page changes guard file(s) {', '.join(touched)}, "
          "so it changes a check: answer yes and state it in section 13")
    elif (answer == "yes") != bool(rows):
        r("section13", "the page adds or changes a check and section 13 states none"
          if answer == "yes" else "adds_check is no, and section 13 lists a check")
    pins = {}
    for row in S["11"]["rows"]:
        pins.setdefault(row.get("test"), set()).update(row.get("pins") or [])
    live_g = {i for i in live_ids(d) if i.startswith("G")}
    spellings = {row.get("addr") for row in S["1"]["rows"]}
    for i, row in enumerate(rows):
        f = f"section13.rows[{i}]"
        for k in ("check", "path", "kind", "covers", "unrecognized"):
            if not filled(row.get(k)):
                r(f"{f}.{k}", "empty")
        if guards.is_guarded(str(row.get("path") or "")) and row.get("kind") != "security":
            r(f"{f}.kind", "a check in a guard file is a security check")
        if row.get("kind") == "security" and row.get("unrecognized") != "refuse":
            r(f"{f}.unrecognized", "a security check refuses input it does not recognize "
              "(RULING Q278 a, recognize-or-refuse)")
        pinned = pins.get(row.get("refusal_test")) or set()
        if row.get("unrecognized") == "refuse" and not (pinned & live_g
                                                         and not pinned & spellings):
            r(f"{f}.refusal_test", "names no section-11 test that pins a live G and no "
              "section-1 spelling: the test feeds the check input outside its class, not "
              "one example")
        if row.get("unrecognized") == "allow" and not filled(row.get("allow_reason")):
            r(f"{f}.allow_reason", "a check that lets unrecognized input through says why")


# ---------------------------------------------------------------- status

def status(d: dict, js: Path, root: Path) -> dict:
    """Review status, derived. Reviewed = the page is final AND each review family has a
    usable, unwaived ledger row whose page_hash (computed by codex_verify --page at
    dispatch) equals the current hash, AND those rows carry no P0 the push gate would block
    and no undispositioned P1."""
    h = vw.canonical_hash(d)
    # Rows of this page file, by its exact path (Codex r2 A-F2), at any version: a finding
    # against an earlier version still has to be dispositioned (Fable r2 B-F1).
    mine = [(n, r) for n, r in ledger_rows(root).items()
            if r.get("page") and Path(r["page"]).resolve() == js.resolve()
            and not r.get("waived") and cmg.row_is_usable(r)]
    covering = [(n, r) for n, r in mine if r.get("page_hash") == h]
    fams = {cmg.row_model(r) for _n, r in covering}
    # One rule, the gate's (cross_model_gate.families_cover page=True): Codex required, Fable
    # stands in for Grok with no end date (Fable 22.F1, F2: two homes disagreed on standin).
    used: list = []
    covered = cmg.families_cover(fams, len(ls.REVIEW_FAMILIES), used, str(js), page=True)
    have = fams | ({cmg.PAGE_STANDIN_SLOT} if used else set())
    standin = ls.REVIEW_FAMILIES[cmg.PAGE_STANDIN_SLOT] if used else None
    missing = [] if covered else sorted(set(ls.REVIEW_FAMILIES) - fams)
    blocking = []
    for n, r in mine:
        for f in r.get("findings") or []:
            sev = f.get("severity")
            if ((sev == "P0" and cmg.blocks_push(f))
                    or (sev == "P1" and not (f.get("disposition") or "").strip())):
                blocking.append({"addr": f"{n}.{f.get('id')}", "severity": sev,
                                 "disposition": f.get("disposition")})
    # RULING Q278 a: a finding that named one input, not the class that gets through.
    example_only = [f"{n}.{f.get('id')}" for n, r in mine for f in r.get("findings") or []
                    if f.get("example_only") is True]
    md = page_paths(js)[1]
    drift = (md.read_text(encoding="utf-8") if md.is_file() else None) != render(d)
    return {"page_id": d["page_id"], "state": d["state"], "version": d["version"],
            "page_hash": h,
            "reviewed": d["state"] == "final" and not missing and not blocking,
            "families": sorted(have), "missing_families": missing, "standin": standin,
            "reviews": [n for n, _r in covering], "blocking": blocking, "md_drift": drift,
            "example_only": example_only,
            "cause_counts": dict(Counter(row.get("cause_class") or "UNSET"
                                         for row in d["sections"]["1"]["rows"]))}


# ---------------------------------------------------------------- CLI

def main(argv=None):
    ap = JsonArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    default_root = str(main_checkout(REPO))

    def page_cmd(name, mutation=True):
        p = sub.add_parser(name)
        p.add_argument("--page", required=True)
        if mutation:
            p.add_argument("--expect-version", required=True, type=int,
                           help="MANDATORY compare-and-swap; a wrong value writes nothing")
        p.add_argument("--root", default=default_root)
        return p

    p = sub.add_parser("new")
    p.add_argument("--swarm-dir", required=True)
    p.add_argument("--section", required=True)
    p.add_argument("--branch", required=True)
    p.add_argument("--tip", required=True)
    p.add_argument("--trigger", required=True, choices=TRIGGERS)
    p.add_argument("--evidence", action="append", required=True)
    p.add_argument("--cause-class", action="append", default=[])
    p.add_argument("--repo-root", default=str(REPO))
    p.add_argument("--root", default=default_root)
    p = page_cmd("set-rows")
    p.add_argument("--section", required=True, choices=[str(n) for n in range(14)])
    p.add_argument("--json", required=True)
    p = page_cmd("run-search")
    p.add_argument("--section", required=True, choices=["2", "3"])
    p.add_argument("--command", required=True)
    p = page_cmd("refresh")
    p.add_argument("--path", action="append", default=[])
    p.add_argument("--addr", action="append", default=[])
    p = page_cmd("add-item")
    p.add_argument("--kind", required=True, choices=["G", "D"])
    p.add_argument("--json", required=True)
    p = page_cmd("supersede")
    p.add_argument("--id", required=True)
    p.add_argument("--by", required=True)
    page_cmd("migrate")
    page_cmd("finalize")
    page_cmd("status", mutation=False)
    p = page_cmd("render", mutation=False)
    p.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    root = Path(a.root)
    cmd = a.cmd  # a bare name: test_writer_coverage reads `cmd == "<op>"` by AST
    try:
        if cmd == "new":
            res = cmd_new(a)
            return out_ok("new", f"created {res['page_id']}", **res)
        js = Path(a.page).resolve()
        if cmd == "status":
            res = status(load_located(js), js, root)
            return out_ok("status", f"{res['page_id']} reviewed={res['reviewed']}", **res)
        if cmd == "render":
            return cmd_render(js, a.check)
        if cmd == "finalize":
            return cmd_finalize(js, a.expect_version, root)
        if cmd == "add-item":
            payload = read_json_arg(a.json)
            made = {}

            def add(d):
                d, made["id"] = add_item(d, a.kind, payload)
                return d
            res = dict(mutate(js, a.expect_version, drafted(add)), id=None)
            res["id"] = made["id"]
        else:
            if cmd == "set-rows":
                payload = read_json_arg(a.json)
                change = lambda d: set_rows(d, a.section, payload)  # noqa: E731
            elif cmd == "run-search":
                change = lambda d: fill_search(d, a.section, a.command)  # noqa: E731
            elif cmd == "refresh":
                change = lambda d: refresh(d, root, a.path, a.addr)  # noqa: E731
            elif cmd == "supersede":
                change = lambda d: supersede(d, a.id, a.by)  # noqa: E731
            elif cmd == "migrate":
                change = migrate
            res = mutate(js, a.expect_version, drafted(change))
        return out_ok(cmd, f"{res['page_id']} version {res['version']}", **res)
    except vw.Refusal as e:
        out_error(e.message, "refused", **e.extra)


def cmd_render(js: Path, check: bool):
    """--check: exit 1 when the rendered page differs from a render of the JSON. Without
    it, rewrite the rendered page from the JSON under the page lock."""
    with file_lock(js):
        d = load_located(js)
        md = page_paths(js)[1]
        want = render(d)
        drift = (md.read_text(encoding="utf-8") if md.is_file() else None) != want
        if check and drift:
            out_error(f"{md.name} differs from a render of {js.name}", "drift", drift=True)
        if check:
            return out_ok("render", "no drift", drift=False)
        write_atomic(md, want)
    return out_ok("render", "rewritten" if drift else "unchanged", rewritten=drift)


def cmd_finalize(js: Path, expect: int, root: Path):
    """Run every refusal on the page re-read under the lock; on any, print them all and exit
    2 with nothing written. Otherwise set state final in the same locked, compare-and-swap
    write. A page already final is left as it is."""
    def finalize(cur):
        if cur["state"] == "final":
            raise AlreadyFinal()
        bad = refusals(cur, js, root)
        if bad:
            raise FinalizeRefused(bad)
        cur["state"] = "final"
        return cur
    try:
        res = mutate(js, expect, finalize)
    except FinalizeRefused as e:
        print(json.dumps({"status": "refused", "page": str(js), "refusals": e.refusals},
                         ensure_ascii=False))
        sys.exit(2)
    except AlreadyFinal:
        # Re-finalizing would bump the version and detach every review row (Fable r1 B-F11).
        return out_ok("finalize", "already final; nothing written", page=str(js),
                      written=False)
    return out_ok("finalize", f"{res['page_id']} is final", written=True, **res)


class FinalizeRefused(Exception):
    """Raised inside the lock so the refusals are judged on the page as it is replaced."""

    def __init__(self, refusals):
        self.refusals = refusals


class AlreadyFinal(Exception):
    pass


if __name__ == "__main__":
    main()
