#!/usr/bin/env python3
"""scan_commit_messages.py -- scan the messages of unpushed commits for denylisted names.

WHY (2026-11-28). A commit message ships to the public remote with the push, exactly as a
file does. commit_msg_pii_guard.py checks a message when it is written, but only in a clone
with the commit-msg hook installed, and not for a commit made with --no-verify, a
cherry-pick or rebase pick, or a message written before a token joined the denylist.
/audit-pii read files only, and the standing workaround was a hand `git log` pass; the
owner ruled 2026-11-28: "I don't want to do anything by hand."

What it reads: every commit reachable from --tip (default HEAD) that is not reachable from
--base, or, with no --base, not under refs/remotes/<remote>/ (default origin). Only the
destination remote is subtracted: a commit that reached only some other remote ref (a
private mirror) has not been published to this one, so it is still scanned. --all-remotes
subtracts every remote ref, and only when asked.

It also reads the branch's landing description, output/landing-descriptions/<branch>.md of the
main checkout, when there is one: land_branch.py publishes that text as the merge commit's
message (2026-12-28). The branch is the one --tip names; a detached HEAD has none.

Policy: commit_msg_pii_guard.judge, imported, so a message is judged by the same rule at
commit time and here. BLOCK tier -> exit 2, each hit with its commit sha. The ambiguous and
target-word tiers only warn (exit 0), as at commit time; /audit-pii hands every message to
its semantic pass anyway (--messages-out).

Exit codes: 0 clean (an empty range is 0 when both refs resolve, and says so); 2 a denylist
hit; 1 cannot scan: a missing or empty denylist, a rev that does not resolve, a git error.
Unlike the commit-msg hook, a missing denylist FAILS here: a scan with nothing to match
against is not a pass.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_public_pii as pii  # noqa: E402
import commit_msg_pii_guard as msg_guard  # noqa: E402
import count_report  # noqa: E402
from vault_paths import main_checkout  # noqa: E402

DESC_DIR = "output/landing-descriptions"      # land_branch.DESC_DIR; a test keeps them equal


class ScanError(Exception):
    """The range or the denylist could not be read; the scan did not happen."""


def _git(root: Path, *args: str, stdin: bytes | None = None) -> bytes:
    r = subprocess.run(["git", "-C", str(root), *args], input=stdin, capture_output=True)
    if r.returncode != 0:
        raise ScanError(f"git {' '.join(args)} failed: "
                        f"{r.stderr.decode('utf-8', 'replace').strip()}")
    return r.stdout


def resolve_commit(root: Path, rev: str) -> str:
    """The full sha of `rev` as a commit, or ScanError.

    `--verify` is what keeps a rev that starts with '-' from being acted on: it demands
    exactly one revision and exits 1 otherwise. Executed 2026-11-28 on git 2.53:
    `rev-parse --verify --quiet --all` exits 1 even with no suffix, and "<opt>^{commit}"
    exits 1 for --all, --git-dir=..., --show-toplevel, --symbolic-full-name and -h, with
    or without --end-of-options. The `^{commit}` suffix peels a tag to its commit."""
    try:
        out = _git(root, "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}")
    except ScanError:
        raise ScanError(f"{rev!r} does not resolve to a commit") from None
    return out.decode("ascii").strip()


def range_shas(root: Path, tip: str, base: str | None = None,
               remote: str = "origin", all_remotes: bool = False) -> list[str]:
    """The commits reachable from `tip` that the destination does not have, newest first.

    This is what a push of `tip` would send. A push of another ref, of --all, or of a tag
    sends other commits: run the scan once per pushed ref (--tip). The pre-push hook gets
    the exact refs from git and is the layer that covers every push shape."""
    if base is not None:
        exclusion = [resolve_commit(root, base)]
    elif all_remotes:
        exclusion = ["--remotes"]
    else:
        exclusion = [f"--remotes={remote}"]
    out = _git(root, "rev-list", tip, "--not", *exclusion)
    return out.decode("ascii").split()


def read_messages(root: Path, shas: list[str]) -> list[tuple[str, str]]:
    """(sha, message) per commit, read by object id in one `cat-file --batch` process. The
    raw object is "headers, blank line, message", so no byte inside a message can cut it
    short the way a separator in `git log --format` output could."""
    if not shas:
        return []
    out = _git(root, "cat-file", "--batch", stdin=("\n".join(shas) + "\n").encode())
    messages, pos = [], 0
    for sha in shas:
        nl = out.index(b"\n", pos)
        header = out[pos:nl].split()
        if len(header) != 3 or header[1] != b"commit":
            raise ScanError(f"cat-file returned {out[pos:nl]!r} for {sha}")
        size = int(header[2])
        raw = out[nl + 1:nl + 1 + size]
        pos = nl + 1 + size + 1
        _headers, _sep, body = raw.partition(b"\n\n")
        messages.append((sha, body.decode("utf-8", "replace")))
    return messages


def scan_range(root: Path, tip: str = "HEAD", base: str | None = None,
               remote: str = "origin", all_remotes: bool = False) -> dict:
    """Scan every message in the range. Raises ScanError when the scan cannot happen."""
    if not pii.list_path(root, pii.DENYLIST_REL).is_file():
        raise ScanError(f"no {pii.DENYLIST_REL} for this checkout; run "
                        "PYTHONIOENCODING=utf-8 python3 tools/gen_pii_denylist.py --repo-root .")
    tokens = pii.load_denylist(root)
    if not tokens:
        raise ScanError(f"{pii.DENYLIST_REL} is empty; a scan with no tokens is not a pass")
    tip_sha = resolve_commit(root, tip)
    if base is not None:
        range_text = f"{base}..{tip}"
    elif all_remotes:
        range_text = f"{tip} --not --remotes"
    else:
        range_text = f"{tip} --not --remotes={remote}"
    shas = range_shas(root, tip_sha, base, remote, all_remotes)
    result = {"range": range_text, "tip": tip_sha, "scanned": 0, "hits": [],
              "warned": [], "denylist_tokens": len(tokens), "messages": []}
    for sha, message in read_messages(root, shas):
        result["scanned"] += 1
        judged = msg_guard.judge(root, message)
        if judged["blocked"]:
            result["hits"].append({"sha": sha, "tokens": judged["blocked"]})
        if judged["warned"]:
            result["warned"].append({"sha": sha, "tokens": judged["warned"]})
        result["messages"].append({"sha": sha, "message": message})
    result["clean"] = not result["hits"]
    return result


def branch_of(root: Path, tip: str) -> str | None:
    """The local branch `tip` names, or None (a detached HEAD, a sha, a tag)."""
    ref = _git(root, "rev-parse", "--symbolic-full-name", "--verify", "--quiet",
               "--end-of-options", tip).decode("utf-8", "replace").strip()
    return ref.removeprefix("refs/heads/") if ref.startswith("refs/heads/") else None


def scan_description(root: Path, tip: str, result: dict) -> str:
    """Judge the landing description like a message, adding it to `result`. Returns the line
    that says what was read, so a missing description is visible."""
    result["landing_description"] = None
    branch = branch_of(root, tip)
    if branch is None:
        return f"landing description: none, {tip} is not a branch"
    rel = f"{DESC_DIR}/{branch}.md"
    path = main_checkout(root) / rel
    if not path.is_file():
        return f"landing description: none at {rel}"
    text = path.read_text(encoding="utf-8")
    label = f"landing description {branch}"
    judged = msg_guard.judge(root, text)
    for key, tier in (("hits", "blocked"), ("warned", "warned")):
        if judged[tier]:
            result[key].append({"sha": label, "tokens": judged[tier]})
    result["messages"].append({"sha": label, "message": text})
    result["landing_description"] = rel
    result["clean"] = not result["hits"]
    return f"landing description scanned: {rel}"


def source_name(sha: str) -> str:
    """How a hit's source is named on stderr."""
    return sha if sha.startswith("landing description ") else f"commit {sha[:8]} message"


