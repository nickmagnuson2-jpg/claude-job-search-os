"""tools/new_guard.py: scaffold a user's own hook, and replay a hook over past transcripts.

Every case writes under tmp_path. The repo's tools/ and .claude/settings.json are never
written: a test pins that scaffold leaves settings.json byte-identical, and the refusal
tests pin that --out inside tools/ or .claude/ is refused before anything is written.
"""
import datetime as dt
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "tools" / "new_guard.py"
SETTINGS = REPO / ".claude" / "settings.json"

CONTENT_ARGS = [
    "--name", "no_i_read_how", "--kind", "content",
    "--pattern", r"\bI\s+read\s+how\b",
    "--message", "Say what you read and why it matters.",
    "--block", "I read how your team rebuilt onboarding.",
    "--block", "Hi Sam, i read how you did it.",
    "--allow", "I read your post on onboarding.",
    "--why", "Corrected twice in drafts (lessons.md).",
]


def _tool(*args, cwd=None):
    r = subprocess.run([sys.executable, str(TOOL), *map(str, args)], capture_output=True,
                       text=True, cwd=cwd or REPO, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    try:
        out = json.loads(r.stdout)
    except json.JSONDecodeError:
        out = {"raw": r.stdout}
    return r.returncode, out, r.stderr


def _hook(path, payload):
    r = subprocess.run([sys.executable, str(path)], input=json.dumps(payload),
                       capture_output=True, text=True,
                       env={**os.environ, "PYTHONPATH": str(REPO / "tools")})
    return r.returncode, r.stderr


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


def _stage_meta(out, *modules):
    """Stage, at their repo paths under `out`, the two repo edits a new hook needs to pass
    new_guard's staging check: a docs/hooks.md row per module, and each module that
    imports hook_runtime added to the shared-module test's TOOLS list."""
    (out / "docs").mkdir(parents=True, exist_ok=True)
    rows = "".join(f"\n- `{m}.py`: placeholder row staged by a test.\n" for m in modules)
    (out / "docs" / "hooks.md").write_text(
        (REPO / "docs" / "hooks.md").read_text(encoding="utf-8") + rows, encoding="utf-8")
    shared = "tests/scripts/test_shared_module_package_import.py"
    (out / "tests" / "scripts").mkdir(parents=True, exist_ok=True)
    listed = "".join(f'    "{m}",\n' for m in modules if m.startswith("check_"))
    (out / shared).write_text((REPO / shared).read_text(encoding="utf-8").replace(
        "TOOLS = (\n", "TOOLS = (\n" + listed, 1), encoding="utf-8")


def _scaffold(*args):
    """scaffold, with the repo edits the staging check needs staged into --out first."""
    a = [str(x) for x in args]
    _stage_meta(Path(a[a.index("--out") + 1]), "check_" + a[a.index("--name") + 1])
    return _tool("scaffold", *args)


# --- staging check (Nick, Q80 option A, 2026-12-03) ------------------------------------
# On 2026-12-02 a staged hook passed its own tests and got an INSTALL.md, then failed three
# repo-wide tests at suite time, after install: an unclassified import, no TOOLS row, no
# docs row. new_guard now runs those three against the staged tree before INSTALL.md.

STAGE_NODES = (
    "tests/scripts/test_check_guard_edit_approval.py::"
    "test_every_tools_module_a_guard_imports_is_classified",
    "tests/scripts/test_shared_module_package_import.py::test_every_shared_module_user_is_listed",
    "tests/scripts/test_tools_documented.py::"
    "test_live_every_tracked_tool_is_documented_or_allowlisted",
)


def _stage_unclassified_import(out):
    """A staged hook_runtime.py that imports a new, unclassified tools module. Only the
    staged tree has it, so a check run against the live tree would pass."""
    (out / "tools").mkdir(parents=True, exist_ok=True)
    (out / "tools" / "hook_runtime.py").write_text(
        (REPO / "tools" / "hook_runtime.py").read_text(encoding="utf-8")
        + "\nimport placeholder_helper  # noqa: E402,F401\n", encoding="utf-8")
    (out / "tools" / "placeholder_helper.py").write_text("VALUE = 1\n", encoding="utf-8")


def test_the_staging_check_names_the_three_repo_tests():
    assert _import_tool().STAGE_TESTS == STAGE_NODES
    for node in STAGE_NODES:
        path, name = node.split("::")
        assert f"def {name}(" in (REPO / path).read_text(encoding="utf-8"), node


def test_scaffold_refuses_a_hook_whose_imports_reach_an_unclassified_module(tmp_path):
    out = tmp_path / "stage"
    _stage_meta(out, "check_no_i_read_how", "placeholder_helper")
    _stage_unclassified_import(out)
    code, res, err = _tool("scaffold", *CONTENT_ARGS, "--out", out)
    assert code == 1 and res.get("status") == "refused", (res, err)
    joined = "\n".join(res["reasons"])
    assert STAGE_NODES[0] in joined and "placeholder_helper" in joined, joined
    assert STAGE_NODES[1] not in joined and STAGE_NODES[2] not in joined, joined
    assert res["staging"]["failed"] == [STAGE_NODES[0]], res["staging"]
    assert not (out / "INSTALL.md").exists()
    assert not (out / "settings-fragment.json").exists()
    assert not (out / "check_no_i_read_how.py").exists(), "a refused scaffold can be re-run"


def test_scaffold_refuses_a_hook_with_no_docs_row_and_no_tools_row(tmp_path):
    out = tmp_path / "stage"
    code, res, err = _tool("scaffold", *CONTENT_ARGS, "--out", out)
    assert code == 1 and res.get("status") == "refused", (res, err)
    assert res["staging"]["failed"] == [STAGE_NODES[1], STAGE_NODES[2]], res["staging"]
    joined = "\n".join(res["reasons"])
    assert "check_no_i_read_how.py" in joined and "docs/hooks.md" in joined, joined
    assert not (out / "INSTALL.md").exists()


def test_a_clean_staged_hook_still_gets_install_md(tmp_path):
    out = tmp_path / "stage"
    code, res, err = _scaffold(*CONTENT_ARGS, "--out", out)
    assert code == 0, (res, err)
    assert res["staging"]["status"] == "passed" and res["staging"]["failed"] == [], res
    install = (out / "INSTALL.md").read_text()
    assert f"cp {out}/docs/hooks.md docs/hooks.md" in install, install
    assert "test_shared_module_package_import.py" in install


def _hand_staged(tmp_path, meta):
    staged = tmp_path / "hand"
    staged.mkdir()
    (staged / "check_placeholder_gate.py").write_text(
        "import sys\nfrom hook_runtime import read_payload  # noqa: F401\n"
        "import placeholder_helper  # noqa: F401\nsys.exit(0)\n", encoding="utf-8")
    (staged / "tools").mkdir()
    (staged / "tools" / "placeholder_helper.py").write_text("VALUE = 1\n", encoding="utf-8")
    (staged / "notes.txt").write_text("not a repo file\n", encoding="utf-8")
    if meta:
        _stage_meta(staged, "check_placeholder_gate", "placeholder_helper")
        cga = "tools/check_guard_edit_approval.py"
        (staged / "tools" / "check_guard_edit_approval.py").write_text(
            (REPO / cga).read_text(encoding="utf-8").replace(
                "NOT_HOOK_LIBRARIES = {\n",
                'NOT_HOOK_LIBRARIES = {\n    "placeholder_helper": "test placeholder",\n', 1),
            encoding="utf-8")
    return staged


def test_stage_check_refuses_a_hand_staged_hook_on_all_three(tmp_path):
    staged = _hand_staged(tmp_path, meta=False)
    code, res, err = _tool("stage-check", "--staged-dir", staged)
    assert code == 1 and res.get("status") == "refused", (res, err)
    assert res["staging"]["failed"] == list(STAGE_NODES), res["staging"]
    assert not (staged / "INSTALL.md").exists()


def test_stage_check_passes_once_the_repo_edits_are_staged(tmp_path):
    staged = _hand_staged(tmp_path, meta=True)
    code, res, err = _tool("stage-check", "--staged-dir", staged)
    assert code == 0 and res["status"] == "passed", (res, err)
    placed = dict(res["overlaid"])
    assert placed["check_placeholder_gate.py"] == "tools/check_placeholder_gate.py"
    assert placed["tools/check_guard_edit_approval.py"] == "tools/check_guard_edit_approval.py"
    assert "notes.txt" not in placed


# --- scaffold --------------------------------------------------------------------------

def test_scaffold_runs_red_then_green_and_writes_four_files(tmp_path):
    before = _sha(SETTINGS)
    out = tmp_path / "stage"
    code, res, err = _scaffold(*CONTENT_ARGS, "--out", out)
    assert code == 0, (res, err)
    assert res["red"]["passed"] == 0 and res["red"]["failed"] >= 3, res["red"]
    assert res["green"]["failed"] == 0 and res["green"]["passed"] == 4, res["green"]
    assert sorted(p.name for p in out.iterdir() if p.is_file()) == [
        "INSTALL.md", "check_no_i_read_how.py", "settings-fragment.json",
        "test_check_no_i_read_how.py"]
    assert _sha(SETTINGS) == before, "scaffold must never write .claude/settings.json"
    assert not (out / "settings.json").exists()


def test_the_scaffolded_content_hook_blocks_and_allows(tmp_path):
    out = tmp_path / "stage"
    assert _scaffold(*CONTENT_ARGS, "--out", out)[0] == 0
    hook = out / "check_no_i_read_how.py"
    code, err = _hook(hook, {"tool_name": "Write", "tool_input": {
        "file_path": "output/a.md", "content": "Hello.\nI read how you scaled."}})
    assert code == 2 and "BLOCKED (check_no_i_read_how)" in err and "Say what you read" in err
    assert _hook(hook, {"tool_name": "Edit", "tool_input": {
        "file_path": "output/a.md", "old_string": "I read how", "new_string": "I saw"}})[0] == 0
    assert _hook(hook, {"tool_name": "MultiEdit", "tool_input": {"file_path": "output/a.md",
        "edits": [{"new_string": "ok"}, {"new_string": "I read how"}]}})[0] == 2
    assert _hook(hook, {"tool_name": "Write", "tool_input": {
        "file_path": "tests/fixtures/a.md", "content": "I read how"}})[0] == 0
    assert _hook(hook, {"tool_name": "Bash", "tool_input": {"command": "echo I read how"}})[0] == 0


def test_path_scope_limits_a_content_hook(tmp_path):
    out = tmp_path / "stage"
    assert _scaffold(*CONTENT_ARGS, "--path-scope", r"(?:^|/)output/",
                 "--sample-path", "output/sample.md", "--out", out)[0] == 0
    hook = out / "check_no_i_read_how.py"
    payload = {"file_path": "notes/a.md", "content": "I read how"}
    assert _hook(hook, {"tool_name": "Write", "tool_input": payload})[0] == 0
    payload["file_path"] = "output/x/a.md"
    assert _hook(hook, {"tool_name": "Write", "tool_input": payload})[0] == 2


def test_scaffold_a_command_hook_ignores_quoted_text(tmp_path):
    out = tmp_path / "stage"
    code, res, err = _scaffold("--name", "no_force_push", "--kind", "command",
                           "--pattern", r"git\s+push\s+(?:-f|--force)\b",
                           "--message", "Never force-push.",
                           "--block", "git push --force origin main",
                           "--block", "cd x && git push -f",
                           "--allow", "git push origin main", "--out", out)
    assert code == 0, (res, err)
    hook = out / "check_no_force_push.py"
    assert _hook(hook, {"tool_name": "Bash", "tool_input": {
        "command": 'git commit -m "never git push --force"'}})[0] == 0
    assert _hook(hook, {"tool_name": "Bash", "tool_input": {"command": "git push --force"}})[0] == 2
    frag = json.loads((out / "settings-fragment.json").read_text())
    assert frag["hooks"]["PreToolUse"][0]["matcher"] == "Bash"


def test_settings_fragment_and_install_name_the_real_paths(tmp_path):
    out = tmp_path / "stage"
    assert _scaffold(*CONTENT_ARGS, "--out", out)[0] == 0
    entry = json.loads((out / "settings-fragment.json").read_text())["hooks"]["PreToolUse"][0]
    assert entry["matcher"] == "Write|Edit|MultiEdit"
    assert entry["hooks"] == [{"type": "command", "command":
        "PYTHONIOENCODING=utf-8 python3 $CLAUDE_PROJECT_DIR/tools/check_no_i_read_how.py"}]
    install = (out / "INSTALL.md").read_text()
    for text in ("tools/check_no_i_read_how.py", "tests/scripts/test_check_no_i_read_how.py",
                 "new_guard.py replay", "settings-fragment.json", "Corrected twice"):
        assert text in install, text


def test_the_scaffolded_test_finds_the_hook_once_installed(tmp_path):
    """After install the test lives in tests/scripts/ and the hook in tools/."""
    out = tmp_path / "stage"
    assert _scaffold(*CONTENT_ARGS, "--out", out)[0] == 0
    clone = tmp_path / "clone"
    (clone / "tools").mkdir(parents=True)
    (clone / "tests" / "scripts").mkdir(parents=True)
    for f in ("hook_runtime.py",):
        (clone / "tools" / f).write_bytes((REPO / "tools" / f).read_bytes())
    (clone / "tools" / "check_no_i_read_how.py").write_bytes(
        (out / "check_no_i_read_how.py").read_bytes())
    test = clone / "tests" / "scripts" / "test_check_no_i_read_how.py"
    test.write_bytes((out / "test_check_no_i_read_how.py").read_bytes())
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(test)],
                       capture_output=True, text=True, cwd=clone)
    assert r.returncode == 0 and "4 passed" in r.stdout, r.stdout


