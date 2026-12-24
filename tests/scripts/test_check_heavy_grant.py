#!/usr/bin/env python3
"""tools/check_heavy_grant.py (staged by swarm 112926b S8): a mutation run or a full suite
started from a Bash call needs a fresh grant written by tools/heavy_grant.py for its worktree.

Install path: tests/scripts/test_check_heavy_grant.py. Before install, point it at the staged
hook with STAGED_HOOKS_DIR=<staging dir> and at the branch's tools/ with S8_TOOLS=<worktree>/tools.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOLS = Path(os.environ.get("S8_TOOLS", ROOT / "tools"))
HOOK = Path(os.environ.get("STAGED_HOOKS_DIR", TOOLS)) / "check_heavy_grant.py"
sys.path.insert(0, str(TOOLS))
import heavy_grant as hg  # noqa: E402


def _git(cwd, *args):
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    lock = tmp_path / "locks"
    monkeypatch.setenv("JOBSEARCH_LOCK_DIR", str(lock))
    main = tmp_path / "main"
    main.mkdir()
    _git(main, "init", "-q", "-b", "main")
    _git(main, "config", "user.email", "t@example.com")
    _git(main, "config", "user.name", "t")
    (main / "f").write_text("x")
    _git(main, "add", "-A")
    _git(main, "commit", "-qm", "c")
    wt = tmp_path / "wt"
    _git(main, "worktree", "add", "-q", "-b", "b", str(wt))
    other = tmp_path / "other"
    _git(main, "worktree", "add", "-q", "-b", "o", str(other))
    # v2: the hook enforces only while the organizer's gate is on (Fable r2 F1); every test
    # below runs under an open gate unless it turns it off itself.
    from datetime import datetime, timedelta
    hg.gate_on(main, until=datetime.now().astimezone() + timedelta(hours=2), by="org-test")
    return {"main": main.resolve(), "wt": wt.resolve(), "other": other.resolve(), "lock": lock}


def hook(repo, command, cwd=None, tool="Bash", raw=None):
    payload = raw if raw is not None else json.dumps(
        {"tool_name": tool, "tool_input": {"command": command}, "cwd": str(cwd or repo["wt"])})
    env = {**os.environ, "PYTHONPATH": str(TOOLS), "JOBSEARCH_LOCK_DIR": str(repo["lock"]),
           "PYTHONIOENCODING": "utf-8"}
    p = subprocess.run([sys.executable, str(HOOK)], input=payload, capture_output=True,
                       text=True, env=env, timeout=60)
    return p.returncode, p.stderr


def grant(where, kind="mutation"):
    hg.grant(kind, where, mem_free_pct=55, load1=3.0, by="org-test", minutes=20)


MUT = "PYTHONIOENCODING=utf-8 python3 tools/mutation_check.py tools/x.py --max-hours 2"
SUITE = "PYTHONIOENCODING=utf-8 python3 tools/suite_record.py run --branch b"


# ------------------------------------------------------------------ blocks (the control)

@pytest.mark.parametrize("cmd", [
    MUT,
    SUITE,
    "python3 tools/mutation_sweep.py --only a",
    "tools/mutation_check.py tools/x.py",
    "timeout 600 python3 tools/mutation_check.py tools/x.py",
    "nice -n 5 python3 -u tools/mutation_check.py tools/x.py",
    "python3.14 -X utf8 tools/suite_record.py run",
    "cd . && " + MUT,
    "bash -c 'python3 tools/suite_record.py run --branch b'",
    "echo $(python3 tools/mutation_check.py tools/x.py)",
    "eval python3 tools/mutation_check.py tools/x.py",
    "true; " + SUITE + " 2>&1 | tail -5",
    "out=$(PYTHONIOENCODING=utf-8 nice -n 10 python3 tools/mutation_check.py tools/x.py 2>&1); echo $out",
    "T=$(python3 tools/mutation_check.py tools/x.py | head -3)",
    # 3475.F1: --list and --targets pass only as an option of their own tool
    "python3 tools/mutation_check.py tools/x.py --targets",
    "python3 tools/mutation_sweep.py --list",
    "python3 tools/mutation_check.py tools/x.py --base --list",
    "python3 tools/mutation_check.py tools/x.py --base=--list",
    "python3 tools/mutation_sweep.py --state-dir --targets",
    "python3 tools/mutation_check.py -- tools/x.py --list",
    "python3 tools/mutation_check.py tools/x.py --listing",
    "python3 tools/mutation_check.py tools/x.py --list; " + MUT,
    MUT + " && python3 tools/mutation_check.py tools/x.py --list",
    "python3 tools/mutation_sweep.py --targets && " + SUITE,
    "python3 tools/mutation_check.py tools/x.py | grep -e --list",
])
def test_blocks_a_heavy_job_with_no_grant(repo, cmd):
    code, err = hook(repo, cmd)
    assert code == 2, (cmd, err)
    assert "heavy_grant.py grant --kind" in err and str(repo["wt"]) in err


@pytest.mark.parametrize("cmd", [
    "TOOL=~/wt/tools/mutation_check.py; cd . && nice -n 10 python3 $TOOL tools/x.py --json",
    "M=/abs/tools/mutation_check.py && MUTATION_REPO_ROOT=$PWD python3 ${M} tools/x.py",
    "S=tools; python3 $S/suite_record.py run --branch b",
])
def test_blocks_a_script_named_through_a_variable_set_on_the_line(repo, cmd):
    """Restraint replay 2026-11-29: 6 real mutation runs were written this way."""
    assert hook(repo, cmd)[0] == 2, cmd


def test_an_unset_variable_is_not_guessed(repo):
    assert hook(repo, "python3 $TOOL tools/x.py")[0] == 0


def test_a_self_referencing_substitution_is_not_a_heavy_job(repo):
    """Replay 2026-11-29: `C=$(eval echo $C)` expanded into itself and hit the depth limit."""
    cmd = ("C=$(grep -oE 'CONF=\"[^\"]+\"' tools/b.sh | head -1); C=$(eval echo $C); "
           "G=$(eval echo \"$G\"); echo \"$C $G\"")
    code, err = hook(repo, cmd)
    assert code == 0, err


def test_a_fresh_grant_lets_it_run(repo):
    grant(repo["wt"])
    assert hook(repo, MUT)[0] == 0
    grant(repo["wt"], kind="suite")
    assert hook(repo, SUITE)[0] == 0


def test_a_grant_of_the_other_kind_does_not_cover(repo):
    grant(repo["wt"], kind="suite")
    assert hook(repo, MUT)[0] == 2


def test_a_grant_for_another_worktree_does_not_cover(repo):
    grant(repo["other"])
    assert hook(repo, MUT)[0] == 2


def test_cd_moves_the_worktree_the_grant_must_name(repo):
    grant(repo["wt"])
    code, err = hook(repo, f"cd {repo['other']} && {MUT}")
    assert code == 2 and str(repo["other"]) in err
    grant(repo["other"])
    assert hook(repo, f"cd {repo['other']} && {MUT}")[0] == 0


def test_suite_repo_root_names_the_worktree(repo):
    grant(repo["wt"], kind="suite")
    cmd = f"python3 tools/suite_record.py run --branch o --repo-root {repo['other']}"
    assert hook(repo, cmd)[0] == 2
    grant(repo["other"], kind="suite")
    assert hook(repo, cmd)[0] == 0


def test_an_expired_grant_does_not_cover(repo):
    from datetime import datetime, timedelta
    hg.grant("mutation", repo["wt"], mem_free_pct=55, load1=3.0, by="org-test", minutes=5,
             now=datetime.now().astimezone() - timedelta(minutes=6))
    assert hook(repo, MUT)[0] == 2


# ------------------------------------------------------------------ passes (restraint)

@pytest.mark.parametrize("cmd", [
    "python3 tools/suite_record.py status",
    "python3 tools/suite_record.py check --tip abc",
    "python3 tools/mutation_check.py --help",
    "python3 tools/suite_record.py run --help",
    "grep -n mutation_check.py tools/*.py",
    "rg 'python3 tools/mutation_check.py' docs/",
    "echo \"python3 tools/suite_record.py run\"",
    "git commit -qm 'run tools/mutation_check.py later'",
    "cat <<'EOF'\npython3 tools/mutation_check.py tools/x.py\nEOF",
    "python3 -m pytest -q tests/scripts/test_mutation_check.py",
    "python3 tools/design_checklist.py mutation-record --branch b --from x.json",
    "python3 -c 'import mutation_check'",
    "ls tools/ | grep suite_record",
    # 3475.F1: neither option runs a mutant or a test
    "python3 tools/mutation_check.py tools/x.py --list",
    "python3 tools/mutation_check.py --list tools/x.py",
    "python3 tools/mutation_check.py tools/x.py --isolation --base main --list --json",
    "python3 tools/mutation_check.py tools/x.py --tests tests/a.py tests/b.py --list",
    "T=$(python3 tools/mutation_check.py tools/x.py --list | head -3)",
    "python3 tools/mutation_sweep.py --targets",
    "python3 tools/mutation_sweep.py --state-dir /tmp/s --targets --allow-battery",
])
def test_does_not_block_what_is_not_a_heavy_run(repo, cmd):
    code, err = hook(repo, cmd)
    assert code == 0, (cmd, err)


def test_other_tools_and_unreadable_payloads_pass(repo):
    assert hook(repo, MUT, tool="Write")[0] == 0
    assert hook(repo, MUT, raw="not json")[0] == 0


def test_the_hook_reads_grants_only_through_heavy_grant():
    """One definition: the hook imports fresh_grant and never names the grants file."""
    src = HOOK.read_text(encoding="utf-8")
    assert "from heavy_grant import fresh_grant" in src
    assert "grants.jsonl" not in src and "GRANTS" not in src


# ------------------------------------------------------------------ v2 (Fable r2 F1, F2, F6)

def test_gate_off_lets_every_heavy_job_through(repo):
    """F1: outside a swarm run the owner's own sessions are never blocked (the /standup step
    that runs mutation_sweep.py --targets)."""
    hg.gate_off(repo["main"], by="org-test")
    for cmd in (MUT, SUITE, "python3 tools/mutation_sweep.py --targets"):
        assert hook(repo, cmd)[0] == 0, cmd


def test_no_gate_file_lets_every_heavy_job_through(repo):
    (repo["main"] / hg.GATE).unlink()
    assert hook(repo, MUT)[0] == 0


def test_an_expired_gate_lets_it_through(repo):
    from datetime import datetime, timedelta
    past = datetime.now().astimezone() - timedelta(minutes=10)
    hg.gate_on(repo["main"], until=past + timedelta(minutes=5), by="org-test", now=past)
    assert hook(repo, MUT)[0] == 0


def test_outside_a_checkout_nothing_is_enforced(repo, tmp_path):
    loose = tmp_path / "loose"
    loose.mkdir()
    assert hook(repo, MUT, cwd=loose)[0] == 0


@pytest.mark.parametrize("cmd", [
    "python3 tools/suite_record.py --repo-root {other} run --branch o",
    "python3 tools/suite_record.py --repo-root={other} run --branch o",
])
def test_suite_record_global_repo_root_before_run_is_a_suite(repo, cmd):
    """F2: the option value before the subcommand is not the subcommand."""
    c = cmd.format(other=repo["other"])
    code, err = hook(repo, c)
    assert code == 2 and str(repo["other"]) in err, err
    grant(repo["other"], kind="suite")
    assert hook(repo, c)[0] == 0


def test_suite_record_status_with_repo_root_is_not_a_suite(repo):
    assert hook(repo, f"python3 tools/suite_record.py --repo-root {repo['wt']} status")[0] == 0


def test_cd_to_the_checkout_toplevel_substitution_is_the_same_worktree(repo):
    """F6: `cd $(git rev-parse --show-toplevel)` stays in the session's worktree."""
    cmd = "cd $(git rev-parse --show-toplevel) && " + MUT
    assert hook(repo, cmd)[0] == 2
    grant(repo["wt"])
    assert hook(repo, cmd)[0] == 0


