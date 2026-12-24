#!/bin/bash
# Backup private job search data to a PRIVATE git remote.
# Tracks: data/, output/, coaching/, memory/ (repo-local + canonical sidecar mirror +
#         global-claude-mirror of ~/.claude hooks/skills/settings.json),
#         inbox/, _archive/, private framework/*.md docs, private tools/ config,
#         .claude/skills/scan-jobs/cache.md
#
# This repo is PUBLIC, so the private remote's name, account, and overlay git-dir
# are NOT hardcoded here. They load from the gitignored tools/.private-backup.conf:
#
#     PRIVATE_GIT_DIR="$HOME/.your-private-git"
#     PRIVATE_REPO_URL="https://github.com/<account>/<private-repo>"
#
# Missing config is a HARD failure, not a silent skip: a backup that appears to run
# but pushes nowhere is worse than no backup at all.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK_TREE="$(dirname "$SCRIPT_DIR")"

# --check-nested: run ONLY the nested-repo scan below and exit (0 clean, 1 found).
# It needs no config, mirrors nothing and writes nothing to any git dir, so it can be
# run on the real tree at any time.
CHECK_ONLY=0
for arg in "$@"; do
  case "$arg" in
    --check-nested) CHECK_ONLY=1 ;;
    *) echo "ERROR: unknown argument: $arg (the only flag is --check-nested)" >&2; exit 2 ;;
  esac
done

# One `git add` per path. Until 2026-10-13 all of these went to a single `git add` with
# its errors discarded, and git stages NOTHING when one pathspec matches no file: delete
# or rename any one path below and every later backup committed an empty change and
# still printed "Done". A path that cannot be staged is now named, and the rest go in.
STAGE_PATHS=(
  "$WORK_TREE/data/"
  "$WORK_TREE/output/"
  "$WORK_TREE/coaching/"
  "$WORK_TREE/memory/"
  "$WORK_TREE/inbox/"
  "$WORK_TREE/frames/"
  "$WORK_TREE/_archive/"
  "$WORK_TREE/framework/voice-reference.md"
  "$WORK_TREE/framework/slide-craft-mckinsey.md"
  "$WORK_TREE/framework/problem-solving-mckinsey.md"
  "$WORK_TREE/framework/personal-vs-job-os-architecture.md"
  "$WORK_TREE/framework/two-tier-capture.md"
  "$WORK_TREE/framework/voice-pure-dictation.md"
  "$WORK_TREE/framework/verification-umbrella.md"
  "$WORK_TREE/framework/interview-prep-discipline.md"
  "$WORK_TREE/framework/overnight-queue-design.md"
  "$WORK_TREE/framework/outreach-guide.md"
  "$WORK_TREE/framework/content-rules.md"
  "$WORK_TREE/framework/content-rules.yaml"
  "$WORK_TREE/framework/answering-strategies/case-flow-2022-mbb-to-ai-native.md"
  "$WORK_TREE/docs/superpowers/"
  "$WORK_TREE/docs/data-file-conventions.md"
  "$WORK_TREE/docs/self-improvement-loop.md"
  "$WORK_TREE/docs/framework-index.md"
  "$WORK_TREE/tools/granola_split_existing.py"
  "$WORK_TREE/CLAUDE.local.md"
  "$WORK_TREE/tests/skills/SCAN_CONTACTS_TESTING.md"
  "$WORK_TREE/.claude/skills/scan-jobs/cache.md"
  "$WORK_TREE/tools/private_gen_a.py"
  "$WORK_TREE/tools/private_gen_b.py"
  "$WORK_TREE/tools/.owner-identity.txt"
  "$WORK_TREE/tools/.private-backup.conf"
  "$WORK_TREE/tools/.cross-model-ledger.jsonl"
  "$WORK_TREE/tools/.cross-model-ledger-fable-sole.jsonl"
  "$WORK_TREE/tools/.personal-recipients.txt"
  "$WORK_TREE/tools/.local-validators.json"
)

