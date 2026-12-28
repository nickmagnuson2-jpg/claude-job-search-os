#!/usr/bin/env python3
"""codex_verify.py -- run a second model against work that matters, and land the result.

WHY THIS EXISTS
---------------
Measured over three runs on 2026-09-02 and one on 2026-09-03, Codex found something the
author could not see every single time: three P0s in a plan, a counterexample that broke
a framing already built into a shipped tool, a silent-loss defect that the FIX for a
silent-loss defect had rebuilt, and four wrong claims in an analysis Claude was about to
report as fact. A different model is the strong form of anti-anchoring -- a fresh context
of the SAME model repeats the same failure modes.

THE SANDBOX, AND WHY WE DO NOT LOOSEN IT
----------------------------------------
`--sandbox workspace-write` is a LOCAL execution policy on the shell commands the model
runs on this machine. We need write access for one reason only: so Codex writes its own
report, because `-o` captures the closing chat message and NOT the artifact (that cost a
318-line plan on the first run).

The price of that sandbox is that Codex is cut off from the network and from the user's
session. On 2026-09-02 its LEAD finding was "automation is off, launchctl returned zero
jobs" -- false, an artifact of its own isolation, stated first, with cited evidence, in
a register indistinguishable from its true findings.

The fix is NOT `danger-full-access`, which would hand an external model unrestricted
shell on this machine to buy a launchctl reading. The fix is to stop asking it
environment questions: this wrapper runs the environment probes HERE, in the real shell,
and pastes the answers into the prompt as established facts. Its isolation then stops
mattering, and the discount rule becomes structural instead of something to remember.

THE OUTPUT HAS A CONSUMER
-------------------------
The owner's ruling, 2026-09-03: "I want to make sure that we don't fall into the same trap as
yesterday, making sure that the output there actually feeds into something else." That
trap is precise: the career scanner scored ~30 roles a night for three weeks into a file
nothing read. So this tool does not merely write a report. Every run appends a ledger
row that (a) tools/cross_model_gate.py reads to clear or block a push, and (b) carries
findings whose disposition /standup surfaces until someone resolves them.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from tools import cross_model_gate as gate  # noqa: E402
from tools import validated_write as vw  # noqa: E402  (the design-page hash, one definition)
import vault_paths  # noqa: E402  (tools/ is on sys.path via cross_model_gate)
import review_rounds  # noqa: E402  (the round cap, one definition: RULING Q104)
import swarm_events  # noqa: E402  (the swarm's end time, on its launch rows)

# Probes run HERE and pasted in as facts, so the model never needs to ask. Each one is a
# question a sandboxed model has already answered wrongly, or would.
ENV_PROBES = [
    ("loaded launchd jobs", "launchctl list | grep -c jobsearch || true"),
    ("git HEAD", "git log --oneline -1"),
    ("working tree", "git status --short | head -20 || true"),
    ("python", "python3 --version"),
]

SANDBOX_WARNING = """\
CONSTRAINT -- READ THIS BEFORE ANY ENVIRONMENT CLAIM. You are running under a sandbox
that cuts you off from the network and from the user's login session. A previous run of
yours reported "automation is off, launchctl returned zero jobs" as its LEAD finding and
it was FALSE: an artifact of your own isolation, not a fact about the machine.

Therefore: make NO claims about live environment state -- services, scheduler, network,
whether a job is loaded, whether a remote is reachable. Any command you run that probes
those returns a value about YOUR SANDBOX, not about the system. The facts you need have
been gathered in the real shell and are given below; treat them as authoritative and do
not re-derive them. Reason about code, recorded data, and dataflow."""

# Added only when the review root is a linked worktree. Two reviews run from one reported the
# landing description and scratch files, which the author keeps in the main checkout's
# gitignored output/, as missing, each time as a false P0 (2779.F1, 2804.F1, 2026-12-11).
WORKTREE_WARNING = """\
THIS REPO IS A LINKED GIT WORKTREE. The top-level output/, data/ and memory/ folders are
gitignored and not on the branch. A file there that the work refers to, such as a landing
description, a suite output or scratch evidence, is usually in the main checkout, which
you cannot read. So do NOT report such a file as missing, and do not call a step undone
because you cannot find it: name it in the prose body as something you could not check.
This covers those three top-level folders only. Folders with the same names deeper in the
tree, such as examples/data/ and tests/fixtures/, are tracked, and a file missing from
them or from anywhere else is still a finding."""

REPORT_RULES = """\
OUTPUT RULES.
1. Write your report to {report}. Write the FILE yourself; do not rely on your closing
   message, which is captured separately and discarded.
2. End the file with a section titled exactly "## FINDINGS (machine-readable)" holding a
   JSON array. One object per finding: {{"id": "F1", "severity": "P0|P1|P2",
   "location": "<path>:<line>", "summary": "<one sentence>"}}. This array is parsed. A
   finding you state only in prose reaches nobody.
   LOCATION IS REQUIRED and must name a real file and line in the material you were
   given. Every finding is independently re-verified at that path and line before
   anyone acts on it, so a finding without one cannot enter the process at all -- it is
   recorded and flagged as unactionable rather than silently dropped. If you cannot
   point at a line, you are describing a concern rather than reporting a defect; say it
   in the prose body and leave it out of the array.
3. Priority-order the findings. Say which of my claims are WRONG, which are UNPROVEN, and
   which are right for the wrong reason. Assume I am wrong and try to prove it.
4. SEVERITY IS DEFINED BY CONSEQUENCE, not by how much the code bothers you:
     P0  Reachable in ordinary operation AND its effect is silent -- wrong data
         recorded, a guard that does not guard, work destroyed, a claim that will be
         repeated as fact. Nobody finds out by using the thing.
     P1  A real defect that needs an unusual input or a specific sequence, or that
         fails loudly enough to be noticed when it happens.
     P2  Correctness is not at stake: clarity, redundancy, a missing test, a statement
         that is imprecise rather than untrue.
5. AN EMPTY ARRAY IS A VALID AND EXPECTED RESULT. Returning zero findings when you found
   nothing is a successful run, not a wasted one, and it is more useful to me than a
   padded list. Do NOT manufacture a finding to fill the report, and do not restate a
   concern you cannot locate as though it were a defect: every finding is re-verified
   at its path and line, so an invented one costs a full verification pass to discard.
   Report only what you can point at.
