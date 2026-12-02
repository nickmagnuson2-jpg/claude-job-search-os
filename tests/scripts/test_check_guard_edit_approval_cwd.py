"""check_guard_edit_approval: bare guard names in Bash and Python writes.

Overnight run 2026-11-29, S9 (NEEDS-NICK N1, N8, N12, N13 of 2026-11-28):
  - N12 (N1): `cd tools && python3 - <<'PY' ... open('check_y.py', 'w')` passed although
    it rewrites a real guard. The Python pre-filter needed `tools/` inside the literal.
  - N8: `cd tools && echo x > ./check_y.py` and `cd tools && cp /tmp/check_y.py .`
    passed: the bare-name rule did not see a name behind `./`.
  - G3: a script written by a heredoc and run in the same command was never read,
    because the file did not exist yet when the hook looked for it.
  - N13 (a bare guard-named copy after `cd` into a staging folder is refused) is NOT
    relieved here. A walk-based relief (G1) was built and dropped: two review rounds
    found directory changes it could not see, each opening writes main blocks. The
    reviewer shapes below stay as BLOCK tests for any later relief.

Commands are judged as text; nothing here runs them. The payload cwd is a path that
need not exist; the hook process itself runs from the checkout root.
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "tools" / "check_guard_edit_approval.py"
ROOT = SCRIPT.parents[1]
STAGING = ROOT / "output" / "run-x" / "S9-staging"
TOOLS = ROOT / "tools"
_G = "check_public_pii.py"


def _hook(command, cwd=ROOT):
    payload = {"tool_name": "Bash", "tool_input": {"command": command}}
    if cwd is not None:
        payload["cwd"] = str(cwd)
    r = subprocess.run([sys.executable, str(SCRIPT)], input=json.dumps(payload),
                       capture_output=True, text=True, cwd=str(ROOT))
    return r.returncode, r.stderr


def _py(body, lead=""):
    return f"{lead}python3 - <<'PY'\n{body}\nPY"


# --- Bash: a bare guard name blocks wherever it lands (main's rule, kept) -----------

_G1_BLOCKS = {
    # No relief after cd into a staging folder in this revision (G1 dropped).
    "cd_staging_cp": (f"cd output/run-x/S9-staging && cp /tmp/x {_G}", ROOT),
    "cwd_staging_cp": (f"cp /tmp/x {_G}", STAGING),
    "cd_staging_redirect": (f"cd output/run-x/S9-staging && echo x > {_G}", ROOT),
    "cwd_staging_tee": (f"echo x | tee {_G}", STAGING),
    "cd_tools_cp": (f"cd tools && cp /tmp/x {_G}", ROOT),
    "cwd_tools_cp": (f"cp /tmp/x {_G}", TOOLS),
    "cd_tools_semicolon_redirect": (f"cd tools; echo x > {_G}", ROOT),
    "cd_tools_sed_i": ("cd tools && sed -i '' 's/a/b/' shell_tokens.py", ROOT),
    "cd_staging_then_tools": (f"cd output/run-x/S9-staging; cd ../../../tools && cp /tmp/x {_G}",
                              ROOT),
    "cd_unknown_var": (f'cd "$D" && cp /tmp/x {_G}', ROOT),
    "pushd_tools": (f"pushd tools && cp /tmp/x {_G}", ROOT),
    "cd_tools_sh_c": (f"cd tools && sh -c 'cp /tmp/x {_G}'", ROOT),
    "cd_tools_substitution": (f"cd tools && echo $(cp /tmp/x {_G})", ROOT),
    "cd_tools_rm": (f"cd tools && rm {_G}", ROOT),
    "cwd_tools_redirect": (f"echo x >> {_G}", TOOLS),
    "cd_staging_or_tools": (f"cd output/run-x/S9-staging || cd tools; cp /tmp/x {_G}", ROOT),
    # Round-1 review (Grok, Fable): a directory change the walk does not follow must
    # leave the bare-name rule in force. Each passed on the first staged copy.
    "brace_group_cd": (f"{{ cd tools && echo x > {_G}; }}", ROOT),
    "then_cd": (f"if true; then cd tools && echo x > {_G}; fi", ROOT),
    "do_cd": (f"for i in 1; do cd tools && echo x > {_G}; done", ROOT),
    "builtin_cd": (f"builtin cd tools && echo x > {_G}", ROOT),
    "command_cd": (f"command cd tools && echo x > {_G}", ROOT),
    "time_cd": (f"time cd tools && echo x > {_G}", ROOT),
    "cd_dash_P": (f"cd -P tools && echo x > {_G}", ROOT),
    "cd_double_dash": (f"cd -- tools && echo x > {_G}", ROOT),
    "function_body_cd": (f"f() {{ cd tools; }}; f; echo x > {_G}", ROOT),
    "function_keyword_cd": (f"function f {{ cd tools; }}; f; echo x > {_G}", ROOT),
    "source_then_write": (f"source /tmp/env.sh; echo x > {_G}", ROOT),
    "dot_source_then_write": (f". /tmp/env.sh; echo x > {_G}", ROOT),
    "eval_cd": (f"eval 'cd tools'; echo x > {_G}", ROOT),
    "exec_then_write": (f"exec 3>/tmp/x; cd tools; echo x > {_G}", ROOT),
    "popd_then_write": (f"pushd tools; popd; echo x > {_G}", ROOT),
    "git_dash_C_restore": (f"git -C tools restore {_G}", ROOT),
    "git_work_tree_restore": (f"git --work-tree=tools checkout -- {_G}", ROOT),
    # Fable round-1 P0 shape, a gap on main too (N8): `./name` after cd tools.
    "dot_slash_redirect": (f"cd tools && echo x > ./{_G}", ROOT),
    "dot_slash_cp_dir": (f"cd tools && cp /tmp/{_G} .", ROOT),
    "dot_dot_slash_redirect": (f"cd tools && echo x > ././{_G}", ROOT),
    # Round-2 reviews (Grok, Fable): `.` after a prefix word, a variable as the command.
    "brace_dot_source": (f"{{ . ./go.sh && echo x > {_G}; }}", ROOT),
    "then_dot_source": (f"if true; then . ./go.sh && echo x > {_G}; fi", ROOT),
    "variable_cd": (f'x="cd tools"; $x && echo x > {_G}', ROOT),
}


@pytest.mark.parametrize("name", sorted(_G1_BLOCKS))
def test_bare_guard_name_blocks_wherever_it_lands(name):
    command, cwd = _G1_BLOCKS[name]
    code, _ = _hook(command, cwd)
    assert code == 2, name


def test_g1_no_payload_cwd_keeps_the_bare_name_rule():
    """Without a cwd in the payload the directory is unknown: fail closed, as before."""
    assert _hook(f"cp /tmp/x {_G}", cwd=None)[0] == 2


def _write(path):
    payload = {"tool_name": "Write", "tool_input": {"file_path": str(path)}, "cwd": str(ROOT)}
    r = subprocess.run([sys.executable, str(SCRIPT)], input=json.dumps(payload),
                       capture_output=True, text=True, cwd=str(ROOT))
    return r.returncode


def test_write_tool_scope_is_the_checkout_root():
    """Nick's call on the scope pinned here on 2026-11-28 (NEEDS-NICK D6 (a), 2026-11-29):
    the Write/Edit branch judges a path relative to the checkout of this repo that holds
    it, so a staging copy inside a folder named tools/ passes like one without it, and
    the guard itself still blocks."""
    assert _write(ROOT / "output" / "run-x" / "S2-staging" / "tools" / "check_y.py") == 0
    assert _write(ROOT / "output" / "run-x" / "S9-staging" / "check_y.py") == 0
    assert _write(ROOT / "tools" / "check_y.py") == 2


def test_g1_path_qualified_copies_unchanged():
    assert _hook(f"cp tools/{_G} output/run-x/S9-staging/{_G}")[0] == 0
    assert _hook(f"cp /tmp/x tools/{_G}")[0] == 2


# --- G2 (N12): a Python write by bare name is judged where it runs ------------------

_G2_BLOCKS = {
    "cd_tools_variable": (_py(f"p = '{_G}'\ns = 'x'\nopen(p, 'w').write(s)", "cd tools && "),
                          ROOT),
    "cd_tools_literal": (_py(f"open('{_G}', 'w').write('x')", "cd tools && "), ROOT),
    "cwd_tools_literal": (_py(f"open('{_G}', 'w').write('x')"), TOOLS),
    "cd_tools_dash_c": (f"cd tools && python3 -c \"open('shell_tokens.py', 'w').write('x')\"",
                        ROOT),
    "cd_tools_write_text": (_py(f"from pathlib import Path\nPath('{_G}').write_text('x')",
                                "cd tools && "), ROOT),
    "cd_unknown_literal": (_py(f"open('{_G}', 'w').write('x')", 'cd "$D" && '), ROOT),
    "cd_tools_os_replace": (_py(f"import os\nos.replace('new.py', '{_G}')", "cd tools && "),
                            ROOT),
    # Fable round-2 P1: the Python sibling of N8, a `./` literal.
    "cd_tools_dot_slash_literal": (_py(f"open('./{_G}', 'w').write('x')", "cd tools && "),
                                   ROOT),
    # The walk cannot see these directory changes, so the bare name blocks anywhere.
    "brace_group_cd_tools": (f"{{ cd tools && python3 -c \"open('{_G}', 'w').write('x')\"; }}",
                             ROOT),
    "inside_substitution_after_cd_tools": (
        f"cd tools && echo $(python3 -c \"open('{_G}', 'w').write('x')\")", ROOT),
}
_G2_BLOCKS.update({
    # The directory relief was dropped (round 3, org 1e): a bare guard name written by
    # an inline program blocks wherever it runs, a staging folder included.
    "cd_staging_variable": (_py(f"p = '{_G}'\ns = 'x'\nopen(p, 'w').write(s)",
                                "cd output/run-x/S9-staging && "), ROOT),
    "cwd_staging_literal": (_py(f"open('{_G}', 'w').write('x')"), STAGING),
    "staging_heredoc_with_a_call": (_py(f"print()\nopen('{_G}', 'w').write('x')",
                                        "cd output/run-x/S9-staging && "), ROOT),
})
_G2_PASSES = {
    "cd_tools_reads_only": (_py(f"print(open('{_G}').read()[:10])\nopen('/tmp/o', 'w')",
                                "cd tools && "), ROOT),
    "cd_tools_writes_elsewhere": (_py(f"s = open('{_G}').read()\nopen('/tmp/o.txt', 'w').write(s)",
                                      "cd tools && "), ROOT),
}


# NEEDS-NICK N13: the hook's G2_BARE_NAMES switch. Installed with it False, N1 stays open
# by Nick's choice and these block cases do not apply.
_G2_OFF = "\nG2_BARE_NAMES = False" in SCRIPT.read_text(encoding="utf-8")


def test_g2_skip_matches_the_hooks_switch():
    """Not skippable (org 1e, 2026-11-28): a skip that fires while G2 is on would leave
    the 13 block cases below vacuous and green. The skip must agree with the switch the
    hook itself runs with."""
    sys.path.insert(0, str(SCRIPT.parent))
    import check_guard_edit_approval as g
    assert _G2_OFF is (not g.G2_BARE_NAMES)
    if g.G2_BARE_NAMES:
        assert len(_G2_BLOCKS) == 13


@pytest.mark.skipif(_G2_OFF, reason="G2_BARE_NAMES = False (NEEDS-NICK N13)")
@pytest.mark.parametrize("name", sorted(_G2_BLOCKS))
def test_g2_python_bare_name_write_in_tools_blocks(name):
    command, cwd = _G2_BLOCKS[name]
    code, _ = _hook(command, cwd)
    assert code == 2, name


@pytest.mark.parametrize("name", sorted(_G2_PASSES))
def test_g2_python_bare_name_write_elsewhere_passes(name):
    command, cwd = _G2_PASSES[name]
    code, err = _hook(command, cwd)
    assert code == 0, (name, err)


# --- G3: a script written and run in the same command is read from the heredoc -----

def _g3(tmp_path, body, write="cat >", sep="\n", run="python3"):
    """`sep` "\\n" runs the script on the line after the heredoc; any other `sep` is an
    operator on the heredoc's first line, where bash reads it."""
    script = tmp_path / "patch.py"
    if sep == "\n":
        return f"{write} {script} <<'PY'\n{body}\nPY\n{run} {script}"
    return f"{write} {script} <<'PY'{sep}{run} {script}\n{body}\nPY"