def test_cd_with_an_environment_variable_is_expanded(repo, monkeypatch):
    monkeypatch.setenv("S8WT", str(repo["other"]))
    cmd = "cd $S8WT && " + MUT
    code, err = hook(repo, cmd)
    assert code == 2 and str(repo["other"]) in err, err
    grant(repo["other"])
    assert hook(repo, cmd)[0] == 0


def test_cd_to_a_directory_known_only_at_run_time_needs_a_grant_in_any_worktree(repo):
    cmd = "cd $(cat .wt-path) && " + MUT
    code, err = hook(repo, cmd)
    assert code == 2 and "set at run time" in err, err
    grant(repo["other"])              # any worktree of this repository
    assert hook(repo, cmd)[0] == 0


# --- Mutation survivors (rerun on 77b5fad2, 2026-11-29 22:07): the first mutation run on this
# hook. Guard file: the red proof is the mutation_check rerun on the commit that adds these
# tests (ORG 85 ruling), not a hand-made or scratch-copy mutant.

import importlib.util  # noqa: E402


@pytest.fixture
def chg():
    """The hook imported as a module. Importing must not run main() (the __main__ guard)."""
    spec = importlib.util.spec_from_file_location("chg_under_test", HOOK)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_importing_the_hook_does_not_run_it(chg):
    """<module> IF_TRUE dd9abcf0."""
    assert callable(chg.main) and chg.SUITE == "suite_record.py"


