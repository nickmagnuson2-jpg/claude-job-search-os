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
    f"python3 -u tools/frame_write.py --frame {PAGE}",                # an option before the script
    f"python3 - tools/design_write.py <<'PY'\nopen('{PAGE}', 'w').write('x')\nPY",  # stdin is code
])
def test_round_3_blocks(command):
    code, err = bash(command)
    assert code == 2, err


# ------------------------------------------------------------------ the walk's operations
# Guard redesign (owner ruling 2026-12-17, "Redesign guard now"): 7.F1 and 7.F2 repeated
# fixed P0s 6.F2 and 2.F1 because this hook parsed command text itself. It now judges the
# shared walk's structured operations (check_memory_frontmatter_write.write_ops).
SCRATCH = "output/swarm-x/s3-scratch"


@pytest.mark.parametrize("command", [
    # 7.F2: a sourced tools/ script given a page
    f"source tools/x.sh {PAGE}",
    f". tools/x.sh {PAGE}",
    f"source tools/x.sh --page={PAGE}",
    # 2.F1: a tools/ script run by a shell or directly
    f"bash tools/x.sh {PAGE}",
    f"bash -o pipefail tools/x.sh {PAGE}",
    f"./tools/x.sh {PAGE}",
    # an in-place edit and a lost cd
    f"ruby -i -pe 'x' {PAGE}",
    "cd \"$D\" && cat > DESIGN-DP-x-S3-1.json <<'EOF'\n{}\nEOF",
])
def test_the_walks_operations_block(command):
    code, err = bash(command)
    assert code == 2, err


@pytest.mark.parametrize("command", [
    f"cp -t /tmp {PAGE}",                                   # a copy OUT of the folder
    f"cp -t {SCRATCH} /tmp/notes.md",                       # not a page file
    f"source tools/x.sh {SCRATCH}/notes.md",
    f"python3 tools/frame_write.py <<'PY'\nopen('{PAGE}', 'w').write('x')\nPY",  # stdin is data
    # 6.F8: a script naming a page and copying into the home folder (above the memory
    # folder) was blocked by the walk's memory-only folder rule
    f"python3 <<'PY'\nimport shutil\ns = '{PAGE}'\nshutil.copy('a', '{os.path.expanduser('~')}')\nPY",
    f"rsync -t /tmp/a {SCRATCH}/",                          # rsync -t keeps times
])
def test_the_walks_operations_allow(command):
    code, err = bash(command)
    assert code == 0, err


# ------------------------------------------------------------------ review round g1/g2 (red first)
# Codex g1 W F1/F2, Fable g1 W F1-F7, Fable g2 24.F1-F8, F10. One red test per finding.

@pytest.mark.parametrize("command", [
    # Codex W F1
    f"python3 --check-hash-based-pycs always tools/frame_write.py {PAGE}",
    # Codex W F2 / Fable W F5: a shell's code is walked
    f"bash -c \"python3 -c 'open(\\\"{PAGE}\\\", \\\"w\\\").write(\\\"x\\\")'\"",
    f"timeout 60 bash -c 'python3 tools/frame_write.py {PAGE}'",
    f"bash -c 'cp /tmp/x.json {PAGE}'",           # a shell's code: the destination is a page
    f"bash <<'EOF'\ncp /tmp/x.json {PAGE}\nEOF",
    # Fable W F2: clustered runner options
    f"bash -euo pipefail tools/x.sh {PAGE}",
    f"python3 -mjson.tool /tmp/in.json {PAGE}",
    # Fable W F4 / 24.F2: a tools/ script run as a module
    f"python3 -m tools.frame_write set --frame {PAGE}",
    f"python3 -m tools.x {PAGE}",
    f"python3 -m tools.x --page={PAGE}",
    # Fable W F7
    f"python3 -- - <<'PY'\nopen('{PAGE}', 'w').write('x')\nPY",
    # 24.F1: ln and ditto onto a page file
    f"ln -sf /tmp/x.json {PAGE}",
    f"ditto /tmp/x.json {PAGE}",
    # 24.F4: writes by bare page name after a cd the walk cannot follow
    'cd "$D" && echo x > DESIGN-DP-x-S3-1.md',
    'cd "$D" && tee DESIGN-DP-x-S3-1.md < /tmp/x',
    "cd \"$D\" && sed -i '' 's/a/b/' DESIGN-DP-x-S3-1.md",
    # 24.F5: popd, and pushd then a copy onto the page by its name
    f"pushd {SCRATCH} && cp /tmp/x.json DESIGN-DP-x-S3-1.json",
    "popd && python3 tools/x.py DESIGN-DP-x-S3-1.json",
    # 24.F6: truncate
    f"truncate -s 0 {PAGE}",
    # 24.F10: a -c script copying a page into a scratch folder. Q340 c did not decide this
    # one: the walk's `folder` hook that blocks it also blocks a script joining a page name
    # onto a scratch folder (test_a_script_given_a_scratch_folder_that_writes_a_joined_name),
    # a write whose destination IS a page. Kept until the owner rules.
    f"python3 -c \"import shutil; shutil.copy('/tmp/DESIGN-x.json', '{SCRATCH}/')\"",
])
def test_round_g1_g2_blocks(command):
    code, err = bash(command)
    assert code == 2, err


