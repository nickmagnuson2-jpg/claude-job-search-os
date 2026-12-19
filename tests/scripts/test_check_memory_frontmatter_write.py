"""tests for check_memory_frontmatter_write.py (PreToolUse, Write|Edit|MultiEdit|Bash).

Runs the real hook in a subprocess with a payload on stdin, against a temporary memory
folder (MEMORY_HOOK_DIR). HOOK is the hook file (staged copy until installed in tools/);
PYTHONPATH carries the repo's tools/ so its imports resolve. Fixtures are invented.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
HOOK = Path(__file__).resolve().parents[2] / "tools" / "check_memory_frontmatter_write.py"
TOOLS = Path(__file__).resolve().parents[2] / "tools"

RULE = """---
name: feedback_widget_rule
description: "An invented rule."
metadata:
  node_type: memory
  type: feedback
  occurrences: 2
  promoted: no
  reopen_gate: "REOPEN on the 3rd fire"
---

**Rule:** invented prose.
"""


@pytest.fixture
def mem(tmp_path):
    d = tmp_path / "projects" / "memory"
    d.mkdir(parents=True)
    (d / "feedback_widget_rule.md").write_text(RULE, encoding="utf-8")
    (d / "feedback_gadget_rule.md").write_text(RULE.replace("widget", "gadget"), encoding="utf-8")
    (d / "MEMORY.md").write_text("# index\n", encoding="utf-8")
    return d


def hook(payload: dict, mem: Path, cwd: str | None = None, timeout: int = 15):
    payload.setdefault("cwd", cwd or str(mem.parent))
    env = {**os.environ, "PYTHONPATH": str(TOOLS), "MEMORY_HOOK_DIR": str(mem),
           "MEMORY_HOOK_REPO": str(TOOLS.parent), "PYTHONIOENCODING": "utf-8"}
    p = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload),
                       capture_output=True, text=True, env=env, timeout=timeout)
    return p.returncode, p.stderr


def write(path, content):
    return {"tool_name": "Write", "tool_input": {"file_path": str(path), "content": content}}


def edit(path, old, new, **kw):
    return {"tool_name": "Edit", "tool_input": {"file_path": str(path), "old_string": old,
                                                "new_string": new, **kw}}


def bash(cmd):
    return {"tool_name": "Bash", "tool_input": {"command": cmd}}


# ------------------------------------------------------------------ Write

def test_valid_write_is_allowed(mem):
    assert hook(write(mem / "feedback_widget_rule.md",
                      RULE.replace("promoted: no", "promoted: hook, 2026-11-22")), mem)[0] == 0


def test_new_file_may_set_its_initial_occurrences(mem):
    code, err = hook(write(mem / "feedback_new_rule.md", RULE.replace("widget", "new")), mem)
    assert code == 0, err


@pytest.mark.parametrize("bad,needle", [
    (RULE.replace('description: "An invented rule."',
                  'description: "Quoted" then more text'), "frontmatter"),
    (RULE.replace("promoted: no", "promoted: someday"), "promoted"),
    (RULE.replace("promoted: no", "promoted: merged"), "promoted"),
    ("no frontmatter at all\n", "frontmatter"),
])
def test_invalid_write_is_blocked(mem, bad, needle):
    code, err = hook(write(mem / "feedback_widget_rule.md", bad), mem)
    assert code == 2
    assert err.startswith("BLOCKED by check_memory_frontmatter_write: memory rule frontmatter")
    assert needle in err
    assert "memory_write.py set" in err


def test_write_that_changes_occurrences_is_blocked(mem):
    code, err = hook(write(mem / "feedback_widget_rule.md",
                           RULE.replace("occurrences: 2", "occurrences: 3")), mem)
    assert code == 2
    assert "occurrences: 2 -> 3 is a count change" in err
    assert "memory_write.py bump feedback_widget_rule.md" in err


@pytest.mark.parametrize("name", ["MEMORY.md", "index-tools.md", "archive-2026-11.md",
                                  "promotion-backlog.md", "notes.txt"])
def test_out_of_scope_names_are_not_judged(mem, name):
    assert hook(write(mem / name, "anything\n"), mem)[0] == 0


def test_a_file_outside_the_memory_folder_is_not_judged(mem, tmp_path):
    assert hook(write(tmp_path / "feedback_widget_rule.md", "no frontmatter\n"), mem)[0] == 0


def test_a_relative_path_resolves_against_cwd(mem):
    code, _ = hook(write("memory/feedback_widget_rule.md", "no frontmatter\n"), mem,
                   cwd=str(mem.parent))
    assert code == 2


def test_an_older_defect_in_an_untouched_key_does_not_block(mem):
    broken = RULE.replace("promoted: no", "promoted: someday")
    (mem / "feedback_widget_rule.md").write_text(broken, encoding="utf-8")
    code, err = hook(write(mem / "feedback_widget_rule.md",
                           broken.replace("invented prose.", "invented prose, edited.")), mem)
    assert code == 0, err


# ------------------------------------------------------------------ Edit / MultiEdit

def test_edit_is_judged_on_the_reconstructed_file(mem):
    code, err = hook(edit(mem / "feedback_widget_rule.md", "promoted: no", "promoted: maybe"), mem)
    assert code == 2 and "promoted" in err
    code, _ = hook(edit(mem / "feedback_widget_rule.md", "promoted: no",
                        "promoted: hook, 2026-11-22"), mem)
    assert code == 0


def test_edit_of_occurrences_is_blocked(mem):
    code, err = hook(edit(mem / "feedback_widget_rule.md", "occurrences: 2", "occurrences: 3"), mem)
    assert code == 2 and "count change" in err


def test_edit_with_absent_old_string_is_left_to_the_tool(mem):
    assert hook(edit(mem / "feedback_widget_rule.md", "not in the file", "x"), mem)[0] == 0


def test_edit_replace_all(mem):
    code, _ = hook(edit(mem / "feedback_widget_rule.md", "no", "maybe", replace_all=True), mem)
    assert code == 2


def test_multiedit_applies_edits_in_order(mem):
    payload = {"tool_name": "MultiEdit", "tool_input": {
        "file_path": str(mem / "feedback_widget_rule.md"),
        "edits": [{"old_string": "promoted: no", "new_string": "promoted: X"},
                  {"old_string": "promoted: X", "new_string": "promoted: hook, 2026-11-22"}]}}
    assert hook(payload, mem)[0] == 0
    payload["tool_input"]["edits"][1]["new_string"] = "promoted: unknownword"
    assert hook(payload, mem)[0] == 2


def test_edit_of_a_missing_file_is_left_to_the_tool(mem):
    assert hook(edit(mem / "feedback_absent_rule.md", "a", "b"), mem)[0] == 0


# ------------------------------------------------------------------ Bash

def test_heredoc_create_is_validated(mem):
    ok = f"cat > {mem}/feedback_new_rule.md <<'EOF'\n{RULE.replace('widget', 'new')}EOF"
    assert hook(bash(ok), mem)[0] == 0
    bad = f"cat > {mem}/feedback_new_rule.md <<'EOF'\n---\nname: x\ndescription: \"a\" b\n---\nEOF"
    code, err = hook(bash(bad), mem)
    assert code == 2 and "feedback_new_rule.md" in err


def test_variable_target_is_expanded(mem):
    cmd = f"M={mem}; cat > $M/feedback_new_rule.md <<'EOF'\nno frontmatter\nEOF"
    assert hook(bash(cmd), mem)[0] == 2


def test_plain_append_is_allowed(mem):
    cmd = f"cat >> {mem}/feedback_widget_rule.md <<'EOF'\n\n## Supplement 2026-11-22\n\nMore prose.\nEOF"
    assert hook(bash(cmd), mem)[0] == 0


@pytest.mark.parametrize("body", ["\n  occurrences: 3\n", "promoted: hook\n",
                                  "---\nname: x\npromoted: yes\n---\n"])
def test_append_that_sets_state_is_blocked(mem, body):
    cmd = f"cat >> {mem}/feedback_widget_rule.md <<'EOF'\n{body}EOF"
    code, err = hook(bash(cmd), mem)
    assert code == 2 and "an append may not set a state key on a line of its own" in err


def test_append_opening_with_a_divider_is_allowed(mem):
    """Replay: 9 legitimate supplements open with a `---` markdown divider."""
    cmd = f"cat >> {mem}/feedback_widget_rule.md <<'EOF'\n\n---\n\n## Fire 3 2026-11-22\n\nProse.\nEOF"
    code, err = hook(bash(cmd), mem)
    assert code == 0, err


def test_a_loop_body_is_judged_by_its_real_command(mem):
    ok = (f"M={mem}; for f in feedback_widget_rule.md feedback_gadget_rule.md; "
          "do printf '\\n## Note 2026-11-22\\n' >> $M/$f; done")
    code, err = hook(bash(ok), mem)
    assert code == 0, err
    bad = (f"M={mem}; for f in feedback_widget_rule.md; do sort /tmp/a > $M/$f; done")
    code, err = hook(bash(bad), mem)
    assert code == 2 and "a redirect from `sort`" in err


def test_a_tilde_path_append_is_not_read_as_an_in_place_write(mem, tmp_path):
    """The append's redirect keeps `~`; the whole-command scan expands it. Both must be
    counted as the same write (replay ks5pbZ, a prose append blocked in a draft)."""
    tilde = "~/" + str(mem.relative_to(tmp_path))
    cmd = f"cat >> {tilde}/feedback_widget_rule.md <<'EOF'\n\nmore prose\nEOF"
    env = {**os.environ, "HOME": str(tmp_path), "PYTHONPATH": str(TOOLS),
           "MEMORY_HOOK_DIR": str(mem), "MEMORY_HOOK_REPO": str(TOOLS.parent),
           "PYTHONIOENCODING": "utf-8"}
    payload = {**bash(cmd), "cwd": str(tmp_path)}
    p = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload),
                       capture_output=True, text=True, env=env, timeout=60)
    assert p.returncode == 0, p.stderr
    bad = cmd.replace("more prose", "promoted: someday").replace(">>", ">")
    p = subprocess.run([sys.executable, str(HOOK)], input=json.dumps({**bash(bad), "cwd": str(tmp_path)}),
                       capture_output=True, text=True, env=env, timeout=60)
    assert p.returncode == 2, p.stderr


def test_echo_append_and_create(mem):
    assert hook(bash(f'echo "more prose" >> {mem}/feedback_widget_rule.md'), mem)[0] == 0
    assert hook(bash(f'echo "no frontmatter" > {mem}/feedback_widget_rule.md'), mem)[0] == 2


@pytest.mark.parametrize("cmd,needle", [
    ("sed -i '' 's/occurrences: 2/occurrences: 3/' {m}/feedback_widget_rule.md", "in-place writer"),
    ("echo x | tee {m}/feedback_widget_rule.md", "in-place writer"),
    ("python3 - <<'PY'\np='{m}/feedback_widget_rule.md'\nopen(p,'w').write('x')\nPY", "script that writes"),
    ("python3 -c \"open('{m}/feedback_widget_rule.md','w').write('x')\"", "script that writes"),
    ("node -e \"require('fs').writeFileSync('{m}/feedback_widget_rule.md','x')\"", "script that writes"),
    ("cp /tmp/x.md {m}/feedback_widget_rule.md", "cp into the memory folder"),
    ("mv /tmp/feedback_new_rule.md {m}", "mv into the memory folder"),
    ("sort /tmp/a > {m}/feedback_widget_rule.md", "a redirect from `sort`"),
])
def test_unvalidated_writers_are_blocked(mem, cmd, needle):
    code, err = hook(bash(cmd.format(m=mem)), mem)
    assert code == 2, err
    assert needle in err


# Grok install-r2 F1: a leading VAR=value hid the interpreter, so the form CLAUDE.md
# requires (PYTHONIOENCODING=utf-8 python3 ...) was never judged.
@pytest.mark.parametrize("cmd", [
    "PYTHONIOENCODING=utf-8 python3 -c \"open('{m}/feedback_widget_rule.md','w').write('x')\"",
    "PYTHONIOENCODING=utf-8 python3 - <<'PY'\np='{m}/feedback_widget_rule.md'\nopen(p,'w').write('x')\nPY",
    "env PYTHONIOENCODING=utf-8 python3 -c \"open('{m}/feedback_widget_rule.md','w').write('x')\"",
    "A=1 B=2 PYTHONIOENCODING=utf-8 python3 -c \"open('{m}/feedback_widget_rule.md','w').write('x')\"",
    "env A=1 B=2 python3 - <<'PY'\nopen('{m}/feedback_widget_rule.md','w').write('x')\nPY",
    # A wrapper option value (`nobody`) is also a possible command position; the
    # interpreter must still be found behind it.
    "sudo -u nobody python3 -c \"open('{m}/feedback_widget_rule.md','w').write('x')\"",
])
def test_an_assignment_prefix_does_not_hide_the_interpreter(mem, cmd):
    code, err = hook(bash(cmd.format(m=mem)), mem)
    assert code == 2, err
    assert "script that writes" in err


@pytest.mark.parametrize("cmd", [
    "PYTHONIOENCODING=utf-8 python3 - <<'PY'\nprint(open('{m}/feedback_widget_rule.md').read())\nPY",
    "PYTHONIOENCODING=utf-8 python3 {tools}/memory_write.py --help",
    "LC_ALL=C sort {m}/feedback_widget_rule.md > /tmp/sorted.txt",
])
def test_a_prefixed_read_or_sanctioned_writer_is_allowed(mem, cmd):
    code, err = hook(bash(cmd.format(m=mem, tools=TOOLS)), mem)
    assert code == 0, err


def test_a_prefixed_redirect_is_judged_by_its_real_command(mem):
    ok = f"LC_ALL=C printf '\\n## Note 2026-11-22\\n' >> {mem}/feedback_widget_rule.md"
    code, err = hook(bash(ok), mem)
    assert code == 0, err
    bad = f'LC_ALL=C echo "no frontmatter" > {mem}/feedback_widget_rule.md'
    code, err = hook(bash(bad), mem)
    assert code == 2, err


# cd into the memory folder, then a write by bare name (data audit item 1, 2026-11-22):
# 121 replay calls, all allowed before; 78 of the allowed hand-edit occurrences.
@pytest.mark.parametrize("cmd", [
    "cd {m} && python3 - <<'PY'\np='feedback_widget_rule.md'\ns=open(p).read()\n"
    "open(p,'w').write(s.replace('occurrences: 2','occurrences: 3'))\nPY",
    "M={m}; cd \"$M\" && PYTHONIOENCODING=utf-8 python3 -c \"open('feedback_widget_rule.md','w').write('x')\"",
    "cd {m} && sed -i '' 's/occurrences: 2/occurrences: 3/' feedback_widget_rule.md",
    "cd {m}/ && echo 'no frontmatter' > feedback_widget_rule.md",
    "cd {m} && cp /tmp/x.md feedback_widget_rule.md",
    "cd /tmp; cd {m}; printf 'x' | tee feedback_widget_rule.md",
    # `cd -` restores the earlier dir, so a relative cd after it resolves from there
    # (mutation: the `-` case was untested).
    "cd {p}; cd /tmp; cd - && cd memory && echo 'no frontmatter' > feedback_widget_rule.md",
    # a relative cd resolves against the dir the last cd left, not the call's cwd
    "cd {p} && cd memory && echo 'no frontmatter' > feedback_widget_rule.md",
    # replay U5oJe6: a sed -i bump and a prose append to the SAME bare name.
    # replay hJAMpo: a helper that writes every rule file passed to it by bare name.
    "cd {m} && python3 - <<'PY'\nimport pathlib\ndef bump(p):\n    t=pathlib.Path(p).read_text()\n"
    "    pathlib.Path(p).write_text(t.replace('occurrences: 2','occurrences: 3'))\n"
    "bump('feedback_widget_rule.md')\nPY",
    "cd {m}/ && sed -i '' 's/occurrences: 2/occurrences: 3/' feedback_widget_rule.md && "
    "cat >> feedback_widget_rule.md <<'EOF'\n\n## Fire 3\nEOF",
])
def test_a_write_after_cd_into_memory_is_judged(mem, cmd):
    code, err = hook(bash(cmd.format(m=mem, p=mem.parent)), mem, cwd="/tmp")
    assert code == 2, err


@pytest.mark.parametrize("cmd", [
    "cd {m} && echo 'more prose' >> feedback_widget_rule.md",
    "cd {m} && cat feedback_widget_rule.md",
    "cd {m} && python3 - <<'PY'\nprint(open('feedback_widget_rule.md').read())\nPY",
    "cd /tmp && echo 'no frontmatter' > feedback_widget_rule.md",
    # org 72's `cd -` case, with a file the hook does not guard: allowed
    "M={m}; cd $M && ls; cd - && echo x > notes-7b.txt",
    # in-place writers to files outside memory (mutation: `if scope(nt)` forced true lived)
    "sed -i '' 's/a/b/' /tmp/notes-7b.md",
    "echo x | tee /tmp/notes-7b.md",
    "cd /tmp && sed -i '' 's/a/b/' feedback_widget_rule.md",
])
def test_a_write_resolved_outside_memory_or_valid_is_allowed(mem, cmd):
    code, err = hook(bash(cmd.format(m=mem)), mem, cwd="/tmp")
    assert code == 0, err


# Codex combined F1 (P0): a cd that may not run in this shell (a subshell, an untaken
# branch, the right side of a failed &&) must not move where a later write lands.
@pytest.mark.parametrize("cmd", [
    "(cd /tmp && true); echo 'no frontmatter' > feedback_widget_rule.md",
    "if false; then cd /tmp; fi; echo 'no frontmatter' > feedback_widget_rule.md",
    "false && cd /tmp; echo 'no frontmatter' > feedback_widget_rule.md",
    "(cd /tmp && true); sed -i '' 's/occurrences: 2/occurrences: 3/' feedback_widget_rule.md",
    "(cd /tmp); python3 -c \"open('feedback_widget_rule.md','w').write('x')\"",
])
def test_a_cd_that_may_not_run_does_not_move_the_write(mem, cmd):
    code, err = hook(bash(cmd), mem, cwd=str(mem))
    assert code == 2, err


# Codex combined F2 (P1): Path(<name>) where the name is bound once to a literal is
# judged by that literal, as open(<name>, 'w') already was.
@pytest.mark.parametrize("script", [
    "from pathlib import Path\nprint(Path('{m}/feedback_widget_rule.md').read_text())\n"
    "out = '/tmp/result-7b.md'\nPath(out).write_text('ok')",
    "import pathlib\nprint(open('{m}/feedback_widget_rule.md').read())\n"
    "out = '/tmp/result-7b.md'\npathlib.Path(out).write_text('ok')",
])
def test_a_path_of_a_name_bound_to_a_literal_is_judged_by_the_literal(mem, script):
    cmd = "python3 - <<'PY'\n" + script.format(m=mem) + "\nPY"
    code, err = hook(bash(cmd), mem)
    assert code == 0, err


@pytest.mark.parametrize("cmd", [
    "M={m}; cd $M && ls; cd - && echo x > feedback_widget_rule.md",
    "cd {m} && cd /tmp && echo x > feedback_widget_rule.md",
])
def test_a_rule_name_written_after_leaving_memory_is_still_judged(mem, cmd):
    """KNOWN, MEASURED OVER-BLOCK. A relative write is judged against every dir the
    command named, because the walk does not model subshells or branches (Codex
    combined F1, P0). So a rule-file name written after leaving memory is judged as if
    in memory. Replay, 4,136 distinct Bash calls: the same 397 blocked with or without
    this, 0 calls differ. REOPEN on the first session blocked writing a non-memory file
    this way; the fix there models subshell and branch scope."""
    code, err = hook(bash(cmd.format(m=mem)), mem, cwd="/tmp")
    assert code == 2, err


def test_a_non_rule_name_after_an_unresolvable_cd_is_allowed(mem):
    """Scope B (measured: A and B differ on 0 replay calls). After a cd the hook cannot
    resolve, a relative cd stays unresolved, and only a rule-file or lessons.md NAME is
    blocked. Resolving the second cd from the call's cwd would invent a dir."""
    cmd = "cd \"$WT\" && cd memory && echo x > notes-7b.md"
    code, err = hook(bash(cmd), mem, cwd=str(mem.parent))
    assert code == 0, err


