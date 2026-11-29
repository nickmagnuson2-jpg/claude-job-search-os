#!/usr/bin/env python3
"""
prepush_pii_guard.py — public-repo pre-push PII gate.

The job-search OS repo is PUBLIC. This is the last automated line before code
leaves the machine: it runs the deterministic denylist scan over the committed
blobs at the pushed sha(s) (read from the pre-push hook's stdin) and BLOCKS the
push if any known real contact / target company / email token is present. It
scans what is actually being pushed — every blob in every pushed commit that the
remote does not already have, not the on-disk working tree and not only each ref's
tip — so a commit that carries PII in history is caught even when a later commit
removed it.
The hook passes the destination remote's NAME as the one argument; only what that
remote already has is excluded (review 322.F1/F3). Binary is judged by content, a NUL
byte anywhere in the blob, and every blob skipped that way is named in the output
(review 322.F2).
When invoked manually (no pre-push stdin) it falls back to a working-tree scan. It exists because the public repo silently diverged and
shipped real names for weeks (see memory project_phase6_history_clean_done /
the 2026-06-15 reconcile); a tip-clean working tree is not enough — every push
must be gated.

Two checks, in order:
  1. Deterministic denylist scan (high precision). Override a confirmed false
     positive with PUSH_PII_OVERRIDE=1. A missing denylist skips only this scan.
  2. The /audit-pii record (Nick, 2026-11-05). Every pushed tip's TREE must have a
     clean record from tools/audit_pii_record.py, written by /audit-pii on a clean
     semantic pass, which catches NEW names the denylist does not carry. Waive one
     push with AUDIT_PII_WAIVE='<reason>' (appended to the audit ledger). An
     unreadable ledger blocks. PUSH_PII_OVERRIDE does not clear this check.
     Limit: Claude writes the record, so it proves the pass ran, not that it was good.
A manual run (no pre-push stdin) scans the working tree and REPORTS whether HEAD's
tree has a record, without blocking on it. Deletion-only pushes pass both checks.

Exit 0 = allow. Exit 1 = a denylist hit, a missing record, or the scan could not
run (block; a guard error fails CLOSED since 2026-10-13).

Wired via .git/hooks/pre-push (fires only for the public claude-job-search-os
remote). Reuses check_public_pii.py's denylist + matcher (single source of truth).
"""
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_public_pii as cp  # noqa: E402
import audit_pii_record as rec  # noqa: E402
import merge_chain  # noqa: E402


ZERO = "0" * 40


class GitReadError(Exception):
    """git could not answer. Never read as "nothing to scan"."""


def _git_bytes(root: Path, *args, stdin: bytes | None = None) -> bytes:
    r = subprocess.run(["git", "-C", str(root), *args], input=stdin, capture_output=True)
    if r.returncode != 0:
        raise GitReadError(f"git {' '.join(args[:2])} exited {r.returncode}: "
                           f"{r.stderr.decode('utf-8', 'replace').strip()[:200]}")
    return r.stdout


def _display(raw: bytes) -> str:
    # For the report only. Content is read by object id (push) or by the raw name
    # (manual), never through this lossy form (review 322.F4).
    return raw.decode("utf-8", "replace")


def _text(data: bytes) -> str | None:
    """None for a binary blob, judged by CONTENT, never by a name (review 322.F2): a blob
    is listed under ONE of its names, so a text blob that also ships as `x.png`, or was
    renamed to it, used to be skipped by its extension. Binary means a NUL byte ANYWHERE.
    git's own test reads the first 8000 bytes only; the shipped sample PDF has its first
    NUL later than that and a target-word run in its stream bytes, so that test would
    block every manual run (measured 2026-11-28, S22). Limit: a text file with a NUL put
    in on purpose is skipped, and is named in the output (_skip_line); deliberate evasion
    is out of scope, because PUSH_PII_OVERRIDE already lets the author skip the scan."""
    if b"\0" in data:
        return None
    return data.decode("utf-8", "replace")


def _skip_line(name: str, size: int) -> str:
    return f"prepush_pii_guard: skipped as binary (NUL byte): {name} ({size} bytes)"


def tracked_paths(root: Path) -> list[bytes]:
    """Every tracked path, as raw bytes. Every tracked file ships, so tracked IS the scope
    (review 311/313). NUL-separated and unstripped (review 316.F3), and kept as bytes so a
    name that is not valid UTF-8 still opens (review 322.F4)."""
    return [raw for raw in _git_bytes(root, "ls-files", "-z").split(b"\0") if raw]


