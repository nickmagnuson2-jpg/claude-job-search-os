"""Every tracked tools/*.py and tools/*.sh has a caller, or a written reason in NO_CALLER.

Why: two tools landed on 2026-12-23 that nothing told anyone to run. A caller is a mention of the
name as a whole word in another tracked file under CALLER_PATHS. A one-word name (`closeout`) is
also an ordinary word, so there only the file name or an import counts. This reads mentions, not
runs: a comment that names a tool counts. Hooks are left out: the live test in
test_check_hook_warn_tier.py already fails on a hook that is not wired and has no reason. The
list keeps no stale entry (one for a tool that is gone or now has a caller fails); a new tool
nothing calls needs a new entry with a reason. docs/ is not a caller path: every tool has a row
there.

Its own file, not part of test_tools_documented.py: land_branch.py runs main's copy of that file
on a branch's merged tree. There, main's NO_CALLER would refuse a branch that corrects the list.
"""
import re
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
CALLER_PATHS = ("tools", ".claude", "framework", "CLAUDE.md")
OPEN = "no caller found, open: "
NO_CALLER = {
    "calibration_review.py": "run by hand: the user fills its worksheet with outcome labels, then applies it",
    "closeout.py": OPEN + "removes a finished worktree (owner ruling, 2026-12-20); only docs/ names it",
    "coaching_metrics.py": "the probe command of a workstream file, which git ignores",
    "convert_pdfs.py": OPEN + "docs/usage.md gives the command; no skill or job runs it",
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


def tracked_tools(root: Path) -> list[str]:
    out = subprocess.run(["git", "ls-files", "tools/*.py", "tools/*.sh"], cwd=root, check=True,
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

    def named(tool: str, p: str) -> bool:
        stem = Path(tool).stem
        if "-" in stem:
            return bool(re.search(rf"(?<![\w-]){re.escape(stem)}(?![\w-])", texts[p]))
        if stem not in words[p]:
            return False
        return "_" in stem or bool(re.search(
            rf"(?<![\w-]){re.escape(tool)}\b|^\s*(?:(?:from|import)\s+(?:tools\.)?"
            rf"|from\s+tools\s+import\s.*\b){stem}\b", texts[p], re.M))

    return [t for t in tools if not any(named(t, p) for p in texts if p != f"tools/{t}")]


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


@pytest.mark.parametrize("path, text, called", [
    ("tools/b.py", "import foo", True),
    ("tools/b.py", "run tools/foo.py now", True),
    (".claude/skills/x/SKILL.md", "`tools/foo.py`", True),
    ("CLAUDE.md", "foo.py", True),
    ("tools/b.py", "import foo_bar, my_foo", False),   # another name that holds this one
    ("tools/b.py", "ap.add_argument('--foo')  # a foo build", False),   # an ordinary word
    ("tools/b.py", "from tools.foo import x", True),
    ("tools/b.py", "    import tools.foo", True),
    ("tools/b.py", "from tools import bar, foo", True),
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


def test_a_new_tool_nothing_calls_fails_by_name(tmp_path):
    (tmp_path / "tools" / "sub").mkdir(parents=True)
    for path, text in {"tools/orphan.py": "x = 1\n", "tools/used.py": "x = 1\n",
                       "tools/run.sh": "python3 tools/used.py\n", "tools/sub/deep.py": "x = 1\n",
                       "CLAUDE.md": "bash tools/run.sh\n"}.items():
        (tmp_path / path).write_text(text)
    for args in (["init", "-q"], ["add", "."]):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)
    tools = tracked_tools(tmp_path)
    assert tools == ["orphan.py", "run.sh", "used.py"]
    [err] = caller_errors(tools, caller_texts(tmp_path), {})
    assert err.startswith("orphan.py: no tracked file under")


def test_live_every_tracked_tool_has_a_caller_or_a_reason():
    tools = [t for t in tracked_tools(REPO)
             if not t.startswith("check_")]
    assert len(tools) > 100 and "backup-data.sh" in tools, "enumeration broken"
    errs = caller_errors(tools, caller_texts(REPO), NO_CALLER)
    assert not errs, "\n".join(errs)