@pytest.mark.parametrize("override,reason", [
    (["--name", "Bad-Name"], "lower_snake_case"),
    (["--kind", "sideways"], "--kind must be"),
    (["--pattern", "foo("], "does not compile"),
    (["--pattern", "x?"], "matches empty text"),
    (["--message", " "], "--message is empty"),
    (["--block", "nothing relevant"], "--block example the pattern misses"),
    (["--allow", "I read how it went"], "--allow example the pattern hits"),
    (["--path-scope", "("], "--path-scope does not compile"),
])
def test_scaffold_refuses_bad_input_and_writes_nothing(tmp_path, override, reason):
    args = list(CONTENT_ARGS)
    if override[0] in ("--block", "--allow", "--path-scope"):
        args += override
    else:
        i = args.index(override[0])
        args[i + 1] = override[1]
    out = tmp_path / "stage"
    code, res, _ = _tool("scaffold", *args, "--out", out)
    assert code == 1 and res["status"] == "refused", res
    assert any(reason in r for r in res["reasons"]), res
    assert not out.exists()


@pytest.mark.parametrize("inside", ["tools/new-hook", ".claude/hooks", "tools"])
def test_scaffold_refuses_an_out_dir_inside_tools_or_claude(inside):
    target = REPO / inside
    existed = target.exists()
    code, res, _ = _tool("scaffold", *CONTENT_ARGS, "--out", target)
    assert code == 1 and "you install it" in res["reasons"][0], res
    assert target.exists() == existed
    assert not (REPO / "tools" / "check_no_i_read_how.py").exists()