# RULING Q340 c (2026-12-18): a copy into a scratch folder is not checked at all, so a tree
# copy that lands a page there passes. Only a copy whose destination IS a page is judged.
def test_a_tree_copy_that_lands_a_page_passes(tmp_path):
    src = tmp_path / "backup" / "swarm-x" / "s3-scratch"
    src.mkdir(parents=True)
    (src / "DESIGN-DP-x-S3-1.json").write_text("{}", encoding="utf-8")
    code, err = bash(f"cp -r {tmp_path}/backup/swarm-x output/")
    assert code == 0, err


def test_a_tree_copy_with_no_page_passes(tmp_path):
    src = tmp_path / "backup" / "results"
    src.mkdir(parents=True)
    (src / "notes.md").write_text("x", encoding="utf-8")
    code, err = bash(f"cp -r {tmp_path}/backup/results output/")
    assert code == 0, err


@pytest.mark.parametrize("command", [
    f"python3 -m tools.design_write status --page {PAGE}",
    f"python3 -m tools.codex_verify --target t --page {PAGE}",
    f"cp /tmp/notes*.md {SCRATCH}/",
    f"bash -c 'cat {PAGE}'",
    f"perl -Mstrict -ne 'print' {PAGE}",
    f"python3 -c \"import shutil; shutil.copy('/tmp/notes.md', '{SCRATCH}/')\"",
    "cp -r /tmp/results output/",
])
def test_round_g1_g2_allows(command):
    code, err = bash(command)
    assert code == 0, err


def test_a_copy_into_the_memory_folder_is_not_a_design_page_block():
    # 24.F7: the memory hook owns that block; this hook must not report it with its route
    sys.path.insert(0, str(TOOLS))
    import check_memory_frontmatter_write as cm
    code, err = bash(f"cp /tmp/feedback_x.md {cm.memory_dir()}/")
    assert code == 0, err


# ------------------------------------------------------------------ disk-read sources (restraint replay)
# The restraint replay of round g1 found 35 new blocks: whole checkouts rsync'd into a scratch
# area (they hold pages), and a glob of an agent's own scratch files copied into a scratch
# folder. A glob or a folder's contents is read from disk when it can be; a tree copy is
# judged only when it lands under an output/ folder.

def _stage(tmp_path, *names):
    d = tmp_path / "stage"
    d.mkdir()
    for n in names:
        (d / n).write_text("x", encoding="utf-8")
    return d


@pytest.mark.parametrize("form", ["{d}/*", "{d}/", "{d}/.", "{d}/*.json"])
def test_a_glob_or_contents_with_no_page_on_disk_passes(tmp_path, form):
    d = _stage(tmp_path, "notes.md", "plan.json")
    code, err = bash(f"cp -r {form.format(d=d)} {SCRATCH}/")
    assert code == 0, err


