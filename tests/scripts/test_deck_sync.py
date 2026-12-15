"""deck_sync: numbers in downstream files (email, speaker notes) against the deck.

Origin (S6, swarm 121426): after deck edits the draft email still carried a figure the deck
had dropped, and an approximate count stood beside its exact form. Placeholder text only.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import deck_sync  # noqa: E402


@pytest.fixture(autouse=True)
def _cwd_in_tmp(monkeypatch, tmp_path):
    """Run every test from its own temp folder, so nothing a test or a mutant writes
    with a relative path lands in the checkout."""
    monkeypatch.chdir(tmp_path)


def one(text):
    nums, skipped = deck_sync.extract(text)
    assert len(nums) == 1, (text, nums, skipped)
    return nums[0]


# (text, value, kind, unit)
PARSE_ROWS = [
    ("$59.6K", 59600.0, "money", 100.0),
    ("$59,600", 59600.0, "money", 100.0),
    ("$318K", 318000.0, "money", 1000.0),
    ("$3.4M", 3400000.0, "money", 100000.0),
    ("80.2%", 80.2, "percent", 0.1),
    ("80%", 80.0, "percent", 10.0),
    ("373", 373.0, "plain", 1.0),
    ("370", 370.0, "plain", 10.0),
    ("2,300", 2300.0, "plain", 100.0),
    ("~370", 370.0, "plain", 10.0),
    ("0", 0.0, "plain", 1.0),
    ("$0", 0.0, "money", 1.0),
    ("4.75", 4.75, "plain", 0.01),
    ("$6.0K", 6000.0, "money", 100.0),
    ("12k", 12000.0, "plain", 1000.0),
]


@pytest.mark.parametrize("text,value,kind,unit", PARSE_ROWS)
def test_parse(text, value, kind, unit):
    n = one(f"says {text} here")
    assert n.value == pytest.approx(value)
    assert n.kind == kind
    assert n.unit == pytest.approx(unit)


def test_approx_flag():
    assert one("about ~370 a month").approx is True
    assert one("about 370 a month").approx is False


def test_line_numbers():
    nums, _ = deck_sync.extract("a\nb 12 c\n\nd 99")
    assert [(n.raw, n.line) for n in nums] == [("12", 2), ("99", 4)]


# (text, skip reason)
SKIP_ROWS = [
    ("on 2026-01-05 we", deck_sync.SKIP_JOINED),
    ("capture 20260101-000000-aaaaaa ok", deck_sync.SKIP_JOINED),
    ("id 000000-bbbbbb ok", deck_sync.SKIP_JOINED),
    ("on 03/07 at", deck_sync.SKIP_JOINED),
    ("at 09:30 then", deck_sync.SKIP_JOINED),
    ("draft v4 here", deck_sync.SKIP_GLUED),
    ("in Q1 then", deck_sync.SKIP_GLUED),
    ("hash 9cc0de x", deck_sync.SKIP_GLUED),
    ("see Slide 5 for", deck_sync.SKIP_REF),
    ("on page 12 of", deck_sync.SKIP_REF),
    ("Step 3: build", deck_sync.SKIP_REF),
    ("in row 4 the", deck_sync.SKIP_REF),
    ("pp. 7 to", deck_sync.SKIP_REF),
    ("since 2026 the", deck_sync.SKIP_YEAR),
    ("in 1999 it", deck_sync.SKIP_YEAR),
]


@pytest.mark.parametrize("text,reason", SKIP_ROWS)
def test_skips(text, reason):
    nums, skipped = deck_sync.extract(text)
    raws = [n.raw for n in nums]
    assert skipped.get(reason, 0) >= 1, (text, skipped, raws)


@pytest.mark.parametrize("text", ["$2026 fee", "2,026 accounts", "2026%", "2100 accounts",
                                  "1899 accounts", "20.26", "2026K"])
def test_year_lookalikes_are_quantities(text):
    assert deck_sync.SKIP_YEAR not in deck_sync.extract(text)[1]
    assert len(deck_sync.extract(text)[0]) == 1


def test_slide_word_does_not_skip_a_later_number():
    nums, _ = deck_sync.extract("slide three costs $12")
    assert [n.raw for n in nums] == ["$12"]


def test_hyphen_before_a_word_is_a_quantity():
    # "-f" is not a digit run, so the first number in "1-for" is not joined; the number
    # glued directly to letters is skipped instead.
    nums, skipped = deck_sync.extract("a 12-fold rise")
    assert skipped.get(deck_sync.SKIP_JOINED) == 1


DECK = [deck_sync.extract(t)[0][0] for t in ("$59.6K", "373", "80.2%", "~370", "20", "$3")]


# (downstream text, state, deck spellings)
CLASSIFY_ROWS = [
    ("$59.6K", "same", ["$59.6K"]),
    ("$59,600", "same", ["$59.6K"]),
    ("373", "same", ["373"]),
    ("370", "same", ["~370"]),
    ("$60K", "rounded", ["$59.6K"]),
    ("$59.7K", "missing", []),
    ("80%", "rounded", ["80.2%"]),
    ("80.3%", "missing", []),
    ("372", "rounded", ["~370"]),
    ("22", "missing", []),
    ("$88", "missing", []),
    ("80", "missing", []),
    ("$373", "missing", []),
    ("$3.07", "missing", []),
    ("$3.0", "same", ["$3"]),
]


@pytest.mark.parametrize("text,state,deck", CLASSIFY_ROWS)
def test_classify(text, state, deck):
    got_state, got_deck = deck_sync.classify(one(text), DECK)
    assert (got_state, got_deck) == (state, sorted(deck))


def test_rounded_within_precision_but_over_5_percent_is_missing():
    deck = deck_sync.extract("8")[0]
    # "10" has unit 10, so 8 is within half the unit, but 20% away.
    assert deck_sync.classify(one("10"), deck)[0] == "missing"


def test_rounded_at_exactly_5_percent_counts():
    deck = deck_sync.extract("95")[0]
    # 100 vs 95: diff 5 = unit/2 for "100"? unit is 100, so within; 5/100 = 5% exactly.
    assert deck_sync.classify(one("100"), deck)[0] == "rounded"


def test_zero_against_zero_is_same():
    assert deck_sync.classify(one("$0"), deck_sync.extract("$0")[0])[0] == "same"


def test_zero_rounded_when_scale_is_zero_guarded():
    deck = deck_sync.extract("~0")[0]
    assert deck_sync.classify(one("0.0"), deck)[0] == "same"


HTML = ('<section class="slide"><h2>Ship $59.6K of parts a month</h2><p>373 stores; '
        'reorder at 80.2%<sup>1</sup></p></section>'
        '<section class="slide"><p>Band 10 to 20</p></section><p>outside $88</p>')


def test_compare_counts_and_rows():
    files = {"email.md": "We ship $59.6K.\nRoughly 370 stores.\nOld figure $88.\n"
                         "Sent 2026-01-05.",
             "notes.md": "Slide 2: band 10 to 20, 80.2%."}
    r = deck_sync.compare(HTML, files)
    assert r["slides"] == 2
    assert r["counts"] == {"same": 4, "rounded": 1, "missing": 1}
    states = {(x["file"], x["raw"]): x["state"] for x in r["rows"]}
    assert states[("email.md", "370")] == "rounded"
    assert states[("email.md", "$88")] == "missing", "outside-slide text is not deck text"
    assert r["skipped"] == {deck_sync.SKIP_JOINED: 3, deck_sync.SKIP_REF: 1}
    mm = deck_sync.mismatches(r)
    assert [(m["raw"], m["line"]) for m in mm] == [("370", 2), ("$88", 3)]


def test_footnote_mark_is_not_a_deck_number():
    r = deck_sync.compare(HTML, {"e.md": "201 and 1"})
    assert {x["raw"]: x["state"] for x in r["rows"]} == {"201": "missing", "1": "missing"}


def test_summary_line_conserves():
    r = deck_sync.compare(HTML, {"e.md": "$59.6K on 2026-01-05"})
    line = deck_sync.summary_line(r)
    assert "population 4" in line and "included 1" in line
    assert "part of a date, id or digit run 3" in line


def test_render_text_lists_only_mismatches():
    r = deck_sync.compare(HTML, {"e.md": "$59.6K and $88"})
    text = deck_sync.render_text(r)
    assert "same 1 | rounded 0 | missing 1" in text
    assert "$88" in text and "e.md:1" in text
    assert "$59.6K  deck" not in text


@pytest.fixture
def files(tmp_path):
    deck = tmp_path / "deck.html"
    deck.write_text(HTML, encoding="utf-8")
    good = tmp_path / "good.md"
    good.write_text("We ship $59.6K to 373 stores.", encoding="utf-8")
    bad = tmp_path / "bad.md"
    bad.write_text("Old $88.", encoding="utf-8")
    return deck, good, bad


def test_main_clean_exits_0(files, capsys):
    deck, good, _ = files
    assert deck_sync.main([str(deck), str(good)]) == 0
    assert "missing 0" in capsys.readouterr().out


def test_main_mismatch_exits_1(files, capsys):
    deck, good, bad = files
    assert deck_sync.main([str(deck), str(good), str(bad)]) == 1
    assert "$88" in capsys.readouterr().out


def test_main_json(files, capsys):
    deck, _, bad = files
    assert deck_sync.main([str(deck), str(bad), "--json"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["counts"]["missing"] == 1


def test_main_unreadable_exits_4(files, tmp_path):
    deck, _, _ = files
    assert deck_sync.main([str(deck), str(tmp_path / "none.md")]) == 4


def test_main_no_slides_exits_4(tmp_path):
    d = tmp_path / "d.html"
    d.write_text("<div class='slide-body'>$3</div>", encoding="utf-8")
    f = tmp_path / "f.md"
    f.write_text("$3", encoding="utf-8")
    assert deck_sync.main([str(d), str(f)]) == 4


# ---------------------------------------------------------------------------
# Mutation survivors (run 1 on the build commit): main's stderr lines and the entry point.
# ---------------------------------------------------------------------------

def test_main_stderr_names_each_bad_input(tmp_path, capsys):
    deck = tmp_path / "d.html"
    deck.write_text('<section class="slide"><p>Plan for 42 crates</p></section>',
                    encoding="utf-8")
    missing = tmp_path / "gone.md"
    assert deck_sync.main([str(deck), str(missing)]) == 4
    err = capsys.readouterr().err
    assert err.startswith("cannot read: ") and "gone.md" in err
    bare = tmp_path / "bare.html"
    bare.write_text("<p>42 crates, no slides</p>", encoding="utf-8")
    notes = tmp_path / "n.md"
    notes.write_text("42 crates", encoding="utf-8")
    assert deck_sync.main([str(bare), str(notes)]) == 4
    assert "no slide elements found in " + str(bare) in capsys.readouterr().err


def test_script_entry_point_runs_main(tmp_path):
    """`python3 tools/deck_sync.py` runs main and exits with its code."""
    import os
    import subprocess
    proc = subprocess.run([sys.executable, str(Path(deck_sync.__file__)),
                           str(tmp_path / "none.html"), str(tmp_path / "none.md")],
                          capture_output=True, text=True, cwd=tmp_path,
                          env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    assert proc.returncode == 4
    assert "cannot read:" in proc.stderr


# --- Review round 1 (S6d): signs, hyphen bands, list markers. Placeholder text only. ---

# (text, value, kind)
SIGN_ROWS = [
    ("fell -5% here", -5.0, "percent"),
    ("fell −5% here", -5.0, "percent"),
    ("a -12 unit drop", -12.0, "plain"),
    ("a -$4K loss", -4000.0, "money"),
    ("(-3.5) net", -3.5, "plain"),
]


@pytest.mark.parametrize("text,value,kind", SIGN_ROWS)
def test_leading_minus_is_a_sign(text, value, kind):
    n = one(text)
    assert (n.value, n.kind) == (pytest.approx(value), kind)


# (downstream, deck, state)
SIGN_CLASSIFY_ROWS = [
    ("5%", "-5%", "missing"),
    ("-5%", "5%", "missing"),
    ("12", "-12", "missing"),
    ("-12", "12", "missing"),
    ("-5%", "-5%", "same"),
    ("−5%", "-5%", "same"),
    ("-$60K", "-$59.6K", "rounded"),
]


@pytest.mark.parametrize("text,deck,state", SIGN_CLASSIFY_ROWS)
def test_sign_decides_agreement(text, deck, state):
    assert deck_sync.classify(one(text), deck_sync.extract(deck)[0])[0] == state


def test_codex_repro_signs_are_mismatches():
    r = deck_sync.compare('<section class="slide"><p>Margin fell -5% and 12 units</p></section>',
                          {"n.md": "Margin fell 5% and -12 units"})
    assert r["counts"] == {"same": 0, "rounded": 0, "missing": 2}


@pytest.mark.parametrize("text", ["on 2026-01-05 we", "pre-5 build", "run 20260101-000000 ok"])
def test_hyphen_inside_a_run_is_not_a_sign(text):
    assert all(n.value >= 0 for n in deck_sync.extract(text)[0])


def test_two_negatives_in_a_range_sentence():
    assert [n.value for n in deck_sync.extract("from -5 to -10 units")[0]] == [-5.0, -10.0]


# (text, [(value, kind)]) -- a hyphen pair is a band when either end carries $, %, K or M,
# or the joiner is an en dash. Both ends are compared; % and K/M carry left, $ carries right.
BAND_ROWS = [
    ("grew 10-20% a year", [(10.0, "percent"), (20.0, "percent")]),
    ("costs $10-20K each", [(10000.0, "money"), (20000.0, "money")]),
    ("costs $10-$20 each", [(10.0, "money"), (20.0, "money")]),
    ("a 10–20 band", [(10.0, "plain"), (20.0, "plain")]),
    ("a 1.5-2M lift", [(1500000.0, "plain"), (2000000.0, "plain")]),
]


@pytest.mark.parametrize("text,want", BAND_ROWS)
def test_unit_or_en_dash_band_counts_both_ends(text, want):
    nums, skipped = deck_sync.extract(text)
    assert [(n.value, n.kind) for n in nums] == [(pytest.approx(v), k) for v, k in want]
    assert deck_sync.SKIP_JOINED not in skipped


def test_stale_band_is_listed():
    deck = deck_sync.extract("15% to 25%")[0]
    states = [deck_sync.classify(n, deck)[0] for n in deck_sync.extract("still 10-20%")[0]]
    assert states == ["missing", "missing"]


def test_year_band_with_en_dash_is_still_years():
    nums, skipped = deck_sync.extract("over 2025–2026 the")
    assert nums == [] and skipped.get(deck_sync.SKIP_YEAR) == 2


def test_bare_hyphen_pair_stays_skipped_and_counted():
    # "12-14" is a day as often as a band; without a unit it stays skipped, and the skip
    # is counted in the summary line, never dropped.
    nums, skipped = deck_sync.extract("on 12-14 we")
    assert nums == [] and skipped.get(deck_sync.SKIP_JOINED) == 2


def test_band_inside_a_longer_run_is_not_a_band():
    nums, skipped = deck_sync.extract("id 10-20-30% x")
    assert skipped.get(deck_sync.SKIP_JOINED, 0) >= 2


# (text, quantities left, list markers skipped)
LIST_ROWS = [
    ("1. First point\n2. Second $5", ["$5"], 2),
    ("  3) third item", [], 1),
    ("12. twelfth", [], 1),
    ("We had 3. Then more", ["3"], 0),
    ("1.5 points up", ["1.5"], 0),
    ("4.\n", [], 1),
    ("5.Next", ["5"], 0),
]


@pytest.mark.parametrize("text,raws,markers", LIST_ROWS)
def test_list_markers_are_not_quantities(text, raws, markers):
    nums, skipped = deck_sync.extract(text)
    assert [n.raw for n in nums] == raws
    assert skipped.get(deck_sync.SKIP_LIST, 0) == markers


def test_numbered_notes_match_cleanly():
    r = deck_sync.compare(HTML, {"notes.md": "1. Reorder at 80.2%\n2. 373 stores"})
    assert r["counts"] == {"same": 2, "rounded": 0, "missing": 0}