Do not ask questions."""


def gather_env_facts(repo_root: Path) -> str:
    """Answer the environment questions in the REAL shell, once, up front."""
    lines = ["ESTABLISHED ENVIRONMENT FACTS (gathered in the real shell, authoritative):"]
    for label, cmd in ENV_PROBES:
        try:
            out = subprocess.run(cmd, shell=True, capture_output=True, text=True,
                                 cwd=str(repo_root), timeout=30).stdout.strip()
        except (subprocess.SubprocessError, OSError) as exc:
            out = f"<probe failed: {exc}>"
        lines.append(f"  {label}: {out or '<empty>'}")
    return "\n".join(lines)


# --- THE JAIL ---------------------------------------------------------------
# An external model gets NO read access to the private trees. Not a request in the
# prompt: a kernel-level boundary.
#
# WHY THIS EXISTS, measured 2026-09-07 rather than assumed. codex, launched with
# `--sandbox read-only` and cwd set to an EMPTY temp directory, read data/profile.md and
# reported its exact line count (84). Grok did the same and volunteered it in its own
# report, having opened data/profile.md and data/goals.md. Neither CLI has a read-scoping
# option -- `--add-dir` governs WRITABLE directories and `-C` sets the working root
# without bounding reads -- so scoping the workspace, the fix originally proposed, does
# not work. The boundary has to come from the OS.
#
# Verified end to end before wiring: PRIVATE DENIED, CODE 644, WRITE DENIED, 4323 tokens
# (so the model genuinely attempted all three).

# Gitignored trees holding the owner's real content: contacts, pipeline targets,
# reflections, dossiers, the memory corpus. Listed explicitly, in the same spirit as
# cross_model_gate.ENFORCEMENT_ASSETS: a derived list would be cleverer and would fail
# open the first time the derivation missed something.
PRIVATE_TREES = ("data", "memory", "coaching",
                 # `output` was REMOVED from this tuple on 2026-09-16, deliberately.
                 # It held every client-facing deliverable, so a cross-model run could
                 # not read the work it was dispatched to review: grok returned a full
                 # report on a live client deliverable having opened none of the files,
                 # and the wrapper still recorded verified=True. A verifier that cannot
                 # see the artifact is worse than no verifier, because its agreement
                 # gets counted. The sealed material that used to be protected by the
                 # blanket `output` deny is now protected by seal_rules() below,
                 # which is narrower and is applied LAST so nothing can re-open it.
                 # .git holds every version ever committed, and data/ was committed 9
                 # times and memory/ 7 before they were gitignored. Those objects are
                 # unreachable from origin (checked: 0 private commits on every origin
                 # ref, and the feat/* branches were never pushed) but they ARE in the
                 # local object store, and a jailed model proved it: `git show --stat`
                 # on one such commit exited 0 and listed two private paths. Denying the
                 # working tree while leaving its history readable is not a boundary.
                 # Found by cross-model review (F1) against the jail committed hours
                 # earlier the same day.
                 #
                 # Cost: the model can no longer run git itself. That matches how this
                 # tool already works -- gather_diff and gather_env_facts run the real
                 # commands in OUR shell and paste the answers in as established facts,
                 # precisely because a sandboxed model's own probing cannot be trusted.
                 # Git facts belong in the payload, not in the jail.
                 ".git")

# ...but the review itself lives under output/, so it is carved back out. Dossiers sit in
# output/<slug>/ and stay denied; reports and specs sit here and must stay readable or
# --prior and every spec review breaks.
REVIEW_TREE = "output/analysis"

# Each model's OWN sandbox is disabled inside the jail. Nesting the two made codex stop
# attempting reads at all (715 tokens, no shell trace, answers invented), and its inner
# sandbox was measured to do nothing against reads anyway. The jail is strictly more
# restrictive than what it replaces. Verified for BOTH models: PRIVATE DENIED, CODE 644.


@dataclass(frozen=True)
class Model:
    """A verifier. Models are DATA: adding one is an entry here, not a code change.

    `family` is the load-bearing field, not `argv`. The gate counts INDEPENDENT
    perspectives, and until 2026-09-07 it counted model LABELS -- so two rows spelled
    "codex" and "gpt5" would have satisfied a two-model tier while both came from
    OpenAI. Counting labels measures spelling.

    Admission rule: a family must differ from the INCUMBENT verifier and from the
    AUTHOR of the work. The author here is Claude, so `anthropic` is inadmissible --
    using Claude to verify Claude is the anchoring failure this gate exists to defeat,
    dressed as a second opinion. Remaining admissible families on the cursor-agent
    subscription: google (gemini), moonshot (kimi), zhipu (glm).

    Check the `NO ZDR` tag in `cursor-agent --list-models` before adding one; retention
    differs by model. It applies to the Claude Fable models, not to grok.
    """
    argv: list[str]
    prompt_via: str      # "stdin" | "argv"
    report_via: str      # "file" | "stdout"
    family: str
    # HOW THIS MODEL RECEIVES AN IMAGE, and the reason this field exists at all.
    #   "flag"   -- the CLI takes the file directly (codex: `-i/--image <FILE>...`)
    #   "path"   -- no flag, but the model has a file-reading tool and will open a path
    #               named in the prompt (claude -p)
    #   "none"   -- the CLI cannot accept one at all (cursor-agent has no image option)
    # A run that passes images to a "none" model FAILS rather than dropping them, because
    # a verifier silently reviewing a page it cannot see returns a confident report about
    # copy while every layout defect is invisible to it -- which is the exact failure the
    # rendered-page review exists to catch. Default is "none": a model added tomorrow is
    # assumed blind until someone checks its help output.
    image_via: str = "none"
    # PROMPT PII GATE (owner ruling, 2026-11-28: "make sure that no personal PII is passed to
    # Grok"). The jail stops the model READING private files; this stops us SENDING
    # private text: run() scans the assembled prompt against the PII denylist before
    # dispatch and refuses on any hit. Narrow by the user's rule (start narrow, widen only on
    # new fires): set for grok only.
    pii_gate: bool = False


MODELS: dict[str, Model] = {
    "codex": Model(
        argv=["codex", "exec", "--dangerously-bypass-approvals-and-sandbox",
              "--skip-git-repo-check", "-"],
        prompt_via="stdin", report_via="file", family="openai", image_via="flag"),
    # Read-only by construction: --mode ask cannot write, so it reports on stdout and
    # WE write the file. Strictly safer than the incumbent, and it needs no write
    # carve-out at all.
    "grok": Model(
        argv=["cursor-agent", "-p", "--trust", "--mode", "ask",
              "--sandbox", "disabled", "--model", "cursor-grok-4.6-xhigh"],
        # cursor-agent --help lists no image or attachment option (checked 2026-09-18),
    # so grok reviews text only and a run that needs the rendered page must not use it.
    prompt_via="argv", report_via="stdout", family="xai", image_via="none", pii_gate=True),
    # ADDITIVE, NEVER SUFFICIENT. Same family as the author, so cross_model_gate's
    # AUTHOR_FAMILY rule requires at least one non-Anthropic model alongside it before a
    # path counts as covered. Wired 2026-09-16 on evidence rather than principle: a Fable
    # pass on a live client deliverable found that 97% of the rows counted as bookings
    # were logged as transfers -- the finding that reshaped the deliverable -- which
    # neither codex nor grok reached from their own targets. Read-only like grok: --print
    # cannot write, so it reports on stdout and we write the file.
    "fable": Model(
        # A review rarely pauses for over 5 minutes, and one-hour cache writes cost more.
        argv=["claude", "-p", "--model", "claude-fable-5-1",
              "--settings", '{"promptCacheTtl": "5m"}'],
        prompt_via="stdin", report_via="stdout", family="anthropic", image_via="path"),
}

DEFAULT_MODEL_NAME = "codex"

# Appended for report_via="stdout" models: they have no write access, so the
# file-writing instruction in REPORT_RULES would be an order they cannot follow.
STDOUT_REPORT_RULES = """\
=== OUTPUT OVERRIDE (READ-ONLY RUN) ===
You have NO write access. Ignore any instruction above telling you to write your report
to a file. PRINT the full report to stdout, ending with the same
"## FINDINGS (machine-readable)" JSON array block."""


def ignored_entries(repo_root) -> list[str]:
    """Everything git ignores, which is this repo's own definition of private.

    CLAUDE.md: "a public artifact is any file git does not ignore." The inverse is the
    deny list, and deriving it beats maintaining one by hand -- the hand-written tuple
    missed tools/.pii-denylist.txt, a file that exists to hold real PII tokens and sat
    inside tools/ because the code under review lives there (grok F2, P0, 2026-09-07).

    Returns [] when enumeration fails. The caller keeps PRIVATE_TREES as a floor, so a
    failure degrades to the known trees rather than to an empty deny list.
    """
    try:
        proc = subprocess.run(
            ["git", "ls-files", "--others", "--ignored", "--exclude-standard",
             "--directory"],
            capture_output=True, text=True, cwd=str(repo_root), timeout=60)
    except (subprocess.SubprocessError, OSError):
        return []
    if proc.returncode != 0:
        return []
    return [ln.strip().rstrip("/") for ln in proc.stdout.splitlines() if ln.strip()]


# Extra absolute paths to seal, one per line, `~` expanded, blank lines and `#` ignored.
# GITIGNORED BY DESIGN, same as tools/.gmail-labels.conf and tools/.pii-denylist.txt: this
# file is PUBLIC, so the mechanism lives here and the specifics do not. Naming a sealed
# directory in a public repo discloses exactly what sealing it was meant to protect.
SEALED_CONF_NAME = ".sealed-paths.conf"
SEALED_CONF = Path(__file__).resolve().parent / SEALED_CONF_NAME


def _unreadable_seal_conf(conf: Path, exc: Exception) -> RuntimeError:
    return RuntimeError(f"sealed-path config {conf} exists but cannot be read "
                        f"({type(exc).__name__}: {exc}); refusing to build a jail "
                        "without its seals")


def seal_rules(repo_root) -> list[str]:
    """Deny-read rules applied LAST, so no carve-out can re-open them.

    1. ANYTHING LISTED IN SEALED_CONF (and, from a linked worktree, the main checkout's
       copy, which the worktree lacks because it is gitignored). Private trees whose paths
       must not appear in a public file. Absent or empty is fine; present but unreadable
       raises RuntimeError (64.F1).
    2. PEER REPOS. Everything beside the review root under its parent folder, and, from a
       linked worktree, everything beside the main checkout too (2026-09-16, 2026-10-30).
       None of it is material for reviewing this repo's work.

    One rule per parent folder: deny everything under it except the review root and the
    folders on the way down to it (as themselves, not their contents, so `cd` still
    works). It used to be one rule per sibling, so the profile grew with every folder
    beside the repo and passed macOS's 64 KB profile limit once a parent held a few
    thousand (2026-11-02). A worktree inside its main checkout stays readable (Codex
    infra-1031 round 3 F2): its own path and its ancestors are the exceptions.
    """
    root = Path(repo_root).resolve()
    main = _main_checkout(root)
    rules: list[str] = []
    for conf in [SEALED_CONF] + ([main / "tools" / SEALED_CONF_NAME] if main else []):
        try:
            conf.lstat()          # the path itself, so a dangling symlink is not "absent"
        except FileNotFoundError:
            continue              # no conf is a valid state: explicit empty
        except OSError as exc:
            raise _unreadable_seal_conf(conf, exc) from exc
        try:
            text = conf.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            # Unreadable is NOT absent (64.F1): a permission error, a directory, a dangling
            # symlink or bad bytes. Swallowing it dropped every configured seal and built the
            # jail anyway, so the privacy boundary failed OPEN. Refuse instead.
            raise _unreadable_seal_conf(conf, exc) from exc
        for line in text.splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                rules.append(f'(deny file-read* (subpath "{Path(line).expanduser()}"))')
    for parent in dict.fromkeys([root.parent] + ([main.parent] if main else [])):
        # The parent itself, the root, and the folders on the way down to the root stay
        # readable (as themselves, so `cd` works). Entries outside the parent never match a
        # rule scoped to it, so the root's other ancestors can be listed without a filter.
        keep = [f'(require-not (subpath "{root}"))'] + [
            f'(require-not (literal "{d}"))' for d in dict.fromkeys([parent, *root.parents])]
        rules.append(f'(deny file-read* (require-all (subpath "{parent}") {" ".join(keep)}))')
    return list(dict.fromkeys(rules))


def _main_checkout(root: Path) -> Path | None:
    """The main checkout when `root` is a linked git worktree, else None.

    `git worktree list` names the main checkout first. With `--separate-git-dir` git keeps
    no record of where the checkout is and names the git dir instead, which has no `.git`
    entry of its own. From a linked worktree (.git is a file), any answer that is not a
    checkout refuses: returning None would build a sandbox that leaves the main checkout
    and its conf readable (Codex and Fable infra-1031 F1/F3, 2026-11-01)."""
    first = ""
    try:
        r = subprocess.run(["git", "worktree", "list", "--porcelain"],
                           cwd=str(root), capture_output=True, text=True, timeout=10)
        if r.returncode == 0:
            first = (r.stdout.splitlines() or [""])[0]
    except (OSError, subprocess.SubprocessError):
        pass
    main = Path(first[len("worktree "):]).resolve() if first.startswith("worktree ") else None
    if main is not None and main != root and not _holds_tracked_files(main, root):
        main = None               # the git dir's parent, not a checkout (round 3 F1)
    if main is None or not (main / ".git").exists():
        if (root / ".git").is_file():
            raise RuntimeError(f"cannot find the main checkout of linked worktree {root}; "
                               "refusing to build a sandbox that leaves it readable")
        return None
    return main if main != root else None


def _holds_tracked_files(main: Path, root: Path) -> bool:
    """True when `main` contains EVERY top-level name tracked in main's own HEAD.

    With --separate-git-dir aimed at <holder>/.git, git names <holder> as the main checkout
    and <holder>/.git exists, so it passes for a checkout. A stray file or two in <holder>
    passed a one-name check (Codex round 4 F1); a real checkout holds them all. Main's own
    HEAD is read, not the worktree's, so a worktree on an orphan branch still matches.
    An unborn or empty HEAD shows nothing, so it does not match and the review refuses.
    """
    try:
        r = subprocess.run(["git", "-C", str(main), "ls-tree", "--name-only", "HEAD"],
                           capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    names = r.stdout.splitlines() if r.returncode == 0 else []
    return bool(names) and all((main / n).exists() for n in names)


def sandbox_policy(repo_root, extra_writable=(), deny_output: bool = False,
                   read_allow=()) -> str:
    """A seatbelt profile denying everything private and all repo writes.

    Later rules override earlier ones, so the output/analysis carve-outs must follow
    the broad denies -- and seal_rules() must follow everything.
    """
    root = str(Path(repo_root).resolve())
    lines = ["(version 1)", "(allow default)"]
    # FLOOR: the known private trees, always denied even if derivation fails.
    lines += [f'(deny file-read* (subpath "{root}/{t}"))' for t in PRIVATE_TREES]
    # DERIVED: everything else git ignores, including gitignored files sitting inside
    # trees that are otherwise readable because the code under review lives there.
    # `output/` is EXEMPT from this sweep: it is gitignored by design (public repo) and
    # is also where the work under review lives, so denying it here would silently undo
    # its removal from PRIVATE_TREES above.
    for rel in ignored_entries(repo_root):
        if rel == "output" or rel.startswith("output/"):
            continue
        lines.append(f'(deny file-read* (subpath "{root}/{rel}"))')
    # OUT OF REPO: the LIVE memory corpus is not under the repo at all -- it lives at
    # ~/.claude/projects/<slug>/memory/ (CLAUDE.md, "THREE PHYSICAL ROOTS"). A
    # repo-relative deny list can never reach it, and 19187 bytes of it were read
    # inside the jail before this line existed.
    lines.append(f'(deny file-read* (subpath "{Path.home()}/.claude"))')
    lines.append(f'(deny file-write* (subpath "{root}"))')
    lines.append(f'(allow file-read* (subpath "{root}/{REVIEW_TREE}"))')
    lines.append(f'(allow file-write* (subpath "{root}/{REVIEW_TREE}"))')
    # An explicit --report outside output/analysis would otherwise be denied and the run
    # would fail with nothing written. Reads are NOT widened here: a report destination
    # is somewhere to write, never a reason to open the private trees.
    for extra in extra_writable:
        lines.append(f'(allow file-write* (subpath "{Path(extra).resolve()}"))')
    # PII-GATED MODELS READ NO output/ AT ALL (2026-11-28). output/ is readable by design
    # for reviewers that review deliverables, and measured: a review rooted in the main
    # checkout could read every company dossier in output/<slug>/. A model under pii_gate
    # reports on stdout, so it needs no output/ access; only a --prior report it is handed
    # is re-opened, as that one file.
    if deny_output:
        lines.append(f'(deny file-read* (subpath "{root}/output"))')
        if read_allow:
            # The folders down to a re-opened report are traversable (metadata only, never
            # their contents), or the model's reader cannot reach the file (Grok r2).
            for d in (f"{root}/output", f"{root}/{REVIEW_TREE}"):
                lines.append(f'(allow file-read-metadata (literal "{d}"))')
        for p in read_allow:
            lines.append(f'(allow file-read* (literal "{Path(p).resolve()}"))')
    # SEALED, LAST. Seatbelt applies the last matching rule, so these deny-reads come
    # after every allow above and cannot be re-opened by a carve-out added later in
    # this function. The configured private trees come first.
    lines += seal_rules(repo_root)
    return "\n".join(lines) + "\n"


# Directories searched for a model binary when it is not already on PATH. Claude Code's
# Bash tool does not inherit the login shell's full PATH, so a binary the operator can
# run interactively is invisible here. cursor-agent installs to ~/.local/bin, which is
# on the user's interactive PATH and not on this one -- the grok dispatch therefore died
# with "command not found" while codex worked, and the failure read as a normal non-zero
# run rather than as a missing dependency. 2026-09-16.
EXTRA_BIN_DIRS = (Path.home() / ".local" / "bin", Path.home() / "bin")


def resolve_binary(name: str) -> str:
    """Absolute path to a model binary. RAISES rather than returning the bare name.

    Returning `name` on a miss is what made this fail silently: subprocess then reports
    a generic FileNotFoundError or a non-zero rc from the jail wrapper, and neither says
    "the verifier you asked for is not installed here". The whole point of a second
    model is that its absence must not look like its agreement.
    """
    found = shutil.which(name)
    if found:
        return found
    for d in EXTRA_BIN_DIRS:
        cand = d / name
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    raise RuntimeError(
        f"{name!r} not found on PATH or in {[str(d) for d in EXTRA_BIN_DIRS]}. "
        f"The verifier cannot run, and a missing verifier must never be reported as a "
        f"clean review. Install it, or pass --model with one that is present.")


# Exit code for a run skipped because the reviewer's CLI is not installed here (S1 item 3):
# distinct from every refusal and failure code, so a skill can say "skipped" and continue.
SKIPPED_RC = 6


def missing_reviewer(model: str) -> str:
    """'' when the model's CLI resolves; otherwise the skip line to print. A second user may
    have no Codex or Grok at all: the review did not run, which is said, and it is never
    a clean review (no ledger row is written)."""
    try:
        resolve_binary(MODELS[model].argv[0])
        return ""
    except RuntimeError:
        return (f"skipped: no key for {MODELS[model].family} ({model}): "
                f"{MODELS[model].argv[0]!r} is not installed here, so this review did not run. "
                f"It is not a clean review and no ledger row was written.")


def image_argv(model: str, images: list[Path]) -> list[str]:
    """The CLI arguments that attach `images`, or a hard failure if this model cannot.

    Built 2026-09-18. Before it, no verifier had ever SEEN a rendered page: the wrapper
    simply never passed an image, and the gap was recorded as "Codex cannot see images",
    which is false -- `codex exec` has taken `-i/--image <FILE>...` the whole time. A
    capability the wrapper does not use is not a capability the model lacks, and the two
    were indistinguishable from here until someone read the help output.
    """
    if not images:
        return []
    via = MODELS[model].image_via
    if via == "flag":
        out: list[str] = []
        for img in images:
            out += ["-i", str(img)]
        return out
    if via == "path":
        return []                 # named in the prompt instead; see image_prompt_block
    raise SystemExit(
        f"--image was given but model {model!r} cannot receive an image (image_via="
        f"{via!r}). Dispatch a model that can ({', '.join(sorted(m for m, s in MODELS.items() if s.image_via != 'none'))}), "
        "or drop the images. Running it blind would return a confident review of a page "
        "it never saw.")


def image_prompt_block(model: str, images: list[Path]) -> str:
    """For a model that reads images by PATH rather than by flag, the instruction to."""
    if not images or MODELS[model].image_via != "path":
        return ""
    listed = "\n".join(f"  {img}" for img in images)
    return ("\n\n=== RENDERED PAGES ===\n"
            "The artifact under review is a RENDERED PAGE. Open each file below with your "
            "file-reading tool and LOOK at it before writing anything. Layout defects -- "
            "overlap, clipping, a label colliding with an axis, a box running past the "
            "page edge -- are invisible in the source and obvious in the render, and four "
            "once shipped that way. If you cannot open a file, SAY SO in "
            "your report rather than reviewing the source alone and presenting it as a "
            "review of the page.\n" + listed)


def jailed_argv(repo_root, policy_path, model=DEFAULT_MODEL_NAME,
                images: list[Path] | None = None) -> list[str]:
    """The model command, wrapped. FAILS CLOSED if the jail is unavailable: a verifier
    that silently loses its boundary is the false-zero defect wearing a new hat."""
    if not shutil.which("sandbox-exec"):
        raise RuntimeError(
            "sandbox-exec not found, so the model cannot be jailed and would have read "
            "access to the private trees. Refusing to run.")
    argv = list(MODELS[model].argv)
    argv[0] = resolve_binary(argv[0])
    # IMAGE FLAGS GO BEFORE THE TRAILING "-". That dash is codex's read-prompt-from-stdin
    # marker and it must stay last, so the flags are spliced in ahead of it rather than
    # appended; appending would make the image path the prompt argument.
    extra = image_argv(model, list(images or []))
    argv = (argv[:-1] + extra + argv[-1:]) if argv[-1] == "-" else (argv + extra)
    return ["sandbox-exec", "-f", str(policy_path), *argv]


# A diff larger than this buries the signal it exists to surface. Nothing is cut: a diff of
# several files over it is refused with groups that fit (refuse_long_diff), because the files
# behind a cut were recorded as reviewed. One file alone over it is sent whole.
MAX_DIFF_LINES = 800
# The one header build_prompt writes above the diff. gate_prompt finds the diff block by
# this exact text, never by any ```diff fence (a caller's question can carry one).
DIFF_HEADER = "THE CHANGE UNDER REVIEW (git diff, scoped to the named paths):\n```diff\n"

CLAIMS_HEADER = """\
CLAIMS TO CHECK. For each, say whether it is WRONG, UNPROVEN, or right for the wrong
reason. Numbered so your reply can address them individually:"""

CLAIM_RULES = """\
ANSWER EVERY CLAIM IN ONE MORE BLOCK. Directly before the FINDINGS section, write a section
titled exactly "## CLAIMS (machine-readable)" holding a JSON array with one object per claim
above: {"claim": <its number>, "verdict": "RIGHT|WRONG|UNPROVEN|WRONG_REASON",
"why": "<one sentence>"}. UNPROVEN means you could not confirm the claim from what you can
read. A claim you leave out is recorded as having no verdict."""

KNOWN_ERRORS_HEADER = """\
MISTAKES I HAVE ALREADY MADE ON THIS WORK, so you can calibrate how much to trust me,
and so you can tell me which of my surviving conclusions rest on contaminated evidence:"""

DIVERGE_FRAMING = """\
Do NOT review an existing solution. Produce your own independent answer to the goal
above, from scratch. You are deliberately not being shown the existing work, the diff,
or any conclusions already reached: an agent that has seen the original anchors to it
even when told not to, and that contamination is silent -- the output looks independent
while drifting toward what it saw. The DIVERGENCE between your answer and the existing
one is the product. Convergence on everything would mean this run bought nothing."""


def diff_base(repo_root: Path) -> str:
    """Where the work under review starts: the merge-base with the upstream branch.

    `git diff HEAD` sees only uncommitted changes, so on the commit-then-verify-then-push
    path the pre-push gate drives it attached NO diff, while the ledger row still recorded
    the paths as covered (cross-model 2026-09-23, Grok F3). Diffing from the upstream
    merge-base covers committed-but-unpushed work plus anything uncommitted on top.
    No upstream: the merge-base with origin's default branch, so a fresh local branch
    reviews its own commits (2026-10-27: a review branch with no upstream fell back to
    HEAD, and after its first commit every review refused as "unchanged"). No origin
    either (a bare test repo): HEAD, as before.
    """
    def git(*a):
        return subprocess.run(["git"] + list(a), capture_output=True, text=True,
                              cwd=str(repo_root), timeout=60)

    def merge_base(ref: str) -> str:
        proc = git("merge-base", "HEAD", ref)
        return proc.stdout.strip() if proc.returncode == 0 else ""

    try:
        for ref in ("@{upstream}", "origin/HEAD"):
            base = merge_base(ref)
            if base:
                return base
        # No upstream and no origin/HEAD: take the nearest of the usual default branches,
        # since a remote may carry both main and master (review 747.F3).
        bases = [b for b in (merge_base("origin/main"), merge_base("origin/master")) if b]
        for b in bases:
            if all(o == b or git("merge-base", "--is-ancestor", o, b).returncode == 0
                   for o in bases):
                return b
        return bases[0] if bases else "HEAD"
    except (subprocess.SubprocessError, OSError):
        return "HEAD"


def gather_diff(repo_root: Path, paths: list[str]) -> str:
    """The diff for exactly the named paths since the upstream, never the whole repo."""
    if not paths:
        return ""
    try:
        proc = subprocess.run(["git", "diff", diff_base(repo_root), "--"] + list(paths),
                              capture_output=True, text=True,
                              cwd=str(repo_root), timeout=60)
    except (subprocess.SubprocessError, OSError):
        return ""
    if not proc.stdout.strip():
        return ""
    # Files under tests/ last, so the changed tool comes before its tests.
    files = re.split(r"(?m)^(?=diff --git )", proc.stdout)
    return "".join(sorted(files, key=lambda f: f.startswith("diff --git a/tests/")))


def _git(repo_root: Path, *args: str) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(["git", *args], capture_output=True, text=True,
                              cwd=str(repo_root), timeout=60)
    except (subprocess.SubprocessError, OSError):
        return None


def is_ignored(repo_root: Path, path: str) -> bool:
    proc = _git(repo_root, "check-ignore", "-q", "--", path)
    return proc is not None and proc.returncode == 0


def refuse_unknown_paths(repo_root: Path, paths: list[str]) -> str:
    """Refusal text when a named path would reach the reviewer with no diff, else "".

    The ledger records every --paths entry as reviewed, so a path the diff cannot show is
    coverage for something nobody saw. Three ways that happens, each refused with its fix:
      missing    -- not on disk and not in the diff base. 2026-10-23: a zsh `$P` holding six
                    paths arrived as ONE argument, and two review rounds ran blind.
      untracked  -- on disk, but `git diff` never shows an untracked file (582-588.F1).
      unchanged  -- tracked and identical to the diff base: there is no change to review.
    A path the change deletes has a diff, so it passes. So does a gitignored file on disk:
    it can never be pushed, so the gate never reads it as coverage, and the reviewer reads
    it from disk (ignored_block names it and its hash in the prompt). tools/reader_review.py
    sends only such files (output/), and refusing them broke every reader review (2026-10-26).
    """
    base = diff_base(repo_root)
    bad = []
    for p in paths or []:
        diff = _git(repo_root, "diff", "--name-only", base, "--", p)
        if diff is not None and diff.returncode == 0 and diff.stdout.strip():
            continue
        if not (repo_root / p).exists():
            bad.append((p, "missing: neither on disk nor in the diff base"))
        else:
            if is_ignored(repo_root, p):
                continue
            tracked = _git(repo_root, "ls-files", "--error-unmatch", "--", p)
            if tracked is None or tracked.returncode != 0:
                bad.append((p, "untracked: git diff cannot show it; commit it or `git add -N` it"))
            else:
                bad.append((p, "unchanged since the diff base: there is nothing to review"))
    if not bad:
        return ""
    lines = ["REFUSING TO DISPATCH: these --paths would reach the reviewer with no diff, "
             "while the ledger recorded them as reviewed:"]
    lines += [f"  {p!r}  ({why})" for p, why in bad]
    if any(any(c.isspace() for c in p) for p, _ in bad):
        lines.append("A path containing spaces is usually several paths passed as one "
                     "argument. In zsh an unquoted $VAR is not word-split: use ${=VAR}, "
                     "a bash array (\"${ARR[@]}\"), or list the paths literally.")
    return "\n".join(lines)


def refuse_long_diff(repo_root: Path, paths: list[str], model: str) -> str:
    """Refusal text when the diff of several files is over MAX_DIFF_LINES, else "".

    Until 2026-12-27 the diff was cut there and the row still named every path, so files of
    which the reviewer was shown no line cleared the push gate. The text prints one command per
    group of files that fits; the calls are one round, because they review one tree. A file that
    alone is over the cap is its own group and is sent whole, so every file can be reviewed.
    """
    total = len(gather_diff(repo_root, paths).splitlines())
    if total <= MAX_DIFF_LINES:
        return ""
    base = diff_base(repo_root)
    # --no-renames names both sides of a rename, so a group never loses the deleted name.
    names = _git(repo_root, "diff", "--no-renames", "--name-only", "-z", base, "--", *paths)
    if names is None or names.returncode != 0:
        return "REFUSING TO DISPATCH: git could not list the files of this diff; run it again."
    files = [n for n in names.stdout.split("\0") if n]
    if len(files) == 1:
        return ""
    groups, room = [], 0
    for f in sorted(files, key=lambda n: n.startswith("tests/")):
        size = len(gather_diff(repo_root, [f":(top,literal){f}"]).splitlines())
        if not groups or size > room:
            groups.append([])
            room = MAX_DIFF_LINES
        groups[-1].append(f)
        room -= size
    from outside_text import Raw, render_command
    lines = [f"REFUSING TO DISPATCH: the diff of these paths has {total} lines in {len(files)} "
             f"files, over the {MAX_DIFF_LINES} one review is shown. Send each group below, with "
             "the other options of this call; on one commit they count as one round:"]
    lines += ["  PYTHONIOENCODING=utf-8 python3 tools/codex_verify.py "
              f'--model {model} --target "$(cat -- <file:target>)" '
              + render_command([Raw("--paths"), *(f"./{f}" if f.startswith("-") else f
                                                  for f in g)])
              for g in groups]
    ignored = [p for p in paths if is_ignored(repo_root, p)]
    if ignored:
        lines.append(f"In no group, because git ignores them: {ignored}. Add each to a group.")
    return "\n".join(lines)


IGNORED_HEADER = """\
FILES WITH NO DIFF, because git ignores them. They are part of the work under review: read each
from disk at exactly this path, and say so in the report if its bytes have another sha256 or if
you cannot open it. Another copy of the same file is not the one under review."""


def ignored_block(repo_root: Path, paths: list[str]) -> str:
    """The prompt's list of the named files that git ignores, each with its sha256; else "".

    hooks.md 0390b1b15366: such a file reached the reviewer with no diff and no path, and on
    2026-12-23 a review read an older copy and reported a P0 the named copy had fixed."""
    lines = []
    for p in paths:
        f = repo_root / p
        if f.exists() and is_ignored(repo_root, p):
            lines.append(f"  {p}  (a folder: every file in it)" if f.is_dir() else
                         f"  {p}  sha256 {hashlib.sha256(f.read_bytes()).hexdigest()}")
    return "\n".join([IGNORED_HEADER, *lines]) if lines else ""


def environment_blocks(repo_root: Path) -> list[str]:
    """What the reviewer cannot see, then the facts gathered for it. One list for both
    modes: diverge withholds the diff, not the files, so it needs the same notes."""
    blocks = [SANDBOX_WARNING]
    if vault_paths.main_checkout(repo_root) != Path(repo_root):
        blocks.append(WORKTREE_WARNING)
    return blocks + [gather_env_facts(repo_root)]


def build_prompt(repo_root: Path, target: str, question: str, report: Path,
                 prior: str | None, mode: str = "verify",
                 paths: list[str] | None = None,
                 claims: list[str] | None = None,
                 known_errors: str = "") -> str:
    if mode not in ("verify", "diverge"):
        raise ValueError(f"unknown mode {mode!r}; expected 'verify' or 'diverge'")
    paths = list(paths or [])
    claims = list(claims or [])

    if mode == "diverge":
        # Anti-anchoring is STRUCTURAL here, not advisory: the diff and the claims are
        # never assembled, so they cannot leak in by a caller's oversight.
        return "\n\n".join([
            "Produce an independent answer. Do not agree with anyone; there is nobody "
            "to agree with.",
            f"Repo: {repo_root}",
            f"GOAL: {target}",
            DIVERGE_FRAMING,
            *( [f"SPECIFIC QUESTIONS:\n{question}"] if question else [] ),
            *environment_blocks(repo_root),
            REPORT_RULES.format(report=report),
        ])

    parts = [
        "Adversarially verify the work described below. Assume it is wrong and try to "
        "prove it. I want defects, not a summary. Agreement is worth nothing to me; a "
        "defect I can act on is worth everything.",
        f"Repo: {repo_root}",
        f"WHAT TO VERIFY: {target}",
    ]
    if claims:
        numbered = "\n".join(f"{i}. {c}" for i, c in enumerate(claims, 1))
        parts.append(f"{CLAIMS_HEADER}\n{numbered}\n\n{CLAIM_RULES}")
    if known_errors:
        parts.append(f"{KNOWN_ERRORS_HEADER}\n{known_errors}")
    diff = gather_diff(repo_root, paths)
    if diff:
        parts.append(f"{DIFF_HEADER}{diff}\n```")
    ignored = ignored_block(repo_root, paths)
    if ignored:
        parts.append(ignored)
    if prior:
        parts.append(
            f"Read {prior} FIRST -- that is your own prior review of this work. Check "
            f"whether what it raised was actually fixed, and whether the fixes "
            f"introduced new defects. Do not merely re-derive it.")
    if question:
        parts.append(f"SPECIFIC QUESTIONS:\n{question}")
    # Warning FIRST, then the facts it points at: it says "given below", and a prompt
    # whose own cross-reference is backwards invites the model to go probing anyway.
    parts.extend(environment_blocks(repo_root))
    parts.append(REPORT_RULES.format(report=report))
    return "\n\n".join(parts)


def _split_diff_block(prompt: str) -> tuple[str, str, str] | None:
    """(before, diff body, after) for the ONE diff block build_prompt wrote, found by its
    exact header. None when the header is absent or appears more than once (a caller's
    text can carry a lookalike fence, Grok and Fable r1): then the whole prompt counts
    as new text and nothing in it is excused."""
    if prompt.count(DIFF_HEADER) != 1:
        return None
    before, rest = prompt.split(DIFF_HEADER, 1)
    end = rest.find("\n```")
    if end < 0:
        return None
    return before, rest[:end], rest[end:]


def _base_line(line: str) -> bool:
    """A removed or unchanged diff line: text from the branch base, not new text. File
    headers (+++/---), new-file and rename lines and hunk headers are NOT base lines, so
    a new file's name is scanned (Fable r1)."""
    # Every '-' line (removed content and the old-file header alike) and every hunk header
    # (it carries base function context) is base text, redacted, not blocked (Fable r2).
    return line.startswith((" ", "-", "@@"))


