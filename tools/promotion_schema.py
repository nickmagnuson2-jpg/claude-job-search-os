#!/usr/bin/env python3
"""promotion_schema.py -- make a promotion an OBSERVABLE EVENT, and make exit 2 cost something.

Why this exists
---------------
On 2026-08-25 the corpus held 509 feedback rules, 358 of them (70.3%) never promoted.
The drain rate could not even be measured, because only 38 of the 149 promoted files
carried a date anywhere. A promotion left no record, so "are we draining faster than we
capture" had no answer. Per CLAUDE.md's enforcement trichotomy, "a field a schema demands"
is a real tier; a prose request to write the date down is not.

The second job is harder and matters more. A rule leaves the queue by one of two exits:

    exit1     mechanical -- a hook, a schema field, a deterministic check. Verifiable.
    exit2     a principle no gate can express, promoted into always-loaded MEMORY.md.

exit2 is unverifiable and cheap, and exit1 is verifiable and expensive, so exit2 is the
path of least resistance and will be taken by default unless it is made to cost something.
The mechanism: **a detector is the price of admission to exit2**. An exit2 rule must ship
a violation signature detectable in a session transcript after the fact -- slot three of
the trichotomy, "a record a run cannot skip". A rule too vague to write a detector for is
too vague to follow, so failing this check sends the rule back for restating rather than
into the loaded channel.

That requirement is enforced here, in the schema, rather than asked for in a prompt.

Invariants
----------
I1  promoted yes/partial  => `promoted_date: YYYY-MM-DD` present and a real date.
I2  promoted yes/partial  => `exit_path` present and one of exit1|exit2|terminal.
I3  exit_path == exit2    => `detector_signature` present and non-empty.
I4  exit_path present     => `reopen_gate` names a NUMBER ("3rd fire"), never the no-op
                             "reopen on the next dated fire", which cannot trip on a count.
I5  a grandfather entry   => carries a non-empty written reason.
I6  promoted              => its leading token is in the vocabulary, never invented.
I7  exit_path == exit2    => the rule is named in MEMORY.md, the channel exit2 MEANS.
I8  a COMPLETED exit1     => `exit1_gate` names a concrete gate (an executable file in the
    (exit1 + any promoted    repo: .py, .sh, or an executable hook) AND `exit1_evidence`
     value but no/not/false) names a pytest node (`tests/...py::test_name`) that pytest
                             itself collects and passes (I8 RUNS it), whose own body reaches
                             that gate and asserts. It binds the claim "this gate blocks the
                             origin" to one passing node, instead of to prose nobody can run.

I1 and I2 are waived for files listed in the grandfather file, which records promotions
made before the field existed. The waiver is deliberately noisy: the legacy debt is
counted and named rather than hidden, the same discipline tools/mutation-allow.json uses
for surviving mutants. I3 and I4 are NEVER waived -- they govern promotions made from now
on, and waiving them would rebuild the escape hatch this module exists to close.
I8 is never waived either, for the reason it exists: before it, `exit_path: exit1` was an
enum value anyone could write, and the archive measured what that bought -- all 30 exit-1
agents claimed their check blocked the origin, and independent replay found 16 did not
(workstream memory-hygiene, v2 codex F1). A waived I8 is that relabel with a permit.

Exit codes
----------
    0  every scanned file satisfies the invariants
    2  at least one violation (BLOCK -- an exit-0 warning is not a gate, since Claude Code
       never surfaces hook stderr)
    1  bad usage / unreadable inputs
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

if str(Path(__file__).resolve().parent) not in sys.path:   # once, as at REPO_ROOT below
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import learning_state  # noqa: E402  the one definition of the exit paths (swarm-120626c S1)

VALID_EXIT_PATHS = learning_state.EXIT_PATHS

# The vocabulary `promoted:` may open with. A qualifier after the token is ENCOURAGED --
# "partial -- open_draft.py reply mode (NOT proposed)" is the good shape -- but the TOKEN
# is what every consumer keys on, so it may not be invented.
#
# MEASURED 2026-09-21 across the live tier: 584 `no`, 119 `yes`, 52 `partial`, and 3
# strays ("n/a -- reference" x2, "SUPERSEDED ..." x1). The vocabulary was already closed
# in practice and enforced nowhere, which is the condition in which it drifts. The three
# strays currently read as PROMOTED by scan_promotion_candidates, because its recogniser
# fails OPEN: anything it does not recognise as no/not/false/partial is counted as a
# completed promotion and leaves the backlog silently.
#
# It includes the TIER NAMES as well as the yes/no/partial tokens, because
# scan_promotion_candidates deliberately reads a bare tier as a promotion and that
# behaviour is pinned by its own tests. Closing the vocabulary here rather than there is
# the point: the scanner must keep failing open on an unknown token (or every future tier
# lands in the backlog), so the vocabulary needs a gate somewhere that a human reads.
VALID_PROMOTED_TOKENS = (
    "no", "not", "false", "yes", "partial",
    "skill", "hook", "principle", "hard-rule", "framework", "script", "doc", "schema",
)

REPO_ROOT = Path(__file__).resolve().parents[1]
# Sibling tools (mutation_check, mutation_linemap, vault_paths) import by bare name.
if str(REPO_ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "tools"))
DEFAULT_GRANDFATHER = REPO_ROOT / "tools" / "promotion-schema-grandfather.json"

# A gate that names no number cannot trip on a count; it waits for a human to notice.
# 38 of the 69 live candidates read like this on 2026-08-25.
# A gate "names a number" in any of the three shapes people actually write, and the
# ordinal branch is GENERATED rather than enumerated.
#
# MEASURED 2026-09-21, and the old pattern was wrong in three ways at once. It listed
# `2nd|3rd|4th|5th|6th` literally, so "7th fire" and "32nd fire" were rejected -- and the
# corpus holds a rule at 31 occurrences. It required the number BEFORE the noun, so
# "TRIPPED by fire 6" was rejected. And `(?:fire|occurrence)\b` could not match the
# plural, so "reopen at 3 fires" and "2 more fires" were both rejected. Every one of
# those is a well-formed gate, and the check was reporting them as unset.
#
# That matters more than a missed match: the fix for an I4 violation is to EDIT the rule
# file, so a detector that rejects good gates makes the corpus worse when it is obeyed.
_NUMBER_IN_GATE = re.compile(
    r"\b(?:"
    r"\d+\s*(?:st|nd|rd|th)"                                        # 2nd time, 3rd, 32nd fire
    r"|\d+\s*(?:more\s+)?(?:dated\s+)?(?:fire|occurrence|instance|catch|time)s?"
    r"|(?:fire|occurrence|instance)s?\s*#?\s*\d+"                   # fire 6, occurrence 2
    r"|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth"
    r")\b",
    re.IGNORECASE,
)

_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# I8. A gate is a file the interpreter or the hook runner executes: Python, shell, or an
# extensionless executable hook (tools/hooks/pre-push). A document is the "written down
# and followed" tier, which CLAUDE.md says is not built yet, and a data file (an allowlist
# JSON, a config) is something a gate READS, so neither is a gate.
_GATE_SUFFIXES = (".py", ".sh", "")
# The evidence is a pytest node id: a test file, then `::`, then the test, optionally inside
# a class and optionally parametrized. `tests/scripts/test_x.py::test_y[case]`.
_EVIDENCE_NODE = re.compile(r"^(?P<path>tests/[^\s:]+\.py)::(?:(?P<cls>[A-Za-z_]\w*)::)?"
                            r"(?P<test>test\w*)(?P<param>\[[^\]]*\])?$")


def parse_frontmatter(text: str) -> dict:
    """Flat key/value scrape of the YAML frontmatter block.

    Deliberately not yaml.safe_load: these files nest the keys we want under `metadata:`
    and carry prose values with unescaped colons. We only ever read scalars, and a flat
    scrape reads the same key identically whether it sits at the top level or under
    metadata. Values keep their raw text; quotes are stripped.
    """
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end == -1:
        return {}
    out: dict[str, str] = {}
    lines = text[3:end].splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.*)$", line)
        if not m:
            continue
        key, val = m.group(1), m.group(2).strip()

        # YAML BLOCK SCALARS. `reopen_gate: >-` puts the value on the FOLLOWING lines,
        # and the flat scrape used to store the marker ">-" as the value. Measured
        # 2026-09-21: one file in the corpus writes its gate this way, and its gate is
        # word-perfect ("4th fire, OR any fix shipped with a test that was never run
        # against the reverted code") -- reported as naming no number for as long as the
        # check has existed. A parser that silently returns a marker instead of a value
        # makes every downstream check wrong about that file, in the direction of
        # inventing a defect.
        if re.fullmatch(r"[>|][-+]?", val):
            indent = len(line) - len(line.lstrip())
            parts = []
            while i < len(lines):
                nxt = lines[i]
                if nxt.strip() and (len(nxt) - len(nxt.lstrip())) <= indent:
                    break
                parts.append(nxt.strip())
                i += 1
            val = " ".join(x for x in parts if x)

        if val[:1] in ("'", '"') and val[-1:] == val[:1] and len(val) >= 2:
            val = val[1:-1]
        out[key] = val
    return out


def claims_a_landed_gate(value: str) -> bool:
    """True for every `promoted:` value that says some enforcement LANDED, which is the
    population I8 holds.

    It is the union of two readers. scan_promotion_candidates.is_promoted fails OPEN:
    only no/not/false read as unpromoted, so `promoted: hook` and every bare tier leave the
    backlog, and a bare tier must not be a route around I8. It also keeps `partial` IN the
    backlog, but a partial claims that half of a gate landed (is_promoted_value, I1/I2), and
    the half that landed is exactly what I8 asks to see.
    """
    return not reads_as_unpromoted(value)


def reads_as_unpromoted(value: str) -> bool:
    """True when a `promoted:` value says nothing landed: it opens with the WORD no, not or
    false (an annotated "no -- reason" included), or it is empty or "0".

    The one definition. tools/scan_promotion_candidates.is_promoted imports it, so the
    backlog and I8 cannot disagree about a value. They did: I8 read the leading token, which
    stops at "_" or a digit, while the scanner used a word boundary, so `promoted: not_yet`
    left the backlog and skipped I8 (Grok r6 P1, 2026-11-06). `\\b` keeps a tier that merely
    starts with those letters ("none", "notation") promoted, and fails OPEN on purpose: tier
    names are open-ended.
    """
    v = str(value or "").strip().lower()
    return bool(re.match(r"^(?:no|not|false)\b", v)) or v in ("", "0")


def is_promoted_value(value: str) -> bool:
    """True for `yes` and `partial`. Both are promotions and both need a record.

    `partial` counts deliberately: it means enforcement is half-landed, which is a
    promotion event that happened on a date via some exit path, and the half that landed
    is exactly the part a future session will otherwise re-derive from scratch.
    """
    v = (value or "").strip().lower()
    return v.startswith("yes") or v.startswith("partial")


def promoted_token(value: str) -> str:
    """The leading word of a `promoted:` value, lowercased. '' when there is none."""
    m = re.match(r"\s*([A-Za-z][A-Za-z/-]*)", str(value or ""))
    if not m:
        return ""
    tok = m.group(1).lower().rstrip("-")
    # "n/a" is one token, not "n"; keep the slash so it cannot masquerade as a tier.
    return tok


def gate_names_a_number(gate: str) -> bool:
    return bool(_NUMBER_IN_GATE.search(gate or ""))


def load_grandfather(path: Path) -> dict:
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a JSON object of file -> reason")
    return data


def _gate_path(gate: str) -> str:
    """The file part of an `exit1_gate` value: its first token, before any `::` suffix."""
    first = (gate or "").strip().split()
    return first[0].split("::", 1)[0].strip("`") if first else ""


def _escapes_repo(rel: str) -> bool:
    """True for an absolute path or one that climbs out with `..`: neither names a repo file."""
    p = Path(rel)
    return p.is_absolute() or rel.startswith("~") or ".." in p.parts


def _module_is_gate(module: str, gate_file: str) -> bool:
    """True when a dotted import names THIS gate file: the bare stem (the repo puts tools/
    on sys.path, so `import check_x` is the house style), or a dotted path that is a
    suffix of the gate's path. `vendor.check_x` shares the stem and is a different module."""
    gate_mod = Path(gate_file).with_suffix("").as_posix()
    dotted = module.replace(".", "/")
    return dotted == Path(gate_file).stem or gate_mod == dotted or gate_mod.endswith("/" + dotted)


