"""Every tracked tools/*.py is findable: named in docs/tools-reference.md or docs/hooks.md, or
declared in tests/scripts/tools_doc_allowlist.json with a reason.

Why: the retrieval-capability Hard Rule fired on tools that existed but were not found. On
2026-11-25, 111 of 246 tracked tools were named in neither doc. Same shape as
tools/coverage_invariant.py: nothing is exempt by default, every exception is a declared entry
with a reason, and the allowlist can only shrink (an entry for a tool that is gone or now
documented fails). Tracked files only: gitignored private tools must not be named in a public doc.

Second check, same shape: every tracked tools/*.py and tools/*.sh has a caller, or a written
reason in NO_CALLER. Two tools landed on 2026-12-23 that nothing told anyone to run. A caller is
a mention of the name as a whole word in another tracked file under CALLER_PATHS. This reads
mentions, not runs: a comment that names a tool counts. Hooks are left out: the live test in
test_check_hook_warn_tier.py already fails on a hook that is not wired and has no reason.
"""
import json
import re
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
DOCS = ("docs/tools-reference.md", "docs/hooks.md")
ALLOWLIST = REPO / "tests" / "scripts" / "tools_doc_allowlist.json"


CALLER_PATHS = ("tools", ".claude", "framework", "CLAUDE.md")
OPEN = "no caller found, open: "
NO_CALLER = {
    "calibration_review.py": "run by hand: the user fills its worksheet with outcome labels, then applies it",
    "coaching_metrics.py": "the probe command of a workstream file, which git ignores",
    "convert_pdfs.py": OPEN + "turns the PDF files in files/ into text; only requirements.txt names it",
    "coverage_invariant.py": OPEN + "reports files neither git nor the backup holds; no job runs it",
    "deck_build.py": OPEN + "the one command that builds a deck PDF; no skill or framework file names it",
    "dossier_freshness.py": OPEN + "its docstring says it serves /act, and /act does not run it",
    "fact_candidates.py": "research tool run by hand; its docstring says no skill or job runs it "
                          "(owner ruling Q-J, 2026-12-11)",
    "hook_telemetry.py": OPEN + "built as a standing probe of hook speed (RULING Q8); nothing runs it",
    "ledger_diff.py": OPEN + "its docstring says /meeting uses it; no skill file found names it",
    "model_experiment.py": "run by hand for one planned experiment (owner ruling, 2026-11-29)",
    "mutation_self.py": "run by hand after a change to mutation_check.py, which refuses to mutate itself",
    "note_divergence.py": "run by hand; its docstring says it is deliberately not wired into /standup",
    "outreach_monthly_series.py": OPEN + "monthly outreach counts, saved from a scratch script; nothing runs it",
    "outreach_reply_split.py": OPEN + "reply rates by skill, saved from a scratch script; nothing runs it",
    "person_history.py": OPEN + "its docstring leaves enforcement to the skill that calls it; none does",
    "provenance_probe.py": OPEN + "finds printed numbers with no formula behind them; nothing runs it",
    "recruiter_views.py": "run by the global /ss skill, which is outside this repo",
    "rederivation_log.py": OPEN + "ledger of work rebuilt though it existed; no step tells anyone to append",
    "replay_coverage.py": OPEN + "says which command shapes a hook replay measured; the hook authoring "
                                 "guide does not name it",
    "sf_property_records.py": "run by hand for one street address; a lookup no recurring step needs",
    "voice_corpus_audit.py": OPEN + "its docstring says to run it weekly; no job runs it",
}


def tracked_tools(root: Path, *patterns: str) -> list[str]:
    out = subprocess.run(["git", "ls-files", *(patterns or ("tools/*.py",))], cwd=root, check=True,
                         capture_output=True, text=True).stdout
    return sorted(Path(p).name for p in out.split() if p.count("/") == 1)


def caller_texts(root: Path) -> dict[str, str]:
    """{path: text} of the tracked files that can call a tool. An allowlist json names a tool
    to excuse it, not to run it, so those are left out."""
    out = subprocess.run(["git", "ls-files", "-z", "--", *CALLER_PATHS], cwd=root, check=True,
                         capture_output=True, text=True).stdout
    return {p: (root / p).read_text(encoding="utf-8", errors="replace")
            for p in out.split("\0") if p and (root / p).is_file()
            and not (p.endswith(".json") and "allow" in Path(p).name)}