def messages_out_target(path: str) -> Path:
    """The one path both the refusal and the write use, so the file checked is the file
    written (a `~` the shell left unexpanded used to be checked expanded and written as a
    literal `./~/` directory)."""
    return Path(path).expanduser().absolute()


def messages_out_refusal(path: str) -> str | None:
    """Why `path` must not receive the messages, or None.

    The file holds every unpushed commit message, which is the content this scan exists
    to keep off the public remote. A path inside a git checkout that git does not ignore
    is one `git add -A` from being committed, so it is refused. A path outside any
    checkout (a temp dir) or an ignored one is allowed."""
    target = messages_out_target(path)
    parent = target.parent
    if not parent.is_dir():
        return None              # the write itself fails and is reported as unwritable
    inside = subprocess.run(["git", "-C", str(parent), "rev-parse", "--is-inside-work-tree"],
                            capture_output=True, text=True)
    if inside.returncode != 0 or inside.stdout.strip() != "true":
        return None
    ignored = subprocess.run(["git", "-C", str(parent), "check-ignore", "-q", str(target)],
                             capture_output=True)
    if ignored.returncode == 0:
        return None
    return (f"--messages-out {path} is inside a git checkout and not ignored, so the "
            "messages could be committed; write it to a temp dir, e.g. "
            '"$(mktemp -t audit-pii-messages)"')