def _visible(tree: ast.Module, node) -> list:
    """The statements whose bindings the cited node can see: the module's own top level
    (descending into if/try/with blocks, never into another function or class), plus the
    node itself. An import inside a SIBLING test binds nothing here; using it raises
    NameError before the gate is reached."""
    out, stack = [], list(tree.body)
    while stack:
        st = stack.pop()
        if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        out.append(st)
        for field in ("body", "orelse", "finalbody", "handlers"):
            stack.extend(getattr(st, field, None) or [])
    return out + [node]


def _gate_refs(tree: ast.Module, gate_file: str, node) -> tuple[set[str], set[str]]:
    """What a test may use to reach a .py gate. Returns (names, chains): a NAME bound
    directly to the gate module or to something imported from it, and an attribute CHAIN
    (`tools.check_x`) for a dotted import, which binds only its top package -- a use of
    `tools.other` is not a use of the gate."""
    names: set[str] = set()
    chains: set[str] = set()
    gate_assigns: set[int] = set()
    scope = _visible(tree, node)
    # Imports come from the flattened top-level statements themselves (never a walk into
    # them, which would enter a function defined inside an `if`), plus anything in the node.
    found = scope[:-1] + list(ast.walk(node))
    # A module-level constant that names the gate path (`HOOK = REPO / "tools/x.py"`) is
    # how a test that runs a hook or script usually reaches it. Adjacent string pieces are
    # joined with "/", so `REPO / "tools" / "x.py"` names the path too.
    for st in scope:
        if isinstance(st, ast.Assign) and st is not node:
            consts = sorted((c for c in ast.walk(st.value)
                             if isinstance(c, ast.Constant) and isinstance(c.value, str)),
                            key=lambda c: (c.lineno, c.col_offset))
            pieces = [c.value for c in consts]
            if _names_a_path("/".join(pieces), gate_file) or any(
                    _names_a_path(x, gate_file) for x in pieces):
                names.update(t.id for t in st.targets if isinstance(t, ast.Name))
                gate_assigns.add(id(st))
    if gate_file.endswith(".py"):
        _add_gate_imports(found, gate_file, names, chains)
    # A name the MODULE binds again to something else (an assignment, a def, a non-gate
    # import, an `except ... as`) may not hold the gate when the test runs. Order is not
    # modelled, so any second binding drops the name: fail closed.
    other = _module_rebindings(tree, scope[:-1], gate_file, gate_assigns)
    names -= other
    chains = {c for c in chains if c.split(".")[0] not in other}
    return names, chains


