"""A mechanical owner-name substitution must not leave broken grammar behind (finding 3.F3
on land-s17-1129: "makes The user stop" mid-sentence, and "owner ruling," as a lowercase
sentence start). Scoped to the files S1 owns; the remaining hits elsewhere are a filed
next item in data/workstreams/repo-anonymize.md."""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FILES = ["tools/cross_model_gate.py", "tools/codex_verify.py"]
BROKEN = re.compile(r"[a-z,][ \t]*\n[ \t]*(?:#[ \t]*)?The user\b"   # capital mid-sentence
                    r"|[a-z,] The user\b"
                    r"|\n[ \t]*(?:#[ \t]*)?owner ruling,")         # lowercase sentence start


@pytest.mark.parametrize("rel", FILES)
def test_no_substitution_artifact(rel):
    text = (ROOT / rel).read_text(encoding="utf-8")
    hits = [text.count("\n", 0, m.start()) + 1 for m in BROKEN.finditer(text)]
    assert hits == [], f"{rel} lines {hits}"


def test_the_pattern_catches_the_original_artifact():
    assert BROKEN.search("the PII gate makes\nThe user stop")
    assert BROKEN.search("x\nowner ruling, 2026-09-03")
    assert not BROKEN.search("A sentence ends.\nThe user stops.")
