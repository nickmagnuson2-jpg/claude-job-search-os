"""artifact_vocab.py: the one vocabulary for artifacts named in, or carried by, an outreach.

Three properties are pinned here:
  * the Artifact-cell tokens added 2026-10-26 (page, demo, takehome, note, none) are
    CANONICAL only, with no free-text alias, so plain English in a Summary cell
    ("golden playbook", "thank-you note") never reads as an artifact;
  * `demo` is its own token, no longer an alias of `link`;
  * check_cell(), the validator both the outreach-log parser and its row writer call,
    accepts empty, `none` and `<canonical type>:<ref>`, and nothing else.

Placeholders only (Acme, Casey Doe). This file is public.
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import artifact_vocab as av  # noqa: E402

SCRIPT = ROOT / "tools" / "artifact_vocab.py"


def cli(*args) -> tuple[int, dict | None, str]:
    proc = subprocess.run([sys.executable, str(SCRIPT), *args],
                          capture_output=True, text=True)
    out = proc.stdout.strip()
    try:
        return proc.returncode, json.loads(out), out
    except ValueError:
        return proc.returncode, None, out


# ------------------------------------------------------------ the vocabulary


def test_canonical_order_is_the_old_six_then_the_five_cell_tokens():
    assert av.valid_tokens() == ["cv", "cover-letter", "deck", "portfolio", "writeup", "link",
                                 "page", "demo", "takehome", "note", "none"]


@pytest.mark.parametrize("token", ["page", "demo", "takehome", "note", "none"])
def test_each_new_token_canonicalizes_to_itself(token):
    assert av.canonicalize(token) == token
    assert av.canonicalize(token.upper()) == token


def test_demo_is_its_own_token_not_a_link():
    assert av.canonicalize("demo") == "demo"
    assert av.find_in_text("shared the Acme demo") == ["demo"]
    assert av.find_transmitted_in_text("demo link sent to Casey Doe") == ["link", "demo"]


@pytest.mark.parametrize("text", [
    "thank-you note after the call",
    "the golden playbook they described",
    "a page of notes on the use case",
    "none of this was attached",
    "the takehome is due Friday",
])
def test_new_tokens_have_no_free_text_alias(text):
    """A Summary cell's plain English must not read as a page, note, takehome or none."""
    assert av.find_in_text(text) == []


def test_old_aliases_still_map():
    assert av.canonicalize("Résumé") == "cv"
    assert av.canonicalize("cover letter") == "cover-letter"
    assert av.canonicalize("cover  letter") == "cover-letter"
    assert av.canonicalize("work-samples") == "portfolio"
    assert av.canonicalize("banana") is None


def test_find_in_text_returns_canonical_order_deduped():
    assert av.find_in_text("slides and a resume, plus the CV again and a deck") == ["cv", "deck"]


# ------------------------------------------------------------ check_cell


@pytest.mark.parametrize("cell", [
    "",
    "none",
    "page:acme-playbook.example.com",
    "demo:acme-demo.example.com",
    "takehome:output/acme/case-brief.pdf",
    "note:Google Doc (market research)",
    "cv:output/acme/cv.pdf",
    "writeup:a: label with a colon",
])
def test_check_cell_accepts(cell):
    assert av.check_cell(cell) is None


@pytest.mark.parametrize("cell,needle", [
    ("banana:x", "unknown artifact type 'banana'"),
    ("resume:output/acme/cv.pdf", "unknown artifact type 'resume'"),
    ("none:anything", "unknown artifact type 'none'"),
    ("Page:x", "unknown artifact type 'Page'"),
    ("page", "needs a ref"),
    ("page:", "needs a ref"),
    ("page:   ", "needs a ref"),
    ("None", "unknown artifact type"),
])
def test_check_cell_refuses(cell, needle):
    problem = av.check_cell(cell)
    assert problem is not None and needle in problem, problem


def test_check_cell_refusal_lists_the_valid_tokens():
    assert "takehome" in av.check_cell("banana:x")


def test_check_cell_needs_ref_names_the_type():
    assert av.check_cell("deck") == "artifact 'deck' needs a ref: write deck:<url, path or label>"


