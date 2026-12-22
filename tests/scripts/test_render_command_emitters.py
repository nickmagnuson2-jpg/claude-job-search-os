"""Each tool that prints a command builds it with outside_text.render_command (swarm 122026 S1).

test_shell_shape_corpus.py judges the printed line. This file judges where the quoting came from:
the one helper, not a copy of it in the emitter (output/swarm-121326/audit/REPORT.md section 1,
paths S1, S2 and S4). The producers are the corpus's own, so each emitter is really called.
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))
sys.path.insert(0, str(REPO / "tests" / "scripts"))

import outside_text  # noqa: E402
import test_shell_shape_corpus as corpus  # noqa: E402

HOSTILE = dict(corpus.SHAPES)["cmdsub"]

# (tool, printing function, corpus emitter ids that reach it)
PRINTERS = [
    ("land_branch", "check", ["land_branch_push_branch", "land_branch_push_worktree"]),
    ("land_branch", "_merge_push", ["land_branch_merge_push", "land_branch_verify_landed"]),
    ("cross_model_gate", "check", ["cross_model_gate"]),
    ("concurrent_commit_guard", "stale_review_note", ["concurrent_commit_guard"]),
    ("prior_art", "commit_note", ["prior_art"]),
    ("swarm_lessons_write", "bump_evidence_defect",
     ["swarm_lessons_write_rule", "swarm_lessons_write_ref"]),
    ("launch_swarm", "org_cron_prompt",
     ["launch_swarm_org", "launch_swarm_run", "launch_swarm_run_rel", "launch_swarm_brief_rel",
      "launch_swarm_since"]),
    ("nightly_run", "cmd_evening", ["nightly_run_org", "nightly_run_brief"]),
    ("swarm_retro", "gate_problems", []),     # its one value cannot be hostile: see the corpus
]
TOOLS = sorted({p[0] for p in PRINTERS})
EMITTER_ROWS = [(tool, eid) for tool, _f, eids in PRINTERS for eid in eids]


@pytest.mark.parametrize("tool,eid", EMITTER_ROWS, ids=[e for _t, e in EMITTER_ROWS])
def test_the_printed_value_was_quoted_by_render_command(tool, eid, tmp_path, monkeypatch):
    real, calls = outside_text.render_command, []

    def spy(parts):
        parts = list(parts)
        out = real(parts)
        calls.append((parts, out))
        return out

    monkeypatch.setattr(outside_text, "render_command", spy)
    module = __import__(tool)
    if hasattr(module, "render_command"):
        monkeypatch.setattr(module, "render_command", spy)
    for var in ("LB_HOOK_LOG", "LB_ARGV_LOG", "LB_PUSH_LOG"):     # the producer sets these
        monkeypatch.setenv(var, "")
    _id, produce, adapt = corpus.EMITTER_BY_ID[eid]
    value = adapt(HOSTILE)
    line = produce(value, tmp_path)
    held = [out for parts, out in calls
            if any(value in str(p) and not isinstance(p, outside_text.Raw) for p in parts)]
    assert held, f"render_command was never given {value!r}"
    assert any(out in line for out in held), f"{line!r} was not printed by render_command"


def _function(tool: str, name: str) -> ast.FunctionDef:
    tree = ast.parse((REPO / "tools" / f"{tool}.py").read_text(encoding="utf-8"))
    return next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name)


def _called(node: ast.AST) -> str:
    f = node.func if isinstance(node, ast.Call) else None
    return f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""


@pytest.mark.parametrize("tool,func", [p[:2] for p in PRINTERS], ids=[f"{p[0]}.{p[1]}" for p in PRINTERS])
def test_each_printing_function_calls_render_command(tool, func):
    assert any(_called(n) == "render_command" for n in ast.walk(_function(tool, func)))


# Single source. A shlex.quote or shlex.join in an emitter file is a second way to quote a printed
# value. Each function that still has one is listed with why render_command does not fit it.
OTHER_QUOTING = {
    ("land_branch", "ff_main_command"):
        "an if/else line whose values sit inside $(...) and before `;`, which a list of words "
        "joined by spaces cannot hold; the corpus rows land_branch_ff_main judge it",
    ("land_branch", "verify_landed"):
        "a repair line whose last word is the blank <that file> glued to a backtick in prose; its "
        "two values, the record path and a title this function writes, are each shlex.quote'd",
    ("launch_swarm", "review_command"):
        "the brief path sits in $(cat ...) inside a double-quoted --target, which no list of words "
        "can hold; the path is shlex.quote'd",
    ("launch_swarm", "frame_review_command"):
        "as review_command, for the frame's path",
    ("launch_swarm", "window_command"):
        "opened in a Terminal by the launcher, not printed for a session to copy; holds $(...) and `;`",
    ("nightly_run", "_command"):
        "every word is checked by checked_run_path or _role_key, then the whole list is shlex.join'd",
}


def _other_quoting(source: str) -> set[str]:
    found = set()

    def walk(node, name):
        for child in ast.iter_child_nodes(node):
            inner = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else name
            if isinstance(child, ast.Attribute) and child.attr in ("quote", "join") \
                    and isinstance(child.value, ast.Name) and "shlex" in child.value.id:
                found.add(inner)
            if isinstance(child, ast.ImportFrom) and child.module == "shlex":
                found.add(inner)
            walk(child, inner)

    walk(ast.parse(source), "<module>")
    return found


def test_no_emitter_quotes_a_printed_value_another_way():
    found = {(t, f) for t in TOOLS
             for f in _other_quoting((REPO / "tools" / f"{t}.py").read_text(encoding="utf-8"))}
    assert found == set(OTHER_QUOTING)
    assert all(why.strip() for why in OTHER_QUOTING.values())


@pytest.mark.parametrize("source,found", [
    ("import shlex\ndef f(x):\n    return shlex.quote(x)\n", {"f"}),
    ("import shlex as _shlex\n_rc = lambda p: ' '.join(_shlex.quote(x) for x in p)\n", {"<module>"}),
    ("def f(x):\n    from shlex import quote\n    return quote(x)\n", {"f"}),
    ("import shlex\ndef f(x):\n    return shlex.join(x)\n", {"f"}),
    ("import shlex\ndef f(x):\n    return shlex.split(x)\n", set()),
])
def test_the_single_source_scan_sees_each_spelling(source, found):
    assert _other_quoting(source) == found


@pytest.mark.parametrize("tool", TOOLS)
def test_every_raw_part_is_fixed_text(tool):
    """render_command prints a Raw part unquoted, so a value must never be one. Reason for every
    Raw in these tools: it is an option name, `cd` or `&&`, written out at the call."""
    tree = ast.parse((REPO / "tools" / f"{tool}.py").read_text(encoding="utf-8"))
    raws = [n for n in ast.walk(tree) if _called(n) == "Raw"]
    for n in raws:
        arg = n.args[0] if len(n.args) == 1 else None
        assert isinstance(arg, ast.Constant), f"{tool}.py:{n.lineno}: Raw() of a value"
        assert arg.value in ("cd", "&&") or (arg.value.startswith("-") and arg.value.strip("-").replace("-", "").isalpha()), \
            f"{tool}.py:{n.lineno}: Raw({arg.value!r})"


@pytest.mark.parametrize("eid", ["cross_model_gate", "concurrent_commit_guard"])
def test_a_changed_path_that_starts_with_a_dash_prints_as_a_path(eid, tmp_path):
    """`--paths --force/x` would be read as an option; `./--force/x` names the same file."""
    _id, produce, _adapt = corpus.EMITTER_BY_ID[eid]
    line = produce("--force", tmp_path)
    words = line.split()
    assert any(w.startswith("./--force") for w in words) and "--paths" in words, line
    assert not any(w.startswith("--force") for w in words), line


@pytest.mark.parametrize("eid", ["cross_model_gate", "concurrent_commit_guard"])
def test_an_ordinary_path_prints_unchanged(eid, tmp_path):
    _id, produce, _adapt = corpus.EMITTER_BY_ID[eid]
    line = produce(corpus.BENIGN, tmp_path)
    assert f" --paths {corpus.BENIGN}" in line and "./" + corpus.BENIGN not in line, line
