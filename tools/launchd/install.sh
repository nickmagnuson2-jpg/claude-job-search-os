#!/bin/bash
# Install/uninstall the job-search launchd schedules.
#
# Usage:
#   bash tools/launchd/install.sh          # install the default jobs + every job already armed
#   bash tools/launchd/install.sh uninstall # remove all jobs
#   bash tools/launchd/install.sh status    # show running schedules
#   bash tools/launchd/install.sh arm <job>     # e.g. arm mutation-sweep
#   bash tools/launchd/install.sh disarm <job>  # e.g. disarm mutation-sweep
#
# THE STANDING SET IS THE PLISTS DIRECTLY IN THIS FOLDER. A job that is deliberately not
# running lives in disarmed/, one level down, where neither this script's `install` nor
# the health watchdog (tools/check_automation_health.py, expected_jobs) looks. Until
# 2026-10-06 a disarmed job's plist stayed in this folder, so `install` loaded it again
# and the watchdog alerted every day it was unloaded, and the alert's own advice was to
# run `install`. `arm` and `disarm` move the plist between the two folders and load or
# unload it in the same step, so the folder and launchd cannot disagree.
#
# DEFAULT VS OPTIONAL (SU-1, 2026-11-29). A standing plist that carries the line
# `<!-- install: default -->` is in the default set: `install` loads it on any machine
# (career-scan, automation-health). Every other standing plist is OPTIONAL: it reads the
# user's mail, calendar, meeting notes or contacts, spends money per run, or runs one of the
# maintainer's own memory and page workflows, so a fresh clone does not load it. `arm <job>` installs one; from then on its installed copy in
# ~/Library/LaunchAgents is the record that it is armed, and `install` reloads it. No
# separate list is kept, so the record cannot drift from what launchd reads.

set -e

# Overridable so the tests can run this against a throwaway tree and a fake launchctl.
HERE="$(cd "$(dirname "$0")" && pwd)"
SOURCE_DIR="${LAUNCHD_SOURCE_DIR:-$HERE}"
TARGET_DIR="${LAUNCHD_TARGET_DIR:-$HOME/Library/LaunchAgents}"
LAUNCHCTL="${LAUNCHCTL:-launchctl}"
DISARMED_DIR="$SOURCE_DIR/disarmed"
PREFIX="com.nickmagnuson.jobsearch."