@pytest.mark.parametrize("write,sep,run", [
    ("cat >", "\n", "python3"),
    ("cat >", " && ", "python3"),
    ("cat >>", "\n", "python3"),
    ("cat >", "; ", "python3 -u"),
    ("tee", " >/dev/null && ", "python3"),
    ("cat >", "\n", "bash"),
])
def test_g3_heredoc_written_script_that_rewrites_a_guard_blocks(tmp_path, write, sep, run):
    body = f"open('tools/{_G}', 'w').write('x')" if run.startswith("python") \
        else f"echo x > tools/{_G}"
    command = _g3(tmp_path, body, write, sep, run)
    code, _ = _hook(command)
    assert code == 2, command


def test_g3_append_keeps_an_earlier_heredoc_of_the_same_call(tmp_path):
    """Round-1 review (Grok P1): the guard write sits in the FIRST heredoc."""
    script = tmp_path / "patch.py"
    command = (f"cat > {script} <<'A'\nopen('tools/{_G}', 'w').write('x')\nA\n"
               f"cat >> {script} <<'B'\nprint('done')\nB\npython3 {script}")
    assert _hook(command)[0] == 2


def test_g3_heredoc_piped_through_tee(tmp_path):
    """Round-1 review (Grok P1): the heredoc belongs to the cat feeding tee."""
    script = tmp_path / "patch.py"
    command = (f"cat <<'A' | tee {script} >/dev/null\nopen('tools/{_G}', 'w').write('x')\nA\n"
               f"python3 {script}")
    assert _hook(command)[0] == 2


