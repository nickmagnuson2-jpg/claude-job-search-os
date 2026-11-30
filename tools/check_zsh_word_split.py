#!/usr/bin/env python3
"""
check_zsh_word_split.py — PreToolUse hook for Bash.

The Bash tool runs commands in zsh, and zsh does NOT word-split an unquoted `$VAR`. bash
does. So a command written the bash way passes a whole list as ONE argument, or a loop runs
once over the whole list, and the result is wrong without any error: a check that examined
nothing reports clean, a review is sent with no diff. Fired 11 times between 2026-08-12 and
2026-10-23 (memory: reference_zsh_no_word_split_false_pass_loops). The worst: six paths in
`$P` reached tools/codex_verify.py as one argument, so two cross-model review rounds ran
with no diff while the ledger recorded the files as reviewed.

Blocks five shapes, each one that fired, each read from the shell tokenizer
(tools/shell_tokens.py) rather than a regex over the raw text:

  1. LOOP OVER A SCALAR. `X=$(cmd)` or `X="a b"`, then `for v in $X` in the same command.
     zsh iterates once, over the whole value. A one-word literal (`X=abc`) loops correctly
     and is not flagged.
  2. A SPACED SCALAR AS ARGUMENTS. `P="a b c"`, then `$P` unquoted as an argument in the
     same command. zsh passes "a b c" as one argument. Since 2026-11-29 (S12) this includes
     a scalar from a command substitution that produces a LIST: `tr '\\n' ' '`, `' '.join`,
     `paste -s`, `--name-only`, `ls-files`, `xargs`, or `head -N` with N of 2 or more
     (fires 14-15, and fire 20 of feedback_guard_must_hard_abort_on_empty_input, where
     pytest got 8 paths as one argument and ran no tests). A substitution whose last stage
     reduces to one value (`head -1`, `tail -1`, `wc`, `grep -c`) or that is arithmetic
     `$(( ))` is not a list. A double-quoted literal with whitespace outside its `$(...)`
     (`F="a.py b.py $(cmd)"`) is a spaced value too.
  3. A SPACED LOOP ITEM AS ARGUMENTS. `for c in "x.py --flag" ...; do python3 tools/$c`.
     Each item reaches the command as one word, so python looks for a file named
     "x.py --flag".
  4. A ZSH MODIFIER AFTER A VARIABLE. `$c:tools/x.py`, `$F:legal`, `PYTHONPATH=$S:tools`.
     zsh reads `:t`, `:l`, `:c`, `:r`, `:u` ... as a history modifier on the variable and
     changes the value: `git show $c:tools/x.py` asks for `<c>ools/x.py`. Text inside single
     quotes is not expanded and is not flagged; nor is `${c}:` (the fix), nor a colon
     followed by a character that is not a modifier (`$H:8080`, `$H:/tmp`).
  5. A COMMAND STORED IN A SPACED VARIABLE, RUN AS `$FW args`. zsh runs the whole value as
     ONE command name ("env PYTHONIOENCODING=utf-8 python3 ..."), which is not found.

Not blocked: `=word` (zsh EQUALS expansion). It was suspected in a 2026-09-30 fire, but in
this shell `echo =====` and `echo ===word` both print normally (measured 2026-10-23), and the
replay's 144 such commands showed no failure caused by it.

Scope, on purpose. Only variables ASSIGNED IN THE SAME COMMAND are judged for shapes 1-3 and
5: a variable set in an earlier Bash call does not survive to this one, and one set by the
environment has an unknown value. Shape 4 is judged for any variable, since the modifier
applies whatever the value is. An array (`X=(a b)`) splits correctly in zsh and is never
flagged; nor is `${=X}`, `"${X[@]}"`, or anything inside quotes (shape 4 aside: zsh applies
modifiers inside double quotes too). Not judged: arguments to echo, print and
eval (the first two print the same text either way; eval re-splits), and operands of `[[`,
`[`, `test` and `case`, where one operand is what the command wants. printf IS judged
when its format separates records: `printf '%s\n' $P` prints one line in zsh and one per
item in bash. A format with no whitespace or \n/\t (`'%s'`) is not, since bash would glue
the items together. Wrappers (`command`, `builtin`, `noglob`, `nocorrect`, `exec`, `nohup`,
`time`, `env`) and their options (`command -p`, `exec -a NAME`, `env -u NAME`, `nohup --`)
are read through to the real command, as are `env`'s NAME=value words.
Assignments through export, local, declare, typeset, readonly and integer are recorded
(`-a`/`-A` makes an array), and `Q=$P` copies P's kind. A scalar is flagged only when
`$P` is the whole word: `--name=$X` wants one argument and gets one. A loop item is
flagged inside any word (`tools/$c`). Once `setopt shwordsplit` or `emulate sh|bash|ksh`
runs, what follows it is not judged for shapes 1-3 and 5; what came before it still is.
Shape 1 also covers any scalar from `$(...)`; shapes 2, 3 and 5 need a literal value with a
space or a list-producing substitution, because `D=$(date +%F); tool --date $D` is ordinary
and correct.

The list markers were narrowed on a replay of 60,633 Bash commands (2026-10-24..11-29),
labelled by two readers until no row the new rules block was a single value. The staged
copy was then replayed over 60,797 commands (the same window, read later the same day):
all 106 labelled rows blocked, 2 new blocks, both true. A substitution is judged per
body, `$(...)` or backticks, so a reducer at the end of one body (`| wc -l`, `| head -1`)
makes it one value whatever follows it (Fable r1 F4); `paste -s` lists only with a
whitespace or default tab delimiter (F5).

BLOCK tier (exit 2): each shape is wrong in zsh every time, and each has one correction,
named in the message. Fails open (exit 0) on an unreadable payload or a tokenizer error.

Threat model: honest mistakes by the agent writing bash idioms out of habit. It is not a
barrier against deliberate evasion; anything assigned in an earlier call, or built through
eval, passes.

Hook input: JSON via stdin, {"tool_input": {"command": "..."}}.
Exit codes: 0 clean or unreadable; 2 blocked.
"""
from __future__ import annotations

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hook_runtime import read_payload  # noqa: E402
from shell_tokens import tokenize  # noqa: E402

