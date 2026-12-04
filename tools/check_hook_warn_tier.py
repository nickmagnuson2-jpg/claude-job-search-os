#!/usr/bin/env python3
"""check_hook_warn_tier.py -- a hook that writes to stderr and exits 0 reaches NOBODY.

Claude Code does not surface hook stderr to the agent at exit 0. A hook built that way is
a detector wired to nothing: it runs, it prints, and every downstream reader assumes it
fired. `.claude/settings.json` wires ~29 tools across PreToolUse / PostToolUse /
PostToolUseFailure / Stop, so this is not hypothetical.

This is the guard test named in the reopen_gate of `feedback_warn_vs_block_hook_design`
("Build the guard test over tools/check_*.py"), whose 4th fire WAS a hook of exactly this
shape: check_changelog_currency.py, a Stop hook, silent across six pushes while its own
docstring claimed "lives on Stop where stderr surfaces."

THE PROPERTY CHECKED. For every tool wired as a hook in settings.json:

    writes to stderr  AND  cannot terminate with code 2   ->  VIOLATION

"Cannot terminate with code 2" is decided over the whole module: any sys.exit(2), exit(2),
or `return 2` anywhere makes the tool blocking-capable. That is deliberately generous.
These tools follow one shape (sys.exit(main()), helpers returning the code), so a module
with no 2 anywhere provably cannot block, while a module with a 2 somewhere is at least
capable of it. Being generous matters: an earlier version looked only at sys.exit args and
main()'s returns and produced a FALSE POSITIVE on check_prep_doc_format.py, which blocks
via `return 2` from a helper. A guard that cries wolf on a correctly-wired hook becomes
the thing everyone routes around.

WHY NOT AUTO-DISTINGUISH GATE FROM LOGGER. Some exit-0 hooks are correct: a logger whose
real output is a file (log_tool_failure.py, scan_transcript_failures.py) writes to stderr
only incidentally. No static analysis separates "logger, exit 0 is right" from "gate, exit
0 is a bug" -- that is design intent, not a code property. So intent must be DECLARED, in
tools/hook-warn-allow.json, with a written reason per tool. An entry with an empty reason
fails, for the same reason tools/mutation-allow.json requires one: an allowlist without
justification is how this decays back into "green means done."

That converts every warn-only hook from accidental to deliberate-and-written-down, which
is the actual fix. A hook nobody chose to make silent is the failure mode.

STDOUT IS THE SAME HOLE (P4, 2026-12-02, wiring-gaps gap 2). At PreToolUse, PostToolUse
and Stop, stdout at exit 0 is not shown to the model either. A hook that only PRINTS and
cannot exit 2 is a detector wired to nothing, and the stderr-only rule above passed it as
"checked": check_module_imports (its import-failure warning) and check_edit_safety (the
write-only-files warning) both read green. So:

    writes to stdout  AND  cannot exit 2  AND  speaks no hook JSON
      AND  wired under an event where stdout does not reach the model  ->  VIOLATION

Exempt events: UserPromptSubmit and SessionStart, where stdout at exit 0 IS added to the
model's context. Exempt modules: any that name a hook-output JSON field
(hookSpecificOutput, additionalContext, decision, systemMessage), since that JSON on
stdout is read by Claude Code. The JSON test is generous on purpose, the same trade as
can_block: a false negative costs one missed warning, a false positive teaches everyone to
route around the guard. Declared intent goes in the same allowlist with a reason.

Exit codes:
    0  every wired hook can block, or is allowlisted with a reason
    2  at least one wired hook writes to stderr (or only to stdout, at an event where the
       model does not see stdout), cannot block, and is not allowlisted
    1  bad usage / unreadable inputs
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SETTINGS = REPO_ROOT / ".claude" / "settings.json"
DEFAULT_ALLOW = REPO_ROOT / "tools" / "hook-warn-allow.json"
DEFAULT_UNWIRED_ALLOW = REPO_ROOT / "tools" / "hook-unwired-allow.json"
DEFAULT_EXTRA_SETTINGS = (REPO_ROOT / ".claude" / "settings.local.json",
                          Path.home() / ".claude" / "settings.json")

_TOOL_IN_COMMAND = re.compile(r"tools/([A-Za-z0-9_]+\.py)")


def wired_hooks(settings: dict) -> dict:
    """Map tool filename -> set of hook events it is wired under."""
    out = {}
    for event, groups in (settings.get("hooks") or {}).items():
        if not isinstance(groups, list):
            continue
        for group in groups:
            for hook in (group or {}).get("hooks", []) or []:
                for tool in _TOOL_IN_COMMAND.findall((hook or {}).get("command", "") or ""):
                    out.setdefault(tool, set()).add(event)
    return out


def writes_stderr(tree) -> bool:
    """Any call routing output to stderr: `f(..., file=sys.stderr)` or `sys.stderr.write(...)`.

    Deliberately NOT restricted to the name `print`. An earlier version keyed on
    `func.id == "print"`, which mutation testing exposed as a real hole: a hook using a
    logging helper, a partial, or any wrapper taking `file=sys.stderr` was read as writing
    nothing and silently passed the audit. The kwarg is the property that matters; the
    callee name is not.
    """
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        for kw in node.keywords:
            if kw.arg == "file" and ast.unparse(kw.value).endswith("stderr"):
                return True
        func = node.func
        if (isinstance(func, ast.Attribute) and func.attr == "write"
                and ast.unparse(func.value).endswith("stderr")):
            return True
    return False


def can_block(tree) -> bool:
    """True when the module can terminate with code 2, by exit call or by return value."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and ast.unparse(node.func) in ("sys.exit", "exit", "os._exit"):
            for arg in node.args:
                try:
                    if ast.literal_eval(arg) == 2:
                        return True
                except (ValueError, TypeError, SyntaxError):
                    continue
        if isinstance(node, ast.Return) and node.value is not None:
            try:
                if ast.literal_eval(node.value) == 2:
                    return True
            except (ValueError, TypeError, SyntaxError):
                continue
    return False