# ------------------------------------------------------------ CLI


def test_cli_list():
    code, out, _ = cli("--list")
    assert code == 0 and out == {"valid_tokens": av.valid_tokens()}


def test_cli_canonicalize_known_and_unknown():
    code, out, _ = cli("--canonicalize", "slides")
    assert code == 0 and out == {"input": "slides", "canonical": "deck"}
    code, out, _ = cli("--canonicalize", "banana")
    assert code == 4
    assert out["error"] == "unknown artifact token: banana"
    assert out["valid_tokens"] == av.valid_tokens()


def test_cli_find_in_text():
    code, out, _ = cli("--find-in-text", "deck attached")
    assert code == 0 and out == {"text": "deck attached", "artifacts": ["deck"]}


def test_cli_empty_find_in_text_is_still_a_query():
    code, out, _ = cli("--find-in-text", "")
    assert code == 0 and out == {"text": "", "artifacts": []}


def test_cli_with_no_arguments_prints_help():
    code, out, raw = cli()
    assert code == 0 and out is None and "usage" in raw


# ------------------------------------------------------------ transmission sense
# Each case pins one decision inside find_transmitted_in_text / _nearest.

FILLER = " and some unrelated words about the weather and the week ahead and the rest"


def test_a_marker_overlapping_the_mention_is_distance_zero():
    """'resume' sits inside the dated filename: the positive overlaps it (distance 0) and
    beats the negative 8 chars away."""
    assert av.find_transmitted_in_text("offered 010226-resume.pdf") == ["cv"]


def test_a_negative_beyond_the_window_does_not_count():
    text = "CV attached" + FILLER + " offered"
    assert len(text) - len("offered") - len("CV") > av._WINDOW
    assert av.find_transmitted_in_text(text) == ["cv"]


def test_a_positive_beyond_the_window_does_not_count():
    text = "CV" + FILLER + " attached"
    assert av.find_transmitted_in_text(text) == []


def test_the_nearest_marker_wins_not_the_farthest():
    text = "resume attached, offered a call, then later on it was sent"
    assert av.find_transmitted_in_text(text) == ["cv"]


def test_a_tie_between_positive_and_negative_is_not_a_send():
    assert av.find_transmitted_in_text("offered resume attached") == []


def test_no_positive_marker_is_not_a_send():
    assert av.find_transmitted_in_text("the resume thread") == []


# A denied send is not a send, whichever verb is denied and however the denial is spelled.
NEGATED_VERBS = ("sent", "attached", "enclosed", "shared", "included")


@pytest.mark.parametrize("verb", NEGATED_VERBS)
@pytest.mark.parametrize("shape", [
    "CV not {v}",
    "CV never {v}",
    "CV not yet {v}",
    "CV has not been {v}",
    "CV was never actually {v}",
    "CV wasn't {v}",
    "CV wasn\u2019t {v}",
    "CV hasnt been {v}",
    "CV cannot be {v}",
    "CV no longer {v}",
    "no resume {v}",
    "NO CV {v} (on purpose)",
    "no tailored resume was {v}",
    "no resume or cover letter {v}",
    "neither CV nor cover letter {v}",
    "there wasn't a resume {v}",
    "CV ready, nothing {v}",
    "CV ready, no attachment {v}",
])
def test_a_negated_verb_is_not_a_send(shape, verb):
    assert av.find_transmitted_in_text(shape.format(v=verb)) == []


@pytest.mark.parametrize("text", [
    "emailed them without attaching the CV",
    "replied without sharing the CV",
    "replied without attaching or sending a CV",
    "did not attach the CV",
    "sent without a resume",
    "Sent the letter alone, no CV",
    "sent the intro, not the CV",
    "sent the intro with no CV or cover letter",
    "CV, deck not sent",
    "CV and deck not sent",
])
def test_an_artifact_named_as_left_out_is_not_a_send(text):
    assert av.find_transmitted_in_text(text) == []


def test_a_long_list_of_denied_artifacts_is_read_in_time():
    """A pattern that listed "resume" twice took exponential time: 30 items did not finish."""
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import artifact_vocab as av; "
            "assert av.find_transmitted_in_text('no ' + 'resume or ' * 450) == []")
    tools = str(Path(av.__file__).resolve().parent)
    subprocess.run([sys.executable, "-c", code, tools], check=True, timeout=20)


