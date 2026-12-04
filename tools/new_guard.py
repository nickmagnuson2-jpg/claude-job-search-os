#!/usr/bin/env python3
"""new_guard.py: scaffold your own hook from a correction, and replay it over your past sessions.

A hook is a check Claude Code runs before a tool call; exit 2 blocks the call and shows
its message. This tool turns "never do X again" into one, the way tools/HOOK_AUTHORING.md
describes, without hand-writing the parts every hook needs. It writes ONLY into a staging
folder you name. Installing is yours: copy two files and merge one settings fragment
(INSTALL.md, written beside them, says how). The /new-guard skill drives it.

Subcommands:
  scaffold --name NAME --kind content|command --pattern REGEX --message TEXT
           --block TEXT [--block TEXT ...] --allow TEXT [--allow TEXT ...]
           --out DIR [--path-scope REGEX --sample-path PATH] [--why TEXT]
      Writes DIR/test_check_NAME.py FIRST and runs it: every case must fail, because the
      check does not exist yet (red). Then writes DIR/check_NAME.py and runs the tests
      again: every case must pass (green). Then DIR/settings-fragment.json and
      DIR/INSTALL.md. A content hook judges text written with Write/Edit/MultiEdit (each
      --block / --allow is file content; --path-scope limits which paths it judges, and
      then --sample-path names a path inside it where the tests write the examples). A
      command hook judges Bash commands, with quoted text and heredoc bodies removed first
      (each --block / --allow is a command). Refused: a NAME that is not lower_snake_case, a
      pattern that does not compile or matches empty text, a --block the pattern misses or
      an --allow it hits, an existing output file, or an --out inside tools/ or .claude/
      (a staged hook is installed by you, never by this tool). Last, it prints and runs the
      back-propagation sweep, tools/audit_rule_violations.py --pattern (case-insensitive, as
      the hook matches) over --sweep-root (default: this repo), and reports the artifacts
      that already break the rule under "back_propagation".
  replay --hook PATH [--old PATH] [--staged-dir DIR] --transcripts DIR [--days N]
         --tools Write,Edit,MultiEdit|Bash --control JSON --out REPORT.json [--limit N]
         [--workers N]
      Restraint check: feed every matching tool call from your past session transcripts
      (Claude Code's *.jsonl files) to the hook and count blocks. --old runs a second hook
      on the same calls and reports where verdicts differ. --control is a payload that MUST
      block; it runs first and the replay stops if it does not (no count is reported from
      wiring that cannot block). --staged-dir copies the hook's tools/ into a temp tree and
      overlays DIR onto it (mapped as stage-check below), so a staged change runs beside the
      files it will run beside once installed. --limit caps the calls run and the report says so. --workers
      sets how many hook runs go at once (default 4; keep it low on a busy machine).
  stage-check --staged-dir DIR
      The staging check on its own, for a staged set written by hand. scaffold runs it too,
      after green and before INSTALL.md (Nick, Q80 option A, 2026-12-03): the three repo-wide
      tests in STAGE_TESTS run against a temp copy of this repo's tools/ (tracked files only),
      the files they read, and DIR overlaid. While any of them fails, scaffold writes no
      INSTALL.md and removes the check and test it wrote, so it can run again. DIR maps onto
      the repo by path: tools/..., tests/..., docs/... as written; a top-level check_*.py into
      tools/, test_*.py into tests/scripts/, hooks.md or tools-reference.md into docs/, any
      other X.py into tools/ only when tools/X.py already exists. Everything else is ignored.

Exit 0 done, 1 refused or a red/green/control expectation failed (the JSON says which),
2 usage error. Output: one JSON object on stdout.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS = REPO_ROOT / "tools"
NAME = re.compile(r"^[a-z][a-z0-9_]{1,40}$")
CONTENT_TOOLS = ("Write", "Edit", "MultiEdit")


class Refused(Exception):
    def __init__(self, reasons: list[str], **extra):
        super().__init__("; ".join(reasons))
        self.reasons = reasons
        self.extra = extra


# ----------------------------------------------------------------------------- templates

CHECK_TEMPLATE = '''#!/usr/bin/env python3
"""check_{name}.py: {kind} hook scaffolded by tools/new_guard.py on {date}.

WHY: {why}