def test_scaffold_never_overwrites(tmp_path):
    out = tmp_path / "stage"
    out.mkdir()
    (out / "INSTALL.md").write_text("mine")
    code, res, _ = _tool("scaffold", *CONTENT_ARGS, "--out", out)
    assert code == 1 and "already exists" in res["reasons"][0]
    assert (out / "INSTALL.md").read_text() == "mine"
    assert not (out / "check_no_i_read_how.py").exists()


def test_scaffold_needs_both_kinds_of_example(tmp_path):
    args = [a for a in CONTENT_ARGS]
    i = args.index("--allow")
    del args[i:i + 2]
    code, res, _ = _tool("scaffold", *args, "--out", tmp_path / "s")
    assert code == 1 and any("at least one --block and one --allow" in r for r in res["reasons"])


# --- replay ----------------------------------------------------------------------------

def _transcript(folder, entries):
    folder.mkdir(parents=True, exist_ok=True)
    lines = []
    for stamp, name, tool_input in entries:
        lines.append(json.dumps({"type": "assistant", "timestamp": stamp, "message": {
            "content": [{"type": "text", "text": "x"},
                        {"type": "tool_use", "name": name, "input": tool_input}]}}))
    lines.append("not json at all")
    (folder / "s1.jsonl").write_text("\n".join(lines) + "\n")


NOW = "2026-11-29T12:00:00Z"
CONTROL = json.dumps({"tool_name": "Write", "tool_input": {"file_path": "output/c.md",
                                                           "content": "I read how"}})


@pytest.fixture
def scaffolded(tmp_path):
    out = tmp_path / "stage"
    assert _scaffold(*CONTENT_ARGS, "--out", out)[0] == 0
    return out / "check_no_i_read_how.py"


def _replay(tmp_path, hook, *extra):
    return _tool("replay", "--hook", hook, "--transcripts", tmp_path / "tx", "--tools",
                 "Write,Edit,MultiEdit", "--control", CONTROL, "--out", tmp_path / "r.json", *extra)