def test_the_hook_imports_its_helpers_under_safe_path_mode(tmp_path):
    """<module> DROP_CALL 16811be8: under `python3 -P` the script's directory is not on
    sys.path; the hook's own insert is what lets it import its helpers."""
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONSAFEPATH")}
    payload = json.dumps({"tool_name": "Bash", "cwd": str(tmp_path),
                          "tool_input": {"command": "ls"}})
    p = subprocess.run([sys.executable, "-P", str(HOOK)], input=payload, capture_output=True,
                       text=True, env=env, cwd="/", timeout=60)
    assert p.returncode == 0, p.stderr


def test_python_dash_m_and_dash_c_are_not_scripts(chg):
    """_script IF_FALSE 5e1dee13: `-m <module>` / `-c <code>` run no script file."""
    assert chg._script(["python3", "-m", "mutation_check"]) is None
    assert chg._script(["python3", "-c", "mutation_check.py"]) is None


def test_another_script_with_a_run_argument_is_not_a_suite(chg):
    """heavy_kind IF_TRUE 91761592: only suite_record.py's `run` is a suite."""
    assert chg.heavy_kind(["python3", "tools/other_tool.py", "run"]) is None


def test_cd_with_no_target_is_home(chg):
    """_cd IF_FALSE abe125df / RETURN_NONE 6137829a: a bare `cd` goes to $HOME."""
    assert chg._cd(Path("/w"), ["cd"]) == Path.home()
    assert chg._cd(Path("/w"), ["cd", "-P"]) == Path.home()