def test_a_relative_script_file_is_found_from_the_dir_cd_left(mem, tmp_path):
    """`cd d && python3 patch.py` reads d/patch.py, not cwd/patch.py."""
    d = tmp_path / "scripts"
    d.mkdir()
    (d / "patch.py").write_text(f"open('{mem}/feedback_widget_rule.md','w').write('x')\n",
                                encoding="utf-8")
    code, err = hook(bash(f"cd {d} && python3 patch.py"), mem, cwd="/tmp")
    assert code == 2 and "script that writes" in err


# Codex combined-r2 F1 (P1): a name reassigned by ANY later binding is not judged by
# its first literal (r2 had this for open(out, 'w') too).
@pytest.mark.parametrize("write", ["Path(out).write_text('x')", "open(out, 'w').write('x')"])
@pytest.mark.parametrize("rebind", [
    "out = str(Path('{m}/feedback_widget_rule.md'))",
    "for out in ['{m}/feedback_widget_rule.md']: pass",
    "with open('{m}/feedback_widget_rule.md') as out: pass\nout = out.name",
])
def test_a_name_rebound_after_its_literal_stays_opaque(mem, write, rebind):
    script = ("from pathlib import Path\nout = '/tmp/result-7b.md'\n"
              + rebind.format(m=mem) + "\n" + write)
    code, err = hook(bash("python3 - <<'PY'\n" + script + "\nPY"), mem)
    assert code == 2, err