def pii_hits(text: str, tokens: list[str], words: list[str]) -> list[str]:
    """Denylist tokens and pipeline company words in `text`: check_public_pii's own
    matching. The one definition gate_prompt and the --prior scan share."""
    from check_public_pii import find_pii, find_target_words
    return find_pii(text, tokens) + find_target_words(text, words)


def gate_prior(prior_path: Path, tokens: list[str], words: list[str]) -> list[str]:
    """Hits in a --prior file a PII-gated model is allowed to read (2203.F1, L10 Codex
    2026-12-02). The model opens the file itself through the jail's read_allow, so nothing
    in it is redacted on the way: every hit blocks, base text included. A prior that
    cannot be read cannot be scanned, so it raises (fails closed)."""
    try:
        text = Path(prior_path).read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        raise RuntimeError(f"cannot read --prior {prior_path} to scan it for PII: {e}")
    return pii_hits(text, tokens, words)


def locate_gated_prior(repo_root: Path, prior: str) -> tuple[Path, Path] | None:
    """(the file gate_prior scans, the path the gated model reads), or None to refuse.

    RULING Q246 b (2026-12-15). A review run from a linked worktree usually has its prior
    in the MAIN checkout's gitignored output/analysis, which the jail cannot open. A prior
    under the run root's review tree is used where it is. Otherwise one under the main
    checkout's review tree, named absolutely or by the same repo-relative path, is read
    there and later copied to the same place under the run root. Anything else is None,
    and the caller refuses it as before. Both trees are compared after resolve(), so a ..
    or a symlink that leaves the review tree is refused. A prior missing from both is
    returned as the run-root path, so gate_prior fails closed on it as before."""
    root_r = Path(repo_root).resolve()
    here = (root_r / prior).resolve()
    in_here = here.is_relative_to(root_r / REVIEW_TREE)
    if in_here and here.is_file():
        return here, here
    # In a main checkout main_r is root_r, and this finds nothing the line above did not:
    # a file there was already returned, so no separate "is this a worktree" branch.
    main_r = Path(vault_paths.main_checkout(root_r)).resolve()
    main_tree = main_r / REVIEW_TREE
    for cand in (here, (main_r / prior).resolve()):
        if cand.is_relative_to(main_tree) and cand.is_file():
            return cand, root_r / REVIEW_TREE / cand.relative_to(main_tree)
    return (here, here) if in_here else None


