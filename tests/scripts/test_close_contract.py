"""The closure contract: one validation function for every close, at write and at read.

RULING Q122 (Nick, 2026-12-06: "For Q122, let's go upstream"), swarm-120626c S1. Three review
rounds found one defect shape: an item left the due list by writing a closed record that no tool
checked (a no-op retag that reported success, a skill token with no step, a line-number pointer
that drifts, a no-rule close counted as a promotion). learning_ledger.close_defects is the one
check; the writers call it before they write and the reader calls it on every closed record.

Tables, one row per spelling of the input class (/verify 0c). Each kind has an accepting row and
one row per refusal.
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))

import learning_ledger as ll  # noqa: E402
import learning_state as ls  # noqa: E402

SKILL = """# Demo skill

## Step 1: draft the message

1. Read the voice reference before drafting any message.
2. Keep the subject line to four words or fewer.

Plain paragraph: always check the signoff block twice.

<!--
3. Hidden step about checking the calendar twice.
-->

| a table cell that says confirm the recipient name |

```
4. Fenced step about rendering the PDF output.
```

5. Apply feedback_real_rule.md before you send the draft.

### Step 2 verify the attachment list matches the brief
"""


def _git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                          check=True).stdout.strip()


@pytest.fixture()
def world(tmp_path, monkeypatch):
    """A git repo with a skill, a gate and its test, a framework note, a ruling and a memory
    tier; two commits: one that changes tools/demo_tool.py, one that does not."""
    root = tmp_path / "repo"
    (root / ".claude" / "skills" / "demo").mkdir(parents=True)
    (root / ".claude" / "skills" / "demo" / "SKILL.md").write_text(SKILL, encoding="utf-8")
    (root / "tools").mkdir()
    (root / "tools" / "check_demo.py").write_text("print('gate')\n", encoding="utf-8")
    (root / "tools" / "demo_tool.py").write_text("x = 1\n", encoding="utf-8")
    (root / "tests" / "scripts").mkdir(parents=True)
    (root / "tests" / "scripts" / "test_demo.py").write_text(
        "def test_blocks_origin():\n    pass\n"
        "# def test_commented_out():\n"
        "NOTE = '''\ndef test_in_string():\n    pass\n'''\n"
        "class TestGroup:\n    def test_method(self):\n        pass\n"
        "async def test_async():\n    pass\n", encoding="utf-8")
    (root / "tests" / "scripts" / "test_broken.py").write_text(
        "def test_blocks_origin(:\n", encoding="utf-8")
    (root / "framework").mkdir()
    (root / "framework" / "notes.md").write_text(
        "# Notes\n\nA written rule about subject lines lives here.\n", encoding="utf-8")
    (root / "data" / "workstreams").mkdir(parents=True)
    (root / "data" / "workstreams" / "demo.md").write_text(
        "RULING Q900 | option: A | reason: park it | window: org\n", encoding="utf-8")
    (root / "README.md").write_text("readme\n", encoding="utf-8")
    _git(tmp_path, "init", "-q", str(root))
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "base")
    (root / "tools" / "demo_tool.py").write_text("x = 2\n", encoding="utf-8")
    _git(root, "commit", "-qam", "fix demo_tool")
    fix_sha = _git(root, "rev-parse", "HEAD")
    (root / "README.md").write_text("readme 2\n", encoding="utf-8")
    _git(root, "commit", "-qam", "docs only")
    docs_sha = _git(root, "rev-parse", "HEAD")
    # Grok 2576.F4: a different file with the surface's basename
    (root / "tests" / "scripts" / "demo_tool.py").write_text("y = 1\n", encoding="utf-8")
    (root / "docs").mkdir()
    (root / "docs" / "SKILL.md").write_text("# a second SKILL.md\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "same basename elsewhere")
    twin_sha = _git(root, "rev-parse", "HEAD")
    mem = tmp_path / "memory"
    mem.mkdir()
    (mem / "feedback_real_rule.md").write_text("---\nname: x\n---\nbody\n", encoding="utf-8")
    monkeypatch.setattr(ls, "SKILLS_HOME", tmp_path / "no-skills-home")
    return {"root": root, "mem": mem, "fix": fix_sha, "docs": docs_sha, "twin": twin_sha}


SK = ".claude/skills/demo/SKILL.md"

# (id, lane, kind, record, ok, reason fragment when refused)
ROWS = [
    # ---- skill: SKILL.md + quoted text on a step line, never a line number
    ("skill-numbered-step", "swarm-lessons", "skill",
     {"detail": f'{SK} "Read the voice reference before drafting"'}, True, None),
    ("skill-step-heading", "rulings", "skill",
     {"detail": f'{SK} "verify the attachment list matches"'}, True, None),
    ("skill-curly-quotes", "swarm-lessons", "skill",
     {"detail": f"{SK} “Keep the subject line to four words”"}, True, None),
    ("skill-line-number-L", "swarm-lessons", "skill",
     {"detail": f'{SK} "Read the voice reference before drafting" (L5)'}, False, "line number"),
    ("skill-line-number-colon", "rulings", "skill",
     {"detail": f"{SK}:5"}, False, "line number"),
    ("skill-line-word", "rulings", "skill",
     {"detail": f'{SK} line 5 "Read the voice reference"'}, False, "line number"),
    ("skill-path-missing", "swarm-lessons", "skill",
     {"detail": '.claude/skills/nope/SKILL.md "Read the voice reference before"'}, False,
     "does not exist"),
    ("skill-not-a-skill-file", "swarm-lessons", "skill",
     {"detail": 'framework/notes.md "A written rule about subject lines"'}, False, "SKILL.md"),
    ("skill-no-quote", "swarm-lessons", "skill", {"detail": SK}, False, "quoted text"),
    ("skill-quote-not-found", "swarm-lessons", "skill",
     {"detail": f'{SK} "a sentence that is nowhere in it"'}, False, "does not appear"),
    ("skill-quote-in-html-comment", "swarm-lessons", "skill",
     {"detail": f'{SK} "Hidden step about checking the calendar"'}, False, "step line"),
    ("skill-quote-in-paragraph", "swarm-lessons", "skill",
     {"detail": f'{SK} "always check the signoff block twice"'}, False, "step line"),
    ("skill-quote-in-table", "swarm-lessons", "skill",
     {"detail": f'{SK} "confirm the recipient name"'}, False, "step line"),
    ("skill-quote-in-code-block", "swarm-lessons", "skill",
     {"detail": f'{SK} "Fenced step about rendering the PDF"'}, False, "step line"),
    ("skill-quote-on-rule-citation", "swarm-lessons", "skill",
     {"detail": f'{SK} "before you send the draft"'}, False, "step line"),
    ("skill-quote-too-short", "swarm-lessons", "skill",
     {"detail": f'{SK} "Read"'}, False, "quoted text"),
    # ---- gate (rulings): a path that exists
    ("gate-rulings-ok", "rulings", "gate", {"detail": "tools/check_demo.py blocks it"}, True, None),
    ("gate-rulings-bare-tool", "rulings", "gate", {"detail": "check_demo.py blocks it"}, True,
     None),
    ("gate-rulings-missing", "rulings", "gate", {"detail": "tools/check_gone.py"}, False,
     "path that exists"),
    ("gate-rulings-no-path", "rulings", "gate", {"detail": "a hook blocks it now"}, False,
     "path that exists"),
    # ---- memory (rulings memory, swarm bump/new-rule): a rule file in the memory tier
    ("memory-ok", "rulings", "memory", {"detail": "feedback_real_rule.md"}, True, None),
    ("memory-bump-ok", "swarm-lessons", "bump", {"detail": "feedback_real_rule.md"}, True, None),
    ("memory-new-rule-missing", "swarm-lessons", "new-rule", {"detail": "feedback_unwritten.md"},
     False, "does not exist in the memory tier"),
    ("memory-not-a-rule-name", "rulings", "memory", {"detail": "some prose"}, False,
     "rule file name"),
    # ---- pointer (rulings): a path that exists, or a RULING id that resolves
    ("pointer-rulings-path", "rulings", "pointer", {"detail": "framework/notes.md"}, True, None),
    ("pointer-rulings-ruling", "rulings", "pointer", {"detail": "RULING Q900"}, True, None),
    ("pointer-rulings-missing-path", "rulings", "pointer", {"detail": "framework/gone.md"}, False,
     "does not exist"),
    ("pointer-rulings-unknown-ruling", "rulings", "pointer", {"detail": "RULING Q999"}, False,
     "RULING id"),
    # ---- reason (no-rule, drop): at least MIN_DROP_REASON characters
    ("no-rule-ok", "rulings", "no-rule", {"detail": "a one-off call with nothing to generalize"},
     True, None),
    ("no-rule-short", "rulings", "no-rule", {"detail": "n/a"}, False, "reason under"),
    ("drop-ok", "swarm-lessons", "drop", {"detail": "duplicate of the lesson above it"}, True,
     None),
    ("drop-empty", "swarm-lessons", "drop", {"detail": ""}, False, "no detail"),
    # ---- fixed: a sha git resolves, or a path + quote
    ("fixed-sha", "swarm-lessons", "fixed", {"detail": "FIX"}, True, None),
    ("fixed-quote", "swarm-lessons", "fixed",
     {"detail": 'framework/notes.md "A written rule about subject lines"'}, True, None),
    ("fixed-bad-sha", "swarm-lessons", "fixed", {"detail": "deadbeefdeadbeef"}, False,
     "commit sha"),
    ("fixed-file-line", "swarm-lessons", "fixed", {"detail": "tools/demo_tool.py:3"}, False,
     "commit sha"),
    # ---- friction resolve: a sha whose changed files include the surface file
    ("resolve-ok", "friction", "resolve",
     {"detail": "RESOLVED 2026-12-06: fixed in FIX", "surface": "demo_tool.py"}, True, None),
    # Grok 2576.F4: the commit must change the surface's repo path, not a same-named file
    ("resolve-same-basename-elsewhere", "friction", "resolve",
     {"detail": "RESOLVED 2026-12-07: TWIN", "surface": "demo_tool.py"}, False, "does not change"),
    ("resolve-path-surface-ok", "friction", "resolve",
     {"detail": "RESOLVED 2026-12-07: FIX", "surface": "tools/demo_tool.py"}, True, None),
    ("resolve-path-surface-twin", "friction", "resolve",
     {"detail": "RESOLVED 2026-12-07: TWIN", "surface": "tools/demo_tool.py"}, False,
     "does not change"),
    ("resolve-other-path-surface", "friction", "resolve",
     {"detail": "RESOLVED 2026-12-07: TWIN", "surface": "tests/scripts/demo_tool.py"}, True, None),
    ("resolve-untracked-surface", "friction", "resolve",
     {"detail": "RESOLVED 2026-12-07: FIX", "surface": "gone_tool.py"}, False,
     "names no tracked file"),
    ("resolve-unique-surface-outside-tools", "friction", "resolve",
     {"detail": "RESOLVED 2026-12-07: DOCS", "surface": "README.md"}, True, None),
    ("resolve-ambiguous-surface", "friction", "resolve",
     {"detail": "RESOLVED 2026-12-07: FIX", "surface": "SKILL.md"}, False,
     "more than one tracked file"),
    ("resolve-inline-surface", "friction", "resolve",
     {"detail": "RESOLVED 2026-12-06: FIX", "surface": "inline python3 (with demo_tool.py)"},
     True, None),
    ("resolve-sha-other-file", "friction", "resolve",
     {"detail": "RESOLVED 2026-12-06: DOCS", "surface": "demo_tool.py"}, False, "does not change"),
    ("resolve-no-sha", "friction", "resolve",
     {"detail": "RESOLVED 2026-12-06: works now", "surface": "demo_tool.py"}, False,
     "commit sha"),
    ("resolve-no-surface-file", "friction", "resolve",
     {"detail": "RESOLVED 2026-12-06: FIX", "surface": "bash:grep"}, False, "kind change"),
    # ---- friction stale: the stale-close form judged by the resolve rule (RULING Q132)
    ("stale-no-sha", "friction", "stale",
     {"detail": "RESOLVED 2026-11-25 (stale: half-life MACHINERY 60d, last fire 2026-08-01)",
      "surface": "demo_tool.py"}, False, "commit sha"),
    ("stale-sha-changes-surface", "friction", "stale",
     {"detail": "RESOLVED 2026-11-25 (stale: half-life MACHINERY 60d, last fire 2026-08-01) "
                "fixed in FIX", "surface": "demo_tool.py"}, True, None),
    ("stale-sha-other-file", "friction", "stale",
     {"detail": "RESOLVED 2026-11-25 (stale: half-life MACHINERY 60d, last fire 2026-08-01) "
                "DOCS", "surface": "demo_tool.py"}, False, "does not change"),
    ("stale-sha-no-surface-file", "friction", "stale",
     {"detail": "RESOLVED 2026-11-25 (stale: half-life MACHINERY 60d, last fire 2026-08-01) "
                "FIX", "surface": "bash:grep"}, False, "kind change"),
    ("stale-not-stale", "friction", "stale",
     {"detail": "RESOLVED 2026-11-25: done", "surface": "x.py"}, False, "stale-close form"),
    # ---- lessons-2 Promoted=Yes: a path + quote
    ("lessons2-ok", "lessons-2", "promoted",
     {"detail": 'Yes, framework/notes.md "A written rule about subject lines"'}, True, None),
    ("lessons2-bare-yes", "lessons-2", "promoted", {"detail": "Yes"}, False, "names no path"),
    ("lessons2-no-quote", "lessons-2", "promoted", {"detail": "Yes framework/notes.md"}, False,
     "quoted text"),
    # ---- unknown kinds
    ("unknown-kind", "rulings", "promoted", {"detail": "framework/notes.md"}, False,
     "close kind"),
    ("rulings-no-kind", "rulings", None, {"detail": "framework/notes.md"}, False, "close kind"),
]


def _sub(record, w):
    return {k: (v.replace("FIX", w["fix"]).replace("DOCS", w["docs"]).replace("TWIN", w["twin"])
                if isinstance(v, str) else v) for k, v in record.items()}


@pytest.mark.parametrize("rid,lane,kind,record,ok,frag", ROWS, ids=[r[0] for r in ROWS])
def test_close_defects_table(world, rid, lane, kind, record, ok, frag):
    why = ll.close_defects(lane, kind, _sub(record, world), repo_root=world["root"],
                           memory_dir=world["mem"])
    if ok:
        assert why == [], why
    else:
        assert why and any(frag in w for w in why), why


# ---------------------------------------------------------------- memory lane (frontmatter)

def _mem(promoted, **extra):
    return {"promoted": promoted, "occurrences": 3, "reopen_at": 3, **extra}


MEM_ROWS = [
    # (id, fields, ok, fragment)
    ("mem-yes-quote", _mem('yes, framework/notes.md "A written rule about subject lines"'),
     True, None),
    ("mem-yes-bare", _mem("yes, 2026-11-22"), False, "names no path"),
    ("mem-doc-path-missing", _mem('doc, framework/gone.md "A written rule about subject"'),
     False, "does not exist"),
    ("mem-hook-gate-ok", _mem("hook, 2026-11-25", exit_path="exit1",
                              exit1_gate="tools/check_demo.py",
                              exit1_evidence="tests/scripts/test_demo.py::test_blocks_origin",
                              reopen_gate="tools/check_demo.py 3rd fire"), True, None),
    ("mem-hook-gate-missing", _mem("hook", exit_path="exit1", exit1_gate="tools/check_gone.py",
                                   exit1_evidence="tests/scripts/test_demo.py::test_blocks_origin"),
     False, "exit1_gate"),
    ("mem-hook-no-evidence", _mem("hook", exit_path="exit1", exit1_gate="tools/check_demo.py"),
     False, "exit1_evidence"),
    ("mem-hook-evidence-test-missing", _mem(
        "script", exit_path="exit1", exit1_gate="tools/check_demo.py",
        exit1_evidence="tests/scripts/test_demo.py::test_not_there"), False, "not defined"),
    # Codex 2575.F2: the evidence test must be real code, not a comment or a string
    *[(f"mem-evidence-{rid}", _mem("hook", exit_path="exit1", exit1_gate="tools/check_demo.py",
                                    exit1_evidence=f"tests/scripts/{ev}"), ok, frag)
      for rid, ev, ok, frag in [
          ("commented-def", "test_demo.py::test_commented_out", False, "not defined"),
          ("def-in-string", "test_demo.py::test_in_string", False, "not defined"),
          ("class-method", "test_demo.py::TestGroup::test_method", True, None),
          ("method-without-class", "test_demo.py::test_method", False, "not defined"),
          ("wrong-class", "test_demo.py::TestOther::test_method", False, "not defined"),
          ("async-def", "test_demo.py::test_async", True, None),
          ("parametrized-id", "test_demo.py::test_blocks_origin[a-b]", True, None),
          ("unparseable-file", "test_broken.py::test_blocks_origin", False, "does not parse"),
          ("file-only", "test_demo.py", True, None),
      ]],
    ("mem-hook-reopen-gate-retired", _mem(
        "schema", exit_path="exit1", exit1_gate="tools/check_demo.py",
        exit1_evidence="tests/scripts/test_demo.py::test_blocks_origin",
        reopen_gate="REOPEN if tools/check_retired.py fires a 3rd time"), False, "reopen_gate"),
    ("mem-yes-exit1-gate", _mem("yes -- exit1", exit_path="exit1",
                                exit1_gate="tools/check_demo.py",
                                exit1_evidence="tests/scripts/test_demo.py::test_blocks_origin"),
     True, None),
    ("mem-skill-ok", _mem("skill, 2026-12-06", exit_path="skill", skill_file=SK,
                          skill_step="Keep the subject line to four words or fewer"), True, None),
    ("mem-skill-step-in-comment", _mem("skill", exit_path="skill", skill_file=SK,
                                       skill_step="Hidden step about checking the calendar"),
     False, "step line"),
    ("mem-skill-token-line-number", _mem(f'skill: {SK} "Read the voice reference" (L180)'),
     False, "line number"),
    ("mem-merged-ok", _mem("merged into feedback_real_rule"), True, None),
    ("mem-merged-missing", _mem("merged into feedback_gone"), False, "does not exist"),
    ("mem-superseded-path", _mem("superseded by framework/notes.md"), True, None),
    ("mem-superseded-missing", _mem("superseded by framework/gone.md"), False, "does not exist"),
    # RULING Q125 (Grok 2552.F1): a parked pointer resolves by a path or a RULING id, plus a date
    ("mem-parked-bare-date", _mem("parked by 2026-12-06"), False, "a date alone"),
    ("mem-parked-missing-path", _mem("parked by framework/gone.md, 2026-12-06"), False,
     "does not exist"),
    ("mem-parked-real-path", _mem("parked by framework/notes.md, 2026-12-06"), True, None),
    ("mem-parked-real-ruling", _mem("parked by RULING Q900, 2026-12-06"), True, None),
    ("mem-parked-ruling-no-date", _mem("parked by RULING Q900"), False, "YYYY-MM-DD"),
    ("mem-terminal", _mem("no", terminal="yes"), True, None),
]


@pytest.mark.parametrize("rid,fields,ok,frag", MEM_ROWS, ids=[r[0] for r in MEM_ROWS])
def test_memory_close_table(world, rid, fields, ok, frag):
    kind = ll.memory_close_kind(fields)
    assert kind is not None, "every row here is a close"
    why = ll.close_defects("memory", kind, ll.memory_close_record(fields),
                           repo_root=world["root"], memory_dir=world["mem"])
    if ok:
        assert why == [], why
    else:
        assert why and any(frag in w for w in why), why


@pytest.mark.parametrize("fields,kind", [
    ({"promoted": "no"}, None),
    ({"promoted": "partial -- half"}, None),
    ({"promoted": "yes, x"}, "yes"),
    ({"promoted": "yes", "exit_path": "skill"}, "skill"),
    ({"promoted": "merged into x", "exit_path": "skill"}, "merged"),
    ({"promoted": "no", "terminal": "yes"}, "terminal"),
    ({"promoted": "hook"}, "hook"),
])
def test_memory_close_kind(fields, kind):
    assert ll.memory_close_kind(fields) == kind


# ---------------------------------------------------------------- classes

@pytest.mark.parametrize("lane,kind,cls", [
    ("memory", "yes", "promoted"), ("memory", "hook", "promoted"), ("memory", "skill", "promoted"),
    ("memory", "merged", "pointer"), ("memory", "parked", "pointer"),
    ("memory", "terminal", "terminal"),
    ("swarm-lessons", "bump", "memory"), ("swarm-lessons", "new-rule", "memory"),
    ("swarm-lessons", "skill", "promoted"), ("swarm-lessons", "drop", "terminal"),
    ("swarm-lessons", "fixed", "terminal"),
    ("rulings", "memory", "memory"), ("rulings", "no-rule", "terminal"),
    ("rulings", "pointer", "pointer"), ("rulings", "gate", "promoted"),
    ("rulings", None, "unclassified"), ("rulings", "promoted", "unclassified"),
    ("friction", "resolve", "terminal"), ("friction", "stale", "terminal"),
    ("lessons-2", "promoted", "promoted"),
])
def test_close_class(lane, kind, cls):
    assert ll.close_class(lane, kind) == cls


def test_a_memory_close_never_counts_as_a_promotion():
    for lane, kinds in ll.CLOSE_CONTRACTS.items():
        for kind, contract in kinds.items():
            if contract == "memory":
                assert ll.close_class(lane, kind) == "memory", (lane, kind)


def test_swarm_lesson_kinds_are_the_disposition_kinds():
    assert set(ll.CLOSE_CONTRACTS["swarm-lessons"]) == set(ll.DISPOSITION_KINDS)


# ---------------------------------------------------------------- the reader check

def _ledger_repo(world):
    """A repo whose friction ledger holds one resolve that passes and one that fails, and whose
    memory tier holds one parked-by-date rule (fails) and one merged rule (passes)."""
    root = world["root"]
    (root / "memory").mkdir(exist_ok=True)
    (root / "memory" / "friction-log.md").write_text(
        "| Date | Surface | Nature | Fix | Occurrences | Promotion | Kind |\n"
        "|---|---|---|---|---|---|---|\n"
        f"| 2026-12-01 | demo_tool.py | crash one | RESOLVED 2026-12-06: {world['fix']} | 3 | "
        "script-patch (mandatory) | friction |\n"
        "| 2026-12-02 | other_tool.py | crash two | RESOLVED 2026-12-06: works now | 3 | "
        "script-patch (mandatory) | friction |\n"
        "| 2026-12-03 | third_tool.py | crash three | - | 3 | script-patch (mandatory) | "
        "friction |\n", encoding="utf-8")
    mem = world["mem"]
    (mem / "feedback_parked.md").write_text(
        "---\nname: feedback_parked\npromoted: parked by 2026-12-06\noccurrences: 3\n"
        "reopen_at: 3\n---\nbody\n", encoding="utf-8")
    (mem / "feedback_merged.md").write_text(
        "---\nname: feedback_merged\npromoted: merged into feedback_real_rule\noccurrences: 3\n"
        "reopen_at: 3\n---\nbody\n", encoding="utf-8")
    return root


def test_reader_check_off_changes_nothing(world):
    root = _ledger_repo(world)
    off = ll.collect(root, world["mem"], contract=False)
    assert off["lanes"]["friction"]["due"] == 1
    assert off["lanes"]["memory"]["due"] == 0
    assert all("_close" not in r for r in off["records"])
    assert "unclassified" not in off["lanes"]["friction"]


def test_reader_check_on_reopens_failing_closes_as_due(world):
    root = _ledger_repo(world)
    off = ll.collect(root, world["mem"], contract=False)
    on = ll.collect(root, world["mem"], contract=True)
    dry = ll.contract_dry_run(root, world["mem"])
    assert dry["reopen"] == 2 and dry["contract_reader"] is True
    assert on["due_total"] - off["due_total"] == dry["reopen"]
    reopened = {r["ref"] for r in on["records"] if r["due"]} - {
        r["ref"] for r in off["records"] if r["due"]}
    assert reopened == {"other_tool.py:2026-12-02", "feedback_parked.md"}
    parked = next(r for r in on["records"] if r["ref"] == "feedback_parked.md")
    assert parked["evidence"].startswith("contract: ")
    mem = on["lanes"]["memory"]
    for cls in ll.CLOSE_CLASSES:
        assert cls in mem, cls
    assert mem["pointer"] == 1 and mem["promoted"] == 0
    assert on["lanes"]["friction"]["terminal"] == 1
    assert all("_close" not in r for r in on["records"])


# Switch-on (swarm-120726a S1, Do (7)): the default call is the contract-on call. Rows, one per
# failing close shape: a stale-close Fix cell with no fix commit (RULING Q132), a rulings close
# with no close kind (RULING Q136), a memory parked-by pointer with a date alone (RULING Q125).
SWITCH_ON_ROWS = [
    ("friction", "demo_tool.py:2026-12-01",
     ("stale", {"detail": "RESOLVED 2026-11-25 (stale: half-life MACHINERY 14d, last fire "
                          "2026-11-01)", "surface": "demo_tool.py"})),
    ("rulings", "questions.jsonl:Q900", (None, {"detail": "A: park it"})),
    ("memory", "feedback_parked.md",
     ("parked", {"detail": "parked by 2026-12-06",
                 "fields": {"promoted": "parked by 2026-12-06"}})),
]


@pytest.mark.parametrize("lane,ref,close", SWITCH_ON_ROWS, ids=[r[1] for r in SWITCH_ON_ROWS])
def test_collect_reads_a_failing_close_as_due_by_default(world, monkeypatch, lane, ref, close):
    assert ll.CONTRACT_READER is True
    rec = {"lane": lane, "ref": ref, "what": "x", "when": "2026-12-01", "due": False,
           "disposition": "promoted", "evidence": "", "_close": close}
    monkeypatch.setattr(ll, "_read_all", lambda *a, **k: [dict(rec)])
    got = ll.collect(world["root"], world["mem"])
    r = got["records"][0]
    assert r["due"] is True and r["evidence"].startswith("contract: "), r
    assert ll.collect(world["root"], world["mem"], contract=False)["records"][0]["due"] is False


def test_dry_run_lists_each_reopen_with_its_reason(world):
    root = _ledger_repo(world)
    dry = ll.contract_dry_run(root, world["mem"])
    fr = dry["lanes"]["friction"]
    assert fr["closed"] == 2 and fr["reopen"] == 1
    assert fr["reopened"][0]["ref"] == "other_tool.py:2026-12-02"
    assert "commit sha" in fr["reopened"][0]["reasons"][0]
    assert sum(fr["reasons"].values()) == 1


def test_dry_run_cli_prints_json(world, capsys):
    root = _ledger_repo(world)
    rc = ll.main(["--memory-dir", str(world["mem"]), "--repo-root", str(root), "--json",
                  "--contract-dry-run"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["reopen"] == 2 and set(out["lanes"]) >= {"friction", "memory"}


# RULING Q136 (Nick 2026-12-07 12:52, "A: reopen them"): a rulings close with no close kind
# reopens as due. One row per spelling of "no kind" the reader can carry.
NO_KIND = [("none", None), ("empty", ""), ("blank", "  ")]


@pytest.mark.parametrize("kind", [k for _, k in NO_KIND], ids=[i for i, _ in NO_KIND])
def test_rulings_close_with_no_kind_reopens_as_due(kind):
    records = [{"lane": "rulings", "ref": "questions.jsonl:Q1", "due": False,
                "disposition": "promoted", "evidence": "",
                "_close": (kind, {"detail": "anything"})}]
    checks = ll.contract_check(records, REPO_ROOT, REPO_ROOT)
    assert checks == [{"lane": "rulings", "ref": "questions.jsonl:Q1", "kind": None,
                       "class": "unclassified",
                       "reasons": ["a rulings close names no close kind (RULING Q136)"]}]
    ll._apply_contract(records, REPO_ROOT, REPO_ROOT)
    assert records[0]["due"] is True
    assert records[0]["evidence"] == "contract: a rulings close names no close kind (RULING Q136)"


def test_rulings_close_with_a_kind_is_judged_by_close_defects():
    records = [{"lane": "rulings", "ref": "questions.jsonl:Q2", "due": False,
                "disposition": "promoted", "evidence": "",
                "_close": ("promoted", {"detail": "framework/notes.md"})}]
    (c,) = ll.contract_check(records, REPO_ROOT, REPO_ROOT)
    assert c["kind"] == "promoted" and "Q136" not in " ".join(c["reasons"])


# ---------------------------------------------------------------- one definition

WRITERS = {
    "tools/memory_write.py": "close_defects",
    "tools/swarm_lessons_write.py": "close_defects",
    "tools/decision_write.py": "close_defects",
    "tools/lessons_write.py": "close_defects",
    "tools/friction_log.py": "close_defects",
    "tools/apply_memory_verdicts.py": "close_refusal",
}


@pytest.mark.parametrize("path", sorted(WRITERS))
def test_each_writer_calls_close_defects_and_keeps_no_copy(path):
    src = (REPO_ROOT / path).read_text(encoding="utf-8")
    call = WRITERS[path]   # org finding 2626.F6: each value is the call the writer must make
    assert f"{call}(" in src, f"{path} does not call {call}"
    assert "def close_defects" not in src and "CLOSE_CONTRACTS = " not in src
    assert "def close_class" not in src and "_STEP_LINE_RE = " not in src


def test_the_contract_is_defined_once():
    hits = [p.relative_to(REPO_ROOT).as_posix() for p in (REPO_ROOT / "tools").glob("*.py")
            if "def close_defects" in p.read_text(encoding="utf-8", errors="replace")]
    assert hits == ["tools/learning_ledger.py"]


# ---------------------------------------------------------------- each writer refuses at write time

TOOLS = REPO_ROOT / "tools"


def _cli(script, args, env_extra=None):
    import os
    env = {**{k: v for k, v in os.environ.items() if k != "CLAUDECODE"},
           "PYTHONIOENCODING": "utf-8", **(env_extra or {})}
    p = subprocess.run([sys.executable, str(TOOLS / script), *args], capture_output=True,
                       text=True, env=env, timeout=60)
    lines = (p.stdout or "").strip().splitlines()
    try:
        out = json.loads(lines[-1]) if lines else None
    except ValueError:
        out = None
    return p.returncode, out, p


RULE = ("---\nname: feedback_example_rule\ndescription: x\nmetadata:\n  node_type: memory\n"
        "  type: feedback\npromoted: no\noccurrences: 3\nreopen_at: 3\n"
        "reopen_gate: \"3rd fire\"\nlast_cited: 2026-11-22\n---\nbody\n")


@pytest.mark.parametrize("value,code", [
    ("promoted=yes, 2026-11-22", 1),                        # a yes that names nothing
    ("promoted=parked by 2026-12-06", 1),                   # a bare date (RULING Q125)
    ('promoted=yes, tools/learning_ledger.py "one record shape across every lane the learning loop captures into"', 0),
    ("promoted=partial -- half landed", 0),                 # open: not a close
])
def test_memory_write_set_runs_the_contract(tmp_path, value, code):
    mem = tmp_path / "memory"
    mem.mkdir()
    (mem / "feedback_example_rule.md").write_text(RULE, encoding="utf-8")
    rc, out, p = _cli("memory_write.py", ["--memory-dir", str(mem), "set",
                                          "feedback_example_rule.md", value],
                      {"CLAUDECODE": "1"})   # memory_write's tripwire: a session writes it
    assert rc == code, p.stdout + p.stderr
    if code:
        assert any("closure contract" in r for r in out["reasons"])
        assert "promoted: no" in (mem / "feedback_example_rule.md").read_text(encoding="utf-8")


LEDGER = ("# Friction Log\n\n## Entries\n\n| Date | Surface | Nature | Fix | Occurrences | "
          "Promotion | Kind |\n|---|---|---|---|---|---|---|\n"
          "| 2026-12-01 | friction_log.py | resolve wrote a close with no proof | — | 3 | "
          "script-patch (mandatory) | friction |\n"
          "| 2026-12-02 | friction_log.py | an old row closed long ago | RESOLVED 2026-12-01: x | 3 | "
          "script-patch (mandatory) | friction |\n")


@pytest.mark.parametrize("nature,note,code,frag", [
    ("resolve wrote a close", "works now", 1, "commit sha"),
    ("resolve wrote a close", "fixed in 2f8839f6", 0, None),     # a commit that changed it
    ("resolve wrote a close", "fixed in d2c659e0", 1, "does not change"),
    ("an old row closed", "fixed in 2f8839f6", 1, "already resolved"),
])
def test_friction_resolve_runs_the_contract(tmp_path, nature, note, code, frag):
    led = tmp_path / "friction-log.md"
    led.write_text(LEDGER, encoding="utf-8")
    before = led.read_text(encoding="utf-8")
    rc, out, p = _cli("friction_log.py", ["resolve", "friction_log.py", nature, "--note", note],
                      {"FRICTION_LEDGER": str(led)})
    assert rc == code, p.stdout + p.stderr
    if code:
        assert frag in (p.stdout + p.stderr) and led.read_text(encoding="utf-8") == before


LESSONS2 = ("# Lessons\n\n## Section 2\n\n| Pattern | Rule | Occurrences | Promoted | Date |\n"
            "|---|---|---|---|---|\n| Invented pattern alpha | Invented rule | 2 | No | 2026-11-01 |\n")


@pytest.mark.parametrize("value,code", [
    ("Yes", 1),
    ("Yes: encoded (voice guide, 2026-11-22)", 1),
    ('Yes: tools/lessons_write.py "set-promoted <row-match> <value>"', 0),
    ("No", 0),
])
def test_lessons_write_set_promoted_runs_the_contract(tmp_path, value, code):
    f = tmp_path / "lessons.md"
    f.write_text(LESSONS2, encoding="utf-8")
    rc, out, p = _cli("lessons_write.py", ["set-promoted", "Invented pattern alpha", value],
                      {"LESSONS_PATH": str(f), "MEMORY_DIR": str(tmp_path / "mem")})
    assert rc == code, p.stdout + p.stderr
    if code:
        assert any("closure contract" in r for r in out["reasons"])


@pytest.mark.parametrize("kind,detail,code", [
    ("skill", "the outreach skill now covers it", 1),           # a skill token with no step
    ("skill", ".claude/skills/verify/SKILL.md:180", 1),           # a line number
    ("fixed", "fixed in tools/friction_surface.py:200", 1),       # file:line is not a sha
    ("fixed", "fixed by 2f8839f6", 0),
    ("drop", "duplicate of lesson 1 in the same file", 0),
])
def test_swarm_lessons_dispose_runs_the_contract(tmp_path, kind, detail, code):
    import swarm_lessons_write as sw
    rc, out, p = _cli("swarm_lessons_write.py", ["--root", str(tmp_path), "add", "--swarm", "1206",
                                                 "--session", "proj-a1-abc123", "--kind",
                                                 "friction", "--lesson",
                                                 "a lesson long enough to be a lesson row"])
    assert rc == 0, p.stdout + p.stderr
    res = sw.dispose(tmp_path, "1206", 1, "proj-a1-abc123", kind, detail,
                     memory_dir=tmp_path / "mem")
    assert (res["action"] == "disposed") == (code == 0), res


# ---- swarm-120626c S1: tests for the learning_ledger mutation survivors at 0d26dc50

def test_a_quoted_file_found_only_in_the_memory_tier_closes(world):
    """_roots adds memory_dir: a fixed close quoting a rule file that lives only there passes."""
    (world["mem"] / "feedback_only_here.md").write_text(
        "---\nname: x\n---\nThe sentence that only the memory tier holds.\n", encoding="utf-8")
    why = ll.close_defects("swarm-lessons", "fixed",
                           {"detail": 'feedback_only_here.md "sentence that only the memory tier"'},
                           repo_root=world["root"], memory_dir=world["mem"])
    assert why == [], why


@pytest.mark.parametrize("which", ["memory-is-repo", "memory-is-own-dir"])
def test_roots_lists_each_directory_once(world, which):
    mem = world["root"] if which == "memory-is-repo" else world["mem"]
    keys = [str(p.resolve()) for p in ll._roots(world["root"], mem)]
    assert len(keys) == len(set(keys)), keys
    assert str(Path(mem).resolve()) in keys


@pytest.mark.parametrize("spelling", ["tilde", "absolute"])
def test_a_skill_close_may_name_the_skills_home_by_its_prefix(world, tmp_path, monkeypatch,
                                                               spelling):
    home = tmp_path / "home-skills"
    (home / "demo2").mkdir(parents=True)
    (home / "demo2" / "SKILL.md").write_text(SKILL, encoding="utf-8")
    monkeypatch.setattr(ls, "SKILLS_HOME", home)
    prefix = "~/.claude/skills/" if spelling == "tilde" else f"{home}/"
    why = ll.close_defects("swarm-lessons", "skill",
                           {"detail": f'{prefix}demo2/SKILL.md "Read the voice reference before"'},
                           repo_root=world["root"], memory_dir=world["mem"])
    assert why == [], why


@pytest.mark.parametrize("name", ["helper_note.py", "other_helper.py"])
def test_a_bare_pointer_name_resolves_in_the_memory_tier(world, name):
    """A bare .py name is read as tools/<name> by _resolve_path; the memory-tier rescue in
    _pointer_defects is what keeps a bare file that lives only in memory_dir from reading missing."""
    (world["mem"] / name).write_text("x = 1\n", encoding="utf-8")
    why = ll.close_defects("rulings", "pointer", {"detail": name}, repo_root=world["root"],
                           memory_dir=world["mem"])
    assert why == [], why


def test_only_a_promoted_lessons2_row_is_checked_by_the_contract(world):
    root = world["root"]
    (root / "memory").mkdir(exist_ok=True)
    (root / "memory" / "lessons.md").write_text(
        "# Lessons\n\n## Section 2\n\n| Pattern | Rule | Occurrences | Promoted | Date |\n"
        "|---|---|---|---|---|\n| Invented pattern beta | Invented rule | 3 | Yes | 2026-11-02 |\n",
        encoding="utf-8")
    dry = ll.contract_dry_run(root, world["mem"])
    l2 = dry["lanes"]["lessons-2"]
    assert l2["closed"] == 1 and l2["reopen"] == 1, l2


@pytest.mark.parametrize("reason,key", [
    ("commit 2f8839f6aa does not change demo_tool.py", "commit <sha> does not change <path>"),
    ("quoted text 'abc' does not appear in 12 x", "quoted text <v> does not appear in N x"),
    ("reason under 20 characters", "reason under N characters"),
])
def test_reason_key_blanks_the_particulars(reason, key):
    assert ll._reason_key(reason) == key


@pytest.mark.parametrize("ref,is_jsonl", [
    ("output/lessons-1206/lessons.jsonl:3", True),
    ("output/lessons-1206/notes.md#3", False),
    ("output/lessons-1206/lessons.jsonl", False),
])
def test_jm_ref_is_jsonl(ref, is_jsonl):
    assert ll.jm_ref_is_jsonl(ref) is is_jsonl


def _dispose(tmp_path, ref, session, capsys):
    rc = ll.dispose_main(["--lane", "swarm-lessons", "--ref", ref, "--disposition", "skill",
                          "--detail", "the outreach skill now covers it", "--session", session,
                          "--repo-root", str(tmp_path), "--memory-dir", str(tmp_path / "mem")])
    lines = capsys.readouterr().out.strip().splitlines()
    return rc, json.loads(lines[-1])


@pytest.mark.parametrize("ref", ["output/lessons-1206/notes.md#1",
                                 "output/lessons-1206/other-notes.md#2"])
def test_dispose_a_markdown_ref_runs_the_contract_and_exits_1(tmp_path, capsys, ref):
    rc, out = _dispose(tmp_path, ref, "proj-a1-abc123", capsys)
    assert rc == 1 and out["action"] == "refused"
    assert any("names no path" in r for r in out["reasons"]), out


def test_dispose_a_jsonl_ref_leaves_the_contract_to_the_jsonl_writer(tmp_path, capsys):
    """dispose_main does not run close_defects itself on a jsonl ref, so a bad session is the
    refusal it reports (sw.dispose, never reached here, runs the contract)."""
    rc, out = _dispose(tmp_path, "output/lessons-1206/lessons.jsonl:1", "x", capsys)
    assert rc == 1
    assert [r for r in out["reasons"] if "session" in r] and not [
        r for r in out["reasons"] if "names no path" in r], out


# ---------------------------------------------------------------- re-close candidates
# swarm-120726a S1 Do (1): a script lists candidate proof from work already done; every
# candidate is one close_defects accepts. One row per lane and per reason shape.

def _cands(world, lane, kind, rec, *, what="", when="", ref="r"):
    r = {"lane": lane, "ref": ref, "what": what, "when": when, "evidence": "",
         "_close": (kind, _sub(rec, world))}
    roots = ll._roots(world["root"], world["mem"])
    if lane == "friction":
        return ll._friction_candidates(r, r["_close"][1], world["root"])
    if lane == "rulings":
        return ll._rulings_candidates(r["_close"][1], roots, world["root"], world["mem"])
    if kind == "skill":
        return ll._skill_candidates(r, r["_close"][1], roots, world["mem"])
    return ll._quote_candidates(r, kind, r["_close"][1], [], roots, world["root"],
                                ll._renames(world["root"]), world["mem"])


def test_friction_candidates_are_commits_that_change_the_surface(world):
    got = _cands(world, "friction", "resolve",
                 {"detail": "RESOLVED 2026-12-06: works now", "surface": "demo_tool.py"},
                 when="2000-01-01")
    shas = [c["sha"] for c in got]
    assert world["fix"] in shas
    assert world["docs"] not in shas and world["twin"] not in shas
    for c in got:
        assert ll.close_defects("friction", "resolve",
                                {"detail": c["proof"], "surface": "demo_tool.py"},
                                repo_root=world["root"]) == []


FRICTION_NO_CANDIDATE = [
    ("shell-surface", "bash:grep"),
    ("untracked-file", "gone_tool.py"),
    ("ambiguous-file", "SKILL.md"),
]


@pytest.mark.parametrize("surface", [s for _, s in FRICTION_NO_CANDIDATE],
                         ids=[i for i, _ in FRICTION_NO_CANDIDATE])
def test_friction_surface_with_no_single_tracked_file_has_no_candidate(world, surface):
    assert _cands(world, "friction", "stale",
                  {"detail": "RESOLVED 2026-11-25 (stale: half-life MACHINERY 60d, x)",
                   "surface": surface}) == []


def test_friction_candidates_start_at_the_first_fire(world):
    assert _cands(world, "friction", "resolve",
                  {"detail": "RESOLVED 2026-12-06: x", "surface": "demo_tool.py"},
                  when="2090-01-01..2090-02-01") == []   # git ignores a year past 2099


QUOTE_ROWS = [
    # (id, lane, kind, detail, record text, expected path in proof)
    ("memory-path-no-quote", "memory", "yes", "yes, framework/notes.md",
     "A rule about subject lines in drafts", "framework/notes.md"),
    ("lessons2-path-no-quote", "lessons-2", "promoted", "Yes framework/notes.md",
     "written rule about subject lines", "framework/notes.md"),
]


@pytest.mark.parametrize("rid,lane,kind,detail,text,path", QUOTE_ROWS,
                         ids=[r[0] for r in QUOTE_ROWS])
def test_quote_candidates_quote_the_best_line_of_the_named_path(world, rid, lane, kind, detail,
                                                                text, path):
    rec = {"detail": detail, "fields": {"promoted": detail}}
    if lane == "memory":
        (world["mem"] / "r").write_text(f"---\nname: r\n---\n{text}\n", encoding="utf-8")
    got = _cands(world, lane, kind, rec, what=text)
    assert got, got
    assert got[0]["quote"] == "A written rule about subject lines lives here."
    assert path in got[0]["proof"]
    assert ll.close_defects(lane, kind, {"detail": got[0]["proof"],
                                         "fields": {"promoted": got[0]["proof"]}},
                            repo_root=world["root"], memory_dir=world["mem"]) == []


def test_quote_candidates_follow_a_rename(world):
    root = world["root"]
    _git(root, "mv", "framework/notes.md", "framework/renamed-notes.md")
    _git(root, "commit", "-qm", "rename notes")
    got = _cands(world, "lessons-2", "promoted", {"detail": "Yes framework/notes.md"},
                 what="written rule about subject lines")
    assert got and got[0]["path"] == "framework/renamed-notes.md"
    assert "framework/notes.md" not in got[0]["proof"]


def test_quote_candidates_search_named_tools_when_the_close_names_no_path(world):
    rec = {"detail": "yes", "fields": {"promoted": "yes",
                                       "reopen_gate": "3rd fire: tools/check_demo.py"}}
    (world["mem"] / "r").write_text("---\nname: r\n---\nprint gate rule\n", encoding="utf-8")
    got = _cands(world, "memory", "yes", rec, what="print gate rule")
    assert [c["path"] for c in got] == ["tools/check_demo.py"]


def test_quote_candidates_need_shared_words(world):
    (world["mem"] / "r").write_text("---\nname: r\n---\nzebra quokka\n", encoding="utf-8")
    assert _cands(world, "memory", "yes", {"detail": "yes, framework/notes.md"},
                  what="zebra quokka") == []


SKILL_ROWS = [
    ("line-number", f"{SK}:5"),
    ("not-a-skill-md", "framework/notes.md"),
]


@pytest.mark.parametrize("detail", [d for _, d in SKILL_ROWS], ids=[i for i, _ in SKILL_ROWS])
def test_skill_candidates_are_step_lines(world, detail):
    if detail == "framework/notes.md":
        sk = world["root"] / ".claude" / "skills" / "demo" / "SKILL.md"
        sk.write_text(sk.read_text(encoding="utf-8") + "\n6. Check framework/notes.md "
                      "before you draft the message.\n", encoding="utf-8")
    got = _cands(world, "swarm-lessons", "skill", {"detail": detail},
                 what="read the voice reference before drafting the message")
    assert got, got
    for c in got:
        assert c["path"] == SK
        assert ll.close_defects("swarm-lessons", "skill", {"detail": c["proof"]},
                                repo_root=world["root"], memory_dir=world["mem"]) == []


def test_rulings_candidates_are_the_kinds_the_to_text_passes(world):
    got = _cands(world, "rulings", None, {"detail": "feedback_real_rule.md"})
    passing = {k for k in ll.RULINGS_CLOSE_KINDS if not ll.close_defects(
        "rulings", k, {"detail": "feedback_real_rule.md"}, repo_root=world["root"],
        memory_dir=world["mem"])}
    assert {c["close_kind"] for c in got} == passing and "memory" in passing
    assert "skill" not in passing
    assert all(c["proof"] == "feedback_real_rule.md" for c in got)
    assert _cands(world, "rulings", None, {"detail": "x"}) == []


def test_reclose_candidates_lists_each_reopened_close_once(world):
    root = _ledger_repo(world)
    got = ll.reclose_candidates(root, world["mem"])
    dry = ll.contract_dry_run(root, world["mem"])
    assert got["reopened"] == dry["reopen"] == 2
    by = {r["ref"]: r for r in got["records"]}
    assert set(by) == {"other_tool.py:2026-12-02", "feedback_parked.md"}
    assert by["other_tool.py:2026-12-02"]["nature"] == "crash two"
    assert all(c["id"].startswith("c") for r in got["records"] for c in r["candidates"])


def test_reclose_candidates_cli_prints_json(world, capsys):
    root = _ledger_repo(world)
    rc = ll.main(["--memory-dir", str(world["mem"]), "--repo-root", str(root), "--json",
                  "--reclose-candidates"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["reopened"] == 2 and set(out["lanes"]) == {"friction", "memory"}


# ---- Do (1) helpers, one assertion per decision (mutation run 2026-12-07 found these unseen)

def test_longest_run_keeps_the_longest_not_the_last_run():
    assert ll._longest_run(["x", "y", "z", "q"], ["x", "y", "z", "w", "q"]) == 3


def test_quote_of_cuts_a_long_line_at_a_word_boundary():
    assert ll._quote_of(" ".join(["word"] * 60)) == " ".join(["word"] * 40)
    assert ll._quote_of('short "x" y') is None


def test_best_lines_dedupes_sorts_best_first_and_skips_short_lines(tmp_path):
    f = tmp_path / "notes.md"
    f.write_text("lazy dog sleeps all day long\nquick brown fox jumps high\n"
                 "quick brown fox jumps high\nzzz \"x\" a\n", encoding="utf-8")
    assert ll._best_lines("quick brown fox jumps over the lazy dog", f, step=False) == [
        {"quote": "quick brown fox jumps high", "run": 4},
        {"quote": "lazy dog sleeps all day long", "run": 2}]
    assert ll._best_lines("anything", tmp_path / "missing.md", step=False) == []


def test_renames_follow_chains_and_stop_on_a_cycle(monkeypatch):
    import signal

    # newest first, as git log prints it: a->b, then b->c, then c->b (a cycle not through a)
    log = "R100\tc.md\tb.md\n\nR100\tb.md\tc.md\n\nR100\ta.md\tb.md\nM\tother.md\n"
    monkeypatch.setattr(ll, "_git", lambda root, *a: log)

    def _hang(*_):
        raise TimeoutError("_renames did not stop on a cycle")

    old = signal.signal(signal.SIGALRM, _hang)
    signal.alarm(5)
    try:
        got = ll._renames(Path("."))
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)
    assert got == {"a.md": "b.md", "b.md": "b.md", "c.md": "b.md"}

    monkeypatch.setattr(ll, "_git", lambda root, *a: "R090\tx.md\ty.md\nR100\tw.md\tx.md\n")
    assert ll._renames(Path(".")) == {"w.md": "y.md", "x.md": "y.md"}


def test_record_text_reads_the_rule_file_only_for_memory(tmp_path):
    (tmp_path / "rule.md").write_text("rule body text\n", encoding="utf-8")
    assert ll._record_text({"lane": "memory", "ref": "rule.md", "what": "w"},
                           tmp_path) == "rule body text\n"
    assert ll._record_text({"lane": "memory", "ref": "gone.md", "what": "the what"},
                           tmp_path) == "the what"
    assert ll._record_text({"lane": "lessons-2", "ref": "rule.md", "what": "the what",
                            "evidence": "the evidence"}, tmp_path) == "the what the evidence"


def test_named_paths_lists_each_path_once():
    rec = {"detail": "see tools/check_demo.py", "fields": {"promoted": "tools/check_demo.py",
                                                           "skill_file": "x/SKILL.md"}}
    assert ll._named_paths({"evidence": "demo_tool.py"}, rec) == [
        "tools/check_demo.py", "demo_tool.py", "x/SKILL.md"]


@pytest.mark.parametrize("detail,old,new,want", [
    ("yes", None, "a/b.py", "yes a/b.py"),
    ("yes a/b.py", None, "a/b.py", "yes a/b.py"),
    ("Yes old.py", "old.py", "tools/new.py", "Yes tools/new.py"),
])
def test_with_path(detail, old, new, want):
    assert ll._with_path(detail, old, new) == want


def test_rel_to_roots(tmp_path):
    (tmp_path / "b").mkdir()
    f = tmp_path / "b" / "x.md"
    f.write_text("x", encoding="utf-8")
    assert ll._rel_to_roots(f, [tmp_path / "a", tmp_path / "b"]) == "x.md"
    assert ll._rel_to_roots(f, [tmp_path / "a"]) == str(f)


def _qc(world, detail, renames, text, fields=None):
    (world["mem"] / "r").write_text(f"---\nname: r\n---\n{text}\n", encoding="utf-8")
    r = {"lane": "memory", "ref": "r", "what": text, "evidence": ""}
    rec = {"detail": detail, "fields": fields or {"promoted": detail}}
    return ll._quote_candidates(r, "yes", rec, [], ll._roots(world["root"], world["mem"]),
                                world["root"], renames, world["mem"])


def test_quote_candidates_a_resolved_path_ignores_its_rename(world):
    (world["root"] / "framework" / "other.md").write_text(
        "A written rule about subject lines elsewhere.\n", encoding="utf-8")
    got = _qc(world, "yes, framework/notes.md", {"framework/notes.md": "framework/other.md"},
              "written rule about subject lines")
    assert [c["path"] for c in got] == ["framework/notes.md"]
    assert got[0]["proof"] == ('yes, framework/notes.md '
                               '"A written rule about subject lines lives here."')


def test_quote_candidates_a_bare_tool_name_follows_its_tools_rename(world):
    got = _qc(world, "Yes old_tool.py", {"tools/old_tool.py": "tools/check_demo.py"},
              "print gate")
    assert got == [{"proof": "Yes tools/check_demo.py \"print('gate')\"",
                    "path": "tools/check_demo.py", "quote": "print('gate')", "run": 2}]


@pytest.mark.parametrize("detail,renames,fields", [
    ("yes, framework/missing.md", {}, None),
    ("yes, framework/missing.md", {"framework/missing.md": "framework/also-gone.md"}, None),
    ("yes", {}, {"promoted": "yes", "reopen_gate": "3rd fire: tools/missing_tool.py"}),
], ids=["no-rename", "rename-to-missing", "named-tool-missing"])
def test_quote_candidates_an_unresolved_path_gives_none(world, detail, renames, fields):
    assert _qc(world, detail, renames, "print gate written rule", fields) == []


def test_quote_candidates_a_named_path_wins_over_gate_paths(world):
    got = _qc(world, "yes, framework/notes.md", {}, "print gate; written rule about subject",
              {"promoted": "yes, framework/notes.md",
               "reopen_gate": "3rd fire: tools/check_demo.py"})
    assert [c["path"] for c in got] == ["framework/notes.md"]


def test_skill_candidates_need_a_skill_that_names_the_file(world):
    assert _cands(world, "swarm-lessons", "skill", {"detail": "framework/notes.md"},
                  what="read the voice reference before drafting the message") == []


def test_skill_candidates_list_each_skill_once(world):
    sk = world["root"] / ".claude" / "skills" / "demo" / "SKILL.md"
    sk.write_text(sk.read_text(encoding="utf-8") + "\n6. Check framework/notes.md and "
                  "tools/check_demo.py before you draft the message.\n", encoding="utf-8")
    what = "read the voice reference before drafting the message"
    one = _cands(world, "swarm-lessons", "skill", {"detail": "framework/notes.md"}, what=what)
    two = _cands(world, "swarm-lessons", "skill",
                 {"detail": "framework/notes.md tools/check_demo.py"}, what=what)
    assert one and two == one
    assert one[0]["proof"] == f'{SK} "1. Read the voice reference before drafting any message."'


def test_friction_candidates_with_no_first_fire_date_search_all_history(world):
    got = _cands(world, "friction", "resolve",
                 {"detail": "RESOLVED 2026-12-06: x", "surface": "demo_tool.py"}, when="")
    base = _git(world["root"], "rev-list", "--max-parents=0", "HEAD")
    assert [c["sha"] for c in got] == [world["fix"], base]
    assert got[0]["proof"] == f"RESOLVED {got[0]['date']}: fixed in {world['fix'][:12]} " \
                              "(fix demo_tool)"


def test_friction_candidates_none_for_a_surface_that_is_no_longer_tracked(world):
    root = world["root"]
    (root / "gone.py").write_text("x\n", encoding="utf-8")
    _git(root, "add", "gone.py")
    _git(root, "commit", "-qm", "add gone")
    _git(root, "rm", "-q", "gone.py")
    _git(root, "commit", "-qm", "remove gone")
    assert _cands(world, "friction", "resolve",
                  {"detail": "RESOLVED 2026-12-06: x", "surface": "gone.py"}) == []


def test_friction_candidates_drop_a_commit_whose_changed_names_miss_the_surface(world):
    """git log matches ./tools/demo_tool.py, git show names tools/demo_tool.py: close_defects
    refuses that sha for this surface, so it is no candidate."""
    rec = {"detail": f"RESOLVED 2026-12-06: fixed in {world['fix'][:12]} (x)",
           "surface": "./tools/demo_tool.py"}
    assert ll.close_defects("friction", "resolve", rec, repo_root=world["root"])
    assert _cands(world, "friction", "resolve", rec) == []


# ---- reclose_candidates: lane dispatch, the close_defects filter and the entry shape, with
# each lane's search stubbed so every candidate says which search produced it

def _stub_lanes(monkeypatch, records):
    monkeypatch.setattr(ll, "_read_all", lambda repo_root, memory_dir: records)
    monkeypatch.setattr(ll, "_git_root", lambda root: Path(root))
    monkeypatch.setattr(ll, "_renames", lambda root: {})
    monkeypatch.setattr(ll, "close_defects",
                        lambda lane, kind, rec, repo_root=None, memory_dir=None:
                        ["refused"] if any(w in str(rec.get("detail")) for w in ("BAD", "REOPEN"))
                        else [])
    monkeypatch.setattr(ll, "_friction_candidates", lambda r, rec, root: [
        {"proof": "friction one"}, {"proof": "friction BAD"}, {"proof": "friction two"}])
    monkeypatch.setattr(ll, "_rulings_candidates", lambda rec, roots, repo_root, memory_dir: [
        {"proof": "rulings BAD", "close_kind": "memory"},
        {"proof": "rulings fine", "close_kind": "pointer"}])
    monkeypatch.setattr(ll, "_skill_candidates", lambda r, rec, roots, memory_dir: [
        {"proof": f'{SK} "skill step BAD"'}, {"proof": f'{SK} "skill step {r["ref"]}"'}])
    monkeypatch.setattr(ll, "_quote_candidates", lambda r, kind, rec, *a: [
        {"proof": f'quote {r["ref"]}'}, {"proof": "quote BAD"}])


def _rec(lane, ref, kind, detail="REOPEN", **extra):
    return {"lane": lane, "ref": ref, "what": f"what {ref}", "when": "2026-12-01",
            "evidence": "", "_close": (kind, {"detail": detail, **extra})}


def test_reclose_candidates_dispatches_each_lane_and_keeps_what_close_defects_accepts(
        tmp_path, monkeypatch):
    skill_fields = {"promoted": "skill, REOPEN", "exit_path": "skill"}
    _stub_lanes(monkeypatch, [
        _rec("friction", "f", "resolve", surface="demo_tool.py"),
        _rec("rulings", "q", "skill"),
        _rec("swarm-lessons", "s", "skill"),
        _rec("memory", "ms", "skill", fields=skill_fields),
        _rec("memory", "my", "yes", fields={"promoted": "yes REOPEN"}),
        _rec("lessons-2", "l", "promoted"),
        _rec("swarm-lessons", "d", "dropped"),
        _rec("memory", "ok", "yes", detail="stands", fields={"promoted": "stands"}),
    ])
    got = ll.reclose_candidates(tmp_path, tmp_path)
    by = {e["ref"]: e for e in got["records"]}
    assert list(by) == ["f", "q", "s", "ms", "my", "l", "d"]
    assert by["f"]["candidates"] == [{"proof": "friction one", "id": "c1"},
                                     {"proof": "friction two", "id": "c2"}]
    assert by["f"]["surface"] == "demo_tool.py" and by["f"]["nature"] == "what f"
    assert all("surface" not in e and "nature" not in e for e in got["records"][1:])
    # rulings keep every candidate, each once: refused by close_defects or not
    assert by["q"]["candidates"] == [
        {"proof": "rulings BAD", "close_kind": "memory", "id": "c1"},
        {"proof": "rulings fine", "close_kind": "pointer", "id": "c2"}]
    assert by["s"]["candidates"] == [{"proof": f'{SK} "skill step s"', "id": "c1"}]
    assert by["ms"]["candidates"] == [{"proof": f'{SK} "skill step ms"', "field": "skill_step",
                                       "value": "skill step ms", "id": "c1"}]
    assert by["my"]["candidates"] == [{"proof": "quote my", "field": "promoted",
                                       "value": "quote my", "id": "c1"}]
    assert by["l"]["candidates"] == [{"proof": "quote l", "id": "c1"}]
    assert by["d"]["candidates"] == []
    assert by["f"]["reasons"] == ["refused"] and by["f"]["detail"] == "REOPEN"
    assert by["f"]["what"] == "what f" and by["f"]["when"] == "2026-12-01"
    assert got["reopened"] == 7 and got["with_candidates"] == 6
    assert got["lanes"]["swarm-lessons"] == {"reopened": 2, "with_candidates": 1,
                                             "candidates": 1}
    assert got["lanes"]["memory"] == {"reopened": 2, "with_candidates": 2, "candidates": 2}
    assert got["lanes"]["rulings"] == {"reopened": 1, "with_candidates": 1, "candidates": 2}


def test_reclose_candidates_finds_a_real_quote_for_a_reopened_memory_rule(world):
    """End to end, no stubs: a memory rule promoted to a path with no quote reopens, and its
    candidate is that path's best line, which close_defects accepts."""
    (world["mem"] / "feedback_subject.md").write_text(
        "---\nname: feedback_subject\npromoted: yes, framework/notes.md\noccurrences: 3\n"
        "reopen_at: 3\n---\nA written rule about subject lines.\n", encoding="utf-8")
    got = ll.reclose_candidates(world["root"], world["mem"])
    entry = next(e for e in got["records"] if e["ref"] == "feedback_subject.md")
    proof = 'yes, framework/notes.md "A written rule about subject lines lives here."'
    assert [(c["id"], c["proof"], c["field"], c["value"]) for c in entry["candidates"]] == [
        ("c1", proof, "promoted", proof)]
    assert "surface" not in entry


