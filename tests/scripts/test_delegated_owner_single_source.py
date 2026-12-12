"""One source of truth for who enforces each delegated Section F component.

THE DEFECT (findings 89.F1 / 90.F8, 2026-09-17, open until 2026-11-06). The owner of each
delegated rule was written three times -- framework/frame-schema.yaml `delegated:`,
framework/deck-rubric.md's Enforced-by column, and check_frame_integrity.py's JSON payload --
and the three disagreed: the rubric moved F6 and F7 off the author, the other two kept them
under `operator`.

THE SHAPE. The schema is the source. The rubric carries a literal `[owner: <class> <id>]`
tag in each delegated row's Enforced-by cell, so the comparison reads a tag rather than
classifying prose (prose said "the author disposes" for F6 and F7, which read as operator:
Grok 939.F5). The checker's own printed list is a third copy; the test for it ships with the
guarded change that makes the checker read the schema.
"""
import re
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
SCHEMA = REPO / "framework" / "frame-schema.yaml"
RUBRIC = REPO / "framework" / "deck-rubric.md"

TAG = re.compile(r"\[owner:\s*(\w+)\s+(F\d+\w*)\]")
# Every schema component id maps to the rubric row it lives on. Exhaustive on purpose
# (Codex 938.F1): an id missing here FAILS, so a new delegated component cannot be skipped.
ROW_OF = {
    "F1_quality": "F1", "F2_quality": "F2", "F3_distinction_sentence": "F3", "F4": "F4",
    "F5_quality": "F5", "F6": "F6", "F7": "F7", "F8_quality": "F8",
    "F10_which_disposition": "F10", "F11": "F11",
}


def schema_owners() -> dict:
    d = yaml.safe_load(SCHEMA.read_text(encoding="utf-8"))["delegated"]
    return {cid: owner for owner, ids in d.items() for cid in ids}


def rubric_tags() -> dict:
    """{component id: (owner class, rubric row id)} from the F tables."""
    out = {}
    for line in RUBRIC.read_text(encoding="utf-8").splitlines():
        m = re.match(r"\| \*\*(F\d+)\*\* \|", line)
        if not m:
            continue
        for owner, cid in TAG.findall(line):
            assert cid not in out, f"{cid} tagged twice in the rubric"
            out[cid] = (owner, m.group(1))
    return out


def test_schema_and_rubric_agree():
    owners, tags = schema_owners(), rubric_tags()
    unmapped = sorted(set(owners) - set(ROW_OF))
    assert not unmapped, f"schema ids with no ROW_OF entry (add them): {unmapped}"
    problems = []
    for cid, owner in owners.items():
        if cid not in tags:
            problems.append(f"{cid}: in the schema as {owner}, no [owner:] tag in the rubric")
            continue
        r_owner, row = tags[cid]
        if r_owner != owner:
            problems.append(f"{cid}: schema says {owner}, rubric row {row} says {r_owner}")
        if row != ROW_OF[cid]:
            problems.append(f"{cid}: tagged on row {row}, belongs on {ROW_OF[cid]}")
    assert not problems, "\n".join(problems)


def test_every_tag_is_in_the_schema():
    owners = schema_owners()
    stray = {cid: t for cid, t in rubric_tags().items() if owners.get(cid) != t[0]}
    assert not stray, f"rubric tags the schema does not carry: {stray}"


def test_a10_names_one_vocabulary():
    """90.F12 (owner, 2026-11-06): A10 keeps Confirmed / Assumption / Hypothesis / Unknown."""
    row = next(l for l in RUBRIC.read_text(encoding="utf-8").splitlines()
               if l.startswith("| A10 |"))
    assert "Confirmed / Assumption / Hypothesis / Unknown" in row
    assert "modelled" not in row.lower() and ", or " not in row


def test_schema_declares_v4_and_still_supports_older_frames():
    """The bump is a schema edit. Frames written at v1 to v3 keep validating."""
    schema = yaml.safe_load(SCHEMA.read_text(encoding="utf-8"))
    assert schema["schema_version"] == 4
    assert {1, 2, 3, 4} <= set(schema["supports_frames_at"])
