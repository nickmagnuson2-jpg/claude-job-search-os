"""Tests for tools/slide_check.py, the promoted slide harness.

These exist to FAIL when the harness stops establishing what it claims. The defect it was
built against is not a wrong number: it is a suite of green checks that never opened the
page, so "every printed value reproduces from the source" was asserted and never established.
Most of what follows targets the binding, not the arithmetic.

Run alone as well as in the suite -- `pytest tests/scripts/test_slide_check.py` must pass on
its own, per the --isolation half of mutation_check.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

from slide_check import SlideCheck, deck_pages, deck_text  # noqa: E402


DECK = """<html><head><style>.slide{color:#000}</style></head><body>
<div class="slide"><h1>Revenue was $123,456 in November</h1>
<p>Acme booked 62.5% &middot; the prior service 37.5%</p>
<svg viewBox="0 0 10 10"><text>44.0%</text></svg></div>
</body></html>"""


@pytest.fixture
def deck(tmp_path):
    p = tmp_path / "deck.html"
    p.write_text(DECK, encoding="utf-8")
    return p


# --- deck_text ----------------------------------------------------------------------


def test_deck_text_returns_what_the_page_prints(deck):
    t = deck_text(deck)
    assert "$123,456" in t and "62.5%" in t


def test_deck_text_reads_svg_labels(deck):
    """Charts print numbers as <text> inside <svg>. A reader that skips them would bind
    every prose claim and silently bind nothing on any chart."""
    assert "44.0%" in deck_text(deck)


def test_deck_text_decodes_entities_via_the_parser(deck):
    """The engagement version hand-decoded five entities from a table that could only drift.
    A middot arriving as "&middot;" would make a label carrying one fail to bind."""
    t = deck_text(deck)
    assert "·" in t and "&middot;" not in t


def test_deck_text_excludes_the_stylesheet(deck):
    """CSS is not printed. Including it lets a token "bind" against a colour or a class."""
    assert "color:#000" not in deck_text(deck)


def test_deck_text_collapses_whitespace(deck):
    assert "  " not in deck_text(deck)


# --- check ---------------------------------------------------------------------------


def test_a_matching_value_passes_and_records_no_failure():
    sc = SlideCheck("slide 1", quiet=True)
    assert sc.check("x", 5, 5) is True
    assert sc.failures == []


def test_a_mismatch_is_collected_rather_than_raised():
    """One run must list every mismatch. Raising on the first hides the rest."""
    sc = SlideCheck("slide 1", quiet=True)
    sc.check("a", 1, 2)
    sc.check("b", 3, 4)
    assert len(sc.failures) == 2


def test_the_tolerance_is_absolute_and_respected():
    sc = SlideCheck("s", quiet=True)
    assert sc.check("close", 1.004, 1.0, tol=0.01) is True
    assert sc.check("far", 1.02, 1.0, tol=0.01) is False


def test_a_zero_tolerance_rejects_a_near_miss():
    """The default must not quietly accept a rounding difference."""
    assert SlideCheck("s", quiet=True).check("x", 1.0001, 1.0) is False


def test_non_numeric_values_compare_by_equality():
    sc = SlideCheck("s", quiet=True)
    assert sc.check("t", "Inbound", "Inbound") is True
    assert sc.check("t", "Inbound", "Outbound") is False


# --- binding, which is the point -----------------------------------------------------


def test_an_unbound_run_says_so_rather_than_implying_coverage():
    sc = SlideCheck("slide 1", quiet=True)
    sc.check("revenue (slide: $123,456)", 123456, 123456)
    assert "NOT BOUND TO A DECK" in sc.coverage_note()


def test_a_bound_claim_that_the_page_prints_passes(deck):
    sc = SlideCheck("slide 1", quiet=True)
    sc.bind_deck(deck)
    sc.check("revenue (slide: $123,456)", 123456, 123456)
    assert sc.failures == []
    assert "1 assertion(s) bound" in sc.coverage_note()


def test_a_claim_the_page_does_NOT_print_fails_even_though_the_arithmetic_matches(deck):
    """THE WHOLE POINT. Computed == literal, and the page prints something else. Before
    binding existed, every check of this shape passed and the deck was wrong."""
    sc = SlideCheck("slide 1", quiet=True)
    sc.bind_deck(deck)
    sc.check("revenue (slide: $133,456)", 133456, 133456)
    assert len(sc.failures) == 1
    assert "does not appear" in sc.failures[0]


def test_a_label_with_no_printed_token_is_counted_unbound_not_passed(deck):
    """Silence is not agreement. A check that claims nothing about the page must not be
    counted as evidence about the page."""
    sc = SlideCheck("slide 1", quiet=True)
    sc.bind_deck(deck)
    sc.check("an internal consistency check", 5, 5)
    assert sc.failures == []
    assert "1 carried no 'slide:' token" in sc.coverage_note()


@pytest.mark.parametrize("word", ["slide", "source line", "left column", "takeaway"])
def test_every_claim_keyword_binds(deck, word):
    sc = SlideCheck("s", quiet=True)
    sc.bind_deck(deck)
    sc.check(f"rev ({word}: $133,456)", 1, 1)
    assert len(sc.failures) == 1, f"{word} claims were not checked against the page"


def test_binding_reports_the_deck_it_checked_against(deck):
    sc = SlideCheck("s", quiet=True)
    sc.bind_deck(deck)
    sc.check("rev (slide: $133,456)", 1, 1)
    assert str(deck) in sc.failures[0]


def test_an_svg_label_binds(deck):
    """A chart value must be bindable, or charts are exempt from the only rule that reads
    the page."""
    sc = SlideCheck("s", quiet=True)
    sc.bind_deck(deck)
    sc.check("band (slide: 44.0%)", 44.0, 44.0)
    assert sc.failures == []


# --- pct -----------------------------------------------------------------------------


def test_pct_registers_the_denominator_it_was_taken_over():
    """Every percentage defect on the originating deck was a denominator defect. The
    register is what makes the population a field instead of a habit."""
    sc = SlideCheck("s", quiet=True)
    sc.pct("booked", 625, 1000, 62.5, "eligible records", decimals=1)
    row, = sc.out["percentages"]
    assert row["denominator"] == 1000
    assert row["population"] == "eligible records"
    assert row["numerator"] == 625


def test_pct_fails_when_the_recomputation_disagrees_with_the_printed_share():
    sc = SlideCheck("s", quiet=True)
    assert sc.pct("booked", 500, 1000, 62.5, "eligible records", decimals=1) is False


def test_pct_rounds_to_the_requested_precision():
    sc = SlideCheck("s", quiet=True)
    assert sc.pct("booked", 6254, 10000, 62.5, "records", decimals=1) is True
    assert sc.pct("booked", 6254, 10000, 63, "records", decimals=0) is True


def test_pct_names_the_population_in_the_label_it_binds():
    """"62.5%" printed under two different denominators is the defect. The bound label
    has to carry which one."""
    sc = SlideCheck("s", quiet=True)
    sc.pct("booked", 625, 1000, 62.5, "eligible records", decimals=1)
    assert sc.out["percentages"][0]["label"] == "booked"


# --- report and write ----------------------------------------------------------------


def test_report_exits_non_zero_when_anything_failed(capsys):
    sc = SlideCheck("slide 1", quiet=True)
    sc.check("a", 1, 2)
    assert sc.report() == 1
    assert "DO NOT MATCH" in capsys.readouterr().out


def test_report_exits_zero_when_everything_matched():
    sc = SlideCheck("slide 1", quiet=True)
    sc.check("a", 1, 1)
    assert sc.report() == 0


def test_report_lists_every_failure_not_just_the_count(capsys):
    sc = SlideCheck("slide 1", quiet=True)
    sc.check("first", 1, 2)
    sc.check("second", 3, 4)
    sc.report()
    out = capsys.readouterr().out
    assert "first" in out and "second" in out


def test_note_records_without_asserting():
    sc = SlideCheck("s", quiet=True)
    sc.note("k", 12)
    assert sc.out["k"] == 12 and sc.failures == []


def test_write_emits_the_payload(tmp_path):
    sc = SlideCheck("s", quiet=True)
    sc.note("k", 12)
    out = tmp_path / "o.json"
    sc.write(out)
    assert json.loads(out.read_text())["k"] == 12


def test_quiet_suppresses_the_per_check_echo(capsys):
    SlideCheck("s", quiet=True).check("a", 1, 1)
    assert capsys.readouterr().out == ""


def test_a_loud_run_echoes_passes_as_well_as_failures(capsys):
    """A passing line is the record a future session diffs against when a number moves."""
    SlideCheck("s").check("a", 1, 1)
    assert "[ok" in capsys.readouterr().out


def test_section_prints_only_when_loud(capsys):
    SlideCheck("s", quiet=True).section("Populations")
    assert capsys.readouterr().out == ""
    SlideCheck("s").section("Populations")
    assert "Populations" in capsys.readouterr().out


def test_a_quiet_write_stays_silent_and_a_loud_one_names_the_file(tmp_path, capsys):
    out = tmp_path / "o.json"
    SlideCheck("s", quiet=True).write(out)
    assert capsys.readouterr().out == ""
    SlideCheck("s").write(out)
    printed = capsys.readouterr().out
    assert "wrote" in printed and str(out) in printed


def test_a_clean_loud_report_states_what_it_established_and_how_many_checks(capsys):
    """A bare exit 0 is the shape this harness exists to distrust. The line has to say
    what reproduced and over how many checks, or a green run carries no record."""
    sc = SlideCheck("slide 1")
    sc.check("a", 1, 1)
    capsys.readouterr()
    assert sc.report() == 0
    out = capsys.readouterr().out
    assert "All slide 1 values reproduce" in out
    assert "(1 checks)" in out


def test_a_clean_quiet_report_prints_nothing_but_still_exits_zero(capsys):
    sc = SlideCheck("slide 1", quiet=True)
    sc.check("a", 1, 1)
    assert sc.report() == 0
    assert capsys.readouterr().out == ""


def test_a_failing_report_speaks_even_when_quiet(capsys):
    """Quiet suppresses the running commentary, never the verdict. A silent failure is
    a failure nobody reads."""
    sc = SlideCheck("slide 1", quiet=True)
    sc.check("a", 1, 2)
    assert sc.report() == 1
    assert "DO NOT MATCH" in capsys.readouterr().out


# --- page binding (117.F2 / cross-model 2026-09-19 F3) -------------------------------

TWO_PAGE_DECK = """<html><body>
<div class="slide"><h1>Acme ships 8 of every 10 ordered widgets</h1>
<p>3,142 answered</p></div>
<div class="slide"><h1>Prior vendor shipped 88.8%</h1>
<p>against 13.7%</p></div>
</body></html>"""


@pytest.fixture
def two_pages(tmp_path):
    p = tmp_path / "two.html"
    p.write_text(TWO_PAGE_DECK, encoding="utf-8")
    return p


def test_deck_pages_keeps_the_page_boundary(two_pages):
    pages = deck_pages(two_pages)
    assert len(pages) == 2
    assert "3,142" in pages[0] and "3,142" not in pages[1]
    assert "88.8%" in pages[1] and "88.8%" not in pages[0]


# exclude_classes (added 2026-12-03, swarm-120326 L6). The first whole-file mutation run
# left the exclusion path untested: forcing `if not exclude_classes` either way, never
# dropping a matched class, and returning None from keep() all survived.
SOURCED_DECK = """<html><body>
<div class="slide"><h1>Acme ships 8 of 10</h1>
<p class="note source">Source: Acme survey, n=3,142</p><p>body text</p></div>
<div class="slide"><h1>Second page</h1><div class="source"><span>nested 13.7%</span></div></div>
</body></html>"""


@pytest.fixture
def sourced(tmp_path):
    p = tmp_path / "sourced.html"
    p.write_text(SOURCED_DECK, encoding="utf-8")
    return p


def test_deck_pages_keeps_every_class_by_default(sourced):
    pages = deck_pages(sourced)
    assert "Source: Acme survey" in pages[0]
    assert "nested 13.7%" in pages[1]


def test_deck_pages_drops_an_excluded_class_and_its_subtree(sourced):
    pages = deck_pages(sourced, exclude_classes=("source",))
    assert pages == ["Acme ships 8 of 10 body text", "Second page"]


def test_deck_pages_excluding_the_slide_class_leaves_empty_pages(sourced):
    assert deck_pages(sourced, exclude_classes=("slide",)) == ["", ""]


def test_deck_text_page_selects_one_page(two_pages):
    assert "88.8%" not in deck_text(two_pages, page=1)
    assert "88.8%" in deck_text(two_pages, page=2)


def test_deck_text_without_page_still_joins_every_page(two_pages):
    """The historical behaviour is kept and is exactly what the next test catches."""
    t = deck_text(two_pages)
    assert "3,142" in t and "88.8%" in t


def test_a_slide_1_label_cannot_bind_against_a_slide_2_token(two_pages):
    """THE REGRESSION. A shipped deck stated a rate in words on slide 1 and as a figure only
    on slide 2. Binding against the joined deck bound that label green and the claim was
    on the wrong page. Revert bind_deck to the whole deck and this test must fail."""
    sc = SlideCheck("slide 1", quiet=True)
    sc.bind_deck(two_pages)
    sc.check("prior service rate (slide: 88.8%)", 88.8, 88.8)
    assert sc.failures, "a slide-1 label bound against a token only slide 2 prints"
    assert "88.8%" in sc.failures[0]


def test_a_slide_2_label_binds_against_its_own_page(two_pages):
    sc = SlideCheck("slide 2", quiet=True)
    sc.bind_deck(two_pages)
    sc.check("prior service rate (slide: 88.8%)", 88.8, 88.8)
    assert sc.failures == []


def test_an_explicit_page_overrides_the_slide_name(two_pages):
    sc = SlideCheck("coverage", quiet=True)
    sc.bind_deck(two_pages, page=2)
    sc.check("rate (slide: 88.8%)", 88.8, 88.8)
    assert sc.failures == []


def test_a_nameless_slide_falls_back_to_the_whole_deck_and_says_so(two_pages):
    """Falling back is allowed. Falling back SILENTLY is what made the defect invisible."""
    sc = SlideCheck("coverage", quiet=True)
    sc.bind_deck(two_pages)
    sc.check("rate (slide: 88.8%)", 88.8, 88.8)
    assert sc.failures == []
    assert "WHOLE DECK" in sc.coverage_note()


def test_binding_a_page_the_deck_does_not_render_fails_loudly(two_pages):
    """Asking for page 9 of a 2-page deck must not quietly bind against everything."""
    sc = SlideCheck("slide 9", quiet=True)
    sc.bind_deck(two_pages)
    assert sc.failures and "does not render" in sc.failures[0]
    assert "NOT BOUND TO A DECK" in sc.coverage_note()


def test_page_zero_does_not_silently_return_the_last_page(two_pages):
    """pages[0-1] is pages[-1] in Python -- a 0 would bind slide "0" against the LAST
    page and report it bound. Surfaced by a surviving IF_FALSE mutant on the bounds
    guard: page 9 raises IndexError from the list itself, so page 9 alone never tested
    the guard, and only a 0 does."""
    with pytest.raises(IndexError):
        deck_text(two_pages, page=0)
    with pytest.raises(IndexError):
        deck_text(two_pages, page=-1)


def test_an_explicit_page_beats_a_contradicting_slide_name(two_pages):
    """The name says 1 and the caller says 2. If the explicit argument is ignored the
    label binds against page 1, where 88.8% is not printed. The earlier override test
    used a nameless slide, so it passed either way -- surfaced by a surviving IF_TRUE
    mutant on `if page is None`."""
    sc = SlideCheck("slide 1", quiet=True)
    sc.bind_deck(two_pages, page=2)
    sc.check("rate (slide: 88.8%)", 88.8, 88.8)
    assert sc.failures == []
    assert "page 2" in sc.coverage_note()


# ---------------------------------------------------------------------------
# provenance(): every printed number against the script outputs (2026-12-14, S7).
# One row per spelling of a printed number. Invented widget figures only.
# ---------------------------------------------------------------------------

import slide_check as sc  # noqa: E402

PROV_ROWS = [
    ("plain integer, exact", "<p>470 units</p>", "units=470", True),
    ("integer typed by hand", "<p>471 units</p>", "units=470", False),
    ("thousands comma", "<p>2,746 units</p>", "units: 2746", True),
    ("percent, output as a share", "<p>61.4%</p>", "rate 0.6137", True),
    ("percent, output as a percent", "<p>61.4%</p>", "rate 61.37", True),
    ("percent nobody computed", "<p>61.9%</p>", "rate 0.6137", False),
    ("money with K", "<p>$27.4K a month</p>", "net 27381.6", True),
    ("money with K, wrong", "<p>$27.7K a month</p>", "net 27381.6", False),
    ("money, plain", "<p>$6.19 an order</p>", "fee 6.1925", True),
    ("decimal count", "<p>4.75 parts</p>", "mean 4.75", True),
    ("scientific notation output", "<p>0.07 per call</p>", "cost 7.0e-02", True),
]


@pytest.mark.parametrize("label,body,output,traced", PROV_ROWS,
                         ids=[r[0] for r in PROV_ROWS])
def test_provenance_traces_each_printed_number(tmp_path, label, body, output, traced):
    deck = tmp_path / "deck.html"
    deck.write_text('<div class="slide">' + body + "</div>", encoding="utf-8")
    out = tmp_path / "out.txt"
    out.write_text(output + "\n", encoding="utf-8")
    rows = sc.provenance(deck, [out])
    assert len(rows) == 1, rows
    assert rows[0]["traced"] is traced and rows[0]["page"] == 1


SKIP_ROWS = [
    ("small ordinal", "<p>Step 3 of the plan</p>"),
    ("year", "<p>Since 2025</p>"),
    ("inside a word", "<p>Line L867 and v6</p>"),
]


@pytest.mark.parametrize("label,body", SKIP_ROWS, ids=[r[0] for r in SKIP_ROWS])
def test_provenance_skips_what_is_not_a_quantity(tmp_path, label, body):
    deck = tmp_path / "deck.html"
    deck.write_text('<div class="slide">' + body + "</div>", encoding="utf-8")
    out = tmp_path / "out.txt"
    out.write_text("nothing\n", encoding="utf-8")
    assert sc.provenance(deck, [out]) == []


def test_provenance_cli_exits_2_on_an_untraced_number_and_writes_nothing(tmp_path, capsys):
    deck = tmp_path / "deck.html"
    deck.write_text('<div class="slide"><p>470 units</p></div>'
                    '<div class="slide"><p>471 units</p></div>', encoding="utf-8")
    out = tmp_path / "out.txt"
    out.write_text("470\n", encoding="utf-8")
    before = sorted(p.name for p in tmp_path.iterdir())
    assert sc.main(["provenance", str(deck), "--outputs", str(out), "--json"]) == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["printed"] == 2
    assert payload["untraced"] == [{"page": 2, "printed": "471", "traced": False}]
    assert sorted(p.name for p in tmp_path.iterdir()) == before


def test_provenance_cli_exits_0_when_everything_traces(tmp_path):
    deck = tmp_path / "deck.html"
    deck.write_text('<div class="slide"><p>470 units</p></div>', encoding="utf-8")
    out = tmp_path / "out.txt"
    out.write_text("470\n", encoding="utf-8")
    assert sc.main(["provenance", str(deck), "--outputs", str(out)]) == 0


def test_provenance_cli_exits_4_on_an_unreadable_output(tmp_path):
    deck = tmp_path / "deck.html"
    deck.write_text('<div class="slide"><p>470</p></div>', encoding="utf-8")
    assert sc.main(["provenance", str(deck), "--outputs", str(tmp_path / "no.txt")]) == 4


def test_provenance_cli_text_report_names_the_count_and_each_untraced_number(tmp_path, capsys):
    deck = tmp_path / "deck.html"
    deck.write_text('<div class="slide"><p>380 widgets</p></div>'
                    '<div class="slide"><p>383 widgets</p></div>', encoding="utf-8")
    out = tmp_path / "out.txt"
    out.write_text("widgets=380\n", encoding="utf-8")
    assert sc.main(["provenance", str(deck), "--outputs", str(out)]) == 2
    text = capsys.readouterr().out
    assert not text.lstrip().startswith("{")
    assert "1 of 2 printed numbers trace to a script output" in text
    assert "  page 2: 383 is in no output" in text


def test_provenance_cli_says_why_on_an_unreadable_output(tmp_path, capsys):
    deck = tmp_path / "deck.html"
    deck.write_text('<div class="slide"><p>380</p></div>', encoding="utf-8")
    assert sc.main(["provenance", str(deck), "--outputs", str(tmp_path / "gone.txt")]) == 4
    assert "cannot read:" in capsys.readouterr().err


def test_provenance_runs_as_a_script_and_returns_the_exit_code(tmp_path):
    import subprocess
    deck = tmp_path / "deck.html"
    deck.write_text('<div class="slide"><p>383 widgets</p></div>', encoding="utf-8")
    out = tmp_path / "out.txt"
    out.write_text("widgets=380\n", encoding="utf-8")
    script = Path(__file__).resolve().parents[2] / "tools" / "slide_check.py"
    r = subprocess.run([sys.executable, str(script), "provenance", str(deck),
                        "--outputs", str(out)], capture_output=True, text=True)
    assert r.returncode == 2, r.stderr
    assert "page 1: 383 is in no output" in r.stdout