_ASSIGN = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=")
_SPLIT_WORD = re.compile(r"^(?:sh_?word_?split|sh|bash|ksh)$", re.IGNORECASE)
_NO_JUDGE = {"echo", "print", "eval", "[[", "[", "test", "case"}
_WRAPPERS = {"time", "command", "builtin", "noglob", "nocorrect", "exec", "nohup", "env"}
# Wrapper options that take the next word as their value: `exec -a NAME`, `env -u NAME`.
_WRAPPER_ARG_OPTS = {("exec", "-a"), ("env", "-u"), ("env", "-C")}
# A printf format with whitespace or a \n/\t escape writes one record per argument, so
# bash's split and zsh's single argument print different things. Without one ('%s',
# '[%s]'), bash glues the split items together and zsh's one argument is what the writer
# meant (finding 646.F2).
_PRINTF_SEP = re.compile(r"\\[nt]|\s")
_CMD_START_WORDS = {"do", "then", "else", "elif", "if", "while", "until", "!", "{"} | _WRAPPERS
_ASSIGN_BUILTINS = {"export", "local", "declare", "typeset", "readonly", "integer"}
_COPY = re.compile(r"^\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?$")

# Shape 2, substitutions: markers of a command that produces a LIST of words. Read on the
# raw substitution body: `tr '\n' ' '` and `' '.join` live inside quotes. `paste -s` is
# judged by _paste_lists, since only a whitespace (or the default tab) delimiter lists.
_LIST_RAW = re.compile(
    r"""tr\s+(['"])\\n\1\s+(['"])\s\2|['"] ['"]\.join"""
    r"""|--name-only|\bls-files\b|\bxargs\b""")
_PASTE = re.compile(r"""\bpaste\b(?P<args>[^|;)`]*)""")
_PASTE_DELIM = re.compile(r"""-\w*d\s*(?:'(?P<sq>[^']*)'|"(?P<dq>[^"]*)"|(?P<bare>\S))""")
# Read with quoted text masked, so a `| head -3` inside a python -c string does not count.
_LIST_MASKED = re.compile(r"""\|\s*head\s+(-n\s*)?-?([2-9]|\d\d)""")
_QUOTED = re.compile(r"""'[^']*'|"(?:[^"\\]|\\.)*\"""")
# The last stage of ONE substitution body reduces its output to one value. Anchored at the
# end of the body, not of the whole value, so a backtick form and a suffix after `)` (Fable
# r1 F4: `$(... | head -1).bak`) are read the same as a bare `$(...)`.
_SINGLE_END = re.compile(
    r"""\|\s*(head|tail)\s+(-n\s*)?-?1\b[^|]*(\|\s*(sed|cut|tr\s+-d|awk)\b[^|]*)*\s*$"""
    r"""|\|\s*wc\b[^|]*(\|\s*tr\b[^|]*)?\s*$|grep\s+-c\b[^|]*\s*$""")