Blocks (exit 2) when {what} matches {pattern!r} (case-insensitive).
Fails open (exit 0) on an unreadable payload, like most hooks here.
Known limits: it matches the listed pattern only; {limits}
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hook_runtime import read_payload  # noqa: E402
{extra_import}
PATTERN = re.compile({pattern!r}, re.IGNORECASE)
PATH_SCOPE = {path_scope}
# A test or fixture must be able to hold the pattern on purpose.
EXEMPT_PATH = re.compile(r"(?:^|/)(?:fixtures?|__pycache__)/|(?:^|/)test_[^/]*$")
MESSAGE = {message!r}


{body}


def main() -> None:
    p = read_payload()
    if not p.ok:
        sys.exit(0)
    hit = find_hit(p.tool_name, p.tool_input or {{}})
    if hit:
        print(f"BLOCKED (check_{name}): {{hit!r}}\\n\\n{{MESSAGE}}\\n"
              "Scaffolded by tools/new_guard.py; edit the pattern in this file.",
              file=sys.stderr)
        sys.exit(2)
    sys.exit(0)


if __name__ == "__main__":
    main()
'''

CONTENT_BODY = '''def find_hit(tool_name, tool_input):
    """The first match in text being written, or None."""
    if tool_name == "Write":
        pieces = [tool_input.get("content") or ""]
    elif tool_name == "Edit":
        pieces = [tool_input.get("new_string") or ""]
    elif tool_name == "MultiEdit":
        pieces = [(e or {}).get("new_string") or "" for e in tool_input.get("edits") or []]
    else:
        return None
    path = str(tool_input.get("file_path") or "")
    if not path or EXEMPT_PATH.search(path):
        return None
    if PATH_SCOPE is not None and not PATH_SCOPE.search(path):
        return None
    for piece in pieces:
        m = PATTERN.search(piece)
        if m:
            return m.group(0)
    return None'''

COMMAND_BODY = '''def find_hit(tool_name, tool_input):
    """The first match in a Bash command, after quoted text and heredoc bodies are removed."""
    if tool_name != "Bash":
        return None
    command = str(tool_input.get("command") or "")
    m = PATTERN.search(strip_literals(command))
    return m.group(0) if m else None'''

TEST_TEMPLATE = '''"""Tests for check_{name}.py, scaffolded by tools/new_guard.py on {date}.

Written BEFORE the check existed, and run then: every case failed (red). Keep both lists:
the BLOCK cases prove the check catches what you corrected, the ALLOW cases prove it leaves
your ordinary work alone. Add a case each time the check gets something wrong.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent


def _repo_tools():
    for parent in [HERE, *HERE.parents]:
        if (parent / "tools" / "hook_runtime.py").exists():
            return parent / "tools"
    return Path({tools!r})


TOOLS = _repo_tools()
HOOK = next((p for p in (HERE / "check_{name}.py", TOOLS / "check_{name}.py") if p.exists()),
            TOOLS / "check_{name}.py")


def _run(tool_name, tool_input):
    payload = json.dumps({{"tool_name": tool_name, "tool_input": tool_input}})
    env = {{**os.environ, "PYTHONPATH": str(TOOLS)}}
    r = subprocess.run([sys.executable, str(HOOK)], input=payload,
                       capture_output=True, text=True, env=env)
    return r.returncode, r.stderr


def _payload(text):
    {payload}


BLOCK = {block!r}
ALLOW = {allow!r}


@pytest.mark.parametrize("text", BLOCK)
def test_blocks(text):
    code, err = _run(*_payload(text))
    assert code == 2, f"expected a block, got exit {{code}}: {{err!r}}"
    assert "BLOCKED (check_{name})" in err, err


@pytest.mark.parametrize("text", ALLOW)
def test_allows(text):
    code, err = _run(*_payload(text))
    assert code == 0, f"expected no block, got exit {{code}}: {{err!r}}"


def test_unreadable_payload_fails_open():
    r = subprocess.run([sys.executable, str(HOOK)], input="not json",
                       capture_output=True, text=True,
                       env={{**os.environ, "PYTHONPATH": str(TOOLS)}})
    assert r.returncode == 0, r.stderr
'''

INSTALL_TEMPLATE = """# Install check_{name}.py

Scaffolded {date} by `tools/new_guard.py`. Nothing here is active until you do the steps below.

**Why:** {why}

