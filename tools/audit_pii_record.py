#!/usr/bin/env python3
"""audit_pii_record.py -- the record /audit-pii writes on a CLEAN verdict, and the check
the pre-push guard runs against it.

    record --tip SHA [--files N] [--accept FILE:TOKEN ...] [--keep-public FILE:TOKEN ...]
                                                            append a clean record (refused
                                                            while a kept token is removed
                                                            by another open branch, L78)
    check  --tip SHA                                        exit 0 if the tip's tree has one

A record is keyed to the TREE of the pushed commit (`git rev-parse SHA^{tree}`), not the
commit, so rewording a commit message keeps its record while any content change needs a
new pass. Rows go to the gitignored tools/.audit-pii-ledger.jsonl, one JSON object per line:

    {"kind": "audit", "verdict": "clean", "tree", "tip", "recorded", "files_scanned", "accepted"}
    {"kind": "waiver", "tree", "tip", "reason", "recorded"}     (written by prepush_pii_guard)

Only a "kind": "audit" row with "verdict": "clean" clears a tree. A waiver clears only the
push it was typed for.

LIMIT: Claude writes the record, so it proves the semantic pass RAN to a clean verdict on
that tree. It does not prove the pass was any good. (owner ruling, 2026-11-05.)

FROM A LINKED WORKTREE (2026-11-22, 3 fires in one day): the CLI uses the MAIN checkout's
ledger, the one merge-push's gate reads. `record` writes there and also to the worktree's
copy, which a push from the worktree and land_branch step 5 read; `check` passes only on
main's rows, and a record held only by the worktree's copy fails with code
recorded_only_in_worktree. A linked worktree whose main cannot be found exits 2
(main_checkout_unresolved) and writes nothing. The library functions (read_rows, has_clean_record,
append_waiver) still use the root they are given: land_branch's merge-push preview runs the
guard inside a throwaway worktree whose copy holds rows main does not have yet.

FROM THE MAIN CHECKOUT (2026-11-24, S4b): `record` also appends the row to the copy of every
linked worktree that has a BRANCH checked out at a commit with the recorded tree, because a
push from that worktree reads its own copy. Before this, a record made from main reached only
main, and land_branch's dry run from the worktree refused a branch that had a clean record
(L1, overnight 2026-11-24). Detached worktrees (mutation and suite_record temp trees) are
skipped: rows there outlive the tree that used them. The result names the copies reached.
"""
from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path


LEDGER = Path("tools") / ".audit-pii-ledger.jsonl"


class LedgerError(Exception):
    """The ledger exists but cannot be read. Never read as "no record"."""