def read_working_copy(root: Path, raw: bytes) -> bytes:
    """What a manual scan reads for one tracked path. A symlink is committed as its
    link text, so that is what is scanned, not the file it points to (review 316.F3).
    A tracked path missing from disk, or a directory (a submodule), raises OSError."""
    path = root / os.fsdecode(raw)  # surrogateescape: undecodable bytes round-trip
    if path.is_symlink():
        return os.fsencode(os.readlink(path))
    return path.read_bytes()


def read_prepush_stdin():
    """Parse the pre-push hook's stdin. Each line is:
        <local ref> <local sha> <remote ref> <remote sha>
    Returns (stdin_present, pairs):
      - stdin_present is False for a manual run (tty or empty pipe) — the caller
        then falls back to a working-tree scan.
      - stdin_present is True when the hook piped ref lines; pairs holds
        (local sha, remote sha) for every ref that is not a deletion. A deletion-only
        push yields True + [], which means "nothing to scan, allow" (NOT a
        working-tree fallback)."""
    if sys.stdin is None or sys.stdin.isatty():
        return False, []
    lines = sys.stdin.read().splitlines()
    if not lines:
        return False, []
    pairs = []
    for line in lines:
        parts = line.split()
        if len(parts) >= 2 and parts[1] and set(parts[1]) != {"0"}:
            remote = parts[3] if len(parts) >= 4 else ZERO
            pairs.append((parts[1], remote))
    return True, pairs


def _lines(root: Path, *args) -> list[str]:
    return [ln for ln in _git_bytes(root, *args).decode("utf-8", "replace").splitlines() if ln]


def destination_refs(root: Path, dest: str | None) -> list[str]:
    """Object ids of every ref under refs/remotes/<dest>/: what the DESTINATION remote had
    at the last fetch. Nothing from any other remote (review 322.F1: subtracting every
    remote-tracking ref let an object known only to a private remote reach the public one
    unscanned). [] whenever that namespace does not prove what the destination has, and
    [] means "exclude nothing", the safe direction:
      - no name (an installed hook older than this guard), or a push by URL, or a name
        that is not a configured remote;
      - another remote whose name starts with "<dest>/", whose refs land inside it;
      - another remote whose fetch refspec writes into it, or over it.
    Limit: a ref the destination has since deleted still counts; its objects were public."""
    if not dest:
        return []
    names = _lines(root, "remote")
    if dest not in names:
        return []
    ns = f"refs/remotes/{dest}/"
    for other in names:
        if other == dest:
            continue
        if other.startswith(dest + "/"):
            return []
        r = subprocess.run(["git", "-C", str(root), "config", "--get-all",
                            f"remote.{other}.fetch"], capture_output=True)
        if r.returncode not in (0, 1):  # 1 = key not set
            raise GitReadError(f"git config remote.{other}.fetch exited {r.returncode}")
        for spec in r.stdout.decode("utf-8", "replace").splitlines():
            if spec.startswith("^") or ":" not in spec:
                continue
            dst = spec.split(":", 1)[1].split("*", 1)[0]
            if dst and (dst.startswith(ns) or ns.startswith(dst)):
                return []
    refs = []
    for ln in _lines(root, "for-each-ref", "--format=%(objectname) %(refname)",
                     "refs/remotes/"):
        oid, _, name = ln.partition(" ")
        if name.startswith(ns):
            refs.append(oid)
    return refs


def _exclusion(root: Path, remote: str, dest_refs: list[str]) -> list[str]:
    """rev-list arguments for what the destination already has: the pushed ref's old tip
    when this clone knows that commit (the all-zero id of a new branch never is), plus
    destination_refs. Over-scanning is safe; under-scanning is the defect."""
    r = subprocess.run(["git", "-C", str(root), "cat-file", "-e", f"{remote}^{{commit}}"],
                       capture_output=True)
    have = ([remote] if r.returncode == 0 else []) + list(dest_refs)
    return ["--not", *have] if have else []


def new_blobs(root: Path, pairs, dest: str | None = None):
    """Yield (name, data) for every blob the push sends that the destination does not
    already have, across EVERY pushed commit, not only each ref's tip. The caller judges
    binary by content (_text); nothing is skipped here.

    Review 316.F1 (P0): scanning only the tip tree let a commit that adds a real name,
    followed by one that removes it, publish the name while the scan reported clean.
    The pushed tree is still the scope in the sense of review 313: no path or
    gitignore filter. Content is read by object id
    (review 316.F2): reading `sha:path` with a lossily decoded, stripped name returned
    empty content for some legal names, and that passed as clean."""
    dest_refs = destination_refs(root, dest)
    for local, remote in pairs:
        # Blobs only. Commits still appear, as bare ids with no `path=` token after
        # them; every blob is followed by its path.
        tokens = _git_bytes(root, "rev-list", "--objects", "-z", "--filter=object:type=blob",
                            local, *_exclusion(root, remote, dest_refs)).split(b"\0")
        for tok, nxt in zip(tokens, tokens[1:]):
            if not nxt.startswith(b"path="):
                continue
            yield (_display(nxt[len(b"path="):]),
                   _git_bytes(root, "cat-file", "blob", tok.decode("ascii")))