1. Read `check_{name}.py`. It blocks when {what} matches `{pattern}`.
2. Copy the two files into place:
   ```
   cp {out}/check_{name}.py tools/check_{name}.py
   cp {out}/test_check_{name}.py tests/scripts/test_check_{name}.py
{also}   PYTHONIOENCODING=utf-8 python3 -m pytest -q tests/scripts/test_check_{name}.py
   ```
3. Replay it over your last 30 days of sessions. A block on work you consider fine means the pattern is too wide; fix it and add that case to ALLOW before going on:
   ```
   PYTHONIOENCODING=utf-8 python3 tools/new_guard.py replay --hook tools/check_{name}.py \\
       --transcripts ~/.claude/projects/<your-project-slug> --days 30 --tools {tools} \\
       --control '{control}' --out output/check_{name}-replay.json
   ```
4. Wire it: merge `settings-fragment.json` into `.claude/settings.json` under `hooks.PreToolUse` (add the hook to an existing entry with the same `matcher`, or add the entry). This is the step that turns it on; do it yourself.
5. Try it: ask Claude to {try_it}. The {blocked} should be blocked with your message.
"""


# ----------------------------------------------------------------------------- scaffold

def _refuse_out_dir(out: Path) -> list[str]:
    resolved = out.resolve()
    for forbidden in (TOOLS, REPO_ROOT / ".claude"):
        f = forbidden.resolve()
        if resolved == f or f in resolved.parents:
            return [f"--out is inside {forbidden.relative_to(REPO_ROOT)}/: stage the hook "
                    "elsewhere (for example output/new-guard/<name>/); you install it"]
    return []


def _run_tests(test_file: Path) -> dict:
    env = {**os.environ, "PYTHONPATH": str(TOOLS), "PYTHONDONTWRITEBYTECODE": "1"}
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                        str(test_file)], capture_output=True, text=True, env=env,
                       cwd=test_file.parent)
    tail = (r.stdout.strip().splitlines() or [""])[-1]
    passed = int(m.group(1)) if (m := re.search(r"(\d+) passed", tail)) else 0
    failed = int(m.group(1)) if (m := re.search(r"(\d+) (?:failed|error)", tail)) else 0
    return {"exit": r.returncode, "passed": passed, "failed": failed, "summary": tail}


# The two rsync backup copies of the memory tier: every hit there duplicates a live one
# (CLAUDE.md, "grep here skips gitignored trees").
SWEEP_EXCLUDES = ("memory/canonical-sidecar", "memory/global-claude-mirror")


def back_propagate(pattern: str, root: Path, out: Path) -> dict:
    """The backward half of a new rule (CLAUDE.md Self-Improvement Loop, Step 3): list what
    already breaks it. Runs tools/audit_rule_violations.py case-insensitively, as the hook
    matches, over `root`, skipping the backup trees and the staged hook's own folder."""
    root = Path(root).resolve()
    excludes = list(SWEEP_EXCLUDES)
    try:
        excludes.append(str(Path(out).resolve().relative_to(root)))
    except ValueError:
        pass
    argv = [sys.executable, str(TOOLS / "audit_rule_violations.py"), "--pattern",
            f"(?i){pattern}", "--root", str(root), "--exclude", *excludes]
    command = "PYTHONIOENCODING=utf-8 python3 tools/audit_rule_violations.py " + " ".join(
        _shell_quote(a) for a in argv[2:])
    r = subprocess.run(argv, capture_output=True, text=True,
                       env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    try:
        report = json.loads(r.stdout)
    except json.JSONDecodeError:
        report = None
    if r.returncode != 0 or not isinstance(report, dict) or report.get("status") != "ok":
        return {"status": "error", "command": command,
                "error": (r.stderr.strip() or r.stdout.strip())[:400]}
    return {"status": "ok", "command": command, "count": report["count"],
            "files": report["files"], "files_scanned": report["files_scanned"],
            "file_list": report["file_list"], "violations": report["violations"][:50]}


def _shell_quote(arg: str) -> str:
    return arg if re.fullmatch(r"[\w@%+=:,./-]+", arg) else "'" + arg.replace("'", "'\\''") + "'"


def scaffold(name: str, kind: str, pattern: str, message: str, block: list[str],
             allow: list[str], out: Path, path_scope: str | None = None,
             why: str | None = None, today: str | None = None,
             sample_path: str | None = None, sweep_root: Path = REPO_ROOT) -> dict:
    reasons = []
    if not NAME.match(name):
        reasons.append(f"--name must be lower_snake_case, 2-41 characters: {name!r}")
    if kind not in ("content", "command"):
        reasons.append(f"--kind must be content or command: {kind!r}")
    try:
        rx = re.compile(pattern, re.IGNORECASE)
    except re.error as exc:
        reasons.append(f"--pattern does not compile: {exc}")
        rx = None
    if rx is not None and rx.search(""):
        reasons.append("--pattern matches empty text, so it would block everything")
    if path_scope is not None:
        try:
            scope_rx = re.compile(path_scope)
        except re.error as exc:
            reasons.append(f"--path-scope does not compile: {exc}")
            scope_rx = None
        # The tests and the INSTALL control write the block examples to one sample path;
        # a scope that does not cover it makes every block case pass for the wrong reason
        # (Fable 1.F4). So a scoped content hook names a sample path inside its scope.
        if kind == "content" and scope_rx is not None:
            if sample_path is None:
                reasons.append("--path-scope needs --sample-path: a file path the scope "
                               "matches, where the tests write the examples")
            elif not scope_rx.search(sample_path):
                reasons.append(f"--sample-path {sample_path!r} is outside --path-scope")
    if not message.strip():
        reasons.append("--message is empty: say what to do instead")
    if not block or not allow:
        reasons.append("give at least one --block and one --allow example")
    if rx is not None:
        reasons += [f"--block example the pattern misses: {b!r}" for b in block if not rx.search(b)]
        reasons += [f"--allow example the pattern hits: {a!r}" for a in allow if rx.search(a)]
    reasons += _refuse_out_dir(out)
    files = {k: out / f for k, f in (("check", f"check_{name}.py"), ("test", f"test_check_{name}.py"),
                                     ("fragment", "settings-fragment.json"), ("install", "INSTALL.md"))}
    reasons += [f"already exists, not overwritten: {p}" for p in files.values() if p.exists()]
    if reasons:
        raise Refused(reasons)

    date = today or dt.date.today().isoformat()
    why = (why or "no reason given; add one").replace('"""', "'''")
    sample_path = sample_path or "output/sample.md"
    if kind == "content":
        payload = (f"return ('Write', {{'file_path': {sample_path!r}, 'content': text}})")
        tools_matcher, what = "Write|Edit|MultiEdit", "text written to a file"
        limits = "text written through Bash (heredocs, redirects) is not judged."
        try_it, blocked = f"write {block[0]!r} into {sample_path}", "write"
        control = json.dumps({"tool_name": "Write", "tool_input": {"file_path": sample_path,
                                                                   "content": block[0]}})
    else:
        payload = "return ('Bash', {'command': text})"
        tools_matcher, what = "Bash", "a Bash command (quoted text removed)"
        limits = "a command assembled at run time (eval, a script file) is not judged."
        try_it, blocked = f"run {block[0]!r}", "command"
        control = json.dumps({"tool_name": "Bash", "tool_input": {"command": block[0]}})

    out.mkdir(parents=True, exist_ok=True)
    files["test"].write_text(TEST_TEMPLATE.format(
        name=name, date=date, tools=str(TOOLS), payload=payload, block=block, allow=allow),
        encoding="utf-8")
    red = _run_tests(files["test"])
    if red["passed"] or not red["failed"]:
        raise Refused([f"red step: the tests did not all fail before the check existed: "
                       f"{red['summary']}"], red=red)

    files["check"].write_text(CHECK_TEMPLATE.format(
        name=name, kind=kind, date=date, why=why, what=what, pattern=pattern, limits=limits,
        extra_import=("from hook_command_lint import strip_literals  # noqa: E402\n"
                      if kind == "command" else ""),
        path_scope=(f"re.compile({path_scope!r})" if path_scope is not None else "None"),
        message=message, body=CONTENT_BODY if kind == "content" else COMMAND_BODY),
        encoding="utf-8")
    green = _run_tests(files["test"])
    if green["exit"] != 0 or green["failed"]:
        raise Refused([f"green step: the tests do not all pass with the check: {green['summary']}"],
                      red=red, green=green)

    staging = stage_check(out)
    if staging["status"] != "passed":
        for written in (files["check"], files["test"]):
            written.unlink(missing_ok=True)
        raise Refused(_staging_reasons(staging), red=red, green=green, staging=staging)
    own = {files["check"].name, files["test"].name}
    also = "".join(f"   cp {out}/{src} {dest}\n" for src, dest in staging["overlaid"]
                   if src not in own)

    command = f"PYTHONIOENCODING=utf-8 python3 $CLAUDE_PROJECT_DIR/tools/check_{name}.py"
    files["fragment"].write_text(json.dumps({"hooks": {"PreToolUse": [{
        "matcher": tools_matcher, "hooks": [{"type": "command", "command": command}]}]}},
        indent=2) + "\n", encoding="utf-8")
    files["install"].write_text(INSTALL_TEMPLATE.format(
        name=name, date=date, why=why, what=what, pattern=pattern, out=out,
        tools=",".join(CONTENT_TOOLS) if kind == "content" else "Bash",
        control=control.replace("'", "'\\''"), try_it=try_it, blocked=blocked, also=also),
        encoding="utf-8")
    sweep = back_propagate(pattern, sweep_root, out)
    if sweep["status"] == "ok":
        print(f"back-propagation: {sweep['command']}\n  {sweep['count']} hit(s) in "
              f"{sweep['files']} file(s) of {sweep['files_scanned']} scanned; fix or "
              "justify each before installing the hook", file=sys.stderr)
    else:
        print(f"back-propagation FAILED: {sweep['command']}\n  {sweep['error']}",
              file=sys.stderr)
    return {"status": "scaffolded", "out": str(out), "files": {k: str(v) for k, v in files.items()},
            "red": red, "green": green, "staging": staging, "back_propagation": sweep}


# ----------------------------------------------------------------------------- replay

def _calls(transcripts: Path, days: int | None, tools: set[str], now: dt.datetime) -> list[dict]:
    """Distinct {tool_name, tool_input} payloads from transcript tool_use blocks."""
    cutoff = None if days is None else now - dt.timedelta(days=days)
    seen, calls = set(), []
    for f in sorted(transcripts.glob("*.jsonl")):
        with f.open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if '"tool_use"' not in line:
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue
                stamp = entry.get("timestamp")
                if cutoff is not None and stamp:
                    try:
                        when = dt.datetime.fromisoformat(stamp.replace("Z", "+00:00"))
                    except ValueError:
                        when = None
                    if when is not None and when < cutoff:
                        continue
                content = (entry.get("message") or {}).get("content")
                for block in content if isinstance(content, list) else []:
                    if not isinstance(block, dict) or block.get("type") != "tool_use":
                        continue
                    if block.get("name") not in tools or not isinstance(block.get("input"), dict):
                        continue
                    payload = {"tool_name": block["name"], "tool_input": block["input"]}
                    key = json.dumps(payload, sort_keys=True)
                    if key not in seen:
                        seen.add(key)
                        calls.append(payload)
    return calls


STAGED_PREFIX = "new-guard-staged-"
HOOK_TIMEOUT = 30


def copy_tracked_tools(src: Path, dest: Path) -> list[str]:
    """Copy the files git TRACKS under src into dest, and nothing else.

    tools/ also holds gitignored files: OAuth tokens and credentials, the PII denylist,
    review ledgers (Fable 1.F8). Tracked files are public by definition, so this is an
    allow-list that cannot copy a secret. Outside a git checkout (a temp copy made by this
    function), only top-level files named *.py or *.txt that do not start with "." are
    copied: no .json, so no token file.
    Returns the relative paths copied.
    """
    r = subprocess.run(["git", "-C", str(src), "ls-files", "-z", "--", "."],
                       capture_output=True, text=True)
    if r.returncode == 0:
        rels = [x for x in r.stdout.split("\0") if x]
    else:
        rels = sorted(p.name for p in src.iterdir() if p.is_file()
                      and p.suffix in (".py", ".txt") and not p.name.startswith("."))
    dest.mkdir(parents=True, exist_ok=True)
    for rel in rels:
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if (src / rel).is_file():
            shutil.copyfile(src / rel, target)
    return rels


# The three repo-wide tests a staged guard must pass before INSTALL.md exists (Nick, Q80
# option A, 2026-12-03). Each used to run only in the full suite, after install: on
# 2026-12-03 the P26 hook failed all three there (an unclassified import, no TOOLS row, no
# docs/hooks.md row). The one list: scaffold, stage-check and the staged tree all read it.
STAGE_TESTS = (
    "tests/scripts/test_check_guard_edit_approval.py::"
    "test_every_tools_module_a_guard_imports_is_classified",
    "tests/scripts/test_shared_module_package_import.py::test_every_shared_module_user_is_listed",
    "tests/scripts/test_tools_documented.py::"
    "test_live_every_tracked_tool_is_documented_or_allowlisted",
)
# What those tests read outside tools/, copied from the hook's checkout into the staged tree.
STAGE_SUPPORT = ("tests/conftest.py", "tests/scripts/conftest.py",
                 "tests/scripts/tools_doc_allowlist.json", "docs/tools-reference.md",
                 "docs/hooks.md")
STAGE_ROOTS = ("tools", "tests", "docs")
STAGE_TIMEOUT = 600


def _stage_dest(rel: Path, root: Path) -> Path | None:
    """Where a staged file goes in the tree, or None when it is not a repo file."""
    if any(part.startswith(".") or part == "__pycache__" for part in rel.parts):
        return None
    if len(rel.parts) > 1:
        return rel if rel.parts[0] in STAGE_ROOTS else None
    name = rel.name
    if name.endswith(".py") and name.startswith("check_"):
        return Path("tools") / name
    if name.endswith(".py") and name.startswith("test_"):
        return Path("tests") / "scripts" / name
    if name in ("hooks.md", "tools-reference.md"):
        return Path("docs") / name
    if name == "tools_doc_allowlist.json":
        return Path("tests") / "scripts" / name
    if name.endswith(".py") and (root / "tools" / name).is_file():
        return Path("tools") / name
    return None


def _build_tree(tools_src: Path, staged_dir: Path | None) -> tuple[Path, list[list[str]]]:
    """A temp repo tree: tools_src's tracked files as tools/, the STAGE_TESTS files and
    STAGE_SUPPORT from tools_src's checkout, then every staged file on top at its repo path.
    Returns the tree root and the [staged path, tree path] pairs overlaid."""
    root = Path(tempfile.mkdtemp(prefix=STAGED_PREFIX))
    copy_tracked_tools(tools_src, root / "tools")
    checkout = tools_src.parent
    for rel in [n.split("::")[0] for n in STAGE_TESTS] + list(STAGE_SUPPORT):
        if (checkout / rel).is_file():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(checkout / rel, root / rel)
    # The STAGE_TESTS files may import helper modules beside them (tests/scripts/_*.py, e.g.
    # _repo_tools); without them every staging check errors on import (L1, 2026-12-03).
    # Tracked helpers only, as copy_tracked_tools (Codex 2400.F1).
    r = subprocess.run(["git", "-C", str(checkout), "ls-files", "-z", "--", "tests/scripts"],
                       capture_output=True, text=True)
    helpers = [x for x in r.stdout.split("\0") if x] if r.returncode == 0 else []
    for rel in helpers:
        p = Path(rel)
        if p.parent.as_posix() == "tests/scripts" and p.name.startswith("_") \
                and p.suffix == ".py" and (checkout / p).is_file() \
                and not (checkout / p).is_symlink():
            (root / p).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(checkout / p, root / p)
    overlaid = []
    # A staged file whose repo path is ignored (a token, a ledger) is not overlaid (Codex
    # 2400.F2). The path is asked of the repo's top level, not of `checkout`: for a hook
    # staged under a gitignored folder, `checkout` is that folder and ignores everything
    # in it, the hook included (Fable 2404.F1).
    r = subprocess.run(["git", "-C", str(checkout), "rev-parse", "--show-toplevel"],
                       capture_output=True, text=True)
    top = r.stdout.strip() if r.returncode == 0 else ""
    if staged_dir is not None:
        # A symlink is not followed: its target may be a private file (Codex 2401.F1, 6.F1).
        for src in sorted(p for p in staged_dir.rglob("*")
                          if p.is_file() and not p.is_symlink()):
            rel = src.relative_to(staged_dir)
            dest = _stage_dest(rel, root)
            if dest is not None and top and subprocess.run(
                    ["git", "-C", top, "check-ignore", "-q", "--", dest.as_posix()],
                    capture_output=True).returncode == 0:
                dest = None
            if dest is not None:
                (root / dest).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, root / dest)
                overlaid.append([rel.as_posix(), dest.as_posix()])
    return root, overlaid


