"""tests for the shared Bash walk's structured operations (check_memory_frontmatter_write).

write_ops(command, cwd) returns what a command copies or moves, and which scripts it runs
or sources with which arguments, as data. Built 2026-12-17 (design-page guard redesign, owner
ruling "Redesign guard now"): two rounds of review found under-blocks that came from each
guard re-parsing command text (option-form copier destinations, `source`). Fixtures are
invented.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[2] / "tools"
sys.path.insert(0, str(TOOLS))
import check_memory_frontmatter_write as cm  # noqa: E402

HOOK = TOOLS / "check_memory_frontmatter_write.py"


def ops(command, cwd="/w", kind=None):
    return [o for o in cm.write_ops(command, cwd) if kind is None or o.kind == kind]


# ------------------------------------------------------------------ copies

@pytest.mark.parametrize("command,sources,dest,into", [
    ("cp a b", ["a"], "b", False),
    ("cp -r a b c/", ["a", "b"], "c/", False),
    ("cp -t d a b", ["a", "b"], "d", True),
    ("cp --target-directory=d a", ["a"], "d", True),
    ("cp --target-directory d a", ["a"], "d", True),
    ("mv -t d a", ["a"], "d", True),
    ("mv -vt d a", ["a"], "d", True),
    ("install -m 644 -t d a", ["a"], "d", True),
    ("install -m 644 a b", ["a"], "b", False),
    ("cp -S .bak a b", ["a"], "b", False),
    ("cp -tdir a", ["a"], "dir", True),
    ("ln -s a b", ["a"], "b", False),
    ("rsync -a a/ b/", ["a/"], "b/", False),
    ("ditto a b", ["a"], "b", False),
])
def test_a_copy_reports_its_sources_and_destination(command, sources, dest, into):
    (o,) = ops(command, kind="copy")
    assert (list(o.sources), o.dest, o.into_dir) == (sources, dest, into)
    assert o.prog == command.split()[0]


def test_a_copy_names_its_variables_expanded_and_its_dirs():
    (o,) = ops('D=/x/y; cd /a && cp -t "$D" f', kind="copy")
    assert o.dest == "/x/y" and o.here == "/a" and "/a" in o.dirs and not o.unknown


def test_a_copy_after_an_unresolved_cd_is_marked_unknown():
    (o,) = ops('cd "$Q" && cp f g', kind="copy")
    assert o.unknown and o.here is None


def test_a_copy_with_one_operand_reports_no_destination():
    assert ops("cp -t d", kind="copy") == []
    assert ops("cp a", kind="copy") == []


# ------------------------------------------------------------------ scripts

@pytest.mark.parametrize("command,via,script,args", [
    ("source tools/x.sh a b", "source", "tools/x.sh", ["a", "b"]),
    (". tools/x.sh a", "source", "tools/x.sh", ["a"]),
    ("bash tools/x.sh a", "shell", "tools/x.sh", ["a"]),
    ("sh -e tools/x.sh a", "shell", "tools/x.sh", ["a"]),
    ("./tools/x.sh a", "direct", "./tools/x.sh", ["a"]),
    ("python3 tools/x.py --page=p a", "interpreter", "tools/x.py", ["--page=p", "p", "a"]),
    ("python3 -X utf8 tools/x.py a", "interpreter", "tools/x.py", ["a"]),
    ("python3 -u tools/x.py a", "interpreter", "tools/x.py", ["a"]),
    ("PYTHONIOENCODING=utf-8 python3 tools/x.py a", "interpreter", "tools/x.py", ["a"]),
])
def test_a_script_run_reports_how_its_script_and_args(command, via, script, args):
    (o,) = ops(command, kind="run")
    assert (o.via, o.script, list(o.args)) == (via, script, args)


@pytest.mark.parametrize("command,module,code,args", [
    ("python3 -m json.tool a b", "json.tool", False, ["a", "b"]),
    ("python3 -c 'print(1)' a", "", True, ["a"]),
    ("python3 - a <<'PY'\nprint(1)\nPY", "", True, ["a"]),
    ("python3 <<'PY'\nprint(1)\nPY", "", True, []),
    # python's -I takes no value (restraint replay 2026-12-17: `python3 -I - "$M"` lost a block)
    ("python3 -I - a <<'PY'\nprint(1)\nPY", "", True, ["a"]),
    ("perl -I lib -e 'print 1' a", "", True, ["a"]),
])
def test_an_interpreter_without_a_script_file(command, module, code, args):
    (o,) = ops(command, kind="run")
    assert (o.script, o.module, o.code, list(o.args)) == ("", module, code, args)


def test_a_heredoc_to_a_script_file_is_its_stdin_not_code():
    (o,) = ops("python3 tools/x.py <<'EOF'\nopen('f', 'w').write('x')\nEOF", kind="run")
    assert o.code is False and o.script == "tools/x.py"


def test_a_plain_program_is_not_a_script_run():
    assert ops("cat a b", kind="run") == [] and ops("grep x a", kind="run") == []


def test_public_names_are_the_walks_own():
    assert cm.norm is cm._norm and cm.expand is cm._expand
    assert cm.program_index is cm._program_index and cm.is_interpreter is cm._is_interpreter


# ------------------------------------------------------------------ the memory guard uses them

@pytest.fixture
def mem(tmp_path):
    d = tmp_path / "projects" / "memory"
    d.mkdir(parents=True)
    (d / "feedback_widget_rule.md").write_text("---\nname: x\n---\n", encoding="utf-8")
    return d


def memory_hook(command, mem):
    env = {**os.environ, "PYTHONPATH": str(TOOLS), "MEMORY_HOOK_DIR": str(mem),
           "MEMORY_HOOK_REPO": str(TOOLS.parent), "PYTHONIOENCODING": "utf-8"}
    payload = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(mem.parent)}
    p = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload),
                       capture_output=True, text=True, env=env, timeout=60)
    return p.returncode, p.stderr


@pytest.mark.parametrize("form", ["-t {m}", "--target-directory={m}", "-vt {m}"])
def test_an_option_form_copy_into_memory_blocks(mem, form):
    code, err = memory_hook(f"cp {form.format(m=mem)} /tmp/feedback_x.md", mem)
    assert code == 2, err


def test_perl_in_place_on_a_rule_file_blocks(mem):
    code, err = memory_hook(f"perl -pi -e 's/a/b/' {mem}/feedback_widget_rule.md", mem)
    assert code == 2, err


def test_a_heredoc_to_an_outside_script_file_is_not_read_as_code(mem, tmp_path):
    script = tmp_path / "show.py"
    script.write_text("import sys\nprint(sys.stdin.read())\n", encoding="utf-8")
    code, err = memory_hook(f"python3 {script} <<'EOF'\nopen('{mem}/feedback_widget_rule.md', "
                            "'w').write('x')\nEOF", mem)
    assert code == 0, err


def test_an_interpreter_option_value_is_not_the_script(mem, tmp_path):
    script = tmp_path / "w.py"
    script.write_text(f"open('{mem}/feedback_widget_rule.md', 'w').write('x')\n",
                      encoding="utf-8")
    code, err = memory_hook(f"python3 -X utf8 {script}", mem)
    assert code == 2, err


def test_an_isolated_stdin_script_writing_a_rule_file_blocks(mem):
    code, err = memory_hook(f"python3 -I - {mem} <<'PY'\nimport sys\n"
                            "open(sys.argv[1] + '/feedback_widget_rule.md', 'w').write('x')\nPY",
                            mem)
    assert code == 2, err


# ------------------------------------------------------------------ review round g1/g2 (red first)
# Codex g1 W F1/F2, Fable g1 W F2/F3/F5/F7, Fable g2 24.F6. One option grammar per runner,
# inline code reported as text, and a shell's code walked as commands.

@pytest.mark.parametrize("command,script,module,args", [
    # Codex W F1: python's --check-hash-based-pycs takes a value
    ("python3 --check-hash-based-pycs always tools/x.py a", "tools/x.py", "", ["a"]),
    # Fable W F2: a clustered option that takes the next word, and -mMODULE
    ("bash -euo pipefail tools/x.sh a", "tools/x.sh", "", ["a"]),
    ("python3 -mjson.tool a b", "", "json.tool", ["a", "b"]),
    ("python3 -Wignore tools/x.py a", "tools/x.py", "", ["a"]),
    ("python3 -uX utf8 tools/x.py a", "tools/x.py", "", ["a"]),
])
def test_runner_options_follow_each_runners_grammar(command, script, module, args):
    (o,) = ops(command, kind="run")
    assert (o.script, o.module, list(o.args)) == (script, module, args)


def test_a_double_dash_then_dash_is_stdin_code():
    # Fable W F7
    (o,) = ops("python3 -- - a <<'PY'\nprint(1)\nPY", kind="run")
    assert (o.script, o.code, o.text, list(o.args)) == ("", True, "print(1)\n", ["a"])


@pytest.mark.parametrize("command,targets", [
    ("perl -Mstrict -ne 'print' f", None),          # Fable W F3: -M takes the cluster's rest
    ("perl -Ilib -ne 'print' f", None),
    ("ruby -rfileutils -e 'x' f", None),
    ("perl -0pi -e 's/a/b/' f", ["f"]),
    ("perl -i.bak -pe 's/a/b/' f g", ["f", "g"]),
    ("truncate -s 0 f", ["f"]),                      # Fable 24.F6
    ("truncate -r ref f g", ["f", "g"]),
])
def test_in_place_edits_follow_each_programs_grammar(command, targets):
    edits = ops(command, kind="edit")
    assert (list(edits[0].targets) if edits else None) == targets


@pytest.mark.parametrize("command,text", [
    ("python3 -c 'print(1)' a", "print(1)"),
    ("perl -e 'print 1' -e 'print 2' f", "print 1\nprint 2"),
    ("python3 - <<'PY'\nprint(2)\nPY", "print(2)\n"),
    ("python3 tools/x.py <<'PY'\nprint(2)\nPY", ""),          # stdin of a script file: data
])
def test_inline_code_is_reported_as_text(command, text):
    (o,) = ops(command, kind="run")
    assert o.text == text


@pytest.mark.parametrize("command", [
    "bash -c 'cp a b'",
    "sh -euc 'cp a b'",
    "timeout 60 bash -c 'cp a b'",
    "bash <<'EOF'\ncp a b\nEOF",
    "bash -s <<'EOF'\ncp a b\nEOF",
    "bash -c \"bash -c 'cp a b'\"",
])
def test_a_shells_code_is_walked_as_commands(command):
    # Codex W F2, Fable W F5
    (o,) = ops(command, kind="copy")
    assert (list(o.sources), o.dest) == (["a"], "b")


def test_a_shells_code_after_an_unknown_cd_is_unknown():
    (o,) = ops("cd \"$Q\" && bash -c 'cp a b'", kind="copy")
    assert o.unknown


@pytest.mark.parametrize("make", [
    lambda m: f"bash -c \"cp /tmp/feedback_x.md {m}/\"",
    lambda m: f"bash <<'EOF'\ncp /tmp/feedback_x.md {m}/\nEOF",
    lambda m: f"ditto /tmp/feedback_x.md {m}/feedback_y.md",
    lambda m: f"truncate -s 0 {m}/feedback_widget_rule.md",
    lambda m: f"perl -0pi -e 's/a/b/' {m}/feedback_widget_rule.md",
])
def test_round_g1_memory_writes_block(mem, make):
    code, err = memory_hook(make(mem), mem)
    assert code == 2, err


def test_a_check_hash_option_value_is_not_the_script(mem, tmp_path):
    script = tmp_path / "w.py"
    script.write_text(f"open('{mem}/feedback_widget_rule.md', 'w').write('x')\n",
                      encoding="utf-8")
    code, err = memory_hook(f"python3 --check-hash-based-pycs always {script}", mem)
    assert code == 2, err


@pytest.mark.parametrize("make", [
    lambda m: f"perl -Mstrict -ne 'print if /promoted/' {m}/feedback_widget_rule.md",
    lambda m: f"perl -Ilib -ne 'print' {m}/feedback_widget_rule.md",
    lambda m: f"bash -c 'cat {m}/feedback_widget_rule.md'",
])
def test_round_g1_memory_reads_pass(mem, make):
    code, err = memory_hook(make(mem), mem)
    assert code == 0, err


@pytest.mark.parametrize("command,text,args", [
    ("perl -le 'print 1' f", "print 1", ["f"]),               # Fable g2 W F3
    ("perl -l0 -ne 'print' f", "print", ["f"]),
    ("perl -0x1ff -ne 'print' f", "print", ["f"]),
    ("perl -0777 -ne 'print' f", "print", ["f"]),
])
def test_perl_digit_switches_take_only_their_digits(command, text, args):
    (o,) = ops(command, kind="run")
    assert (o.text, list(o.args), o.script) == (text, args, "")


def test_a_shell_code_variable_is_walked_as_its_value():
    (o,) = ops("CMD='cp a b'; bash -c \"$CMD\"", kind="copy")
    assert (list(o.sources), o.dest) == (["a"], "b")


# ------------------------------------------------------------------ mutation (walk, 2026-12-17)
# Each case names the walk code it pins (tools/mutation_check.py, changed lines vs 17c4c5f).

@pytest.mark.parametrize("command,sources,dest,into", [
    ("cp -- -x d", ["-x"], "d", False),                  # copy_operands: `--` ends options
    ("rsync --exclude x a b", ["a"], "b", False),        # only --target-directory is a target
])
def test_copy_operand_edges(command, sources, dest, into):
    (o,) = ops(command, kind="copy")
    assert (list(o.sources), o.dest, o.into_dir) == (sources, dest, into)


@pytest.mark.parametrize("command,targets", [
    ("truncate -- -x", ["-x"]),                          # `--` ends options
    ("truncate -c f", ["f"]),                            # a flag is not a target
])
def test_truncate_operand_edges(command, targets):
    (o,) = ops(command, kind="edit")
    assert list(o.targets) == targets


@pytest.mark.parametrize("command,script,text,args", [
    ("python3 -- -s.py a", "-s.py", "", ["a"]),           # `--`: the next word is the script
    ("bash --norc tools/x.sh a", "tools/x.sh", "", ["a"]),  # a long flag takes no value
    ("bash -s a b <<'EOF'\ncp x y\nEOF", "", "cp x y\n", ["a", "b"]),  # -s: stdin is code
    ("ruby -i -pe 'x' f", "", "x", ["f"]),               # -i with no suffix takes no word
    ("python3 -c 'print(1)' -v a", "", "print(1)", ["-v", "a"]),  # python argv after -c
    ("S=/x/y.py; python3 $S a", "/x/y.py", "", ["a"]),   # a script variable is expanded
])
def test_runner_edges(command, script, text, args):
    (o,) = ops(command, kind="run")
    assert (o.script, o.text, list(o.args)) == (script, text, args)


@pytest.mark.parametrize("code_text", [
    "cp /tmp/feedback_x.md $M/",                       # the code word expands as a whole
    # the code word cannot expand as a whole (an operator the walk does not evaluate),
    # so the shell's own walk must still see M
    "echo ${N%x}; cp /tmp/feedback_x.md $M/",
])
def test_a_parent_variable_reaches_a_shells_code(mem, code_text):
    code, err = memory_hook(f"M={mem}; bash -c '{code_text}'", mem)
    assert code == 2, err


def test_an_in_place_edit_after_a_lost_cd_blocks_by_name(mem):
    code, err = memory_hook("cd \"$Q\" && perl -pi -e 's/a/b/' feedback_widget_rule.md", mem)
    assert code == 2, err
    assert "after a cd" in err


@pytest.mark.parametrize("command", [
    "cd \"$Q\" && perl -pi -e 's/a/b/' notes.md",
    "perl -pi -e 's/a/b/' /tmp/notes.md",
])
def test_an_in_place_edit_of_another_file_passes(mem, command):
    code, err = memory_hook(command, mem)
    assert code == 0, err


def test_perl_0_takes_hex_after_x():
    # -0x1 then -n then -e: the hex digits end where a switch letter starts
    (o,) = ops("perl -0x1ne 'print' f", kind="run")
    assert (o.text, o.script) == ("print", "")


@pytest.mark.parametrize("command", ["node -pe 'x' f", "node -ep 'x' f"])
def test_node_clustered_code(command):
    # Fable g3 W F6
    (o,) = ops(command, kind="run")
    assert (o.script, o.text, list(o.args)) == ("", "x", ["f"])
