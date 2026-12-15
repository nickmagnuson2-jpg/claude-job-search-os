"""render_slides: which elements are slides, and what text each slide holds.

Origin (S6, swarm 121426): `class="slide[^"]*"` counted every slide-* child as a slide too,
because slide-head, slide-foot, slide-body and slide-counter start with the same letters,
and isolate() matched only <div>, so a deck of <section class="slide"> got none marked.
Placeholder decks only.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import render_slides  # noqa: E402

@pytest.fixture(autouse=True)
def _cwd_in_tmp(monkeypatch, tmp_path):
    """Run every test from its own temp folder, so nothing a test or a mutant writes
    with a relative path lands in the checkout."""
    monkeypatch.chdir(tmp_path)


# (class attribute, is a slide)
CLASS_ROWS = [
    ('class="slide"', True),
    ('class="slide active"', True),
    ('class="x slide"', True),
    ("class='slide'", True),
    ('class="slide-head"', False),
    ('class="slide-foot"', False),
    ('class="slide-body col"', False),
    ('class="slide-counter"', False),
    ('class="slides"', False),
    ('class="noslide"', False),
    ('data-x="slide"', False),
    ("", False),
]


@pytest.mark.parametrize("attrs,expected", CLASS_ROWS)
def test_is_slide_tag(attrs, expected):
    assert render_slides.is_slide_tag(" " + attrs) is expected


@pytest.mark.parametrize("attrs,expected", CLASS_ROWS)
def test_slide_count_counts_only_the_slide_token(attrs, expected):
    html = f"<body><section {attrs}><div class=\"slide-head\">t</div></section></body>"
    assert render_slides.slide_count(html) == (1 if expected else 0)


@pytest.mark.parametrize("tag", ["div", "section", "article"])
def test_slide_count_any_element(tag):
    html = "".join(f'<{tag} class="slide"><p class="slide-foot">f</p></{tag}>' for _ in range(3))
    assert render_slides.slide_count(html) == 3


def test_no_slide_counts_zero():
    assert render_slides.slide_count("<div class='slide-body'>x</div>") == 0


DECK = (
    '<section class="slide active cover-slide"><h1 class="slide-head">Cover</h1></section>'
    '<section class="slide"><div class="slide-body">Body two</div></section>'
    '<div class="x slide"><p>Third</p></div>'
)


def test_isolate_marks_every_slide_in_order():
    out = render_slides.isolate(DECK, 2)
    assert out.count('data-page="1"') == 1
    assert out.count('data-page="3"') == 1
    assert '<section class="slide active cover-slide" data-page="1">' in out
    assert '<section class="slide" data-page="2">' in out
    assert '<div class="x slide" data-page="3">' in out
    assert '<h1 class="slide-head">' in out, "a slide-head is not a slide"
    assert '.slide:not([data-page="2"]){display:none' in out


def test_isolate_keeps_the_rest_of_the_document():
    out = render_slides.isolate(DECK, 1)
    assert out.startswith('<section class="slide active cover-slide" data-page="1">')
    assert "Body two" in out and "Third" in out


def test_isolate_self_closed_slide_tag():
    out = render_slides.isolate('<div class="slide"/>', 1)
    assert out.startswith('<div class="slide" data-page="1"')


TEXT_DECK = (
    "<html><head><style>.slide{}</style></head><body>"
    '<section class="slide"><h2>Title one</h2><p>Band 10 to 20<sup>1</sup> rate</p>'
    "<script>var hidden = 1;</script><svg><path d='M0'/><text>axis</text></svg></section>"
    '<section class="slide"><p>Second<br>slide</p><img src="x.png"><p>end</p></section>'
    "<p>outside</p></body></html>"
)


def test_slide_texts_one_entry_per_slide():
    texts = render_slides.slide_texts(TEXT_DECK)
    assert len(texts) == 2
    assert "outside" not in " ".join(texts)


@pytest.mark.parametrize("mode,present,absent", [
    ("drop", ["Title one", "20", "rate", "axis"], ["201", "hidden"]),
    ("glue", ["201", "axis"], ["hidden"]),
])
def test_slide_texts_superscripts(mode, present, absent):
    text = render_slides.slide_texts(TEXT_DECK, sup=mode)[0]
    for p in present:
        assert p in text, (mode, p, text)
    for a in absent:
        assert a not in text, (mode, a, text)


@pytest.mark.parametrize("mode,words", [
    ("drop", ["Title", "one", "Band", "10", "to", "20", "rate", "axis"]),
    ("glue", ["Title", "one", "Band", "10", "to", "201", "rate", "axis"]),
])
def test_slide_texts_exact_words(mode, words):
    assert render_slides.slide_texts(TEXT_DECK, sup=mode)[0].split() == words


def test_slide_texts_glue_with_no_text_before():
    text = render_slides.slide_texts('<div class="slide"><sup>2</sup>x</div>', sup="glue")[0]
    assert "2" in text


def test_slide_texts_void_elements_do_not_end_the_slide():
    texts = render_slides.slide_texts(TEXT_DECK)
    assert "end" in texts[1] and "slide" in texts[1]


def test_slide_texts_rejects_unknown_sup_mode():
    with pytest.raises(ValueError):
        render_slides.slide_texts(TEXT_DECK, sup="keep")


def test_slide_texts_style_and_script_excluded_after_close():
    html = ('<div class="slide"><style>.a{}</style>visible<script>x=1</script>'
            "also</div>")
    assert render_slides.slide_texts(html)[0].split() == ["visible", "also"]


def test_main_missing_deck_exits_4(tmp_path):
    assert render_slides.main([str(tmp_path / "none.html")]) == 4


# ---------------------------------------------------------------------------
# Mutation survivors (run 1 on the build commit) in the lines this branch changed.
# ---------------------------------------------------------------------------

def test_slide_texts_stray_void_end_tag_does_not_close_the_slide():
    """A stray </br> must not count as closing an element: the text after </p> is still
    inside the slide."""
    html = '<section class="slide"><p>north</br></p>gate</section>'
    assert render_slides.slide_texts(html) == ["north gate"]


def test_slide_texts_flushes_text_the_parser_holds_back():
    """A deck ending in an unterminated entity: the parser keeps the tail back until
    close(), and that text belongs to the last slide."""
    assert render_slides.slide_texts('<section class="slide">ledger &amp') == ["ledger &"]