# Shape 4: $NAME followed by a colon and a zsh history modifier letter.
_MODIFIER = re.compile(r"(?<![\\$])\$([A-Za-z_][A-Za-z0-9_]*):([aAcehlPqQrstu])")


def _ref(name: str) -> re.Pattern:
    # $NAME or ${NAME} not followed by more name characters; ${=NAME}, ${NAME[@]} and
    # ${#NAME} do not match.
    return re.compile(r"\$(?:\{" + re.escape(name) + r"\}|" + re.escape(name) + r"(?![A-Za-z0-9_]))")


def _strip_substitutions(v: str) -> str:
    """Remove every $(...) span, balancing parentheses (quotes inside are not read)."""
    out, i = [], 0
    while i < len(v):
        if v.startswith("$(", i):
            depth, j = 0, i + 1
            while j < len(v):
                if v[j] == "(":
                    depth += 1
                elif v[j] == ")":
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            i = j + 1
            continue
        out.append(v[i])
        i += 1
    return "".join(out)


def _classify(raw: str, value: str, scalars: dict) -> str:
    copied = _COPY.match(value)
    if copied:
        return scalars.get(copied.group(1), "plain")      # Q=$P is whatever P is
    if "$(" in raw or "`" in raw:
        return _classify_subst(raw, value)
    return "spaced" if any(c.isspace() for c in value) else "plain"


def _classify_subst(raw: str, value: str) -> str:
    """A value holding a command substitution: "spaced" when it is a list of words,
    otherwise "subst" (one value, judged only as a loop list)."""
    v = value.strip()
    rhs = raw.split("=", 1)[1].lstrip() if "=" in raw else raw
    if rhs.startswith('"') or v.startswith('"'):
        # A double-quoted literal with whitespace outside every $(...) is a word list.
        if re.search(r"\s", _strip_substitutions(v.strip('"'))):
            return "spaced"
    for body in _substitution_bodies(v.strip('"')):
        if _SINGLE_END.search(body):
            continue                                      # reduced to one value
        if (_LIST_RAW.search(body) or _paste_lists(body)
                or _LIST_MASKED.search(_QUOTED.sub("''", body))):
            return "spaced"
    return "subst"


def _substitution_bodies(v: str) -> list[str]:
    """The command text of each top-level `$(...)` and backtick span. Arithmetic `$((...))`
    is skipped: it yields one number."""
    out, i = [], 0
    while i < len(v):
        if v.startswith("$((", i):
            depth, j = 0, i + 1
            while j < len(v):
                depth += {"(": 1, ")": -1}.get(v[j], 0)
                if depth == 0:
                    break
                j += 1
            i = j + 1
        elif v.startswith("$(", i):
            depth, j = 0, i + 1
            while j < len(v):
                depth += {"(": 1, ")": -1}.get(v[j], 0)
                if depth == 0:
                    break
                j += 1
            out.append(v[i + 2:j])
            i = j + 1
        elif v[i] == "`":
            j = v.find("`", i + 1)
            j = len(v) if j < 0 else j
            out.append(v[i + 1:j])
            i = j + 1
        else:
            i += 1
    return out


def _paste_lists(body: str) -> bool:
    """`paste -s` joins lines with its delimiter: a list when the delimiter is whitespace
    or absent (tab), one word otherwise (`paste -sd, -`; Fable r1 F5)."""
    for m in _PASTE.finditer(body):
        args = m.group("args")
        if not re.search(r"(?:^|\s)-\w*s", args):
            continue
        d = _PASTE_DELIM.search(args)
        if d is None:
            return True
        delim = next(x for x in (d.group("sq"), d.group("dq"), d.group("bare")) if x is not None)
        if delim in ("", " ", "\\t", "\t"):
            return True
    return False


def find_violations(command: str) -> list[str]:
    try:
        tokens = tokenize(command)
    except Exception:  # noqa: BLE001 — fail open on anything the tokenizer cannot read
        return []
    return _split_violations(command, tokens) + _modifier_violations(command, tokens)