def copy_gated_prior(source: Path, dest: Path, tokens: list[str], words: list[str]) -> None:
    """Copy a main-checkout prior into the run root, AFTER gate_prior passed on it. The
    bytes written are scanned again as they are written, so a file changed between the
    scan and the copy cannot carry a token in. An existing copy with the same bytes is
    reused (so source == dest is a re-scan and nothing else); one with different bytes is
    refused, never overwritten."""
    data = source.read_bytes()
    if pii_hits(data.decode("utf-8", errors="replace"), tokens, words):
        raise SystemExit(f"codex_verify: BLOCKED, nothing sent: the --prior file {source} "
                         f"changed after its scan and now carries PII; nothing was copied.")
    if dest.exists():
        if dest.read_bytes() == data:
            return
        raise SystemExit(f"codex_verify: the --prior copy {dest} already exists with "
                         f"different text from {source}; delete {dest} or pass it as "
                         f"--prior.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)


def gate_prompt(prompt: str, tokens: list[str], words: list[str]) -> tuple[str, list[str]]:
    """(the prompt to send, the hits that must block). New text (target, claims,
    questions, every non-base diff line) BLOCKS on a denylist token or a target word.
    Base lines (removed, unchanged) are REDACTED in the prompt that is sent, never
    excused: owner ruling, 2026-11-28, no personal PII passed to Grok (Grok r1 F1). Matching is
    check_public_pii's own."""
    def hits(text: str) -> list[str]:
        return pii_hits(text, tokens, words)

    def redact(text: str) -> str:
        # Longest first, so a token that overlaps a longer one cannot leave part of the
        # longer one behind (Fable r2).
        for tok in sorted({*tokens, *words}, key=len, reverse=True):
            text = re.sub(r"(?<![\w])" + re.escape(tok) + r"(?![\w])", "[redacted]", text)
        return text

    parts = _split_diff_block(prompt)
    if parts is None:
        return prompt, hits(prompt)
    before, body, after = parts
    lines = body.split("\n")
    new_text = "\n".join(ln for ln in lines if not _base_line(ln))
    found = hits(before + "\n" + after + "\n" + new_text)
    body = "\n".join(redact(ln) if _base_line(ln) else ln for ln in lines)
    return before + DIFF_HEADER + body + after, found


def review_target_words(repo_root: Path) -> list[str]:
    """Pipeline company names that are ordinary words, from the MAIN checkout; the write
    hook BLOCKs on them (check_public_pii's target-words tier), so the send does too."""
    from check_public_pii import load_target_words
    main = vault_paths.main_checkout(Path(repo_root).resolve())
    words = [w for w in load_target_words(main) if w.strip()]
    if not words:
        # Fails closed like the denylist: a missing list would drop this tier silently (Fable r2).
        raise RuntimeError(f"no pipeline target-words list under {main}/tools; run "
                           "tools/gen_pii_denylist.py. Refusing to send a prompt unscanned.")
    return words


def review_pii_tokens(repo_root: Path) -> list[str]:
    """The denylist of the MAIN checkout (a worktree has no gitignored copy) plus the sealed
    sibling's directory name, derived the way check_sealed_read derives it, never spelled.
    FAILS CLOSED: no denylist means no scan, and a scan with nothing to match is a false
    zero, so the dispatch is refused instead."""
    from check_public_pii import load_denylist
    from check_sealed_read import SEALED_HOME_SUFFIX

    main = vault_paths.main_checkout(Path(repo_root).resolve())
    tokens = [t for t in load_denylist(main) if t.strip()]
    if not tokens:
        raise RuntimeError(f"no PII denylist at {main}/tools/.pii-denylist.txt; run "
                           "tools/gen_pii_denylist.py. Refusing to send a prompt unscanned.")
    return tokens + [main.name + SEALED_HOME_SUFFIX]


FINDINGS_MARKER = "## FINDINGS (machine-readable)"
# The marker as READ: any case, any spacing (org item 2026-12-20, next item orchestration.md:1033).
# Codex wrote "## Findings (machine-readable)" on swarm 122026 S3 round 1, and an exact match
# recorded that real report as run_failed with 0 findings. The prompt still asks for the exact
# spelling above; only the reader is lenient.
# A header starts its line: a report that quotes the marker in a sentence or in a JSON string
# has not opened the block (ledger row 3450, 2026-12-23: six findings lost that way).
FINDINGS_MARKER_RE = re.compile(r"^[ \t]*##+[ \t]*findings[ \t]*\(machine-readable\)",
                                re.IGNORECASE | re.MULTILINE)

CLAIMS_MARKER_RE = re.compile(r"^[ \t]*##+[ \t]*claims[ \t]*\(machine-readable\)",
                              re.IGNORECASE | re.MULTILINE)
CLAIM_VERDICTS = ("RIGHT", "WRONG", "UNPROVEN", "WRONG_REASON")


def report_written_this_run(report: Path, started: float) -> bool:
    """Did THIS run produce the file, or was it already sitting there?

    One second of slack: filesystem mtime granularity can round a write that happened
    microseconds after `started` down to just before it, and a false negative here
    would discard a genuine review.
    """
    # No is_file() pre-check: stat() already raises OSError when the file is absent,
    # so the guard was a second spelling of the same branch -- and an unreachable one,
    # which mutation testing surfaced as two survivors.
    try:
        return report.stat().st_mtime >= started - 1.0
    except OSError:
        return False


def has_findings_block(report: Path) -> bool:
    """A report without a PARSEABLE machine-readable block verified nothing.

    Distinct from "zero findings": a clean review still emits the marker with an empty
    array, and that is a successful run. What this rejects is a report the gate cannot
    read -- no marker, a marker followed by something that is not a JSON array, or an array
    that holds items and no finding (the claims, under the wrong header).

    The marker alone was the first cut and it was a fail-open inside the fix for a
    fail-open: a report carrying the marker and a malformed array parsed to zero
    findings, recorded verified=True, and cleared the push. Found by cross-model review
    2026-09-06 (F4), the same night the surrounding fix was written.
    """
    try:
        text = report.read_text(encoding="utf-8")
    except OSError:
        return False
    # No marker pre-check: _findings_array owns that decision. Checking it in both
    # places made this line unreachable, which mutation testing surfaced immediately.
    items = _findings_array(text)
    return items is not None and (not items or bool(parse_findings(report)))


def findings_unreadable(report: Path) -> bool:
    """The report opens a findings block that cannot be read: its findings are lost, not none."""
    return (bool(FINDINGS_MARKER_RE.search(report.read_text(encoding="utf-8")))
            and not has_findings_block(report))


def _findings_array(text: str, marker_re: re.Pattern = FINDINGS_MARKER_RE) -> list | None:
    """The parsed JSON array between the LAST marker and the next block's, or None if there is
    not one. Bounded, so a findings block with no array never reads the claims as findings.

    ONE scanner, used by has_findings_block, parse_findings and parse_claims. They each had a
    copy until 2026-09-06; the duplicate marker check made one of them unreachable and
    mutation testing found it the same hour it was written.

    Deliberately flat: the earlier version carried separate `start < 0` and
    `end is None` exits that BOTH fell through to the same None, so each was an
    equivalent mutant -- a branch that could be deleted with no observable change.
    Returning from inside the scan removes them.
    """
    marker = None
    for marker in marker_re.finditer(text):
        pass
    if marker is None:
        return None
    tail = CLAIMS_MARKER_RE.split(FINDINGS_MARKER_RE.split(text[marker.end():])[0])[0]
    # json.raw_decode instead of counting brackets by hand. The hand-rolled scanner
    # had no idea what a JSON string was, so an UNBALANCED bracket inside any string
    # ("the trailing ] is unmatched") closed the array early, json.loads failed on the
    # truncated slice, and the whole block was lost -- silently, because the run then
    # recorded verified=False and looked like a failed review rather than a lost one.
    # A balanced pair such as list[0] survived, which is why it never fired in practice.
    # Found by cross-model review of spec v3 (F6, 2026-09-07).
    #
    # DELIBERATELY the first "[" only, not a scan of every candidate. Trying later
    # brackets would let "[[{...}]" -- an unclosed outer array -- succeed by parsing the
    # INNER one, which is the fail-open that
    # test_an_unclosed_or_absent_array_is_not_a_verified_report exists to prevent. A
    # bracket in prose ahead of the array therefore still defeats the parse; that is a
    # narrower and rarer failure than silently accepting a malformed block, and both
    # models emit the array immediately after the marker.
    at = tail.find("[")
    if at < 0:
        return None
    try:
        # Starting AT the "[", raw_decode returns a list or raises -- so there is no
        # isinstance(list) check here. The old scanner carried one; with raw_decode it
        # is unreachable, and a mutation that deleted it survived the whole suite.
        # Removed rather than allowlisted: an unreachable guard reads as protection
        # that is not there.
        items, _end = json.JSONDecoder().raw_decode(tail, at)
    except ValueError:
        return None
    return items


def parse_findings(report: Path, ask_class: bool = False) -> list[dict]:
    """Pull the machine-readable block. Prose-only findings reach nobody by design.

    ask_class (a design-page review, RULING Q278 a): each finding also records input_class
    (the reviewer's class of input that gets through, or None) and example_only, True when
    no class was named. Anything but non-blank text counts as no class."""
    if not report.is_file():
        return []
    items = _findings_array(report.read_text(encoding="utf-8"))
    if items is None:
        return []
    out = []
    # _findings_array guarantees a list or None, and None returned above, so the
    # old `if isinstance(items, list) else []` guard here was unreachable -- it
    # also made the None check above deletable with the suite green.
    for it in items:
        if isinstance(it, dict) and it.get("summary"):
            loc = it.get("location")
            loc = str(loc).strip() if isinstance(loc, str) and loc.strip() else None
            out.append({"id": str(it.get("id") or f"F{len(out) + 1}"),
                        "severity": str(it.get("severity") or "P2"),
                        # REQUIRED by the prompt, RECORDED as null when absent -- never
                        # a reason to drop the finding. review-findings-protocol.md
                        # demands every finding be verified at path:line, so one without
                        # a location cannot enter the process; but dropping it here
                        # would be silent loss, the defect class this repo has now
                        # shipped twice. Flag, do not discard. Consumers filter on it.
                        # Origin: 1.F12, a hedge about residual risk with no location
                        # and nothing to fix, which cost a full verification pass.
                        "location": loc,
                        "summary": str(it["summary"]),
                        # Unset on purpose. An undispositioned finding is what /standup
                        # keeps surfacing, so a report cannot be quietly filed away.
                        "disposition": None})
            if ask_class:
                cls = it.get("input_class")
                cls = cls.strip() if isinstance(cls, str) else ""
                # 4.F2: example_only measures "class not stated" (a blank input_class),
                # not a judgment that the finding gave an example. The prompt asks a
                # finding about no check to carry the NOT_A_CHECK sentinel; one that omits it
                # is still example_only, because the mark measures only whether a class was stated.
                out[-1].update(input_class=cls or None, example_only=not cls)
    return out


def parse_claims(report: Path, claims: list[str]) -> list[dict]:
    """One {"claim", "text", "verdict", "why"} per claim SENT, in order (item 790dce26925e: a
    round was logged as clean while both reports marked a claim UNPROVEN). `verdict` is None when
    the report gives none this can read. Of two verdicts on one claim the UNPROVEN one is kept."""
    said: dict[str, tuple[str, str]] = {}
    text = report.read_text(encoding="utf-8") if report.is_file() else ""
    for it in _findings_array(text, CLAIMS_MARKER_RE) or []:
        if not isinstance(it, dict):
            continue
        n = str(it.get("claim")).strip()
        verdict = re.sub(r"[\s_-]+", "_", str(it.get("verdict")).strip().upper())
        if verdict in CLAIM_VERDICTS and (n not in said or verdict == "UNPROVEN"):
            said[n] = verdict, str(it.get("why") or "")
    out = []
    for i, claim in enumerate(claims, 1):
        verdict, why = said.get(str(i), (None, ""))
        out.append({"claim": i, "text": claim, "verdict": verdict, "why": why})
    return out


def unproven_findings(claims: list[dict], findings: list[dict]) -> list[dict]:
    """Each UNPROVEN claim as an open P2 finding, id C<n>, so finding_write.py records its
    answer and every reader of open findings shows it. Never a P0, so it blocks no push."""
    taken = {f["id"] for f in findings}
    out = []
    for c in claims:
        if c["verdict"] != "UNPROVEN":
            continue
        fid = f"C{c['claim']}"
        while fid in taken:              # the reviewer used the id for a finding of its own
            fid += "-claim"
        taken.add(fid)
        out.append({"id": fid, "severity": "P2", "location": None,
                    "summary": f"UNPROVEN claim {c['claim']}: {c['text']}"
                               + (f" ({c['why']})" if c["why"] else ""),
                    "disposition": None, "claim": c["claim"]})
    return out


_MODEL_BINARIES = {Path(m.argv[0]).name for m in MODELS.values()}
_REAL_SUBPROCESS_RUN = subprocess.run   # a test that fakes subprocess.run starts nothing
_REAL_APPEND_ROW = gate.append_row      # a test that fakes append_row writes nothing


def refuse_dispatch_inside_tests(argv: list[str]) -> None:
    """Never start a real verifier while pytest is running.

    2026-10-24: a mutation run disabled run()'s missing-image refusal, and the test that
    checks it called the real model, spent API time, and wrote two rows ("target": "t")
    into the REAL ledger, which the gate and /standup read. One interlock at the only
    dispatch point stops every such escape, whichever earlier refusal a mutant removes.
    A test that replaced subprocess.run starts nothing real, so it is not refused.
    """
    if (os.environ.get("PYTEST_CURRENT_TEST") and subprocess.run is _REAL_SUBPROCESS_RUN
            and any(Path(a).name in _MODEL_BINARIES for a in argv)):
        raise SystemExit("codex_verify: refusing to start a real verifier inside a test run; "
                         "stub jailed_argv or run() in the test.")


def _is_linked_worktree(root: Path) -> bool:
    """A linked worktree has a .git FILE; a main checkout has a .git directory."""
    return (Path(root) / ".git").is_file()


def _real_ledger_roots() -> set[Path]:
    """This checkout and, when it is a linked worktree, its main checkout: the two real
    ledgers a test must never write. Read from the .git file, so no git call is needed."""
    # vault_paths.main_checkout is the one locator (11-26 S4); it returns REPO_ROOT itself
    # when this is not a linked worktree, which the set absorbs.
    return {REPO_ROOT.resolve(), Path(vault_paths.main_checkout(REPO_ROOT)).resolve()}


# The fields of a finding that no disposition changes. A review row's identity is its
# (report, model, recorded) plus these, in order, for every finding: `recorded` has whole
# seconds, so two runs reusing one --report path in one second share the first three
# (Codex findings-durable r1 F2). finding_write matches main's mirror by the same identity.
SIGNATURE_FIELDS = ("id", "severity", "summary", "location")


def findings_signature(row: dict) -> tuple:
    return tuple(tuple(f.get(k) for k in SIGNATURE_FIELDS)
                 for f in (row.get("findings") or []) if isinstance(f, dict))


def row_identity(row: dict) -> tuple:
    """(report, model, recorded, findings signature): what makes two ledger rows one run."""
    return (row.get("report"), row.get("model"), row.get("recorded"), findings_signature(row))


def worktree_runs(repo_root: Path) -> dict:
    """{run number: row_identity} for this checkout's ledger, numbered as finding_write
    numbers runs and as mirror_to_main records worktree_run. A line that does not parse
    keeps its number and maps to no run."""
    from tools import finding_write as _fw
    runs = {}
    for i, line in enumerate(_fw.read_lines(gate.ledger_path(Path(repo_root))), start=1):
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            runs[i] = row_identity(row)
    return runs


def is_mirror_of(row: dict, repo_root: Path, runs: dict) -> bool:
    """Is this main-ledger row the mirror of one of this worktree's own runs?

    The reading side of mirror_to_main's match. row_identity alone cannot tell apart two
    runs with identical content (r2 F1; Codex 11-27 s2d 5.F1, where a distinct main run
    was taken for a mirror and its open P0 dropped). A mirror names its worktree and,
    since Part B amendment 2, its run number there. Anything not shown to be ours is
    another run: the push gate then counts it, so every doubt falls toward a refusal.
    `runs` is worktree_runs(repo_root)."""
    wt = row.get("worktree")
    if not isinstance(wt, str) or not wt:
        return False
    try:
        if Path(wt).resolve() != Path(repo_root).resolve():
            return False
    except (OSError, ValueError, RuntimeError):
        return False
    ident = row_identity(row)
    run = row.get("worktree_run")
    if run is None:                   # mirrored before worktree_run existed
        return ident in runs.values()
    if not isinstance(run, int) or isinstance(run, bool):
        return False                  # a malformed number names no run of ours
    return runs.get(run) == ident


def mirror_to_main(repo_root: Path, report: Path, row: dict,
                   worktree_run: int | None = None) -> bool | None:
    """Copy a worktree review's evidence into the main checkout. None: not a worktree.

    WHY (2026-11-09). A review run from a linked worktree wrote its report and ledger row
    only into that worktree's gitignored files, and the Codex sandbox cannot write the
    main checkout. Removing the worktree after merge deleted the only copy (lost:
    question-queue-1106's Codex and Grok reports and rows). The worktree copies stay as
    they are, because the push gate reads them; this adds the report, under the same
    relative path, and the row, plus a "worktree" field, to the main checkout. Runs in
    this process after the verifier exits, so the jail is not involved.

    A row's identity is row_identity(): the same run mirrored twice is appended once,
    while two runs reusing one --report path, even in one second, are both kept.
    Never raises: a review that verified is not failed by its copy. False means the copy
    did not happen, with the reason on stderr.
    """
    root = Path(repo_root).resolve()
    if not _is_linked_worktree(root):
        return None
    try:
        main = _main_checkout(root)
        if main is None:
            return None
        main = main.resolve()
        # Inside pytest, a real checkout gets NEITHER the copy NOR the row, whether or not
        # append_row is stubbed (Grok 4.F3, 11/09: a stubbed append let the copy through).
        if os.environ.get("PYTEST_CURRENT_TEST") and main in _real_ledger_roots():
            print("codex_verify: not mirroring into a real ledger inside a test run; "
                  "use a tmp main checkout.", file=sys.stderr)
            return False
        key = row_identity(row)
        mirror = {**row, "worktree": str(root)}
        if worktree_run is not None:
            mirror["worktree_run"] = worktree_run

        def _same_run(r: dict) -> bool:
            # The position tells apart two runs whose content is identical (r2 F1).
            return (row_identity(r) == key and r.get("worktree_run") == worktree_run
                    and bool(r.get("worktree")) and Path(r["worktree"]).resolve() == root)
        # One lock around the duplicate check, the copy and the append (Codex 3.F2), and
        # the check FIRST, so a row main already holds never overwrites main's report with
        # older bytes (Codex 3.F1). append_row takes the same lock; it is reentrant.
        with gate.inbox_lock.file_lock(gate.ledger_path(main)):
            if any(_same_run(r) for r in gate.read_ledger(main)):
                return True
            src = Path(report).resolve()
            if src.is_file() and src.is_relative_to(root):
                dest = main / src.relative_to(root)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dest)
            gate.append_row(main, mirror)
        return True
    except Exception as e:      # the review stands; only its copy is missing
        print(f"codex_verify: warning: could not mirror the review to the main checkout: "
              f"{e}", file=sys.stderr)
        return False