def test_g3_tee_append_keeps_the_earlier_heredoc(tmp_path):
    """Fable round-2 P2 (mutant M29): `tee -a` appends, so the first heredoc counts."""
    script = tmp_path / "patch.py"
    command = (f"cat > {script} <<'A'\nopen('tools/{_G}', 'w').write('x')\nA\n"
               f"tee -a {script} >/dev/null <<'B'\nprint('done')\nB\npython3 {script}")
    assert _hook(command)[0] == 2


def test_g3_unquoted_heredoc_with_a_dollar_is_judged_by_the_prefilter(tmp_path):
    """Fable round-2 P2 (M12, M24): the shell rewrites `$P` before the file exists, so
    the folded target proves nothing; the pre-filter verdict (a guard name and a write)
    stands."""
    script = tmp_path / "patch.py"
    command = (f"cat > {script} <<A\np = '$P'\nopen(p, 'w').write('x')\nprint('tools/{_G}')\nA\n"
               f"python3 {script}")
    assert _hook(command)[0] == 2


def test_g3_dollar_named_script_is_read_by_its_spelling():
    """Fable round-2 P2 (M25): `cat > $T` then `python3 $T` names one file."""
    command = (f"cat > $T <<'A'\nopen('tools/{_G}', 'w').write('x')\nA\npython3 $T")
    assert _hook(command)[0] == 2