def without_caller(tools: list[str], texts: dict[str, str]) -> list[str]:
    words = {p: set(re.findall(r"\w+", t)) for p, t in texts.items()}
    return [t for t in tools
            if not any(Path(t).stem in w if re.fullmatch(r"\w+", Path(t).stem)
                       else re.search(rf"(?<![\w-]){re.escape(Path(t).stem)}(?![\w-])", texts[p])
                       for p, w in words.items() if p != f"tools/{t}")]


def caller_errors(tools: list[str], texts: dict[str, str], allow: dict) -> list[str]:
    missing = without_caller(tools, texts)
    errs = [f"{t}: no tracked file under {', '.join(CALLER_PATHS)} names it; name it where it is "
            "to be run, or give the reason in NO_CALLER" for t in missing if t not in allow]
    for t, why in allow.items():
        if not why.removeprefix(OPEN).strip():
            errs.append(f"{t}: NO_CALLER entry has no reason")
        elif t not in tools:
            errs.append(f"{t}: in NO_CALLER but no longer a tracked tool; remove the entry")
        elif t not in missing:
            errs.append(f"{t}: in NO_CALLER but it has a caller now; remove the entry")
    return errs


def named_in(text: str, name: str) -> bool:
    """`x.py` must not match inside `foo_x.py`, `sub.x.py`, `x.py-old` or `x.py.bak`.

    A trailing `.` or `-` only counts as the end of the name when it ends the sentence or
    clause (followed by whitespace or end of text), so "see x.py." still names x.py."""
    pat = r"(?<![\w.-])" + re.escape(name) + r"(?![\w-])(?!\.[\w-])"
    return re.search(pat, text) is not None


def undocumented(tools: list[str], docs_text: str) -> list[str]:
    return [t for t in tools if not named_in(docs_text, t)]


def check(tools: list[str], docs_text: str, allow: dict) -> list[str]:
    """Return failure lines; empty means the ratchet holds."""
    if not tools:
        return ["no tracked tools/*.py found: the enumeration is broken, not the docs"]
    if not docs_text.strip():
        return ["both docs are empty: nothing was read"]
    errs = []
    missing = undocumented(tools, docs_text)
    for t in missing:
        if t not in allow:
            errs.append(f"{t}: named in neither {DOCS[0]} nor {DOCS[1]}; add one line, "
                        f"or an allowlist entry with a reason")
    for t, why in allow.items():
        if not isinstance(why, str) or not why.strip():
            errs.append(f"{t}: allowlist entry has no reason")
        elif t not in tools:
            errs.append(f"{t}: allowlisted but no longer a tracked tool; remove the entry")
        elif t not in missing:
            errs.append(f"{t}: allowlisted but now documented; remove the entry")
    return errs


def _docs_text(root: Path) -> str:
    return "\n".join((root / d).read_text(encoding="utf-8") for d in DOCS)


# ---- fixtures -------------------------------------------------------------------------------

def test_named_in_is_bounded():
    assert named_in("see `foo.py` here", "foo.py")
    assert named_in("| `foo.py` | x |", "foo.py")
    assert not named_in("see `bar_foo.py`", "foo.py")
    assert not named_in("see `foo.pyc`", "foo.py")
    assert not named_in("see foo-x.py", "x.py")
    # Codex r1 F1: a suffixed sibling names another artifact, not the tool
    assert not named_in("historical: `foo.py-old`", "foo.py")
    assert not named_in("backup foo.py.bak kept", "foo.py")
    assert check(["foo.py"], "historical: `foo.py-old`", {})[0].startswith("foo.py:")
    # sentence punctuation after the name still names it
    assert named_in("run foo.py.", "foo.py") and named_in("foo.py, then bar", "foo.py")


def test_undocumented_tool_fails_and_documented_passes():
    assert check(["a.py", "b.py"], "`a.py` and `b.py`", {}) == []
    errs = check(["a.py", "b.py"], "`a.py` only", {})
    assert len(errs) == 1 and errs[0].startswith("b.py:")