_TREE_RE = re.compile(r"^[0-9a-f]{40}([0-9a-f]{24})?$")


def reviewed_tree(repo_root: Path) -> str | None:
    """The tree of what the reviewer can read: tracked files AS THEY ARE ON DISK.

    Equal to HEAD^{tree} on a clean checkout. On a dirty one it is the tree of the
    uncommitted content (`git stash create` builds that commit without touching any ref,
    the index or the working tree), so a review of uncommitted edits matches only a push
    that commits exactly those edits. Recording HEAD^{tree} there would let a review of
    one content clear a push of another. Untracked files are not in it; they are not in
    any pushed tree either.

    None when it cannot be read. The caller records None, never omits the key: a row with
    no `tree` is legacy and keeps the time rule, which a new row must not inherit by
    failing to read git.
    """
    def git(*a: str) -> str | None:
        try:
            p = subprocess.run(["git", *a], capture_output=True, text=True,
                               cwd=str(repo_root), timeout=60)
        except (subprocess.SubprocessError, OSError):
            return None
        if getattr(p, "returncode", 1) != 0 or not isinstance(p.stdout, str):
            return None
        return p.stdout.strip()

    stash = git("stash", "create")
    if stash is None:
        return None
    tree = git("rev-parse", "--verify", "--quiet", f"{stash or 'HEAD'}^{{tree}}")
    return tree if tree and _TREE_RE.match(tree) else None


_BRANCH_RE = re.compile(r"^[^\s~^:?*\[\\]+$")


def reviewed_branch(repo_root: Path) -> str | None:
    """The branch checked out in the run's cwd, recorded on the row (ready-by-morning C2,
    2026-12-04): land_branch.py counts a branch's review rounds as the distinct `tree` values
    among rows carrying its name, and refuses a fourth.

    None on a detached HEAD (`--abbrev-ref` prints "HEAD"), outside a repo, or when git
    fails: a guessed name would add rounds to a branch that never ran them. The caller
    records None, never omits the key, so a new row is told apart from a pre-C2 one."""
    try:
        p = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True,
                           text=True, cwd=str(repo_root), timeout=60)
    except (subprocess.SubprocessError, OSError):
        return None
    if getattr(p, "returncode", 1) != 0 or not isinstance(p.stdout, str):
        return None
    name = p.stdout.strip()
    return name if name != "HEAD" and _BRANCH_RE.match(name) else None


def reviewed_head(repo_root: Path) -> str | None:
    """The commit checked out in the run's cwd, recorded on the row (round-cap-1220) so
    review_rounds can tell the work's lineage from landed work. None when git fails."""
    try:
        p = subprocess.run(["git", "rev-parse", "--verify", "--quiet", "HEAD"],
                           capture_output=True, text=True, cwd=str(repo_root), timeout=60)
    except (subprocess.SubprocessError, OSError):
        return None
    head = p.stdout.strip() if p.returncode == 0 and isinstance(p.stdout, str) else ""
    return head if re.fullmatch(r"[0-9a-f]{40}", head) else None


ROUND_CAP_RC = 7
SWARM_ENDED_RC = 8


def refuse_past_round_cap(repo_root: Path, paths: list[str] | None = None,
                          brief: dict | None = None) -> str:
    """A refusal, before anything is sent, when reviewing what is on disk now would be a
    review round past REVIEW_ROUND_CAP for this work (tools/review_rounds.py: counted by
    lineage and patch-id, so a new branch name does not reset it), and no owner grant names
    this branch at HEAD; or when it would be the branch's first round with no passing sweep
    (refuse_without_sweep), or any round of a tree with no clean private-text audit
    (refuse_without_audit). A `brief` (framed_brief) is counted by its path instead, and also as
    branch work when `paths` are reviewed with it. Brief 122026 S2: 12 of 31 code branches ran past the cap while only
    landing refused (output/swarm-121326/audit/REPORT.md:35)."""
    try:
        main = _main_checkout(repo_root)
    except RuntimeError:
        main = None
    ledgers = [gate.ledger_path(repo_root)] + ([gate.ledger_path(main)] if main else [])
    if brief:
        res = review_rounds.brief_cap_check(ledgers, main or repo_root, brief["paths"],
                                            brief["sha"])
        if not res["ok"]:
            return "codex_verify: BLOCKED, " + res["problem"]
        if not paths:
            return ""
    tree = reviewed_tree(repo_root)
    head = reviewed_head(repo_root)
    res = review_rounds.cap_check(ledgers, repo_root, main or repo_root,
                                  reviewed_branch(repo_root), head, tree)
    if not res["ok"]:
        return "codex_verify: BLOCKED, " + res["problem"]
    first = not set(res["trees"]) - {tree}
    return ((refuse_without_sweep(repo_root, head, tree) if first else "")
            or refuse_without_audit(repo_root, paths or [], tree))


# ---------------------------------------------------------------- the brief under review
BRIEF_GLOBS = ("output/swarm-*/*.md", "output/overnight-*/*.md")


def framed_brief(repo_root: Path, target: str) -> tuple[dict | None, str]:
    """(the brief key for the row, refusal). (None, "") when `target` carries no brief frame.

    launch_swarm's printed command inlines the brief's text and names no path, so the path is
    found here: every brief file whose text, as launch_swarm matches it, is the framed text. A
    framed text no file holds is refused: launch_swarm could not match the review either."""
    import launch_swarm as ls     # the frame and the text match, one definition
    texts = ls.framed_briefs({"target": target})
    if not texts:
        return None, ""
    base = Path(vault_paths.main_checkout(repo_root))
    paths = sorted(str(f.relative_to(base)) for g in BRIEF_GLOBS for f in base.glob(g)
                   if ls.review_text(f.read_text(encoding="utf-8", errors="replace")) == texts[0])
    if not paths:
        return None, ("codex_verify: BLOCKED, nothing sent: the text between ===BRIEF START=== "
                      f"and ===BRIEF END=== equals no file under {' or '.join(BRIEF_GLOBS)} in "
                      f"{base}. Save the brief, then run the review command again.")
    return {"paths": paths, "sha": hashlib.sha256(texts[0].encode("utf-8")).hexdigest()}, ""


# ---------------------------------------------------------------- the sweep before round 1
# feedback_run_the_repo_wide_checks_before_review_round_one: a repo-wide test that first fails
# after round 1 costs a fix commit and a fresh round (4 fires). `--sweep` runs those tests and
# writes a row; round 1 of a branch is refused without a passing row for its tree.
# Its own file, never the review ledger: review_rounds counts any row there that has a tree.
SWEEP_LEDGER = ".cross-model-ledger-sweep.jsonl"     # gitignored by .cross-model-ledger*
SWEEP_RC = 9
SWEEP_TIMEOUT = 3600
SWEEP_JOBS = 2
# The quick group: repo-wide files a recorded sweep timed at no more than the first number of
# seconds, shortest first, while the group's expected run time stays within the second.
QUICK_FILE_SECONDS = 20
QUICK_GROUP_SECONDS = 240
SWEEP_COMMAND = "PYTHONIOENCODING=utf-8 python3 tools/codex_verify.py --sweep"
# A test is repo-wide when it lists the repo's own files: through git, through _repo_tools, or
# by globbing for code files anywhere but tmp_path. The names catch the parity and
# single-source tests that open two fixed files instead.
REPO_WIDE_RE = re.compile(
    r"""ls-files|_repo_tools|(?<!tmp_path)\.r?glob\(\s*f?["'][^"'\n]*(?:\.py|SKILL\.md|\.js|\.sh|\.plist)["']""")
REPO_WIDE_NAME_RE = re.compile(r"single_source|parity|coverage|documented|registry")


def sweep_ledger(repo_root: Path) -> Path:
    """One file for every worktree, in the main checkout."""
    return Path(vault_paths.main_checkout(repo_root)) / "tools" / SWEEP_LEDGER


def _sweep_rows(repo_root: Path) -> list[dict]:
    """The rows of the sweep ledger, oldest first. A line that is no JSON object is skipped."""
    path, rows = sweep_ledger(repo_root), []
    for line in path.read_text(encoding="utf-8").splitlines() if path.is_file() else []:
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(r, dict):
            rows.append(r)
    return rows


def unlanded(repo_root: Path, head: str | None) -> bool:
    """`head` holds a commit local main does not. False when git cannot say: with no main
    branch there is no branch work to sweep."""
    p = _git(repo_root, "rev-list", "--max-count=1", head, "^main") if head else None
    return bool(p and p.returncode == 0 and p.stdout.strip())


def _names_module(stems: set[str], or_file: bool = False) -> re.Pattern | None:
    """Matches a text that imports one of the modules `stems` (or, with `or_file`, names its
    file), as whole names. None for no stems."""
    if not stems:
        return None
    any_of = "|".join(re.escape(s) for s in sorted(stems))
    return re.compile(rf"^\s*(?:from|import)\b.*\b(?:{any_of})\b"
                      + (rf"|\b(?:{any_of})\.py\b" if or_file else ""), re.M)


def _reached_by_changed_tests(changed: list[str], texts: dict[str, str]) -> set[str]:
    """The files of `texts` (every .py under tests/, by repo path) that a changed one can break:
    those that import it, directly or through others, and every test file under the folder of a
    conftest.py that is changed or reached."""
    reached: set[str] = set()
    todo = {c for c in changed if c.startswith("tests/") and c.endswith(".py")}
    while todo:
        reached |= todo
        names = _names_module({Path(f).stem for f in todo} - {"conftest"})
        folders = tuple(f"{Path(f).parent.as_posix()}/" for f in todo if Path(f).name == "conftest.py")
        todo = {f for f, text in texts.items() if f not in reached
                and ((f.startswith(folders) and Path(f).match("test_*.py"))
                     or (names and names.search(text)))}
    return reached


def repo_wide(rel: str, text: str) -> bool:
    return bool(REPO_WIDE_NAME_RE.search(Path(rel).name) or REPO_WIDE_RE.search(text))


def sweep_tests(repo_root: Path) -> list[str]:
    """The test files `--sweep` runs: repo-wide ones, ones the branch changed, ones that name a
    changed tools module (an import, or its file name), and ones a changed file under tests/
    reaches (_reached_by_changed_tests)."""
    p = _git(repo_root, "diff", "--name-only", "main...HEAD")
    if p is None or p.returncode != 0:
        raise SystemExit("codex_verify --sweep: cannot list the branch's changes against main")
    changed = p.stdout.splitlines()
    names = _names_module({Path(c).stem for c in changed
                           if c.startswith("tools/") and c.endswith(".py")}, or_file=True)
    texts = {f.relative_to(repo_root).as_posix(): f.read_text(encoding="utf-8", errors="replace")
             for f in sorted((repo_root / "tests").rglob("*.py"))}
    reached = _reached_by_changed_tests(changed, texts)
    return [rel for rel, text in texts.items() if Path(rel).match("test_*.py")
            and (rel in reached or repo_wide(rel, text) or (names and names.search(text)))]


