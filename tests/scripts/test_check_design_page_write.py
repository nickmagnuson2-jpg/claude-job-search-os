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
    # 7.F1: a copier's destination given as an option
    f"cp --target-directory={SCRATCH} /tmp/DESIGN-DP-x-S3-1.json",
    f"cp --target-directory {SCRATCH} /tmp/DESIGN-DP-x-S3-1.json",
    f"cp -t {SCRATCH} /tmp/DESIGN-DP-x-S3-1.json",
    f"mv -t {SCRATCH} /tmp/DESIGN-DP-x-S3-1.json",
    f"mv -vt {SCRATCH} /tmp/DESIGN-DP-x-S3-1.json",
    f"install -m 644 -t {SCRATCH} /tmp/DESIGN-DP-x-S3-1.json",
    f"ln -s -t {SCRATCH} /tmp/DESIGN-DP-x-S3-1.json",
    f"cp -t output/swarm-y /tmp/{SCRATCH.split('/')[-1]}",
    # 6.F2: a page file copied into a scratch folder
    f"cp /tmp/DESIGN-DP-x-S3-1.json {SCRATCH}/",
    f"cp -S .bak /tmp/DESIGN-DP-x-S3-1.json {SCRATCH}",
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
    f"bash -c 'cp /tmp/DESIGN-DP-x-S3-1.json {SCRATCH}/'",
    f"timeout 60 bash -c 'python3 tools/frame_write.py {PAGE}'",
    f"bash <<'EOF'\ncp /tmp/DESIGN-DP-x-S3-1.json {SCRATCH}/\nEOF",
    # Fable W F1: a page copied into . or a bare folder after a cd the walk cannot follow
    'cd "$D" && cp /tmp/DESIGN-DP-x-S3-1.json .',
    'cd "$D" && cp /tmp/DESIGN-DP-x-S3-1.json s3-scratch/',
    # Fable W F2: clustered runner options
    f"bash -euo pipefail tools/x.sh {PAGE}",
    f"python3 -mjson.tool /tmp/in.json {PAGE}",
    # Fable W F4 / 24.F2: a tools/ script run as a module
    f"python3 -m tools.frame_write set --frame {PAGE}",
    f"python3 -m tools.x {PAGE}",
    f"python3 -m tools.x --page={PAGE}",
    # Fable W F6 / 24.F3: directory-content and glob sources
    f"rsync -a /backup/s3-scratch/ {SCRATCH}/",
    f"cp -r /backup/s3-scratch/* {SCRATCH}/",
    f"cp -r /backup/s3-scratch/. {SCRATCH}/",
    f"cp /tmp/stage/DESIGN* {SCRATCH}/",
    f"cp /tmp/stage/*.json {SCRATCH}/",
    # Fable W F7
    f"python3 -- - <<'PY'\nopen('{PAGE}', 'w').write('x')\nPY",
    # 24.F1: ln and ditto onto a page file
    f"ln -sf /tmp/x.json {PAGE}",
    f"ditto /tmp/x.json {PAGE}",
    # 24.F4: writes by bare page name after a cd the walk cannot follow
    'cd "$D" && echo x > DESIGN-DP-x-S3-1.md',
    'cd "$D" && tee DESIGN-DP-x-S3-1.md < /tmp/x',
    "cd \"$D\" && sed -i '' 's/a/b/' DESIGN-DP-x-S3-1.md",
    # 24.F5: pushd and popd
    f"pushd {SCRATCH} && cp /tmp/DESIGN-DP-x-S3-1.json .",
    "popd && python3 tools/x.py DESIGN-DP-x-S3-1.json",
    # 24.F6: truncate
    f"truncate -s 0 {PAGE}",
    # 24.F8: a run folder on a case-insensitive disk
    "cp -r /tmp/s3-scratch Output/swarm-y/",
    # 24.F10: a -c script copying a page into a scratch folder
    f"python3 -c \"import shutil; shutil.copy('/tmp/DESIGN-x.json', '{SCRATCH}/')\"",
])
def test_round_g1_g2_blocks(command):
    code, err = bash(command)
    assert code == 2, err


def test_a_tree_copy_that_lands_a_page_blocks(tmp_path):
    # Fable W F6: `cp -r /backup/swarm-x output/` lands output/swarm-x/s3-scratch/DESIGN*.json
    src = tmp_path / "backup" / "swarm-x" / "s3-scratch"
    src.mkdir(parents=True)
    (src / "DESIGN-DP-x-S3-1.json").write_text("{}", encoding="utf-8")
    code, err = bash(f"cp -r {tmp_path}/backup/swarm-x output/")
    assert code == 2, err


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
def test_a_glob_or_contents_holding_a_page_on_disk_blocks(tmp_path, form):
    d = _stage(tmp_path, "notes.md", "DESIGN-DP-x-S3-1.json")
    code, err = bash(f"cp -r {form.format(d=d)} {SCRATCH}/")
    assert code == 2, err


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


