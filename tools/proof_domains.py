#!/usr/bin/env python3
"""
proof_domains.py — Closed enum of the domains a prep-doc proof can belong to.

WHY A CLOSED ENUM (this is the whole point of the workstream). /prep-interview binds a
primary AND a reserve proof so that an interviewer excluding one domain mid-call does
not leave the user with nothing. That guarantee is only real if the two domains actually
differ. With free-text tags, `customer-experience` and `customer-ops` are different
strings naming the SAME domain — so a naive string-compare checker goes green on a doc
whose "reserve" would be excluded by the very same sentence that excluded the primary.
That is not hypothetical: an interviewer can rule a whole domain such as customer-ops out
of scope mid-call, which is the failure this enum exists to prevent.

Canonicalizing both tags before comparing them is what makes check 3 mean something.

THE USER'S OWN DOMAINS. The 8 canonical tags cover business-operations careers. A user in
another field (a nurse, a designer, a teacher) lists her own broad domains under
`proof_domains:` in her gitignored data/settings.yaml (template examples/data/settings.yaml).
They are folded like any tag and merged AFTER the canonical 8, which stay the default. An
entry that is already a canonical tag or an alias, folds empty, is not a string, or repeats
another entry is an error naming the file, never a silent drop.

Reads data/settings.yaml with PyYAML only when the file exists; otherwise stdlib only.
"""
import json
import re
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SETTINGS_REL = "data/settings.yaml"
SETTINGS_KEY = "proof_domains"


# The shape prep_doc_parse.PROOF_LINE_RE accepts for a tag; a user domain outside it could
# never be written on a proof line.
_TAG_SHAPE = re.compile(r"^[a-z]+(?:-[a-z]+)*$")


class ProofDomainsError(ValueError):
    """The user's proof_domains setting is malformed. The message names the file."""

# The closed set. Adding a tag is a deliberate act: it must name a domain broad enough
# that an interviewer excluding it excludes the whole thing.
CANONICAL = (
    "customer-ops",
    "revenue-ops",
    "product-analytics",
    "platform-eng",
    "go-to-market",
    "internal-tooling",
    "org-transformation",
    "founder-ops",
)

# Synonyms -> canonical. Every entry here is a string that has plausibly been written by
# hand in a prep doc meaning the canonical tag. No canonical tag may appear as a KEY
# (a guard test enforces that), because an alias pointing at another alias is how a
# resolution chain silently becomes order-dependent.
ALIASES = {
    "customer-experience": "customer-ops",
    "cx": "customer-ops",
    "customer-success": "customer-ops",
    "support": "customer-ops",
    "customer-support": "customer-ops",
    "growth": "go-to-market",
    "gtm": "go-to-market",
    "sales": "go-to-market",
    "marketing": "go-to-market",
    "sales-ops": "revenue-ops",
    "rev-ops": "revenue-ops",
    "revops": "revenue-ops",
    "data": "product-analytics",
    "analytics": "product-analytics",
    "data-analytics": "product-analytics",
    "product": "product-analytics",
    "engineering": "platform-eng",
    "infra": "platform-eng",
    "infrastructure": "platform-eng",
    "platform": "platform-eng",
    "tooling": "internal-tooling",
    "internal-tools": "internal-tooling",
    "automation": "internal-tooling",
    "transformation": "org-transformation",
    "change-management": "org-transformation",
    "org-design": "org-transformation",
    "founder": "founder-ops",
    "chief-of-staff": "founder-ops",
    "cos": "founder-ops",
}


def _fold(tag: str) -> str:
    """Normalize surface spelling: casefold, trim, spaces and underscores to hyphens."""
    folded = (tag or "").strip().casefold()
    for ch in (" ", "_"):
        folded = folded.replace(ch, "-")
    while "--" in folded:
        folded = folded.replace("--", "-")
    return folded.strip("-")


def user_domains(root=None) -> list[str]:
    """The user's own domains from <root>/data/settings.yaml, folded, in file order.
    `root` defaults to this repo. No file or no key means none."""
    path = Path(REPO if root is None else root) / SETTINGS_REL
    if not path.is_file():
        return []
    import yaml
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, UnicodeError, yaml.YAMLError) as e:
        raise ProofDomainsError(f"{SETTINGS_REL}: {e}") from e
    if not isinstance(data, dict) or data.get(SETTINGS_KEY) is None:
        return []
    raw = data[SETTINGS_KEY]
    if not isinstance(raw, list):
        raise ProofDomainsError(f"{SETTINGS_REL}: {SETTINGS_KEY} must be a list, one domain name per entry")
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not _fold(item):
            raise ProofDomainsError(f"{SETTINGS_REL}: {SETTINGS_KEY} entry {item!r} is not a domain name")
        folded = _fold(item)
        if not _TAG_SHAPE.match(folded):
            raise ProofDomainsError(f"{SETTINGS_REL}: {SETTINGS_KEY} entry {item!r} must be "
                                    "letters and hyphens only (the prep doc's proof line "
                                    "accepts no other characters)")
        if folded in CANONICAL or folded in ALIASES:
            target = folded if folded in CANONICAL else ALIASES[folded]
            raise ProofDomainsError(f"{SETTINGS_REL}: {SETTINGS_KEY} entry {item!r} is already "
                                    f"the built-in domain '{target}'; remove it")
        if folded in out:
            raise ProofDomainsError(f"{SETTINGS_REL}: {SETTINGS_KEY} entry {item!r} repeats "
                                    f"'{folded}'")
        out.append(folded)
    return out


def settings_error(root=None) -> str | None:
    """The message for a malformed proof_domains setting, or None when it is fine or absent."""
    try:
        user_domains(root)
    except ProofDomainsError as e:
        return str(e)
    return None


def _gate_domains(root) -> list[str]:
    """The user's domains as the gates see them. A malformed setting FAILS CLOSED: no user
    domain is valid, so check 3 blocks a doc that uses one, and the canonical 8 keep
    working. Raising here instead would make a PreToolUse hook exit 1, which does not
    block. The block message's own route (`proof_domains.py --canonicalize`) prints the
    error naming the file."""
    try:
        return user_domains(root)
    except ProofDomainsError:
        return []


def valid_tags(root=None) -> list[str]:
    """The canonical domain tags in canonical order, then the user's own."""
    return list(CANONICAL) + _gate_domains(root)


def canonicalize(tag: str, root=None) -> str | None:
    """Map a tag or synonym to its canonical form, or None if it is not in the enum."""
    folded = _fold(tag)
    if folded in CANONICAL:
        return folded
    if folded in ALIASES:
        return ALIASES[folded]
    return folded if folded and folded in _gate_domains(root) else None


def is_valid(tag: str, root=None) -> bool:
    """True if `tag` resolves to a canonical or user domain."""
    return canonicalize(tag, root) is not None


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Proof-domain vocabulary.")
    parser.add_argument("--canonicalize", metavar="TAG")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--repo-root", default=None,
                        help="folder holding data/settings.yaml (default: this repo)")
    args = parser.parse_args()
    root = args.repo_root
    import sys

    err = settings_error(root)
    if err:
        print(f"ERROR: {err}", file=sys.stderr)
        return 2
    tags = valid_tags(root)

    if args.list or args.canonicalize is None:
        print(json.dumps({"valid_tags": tags}))
        return 0

    canon = canonicalize(args.canonicalize, root)
    if canon is None:
        print(json.dumps({
            "error": f"unknown domain tag: {args.canonicalize}",
            "valid_tags": tags,
        }))
        return 4
    print(json.dumps({"input": args.canonicalize, "canonical": canon}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
