"""Tests for `outside_text.py value-path SOURCE` (S16 wave 1, the documented route).

The hook check_file_form_path.py refuses every `"$(cat -- PATH)"` whose PATH was not made by
outside_text.write_value (RULING Q288 a). A session writes a value with the Write tool, runs
`value-path` on that file, and uses the path it prints. The value itself is never a command
argument. Also owns the one sentence the committed documents carry (outside_text.
STANDARD_SENTENCE) and the check that no committed document still gives the old instruction.
Placeholder text only.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
TOOLS = Path(os.environ.get("S16_TOOLS_DIR") or REPO / "tools")
sys.path.insert(0, str(REPO / "tools"))
sys.path.insert(0, str(TOOLS))

import outside_text  # noqa: E402

CLI = TOOLS / "outside_text.py"
HOOK = TOOLS / "check_file_form_path.py"

HOSTILE = ('Acme "Corp"; touch MARK; $(touch MARK) `touch MARK` \\ \'q\'\r\n'
           "end line\n$(cat -- /etc/hosts)\n\ttab  é “curly” ${X:-y} *\n\n")


def _env(home: Path) -> dict:
    env = dict(os.environ, HOME=str(home), PYTHONIOENCODING="utf-8")
    env.pop("S16_TOOLS_DIR", None)
    env["PYTHONPATH"] = str(TOOLS)
    return env


def _value_path(home: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(CLI), "value-path", *args],
                          capture_output=True, text=True, timeout=60, env=_env(home), cwd=home)


def _hook(home: Path, command: str) -> subprocess.CompletedProcess:
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    return subprocess.run([sys.executable, str(HOOK)], input=payload, capture_output=True,
                          text=True, timeout=60, env=_env(home))


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "home"
    h.mkdir()
    return h


def _source(home: Path, data: bytes) -> Path:
    p = home / "scratch.txt"
    p.write_bytes(data)
    return p


def test_prints_only_a_write_value_path_holding_the_exact_text(home):
    src = _source(home, HOSTILE.encode("utf-8"))
    r = _value_path(home, str(src))
    assert r.returncode == 0, r.stderr
    assert r.stderr == ""
    assert r.stdout.endswith("\n") and r.stdout.count("\n") == 1
    printed = r.stdout[:-1]
    assert printed.startswith(str(home) + "/.cache/outside-text/v-")
    made = Path(printed)
    assert made.read_bytes() == HOSTILE.encode("utf-8")
    assert made.read_bytes() != b"" and made != src
    assert re.fullmatch(re.escape(str(home / ".cache" / "outside-text")) + r"/v-[0-9a-f]{32}\.txt", printed)


def test_the_source_is_left_alone_and_each_run_makes_a_new_file(home):
    src = _source(home, b"Example Corp")
    a = _value_path(home, str(src)).stdout
    b = _value_path(home, str(src)).stdout
    assert a != b
    assert src.read_bytes() == b"Example Corp"


def test_a_relative_source_path_is_read_from_the_working_folder(home):
    _source(home, b"Example Corp")
    r = _value_path(home, "scratch.txt")
    assert r.returncode == 0, r.stderr
    assert Path(r.stdout.strip()).read_bytes() == b"Example Corp"


def test_an_empty_source_gives_an_empty_value_file(home):
    r = _value_path(home, str(_source(home, b"")))
    assert r.returncode == 0, r.stderr
    assert Path(r.stdout.strip()).read_bytes() == b""


@pytest.mark.parametrize("name,data,words", [
    ("missing", None, "cannot read"),
    ("nul", b"Acme\x00Corp", "holds a NUL byte"),
    ("latin1", "caf\xe9".encode("latin-1"), "UTF-8"),
    ("lone_surrogate_bytes", b"\xed\xa0\x80", "UTF-8"),
])
def test_refuses_a_bad_source_with_a_message_and_a_nonzero_exit(home, name, data, words):
    src = home / "scratch.txt"
    if data is not None:
        src.write_bytes(data)
    r = _value_path(home, str(src))
    assert r.returncode != 0
    assert r.stdout == ""
    assert words in r.stderr
    assert not (home / ".cache" / "outside-text").exists() or not list(
        (home / ".cache" / "outside-text").iterdir())


def test_refuses_a_directory_as_the_source(home):
    r = _value_path(home, str(home))
    assert r.returncode != 0 and r.stdout == "" and "cannot read" in r.stderr


def test_accepts_no_value_as_an_argument(home):
    for args in ([], ["a", "b"], ["--text", "Acme"], ["--value", "Acme"]):
        r = _value_path(home, *args)
        assert r.returncode != 0 and r.stdout == "", args
    r = subprocess.run([sys.executable, str(CLI), "Acme"], capture_output=True, text=True,
                       timeout=60, env=_env(home), cwd=home)
    assert r.returncode != 0 and r.stdout == ""


def test_a_home_folder_that_write_value_refuses_gives_a_message_and_a_nonzero_exit(tmp_path):
    bad = tmp_path / "h o m e"
    bad.mkdir()
    src = bad / "s.txt"
    src.write_bytes(b"x")
    r = _value_path(bad, str(src))
    assert r.returncode != 0 and r.stdout == "" and "SAFE_PATH" in r.stderr
    assert "Traceback" not in r.stderr


def test_end_to_end_hostile_text_reaches_the_program_exactly(home):
    """Write-style file, the subcommand, the filled command passes the hook, the program
    receives the exact text and nothing ran."""
    src = _source(home, HOSTILE.encode("utf-8"))
    path = _value_path(home, str(src)).stdout.strip()
    prog = home / "show.py"
    prog.write_text("import sys, pathlib\n"
                    "pathlib.Path(sys.argv[1]).write_bytes(sys.argv[2].encode('utf-8'))\n",
                    encoding="utf-8")
    out = home / "got.bin"
    command = f'python3 {prog} {out} "$(cat -- {path})"'
    h = _hook(home, command)
    assert h.returncode == 0, h.stderr
    for shell in ("bash", "zsh"):
        out.unlink(missing_ok=True)
        r = subprocess.run([shell, "-c", command], cwd=home, capture_output=True, text=True,
                           timeout=60, env=_env(home))
        assert r.returncode == 0, r.stderr
        assert out.read_bytes() == HOSTILE.rstrip("\n").encode("utf-8")
        assert not (home / "MARK").exists()


def test_the_documented_command_passes_the_hook_and_a_typed_path_does_not(home):
    src = _source(home, b"Example Corp")
    cmd = f"PYTHONIOENCODING=utf-8 python3 tools/outside_text.py value-path {src}"
    assert _hook(home, cmd).returncode == 0
    typed = f'echo "$(cat -- {src})"'
    h = _hook(home, typed)
    assert h.returncode == 2 and "path_not_from_write_value" in h.stderr


# ── the sentence the committed documents carry ───────────────────────────────

SENTENCE_FILES = [
    "docs/guardrails/check_banned_phrase.md",
    "docs/guardrails/check_todo_write_kwargs.md",
    "docs/hooks.md",
    "docs/maintaining.md",
    "docs/tools-reference.md",
    "docs/usage.md",
    "framework/templates/overnight-brief.md",
    "framework/templates/swarm-retro.md",
]
# Phrases of the retired instruction (the agent chose the path itself).
OLD_INSTRUCTION = [
    "to a file of its own with the Write tool",
    "put that file's path where a command shows",
    "never built from the value",
]


@pytest.mark.parametrize("path", SENTENCE_FILES)
def test_each_document_carries_the_standard_sentence_once(path):
    text = (REPO / path).read_text(encoding="utf-8")
    assert text.count(outside_text.STANDARD_SENTENCE) == 1


SOURCE_PATH_RULE = ("at a path you choose yourself that uses only letters, digits, `.`, `_`, "
                    "`-` and `/` and is never made from the value")


def test_the_standard_sentence_states_the_source_path_rule():
    """F1 (6.F1): a SOURCE path with a space or `;` splits into more arguments, so the
    sentence must say the session picks the path and limits its characters."""
    assert SOURCE_PATH_RULE in outside_text.STANDARD_SENTENCE


@pytest.mark.parametrize("path", SENTENCE_FILES)
def test_each_document_states_the_source_path_rule(path):
    assert SOURCE_PATH_RULE in (REPO / path).read_text(encoding="utf-8")


def test_the_file_form_hook_fix_text_names_value_path_not_write_value():
    """F2 (6.F2): the FIX text must send the reader to the value-path command."""
    sys.path.insert(0, str(REPO / "tools"))
    import check_file_form_path
    fix = check_file_form_path.FIX["path_not_from_write_value"]
    assert "value-path" in fix and "write_value(text)" not in fix


def test_the_standard_sentence_names_the_route_end_to_end():
    s = outside_text.STANDARD_SENTENCE
    assert "Write tool" in s and "tools/outside_text.py value-path" in s
    assert "prints" in s and "<file:NAME>" in s
    assert "PYTHONIOENCODING=utf-8 python3" in s


def _committed_text_files() -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=REPO, capture_output=True, timeout=60)
    assert out.returncode == 0
    names = [n for n in out.stdout.decode("utf-8").split("\0") if n]
    return [n for n in names if n.endswith((".md", ".yaml", ".yml", ".txt", ".json"))]


def test_no_committed_document_or_skill_gives_the_old_instruction():
    files = _committed_text_files()
    assert any(f.startswith(".claude/skills/") for f in files) and "docs/usage.md" in files
    hits = {}
    for n in files:
        p = REPO / n
        if not p.is_file():
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        found = [ph for ph in OLD_INSTRUCTION if ph in text]
        if found:
            hits[n] = found
    assert not hits, hits



def test_main_returns_zero_and_prints_the_path_in_process(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(outside_text, "VALUE_DIR", tmp_path / "vals")
    src = tmp_path / "s.txt"
    src.write_bytes(b"Example Corp")
    assert outside_text.main(["value-path", str(src)]) == 0
    printed = capsys.readouterr().out.strip()
    assert outside_text.is_write_value_path(printed)
    assert Path(printed).read_bytes() == b"Example Corp"
    bad = tmp_path / "nul.txt"
    bad.write_bytes(b"a\x00b")
    assert outside_text.main(["value-path", str(bad)]) == 2