def _staged_tree(hook: Path, staged_dir: Path) -> Path:
    """The staged tree for a replay: the hook's path in it."""
    root, _ = _build_tree(hook.parent, staged_dir)
    return root / "tools" / hook.name


def stage_check(staged_dir: Path, tools_src: Path = TOOLS) -> dict:
    """Run STAGE_TESTS against the staged tree. Fails closed: a test counts as passing only
    when pytest reports it PASSED and pytest exits 0."""
    root, overlaid = _build_tree(tools_src, staged_dir)
    try:
        # test_tools_documented reads `git ls-files`, so the tree is a repo with the staged
        # files added; the environment's PYTHONPATH is dropped so nothing resolves outside it.
        for argv in (["git", "init", "-q", str(root)], ["git", "-C", str(root), "add", "-A"]):
            subprocess.run(argv, capture_output=True, text=True, check=True)
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        # COLUMNS: pytest cuts a summary line to the terminal width, which drops the reason.
        env.update({"PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1",
                    "COLUMNS": "100000"})
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-rA", "--tb=line",
                            "-p", "no:cacheprovider", *STAGE_TESTS], capture_output=True,
                           text=True, cwd=root, env=env, timeout=STAGE_TIMEOUT)
        out, code = r.stdout, r.returncode
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as exc:
        out, code = f"staging check could not run: {exc}", -1
    finally:
        shutil.rmtree(root, ignore_errors=True)
    passed = set(re.findall(r"^PASSED (\S+)", out, re.M))
    why = dict(re.findall(r"^(?:FAILED|ERROR) (\S+?) - (.*)$", out, re.M))
    failed = [n for n in STAGE_TESTS if n not in passed]
    return {"status": "passed" if code == 0 and not failed else "failed",
            "failed": failed, "why": {n: why.get(n, "") for n in failed},
            "pytest_exit": code, "overlaid": overlaid,
            "summary": (out.strip().splitlines() or [""])[-1]}


