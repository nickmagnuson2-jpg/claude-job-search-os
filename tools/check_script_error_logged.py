#!/usr/bin/env python3
"""
check_script_error_logged.py — PostToolUse hook for Bash calls.

Detects when a `tools/*.py` script returned a JSON error and AUTO-INVOKES
`tools/friction_log.py append` to record the friction mechanically. Claude
no longer needs to remember to log — the hook handles it.

If the same (surface, nature) was already logged in the last few rows
of the ledger (retry/duplicate), the hook skips to avoid spurious
occurrence-count inflation.

Triggered by .claude/settings.json PostToolUse hook on Bash calls.
WARN-tier: exit 0 always, never blocks workflow.

Exclusions (no logging):
  - The friction_log.py script itself (infinite-loop guard).
  - Help/--help calls (these intentionally exit nonzero with usage JSON).
  - Empty stdout (no JSON to inspect).

After auto-logging, the hook writes a one-line summary to stderr including
the occurrence count and any promotion action triggered. Claude may then
update the row's --fix description by calling friction_log.py append again
once the actual fix is applied (the dedup window prevents double-counting).
"""
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hook_runtime import read_payload  # noqa: E402
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
FRICTION_LOG_PY = REPO_ROOT / "tools" / "friction_log.py"
LEDGER = REPO_ROOT / "memory" / "friction-log.md"

# Pattern: tools/*.py that is actually invoked by python (avoid matching
# tools/*.py paths embedded inside echo'd JSON, quoted strings, or comments).
SCRIPT_RE = re.compile(
    r"\bpython3?\b[^\n]*?\btools/([a-z0-9_]+)\.py\b", re.IGNORECASE
)

# Scripts that should never trigger logging themselves. Shared with the other two
# capture paths; a local two-item copy here missed log_tool_failure.py, so smoke tests
# of that logger were filed as 32 "crashes" of it.
from friction_surface import EXCLUDE_SCRIPTS, traceback_blame  # noqa: E402

ERROR_MARKER_RE = re.compile(r'"status"\s*:\s*"error"')
# JSON message field (best-effort extraction; non-greedy)
JSON_MESSAGE_RE = re.compile(r'"message"\s*:\s*"([^"]{1,300})"')

# Traceback branch (added 2026-06-18): catches Python crashes that do NOT follow
# the tools/*.py JSON-error contract — inline `python3 - <<heredoc` scripts and
# skill helpers outside tools/ that raise a traceback instead of printing
# {"status":"error"}. Origin: the ss-skill U+202F hand-typed-path FileNotFoundError
# (2nd fire 2026-06-18) was invisible to this hook because it was an inline heredoc
# importing ss_log_append, not a tools/*.py JSON-contract call.
PY_INVOKE_RE = re.compile(r'(?:^|[|;&`(\n]|\benv\s)\s*(?:[A-Za-z_]\w*=\S+\s+)*python3?\b')
TRACEBACK_RE = re.compile(r'Traceback \(most recent call last\):')
# Final exception line of a traceback, e.g. "FileNotFoundError: [Errno 2] ..."
TRACEBACK_EXC_RE = re.compile(
    r'^([A-Za-z_][\w.]*(?:Error|Exception|Exit|Interrupt|Warning|Failure|Timeout)):?.*$',
    re.M,
)
# Real .py frames in a traceback (skip <stdin>, <frozen ...>, <string>)
TRACEBACK_FILE_RE = re.compile(r'File "([^"<][^"]*\.py)"')
SKILL_PATH_RE = re.compile(r'/skills/([a-z0-9_-]+)/', re.IGNORECASE)

# Graceful-empty patterns — scripts that use {"status": "error"} as a "nothing
# to do" signal rather than a real defect (sweep operations, idempotent done,
# query-no-match). Skip auto-logging these — they're expected returns, not
# friction. Caught 2026-05-21 when /checkout Step 4b sweep on absent prep todos
# auto-logged "No task found matching: ..." as friction.
GRACEFUL_EMPTY_PATTERNS = [
    re.compile(p, re.IGNORECASE) for p in [
        r'"message"\s*:\s*"No task found',
        r'"message"\s*:\s*"No (match|matches|results?)',
        r'"message"\s*:\s*"Nothing to ',
        r'"message"\s*:\s*"Already (closed|done|completed)',
        r'"message"\s*:\s*"(File|Entry) not found',
    ]
]

# Dedup: skip if the same (surface, nature[:40]) appears in the last N rows
DEDUP_LOOKBACK_ROWS = 5


