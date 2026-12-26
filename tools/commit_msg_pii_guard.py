#!/usr/bin/env python3
"""commit_msg_pii_guard.py -- refuse a commit whose MESSAGE names a known real entity.

WHY (2026-10-25). Commit messages are published with every push, and no gate read them
at commit time. Two commit messages that night quoted denylist-tier words, and only a
hand-run sweep before the push caught them. Fixing it then meant rewriting unpushed
history. The pre-push guard scans the files a push carries, not the messages.

Run by tools/hooks/commit-msg, which git calls with the path of the message file.
The message is judged as git will store it. With no editor (git commit -m or -F, a merge)
git stores every line, also one that starts with '#', so every line is judged. After an
editor git removes the comment lines and what is below the scissors line, which list staged
paths, so those are dropped, unless the config says that git keeps them.
Not seen from here: `--cleanup=whitespace` or `verbatim` on the command line together with an
editor. tools/scan_commit_messages.py (/audit-pii) reads the stored messages.

What blocks: a BLOCK-tier denylist token in the message; a denylist file that exists but
is empty; a message file that cannot be read.
What only warns: the ambiguous and target-word tiers, as in precommit_pii_guard.py.
What passes: a checkout with no denylist file at all (nothing to match against).

Override with a reason, recorded in the git dir:  PII_COMMIT_OVERRIDE="why" git commit ...
(the same variable and log as the pre-commit gate: one override covers one commit).
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_public_pii as pii  # noqa: E402
import precommit_pii_guard as pre  # noqa: E402

SCISSORS = "------------------------ >8 ------------------------"
AUTO_CHARS = tuple("#;@!$%^&|:")   # what core.commentChar=auto picks from (git builtin/commit.c)


def _config(root: Path, key_regex: str) -> str | None:
    """The value git uses for the setting: the last one in git's own reading order, or None."""
    r = subprocess.run(["git", "config", "--get-regexp", key_regex], cwd=str(root),
                       capture_output=True, text=True)
    lines = r.stdout.splitlines()
    return lines[-1].partition(" ")[2].strip() if lines else None


def comment_string(root: Path, env=os.environ) -> str | None:
    """What git's own lines start with in this message, or None when git stores comment lines.

    git sets GIT_EDITOR to ':' for the hook when it opened no editor. With 'auto' git picks
    the character per message and the hook is not told which, so no line is dropped."""
    if env.get("GIT_EDITOR") == ":":
        return None
    if _config(root, r"^commit\.cleanup$") not in (None, "default", "strip"):
        return None
    value = _comment_setting(root)
    return None if value in ("", "auto") else value


def _comment_setting(root: Path) -> str:
    """core.commentChar and core.commentString are one setting to git: the later line wins."""
    value = _config(root, r"^core\.comment(char|string)$")
    return "#" if value is None else value


def scissors_lines(root: Path, env=os.environ) -> tuple[str, ...]:
    """The exact lines git can write as the scissors line of this message: none without an
    editor, and one per character that 'auto' can pick."""
    if env.get("GIT_EDITOR") == ":":
        return ()
    value = _comment_setting(root)
    prefixes = AUTO_CHARS if value == "auto" else (value,)
    return tuple(f"{p} {SCISSORS}" for p in prefixes if p)


def message_text(raw: str, comment: str | None, scissors: tuple[str, ...] = ()) -> str:
    """The part of the message git stores: nothing below a line that is exactly one of
    `scissors`, and no line that starts with `comment`."""
    kept = []
    for line in raw.split("\n"):
        if line in scissors:
            break
        if comment is None or not line.startswith(comment):
            kept.append(line)
    return "\n".join(kept)


def judge(root: Path, text: str) -> dict:
    """{'blocked': [tokens], 'warned': [tokens]}"""
    blocked = pii.find_pii(text, pii.load_denylist(root))
    rest = [t for t in pii.find_pii(text, pii.load_ambiguous(root))
            + pii.find_pii(text, pii.load_target_words(root)) if t not in blocked]
    return {"blocked": blocked, "warned": list(dict.fromkeys(rest))}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("message_file")
    ap.add_argument("--repo-root", default=None)
    args = ap.parse_args(argv)
    root = Path(args.repo_root).resolve() if args.repo_root else pii.repo_root()

    if not pii.list_path(root, pii.DENYLIST_REL).is_file():
        print(f"commit-msg PII gate: no {pii.DENYLIST_REL} in this checkout, nothing to "
              "match against; run tools/gen_pii_denylist.py to enable it.", file=sys.stderr)
        return 0
    if not pii.load_denylist(root):
        print(f"BLOCKED: {pii.DENYLIST_REL} is empty, so this check would pass without "
              "checking anything. Regenerate it: PYTHONIOENCODING=utf-8 python3 "
              "tools/gen_pii_denylist.py --repo-root .", file=sys.stderr)
        return 1
    try:
        raw = Path(args.message_file).read_text(encoding="utf-8", errors="surrogateescape")
    except OSError as exc:
        print(f"BLOCKED: commit-msg PII gate could not read the message: {exc}", file=sys.stderr)
        return 1

    result = judge(root, message_text(raw, comment_string(root), scissors_lines(root)))
    if result["warned"]:
        print("commit-msg PII gate: ordinary words that are also a pipeline company name, in "
              "the message. Check each is the ordinary word: "
              + ", ".join(result["warned"]), file=sys.stderr)
    if not result["blocked"]:
        return 0

    reason = os.environ.get(pre.OVERRIDE_ENV, "").strip()
    if reason:
        log = pre.record_override(root, reason, {"blocked": [
            {"file": "<commit message>", "tokens": result["blocked"]}]})
        print(f"commit-msg PII gate OVERRIDDEN: {reason}\n  recorded in {log}", file=sys.stderr)
        return 0
    print("BLOCKED: the commit message names real entities the PII gate refuses "
          f"(commit_msg_pii_guard.py): {', '.join(result['blocked'])}.\n"
          "  Commit messages are public. Describe the case by kind instead, or override "
          f"with a reason (recorded): {pre.OVERRIDE_ENV}='<why>' git commit ...",
          file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