@pytest.mark.parametrize("detail", [
    "skill .claude/skills/demo/SKILL.md:12 step 3",
    ".md", ":12", "x.py:3:4", "see tools/check_demo.py, docs/a.md and :99",
    "a b c", "", "path/with/no_suffix", "C:/x/y.md:7",
])
def test_paths_never_yield_an_empty_name_after_the_line_number_is_cut(detail):
    """_skill_candidates' `else` branch (ae7946af) relies on this: every _paths result,
    with its `:<line>...` tail cut, is a non-empty name with no colon. learning_state._PATH
    needs a file suffix and matches no colon. A change to _PATH that breaks it turns this red
    instead of quietly sending an empty name into the SKILL.md scan."""
    import re as _re
    for pth in ll._paths(detail):
        bare = _re.sub(r":\d+.*$", "", pth)
        assert bare and ":" not in bare, (detail, pth, bare)


# The reader overlay pairs each check with ITS close, never by ref (swarm-120726a S1, 2026-12-08:
# lessons-2 refs are `lessons.md:<date>` and friction refs `surface:date`, both shared by several
# rows; keyed by ref, every row of a ref took the last row's verdict, so on the live ledger some
# failing lessons-2 closes read as closed and some passing ones read as due).
LESSONS_PASS = ("promoted", {"detail": 'Yes, framework/notes.md "A written rule about subject lines"'})
LESSONS_FAIL = ("promoted", {"detail": "Yes"})


