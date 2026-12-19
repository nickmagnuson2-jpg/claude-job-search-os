"""tests for check_design_page_write.py (PreToolUse, Write|Edit|MultiEdit|NotebookEdit|Bash).

The only-writer guard for design pages: DESIGN*.json and DESIGN*.md directly in an
output/<swarm>/<section id>-scratch/ folder are written only by tools/design_write.py.
Runs the real hook in a subprocess. Paths are invented.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[2] / "tools"
HOOK = TOOLS / "check_design_page_write.py"
PAGE = "output/swarm-x/s3-scratch/DESIGN-DP-x-S3-1.json"
MD = "output/swarm-x/s3-scratch/DESIGN-DP-x-S3-1.md"


def hook(payload: dict, cwd: str = "/work/repo", raw: str | None = None):
    payload.setdefault("cwd", cwd)
    env = {**os.environ, "PYTHONPATH": str(TOOLS), "PYTHONIOENCODING": "utf-8"}
    p = subprocess.run([sys.executable, str(HOOK)], input=raw if raw is not None
                       else json.dumps(payload), capture_output=True, text=True, env=env,
                       timeout=60)
    return p.returncode, p.stderr


def bash(command: str, cwd: str = "/work/repo"):
    return hook({"tool_name": "Bash", "tool_input": {"command": command}}, cwd)


def write(path: str, tool: str = "Write"):
    ti = {"file_path": path, "content": "{}"}
    if tool in ("Edit",):
        ti = {"file_path": path, "old_string": "a", "new_string": "b"}
    if tool == "MultiEdit":
        ti = {"file_path": path, "edits": [{"old_string": "a", "new_string": "b"}]}
    if tool == "NotebookEdit":
        ti = {"notebook_path": path, "new_source": "x"}
    return hook({"tool_name": tool, "tool_input": ti})


# ------------------------------------------------------------------ blocks

@pytest.mark.parametrize("path", [
    f"/work/repo/{PAGE}",
    f"/work/repo/{MD}",
    "/work/repo/output/swarm-x/l2-scratch/DESIGN-DP-x-L2-1.json",
    "/work/repo/output/swarm-x/org-scratch/DESIGN-DP-x-org-1.md",
    "/work/repo/output/swarm-x/org-b-scratch/DESIGN-DP-x-org-b-1.md",
    "/work/repo/output/swarm-x/s3-scratch/DESIGN.md",            # an old hand page: history
    "/work/repo/output/swarm-x/S27b-scratch/DESIGN-2.md",
    "/work/repo/output/swarm-x/s3-scratch/design.md",            # same file on a case-insensitive disk
    "/elsewhere/checkout/output/run-y/s1-scratch/DESIGN-DP-y-S1-4.json",
])
def test_write_to_a_design_page_blocks(path):
    code, err = write(path)
    assert code == 2, err
    assert "BLOCKED by check_design_page_write" in err
    assert "design_write.py" in err


@pytest.mark.parametrize("tool", ["Edit", "MultiEdit", "NotebookEdit"])
def test_every_editing_tool_blocks(tool):
    assert write(f"/work/repo/{MD}", tool)[0] == 2


def test_a_relative_file_path_resolves_against_cwd():
    assert hook({"tool_name": "Write", "tool_input": {"file_path": PAGE, "content": "{}"}})[0] == 2


@pytest.mark.parametrize("command", [
    f"echo x > {MD}",
    f"echo x >> {PAGE}",
    f"cat <<'EOF' > {PAGE}\n{{}}\nEOF",
    f"printf 'x' > /work/repo/{MD}",
    f"sed -i '' 's/a/b/' {MD}",
    f"tee {MD} < /tmp/x",
    f"cp /tmp/x.json {PAGE}",
    f"mv /tmp/x.md {MD}",
    f"python3 -c \"open('{PAGE}', 'w').write('{{}}')\"",
    f"python3 - <<'PY'\nfrom pathlib import Path\nPath('{MD}').write_text('x')\nPY",
    f"PYTHONIOENCODING=utf-8 python3 tools/frame_write.py set --frame {PAGE} --expect-version 1",
    f"cd output/swarm-x/s3-scratch && echo x > DESIGN-DP-x-S3-1.md",
    f"ls; echo x > {MD}",
    # review round 1, Codex C-F1: a tools/ script run by a shell, or directly
    f"bash tools/frame_write.sh {PAGE}",
    f"./tools/frame_write.sh {PAGE}",
    f"sh /work/repo/tools/x.sh -v {MD}",
    # Codex C-F2: --name=value
    f"PYTHONIOENCODING=utf-8 python3 tools/frame_write.py set --frame={PAGE}",
    # Fable r1 C-F2: a copy or move whose destination is the scratch folder
    "cp /tmp/DESIGN-DP-x-S3-1.json output/swarm-x/s3-scratch/",
    "mv /tmp/DESIGN.md /work/repo/output/swarm-x/s3-scratch",
    "cp -r /tmp/s3-scratch output/swarm-x/",
    # Fable r1 C-F4: an interpreter option with a value, and -m with an output argument
    f"python3 -X utf8 tools/frame_write.py --frame {PAGE}",
    f"python3 -m json.tool /tmp/in.json {PAGE}",
    # Fable r1 C-F5: perl's in-place edit
    f"perl -pi -e 's/a/b/' {MD}",
    f"perl -i.bak -pe 's/a/b/' {MD}",
    # Fable r1 C-F7: cd into the scratch folder, then a relative tools script or a page name
    "cd output/swarm-x/s3-scratch && python3 ../../../tools/frame_write.py DESIGN-DP-x-S3-1.json",
    'cd "$D" && python3 /work/repo/tools/frame_write.py --frame DESIGN-DP-x-S3-1.json',
    # a writer heredoc beside an inline script that writes the page is still judged
    f"python3 tools/design_write.py status --page {PAGE} <<'EOF'\nx\nEOF\n"
    f"python3 - <<'PY'\nopen('{PAGE}', 'w').write('x')\nPY",
])
def test_bash_writes_to_a_design_page_block(command):
    code, err = bash(command)
    assert code == 2, err
    assert "BLOCKED by check_design_page_write" in err


def test_a_truncated_payload_naming_a_design_page_blocks():
    raw = json.dumps({"tool_name": "Bash", "tool_input": {
        "command": f"echo x > {MD}; echo {'x' * 3_000_000}"}, "cwd": "/work/repo"})
    code, err = hook({}, raw=raw)
    assert code == 2, err
    assert "cut off at the intake cap" in err


def test_a_truncated_payload_naming_no_design_page_fails_open():
    raw = json.dumps({"tool_name": "Bash", "tool_input": {
        "command": f"echo x > notes.md; echo {'x' * 3_000_000}"}, "cwd": "/work/repo"})
    assert hook({}, raw=raw)[0] == 0


# ------------------------------------------------------------------ allows

@pytest.mark.parametrize("command", [
    f"PYTHONIOENCODING=utf-8 python3 tools/design_write.py set-rows --page {PAGE} "
    "--expect-version 3 --section 12 --json /tmp/p.json",
    f"PYTHONIOENCODING=utf-8 python3 /work/repo/tools/design_write.py finalize --page {PAGE} "
    "--expect-version 4",
    f"cat {MD}",
    f"grep -n parse {PAGE}",
    f"cp {MD} /tmp/copy.md",
    f"diff {MD} /tmp/copy.md",
    f"git commit -m 'note: echo x > {MD}'",
    f"git commit -F - <<'EOF'\nwrote > {MD} by hand once\nEOF",
    "echo x > output/swarm-x/s3-scratch/notes.md",
    "echo x > output/swarm-x/DESIGN.md",
    f"python3 -c \"print(open('{PAGE}').read())\"",
    # Not an interpreter: a tools/ path beside a page is an argument, not a script run.
    f"ls -l tools/frame_write.py {PAGE}",
    # Fable A-F1: codex_verify reads a page for review.
    f"PYTHONIOENCODING=utf-8 python3 tools/codex_verify.py --model codex --target t --page {PAGE}",
    f"PYTHONIOENCODING=utf-8 python3 tools/codex_verify.py --target t --page={PAGE}",
    "bash tools/backup-data.sh",
    f"python3 -m json.tool {PAGE}",                    # pretty-print to stdout: a read
    "cp output/swarm-x/s3-scratch/DESIGN-DP-x-S3-1.json /tmp/",  # copy OUT of the folder
    "cp /tmp/notes.md output/swarm-x/s3-scratch/",
    f"perl -ne 'print if /x/' {MD}",                     # perl without -i: a read
    f"python3 tools/design_write.py set-rows --page {PAGE} --expect-version 2 --section 12 --json -",
    # Fable r1 C-F3: the writer's --json - heredoc is data, even when a row spells a write call
    f"python3 tools/design_write.py set-rows --page {PAGE} --expect-version 2 --section 12 "
    "--json - <<'EOF'\n{\"text\": \"f.write(x) is refused\"}\nEOF",
    # A tools/ script other than design_write that names no page.
    "PYTHONIOENCODING=utf-8 python3 tools/finding_write.py list --repo-root /work/repo",
])
def test_reads_and_other_writes_pass(command):
    code, err = bash(command)
    assert code == 0, err


@pytest.mark.parametrize("path", [
    "/work/repo/output/swarm-x/s3-scratch/notes.md",
    "/work/repo/output/swarm-x/s3-scratch/DESIGN-DP-x-S3-1.txt",
    "/work/repo/output/swarm-x/DESIGN.md",                       # not a scratch folder
    "/work/repo/output/swarm-x/s3-scratch/saved/DESIGN.md",      # below the scratch folder
    "/work/repo/framework/templates/design-page.md",
    "/work/repo/tests/fixtures/output/swarm-x/s3-scratch/DESIGN.json",
    "/work/repo/output/swarm-x/s3-scratch/.DESIGN-DP-x-S3-1.json.candidate",
    "/work/repo/output/swarm-x/q-scratch/DESIGN.md",              # Codex C-F3: not a section id
    "/work/repo/output/swarm-x/design-scratch/DESIGN.md",
])
def test_writes_outside_the_scope_pass(path):
    code, err = write(path)
    assert code == 0, err


def test_read_tool_passes():
    assert hook({"tool_name": "Read", "tool_input": {"file_path": f"/work/repo/{PAGE}"}})[0] == 0


def test_an_unreadable_payload_fails_open():
    assert hook({}, raw="not json")[0] == 0


def test_the_hook_is_wired_for_every_writing_tool():
    settings = json.loads((TOOLS.parent / ".claude" / "settings.json").read_text(encoding="utf-8"))
    wired = [m["matcher"] for m in settings["hooks"]["PreToolUse"]
             for h in m["hooks"] if "check_design_page_write.py" in h["command"]]
    assert wired, "not wired in .claude/settings.json"
    tools = {t for m in wired for t in m.split("|")}
    assert {"Write", "Edit", "MultiEdit", "NotebookEdit", "Bash"} <= tools


@pytest.mark.parametrize("section", ["S3", "L2", "S12b", "org", "org-b", "q", "design", "S",
                                     "L", "x3", "org_b"])
def test_the_scope_folder_follows_design_writes_section_grammar(section):
    """The hook cannot import design_write (a hook imports only classified modules), so its
    copy of the grammar is pinned against the writer's here (Codex r1 C-F3)."""
    import importlib
    sys.path.insert(0, str(TOOLS))
    dw = importlib.import_module("design_write")
    g = importlib.import_module("check_design_page_write")
    page = f"/r/output/swarm-x/{section.lower()}-scratch/DESIGN-1.json"
    assert bool(dw.SECTION_RE.match(section)) == g.in_scope(page)