def _tree_or_blank(root: Path, sha: str) -> str:
    try:
        return rec.tree_of(root, sha) or ""
    except Exception:
        return ""


def audited_tips(root: Path, local: str, remote: str) -> list[str]:
    """The commits whose trees need a record for one pushed ref.

    Normally the pushed tip. For a push of merge commits built by land_branch.py
    --merge-push (Nick, 2026-11-18: "No PRs"), each merge is git's own merge of its two
    parents (tools/merge_chain.py verifies it), so the trees that need a record are the
    SECOND parents', the branch tips /audit-pii ran on. Nobody audits a merge tree.
    Anything that is not a verified chain from the remote's own tip keeps the tip rule,
    including a new branch: its all-zero remote id is not a commit, so walk() raises."""
    try:
        return [m.p2 for m in merge_chain.walk(root, remote, local)]
    except merge_chain.ChainError:
        return [local]


def record_gate(root: Path, pairs) -> int:
    """Check 2: every pushed tree needs a clean /audit-pii record, or a waiver. For a
    verified merge chain those trees are its branch tips' (audited_tips)."""
    missing, problem = [], None
    try:
        for local, remote in pairs:
            for sha in audited_tips(root, local, remote):
                tree = rec.tree_of(root, sha)
                if tree is None:
                    raise GitReadError(f"pushed sha {sha} is not a commit here")
                if not rec.has_clean_record(root, tree):
                    missing.append((sha, tree))
    except Exception as e:
        # ANY failure here blocks, and is caught HERE rather than by the top-level handler,
        # because that handler lets PUSH_PII_OVERRIDE turn an exception into "allow"
        # (Codex r1 F1, P0, 2026-11-05). Unreadable is not "recorded"; only AUDIT_PII_WAIVE
        # passes this check.
        problem = f"the record check could not run: {e}"
        missing = [(local, _tree_or_blank(root, local)) for local, _ in pairs]
    if not missing:
        print("prepush_pii_guard: every pushed tree has a clean /audit-pii record.",
              file=sys.stderr)
        return 0
    reason = os.environ.get("AUDIT_PII_WAIVE", "").strip()
    if reason:
        try:
            for local, tree in missing:
                rec.append_waiver(root, tree, local, reason)
        except Exception as e:
            # An unrecorded waiver is not a waiver: the record is what makes it count.
            print(f"\nBLOCKED: AUDIT_PII_WAIVE is set but the waiver could not be recorded: "
                  f"{e}\n", file=sys.stderr)
            return 1
        print(f"prepush_pii_guard: AUDIT_PII_WAIVE used ({reason}); recorded for "
              + ", ".join(local[:8] for local, _ in missing) + ".", file=sys.stderr)
        return 0
    print("\nBLOCKED: no clean /audit-pii record for the pushed tree"
          + (f" ({problem})" if problem else "") + ":", file=sys.stderr)
    for local, _tree in missing:
        print(f"  ⛔ {local[:8]}", file=sys.stderr)
    print("\nFix: run /audit-pii on this branch; on a clean verdict it records the tree, "
          "then re-push.\nTo push this once without it (recorded):\n"
          "  AUDIT_PII_WAIVE='<reason>' git push ...\n", file=sys.stderr)
    return 1