@pytest.mark.parametrize("form", ["{d}/*", "{d}/", "{d}/.", "{d}/*.json"])
def test_a_glob_or_contents_holding_a_page_on_disk_passes(tmp_path, form):
    # Q340 c: copying into a scratch folder is not checked, whatever the source holds.
    d = _stage(tmp_path, "notes.md", "DESIGN-DP-x-S3-1.json")
    code, err = bash(f"cp -r {form.format(d=d)} {SCRATCH}/")
    assert code == 0, err


def test_a_checkout_copied_outside_output_passes(tmp_path):
    src = tmp_path / "repo" / "output" / "swarm-x" / "s3-scratch"
    src.mkdir(parents=True)
    (src / "DESIGN-DP-x-S3-1.json").write_text("{}", encoding="utf-8")
    code, err = bash(f"rsync -a {tmp_path}/repo/ {tmp_path}/copy/")
    assert code == 0, err


@pytest.mark.parametrize("command", [
    "perl -pi -e 's/a/b/' /tmp/notes.md",       # an in-place edit of another file
    "truncate -s 0 /tmp/x.log",
])
def test_edits_of_other_files_pass(command):
    code, err = bash(command)
    assert code == 0, err


def test_no_folder_is_guarded_as_a_whole():
    sys.path.insert(0, str(TOOLS))
    import check_design_page_write as g
    assert g._no_folder("/any/output/swarm-x/s3-scratch") is False


@pytest.mark.parametrize("command", [
    f"cp -t /tmp/backup {SCRATCH}/*",                       # Fable g2 W F1: -t out of the folder
    "cp -t dist/ build/*",
])
def test_round_g2_allows(command):
    code, err = bash(command)
    assert code == 0, err


@pytest.mark.parametrize("command", [
    f"cp /tmp/stage/DESIGN-x.{{json,md}} {SCRATCH}/",
    f"CMD='cp /tmp/DESIGN-x.json {SCRATCH}/'; bash -c \"$CMD\"",
])
def test_round_g2_now_allows(command):
    # RULING Q340 c: formerly blocked as copies into a scratch folder.
    code, err = bash(command)
    assert code == 0, err


def test_a_folder_copied_into_output_passes(tmp_path):
    src = tmp_path / "backup" / "swarm-x" / "s3-scratch"
    src.mkdir(parents=True)
    (src / "DESIGN-x.json").write_text("{}", encoding="utf-8")
    assert bash(f"cp -r {tmp_path}/backup/swarm-x/ output/")[0] == 0
    assert bash(f'cd "$Q" && cp -r {tmp_path}/backup/swarm-x /work/repo/output/')[0] == 0
    assert bash(f"cp -r {src} output/swarm-y/s3-scratch")[0] == 0


def test_a_relative_glob_after_a_lost_cd_into_a_scratch_folder_passes(tmp_path):
    _stage(tmp_path, "notes.md")
    code, err = hook({"tool_name": "Bash", "tool_input": {
        "command": f'cd "$Q" && cp stage/* /work/repo/{SCRATCH}/'}}, cwd=str(tmp_path))
    assert code == 0, err


def test_a_glob_run_after_a_cd_into_a_scratch_folder_passes(tmp_path):
    stage = _stage(tmp_path, "DESIGN-x.md")
    code, err = hook({"tool_name": "Bash", "tool_input": {
        "command": f"cd {stage} && cp *.md {tmp_path}/{SCRATCH}/"}}, cwd=str(tmp_path))
    assert code == 0, err


# ------------------------------------------------------------------ RULING Q340 c, 2026-12-18
# Copies into a scratch folder are not checked at all. What is kept: a write whose
# destination IS a page path (a cp, mv, install, rsync, ln, ditto, tee, redirect, script), and
# the `run` rules. One test per kept branch of check_design_page_write._op_reasons.