def extract_nature(combined: str, surface: str) -> str:
    """Pull a concise one-line nature from script error output."""
    # Prefer JSON "message" field (cap length — long Usage strings clutter the ledger)
    m = JSON_MESSAGE_RE.search(combined)
    if m:
        nature = m.group(1).strip()[:120]
    else:
        # Fall back: first non-empty line of stderr/stdout, stripped
        for line in combined.splitlines():
            line = line.strip()
            if line and "Exit code" not in line and len(line) > 5:
                nature = line[:200]
                break
        else:
            nature = "script returned error (no parseable message)"
    # Sanitize for table cell: no pipes, no newlines
    nature = nature.replace("|", "/").replace("\n", " ").replace("\r", " ")
    # Add auto-tag so we know this came from the hook (vs Claude calling explicitly)
    return f"[auto] {nature}"


def derive_traceback_surface(command: str, combined: str) -> str:
    """Best-effort surface name for a Python traceback that isn't a tools/*.py
    JSON-contract call. Priority: tools script in command (but only the one the
    traceback's frames show raised it; else the caller label, via the shared
    friction_surface.traceback_blame, 2026-11-25) > skill name in command
    > deepest real .py frame in the traceback > generic inline label."""
    named = [m.group(1).lower() + ".py" for m in SCRIPT_RE.finditer(command)]
    named = [n for n in named if n not in EXCLUDE_SCRIPTS]
    if named:
        return traceback_blame(named, combined)
    sm = SKILL_PATH_RE.search(command)
    if sm:
        return f"{sm.group(1).lower()} skill (inline)"
    files = TRACEBACK_FILE_RE.findall(combined)
    # deepest user frame = last File "..." that isn't a stdlib/frozen path
    for f in reversed(files):
        base = os.path.basename(f)
        if "site-packages" not in f and not f.startswith("<"):
            return f"{base} (inline)"
    return "inline python3 (heredoc)"


def extract_traceback_nature(combined: str) -> str:
    """Concise nature from a traceback: the final exception line."""
    excs = TRACEBACK_EXC_RE.findall(combined)
    if excs:
        # findall returns the captured class; re-find the full line for the message
        for line in reversed(combined.splitlines()):
            if TRACEBACK_EXC_RE.match(line.strip()):
                nature = line.strip()[:160]
                break
        else:
            nature = excs[-1][:160]
    else:
        nature = "python traceback (no parseable exception line)"
    nature = nature.replace("|", "/").replace("\n", " ").replace("\r", " ")
    return f"[auto] {nature}"


def is_recent_duplicate(surface: str, nature: str) -> bool:
    """Check whether the same friction was logged in the last N ledger rows."""
    if not LEDGER.exists():
        return False
    try:
        raw = LEDGER.read_text(encoding="utf-8")
    except Exception:
        return False
    if "## Entries" not in raw:
        return False
    post = raw.split("## Entries", 1)[1]
    # Pull data rows (lines starting with '| ' that aren't header/separator)
    data_rows = []
    for line in post.splitlines():
        line = line.rstrip()
        if not line.startswith("|"):
            continue
        if line.startswith("| Date ") or set(line.replace("|", "").strip()) == {"-"}:
            continue
        data_rows.append(line)
        if len(data_rows) >= DEDUP_LOOKBACK_ROWS:
            break
    surface_norm = surface.strip().lower()
    nature_key = nature[:40].lower()
    for row in data_rows:
        cells = [c.strip() for c in row.strip("|").split("|")]
        if len(cells) < 3:
            continue
        row_surface = cells[1].lower()
        row_nature = cells[2].lower()
        if row_surface == surface_norm and row_nature[:40] == nature_key:
            return True
    return False