# The sealed tree's sibling directory (staged from there further down). Set here so the
# nested-repo scan below covers it as well as the STAGE_PATHS (Codex 2.F1, 2026-12-20).
SEALED_HOME="${SEALED_HOME:-$(dirname "$WORK_TREE")/$(basename "$WORK_TREE")-sealed}"
SEALED_REL="data/project-background"

# A nested git repo (a `.git` directory, or a `.git` file as in a worktree checkout)
# anywhere below a staged path. 2026-12-20: one under output/ made `git add output/`
# fail, the loop below threw git's message away, and the run still printed "Done":
# nothing under output/ reached the backup from 2026-12-09 to 2026-12-20. Every one
# found is named and the run stops before anything is staged. A find error (an
# unreadable directory could hide one) fails the scan too.
scan_nested_repos() {
  nested_count=0
  scan_errors=0
  local p hit rc list
  list=$(mktemp) || { echo "ERROR: mktemp failed; the nested-repo scan did not run." >&2; scan_errors=1; return 1; }
  for p in "${STAGE_PATHS[@]}" "$SEALED_HOME/$SEALED_REL/"; do
    [ -d "$p" ] || continue
    find "${p%/}" -name .git -prune -print0 >"$list"
    rc=$?
    while IFS= read -r -d '' hit; do
      hit="${hit%/.git}"
      hit="${hit#"$WORK_TREE"/}"
      hit="${hit#"$SEALED_HOME"/}"
      echo "NESTED GIT REPO: $hit" >&2
      nested_count=$((nested_count + 1))
    done <"$list"
    if [ "$rc" -ne 0 ]; then
      echo "ERROR: could not scan every directory below ${p%/} (find's message above)." >&2
      scan_errors=$((scan_errors + 1))
    fi
  done
  rm -f "$list"
  [ "$nested_count" -eq 0 ] && [ "$scan_errors" -eq 0 ]
}

if [ "$CHECK_ONLY" -eq 1 ]; then
  if scan_nested_repos; then
    echo "0 nested git repos under the ${#STAGE_PATHS[@]} backup paths."
    exit 0
  fi
  echo "$nested_count nested git repo(s) and $scan_errors unreadable path(s) under the backup paths (named above)."
  exit 1
fi

CONF="$SCRIPT_DIR/.private-backup.conf"

if [ ! -f "$CONF" ]; then
  echo "ERROR: $CONF not found." >&2
  echo "Private backup is not configured on this machine. Create it with:" >&2
  echo '  PRIVATE_GIT_DIR="$HOME/.your-private-git"' >&2
  echo '  PRIVATE_REPO_URL="https://github.com/<account>/<private-repo>"' >&2
  exit 1
fi
# shellcheck source=/dev/null
. "$CONF"

if [ -z "$PRIVATE_GIT_DIR" ]; then
  echo "ERROR: PRIVATE_GIT_DIR unset in $CONF" >&2
  exit 1
fi

GIT_DIR="$PRIVATE_GIT_DIR"
# Claude Code's project-memory dir slug is the work-tree path with '/' replaced by '-'.
# Derived rather than hardcoded so this carries no username.
CANONICAL_MEMORY="$HOME/.claude/projects/$(printf '%s' "$WORK_TREE" | tr '/' '-')/memory"

GIT="git --git-dir=$GIT_DIR --work-tree=$WORK_TREE"

# Every mirror below is a copy without .git. A skill or hook installed as a git clone
# (2026-12-20: ~/.claude/skills/<clone>) would otherwise land as a nested repo inside
# the work tree, which the scan before staging refuses, and git would have stored it as
# a bare gitlink, not its files. --delete-excluded removes a .git an older run copied in.
MIRROR_EXCLUDE=(--exclude=.git --delete-excluded)