@pytest.mark.parametrize("command", [
    f"cp --target-directory={SCRATCH} /tmp/DESIGN-DP-x-S3-1.json",
    f"cp -t {SCRATCH} /tmp/DESIGN-DP-x-S3-1.json",
    f"mv -vt {SCRATCH} /tmp/DESIGN-DP-x-S3-1.json",
    f"install -m 644 -t {SCRATCH} /tmp/DESIGN-DP-x-S3-1.json",
    f"ln -s -t {SCRATCH} /tmp/DESIGN-DP-x-S3-1.json",
    f"cp -t output/swarm-y /tmp/{SCRATCH.split('/')[-1]}",
    f"cp /tmp/DESIGN-DP-x-S3-1.json {SCRATCH}/",
    f"cp -S .bak /tmp/DESIGN-DP-x-S3-1.json {SCRATCH}",
    "mv /tmp/DESIGN.md /work/repo/output/swarm-x/s3-scratch",
    "cp -r /tmp/s3-scratch output/swarm-x/",
    "cp -r /tmp/s3-scratch Output/swarm-y/",
    "cd output/swarm-x && cp /tmp/DESIGN.md s3-scratch/",
    f"bash -c 'cp /tmp/DESIGN-DP-x-S3-1.json {SCRATCH}/'",
    f"bash <<'EOF'\ncp /tmp/DESIGN-DP-x-S3-1.json {SCRATCH}/\nEOF",
    'cd "$D" && cp /tmp/DESIGN-DP-x-S3-1.json .',
    'cd "$D" && cp /tmp/DESIGN-DP-x-S3-1.json s3-scratch/',
    f"rsync -a /backup/s3-scratch/ {SCRATCH}/",
    f"cp -r /backup/s3-scratch/* {SCRATCH}/",
    f"cp -r /backup/s3-scratch/. {SCRATCH}/",
    f"cp /tmp/stage/DESIGN* {SCRATCH}/",
    f"cp /tmp/stage/*.json {SCRATCH}/",
    f"pushd {SCRATCH} && cp /tmp/DESIGN-DP-x-S3-1.json .",
])
def test_q340_a_copy_into_a_scratch_folder_is_not_checked(command):
    code, err = bash(command)
    assert code == 0, err


@pytest.mark.parametrize("command", [
    f"cp /tmp/x.json {PAGE}",
    f"cp -f /tmp/x.json /work/repo/{MD}",
    f"mv /tmp/x.md {MD}",
    f"install -m 644 /tmp/x.json {PAGE}",
    f"rsync -a /tmp/x.json {PAGE}",
    f"ln -s /tmp/x.json {PAGE}",
    f"ln -sf /tmp/x.json {PAGE}",
    f"ditto /tmp/x.json {PAGE}",
    f"cp /tmp/a /tmp/b {PAGE}",
    f"bash -c 'cp /tmp/x.json {PAGE}'",
    # a cd the walk cannot follow: a relative destination named like a page
    'cd "$D" && cp /tmp/x.json DESIGN-DP-x-S3-1.json',
    'cd "$D" && mv /tmp/x.md DESIGN.md',
    f"pushd {SCRATCH} && cp /tmp/x.json DESIGN-DP-x-S3-1.json",
    "cd output/swarm-x/s3-scratch && cp /tmp/x.json DESIGN-DP-x-S3-1.json",
])
def test_q340_a_copy_onto_a_page_still_blocks(command):
    # kept branch: the copy's destination IS a page path (the walk's operation, copy kind)
    code, err = bash(command)
    assert code == 2, err
    # The shared walk blocks these too, so the exit code alone cannot see this branch; the
    # refusal must also say what was wrong.
    assert "a file copied, moved or linked onto a design page" in err, err
    assert "BLOCKED by check_design_page_write" in err


@pytest.mark.parametrize("command", [
    f"cp {PAGE} /tmp/copy.json",                       # a copy out of the folder
    f"cp /tmp/a.md {SCRATCH}/notes.md",
    f"cp /tmp/x.json {SCRATCH}/DESIGN-DP-x-S3-1.txt",
    'cd "$D" && cp /tmp/x.json notes.json',
    'cd "$D" && cp /tmp/x.json .',
])
def test_q340_a_copy_onto_a_non_page_passes(command):
    code, err = bash(command)
    assert code == 0, err


def test_q340_the_page_path_checks_of_other_writers_are_kept():
    # kept: redirect, tee, in-place edit, script, and the Write tool, beside the copies
    for command in (f"echo x > {PAGE}", f"tee {MD} < /tmp/x", f"sed -i '' 's/a/b/' {MD}",
                    f"python3 -c \"open('{PAGE}', 'w').write('x')\""):
        assert bash(command)[0] == 2, command
    assert write(f"/work/repo/{PAGE}")[0] == 2