def test_cd_to_the_checkout_toplevel_stays_in_the_worktree(chg):
    """_cd IF_FALSE 2a776c18 / RETURN_NONE 94187ddb."""
    assert chg._cd(Path("/w"), ["cd", "$(git rev-parse --show-toplevel)"]) == Path("/w")


def test_cd_to_an_absolute_path_is_known_without_a_cwd(chg):
    """_cd IF_FALSE 74587511: an absolute target does not depend on the current directory."""
    assert chg._cd(None, ["cd", "/abs/wt"]) == Path("/abs/wt")


def test_a_command_nested_too_deep_is_treated_as_heavy(chg):
    """find_heavy IF_FALSE b0671b94 / RETURN_NONE 4be20edf: past MAX_DEPTH nothing is read,
    and the line is held as a mutation run (fail closed)."""
    w = Path("/w")
    assert chg.find_heavy("ls", w, depth=chg.MAX_DEPTH + 1) == [
        ("mutation", w, "(command nested too deep to check)")]


def test_a_variable_reassigned_from_a_substitution_is_forgotten(chg):
    """find_heavy DROP_CALL 397b582e: `T=$(...)` replaces an earlier `T=<heavy script>`;
    `python3 $T` then runs whatever the substitution printed, not the old value."""
    cmd = "T=tools/mutation_check.py; T=$(echo safe.py); python3 $T tools/x.py"
    assert chg.find_heavy(cmd, Path("/w")) == []