def _add_gate_imports(found, gate_file: str, names: set[str], chains: set[str]) -> None:
    for imp in found:
        if isinstance(imp, ast.Import):
            for a in imp.names:
                if not _module_is_gate(a.name, gate_file):
                    continue
                if a.asname or "." not in a.name:
                    names.add(a.asname or a.name)
                else:
                    chains.add(a.name)
        elif isinstance(imp, ast.ImportFrom) and _module_is_gate(imp.module or "", gate_file):
            names.update(a.asname or a.name for a in imp.names)


_BLOCK_FIELDS = ("body", "orelse", "finalbody", "handlers")


def _module_rebindings(tree: ast.Module, stmts: list, gate_file: str,
                       gate_assigns: set[int]) -> set[str]:
    """Names the module binds to something OTHER than the gate. `stmts` is the flattened
    top level from _visible, so a compound statement contributes only its HEADER (a for
    target, a with-as, a walrus in a test); its body is already in the list and is never
    walked into twice."""
    other: set[str] = set()
    for st in (x for x in stmts if id(x) not in gate_assigns):
        if isinstance(st, (ast.Import, ast.ImportFrom)):
            gate_from = isinstance(st, ast.ImportFrom) and _module_is_gate(st.module or "",
                                                                           gate_file)
            other |= {a.asname or a.name.split(".")[0] for a in st.names
                      if not (gate_from or (isinstance(st, ast.Import)
                                            and _module_is_gate(a.name, gate_file)))}
        else:
            other |= {getattr(st, "name", None)} - {None}      # `except ... as name`
            header = [v for f, v in ast.iter_fields(st) if f not in _BLOCK_FIELDS]
            for part in (x for v in header for x in (v if isinstance(v, list) else [v])):
                if isinstance(part, ast.AST):
                    other |= {n.id for n in ast.walk(part)
                              if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    # Module-level defs and classes, including those inside a top-level block, but never
    # a method or a nested def: those bind inside their own scope.
    stack = list(tree.body)
    while stack:
        st = stack.pop()
        if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            other.add(st.name)
        else:
            stack.extend(x for f in _BLOCK_FIELDS for x in (getattr(st, f, None) or []))
    return other


def _names_a_path(value: str, gate_file: str) -> bool:
    """A string names the gate when one of its whitespace tokens IS the gate path or ends
    in `/<gate path>` (an absolute spelling of the same file). A shared basename is not
    the same file: `tests/scripts/test_check_x.py` and `/tmp/check_x.py` both contain
    `check_x.py`."""
    toks = (t.strip("'\"`,;()[]") for t in value.split())
    return any(t == gate_file or t.endswith("/" + gate_file) for t in toks)


def _reaches_gate(node, tree: ast.Module, gate_file: str) -> bool:
    names, chains = _gate_refs(tree, gate_file, node)
    # A name the test rebinds locally (an argument, an assignment) is not the import.
    local = {n.id for n in ast.walk(node) if isinstance(n, ast.Name)
             and isinstance(n.ctx, ast.Store)}
    local |= {a.arg for a in ast.walk(node.args) if isinstance(a, ast.arg)}
    names -= local
    chains = {c for c in chains if c.split(".")[0] not in local}
    def uses_gate(n) -> bool:
        return bool(
            (isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id in names)
            or (isinstance(n, ast.Attribute)
                and any(ast.unparse(n) == c or ast.unparse(n).startswith(c + ".")
                        for c in chains))
            or (isinstance(n, ast.Constant) and isinstance(n.value, str)
                and _names_a_path(n.value, gate_file)))

    # The BODY only: a decorator's strings (a parametrize list naming the gate path) are
    # arguments the test receives, not code that reaches the gate.
    return any(uses_gate(n) for st in node.body for n in ast.walk(st))


def _find_node(tree: ast.Module, cls: str | None, test: str):
    """The source of the named test: a module-level def, or a method of the named class.
    Only its body is read here (reach and assertion). Whether pytest collects it is
    pytest's answer, asked by _pytest_verdict, not guessed from the AST."""
    body = tree.body
    if cls:
        owner = next((n for n in body if isinstance(n, ast.ClassDef) and n.name == cls), None)
        if owner is None:
            return None
        body = owner.body
    return next((n for n in body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                 and n.name == test), None)


PYTEST_TIMEOUT = 120
_SUMMARY_COUNT = re.compile(r"(\d+) (passed|failed|skipped|errors?|xfailed|xpassed|deselected)")


def _pytest(repo_root: Path, *args: str) -> tuple[int, str]:
    """Run pytest on this repo's tests. (exit code, combined output). -1 when it could not
    run at all (timeout, interpreter missing): unknowable, which the caller fails closed on."""
    try:
        # PYTEST_ADDOPTS from the caller (-x, -n, -qq) would change what the output means.
        env = {k: v for k, v in os.environ.items() if k != "PYTEST_ADDOPTS"}
        p = subprocess.run([sys.executable, "-m", "pytest", "-p", "no:cacheprovider", *args],
                           cwd=str(repo_root), capture_output=True, text=True, env=env,
                           encoding="utf-8", errors="replace", timeout=PYTEST_TIMEOUT)
    except (subprocess.TimeoutExpired, OSError) as e:
        return -1, str(e)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def _pytest_verdict(repo_root: Path, node_id: str) -> str | None:
    """Ask pytest itself whether the cited node exists and passes. None when it does; else
    the reason. Replaces six rounds of static guessing at pytest's collection rules
    (fixtures named test_*, __init__/__new__ classes, parameter ids, skip and skipif marks),
    each round of which found a case the guess got wrong (Nick's decision, 2026-11-06).

    Collected: `--collect-only -q` must list the node itself, or for an id-less parametrized
    test at least one `node[...]` case. Passes: a run must report passed tests and no
    skipped, failed or errored ones, so an unconditional or literal-true skip, a missing
    async plugin, and a failing assertion are all not evidence.
    """
    rc, out = _pytest(repo_root, "--collect-only", "-q", node_id)
    if rc == -1:
        return f"pytest could not run ({out[:120]}), so the node is unverified, not proven"
    listed = [ln.strip() for ln in out.splitlines() if "::" in ln]
    if not any(ln == node_id or ln.startswith(node_id + "[") for ln in listed):
        return "pytest does not collect it"
    rc, out = _pytest(repo_root, "-q", "-rA", node_id)
    if rc == -1:
        return f"pytest could not run ({out[:120]}), so the node is unverified, not proven"
    # Only pytest's own final summary line counts. Captured output that -rA prints (a test
    # that logs "3 failed") must not be read as the result.
    summary = next((ln for ln in reversed(out.splitlines()) if _SUMMARY_COUNT.search(ln)), "")
    counts = {}
    for n, kind in _SUMMARY_COUNT.findall(summary):
        counts[kind.rstrip("s") if kind.startswith("error") else kind] = int(n)
    bad = {k: v for k, v in counts.items() if k in ("failed", "skipped", "error", "xfailed")}
    if rc != 0 or not counts.get("passed") or bad:
        what = ", ".join(f"{v} {k}" for k, v in bad.items()) or f"exit {rc}"
        return f"pytest does not pass it ({what})"
    return None


def _asserts(node) -> bool:
    """An `assert` statement, or a `pytest.raises(...)` call (as a context manager or not),
    in the node's own body. An attribute merely NAMED raises is not one (Codex r6 F3)."""
    for st in node.body:
        for n in ast.walk(st):
            if isinstance(n, ast.Assert):
                return True
            if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                    and n.func.attr == "raises" and isinstance(n.func.value, ast.Name)
                    and n.func.value.id == "pytest"):
                return True
    return False