def test_replay_counts_blocks_over_distinct_recent_calls(tmp_path, scaffolded):
    # The 30-day window counts from the real clock, so the recent calls do too: fixed dates
    # left the window on 2026-12-28 and failed this test on every branch.
    recent = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    _transcript(tmp_path / "tx", [
        (recent, "Write", {"file_path": "output/a.md", "content": "I read how"}),
        (recent, "Write", {"file_path": "output/a.md", "content": "I read how"}),
        (recent, "Write", {"file_path": "output/b.md", "content": "fine"}),
        (recent, "Bash", {"command": "echo I read how"}),
        ("2020-01-01T00:00:00Z", "Write", {"file_path": "output/old.md", "content": "I read how"}),
    ])
    code, res, err = _replay(tmp_path, scaffolded, "--days", "100000")
    assert code == 0, (res, err)
    assert (res["eligible"], res["processed"], res["blocked"]) == (3, 3, 2), res
    code, res, _ = _replay(tmp_path, scaffolded, "--days", "30")
    assert (res["eligible"], res["blocked"]) == (2, 1), res  # without the 2020 call
    assert all(s["file_path"] != "output/old.md" for s in res["blocked_sample"])
    assert json.loads((tmp_path / "r.json").read_text())["blocked"] == res["blocked"]


def test_replay_compares_against_an_old_hook(tmp_path, scaffolded):
    old = tmp_path / "old_hook.py"
    old.write_text("import sys\nsys.stdin.read()\nsys.exit(2)\n")
    _transcript(tmp_path / "tx", [
        ("2026-11-28T10:00:00Z", "Write", {"file_path": "output/a.md", "content": "I read how"}),
        ("2026-11-28T10:02:00Z", "Write", {"file_path": "output/b.md", "content": "fine"}),
    ])
    code, res, _ = _replay(tmp_path, scaffolded, "--old", old, "--days", "100000")
    assert code == 0
    assert (res["blocked"], res["blocked_old"], res["newly_blocked"], res["newly_allowed"]) == (1, 2, 0, 1)
    assert res["control"] == {"new": 2, "old": 2}
    assert res["newly_allowed_sample"][0]["file_path"] == "output/b.md"


def test_replay_stops_when_the_control_does_not_block(tmp_path):
    never = tmp_path / "never.py"
    never.write_text("import sys\nsys.stdin.read()\nsys.exit(0)\n")
    _transcript(tmp_path / "tx", [("2026-11-28T10:00:00Z", "Write",
                                   {"file_path": "output/a.md", "content": "x"})])
    code, res, _ = _replay(tmp_path, never)
    assert code == 1 and "control did not block" in res["reasons"][0], res
    assert not (tmp_path / "r.json").exists()


def test_replay_reports_its_cap(tmp_path, scaffolded):
    _transcript(tmp_path / "tx", [
        (f"2026-11-28T10:0{i}:00Z", "Write", {"file_path": f"output/{i}.md", "content": "x"})
        for i in range(5)])
    code, res, _ = _replay(tmp_path, scaffolded, "--limit", "2", "--days", "100000")
    assert code == 0 and (res["eligible"], res["processed"], res["capped"]) == (5, 2, True)


def test_replay_staged_dir_overlays_the_staged_hook(tmp_path, scaffolded):
    tools = tmp_path / "repo" / "tools"
    tools.mkdir(parents=True)
    (tools / "hook_runtime.py").write_bytes((REPO / "tools" / "hook_runtime.py").read_bytes())
    (tools / "check_no_i_read_how.py").write_text("import sys\nsys.stdin.read()\nsys.exit(0)\n")
    _transcript(tmp_path / "tx", [("2026-11-28T10:00:00Z", "Write",
                                   {"file_path": "output/a.md", "content": "I read how"})])
    code, res, _ = _replay(tmp_path, tools / "check_no_i_read_how.py",
                           "--staged-dir", scaffolded.parent, "--days", "100000")
    assert code == 0 and res["blocked"] == 1, res
    assert (tools / "check_no_i_read_how.py").read_text().endswith("sys.exit(0)\n")


@pytest.mark.parametrize("extra,reason", [
    (["--control", "{not json"], "--control is not JSON"),
])
def test_replay_usage_errors(tmp_path, scaffolded, extra, reason):
    (tmp_path / "tx").mkdir()
    code, res, _ = _tool("replay", "--hook", scaffolded, "--transcripts", tmp_path / "tx",
                         "--tools", "Write", "--out", tmp_path / "r.json", *extra)
    assert code == 2 and reason in res["reasons"][0], res


def test_replay_refuses_a_missing_transcripts_folder(tmp_path, scaffolded):
    code, res, _ = _tool("replay", "--hook", scaffolded, "--transcripts", tmp_path / "nope",
                         "--tools", "Write", "--control", CONTROL, "--out", tmp_path / "r.json")
    assert code == 2 and "not a folder" in res["reasons"][0]


def test_the_skill_names_only_flags_the_tool_accepts():
    skill = (REPO / ".claude" / "skills" / "new-guard" / "SKILL.md").read_text()
    for sub in ("scaffold", "replay"):
        assert f"tools/new_guard.py {sub}" in skill, sub
        r = subprocess.run([sys.executable, str(TOOL), sub, "--help"], capture_output=True, text=True)
        accepted = set(__import__("re").findall(r"--[a-z-]+", r.stdout))
        block = skill.split(f"tools/new_guard.py {sub}", 1)[1].split("```", 1)[0]
        used = set(__import__("re").findall(r"--[a-z-]+", block))
        assert used <= accepted, used - accepted
    assert "user_phrases_write.py add" in skill and "settings-fragment.json" in skill


# --- round-1 review fixes (Fable 1.F4, 1.F8, 1.F12, 1.F13) ----------------------------