# A failed copy is named and counted, and the run goes on: the other mirrors and data/ do
# not depend on it, and older backup commits still hold what it missed. The count makes the
# run end non-zero without "Done".
failed_copies=0
copy_failed() {
  echo "ERROR: could not copy $1 (exit $2, message above)." >&2
  failed_copies=$((failed_copies + 1))
}

# mirror_dir SOURCE DEST. One retry, because ~/.claude is live and macOS rsync exits 23 both
# for a file deleted during the copy and for one it cannot read: only the second fails again.
# 24 (other rsync builds) means only that files vanished; every file still there was copied.
mirror_dir() {
  local try rc
  mkdir -p "$2" || { copy_failed "$1" $?; return; }
  for try in 1 2; do
    rsync -a --delete "${MIRROR_EXCLUDE[@]}" "$1/" "$2/"
    rc=$?
    [ "$rc" -eq 0 ] && return
  done
  if [ "$rc" -eq 24 ]; then
    echo "WARNING: files under $1 vanished while they were copied; the rest was copied." >&2
  else
    copy_failed "$1" "$rc"
  fi
}

# The canonical auto-memory sidecar lives outside the repo entirely (Claude Code's
# actual session-loaded memory dir), so it's invisible to the git add below unless
# mirrored in first. rsync into a repo-local subfolder (gitignored from the PUBLIC
# repo like the rest of memory/) so the existing add/commit/push picks it up as-is.
if [ -d "$CANONICAL_MEMORY" ]; then
  echo "Mirroring canonical memory sidecar..."
  mirror_dir "$CANONICAL_MEMORY" "$WORK_TREE/memory/canonical-sidecar"
else
  echo "WARNING: canonical memory sidecar not found at $CANONICAL_MEMORY" >&2
fi