def test_the_tree_search_is_bounded(tmp_path, monkeypatch):
    sys.path.insert(0, str(TOOLS))
    import check_design_page_write as g
    deep = tmp_path / "a" / "b" / "c" / "d" / "e"      # past _TREE_DEPTH
    deep.mkdir(parents=True)
    (deep / "DESIGN-1.json").write_text("{}", encoding="utf-8")
    (tmp_path / "a" / "DESIGN-2.json").write_text("{}", encoding="utf-8")
    assert [f for _r, f in g._tree_pages(str(tmp_path))] == ["DESIGN-2.json"]
    monkeypatch.setattr(g, "_TREE_DIRS", 1)
    assert list(g._tree_pages(str(tmp_path))) == []


def test_no_folder_is_guarded_as_a_whole():
    sys.path.insert(0, str(TOOLS))
    import check_design_page_write as g
    assert g._no_folder("/any/output/swarm-x/s3-scratch") is False


def test_a_tree_copy_searches_every_folder_the_source_may_be(tmp_path):
    # Codex g2 W F1: after two cds the source may be in either; only the first was searched
    r1, r2 = tmp_path / "r1", tmp_path / "r2"
    (r1 / "swarm-x").mkdir(parents=True)
    (r1 / "swarm-x" / "notes.md").write_text("x", encoding="utf-8")
    (r2 / "swarm-x" / "s3-scratch").mkdir(parents=True)
    (r2 / "swarm-x" / "s3-scratch" / "DESIGN-x.json").write_text("{}", encoding="utf-8")
    code, err = bash(f"cd {r1} && cd {r2} && cp -r swarm-x output/")
    assert code == 2, err


@pytest.mark.parametrize("command", [
    f"cp -t /tmp/backup {SCRATCH}/*",                       # Fable g2 W F1: -t out of the folder
    "cp -t dist/ build/*",
])
def test_round_g2_allows(command):
    code, err = bash(command)
    assert code == 0, err


@pytest.mark.parametrize("command", [
    f"cp /tmp/stage/DESIGN-x.{{json,md}} {SCRATCH}/",        # Fable g2 W F2: braces
    f"CMD='cp /tmp/DESIGN-x.json {SCRATCH}/'; bash -c \"$CMD\"",   # Fable g2 W F4
])
def test_round_g2_blocks(command):
    code, err = bash(command)
    assert code == 2, err


def test_a_cp_of_a_tree_with_a_trailing_slash_lands_either_way(tmp_path):
    # Fable g2 W F5: GNU cp lands the folder itself, rsync and BSD cp its contents
    src = tmp_path / "backup" / "swarm-x" / "s3-scratch"
    src.mkdir(parents=True)
    (src / "DESIGN-x.json").write_text("{}", encoding="utf-8")
    code, err = bash(f"cp -r {tmp_path}/backup/swarm-x/ output/")
    assert code == 2, err


def test_a_tree_copy_is_searched_where_the_copy_runs(tmp_path):
    # restraint replay: `cd STAGE && rsync -a ./ X/output/...` searched the starting folder,
    # a checkout holding pages, as a possible source
    start = tmp_path / "repo" / "output" / "swarm-x" / "s3-scratch"
    start.mkdir(parents=True)
    (start / "DESIGN-x.json").write_text("{}", encoding="utf-8")
    stage = tmp_path / "stage"
    stage.mkdir()
    (stage / "notes.md").write_text("x", encoding="utf-8")
    code, err = hook({"tool_name": "Bash", "tool_input": {
        "command": f"cd {stage} && rsync -a ./ {tmp_path}/wt/output/run/P1/"}},
        cwd=str(tmp_path / "repo"))
    assert code == 0, err


def test_a_link_of_a_folder_is_not_a_tree_copy(tmp_path):
    src = tmp_path / "repo" / "output" / "swarm-x" / "s3-scratch"
    src.mkdir(parents=True)
    (src / "DESIGN-x.json").write_text("{}", encoding="utf-8")
    code, err = bash(f"ln -s {tmp_path}/repo/output {tmp_path}/wt/output")
    assert code == 0, err


def test_an_absolute_tree_source_is_searched_after_a_lost_cd(tmp_path):
    src = tmp_path / "backup" / "swarm-x" / "s3-scratch"
    src.mkdir(parents=True)
    (src / "DESIGN-x.json").write_text("{}", encoding="utf-8")
    code, err = bash(f'cd "$Q" && cp -r {tmp_path}/backup/swarm-x /work/repo/output/')
    assert code == 2, err