def summary_line(result: dict) -> str:
    """The reach line: scope is the range, population every commit in it, all included
    (no commit in the range is skipped), so the count states what it covers."""
    n = result["scanned"]
    scope = f"commit messages scanned, range {result['range']}" + (" (empty)" if n == 0 else "")
    return count_report.format_line(scope, n, n)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--repo-root", default=None)
    ap.add_argument("--tip", default="HEAD")
    ap.add_argument("--base", default=None,
                    help="scan <base>..<tip>; default: commits not under refs/remotes/<remote>/")
    ap.add_argument("--remote", default="origin")
    ap.add_argument("--all-remotes", action="store_true",
                    help="subtract every remote ref (only when asked; see the docstring)")
    ap.add_argument("--messages-out", default=None,
                    help="write each message, under a '--- <sha>' line, for the semantic pass")
    try:
        args = ap.parse_args(argv)
    except SystemExit as exc:
        if exc.code in (0, None):        # --help
            raise
        # argparse exits 2, which this tool reserves for a denylist hit.
        print(json.dumps({"error": "usage error; see the message above", "clean": False}))
        return 1
    root = Path(args.repo_root).resolve() if args.repo_root else pii.repo_root()

    refusal = messages_out_refusal(args.messages_out) if args.messages_out else None
    if refusal:
        print(json.dumps({"error": refusal, "clean": False}, indent=2))
        print(f"BLOCKED: {refusal}", file=sys.stderr)
        return 1

    try:
        result = scan_range(root, args.tip, args.base, args.remote, args.all_remotes)
        description_line = scan_description(root, args.tip, result)
    except (ScanError, ValueError, OSError) as exc:
        print(json.dumps({"error": str(exc), "clean": False}, indent=2))
        print(f"BLOCKED: commit-message scan could not run: {exc}", file=sys.stderr)
        return 1

    report = {k: v for k, v in result.items() if k != "messages"}
    write_error = None
    if args.messages_out:
        try:
            messages_out_target(args.messages_out).write_text(
                "".join(f"--- {m['sha']}\n{m['message']}\n" for m in result["messages"]),
                encoding="utf-8")
        except OSError as exc:
            write_error = f"could not write --messages-out {args.messages_out}: {exc}"
            report["error"] = write_error
            report["clean"] = False
    print(json.dumps(report, indent=2))
    print(summary_line(result), file=sys.stderr)
    print(description_line, file=sys.stderr)
    for w in result["warned"]:
        print(f"{source_name(w['sha'])}: ordinary words that are also a pipeline "
              f"company name, check each: {', '.join(w['tokens'])}", file=sys.stderr)
    if result["hits"]:
        for h in result["hits"]:
            print(f"BLOCKED: {source_name(h['sha'])} names {', '.join(h['tokens'])}",
                  file=sys.stderr)
        return 2
    if write_error:
        # The scan ran, but the semantic pass would get no messages: not a pass.
        print(f"BLOCKED: {write_error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