def _shared_ref_records(world, lane, order):
    """Two closes of one lane sharing one ref, in `order` (a tuple of 'pass'/'fail')."""
    if lane == "lessons-2":
        ref, closes = "lessons.md:2026-12-01", {"pass": LESSONS_PASS, "fail": LESSONS_FAIL}
    else:
        ref = "demo_tool.py:2026-12-01"
        closes = {"pass": ("resolve", {"detail": f"RESOLVED 2026-12-06: fixed in {world['fix']}",
                                       "surface": "demo_tool.py"}),
                  "fail": ("resolve", {"detail": "RESOLVED 2026-12-06: works now",
                                       "surface": "demo_tool.py"})}
    return [{"lane": lane, "ref": ref, "what": f"row {i}", "when": "2026-12-01", "due": False,
             "disposition": "promoted", "evidence": "", "_close": closes[v]}
            for i, v in enumerate(order)]


SHARED_REF_ROWS = [(lane, order) for lane in ("lessons-2", "friction")
                   for order in (("pass", "fail"), ("fail", "pass"))]


@pytest.mark.parametrize("lane,order", SHARED_REF_ROWS,
                         ids=[f"{lane}-{'-then-'.join(o)}" for lane, o in SHARED_REF_ROWS])
def test_overlay_judges_each_close_of_a_shared_ref_alone(world, monkeypatch, lane, order):
    recs = _shared_ref_records(world, lane, order)
    monkeypatch.setattr(ll, "_read_all", lambda *a, **k: [dict(r) for r in recs])
    got = ll.collect(world["root"], world["mem"], contract=True)["records"]
    assert [r["due"] for r in got] == [v == "fail" for v in order]
    assert [r["evidence"].startswith("contract: ") for r in got] == [v == "fail" for v in order]


