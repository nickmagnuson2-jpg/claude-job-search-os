"""Tests for tools/check_zsh_word_split.py, the PreToolUse Bash hook that blocks an unquoted
$VAR that zsh will not split.

The block cases are the real fires (memory: reference_zsh_no_word_split_false_pass_loops),
shortened. The clean cases are the near misses the hook must leave alone: arrays, explicit
splitting, quoting, printing, one-word values, and the pattern inside a string or heredoc.
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[2] / "tools"
SCRIPT = TOOLS / "check_zsh_word_split.py"
sys.path.insert(0, str(TOOLS))
import check_zsh_word_split as hook  # noqa: E402


def _run(command: str):
    payload = json.dumps({"tool_input": {"command": command}})
    r = subprocess.run([sys.executable, str(SCRIPT)], input=payload,
                       capture_output=True, text=True)
    return r.returncode, r.stderr


# --- BLOCK: the shapes that fired ---------------------------------------------------------

@pytest.mark.parametrize("command,needle", [
    # 2026-10-23: six paths reached codex_verify as one --paths argument
    ('P="docs/a.md docs/b.md"; python3 tools/codex_verify.py --paths $P', "$P"),
    # 2026-08-14: a flag pair in a scalar
    ('R="--repo-root /tmp/x"; python3 tool.py update frag $R', "$R"),
    # 2026-09-23: git diff given one joined path, reported no changes
    ('F="a.py b.py c.py"; git diff --stat -- $F', "$F"),
    # braces do not help
    ('F="a.py b.py"; git add ${F}', "${F}"),
    # set -- $pair leaves $2 empty
    ('for pair in "a 1" "b 2"; do set -- $pair; echo $1 $2; done', "$pair"),
    # 2026-09-30 /standup: each quoted item reached python as one file name
    ('for c in "pipeline_staleness.py --target-date x" "todos.py --top 3"; do '
     'python3 tools/$c; done', "tools/$c"),
    # built up inside a loop, then passed as arguments
    ('A=""; for e in x y; do A="$A --accept $e"; done; python3 t.py $A', "$A"),
])
def test_spaced_value_passed_as_arguments_is_blocked(command, needle):
    code, err = _run(command)
    assert code == 2, err
    assert needle in err and "ONE argument" in err


@pytest.mark.parametrize("command,var", [
    # 2026-08-12: the PII rescan looped once over the whole list
    ('FILES=$(git show --name-only HEAD); for p in $FILES; do check "$p"; done', "FILES"),
    ('F="a.md b.md"; for f in $F; do git check-ignore -q "$f"; done', "F"),
    ('L=$(grep -n x f | cut -d: -f1); for s in ${L}; do echo "$s"; done', "L"),
])
def test_loop_over_a_scalar_is_blocked(command, var):
    code, err = _run(command)
    assert code == 2, err
    assert f"loops over the scalar ${var}" in err and "ONCE" in err


# --- CLEAN: what zsh handles correctly, or what the hook cannot judge ---------------------

@pytest.mark.parametrize("command", [
    'P=(docs/a.md docs/b.md); python3 tools/codex_verify.py --paths "${P[@]}"',   # array
    'P=(a b); for f in $P; do echo "$f"; done',                                     # array loop
    'P="a b"; git add ${=P}',                                                       # explicit split
    'P="a b"; for f in ${=P}; do echo "$f"; done',
    'P="a b"; git commit -m "$P"',                                                  # quoted
    'P="a b"; echo $P; print $P',                                                   # printers
    'P="python3 x.py --flag"; eval $P',                                             # eval re-splits
    'D=$(date +%F); python3 tools/x.py --target-date $D',                           # one word
    'A=abc; B=def; for f in $A $B; do echo "$f"; done',                             # one-word loop
    'python3 tools/x.py --paths $P',                         # P not assigned in this command
    'for f in a.py b.py; do python3 $f; done',                                      # plain items
    'for f in *.py; do python3 "$f"; done',
    "grep -n 'for f in $F; do' notes.md",                                           # in a string
    'git commit -F - <<\'EOF\'\nP="a b"; git add $P\nEOF',                          # heredoc body
    "bash -c 'P=\"a b\"; git add $P'",                                              # bash, quoted
    'setopt shwordsplit; P="a b"; git add $P',                                      # splitting on
    'emulate -L sh; F="a b"; for f in $F; do echo $f; done',
    'X="a b"; Y=$X; echo done',                                                     # assignment
    '',
])
def test_clean(command):
    code, err = _run(command)
    assert code == 0, err


def test_an_unreadable_payload_fails_open():
    r = subprocess.run([sys.executable, str(SCRIPT)], input="not json",
                       capture_output=True, text=True)
    assert r.returncode == 0


def test_the_message_names_the_fix():
    _, err = _run('P="a b"; git add $P')
    assert err.startswith("BLOCKED: zsh word-split")
    assert '"${P[@]}"' in err and "${=P}" in err


# --- the detector directly, so a mutant in one shape cannot hide behind another -----------

def test_find_violations_reports_each_shape_once_per_use():
    v = hook.find_violations('P="a b"; git add $P; git rm $P')
    assert len(v) == 2


def test_a_reassigned_array_is_no_longer_judged_as_a_scalar():
    assert hook.find_violations('P="a b"; P=(a b); git add $P') == []


def test_a_name_that_only_starts_with_the_variable_is_not_a_reference():
    assert hook.find_violations('P="a b"; echo x; git add $PATH') == []


def test_a_spaced_loop_variable_used_inside_quotes_is_clean():
    assert hook.find_violations('for c in "a b"; do python3 "tools/$c"; done') == []


@pytest.mark.parametrize("command", ["", 'setopt shwordsplit; P="a b"; git add $P',
                                     "for", "for x", "echo for"])
def test_nothing_to_judge_returns_an_empty_list(command):
    assert hook.find_violations(command) == []


def test_a_tokenizer_error_fails_open_with_an_empty_list(monkeypatch):
    def boom(_):
        raise ValueError("unreadable")
    monkeypatch.setattr(hook, "tokenize", boom)
    assert hook.find_violations('P="a b"; git add $P') == []


def test_a_quoted_loop_list_is_not_a_loop_over_the_scalar():
    assert hook.find_violations('F="a b"; for f in "$F"; do echo "$f"; done') == []


def test_the_hook_imports_its_libraries_without_the_caller_setting_the_path(tmp_path):
    # run_path does not put the script's folder on sys.path, so this passes only if the
    # hook adds it itself, as a hook run from another working directory needs.
    r = subprocess.run([sys.executable, "-c",
                        f"import runpy; runpy.run_path({str(SCRIPT)!r}, run_name='x')"],
                       cwd=str(tmp_path), capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


# --- round-8 review findings (582-589), 2026-10-24 -----------------------------------------

@pytest.mark.parametrize("command,needle", [
    ('export P="a b"; git add $P', "$P"),                              # 583.F3/584.F6
    ('local P="a b"; git add $P', "$P"),
    ('declare -r P="a b"; git add $P', "$P"),
    ('P="a b"; Q=$P; git add $Q', "$Q"),                               # 589.F1: a copy keeps the kind
    ('P="a b"; Q="${P}"; git add $Q', "$Q"),
    ('P="a b"; printf "%s\\n" $P', "$P"),                              # 586.F6: printf output differs
    ('P="a b"; command git add $P', "$P"),                             # wrappers read through
    ('P="a b"; git add $P; setopt shwordsplit', "$P"),                 # 582.F2: setopt AFTER the use
])
def test_round_8_misses_are_blocked(command, needle):
    code, err = _run(command)
    assert code == 2, err
    assert needle in err


@pytest.mark.parametrize("command", [
    'P="a b"; tool --name=$P',                                         # 585.F4: one argument wanted
    'P="hello world"; [[ $P == "hello world" ]] && echo ok',           # 589.F2
    'P="a b"; [ $P = "a b" ]; test $P = "a b"',
    'P="a b"; case $P in *) echo;; esac',
    'P="a b"; command echo $P; builtin print $P',                      # 582.F3/587.F6
    'declare -a P=(a b); git add $P',                                  # an array, by flag
    'setopt shwordsplit; P="a b"; git add $P',                         # splitting on BEFORE the use
])
def test_round_8_false_blocks_are_clean(command):
    code, err = _run(command)
    assert code == 0, err


def test_a_spaced_loop_item_is_still_caught_inside_a_word():
    v = hook.find_violations('for c in "x.py --flag"; do python3 tools/$c; done')
    assert len(v) == 1 and "tools/$c" in v[0]


@pytest.mark.parametrize("command", [
    'P="a b"; ssh host bash; git add $P',          # "bash" as an argument is not `emulate bash`
    'setopt extendedglob; P="a b"; git add $P',    # another option does not turn splitting on
])
def test_only_a_real_split_switch_stops_judging(command):
    assert _run(command)[0] == 2


def test_an_assignment_builtin_ends_at_its_operator():
    assert hook.find_violations('export P="a b"; echo $P') == []


def test_an_assignment_builtin_without_a_value_is_ignored():
    assert hook.find_violations('export P; local Q; git add $P') == []


@pytest.mark.parametrize("command", [
    'P="a b"; if [[ $P == "a b" ]]; then echo ok; fi',             # 596.F2/597.F1
    'P="a b"; while test $P = x; do break; done',
    'P="a b" git add $P',                                          # 591.F2: prefix assignment
])
def test_round_9_false_blocks_are_clean(command):
    code, err = _run(command)
    assert code == 0, err


def test_a_prefix_assignment_does_not_hide_a_later_real_one():
    assert hook.find_violations('P="a b" true; P="c d"; git add $P') != []


@pytest.mark.parametrize("command", [
    'P="out file.txt"; python3 x.py > $P',          # 604.F1/610.F1: redirect targets
    'P="a b"; grep a <<< $P',
    'P="a b"; sort < $P 2> $P',
])
def test_a_redirect_target_is_not_an_argument(command):
    code, err = _run(command)
    assert code == 0, err


def test_the_word_after_a_redirect_target_is_still_judged():
    assert hook.find_violations('P="a b"; python3 x.py > out.txt $P') != []


def test_a_heredoc_body_is_not_judged_as_an_argument():
    assert hook.find_violations('for c in "a b"; do cat <<EOF\ntools/$c\nEOF\ndone') == []


@pytest.mark.parametrize("command", [
    'P="a b"; command -p echo $P',                                     # 612.F1/624.F1
    'P="a b"; time -p echo $P',
    'P="a b"; exec -a name echo $P',
    'P="a b"; nohup -- echo $P',
    'P="a b" PYTHONIOENCODING=utf-8 git add $P',                       # 625.F4: prefix chain
])
def test_wrapper_options_and_prefix_chains_are_clean(command):
    code, err = _run(command)
    assert code == 0, err


@pytest.mark.parametrize("command", [
    'P="a b"; command -p git add $P',
    'P="a b"; exec -a name git add $P',
    'P="a b"; nohup -- git add $P',
    'P="a b" X=1; git add $P',                                         # a chain with no command
])
def test_wrapper_options_still_reach_the_real_command(command):
    code, err = _run(command)
    assert code == 2, err


# --- round 6 of the overnight review (646.F2, 647.F3, 649.F2), 2026-10-26 ------------------

@pytest.mark.parametrize("command", [
    'P="a b"; env echo $P',                      # env reads through to echo, which is exempt
    'P="a b"; env -i echo $P',
    'P="a b"; env -u HOME echo $P',
    'P="a b"; env X=1 echo $P',
    # a format with no separator glues bash's split items together; zsh's one argument
    # is what the writer wants
    "P='hello world'; printf '%s' $P",
    'P="a b"; printf "[%s]" $P',
])
def test_round_6_false_blocks_are_clean(command):
    code, err = _run(command)
    assert code == 0, err


@pytest.mark.parametrize("command,needle", [
    ('P="a b"; env git add $P', "$P"),
    ('P="a b"; env -u HOME git add $P', "$P"),
    ('P="a b"; env X=1 git add $P', "$P"),
    ("P='a b'; printf '%s\\n' $P", "$P"),         # one line per item in bash, one in zsh
    ("P='a b'; printf '%s ' $P", "$P"),
    ("P='a b'; printf -- '%s\\n' $P", "$P"),
    # env reads NAME=value words before the command; a spaced one arrives as ONE word,
    # so env sets a single variable to the rest (real command, replay 2026-10-26)
    ('for e in "A=1 B=1" "C=1 D=1"; do env -u HOME $e python3 x.py; done', "$e"),
    ('E="A=1 B=1"; env $E python3 x.py', "$E"),
])
def test_round_6_shapes_still_blocked(command, needle):
    code, err = _run(command)
    assert code == 2, err
    assert needle in err


def test_a_bare_printf_at_the_end_does_not_hide_an_earlier_block():
    code, err = _run('P="a b"; git add $P; printf')
    assert code == 2 and "$P" in err


def test_after_a_spaced_env_word_the_real_command_is_still_read():
    # $E is flagged; echo is then the command, and echo's arguments are exempt.
    msgs = hook.find_violations('E="A=1 B=1"; P="x y"; env $E echo $P')
    assert len(msgs) == 1 and "$E" in msgs[0]


# --- S12 (2026-11-29): shapes that got past this hook, from fires 14, 15 and 20 ---------
# Rule reference_zsh_no_word_split_false_pass_loops fires 14-15, and fire 20 of
# feedback_guard_must_hard_abort_on_empty_input (pytest ran no tests: zsh passed 8 paths as one
# argument). Each value came from a command substitution, which the hook used to call "subst"
# and never judge as an argument. Replay over 60,633 Bash commands (10-24..11-29), two readers.

@pytest.mark.parametrize("command,needle", [
    # fire 20: the paths joined with spaces, then handed to pytest as one argument
    ("TESTS=$(grep -lE 'a|b' tests/scripts/test_*.py | tr '\\n' ' '); "
     "python3 -m pytest $TESTS -q 2>&1 | tail -3", "$TESTS"),
    # fire 15a
    ("T=$(/usr/bin/grep -l 'x' tests/scripts/*.py | tr '\\n' ' '); python3 -m pytest -q tests/x.py $T",
     "$T"),
    # fire 15b: codex_verify received one --paths argument
    ("PATHS=$(git diff --name-only main...HEAD | tr '\\n' ' '); "
     "python3 tools/codex_verify.py --paths $PATHS --bar x", "$PATHS"),
    # fire 14: a quoted literal list with a substitution inside it
    ('FILES="tests/a.py tests/b.py $(ls tests | grep -i x)"; python3 -m pytest -q $FILES', "$FILES"),
    # list-shaped producers
    ("F=$(git diff --name-only HEAD~1); python3 tools/check_public_pii.py --scan $F", "$F"),
    ("T=$(git ls-files 'tests/*.py' | xargs /usr/bin/grep -l x); python3 -m pytest -q $T", "$T"),
    ("T=$(find tests -name 'test_*.py' | paste -sd ' ' -); pytest $T", "$T"),
    ("ACC=$(python3 -c \"print(' '.join('--accept-ambiguous '+x for x in xs))\"); "
     "python3 tools/check_public_pii.py --scan a.py $ACC", "$ACC"),
    ("f=$(ls -t *.jsonl | head -3); python3 - $f", "$f"),
])
def test_s12_list_from_a_substitution_is_blocked(command, needle):
    code, err = _run(command)
    assert code == 2, err
    assert needle in err


@pytest.mark.parametrize("command,needle", [
    # $c:t is zsh's tail modifier: `git show abc:tools/x.py` became `git show abcools/x.py`
    ("for c in abc123 def456; do git show $c:tools/x.py; done", "$c:t"),
    ("F=tests/f.json; python3 tools/t.py --accept-ambiguous $F:legal", "$F:l"),
    ('F=tools/v.py; python3 tools/t.py --accept-ambiguous "$F:client"', "$F:c"),
    ("A=output/m.json; python3 tools/t.py --accept-ambiguous $A:unnamed", "$A:u"),
    ("S=/tmp/x; PYTHONPATH=$S:tools python3 -c 1", "$S:t"),
    ("T=abc; git push origin $T:refs/heads/main", "$T:r"),
])
def test_s12_a_colon_modifier_after_a_variable_is_blocked(command, needle):
    code, err = _run(command)
    assert code == 2, err
    assert needle in err


@pytest.mark.parametrize("command,needle", [
    ('FW="env PYTHONIOENCODING=utf-8 python3 tools/finding_write.py --repo-root ."; $FW set 1 fixed',
     "$FW"),
    ('G="/usr/bin/grep -rn"; $G x tools', "$G"),
])
def test_s12_a_command_stored_in_a_variable_is_blocked(command, needle):
    code, err = _run(command)
    assert code == 2, err
    assert needle in err


@pytest.mark.parametrize("command", [
    # one value by construction
    "D=$(date +%F); python3 tools/x.py --target-date $D",
    "T=$(git rev-parse HEAD); git show --stat $T",
    'N=$(python3 -c "print(1)"); python3 tools/x.py --n $N',
    'A=$(python3 -c "import json,sys; rows=[1]; print([r for r in rows][0])"); x set $A',
    "F=$(ls -t output/analysis/*.md | head -1); cat $F",
    "A=$(x list | grep addr | tail -1 | sed 's/.*: //'); x set $A",
    "C=$(grep -c x f.txt); echo $C",
    's=$(( $(date +%s) - 5 )); caffeinate -t $s',
    "R=$(git remote get-url origin | sed -E 's#.*github.com[:/]##'); gh pr list -R $R",
    'f=$(ls output/analysis/one.md); tail -5 $f',
    # the fixes
    "T=$(git ls-files tests | tr '\\n' ' '); python3 x.py \"$T\"",
    "T=$(/usr/bin/grep -l x tests/*.py | tr '\\n' ' '); pytest ${=T}",
    "T=(a b); pytest \"${T[@]}\"",
    "T=$(git ls-files tests | tr '\\n' ' '); echo $T",
    # colon near misses
    'for c in a b; do git show "${c}:tools/x.py"; done',
    "H=localhost; curl http://$H:8080/x",
    "H=host; scp f $H:/tmp/",
    "B=main; git log $B:main",
    "grep -n '$c:tools' notes.md",
    "echo ${X:-default}",
    # command position near misses
    "PY=python3; $PY tools/x.py",
    "$EDITOR notes.md",
    "cat <<'EOF'\npytest $T\ngit show $c:tools/x\nEOF",
    "echo =====",
    # replay 2026-11-29: a process substitution's first word is its command, not a
    # redirect target, so `$retire` here is echo's argument
    "retire=\"a.py b.py\"; grep -v -x -F -f <(echo $retire | tr ' ' '\\n') files.txt",
])
def test_s12_near_misses_stay_clean(command):
    code, err = _run(command)
    assert code == 0, err


def test_s12_arguments_inside_a_process_substitution_are_still_judged():
    code, err = _run('P="a.txt b.txt"; diff <(cat $P) out.txt')
    assert code == 2 and "$P" in err, err


def test_s12_the_message_never_recommends_the_f_flag_form():
    """Claude Code's Bash safety check refuses ${(f)"$(cmd)"} (3 refusals on 2026-11-28),
    so a fix text naming it sends the caller into a second block."""
    _, err = _run("T=$(git diff --name-only | tr '\\n' ' '); pytest $T")
    assert err and "(f)" not in err
    _, err = _run('for x in $P; do echo $x; done; P="a b"; for y in $P; do echo $y; done')
    assert "(f)" not in err


# --- Fable r1 (2026-11-29) on the installed hook: F4, F5, F10 ----------------------------

@pytest.mark.parametrize("command", [
    # F4: a backtick substitution reduced to one value
    "N=`git ls-files | wc -l`; python3 x.py --n $N",
    # F4: text after the closing paren does not hide the reducer
    "F=$(git diff --name-only | head -1).bak; cat $F",
    # F5: a comma delimiter joins the list into ONE word
    "T=$(find . -name '*.py' | paste -sd, -); tool --files $T",
    # F10: a reducer under a command the hook judges (not echo)
    "T=$(git ls-files tests | wc -l); python3 x.py --count $T",
    "C=$(git diff --name-only | grep -c py); python3 x.py --count $C",
])
def test_r1_one_value_substitutions_stay_clean(command):
    code, err = _run(command)
    assert code == 0, err


@pytest.mark.parametrize("command,needle", [
    ("T=`git ls-files tests`; pytest $T", "$T"),
    ("T=$(find . -name '*.py' | paste -s -); pytest $T", "$T"),
    ("T=$(find . -name '*.py' | paste -sd ' ' -); pytest $T", "$T"),
    # one reduced body does not excuse a list body beside it
    ("T=$(git ls-files tests | wc -l)$(git ls-files tests); pytest $T", "$T"),
])
def test_r1_list_substitutions_are_still_blocked(command, needle):
    code, err = _run(command)
    assert code == 2 and needle in err, err


# --- job 4 mutation gaps (279926e8): substitution reading ------------------------------
# Each case pins one reading of _strip_substitutions, _substitution_bodies or _paste_lists
# that no earlier test exercised (mut4.json, 22 of 24 survivors).

@pytest.mark.parametrize("command", [
    # whitespace only inside a quoted $(...): one value, not a word list
    'X="$(git rev-parse HEAD)"; git show $X',
    # nested $(...) with whitespace after the inner one: still inside the outer span
    'X="$(echo $(date) x)"; git show $X',
    # arithmetic $((...)) yields one number, whatever command runs inside it
    'N=$(( $(git ls-files -z x >/dev/null && echo 1 || echo 0) + 1 )); git show $N',
    # each substitution is judged on its own: the list command is reduced by head -1
    'X=a$(git ls-files | head -1)$(date | cat); git show $X',
    # the same for a backtick span followed by a $(...)
    'X=`git ls-files | head -1`$(date | cat); git show $X',
    # paste without -s merges files line by line; it is not a join-to-one-line marker
    'X=$(cat a b | paste - -); git show $X',
])
def test_substitution_values_read_as_one_value_are_clean(command):
    assert hook.find_violations(command) == []


@pytest.mark.parametrize("command,needle", [
    # whitespace outside the quoted $(...) makes a word list
    ('X="$(date +%s) now"; git show $X', "$X"),
    # the scan continues past an arithmetic span to the list substitution after it
    ('X=$((1+2))$(git ls-files); git add $X', "$X"),
])
def test_a_list_outside_or_after_a_substitution_is_blocked(command, needle):
    found = hook.find_violations(command)
    assert found and needle in found[0]