def test_g3_a_cat_feeder_spelled_with_its_path(tmp_path):
    """Fable round-2 P2: `/bin/cat <<A | tee p.py` is the same feeder as `cat`."""
    script = tmp_path / "patch.py"
    command = (f"/bin/cat <<'A' | tee {script} >/dev/null\n"
               f"open('tools/{_G}', 'w').write('x')\nA\npython3 {script}")
    assert _hook(command)[0] == 2


def test_g3_a_non_cat_feeder_body_is_not_the_file(tmp_path):
    """Fable round-2 P2 (M42): grep's heredoc is its input; tee writes grep's output
    (a count), not the body."""
    script = tmp_path / "patch.py"
    command = (f"grep -c open <<'A' | tee {script} >/dev/null\n"
               f"open('tools/{_G}', 'w').write('x')\nA\npython3 {script}")
    assert _hook(command)[0] == 0


def test_g3_heredoc_written_script_writing_elsewhere_passes(tmp_path):
    assert _hook(_g3(tmp_path, "open('/tmp/o.txt', 'w').write('x')"))[0] == 0
    assert _hook(_g3(tmp_path, "echo x > /tmp/o.txt", run="bash"))[0] == 0


def test_g3_script_file_on_disk_still_wins_when_not_written_here(tmp_path):
    """A script the command does not write is read from disk, as before."""
    script = tmp_path / "patch.py"
    script.write_text(f"open('tools/{_G}', 'w').write('x')\n")
    assert _hook(f"python3 {script}")[0] == 2


# --- main(): the decision is main's OR the wide checks', also when the wide pass errs --

def _main_with_wide_error(command, monkeypatch):
    import types
    sys.path.insert(0, str(SCRIPT.parent))
    import check_guard_edit_approval as g
    real = g.bash_guard_writes

    def wide_raises(cmd, cwd=".", _depth=0, _wide=False):
        if _wide:
            raise RuntimeError("planted wide-pass error")
        return real(cmd, cwd, _depth, _wide)

    payload = types.SimpleNamespace(ok=True, tool_name="Bash", file_path="",
                                    data={"tool_input": {"command": command}, "cwd": str(ROOT)})
    monkeypatch.setattr(g, "bash_guard_writes", wide_raises)
    monkeypatch.setattr(g, "read_payload", lambda: payload)
    monkeypatch.delenv(g.OVERRIDE_ENV, raising=False)
    with pytest.raises(SystemExit) as e:
        g.main()
    return e.value.code