def test_allowlist_needs_a_reason_and_only_shrinks():
    assert check(["a.py", "b.py"], "`a.py`", {"b.py": "library, no entry point"}) == []
    assert "no reason" in check(["a.py", "b.py"], "`a.py`", {"b.py": " "})[0]
    assert "no longer a tracked tool" in check(["a.py"], "`a.py`", {"gone.py": "r"})[0]
    assert "now documented" in check(["a.py"], "`a.py`", {"a.py": "r"})[0]


def test_empty_inputs_fail_loudly():
    assert check([], "`a.py`", {})[0].startswith("no tracked tools")
    assert check(["a.py"], "  \n", {})[0].startswith("both docs are empty")


def test_enumeration_is_tracked_files_only(tmp_path):
    root = tmp_path / "r"
    (root / "tools" / "sub").mkdir(parents=True)
    run = lambda *a: subprocess.run(["git", *a], cwd=root, check=True, capture_output=True)
    run("init", "-q")
    (root / ".gitignore").write_text("/tools/private.py\n")
    for p in ("tools/a.py", "tools/private.py", "tools/sub/deep.py"):
        (root / p).write_text("x = 1\n")
    run("add", ".")
    assert tracked_tools(root) == ["a.py"]


# ---- live ------------------------------------------------------------------------------------

def test_live_every_tracked_tool_is_documented_or_allowlisted():
    tools = tracked_tools(REPO)
    assert len(tools) > 100, f"only {len(tools)} tracked tools found; enumeration broken"
    allow = json.loads(ALLOWLIST.read_text(encoding="utf-8"))
    errs = check(tools, _docs_text(REPO), allow)
    assert not errs, "\n".join(errs)


# ---- callers ---------------------------------------------------------------------------------

@pytest.mark.parametrize("path, text, called", [
    ("tools/b.py", "import foo", True),
    ("tools/b.py", "run tools/foo.py now", True),
    (".claude/skills/x/SKILL.md", "`tools/foo.py`", True),
    ("CLAUDE.md", "foo.py", True),
    ("tools/b.py", "import foo_bar, my_foo", False),   # another name that holds this one
    ("tools/foo.py", "foo.py: usage", False),          # itself
    ("tools/x-allow.json", '{"foo.py": "why"}', False),
    ("tests/scripts/test_foo.py", "import foo", False),
    ("docs/tools-reference.md", "`foo.py`", False),
    ("tools/untracked.py", "import foo", False),
])
def test_what_counts_as_a_caller(tmp_path, path, text, called):
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "foo.py").write_text("x = 1\n")
    (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / path).write_text(text)
    (tmp_path / ".gitignore").write_text("untracked.py\n")
    for args in (["init", "-q"], ["add", "."]):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)
    assert without_caller(["foo.py"], caller_texts(tmp_path)) == ([] if called else ["foo.py"])


def test_a_hyphenated_script_name_is_matched_whole():
    assert without_caller(["do-it.sh"], {"tools/b.sh": "bash tools/do-it.sh"}) == []
    assert without_caller(["do-it.sh"], {"tools/b.sh": "re-do-it.sh do-it-all"}) == ["do-it.sh"]


def test_a_tool_without_a_caller_needs_a_reason_and_the_list_only_shrinks():
    none, one = {"tools/b.py": "x"}, {"tools/b.py": "import a"}
    assert "names it" in caller_errors(["a.py"], none, {})[0]
    assert caller_errors(["a.py"], none, {"a.py": "run by hand"}) == []
    assert "no reason" in caller_errors(["a.py"], none, {"a.py": OPEN})[0]
    assert "has a caller now" in caller_errors(["a.py"], one, {"a.py": "run by hand"})[0]
    assert "no longer a tracked" in caller_errors(["a.py"], one, {"gone.py": "r"})[0]


def test_live_every_tracked_tool_has_a_caller_or_a_reason():
    tools = [t for t in tracked_tools(REPO, "tools/*.py", "tools/*.sh")
             if not t.startswith("check_")]
    assert len(tools) > 100 and "backup-data.sh" in tools, "enumeration broken"
    errs = caller_errors(tools, caller_texts(REPO), NO_CALLER)
    assert not errs, "\n".join(errs)
