#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""validated_write.py -- the validated-write steps shared by frame_write.py and design_write.py.

Moved out of frame_write.write_frame on 2026-12-16 (owner consolidation 3, design-page spec)
so the two sole writers cannot drift apart. The steps, in order, each paid for by a past
failure (frame_write's docstring has the history):

  1. ADVISORY LOCK around the whole read-check-replace, via tools/inbox_lock.py file_lock.
     Compare-and-swap alone is a TOCTOU race: two writers can both read version N.
  2. COMPARE-AND-SWAP on an expected version, checked against the file RE-READ UNDER THE
     LOCK. A wrong expectation writes nothing.
  3. RECORD FIELDS ARE COMPUTED. The next version is set here, never taken from a caller;
     `computed_keys` names caller keys that would set a computed field (dotted root).
  4. VALIDATE THE CANDIDATE BEFORE REPLACING. The caller's `validate` writes every candidate
     file and refuses a bad one; nothing it refuses reaches the live file.
  5. SNAPSHOT, THEN ATOMIC REPLACE. The live file is copied to its snapshot, then each
     candidate is moved in with os.replace. If a later replace fails, the targets already
     replaced are put back, so a set of files (design_write's JSON and rendered page)
     changes together or not at all. Every candidate is removed on any exit, so a refusal
     leaves the live files byte-identical and no candidate behind. Not covered: a process
     killed between two replaces; design_write status reports that as md_drift.

Mechanism only: what counts as valid, and which fields are computed, stay with each writer.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from inbox_lock import file_lock  # noqa: E402  (the existing advisory-lock primitive)


class Refusal(Exception):
    """A refusal with its message and the structured fields a writer prints with it."""

    def __init__(self, message: str, **extra):
        # args is the message alone, so str() of a subclass that takes more positional
        # arguments (design_write.Refused) is still the message (Fable r1 A-F6).
        super().__init__(message)
        self.message = message
        self.extra = extra


def require_version(actual, expect, noun: str) -> None:
    """Compare-and-swap. Raises Refusal unless the live version is the one the caller read."""
    if actual != expect:
        raise Refusal(f"version mismatch: {noun} is at {actual}, you passed --expect-version "
                      f"{expect}. Re-read the {noun} and retry; nothing was written.",
                      **{f"{noun}_version": actual, "expect_version": expect})


def computed_keys(keys, computed) -> list:
    """Caller keys that would set a computed field, compared on the dotted root so
    `version.x` cannot reach `version` by nesting."""
    return sorted({k for k in keys if str(k).split(".")[0] in computed})


def canonical(obj) -> bytes:
    """The canonical bytes of a JSON value: sorted keys, no whitespace, UTF-8."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def canonical_hash(obj) -> str:
    """sha256 of the canonical JSON. Any change to the value changes the hash."""
    return hashlib.sha256(canonical(obj)).hexdigest()


def file_hash(path: Path) -> str | None:
    """canonical_hash of a JSON file, or None when it is missing or does not parse."""
    try:
        return canonical_hash(json.loads(Path(path).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return None


def commit(live: Path, snapshot: Path, candidates) -> None:
    """Snapshot the live file, then move each (candidate, target) pair into place. Any
    failure puts every target already replaced back as it was and removes the snapshot
    (Codex r1 A-F2; Fable r2 A-F1, A-F4)."""
    snapshot.write_text(live.read_text(encoding="utf-8"), encoding="utf-8")
    replaced = []                               # (target, its old bytes or None)
    try:
        for cand, target in candidates:
            target = Path(target)
            old = target.read_bytes() if target.exists() else None
            os.replace(cand, target)
            replaced.append((target, old))
    except BaseException:
        for target, old in replaced:
            if old is None:
                target.unlink(missing_ok=True)
            else:
                target.write_bytes(old)
        snapshot.unlink(missing_ok=True)
        raise


def write(path: Path, expect, new: dict, *, load, noun: str, prepare, validate,
          snapshot_for, candidates):
    """The whole guarantee, in order. Returns (new, validate's result, prior version).

    load(path) -> the live record; prepare(current, new) runs every refusal that reads the
    live record and sets the remaining computed fields; validate(new) writes the candidates
    and refuses a bad one; snapshot_for(prior version) -> the snapshot path; candidates is
    the list of (candidate, target) pairs validate writes. Refusals raise (Refusal or
    SystemExit); the lock is released and every candidate removed either way.
    """
    with file_lock(path):
        try:
            current = load(path)
            actual = current.get("version")
            require_version(actual, expect, noun)
            new = dict(new)
            new["version"] = actual + 1
            prepare(current, new)
            result = validate(new)
            commit(path, snapshot_for(actual), candidates)
        finally:
            for cand, _target in candidates:
                Path(cand).unlink(missing_ok=True)
    return new, result, actual