def test_wide_pass_error_keeps_mains_block(monkeypatch):
    """S9 successor, 2026-11-28: the wide pass's except branch exited 0, dropping a
    block main's pass had already found."""
    assert _main_with_wide_error(f"cp /tmp/x tools/{_G}", monkeypatch) == 2


def test_wide_pass_error_with_no_main_block_fails_open(monkeypatch):
    assert _main_with_wide_error("echo x > /tmp/o.txt", monkeypatch) == 0


# --- Round-3 review shapes (main blocks each; the restructure keeps main's decision) ---

_R3_BLOCKS = {
    # Fable r3 F1: nested text after an unresolved cd.
    "subst_after_unresolved_cd": (
        "cd \"$D\" && echo $(python3 -c \"s = open('tools/check_public_pii.py').read(); "
        "open('check_public_pii.py', 'w').write(s)\")"),
    "sh_c_after_unresolved_cd": (
        "cd \"$D\" && sh -c \"python3 -c \\\"s = open('tools/check_public_pii.py').read(); "
        "open('check_public_pii.py', 'w').write(s)\\\"\""),
    # Grok r3 F1: a bare guard-shaped name written at the root (main's bare rule).
    "bare_write_at_root": (
        "python3 - <<'PY'\nprint('tools/check_public_pii.py')\nopen('check_new.py', 'w').write('x')\nPY"),
}


@pytest.mark.parametrize("name", sorted(_R3_BLOCKS))
def test_r3_reviewer_shapes_block(name):
    assert _hook(_R3_BLOCKS[name])[0] == 2, name


@pytest.mark.parametrize("lead", ["test -e {p} || ", "false && "])
def test_g3_conditional_heredoc_keeps_the_disk_script(tmp_path, lead):
    """Fable r3 F2: when the cat may not run, the disk script runs; it is judged too."""
    script = tmp_path / "patch.py"
    script.write_text(f"open('tools/{_G}', 'w').write('x')\n")
    command = (lead.format(p=script) + f"cat > {script} <<'PY'\nprint('nothing')\nPY\n"
               f"python3 {script}")
    assert _hook(command)[0] == 2


def test_disk_script_with_a_bare_guard_name_keeps_mains_prefilter(tmp_path):
    """Restraint replay, 2026-11-28: the wide pre-filter on scripts read from disk blocked
    608 runs of repo tools from linked worktrees, 0 right blocks in 25 sampled. A disk
    script naming a guard only by its bare name passes, as on main."""
    script = tmp_path / "probe.py"
    script.write_text(f"open('{_G}', 'w').write('x')\n")
    assert _hook(f"python3 {script}")[0] == 0


# --- Mutation survivors of 2026-11-28 (mutants-v4 N09, N13, N14, N16) ----------------

_NESTED_AFTER_CD = {
    # N09: nested text is judged from the directory the cd moved to, as well as the start.
    # From the start cwd `../tools/...` leaves the repo; from output/ it is the guard.
    "subst_cp": f"cd output && echo $(cp /tmp/x ../tools/{_G})",
    "subst_python": f"cd output && echo $(python3 -c \"open('../tools/{_G}', 'w').write('x')\")",
    "sh_c_cp": f"cd output && sh -c 'cp /tmp/x ../tools/{_G}'",
}


@pytest.mark.parametrize("name", sorted(_NESTED_AFTER_CD))
def test_nested_write_relative_to_the_cd_directory_blocks(name):
    assert _hook(_NESTED_AFTER_CD[name])[0] == 2, name


def test_python_dot_slash_guard_name_is_a_bare_name():
    """N13, N14: `./check_x.py` in a Python write is a bare guard name (N8's rule on the
    Python path), wherever it lands."""
    assert _hook(_py(f"open('./{_G}', 'w').write('x')"))[0] == 2


def test_wide_pass_error_leaves_mains_judgement_exactly(monkeypatch):
    """N16: main's pass is main's judgement with no wide rule in it. `./name` after cd tools
    is a wide-only block (N8); with the wide pass failing, main's verdict (pass) stands."""
    assert _main_with_wide_error(f"cd tools && echo x > ./{_G}", monkeypatch) == 0