def main() -> int:
    p = read_payload()
    if not p.ok:
        return 0
    data = p.data

    tool_name = (data.get("tool_name") or "").strip()
    if tool_name != "Bash":
        return 0

    tool_input = data.get("tool_input") or {}
    command = (tool_input.get("command") or "").strip()
    if not command:
        return 0

    if re.search(r"\s--help\b|\s-h\b", command):
        return 0

    tool_response = data.get("tool_response") or {}
    stdout = tool_response.get("stdout") or ""
    stderr = tool_response.get("stderr") or ""
    combined = stdout + "\n" + stderr

    script_matches = SCRIPT_RE.findall(command)
    scripts = [(m + ".py").lower() for m in script_matches]
    scripts = [s for s in scripts if s not in EXCLUDE_SCRIPTS]

    surface = None
    nature = None

    if scripts and ERROR_MARKER_RE.search(combined):
        # Branch A — tools/*.py following the {"status":"error"} JSON contract.
        # Strict signal only: earlier "error" substring matching caught the word
        # inside successful output (caught 2026-05-21, todo_daily_metrics.py).
        # Skip graceful-empty patterns (sweeps, idempotent done, query-no-match)
        # — these use status:error as a "nothing to do" signal, not real friction.
        if any(pat.search(combined) for pat in GRACEFUL_EMPTY_PATTERNS):
            return 0
        surface = scripts[0]
        nature = extract_nature(combined, surface)
    elif PY_INVOKE_RE.search(command) and TRACEBACK_RE.search(combined):
        # Branch B (2026-06-18) — any python invocation that crashed with a
        # traceback: inline heredocs, skill helpers outside tools/, or a tools
        # script that crashed instead of emitting JSON. A traceback is an
        # unambiguous crash signal, so no graceful-empty carve-out applies.
        # Exclude a command made only of friction-infrastructure scripts, to avoid
        # logging loops. A real script beside one still logs (same rule as
        # friction_surface.is_excluded_bash).
        names = re.findall(r"tools/([A-Za-z0-9_]+)\.py", command)
        if names and all(n.lower() + ".py" in EXCLUDE_SCRIPTS for n in names):
            return 0
        # In a mixed command, a traceback that passes through an infrastructure script
        # came from that segment; do not blame the ordinary script beside it.
        if any(os.path.basename(f).lower() in EXCLUDE_SCRIPTS
               for f in TRACEBACK_FILE_RE.findall(combined)):
            return 0
        surface = derive_traceback_surface(command, combined)
        nature = extract_traceback_nature(combined)

    if not surface or not nature:
        return 0

    if is_recent_duplicate(surface, nature):
        sys.stderr.write(
            f"friction-log: skipping duplicate ({surface} same nature in last "
            f"{DEDUP_LOOKBACK_ROWS} rows).\n"
        )
        return 0

    # Auto-invoke friction_log.py append
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        result = subprocess.run(
            [
                "python3",
                str(FRICTION_LOG_PY),
                "append",
                surface,
                nature,
                "--fix",
                "[auto-logged at error time; update via friction_log.py append once fixed]",
            ],
            capture_output=True,
            text=True,
            timeout=10,
            env=env,
        )
    except Exception as e:
        sys.stderr.write(f"friction-log: auto-log failed ({e}); call manually.\n")
        return 0

    out = (result.stdout or "").strip()
    try:
        parsed = json.loads(out.splitlines()[-1]) if out else {}
    except Exception:
        parsed = {}
    if not isinstance(parsed, dict):
        parsed = {}

    # A failed append logged nothing, so never report it as logged (second-user audit
    # SU-10b: a missing ledger exited 1 and this printed "auto-logged (occurrence ?)").
    if result.returncode != 0 or parsed.get("status") != "ok":
        reason = (parsed.get("message") or (result.stderr or "").strip()
                  or out or "no output")
        sys.stderr.write(
            f"friction-log: auto-log FAILED for {surface} (friction_log.py exit "
            f"{result.returncode}): {reason[:300]}. Nothing was logged.\n"
        )
        return 0

    occurrences = parsed.get("occurrences", "?")
    promotion = parsed.get("promotion_action", "none")

    if promotion == "none":
        sys.stderr.write(
            f"✓ friction-log auto-logged: {surface} (occurrence {occurrences}). "
            f"Update --fix via friction_log.py append once resolved.\n"
        )
    elif promotion == "memory":
        sys.stderr.write(
            f"⚠️  friction-log auto-logged: {surface} (occurrence {occurrences}). "
            f"PROMOTION TRIGGERED: create memory/feedback_<slug>.md NOW per "
            f"[[friction-log-before-fix]]. Do not defer.\n"
        )
    elif promotion == "script-patch":
        sys.stderr.write(
            f"🚨 friction-log auto-logged: {surface} (occurrence {occurrences}). "
            f"MANDATORY SCRIPT PATCH: fix the underlying script/hook/template "
            f"in this session, no defer. Per [[friction-log-before-fix]].\n"
        )
    else:
        sys.stderr.write(
            f"friction-log auto-logged: {surface} (occurrence {occurrences}, "
            f"promotion={promotion}).\n"
        )

    return 0


if __name__ == "__main__":
    sys.exit(main())