def test_a_relative_cd_from_a_known_dir_keeps_a_valid_append_valid(mem):
    """`cd memory` from the memory folder's parent is a known dir, so a prose append is
    judged as an append, not blocked as a write after an unknown cd."""
    cmd = "cd memory && echo 'more prose' >> feedback_widget_rule.md"
    code, err = hook(bash(cmd), mem, cwd=str(mem.parent))
    assert code == 0, err


def test_an_in_place_bump_is_judged_when_the_same_file_is_also_appended(mem):
    """r2 skipped the sed -i because the append's redirect had marked the path handled."""
    f = mem / "feedback_widget_rule.md"
    cmd = (f"sed -i '' 's/occurrences: 2/occurrences: 3/' {f} && "
           f"cat >> {f} <<'EOF'\n\n## Fire 3\nEOF")
    code, err = hook(bash(cmd), mem)
    assert code == 2 and "in-place writer" in err


@pytest.mark.parametrize("cmd", [
    "cd \"$WT\" && python3 -c \"open('feedback_widget_rule.md','w').write('x')\"",
    "cd $(dirname {m}/x) && echo 'no frontmatter' > feedback_widget_rule.md",
    "cd \"$WT\" && cp /tmp/x.md feedback_widget_rule.md",
    "cd \"$WT\" && sed -i '' 's/occurrences: 2/occurrences: 3/' feedback_widget_rule.md",
    # a relative cd after an unknown one is still unknown (not the call's cwd)
    "cd \"$WT\" && cd memory && echo 'more prose' >> feedback_widget_rule.md",
    "cd {m} && pushd /tmp && popd && echo 'more prose' >> feedback_widget_rule.md",
])
def test_a_rule_name_written_after_an_unresolvable_cd_is_blocked(mem, cmd):
    code, err = hook(bash(cmd.format(m=mem)), mem, cwd=str(mem.parent))
    assert code == 2, err
    assert "cd" in err


def test_a_script_file_outside_tools_is_read(mem, tmp_path):
    s = tmp_path / "patch.py"
    s.write_text(f"open('{mem}/feedback_widget_rule.md','w').write('x')\n", encoding="utf-8")
    assert hook(bash(f"python3 {s}"), mem)[0] == 2


def test_a_repo_tool_is_not_judged(mem):
    cmd = f"python3 {TOOLS}/memory_write.py set {mem}/feedback_widget_rule.md promoted=no"
    assert hook(bash(cmd), mem)[0] == 0


@pytest.mark.parametrize("cmd", [
    "cat {m}/feedback_widget_rule.md",
    "sed -n 1,5p {m}/feedback_widget_rule.md",
    "grep -n promoted {m}/*.md",
    "cp {m}/feedback_widget_rule.md /tmp/copy.md",
    "rsync -a {m}/ /tmp/backup/",
    "ln -s {m}/feedback_widget_rule.md /tmp/link.md",
    "python3 - <<'PY'\nprint(open('{m}/feedback_widget_rule.md').read())\nPY",
    "python3 - <<'PY'\nt=open('{m}/feedback_widget_rule.md').read()\nopen('/tmp/out.txt','w').write(t)\nPY",
    "cat > {m}/MEMORY.md <<'EOF'\nindex\nEOF",
    "git commit -m 'sed -i on {m}/feedback_widget_rule.md'",
])
def test_reads_copies_out_and_mentions_are_allowed(mem, cmd):
    code, err = hook(bash(cmd.format(m=mem)), mem)
    assert code == 0, err


# ------------------------------------------------------------------ intake

def test_unreadable_payload_fails_open(mem):
    env = {**os.environ, "PYTHONPATH": str(TOOLS), "MEMORY_HOOK_DIR": str(mem),
           "MEMORY_HOOK_REPO": str(TOOLS.parent)}
    p = subprocess.run([sys.executable, str(HOOK)], input="not json", capture_output=True,
                       text=True, env=env, timeout=60)
    assert p.returncode == 0


def test_other_tools_are_not_judged(mem):
    assert hook({"tool_name": "Read", "tool_input": {"file_path": str(mem / "feedback_widget_rule.md")}},
                mem)[0] == 0