def test_a_substitution_in_an_assignment_is_judged_once(chg):
    """find_heavy DROP_CONTINUE eee0bbba: `out=$(python3 tools/mutation_check.py ...)` is
    one mutation run, not two."""
    got = chg.find_heavy("out=$(python3 tools/mutation_check.py tools/x.py)", Path("/w"))
    assert [k for k, _, _ in got] == ["mutation"], got


def test_a_redirection_alone_has_no_command(chg):
    """find_heavy IF_TRUE 068be018: `> f` has no words; it is not read as a command."""
    assert chg.find_heavy("> /tmp/out.txt", Path("/w")) == []


def test_a_shell_flag_without_c_does_not_run_its_argument(chg):
    """find_heavy IF_TRUE 85c6284c: `bash -x <file>` runs a script file; only -c (or a flag
    cluster holding c) runs its argument as a command."""
    assert chg.find_heavy('bash -x "python3 tools/mutation_check.py t.py"', Path("/w")) == []


def test_gate_read_failure_is_false(chg, monkeypatch):
    """_gate_on RETURN_NONE f7781144: an unreadable gate is False (a bool), not None."""
    def boom(cwd):
        raise OSError("unreadable")
    monkeypatch.setattr(chg, "gate_active", boom)
    assert chg._gate_on(Path("/w")) is False


# --- swarm 122026 S5: the printed grant command quotes every value (REPORT.md:14, path S2) ---
# A worktree whose path holds shell syntax reaches the printed `--worktree` value through the
# blocked command's cd target. The printed line must read it as one literal word.
import re  # noqa: E402
import shlex  # noqa: E402
import shutil  # noqa: E402

import shell_tokens  # noqa: E402

HOSTILE_DIRS = [
    ("command substitution", "w$(touch PWN)"),
    ("backtick", "w" + chr(96) + "touch PWN" + chr(96)),
    ("semicolon", "w;touch PWN"),
    ("ampersand", "w&touch PWN"),
    ("pipe", "w|touch PWN"),
    ("single quote", "w'x"),
    ("space", "w two"),
    ("parameter expansion", "w$HOME"),
]


def _expected_worktree(path):
    """The tests single-quote the cd target, so every spelling prints the path itself."""
    return str(path)


def _grant_line(err):
    lines = [ln.strip() for ln in err.splitlines() if "heavy_grant.py grant" in ln]
    assert len(lines) == 1, err
    return lines[0]


@pytest.fixture
def hostile_wt(repo, request):
    wt = repo["main"].parent / request.param
    _git(repo["main"], "worktree", "add", "-q", "-b", "h", str(wt))
    return wt.resolve()


@pytest.mark.parametrize("hostile_wt", [d for _, d in HOSTILE_DIRS], indirect=True,
                         ids=[n for n, _ in HOSTILE_DIRS])
def test_the_printed_worktree_is_one_literal_word_to_the_oracle(repo, hostile_wt):
    code, err = hook(repo, f"cd {shlex.quote(str(hostile_wt))} && {MUT}")
    assert code == 2, err
    cmds = shell_tokens.simple_commands(_grant_line(err))
    assert len(cmds) == 1, _grant_line(err)
    words = cmds[0].words
    assert words[words.index("--worktree") + 1] == _expected_worktree(hostile_wt)
    assert cmds[0].subs == []