def report_head_record(root: Path) -> None:
    """Manual run: say whether HEAD's tree has a record. Never blocks."""
    try:
        tree = rec.tree_of(root, "HEAD")
        ok = tree is not None and rec.has_clean_record(root, tree)
    except Exception as e:  # never blocks: any read error is reported, not raised
        print(f"prepush_pii_guard: audit ledger unreadable: {e}", file=sys.stderr)
        return
    if ok:
        print("prepush_pii_guard: HEAD's tree has a clean /audit-pii record.", file=sys.stderr)
    else:
        print("prepush_pii_guard: HEAD's tree has no clean /audit-pii record; a push of it "
              "will be blocked until /audit-pii records one.", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    # The hook passes the destination remote's name ($1). None: exclude nothing.
    dest = (argv or [None])[0]
    root = Path(
        subprocess.run(["git", "rev-parse", "--show-toplevel"],
                       capture_output=True, text=True).stdout.strip()
        or "."
    )
    stdin_present, pairs = read_prepush_stdin()
    try:
        if deterministic_scan(root, stdin_present, pairs, dest):
            return 1
    except Exception as e:
        # Fail CLOSED (Nick, 2026-10-13: "Block the push until it gets worked"). The
        # override lets the push past THIS scan only: the /audit-pii record check below
        # still runs (Codex pushgate r2 F1, P0, 2026-11-05).
        if os.environ.get("PUSH_PII_OVERRIDE") != "1":
            print(f"\nBLOCKED: prepush_pii_guard could not scan this push: {e}\n"
                  "Fix the cause and re-push. To push past the deterministic scan anyway:\n"
                  "  PUSH_PII_OVERRIDE=1 git push ...\n", file=sys.stderr)
            return 1
        print(f"prepush_pii_guard error, PUSH_PII_OVERRIDE=1 -- allowing UNSCANNED push "
              f"past the deterministic scan: {e}", file=sys.stderr)
    return record_gate(root, pairs) if pairs else _manual_report(root, stdin_present)


def deterministic_scan(root: Path, stdin_present: bool, pairs, dest: str | None = None) -> int:
    """Check 1. 1 = block (a denylist hit not overridden), 0 = continue to check 2."""
    tokens = cp.load_denylist(root)
    if not tokens:
        # No denylist: skip ONLY the deterministic scan (warn loudly; a missing denylist
        # is itself suspicious). The /audit-pii record check below still applies.
        print("prepush_pii_guard: no denylist found — skipping deterministic gate "
              "(regenerate with tools/gen_pii_denylist.py).", file=sys.stderr)

    target_words = cp.load_target_words(root) if tokens else []
    hits = {}
    if not tokens:
        pass
    elif pairs:
        # Scan what is actually being pushed: every new blob in every pushed commit.
        for rel, data in new_blobs(root, pairs, dest):
            content = _text(data)
            if content is None:
                print(_skip_line(rel, len(data)), file=sys.stderr)
                continue
            found = cp.find_pii(content, tokens) + cp.find_target_words(content, target_words)
            if found:
                hits[rel] = sorted(set(hits.get(rel, []) + found))
    elif stdin_present:
        # Deletion-only push (all-zero shas): nothing being added, allow.
        pass
    else:
        # Manual invocation (no pre-push stdin): fall back to the working-tree scan.
        for raw in tracked_paths(root):
            rel = _display(raw)
            try:
                data = read_working_copy(root, raw)
            except OSError as e:
                # Tracked but not on disk, or a submodule directory. Named, never silent
                # (review 322.F4): a skipped file used to leave the run reporting clean.
                print(f"prepush_pii_guard: could not read {rel}: {e.strerror or e}",
                      file=sys.stderr)
                continue
            content = _text(data)
            if content is None:
                print(_skip_line(rel, len(data)), file=sys.stderr)
                continue
            found = cp.find_pii(content, tokens) + cp.find_target_words(content, target_words)
            if found:
                hits[rel] = sorted(set(found))

    if not hits:
        if tokens:
            print("prepush_pii_guard: deterministic PII scan clean "
                  f"({len(tokens)} tokens).", file=sys.stderr)
        return 0

    if os.environ.get("PUSH_PII_OVERRIDE") == "1":
        print("prepush_pii_guard: PII hits present but PUSH_PII_OVERRIDE=1 — allowing.",
              file=sys.stderr)
        for rel, toks in hits.items():
            print(f"  (overridden) {rel}: {', '.join(toks)}", file=sys.stderr)
        return 0

    print("\nBLOCKED: push to the PUBLIC repo carries real PII (denylist hits).\n",
          file=sys.stderr)
    for rel, toks in hits.items():
        print(f"  ⛔ {rel}: {', '.join(toks)}", file=sys.stderr)
    print(
        "\nFix: genericize each to a placeholder (Acme / Beacon / Northwind / Jane Doe /"
        " *@example.com), then re-push. Run /audit-pii for the semantic pass too.\n"
        "If a hit is a genuine false positive, override THIS push with:\n"
        "  PUSH_PII_OVERRIDE=1 git push ...\n",
        file=sys.stderr,
    )
    return 1


def _manual_report(root: Path, stdin_present: bool) -> int:
    """No pushed refs: a deletion-only push passes silently; a manual run reports."""
    if not stdin_present:
        report_head_record(root)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except SystemExit:
        raise
    except Exception as e:
        # Both checks handle their own errors; anything reaching here blocks, and
        # PUSH_PII_OVERRIDE does not apply (it covers the deterministic scan only).
        print(f"\nBLOCKED: prepush_pii_guard could not scan this push: {e}\n"
              "Fix the cause and re-push.\n", file=sys.stderr)
        sys.exit(1)
