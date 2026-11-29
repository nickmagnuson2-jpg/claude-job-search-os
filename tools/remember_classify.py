#!/usr/bin/env python3
"""
remember_classify.py — Deterministic destination classifier for /remember notes.

Reads:
  data/networking.md     — known contact names
  data/job-pipeline.md   — known pipeline company names
  output/                — known dossier slugs

Classification priority order (first-match for primary; all matches returned):
  1. (none)           — outreach_reply was removed 2026-10-30: a reply is never read
                        from the note's wording (see contact_note and direction_needed)
  2. contact_note     — known contact name present
  3. pipeline_note    — known pipeline company + decision/status keywords
  4. company_note     — known company (pipeline or dossier) + observation content
  5. profile_update   — comp/salary/availability keywords
  6. decision         — decided/won't/prioritizing keywords (→ data/decisions.md)
  6b. accomplishment  — shipped/landed/completed/milestone keywords (→ data/accomplishments.md)
  6c. source_article  — "save as interesting" / commonplace-book language (→ data/source-articles/)
  6d. deferred_idea   — "later"/"park this"/"come back to" language (→ data/inbox.md)
  7. raw_capture      — URL-only, or explicit "save"/"inbox" language
  8. general_note     — fallback

A note can match multiple destinations (e.g., contact + company both written).

Output JSON (stdout):
  {
    "note": "...",
    "destinations": [
      {"type": "contact_note", "file": "data/networking.md", "entity": "Jordan Lee",
       "matched_name": "Jordan Lee"},
      {"type": "company_note", "file": "data/company-notes/acme-ai.md",
       "entity": "Acme AI", "slug": "acme-ai"}
    ],
    "ambiguous": false,
    "warnings": [],
    "direction_needed": true
  }

direction_needed is true whenever a contact_note is routed. Each contact_note carries
"direction": null, and the /remember skill must ask the user once ("Did they reach you, or did
you reach them?") and set it to in / out / both / none before calling remember_apply.py, which
refuses a contact_note without one. `in` also marks the contact's outreach-log row Replied.

Usage:
  PYTHONIOENCODING=utf-8 python3 tools/remember_classify.py --note "text" [--repo-root PATH]
"""
import argparse
import json
import re
from datetime import date
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from slug import slugify as _slugify  # noqa: E402
from pipe_read import parse_all_rows  # noqa: E402

# ── Keywords ──────────────────────────────────────────────────────────────────

DECISION_STATUS_KEYWORDS = [
    "decided", "stage", "withdrawn", "withdraw", "offer", "rejected",
    "won't pursue", "not pursuing", "passing on", "moving forward",
    "application", "accepted", "hired",
]

PROFILE_KEYWORDS = [
    "compensation", "salary", "availability", "start date",
    "floor", "ceiling", "target comp", "notice", "available", "notice period",
    "base salary", "total comp", "package",
]

DECISION_KEYWORDS = [
    "decided", "won't", "not pursuing", "prioritizing", "deprioritizing",
    "de-prioritizing", "choosing not to", "going with", "going to focus",
]

ACCOMPLISHMENT_KEYWORDS = [
    "shipped", "landed", "completed", "finished", "accomplished",
    "milestone", "made progress", "nailed it", "achieved", "pulled off",
]

RAW_CAPTURE_KEYWORDS = [
    "save for later", "just note this", "save this", "add to inbox",
    "inbox", "check this out", "look into this later",
]

# Commonplace-book capture — "save as interesting" / "interesting:" is a
# dedicated door into data/source-articles/ (see data/commonplace-book.md),
# not a generic note. Checked BEFORE raw_capture (below) so it doesn't lose
# to the more generic "save this" phrasing.
SOURCE_ARTICLE_KEYWORDS = [
    "save as interesting", "save this as interesting", "interesting:",
    "commonplace book", "save to commonplace", "add to commonplace",
]