# ---------------------------------------------------------------- reach: break the gate
#
# WHY (Nick, 2026-11-28, Q23). I8 decided "the cited test reaches the gate" by reading the
# test's text (_reaches_gate). Nick rejected both repair options: the fault both shared was
# inferring reach from code text. The CLAUDE.md mutation rule says the same thing about
# every test: a green test is not evidence, a test that dies when the behavior breaks is.
#
# So reach is MEASURED. In a scratch worktree of HEAD (never the live tree: several of these
# gates are wired hooks), the cited node runs alone and must pass; one recorder pass
# (mutation_linemap, stdlib sys.monitoring, follows subprocess hooks) names the gate lines
# that node executes; then mutation_check's own operators break those lines one at a time
# and the node runs again. The first failure that counts (below) is the proof: an assertion
# in the node's own test file, with the mutated function's execution marker present. Other
# failures are tallied and the loop goes on.
#
# Module-level lines are never candidates: breaking them shows only that the test IMPORTS
# the gate, which is the name inference this replaces.
#
# WHAT "proven" SHOWS, AND ITS LIMIT. One mutant made the node fail an assertion IN ITS
# OWN FILE while the mutated function's marker was set. That is reach: the node observes
# some decision of the gate. It is not proof that the node checks the rule's ORIGIN
# decision; on 2026-11-28 several proven rules were killed in a helper (a message
# formatter, a worktree parser). Read a proven row as "this test sees the gate", never as
# "this test replays the origin". The kill is also NOT re-checked against the unmutated
# gate (see the parked list).
#
# A MISSING LINE RECORD IS UNKNOWN (mutation_linemap's own rule): a child started with a
# scrubbed environment never loads the recorder. When NO gate line at all is recorded, every
# function-level mutant runs (capped) and kills decide as usual. When SOME lines are
# recorded, only those run: the unrecorded lines of a partial record are not candidates (see
# the parked list). 2026-11-28: the first run read two no-record rules as
# not_proven_unreached; that verdict is no longer written.
#
# A KILL COUNTS ONLY IF THE MUTATED FUNCTION RAN (Grok narrow F1, 2026-11-28). A mutant
# changes the gate's TEXT too, so a node that reads the source and asserts on it fails
# without running anything. Each mutant therefore carries an execution sentinel: its
# enclosing function's first statement touches a marker file at an absolute path in a
# per-run scratch directory (no environment needed, so a scrubbed child writes it too). A
# failure with no marker is counted as unexecuted_kills and proves nothing.
#
# A function the recorder saw run at IMPORT time in the PARENT process is not a candidate
# (Fable narrow F2): breaking it shows the node imports the gate. This exclusion has no
# effect on a child the recorder cannot see (parked list). Node runs pass
# --show-capture=no, so the node's own prints never reach the classifier (Grok narrow F2).
#
# KNOWN FALSE-PROOF CLASSES, PARKED (review rounds of 2026-11-28; org 1e ruled the round on
# 2f701c4d the last of the night, so these are recorded, not fixed). A "proven" row can be
# wrong when:
#   - the node runs the mutated function AND asserts on the gate's source TEXT (for example
#     calls blocks("bad"), ignores the result, then asserts "return 2" in the file): the
#     sentinel shows the function ran, and the text assertion fails on the mutant
#     (Grok final F1, Fable final F2). The sentinel marks function entry, not execution of
#     the mutated statement;
#   - the node loads the gate INSIDE its body (exec_module, reload, run_path), so
#     import-built constants are recorded under the node's id, not as import time, and an
#     assertion on such a constant proves nothing about a decision (Fable final F1);
#   - the gate runs in a scrubbed child: nothing is recorded, so the child's import-time
#     helpers stay candidates, the sentinel marks them, and a constant built at the child's
#     import can read proven (Grok caveat F1, rated P0 as a header omission);
#   - the node's failure was not caused by the mutant (a flaky assertion, or state left by
#     an orphaned grandchild of a timed-out mutant run; _run_node uses plain
#     subprocess.run): the kill is not re-run against the unmutated gate (Fable caveat F2).
# Source fix (not built): line-level execution evidence for the mutated statement itself
# (a sentinel on that statement, not at function entry), recorder-independent exclusion of
# import-time code, and a confirming unmutated re-run after each kill. Until then, read
# "proven" with the limit above and these four classes in mind.
# Also parked, each under-proving only (a true reach can read not proven): a partial record
# drops its unrecorded lines (Fable caveat F1); -rf hides ERROR lines, so a collection or
# fixture crash counts as survived (Fable F4); one-line functions always read as
# import-time (Fable F5). And tool_commit trusts git's output without its exit status
# (Fable final F3).
#
# Verdicts, as the code writes them (each its own value; the cap is never folded into a
# plain "not proven", org 1e). After the loop the order is cap, then error-only, then gap,
# then survived:
#   proven                 see above
#   not_proven_cap         REACH_CAP mutants ran and candidates remained, whatever their
#                          outcome: crashes, unexecuted kills and a no-record run included
#   not_proven_error_only  some mutant crashed the node with the marker set (any exception
#                          other than an own-file assertion) and none proved: the node runs
#                          the gate; whether it checks a decision is not shown either way
#   unknown_recorder_gap   no gate line was recorded, no crash, no proof (unexecuted kills
#                          and timeouts may have occurred)
#   not_proven_survived    a record existed and no mutant proved or crashed, including runs
#                          with timeouts or unexecuted kills, and a gate with 0 candidates
#   not_proven_unreached   NO LONGER WRITTEN; rows from the 2026-11-28 14:09 run carry it
#   not_runnable           the gate or test path escapes the repo; the gate is not Python;
#                          the scratch worktree could not be made; the gate or test file is
#                          not in HEAD; the node does not pass on the unmutated or re-printed
#                          gate, or under the line recorder; or measuring the rule raised
#                          (recorded, and the run goes on to the next rule)
REACH_CAP = 80
REACH_TIMEOUT = 120
REACH_VERDICTS = ("proven", "not_proven_error_only", "not_proven_survived", "not_proven_cap",
                  "unknown_recorder_gap", "not_proven_unreached", "not_runnable")
# Under the MAIN checkout's output/ (gitignored): never data/ or the memory tier (org 1e).
REACH_LEDGER = Path("output") / "rule-reach" / "reach-ledger.jsonl"
_FAILED_NODE = re.compile(r"^(?:FAILED|ERROR)\s+(\S+)", re.M)
# `--tb=line` prints one crash line per failure: `<path>:<line>: <message>`, where path is
# the frame that raised. An assertion counts as the NODE's check only when it was raised in
# the node's own test file (Fable r1 F1: an assert inside the gate is the gate crashing).
_CRASH_LINE = re.compile(r"^(/\S+?):(\d+): (.*)$", re.M)
_ASSERT_MSG = re.compile(r"^(?:assert\b|AssertionError\b|Failed\b)")