def test_overlay_reopens_exactly_what_the_dry_run_and_close_defects_reopen(world, monkeypatch):
    """Per lane, the rise in due under the overlay equals the dry run's reopen count, and the
    records read as due are exactly those close_defects refuses, each judged on its own."""
    recs = (_shared_ref_records(world, "lessons-2", ("pass", "fail", "pass"))
            + _shared_ref_records(world, "friction", ("fail", "pass", "fail")))
    monkeypatch.setattr(ll, "_read_all", lambda *a, **k: [dict(r) for r in recs])
    root, mem = world["root"], world["mem"]
    off = ll.collect(root, mem, contract=False)
    on = ll.collect(root, mem, contract=True)
    dry = ll.contract_dry_run(root, mem)
    for lane in ("lessons-2", "friction"):
        rise = on["lanes"][lane]["due"] - off["lanes"][lane]["due"]
        assert rise == dry["lanes"][lane]["reopen"], lane
    want = [bool(ll.close_defects(r["lane"], *r["_close"], repo_root=root, memory_dir=mem))
            for r in recs]
    assert want == [False, True, False, True, False, True]
    assert [r["due"] for r in on["records"]] == want


def test_overlay_judges_the_records_it_is_given_not_a_check_list(world):
    """Codex switch-on r2 F1: _apply_contract took a check list from its caller and could
    only test that list's shape (count, (lane, ref), then index). A check list computed over a
    DIFFERENT record list of the same shape passed, and its verdicts were written onto these
    records. The overlay now computes its checks from the records it is given, so no check
    list can be passed in, and each record reads by its own close."""
    failing = _shared_ref_records(world, "lessons-2", ("fail",))
    passing = _shared_ref_records(world, "lessons-2", ("pass",))
    ll._apply_contract(passing, world["root"], world["mem"])
    assert passing[0]["due"] is False and passing[0]["disposition"] != ll.DISPOSITION_OPEN
    ll._apply_contract(failing, world["root"], world["mem"])
    assert failing[0]["due"] is True
    assert failing[0]["evidence"].startswith("contract: ")