# The tracked plists are templates (S1, 2026-11-25): no machine's home path is in this public
# repo. __REPO_ROOT__ is the MAIN checkout (an install run from a worktree still points the
# jobs at main), __CLAUDE_PROJECT_DIR__ is its Claude Code project folder and
# __CLAUDE_PROJECT_SLUG__ that folder's name (detector-scan writes "$HOME/.claude/projects/<slug>"), all from the
# existing resolvers (vault_paths.main_checkout, hook_runtime.claude_project_dir). launchd
# expands neither ~ nor $HOME, so the installed copy carries the literal paths.
{ IFS= read -r RENDER_REPO; IFS= read -r RENDER_PROJECT; IFS= read -r RENDER_SLUG; } < <(python3 - "$HERE/../.." <<'PY'
import sys
from pathlib import Path
here = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(here / "tools"))
from hook_runtime import claude_project_dir
from vault_paths import main_checkout
main = main_checkout(here)
print(main, claude_project_dir(main), claude_project_dir(main).name, sep="\n")   # one per line: a path may hold spaces
PY
)
RENDER_REPO="${LAUNCHD_REPO_ROOT:-$RENDER_REPO}"
RENDER_PROJECT="${LAUNCHD_CLAUDE_PROJECT_DIR:-$RENDER_PROJECT}"
RENDER_SLUG="$(basename "$RENDER_PROJECT")"
# __PYTHON__ is the interpreter every job runs (SU-1): LAUNCHD_PYTHON, else the python3 on
# this shell's PATH. It must be one absolute word: the -c jobs use it unquoted, so a space or
# a shell character would split or expand it inside launchd's shell.
RENDER_PYTHON="${LAUNCHD_PYTHON:-$(command -v python3 || true)}"
case "$RENDER_PYTHON" in
    /*) ;;
    *) echo "install.sh: no absolute python3 path to run the jobs with (got '$RENDER_PYTHON');" \
            "set LAUNCHD_PYTHON=/path/to/python3" >&2; exit 1 ;;
esac
case "$RENDER_PYTHON" in
    *[!A-Za-z0-9/._+@-]*)
        echo "install.sh: the python path must be one plain word (letters, digits and" \
             "/ . _ + @ - only): $RENDER_PYTHON" >&2; exit 1 ;;
esac
[ -n "$RENDER_REPO" ] && [ -n "$RENDER_PROJECT" ] && [ -n "$RENDER_SLUG" ] || {
    echo "install.sh: could not resolve the repo root and Claude project folder" >&2; exit 1; }

# The rendered plists log to the main checkout's tools/launchd/logs, so that is where stale
# logs are cleared, even when install runs from a worktree (Grok s1c r2 F1). Overridable for
# tests and scratch renders, which must never touch the real log folder.
# A scratch source tree (LAUNCHD_SOURCE_DIR set) clears its own logs/ by default, never the
# main checkout's: before 2026-11-26 a scratch install without LAUNCHD_LOGS_DIR deleted the
# live jobs' logs (s1c parked P1 1475.F2).
# The check is on the RESOLVED paths: rm follows a symlinked directory, so a lexical
# SOURCE_DIR/logs that links elsewhere deleted that tree's logs (Codex s1c 1498.F3). A scratch
# install's logs folder, default or LAUNCHD_LOGS_DIR, must resolve inside the resolved source.
if [ -n "${LAUNCHD_SOURCE_DIR:-}" ]; then
    LOGS_DIR="${LAUNCHD_LOGS_DIR:-$SOURCE_DIR/logs}"
    python3 - "$SOURCE_DIR" "$LOGS_DIR" <<'PY' || exit 1
import os
import sys
src, logs = (os.path.realpath(p) for p in sys.argv[1:3])
if os.path.commonpath([src, logs]) != src:
    sys.exit(f"install.sh: the logs folder {sys.argv[2]} resolves to {logs}, outside the "
             f"scratch source {src}; refusing before anything is deleted or loaded")
PY
else
    LOGS_DIR="${LAUNCHD_LOGS_DIR:-$RENDER_REPO/tools/launchd/logs}"
fi

# Every value must reach launchd exactly as given. launchd reads the plist as XML, and XML
# cannot carry most control characters and turns CR into LF, so a value holding a control
# character named a different path (Codex s1c 1498.F1). Refused, with a parse check that
# each value survives the same escape and plist parse render() uses, before anything is
# rendered or loaded.
python3 - "$RENDER_REPO" "$RENDER_PROJECT" "$RENDER_SLUG" "$RENDER_PYTHON" <<'PY' || exit 1
import plistlib
import sys
import unicodedata
from xml.sax.saxutils import escape
HEAD = ('<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><string>')
for v in sys.argv[1:]:
    bad = [c for c in v if unicodedata.category(c) == "Cc"]
    if bad or plistlib.loads((HEAD + escape(v) + "</string></plist>").encode()) != v:
        sys.exit(f"install.sh: this path holds a control character that launchd cannot "
                 f"carry ({bad!r}): {v!r}")
PY

# Every shell-command use of a placeholder in the templates sits inside double quotes
# ("__REPO_ROOT__/tools/x.py"), so a path with a space stays one word. Inside double quotes
# the shell still expands " $ ` and \, so a value holding one is refused (s1c parked P1s
# 1470.F2 / 1473.F1 / 1475.F1, fixed 2026-11-26). Only the repo root and the project
# folder's NAME reach a shell command; the full project path is a plain plist string, so a
# shell character in one of its parent folders is safe (Codex s1c 1498.F2).
for _v in "$RENDER_REPO" "$RENDER_SLUG"; do
    case "$_v" in
        *[\"\$\`\\]*)
            echo "install.sh: this path cannot be quoted safely in a launchd shell command" \
                 "(it holds \" \$ \` or \\): $_v" >&2
            exit 1 ;;
    esac
done

# render <template> <dest>: the plist with its four placeholders filled in, in one pass and
# XML-escaped, so '&' or '<' in a path stays literal. sed did this until 2026-11-26; it
# rewrote '&' to the matched token and aborted on '#' (s1c parked P1s 1473.F2 / 1475.F3).
render() {
    python3 - "$1" "$2" "$RENDER_REPO" "$RENDER_PROJECT" "$RENDER_SLUG" "$RENDER_PYTHON" <<'PY'
import re
import sys
from xml.sax.saxutils import escape
src, dst, repo, project, slug, python = sys.argv[1:7]
values = {"__REPO_ROOT__": repo, "__CLAUDE_PROJECT_DIR__": project,
          "__CLAUDE_PROJECT_SLUG__": slug, "__PYTHON__": python}
with open(src, encoding="utf-8") as f:
    text = f.read()
text = re.sub("|".join(values), lambda m: escape(values[m.group(0)]), text)
with open(dst, "w", encoding="utf-8") as f:
    f.write(text)
PY
}

# is_default <label>: the standing plist carries the default-set line.
is_default() { grep -q '<!-- install: default' "$SOURCE_DIR/$1.plist"; }

# install_one <label>: render the plist into place and (re)load it.
install_one() {
    local label="$1" short="${1#$PREFIX}"
    render "$SOURCE_DIR/$label.plist" "$TARGET_DIR/$label.plist"
    # Clear stale logs before loading: a pre-existing com.apple.macl xattr
    # (stamped under a prior macOS TCC context) makes launchd unable to open
    # the log file, so the job dies at setup with EX_CONFIG (78) and writes
    # nothing -- a silent, total failure. `xattr -c` CANNOT remove macl
    # (SIP/TCC-protected); deleting lets launchd recreate a clean file.
    # Origin 2026-06-15 (all 8 jobs dead ~2wks). See memory
    # feedback_watchdog_must_live_outside_what_it_watches; health is surfaced
    # by tools/check_automation_health.py in /standup.
    rm -f "$LOGS_DIR/$short.log" "$LOGS_DIR/$short.err"
    "$LAUNCHCTL" unload "$TARGET_DIR/$label.plist" 2>/dev/null || true
    "$LAUNCHCTL" load "$TARGET_DIR/$label.plist"
}

# arm / disarm run BEFORE the standing list is built: disarming the only plist in the
# folder, or arming into an empty one, is legitimate and must not trip the empty-list
# refusal below.
case "${1:-install}" in
    arm)
        [ -n "${2:-}" ] || { echo "Usage: $0 arm <job>" >&2; exit 1; }
        label="$PREFIX${2#$PREFIX}"
        if [ ! -f "$DISARMED_DIR/$label.plist" ]; then
            if [ -f "$SOURCE_DIR/$label.plist" ]; then
                echo "$label is already in the standing set; loading it." >&2
            else
                echo "No plist for '$2' in $DISARMED_DIR or $SOURCE_DIR." >&2
                exit 1
            fi
        else
            mv "$DISARMED_DIR/$label.plist" "$SOURCE_DIR/$label.plist"
        fi
        mkdir -p "$TARGET_DIR"
        echo "Arming $label (runs with $RENDER_PYTHON)..."
        install_one "$label"
        exit 0
        ;;
    disarm)
        [ -n "${2:-}" ] || { echo "Usage: $0 disarm <job>" >&2; exit 1; }
        label="$PREFIX${2#$PREFIX}"
        if [ ! -f "$SOURCE_DIR/$label.plist" ] && [ ! -f "$DISARMED_DIR/$label.plist" ]; then
            echo "No plist for '$2' in $SOURCE_DIR or $DISARMED_DIR." >&2
            exit 1
        fi
        echo "Disarming $label..."
        "$LAUNCHCTL" unload "$TARGET_DIR/$label.plist" 2>/dev/null || true
        rm -f "$TARGET_DIR/$label.plist"
        if [ -f "$SOURCE_DIR/$label.plist" ]; then
            mkdir -p "$DISARMED_DIR"
            mv "$SOURCE_DIR/$label.plist" "$DISARMED_DIR/$label.plist"
        fi
        exit 0
        ;;
esac

# DERIVED FROM THE DIRECTORY, never hand-listed. On 2026-09-02 this was a hand-maintained
# array of 9 labels while 10 plists sat on disk and 10 jobs were loaded: mutation-sweep had
# been added and never added here, so `install` silently skipped it and `--check` drift
# detection never covered it. Editing its plist changed nothing until someone noticed the
# schedule had not moved. Same failure shape the repo has hit before with hand-listed
# corrupt-file lists -- the list is the thing that rots, so do not keep one.
PLISTS=()
while IFS= read -r _p; do
    PLISTS+=("$(basename "$_p" .plist)")
done < <(find "$SOURCE_DIR" -maxdepth 1 -name 'com.nickmagnuson.jobsearch.*.plist' | sort)

if [ ${#PLISTS[@]} -eq 0 ]; then
    echo "No plists found in $SOURCE_DIR -- refusing to run against an empty list." >&2
    exit 1
fi

case "${1:-install}" in
    install)
        mkdir -p "$TARGET_DIR"
        SKIPPED=()
        for label in "${PLISTS[@]}"; do
            # An optional job installs only when its rendered copy is already there (armed).
            if ! is_default "$label" && [ ! -f "$TARGET_DIR/$label.plist" ]; then
                SKIPPED+=("${label#$PREFIX}")
                continue
            fi
            echo "Installing $label..."
            install_one "$label"
        done
        if [ ${#SKIPPED[@]} -gt 0 ]; then
            echo ""
            echo "Optional jobs not installed (they read your own mail, calendar or meeting notes, cost"
            echo "money per run, or run the maintainer's memory and page workflows; arm the ones you want):"
            for short in "${SKIPPED[@]}"; do
                echo "  $short    to install: bash tools/launchd/install.sh arm $short"
            done
        fi
        echo ""
        echo "Jobs run with: $RENDER_PYTHON (set LAUNCHD_PYTHON to choose another)"
        echo "Done. Logs will appear in $LOGS_DIR/"
        echo "Run: launchctl list | grep nickmagnuson  -- to verify"
        ;;
    uninstall)
        REARM=()
        for label in "${PLISTS[@]}"; do
            [ -f "$TARGET_DIR/$label.plist" ] && ! is_default "$label" && \
                REARM+=("${label#$PREFIX}")
            echo "Removing $label..."
            "$LAUNCHCTL" unload "$TARGET_DIR/$label.plist" 2>/dev/null || true
            rm -f "$TARGET_DIR/$label.plist"
        done
        # The installed copy was the arm record, so say how to get each optional job back.
        for short in "${REARM[@]}"; do
            echo "Optional job $short removed; to install it again: bash tools/launchd/install.sh arm $short"
        done
        echo "Done."
        ;;
    status)
        echo "Loaded schedules:"
        "$LAUNCHCTL" list | grep nickmagnuson || echo "  (none)"
        echo ""
        echo "Plists in $TARGET_DIR:"
        ls -1 "$TARGET_DIR" | grep nickmagnuson || echo "  (none)"
        echo ""
        echo "Optional (installed only once armed: bash tools/launchd/install.sh arm <job>):"
        _any=""
        for label in "${PLISTS[@]}"; do
            is_default "$label" && continue
            _any=1
            if [ -f "$TARGET_DIR/$label.plist" ]; then
                echo "  ${label#$PREFIX} (armed)"
            else
                echo "  ${label#$PREFIX}"
            fi
        done
        [ -n "$_any" ] || echo "  (none)"
        echo ""
        echo "Disarmed (not installed by this script, not expected by the watchdog):"
        ls -1 "$DISARMED_DIR" 2>/dev/null | grep nickmagnuson || echo "  (none)"
        ;;
    *)
        echo "Usage: $0 {install|uninstall|status|arm <job>|disarm <job>}"
        exit 1
        ;;
esac