@pytest.mark.parametrize("shell", [s for s in ("bash", "zsh") if shutil.which(s)])
@pytest.mark.parametrize("hostile_wt", [d for _, d in HOSTILE_DIRS], indirect=True,
                         ids=[n for n, _ in HOSTILE_DIRS])
def test_the_printed_grant_line_runs_with_the_worktree_as_one_word(repo, hostile_wt, shell,
                                                                    tmp_path):
    """Run the printed line the way a session would, its placeholders filled, with python3
    stubbed to print its argv: the worktree comes back whole and nothing else runs."""
    code, err = hook(repo, f"cd {shlex.quote(str(hostile_wt))} && {MUT}")
    assert code == 2, err
    line = _grant_line(err)
    for ph, v in (("<pct>", "55"), ("<n>", "3"), ("<org>", "org-test")):
        assert line.count(ph) == 1, line
        line = line.replace(ph, v)
    bindir = tmp_path / "stubbin"
    bindir.mkdir()
    (bindir / "python3").write_text("#!" + sys.executable +
                                    "\nimport json, sys\nprint(json.dumps(sys.argv[1:]))\n")
    (bindir / "python3").chmod(0o755)
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    flags = {"bash": ["--norc", "--noprofile", "-c"], "zsh": ["-f", "-c"]}[shell]
    p = subprocess.run([shell, *flags, line], cwd=run_dir, capture_output=True, text=True,
                       env={**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}"}, timeout=30)
    assert p.returncode == 0, (line, p.stderr)
    argv = json.loads(p.stdout)
    assert argv[argv.index("--worktree") + 1] == _expected_worktree(hostile_wt)
    assert argv[:4] == ["tools/heavy_grant.py", "grant", "--kind", "mutation"]
    assert list(run_dir.iterdir()) == []


def test_the_placeholders_print_quoted_and_the_line_stays_readable(repo):
    """<pct>, <n> and <org> are blanks the organizer fills. Bare, each is a redirection with no
    target, so the unfilled line is not one readable command (S1 corpus 7c866819); quoted, the
    line parses and an unfilled blank is an inert word."""
    code, err = hook(repo, MUT)
    assert code == 2
    line = _grant_line(err)
    assert re.search(r"--mem-free '<pct>' --load1 '<n>' --by '<org>'$", line), line
    cmds = shell_tokens.simple_commands(line)
    assert len(cmds) == 1 and cmds[0].redirections == [] and cmds[0].subs == [], line


def test_the_blocked_command_is_shown_as_one_inert_word(repo, tmp_path):
    """The BLOCKED line repeats the session's command in backticks; a session can copy it, so
    it is printed through render_command too (ORG ruling 2026-12-20 16:49)."""
    cmd = "python3 tools/mutation_check.py 'x$(touch PWN)'"   # the hook dequotes it
    code, err = hook(repo, cmd)
    assert code == 2
    m = re.search(r"no grant from the organizer: `(.*)` \(mutation, in ", err, re.S)
    assert m, err
    shown = m.group(1)
    cmds = shell_tokens.simple_commands(shown)
    assert len(cmds) == 1 and cmds[0].subs == [] and len(cmds[0].words) == 1, shown


# --- swarm 122226 S8: the cap, and quoted text in a cd target -------------------------------

def test_refuses_third_concurrent_heavy_grant(repo):
    """orchestration.md:2058: 2 runs of each kind at once. The third grant is refused, so the
    hook blocks that worktree's run; a release frees the slot."""
    third = repo["main"].parent / "third"
    _git(repo["main"], "worktree", "add", "-q", "-b", "t", str(third))
    for kind, cmd in (("mutation", MUT), ("suite", SUITE)):
        grant(repo["wt"], kind=kind)
        grant(repo["other"], kind=kind)
        with pytest.raises(hg.GrantError) as e:
            grant(third, kind=kind)
        assert e.value.code == "cap_reached"
        assert hook(repo, cmd, cwd=third)[0] == 2
        hg.release(kind, repo["wt"], by="org-test")
        grant(third, kind=kind)
        assert hook(repo, cmd, cwd=third)[0] == 0
        assert hook(repo, cmd)[0] == 2          # the released worktree's grant is over


# (id, command, the directory the job runs in), with S8V=/abs/wt set and the session in /w.
# None: known only when the line runs.
CD_ROWS = [
    ("single-quoted $VAR", "cd '$S8V' && {j}", "/w/$S8V"),
    ("single-quoted ${VAR}", "cd '${S8V}' && {j}", "/w/${S8V}"),
    ("single-quoted inside a path", "cd '/x/$S8V/y' && {j}", "/x/$S8V/y"),
    ("one part single-quoted", "cd /x/'$S8V'/y && {j}", "/x/$S8V/y"),
    ("ANSI-C quoted", "cd $'/x/$S8V' && {j}", "/x/$S8V"),
    ("escaped, bare", r"cd /x/\$S8V && {j}", "/x/$S8V"),
    ("escaped, double-quoted", r'cd "/x/\$S8V" && {j}', "/x/$S8V"),
    ("single-quoted $( )", "cd '/x/$(pwd)' && {j}", "/x/$(pwd)"),
    ("single-quoted backtick", "cd '/x/`pwd`' && {j}", "/x/`pwd`"),
    ("single-quoted toplevel", "cd '$(git rev-parse --show-toplevel)' && {j}",
     "/w/$(git rev-parse --show-toplevel)"),
    ("name set on the line", "D=/abs/wt; cd '$D' && {j}", "/w/$D"),
    ("literal value set on the line", "D='$S8V'; cd $D && {j}", "/w/$S8V"),
    ("inside $( )", "echo $(cd '/x/$S8V' && {j})", "/x/$S8V"),
    ("double-quoted substitution before it", "echo \"$(date)\"; cd '/x/$S8V' && {j}", "/x/$S8V"),
    # a substitution's or heredoc's text is read as its own command, not altered first
    ("backslash kept in $( )", r"echo $(cd '/x/\$S8V' && {j})", r"/x/\$S8V"),
    ("backslash kept in a heredoc's $( )", "cat <<E\n$(cd '/x/\\$S8V' && {j})\nE", r"/x/\$S8V"),
    ("backticks remove one backslash", r"echo `cd \$S8V && {j}`", "/abs/wt"),
    ("empty $( ) before it", "echo $(); cd '/x/$S8V' && {j}", "/x/$S8V"),
    # still expanded, as the shell does
    ("bare","cd $S8V && {j}", "/abs/wt"),
    ("double-quoted", 'cd "$S8V" && {j}', "/abs/wt"),
    ("double-quoted beside single-quoted", "cd \"$S8V\"'/s' && {j}", "/abs/wt/s"),
    ("escaped backslash before it", r"cd /x\\$S8V && {j}", "/x\\/abs/wt"),
    ("bash -c expands its own text", "bash -c 'cd $S8V && {j}'", "/abs/wt"),
    ("eval expands its own text", "eval 'cd $S8V && {j}'", "/abs/wt"),
    ("a substitution is not known", "cd $(pwd) && {j}", None),
    # the outer shell expands double-quoted text before the inner shell reads its quotes
    ("bash -c in double quotes", "bash -c \"cd '$S8V' && {j}\"", "/abs/wt"),
    ("sh -c in double quotes, ${ }", "sh -c \"cd '${S8V}' && {j}\"", "/abs/wt"),
    ("eval in double quotes", "eval \"cd '$S8V' && {j}\"", "/abs/wt"),
    ("bash -c, name set on the line", "D=/abs/wt; bash -c \"cd '$D' && {j}\"", "/abs/wt"),
    ("bash -c, toplevel", "bash -c \"cd '$(git rev-parse --show-toplevel)' && {j}\"", "/w"),
    ("bash -c, backticks", "bash -c \"cd '`pwd`' && {j}\"", None),
    ("bash -c, a name not known", "bash -c \"cd '$S8_NOT_SET' && {j}\"", None),
    ("bash -c, quotes side by side", "bash -c 'cd '\"$S8V\"' && {j}'", "/abs/wt"),
    ("bash -c of a name", "C=\"cd '$S8V' && {j}\"; bash -c \"$C\"", "/abs/wt"),
    ("bash -c inside bash -c", "bash -c \"bash -c \\\"cd '$S8V' && {j}\\\"\"", "/abs/wt"),
    ("bash -c, in its own $( )", "bash -c \"echo \\$(cd '$S8V' && {j})\"", "/abs/wt"),
    ("bash -c, in an assigned $( )", "bash -c \"x=\\$(cd '$S8V' && {j})\"", "/abs/wt"),
    ("bash -c, escaped for the inner shell", "bash -c \"cd '\\$S8V' && {j}\"", "/w/$S8V"),
    ("bash -c of a name with a literal value", "T='$S8V'; bash -c \"cd $T && {j}\"", "/abs/wt"),
    ("eval of a name with a literal value", "T='$S8V'; eval \"cd $T && {j}\"", "/abs/wt"),
    ("the same, in its own $( )", "T='$S8V'; bash -c \"echo \\$(cd $T && {j})\"", "/abs/wt"),
    ("the same, after it", "T='$S8V'; bash -c \"cd $T\"; cd $T && {j}", "/w/$S8V"),
    ("eval, escaped for the inner shell", "eval \"cd '\\$S8V' && {j}\"", "/w/$S8V"),
]


@pytest.mark.parametrize("cmd,where", [r[1:] for r in CD_ROWS], ids=[r[0] for r in CD_ROWS])
def test_a_quoted_dollar_in_a_cd_target_is_literal_text(chg, monkeypatch, cmd, where):
    """orchestration.md:2173: `cd '$VAR'` enters a directory of that name, not $VAR's value."""
    monkeypatch.setenv("S8V", "/abs/wt")
    job = "python3 tools/mutation_check.py tools/x.py"
    got = chg.find_heavy(cmd.replace("{j}", job), Path("/w"))
    assert [(k, None if w is None else str(w)) for k, w, _ in got] == [("mutation", where)]


@pytest.mark.parametrize("tail", ['"', '"x', '"x\\', "'", "'$x", "$'", "$'\\", "\\", '"$(', "`",
                                  "${", '"`x', "$(", "\\$", '"\\$'])
def test_an_unfinished_line_is_still_read(chg, tail):
    """A hook that raises lets the command through. A command that ended
    inside a double quote raised IndexError in a first version."""
    got = chg.find_heavy("python3 tools/mutation_check.py " + tail, Path("/w"))
    assert [(k, w) for k, w, _ in got] == [("mutation", Path("/w"))]


def test_a_quoted_dollar_in_repo_root_is_literal_text(chg, monkeypatch):
    monkeypatch.setenv("S8V", "/abs/wt")
    got = chg.find_heavy("python3 tools/suite_record.py run --repo-root '/x/$S8V'", Path("/w"))
    assert [str(w) for _, w, _ in got] == ["/x/$S8V"]


def test_a_quoted_variable_name_is_not_a_script(chg):
    """`python3 '$T'` runs a file named $T, whatever T was set to."""
    assert chg.find_heavy("T=tools/mutation_check.py; python3 '$T' x.py", Path("/w")) == []


def test_a_name_the_outer_shell_expands_is_a_script(chg, monkeypatch):
    monkeypatch.setenv("S8V", "/abs/wt")
    got = chg.find_heavy("T=tools/mutation_check.py; bash -c \"python3 '$T' x.py\"", Path("/w"))
    assert [(k, w) for k, w, _ in got] == [("mutation", Path("/w"))]
    got = chg.find_heavy("bash -c \"python3 tools/suite_record.py run --repo-root '$S8V'\"",
                         Path("/w"))
    assert [(k, str(w)) for k, w, _ in got] == [("suite", "/abs/wt")]


def test_the_message_text_keeps_quoted_dollars_and_backticks(chg):
    got = chg.find_heavy("python3 tools/mutation_check.py '$X' '`y`'", Path("/w"))
    assert got[0][2] == "python3 tools/mutation_check.py $X `y`"