def test_path_scope_with_a_matching_sample_path_scaffolds(tmp_path):
    """1.F4: the sample path was fixed at output/sample.md, so any other scope failed green."""
    out = tmp_path / "stage"
    code, res, err = _scaffold(*CONTENT_ARGS, "--path-scope", r"(?:^|/)data/people/",
                           "--sample-path", "data/people/sam.md", "--out", out)
    assert code == 0, (res, err)
    assert res["green"]["failed"] == 0
    assert "data/people/sam.md" in (out / "INSTALL.md").read_text()
    assert "data/people/sam.md" in (out / "test_check_no_i_read_how.py").read_text()


def test_a_sample_path_outside_the_path_scope_is_refused(tmp_path):
    out = tmp_path / "stage"
    code, res, _ = _tool("scaffold", *CONTENT_ARGS, "--path-scope", r"(?:^|/)data/people/",
                         "--out", out)
    assert code == 1 and any("--sample-path" in r for r in res["reasons"]), res
    assert not out.exists()


def test_install_step_names_what_a_command_hook_blocks(tmp_path):
    """1.F12: a command hook blocks a command, not a write."""
    out = tmp_path / "cmd"
    assert _scaffold("--name", "no_force_push", "--kind", "command",
                 "--pattern", r"git\s+push\s+--force\b", "--message", "No.",
                 "--block", "git push --force", "--allow", "git push", "--out", out)[0] == 0
    text = (out / "INSTALL.md").read_text()
    assert "The command should be blocked" in text and "The write should be blocked" not in text
    out2 = tmp_path / "content"
    assert _scaffold(*CONTENT_ARGS, "--out", out2)[0] == 0
    assert "The write should be blocked" in (out2 / "INSTALL.md").read_text()


def _import_tool():
    import importlib.util
    spec = importlib.util.spec_from_file_location("new_guard_t", TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_staged_tree_copies_only_tracked_files(tmp_path):
    """1.F8: gitignored tokens, credentials and ledgers must never be copied."""
    src = tmp_path / "repo"
    (src / "tools").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(src)], check=True)
    (src / "tools" / "check_x.py").write_text("print(1)\n")
    (src / "tools" / "table.txt").write_text("a\tall\tb\n")
    subprocess.run(["git", "-C", str(src), "add", "tools"], check=True)
    (src / "tools" / "gmail_token.json").write_text("{}")
    (src / "tools" / ".pii-denylist.txt").write_text("secret")
    staged = tmp_path / "staged"
    staged.mkdir()
    (staged / "check_x.py").write_text("print(2)\n")
    ng = _import_tool()
    hook = ng._staged_tree(src / "tools" / "check_x.py", staged)
    try:
        names = sorted(p.name for p in hook.parent.iterdir())
        assert names == ["check_x.py", "table.txt"], names
        assert hook.read_text() == "print(2)\n"
    finally:
        ng._remove_staged_tree(hook)
    assert not hook.parent.parent.exists()


def test_replay_removes_its_staged_tree(tmp_path, scaffolded, monkeypatch):
    ng = _import_tool()
    made = []
    real = ng._staged_tree
    monkeypatch.setattr(ng, "_staged_tree", lambda h, d: made.append(real(h, d)) or made[-1])
    _transcript(tmp_path / "tx", [("2026-11-28T10:00:00Z", "Write",
                                   {"file_path": "output/a.md", "content": "I read how"})])
    with pytest.raises(ng.Refused):  # hook_runtime.py cannot block: the control refuses
        ng.replay(ng.TOOLS / "hook_runtime.py", tmp_path / "tx", {"Write"},
                  json.loads(CONTROL), tmp_path / "r.json", staged_dir=None, days=None)
    assert made == []
    hook_tools = tmp_path / "repo2" / "tools"
    hook_tools.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(hook_tools.parent)], check=True)
    (hook_tools / "check_no_i_read_how.py").write_text("import sys\nsys.exit(0)\n")
    subprocess.run(["git", "-C", str(hook_tools.parent), "add", "tools"], check=True)
    ng.replay(hook_tools / "check_no_i_read_how.py", tmp_path / "tx", {"Write"},
              json.loads(CONTROL), tmp_path / "r2.json", staged_dir=scaffolded.parent, days=None)
    assert len(made) == 1 and not made[0].parent.parent.exists()


def test_a_hook_that_hangs_is_an_error_row_not_a_traceback(tmp_path, scaffolded, monkeypatch):
    """1.F13: a timeout is reported in the JSON as an error, never raised."""
    ng = _import_tool()
    monkeypatch.setattr(ng, "HOOK_TIMEOUT", 1)
    hang = tmp_path / "hang.py"
    hang.write_text("import json,sys,time\nd=json.load(sys.stdin)\n"
                    "sys.exit(2) if 'I read how' in json.dumps(d) else time.sleep(5)\n")
    _transcript(tmp_path / "tx", [("2026-11-28T10:00:00Z", "Write",
                                   {"file_path": "output/a.md", "content": "fine"})])
    report = ng.replay(hang, tmp_path / "tx", {"Write"}, json.loads(CONTROL), tmp_path / "r.json",
                       days=None)
    assert report["errors"] == 1 and report["timeouts"] == 1, report


def test_outside_git_only_visible_py_and_txt_files_are_copied(tmp_path):
    src = tmp_path / "loose"
    src.mkdir()
    for name in ("a.py", "t.txt", "gmail_token.json", ".pii-denylist.txt", ".ledger.jsonl"):
        (src / name).write_text("x")
    ng = _import_tool()
    copied = ng.copy_tracked_tools(src, tmp_path / "dest")
    assert copied == ["a.py", "t.txt"]
    assert sorted(p.name for p in (tmp_path / "dest").iterdir()) == ["a.py", "t.txt"]


# --- mutation job 2 survivors (output/analysis/112926-mutation-s7-new_guard-ad5861f6) -----