# mutation (guard, 2026-12-17, changed lines vs 17c4c5f)
def test_a_brace_source_with_no_page_passes():
    code, err = bash(f"cp /tmp/{{a,b}}.md {SCRATCH}/")
    assert code == 0, err


def test_a_relative_glob_after_a_lost_cd_fails_closed(tmp_path):
    _stage(tmp_path, "notes.md")
    code, err = hook({"tool_name": "Bash", "tool_input": {
        "command": f'cd "$Q" && cp stage/* /work/repo/{SCRATCH}/'}}, cwd=str(tmp_path))
    assert code == 2, err


def test_a_glob_is_judged_by_what_it_matches_not_the_whole_folder(tmp_path):
    d = _stage(tmp_path, "notes.md", "DESIGN-x.json")
    code, err = bash(f"cp {d}/n* {SCRATCH}/")
    assert code == 0, err


def test_a_named_folder_lands_below_the_scratch_folder(tmp_path):
    d = _stage(tmp_path, "DESIGN-x.json")
    code, err = bash(f"cp -r {d} {SCRATCH}/")             # SCRATCH/stage/DESIGN-x.json
    assert code == 0, err


def test_a_plain_source_is_not_contents():
    sys.path.insert(0, str(TOOLS))
    import check_memory_frontmatter_write as cm
    import check_design_page_write as g
    (op,) = [o for o in cm.write_ops(f"cp /tmp/notes.md {SCRATCH}/", "/w") if o.kind == "copy"]
    assert g._contents_may_hold_page("/tmp/notes.md", op) is False


def test_a_tree_copied_as_a_new_name_lands_as_that_name(tmp_path):
    src = tmp_path / "backup" / "s3-scratch"
    src.mkdir(parents=True)
    (src / "DESIGN-x.json").write_text("{}", encoding="utf-8")
    code, err = bash(f"cp -r {src} output/swarm-y/s3-scratch")     # a new scratch folder
    assert code == 2, err


def test_a_folders_contents_after_a_lost_cd_are_read_from_disk(tmp_path):
    # the tree rule needs an output/ destination; after a lost cd only the listing decides
    d = _stage(tmp_path, "DESIGN-x.json")
    assert bash(f'cd "$Q" && cp -r {d}/ .')[0] == 2
    e = tmp_path / "other"
    e.mkdir()
    (e / "notes.md").write_text("x", encoding="utf-8")
    assert bash(f'cd "$Q" && cp -r {e}/ .')[0] == 0


# ------------------------------------------------------------------ review round 3 (Fable g3 W)

def test_a_glob_is_read_where_the_copy_runs(tmp_path):
    # F1: the starting folder's own files answered for a glob run after `cd STAGE`
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "README.md").write_text("x", encoding="utf-8")
    stage = _stage(tmp_path, "DESIGN-x.md")
    code, err = hook({"tool_name": "Bash", "tool_input": {
        "command": f"cd {stage} && cp *.md {repo}/{SCRATCH}/"}}, cwd=str(repo))
    assert code == 2, err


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


def test_a_glob_of_folders_holding_pages_blocks(tmp_path):
    # F4: `cp -r /backup/swarm-x/* output/swarm-x/` lands s3-scratch/DESIGN*
    src = tmp_path / "backup" / "swarm-x" / "s3-scratch"
    src.mkdir(parents=True)
    (src / "DESIGN-x.json").write_text("{}", encoding="utf-8")
    code, err = bash(f"cp -r {tmp_path}/backup/swarm-x/* output/swarm-x/")
    assert code == 2, err


@pytest.mark.parametrize("command", [
    f"python3 -m json.tool --indent 2 {PAGE}",               # F5: a read with an option value
    f"python3 -m json.tool --indent=2 {PAGE}",
])
def test_round_g3_allows(command):
    code, err = bash(command)
    assert code == 0, err


# mutation (guard, round 5)
def test_a_relative_glob_after_a_lost_then_known_cd_still_fails_closed(tmp_path):
    _stage(tmp_path, "notes.md")
    code, err = bash(f'cd "$Q" && cd {tmp_path} && cp stage/* /work/repo/{SCRATCH}/')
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


def test_landing_names_of_a_missing_folder_is_none_not_a_crash(tmp_path):
    """_landing_names: an unreadable source returns None (the disk cannot say). Pins the
    `continue` after OSError: without it `names` is unbound and the hook raises."""
    import importlib
    from types import SimpleNamespace
    sys.path.insert(0, str(TOOLS))
    g = importlib.import_module("check_design_page_write")
    op = SimpleNamespace(unknown=False, here=str(tmp_path))
    assert g._landing_names(str(tmp_path / "absent") + "/", op) is None