def kill_kind(out: str, test_file: Path) -> str:
    """'assertion' when a crash line names the node's own test file with an assertion,
    'error' for any other crash line, 'unknown' when pytest printed none."""
    lines = _CRASH_LINE.findall(out or "")
    if not lines:
        return "unknown"
    own = Path(test_file).resolve()
    for path, _, msg in lines:
        try:
            same = Path(path).resolve() == own
        except OSError:
            same = False
        if same and _ASSERT_MSG.match(msg):
            return "assertion"
    return "error"


# Every module whose code measures a reach row: the driver, the operators, the recorder, and
# the ledger-path resolver (Fable narrow F1). Their files come from the modules as IMPORTED,
# so the attribution names the code that actually ran.
REACH_TOOL_MODULES = ("promotion_schema", "mutation_check", "mutation_linemap", "vault_paths")


def reach_tool_files(root: Path = REPO_ROOT) -> list[str]:
    """Repo-relative paths of the REACH_TOOL_MODULES files this process imported."""
    import importlib
    root = Path(root).resolve()
    out = []
    for name in REACH_TOOL_MODULES:
        f = Path(sys.modules[__name__].__file__ if name == "promotion_schema"
                 else importlib.import_module(name).__file__).resolve()
        out.append(str(f.relative_to(root)) if root in f.parents else str(f))
    return out


def tool_commit(root: Path = REPO_ROOT, files: list[str] | None = None) -> str:
    """The commit of the tools' checkout, with '+dirty' when any tool file has uncommitted
    changes, so a ledger row says which code measured it (org 1e, 2026-11-28)."""
    def git(*a):
        return subprocess.run(["git", *a], cwd=str(root), capture_output=True,
                              text=True).stdout.strip()
    sha = git("rev-parse", "HEAD") or "unknown"
    dirty = git("status", "--porcelain", "--", *(files or reach_tool_files(root)))
    return sha + ("+dirty" if dirty else "")


def file_sha256(path: Path) -> str:
    import hashlib
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def reach_ledger_path(repo_root: Path = REPO_ROOT) -> Path:
    import vault_paths
    return Path(vault_paths.main_checkout(Path(repo_root))) / REACH_LEDGER


def append_reach(ledger: Path, row: dict) -> None:
    """Append one row under an exclusive lock. The ledger is append-only."""
    import fcntl
    ledger = Path(ledger)
    ledger.parent.mkdir(parents=True, exist_ok=True)
    with open(ledger, "a", encoding="utf-8") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.write(json.dumps(row, sort_keys=True) + "\n")


def load_reach(ledger: Path) -> dict:
    """{rule: newest row}. Missing file: {}. An unreadable line is skipped."""
    out: dict = {}
    try:
        lines = Path(ledger).read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for ln in lines:
        try:
            row = json.loads(ln)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("rule"):
            out[row["rule"]] = row
    return out


def reach_candidates(src: str, covered: set) -> list[tuple]:
    """(line, col, op, function) for each mutant whose code the node executed, inside a
    function, in mutation_check's deterministic source order."""
    import mutation_check as mc
    tree = ast.parse(src)
    spans = mc.mutant_spans(tree)
    out = []
    for key in mc.enumerate_mutants(tree):
        first, last = spans.get(key, (key[0], key[0]))
        if not covered & set(range(first, last + 1)):
            continue
        func = mc.enclosing_function(tree, key[0])
        if func != "<module>":
            out.append((*key, func))
    return out


def _reach_env(root: Path, gate_rel: str) -> dict:
    import mutation_check as mc
    env = mc._test_env_base(root=root)
    env.pop("PYTEST_ADDOPTS", None)
    # The same three markers mutation_check gives a mutant run: no bytecode (a stale .pyc
    # is a false kill), the tree is deliberately mutated, and which file that is.
    env.update({"PYTHONDONTWRITEBYTECODE": "1", "MUTATION_CHECK_ACTIVE": "1",
                "MUTATION_CHECK_TARGET": gate_rel})
    return env