def test_refused_joins_its_reasons_as_its_message():
    assert str(_import_tool().Refused(["first", "second"])) == "first; second"


def test_a_bad_path_scope_with_a_sample_path_is_one_clean_refusal(tmp_path):
    code, res, err = _tool("scaffold", *CONTENT_ARGS, "--path-scope", "(",
                           "--sample-path", "output/x.md", "--out", tmp_path / "s")
    assert code == 1 and res.get("status") == "refused", (res, err)
    assert len(res["reasons"]) == 1 and "--path-scope does not compile" in res["reasons"][0]


def test_a_command_hook_ignores_path_scope_and_needs_no_sample_path(tmp_path):
    code, res, err = _scaffold("--name", "no_force_push", "--kind", "command",
                           "--pattern", r"git\s+push\s+--force\b", "--message", "No.",
                           "--block", "git push --force", "--allow", "git push",
                           "--path-scope", r"(?:^|/)output/", "--out", tmp_path / "s")
    assert code == 0, (res, err)


def test_a_sample_path_the_scope_does_not_match_is_refused(tmp_path):
    out = tmp_path / "s"
    code, res, _ = _tool("scaffold", *CONTENT_ARGS, "--path-scope", r"(?:^|/)data/people/",
                         "--sample-path", "output/x.md", "--out", out)
    assert code == 1
    assert res["reasons"] == ["--sample-path 'output/x.md' is outside --path-scope"], res
    assert not out.exists()


def test_scaffold_refuses_when_the_tests_pass_before_the_check_exists(tmp_path, monkeypatch):
    ng = _import_tool()
    monkeypatch.setattr(ng, "_run_tests", lambda f: {"exit": 0, "passed": 5, "failed": 0,
                                                     "summary": "5 passed"})
    with pytest.raises(ng.Refused) as exc:
        ng.scaffold("no_x", "content", r"\bxyz\b", "m", ["xyz"], ["abc"], tmp_path / "s")
    assert "red step" in exc.value.reasons[0]
    assert not (tmp_path / "s" / "check_no_x.py").exists()


def test_scaffold_refuses_when_the_tests_fail_with_the_check(tmp_path, monkeypatch):
    ng = _import_tool()
    runs = iter([{"exit": 1, "passed": 0, "failed": 4, "summary": "4 failed"},
                 {"exit": 1, "passed": 3, "failed": 1, "summary": "1 failed, 3 passed"}])
    monkeypatch.setattr(ng, "_run_tests", lambda f: next(runs))
    with pytest.raises(ng.Refused) as exc:
        ng.scaffold("no_x", "content", r"\bxyz\b", "m", ["xyz"], ["abc"], tmp_path / "s")
    assert "green step" in exc.value.reasons[0]
    assert not (tmp_path / "s" / "settings-fragment.json").exists()


def test_install_replay_step_names_the_hooks_own_tools(tmp_path):
    assert _scaffold(*CONTENT_ARGS, "--out", tmp_path / "c")[0] == 0
    assert "--tools Write,Edit,MultiEdit" in (tmp_path / "c" / "INSTALL.md").read_text()
    assert _scaffold("--name", "no_force_push", "--kind", "command",
                 "--pattern", r"git\s+push\s+--force\b", "--message", "No.",
                 "--block", "git push --force", "--allow", "git push",
                 "--out", tmp_path / "b")[0] == 0
    text = (tmp_path / "b" / "INSTALL.md").read_text()
    assert "--tools Bash" in text and "--tools Write" not in text


def test_calls_skip_unparseable_lines_and_non_tool_use_blocks(tmp_path):
    folder = tmp_path / "tx"
    folder.mkdir()
    good = {"type": "tool_use", "name": "Write", "input": {"file_path": "a.md", "content": "x"}}
    lines = [
        '{"broken json with "tool_use" inside',
        json.dumps({"message": {"content": [
            "a plain string block",
            {"type": "tool_result", "name": "Write", "input": {"file_path": "r.md", "content": "y"}},
            good]}}),
    ]
    (folder / "s.jsonl").write_text("\n".join(lines) + "\n")
    ng = _import_tool()
    import datetime as _dt
    calls = ng._calls(folder, None, {"Write"}, _dt.datetime.now(_dt.timezone.utc))
    assert calls == [{"tool_name": "Write", "tool_input": good["input"]}]


def test_tracked_copy_keeps_tracked_json_nested_files_and_skips_deleted_ones(tmp_path):
    src = tmp_path / "repo"
    (src / "tools" / "sub").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(src)], check=True)
    (src / "tools" / "allow.json").write_text("{}")
    (src / "tools" / "sub" / "x.py").write_text("y = 1\n")
    (src / "tools" / "gone.py").write_text("z = 1\n")
    subprocess.run(["git", "-C", str(src), "add", "tools"], check=True)
    (src / "tools" / "gone.py").unlink()
    ng = _import_tool()
    dest = tmp_path / "dest"
    ng.copy_tracked_tools(src / "tools", dest)
    got = sorted(str(p.relative_to(dest)) for p in dest.rglob("*") if p.is_file())
    assert got == ["allow.json", "sub/x.py"], got


def test_an_empty_source_still_makes_the_destination(tmp_path):
    (tmp_path / "empty").mkdir()
    _import_tool().copy_tracked_tools(tmp_path / "empty", tmp_path / "dest")
    assert (tmp_path / "dest").is_dir()


def test_remove_staged_tree_leaves_any_other_folder_alone(tmp_path):
    keep = tmp_path / "mine" / "tools" / "check_x.py"
    keep.parent.mkdir(parents=True)
    keep.write_text("x")
    _import_tool()._remove_staged_tree(keep)
    assert keep.exists()