def sweep_seconds(repo_root: Path) -> dict[str, float]:
    """Seconds per test file, from the newest sweep row that timed it."""
    out = {}
    for row in _sweep_rows(repo_root):
        seconds = row.get("seconds")
        for f, t in seconds.items() if isinstance(seconds, dict) else ():
            if isinstance(t, (int, float)) and not isinstance(t, bool) and t >= 0:
                out[f] = t
    return out


def sweep_groups(repo_root: Path, tests: list[str], seconds: dict[str, float],
                 jobs: int = SWEEP_JOBS) -> tuple[list[str], list[str]]:
    """(quick, rest). quick: repo-wide files with a known short time (QUICK_*). A file with no
    time is never quick. rest: the other repo-wide files, then the selected ones. Each part
    keeps the order it was given."""
    wide = [t for t in tests
            if repo_wide(t, (repo_root / t).read_text(encoding="utf-8", errors="replace"))]
    quick, total = set(), 0.0
    for t in sorted((t for t in wide if t in seconds), key=lambda t: (seconds[t], t)):
        total += seconds[t]
        if seconds[t] > QUICK_FILE_SECONDS or total > QUICK_GROUP_SECONDS * jobs:
            break
        quick.add(t)
    return ([t for t in wide if t in quick],
            [t for t in wide if t not in quick] + [t for t in tests if t not in set(wide)])


def sweep_shards(repo_root: Path, tests: list[str], jobs: int = SWEEP_JOBS,
                 seconds: dict[str, float] | None = None) -> list[list[str]]:
    """`tests` split over at most `jobs` lists, heaviest file first onto the lightest list. The
    weight is the file's recorded time, or the mean of the recorded ones for a file without a
    time; with no time at all it is the file's size. Each list keeps the order it was given,
    because a test file can leave sys.path changed for the ones after it."""
    known = [seconds[t] for t in tests if t in seconds] if seconds else []
    weight = ({t: seconds.get(t, sum(known) / len(known)) for t in tests} if known
              else {t: (repo_root / t).stat().st_size for t in tests})
    shards = [[0, []] for _ in range(min(jobs, len(tests)))]
    for t in sorted(tests, key=lambda t: (-weight[t], t)):
        lightest = min(shards, key=lambda s: s[0])
        lightest[0] += weight[t]
        lightest[1].append(t)
    return [[t for t in tests if t in s[1]] for s in shards]


def _end_group(proc: subprocess.Popen) -> None:
    """End a pytest that still runs, and the processes it started (it leads its own group).
    Not reached: a process that a test moved into a session of its own."""
    if proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            proc.kill()
        proc.wait()


@contextlib.contextmanager
def _ended_by_signal():
    """TERM and HUP become SystemExit, so a sweep that is ended ends its pytest groups too:
    they no longer share its process group."""
    def leave(signum, _frame):
        raise SystemExit(128 + signum)
    before = {s: signal.signal(s, leave) for s in (signal.SIGTERM, signal.SIGHUP)}
    try:
        yield
    finally:
        for s, handler in before.items():
            signal.signal(s, handler)


def _run_group(repo_root: Path, shards: list[list[str]], folder: Path, stop: bool,
               deadline: float) -> list[int | None]:
    """One pytest per shard, all at once, each from an argv list; its report is
    folder/<i>.xml. Returns the exit codes: None for a process ended here, at the deadline or
    (`stop`) because another one failed. 5, no test collected, counts as 0: a file skipped at
    import gives it when it is alone, and sweep_passed asks for a result of every file."""
    import suite_record as sr
    folder.mkdir()
    procs: list[subprocess.Popen] = []
    ended: set[int] = set()
    with _ended_by_signal():
        try:
            for i, shard in enumerate(shards):
                with open(folder / f"{i}.log", "wb") as log:
                    procs.append(subprocess.Popen(
                        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                         f"--junitxml={folder / f'{i}.xml'}", *(["-x"] if stop else []), *shard],
                        cwd=str(repo_root), env=sr.child_env(), stdout=log,
                        stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                        start_new_session=True))
            while any(p.poll() is None for p in procs):
                if (time.monotonic() > deadline
                        or (stop and any(p.poll() not in (None, 0, 5) for p in procs))):
                    ended = {i for i, p in enumerate(procs) if p.poll() is None}
                    break
                time.sleep(0.1)
        finally:
            for p in procs:
                _end_group(p)
    return [None if i in ended else 0 if p.returncode == 5 else p.returncode
            for i, p in enumerate(procs)]


def _file_seconds(report: Path, tests: list[str]) -> dict[str, float]:
    """Seconds per file of `tests` that has a result in this JUnit report."""
    try:
        cases = list(ET.parse(report).getroot().iter("testcase"))
    except (OSError, ET.ParseError):
        return {}
    out: dict[str, float] = {}
    by_module = {t[:-3].replace("/", "."): t for t in tests}
    for case in cases:
        name = case.get("classname") or case.get("name") or ""    # no class: skipped at import
        while name and name not in by_module:       # drop test classes: pkg.test_x.TestY
            name = name.rpartition(".")[0]
        if name:
            f = by_module[name]
            out[f] = out.get(f, 0.0) + float(case.get("time") or 0)
    return out


def _sweep_pytest(repo_root: Path, tests: list[str]) -> dict:
    """pytest on `tests`, SWEEP_JOBS processes at once: the quick group to its end, then the
    rest up to its first failure (sweep_groups). A failure in the quick group skips the rest.

    rc: 0 only when every process of both groups exited 0. counts: the sum of the JUnit reports
    (suite_record's reader); None when a report is missing although nothing was stopped.
    stopped: the group a failure or the time limit ended, else None. not_run: the files without
    a result (a skip is one); the later tests of a failing file in the rest did not run either.
    seconds: per file, without the files that have a failing test (their time may be partial)."""
    import suite_record as sr
    known = sweep_seconds(repo_root)
    deadline = time.monotonic() + SWEEP_TIMEOUT
    rcs, reports, failing, seconds, stopped = [], [], [], {}, None
    with tempfile.TemporaryDirectory(prefix="sweep-") as d:
        for name, group in zip(("quick", "rest"), sweep_groups(repo_root, tests, known)):
            if not group:
                continue
            print(f"codex_verify --sweep: {name} group, {len(group)} of {len(tests)} test files",
                  file=sys.stderr, flush=True)
            shards = sweep_shards(repo_root, group, seconds=known)
            rcs += _run_group(repo_root, shards, Path(d) / name, name == "rest", deadline)
            done = [Path(d) / name / f"{i}.xml" for i in range(len(shards))]
            reports += done
            for x in done:
                failing += sr.junit_cases(x)["failing"]
                seconds.update(_file_seconds(x, group))
            if any(rc != 0 for rc in rcs):
                stopped = name
                print(f"codex_verify --sweep: stopped in the {name} group; failing: "
                      f"{', '.join(failing) or 'no test named, see rc'}", file=sys.stderr, flush=True)
                break
        counts = [c for c in map(sr.parse_junit, reports) if c]
    bad = {f for f in seconds for x in failing for m in [f[:-3].replace("/", ".")]
           if x.startswith((m + "::", m + ".")) or x == "::" + m}       # the last: at import
    return {"rc": next((r for r in rcs if r != 0), 0) if rcs else None,
            "counts": {k: sum(c[k] for c in counts) for k in counts[0]}
            if counts and (stopped or len(counts) == len(reports)) else None,
            "failing": failing, "stopped": stopped,
            "not_run": [t for t in tests if t not in seconds],
            "seconds": {f: round(t, 1) for f, t in seconds.items() if f not in bad}}


def _sweep_preview(repo_root: Path, branch: str) -> dict:
    """land_branch.py --json on the branch. Its refusals are recorded, not judged: missing
    reviews, suite and audit rows are expected before round 1."""
    p = subprocess.run([sys.executable, str(repo_root / "tools" / "land_branch.py"), "--json",
                        "--repo-root", str(repo_root), branch], cwd=str(repo_root),
                       capture_output=True, text=True)
    try:
        out = json.loads(p.stdout)
    except json.JSONDecodeError:
        return {"ran": False, "rc": p.returncode, "error": (p.stderr or p.stdout)[-500:]}
    return {"ran": True, "rc": p.returncode, "result": out}


def sweep_passed(row: dict) -> bool:
    t, c = row.get("pytest") or {}, (row.get("pytest") or {}).get("counts") or {}
    return bool(t.get("rc") == 0 and t.get("not_run") == [] and c.get("passed", 0) > 0
                and not c.get("failed") and not c.get("errors")
                and (row.get("preview") or {}).get("ran"))


def run_sweep(repo_root: Path) -> int:
    """Run the sweep on the committed tip and append its row. 0 when it passed, else 1."""
    branch, tree = reviewed_branch(repo_root), reviewed_tree(repo_root)
    st = _git(repo_root, "status", "--porcelain")
    if branch is None or tree is None or st is None or st.returncode != 0 or st.stdout.strip():
        print("codex_verify --sweep: BLOCKED, nothing run: it needs a named branch with every "
              "change committed (git status --short prints nothing)", file=sys.stderr)
        return SWEEP_RC
    ledger = sweep_ledger(repo_root)
    if (os.environ.get("PYTEST_CURRENT_TEST")
            and ledger.parent.parent.resolve() in _real_ledger_roots()):
        raise SystemExit("codex_verify: refusing to write the real sweep ledger inside a test "
                         "run; pass a tmp repo_root.")
    gap = audit_gap(repo_root, tree)
    if gap:
        print(f"codex_verify --sweep: tree {tree[:8]} has not passed the private-text audit: {gap}. "
              "The sweep goes on. A finding of the audit changes the tree, and then this sweep "
              "counts for nothing: /audit-pii on the branch first saves that.",
              file=sys.stderr, flush=True)
    tests = sweep_tests(repo_root)
    # Last before the first test. A run in its baseline phase has changed no file yet, so the
    # clean git status above does not show it (fddd3226bbe5).
    refusal = refuse_under_active_mutation(repo_root, [])
    if refusal:
        print(f"codex_verify --sweep: BLOCKED, nothing run.\n{refusal}", file=sys.stderr)
        return SWEEP_RC
    start = time.monotonic()
    row = {"recorded": datetime.now(timezone.utc).isoformat(timespec="seconds"),   # the start
           "branch": branch, "head": reviewed_head(repo_root), "tests": tests}
    ran = _sweep_pytest(repo_root, tests)
    row["seconds"] = ran.pop("seconds", {})
    row["pytest"] = ran
    row["preview"] = (_sweep_preview(repo_root, branch) if ran["rc"] == 0
                      else {"ran": False, "rc": None, "error": "not run: the tests did not pass"})
    row["duration_s"] = round(time.monotonic() - start, 1)
    # Read again: a tree that moved while the tests ran was not the tree swept.
    row["tree"] = tree if reviewed_tree(repo_root) == tree else None
    row["passed"] = sweep_passed(row) and row["tree"] is not None
    ledger.parent.mkdir(parents=True, exist_ok=True)
    with gate.inbox_lock.file_lock(ledger), ledger.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")
    print(json.dumps({**row, "tests": len(tests), "seconds": len(row["seconds"])}, indent=2))
    return 0 if row["passed"] else 1


def refuse_without_sweep(repo_root: Path, head: str | None, tree: str | None) -> str:
    """A refusal when this would be round 1 of a branch and no passing sweep covers `tree`."""
    if not unlanded(repo_root, head):
        return ""
    if tree and any(r.get("tree") == tree and r.get("passed") is True
                    for r in _sweep_rows(repo_root)):
        return ""
    return ("codex_verify: BLOCKED, nothing sent: round 1 of this branch needs a passing sweep "
            f"of tree {(tree or 'unknown')[:8]} (repo-wide tests, the changed modules' tests, a "
            f"land_branch preview). Commit, then run in this checkout:\n  {SWEEP_COMMAND}")


# ---------------------------------------------------------------- the audit before every round
# BR-PII (codex-verify.md, swarm 122326 S4): the private-text audit was asked for only at
# landing, after the reviews had been sent. The record is audit_pii_record.py's, the one
# land_branch and the push guard read. Every round, not only the first: a fix commit is a new
# tree that nobody audited. After the sweep, in the order of RULING Q364.
def sends_unpublished_code(repo_root: Path, paths: list[str]) -> bool:
    """The reviewer can read tracked files here that are not on main as they stand.

    False outside a git repo, for a review of gitignored files only (reader_review.py on
    output/), and for a checkout of a commit main holds: a clean one, or any when no `paths` are
    reviewed (a plan or frame reviewed from the main checkout, which often has an edit). Main is
    origin's when this clone has it: a commit only local main holds is not public. True whenever
    git cannot say."""
    def rc(*a: str) -> int | None:
        p = _git(repo_root, *a)
        return p.returncode if p is not None else None

    if not review_rounds.in_a_repo(repo_root):
        return False
    if paths and all(rc("check-ignore", "-q", "--", p) == 0 for p in paths):
        return False
    ref = next((r for r in ("origin/main", "main")
                if rc("rev-parse", "--verify", "--quiet", f"{r}^{{commit}}") == 0), None)
    return not (ref and rc("merge-base", "--is-ancestor", "HEAD", ref) == 0
                and (not paths or rc("diff", "--quiet", "HEAD") == 0))


def audit_gap(repo_root: Path, tree: str | None) -> str:
    """Why no clean private-text audit covers `tree`; "" when one does."""
    import audit_pii_record as audit      # it imports this module, so not at module top
    try:
        if tree and audit.has_clean_record(repo_root, tree):
            return ""
    except (audit.LedgerError, OSError, ValueError) as e:
        return f"the audit ledger could not be read ({e})"
    return "no clean audit record covers it"


def refuse_without_audit(repo_root: Path, paths: list[str], tree: str | None) -> str:
    """A refusal when this review would send tracked code whose tree has no clean audit."""
    if not sends_unpublished_code(repo_root, paths):
        return ""
    why = audit_gap(repo_root, tree)
    if not why:
        return ""
    return (f"codex_verify: BLOCKED, nothing sent: tree {(tree or 'unknown')[:8]} has not passed "
            f"the private-text audit: {why}. Commit every change, run /audit-pii on the branch "
            "(its clean verdict writes the record with tools/audit_pii_record.py), then run this "
            "review again. Not covered by this check: a framed brief sent with no --paths, any "
            "review with no --paths from a checkout of a commit on main, and --paths that are "
            "all gitignored files.")