# Events where a hook's stdout at exit 0 is added to the model's context.
STDOUT_REACHES_MODEL = frozenset({"UserPromptSubmit", "SessionStart"})
# Hook-output JSON fields; a module naming one is treated as speaking the JSON protocol.
HOOK_JSON_FIELDS = frozenset({"hookSpecificOutput", "additionalContext", "decision",
                              "systemMessage"})


def writes_stdout(tree) -> bool:
    """A print() with no file= keyword, or sys.stdout.write(...)."""
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if (isinstance(func, ast.Name) and func.id == "print"
                and not any(kw.arg == "file" for kw in node.keywords)):
            return True
        if (isinstance(func, ast.Attribute) and func.attr == "write"
                and ast.unparse(func.value).endswith("stdout")):
            return True
    return False


def speaks_hook_json(tree) -> bool:
    """True when the module names a hook-output JSON field as a string constant."""
    return any(isinstance(n, ast.Constant) and isinstance(n.value, str)
               and n.value in HOOK_JSON_FIELDS for n in ast.walk(tree))


# A gate that exists and is wired to NOTHING is the same failure one level up, and this
# tool could not see it: `wired_hooks` enumerates from settings.json, so an unwired hook is
# absent from the population being audited. Measured 2026-08-27: 12 `tools/check_*.py` were
# referenced by no settings file at all, and six of those declared themselves hooks in their
# own docstring and carried passing test suites -- 266 tests guarding nothing.
#
# `wired 28 | checked 28` reported clean the whole time, because 28 of 28 wired hooks were
# fine. The denominator was the defect.
_DECLARES_HOOK = re.compile(
    r"\b(PreToolUse|PostToolUseFailure|PostToolUse|SessionStart|Stop)\b[^.\n]{0,40}\bhook\b",
    re.IGNORECASE)


def declared_hook_role(source: str) -> str | None:
    """The hook event a tool claims in its own module docstring, or None.

    Read from the DOCSTRING, not the whole file, because tools routinely mention hook
    events in prose about other tools -- this very module names four of them in its own
    header. Parsing the docstring keeps the claim to the tool's own self-description.
    """
    try:
        doc = ast.get_docstring(ast.parse(source))
    except SyntaxError:
        return None
    if not doc:
        return None
    # SUMMARY LINE ONLY. Searching the whole docstring made this fire on its own header,
    # which quotes `check_changelog_currency.py, a Stop hook` while discussing a different
    # tool -- `feedback_hook_self_trigger_in_documentation` reproduced exactly, on the hook
    # being written to catch unwired hooks. Measured over all 30 `tools/check_*.py`: 29 real
    # hooks declare on line 0 and the single line-9 match was the false positive, so the
    # summary line is 100% precise here and prose about other tools cannot reach it.
    summary = doc.splitlines()[0] if doc.splitlines() else ""
    m = _DECLARES_HOOK.search(summary)
    return m.group(1) if m else None


def unwired_gates(tools_dir: Path, wired: dict, allow: dict) -> list:
    """Tools that call themselves hooks, exist on disk, and are wired nowhere."""
    out = []
    for path in sorted(tools_dir.glob("check_*.py")):
        if path.name in wired:
            continue
        try:
            role = declared_hook_role(path.read_text(encoding="utf-8"))
        except OSError:
            continue
        if role:
            out.append({"tool": path.name, "declares": role,
                        "allowlisted": path.name in allow})
    return out


def load_allow(path: Path) -> dict:
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a JSON object of tool -> reason")
    return data