def test_replay_without_old_reports_no_comparison(tmp_path, scaffolded):
    _transcript(tmp_path / "tx", [("2026-11-28T10:00:00Z", "Write",
                                   {"file_path": "output/a.md", "content": "I read how"})])
    code, res, _ = _replay(tmp_path, scaffolded, "--days", "100000")
    assert code == 0
    assert "newly_blocked" not in res and "blocked_old" not in res, res


def test_replay_counts_only_calls_the_new_hook_newly_blocks(tmp_path, scaffolded):
    never = tmp_path / "never.py"
    never.write_text("import sys\nsys.stdin.read()\nsys.exit(0)\n")
    _transcript(tmp_path / "tx", [
        ("2026-11-28T10:00:00Z", "Write", {"file_path": "output/a.md", "content": "I read how"}),
        ("2026-11-28T10:02:00Z", "Write", {"file_path": "output/b.md", "content": "fine"}),
    ])
    out = tmp_path / "deep" / "er" / "r.json"
    code, res, err = _tool("replay", "--hook", scaffolded, "--old", never, "--transcripts",
                           tmp_path / "tx", "--tools", "Write", "--control", CONTROL,
                           "--out", out, "--days", "100000")
    assert code == 0, (res, err)
    assert res["control"] == {"new": 2, "old": 0}
    assert (res["newly_blocked"], res["newly_allowed"]) == (1, 0), res
    # Which call, not only how many: a.md is blocked by the new hook only; b.md by neither.
    assert [s["file_path"] for s in res["newly_blocked_sample"]] == ["output/a.md"], res
    assert out.is_file()


def test_main_returns_zero_on_success(tmp_path, scaffolded, capsys):
    _transcript(tmp_path / "tx", [("2026-11-28T10:00:00Z", "Write",
                                   {"file_path": "output/a.md", "content": "fine"})])
    ng = _import_tool()
    code = ng.main(["replay", "--hook", str(scaffolded), "--transcripts", str(tmp_path / "tx"),
                    "--tools", "Write", "--control", CONTROL, "--out", str(tmp_path / "r.json"),
                    "--days", "100000", "--workers", "1"])
    assert code == 0 and json.loads(capsys.readouterr().out)["status"] == "replayed"


# --- gap 11: the back-propagation sweep runs at scaffold time ---------------------------
# CLAUDE.md (Self-Improvement Loop, Step 3) calls the backward sweep mandatory, yet
# audit_rule_violations.py had 0 executions in 60 days (wiring-gaps.md gap 11). The scaffold
# now prints the command and runs it, so every new guard reports the artifacts that already
# break its rule.

def _sweep_root(tmp_path):
    root = tmp_path / "corpus"
    (root / "docs").mkdir(parents=True)
    (root / "docs" / "old-draft.md").write_text(
        "line one\nI READ HOW your team shipped it.\nline three\n", encoding="utf-8")
    (root / "docs" / "clean.md").write_text("I read your post.\n", encoding="utf-8")
    (root / "memory" / "canonical-sidecar").mkdir(parents=True)
    (root / "memory" / "canonical-sidecar" / "copy.md").write_text(
        "I read how it went (a backup copy).\n", encoding="utf-8")
    return root


def test_scaffold_runs_the_back_propagation_sweep(tmp_path):
    out = tmp_path / "stage"
    code, res, err = _scaffold(*CONTENT_ARGS, "--out", out,
                           "--sweep-root", _sweep_root(tmp_path))
    assert code == 0, (res, err)
    bp = res["back_propagation"]
    assert bp["status"] == "ok", bp
    # Case-insensitive, like the hook: "I READ HOW" is a hit. The backup tree is excluded.
    assert bp["count"] == 1 and bp["file_list"] == ["docs/old-draft.md"], bp
    assert bp["violations"][0]["line"] == 2
    assert "audit_rule_violations.py" in bp["command"] and "--pattern" in bp["command"]
    assert "audit_rule_violations.py" in err and "1 hit" in err, err


def test_the_sweep_skips_the_staged_hook_itself(tmp_path):
    root = _sweep_root(tmp_path)
    out = root / "output" / "new-guard" / "no_i_read_how"
    code, res, err = _scaffold(*CONTENT_ARGS, "--out", out, "--sweep-root", root)
    assert code == 0, (res, err)
    assert res["back_propagation"]["file_list"] == ["docs/old-draft.md"], res


def test_a_clean_corpus_reports_zero_hits(tmp_path):
    root = tmp_path / "empty"
    (root / "docs").mkdir(parents=True)
    (root / "docs" / "a.md").write_text("nothing here\n", encoding="utf-8")
    code, res, err = _scaffold(*CONTENT_ARGS, "--out", tmp_path / "s",
                           "--sweep-root", root)
    assert code == 0, (res, err)
    assert res["back_propagation"]["count"] == 0
    assert res["back_propagation"]["files_scanned"] >= 1


def test_a_failed_sweep_is_reported_not_hidden(tmp_path, monkeypatch):
    sys.path.insert(0, str(REPO / "tools"))
    try:
        import new_guard as ng
    finally:
        sys.path.pop(0)

    class Done:
        returncode, stdout, stderr = 2, "not json", "boom"
    monkeypatch.setattr(ng.subprocess, "run", lambda *a, **k: Done())
    bp = ng.back_propagate(r"\bxyz\b", tmp_path, tmp_path / "out")
    assert bp["status"] == "error" and "boom" in bp["error"], bp


def test_the_default_sweep_root_is_the_repo():
    sys.path.insert(0, str(REPO / "tools"))
    try:
        import new_guard as ng
    finally:
        sys.path.pop(0)
    import inspect
    assert inspect.signature(ng.scaffold).parameters["sweep_root"].default == ng.REPO_ROOT