def _run_node(root: Path, node_id: str, env: dict, extra: list[str] | None = None,
              timeout: int = REACH_TIMEOUT) -> tuple[str, str]:
    """('passed' | 'failed' | 'timeout' | 'other', output). 'failed' only when pytest names
    the node itself as FAILED or ERROR; a run that collected nothing is 'other'."""
    cmd = [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider",
           "--no-header", "--tb=line", "-rf", "--show-capture=no", *(extra or []), node_id]
    try:
        p = subprocess.run(cmd, cwd=str(root), env=env, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return "timeout", ""
    out = (p.stdout or "") + (p.stderr or "")
    if p.returncode == 0:
        return "passed", out
    base = node_id.split("[", 1)[0]
    if any(f.split("[", 1)[0] == base for f in _FAILED_NODE.findall(out)):
        return "failed", out
    return "other", out


def _covered_lines(root: Path, gate_rel: str, node_id: str, env: dict) -> tuple | None:
    """(gate lines the node executed, gate lines run at import time), from one
    mutation_linemap pass. None when the pass did not pass (a red run's map is not
    trusted)."""
    import shutil
    import tempfile
    import mutation_check as mc
    import mutation_linemap as lm
    with tempfile.TemporaryDirectory(prefix="reach-linemap-") as d:
        shim, out = Path(d) / "shim", Path(d) / "out"
        shim.mkdir()
        shutil.copyfile(mc.LINEMAP_MODULE, shim / "_mutation_linemap.py")
        (shim / "sitecustomize.py").write_text(lm.SITECUSTOMIZE, encoding="utf-8")
        e = dict(env)
        e["PYTHONPATH"] = os.pathsep.join(x for x in (str(shim), env.get("PYTHONPATH", ""))
                                          if x)
        e.update({lm.ENV_TARGET: str((root / gate_rel).resolve()), lm.ENV_OUT: str(out),
                  lm.ENV_TEST: lm.OUTSIDE})
        status, _ = _run_node(root, node_id, e, ["-p", "_mutation_linemap"])
        if status != "passed":
            return None
        records = lm.read_records(str(out))
        return set(lm.by_line(records)), set(records.get(lm.OUTSIDE, set()))


def _now() -> str:
    from datetime import datetime
    return datetime.now().astimezone().isoformat(timespec="seconds")


def measure_reach(repo_root: Path, rule: str, gate_rel: str, node_id: str, *,
                  cap: int = REACH_CAP, scratch_parent: Path | None = None) -> dict:
    """Break the gate and run the cited node. Returns one ledger row (not yet written).

    The measurement runs on HEAD of `repo_root`, in a detached worktree made for this rule
    and removed before returning. gate_sha256 and test_sha256 are of HEAD's files, so a row
    matches the live files only when they equal what was measured."""
    import tempfile
    repo_root = Path(repo_root).resolve()
    test_rel = node_id.split("::", 1)[0]
    row = {"rule": rule, "gate": gate_rel, "evidence": node_id, "cap": cap,
           "verdict": None, "reason": "", "mutant": None, "candidates": 0, "ran": 0,
           "survived": 0, "measured_at": _now(), "tool_commit": tool_commit()}
    # Refuse before anything is made or written: a path that climbs out of the repo would put
    # the mutant outside the scratch worktree (Grok r1 F2).
    if _escapes_repo(gate_rel) or _escapes_repo(test_rel):
        row.update(verdict="not_runnable",
                   reason=f"gate or test path escapes the repo: {gate_rel!r}, {test_rel!r}")
        return row
    if Path(gate_rel).suffix != ".py":
        row.update(verdict="not_runnable",
                   reason=f"gate {gate_rel!r} is not Python; the mutation operators are "
                          "Python AST operators, so reach cannot be measured this way")
        return row
    parent = Path(scratch_parent or Path.home() / "Library" / "Caches" / "claude-worktrees")
    parent.mkdir(parents=True, exist_ok=True)
    wt = Path(tempfile.mkdtemp(prefix="reach-", dir=str(parent))).resolve()
    wt.rmdir()
    add = subprocess.run(["git", "worktree", "add", "--detach", "-q", str(wt), "HEAD"],
                         cwd=str(repo_root), capture_output=True, text=True)
    if add.returncode != 0:
        row.update(verdict="not_runnable",
                   reason=f"scratch worktree not made: {add.stderr.strip()[:200]}")
        return row
    try:
        row["base"] = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(wt),
                                     capture_output=True, text=True).stdout.strip()
        gate, test = wt / gate_rel, wt / test_rel
        if not all(wt in q.resolve().parents for q in (gate, test)):
            row.update(verdict="not_runnable",
                       reason="gate or test path escapes the repo after resolving links")
            return row
        if not gate.is_file() or not test.is_file():
            row.update(verdict="not_runnable", reason="gate or test file not in HEAD")
            return row
        row["gate_sha256"], row["test_sha256"] = file_sha256(gate), file_sha256(test)
        env = _reach_env(wt, gate_rel)
        original = gate.read_text(encoding="utf-8")
        status, out = _run_node(wt, node_id, env)
        if status != "passed":
            row.update(verdict="not_runnable",
                       reason=f"baseline {status}: {_tail(out)}")
            return row
        # Mutants are written re-printed by ast.unparse. Run the node once on the re-printed
        # but unmutated gate, so a failure below is the mutant's and not the printer's.
        gate.write_text(ast.unparse(ast.parse(original)), encoding="utf-8")
        status, out = _run_node(wt, node_id, env)
        gate.write_text(original, encoding="utf-8")
        if status != "passed":
            row.update(verdict="not_runnable",
                       reason=f"baseline on the re-printed gate {status}: {_tail(out)}")
            return row
        mapped = _covered_lines(wt, gate_rel, node_id, env)
        if mapped is None:
            row.update(verdict="not_runnable", reason="baseline red under the line recorder")
            return row
        covered, at_import = mapped
        row["coverage"] = "recorded" if covered else "none_recorded"
        # No record is UNKNOWN: run every function-level mutant (see the header). A function
        # seen running at import is never a candidate (Fable narrow F2).
        cands = reach_candidates(original, covered if covered else
                                 set(range(1, len(original.splitlines()) + 1)))
        import_funcs = _functions_touching(original, at_import)
        row["import_time_excluded"] = sum(1 for c in cands if c[3] in import_funcs)
        cands = [c for c in cands if c[3] not in import_funcs]
        row["candidates"] = len(cands)
        if not cands:
            row.update(verdict="not_proven_survived",
                       reason="the gate has no function-level mutant to run")
            return row
        import mutation_check as mc
        timeouts, row["error_kills"], row["unexecuted_kills"] = 0, 0, 0
        marker_dir = Path(tempfile.mkdtemp(prefix="reach-marker-"))
        row["marker_dir"] = str(marker_dir)
        for line, col, op, func in cands:
            if row["ran"] >= cap:
                break
            m = mc._Mutator((line, col, op))
            tree = m.visit(ast.parse(original))
            if not m.applied:
                continue
            marker = marker_dir / f"m{row['ran']}"
            _add_sentinel(tree, line, marker)
            ast.fix_missing_locations(tree)
            gate.write_text(ast.unparse(tree), encoding="utf-8")
            try:
                status, out = _run_node(wt, node_id, env)
            finally:
                gate.write_text(original, encoding="utf-8")
            row["ran"] += 1
            if status == "failed" and not marker.exists():
                # The node failed, but the broken function never ran: the failure came from
                # the changed TEXT (a source-reading test), not the gate (Grok narrow F1).
                row["unexecuted_kills"] += 1
            elif status == "failed":
                # assertion: the node checked a value the mutant changed. error: the mutant
                # crashed inside code the node runs, which proves reach but not a check.
                kill = kill_kind(out, test)
                if kill == "assertion":
                    row.update(verdict="proven", kill_kind=kill,
                               reason=f"{op} in {func} at line {line} failed an assertion "
                                      "in the node",
                               mutant={"line": line, "col": col, "op": op, "function": func})
                    return row
                # A crash shows the node RUNS the gate, not that it checks a decision.
                row["error_kills"] += 1
                row.setdefault("first_error_kill",
                               {"line": line, "col": col, "op": op, "function": func,
                                "kind": kill})
            elif status == "timeout":
                timeouts += 1
            else:
                row["survived"] += 1
        row["timeouts"] = timeouts
        if row["ran"] >= cap and row["ran"] < len(cands):
            row.update(verdict="not_proven_cap",
                       reason=f"not proven: cap {cap} reached, {row['survived']} survived"
                              + (f", {row['error_kills']} crashed" if row["error_kills"] else ""))
        elif row["error_kills"]:
            row.update(verdict="not_proven_error_only",
                       reason=f"not proven: {row['error_kills']} of {row['ran']} mutants crashed "
                              "the node (not an assertion failure), the rest survived")
        elif row["coverage"] == "none_recorded":
            row.update(verdict="unknown_recorder_gap",
                       reason=f"no gate line was recorded and {row['survived']} of "
                              f"{row['ran']} mutants survived: never runs the gate, or runs "
                              "it and checks nothing, cannot be told apart")
        else:
            row.update(verdict="not_proven_survived",
                       reason=f"not proven: {row['survived']} of {row['ran']} survived"
                              + (f", {timeouts} timed out" if timeouts else ""))
        return row
    finally:
        if row.get("marker_dir"):
            import shutil
            shutil.rmtree(row["marker_dir"], ignore_errors=True)
        subprocess.run(["git", "worktree", "remove", "--force", str(wt)],
                       cwd=str(repo_root), capture_output=True, text=True)
        subprocess.run(["git", "worktree", "prune"], cwd=str(repo_root),
                       capture_output=True, text=True)


def _functions_touching(src: str, lines: set) -> set:
    """Names of the functions whose body holds any of `lines` (the import-time record)."""
    out = set()
    for n in ast.walk(ast.parse(src)):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            body = range(n.body[0].lineno, (n.end_lineno or n.lineno) + 1)
            if lines & set(body):
                out.add(n.name)
    return out


def _add_sentinel(tree: ast.AST, line: int, marker: Path) -> None:
    """Make the innermost function holding `line` touch `marker` first thing (after its
    docstring). An absolute path and no environment: a scrubbed child still writes it."""
    best = None
    for n in ast.walk(tree):
        if (isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                and n.lineno <= line <= (n.end_lineno or n.lineno)):
            if best is None or n.lineno >= best.lineno:
                best = n
    if best is None:
        return
    stmt = ast.parse(f"try:\n    open({str(marker)!r}, 'a').close()\nexcept Exception:\n"
                     "    pass\n").body[0]
    at = 1 if (best.body and isinstance(best.body[0], ast.Expr)
               and isinstance(getattr(best.body[0], "value", None), ast.Constant)
               and isinstance(best.body[0].value.value, str)) else 0
    best.body.insert(at, stmt)


def _tail(out: str) -> str:
    lines = [ln for ln in (out or "").splitlines() if ln.strip()]
    return " | ".join(lines[-2:])[:240]