# The global Claude config -- hooks, skills, and the settings.json that WIRES them -- lives
# in ~/.claude and was covered by nothing until 2026-08-13. Restoring the data while
# losing the machinery that produces it is not a backup: `lessons-learned` is the skill that
# writes the memory corpus, and `memory-last-cited-stamp.js` is the instrument behind the
# whole demotion signal.
#
# Mirrored UNDER memory/ deliberately. A new top-level directory would NOT be gitignored by
# the public repo (verified with `git check-ignore`), and these files carry real contact and
# company names -- so a top-level mirror would publish them. `/memory/` is already ignored
# (.gitignore line 48), so this inherits protection that exists and is tested, rather than
# depending on a new ignore rule staying correct forever.
#
# Everything is mirrored, including the gsd-* plugin files. Filtering to "just the custom
# ones" means inferring provenance from a filename prefix, and a NEW custom hook that did not
# match the filter would silently never be backed up. The extra bytes are small and
# free; the filter is the risk. See feedback_shape_is_not_provenance_for_destructive_ops.
GLOBAL_CLAUDE="$HOME/.claude"
GLOBAL_MIRROR="$WORK_TREE/memory/global-claude-mirror"
if [ -d "$GLOBAL_CLAUDE" ]; then
  echo "Mirroring global Claude config (hooks, skills, settings)..."
  mkdir -p "$GLOBAL_MIRROR"
  for sub in hooks skills; do
    if [ -d "$GLOBAL_CLAUDE/$sub" ]; then
      mirror_dir "$GLOBAL_CLAUDE/$sub" "$GLOBAL_MIRROR/$sub"
    else
      echo "WARNING: $GLOBAL_CLAUDE/$sub not found -- not mirrored" >&2
    fi
  done
  if [ -f "$GLOBAL_CLAUDE/settings.json" ]; then
    cp "$GLOBAL_CLAUDE/settings.json" "$GLOBAL_MIRROR/settings.json" \
      || copy_failed "$GLOBAL_CLAUDE/settings.json" $?
  else
    echo "WARNING: $GLOBAL_CLAUDE/settings.json not found -- hooks would restore unwired" >&2
  fi
  # Every OTHER project's auto-memory (other project repos keep
  # theirs here, outside any repo, and nothing else backs them up). All of them, not a named
  # list: a new peer repo must not need an edit here to be covered. This repo's own memory is
  # already mirrored as canonical-sidecar above, so it is skipped rather than copied twice.
  # Under global-claude-mirror/ on purpose: that tree is already gitignored from the public
  # repo and already pruned by every documented corpus search.
  for mem in "$GLOBAL_CLAUDE"/projects/*/memory; do
    [ -d "$mem" ] || continue
    [ "$mem" = "$CANONICAL_MEMORY" ] && continue
    # An unreadable folder is not an empty one: it goes on to the copy, which fails and counts.
    if listing=$(ls -A "$mem") && [ -z "$listing" ]; then continue; fi
    slug=$(basename "$(dirname "$mem")")
    mirror_dir "$mem" "$GLOBAL_MIRROR/projects/$slug/memory"
  done
else
  echo "WARNING: $GLOBAL_CLAUDE not found -- global Claude config NOT backed up" >&2
fi

echo "Staging changes..."
if ! scan_nested_repos; then
  echo "ERROR: $nested_count nested git repo(s), $scan_errors path(s) the scan could not read (named above)." >&2
  echo "       git cannot stage a repo inside the backup's work tree. Nothing was staged or" >&2
  echo "       committed. Move each one out, or remove its .git, and rerun." >&2
  exit 1
fi

# git's own message is shown, never discarded. A path that matches no file keeps the
# 2026-10-13 contract (named, and the rest go in); any OTHER staging error fails the run.
# git is run in the C locale so the missing-path text is the same in every language
# (Grok r1 F2: under a German locale every missing path aborted the backup).
not_staged=0
refused=0
for path in "${STAGE_PATHS[@]}"; do
  if ! err=$(LC_ALL=C LANGUAGE= $GIT add --force -- "$path" 2>&1); then
    if printf '%s' "$err" | grep -q 'did not match any files'; then
      echo "WARNING: not staged (missing): $path" >&2
      not_staged=$((not_staged + 1))
    else
      printf '%s\n' "$err" >&2
      echo "ERROR: git refused to stage: $path" >&2
      refused=$((refused + 1))
    fi
  fi
done
if [ "$refused" -gt 0 ]; then
  echo "ERROR: $refused backup path(s) could not be staged (git's message above). Nothing was committed." >&2
  exit 1
fi
if [ "$not_staged" -eq "${#STAGE_PATHS[@]}" ]; then
  echo "ERROR: none of the ${#STAGE_PATHS[@]} backup paths could be staged. Nothing was committed." >&2
  exit 1
fi

# The sealed tree lives OUTSIDE the work tree since 2026-10-13, in a sibling directory
# named after the repo ("<repo>-sealed"), so a recursive read of the repo cannot reach
# it. tools/check_sealed_read.py derives the same path. Inside that sibling it keeps its
# old relative path, so staging it with the sibling as the work tree writes the SAME
# index paths the files always had: the `add data/` above stages them as deleted (they
# are gone from this tree) and this add puts them back.
#
# Never mirror it into the work tree the way memory/ is mirrored. A copy inside the repo
# is reachable by a recursive read again, which is what the move exists to prevent.
# (SEALED_HOME and SEALED_REL are set above the nested-repo scan, which covers this tree too.)
if [ -d "$SEALED_HOME/$SEALED_REL" ]; then
  echo "Staging the sealed tree from $SEALED_HOME ..."
  if ! git --git-dir="$GIT_DIR" --work-tree="$SEALED_HOME" add --force "$SEALED_HOME/$SEALED_REL/"; then
    echo "ERROR: could not stage the sealed tree from $SEALED_HOME. Nothing was committed." >&2
    $GIT reset -q -- ":/$SEALED_REL"
    exit 1
  fi
fi

# Refuse to commit the deletion of ANY sealed file. A missing, half-restored or
# unmounted sibling shows up here as sealed paths staged for deletion: the `add data/`
# above staged every one of them as deleted, and only the files the sibling still holds
# were put back. These are the least recoverable files in the backup, so a deletion has
# to be asked for by name: SEALED_ALLOW_DELETE=1 bash tools/backup-data.sh
sealed_staged=$($GIT ls-files --cached -- ":/$SEALED_REL" | wc -l | tr -d ' ')
sealed_deleted=$($GIT diff --cached --name-only --diff-filter=D HEAD -- ":/$SEALED_REL" 2>/dev/null | wc -l | tr -d ' ')
echo "Sealed tree: $sealed_staged files staged, $sealed_deleted staged for deletion."
if [ "$sealed_deleted" -gt 0 ] && [ "${SEALED_ALLOW_DELETE:-}" != "1" ]; then
  echo "ERROR: $sealed_deleted sealed file(s) in the last backup are missing now." >&2
  echo "       Expected them in $SEALED_HOME/$SEALED_REL (or in the work tree)." >&2
  echo "       Nothing was committed. Restore them, set SEALED_HOME, or, if you deleted" >&2
  echo "       them on purpose, rerun with SEALED_ALLOW_DELETE=1." >&2
  $GIT reset -q -- ":/$SEALED_REL"
  exit 1
fi

# RESTORING: this git dir's work tree is the repo, so `checkout` or `restore` of the
# sealed paths with the plain $GIT above would write them back INSIDE the repo. Restore
# them with the sibling as the work tree instead:
#   git --git-dir="$GIT_DIR" --work-tree="$SEALED_HOME" checkout HEAD -- data/project-background

# A failed commit or push used to fall through to "Done" at exit 0.
echo "Committing..."
if ! $GIT commit -m "Backup $(date '+%Y-%m-%d %H:%M')" --allow-empty; then
  echo "ERROR: the backup commit failed. Nothing was pushed." >&2
  exit 1
fi

# With this refspec git itself moves refs/remotes/origin/master when a push succeeds, and only
# then, so that ref is the local proof of the last commit the remote accepted.
refspec='+refs/heads/*:refs/remotes/origin/*'
if ! $GIT config --fixed-value --get remote.origin.fetch "$refspec" >/dev/null; then
  $GIT config --add remote.origin.fetch "$refspec" \
    || echo "WARNING: could not set origin's fetch refspec; refs/remotes/origin/master will not move." >&2
fi

# The push goes to origin of the overlay git dir. Refuse it unless origin is the repo that
# the config names: private data must not reach any other one. Only <owner>/<repo> is
# compared, because the same repo has an https and an ssh address. No address is printed.
owner_repo() {
  printf '%s' "$1" | tr ':' '/' | sed -E 's#/+$##; s#\.git$##' | awk -F/ '{print tolower($(NF-1) "/" $NF)}'
}
push_url=$($GIT remote get-url --push --all origin)
if [ -z "$PRIVATE_REPO_URL" ] || [ "$(owner_repo "$push_url")" != "$(owner_repo "$PRIVATE_REPO_URL")" ]; then
  echo "ERROR: origin of PRIVATE_GIT_DIR is not the repo in PRIVATE_REPO_URL ($CONF)." >&2
  echo "       The backup is committed locally. Nothing was pushed." >&2
  exit 1
fi

echo "Pushing..."
if ! $GIT push origin master; then
  echo "ERROR: the push failed. The backup is committed locally and is NOT on the remote." >&2
  exit 1
fi

if [ "$failed_copies" -gt 0 ]; then
  echo "ERROR: the backup is INCOMPLETE: $failed_copies copy(ies) failed (named above). The rest was pushed." >&2
  exit 1
fi

echo "Done. Data backed up to ${PRIVATE_REPO_URL:-the private remote}."
