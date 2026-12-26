#!/usr/bin/env python3
"""
gen_pii_denylist.py — Generate the gitignored PII denylist used by check_public_pii.py.

Reads the canonical real-entity sources (data/networking.md contacts + interaction
log, data/job-pipeline.md company column, data/scan-targets.yaml, data/inbox.md and the
discovery queue tools/.company-queue.json, plus the
hand-maintained tools/.pii-manual-additions.txt for real entities that live only in
data/projects/, source articles, or the personal vault) and emits distinctive tokens that must
NEVER appear in a public-repo artifact (tests/, .claude/skills/, framework/, docs/,
root *.md, tool comments). Output: tools/.pii-denylist.txt (one token per line,
gitignored — the list itself is PII).

Design choices that keep the deterministic hook from false-positive hell:
  - Person names: only full "First Last" phrases (>=2 tokens). Distinctive, low FP.
    Bare first names are left to the semantic /audit-pii subagent pass.
  - Companies: multi-word names kept whole; single-word names kept ONLY if they are
    distinctive brand tokens, not ordinary English words. A company name that is also a
    common word (e.g. a firm named after an everyday noun) would match ordinary prose,
    so it is excluded here and caught by the subagent instead.
  - KEEP list: real employers/schools/public authors/generic products are public-safe
    per the PII boundary (feedback_nick_pii_redaction_boundary) — never denylisted.

Usage:
  PYTHONIOENCODING=utf-8 python3 tools/gen_pii_denylist.py [--repo-root PATH] [--dry-run]

Origin: 2026-06-11, promotion of feedback_generalize_examples_in_public_artifacts
to hook tier (the user requested the hook + subagent audit).
"""
import argparse
import json
import re
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from vault_paths import main_checkout  # noqa: E402
from slug import slugify as _slugify  # noqa: E402

OUTPUT_REL = "tools/.pii-denylist.txt"
AMBIGUOUS_REL = "tools/.pii-denylist-ambiguous.txt"
RETIRED_REL = "tools/.pii-denylist-retired.txt"
TARGET_WORDS_REL = "tools/.pii-denylist-targetwords.txt"
MANUAL_REL = "tools/.pii-manual-additions.txt"
QUEUE_REL = "tools/.company-queue.json"   # written by company_queue.py

MANUAL_TEMPLATE = """# Hand-maintained PII additions — GITIGNORED, do not commit.
#
# WHY THIS FILE EXISTS: the generator's automatic sources are data/networking.md,
# data/job-pipeline.md and data/scan-targets.yaml. A real person or company that
# exists ONLY in data/projects/, a source article, a reflection, or the personal
# vault is invisible to all three, so the deterministic hook cannot protect them.
# Routing them through networking.md just for coverage would pollute the job-search
# roster with people who are not job-search contacts.
#
# FORMAT: one name or company per line. Blank lines and # comments ignored.
#   [block]      (default) exact-phrase match, BLOCKS the write.
#   [ambiguous]  WARN-only tier, for a single word that is also ordinary English.
#
# Entries here are MERGED on every regen; this file is never overwritten.
#
# SECTION ORDER IS DELIBERATE: [block] is LAST so appending a line to the end of the
# file -- the obvious thing to do -- lands it in the STRICTER tier. An earlier draft
# ended with [ambiguous], so a naive append silently became WARN-only, and a
# PreToolUse WARN is never surfaced by Claude Code. The entry would have looked added
# and protected nothing.

[ambiguous]

[block]
"""

# Public-safe entities — real employers, schools, public-figure authors, generic
# products. These appear legitimately in public skill/framework docs. Lowercased.
KEEP = {
    "zuora", "mckinsey", "tuck", "duke", "yahoo", "espn", "yahoo sports",
    "notion", "stripe", "anthropic", "google", "github", "openai", "linkedin",
    "ali rohde", "ryan holiday", "molly graham", "raphael", "daily stoic",
    "claude", "granola", "wispr", "obsidian", "vercel", "neon",
    # A recruiter marketplace, not a hiring target. Named in a tracked template and its
    # filename since 2026-07; the owner ruled it public-safe on 2026-10-12.
    "paraform",
    # Ruled public-safe by the owner on 2026-10-13. The first is a search tool this repo
    # calls by name in a dozen tracked files; the other three are ordinary words that
    # reached the ambiguous tier as parts of longer names and accounted for 117 of the
    # 220 (file, token) pairs a whole-tree sweep still reported. A multi-word name that
    # contains one of them is unaffected: the full phrase still blocks.
    "exa", "first", "loop", "deep",
}


def owner_keep(root: Path) -> set[str]:
    """The repo owner's own surname, lowercased, from data/profile.md's Name line (empty
    when there is no readable profile or Name line). Public by construction: it is the git
    author name and appears in README.md, docs/getting-started.md and CHANGELOG.md among 40
    tracked files. It reaches person_components the moment a contact who shares the owner's
    surname is added to networking.md, which promotes the bare surname to BLOCK and puts
    all 40 of those public files one edit away from a refusal. Same shape as the
    fictional-cast incident documented below. The FULL phrase (a first name plus the
    surname) is unaffected and still blocks: only the bare surname is exempted, via the KEEP
    check inside is_distinctive_single. Read at run time, never written here, so the code
    names no owner (S1 2026-11-29)."""
    import facts   # imported here: the PreToolUse hooks import this module's lists
    try:
        name = facts.profile_field(facts.read_profile(Path(root)), "Name")
    except facts.Unreadable:
        return set()
    parts = re.findall(r"[^\W\d_][\w'-]*", name)
    return {parts[-1].lower()} if len(parts) > 1 else set()

