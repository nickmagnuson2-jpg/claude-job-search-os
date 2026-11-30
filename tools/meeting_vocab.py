#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""meeting_vocab.py — the one place a Granola meeting is CLASSIFIED.

Extracted from granola_auto_debrief.py on 2026-08-19.

WHY: two orchestrators need this vocabulary — granola_auto_debrief.py (the launchd
job) and granola_cli.py (the interactive /granola-pull path). Before this module,
the CLI imported the rules FROM the 1149-line launchd script, so the interactive
path dragged in the whole scheduled-run module for a handful of functions. The
rules were never duplicated (there was one source of truth, correctly), but that
source lived inside a sibling orchestrator rather than in a module of its own.

This is the `tools/stage_vocab.py` shape named in CLAUDE.md: one module owns a
domain rule, every consumer imports it, and a guard test keeps a second copy from
appearing.

WHAT LIVES HERE: the sealed/personal/networking/unknown classifier, the sealed contact
allowlist and personal-project config loaders, the owner-identity list, and the
attendee/transcript predicates the classifier is built from.

SEALING NOTE: classification decides whether a meeting is sealed to the personal
vault. It is fail-closed by design — an unclassifiable meeting returns 'unknown'
and is persisted NOWHERE rather than guessed into a destination. Preserve that
property in any change here.
"""
import json
import os
import re
import sys
import unicodedata
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
# facts and vault_paths (the owner's name, read at import) resolve when this module is
# imported as tools.meeting_vocab too, not only as a script.
sys.path.insert(0, str(SCRIPT_DIR))
DEFAULT_REPO_ROOT = SCRIPT_DIR.parent

DEFAULT_OWNER_IDENTITY_CONFIG = DEFAULT_REPO_ROOT / "tools" / ".owner-identity.txt"
DEFAULT_PERSONAL_PROJECTS_CONFIG = DEFAULT_REPO_ROOT / "tools" / ".personal-projects.txt"
def _speaker_label(seg: dict) -> str:
    """Human-readable speaker label for one transcript segment.

    Granola's REST transcript sometimes returns `speaker` as a plain string
    ("Me", "Speaker A") and sometimes as a dict like
    {'source': 'microphone', 'diarization_label': 'Speaker A'}. The old code
    interpolated the segment's `speaker` value directly, so the dict form was
    stringified into every single line of the saved transcript:

        {'source': 'microphone', 'diarization_label': 'Speaker A'}: And then...

    That is unreadable, inflates the file by ~25%, and corrupts the voice corpus
    (the tier that exists precisely to be a clean record of what was said).

    The shape the REST API actually returns, measured 2026-08-24 against two live
    transcripts, is neither of the above:

        {'source': 'microphone', 'attribution': 'me'}
        {'source': 'speaker',    'attribution': 'them'}

    `source` is the AUDIO CHANNEL, not the person. `attribution` is the field
    carrying who spoke, and it maps onto the Me:/Them: convention every downstream
    consumer splits on.

    Measured across the whole saved corpus on 2026-08-24: 9,144 corrupted lines in
    25 files, in two shapes. 814 carry `attribution` alongside `source`, and that
    overlap establishes the mapping for the 8,330 that do not -- `microphone` (the
    local mic) always pairs with `me`, `speaker` (system audio) always pairs with
    `them`. So the channel IS recoverable to a person; it just is not the person,
    and must be translated rather than printed.

    Precedence: attribution -> diarization label -> plain-string speaker ->
    source-as-channel -> raw source -> 'Speaker'.
    """
    sp = seg.get("speaker")
    if isinstance(sp, dict):
        attribution = str(sp.get("attribution") or "").strip().lower()
        if attribution == "me":
            return "Me"
        if attribution == "them":
            return "Them"
        label = sp.get("diarization_label") or sp.get("label")
        if label:
            return str(label)
        source = str(sp.get("source") or "").strip().lower()
        if source == "microphone":
            return "Me"
        if source == "speaker":
            return "Them"
        return str(sp.get("source")) if sp.get("source") else "Speaker"
    if sp:
        return str(sp)
    return "Speaker"

def _profile_name(repo_root) -> str:
    """The owner's name from data/profile.md (the main checkout's, from a worktree),
    lowercased; '' when there is none. Read at run time so no owner name is in the code
    (S1 2026-11-29)."""
    import facts                      # imported here: facts imports this tree's modules
    from vault_paths import main_checkout
    try:
        return facts.owner_name(main_checkout(Path(repo_root))).strip().lower()
    except facts.Unreadable:
        return ""


def _load_owner_identifiers(config_path=None, repo_root=None) -> tuple:
    """Owner identifiers: the profile's Name line plus any gitignored private ones.

    Best-effort: a missing profile or an unreadable config degrades to what is left.
    """
    name = _profile_name(repo_root or DEFAULT_REPO_ROOT)
    ids = [name] if name else []
    path = config_path or DEFAULT_OWNER_IDENTITY_CONFIG
    try:
        for line in Path(path).read_text(encoding="utf-8-sig").splitlines():
            tok = line.strip().lower()
            if tok and not tok.startswith("#"):
                ids.append(tok)
    except OSError:
        pass
    return tuple(ids)
OWNER_IDENTIFIERS = _load_owner_identifiers()
# The old name, kept so granola_auto_debrief's import resolves until it switches.
NICK_IDENTIFIERS = OWNER_IDENTIFIERS
DEFAULT_SEALED_CONFIG = DEFAULT_REPO_ROOT / "tools" / ".sealed-meetings.txt"
def unclassified_reason() -> str:
    """Why a meeting classified "unknown", for the operator. A missing sealed-meeting config
    makes EVERY meeting unknown, and saying "no sealed signal" then would invite a --type
    override on a meeting that may be sealed (Fable r1 8.F2/10.F4).

    A missing file cannot be told apart from a lost one, so the guard stays and the message
    carries both branches, restore first (SU-23 and Fable r3 P0, 2026-11-29): a new user never
    had the file, while an owner whose file is lost, or absent because this runs from a linked
    worktree, must restore it and never create it empty, since an empty file seals nothing."""
    if load_sealed_meetings_config() is None:
        return ("the sealed-meeting config tools/.sealed-meetings.txt is not here, so no "
                "meeting is classified. If you had this file before (another checkout, the main "
                "checkout's tools/, or a backup), restore it; do not create it empty, because "
                "an empty file seals nothing. Create it empty only if you have never had "
                "meetings to keep private; to keep some private, list them in it (format in "
                "tools/meeting_vocab.py, load_sealed_meetings_config). It is gitignored")
    return "no attendees, no sealed signal, no project match"


def load_sealed_meetings_config(path=None) -> dict:
    """Load the gitignored sealed-meeting config.

    Format (one directive per line; '#' comments and blanks ignored):
      attendee: <name-or-email>   matched against meeting attendees (virtual sessions)
      name: <full name>           matched against transcript text (in-person sessions)
      keyword: <text>             matched as a substring of the lowercased title

    Returns {'attendees': set[str lowercased], 'names': list[str], 'keywords': list[str]}.

    A MISSING FILE RETURNS None, and classify_meeting then fails closed ('unknown',
    persisted nowhere). Since 2026-11-01 the title keywords live here too, because they
    name what a sealed meeting is and this repo is public; without the file there is no
    way to recognize one, so guessing 'networking' could post one to the inbox. An EMPTY
    file is a deliberate "no sealed meetings" and classifies normally.
    """
    path = Path(path) if path else DEFAULT_SEALED_CONFIG
    attendees: set = set()
    names: list = []
    keywords: list = []
    if not path.is_file():
        return None
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        # Codex r5 64.F1/66.F2: a config that exists but cannot be read is treated like a
        # missing one, so classification fails closed to 'unknown' instead of raising.
        return None
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        key, val = line.split(":", 1)
        key, val = key.strip().lower(), val.strip()
        if not val:
            continue
        if key == "attendee":
            attendees.add(val.lower())
        elif key == "name":
            names.append(val)
        elif key == "keyword":
            keywords.append(val.lower())
    return {"attendees": attendees, "names": names, "keywords": keywords}
def load_personal_projects_config(path=None) -> dict:
    """Load the gitignored personal-OS project allowlist.

    Format (one directive per line; '#' comments and blanks ignored). Directives
    attach to the most recent 'project:' header, so a file reads as blocks:

      project: <project-slug>
      attendee: <email-or-name>    matched against meeting attendees
      name: <full name>            matched against transcript text (in-person)
      title: <keyword>             matched as a substring of the meeting title

    Returns {'rules': [ {project, attendees:set, names:list, titles:list}, ... ]}
    in file order; the first matching rule wins. A missing file yields no rules,
    which preserves the pre-existing routing exactly.
    """
    path = Path(path) if path else DEFAULT_PERSONAL_PROJECTS_CONFIG
    rules: list = []
    if not path.is_file():
        return {"rules": rules}
    current = None
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        key, val = line.split(":", 1)
        key, val = key.strip().lower(), val.strip()
        if not val:
            continue
        if key == "project":
            current = {"project": val, "attendees": set(), "names": [], "titles": [],
                       "vault": None}
            rules.append(current)
            continue
        if key == "vault" and current is not None:
            # Destination seam. Personal-OS is the default, but work meetings are
            # not personal-OS under the synthesis-destination test, so a project
            # can name its own vault root and the collector follows it. Set this
            # per project rather than hardcoding, so standing up a work vault is a
            # config line rather than a migration.
            current["vault"] = str(Path(val).expanduser())
            continue
        # Directives before any 'project:' header have no home — ignore rather
        # than crash, so a malformed allowlist degrades instead of killing cron.
        if current is None:
            continue
        if key == "attendee":
            current["attendees"].add(val.lower())
        elif key == "name":
            current["names"].append(val)
        elif key == "title":
            current["titles"].append(val.lower())
    return {"rules": rules}
def match_personal_project(meeting: dict, pconfig: dict = None):
    """Return the personal-OS project slug this meeting belongs to, or None.

    Checks, per rule in file order: attendee identity, then a title keyword,
    then (only when the meeting has no attendees, the in-person case) a name in
    the transcript text. The transcript scan is deliberately scoped the same way
    the sealed one is: a call that HAS attendees is never routed on a passing
    mention of someone's name.
    """
    if not pconfig:
        return None
    title = str(meeting.get("title", "")).lower()
    attendees = [a for a in (meeting.get("attendees") or []) if isinstance(a, dict)]
    text = _transcript_text(meeting.get("transcript", "")).lower()

    for rule in pconfig.get("rules", []):
        for a in attendees:
            name = str(a.get("name", "")).lower()
            email = str(a.get("email", "")).lower()
            for ident in rule["attendees"]:
                if ident and (ident == email or ident == name or ident in name):
                    return rule["project"]
        if any(kw and kw in title for kw in rule["titles"]):
            return rule["project"]
        if not attendees:
            for full in rule["names"]:
                full_low = full.lower().strip()
                if full_low and full_low in text:
                    return rule["project"]
    return None
def _transcript_text(transcript) -> str:
    """Normalize a transcript (str or list of segment dicts) to plain text.

    Speaker labels are included — in a Granola transcript the speaker label may BE
    the sealed contact's name, which is exactly the in-person signal we want to catch.
    """
    if isinstance(transcript, list):
        parts = []
        for seg in transcript:
            if isinstance(seg, dict):
                # "Speaker: text", one per line. The colon and the line break are
                # load-bearing: speaker-position detection (see
                # _transcript_names_sealed_contact) needs to tell a speaker label from a
                # passing mention, and a space-joined blob erases that distinction.
                parts.append(f"{_speaker_label(seg)}: {seg.get('text', '')}")
            else:
                parts.append(str(seg))
        return "\n".join(parts)
    return transcript or ""
def _is_owner(attendee: dict) -> bool:
    name = str(attendee.get("name", "")).lower()
    email = str(attendee.get("email", "")).lower()
    return any(tok in name or tok in email for tok in OWNER_IDENTIFIERS)
def _attendee_is_sealed_contact(attendee: dict, config: dict) -> bool:
    name = str(attendee.get("name", "")).lower()
    email = str(attendee.get("email", "")).lower()
    for ident in config.get("attendees", set()):
        if ident and (ident == email or ident == name or ident in name):
            return True
    return False
def _transcript_names_sealed_contact(text: str, config: dict) -> bool:
    """Guard: does the transcript indicate a sealed contact was actually IN this session?

    Two tiers of evidence, because the two have very different false-positive rates:

    - **Full name anywhere** ("Inperson Contact") — strong. Coincidence is unlikely,
      so a passing mention counts.
    - **First name alone** — weak, and only counts at a SPEAKER-LABEL position
      (`Firstname:` at the start of a line). A first name is common enough that a
      passing mention proves nothing: on 2026-08-07 a sealed contact's first name appeared
      as an ordinary third party in a side-business transcript, and bare first-name
      matching sealed the entire business call into the sealed folder. In a real
      session the sealed contact speaks, so requiring the speaker position keeps the
      signal and drops the coincidences.
    """
    low = text.lower()
    for full in config.get("names", []):
        full_low = full.lower().strip()
        if not full_low:
            continue
        if full_low in low:
            return True
        first = full_low.split()[0]
        # Speaker label: the name followed by a colon, at the start of a line OR
        # after a sentence break (Granola sometimes returns turns run together on
        # one line: "Me: I wanted to talk about that. Inperson: tell me more.").
        if re.search(r"(?mi)(?:^|[.!?]\s+)\s*" + re.escape(first) + r"[^:\n]{0,20}:", text):
            return True
    return False
def classify_meeting(meeting: dict, config: dict = None, pconfig: dict = None) -> str:
    """Four-way, fail-closed classification of a Granola meeting.

    Returns 'sealed' | 'personal' | 'networking' | 'unknown':
      sealed    -> seal to the personal vault, never inbox
      personal   -> personal-OS: personal vault corpus + personal inbox
      networking -> job-search corpus + job-search inbox
      unknown    -> fail-closed: persist nowhere, flag for manual /granola-pull

    Signals, in priority order:
      1. an attendee matches the sealed-contact allowlist             -> sealed
      2. the title matches a generic sealed keyword             -> sealed
      3. (no-attendee branch only) the transcript names a sealed contact -> sealed
      4. the meeting matches a personal-OS project rule          -> personal
      5. an external (non-owner, non-sealed contact) attendee          -> networking
      6. otherwise                                               -> unknown

    Sealed always outranks personal: a sealed signal can never be downgraded
    by a project keyword. Personal outranks networking so a side-business call
    with a real attendee stops landing in the job-search inbox.

    `pconfig` defaults to no rules rather than loading from disk, so callers that
    predate project routing keep their exact previous behavior.
    """
    if config is None:
        config = load_sealed_meetings_config()
    if config is None:
        return "unknown"        # no sealed-meeting config: cannot tell, so persist nowhere
    if pconfig is None:
        pconfig = {"rules": []}

    title = str(meeting.get("title", "")).lower()
    attendees = [a for a in (meeting.get("attendees") or []) if isinstance(a, dict)]
    text = _transcript_text(meeting.get("transcript", ""))

    # 1. Contact on the attendee list (the virtual-session pattern: attendees populate).
    if any(_attendee_is_sealed_contact(a, config) for a in attendees):
        return "sealed"

    # 2. A configured sealed keyword in the title.
    if any(kw in title for kw in config.get("keywords", ())):
        return "sealed"

    # An EXTERNAL party (not the owner, not a known sealed contact) is what makes a meeting
    # verifiably a real multi-party call. Granola populates attendees from the
    # calendar, so an in-person session has either no attendees at all OR just
    # the owner (a self-created event). Both mean "nobody external is on record."
    external = [a for a in attendees if not _is_owner(a) and not _attendee_is_sealed_contact(a, config)]

    # 3. No external attendee on record: scan the transcript for a sealed contact name.
    #    Gated on `external`, NOT on `attendees`. Gating on `attendees` skipped this
    #    scan whenever Granola listed the owner as sole attendee, so a solo-attendee
    #    sealed session fell through to the project matcher and could be routed
    #    'personal' with the sealed contact's name sitting in the transcript. Before
    #    project routing existed that case merely fell to 'unknown' (safe); adding
    #    step 4 turned a fail-closed hole into a sealed-material leak.
    #    Confined to the no-external case so a real multi-party call can never be
    #    mis-sealed by a passing mention of someone's name.
    if not external and _transcript_names_sealed_contact(text, config):
        return "sealed"

    # 4. Personal-OS project match beats the networking default, and rescues the
    #    in-person case that would otherwise fail closed and be dropped entirely
    #    (the 2026-08-06 in-person regression). Reached only after every sealed
    #    signal above has been given its chance.
    if match_personal_project(meeting, pconfig):
        return "personal"

    # 5. An external party means a real job-search-side call.
    if external:
        return "networking"

    # 6. No external party, no sealed signal, no project match -> fail closed.
    return "unknown"


def _is_nick(attendee: dict) -> bool:
    """The old name of _is_owner, kept for granola_auto_debrief's re-export and the
    single-source test that lists it; new code calls _is_owner."""
    return _is_owner(attendee)


# ---------------------------------------------------------------------------
# Text-level speaker splitting (the READ path)
# ---------------------------------------------------------------------------
# _speaker_label above maps a label at FETCH time, from the API's segment dicts. This
# section maps labels at READ time, out of an already-persisted transcript file. Both need
# the same vocabulary, so it lives here once rather than being re-derived per consumer.
#
# WHY (2026-08-24): three label formats exist on disk and every downstream consumer
# hardcoded `Me:` only, so anything else parsed to ZERO attributable turns and dropped out
# of per-speaker analysis with no error. That silent dropout narrowed a filler-density
# baseline enough to make a false "lowest in the corpus" claim survive review. A parse
# failure that returns an empty list is indistinguishable from a quiet meeting.

_SPEAKER_ALIASES = {
    # canonical
    "me": "Me", "them": "Them",
    # Granola desktop export: local mic vs system audio
    "microphone": "Me", "speaker": "Them",
    # Granola named-channel export: `System audio (Jane Doe):`, also seen bare
    "system audio": "Them",
}

# Matches a speaker label at the start of a line OR inline mid-paragraph, because Granola
# writes both shapes: newline-delimited turns in some exports, one long run-on in others.
#
# The two audio-source labels may carry a confirmed participant name in parentheses:
# `System audio (Jane Doe):`, `Microphone (John Smith):`. WHY (2026-10-01): the named form
# matched nothing, so every counterpart word folded into the preceding `Microphone:` turn
# and a correctly diarized call was scored as one speaker in three debriefs before it was fixed.
#
# The named and `System audio` forms are accepted at the START OF A LINE only. The four
# short labels stay matchable inline because run-on exports need that, but these two are
# always newline-delimited in the corpus (978 of 978 plain occurrences, 2026-10-02), and
# matching them after any whitespace would turn a sentence that mentions "system audio:"
# into a counterpart turn.
_TURN_RE = re.compile(
    r"(?:(?<=^)|(?<=\s))"
    r"(Me|Them|Microphone|Speaker"
    r"|(?<=^)(?:System audio|(?:Microphone|System audio) \([^)\n]{1,80}\)))\s*:\s*",
    re.IGNORECASE | re.MULTILINE,
)


def canonical_channel(label: str) -> str | None:
    """Map a matched channel label to `Me` / `Them`, ignoring any parenthesised name."""
    return _SPEAKER_ALIASES.get(label.split("(")[0].strip().lower())


def segment_channel(seg) -> str | None:
    """`Me` / `Them` / None for one REST transcript segment.

    The answer the segment's SAVED line would get: the persist path writes
    `<_speaker_label(seg)>: <text>` and every reader maps that label through
    canonical_channel, so composing the two here keeps an analysis of raw segments in
    agreement with an analysis of the file. An anonymous diarization label
    (`Speaker A`) has no owner without a declaration and returns None.
    """
    if not isinstance(seg, dict):
        return None
    # A missing, empty or wrong-typed speaker is not evidence of who spoke. Without this
    # check _speaker_label's display fallback (`Speaker`) would read as the counterpart.
    sp = seg.get("speaker")
    if isinstance(sp, dict):
        fields = (sp.get(k) for k in ("attribution", "diarization_label", "label", "source"))
        if not any(isinstance(v, str) and v.strip() for v in fields):
            return None
    elif not (isinstance(sp, str) and sp.strip()):
        return None
    return canonical_channel(_speaker_label(seg))


def channel_turns(text: str) -> list[tuple[str, str, int]]:
    """Every channel-labelled turn as (canonical_label, body, body_offset).

    The offset-bearing form of the channel path in split_transcript_turns, for consumers
    that must point back into the source text (transcript_exclusions.py). Bodies are
    returned unstripped so `text[offset:offset + len(body)] == body` holds. Non-blank text
    ahead of the first label comes back first with label None, so it is neither dropped
    nor attributed to a speaker. An anonymous diarization turn (`Speaker A:`) is also
    returned with label None: it ends the turn before it, so its words cannot fold into
    an attributed speaker's. No labels at all returns an empty list.
    """
    matches = sorted(
        [(m, canonical_channel(m.group(1))) for m in _TURN_RE.finditer(text)]
        + [(m, None) for m in _ANON_TURN_RE.finditer(text)],
        key=lambda pair: pair[0].start())
    turns = []
    if matches and text[:matches[0][0].start()].strip():
        turns.append((None, text[:matches[0][0].start()], 0))
    for i, (m, channel) in enumerate(matches):
        end = matches[i + 1][0].start() if i + 1 < len(matches) else len(text)
        turns.append((channel, text[m.end():end], m.end()))
    return turns

_CORRUPT_DICT_LABEL_RE = re.compile(r"\{'source':[^}]*\}:")


# A NAMED-speaker turn: `**Robin:**`, `Robin:`, `*Taylor:*`. Markdown bold around the label is
# common in hand-formatted transcripts and was what hid this format for months -- the earlier
# pattern required a capital letter directly after whitespace, and `**` sat in between.
_NAMED_TURN_RE = re.compile(
    r"(?:(?<=^)|(?<=\s))\*{0,2}([A-Z][A-Za-z.'-]{1,20})\s*:\*{0,2}\s",
    re.MULTILINE,
)

# A named label must appear at least this often to count as a speaker rather than a prose
# colon. `Format:`, `Speakers:`, `Cross-references:` each appear once in these files; real
# speakers appear dozens of times. Without this floor, a header line becomes a participant.
_MIN_NAMED_TURNS = 3


def _named_speaker_turns(text: str, owner_ids: tuple) -> tuple[list[str], list[str]] | None:
    """Split a transcript labelled with real names, e.g. `**Robin:**` / `**Taylor:**`.

    Returns None when the text does not clearly use this scheme, so the caller can fall
    through rather than guess. Deliberately conservative: it must find at least two distinct
    labels each used >= _MIN_NAMED_TURNS times, and EXACTLY ONE of them must match an owner
    identifier. Anything else -- one speaker, three speakers, no owner match, two owner
    matches -- returns None instead of picking. Guessing who is who is worse than declining,
    because a wrong split silently attributes the counterpart's words to the owner and every
    downstream number inherits it.
    """
    counts: dict[str, int] = {}
    for m in _NAMED_TURN_RE.finditer(text):
        counts[m.group(1)] = counts.get(m.group(1), 0) + 1
    speakers = {n for n, c in counts.items() if c >= _MIN_NAMED_TURNS}
    if len(speakers) < 2:
        return None

    owner_tokens = set(owner_ids) | {i.split()[0] for i in owner_ids if i}
    owners = {s for s in speakers if s.lower() in owner_tokens}
    if len(owners) != 1:
        return None
    owner_label = owners.pop()

    parts = _NAMED_TURN_RE.split(text)
    if len(parts) < 3:
        return None
    owner: list[str] = []
    other: list[str] = []
    for i in range(1, len(parts) - 1, 2):
        label, body = parts[i], parts[i + 1].strip()
        if label not in speakers or not body:
            continue
        (owner if label == owner_label else other).append(body)
    if not owner and not other:
        return None
    return owner, other


# An ANONYMOUS diarization turn: `Speaker A:` / `Speaker B:`. Granola emits this for
# IN-PERSON meetings, where both voices reach one microphone and assemblyai separates them
# without names. Distinct from the `Speaker:` channel label above, which means system audio.
_ANON_TURN_RE = re.compile(
    r"(?:(?<=^)|(?<=\s))(Speaker [A-Z])\s*:\s*",
    re.MULTILINE,
)

# An explicit statement of WHICH anonymous label is the owner, e.g. `Speaker A = Robin` or
# `Speaker A appears to be Robin`. granola_save.py already writes one into the
# `> **Speaker labels:**` header of every file it persists.
#
# The connector is REQUIRED and deliberately excludes `:`. Without that, the first
# capitalised word of any turn body would read as a declaration -- `Speaker A: Robin and I
# talked` would silently map A to the owner. The owner-identifier check below is the second
# guard on the same failure.
_ANON_OWNER_DECL_RE = re.compile(
    r"Speaker ([A-Z])\s*(?:=|\bis\b|\bappears to be\b)\s*\*{0,2}([A-Za-z][A-Za-z.'-]{0,20})",
)


def _anon_speaker_turns(text: str, owner_ids: tuple) -> tuple[list[str], list[str]] | None:
    """Split a transcript labelled `Speaker A:` / `Speaker B:` using a declared mapping.

    Returns None unless the text states which label is the owner. The labels carry no
    identity of their own, so there is nothing to infer from: `Speaker A` is NOT reliably
    the owner, and ordering is not stable across meetings. Positional guessing would attribute a
    whole conversation to the wrong person while looking perfectly well-formed, which is
    worse than the dropout it would be fixing.

    Conservative in the same shape as _named_speaker_turns: exactly two labels above the
    frequency floor, and exactly one of them declared as the owner. Three speakers, no
    declaration, or a declaration naming only other people all return None.

    WHY (2026-09-08): three in-person working sessions, roughly 1,100 turns, parsed to
    zero and dropped out of every per-speaker analysis. The format is documented in the
    granola-pull skill and was never decoded here.
    """
    counts: dict[str, int] = {}
    for m in _ANON_TURN_RE.finditer(text):
        counts[m.group(1)] = counts.get(m.group(1), 0) + 1
    labels = {n for n, c in counts.items() if c >= _MIN_NAMED_TURNS}
    if len(labels) != 2:
        return None

    owner_tokens = set(owner_ids) | {i.split()[0] for i in owner_ids if i}
    # Trailing sentence punctuation is stripped before matching: a declaration written
    # `Speaker B = Robin.` captured the period and silently failed to resolve, which kept a
    # real 604-turn transcript out of the analysis it was declared for (2026-09-08).
    declared = {f"Speaker {m.group(1)}" for m in _ANON_OWNER_DECL_RE.finditer(text)
                if f"Speaker {m.group(1)}" in labels
                and m.group(2).rstrip(".,;:'-").lower() in owner_tokens}
    if len(declared) != 1:
        return None
    owner_label = declared.pop()

    parts = _ANON_TURN_RE.split(text)
    if len(parts) < 3:
        return None
    owner: list[str] = []
    other: list[str] = []
    for i in range(1, len(parts) - 1, 2):
        label, body = parts[i], parts[i + 1].strip()
        if label not in labels or not body:
            continue
        (owner if label == owner_label else other).append(body)
    if not owner and not other:
        return None
    return owner, other


def split_transcript_turns(text: str) -> tuple[list[str], list[str]]:
    """Split persisted transcript text into (owner_turns, counterpart_turns).

    Handles every label format known to appear on disk:
      * `Me:` / `Them:`                  -- canonical
      * `Microphone:` / `Speaker:`       -- Granola desktop export
      * `Microphone:` / `System audio (Name):` -- Granola named-channel export
      * `Speaker A:` / `Speaker B:`      -- assemblyai diarization on in-person meetings,
                                            split only when the text declares which label
                                            is the owner
      * `{'source': 'microphone'}:`      -- the 2026-08 REST corruption (repaired in the
                                            corpus, still handled so a stale file cannot
                                            silently score zero)

    Returns two lists of turn strings. An empty owner list means NO labels were recognised,
    which callers must treat as a parse failure to report, never as a quiet participant.
    """
    text = _CORRUPT_DICT_LABEL_RE.sub(
        lambda m: "Me: " if "microphone" in m.group(0) else "Them: ", text)

    parts = _TURN_RE.split(text)
    if len(parts) < 3:
        # No channel-style label. Try NAMED speakers before giving up: a transcript written
        # `**Robin:** / **Taylor:**` is perfectly attributable, and treating it as unparseable
        # is what kept a real behavioural screen out of every per-speaker analysis.
        named = _named_speaker_turns(text, OWNER_IDENTIFIERS)
        if named:
            return named
        # Anonymous diarization (`Speaker A:` / `Speaker B:`), which needs a declared
        # owner mapping and declines without one.
        anon = _anon_speaker_turns(text, OWNER_IDENTIFIERS)
        return anon if anon else ([], [])
    owner: list[str] = []
    other: list[str] = []
    # parts = [pre, label, body, label, body, ...]
    for i in range(1, len(parts) - 1, 2):
        canon = canonical_channel(parts[i])
        body = parts[i + 1].strip()
        if not body:
            continue
        (owner if canon == "Me" else other).append(body)
    return owner, other


def drop_sealed_titles(meetings: list, config: dict) -> list:
    """`meetings` without those whose title holds a configured sealed keyword. For a caller
    that must hide sealed meetings by title without opening the config, which also holds
    sealed contacts' names and addresses (Fable r1 10.F6)."""
    keywords = config.get("keywords", ())
    return [m for m in meetings
            if not any(kw in (m.get("title") or "").lower() for kw in keywords)]


def main(argv=None) -> int:
    import argparse
    import sys
    ap = argparse.ArgumentParser(description="Meeting classification helpers.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("drop-sealed", help="read a JSON list of meetings on stdin; print it "
                                           "without the ones whose title is sealed")
    d.add_argument("--config", type=Path, default=None, help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    config = load_sealed_meetings_config(a.config)
    if config is None:
        # Without the config no title can be judged; printing the list would show them all.
        print(f"ERROR: the sealed-meeting config {a.config or DEFAULT_SEALED_CONFIG} is "
              f"missing; no title can be judged, so nothing is printed", file=sys.stderr)
        return 2
    print(json.dumps(drop_sealed_titles(json.load(sys.stdin), config)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