def tree_of(root: Path, sha: str) -> str | None:
    """The tree id of commit SHA, or None when SHA is not a commit here."""
    r = subprocess.run(["git", "-C", str(root), "rev-parse", "--verify", "--quiet",
                        f"{sha}^{{commit}}^{{tree}}"], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None


def commit_of(root: Path, sha: str) -> str | None:
    """The full commit id SHA names in `root` (HEAD differs between checkouts)."""
    r = subprocess.run(["git", "-C", str(root), "rev-parse", "--verify", "--quiet",
                        f"{sha}^{{commit}}"], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None


class MainUnresolved(Exception):
    """`root` is a linked worktree whose main checkout cannot be found."""


def resolve_main(root: Path) -> Path:
    """The main checkout's root, or `root` itself when it is one.

    codex_verify._main_checkout is the resolver the review ledger already uses
    (mirror_to_main, finding_write, the open-P0 line), so both ledgers agree on
    "main". It rejects a --separate-git-dir holder (Grok r1 F2) and raises for a linked
    worktree it cannot place (Codex r1 F1). Imported here, not at module top, so the
    push guard that imports this module's library functions does not load it."""
    import codex_verify as cv
    try:
        main = cv._main_checkout(Path(root).resolve())
    except RuntimeError as e:
        raise MainUnresolved(str(e)) from None
    return Path(main) if main else Path(root)


def read_rows(root: Path) -> list[dict]:
    path = root / LEDGER
    if not path.exists():
        return []
    rows = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as e:
            raise LedgerError(f"{LEDGER} line {n} is not JSON ({e.msg})") from None
        if not isinstance(row, dict):
            raise LedgerError(f"{LEDGER} line {n} is not an object")
        rows.append(row)
    return rows


def has_clean_record(root: Path, tree: str) -> bool:
    """A clean record for TREE in this checkout's copy or, from a linked worktree, in the
    main checkout's (S2d, 2026-11-25). The push guard reads the push worktree's copy; a
    record made from main is in main's, so the guard reads both. This replaces the
    write-side copy to every branch worktree (045ca9bc), which only existed so the worktree
    copy would hold main's rows. FAILS CLOSED: a main checkout that cannot be placed, or a
    main ledger that cannot be read, raises LedgerError; a missing main ledger holds no
    record, so it grants nothing."""
    rows = read_rows(root)
    try:
        main = resolve_main(root)         # the same resolver the writer uses (11-26 S4)
    except (MainUnresolved, OSError) as e:
        raise LedgerError(f"the main checkout's {LEDGER} could not be located ({e})") from None
    if main.resolve() != Path(root).resolve():
        rows = rows + read_rows(main)
    return any(r.get("kind") == "audit" and r.get("verdict") == "clean" and r.get("tree") == tree
               for r in rows)


# ---------------------------------------------------------------- L78: KEEP under removal
# Owner-approved 2026-11-29 (swarm 112926b S8): a KEEP verdict cannot rest on "the token is
# already public" while another open branch is removing that token. On 2026-11-28 a section
# added instances of a token with a clean record, while a sibling branch removed it (S5 L14,
# ORG-67 Org mistakes 8). `record` checks every token it is told was kept (--keep-public)
# against the local branches not merged into main: a branch whose diff against main
# removes more instances of the token than it adds is removing it. If this tip also ADDS
# instances against main, the pass is refused and the added lines are listed apart from the
# carried ones. LIMIT: only declared tokens are checked, and only local branches are seen.
# --accept entries are NOT checked (L2 fix unit, 2026-12-02): an accept is an ordinary-word
# verdict ("this word is not the private name"), not a claim that the token is already public,
# so another branch removing the token does not undo it. They still count for
# keep_at_tip_on_main (r9 F2, ORG 23 ruling b).
MAIN_REF = "main"


def _token_re(token: str):
    import re
    return re.compile(rf"(?<!\w){re.escape(token)}(?!\w)", re.IGNORECASE)


def _run_git(root: Path, *args: str) -> tuple[int, str]:
    r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                       errors="replace")
    return r.returncode, r.stdout


def parse_entries(items: list[str]) -> list[tuple[str, str]]:
    """FILE:TOKEN pairs; ValueError names the first malformed one."""
    out = []
    for x in items:
        f, sep, tok = x.rpartition(":")
        if not sep or not f.strip() or not tok.strip():
            raise ValueError(f"{x!r} is not FILE:TOKEN")
        out.append((f.strip(), tok.strip()))
    return out


def _diff_lines(root: Path, rng: str) -> list[tuple[str, str, int, str]]:
    """(sign, path, new-side line number, text) for each added/removed line in `rng`."""
    rc, out = _run_git(root, "diff", "-U0", "--no-color", "--no-ext-diff", rng)
    if rc != 0:
        raise LedgerError(f"git diff {rng} failed")
    rows, path, n = [], None, 0
    for ln in out.splitlines():
        if ln.startswith("+++ "):
            path = ln[6:] if ln.startswith("+++ b/") else None
        elif ln.startswith("--- "):
            continue
        elif ln.startswith("@@"):
            # @@ -a,b +c,d @@: new-side line numbers start at c
            n = int(ln.split("+", 1)[1].split(" ", 1)[0].split(",")[0])
        elif ln.startswith("+"):
            rows.append(("+", path or "", n, ln[1:]))
            n += 1
        elif ln.startswith("-"):
            rows.append(("-", path or "", 0, ln[1:]))
    return rows


PAIR_FLOOR = 0.6     # SequenceMatcher ratio at which an added line counts as an edit


def _net_added(rows, pat) -> list[str]:
    """The `+` lines carrying the token that are NEW, not edits of a removed line that
    carried it (Fable r1 F2: a reflowed line was reported as an addition). Each removed
    line with the token cancels the most similar added line with it IN THE SAME FILE when
    they are at least PAIR_FLOOR similar; what remains is listed. Bounded: one pass per
    removed line."""
    import difflib
    plus = [(p, n, x) for s, p, n, x in rows if s == "+" and pat.search(x)]
    minus = [(p, x) for s, p, _, x in rows if s == "-" and pat.search(x)]
    for mp, mx in minus:
        # Only an edit of the same line cancels it: same file, and at least PAIR_FLOOR
        # similar (Fable r2 F3: a removed line in a.md cancelled a brand-new line in b.md).
        same = [i for i in range(len(plus)) if plus[i][0] == mp]
        if not same:
            continue
        best = max(same, key=lambda i: difflib.SequenceMatcher(None, mx, plus[i][2]).ratio())
        if difflib.SequenceMatcher(None, mx, plus[best][2]).ratio() >= PAIR_FLOOR:
            plus.pop(best)
    return [f"{p}:{n}: {x}" for p, n, x in plus]


def _patch_landed(root: Path, branch: str) -> bool:
    """True only when `branch` has NO merge commits over main, and `git cherry` lists at
    least one non-merge commit and marks every one "-" (already on main as the same patch
    under another sha). A branch rebased and landed as a copy stays "not merged" by ancestry
    forever (infra-c, 2026-11-30: its only commit was on main as 4d5ea3de and it still
    refused records for a day). `git cherry` cannot see merge commits, and a merge's
    resolution can itself remove a token, so any branch holding a merge over main is NOT
    landed: a merge-only branch (empty cherry output; r8 F2) and a landed commit beside a
    sync merge (r9 F1), 2026-12-01. A multi-commit branch landed by squash never matches by
    patch-id and stays counted (fails safe). A failed git call raises, so the removal check
    fails closed."""
    rc, merges = _run_git(root, "rev-list", "--count", "--merges", f"{MAIN_REF}..{branch}")
    if rc != 0 or not merges.strip().isdigit():
        raise LedgerError(f"git rev-list --merges {MAIN_REF}..{branch} failed")
    if int(merges) > 0:
        return False
    rc, out = _run_git(root, "cherry", MAIN_REF, branch)
    if rc != 0:
        raise LedgerError(f"git cherry {MAIN_REF} {branch} failed")
    lines = [ln for ln in out.splitlines() if ln.strip()]
    return bool(lines) and all(ln.startswith("-") for ln in lines)


def _open_branches(root: Path, tip: str) -> list[str]:
    """Local branches not merged into main, not containing `tip` (those are this change),
    and not patch-landed (_patch_landed: every branch holding a merge over main is counted,
    as is any branch with a non-merge commit whose patch is not on main). LIMIT: a partly-landed
    branch is diffed from its old merge-base, so a removal inside its landed commit still
    counts (fails safe: an extra refusal, never a false clean record)."""
    rc, out = _run_git(root, "for-each-ref", "--format=%(refname:short)",
                       f"--no-merged={MAIN_REF}", "refs/heads/")
    if rc != 0:
        raise LedgerError(f"could not list branches not merged into {MAIN_REF}")
    names = []
    for b in out.splitlines():
        if b and _run_git(root, "merge-base", "--is-ancestor", tip, b)[0] != 0 \
                and not _patch_landed(root, b):
            names.append(b)
    return names


def keep_conflicts(root: Path, tip: str, tokens: list[str]) -> list[dict]:
    """One dict per kept token that another open branch removes while this tip adds it."""
    tokens = list(dict.fromkeys(tokens))
    if not tokens:
        return []
    mine = _diff_lines(root, f"{MAIN_REF}...{tip}")
    pats = {t: _token_re(t) for t in tokens}
    added = {t: _net_added(mine, pats[t]) for t in tokens}
    todo = [t for t in tokens if added[t]]
    if not todo:
        return []
    removers = {t: [] for t in todo}
    for b in _open_branches(root, tip):          # bounded: the local branch list
        rows = _diff_lines(root, f"{MAIN_REF}...{b}")
        for t in todo:
            plus = sum(len(pats[t].findall(x)) for s, _, _, x in rows if s == "+")
            minus = sum(len(pats[t].findall(x)) for s, _, _, x in rows if s == "-")
            if minus > plus:
                removers[t].append(b)
    out = []
    for t in todo:
        if not removers[t]:
            continue
        rc, grep = _run_git(root, "grep", "-c", "-i", "-w", "-F", "-e", t, tip, "--")
        total = sum(int(ln.rsplit(":", 1)[1]) for ln in grep.splitlines() if ln) if rc == 0 else 0
        out.append({"token": t, "removed_by": removers[t], "added": added[t],
                    "carried": max(0, total - len(added[t]))})
    return out


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def append_row(root: Path, row: dict) -> None:
    path = root / LEDGER
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def append_waiver(root: Path, tree: str, tip: str, reason: str) -> None:
    append_row(root, {"kind": "waiver", "tree": tree, "tip": tip, "reason": reason,
                      "recorded": _now()})


def _out(payload: dict, code: int) -> int:
    print(json.dumps(payload, ensure_ascii=False))
    return code


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Record or check a clean /audit-pii pass.")
    ap.add_argument("--repo-root", default=".")
    sub = ap.add_subparsers(dest="command", required=True)
    rec = sub.add_parser("record")
    rec.add_argument("--tip", required=True)
    rec.add_argument("--files", type=int, default=None, help="files the pass scanned")
    rec.add_argument("--accept", action="append", default=[],
                     help="an accepted ambiguous entry, FILE:TOKEN (repeatable)")
    rec.add_argument("--keep-public", action="append", default=[],
                     help="a KEEP verdict resting on prior exposure, FILE:TOKEN (repeatable); "
                          "refused while another open branch removes the token (L78)")
    chk = sub.add_parser("check")
    chk.add_argument("--tip", required=True)
    args = ap.parse_args(argv)

    root = Path(args.repo_root)
    tree = tree_of(root, args.tip)
    if tree is None:
        return _out({"status": "error", "code": "not_a_commit",
                     "message": f"{args.tip} is not a commit in {root}"}, 1)
    try:
        main = resolve_main(root)
    except MainUnresolved as e:
        return _out({"status": "error", "code": "main_checkout_unresolved",
                     "message": f"{e}; the push gate reads main's ledger, so run this from "
                                "the main checkout"}, 2)
    in_worktree = main.resolve() != root.resolve()
    ledger = str(main / LEDGER)
    if args.command == "record":
        try:
            keep_public = parse_entries(args.keep_public)
            kept = keep_public + parse_entries(args.accept)
        except ValueError as e:
            return _out({"status": "error", "code": "bad_entry", "message": str(e)}, 2)
        # No main ref (a scratch repo): there is no "not merged into main" to check against,
        # so the check is skipped and the row says so (the real repo always has main).
        # Exit 1 is "no such ref"; any other nonzero exit is a git failure, which fails
        # closed like every other git failure here (r9 F3, 2026-12-01).
        rc_main = _run_git(root, "rev-parse", "--verify", "--quiet", f"refs/heads/{MAIN_REF}")[0]
        if rc_main not in (0, 1):
            return _out({"status": "error", "code": "removal_check_failed",
                         "message": f"git rev-parse --verify refs/heads/{MAIN_REF} exited "
                                    f"{rc_main}; nothing recorded"}, 2)
        has_main = rc_main == 0
        tip_sha = commit_of(root, args.tip)
        try:
            # The removal check reads --keep-public tokens only; an --accept is an
            # ordinary-word verdict, not "already public" (L2 fix unit, 2026-12-02).
            conflicts = (keep_conflicts(root, tip_sha, [t for _, t in keep_public])
                         if has_main else [])
            # At a tip that is main's HEAD or an ancestor of main, main...tip is empty, so
            # the removal check above saw nothing: refuse rather than record it as checked
            # (r9 F2, ORG 23 ruling b, 2026-12-01). Later improvement, parked: diff the tip
            # against its first parent instead.
            on_main = (_run_git(root, "merge-base", "--is-ancestor", tip_sha, MAIN_REF)[0]
                       if has_main and kept else 1)
            if on_main not in (0, 1):
                raise LedgerError(f"git merge-base --is-ancestor {tip_sha} {MAIN_REF} failed")
        except LedgerError as e:
            return _out({"status": "error", "code": "removal_check_failed",
                         "message": f"{e}; nothing recorded"}, 2)
        if not conflicts and on_main == 0:
            return _out({"status": "error", "code": "keep_at_tip_on_main",
                         "message": f"--tip is {MAIN_REF}'s HEAD or an ancestor of {MAIN_REF}, "
                                    f"so no change over {MAIN_REF} exists to check a KEEP or "
                                    "ACCEPT verdict against open branches. Audit from a branch "
                                    f"(its tip not on {MAIN_REF}); nothing recorded"}, 1)
        if conflicts:
            return _out({"status": "error", "code": "keep_under_removal", "conflicts": conflicts,
                         "message": "a KEEP verdict cannot rest on prior exposure while another "
                                    "open branch removes the token: this change ADDS the lines "
                                    "listed under 'added' (the 'carried' instances were already "
                                    "on main). Treat the added lines as REMOVE; nothing "
                                    "recorded"}, 1)
        row = {"kind": "audit", "verdict": "clean", "tree": tree, "tip": args.tip,
               "recorded": _now(), "files_scanned": args.files, "accepted": args.accept,
               "keep_public": args.keep_public,
               "removal_check": ("ran" if has_main else f"not run: no {MAIN_REF} ref")
               if keep_public else "no kept tokens"}
        append_row(main, row)
        if in_worktree:
            # The worktree's copy too: a push run from the worktree, and land_branch
            # step 5's dry run, read it (the hook's root is --show-toplevel) (Grok r1 F1).
            append_row(root, row)
            return _out({"status": "ok", "action": "record", "tree": tree, "tip": args.tip,
                         "ledger": ledger}, 0)
        # From main: a branch worktree's push reads main's copy too (has_clean_record), so
        # nothing is copied into worktrees (S2d; replaces the 045ca9bc reach).
        return _out({"status": "ok", "action": "record", "tree": tree, "tip": args.tip,
                     "ledger": ledger}, 0)
    try:
        ok = has_clean_record(main, tree)
        stranded = not ok and in_worktree and has_clean_record(root, tree)
    except LedgerError as e:
        return _out({"status": "error", "code": "ledger_unreadable", "message": str(e)}, 2)
    if stranded:
        fix = " ".join(shlex.quote(str(a)) for a in (
            "python3", main / "tools" / "audit_pii_record.py", "--repo-root", main,
            "record", "--tip", commit_of(root, args.tip)))
        fix = f"PYTHONIOENCODING=utf-8 {fix}"
        return _out({"status": "ok", "action": "check", "tree": tree, "recorded": False,
                     "code": "recorded_only_in_worktree", "ledger": ledger,
                     "message": "recorded only in this worktree's copy, which merge-push's gate "
                                f"does not read; re-record from the main checkout: {fix}"}, 1)
    return _out({"status": "ok", "action": "check", "tree": tree, "recorded": ok,
                 "ledger": ledger}, 0 if ok else 1)


if __name__ == "__main__":
    sys.exit(main())