def _split_violations(src: str, tokens) -> list[str]:
    # A redirect's target (`> $P`, `<<< $P`) is one word in zsh, which is what a redirect
    # wants, so it is dropped here rather than judged as an argument (604.F1/610.F1).
    # A `(` right after `<` or `>` opens a process substitution (`<(echo $P)`), not a
    # target: its first word is a command (replay 2026-11-29: dropping `echo` there put
    # `$retire` in command position).
    words, after_redir = [], False
    for t in tokens:
        if t.kind == "redir":
            after_redir = True
        elif t.kind == "word" and after_redir:
            after_redir = False
        elif t.kind in ("word", "op"):
            after_redir = False
            words.append(t)

    scalars: dict[str, str] = {}   # name -> "spaced" | "subst" | "plain"
    loop_spaced: set[str] = set()
    found: list[str] = []
    at_start = True          # is the next word in command position?
    cmd_word = None          # the command name of the current simple command
    wrapper = None           # the wrapper just read, whose options come before the command
    i = 0
    while i < len(words):
        t = words[i]
        if t.kind == "op":
            at_start, cmd_word, wrapper = True, None, None
            i += 1
            continue
        raw = src[t.start:t.end]

        if at_start:
            m = _ASSIGN.match(t.text) if not raw.startswith(("'", '"')) else None
            if m:
                # An array assignment (`X=(a b)`) has an empty value here, so it lands
                # in "plain" and is never judged: zsh splits arrays correctly.
                # `NAME=v cmd $NAME` is a prefix assignment: it sets NAME in cmd's
                # environment, not for the expansion of cmd's own arguments (591.F2).
                # A chain (`P="a b" X=1 cmd $P`) is prefix too: look past every
                # assignment to the first word that is not one (625.F4).
                j = i + 1
                while j < len(words) and words[j].kind == "word" and _ASSIGN.match(words[j].text):
                    j += 1
                prefix = j < len(words) and words[j].kind == "word"
                if not prefix:
                    scalars[m.group(1)] = _classify(raw, t.text[m.end():], scalars)
                i += 1
                continue     # still in command position after an assignment
            if raw in ("setopt", "emulate"):
                j = i + 1
                while j < len(words) and words[j].kind == "word":
                    if _SPLIT_WORD.match(words[j].text):
                        return found          # splitting is on from here: nothing after counts
                    j += 1
            if raw in _ASSIGN_BUILTINS:
                i = _read_assign_builtin(words, i + 1, src, scalars)
                at_start, cmd_word = True, None
                continue
            if wrapper and raw.startswith("-"):
                # A wrapper's own options are not the command: `command -p`, `time -p`,
                # `nohup --`, and `exec -a NAME`, whose NAME is skipped too (612.F1/624.F1).
                i += 2 if (wrapper, raw) in _WRAPPER_ARG_OPTS else 1
                continue
            if raw in _CMD_START_WORDS:
                wrapper = raw if raw in _WRAPPERS else None
                i += 1
                continue
            if raw == "for":
                i = _read_for(words, i, src, scalars, loop_spaced, found)
                at_start, cmd_word = True, None
                continue
            if wrapper == "env" and not t.quoted and _spaced_refs(raw, scalars, loop_spaced):
                # env's NAME=value words come before the command. A spaced one arrives
                # as ONE word, so env sets a single variable to the rest (replay
                # 2026-10-26: `env -u X $envset python3 ...` inside a loop).
                for name in _spaced_refs(raw, scalars, loop_spaced):
                    found.append(_split_message(raw, name, "env"))
                i += 1
                continue
            # --- shape 5: a spaced scalar as the command word runs as ONE command name
            if not t.quoted:
                for name, kind in scalars.items():
                    if kind == "spaced" and re.fullmatch(_ref(name).pattern, raw):
                        found.append(
                            f"`{raw}` runs the command stored in ${name}, and ${name} holds "
                            f"a value with spaces. zsh runs the whole value as ONE command "
                            f"name, which is not found. Use an array ({name}=(cmd --flag); "
                            f"\"${{{name}[@]}}\" args), ${{={name}}}, or write the command out.")
            cmd_word = os.path.basename(t.text)
            at_start, wrapper = False, None
            if cmd_word == "printf" and not _printf_separates(words, i + 1):
                cmd_word = "printf-glued"
            i += 1
            continue

        # --- shapes 2 and 3: a spaced scalar (the whole word) or a spaced loop item
        # (anywhere in the word) used unquoted as an argument
        if cmd_word not in _NO_JUDGE and cmd_word != "printf-glued" and not t.quoted:
            for name in _spaced_refs(raw, scalars, loop_spaced):
                found.append(_split_message(raw, name, cmd_word))
        i += 1

    return found