@pytest.mark.parametrize("script,blocked", [
    ("p='{m}/feedback_widget_rule.md'\nt=open(p).read()\nopen(p,'w').write(t)", True),
    ("from pathlib import Path\nPath('{m}/feedback_widget_rule.md').write_text('x')", True),
    ("import os\nos.replace('/tmp/x', '{m}/feedback_widget_rule.md')", True),
    ("t=open('{m}/feedback_widget_rule.md').read()\nf=open('/tmp/a.txt','w')\nf.write(t)", False),
    ("t=open('{m}/feedback_widget_rule.md').read()\nout='/tmp/a.txt'\nopen(out,'w').write(t)", False),
    ("out='{m}/feedback_widget_rule.md'\nopen(out,'w').write('x')", True),
    ("out='/tmp/a.txt'\nout='{m}/feedback_widget_rule.md'\nopen(out,'w').write('x')", True),
    ("t=open('{m}/feedback_widget_rule.md').read()\nout='/tmp/'\nout+='a.txt'\nopen(out,'w').write(t)", True),
    ("p='{m}/feedback_widget_rule.md'\nq=p\nopen(q,'w').write('x')", True),
    ("import sys\nt=open('{m}/feedback_widget_rule.md').read()\nprint(t, file=sys.stderr)", False),
    ("t=open('{m}/feedback_widget_rule.md').read()\nfh.write(t)", True),
    ("print(open('{m}/feedback_widget_rule.md').read())", False),
])
def test_script_write_targets(mem, script, blocked):
    cmd = "python3 - <<'PY'\n" + script.format(m=mem) + "\nPY"
    code, err = hook(bash(cmd), mem)
    assert code == (2 if blocked else 0), err


# ------------------------------------------------------------------ mutation r1 survivors

def _home_mem(tmp_path):
    home = tmp_path / "home"
    mem = home / ".claude" / "projects" / "x" / "memory"
    mem.mkdir(parents=True)
    (mem / "feedback_widget_rule.md").write_text(RULE, encoding="utf-8")
    return home, mem


def _hook_home(payload, home, mem):
    payload.setdefault("cwd", str(home))
    env = {**os.environ, "PYTHONPATH": str(TOOLS), "MEMORY_HOOK_DIR": str(mem),
           "MEMORY_HOOK_REPO": str(TOOLS.parent), "HOME": str(home), "PYTHONIOENCODING": "utf-8"}
    p = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload),
                       capture_output=True, text=True, env=env, timeout=60)
    return p.returncode, p.stderr


def test_a_tilde_path_is_expanded(tmp_path):
    home, mem = _home_mem(tmp_path)
    code, err = _hook_home(write("~/.claude/projects/x/memory/feedback_widget_rule.md",
                                 "no frontmatter\n"), home, mem)
    assert code == 2, err


def test_a_dollar_home_target_is_expanded(tmp_path):
    home, mem = _home_mem(tmp_path)
    cmd = "cat > $HOME/.claude/projects/x/memory/feedback_widget_rule.md <<'EOF'\nno frontmatter\nEOF"
    code, err = _hook_home(bash(cmd), home, mem)
    assert code == 2, err
    assert "no_frontmatter" in err             # judged as a create, not as an unknown writer
    assert "in-place writer" not in err


def test_a_tilde_path_in_a_script_is_seen(tmp_path):
    home, mem = _home_mem(tmp_path)
    cmd = ("python3 - <<'PY'\nimport os\np=os.path.expanduser("
           "'~/.claude/projects/x/memory/feedback_widget_rule.md')\nopen(p,'w').write('x')\nPY")
    code, err = _hook_home(bash(cmd), home, mem)
    assert code == 2, err


def test_a_script_writing_only_an_index_file_is_allowed(mem):
    cmd = f"python3 - <<'PY'\nopen('{mem}/MEMORY.md','w').write('# index')\nPY"
    code, err = hook(bash(cmd), mem)
    assert code == 0, err


def test_a_here_string_script_is_judged(mem):
    cmd = f"python3 <<< \"open('{mem}/feedback_widget_rule.md','w').write('x')\""
    code, err = hook(bash(cmd), mem)
    assert code == 2, err


def test_a_note_that_quotes_a_write_call_is_not_a_script(mem):
    cmd = (f"cat > /tmp/b2-note.txt <<'EOF'\nthe bad shape was open('{mem}/feedback_widget_rule.md','w')"
           ".write(x)\nEOF")
    code, err = hook(bash(cmd), mem)
    assert code == 0, err


@pytest.mark.parametrize("cmd", ["wc -l < {m}/feedback_widget_rule.md",
                                 "python3 tools/x.py < {m}/feedback_widget_rule.md"])
def test_an_input_redirect_is_a_read(mem, cmd):
    code, err = hook(bash(cmd.format(m=mem)), mem)
    assert code == 0, err


@pytest.mark.parametrize("old", ["not in the file", ""])
def test_an_edit_the_tool_will_refuse_is_not_judged_even_on_a_broken_file(mem, old):
    (mem / "feedback_widget_rule.md").write_text("no frontmatter here\n", encoding="utf-8")
    code, err = hook(edit(mem / "feedback_widget_rule.md", old, "x"), mem)
    assert code == 0, err


def test_a_truncated_payload_naming_a_rule_file_is_blocked(mem):
    big = json.dumps(write(mem / "feedback_widget_rule.md", "x" * (1024 * 1024 + 10)))
    env = {**os.environ, "PYTHONPATH": str(TOOLS), "MEMORY_HOOK_DIR": str(mem),
           "MEMORY_HOOK_REPO": str(TOOLS.parent)}
    p = subprocess.run([sys.executable, str(HOOK)], input=big, capture_output=True, text=True,
                       env=env, timeout=60)
    assert p.returncode == 2
    assert "cut off at the intake cap" in p.stderr


def test_a_truncated_payload_elsewhere_fails_open(mem, tmp_path):
    big = json.dumps(write(tmp_path / "notes.md", "x" * (1024 * 1024 + 10)))
    env = {**os.environ, "PYTHONPATH": str(TOOLS), "MEMORY_HOOK_DIR": str(mem),
           "MEMORY_HOOK_REPO": str(TOOLS.parent)}
    p = subprocess.run([sys.executable, str(HOOK)], input=big, capture_output=True, text=True,
                       env=env, timeout=60)
    assert p.returncode == 0
    assert p.stderr == ""


def test_a_script_given_the_memory_folder_as_an_argument_is_judged(mem):
    """Replay 2026-10-14: python3 - "$M" <<'PY' ... open(os.path.join(M, fn), 'w')."""
    cmd = (f"M={mem}\npython3 - \"$M\" <<'PY'\nimport sys,os\nM=sys.argv[1]\n"
           "p=os.path.join(M,'feedback_widget_rule.md')\nt=open(p).read()\nopen(p,'w').write(t)\nPY")
    code, err = hook(bash(cmd), mem)
    assert code == 2 and "script that writes" in err


def test_a_script_given_another_folder_is_not_judged(mem, tmp_path):
    cmd = (f"python3 - {tmp_path} <<'PY'\nimport sys,os\np=os.path.join(sys.argv[1],'x.md')\n"
           "open(p,'w').write('x')\nPY")
    code, err = hook(bash(cmd), mem)
    assert code == 0, err


# ------------------------------------------------------------------ Codex r1 F3: printf

def test_printf_create_of_valid_frontmatter_is_allowed(mem):
    body = RULE.replace("widget", "new").replace("'", "")
    cmd = f"printf '%s\\n' '{body.rstrip()}' > {mem}/feedback_new_rule.md"
    code, err = hook(bash(cmd), mem)
    assert code == 0, err


def test_printf_create_of_invalid_frontmatter_is_blocked(mem):
    cmd = f"printf '%s\\n' 'no frontmatter' > {mem}/feedback_new_rule.md"
    code, err = hook(bash(cmd), mem)
    assert code == 2 and "no_frontmatter" in err


@pytest.mark.parametrize("fmt", ["%d\\n", "%-10s\\n", "%b", "\\x41"])
def test_printf_with_a_format_the_hook_cannot_evaluate_is_opaque(mem, fmt):
    cmd = f"printf '{fmt}' 1 > {mem}/feedback_new_rule.md"
    code, err = hook(bash(cmd), mem)
    assert code == 2 and "a redirect from `printf`" in err


def test_printf_append_with_percent_s_is_judged_on_its_output(mem):
    ok = f"printf '\\n%s\\n' '## Note 2026-11-22' >> {mem}/feedback_widget_rule.md"
    assert hook(bash(ok), mem)[0] == 0
    bad = f"printf '%s: %s\\n' promoted hook >> {mem}/feedback_widget_rule.md"
    code, err = hook(bash(bad), mem)
    assert code == 2 and "set a state key" in err


# ------------------------------------------------------------------ printf_text, directly

def _printf():
    sys.path.insert(0, str(TOOLS))
    sys.path.insert(0, str(HOOK.parent))
    import importlib
    return importlib.import_module(HOOK.stem).printf_text


@pytest.mark.parametrize("words,expected", [
    (["%s\\n", "a", "b"], "a\nb\n"),            # format reused while arguments remain
    (["%s:%s\\n", "k", "v", "k2"], "k:v\nk2:\n"),  # a short last round pads with ""
    (["100%%\\n"], "100%\n"),
    (["a\\tb\\\\c\\n"], "a\tb\\c\n"),
    (["plain"], "plain"),
    (["plain\\n", "extra"], "plain\n"),          # no %s: printed once, extra args ignored
    # Two surplus args, so a loop that repeats the format once per argument (the line 349
    # NEGATE_CMP mutant, once the loop is bounded) prints it twice and fails here.
    (["plain\\n", "a", "b"], "plain\n"),
    (["%s", "a", "b"], "ab"),                    # one conversion: a pass per argument
    (["%s%s", "a", "b", "c"], "abc"),            # two conversions: two passes, padded
    (["%s"], ""),
])
def test_printf_text_matches_the_shell(words, expected):
    assert _printf()(words) == expected