def completed_exit1_rules(memory_dir: Path) -> list[tuple[str, str, str]]:
    """(rule file name, gate path, evidence node) for every completed exit1 rule whose
    evidence is a node id; the set the reach run measures."""
    out = []
    for p in sorted(Path(memory_dir).glob("feedback_*.md")):
        fm = parse_frontmatter(p.read_text(encoding="utf-8", errors="replace"))
        if fm.get("exit_path", "").strip() != "exit1":
            continue
        if not claims_a_landed_gate(fm.get("promoted", "no")):
            continue
        ev = fm.get("exit1_evidence", "").strip().strip("`")
        gate = _gate_path(fm.get("exit1_gate", ""))
        if gate and _EVIDENCE_NODE.match(ev):
            out.append((p.name, gate, ev))
    return out


def memory_snapshot(memory_dir: Path) -> dict:
    """Which rule files a reach run read: the folder, its feedback_*.md count, and the
    newest mtime among them (for a copy, the time it was taken). Computed, never typed."""
    files = sorted(Path(memory_dir).glob("feedback_*.md"))
    from datetime import datetime
    newest = max((f.stat().st_mtime for f in files), default=None)
    return {"path": str(Path(memory_dir).resolve()), "files": len(files),
            "newest_mtime": (datetime.fromtimestamp(newest).astimezone()
                             .isoformat(timespec="seconds") if newest else None)}


def reach_main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="promotion_schema.py reach",
                                 description="Break each exit1 gate and run its cited node; "
                                             "append one row per rule to the reach ledger")
    ap.add_argument("--memory-dir", type=Path, default=None,
                    help="the folder of the rule files (default: the live one)")
    ap.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    ap.add_argument("--ledger", type=Path, default=None)
    ap.add_argument("--rule", action="append", default=[],
                    help="measure only this rule file (repeatable)")
    ap.add_argument("--cap", type=int, default=REACH_CAP)
    args = ap.parse_args(argv)
    if args.memory_dir is None:
        import memory_write
        args.memory_dir = memory_write.default_memory_dir()
    ledger = args.ledger or reach_ledger_path(args.repo_root)
    rules = completed_exit1_rules(args.memory_dir)
    if args.rule:
        rules = [r for r in rules if r[0] in set(args.rule)]
    if not rules:
        print(json.dumps({"status": "error", "message": "no completed exit1 rules selected"}))
        return 1
    snapshot = memory_snapshot(args.memory_dir)
    tally: dict[str, int] = {}
    for name, gate, ev in rules:
        try:
            row = measure_reach(args.repo_root, name, gate, ev, cap=args.cap)
        except Exception as e:  # one rule's failure must not end the run (Fable r1 F2)
            row = {"rule": name, "gate": gate, "evidence": ev, "verdict": "not_runnable",
                   "reason": f"measuring raised {type(e).__name__}: {str(e)[:200]}",
                   "measured_at": _now(), "tool_commit": tool_commit()}
        row["memory_snapshot"] = snapshot
        append_reach(ledger, row)
        tally[row["verdict"]] = tally.get(row["verdict"], 0) + 1
        print(json.dumps({k: row.get(k) for k in ("rule", "verdict", "reason", "ran")}),
              flush=True)
    print(json.dumps({"status": "ok", "rules": len(rules), "ledger": str(ledger),
                      "verdicts": tally}))
    return 0