def _staging_reasons(staging: dict) -> list[str]:
    reasons = [f"staging check: {n} fails with the staged files in place: "
               f"{staging['why'].get(n) or staging['summary']}" for n in staging["failed"]]
    if not reasons:
        reasons = [f"staging check: pytest exited {staging['pytest_exit']}: "
                   f"{staging['summary']}"]
    return reasons + ["no INSTALL.md is written while one fails. Stage the fix in the staged "
                      "folder at its repo path (for example docs/hooks.md, tests/scripts/"
                      "test_shared_module_package_import.py, tools/check_guard_edit_approval.py) "
                      "and run again"]


def _remove_staged_tree(hook: Path) -> None:
    root = hook.parent.parent
    if root.name.startswith(STAGED_PREFIX):
        shutil.rmtree(root, ignore_errors=True)


def _verdict(hook: Path, payload: dict, cwd: Path) -> int:
    # The hook's own folder first (a staged tree's copies win), then this repo's tools/,
    # so a hook staged outside tools/ still finds hook_runtime and its other imports.
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(hook.parent), str(TOOLS)]),
           "PYTHONIOENCODING": "utf-8"}
    try:
        r = subprocess.run([sys.executable, str(hook)], input=json.dumps(payload),
                           capture_output=True, text=True, env=env, cwd=cwd,
                           timeout=HOOK_TIMEOUT)
    except subprocess.TimeoutExpired:
        return TIMEOUT          # an error row in the report, never a traceback (Fable 1.F13)
    return r.returncode