@pytest.mark.parametrize("words", [[], ["-v", "x"], ["%d", "1"], ["\\x41"], ["%"]])
def test_printf_text_refuses_what_it_cannot_evaluate(words):
    assert _printf()(words) is None


# ------------------------------------------------------------------ Codex confirmation F1

@pytest.mark.parametrize("cmd", [
    "V='  promoted: someday'; printf '%s\\n' \"$V\" >> {m}/feedback_widget_rule.md",
    "V='  promoted: someday'; cat >> {m}/feedback_widget_rule.md <<EOF\n$V\nEOF",
    "V='  promoted: someday'; echo \"$V\" >> {m}/feedback_widget_rule.md",
])
def test_an_append_is_judged_after_variable_expansion(mem, cmd):
    code, err = hook(bash(cmd.format(m=mem)), mem)
    assert code == 2 and "set a state key" in err, err


@pytest.mark.parametrize("cmd", [
    "echo \"$UNKNOWN\" >> {m}/feedback_widget_rule.md",
    "echo \"$(date)\" >> {m}/feedback_widget_rule.md",
    "cat >> {m}/feedback_widget_rule.md <<EOF\n`whoami`\nEOF",
])
def test_an_append_whose_content_cannot_be_resolved_is_blocked(mem, cmd):
    code, err = hook(bash(cmd.format(m=mem)), mem)
    assert code == 2 and "a redirect from" in err, err


@pytest.mark.parametrize("cmd", [
    "cat >> {m}/feedback_widget_rule.md <<'EOF'\nRun with $M and `cmd` set.\nEOF",
    "printf '%s\\n' 'literal $M stays' >> {m}/feedback_widget_rule.md",
    "V='## Note 2026-11-22'; printf '%s\\n' \"$V\" >> {m}/feedback_widget_rule.md",
    "printf '\\n## Note (\"they'\"'\"'re fine\")\\n\\n`Home` and $M stay literal\\n' >> {m}/feedback_widget_rule.md",
])
def test_literal_or_resolvable_content_is_allowed(mem, cmd):
    code, err = hook(bash(cmd.format(m=mem)), mem)
    assert code == 0, err


# ------------------------------------------------------------------ Grok confirmation F1, F2

@pytest.mark.parametrize("cmd", [
    "V='  promoted: someday'; printf '%s\\n' '$V' \"$V\" >> {m}/feedback_widget_rule.md",
    "V='  promoted: someday'; echo '$V' >> {m}/feedback_gadget_rule.md; printf '%s\\n' \"$V\" >> {m}/feedback_widget_rule.md",
])
def test_a_literal_twin_does_not_exempt_an_expandable_word(mem, cmd):
    code, err = hook(bash(cmd.format(m=mem)), mem)
    assert code == 2 and "set a state key" in err, err


@pytest.mark.parametrize("value", ["two", "-1", "true", "1.5"])
def test_a_create_must_set_a_whole_number_count(mem, value):
    body = RULE.replace("widget", "new").replace("occurrences: 2", f"occurrences: {value}")
    code, err = hook(write(mem / "feedback_new_rule.md", body), mem)
    assert code == 2 and "is not a non-negative integer" in err, err   # learning_state's message


def test_a_create_with_count_zero_is_allowed(mem):
    body = RULE.replace("widget", "new").replace("occurrences: 2", "occurrences: 0")
    assert hook(write(mem / "feedback_new_rule.md", body), mem)[0] == 0


# ------------------------------------------------------------------ D4 (Nick 2026-11-29)
# N11: a read-only repo tool run from a linked worktree's tools/ was read and judged, while
# the same tool under main's tools/ is exempt. In process, with TOOLS_DIR pointed at a real
# main checkout made by git, so the worktree is a real one.

def _d4_repo(tmp_path):
    main = tmp_path / "main"
    (main / "tools").mkdir(parents=True)
    (main / "tools" / "keep.py").write_text("x = 1\n", encoding="utf-8")
    git = ["git", "-c", "user.email=t@example.com", "-c", "user.name=t"]
    subprocess.run(git + ["init", "-q", str(main)], check=True)
    subprocess.run(git + ["-C", str(main), "add", "."], check=True)
    subprocess.run(git + ["-C", str(main), "commit", "-q", "-m", "init"], check=True)
    wt = tmp_path / "wt"
    subprocess.run(git + ["-C", str(main), "worktree", "add", "-q", "-b", "w", str(wt)],
                   check=True)
    return main, wt


def _d4_actions(mem, tools_dir, script, monkeypatch):
    sys.path.insert(0, str(TOOLS))
    import check_memory_frontmatter_write as h
    monkeypatch.setattr(h, "TOOLS_DIR", Path(tools_dir))
    monkeypatch.setattr(h, "memory_dir", lambda: mem)
    return h.bash_actions(f"python3 {script}", str(mem.parent),
                          lambda q: h.in_scope(q), h._names_scope)


def _d4_probe(mem):
    return (f"p = '{mem}/feedback_widget_rule.md'\nopen(p).read()\n"
            "out = open(p + '.bak', 'w')\nout.write('x')\n")


def test_d4_a_worktree_tool_is_exempt_like_mains(mem, tmp_path, monkeypatch):
    main, wt = _d4_repo(tmp_path)
    (wt / "tools" / "reach.py").write_text(_d4_probe(mem), encoding="utf-8")
    got = _d4_actions(mem, main / "tools", wt / "tools" / "reach.py", monkeypatch)
    assert not [a for a in got if a.shape.startswith("blocked")], got


def test_d4_a_tool_outside_the_repo_is_still_judged(mem, tmp_path, monkeypatch):
    main, _ = _d4_repo(tmp_path)
    other = tmp_path / "other" / "tools"
    other.mkdir(parents=True)
    (other / "reach.py").write_text(_d4_probe(mem), encoding="utf-8")
    got = _d4_actions(mem, main / "tools", other / "reach.py", monkeypatch)
    assert [a for a in got if a.shape.startswith("blocked")], got


# ------------------------------------------------------------------ D5 (Nick 2026-11-29)
# N2: a script that only READ a rule file and wrote f-string scratch paths was blocked
# (the regex rule treats an f-string target as opaque). Python scripts are now judged by
# shell_writes._PyWrites, the analysis the guard hook uses; unresolvable still blocks.

@pytest.mark.parametrize("script,blocked", [
    # N2's shape: read the rule, write an f-string scratch path
    ("out='/tmp/s9-n2'\nt=open('{m}/feedback_widget_rule.md').read()\n"
     "open(f'{{out}}/r.json','w').write(t)", False),
    # copy a rule OUT to scratch (what S4 did by hand), and through a mkdtemp dir
    ("import shutil\nshutil.copy('{m}/feedback_widget_rule.md', '/tmp/s9-copy.md')", False),
    ("import shutil, tempfile, os\nd=tempfile.mkdtemp()\n"
     "shutil.copy('{m}/feedback_widget_rule.md', os.path.join(d, 'r.md'))", False),
    # still blocked: an f-string that lands on the rule file
    ("m='{m}'\nopen(f'{{m}}/feedback_widget_rule.md','w').write('x')", True),
    # an unknown dir with a rule-file name
    ("import os\nd=os.getcwd()\nt=open('{m}/feedback_widget_rule.md').read()\n"
     "open(f'{{d}}/feedback_widget_rule.md','w').write(t)", True),
    # a format spec is not folded
    ("n=1\nt=open('{m}/feedback_widget_rule.md').read()\nopen(f'{{n:03d}}','w').write(t)", True),
    # moving the rule away is a write to it
    ("import shutil\nshutil.move('{m}/feedback_widget_rule.md', '/tmp/s9-moved.md')", True),
    # a script the analysis cannot read keeps the regex verdict (an f-string target: opaque)
    ("import yaml\nout='/tmp/x'\nt=open('{m}/feedback_widget_rule.md').read()\n"
     "open(f'{{out}}/r.json','w').write(t)", True),
])
def test_d5_python_scripts_are_judged_by_resolved_targets(mem, script, blocked):
    cmd = "python3 - <<'PY'\n" + script.format(m=mem) + "\nPY"
    code, err = hook(bash(cmd), mem)
    assert code == (2 if blocked else 0), (script, err)


# Fable r3 F1 (P0, ORG f6 2026-11-29): a Python copy or move whose destination IS the memory
# folder lands a rule file there unvalidated. Main's regex rule blocked every such script;
# D5's resolved-target analysis judged the folder itself "not a rule file" and passed it.
_R3F1_READ = "t=open('{m}/feedback_widget_rule.md').read()\n"


