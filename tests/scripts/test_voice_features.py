"""voice_features measures the user's own voice, not the owner's (F2; owner ruling A2,
2026-11-29: phrases and sign-off derived from her own emails). Every email here is a
synthetic fixture."""
import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))
import voice_features as vf  # noqa: E402

EMAILS = [
    "Hi Sam,\n\nI keep coming back to the operating cadence question. Shall we compare notes "
    "on Thursday? Happy to bring the draft.\n\nCheers,\nRobin\n",
    "Hi Lee,\n\nThe operating cadence piece is where I can help most. Could we compare notes "
    "next week?\n\nCheers,\nRobin\n",
    "Hi Ana,\n\nCongrats on the launch. The operating cadence you described sounds familiar; "
    "I would love to compare notes.\n\nWarmly,\nRobin\n",
]


def _md(body: str, subject: str = "Hello") -> str:
    return f"# {subject}\n\n> **To:** someone\n> **Date:** 2026-11-01\n\n{body}"


def test_no_fixed_phrase_list_is_left_in_the_module():
    # The owner's 14 phrases were a constant; the list now comes from the corpus.
    assert not getattr(vf, "SIGNATURE_PHRASES", [])


def test_phrases_are_derived_from_the_users_own_corpus():
    phrases = vf.derive_phrases(EMAILS)
    assert "operating cadence" in phrases and "compare notes" in phrases
    assert all(len(p.split()) >= 2 for p in phrases)
    # a phrase in one email only is not the user's habit
    assert "the launch" not in phrases


def test_a_function_word_pair_is_not_a_signature_phrase():
    assert "on the" not in vf.derive_phrases(["on the x " * 3, "on the y " * 3])


def test_a_signoff_followed_by_any_name_is_found():
    assert vf.find_signoff(EMAILS[0]) == "Cheers"
    assert vf.find_signoff(EMAILS[2]) == "Warmly"
    assert vf.find_signoff("Thanks,\n\nCasey Ortiz\n") == "Thanks"
    assert vf.find_signoff("no sign-off here") == ""


def test_compute_features_counts_the_phrases_it_is_given():
    f = vf.compute_features(EMAILS[0], phrases=["operating cadence"])
    assert f["signature_phrases"] == {"operating cadence": 1}
    assert vf.compute_features(EMAILS[0])["signature_phrases"] == {}


def test_the_cli_reports_phrases_built_from_the_corpus(tmp_path):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    for i, e in enumerate(EMAILS):
        (corpus / f"e{i}.md").write_text(_md(e))
    out_json, out_md = tmp_path / "f.json", tmp_path / "f.md"
    r = subprocess.run([sys.executable, str(REPO / "tools/voice_features.py"), "--corpus",
                        str(corpus), "--output-json", str(out_json), "--output-md", str(out_md)],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    agg = json.loads(out_json.read_text())["aggregate"]
    assert agg["signature_phrases_total"]["operating cadence"] == 3
    assert agg["signoff_distribution"] == {"Cheers": 2, "Warmly": 1}
    assert "operating cadence" in out_md.read_text()


def test_one_too_short_floor_shared_by_both_corpus_writers():
    import setup_voice
    import voice_extract
    assert setup_voice.MIN_CHARS is voice_extract.MIN_CHARS


def test_the_holdout_gate_reads_the_users_table_once_the_new_hook_exists(monkeypatch):
    # Routed from S7: once its staged check_draft_voice (body_violations over the user's own
    # table) is installed, setup_voice's holdout gate uses it; until then, PATTERNS.
    import check_draft_voice
    import setup_voice
    calls = []
    monkeypatch.setattr(check_draft_voice, "load_voice_gate", lambda: "gate", raising=False)
    monkeypatch.setattr(check_draft_voice, "load_user_table", lambda: "table", raising=False)
    monkeypatch.setattr(check_draft_voice, "body_violations",
                        lambda b, g, t: calls.append((b, g, t)) or ["user rule hit"], raising=False)
    assert setup_voice.gate_hits("some text") == ["user rule hit"]
    assert calls == [("some text", "gate", "table")]


def test_without_the_new_hook_the_holdout_gate_is_the_built_in_list(monkeypatch):
    import check_draft_voice
    import setup_voice
    monkeypatch.delattr(check_draft_voice, "body_violations", raising=False)
    assert isinstance(setup_voice.gate_hits("some text"), list)


def test_a_paragraph_opening_with_thanks_for_is_not_a_signoff():
    body = ("Hi Sam,\n\nThanks for an update and would appreciate any feedback as well.\n\n"
            "Looking forward to it.\n\nBest,\nRobin\n")
    assert vf.find_signoff(body) == "Best"
    assert vf.find_signoff("Thanks for considering,\nRobin Quillfeather\n") == "Thanks for considering"


def test_links_greetings_and_the_users_name_are_not_phrases():
    bodies = [f"Hi Dan,\n\nMy calendar is here https://cal.example.com/robin-q/chat and "
              f"Robin Quillfeather wrote the data model. Then {i}.\n\nBest,\nRobin\n"
              for i in range(3)]
    phrases = vf.derive_phrases(bodies, exclude_words=["Robin", "Quillfeather"])
    assert "data model" in phrases
    assert not [p for p in phrases if "robin" in p or "quillfeather" in p or "example" in p
                or "hi dan" in p or "https" in p]
