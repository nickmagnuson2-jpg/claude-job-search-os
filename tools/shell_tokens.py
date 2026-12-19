"""shell_tokens.py -- split a shell command line into words, operators, redirections
and heredoc bodies, each with its span in the source.

MECHANISM, not policy: this module only says how the shell would read a command. What
counts as a write, or as a leak, is decided by the caller (check_public_pii.py).

Why it exists. The PII hook found a command's arguments with regexes that decided where
an argument list ended, and a Codex review found a new ordinary shell form each time one
was patched: a quoted expression with spaces, `|` inside quotes, `2>&1` before a file,
a quoted program path (2026-09-28, four rounds). Every one of those is a tokenizing
question, so the fix is one tokenizer, not a fifth regex. Heredocs and source spans were
added so the hook's segmenter and heredoc masker could stop being separate hand-written
scanners that disagreed with this one (Codex review of 6514b88, 2026-09-30).

Covered: single and double quotes (with the backslash escapes double quotes allow),
bash ANSI-C `$'...'` and locale `$"..."` quoting,
backslash escapes and line continuations, adjacent quoted and bare spans joining into one
word, `$(...)`, backticks and `${...}` kept inside their word (the commands inside are
recorded in Token.subs), `#` comments, control operators (`;` `&` `&&` `|` `||` `|&`
`(` `)` newline `;;`), redirections with an optional descriptor number that touches the
operator (`2>&1`, `3<&0`, `&>`, `>>`, `>|`, `<>`, `<<<`, `>&`, `<&`), and heredocs
(`<<` and `<<-`, any delimiter word, quoted or escaped delimiters turning expansion off,
several on one line, bodies emitted as "heredoc" tokens just before the newline that
ends them).

Not covered: `{fd}>` named descriptors, alias or function expansion, and heredocs opened
inside a `$(...)`. An unterminated quote takes the rest of the input as the word; the
shell would refuse to run it at all.

S16 wave 1 adds read(), a recognize-or-refuse reader, below the functions above (which are
unchanged). It returns a Reading, or an Unreadable naming the construct and its offset.
Brace expansion (3186.F2): read() returns Unreadable ("brace expansion") for an unquoted
word holding {a,b} or {a..b}. It does not expand braces, so it cannot report the argv the
shell runs, and {cat,--} would hide a program word and a -- from any word test. `{` and `}`
alone, and {} with no comma or .., stay plain words.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# Inside backticks, an escaped backtick, backslash or dollar is unescaped before the
# command runs, so an escaped backtick there opens a NESTED command substitution.
_BACKTICK_UNESCAPE = re.compile(r"\\([\\`$])")

_CONTROL = ("&&", "||", ";;", "|&", ";", "&", "|", "(", ")")
# Longest first, so `>>` is not read as `>` then `>`.
_REDIR = ("&>>", "<<<", "<<-", "&>", ">>", ">|", ">&", "<<", "<&", "<>", ">", "<")
_HEREDOC_OPS = ("<<", "<<-")


@dataclass
class Token:
    kind: str          # "word" | "op" | "redir" | "heredoc"
    text: str
    quoted: bool = False   # a word: any quoting; a heredoc: its delimiter was quoted
    # Command strings inside `$(...)` or backticks that RUN when this token is
    # expanded (outermost only; a caller recurses for nested ones). Recorded while
    # tokenizing, because only then is an escaped or single-quoted `$(` or backtick
    # distinguishable from a live one.
    subs: list[str] = field(default_factory=list)
    start: int = 0     # span in the source: s[start:end]
    end: int = 0
    # Source spans of this word's quoted segments and substitution bodies, as
    # (kind, start, end): "sq" single-quoted or $'...' (never expands), "dq"
    # double-quoted with no `$` or backtick inside (nothing expands), "dqx"
    # double-quoted with one, "sub" the BODY of a `$( )` or backtick. Per segment,
    # not per word: `--include="*.md"` mixes quoting (strip_literals, Q11).
    spans: list[tuple[str, int, int]] = field(default_factory=list)
    # A `<` redirection token that opens a process substitution `<(X)`: X's text.
    # The token stream is unchanged (the `(` still follows as an op), so nothing that
    # reads tokens sees a difference; only readers of this field do (S25, G7).
    procsub: str | None = None


@dataclass
class Redirection:
    op: str            # includes any descriptor number, e.g. "2>&"
    target: str        # the word after the operator ("" if the line ended)
    body: str | None = None      # a heredoc's body, for `<<` and `<<-`
    # `<(X)`: the command text X, whose output this command reads as a file. The
    # `( X )` group still parses as its own commands; this keeps the link (S25, G7).
    procsub: str | None = None


@dataclass
class SimpleCommand:
    words: list[str] = field(default_factory=list)
    quoted: list[bool] = field(default_factory=list)
    redirections: list[Redirection] = field(default_factory=list)
    subs: list[str] = field(default_factory=list)    # from words, targets, heredoc bodies
    # The command whose stdout is piped into this one (`a | b`: b.fed_by is a), so a
    # caller can see what a shell reads on stdin. repr=False: a pipeline is a chain.
    fed_by: "SimpleCommand | None" = field(default=None, repr=False, compare=False)


def _read_balanced(s: str, i: int, open_ch: str, close_ch: str) -> int:
    """Index just past the `close_ch` matching the `open_ch` at s[i]. Quotes inside
    are skipped. Runs to the end if unbalanced."""
    depth = 0
    n = len(s)
    while i < n:
        ch = s[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "'":
            j = s.find("'", i + 1)
            i = n if j == -1 else j + 1
            continue
        if ch == '"':                  # escapes apply inside double quotes: a
            i += 1                     # backslash-quote is not the end (Codex, 6514b88)
            while i < n and s[i] != '"':
                i += 2 if s[i] == "\\" else 1
            i += 1
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return n


def _param_sub_spans(s: str, i: int, end: int) -> list[tuple[str, int, int]]:
    """"sub" spans for the `$( )` / backtick bodies inside a `${...}` body s[i:end].
    They run when the expansion does (`${x:-$(cmd)}`), so a caller that scans every
    command must see them (Codex/Grok q11-r1 F2). Only Token.spans records them;
    Token.subs stays as it was."""
    out = []
    while i < end:
        if s[i] == "\\":
            i += 2
        elif s[i] == "'":
            j = s.find("'", i + 1)
            i = end if j == -1 else j + 1
        elif s.startswith("$(", i):
            inner, j = _paren_sub(s, i)
            out.append(("sub", i + 2, i + 2 + len(inner)))
            i = j
        elif s[i] == "`":
            out.append(("sub", i + 1, _closing_backtick(s, i)))
            i = _closing_backtick(s, i) + 1
        else:
            i += 1
    return out


def _closing_backtick(s: str, i: int) -> int:
    """Index of the backtick closing the one at s[i] (escapes skipped), or len(s)."""
    k = i + 1
    while k < len(s) and s[k] != "`":
        k += 2 if s[k] == "\\" else 1
    return min(k, len(s))


def _paren_sub(s: str, i: int) -> tuple[str, int]:
    """(inner command, index past it) for the `$(` at s[i]."""
    j = _read_balanced(s, i + 1, "(", ")")
    inner_end = j - 1 if s[j - 1:j] == ")" else j
    return s[i + 2:inner_end], j


def _backtick_sub(s: str, i: int) -> tuple[str, int]:
    """(inner command, index past it) for the backtick at s[i]."""
    k = _closing_backtick(s, i)
    return _BACKTICK_UNESCAPE.sub(r"\1", s[i + 1:k]), k + 1


_ANSI_NAMED = {"a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "n": "\n",
               "r": "\r", "t": "\t", "v": "\v", "\\": "\\", "'": "'", '"': '"', "?": "?"}
_HEX = "0123456789abcdefABCDEF"


def _ansi_c(s: str, j: int) -> tuple[str, int]:
    """Decode a bash $'...' body starting at s[j]; (value, index past the closing quote).

    Decoded as bash does, because the VALUE is the path the shell writes to: a
    partially decoded `$'data/\\x2e\\x2e/docs/f.md'` read as a data/ path while bash
    wrote to docs/ (Codex review of a7d6f2a). An unknown escape is kept as written.
    """
    out: list[str] = []
    n = len(s)
    while j < n and s[j] != "'":
        if s[j] != "\\" or j + 1 >= n:
            out.append(s[j])
            j += 1
            continue
        c = s[j + 1]
        if c in _ANSI_NAMED:
            out.append(_ANSI_NAMED[c])
            j += 2
        elif c in "01234567":
            k = j + 1
            while k < n and k < j + 4 and s[k] in "01234567":
                k += 1
            out.append(chr(int(s[j + 1:k], 8) & 0xFF))
            j = k
        elif c in "xuU":
            width = {"x": 2, "u": 4, "U": 8}[c]
            k = j + 2
            while k < n and k < j + 2 + width and s[k] in _HEX:
                k += 1
            code = int(s[j + 2:k], 16) if k > j + 2 else -1
            # Out-of-range or surrogate: kept as written. Raising here would make the
            # hook fail open (Codex review of 837e638). Bash emits raw BYTES for
            # \\xHH >= 0x80; this yields the code point instead, a documented gap.
            if code < 0 or code > 0x10FFFF or 0xD800 <= code <= 0xDFFF:
                out.append(s[j:k])
            else:
                out.append(chr(code))
            j = k
        elif c == "c" and j + 2 < n and s[j + 2] != "'":
            out.append(chr(ord(s[j + 2]) & 0x1F))
            j += 3
        else:
            out.append(s[j:j + 2])
            j += 2
    return "".join(out), j + 1


def _expansion_subs(text: str) -> list[str]:
    """Commands in `$(...)` and backticks in text read like the inside of double quotes
    (an unquoted heredoc body): a backslash escapes, nothing else quotes."""
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        if text[i] == "\\":
            i += 2
            continue
        if text.startswith("$(", i):
            inner, i = _paren_sub(text, i)
            out.append(inner)
            continue
        if text[i] == "`":
            inner, i = _backtick_sub(text, i)
            out.append(inner)
            continue
        i += 1
    return out


def _read_heredoc_bodies(s: str, pos: int, pending: list[tuple[str, bool, bool]],
                         toks: list[Token]) -> int:
    """Emit one "heredoc" token per pending heredoc, reading bodies from `pos` (the
    first character after the newline that ended the command line). Returns the index
    of the newline after the last delimiter line, or len(s)."""
    n = len(s)
    next_pos = pos - 1
    for delim, strip_tabs, expand in pending:
        body_start = pos
        while True:
            if pos >= n:
                body_end, next_pos = n, n
                break
            le = s.find("\n", pos)
            le = n if le == -1 else le
            line = s[pos:le]
            if (line.lstrip("\t") if strip_tabs else line) == delim:
                body_end, next_pos = pos, le
                break
            pos = le + 1
        body = s[body_start:body_end]
        # quoted=True: the delimiter was quoted or escaped, so the body is literal.
        toks.append(Token("heredoc", body, quoted=not expand,
                          subs=_expansion_subs(body) if expand else [],
                          start=body_start, end=body_end))
        pos = next_pos + 1
    return next_pos


def tokenize(s: str) -> list[Token]:
    toks: list[Token] = []
    word: list[str] = []
    subs: list[str] = []
    spans: list[tuple[str, int, int]] = []
    in_word = False            # a word has started (even if empty, e.g. '')
    quoted = False             # any quote in the word
    escaped = False            # any backslash escape in the word
    wstart = 0
    heredoc_op = None          # set after `<<`: the next word is its delimiter
    pending: list[tuple[str, bool, bool]] = []     # (delimiter, strip tabs, expand body)
    i = 0
    n = len(s)

    def start_word(at: int) -> None:
        nonlocal in_word, wstart
        if not in_word:
            in_word, wstart = True, at

    def end_word(at: int) -> None:
        nonlocal word, in_word, quoted, escaped, subs, spans, heredoc_op
        if in_word:
            text = "".join(word)
            toks.append(Token("word", text, quoted, subs, wstart, at, spans))
            if heredoc_op is not None:
                # Any quoting in the delimiter turns expansion of the body off.
                pending.append((text, heredoc_op == "<<-", not (quoted or escaped)))
                heredoc_op = None
        word, in_word, quoted, escaped, subs, spans = [], False, False, False, [], []

    while i < n:
        ch = s[i]

        if ch in " \t":
            end_word(i)
            i += 1
            continue

        if ch == "\n":
            end_word(i)
            if pending:
                i = _read_heredoc_bodies(s, i + 1, pending, toks)
                pending = []
                if i >= n:
                    break
            toks.append(Token("op", "\n", start=i, end=i + 1))
            i += 1
            continue

        if ch == "#" and not in_word:
            j = s.find("\n", i)
            i = n if j == -1 else j
            continue

        if ch == "\\":
            if i + 1 < n and s[i + 1] == "\n":       # line continuation
                i += 2
                continue
            start_word(i)
            if i + 1 < n:
                word.append(s[i + 1])
            escaped = True
            i += 2
            continue

        if ch == "'":
            start_word(i)
            j = s.find("'", i + 1)
            j = n if j == -1 else j
            word.append(s[i + 1:j])
            spans.append(("sq", i, min(j + 1, n)))
            quoted = True
            i = j + 1
            continue

        if ch == '"':
            start_word(i)
            dq_start, dq_exp = i, False
            i += 1
            while i < n and s[i] != '"':
                if s[i] == "\\" and i + 1 < n and s[i + 1] in '\\"$`\n':
                    if s[i + 1] != "\n":
                        word.append(s[i + 1])
                    i += 2
                    continue
                if s.startswith("$(", i):              # runs inside double quotes
                    inner, j = _paren_sub(s, i)
                    subs.append(inner)
                    spans.append(("sub", i + 2, i + 2 + len(inner)))
                    word.append(s[i:j])
                    dq_exp = True
                    i = j
                    continue
                if s[i] == "`":
                    inner, j = _backtick_sub(s, i)
                    subs.append(inner)
                    spans.append(("sub", i + 1, _closing_backtick(s, i)))
                    word.append(s[i:j])
                    dq_exp = True
                    i = j
                    continue
                if s[i] == "$":
                    dq_exp = True
                word.append(s[i])
                i += 1
            i += 1                                   # closing quote (or past the end)
            spans.append(("dqx" if dq_exp else "dq", dq_start, min(i, n)))
            quoted = True
            continue

        if s.startswith("$'", i):                     # ANSI-C quoting (bash)
            start_word(i)
            sq_start = i
            text, i = _ansi_c(s, i + 2)
            spans.append(("sq", sq_start, min(i, n)))
            word.append(text)
            quoted = True
            continue

        if s.startswith('$"', i):                      # locale quoting: a double quote
            start_word(i)
            i += 1
            continue

        if s.startswith("$(", i):
            start_word(i)
            inner, j = _paren_sub(s, i)
            subs.append(inner)
            spans.append(("sub", i + 2, i + 2 + len(inner)))
            word.append(s[i:j])
            i = j
            continue

        if s.startswith("${", i):                      # parameter expansion, not a command
            start_word(i)
            j = _read_balanced(s, i + 1, "{", "}")
            spans.extend(_param_sub_spans(s, i + 2, j - 1))
            word.append(s[i:j])
            i = j
            continue

        if ch == "`":
            start_word(i)
            inner, j = _backtick_sub(s, i)
            subs.append(inner)
            spans.append(("sub", i + 1, _closing_backtick(s, i)))
            word.append(s[i:j])
            i = j
            continue

        if ch in "<>" or (ch == "&" and s.startswith("&>", i)):
            # A word made only of unquoted digits, touching the operator, is its fd.
            # `&>` takes no descriptor number: in `tee 2&>f` the 2 is an argument.
            fd, rstart = "", i
            if (ch != "&" and in_word and not quoted and not escaped and word
                    and "".join(word).isdigit()):
                fd, rstart = "".join(word), wstart
                word, in_word = [], False
            end_word(i)
            op = next(o for o in _REDIR if s.startswith(o, i))
            psub = (_paren_sub(s, i)[0] if op == "<" and s.startswith("<(", i)
                    else None)
            toks.append(Token("redir", fd + op, start=rstart, end=i + len(op),
                              procsub=psub))
            if op in _HEREDOC_OPS:
                heredoc_op = op
            i += len(op)
            continue

        if ch in ";&|()":
            end_word(i)
            op = next(o for o in _CONTROL if s.startswith(o, i))
            toks.append(Token("op", op, start=i, end=i + len(op)))
            i += len(op)
            continue

        start_word(i)
        word.append(ch)
        i += 1

    end_word(i)
    if pending:                                 # heredoc opened on the last line
        _read_heredoc_bodies(s, n, pending, toks)
    return toks


def simple_commands(s: str) -> list[SimpleCommand]:
    """The command line as simple commands: words, with redirections pulled out.

    Each redirection operator takes the next word as its target, so that word is never
    mistaken for an argument (the defect behind `2>&1 docs/f.md` being missed). Each
    heredoc body is attached to the `<<` that opened it, in order, even when the body
    arrives after later commands on the same line.
    """
    cmds: list[SimpleCommand] = []
    cur = SimpleCommand()
    awaiting_body: list[tuple[SimpleCommand, Redirection]] = []
    toks = tokenize(s)
    # `cat <(X) | sh`: the `( X )` group ends the owner's command before the pipe, so
    # the pipe's left side would be empty. Remember the owner of each open process
    # substitution by paren depth, and when its `)` closes, the pipe that follows is
    # fed by the owner (S25, G7). Nothing else about the command list changes.
    # Words and redirections after that `)` (`cat <(X) FILE | sh`, `cat <(X) <(Y) | sh`)
    # still belong to the owner in the shell, though here they land in a fragment
    # command: the fragment is linked to its owner, and a pipe is fed by the owner and
    # its fragments merged (Fable r1 F1 on 8d86deb9). The command list is unchanged.
    depth = 0
    psub_owners: dict[int, SimpleCommand] = {}
    resume: SimpleCommand | None = None
    continues: dict[int, tuple[SimpleCommand, SimpleCommand]] = {}   # fragment -> owner

    def merged(c: SimpleCommand) -> SimpleCommand:
        chain = [c]
        for _ in range(64):                           # bounded: a broken link cannot spin
            if id(chain[-1]) not in continues:
                break
            chain.append(continues[id(chain[-1])][1])
        if len(chain) == 1:
            return c
        chain.reverse()
        return SimpleCommand(words=[w for x in chain for w in x.words],
                             quoted=[q for x in chain for q in x.quoted],
                             redirections=[r for x in chain for r in x.redirections],
                             subs=[u for x in chain for u in x.subs],
                             fed_by=chain[0].fed_by)

    k = 0
    while k < len(toks):
        t = toks[k]
        if t.kind == "op":
            prev = cur if (cur.words or cur.redirections) else None
            if prev:
                cmds.append(prev)
            feeder = prev if prev is not None else resume
            resume = None
            if t.text == "(":
                depth += 1
            elif t.text == ")":
                resume = psub_owners.pop(depth, None)
                depth = max(depth - 1, 0)
            piped = t.text in ("|", "|&")
            cur = SimpleCommand(fed_by=merged(feeder) if piped and feeder is not None else None)
            if resume is not None:
                continues[id(cur)] = (cur, resume)
            k += 1
            continue
        if t.kind == "heredoc":
            if awaiting_body:
                owner, redir = awaiting_body.pop(0)
                redir.body = t.text
                owner.subs.extend(t.subs)
            k += 1
            continue
        if t.kind == "redir":
            target = ""
            if k + 1 < len(toks) and toks[k + 1].kind == "word":
                target = toks[k + 1].text
                cur.subs.extend(toks[k + 1].subs)
                k += 1
            redir = Redirection(t.text, target, procsub=t.procsub)
            cur.redirections.append(redir)
            if t.procsub is not None:
                psub_owners[depth + 1] = cur
            if t.text.lstrip("0123456789") in _HEREDOC_OPS:
                awaiting_body.append((cur, redir))
            k += 1
            continue
        cur.words.append(t.text)
        cur.quoted.append(t.quoted)
        cur.subs.extend(t.subs)
        k += 1
    if cur.words or cur.redirections:
        cmds.append(cur)
    return cmds


_READER_SECTION = "S16 wave 1: recognize-or-refuse reader, read() and its helpers"
# Everything below is new in S16 wave 1. Nothing above this line changed (parity test:
# tests/scripts/test_shell_tokens_read.py::test_old_functions_byte_identical).
#
# read(text) returns a Reading or an Unreadable. The accepted grammar is the part that
# /bin/bash and /bin/zsh (with the Bash tool options, D14) read the same way (D15). Any
# construct outside it is a refusal naming the construct and its offset, never a guess.
#
# Brace expansion (3186.F2): an unquoted word holding {a,b} or {a..b} is UNREADABLE
# ("brace expansion"). The reader does not expand it, so it cannot report the argv the
# shell runs, and {cat,--} would hide a program word and a -- from any word test. `{` and
# `}` alone, and {} with no comma or .., stay plain words.
#
# Copied tables (3186.F9). The program-word tables below are COPIES of tables in guarded
# hooks that migrate in later waves; tests/scripts/test_shell_tokens_read.py imports each
# source and fails when the two differ. The source of each copy is named on its line.

NG_SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}                      # check_network_git.SHELLS
NG_WRAPPERS = {"env", "command", "exec", "nice", "nohup", "timeout", "caffeinate", "time"}  # check_network_git.WRAPPERS
NG_WRAPPER_VALUE_OPTS = {                                             # check_network_git._WRAPPER_VALUE_OPTS
    "env": {"-u", "--unset", "-C", "--chdir", "-P"},
    "time": {"-o", "--output", "-f", "--format"},
    "nice": {"-n", "--adjustment"},
    "timeout": {"-s", "--signal", "-k", "--kill-after"},
    "caffeinate": {"-t", "-w"},
    "exec": {"-a"},
}
PII_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "su"})   # check_public_pii._SHELLS
PII_WRAPPERS = frozenset({"sudo", "env", "command", "exec", "builtin", "nice", "nohup",  # check_public_pii._WRAPPERS
                          "time", "timeout", "stdbuf", "xargs", "caffeinate", "arch", "!",
                          "then", "do", "else", "elif", "if", "while", "until", "{"})
PY_VALUE_OPTS = {"-W", "-X", "--check-hash-based-pycs"}               # check_heavy_grant.PY_VALUE_OPTS

# Not copies: the reader's own additions for wrappers the copied tables name without
# option rules. Shell keywords are handled by the grammar, not as wrappers.
_KEYWORD_WRAPPERS = {"!", "then", "do", "else", "elif", "if", "while", "until", "{"}
READER_WRAPPERS = (NG_WRAPPERS | set(PII_WRAPPERS)) - _KEYWORD_WRAPPERS
READER_WRAPPER_VALUE_OPTS = {
    **NG_WRAPPER_VALUE_OPTS,
    "stdbuf": {"-i", "-o", "-e"},
    "xargs": {"-n", "-I", "-L", "-P", "-s", "-E", "-d", "-a", "-J", "-R", "-S"},
    "sudo": {"-u", "-g", "-C", "-h", "-p", "-U", "-r", "-t", "-D"},
}
# Shells whose nested programs are read (D14 oracle covers bash, sh and zsh only).
_READ_SHELLS = {"bash", "sh", "zsh"}
_ASSIGN_RAW = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\+?=")
_ARITH_OK = re.compile(r"[\s0-9A-Za-z_+\-*/%<>=!&|^~?:,()]*")
_BRACE_EXP = re.compile(r"\{[^{}]*(?:,|\.\.)[^{}]*\}")
_PARAM_OPS = (":-", ":=", ":+", "%%", "##", "-", "=", "+", "%", "#")
_REFUSED_KEYWORDS = {"case": "case", "esac": "case", "in": "case", "select": "select",
                     "function": "function definition", "coproc": "coproc", "[[": "[[ ]]",
                     "]]": "[[ ]]", "repeat": "repeat", "foreach": "foreach", "((": "(( ))"}
_READ_REDIR = ("&>>", "<<<", "<<-", "&>", ">>", ">|", ">&", "<<", "<&", "<>", ">", "<")
MAX_NEST = 8


@dataclass(frozen=True)
class Unreadable:
    """The reader refused the text: `construct` names what it does not model, at `offset`."""
    construct: str
    offset: int


@dataclass
class RWord:
    span: tuple[int, int]
    raw: str
    literal: bool                 # no unquoted $, backtick, glob character or leading ~ / =
    value: str | None             # after quote removal, when literal
    subs: list = field(default_factory=list)       # Substitution objects that run


@dataclass
class RRedirect:
    op: str
    span: tuple[int, int]
    target: RWord | None


@dataclass
class Heredoc:
    delimiter: str
    quoted: bool
    strip_tabs: bool
    op_offset: int
    body: str = ""
    body_span: tuple[int, int] = (0, 0)
    subs: list = field(default_factory=list)        # running substitutions in an unquoted body


@dataclass
class RCommand:
    span: tuple[int, int]
    words: list
    redirects: list
    heredocs: list
    context: str                  # top, subst, heredoc, nested
    conditional: bool             # after && or ||, in a branch or loop body, or in ${NAME op word}
    kind: str = "simple"          # simple, or for-header (words of `for NAME in ...`, not run)
    program_index: int | None = None
    stdin_from: "RCommand | None" = None
    nested: "Reading | None" = None
    outer_span: tuple[int, int] | None = None       # the outer word holding a nested program


@dataclass
class Substitution:
    span: tuple[int, int]
    commands: list
    depth: int
    context: str                  # subst, or heredoc for one in an unquoted heredoc body
    conditional: bool


@dataclass
class Reading:
    text: str
    commands: list
    heredocs: list


class _Refuse(Exception):
    def __init__(self, construct: str, offset: int):
        super().__init__(construct, offset)
        self.construct, self.offset = construct, offset


class _Reader:
    def __init__(self, text: str):
        self.s, self.n = text, len(text)
        self.pending: list = []            # (Heredoc, depth, conditional, context)
        self.heredocs: list = []

    # ---- words
    def blank(self, i: int) -> int:
        s, last = self.s, -1
        while i < self.n:
            if i <= last:                  # progress guard: fail closed
                raise _Refuse("no progress", max(i, 0))
            last = i
            if s[i] in " \t":
                i += 1
            elif s.startswith("\\\n", i):
                i += 2
            else:
                break
        return i

    def word(self, i: int, depth: int, cond: bool) -> RWord:
        s, start = self.s, i
        literal, val, mask, subs = True, [], [], []
        last = -1
        while i < self.n:
            if i <= last:                  # progress guard: fail closed
                raise _Refuse("no progress", max(i, 0))
            last = i
            c = s[i]
            if c in " \t\n;&|<>)":
                break
            if c == "(":
                if s.startswith("()", i):
                    raise _Refuse("function definition", i)
                if "".join(mask) == "=":
                    raise _Refuse("=( )", start)
                raise _Refuse("glob qualifier", i)
            if c == "\\":
                if s.startswith("\\\n", i):
                    i += 2
                    continue
                if i + 1 >= self.n:
                    raise _Refuse("trailing backslash", i)
                val.append(s[i + 1]); mask.append("\0"); i += 2
                continue
            if c == "'":
                j = s.find("'", i + 1)
                if j < 0:
                    raise _Refuse("unterminated quote", i)
                val.append(s[i + 1:j]); mask.append("\0"); i = j + 1
                continue
            if c == '"':
                i, lit = self.dquote(i, depth, cond, subs, val)
                literal &= lit; mask.append("\0")
                continue
            if c == "`":
                raise _Refuse("backtick", i)
            if c == "$":
                i, lit = self.dollar(i, depth, cond, subs, val, "unquoted")
                literal &= lit; mask.append("\0")
                continue
            if c in "*?[" or (i == start and c in "~="):
                literal = False
            val.append(c); mask.append(c); i += 1
        m = "".join(mask)
        if _BRACE_EXP.search(m):
            raise _Refuse("brace expansion", start)
        return RWord((start, i), s[start:i], literal, "".join(val) if literal else None, subs)

    def dquote(self, i: int, depth: int, cond: bool, subs: list, val: list):
        s, open_at, literal = self.s, i, True
        i += 1
        while True:
            if i >= self.n:
                raise _Refuse("unterminated quote", open_at)
            c = s[i]
            if c == '"':
                return i + 1, literal
            if c == "\\":
                nx = s[i + 1] if i + 1 < self.n else ""
                if nx == "\n":
                    i += 2
                elif nx in ('$', '`', '"', '\\'):
                    val.append(nx); i += 2
                else:
                    val.append("\\"); i += 1
                continue
            if c == "`":
                raise _Refuse("backtick", i)
            if c == "$":
                i, lit = self.dollar(i, depth, cond, subs, val, "dquote")
                literal &= lit
                continue
            val.append(c); i += 1

    def dollar(self, i: int, depth: int, cond: bool, subs: list, val: list, ctx: str):
        s = self.s
        nx = s[i + 1] if i + 1 < self.n else ""
        if s.startswith("$((", i):
            k, d = i + 3, 0
            while k < self.n:
                if s[k] == "(":
                    d += 1
                elif s[k] == ")":
                    if d == 0:
                        break
                    d -= 1
                k += 1
            if not s.startswith("))", k) or not _ARITH_OK.fullmatch(s[i + 3:k]):
                raise _Refuse("$((...))", i)
            return k + 2, False
        if nx == "(":
            sub = self.sub(i, depth, cond, "heredoc" if ctx == "heredoc" else "subst")
            subs.append(sub)
            return sub.span[1], False
        if nx == "{":
            return self.param(i, depth, cond, subs, ctx), False
        if nx == "'":
            raise _Refuse("$'...'", i)
        if nx == '"':
            if ctx in ("unquoted", "pword"):
                raise _Refuse('$"..."', i)
            val.append("$")
            return i + 1, True
        if nx == "[":
            raise _Refuse("$[...]", i)
        if nx and (nx.isalpha() or nx == "_"):
            k = i + 1
            while k < self.n and (s[k].isalnum() or s[k] == "_"):
                k += 1
            return k, False
        if nx and (nx.isdigit() or nx in "?#$!@*-"):
            return i + 2, False
        val.append("$")
        return i + 1, True

    def param(self, i: int, depth: int, cond: bool, subs: list, ctx: str) -> int:
        s, j = self.s, i + 2
        m = re.match(r"#[A-Za-z_]\w*\}|#[0-9]+\}", s[j:])
        if m:
            return j + len(m.group(0))
        m = re.match(r"[A-Za-z_]\w*|[0-9]+|[?#$!@*\-]", s[j:])
        if not m:
            raise _Refuse("${...}", i)
        j += len(m.group(0))
        if s.startswith("}", j):
            return j + 1
        op = next((o for o in _PARAM_OPS if s.startswith(o, j)), None)
        if op is None:
            raise _Refuse("${...}", i)
        j += len(op)
        wcond = cond or op in (":-", ":=", ":+", "-", "=", "+")
        while True:
            if j >= self.n:
                raise _Refuse("unterminated ${", i)
            c = s[j]
            if c == "}":
                return j + 1
            if c == "\\":
                j += 2
                continue
            if c == "'" or c == "{" or (c == '"' and ctx != "unquoted"):
                raise _Refuse("${...}", j)
            if c == "`":
                raise _Refuse("backtick", j)
            if c == '"':
                j, _ = self.dquote(j, depth, wcond, subs, [])
                continue
            if c == "$":
                j, _ = self.dollar(j, depth, wcond, subs, [], "pword")
                continue
            j += 1

    def sub(self, i: int, depth: int, cond: bool, ctx: str) -> Substitution:
        cmds, end = self.commands(i + 2, depth + 1, cond, ctx, opener=i)
        return Substitution((i, end), cmds, depth + 1, ctx, cond)

    # ---- heredocs
    def read_pending(self, i: int, depth: int) -> int:
        s = self.s
        todo, self.pending = self.pending, []
        for hd, d, cond, ctx in todo:
            if d != depth:
                raise _Refuse("heredoc across substitution", hd.op_offset)
            start = pos = i
            last = -1
            while True:
                if pos <= last:            # progress guard: fail closed
                    raise _Refuse("no progress", hd.op_offset)
                last = pos
                end = s.find("\n", pos)
                line_end = self.n if end < 0 else end
                line = s[pos:line_end]
                if (line.lstrip("\t") if hd.strip_tabs else line) == hd.delimiter:
                    hd.body, hd.body_span = s[start:pos], (start, pos)
                    i = min(line_end + 1, self.n)
                    break
                if end < 0:
                    raise _Refuse("unterminated heredoc", hd.op_offset)
                pos = end + 1
            if not hd.quoted:
                self.heredoc_body(hd, depth, cond)
        return i

    def heredoc_body(self, hd: Heredoc, depth: int, cond: bool) -> None:
        # G22: a backslash escapes only $, backtick, backslash and newline; quotes are text.
        s, (j, end) = self.s, hd.body_span
        while j < end:
            c = s[j]
            if c == "\\":
                j += 2 if j + 1 < end and s[j + 1] in "$`\\\n" else 1
            elif c == "`":
                raise _Refuse("backtick", j)
            elif c == "$":
                j, _ = self.dollar(j, depth, cond, hd.subs, [], "heredoc")
                if j > end:
                    raise _Refuse("heredoc body", hd.body_span[0])
            else:
                j += 1

    # ---- command lists
    def commands(self, i: int, depth: int, cond: bool, ctx: str, opener: int | None):
        s = self.s
        cmds: list = []
        stack: list = []               # one flag per open if/while/until/for: in a branch yet
        andor = False
        pipe_from = None
        cur: dict | None = None

        def now_cond():
            return cond or andor or any(stack)

        def finish():
            nonlocal cur, pipe_from
            if cur and (cur["words"] or cur["redirects"]):
                c = RCommand((cur["start"], cur["end"]), cur["words"], cur["redirects"],
                             cur["heredocs"], ctx, cur["cond"], cur["kind"],
                             stdin_from=pipe_from)
                cmds.append(c)
                cur = None
                return c
            cur = None
            return None

        def begin(at):
            nonlocal cur
            if cur is None:
                cur = {"start": at, "end": at, "words": [], "redirects": [], "heredocs": [],
                       "cond": now_cond(), "kind": "simple"}
            return cur

        last = -1
        while True:
            if i <= last:                  # progress guard: fail closed
                raise _Refuse("no progress", max(i, 0))
            last = i
            i = self.blank(i)
            if i >= self.n:
                if opener is not None:
                    raise _Refuse("unterminated $(" if s.startswith("$(", opener) else "unterminated (", opener)
                finish()
                if stack:
                    raise _Refuse("unterminated block", self.n - 1)
                if self.pending:
                    raise _Refuse("unterminated heredoc", self.pending[0][0].op_offset)
                return cmds, i
            c = s[i]
            if c == "#":
                while i < self.n and s[i] != "\n":
                    i += 1
                continue
            if c == "\n":
                finish(); pipe_from = None; andor = False
                i = self.read_pending(i + 1, depth) if self.pending else i + 1
                continue
            if c in "<>" and s.startswith("(", i + 1):
                raise _Refuse("process substitution", i)
            if s.startswith("&!", i) or s.startswith("&|", i):
                raise _Refuse("zsh-only operator", i)
            op = next((o for o in _READ_REDIR if s.startswith(o, i)), None)
            if op is not None:
                self.redirect(i, op, begin(i), depth, ctx)
                i = cur["end"]
                continue
            if s.startswith("&&", i) or s.startswith("||", i):
                finish(); pipe_from = None; andor = True; i += 2
                continue
            if s.startswith(";;", i):
                raise _Refuse("case", i)
            if s.startswith("|&", i) or c == "|":
                pipe_from = finish(); i += 2 if s.startswith("|&", i) else 1
                continue
            if c in ";&":
                finish(); pipe_from = None; andor = False; i += 1
                continue
            if c == ")":
                if opener is None:
                    raise _Refuse("unmatched )", i)
                finish()
                if stack:
                    raise _Refuse("unterminated block", i)
                if any(p[1] == depth for p in self.pending):
                    raise _Refuse("heredoc inside substitution", self.pending[0][0].op_offset)
                return cmds, i + 1
            if c == "(":
                if cur is not None:
                    raise _Refuse("glob qualifier", i)
                if s.startswith("((", i):
                    raise _Refuse("(( ))", i)
                inner, i = self.commands(i + 1, depth, now_cond(), ctx, opener=i)
                cmds.extend(inner)
                continue
            w = self.word(i, depth, cond)
            if cur is None and w.literal and w.raw == w.value:
                kw = w.value
                if kw in _REFUSED_KEYWORDS and not (kw == "in"):
                    raise _Refuse(_REFUSED_KEYWORDS[kw], i)
                if kw in ("if", "while", "until"):
                    stack.append(False); i = w.span[1]
                    continue
                if kw in ("then", "do", "else", "elif"):
                    if not stack:
                        raise _Refuse("unmatched keyword", i)
                    stack[-1] = True; i = w.span[1]
                    continue
                if kw in ("fi", "done"):
                    if not stack:
                        raise _Refuse("unmatched keyword", i)
                    stack.pop(); i = w.span[1]
                    continue
                if kw in ("{", "}", "!"):
                    i = w.span[1]
                    continue
                if kw == "in":
                    raise _Refuse("case", i)
                if kw == "for":
                    if s.startswith("((", self.blank(w.span[1])):
                        raise _Refuse("(( ))", i)
                    begin(i)["kind"] = "for-header"
                    stack.append(False)
            # a word of digits touching < or > is a descriptor number, not an argument
            if w.literal and w.raw.isdigit() and w.span[1] < self.n and s[w.span[1]] in "<>":
                begin(i)
                op = next(o for o in _READ_REDIR if s.startswith(o, w.span[1]))
                self.redirect(w.span[1], op, cur, depth, ctx)
                i = cur["end"]
                continue
            if w.literal and re.fullmatch(r"\{\w+\}", w.raw) and w.span[1] < self.n and s[w.span[1]] in "<>":
                raise _Refuse("named descriptor", i)
            cmd = begin(i)
            cmd["words"].append(w)
            cmd["end"] = i = w.span[1]

    def redirect(self, i: int, op: str, cmd: dict, depth: int, ctx: str) -> None:
        j = self.blank(i + len(op))
        if j >= self.n or self.s[j] in "\n;&|<>()":
            raise _Refuse("redirection without target", i)
        w = self.word(j, depth, cmd["cond"])
        cmd["end"] = w.span[1]
        if op in ("<<", "<<-"):
            if w.subs or "$" in w.raw or "`" in w.raw:
                raise _Refuse("heredoc delimiter", j)
            quoted = any(q in w.raw for q in "'\"\\")
            value = w.value if w.value is not None else w.raw
            hd = Heredoc(value, quoted, op == "<<-", i)
            cmd["heredocs"].append(hd)
            self.heredocs.append(hd)
            self.pending.append((hd, depth, cmd["cond"], ctx))
        cmd["redirects"].append(RRedirect(op, (i, w.span[1]), w))


# ---- public API

def program_index(words: list) -> int | None:
    """Index of the program word after NAME= assignments and the wrapper table, or None
    when the command runs no program (assignments only, or a wrapper with nothing after)."""
    i, n = 0, len(words)
    while i < n and _ASSIGN_RAW.match(words[i].raw):
        i += 1
    while i < n:
        w = words[i]
        if not w.literal:
            return i
        base = w.value.rsplit("/", 1)[-1]
        if base not in READER_WRAPPERS:
            return i
        opts = READER_WRAPPER_VALUE_OPTS.get(base, set())
        i += 1
        while i < n and words[i].literal and words[i].value.startswith("-") and words[i].value != "-":
            v = words[i].value
            i += 1
            if v == "--":
                break
            if v in opts:
                i += 1
        if base == "env":
            while i < n and _ASSIGN_RAW.match(words[i].raw):
                i += 1
        if base == "timeout" and i < n:
            i += 1
    return None


def iter_commands(reading: Reading):
    """Every command at any depth: top level, in substitutions (words, redirection targets,
    unquoted heredoc bodies) and in nested programs."""
    for c in reading.commands:
        yield from _walk(c)


def _subs_of(c: RCommand):
    for w in c.words:
        yield from w.subs
    for r in c.redirects:
        if r.target is not None:
            yield from r.target.subs
    for hd in c.heredocs:
        yield from hd.subs


def _walk(c: RCommand):
    yield c
    for sub in _subs_of(c):
        for inner in sub.commands:
            yield from _walk(inner)
    if c.nested is not None:
        yield from iter_commands(c.nested)


def running_substitutions(reading: Reading):
    """Every running $( ) body at any depth, including those inside nested programs and
    unquoted heredoc bodies. Each carries its simple commands; each command carries its
    words (literal flag, value, span) and program_index."""
    for c in iter_commands(reading):
        yield from _subs_of(c)


def _stdin_program(c: RCommand, p: int):
    """Text a shell with no -c and no script operand reads from stdin, if literal (G19)."""
    if c.heredocs:
        hd = c.heredocs[-1]
        if not hd.quoted and re.search(r"[$`\\]", hd.body):
            raise _Refuse("nested program not literal", hd.body_span[0])
        return hd.body, hd.body_span
    here = [r for r in c.redirects if r.op == "<<<"]
    if here:
        t = here[-1].target
        if not t.literal:
            raise _Refuse("nested program not literal", t.span[0])
        return t.value + "\n", t.span
    if any(r.op in ("<", "<>", "<&") for r in c.redirects):
        raise _Refuse("shell stdin not literal", c.span[0])
    src = c.stdin_from
    if src is not None and src.program_index is not None:
        args = src.words[src.program_index:]
        prog = args[0].value.rsplit("/", 1)[-1] if args[0].literal else None
        rest = args[1:]
        if all(a.literal for a in rest):
            if prog == "echo" and not any(a.value.startswith("-") for a in rest):
                return " ".join(a.value for a in rest) + "\n", (src.span[0], src.span[1])
            if prog == "printf" and len(rest) == 1 and not re.search(r"[%\\]", rest[0].value):
                return rest[0].value, rest[0].span
    raise _Refuse("shell stdin not literal", c.span[0])


def _nested_text(c: RCommand):
    p = c.program_index
    if p is None or not c.words[p].literal:
        return None
    words = c.words
    prog = words[p].value.rsplit("/", 1)[-1]
    if prog == "eval":
        args = words[p + 1:]
        if not args:
            return None
        if not all(a.literal for a in args):
            raise _Refuse("nested program not literal", args[0].span[0])
        return " ".join(a.value for a in args), (args[0].span[0], args[-1].span[1])
    if prog in ("dash", "ksh"):
        raise _Refuse("nested shell not modeled", words[p].span[0])
    if prog not in _READ_SHELLS:
        return None
    k, cflag, sflag = p + 1, False, False
    while k < len(words):
        w = words[k]
        if not w.literal:
            raise _Refuse("nested program not literal", w.span[0])
        v = w.value
        if v in ("--", "-"):
            k += 1
            break
        if len(v) > 1 and v[0] in "-+":
            if v.startswith("--"):
                if v not in ("--norc", "--noprofile", "--posix", "--login", "--noediting"):
                    raise _Refuse("shell option", w.span[0])
                k += 1
                continue
            if not v[1:].isalpha():
                raise _Refuse("shell option", w.span[0])
            cflag |= "c" in v[1:]
            sflag |= "s" in v[1:]
            k += 2 if ("o" in v[1:] or "O" in v[1:]) else 1
            continue
        break
    if cflag:
        if k >= len(words):
            raise _Refuse("nested program not literal", c.span[0])
        if not words[k].literal:
            raise _Refuse("nested program not literal", words[k].span[0])
        return words[k].value, words[k].span
    if k < len(words) and not sflag:
        return None                      # a script operand: a run of that file
    return _stdin_program(c, p)


def _read(text: str, nest: int) -> Reading:
    if nest > MAX_NEST:
        raise _Refuse("nesting too deep", 0)
    r = _Reader(text)
    cmds, _ = r.commands(0, 0, False, "top", None)
    reading = Reading(text, cmds, r.heredocs)
    for c in list(iter_commands(reading)):
        c.program_index = None if c.kind != "simple" else program_index(c.words)
    for c in list(iter_commands(reading)):
        found = _nested_text(c)
        if found is None:
            continue
        inner_text, outer = found
        try:
            inner = _read(inner_text, nest + 1)
        except _Refuse as e:
            raise _Refuse(e.construct, outer[0]) from None
        for ic in iter_commands(inner):
            if ic.context == "top":
                ic.context = "nested"
            ic.conditional = ic.conditional or c.conditional
            if ic.outer_span is None:
                ic.outer_span = outer
        c.nested = inner
    return reading


def read(text: str) -> Reading | Unreadable:
    """Read a whole command text (multi-line, continuations joined) the way bash and the
    Bash tool's zsh both read it, or refuse. Returns a Reading, or an Unreadable naming
    the construct and its offset in `text`. Never guesses at a construct it does not model."""
    try:
        return _read(text, 0)
    except _Refuse as e:
        return Unreadable(e.construct, max(0, min(e.offset, len(text) - 1)))