TIMEOUT = -1


def replay(hook: Path, transcripts: Path, tools: set[str], control: dict, out: Path,
           old: Path | None = None, staged_dir: Path | None = None, days: int | None = 30,
           limit: int | None = None, now: dt.datetime | None = None, workers: int = 4) -> dict:
    now = now or dt.datetime.now(dt.timezone.utc)
    staged_hook = _staged_tree(hook, staged_dir) if staged_dir is not None else None
    try:
        return _replay(staged_hook or hook, transcripts, tools, control, out, old, staged_dir,
                       days, limit, now, workers)
    finally:
        if staged_hook is not None:
            _remove_staged_tree(staged_hook)


def _replay(hook, transcripts, tools, control, out, old, staged_dir, days, limit, now, workers):
    cwd = REPO_ROOT
    control_new = _verdict(hook, control, cwd)
    control_old = _verdict(old, control, cwd) if old is not None else None
    if control_new != 2:
        raise Refused([f"control did not block under --hook (exit {control_new}): the wiring "
                       "cannot block, so no count from it means anything"],
                      control={"new": control_new, "old": control_old})
    calls = _calls(transcripts, days, tools, now)
    eligible = len(calls)
    if limit is not None:
        calls = calls[:limit]

    def judge(payload):
        n = _verdict(hook, payload, cwd)
        o = _verdict(old, payload, cwd) if old is not None else None
        return payload, n, o

    with cf.ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        results = list(pool.map(judge, calls))

    def sample(rows):
        return [{"tool_name": p["tool_name"],
                 "file_path": p["tool_input"].get("file_path"),
                 "command": (p["tool_input"].get("command") or "")[:200] or None}
                for p, _n, _o in rows[:20]]

    blocked = [r for r in results if r[1] == 2]
    errors = [r for r in results if r[1] not in (0, 2)]
    report = {
        "status": "replayed", "hook": str(hook), "old": str(old) if old else None,
        "staged_dir": str(staged_dir) if staged_dir else None, "workers": workers,
        "transcripts": str(transcripts), "days": days, "tools": sorted(tools),
        "control": {"new": control_new, "old": control_old},
        "eligible": eligible, "processed": len(results),
        "capped": limit is not None and eligible > len(results),
        "blocked": len(blocked), "errors": len(errors),
        "timeouts": sum(1 for r in results if r[1] == TIMEOUT),
        "blocked_sample": sample(blocked),
        "error_sample": sample(errors),
    }
    if old is not None:
        newly_blocked = [r for r in results if r[1] == 2 and r[2] != 2]
        newly_allowed = [r for r in results if r[1] != 2 and r[2] == 2]
        report.update({"blocked_old": sum(1 for r in results if r[2] == 2),
                       "newly_blocked": len(newly_blocked),
                       "newly_allowed": len(newly_allowed),
                       "newly_blocked_sample": sample(newly_blocked),
                       "newly_allowed_sample": sample(newly_allowed)})
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