def test_scaffold_reports_a_failed_sweep_on_stderr(tmp_path, monkeypatch, capsys):
    """Mutation of wiring-1202 at b0e35f60: no test read scaffold's stderr report when the
    sweep fails (new_guard.py:386 IF_TRUE and :391 DROP_CALL survived). The failure must reach
    the person running the scaffold, not only the JSON."""
    ng = _import_tool()
    runs = iter([{"exit": 1, "passed": 0, "failed": 4, "summary": "4 failed"},
                 {"exit": 0, "passed": 4, "failed": 0, "summary": "4 passed"}])
    monkeypatch.setattr(ng, "_run_tests", lambda f: next(runs))
    monkeypatch.setattr(ng, "back_propagate", lambda *a, **k: {
        "status": "error", "command": "audit_rule_violations.py --pattern x",
        "error": "sweep exploded"})
    _stage_meta(tmp_path / "s", "check_no_x")
    res = ng.scaffold("no_x", "content", r"\bxyz\b", "m", ["xyz"], ["abc"], tmp_path / "s")
    err = capsys.readouterr().err
    assert res["back_propagation"]["status"] == "error"
    assert "back-propagation FAILED" in err and "sweep exploded" in err, err


def test_staged_tree_copies_the_test_helper_modules(tmp_path):
    """A STAGE_TESTS file that imports a tests/scripts/_*.py helper must find it in the staged
    tree. drain-1203's test_shared_module_package_import.py imports _repo_tools; without the
    helper every staging check errored and 29 test_new_guard tests failed on the merged chain
    (L1, 2026-12-03)."""
    src = tmp_path / "repo"
    (src / "tools").mkdir(parents=True)
    (src / "tests" / "scripts").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(src)], check=True)
    (src / "tools" / "check_x.py").write_text("print(1)\n")
    subprocess.run(["git", "-C", str(src), "add", "tools"], check=True)
    (src / "tests" / "scripts" / "_helper_mod.py").write_text("X = 1\n")
    (src / "tests" / "scripts" / "not_a_helper.py").write_text("Y = 1\n")
    subprocess.run(["git", "-C", str(src), "add", "tests"], check=True)
    # Codex 2400.F1: an untracked helper (a private file) is not copied.
    (src / "tests" / "scripts" / "_private_mod.py").write_text("SECRET = 1\n")
    staged = tmp_path / "staged"
    staged.mkdir()
    ng = _import_tool()
    hook = ng._staged_tree(src / "tools" / "check_x.py", staged)
    try:
        scripts = hook.parent.parent / "tests" / "scripts"
        assert (scripts / "_helper_mod.py").read_text() == "X = 1\n"
        assert not (scripts / "not_a_helper.py").exists()
        assert not (scripts / "_private_mod.py").exists()
    finally:
        ng._remove_staged_tree(hook)


def test_staged_tree_skips_a_staged_file_the_checkout_ignores(tmp_path):
    """Codex 2400.F2: a staged file at a gitignored repo path (a token, a ledger) is not
    overlaid into the temp tree; an ordinary staged hook still is."""
    src = tmp_path / "repo"
    (src / "tools").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(src)], check=True)
    (src / ".gitignore").write_text("tools/gmail_token.json\n")
    (src / "tools" / "check_x.py").write_text("print(1)\n")
    subprocess.run(["git", "-C", str(src), "add", "tools", ".gitignore"], check=True)
    staged = tmp_path / "staged"
    (staged / "tools").mkdir(parents=True)
    (staged / "check_x.py").write_text("print(2)\n")
    (staged / "tools" / "gmail_token.json").write_text("{}")
    ng = _import_tool()
    hook = ng._staged_tree(src / "tools" / "check_x.py", staged)
    try:
        assert hook.read_text() == "print(2)\n"
        assert not (hook.parent / "gmail_token.json").exists()
    finally:
        ng._remove_staged_tree(hook)


def test_a_hook_staged_under_an_ignored_folder_is_still_overlaid(tmp_path):
    """Fable 2404.F1: a hook staged in a gitignored folder (output/...) is the usual shape.
    Its checkout is that folder's parent, which ignores everything in it; the staged hook
    must still land in the temp tree, while an ignored token beside it does not."""
    src = tmp_path / "repo"
    (src / "tools").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(src)], check=True)
    (src / ".gitignore").write_text("output/\ntools/gmail_token.json\n")
    (src / "tools" / "check_x.py").write_text("print(1)\n")
    subprocess.run(["git", "-C", str(src), "add", "tools", ".gitignore"], check=True)
    stage = src / "output" / "stage"
    (stage / "tools").mkdir(parents=True)
    (stage / "check_x.py").write_text("print(2)\n")
    (stage / "tools" / "gmail_token.json").write_text("{}")
    ng = _import_tool()
    hook = ng._staged_tree(stage / "check_x.py", stage)
    try:
        assert hook.is_file() and hook.read_text() == "print(2)\n"
        assert not (hook.parent / "gmail_token.json").exists()
    finally:
        ng._remove_staged_tree(hook)


def test_a_staged_symlink_is_not_followed(tmp_path):
    """Codex 2401.F1 / 6.F1: a staged symlink to a private file is not copied into the tree."""
    src = tmp_path / "repo"
    (src / "tools").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(src)], check=True)
    (src / "tools" / "check_x.py").write_text("print(1)\n")
    subprocess.run(["git", "-C", str(src), "add", "tools"], check=True)
    secret = tmp_path / "secret.txt"
    secret.write_text("TOKEN")
    staged = tmp_path / "staged"
    (staged / "tools").mkdir(parents=True)
    (staged / "check_x.py").write_text("print(2)\n")
    (staged / "tools" / "notes.txt").symlink_to(secret)
    ng = _import_tool()
    hook = ng._staged_tree(src / "tools" / "check_x.py", staged)
    try:
        assert hook.read_text() == "print(2)\n"
        assert not (hook.parent / "notes.txt").exists()
    finally:
        ng._remove_staged_tree(hook)