@pytest.mark.parametrize("text,want", [
    ("CV sent, no cover letter needed", ["cv"]),
    ("CV attached, cover letter not sent", ["cv"]),
    ("CV not sent, deck attached", ["deck"]),
    ("CV, deck not sent, portfolio attached", ["portfolio"]),
    ("sent the deck, no CV attached", ["deck"]),
    ("sent the deck, CV not shared", ["deck"]),
    ("sent over my long tailored CV but deck not attached", ["cv"]),
    ("attached the deck, not the CV", ["deck"]),
    ("CV attached (an exception to the no-CV rule)", ["cv"]),
    ("resume attached (the Acme CV, not the Northwind CV)", ["cv"]),
])
def test_a_negation_binds_to_its_own_artifact(text, want):
    assert av.find_transmitted_in_text(text) == want


@pytest.mark.parametrize("text", [
    "no reply so sent the CV",
    "no reply since the CV was sent",
    "Never heard back and sent the CV",
    "No changes. CV attached",
    "Not a fit for the first role, CV sent for the second",
    "No, CV attached",
    "not only sent the CV",
    "CV sent, not yet answered",
    "CV sent; no reply",
    "client sent the CV",
])
def test_a_negation_of_something_else_keeps_the_send(text):
    assert av.find_transmitted_in_text(text) == ["cv"]


# ------------------------------------------------------------ main() return codes in process
#
# Added 2026-12-03 (swarm-120326 L6). The first whole-file mutation run left main()'s
# second, third and fourth `return 0` alive (keys RETURN_NONE::06d3d9b2.2/.3/.4): at the
# process boundary SystemExit(None) and SystemExit(0) both exit 0. main() is also called
# in process, where None is not 0, so each success path is pinned here by its return value.

@pytest.mark.parametrize("argv", [
    ["--list"],
    ["--find-in-text", "deck attached"],
    ["--canonicalize", "cv"],
    [],
])
def test_main_returns_int_zero_on_every_success_path(monkeypatch, capsys, argv):
    monkeypatch.setattr(sys, "argv", ["artifact_vocab.py", *argv])
    assert av.main() == 0
    assert capsys.readouterr().out


def test_main_returns_4_for_an_unknown_token(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["artifact_vocab.py", "--canonicalize", "zzz-not-a-token"])
    assert av.main() == 4
    assert "unknown artifact token" in capsys.readouterr().out


@pytest.mark.parametrize("text,sent", [
    ("I did not attach the CV, sent the deck", ["deck"]),
    ("Did not include the CV, shared the deck", ["deck"]),
    ("Never attached the CV. Sent the deck.", ["deck"]),
    ("Sent the deck, did not attach the CV", ["deck"]),
    ("Did not attach the CV at first, attached the CV later", ["cv"]),
])
def test_a_denied_artifact_does_not_borrow_the_send_of_the_next_clause(text, sent):
    assert av.find_transmitted_in_text(text) == sent


@pytest.mark.parametrize("text,sent", [
    ("CV not properly attached", []),
    ("didn't really attach the CV", []),
    ("CV is not going to be sent", []),
    ("CV is unlikely to be sent", []),
    ("forgot to attach the CV", []),
    ("not sure if the CV was sent", []),
    ("no CV and cover letter attached", []),
    ("CV attached, but not sent", []),
    ("CV attached and not sent", []),
    ("CV was attached but was never sent", []),
    ("CV attached, but it was never sent", []),
    ("CV attached, the old printer that never sent pages works", ["cv"]),
    ("deck attached, CV not yet", ["deck"]),
    ("deck sent but CV wasn't", ["deck"]),
    ("didn't attach the CV so sent the deck", ["deck"]),
    ("did not attach the updated CV and sent the deck", ["deck"]),
    ("CV sent without a cover letter", ["cv"]),
    ("no reply after the CV was sent", ["cv"]),
])
def test_a_negation_reaches_to_the_end_of_its_clause(text, sent):
    assert av.find_transmitted_in_text(text) == sent