NOT_A_CHECK = "not a check finding"

# RULING Q278 a (owner, 2026-12-17). Security reviews kept finding P0s that were new
# spellings of fixed ones: a finding named one input that got through, the fix refused that
# input, and the next round found the next spelling. So a page review asks for the CLASS of
# input that gets through, and parse_findings marks a finding that gives no class.
PAGE_CLASS_RULES = f"""\
CLASS OF INPUT, NOT ONE EXAMPLE (owner ruling, RULING Q278 a). A check that lists the bad
spellings it has seen lets through the next one, and each round of review then finds a new
spelling of the same defect. So:
1. For every finding about input a check accepts, refuses or misreads, name the CLASS of
   input that gets through: a rule every member meets (for example "any word whose value
   is built at run time", not one string), plus one example member. Put the class in the
   finding object as "input_class": "<the class>". A finding that is not about such input
   sets "input_class": "{NOT_A_CHECK}". A finding with no input_class (class not stated) is recorded
   in the review ledger as example_only, and tools/design_write.py status lists it.
2. Check section 13 (Checks) of the page: every check the fix adds or changes has a row;
   its "covers" names a class, not a list of spellings; a security check's "unrecognized"
   is refuse; and, when it does, the header's adds_check answer is "yes". A page that adds or changes a
   check while adds_check says no is a finding.
3. For each check, ask what it does with input it does not recognize. The only accepted
   answer for a security check is refuse (recognize-or-refuse); a check that passes input
   it cannot read is a finding, whatever examples it does catch."""


def page_prompt(page: Path) -> tuple[str, str]:
    """(page hash, prompt block) for a design page sent with --page. The hash is computed
    HERE from the exact text put in the prompt, never passed by a caller (3124.F1): it is
    validated_write.canonical_hash, the hash design_write's status compares. Refuses a page
    that cannot be read or is not a JSON object, before anything is dispatched."""
    try:
        text = page.read_text(encoding="utf-8")
        data = json.loads(text)
    except (OSError, ValueError) as e:
        raise SystemExit(f"codex_verify: --page {page} cannot be read as JSON ({e})")
    if not isinstance(data, dict):
        raise SystemExit(f"codex_verify: --page {page} is not a JSON object")
    page_hash = vw.canonical_hash(data)
    block = (f"\n\nDESIGN PAGE UNDER REVIEW: {page} (page hash {page_hash}). It is the "
             "whole spec for its fix; review the JSON below, which is exactly what the hash "
             "covers.\n```json\n" + text + "\n```\n\n" + PAGE_CLASS_RULES)
    return page_hash, block


def run(repo_root: Path, target: str, paths: list[str], question: str,
        report: Path, prior: str | None, print_only: bool,
        mode: str = "verify", claims: list[str] | None = None,
        known_errors: str = "", model: str = DEFAULT_MODEL_NAME,
        images: list[Path] | None = None, page: Path | None = None,
        brief: dict | None = None) -> dict:
    spec = MODELS[model]
    # A design page is reviewed by a model that may read output/, where every page lives: a
    # PII-gated model never does (owner ruling 2026-12-16 20:48, 3123.F10).
    if page is not None and spec.pii_gate:
        raise SystemExit(f"codex_verify: {model} does not review a design page (--page): "
                         "pages live under output/ (PII); use codex or fable")
    images = list(images or [])
    for img in images:
        if not img.is_file():
            raise SystemExit(f"--image {img} does not exist")
    # FAILS HERE, BEFORE THE RUN, if this model cannot take an image at all.
    image_argv(model, images)
    # Located BEFORE the prompt is built, so its Read-first line names the copy the jail
    # will open, not a main-checkout file it cannot (RULING Q246 b). Nothing is copied here.
    located = locate_gated_prior(repo_root, prior) if (spec.pii_gate and prior) else None
    prompt_prior = prior
    if located is not None and located[0] != located[1]:
        prompt_prior = str(located[1].relative_to(Path(repo_root).resolve()))
    prompt = build_prompt(repo_root, target, question, report, prompt_prior,
                          mode=mode, paths=paths, claims=claims,
                          known_errors=known_errors)
    prompt = f"{prompt}{image_prompt_block(model, images)}"
    page_before = None
    if page is not None:
        page_before, block = page_prompt(page)
        prompt = f"{prompt}{block}"
    if spec.report_via == "stdout":
        prompt = f"{prompt}\n\n{STDOUT_REPORT_RULES}"
    if print_only:
        print(prompt)
        return {"status": "printed", "report": str(report)}
    gated_prior = None
    if spec.pii_gate:
        # A PII-gated model never reviews output/: that tree holds the deliverables and
        # dossiers that carry the PII the gate exists for. Refused LOUDLY, because a jailed
        # model that cannot open its target still returns a report (Fable r2 F1).
        root_r = Path(repo_root).resolve()
        out_paths = [p for p in paths if (root_r / p).resolve().is_relative_to(root_r / "output")]
        if out_paths:
            raise SystemExit(f"codex_verify: {model} does not review output/ (PII); "
                             f"use codex or fable for {out_paths[:3]}")
        if prior:
            if located is None:
                raise SystemExit(f"codex_verify: a {model} --prior must sit under "
                                 f"{REVIEW_TREE}/; got {prior}")
            prior_source, gated_prior = located
        try:
            tokens = review_pii_tokens(repo_root)
        except RuntimeError as e:
            raise SystemExit(f"codex_verify: {e}")
        words = review_target_words(repo_root)
        prompt, hits = gate_prompt(prompt, tokens, words)
        if hits:
            raise SystemExit(
                f"codex_verify: BLOCKED, nothing sent: the {model} prompt carries {len(hits)} "
                f"PII denylist token(s) or pipeline company word(s) in new text (target, "
                f"claims, questions or new diff lines). Remove them, or review with a model "
                f"that has no pii_gate.")
        if gated_prior is not None:
            try:
                prior_hits = gate_prior(prior_source, tokens, words)
            except RuntimeError as e:
                raise SystemExit(f"codex_verify: BLOCKED, nothing sent: {e}")
            if prior_hits:
                raise SystemExit(
                    f"codex_verify: BLOCKED, nothing sent: the --prior file {prior} carries "
                    f"{len(prior_hits)} PII denylist token(s) or pipeline company word(s), "
                    f"and the {model} jail would let the model read it. Review with a model "
                    f"that has no pii_gate, or drop --prior.")
            # Only a prior that passed the scan is copied; from here on the copy is the
            # prior: read_allow below names it, and the prompt already does. A prior used
            # where it is has source == dest, which copy_gated_prior re-scans and reuses.
            copy_gated_prior(prior_source, gated_prior, tokens, words)

    report.parent.mkdir(parents=True, exist_ok=True)
    # Taken BEFORE the run so a report left behind by an EARLIER run cannot be mistaken
    # for this one's output. Without it, a crashed run re-reads the stale file, records
    # its findings as fresh, and writes a row that licenses the push.
    started = time.time()
    # The model runs inside an OS-level jail. See THE JAIL above: read-only was measured
    # to give full read access to the private trees, so the boundary is seatbelt's.
    # Built before the temp file exists, so a refusal leaves nothing behind.
    try:
        gated = ({"deny_output": True, "read_allow": [gated_prior] if gated_prior else []}
                 if spec.pii_gate else {})
        policy = sandbox_policy(repo_root, extra_writable=[report.parent], **gated)
    except RuntimeError as e:
        raise SystemExit(f"codex_verify: {e}")
    policy_file = Path(tempfile.mkstemp(suffix=".sb", prefix="codex-jail-")[1])
    policy_file.write_text(policy, encoding="utf-8")
    argv = jailed_argv(repo_root, policy_file, model, images=images)
    refuse_dispatch_inside_tests(argv)
    # Read at review time, on both sides of the run. If the tree moved while the model
    # was reading, no single tree was reviewed, and the row records None (covers nothing).
    tree_before = reviewed_tree(repo_root)
    branch = reviewed_branch(repo_root)
    head = reviewed_head(repo_root)
    try:
        if spec.prompt_via == "argv":
            proc = subprocess.run(argv + [prompt], capture_output=True, text=True,
                                  cwd=str(repo_root))
        else:
            proc = subprocess.run(argv, input=prompt, capture_output=True, text=True,
                                  cwd=str(repo_root))
    finally:
        policy_file.unlink(missing_ok=True)
    tree_after = reviewed_tree(repo_root)
    tree = tree_before if tree_before and tree_before == tree_after else None

    # A read-only model cannot write its own report, so we write what it printed. The
    # freshness check downstream is unaffected: the file provably came from THIS run.
    if spec.report_via == "stdout" and proc.stdout.strip():
        report.write_text(proc.stdout, encoding="utf-8")

    # A row is written for EVERY run, including a failed one: the row is the audit
    # trail. But a failed run verified nothing, so it is marked and the gate refuses to
    # be cleared by it. Until 2026-09-06 rc and report_written were recorded here and
    # read by nobody. Found by cross-model review 2026-09-03 (F5).
    report_fresh = report_written_this_run(report, started)
    findings = parse_findings(report, ask_class=page is not None) if report_fresh else []
    # Diverge mode withholds the claims, so none was asked about.
    asked = (parse_claims(report, claims) if report_fresh else
             parse_claims(Path(os.devnull), claims)) if claims and mode != "diverge" else []
    findings += unproven_findings(asked, findings)
    verified = bool(proc.returncode == 0 and report_fresh
                    and has_findings_block(report))
    row = {
        "recorded": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "target": target,
        "report": str(report.relative_to(repo_root)) if report.is_absolute()
                  and str(report).startswith(str(repo_root)) else str(report),
        # What the reviewer was shown. A diverge run is shown no work, so it covers no path.
        "paths": [] if mode == "diverge" else list(paths),
        "findings": findings,
        "waived": False,
        # WHICH model produced this. The gate counts DISTINCT models per path, so an
        # unstamped row would be indistinguishable from a second opinion.
        "model": model,
        # The gate counts INDEPENDENT perspectives. Recorded here rather than looked up
        # there so the gate never has to import this table -- that import would be
        # circular, since this module already imports the gate.
        "family": spec.family,
        # WHAT THE VERIFIER COULD SEE. A text-only pass and a pass that looked at the
        # rendered page are not the same evidence, and a ledger that cannot tell them
        # apart lets the first one clear a gate that needed the second.
        "images": [str(i) for i in images],
        "rc": proc.returncode,
        "report_written": report.is_file(),
        "report_fresh": report_fresh,
        "verified": verified,
        # THE TREE KEY (owner ruling, 2026-11-16): the gate accepts this row for a push whose
        # tip has this exact tree, whatever was committed after. Always present; None
        # means "unknown", which covers nothing (see reviewed_tree).
        "tree": tree,
        # THE BRANCH KEY (ready-by-morning C2, 2026-12-04): what land_branch counts review
        # rounds by. Always present; None (detached or unreadable) is counted for no branch.
        "branch": branch,
        # THE HEAD KEY (round-cap-1220): the commit the tree was read from, so
        # review_rounds counts this round toward the work's lineage and patches.
        "head": head,
    }
    unreadable = bool(proc.returncode == 0 and report_fresh and findings_unreadable(report))
    if unreadable:
        row["findings_unreadable"] = True       # `findings` is empty because none could be read
    if asked:
        row["claims"] = asked       # every verdict; an UNPROVEN one is also a finding, C<n>
    if brief:
        row["brief"] = brief        # THE BRIEF KEY: review_rounds.brief_rounds counts by it
    if page is not None:
        # THE PAGE KEY (3124.F1, 3125.F12): hashed before dispatch and again after the model
        # returns. A page whose JSON VALUE changed or that vanished mid-run was not the page
        # reviewed, so the row records no hash and design_write status counts it for nothing.
        # The hash is of the canonical JSON (the SPEC's page hash), so a change of whitespace
        # or key order alone is not a change (Codex r1 A-F1, Fable r1 A-F4).
        row["page"] = str(Path(page).resolve())
        row["page_hash"] = page_before if vw.file_hash(page) == page_before else None
    # Both real roots (this checkout and, from a linked worktree, its main checkout), and
    # whether or not append_row is stubbed: a stub-only exemption let a mutated guard write
    # the worktree's real ledger on 2026-11-16 (Codex findings-durable r1 F3).
    if (os.environ.get("PYTEST_CURRENT_TEST")
            and Path(repo_root).resolve() in _real_ledger_roots()):
        # The second half of the test interlock: between 2026-09-18 and 10-24 every mutation
        # run of this file let a test write rows into the real ledger (22 of them).
        raise SystemExit("codex_verify: refusing to write the real ledger inside a test run; "
                         "pass a tmp repo_root.")
    # Append and read the row's position under one hold of this ledger's lock (reentrant;
    # append_row takes it too), so a concurrent append cannot shift the number. The position
    # is finding_write's run number: what identifies this run when content cannot (Codex
    # findings-durable r2 F1, Part B amendment 2).
    from tools import finding_write as _fw
    # The first mirror stays inside the same hold (Codex findings-durable r3 F1): released
    # earlier, a `set` on this run could land between the append and the mirror, find no
    # mirror yet, and the mirror would then copy this pre-set row into main as stale. Order is
    # worktree lock, then main lock, the same as finding_write's set/accept, so no deadlock.
    with gate.inbox_lock.file_lock(gate.ledger_path(repo_root)):
        gate.append_row(repo_root, row)
        position = len(_fw.read_lines(_fw.ledger_path(Path(repo_root))))
        mirrored = mirror_to_main(repo_root, report, row, worktree_run=position)
    status = "ok" if verified else (
        "no_report_written" if not report_fresh else
        "findings_unreadable" if unreadable else "run_failed")
    out = {"status": status, "verified": verified,
           "rc": proc.returncode, "report": row["report"],
           "findings": len(findings),
           "open_findings": len([f for f in findings if not f["disposition"]]),
           "unproven_claims": [f"{f['id']}: {f['summary']}" for f in findings if "claim" in f],
           "claims_without_verdict": [c["claim"] for c in asked if c["verdict"] is None],
           # What a log may call clean: no finding, and every claim sent was confirmed.
           "clean": bool(verified and not findings
                         and all(c["verdict"] == "RIGHT" for c in asked)),
           "stderr_tail": proc.stderr[-500:] if proc.returncode else "",
           "mirrored": mirrored}
    if page is not None:
        # Said at once, not only when design_write status is run later (Fable r1 A-F8).
        out["page_hash"] = row["page_hash"]
        if row["page_hash"] is None:
            out["page_note"] = "the page changed while the model ran; this review covers no page"
    return out


def _mutation_run_alive(repo_root: Path) -> bool:
    """True when a mutation run holds this repo's run lock, or when that cannot be told.

    Asks mutation_check's own flock rather than `pgrep -f mutation_check.py`, which also
    matched this process whenever the review named that file in --paths (556.F3).
    """
    try:
        from mutation_check import run_lock_held
    except ImportError:
        return True
    return run_lock_held(repo_root)