# The repo's own FICTIONAL CAST, used across public skill docs, examples/ and test
# fixtures. Declared fictional in examples/README.md and relied on by person_components'
# first-name rule above.
#
# These must never reach the denylist, and the path by which they can is not hypothetical:
# on 2026-09-02 `data/networking.md` was found to contain a demo interaction logged against
# a cast persona. The harvester cannot tell a demo row from a real contact -- both are
# `### Name — Company` -- so fixing the status-prefix bug promoted a fictional surname to
# BLOCK and the always-on hook immediately blocked three legitimate public files, including
# the examples README that DEFINES the persona.
#
# Excluded by NAME here rather than by trying to detect demo rows: the cast is a short,
# known, declared list, and a heuristic that guesses which log entries are real would fail
# in the dangerous direction.
def _declared_sample_persona(root: Path) -> set[str]:
    """The persona `examples/README.md` DECLARES fictional, read from the file itself.

    Derived, not hand-listed. The rule this implements
    (feedback_check_fictional_persona_before_scrubbing) prescribes harvesting from
    `examples/`, and for good reason: a hardcoded roster is the same shape as the
    hand-maintained plist array that let mutation-sweep go uninstalled for weeks. If the
    example persona is ever renamed, this follows; a literal set would silently stop
    protecting the new name and start protecting a name nobody uses.
    """
    readme = root / "examples" / "README.md"
    try:
        head = readme.read_text(encoding="utf-8", errors="ignore").splitlines()[0]
    except (OSError, IndexError):
        return set()
    m = re.match(r"^#\s*Example Data\s*[—–-]\s*(.+?)\s*\(Fictional\)\s*$", head, re.I)
    return {m.group(1).strip().lower()} if m else set()


# Cast members that appear only in skill docs and test fixtures, so no file declares them
# the way examples/README.md declares the sample persona. Kept explicit and SHORT; the
# declared persona above is derived so the list cannot rot silently around the one name
# that actually ships in examples/.
_FIXTURE_CAST = {
    "jordan lee", "sarah chen", "casey doe", "casey morgan",
    "sam carter", "alex chen",
    # Added 2026-09-02. A fixture name used by the act_apply contact-add tests reached
    # data/networking.md as a real-looking `### Name — Company` section, was harvested
    # here, and then BLOCKED the three public files that legitimately use it as a
    # placeholder, including the skill doc that documents the command.
    #
    # Deleting the row from networking.md does NOT undo that: merge_retired() folds
    # .pii-denylist-retired.txt back in on every run, so any name ever harvested is
    # ratcheted in permanently. The ratchet is correct for real entities and exactly
    # wrong for fixtures, so the exclusion has to live here and the retired file had
    # to be purged by hand once.
    #
    # A second fixture caught in the same block shared a name with a real person in
    # output/. It is deliberately NOT excluded here: that would have silently retired
    # a real person's gate protection forever. The FIXTURE was renamed to `casey doe`
    # instead. Rename the fixture, never widen the guard.
    "alex park",
}


def fictional_cast(root: Path | None = None) -> set[str]:
    return _FIXTURE_CAST | _declared_sample_persona(root or Path.cwd())


# Module-level snapshot for callers that do not thread a root through. Recomputed per run
# in main(); this default keeps the surname helper usable at import time.
FICTIONAL_CAST = fictional_cast(Path(__file__).resolve().parents[1])
FICTIONAL_SURNAMES = {n.split()[-1] for n in FICTIONAL_CAST if " " in n}

# Generic glue / industry-suffix words. A single-token company name that is just one
# of these (or, via the system dictionary, any ordinary English word) is excluded from
# the deterministic denylist and left to the semantic subagent audit. The dictionary is
# the primary filter for word-like company names; this set only covers generic terms a
# dictionary might miss. Deliberately holds NO real company names (that would itself be PII).
STOPWORDS = {
    "the", "a", "an", "of", "and", "co", "inc", "ai", "labs", "health",
    "care", "agents", "robotics", "ventures", "capital", "partners", "group",
    # MODERN TECHNICAL VOCABULARY, added 2026-09-15. `/usr/share/dict/words` is the classic
    # Unix word list and predates most computing terms -- measured against its 234,456
    # entries, neither "byte" nor "bytes" is present. The dictionary is the PRIMARY filter
    # keeping ordinary words off the BLOCK tier, so it has a blind spot exactly where this
    # repo's own prose lives, and a one-token component of a two-token company name slips
    # through it onto BLOCK. Live case 2026-09-15: a pre-push scan blocked on FOUR files
    # that merely discuss byte counts, in ordinary sentences and a JSON key. The parent
    # two-token company name stays on BLOCK and is unaffected; only the generic component
    # is excluded. This set exists for precisely this -- "generic terms a dictionary might
    # miss". Add only tokens MEASURED absent from the dictionary, never assumed.
    "byte", "bytes",
}
# REMOVED 2026-08-19: one entry here was a REAL pipeline company (present in both
# job-pipeline.md and networking.md). Suppressing it kept it out of BOTH the block
# denylist and the ambiguous tier, so the always-on hook would not have stopped that
# company's name reaching a public artifact. It is not in the system dictionary, so with
# the suppression gone it qualifies as distinctive and lands on the BLOCK tier.
#
# Found by the /audit-pii semantic pass. The deterministic layer could not find it BY
# CONSTRUCTION: the hole was in the deterministic layer itself.
#
# The token is deliberately NOT named here. The first draft of this very comment spelled
# it out, which put the company into this public file and tripped the hook the fix had
# just repaired -- documenting a leak must not re-commit it. The live check is the
# data-driven test in tests/scripts/test_gen_pii_stopwords_guard.py, not a name here.