# ------------------------------------------------------------------ mutation round 3
# Each case names the guard code it pins (tools/mutation_check.py --isolation, 2026-12-16).

@pytest.mark.parametrize("command", [
    "cd /tmp && python3 /work/repo/tools/frame_write.py DESIGN.md",  # cd tracked: /tmp/DESIGN.md
    "python3 tools/frame_write.py /tmp/DESIGN.md",                   # _judge: absolute, out of scope
    "FOO=1",                                                          # a command with no words
    "ls /tmp/DESIGN.md output/swarm-x/s3-scratch/",                   # not a copier
    "ls",
    "python3 --version",                                              # no script
    f"python3 tools/design_write.py set-rows --page {PAGE} --expect-version 2 --section 12 "
    "--json - <<'EOF'\n{\"text\": \"f.write(x)\"}\nEOF\nls -la",  # _stdin_is_data skips ls
])
def test_round_3_allows(command):
    code, err = bash(command)
    assert code == 0, err


@pytest.mark.parametrize("command", [
    "cd output/swarm-x && cp /tmp/DESIGN.md s3-scratch/",            # copier dest resolved by cwd
    f"python3 -u tools/frame_write.py --frame {PAGE}",                # an option before the script
    f"python3 - tools/design_write.py <<'PY'\nopen('{PAGE}', 'w').write('x')\nPY",  # stdin is code
    f"python3 tools/frame_write.py <<'PY'\nopen('{PAGE}', 'w').write('x')\nPY",     # not a page tool
])
def test_round_3_blocks(command):
    code, err = bash(command)
    assert code == 2, err


def test_refusal_tells_the_writer_to_migrate_an_old_page():
    """RULING Q297 a: a page from before the check-class template is told to migrate."""
    code, err = bash(f"echo x > {PAGE}")
    assert code == 2
    # Fable 5.F2: the hint names the discriminator (schema 1 JSON vs no JSON), not a private term.
    assert "`design_write.py migrate`" in err and '"schema": 1' in err and "no JSON" in err
    assert "check-class" not in err