def _same_bytes(a: Path, b: Path) -> bool:
    try:
        return a.read_bytes() == b.read_bytes()
    except OSError:
        return False


def refuse_under_active_mutation(repo_root: Path, paths: list[str]) -> str:
    """Return a refusal message when the source under review is mid-mutation, else "".

    WHY THIS EXISTS (2026-09-21). tools/mutation_check.py rewrites its target IN PLACE via
    an AST round-trip. A mutation run was backgrounded and two external verifiers were then
    dispatched at the same file; `git diff` showed 138 insertions / 223 deletions and the
    shebang was gone, so both models were reading a MUTANT. Their review would have come
    back in exactly the register of a real one, citing line numbers that existed, about code
    nobody wrote and nobody would ship.

    tests/conftest.py already refuses to run pytest in this state. Nothing protected the
    cross-model path, which is strictly worse: a poisoned test run goes red and gets
    investigated, while a poisoned REVIEW goes into the ledger as a verification of record
    and the pre-push gate then treats the range as covered.

    The detector is imported, not rebuilt -- tools/conftest_guard.stranded_backups is the
    same function the pytest guard uses, so the two cannot drift.
    """
    try:
        from conftest_guard import source_of, stranded_backups
    except ImportError:
        return ""  # detector unavailable; do not invent a second one
    stranded = stranded_backups(repo_root)
    alive = _mutation_run_alive(repo_root)
    if stranded and not alive:
        # A backup byte-identical to its source with no run alive is left over from a
        # crashed run: the source is not a mutant, so reviewing it is safe. It blocked
        # every dispatch until deleted by hand (3 friction fires, 2026-09-23..09-29).
        stale = [b for b in stranded if _same_bytes(b, source_of(b))]
        for b in stale:
            print(f"codex_verify: note: stale mutation backup ignored (no run alive, "
                  f"identical to its source): {b}", file=sys.stderr)
        stranded = [b for b in stranded if b not in stale]
    if not stranded and not alive:
        return ""
    # Alive with no backup is the baseline phase: a review or sweep started now would read
    # the mutants that come next.
    names = "\n".join(f"    {p}" for p in stranded) or (
        "    (none yet: a mutation run holds its lock and has not changed a file so far)")
    targets = ", ".join(paths) if paths else "(none named)"
    return (
        "REFUSING TO DISPATCH: a mutation run owns the source tree.\n\n"
        f"Backup file(s) present:\n{names}\n\n"
        "The files under review are rewritten in place while mutation_check runs, so a\n"
        "verifier dispatched now reviews a MUTANT and reports on code nobody wrote. The\n"
        "result would be indistinguishable from a real verification and would land in\n"
        "tools/.cross-model-ledger.jsonl as one.\n\n"
        f"Paths this run covers: {targets}\n\n"
        "Wait until the run has ended: mutation_check.run_lock_held(root) is False and\n"
        "conftest_guard.stranded_backups(root) returns []. Then re-dispatch. Do not poll\n"
        "a process-name grep: it matches the polling shell whenever its loop body names the\n"
        "tool, and never exits.\n"
        "Do NOT delete the backup: while a run is in flight it is the only unmutated copy."
    )


# Guard infrastructure: a review of a change here hunts for bypasses, and a bypass hunt
# with no stated bar never converges (2026-10-20/21: ten rounds on one hook, two on the
# next once the bar was written down; ~15 hours for two fixes).
# Which paths are guard infrastructure is decided by the guard hook itself, imported so
# the two cannot drift (a hand-copied pattern here was the third copy: review, 2026-10-21).
# tools/ is already on sys.path: cross_model_gate puts it there on import (line 58).
from check_guard_edit_approval import is_guarded  # noqa: E402


def refuse_guard_review_without_bar(paths, bar: str) -> str:
    """A refusal message when the review covers guard infrastructure and no --bar was
    given, else ''. The bar names the threat model, what counts as a finding, and when
    the review stops."""
    guards = [p for p in (paths or []) if is_guarded(p)]
    if not guards or len(bar.split()) >= 8:     # a sentence, not a placeholder like `x`
        return ""
    return (
        "REFUSING TO DISPATCH: this review covers guard infrastructure ("
        + ", ".join(guards) + ") and no --bar was given (or it is under 8 words).\n\n"
        "A reviewer asked to find bypasses always finds one, so the loop never ends\n"
        "unless the bar is set first. Pass --bar with: the threat model the guard serves\n"
        "(accidental or deliberate), what a finding must show to count, and when the\n"
        "review stops. If the guard's docstring states its contract, quote it.\n"
        "Rule: memory feedback_set_the_bar_before_a_bypass_review.md")


# What each review-exception window lets the author family do, by constant name. The
# dates are never typed here: they are read from cross_model_gate's `*_UNTIL` constants.
_EXCEPTION_MEANING = {
    "FABLE_STANDIN_UNTIL": "Fable fills one slot; one family outside the author's is still needed",
    "FABLE_SOLE_UNTIL": "Fable fills every slot; each push it clears goes to the sole ledger",
}


def active_review_exceptions(today: date | None = None) -> str:
    """One clause naming every cross_model_gate `*_UNTIL` window still open today, or "".

    Text only (skills-maintenance SM-25: the /verify banner and the gate disagreed). It is
    appended to the GATE line and feeds no verdict. A new `*_UNTIL` constant is listed
    without a change here; one missing from _EXCEPTION_MEANING points to the gate file."""
    day = today or date.today()
    active = []
    for name in sorted(vars(gate)):
        until = getattr(gate, name)
        if name.endswith("_UNTIL") and isinstance(until, date) and day <= until:
            meaning = _EXCEPTION_MEANING.get(name, "see tools/cross_model_gate.py")
            active.append(f"{name} until {until.isoformat()} ({meaning})")
    return ("\nActive review exceptions: " + "; ".join(active) + ".") if active else ""


def gate_requirement(paths, model: str, today: date | None = None) -> str:
    """What the pre-push gate will demand for these paths, and whether this run counts.

    Printed before dispatch so the reviewer is chosen against the gate, not discovered
    at push time (2026-10-21: two blocked pushes, one from a same-family review, one
    from a tier-3 push cleared by a single outside family). Every GATE line ends with
    the active review exceptions, whichever model runs (SM-25)."""
    tier, triggers, reason = gate.classify(paths or [])
    if tier < 2:    # below tier 2 the gate qualifies a push by its size, not its paths
        return "" if not tier else (
            f"GATE: tier 1 for {', '.join(triggers)}: a push needs 1 model family outside "
            f"{gate.AUTHOR_FAMILY} only if it changes >= {gate.LARGE_CHANGE_LINES} code "
            f"lines or >= {gate.BROAD_CHANGE_FILES} code files."
            + active_review_exceptions(today))
    need = gate.models_required(tier)
    family = MODELS[model].family
    outside = sorted(f"{name}={m.family}" for name, m in MODELS.items()
                     if m.family != gate.AUTHOR_FAMILY)
    # Inside the sole-reviewer window (owner ruling L1 c, 2026-11-29) the gate takes an
    # author-family row for every slot, so this run counts; outside it, it does not.
    counts = ("counts as one" if family != gate.AUTHOR_FAMILY
              else f"counts for every slot until {gate.FABLE_SOLE_UNTIL.isoformat()} "
                   f"(sole-reviewer window)" if gate.fable_sole_active(today)
              else "does NOT count (same family as the author)")
    return (f"GATE: tier {tier} ({reason}) for {', '.join(triggers)}.\n"
            f"Push needs {need} distinct model family(ies) outside {gate.AUTHOR_FAMILY} "
            f"({', '.join(outside)}), each recorded after the newest pushed commit. "
            f"This run ({model}={family}) {counts}."
            + active_review_exceptions(today))


def open_p0_line(repo_root: Path, paths) -> str:
    """One line, printed on every run beside the GATE line: how many P0s still block a
    push of these paths, and that P1/P2 never do.

    WHY (feedback_stop_when_findings_shrink_while_cost_stays_flat, built 2026-10-29). Review
    loops kept running after the last P0 closed because nothing on screen said which
    findings block. The count is the gate's own (cross_model_gate.open_p0_against: open,
    or parked without the user's acceptance), imported so the two cannot disagree.

    From a linked worktree it reads the MAIN checkout's ledger (2026-11-22): that is where
    the gate reads and where finding_write records dispositions, so the worktree's copy
    over-counted (6 open P0s shown, 3 at the gate). A main checkout that cannot be found
    raises in _main_checkout and the line says unknown."""
    try:
        root = Path(repo_root)
        main = _main_checkout(root.resolve()) or root
        n = len(gate.open_p0_against(main, set(paths or [])))
    except Exception as e:  # an unreadable ledger is reported, not shown as 0
        return f"open P0s on these paths: unknown ({type(e).__name__}); P1/P2 do not block the push"
    return f"open P0s on these paths: {n}; P1/P2 do not block the push"


def default_report_path(root: Path, model: str, target: str, now=None, run_id=None) -> Path:
    """output/analysis/<MMDDYY>-<model>-<slug>-<run id>.md.

    The run id (time to the second plus 4 random hex) is what keeps two same-day runs on
    the same target from writing one file; before 2026-10-29 the name was date, model
    and slug only, so a second run overwrote the first report."""
    import uuid
    now = now or datetime.now()
    run_id = run_id or f"{now.strftime('%H%M%S')}{uuid.uuid4().hex[:4]}"
    slug = "".join(c if c.isalnum() else "-" for c in target.lower())[:40]
    slug = "-".join(p for p in slug.split("-") if p)
    return root / "output" / "analysis" / f"{now.strftime('%m%d%y')}-{model}-{slug}-{run_id}.md"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--target", help="what Codex should verify (required, except with --sweep)")
    ap.add_argument("--sweep", action="store_true",
                    help="run the repo-wide tests, the changed modules' tests and a land_branch "
                         "preview on the committed tip, and record them; round 1 of a branch is "
                         "refused without a passing record. Stops early when a test fails, and "
                         "says first when the tip has no clean private-text audit. Sends nothing "
                         "to a model")
    ap.add_argument("--paths", nargs="*", default=[],
                    help="repo paths this verification covers; the gate matches on these")
    ap.add_argument("--question", default="", help="specific questions to press on")
    ap.add_argument("--prior", default=None, help="a previous Codex report to check against")
    ap.add_argument("--report", default=None,
                    help="where Codex writes (default: dated, with a unique run id)")
    ap.add_argument("--repo-root", default=str(REPO_ROOT))
    ap.add_argument("--model", default=DEFAULT_MODEL_NAME, choices=sorted(MODELS),
                    help="which verifier to dispatch")
    ap.add_argument("--print-only", action="store_true",
                    help="emit the assembled prompt and exit without calling Codex")
    ap.add_argument("--mode", choices=("verify", "diverge"), default="verify",
                    help="verify: check THIS work, diff and claims attached. "
                         "diverge: an independent answer to the same goal, with the "
                         "artifact deliberately withheld (anti-anchoring)")
    ap.add_argument("--claim", action="append", dest="claims", default=[],
                    metavar="CLAIM",
                    help="a claim to check; repeatable. Numbered in the prompt")
    ap.add_argument("--image", action="append", dest="images", default=[],
                    metavar="PNG",
                    help="a rendered page to attach; repeatable. Required whenever the "
                         "work under review is something a reader LOOKS at: a text-only "
                         "review of a rendered page is a review of the source, not the "
                         "page. Fails loudly on a model that cannot accept one")
    ap.add_argument("--known-errors", default="",
                    help="mistakes already made on this work, so it can say which "
                         "conclusions rest on contaminated evidence")
    ap.add_argument("--page", default=None,
                    help="a design page JSON (DESIGN-<page id>.json) under review. Hashed "
                         "before dispatch and after the run; the row records the hash only "
                         "when both match, and design_write status reads it")
    ap.add_argument("--bar", default="",
                    help="REQUIRED when --paths touch guard infrastructure: the threat "
                         "model, what counts as a finding, and when the review stops")
    args = ap.parse_args(argv)
    if args.sweep:
        return run_sweep(Path(args.repo_root).resolve())
    if args.target is None:
        ap.error("the following arguments are required: --target")

    refusal = refuse_guard_review_without_bar(args.paths, args.bar)
    if refusal:
        print(refusal, file=sys.stderr)
        return 4
    requirement = gate_requirement(args.paths, args.model)
    if requirement:
        # Beside the GATE line on every run that has one; a path the gate ignores still
        # prints nothing (test_main_prints_nothing_for_a_path_the_gate_ignores).
        print(requirement, file=sys.stderr)
        print(open_p0_line(args.repo_root, args.paths), file=sys.stderr)

    if args.mode == "verify":     # under --print-only too: it previews what would be sent
        refusal = refuse_long_diff(Path(args.repo_root).resolve(), args.paths, args.model)
        if refusal:
            print(refusal, file=sys.stderr)
            return 5

    brief = None
    if not args.print_only:
        skipped = missing_reviewer(args.model)
        if skipped:
            print(skipped)
            return SKIPPED_RC

    # Before anything else: a verifier pointed at a mutated tree reviews fiction.
    if not args.print_only:
        refusal = refuse_under_active_mutation(Path(args.repo_root).resolve(), args.paths)
        if refusal:
            print(refusal, file=sys.stderr)
            return 3
        # A path the diff cannot see would be recorded as reviewed while the reviewer
        # saw nothing of it.
        refusal = (refuse_unknown_paths(Path(args.repo_root).resolve(), args.paths)
                   if args.mode == "verify" else "")
        if refusal:
            print(refusal, file=sys.stderr)
            return 5
        # After the swarm's window end no new review starts (brief 122026 S2, Window line).
        root_ = Path(args.repo_root).resolve()
        refusal = swarm_events.end_refusal(root_, reviewed_branch(root_), "codex_verify")
        if refusal:
            print(refusal, file=sys.stderr)
            return SWARM_ENDED_RC
        brief, refusal = framed_brief(root_, args.target)
        refusal = refusal or refuse_past_round_cap(root_, args.paths, brief)
        if refusal:
            print(refusal, file=sys.stderr)
            return ROUND_CAP_RC

    root = Path(args.repo_root)
    if args.report:
        report = Path(args.report)
    else:
        report = default_report_path(root, args.model, args.target)

    if args.bar.strip():      # after the report name, so the bar never enters the slug
        args.target += ("\n\nBAR (threat model, what counts as a finding, when to stop): "
                        + args.bar.strip())
    out = run(root, args.target, args.paths, args.question, report,
              args.prior, args.print_only, mode=args.mode, claims=args.claims,
              known_errors=args.known_errors, model=args.model,
              images=[Path(i).resolve() for i in args.images],
              page=Path(args.page).resolve() if args.page else None, brief=brief)
    print(json.dumps(out, indent=2))
    return 0 if out.get("status") in ("ok", "printed") else 1


if __name__ == "__main__":
    sys.exit(main())