def test_q340_find_exec_cp_into_a_scratch_folder_is_not_checked():
    # 3264.F1: the form that reopened the copier-landing P0s; a copy into a scratch folder
    code, err = bash(f"find /tmp/stage -name 'DESIGN*.json' -exec cp {{}} {SCRATCH}/ \\;")
    assert code == 0, err


@pytest.mark.parametrize("command", [
    # F2: a tools/ script named relative to a cd into tools/
    f"cd tools && python3 x.py ../{PAGE}",
    f"cd tools && source x.sh ../{PAGE}",
    # F5 counterpart kept: a module given IN and OUT
    f"python3 -m json.tool --indent 2 /tmp/in.json {PAGE}",
])
def test_round_g3_blocks(command):
    code, err = bash(command)
    assert code == 2, err


def test_a_script_given_a_scratch_folder_that_writes_a_joined_name_blocks():
    # F3: the folder argument probe was the memory rule's own file name
    code, err = bash(f"python3 - {SCRATCH} <<'PY'\nimport sys, os\n"
                     "open(os.path.join(sys.argv[1], 'DESIGN-x.json'), 'w').write('x')\nPY")
    assert code == 2, err


def test_a_glob_of_folders_holding_pages_passes(tmp_path):
    # RULING Q340 c: a copy is judged by its destination only (formerly blocked, F4)
    src = tmp_path / "backup" / "swarm-x" / "s3-scratch"
    src.mkdir(parents=True)
    (src / "DESIGN-x.json").write_text("{}", encoding="utf-8")
    code, err = bash(f"cp -r {tmp_path}/backup/swarm-x/* output/swarm-x/")
    assert code == 0, err


@pytest.mark.parametrize("command", [
    f"python3 -m json.tool --indent 2 {PAGE}",               # F5: a read with an option value
    f"python3 -m json.tool --indent=2 {PAGE}",
])
def test_round_g3_allows(command):
    code, err = bash(command)
    assert code == 0, err


# mutation (guard, round 5)
def test_a_relative_glob_after_a_lost_then_known_cd_passes(tmp_path):
    # RULING Q340 c: formerly failed closed as a copy into a scratch folder
    _stage(tmp_path, "notes.md")
    code, err = bash(f'cd "$Q" && cd {tmp_path} && cp stage/* /work/repo/{SCRATCH}/')
    assert code == 0, err


@pytest.mark.parametrize("command", [
    'cp /tmp/x.json "$D/DESIGN-DP-x-S3-1.json"',             # a page named through a variable
    'cd "$D" && cp /tmp/x.json DESIGN-DP-x-S3-1.json',       # after a cd the walk cannot follow
])
def test_q340_a_copy_onto_a_page_by_name_still_blocks(command):
    code, err = bash(command)
    assert code == 2, err


@pytest.mark.parametrize("command", [
    f"python3 -m json.tool infile {PAGE}",                     # an operand with no / or .
    f"python3 -m json.tool --sort-keys /tmp/in.json {PAGE}",   # a flag before a path operand
])
def test_module_operands_keep_paths(command):
    code, err = bash(command)
    assert code == 2, err


def test_a_script_writing_its_own_files_into_a_scratch_folder_passes():
    # restraint replay: a scratch folder as an argument, no page name in the script
    code, err = bash(f"python3 - {SCRATCH} <<'PY'\nimport sys, os\n"
                     "open(os.path.join(sys.argv[1], 'notes.json'), 'w').write('x')\nPY")
    assert code == 0, err


def test_refusal_tells_the_writer_to_migrate_an_old_page():
    """RULING Q297 a: a page from before the check-class template is told to migrate."""
    code, err = bash(f"echo x > {PAGE}")
    assert code == 2
    # Fable 5.F2: the hint names the discriminator (schema 1 JSON vs no JSON), not a private term.
    assert "`design_write.py migrate`" in err and '"schema": 1' in err and "no JSON" in err
    assert "check-class" not in err