def _modifier_violations(src: str, tokens) -> list[str]:
    """Shape 4: `$NAME:x` where x is a zsh history modifier, in any word. Single-quoted
    text is masked first, since it is not expanded."""
    found: list[str] = []
    for t in tokens:
        if t.kind != "word":
            continue
        raw = re.sub(r"'[^']*'", "''", src[t.start:t.end])
        for m in _MODIFIER.finditer(raw):
            name, mod = m.group(1), m.group(2)
            found.append(
                f"`${name}:{mod}` is a zsh modifier on ${name} (:{mod} changes the value), "
                f"not a colon followed by text. Write ${{{name}}}: to keep the colon literal.")
    return found


def _spaced_refs(raw: str, scalars: dict, loop_spaced: set) -> list[str]:
    """Names whose spaced value this unquoted word passes: a spaced scalar as the whole
    word, or a spaced loop item anywhere in it."""
    out = []
    for name in list(scalars) + list(loop_spaced):
        if name in loop_spaced:
            hit = _ref(name).search(raw)
        else:
            hit = scalars.get(name) == "spaced" and re.fullmatch(_ref(name).pattern, raw)
        if hit:
            out.append(name)
    return out


def _split_message(raw: str, name: str, cmd_word: str) -> str:
    return (f"`{raw}` passes ${name} unquoted, and ${name} holds a value with "
            f"spaces (a literal, or a list from a command substitution). zsh does not "
            f"split it, so `{cmd_word}` gets ONE argument. "
            f"Use ${{={name}}}, an array ({name}=(a b); \"${{{name}[@]}}\"), or "
            f"write the arguments out.")


def _printf_separates(words, j) -> bool:
    """Does the printf format starting at words[j] write a separator per argument?
    `--` is skipped. An unreadable or missing format counts as separating, so the
    arguments are still judged."""
    while j < len(words) and words[j].kind == "word" and words[j].text == "--":
        j += 1
    if j >= len(words) or words[j].kind != "word":
        return True
    return bool(_PRINTF_SEP.search(words[j].text))


def _read_assign_builtin(words, j, src, scalars) -> int:
    """Read the words after export/local/declare/... up to the next operator, recording
    each NAME=value. Flags (-a, -r) never match NAME=, and an array assignment
    (`declare -a X=(a b)`) has an empty value here, so it lands in "plain" either way."""
    while j < len(words) and words[j].kind == "word":
        w = words[j]
        m = _ASSIGN.match(w.text)
        if m:
            scalars[m.group(1)] = _classify(src[w.start:w.end], w.text[m.end():], scalars)
        j += 1
    return j


def _read_for(words, i, src, scalars, loop_spaced, found) -> int:
    """At a `for` word. Records the loop variable as spaced when any list item is a quoted
    string with whitespace, flags `for v in $SCALAR`, and returns the index after the list."""
    if i + 2 >= len(words) or words[i + 1].kind != "word":
        return i + 1
    var = words[i + 1].text
    j = i + 2            # the `in` keyword, when present, is an item that matches nothing
    items = []
    while j < len(words) and words[j].kind == "word" and words[j].text != "do":
        items.append(words[j])
        j += 1
    for it in items:
        raw = src[it.start:it.end]
        if it.quoted and any(c.isspace() for c in it.text):
            loop_spaced.add(var)
        for name, kind in scalars.items():   # a quoted "$X" fails the fullmatch on raw
            if kind in ("spaced", "subst") and re.fullmatch(_ref(name).pattern, raw):
                # Not the ${(f)"$(cmd)"} form: Claude Code's Bash safety check refuses it.
                found.append(
                    f"`for {var} in {raw}` loops over the scalar ${name}. zsh runs the "
                    f"loop ONCE, over the whole value. Write `for {var} in ${{={name}}}`, "
                    f"or make {name} an array ({name}=(a b)).")
    return j


def main() -> None:
    p = read_payload()
    if not p.ok:
        sys.exit(0)          # fail open: an unreadable payload is not evidence of a bug
    found = find_violations(p.command or "")
    if not found:
        sys.exit(0)
    print("BLOCKED: zsh word-split mistake (zsh does not split an unquoted $VAR, and reads "
          "$VAR:x as a modifier).\n\n"
          + "\n".join(f"- {f}" for f in found)
          + "\n\nThe Bash tool runs zsh. A bash habit here passes a list as one argument, "
            "loops once, or changes a value, with no error.", file=sys.stderr)
    sys.exit(2)


if __name__ == "__main__":
    main()