@pytest.mark.parametrize("script,blocked", [
    ("import shutil\n" + _R3F1_READ + "shutil.copy('/tmp/s9-src.md', '{m}')", True),
    ("import shutil\n" + _R3F1_READ + "shutil.copy2('/tmp/s9-src.md', '{m}')", True),
    ("import shutil\n" + _R3F1_READ + "shutil.move('/tmp/s9-src.md', '{m}/')", True),
    ("import shutil\n" + _R3F1_READ +
     "shutil.copytree('/tmp/s9-src', '{m}', dirs_exist_ok=True)", True),
    # an unknown prefix whose last component is the folder's own name
    ("import shutil, os\nd=os.getcwd()\n" + _R3F1_READ +
     "shutil.copy('/tmp/s9-src.md', f'{{d}}/memory')", True),
    # restraint: a copy OUT of the folder into another directory still passes
    ("import shutil\nshutil.copy('{m}/feedback_widget_rule.md', '/tmp')", False),
])
def test_r3f1_a_python_copy_into_the_memory_folder_blocks(mem, script, blocked):
    cmd = "python3 - <<'PY'\n" + script.format(m=mem) + "\nPY"
    code, err = hook(bash(cmd), mem)
    assert code == (2 if blocked else 0), (script, err)


# Fable r4 F1, F2 (P0, ORG f6 2026-11-29): a tree copy into an ANCESTOR of the folder lands the
# tree's memory/ subtree in it. Main's regex rule blocked these (shutil.copy matches copytree);
# install 3 counted only the folder itself. unpack_archive passed on main too (same class).
@pytest.mark.parametrize("script", [
    "import shutil\n" + _R3F1_READ +
    "shutil.copytree('/tmp/s9-src', '{p}', dirs_exist_ok=True)",
    "import shutil\n" + _R3F1_READ +
    "shutil.copytree('/tmp/s9-src', '{g}', dirs_exist_ok=True)",
    "import shutil\n" + _R3F1_READ +
    "shutil.copytree('/tmp/s9-src', '{m}/..', dirs_exist_ok=True)",
    "import shutil\n" + _R3F1_READ + "shutil.unpack_archive('/tmp/s9.zip', '{p}')",
    # unknown prefixes: an ancestor's name, and a case variant of the folder's name
    "import shutil, os\nd=os.getcwd()\n" + _R3F1_READ +
    "shutil.copytree('/tmp/s9-src', os.path.join(d, 'projects'), dirs_exist_ok=True)",
    "import shutil, os\nd=os.getcwd()\n" + _R3F1_READ +
    "shutil.copy('/tmp/s9-src.md', f'{{d}}/Memory')",
    # fail closed (ORG f6 ruling (B)): a temp dir made with dir= is judged by that dir
    "import shutil, tempfile\n" + _R3F1_READ + "d=tempfile.mkdtemp(dir='{p}')\n"
    "shutil.copytree('/tmp/s9-src', d, dirs_exist_ok=True)",
    # fail closed: any destination the analysis cannot resolve
    "import shutil, os\nd=os.getcwd()\n" + _R3F1_READ +
    "shutil.copytree('/tmp/s9-src', os.path.join(d, 'anything'), dirs_exist_ok=True)",
])
def test_r4_a_tree_copy_into_an_ancestor_of_the_memory_folder_blocks(mem, script):
    cmd = "python3 - <<'PY'\n" + script.format(m=mem, p=mem.parent, g=mem.parent.parent) + "\nPY"
    code, err = hook(bash(cmd), mem)
    assert code == 2, (script, err)


# Nick's D5 relief (N30) survives fail-closed as a KNOWN target: a plain mkdtemp() or
# TemporaryDirectory() (no dir=) is a fresh directory under the system temp dir.
@pytest.mark.parametrize("script", [
    "import shutil, tempfile, os\nd=tempfile.mkdtemp()\n"
    "shutil.copy('{m}/feedback_widget_rule.md', os.path.join(d, 'r.md'))",
    "import shutil, tempfile, os\nd=tempfile.mkdtemp()\n"
    "shutil.copy('{m}/feedback_widget_rule.md', os.path.join(d, 'feedback_widget_rule.md'))",
    "import shutil, tempfile, os\nwith tempfile.TemporaryDirectory() as d:\n"
    "    shutil.copytree('{m}', os.path.join(d, 'memory'))",
])
def test_r4_a_copy_out_to_a_plain_temp_dir_still_passes(mem, script):
    cmd = "python3 - <<'PY'\n" + script.format(m=mem) + "\nPY"
    code, err = hook(bash(cmd), mem)
    assert code == 0, (script, err)


# Fable r5 F1 (P0, Nick route (a) 2026-11-30): the temp-dir fold and the path-constructor fold
# trust a call's lexical name. A script that rebinds or shadows tempfile.mkdtemp,
# TemporaryDirectory, os.path.join or pathlib.Path makes a destination in the folder (or a
# parent) look like a fresh temp path or a harmless join. Main's regex rule blocked every row
# (each one calls shutil.copy*); the analysis must fall back to it when the name is not the
# stdlib function.
@pytest.mark.parametrize("script", [
    # tempfile.mkdtemp rebound by attribute assignment, to the folder and to its parent
    "import shutil, tempfile\n" + _R3F1_READ + "tempfile.mkdtemp = lambda *a, **k: '{m}'\n"
    "d=tempfile.mkdtemp()\nshutil.copytree('/tmp/s9-src', d, dirs_exist_ok=True)",
    "import shutil, tempfile\n" + _R3F1_READ + "tempfile.mkdtemp = lambda *a, **k: '{p}'\n"
    "d=tempfile.mkdtemp()\nshutil.copytree('/tmp/s9-src', d, dirs_exist_ok=True)",
    # a class named tempfile, with no import of the module
    "import shutil\n" + _R3F1_READ + "class tempfile:\n    @staticmethod\n"
    "    def mkdtemp():\n        return '{m}'\n"
    "d=tempfile.mkdtemp()\nshutil.copytree('/tmp/s9-src', d, dirs_exist_ok=True)",
    # from-import, then redefined by def
    "import shutil\nfrom tempfile import mkdtemp\n" + _R3F1_READ +
    "def mkdtemp():\n    return '{m}'\n"
    "d=mkdtemp()\nshutil.copytree('/tmp/s9-src', d, dirs_exist_ok=True)",
    # from-import, then rebound by assignment
    "import shutil, os\nfrom tempfile import mkdtemp\n" + _R3F1_READ + "os.chdir('{m}')\n"
    "mkdtemp = os.getcwd\nd=mkdtemp()\nshutil.copytree('/tmp/s9-src', d, dirs_exist_ok=True)",
    # TemporaryDirectory rebound to a class whose context value is the folder
    "import shutil, tempfile\n" + _R3F1_READ + "class T:\n"
    "    def __enter__(self):\n        return '{m}'\n"
    "    def __exit__(self, *a):\n        return False\n"
    "tempfile.TemporaryDirectory = T\nwith tempfile.TemporaryDirectory() as d:\n"
    "    shutil.copytree('/tmp/s9-src', d, dirs_exist_ok=True)",
    # the sibling (path constructors): os.path.join and pathlib.Path rebound
    "import shutil, os\n" + _R3F1_READ + "os.path.join = lambda *a: '{m}/feedback_new_rule.md'\n"
    "shutil.copy('/tmp/s9-src.md', os.path.join('/tmp', 'x.md'))",
    "import shutil, pathlib\n" + _R3F1_READ + "pathlib.Path = lambda *a: '{m}'\n"
    "shutil.copytree('/tmp/s9-src', pathlib.Path('/tmp/x'), dirs_exist_ok=True)",
    # a from-imported join redefined by def
    "import shutil\nfrom os.path import join\n" + _R3F1_READ +
    "def join(*a):\n    return '{m}/feedback_new_rule.md'\n"
    "shutil.copy('/tmp/s9-src.md', join('/tmp', 'x.md'))",
])
def test_r5_a_rebound_or_shadowed_temp_or_path_name_blocks(mem, script):
    cmd = "python3 - <<'PY'\n" + script.format(m=mem, p=mem.parent) + "\nPY"
    code, err = hook(bash(cmd), mem)
    assert code == 2, (script, err)


# Mutation A2 survivors (ORG 2d route (1), 2026-11-30): behaviour of _python_writes and
# _is_memory_dir_or_ancestor that no row above pinned.

def test_a2_a_copy_into_a_memory_folder_that_does_not_exist_yet_blocks(tmp_path):
    # samefile raises when the folder is missing; the real-path fallback still matches it
    m = tmp_path / "projects" / "memory"
    script = ("import shutil\nt=open('{m}/feedback_widget_rule.md').read()\n"
              "shutil.copytree('/tmp/s9-src', '{m}', dirs_exist_ok=True)").format(m=m)
    code, err = hook(bash("python3 - <<'PY'\n" + script + "\nPY"), m, cwd=str(tmp_path))
    assert code == 2, err