SYSTEM_DICT = Path("/usr/share/dict/words")


def slugify(name: str) -> str:
    """The output/<slug> form of a name (slug.py), a distinct denylist-evasion surface from
    the space-separated name-forms, per feedback_denylist_needs_slug_forms_not_just_names."""
    return _slugify(name)


def read_file(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (FileNotFoundError, PermissionError):
        return ""


def load_dictionary() -> set[str]:
    """Lowercased English words from the system dictionary, for filtering single-word
    company names that are ordinary words (would false-positive against prose). Empty
    set if the dictionary is unavailable — callers fall back to STOPWORDS only."""
    try:
        return {w.strip().lower() for w in SYSTEM_DICT.read_text(encoding="utf-8").splitlines() if w.strip()}
    except (FileNotFoundError, PermissionError):
        return set()


def parse_networking_names(content: str) -> set[str]:
    """Full person names from the contacts table (col 0) and ### interaction headers."""
    names: set[str] = set()
    for line in content.splitlines():
        # Contacts table rows: | Name | Company | Role | ...
        if line.startswith("|"):
            cols = [c.strip() for c in line.strip("|").split("|")]
            if cols and cols[0] and cols[0].lower() not in ("name", "---") and not cols[0].startswith("--"):
                names.add(cols[0])
        # Interaction-log subsection headers: ### Name — Company
        m = re.match(r"^###\s+(.+?)(?:\s+[—–|]\s+.+)?$", line)
        if m:
            names.add(_strip_status_prefix(m.group(1).strip()))
    return names


def _strip_status_prefix(value: str) -> str:
    """Drop a leading `[ARCHIVED]`-style status tag from a header.

    Without this the captured name is `[ARCHIVED] First Last`, which matches nothing, so
    the real name reaches no tier at all. Seven headers carried one on 2026-09-02 and the
    contact in the first of them was on no denylist tier.
    """
    return re.sub(r"^\[[^\]]{1,24}\]\s*", "", value).strip()


def parse_networking_companies(content: str) -> set[str]:
    """Company names from the RIGHT half of a `### Name — Company` header.

    `parse_networking_names` keeps only group(1) and discards this half by design, so a
    company that appears only in an interaction-log header reached NO tier. On 2026-09-02
    that was 179 headers, and one of those companies was sitting in a tracked public file
    as a test fixture while the deterministic scan reported the tree clean.

    These route to the AMBIGUOUS/WARN tier, not BLOCK: they are parsed out of prose-shaped
    headers rather than a structured column, so the extraction is less trustworthy than
    `parse_pipeline_companies`, and a false BLOCK on an always-on PreToolUse hook stops
    real work. /audit-pii Step 1 is the reader that makes this tier visible.
    """
    out: set[str] = set()
    for line in content.splitlines():
        m = re.match(r"^###\s+.+?\s+[—–|]\s+(.+?)\s*$", line)
        if not m:
            continue
        company = _strip_status_prefix(m.group(1))
        # Trailing parentheticals and trailing punctuation are annotation, not the name.
        company = re.sub(r"\s*\([^)]*\)\s*$", "", company).strip(" .,;:-")
        if len(company) >= 3:
            out.add(company)
    return out


def parse_inbox_companies(content: str) -> set[str]:
    """Company names from `data/inbox.md` agent-drip COMPANY blocks.

    ADDED 2026-09-14, after two real companies reached public test fixtures and neither
    was on ANY tier of this list -- not block, not ambiguous, not retired. Both had been
    surfaced by the discovery drip and existed only in `data/inbox.md`, which was not a
    source here, so the always-on hook was not failing to catch them: it was never
    looking. `/audit-pii`'s semantic pass caught them at staging, by hand.

    The inbox is the LARGEST uncovered surface in the system by count -- the drip has
    written ~130 distinct company names into it -- and it is upstream of the pipeline by
    construction: a company appears here first, and only enters `job-pipeline.md` if the user
    promotes it. Harvesting only the pipeline therefore covered companies precisely from
    the moment the user got interested, and left every researched-but-not-promoted one
    uncovered, which is the population most likely to end up in a test fixture as a
    "realistic example".

    Scoped to blocks whose header ends `(company)`. The sibling `(person)` blocks are
    deliberately NOT harvested here: per the module's design rules a person contributes a
    full "First Last" phrase or nothing, and drip person-entries are unreviewed scrapes
    that have carried wrong data before (a 2026-08-17 drip stamped one company's HQ onto
    people who were eight time zones away). Routing unreviewed names into a BLOCK list
    would turn a scraping error into a false positive on every future write.
    """
    companies: set[str] = set()
    in_company_block = False
    for line in content.splitlines():
        if line.startswith("## "):
            in_company_block = "(company)" in line.lower()   # a header is never a bullet
        if not in_company_block:
            continue
        m = re.match(r"\s*-\s+\*\*(.+?)\*\*", line)
        if m:
            name = m.group(1).strip()
            if name:
                companies.add(name)
    return companies


def queue_companies(root: Path) -> set[str]:
    """Company names from the discovery queue, pending and decided. Discovery output moved there
    from data/inbox.md (d5f595e0, efb64088) and this list was not changed with it. A missing
    queue gives nothing; a broken one raises. Person rows stay out, as in the inbox. The file is
    read here and not through company_queue: todo_write imports this module, so that import
    would add three modules to what the guards load."""
    try:
        data = json.loads((root / QUEUE_REL).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return set()
    return {r["name"].strip() for r in data["pending"] + data["decided"]
            if r.get("entity") == "company" and r.get("name")}


def parse_pipeline_companies(content: str) -> set[str]:
    """Company names from the pipeline table (col 0)."""
    companies: set[str] = set()
    for line in content.splitlines():
        if not line.startswith("|"):
            continue
        cols = [c.strip() for c in line.strip("|").split("|")]
        if cols and cols[0] and cols[0].lower() not in ("company", "---") and not cols[0].startswith("--"):
            companies.add(cols[0])
    return companies


def _clean_company(company: str) -> str:
    """A company cell as a bare name: markdown emphasis and a trailing parenthetical
    are annotation, not the name. Same cleaning build_denylist applies inline."""
    clean = company.strip().strip("*").strip()
    return re.sub(r"\s*\(.*\)$", "", clean).strip()


def parse_pipeline_target_names(content: str) -> set[str]:
    """The target-name allowlist: cleaned names from the pipeline's Company column.

    WHY THIS IS NOT parse_pipeline_companies. That function takes column 0 of every
    table row in the file, which is fine for a source whose tokens still pass through
    the ordinary-word filter. This set BYPASSES that filter (see is_allowlisted_target),
    so its source has to be exactly the Company column: a table whose header's first
    cell is not `Company` contributes nothing, and a summary table added to the file
    later cannot turn its row labels into BLOCK tokens.

    Active and archived rows both count. A closed company's name is still in whatever
    public file was written while it was live.
    """
    names: set[str] = set()
    in_company_table = False
    prev_was_row = False
    for line in content.splitlines():
        if not line.startswith("|"):
            in_company_table = False
            prev_was_row = False
            continue
        cols = [c.strip() for c in line.strip("|").split("|")]
        first = cols[0] if cols else ""
        if not prev_was_row:
            # First row of a table is its header.
            in_company_table = first.lower() == "company"
            prev_was_row = True
            continue
        if not in_company_table or not first or first.startswith("--"):
            continue
        name = _clean_company(first)
        if name:
            names.add(name)
    return names


def is_allowlisted_target(clean: str, targets) -> bool:
    """Is this single-token company name on the real target list?

    THE GAP THIS CLOSES (feedback_pii_denylist_drops_common_word_company_names, 5 fires
    from 2026-08-26 to 2026-09-15). BLOCK membership for a single-token company was
    decided by a dictionary lookup alone, and that one decision failed in both
    directions: a target whose name is an ordinary word went to the WARN tier, which
    reaches nobody on the write path, and each attempt to tighten the lookup either put
    ordinary English on BLOCK or moved another real target off it. The dictionary cannot
    tell a company from a noun. The pipeline can: a name in its Company column is a
    target by construction.

    An explicit list from the target column, not a cleverer classifier. The 2026-09-01
    work tried a general rule (split a compound into two dictionary words) and it
    dissolved a legitimate brand the same hour.

    Bypasses the DICTIONARY test only. The length floor, STOPWORDS and KEEP still apply:
    KEEP is public-safe by decision, and a name under four characters matches too much
    as a whole word to block on.

    Exact, case-sensitive membership, because the hook matches case-sensitively: the
    token emitted is the name as written in the pipeline. No lowercase or slug form is
    emitted for an allowlisted name (see build_denylist).
    """
    t = clean.strip().lower()
    if len(t.split()) != 1 or len(t) < 4 or t in STOPWORDS or t in KEEP:
        return False
    return clean.strip() in targets


# Closed-compound sector words the system dictionary omits. They are not brand names and
# must never BLOCK on their own: "<Something> Healthcare" is a naming convention, not an
# identifier. Kept as an explicit list because the general rule that would derive it
# (split into two dictionary words) also dissolves real brands - see _is_ordinary_word.
INDUSTRY_WORDS = {
    "healthcare", "healthtech", "fintech", "biotech", "edtech", "insurtech", "adtech",
    "medtech", "proptech", "agtech", "cleantech", "deeptech", "martech", "regtech",
    "hardware", "software", "wellness", "marketplace", "ecommerce", "workflow",
    # Ordinary operations vocabulary the dictionary omits (owner ruling, 2026-10-06: "should be
    # added to the list of okay words"). An ordinary word belongs here, not in STOPWORDS:
    # STOPWORDS drops a token from every tier, including the pipeline-target allowlist,
    # while this set only marks it as ordinary English. The plural rule covers the -s form.
    "runbook",
}


def is_distinctive_single(token: str, dictionary: set[str]) -> bool:
    """A single-word token is safe to denylist only if it is a distinctive brand name,
    not a common English word (which would match ordinary prose in skill/framework docs)."""
    t = token.strip().lower()
    if len(t) < 4 or t in STOPWORDS or t in KEEP:
        return False
    # Tokens with a digit, dot, or internal capital are obviously brandish (e.g.
    # "7x.ai", "FooBar.ai", "LocateThing") — always distinctive regardless of the dictionary.
    if any(ch.isdigit() for ch in token) or "." in token or re.search(r"[a-z][A-Z]", token):
        return True
    return not _is_ordinary_word(t, dictionary)


def _is_ordinary_word(t: str, dictionary: set[str]) -> bool:
    """Is `t` ordinary English, allowing for what the system dictionary leaves out?

    THE DICTIONARY IS NOT A WORD LIST. /usr/share/dict/words holds singulars and omits
    closed compounds, so a bare `t in dictionary` test called ordinary plurals and sector
    compounds distinctive brand tokens. Measured 2026-09-01 across all 522 tracked
    public files: 7 BLOCK hits, 6 of them this exact shape, firing on the repo's own
    documentation. A gate that cries wolf on its own docs is a gate that gets bypassed.

    Plurals get a general rule: strip a trailing "s"/"es" and re-test, requiring the stem
    to be >= 4 characters so "Labs" does not become "Lab" by accident.

    CLOSED COMPOUNDS DO NOT. A split-into-two-dictionary-words test was written and
    REJECTED the same day: "Northwind" is "north" + "wind", both ordinary words, and the
    rule dissolved the repo's own placeholder brand. Nothing structural separates a
    compound brand from a compound common noun, so the compounds that actually appear here
    are named explicitly in INDUSTRY_WORDS. A short honest list beats a general rule that
    silently deletes coverage.
    """
    if t in dictionary or t in INDUSTRY_WORDS:
        return True
    # Stem floor of 3, not 4: a 4-letter plural of a 3-letter word (the "<X>s" shape) is
    # the common case and a floor of 4 silently skipped every one of them.
    for suffix in ("es", "s"):
        if t.endswith(suffix) and len(t) - len(suffix) >= 3:
            if t[: -len(suffix)] in dictionary or t[: -len(suffix)] in INDUSTRY_WORDS:
                return True

    # VERB INFLECTIONS, added 2026-09-03. The dictionary holds BASE FORMS, so "deploy"
    # is present and "deployed" is not -- and the plural rule above does not reach an
    # -ed/-ing form. Every one of them was therefore judged a distinctive brand token
    # and promoted to hard BLOCK, which made the gate fire on this repo's own prose.
    # Live consequence: the first real push through the repaired pre-push hook was
    # refused because two tracked public files use an ordinary past-tense verb.
    #
    # Bounded on purpose, in the spirit of the compound-word decision above: a short
    # honest list of real inflections, not a general stemmer that would dissolve
    # genuine brands. Each candidate keeps the same stem floor of 3.
    #
    #   deployed  -> deploy      (strip "ed")
    #   curated   -> curate      (strip "d", verb already ends in e)
    #   deploying -> deploy      (strip "ing")
    #   curating  -> curate      (strip "ing", restore the dropped e)
    candidates = []
    for suffix in ("ed", "d", "ing"):
        if t.endswith(suffix):
            stem = t[: -len(suffix)]
            if len(stem) >= 3:
                candidates.append(stem)
                if suffix == "ing":
                    candidates.append(stem + "e")
    for stem in candidates:
        if stem in dictionary or stem in INDUSTRY_WORDS:
            return True
    return False


# Words that carry no identifying weight on their own. A company is routinely "<Name> AI"
# or "<Name> Labs", and promoting the suffix alone would fire on most files in this repo -
# which is how a gate stops being trusted and starts being bypassed.
CORPORATE_SUFFIXES = {
    "ai", "inc", "llc", "ltd", "co", "corp", "corporation", "company", "labs", "lab",
    "group", "technologies", "technology", "tech", "systems", "software", "solutions",
    "services", "holdings", "partners", "ventures", "capital", "global", "digital",
    "media", "networks", "studio", "studios", "works", "collective", "io", "com",
}


def company_components(company: str, dictionary: set[str]) -> tuple[list[str], list[str]]:
    """Split a multi-token company into (block_worthy, warn_worthy) component tokens.

    THE GAP THIS CLOSES (2026-09-01). A multi-token company was emitted only as the whole
    phrase plus its slug. `find_pii` matches a phrase literally, so a public file naming
    ONE word of a two-word company was not a hit -- which is exactly how a real pipeline
    company reached a public framework file with the always-on hook enabled. 171 of 470
    entries were multi-token, so the exposure was general, not a one-off.

    The tier split is the whole design. A distinctive component (not in the dictionary,
    not a corporate suffix) is safe to BLOCK. An ordinary-English component goes to the
    WARN tier instead: blocking it would fire on ordinary prose, and dropping it is what
    made the leak invisible in the first place.
    """
    block, warn = [], []
    for tok in re.split(r"[^A-Za-z0-9]+", company):
        if len(tok) < 4 or tok.lower() in CORPORATE_SUFFIXES or tok.lower() in KEEP:
            continue
        (block if is_distinctive_single(tok, dictionary) else warn).append(tok)
    return block, warn


def person_components(name: str, dictionary: set[str]) -> list[str]:
    """The BLOCK-worthy component tokens of a person's name: the SURNAME only.

    Never the first name. This repo's public docs run on a fictional cast -- Sarah Chen,
    Jordan Lee, Priya Anand -- and a real contact who shares a first name with any of them
    would turn every placeholder into a block. The surname carries the identifying weight
    anyway, and a surname that is also an ordinary word (Brown, Field, Baker) is filtered
    by the same distinctiveness test the rest of this module uses.
    """
    toks = [x for x in re.split(r"[^A-Za-zÀ-ÿ'\-]+", name) if x]
    if len(toks) < 2:
        return []
    # Covers the whole fictional cast too: every multi-word cast name ends in one of
    # these surnames, and a one-word name returned above.
    if toks[-1].lower() in FICTIONAL_SURNAMES:
        return []
    # No length or KEEP guard here on purpose: is_distinctive_single already rejects both
    # (< 4 chars, and anything in KEEP). Restating them produced a branch that could be
    # inverted with no observable effect - a mutant nothing could kill, which is a guard
    # that is not doing work.
    return [toks[-1]] if is_distinctive_single(toks[-1], dictionary) else []


def build_denylist(names: set[str], companies: set[str], dictionary: set[str],
                   targets=frozenset()) -> list[str]:
    """BLOCK-tier tokens. `targets` is the pipeline Company-column allowlist
    (parse_pipeline_target_names); empty, the default, means no bypass."""
    out: set[str] = set()

    for name in names:
        clean = name.strip().strip("*").strip()
        # Drop trailing parentheticals / qualifiers
        clean = re.sub(r"\s*\(.*\)$", "", clean).strip()
        if not clean or clean.lower() in KEEP or clean.lower() in FICTIONAL_CAST:
            continue
        tokens = clean.split()
        # Only keep multi-token full names — distinctive, low false-positive risk.
        if len(tokens) >= 2 and all(re.match(r"^[A-Za-zÀ-ÿ.'\-]+$", t) for t in tokens):
            out.add(clean)
            # Slug-form variant (path-embedded, e.g. output/<slug>/, data/people/<slug>.md).
            slug = slugify(clean)
            if slug and slug not in KEEP:
                out.add(slug)
            # Surname on its own: a public file citing "<Surname>'s actual title" is the
            # same leak as one citing the full name, and the phrase matcher misses it.
            out.update(person_components(clean, dictionary))

    for company in companies:
        clean = company.strip().strip("*").strip()
        clean = re.sub(r"\s*\(.*\)$", "", clean).strip()
        if not clean or clean.lower() in KEEP or clean.lower() in FICTIONAL_CAST:
            continue
        tokens = clean.split()
        if len(tokens) >= 2:
            # Multi-word company — keep whole phrase (still skip if every word is a stopword)
            if not all(t.lower() in STOPWORDS for t in tokens):
                out.add(clean)
                slug = slugify(clean)
                if slug and slug not in KEEP:
                    out.add(slug)
                # Distinctive components ADD to the phrase, never replace it: dropping
                # the phrase would stop catching files that spell the name in full.
                block_parts, _ = company_components(clean, dictionary)
                out.update(block_parts)
        elif is_distinctive_single(clean, dictionary):
            out.add(clean)
            slug = slugify(clean)
            if slug and slug not in KEEP:
                out.add(slug)
        elif is_allowlisted_target(clean, targets):
            # An ordinary English word that is also a real target. The name AS WRITTEN
            # only: the slug of an ordinary word is that word in lowercase, and blocking
            # it would refuse the common noun in every sentence that uses it.
            out.add(clean)

    return sorted(out, key=lambda s: (s.lower(), s))


def build_ambiguous_list(companies: set[str], dictionary: set[str],
                         targets=frozenset()) -> list[str]:
    """Single-token company names that ARE ordinary English words.

    These are deliberately excluded from the BLOCK denylist: matching them would
    false-positive on ordinary prose (a "summit" in a sentence, a "patch" in a code
    comment). But excluding them entirely is what let a live pipeline company reach
    six public files while every one of its contacts was correctly
    denylisted.

    So they get a second tier: WARN, not BLOCK.

    CITATION CORRECTED 2026-08-14 -- this docstring previously read "Per
    feedback_warn_vs_block_hook_design -- reserve BLOCK for unambiguous violations,
    WARN for judgment calls. The human decides; the hook only refuses to stay silent."
    That is the rule's SUPERSEDED form, and the last clause is false. The rule's
    2026-05-28 correction states that a PreToolUse WARN (exit 0 + stderr) is NOT
    surfaced by Claude Code at all -- see tools/HOOK_AUTHORING.md L77. So on the
    PreToolUse write path this tier detects and informs nobody: a real pipeline
    company reached two public files on 2026-08-14 with the hook warning correctly
    into a void, caught by hand at staging rather than by the guard.

    Why the paraphrase was wrong: the memory file had been archived and deleted while
    13 tools/*.py still cited it, so the correction was unreachable at build time.
    Restored 2026-08-14 as memory/feedback_warn_vs_block_hook_design.md.

    WHERE THIS TIER IS ACTUALLY READ: /audit-pii Step 1, which surfaces
    ambiguous_hits[] to a human. That is the tier's only functioning consumer.
    Whether it should ALSO block on the public-artifact write path is an open
    decision (see feedback_warn_tier_is_invisible_so_it_is_not_a_tier); behavior is
    deliberately unchanged here.
    """
    out = set()
    for company in companies:
        clean = company.strip().strip("*").strip()
        if not clean:
            continue
        if " " in clean:
            # The PHRASE is distinctive enough for BLOCK and is emitted there. Its
            # ordinary-English COMPONENTS are not, and used to be emitted nowhere at all
            # -- the 2026-09-01 gap. They land here so /audit-pii still sees them, rather
            # than being blocked (which would fire on ordinary prose) or dropped (which
            # is what made the leak invisible).
            _, warn_parts = company_components(clean, dictionary)
            out.update(w for w in warn_parts
                       if w.lower() not in STOPWORDS and w.lower() not in KEEP)
            continue
        if is_distinctive_single(clean, dictionary):
            continue  # already in the BLOCK tier
        if is_allowlisted_target(_clean_company(clean), targets):
            continue  # an ordinary word, but a real target: BLOCK tier, not here
        if clean.lower() in STOPWORDS or clean.lower() in KEEP:
            continue
        out.add(clean)
    return sorted(out)


# What a Company cell or header holds when nobody has filled it in. Lowercased.
PLACEHOLDER_CELLS = {"todo", "tbd", "unknown", "none", "n/a"}


def ambiguous_tier(from_companies: list[str], from_networking: set[str],
                   dictionary: set[str], targets=frozenset()) -> list[str]:
    """The WARN tier: build_ambiguous_list's output plus the networking-header harvest.

    An allowlisted target that also appears in a networking header is dropped, or the
    header harvest would put it back on the tier it was just promoted from.

    The header harvest is filtered through KEEP (added 2026-10-13). It used
    to bypass it, so names ruled public-safe and the placeholder a blank
    header carries reached this tier: 113 of the 333 (file, token) pairs a whole-tree
    sweep reported on that day were KEEP names or placeholders.
    """
    # STOPWORDS is deliberately NOT applied to the header harvest. A value in the company
    # position of a header is a company, and one spelled like a generic word would leave
    # every tier. build_ambiguous_list applies it to pipeline names, which the data-driven
    # stopwords guard test covers; nothing covers this source.
    def noise(c: str) -> bool:
        return c.lower() in KEEP or c.lower() in PLACEHOLDER_CELLS
    return sorted(
        c for c in set(from_companies) | set(from_networking)
        if not noise(c)
        and (is_distinctive_single(c, dictionary) or not is_allowlisted_target(c, targets)))


def merge_retired(tokens: list[str], retired_path: Path) -> list[str]:
    """Union `tokens` with every token this generator has emitted before.

    THE GAP THIS CLOSES (2026-09-01). The denylist is rebuilt from CURRENT data/ on every
    run, so the moment a company leaves scan-targets.yaml it loses its protection -- while
    its name stays in whatever public files were written while it WAS a target. Measured
    that day: a company retargeted away a week earlier sat in two files on the public
    remote, on neither tier, because the generator had already forgotten it.

    Coverage has to outlive the pursuit. The name in the public file does not disappear
    when the row does.

    Hand-editable ON PURPOSE. Sticky accumulation with no way out means one bad token
    poisons the gate forever, so the file is a plain sorted list: delete a line and it
    stays deleted. A missing file is a first run, not an error -- raising here would stop
    the denylist being built at all, which fails the gate open.
    """
    keep = set(tokens)
    try:
        for line in Path(retired_path).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                keep.add(line)
    except (FileNotFoundError, PermissionError, IsADirectoryError):
        pass
    return sorted(keep, key=lambda s: (s.lower(), s))


def record_retired(tokens: list[str], retired_path: Path) -> None:
    """Append this run's tokens to the retired file, deduplicated and sorted.

    Written on the way OUT so the next run inherits them. Sorted so the diff of a
    gitignored file a human is expected to prune by hand stays readable.
    """
    merged = merge_retired(list(tokens), retired_path)
    header = (
        "# Tokens the PII denylist generator has emitted at any point.\n"
        "# Merged into every rebuild so a company that leaves data/ keeps its coverage:\n"
        "# the row goes away, the name in the already-written public file does not.\n"
        "# Hand-prunable -- delete a line and it stays deleted. Gitignored.\n"
    )
    Path(retired_path).parent.mkdir(parents=True, exist_ok=True)
    Path(retired_path).write_text(header + "\n".join(merged) + "\n", encoding="utf-8")


def parse_scan_target_companies(path: Path) -> set[str]:
    """Company names from data/scan-targets.yaml, both companies: and rejected:.

    These are real companies the user is targeting or has reviewed, so they belong in
    the denylist. Rejected ones count too: he still looked at them, and a rejected
    name is just as likely to be reached for as a convenient test fixture.

    Origin 2026-08-12: a real Lane B target was used as a fixture name in a public
    test file and the deterministic hook did not block it, because this generator
    read only networking.md and job-pipeline.md. The whole target pool was invisible
    to the guard.

    Missing or malformed file degrades to an empty set rather than failing: the
    denylist must still generate from the other sources.
    """
    try:                       # a missing file raises here and degrades the same way
        import yaml
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception:
        return set()
    out: set[str] = set()
    for key in ("companies", "rejected"):
        for entry in (data.get(key) or []):
            if isinstance(entry, dict) and entry.get("name"):
                out.add(str(entry["name"]).strip())
    return out


def load_manual_additions(path: Path) -> tuple[set[str], set[str]]:
    """Read the hand-maintained additions file -> (block_tokens, ambiguous_tokens).

    A missing file is NOT an error: it is created from a template on first run so the
    affordance is discoverable, and an empty template yields two empty sets.
    """
    if not path.exists():
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(MANUAL_TEMPLATE, encoding="utf-8")
        except OSError:
            pass  # read-only checkout: the file is optional, never fatal
        return set(), set()

    block: set[str] = set()
    ambiguous: set[str] = set()
    section = block
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return set(), set()

    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        low = line.lower()
        if low == "[block]":
            section = block
            continue
        if low == "[ambiguous]":
            section = ambiguous
            continue
        section.add(line)
    return block, ambiguous


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", default=None)
    ap.add_argument("--dry-run", action="store_true",
                    help="Print the list as JSON instead of writing the file.")
    args = ap.parse_args()

    # A linked worktree has no data/ (gitignored) and every PII gate reads the MAIN checkout's
    # lists from one (check_public_pii.list_path), so a run started there reads and writes the
    # main checkout. A copy written into the worktree would be read by nothing (2026-11-17).
    root = main_checkout(Path(args.repo_root) if args.repo_root else Path.cwd())
    KEEP.update(owner_keep(root))
    networking = read_file(root / "data" / "networking.md")
    pipeline = read_file(root / "data" / "job-pipeline.md")

    names = parse_networking_names(networking)
    companies = parse_pipeline_companies(pipeline)
    companies |= parse_scan_target_companies(root / "data" / "scan-targets.yaml")
    # data/inbox.md is upstream of all three sources above: the drip writes a company here
    # first, and it reaches the pipeline or scan-targets only if the user promotes it. Without
    # this line every researched-but-unpromoted company was uncovered on every tier.
    # `read_file` returns "" for a missing inbox, so this degrades to a no-op rather than
    # failing the whole regeneration.
    companies |= parse_inbox_companies(read_file(root / "data" / "inbox.md"))
    try:
        companies |= queue_companies(root)
    except Exception as e:
        sys.exit(f"{QUEUE_REL} cannot be read, no list was written: {e!r}")
    dictionary = load_dictionary()
    # Names in the pipeline's Company column bypass the ordinary-word filter: they are
    # targets by construction, so a dictionary hit must not leave them on WARN only.
    #
    # They go to their OWN tier file, not into the BLOCK list. The hook matches that tier
    # with find_target_words, which skips a word that opens a sentence. Measured
    # 2026-10-12 on 647 tracked public text files with the 45 live names: put in the
    # plain BLOCK list they refused 11 files, 9 of them over the ordinary word
    # capitalised at the start of a sentence, including the two files edited on most
    # pushes. Keeping them out of the BLOCK list also keeps
    # test_the_BLOCK_tier_carries_no_ordinary_english_words true as written.
    targets = parse_pipeline_target_names(pipeline)
    tokens = build_denylist(names, companies, dictionary)
    target_words = sorted(
        set(build_denylist(names, companies, dictionary, targets)) - set(tokens))
    ambiguous = build_ambiguous_list(companies, dictionary, targets)
    # WARN tier, per the 2026-09-02 decision: harvested from prose-shaped headers, so less
    # trustworthy than the pipeline column, and a false BLOCK on an always-on hook is worse
    # than a missed WARN that /audit-pii Step 1 surfaces to a human anyway.
    ambiguous = ambiguous_tier(ambiguous, parse_networking_companies(networking),
                               dictionary, targets)

    # Hand-maintained additions merge LAST and bypass the distinctiveness filters on
    # purpose: a human put them there deliberately, so the generator must not
    # second-guess them the way it does an auto-parsed token.
    manual_block, manual_ambiguous = load_manual_additions(root / MANUAL_REL)
    manual_added = sorted(t for t in manual_block if t not in set(tokens))
    tokens = sorted(set(tokens) | manual_block)
    # Coverage outlives the pursuit: fold in every token ever emitted, then bank this
    # run's own so the next rebuild inherits them.
    retired_path = root / RETIRED_REL
    tokens = merge_retired(tokens, retired_path)
    ambiguous = sorted((set(ambiguous) | manual_ambiguous) - manual_block)
    # A hand-added BLOCK token outranks the sentence-aware tier.
    target_words = sorted(set(target_words) - manual_block)

    if args.dry_run:
        print(json.dumps({"count": len(tokens), "tokens": tokens,
                          "ambiguous_count": len(ambiguous), "ambiguous": ambiguous,
                          "target_words_count": len(target_words),
                          "target_words": target_words,
                          "manual_added": manual_added,
                          "manual_source": str(root / MANUAL_REL)},
                         indent=2, ensure_ascii=False))
        return

    out_path = root / OUTPUT_REL
    header = (
        "# PII denylist — GITIGNORED, do not commit.\n"
        "# Auto-generated by tools/gen_pii_denylist.py from networking.md + job-pipeline.md + scan-targets.yaml.\n"
        "# Consumed by tools/check_public_pii.py (deterministic hook). One token/phrase per line.\n"
        "# Regenerate after adding contacts/pipeline/scan-target rows. Hand-edits are overwritten on regen.\n"
    )
    out_path.write_text(header + "\n".join(tokens) + "\n", encoding="utf-8")

    # Bank this run's tokens AFTER the denylist is safely on disk. Doing it earlier would
    # let a crash between the two leave a retired file naming tokens no denylist carries.
    record_retired(tokens, retired_path)

    # Second tier: single-word company names that are ordinary English words.
    # WARN-only. Excluding them entirely is what let a live pipeline company reach six
    # public files while every one of its contacts was denylisted.
    amb_path = root / AMBIGUOUS_REL
    amb_header = (
        "# AMBIGUOUS PII tier — GITIGNORED, do not commit.\n"
        "# Single-token company names that are also ordinary English words, so matching\n"
        "# them would false-positive on prose. check_public_pii.py WARNs on these (exit 0),\n"
        "# it never BLOCKs.\n"
        "# NOTE: a PreToolUse exit-0 WARN is NOT surfaced by Claude Code (HOOK_AUTHORING.md\n"
        "# L77), so on the write path this tier reaches nobody. Its only functioning reader\n"
        "# is /audit-pii Step 1, which reports ambiguous_hits[] to a human. Treat a non-empty\n"
        "# ambiguous_hits[] there as requiring an explicit verdict, not as advisory noise.\n"
        "# See memory/feedback_warn_vs_block_hook_design.md (corrected 2026-05-28).\n"
    )
    amb_path.write_text(amb_header + "\n".join(ambiguous) + "\n", encoding="utf-8")

    # Third tier: ordinary-word names from the pipeline Company column, as written.
    tw_path = root / TARGET_WORDS_REL
    tw_header = (
        "# TARGET-WORD PII tier — GITIGNORED, do not commit.\n"
        "# Pipeline company names that are also ordinary English words, exactly as the\n"
        "# pipeline's Company column writes them. check_public_pii.py BLOCKs on these\n"
        "# case-sensitively and whole-word, except where the word opens a sentence.\n"
    )
    tw_path.write_text(tw_header + "\n".join(target_words) + "\n", encoding="utf-8")

    print(json.dumps({"status": "ok", "written": str(out_path), "count": len(tokens),
                      "ambiguous_written": str(amb_path), "ambiguous_count": len(ambiguous),
                      "target_words_written": str(tw_path),
                      "target_words_count": len(target_words),
                      "retired_written": str(retired_path),
                      "manual_added_count": len(manual_added),
                      "manual_added": manual_added},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