def _check_exit1_evidence(name: str, fm: dict, repo_root: Path | None) -> list[str]:
    """I8 violations for one completed exit1 record. Empty list means it passed.

    What passing establishes, and what it does not: the gate is an executable file in the
    repo, and the named test is a node pytest collects and passes (pytest is run on it), whose
    OWN body reaches that gate and asserts something. Whether the assertion is about the
    rule's origin is the author's claim; I8 makes that claim point at one passing node,
    instead of at prose.

    `repo_root` None means the repo is not visible. Unknowable is not a pass: presence and
    shape are still checked, and the record is then reported as unverified, never proven.
    """
    out: list[str] = []
    gate = fm.get("exit1_gate", "").strip()
    evidence = fm.get("exit1_evidence", "").strip().strip("`")

    gate_file = _gate_path(gate)
    gate_ok = False
    if not gate_file:
        out.append(
            f"{name}: I8 exit_path is exit1 and promoted, but exit1_gate is missing. A "
            "completed exit1 names the gate that blocks; without it the record is a relabel")
    elif _escapes_repo(gate_file):
        out.append(
            f"{name}: I8 exit1_gate {gate_file!r} is not a repo-relative path, so it names "
            "no gate this repo can run")
    elif Path(gate_file).suffix.lower() not in _GATE_SUFFIXES:
        out.append(
            f"{name}: I8 exit1_gate {gate_file!r} is not executable code. A document or data "
            "file (an allowlist, a config) is read by a gate; it is not one")
    elif repo_root is not None and not (repo_root / gate_file).is_file():
        out.append(
            f"{name}: I8 exit1_gate {gate_file!r} does not resolve to a file in the repo, so "
            "the gate it names cannot be shown to exist")
    elif (repo_root is not None and not Path(gate_file).suffix
          and not os.access(repo_root / gate_file, os.X_OK)):
        out.append(
            f"{name}: I8 exit1_gate {gate_file!r} has no suffix and is not executable, so "
            "nothing runs it as a gate")
    else:
        gate_ok = True

    if not evidence:
        out.append(
            f"{name}: I8 exit_path is exit1 and promoted, but exit1_evidence is missing. A "
            "completed exit1 names the test that replays its origin against the gate")
        return out
    m = _EVIDENCE_NODE.match(evidence)
    if not m or _escapes_repo(m.group("path")):
        out.append(
            f"{name}: I8 exit1_evidence {evidence!r} is not a test node id "
            "(tests/<path>.py::test_<name>), so there is nothing to run")
        return out
    if repo_root is None:
        out.append(
            f"{name}: I8 exit1_evidence cannot be resolved without the repo, so this record "
            "is unverified, not proven")
        return out
    test_file = repo_root / m.group("path")
    if not test_file.is_file():
        out.append(f"{name}: I8 exit1_evidence file {m.group('path')!r} does not exist")
        return out
    try:
        tree = ast.parse(test_file.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError:
        out.append(f"{name}: I8 exit1_evidence file {m.group('path')!r} does not parse")
        return out
    node = _find_node(tree, m.group("cls"), m.group("test"))
    where = f"{m.group('cls')}::" if m.group("cls") else ""
    if node is None:
        out.append(
            f"{name}: I8 exit1_evidence names {where}{m.group('test')}, which is not defined "
            f"in {m.group('path')}")
        return out
    verdict = _pytest_verdict(repo_root, evidence)
    if verdict:
        out.append(f"{name}: I8 exit1_evidence {evidence}: {verdict}, so it is not evidence "
                   "that the gate blocks anything")
    if not _asserts(node):
        out.append(
            f"{name}: I8 exit1_evidence {m.group('test')} asserts nothing, so it cannot "
            "show the gate blocking anything")
    # The node's OWN body must reach this gate: an import elsewhere in the file, or a
    # sibling test that uses it, is not evidence about the node the record cites.
    if gate_ok:
        if not _reaches_gate(node, tree, gate_file):
            out.append(
                f"{name}: I8 exit1_evidence {m.group('test')} never reaches the gate "
                f"{gate_file!r} (no use of a name importing it, no string naming it), so it "
                "cannot be the evidence that this gate blocks the origin")
    return out


def check_file(name: str, fm: dict, grandfathered: bool,
               in_memory_md: bool | None = None,
               repo_root: Path | None = REPO_ROOT) -> list[str]:
    """Return the list of invariant violations for one file. Empty list means clean."""
    violations: list[str] = []
    promoted = fm.get("promoted", "no")
    exit_path = fm.get("exit_path", "").strip()

    if is_promoted_value(promoted):
        if not grandfathered:
            stamp = fm.get("promoted_date", "").strip()
            if not stamp:
                violations.append(
                    f"{name}: I1 promoted is {promoted!r} but promoted_date is missing, "
                    "so this promotion is not an observable event"
                )
            elif not _ISO_DATE.match(stamp):
                violations.append(f"{name}: I1 promoted_date {stamp!r} is not YYYY-MM-DD")
            if not exit_path:
                violations.append(f"{name}: I2 promoted is {promoted!r} but exit_path is missing")

    # I6. The token is the part consumers key on, so it may not be invented. Without
    # this the `values:` list beside the field is decoration -- the same defect the frame
    # schema carried in its own enum fields until 2026-09-21.
    tok = promoted_token(promoted)
    if tok and tok not in VALID_PROMOTED_TOKENS:
        violations.append(
            f"{name}: I6 promoted opens with {tok!r}, which is not one of "
            f"{'|'.join(VALID_PROMOTED_TOKENS)}. A consumer keying on this token cannot "
            "see a value outside the vocabulary, and the recogniser fails OPEN -- an "
            "unknown token reads as a completed promotion and leaves the backlog"
        )

    if exit_path and exit_path not in VALID_EXIT_PATHS:
        violations.append(
            f"{name}: I2 exit_path {exit_path!r} is not one of {'|'.join(VALID_EXIT_PATHS)}"
        )

    # I8. A COMPLETED exit1 must carry its gate and the evidence that the gate blocks the
    # rule's own origin. Without this, `exit_path: exit1` is an enum value, and flipping a
    # rule to it records the rule as handled with nothing delivered -- the relabeling
    # loophole v3 step 1 of the memory-hygiene workstream exists to close.
    if exit_path == "exit1" and claims_a_landed_gate(promoted):
        violations.extend(_check_exit1_evidence(name, fm, repo_root))

    # I3 and I4 are never waived. See the module docstring.
    # I7. exit2 is defined at the top of this file as "a principle no gate can express,
    # PROMOTED INTO ALWAYS-LOADED MEMORY.md". I3 charges the detector as the price of
    # admission and nothing ever checked that the rule was admitted.
    #
    # MEASURED 2026-09-21: 50 rules carry exit_path exit2 and 2 appear in MEMORY.md. The
    # other 48 paid the price and never got in. Each one reads as PROMOTED -- it leaves
    # the backlog, the detector stops surfacing it -- while the mechanism it claims, being
    # loaded into every conversation, does not exist for it. That is the same defect this
    # whole file was built to catch, at the one tier that cannot be verified from the file
    # itself, which is exactly why it went unnoticed.
    #
    # None when the caller cannot see MEMORY.md: unknowable is not a pass, so it is simply
    # not checked rather than assumed either way.
    if exit_path == "exit2" and in_memory_md is False:
        violations.append(
            f"{name}: I7 exit_path is exit2, which MEANS promoted into always-loaded "
            "MEMORY.md, and this rule is not named there. It reads as promoted and left "
            "the backlog, while the channel it claims does not carry it")

    if exit_path == "exit2" and not fm.get("detector_signature", "").strip():
        violations.append(
            f"{name}: I3 exit_path is exit2 but detector_signature is empty. A detector is "
            "the price of admission to the always-loaded channel: a rule too vague to detect "
            "is too vague to follow, and must be restated rather than loaded"
        )

    if exit_path and not gate_names_a_number(fm.get("reopen_gate", "")):
        violations.append(
            f"{name}: I4 reopen_gate names no number, so it can never trip on a count and "
            "waits for a human to notice"
        )

    return violations


def scan(memory_dir: Path, grandfather: dict, repo_root: Path | None = REPO_ROOT) -> dict:
    files = sorted(p for p in memory_dir.glob("feedback_*.md") if p.is_file())
    if not files:
        # An empty scan is an error, never a clean bill of health. A guard with no failing
        # mode is the same bug wearing a safety vest.
        raise ValueError(f"no feedback_*.md files found under {memory_dir}")

    # Read the always-loaded channel ONCE. Its absence is not a failure: a caller may
    # point this at a corpus that has no MEMORY.md, and then I7 simply cannot run.
    memory_md = memory_dir / "MEMORY.md"
    memory_text = (memory_md.read_text(encoding="utf-8", errors="replace")
                   if memory_md.exists() else None)

    violations: list[str] = []
    promoted_total = 0
    with_date = 0
    with_exit_path = 0
    by_exit: dict[str, int] = {}
    # I8 reach, stated so the pass/fail split is never reported without its denominator.
    exit1_completed = 0
    exit1_proven = 0

    for p in files:
        fm = parse_frontmatter(p.read_text(encoding="utf-8", errors="replace"))
        name = p.name
        in_md = None if memory_text is None else (p.stem in memory_text)
        if is_promoted_value(fm.get("promoted", "no")):
            promoted_total += 1
            if fm.get("promoted_date", "").strip():
                with_date += 1
        ep = fm.get("exit_path", "").strip()
        if ep:
            with_exit_path += 1
            by_exit[ep] = by_exit.get(ep, 0) + 1
        file_violations = check_file(name, fm, grandfathered=name in grandfather,
                                     in_memory_md=in_md, repo_root=repo_root)
        if ep == "exit1" and claims_a_landed_gate(fm.get("promoted", "no")):
            exit1_completed += 1
            if not any(": I8 " in v for v in file_violations):
                exit1_proven += 1
        violations.extend(file_violations)

    for name, reason in grandfather.items():
        if not str(reason).strip():
            violations.append(
                f"{name}: I5 grandfather entry has an empty reason. An allowlist without "
                "justification is how this decays back into green means done"
            )

    return {
        "scanned": len(files),
        "promoted_total": promoted_total,
        "promoted_with_date": with_date,
        "with_exit_path": with_exit_path,
        "by_exit_path": by_exit,
        "grandfathered": len(grandfather),
        "exit1_completed": exit1_completed,
        "exit1_proven": exit1_proven,
        "violations": violations,
        "ok": not violations,
    }


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--memory-dir", required=True, type=Path)
    ap.add_argument("--grandfather", type=Path, default=DEFAULT_GRANDFATHER)
    ap.add_argument("--json", action="store_true", help="emit the full report as JSON")
    args = ap.parse_args(argv)

    if not args.memory_dir.is_dir():
        print(f"not a directory: {args.memory_dir}", file=sys.stderr)
        return 1
    try:
        gf = load_grandfather(args.grandfather)
        report = scan(args.memory_dir, gf)
    except (ValueError, json.JSONDecodeError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(
            f"scanned {report['scanned']} rules | promoted {report['promoted_total']} "
            f"({report['promoted_with_date']} dated) | dispositioned {report['with_exit_path']} "
            f"{report['by_exit_path']} | grandfathered {report['grandfathered']} | "
            f"exit1 proven {report['exit1_proven']} of {report['exit1_completed']} completed"
        )
        for v in report["violations"]:
            print(f"  VIOLATION {v}")

    return 0 if report["ok"] else 2


if __name__ == "__main__":
    if sys.argv[1:2] == ["reach"]:
        sys.exit(reach_main(sys.argv[2:]))
    sys.exit(main(sys.argv[1:]))