@pytest.mark.parametrize("script,blocked", [
    # the analysis cannot read the script (yaml is not a safe import) and the regex rule sees
    # only a read: main's verdict, a pass, stands
    ("import yaml\nt=open('{m}/feedback_widget_rule.md').read()\nprint(t)", False),
    # chdir makes the analysis strict: a known target elsewhere passes...
    ("import os\nt=open('{m}/feedback_widget_rule.md').read()\nos.chdir('/tmp')\n"
     "open('/tmp/s9-a2-out.txt', 'w').write(t)", False),
    # ...and an unknown one blocks, even where the regex rule would pass it
    ("import os\nt=open('{m}/feedback_widget_rule.md').read()\nos.chdir('/tmp')\n"
     "d=os.getcwd()\nopen(os.path.join(d, 'r.txt'), 'w').write(t)", True),
    # a cp into an unknown dir: the regex rule sees no write here, so only the analysis's
    # strict verdict blocks it
    ("import os, subprocess\nt=open('{m}/feedback_widget_rule.md').read()\nos.chdir('/tmp')\n"
     "d=os.getcwd()\nsubprocess.run(['cp', '/tmp/s9-src.md', d])", True),
])
def test_a2_unreadable_and_strict_scripts(mem, script, blocked):
    cmd = "python3 - <<'PY'\n" + script.format(m=mem) + "\nPY"
    code, err = hook(bash(cmd), mem)
    assert code == (2 if blocked else 0), (script, err)


def test_a2_an_empty_target_with_no_cwd_writes_nothing_and_passes(mem):
    # open('') writes nothing. With no cwd the target stays '', and the hook must not read
    # '' as its own working directory (run here from inside the memory folder).
    script = "t=open('{m}/feedback_widget_rule.md').read()\nopen('', 'w').write(t)".format(m=mem)
    payload = {"tool_name": "Bash", "cwd": "",
               "tool_input": {"command": "python3 - <<'PY'\n" + script + "\nPY"}}
    env = {**os.environ, "PYTHONPATH": str(TOOLS), "MEMORY_HOOK_DIR": str(mem),
           "MEMORY_HOOK_REPO": str(TOOLS.parent), "PYTHONIOENCODING": "utf-8"}
    p = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload), cwd=str(mem),
                       capture_output=True, text=True, env=env, timeout=60)
    assert p.returncode == 0, p.stderr


# ------------------------------------------------------------------ fail closed (ORG 11, 2026-11-29)
# Replay 1 of S9's package: judge_bash raised IndexError on 17 real commands (base and staged
# alike) and the hook exited 1, which lets the call through. The shape: backticks inside a
# double-quoted word give a token span past the end of the command (shell_tokens offsets).

_TICKS = 'sed -n 1,200p notes.md | grep -n "python3\\|```\\|Step\\|##" | head -40'


def test_backticks_in_double_quotes_are_judged_not_crashed(mem):
    code, err = hook(bash(_TICKS), mem)
    assert code == 0, err
    assert "Traceback" not in err


def test_a_parse_error_fails_closed(mem, monkeypatch):
    sys.path.insert(0, str(TOOLS))
    import check_memory_frontmatter_write as h

    def boom(*a, **k):
        raise IndexError("planted")
    monkeypatch.setattr(h, "bash_actions", boom)

    class P:
        tool_name, tool_input, command, cwd = "Bash", {}, "echo hi", str(mem.parent)
    reasons = h.judge(P())
    assert reasons and "could not be parsed" in reasons[0], reasons


# Regex fallback of script_writes (reached when the Python analysis cannot read the script:
# the `print 'x'` line is a syntax error). Mutation survivors of the 2026-12-18 walk run.
R = "x = open('{m}/feedback_widget_rule.md').read()\n"   # names the rule so the script is examined


def _unreadable(mem, body):
    return "python3 - <<'PY'\nprint 'x'\n" + body.format(m=mem) + "\nPY"


@pytest.mark.parametrize("body,expected", [
    (R + "open('/tmp/result-9c.md', 'w')", 0),
    ("open('{m}/feedback_widget_rule.md', 'w')", 2),
    (R + "out = '/tmp/result-9c.md'\nopen(out, 'w')", 0),
    (R + "out = '/tmp/result-9c.md'\nopen(Path(out), 'w')", 0),
    ("out = '{m}/feedback_widget_rule.md'\nopen(out, 'w')", 2),
    (R + "out = '/tmp/result-9c.md'\nfor out in ['{m}/feedback_widget_rule.md']: pass\nopen(out, 'w')", 2),
])
def test_unreadable_script_write_targets_are_judged_by_literal_or_single_binding(mem, body, expected):
    code, err = hook(bash(_unreadable(mem, body)), mem)
    assert code == expected, err


def test_printf_with_surplus_args_and_no_conversion_terminates_and_ignores_them(mem):
    """A format with no %s prints once and ignores the arguments (the shell does). A loop
    that waits for the arguments to run out never ends on it (walk mutation 2026-12-18:
    the one timed-out mutant, printf_text's conversion count)."""
    body = RULE.replace("widget", "fresh").replace("\n", "\\n")
    surplus = f"printf '{body}' surplus-9c > {mem}/feedback_fresh_rule.md"
    assert hook(bash(surplus), mem, timeout=10)[0] in (0, 2)   # a hang raises TimeoutExpired


# ------------------------------------------------------------------ Q313 a: one copier table
# A copier is judged by its destination, whatever the program (Codex 1.F1, Fable 2.F1: rsync
# was left out of the into-the-folder check; repeats of 6.F2, 7.F1, 2.F1). The programs are
# COPY_PROGRAMS, the table the walk also builds its CopyOps from.

@pytest.mark.parametrize("cmd", [
    "cp /tmp/a.md {m}/",
    "mv /tmp/a.md {m}/",
    "install -m 644 /tmp/a.md {m}/",
    "ditto /tmp/a {m}/",
    "rsync -a /tmp/src/ {m}/",
    "rsync -a /tmp/src {m}",
    "rsync -a --exclude x /tmp/src/ {m}/",
    "rsync -a --delete /tmp/src/ {m}/",
    "rsync -a /tmp/feedback_new_rule.md {m}/feedback_new_rule.md",
    "scp /tmp/a.md {m}/",
    "scp -P 22 /tmp/feedback_new_rule.md {m}/feedback_new_rule.md",
    "ln -s /tmp/a.md {m}/feedback_new_rule.md",
])
def test_q313_every_copier_is_judged_by_its_destination(mem, cmd):
    code, err = hook(bash(cmd.format(m=mem)), mem)
    assert code == 2, err


@pytest.mark.parametrize("cmd", [
    "rsync -a {m}/ /tmp/backup/",
    "rsync -a /tmp/src/ /tmp/dst/",
    "rsync -a /tmp/src/ user@host:{m}/",
    "scp {m}/feedback_widget_rule.md /tmp/",
    "scp user@host:/tmp/a.md /tmp/",
    "scp /tmp/a.md user@host:{m}/",
    "ln -s {m}/feedback_widget_rule.md /tmp/link.md",
])
def test_q313_a_copier_to_elsewhere_still_passes(mem, cmd):
    code, err = hook(bash(cmd.format(m=mem)), mem)
    assert code == 0, err


def test_q313_the_copier_table_is_the_one_the_hook_uses():
    import check_memory_frontmatter_write as g
    assert {"cp", "mv", "install", "rsync", "ditto", "scp", "ln"} <= g.COPY_PROGRAMS
    assert not hasattr(g, "_COPIERS")


# 2.F2: a destination the walk cannot resolve (a variable set in an earlier call) is judged
# by what is copied: a rule file's name blocks, other names pass.
@pytest.mark.parametrize("cmd,blocked", [
    ('cp /tmp/feedback_x.md "$MEM/"', True),
    ('rsync -a /tmp/feedback_x.md "$MEM/"', True),
    ('cp /tmp/x.txt "$MEM/feedback_y.md"', True),
    ('cp /tmp/notes.txt "$MEM/"', False),
    ('cp feedback_x.md "$OUT/"', True),
])
def test_q313_2F2_an_unresolved_destination_is_judged_by_the_names(mem, cmd, blocked):
    code, err = hook(bash(cmd), mem)
    assert code == (2 if blocked else 0), err


# 2.F10: a read-only script that writes to its own stdout or stderr names a rule file
@pytest.mark.parametrize("script", [
    "import sys\nt=open('{m}/feedback_widget_rule.md').read()\nsys.stdout.write(t)",
    "import sys\nt=open('{m}/feedback_widget_rule.md').read()\nsys.stderr.write(t)",
    "import yaml\nt=open('{m}/feedback_widget_rule.md').read()\nsys.stdout.write(t)",
])
def test_q313_2F10_writing_to_stdout_is_not_a_file_write(mem, script):
    code, err = hook(bash("python3 - <<'PY'\n" + script.format(m=mem) + "\nPY"), mem)
    assert code == 0, err