# ----------------------------------------------------------------------------- CLI

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scaffold")
    s.add_argument("--name", required=True)
    s.add_argument("--kind", required=True)
    s.add_argument("--pattern", required=True)
    s.add_argument("--message", required=True)
    s.add_argument("--block", action="append", default=[])
    s.add_argument("--allow", action="append", default=[])
    s.add_argument("--out", required=True, type=Path)
    s.add_argument("--path-scope")
    s.add_argument("--sample-path")
    s.add_argument("--why")
    s.add_argument("--sweep-root", type=Path, default=REPO_ROOT,
                   help="where the back-propagation sweep looks (default: this repo)")
    r = sub.add_parser("replay")
    r.add_argument("--hook", required=True, type=Path)
    r.add_argument("--old", type=Path)
    r.add_argument("--staged-dir", type=Path)
    r.add_argument("--transcripts", required=True, type=Path)
    r.add_argument("--days", type=int, default=30)
    r.add_argument("--tools", required=True)
    r.add_argument("--control", required=True)
    r.add_argument("--out", required=True, type=Path)
    r.add_argument("--limit", type=int)
    r.add_argument("--workers", type=int, default=4)
    c = sub.add_parser("stage-check")
    c.add_argument("--staged-dir", required=True, type=Path)
    args = parser.parse_args(argv)

    try:
        if args.cmd == "scaffold":
            result = scaffold(args.name, args.kind, args.pattern, args.message, args.block,
                              args.allow, args.out, args.path_scope, args.why,
                              sample_path=args.sample_path, sweep_root=args.sweep_root)
        elif args.cmd == "stage-check":
            if not args.staged_dir.is_dir():
                print(json.dumps({"status": "usage",
                                  "reasons": [f"--staged-dir is not a folder: {args.staged_dir}"]}))
                return 2
            result = stage_check(args.staged_dir)
            if result["status"] != "passed":
                raise Refused(_staging_reasons(result), staging=result)
        else:
            try:
                control = json.loads(args.control)
            except json.JSONDecodeError as exc:
                print(json.dumps({"status": "usage", "reasons": [f"--control is not JSON: {exc}"]}))
                return 2
            if not args.transcripts.is_dir():
                print(json.dumps({"status": "usage",
                                  "reasons": [f"--transcripts is not a folder: {args.transcripts}"]}))
                return 2
            result = replay(args.hook, args.transcripts,
                            {t.strip() for t in args.tools.split(",") if t.strip()}, control,
                            args.out, args.old, args.staged_dir, args.days, args.limit,
                            workers=args.workers)
    except Refused as exc:
        print(json.dumps({"status": "refused", "reasons": exc.reasons, **exc.extra}))
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