def audit(settings_path: Path, tools_dir: Path, allow: dict,
          extra_settings=(), unwired_allow: dict | None = None) -> dict:
    """Audit wired hooks for the warn tier, and unwired ones for existing at all.

    EVERY settings file must be merged before deciding a tool is unwired. A hook wired only
    in `.claude/settings.local.json` or the global `~/.claude/settings.json` is wired; a
    single-file scan would report it missing and manufacture a false positive on a
    correctly-installed gate, which is how a guard becomes the thing everyone routes around.
    """
    unwired_allow = unwired_allow or {}
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    wired = wired_hooks(settings)
    for extra in extra_settings:
        extra = Path(extra)
        if not extra.is_file():
            continue
        for tool, events in wired_hooks(json.loads(extra.read_text(encoding="utf-8"))).items():
            wired.setdefault(tool, set()).update(events)
    if not wired:
        raise ValueError(f"no tools/*.py hooks wired in {settings_path}")

    violations = []
    silent = []
    stdout_silent = []
    checked = 0

    for tool in sorted(wired):
        path = tools_dir / tool
        if not path.is_file():
            violations.append(f"{tool}: wired in settings.json under {sorted(wired[tool])} "
                              f"but not present in {tools_dir}")
            continue
        checked += 1
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if can_block(tree):
            continue
        unheard = sorted(set(wired[tool]) - STDOUT_REACHES_MODEL)
        if (not writes_stderr(tree) and writes_stdout(tree) and unheard
                and not speaks_hook_json(tree)):
            stdout_silent.append({"tool": tool, "events": unheard,
                                  "allowlisted": tool in allow})
            if tool not in allow:
                violations.append(
                    f"{tool}: wired under {unheard}, prints to stdout, and cannot terminate "
                    "with code 2. Stdout at exit 0 is not shown to the model at those events, "
                    "so nothing it prints reaches the agent. Either make it exit 2 with the "
                    "message on stderr, or declare it warn-only with a written reason in "
                    f"{DEFAULT_ALLOW.name}")
            continue
        if not writes_stderr(tree):
            continue
        silent.append({"tool": tool, "events": sorted(wired[tool]),
                       "allowlisted": tool in allow})
        if tool not in allow:
            violations.append(
                f"{tool}: wired under {sorted(wired[tool])}, writes to stderr, and cannot "
                "terminate with code 2, so nothing it prints reaches the agent. Either make "
                f"it exit 2, or declare it warn-only with a written reason in {DEFAULT_ALLOW.name}")

    for tool, reason in allow.items():
        if not str(reason).strip():
            violations.append(f"{tool}: allowlist entry has an empty reason. An allowlist "
                              "without justification is how this decays back into green-means-done")
        elif tool not in wired:
            violations.append(f"{tool}: allowlisted as a warn-only hook but is not wired in "
                              "settings.json. Remove the stale entry")

    unwired = unwired_gates(tools_dir, wired, unwired_allow)
    for g in unwired:
        if not g["allowlisted"]:
            violations.append(
                f"{g['tool']}: declares itself a {g['declares']} hook in its own docstring, "
                "exists in tools/, and is wired in NO settings file, so it guards nothing. "
                f"Either wire it, or declare it CLI-only with a written reason in "
                f"{DEFAULT_UNWIRED_ALLOW.name}")
    for tool, reason in unwired_allow.items():
        if not str(reason).strip():
            violations.append(f"{tool}: unwired-allowlist entry has an empty reason. An "
                              "allowlist without justification is how this decays back "
                              "into green-means-done")

    return {"wired": len(wired), "checked": checked, "silent": silent,
            "stdout_silent": stdout_silent,
            "unwired": unwired, "violations": violations, "ok": not violations}


def main(argv: list) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--settings", type=Path, default=DEFAULT_SETTINGS)
    ap.add_argument("--tools-dir", type=Path, default=REPO_ROOT / "tools")
    ap.add_argument("--allow", type=Path, default=DEFAULT_ALLOW)
    ap.add_argument("--unwired-allow", type=Path, default=DEFAULT_UNWIRED_ALLOW)
    ap.add_argument("--extra-settings", type=Path, nargs="*", default=list(DEFAULT_EXTRA_SETTINGS),
                    help="additional settings files merged before deciding a hook is unwired")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    if not args.settings.is_file():
        print(f"settings file not found: {args.settings}", file=sys.stderr)
        return 1
    try:
        report = audit(args.settings, args.tools_dir, load_allow(args.allow),
                       extra_settings=args.extra_settings,
                       unwired_allow=load_allow(args.unwired_allow))
    except (ValueError, SyntaxError, json.JSONDecodeError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        allow_n = sum(1 for s in report["silent"] if s["allowlisted"])
        unwired_n = sum(1 for g in report["unwired"] if not g["allowlisted"])
        print(f"wired {report['wired']} | checked {report['checked']} | "
              f"stderr-only {len(report['silent'])} ({allow_n} declared warn-only) | "
              f"stdout-only {len(report['stdout_silent'])} "
              f"({sum(1 for s in report['stdout_silent'] if s['allowlisted'])} declared) | "
              f"declared-but-UNWIRED {unwired_n}")
        for v in report["violations"]:
            print(f"  VIOLATION {v}")
    return 0 if report["ok"] else 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
