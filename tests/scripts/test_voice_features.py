"""voice_features measures the user's own voice, not the owner's (F2; owner ruling A2,
2026-11-29: phrases and sign-off derived from the user's own emails). Every email here is a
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
    assert setup_voice.too_short is voice_extract.too_short


def test_the_too_short_floor_is_exactly_min_chars():
    import voice_extract
    n = voice_extract.MIN_CHARS
    assert voice_extract.too_short("x" * (n - 1)) is True
    assert voice_extract.too_short("x" * n) is False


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



# --- mutation survivors, mvp-code-1129 7161c0a6 (S1 2026-11-29) ------------------------------

def test_a_phrase_inside_a_longer_one_in_the_same_emails_is_dropped():
    bodies = ["Our quarterly operating cadence matters. " * 1,
              "Set the quarterly operating cadence today.",
              "A quarterly operating cadence again."]
    assert vf.derive_phrases(bodies) == ["quarterly operating cadence"]


def test_a_shorter_phrase_in_more_emails_than_the_longer_one_is_kept():
    bodies = ["The quarterly operating cadence works.", "The quarterly operating cadence again.",
              "An operating cadence alone.", "Operating cadence once more."]
    out = vf.derive_phrases(bodies)
    assert out[0] == "operating cadence" and "quarterly operating cadence" in out


def test_derive_phrases_stops_at_top():
    bodies = ["alpha beta gamma delta epsilon zeta"] * 3
    assert len(vf.derive_phrases(bodies, top=2)) == 2


def test_user_name_parts_is_empty_outside_a_repo_with_a_profile(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert vf._user_name_parts() == []


def test_the_module_imports_as_part_of_the_tools_package():
    r = subprocess.run([sys.executable, "-I", "-c",
                        f"import sys; sys.path.insert(0, {str(REPO)!r}); import tools.voice_features"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


# --- rerun survivors, 2e63b61b (S1 2026-11-29) -------------------------------------------------

class _Exec:
    def __init__(self, value):
        self.value = value

    def execute(self):
        return self.value


class _Messages:
    def __init__(self, msgs):
        self.msgs = msgs

    def list(self, **kw):
        return _Exec({"messages": [{"id": k} for k in self.msgs]})

    def get(self, userId, id, format):
        return _Exec(self.msgs[id])


class _Service:
    def __init__(self, msgs):
        self._m = _Messages(msgs)

    def users(self):
        return self

    def messages(self):
        return self._m


def test_the_gmail_pull_skips_a_body_under_the_floor_and_keeps_one_at_it(tmp_path, monkeypatch, capsys):
    """voice_extract.main's call site of too_short (the helper alone was tested; the loop that
    calls it was not, because it needs Gmail). A stub service feeds one short and one long
    email from the user."""
    import types
    import voice_extract as ve
    n = ve.MIN_CHARS
    hdr = [{"name": "From", "value": "me@example.org"}, {"name": "To", "value": "x@example.org"},
           {"name": "Subject", "value": "Hello"}, {"name": "Date", "value": "Mon, 2 Nov 2026 10:00:00 +0000"}]
    msgs = {"a": {"payload": {"headers": hdr, "_text": "y" * (n - 1)}},
            "b": {"payload": {"headers": hdr, "_text": "z" * (n + 5)}}}
    fake = types.ModuleType("googleapiclient.discovery")
    fake.build = lambda *a, **k: _Service(msgs)
    monkeypatch.setitem(sys.modules, "googleapiclient", types.ModuleType("googleapiclient"))
    monkeypatch.setitem(sys.modules, "googleapiclient.discovery", fake)
    monkeypatch.setattr(ve, "get_or_refresh_creds", lambda d: None)
    monkeypatch.setattr(ve, "find_label_id", lambda s, name: "L1")
    monkeypatch.setattr(ve, "extract_body", lambda p: p["_text"])
    monkeypatch.setattr(ve, "clean_body", lambda t: t)
    monkeypatch.setattr(sys, "argv", ["voice_extract.py", "--repo-root", str(tmp_path),
                                      "--sender", "me@example.org", "--dry-run"])
    ve.main()
    out = json.loads(capsys.readouterr().out)
    assert out["skipped_too_short"] == 1 and out["kept"] == 1
    assert out["messages"][0]["char_count"] == n + 5


def test_the_package_import_can_reach_facts_for_the_users_name():
    # voice_features imports facts inside _user_name_parts; without its sys.path line a package
    # import could not find it and the name exclusion would fail silently.
    r = subprocess.run([sys.executable, "-I", "-c",
                        f"import sys; sys.path.insert(0, {str(REPO)!r}); import tools.voice_features; "
                        "import importlib.util; assert importlib.util.find_spec('facts'), 'facts not reachable'"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