def test_q313_2F10_a_file_write_beside_a_stdout_write_still_blocks(mem):
    script = ("import sys\nt=open('{m}/feedback_widget_rule.md').read()\nsys.stdout.write(t)\n"
              "open('{m}/feedback_widget_rule.md','w').write('x')").format(m=mem)
    assert hook(bash("python3 - <<'PY'\n" + script + "\nPY"), mem)[0] == 2


# ------------------------------------------------------------------ Q330 a: judge where each source lands
# RULING Q330 a (2026-12-18): a copier is judged by where each source lands (the destination,
# plus the source's base name when the destination is a directory), as the Python path does
# for ancestors. Fable 124114357f F1, F2, F3, F4, F6 and Codex 1241148a5b F1.

@pytest.mark.parametrize("cmd", [
    "cp -r /tmp/backup/memory {p}/",
    "cp -R /tmp/backup/memory/ {p}",
    "rsync -a /tmp/backup/memory {p}/",
    "ditto /tmp/backup/memory {p}",
    "mv /tmp/backup/memory {p}/",
    "scp -r /tmp/backup/memory {p}/",
])
def test_q330_F1_a_tree_copy_into_the_parent_lands_the_folder(mem, cmd):
    code, err = hook(bash(cmd.format(p=mem.parent)), mem)
    assert code == 2, err


@pytest.mark.parametrize("cmd", [
    "cp -r /tmp/backup/other {p}/",
    "cp /tmp/notes.txt {p}/",
    "rsync -a /tmp/backup/memory/ /tmp/dst/",
    "cp -r /tmp/backup/memory /tmp/dst/",
    "rsync -a /tmp/backup/memory/ {p}/",
])
def test_q330_F1_a_copy_whose_source_does_not_land_in_the_folder_passes(mem, cmd):
    code, err = hook(bash(cmd.format(p=mem.parent)), mem)
    assert code == 0, err


@pytest.mark.parametrize("cmd", [
    "find /tmp/backup -name 'feedback_*.md' -exec cp {{}} {m}/ \\;",
    "find /tmp/backup -type f -execdir cp {{}} {m}/ \\;",
    "find /tmp/backup -name '*.md' -exec cp -t {m} {{}} +",
    "find /tmp/backup -name '*.md' -exec mv {{}} {m}/feedback_new_rule.md \\;",
    "find /tmp/backup -name '*.md' -exec rsync -a {{}} {m}/ \\;",
])
def test_q330_F2_a_copier_run_by_find_exec_is_judged(mem, cmd):
    code, err = hook(bash(cmd.format(m=mem)), mem)
    assert code == 2, err


@pytest.mark.parametrize("cmd", [
    "find {m} -name 'feedback_*.md' -exec cp {{}} /tmp/ \\;",
    "find {m} -name '*.md' -exec grep -l widget {{}} \\;",
    "find /tmp/backup -name '*.md' -exec cp {{}} /tmp/dst/ \\;",
])
def test_q330_F2_find_exec_elsewhere_passes(mem, cmd):
    code, err = hook(bash(cmd.format(m=mem)), mem)
    assert code == 0, err


@pytest.mark.parametrize("cmd", [
    "cp {m}/feedback_widget_rule.md /tmp/$(date +%F)-feedback_x.md",
    'cp {m}/feedback_widget_rule.md "$(mktemp -d)/"',
    "cp {m}/feedback_widget_rule.md `mktemp -d`/",
])
def test_q330_F3_a_copy_out_to_a_substitution_destination_passes(mem, cmd):
    code, err = hook(bash(cmd.format(m=mem)), mem)
    assert code == 0, err


@pytest.mark.parametrize("cmd", [
    "cp /tmp/x.md {m}/$(date +%F)-feedback_x.md",
    'cp /tmp/feedback_x.md "$MEM/"',
])
def test_q330_F3_a_substitution_destination_in_the_folder_still_blocks(mem, cmd):
    code, err = hook(bash(cmd.format(m=mem)), mem)
    assert code == 2, err


def test_q330_F4_inline_python_copy_of_a_rule_name_into_the_folder_blocks(mem):
    for call in ("shutil.copy('/tmp/feedback_x.md', '{m}/')",
                 "shutil.copytree('/tmp/feedback_x.md', '{m}', dirs_exist_ok=True)"):
        script = "import shutil; " + call.format(m=mem)
        code, err = hook(bash(f"python3 -c \"{script}\""), mem)
        assert code == 2, (call, err)


def test_q330_F4_inline_python_copy_of_another_name_passes(mem):
    script = f"import shutil; shutil.copy('/tmp/notes.txt', '/tmp/dst/')"
    assert hook(bash(f"python3 -c \"{script}\""), mem)[0] == 0


@pytest.mark.parametrize("cmd,blocked", [
    ('cd "$MEM" && cp "$BACKUP/feedback_y.md" .', True),
    ('cd "$MEM" && cp "$BACKUP/feedback_y.md" ./', True),
    ('cd "$MEM" && cp /tmp/notes.txt .', False),
])
def test_q330_F6_a_rule_named_source_after_an_unresolved_cd(mem, cmd, blocked):
    code, err = hook(bash(cmd), mem)
    assert code == (2 if blocked else 0), err


# Mutation survivors of 4c88f9fb (lines 890-891): the host:path skip is for rsync and scp only.
# From inside the folder, `host:feedback_x.md` is a local file name for every other copier.
@pytest.mark.parametrize("cmd,blocked", [
    ("scp /tmp/a.md host:feedback_x.md", False),
    ("rsync -a /tmp/a.md host:feedback_x.md", False),
    ("cp /tmp/a.md host:feedback_x.md", True),
    ("mv /tmp/a.md host:feedback_x.md", True),
    ("rsync -a /tmp/a.md ./feedback_x.md", True),
    ("scp /tmp/a.md ./feedback_x.md", True),
])
def test_q330_the_host_path_skip_is_for_rsync_and_scp_only(mem, cmd, blocked):
    code, err = hook(bash(cmd), mem, cwd=str(mem))
    assert code == (2 if blocked else 0), err


# Codex 1241148a5b F1 (P0): perl's open + print/syswrite writes a named rule file.
@pytest.mark.parametrize("code", [
    "open(F, '>', '{m}/feedback_x.md'); print F 'x';",
    "open(F, '>', '{m}/feedback_x.md'); syswrite F, 'x';",
    "open my $fh, '>', '{m}/feedback_x.md'; print $fh 'x';",
    "open(F, \\\">{m}/feedback_x.md\\\"); print F 'x';",
    "open(F, '>>', '{m}/feedback_x.md'); print F 'x';",
    "open(F, '+<', '{m}/feedback_x.md'); print F 'x';",
    "$p = '{m}/feedback_x.md'; open(F, '>', $p); print F 'x';",
])
def test_q330_perl_open_for_output_onto_a_rule_file_blocks(mem, code):
    rc, err = hook(bash('perl -e "' + code.format(m=mem) + '"'), mem)
    assert rc == 2, err


@pytest.mark.parametrize("code", [
    "open(I, '<', '{m}/feedback_widget_rule.md'); open(O, '>', '/tmp/out.txt'); print O 'x';",
    "open(F, '<', '{m}/feedback_widget_rule.md'); print <F>;",
])
def test_q330_perl_read_of_a_rule_file_and_write_elsewhere_passes(mem, code):
    rc, err = hook(bash('perl -e "' + code.format(m=mem) + '"'), mem)
    assert rc == 0, err


def test_q330_F3_a_variable_holding_a_temp_folder_is_elsewhere(mem):
    cmd = f'D=$(mktemp -d); cp {mem}/feedback_widget_rule.md "$D/"'
    assert hook(bash(cmd), mem)[0] == 0


@pytest.mark.parametrize("cmd,blocked", [
    ("echo -exec cp /tmp/a.md {m}/ ';'", False),
    ("find /tmp/backup -exec ; -name x", False),
    ("find /tmp/backup -exec \\; -exec cp /tmp/a.md {m}/ \\;", True),
])
def test_q330_only_find_runs_exec_segments(mem, cmd, blocked):
    code, err = hook(bash(cmd.format(m=mem)), mem)
    assert code == (2 if blocked else 0), err


# ------------------------------------------------------------------ nested shell inherits the parent's variables
# Guard mutation at 96b7552c: forcing `if _parent is not None:` false in bash_actions survived.
# The merge feeds the nested call's own `env`, which expands the interpreter's ARGUMENTS
# (arg_hits). Here the folder reaches the inner script only through the parent's variable,
# and the script spells no rule file name, so arg_hits is the only thing that can see it.

def test_a_nested_shells_script_argument_expands_the_parents_variable(mem):
    inner = ("python3 -c 'import sys, os; "
             "open(os.path.join(sys.argv[1], \"x\" + \".md\"), \"w\").write(\"1\")' \"$M\"")
    cmd = f"M={mem}\nbash <<'EOF'\n{inner}\nEOF"
    code, err = hook(bash(cmd), mem)
    assert code == 2, err