# Deferred idea / "come back to this later" — routes to data/inbox.md as a
# dated block rather than the generic data/notes.md fallback (global CLAUDE.md
# inbox-first rule). Distinct from RAW_CAPTURE_KEYWORDS above ("save this",
# "add to inbox") which are explicit inbox asks; these are softer deferrals.
DEFERRED_IDEA_KEYWORDS = [
    "later", "park this", "come back to", "revisit", "someday", "hold off",
]


# ── Helpers ───────────────────────────────────────────────────────────────────

def read_file(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (FileNotFoundError, PermissionError, OSError):
        return ""


def _slug(name: str) -> str:
    """Convert company display name to URL slug."""
    return _slugify(name)


def _has_url(text: str) -> bool:
    return bool(re.search(r"https?://\S+", text))


def _url_only(text: str) -> bool:
    """True if the text is essentially just a URL with no meaningful prose."""
    stripped = text.strip()
    # Remove any URL present
    without_url = re.sub(r"https?://\S+", "", stripped).strip()
    return _has_url(stripped) and len(without_url) < 10


def _contains_any(text: str, keywords: list[str]) -> bool:
    text_lower = text.lower()
    return any(kw.lower() in text_lower for kw in keywords)


# ── Data loaders ──────────────────────────────────────────────────────────────

def load_contacts(content: str) -> list[str]:
    """Extract contact full names from networking.md Contacts table."""
    names = []
    in_contacts = False

    for line in content.splitlines():
        if re.match(r"^##\s+Contacts", line, re.IGNORECASE):
            in_contacts = True
            continue
        if re.match(r"^##\s+", line) and in_contacts:
            in_contacts = False
            continue
        if not in_contacts or not line.startswith("|"):
            continue
        if re.match(r"\|\s*(Name|---)", line):
            continue

        cols = [c.strip() for c in line.strip("|").split("|")]
        if cols and cols[0] and cols[0] != "---":
            names.append(cols[0])

    return names


def load_pipeline_companies(content: str) -> list[str]:
    """Active company names from job-pipeline.md, in file order.

    Rows come from pipe_read.parse_all_rows, so "active" means what /pipe means:
    not under an Archived/Withdrawn/Rejected heading and not a terminal stage per
    stage_vocab (which also catches "Closed - they passed", "Declined", ...).
    """
    return [r["company"] for r in parse_all_rows(content, date.today()) if not r["archived"]]


def load_dossier_slugs(output_dir: Path) -> list[tuple[str, str]]:
    """
    Find dossier files (stem == parent folder name).
    Returns [(slug, display_name), ...]
    """
    results = []
    if not output_dir.exists():
        return results

    for md_file in output_dir.rglob("*.md"):
        if md_file.stem == md_file.parent.name:
            slug = md_file.parent.name
            display = " ".join(w.capitalize() for w in slug.replace("-", " ").split())
            results.append((slug, display))

    return results


# ── Entity matching ───────────────────────────────────────────────────────────

def find_matching_contacts(note: str, contacts: list[str]) -> list[str]:
    """
    Return list of contact names that appear as a substring in the note.
    Uses full-name match (case-insensitive) — not first name only.
    """
    note_lower = note.lower()
    matches = []
    for name in contacts:
        if name.lower() in note_lower:
            matches.append(name)
    return matches


def find_matching_companies(
    note: str,
    pipeline_companies: list[str],
    dossier_slugs: list[tuple[str, str]],
) -> list[tuple[str, str, bool]]:
    """
    Return list of (company_name, slug, in_pipeline) for companies found in note.
    Searches pipeline names and dossier display names.
    """
    note_lower = note.lower()
    found: dict[str, tuple[str, str, bool]] = {}  # slug → (name, slug, in_pipeline)

    # Check pipeline companies
    for company in pipeline_companies:
        if company.lower() in note_lower:
            s = _slug(company)
            found[s] = (company, s, True)

    # Check dossier slugs (by display name)
    for slug, display in dossier_slugs:
        if display.lower() in note_lower:
            if slug not in found:
                found[slug] = (display, slug, False)

    return list(found.values())


# ── Classifier ────────────────────────────────────────────────────────────────

PERSONAL_TAG_RE = re.compile(r"(?<![\w#])#personal\b", re.IGNORECASE)


def is_personal_capture(note: str) -> bool:
    """True when the note carries the #personal tag.

    Tag-only, never inferred from topic. A heuristic here would be a one-way door:
    misrouting a job-search note to the personal vault loses it from the search
    workflow, and misrouting a personal note into a PUBLIC-repo-adjacent tree is
    worse. An explicit tag is the only signal that cannot silently misfire.

    The lookbehind stops `##personal` and `foo#personal` from matching, so a heading
    or a URL fragment is not mistaken for the tag.
    """
    return bool(PERSONAL_TAG_RE.search(note or ""))


def classify_note(
    note: str,
    contacts: list[str],
    pipeline_companies: list[str],
    dossier_slugs: list[tuple[str, str]],
) -> dict:
    """Route the note. Every contact_note gets "direction": None, and direction_needed says
    whether /remember must ask who reached whom before remember_apply.py will write it."""
    result = _route(note, contacts, pipeline_companies, dossier_slugs)
    for d in result["destinations"]:
        if d["type"] == "contact_note":
            d["direction"] = None
    result["direction_needed"] = any(d["type"] == "contact_note" for d in result["destinations"])
    return result


def _route(
    note: str,
    contacts: list[str],
    pipeline_companies: list[str],
    dossier_slugs: list[tuple[str, str]],
) -> dict:
    destinations = []
    warnings = []

    # ── 0. #personal — SHORT-CIRCUIT, before any job-search matching ──────
    # A personal capture belongs in the personal-OS vault, not the job-search repo.
    # This returns IMMEDIATELY and deliberately: falling through would let the note
    # ALSO match a contact or company rule and be written into data/networking.md or
    # a company note, so the capture would exist in both places. "Route it elsewhere"
    # and "also keep a copy here" are different things, and only the first is asked
    # for. Personal content in the job-search repo is also the class of material the
    # sealed-content rules exist to keep out. (todo #10, built 2026-08-19)
    if is_personal_capture(note):
        return {
            "note":         note,
            "destinations": [{
                "type":   "personal_capture",
                "file":   "<personal-vault>/data/inbox.md",
                "entity": None,
            }],
            "ambiguous": False,
            "warnings":  warnings,
        }

    matching_contacts = find_matching_contacts(note, contacts)
    matching_companies = find_matching_companies(note, pipeline_companies, dossier_slugs)

    # ── 2. Contact note ───────────────────────────────────────────────────
    # Always add contact_note when a known contact is present. Its direction is asked,
    # never inferred from the wording (classify_note sets direction_needed).
    if matching_contacts:
        for contact in matching_contacts:
            already_contact_note = any(
                d["entity"] == contact and d["type"] == "contact_note"
                for d in destinations
            )
            if not already_contact_note:
                destinations.append({
                    "type":         "contact_note",
                    "file":         "data/networking.md",
                    "entity":       contact,
                    "matched_name": contact,
                })

    # ── 3. Pipeline note ──────────────────────────────────────────────────
    pipeline_cos = [(name, slug) for name, slug, in_pipe in matching_companies if in_pipe]
    if pipeline_cos and _contains_any(note, DECISION_STATUS_KEYWORDS):
        for name, slug in pipeline_cos:
            destinations.append({
                "type":   "pipeline_note",
                "file":   "data/job-pipeline.md",
                "entity": name,
                "slug":   slug,
            })

    # ── 4. Company note ───────────────────────────────────────────────────
    if matching_companies:
        for name, slug, in_pipe in matching_companies:
            # Add company_note unless pipeline_note already covers it
            already_pipeline = any(
                d.get("slug") == slug and d["type"] == "pipeline_note"
                for d in destinations
            )
            # Add company_note if not already covered by a pipeline_note
            # (pipeline_note → job-pipeline.md; company_note → company-notes/<slug>.md — different files)
            destinations.append({
                "type":   "company_note",
                "file":   f"data/company-notes/{slug}.md",
                "entity": name,
                "slug":   slug,
            })

    # If we already have specific destinations, we're done (no need for fallbacks)
    if destinations:
        return {
            "note":         note,
            "destinations": destinations,
            "ambiguous":    False,
            "warnings":     warnings,
        }

    # ── 5. Profile update ─────────────────────────────────────────────────
    if _contains_any(note, PROFILE_KEYWORDS):
        return {
            "note": note,
            "destinations": [{
                "type": "profile_update",
                "file": "data/profile.md",
                "entity": None,
            }],
            "ambiguous": False,
            "warnings":  warnings,
        }

    # ── 6. Decision ───────────────────────────────────────────────────────
    # Decision runs before accomplishment: explicit "decided/won't/going with"
    # is more specific than the broader accomplishment win-words.
    if _contains_any(note, DECISION_KEYWORDS):
        return {
            "note": note,
            "destinations": [{
                "type": "decision",
                "file": "data/decisions.md",
                "entity": None,
            }],
            "ambiguous": False,
            "warnings":  warnings,
        }

    # ── 6b. Accomplishment ────────────────────────────────────────────────
    if _contains_any(note, ACCOMPLISHMENT_KEYWORDS):
        return {
            "note": note,
            "destinations": [{
                "type": "accomplishment",
                "file": "data/accomplishments.md",
                "entity": None,
            }],
            "ambiguous": False,
            "warnings":  warnings,
        }

    # ── 6c. Source article (commonplace-book capture) ──────────────────────
    if _contains_any(note, SOURCE_ARTICLE_KEYWORDS):
        return {
            "note": note,
            "destinations": [{
                "type": "source_article",
                "file": "data/source-articles/",
                "entity": None,
            }],
            "ambiguous": False,
            "warnings":  warnings,
        }

    # ── 6d. Deferred idea ("come back to this later") ──────────────────────
    if _contains_any(note, DEFERRED_IDEA_KEYWORDS):
        return {
            "note": note,
            "destinations": [{
                "type": "deferred_idea",
                "file": "data/inbox.md",
                "entity": None,
            }],
            "ambiguous": False,
            "warnings":  warnings,
        }

    # ── 7. Raw capture ────────────────────────────────────────────────────
    if _url_only(note) or _contains_any(note, RAW_CAPTURE_KEYWORDS):
        return {
            "note": note,
            "destinations": [{
                "type": "raw_capture",
                "file": "inbox/",
                "entity": None,
            }],
            "ambiguous": False,
            "warnings":  warnings,
        }

    # ── 8. General note (fallback) ────────────────────────────────────────
    return {
        "note": note,
        "destinations": [{
            "type": "general_note",
            "file": "data/notes.md",
            "entity": None,
        }],
        "ambiguous": True,
        "warnings":  ["Could not classify — routed to data/notes.md"],
    }


# ── Main ──────────────────────────────────────────────────────────────────────

def parse_args():
    p = argparse.ArgumentParser(
        description="Classify a /remember note to its destination files. Read-only."
    )
    p.add_argument("--note", required=True,
                   help="The note text to classify.")
    p.add_argument("--repo-root", default=None,
                   help="Repository root. Defaults to cwd.")
    return p.parse_args()


def main():
    args = parse_args()

    repo_root = Path(args.repo_root) if args.repo_root else Path.cwd()

    networking_content = read_file(repo_root / "data" / "networking.md")
    pipeline_content   = read_file(repo_root / "data" / "job-pipeline.md")

    contacts           = load_contacts(networking_content)
    pipeline_companies = load_pipeline_companies(pipeline_content)
    dossier_slugs      = load_dossier_slugs(repo_root / "output")

    result = classify_note(args.note, contacts, pipeline_companies, dossier_slugs)

    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
