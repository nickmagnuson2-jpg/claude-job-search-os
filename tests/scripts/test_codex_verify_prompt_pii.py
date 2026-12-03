"""A review prompt bound for a model with pii_gate set is gated before it leaves the machine.

Nick, 2026-11-28: Grok may review code, but "make sure that no personal PII is passed to
Grok". New text (target, claims, questions, every non-base diff line) BLOCKS on a denylist
token or a pipeline company word; base lines (removed, unchanged) are REDACTED in the prompt
that is sent. A PII-gated model's jail also denies output/ reads.
"""
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))
sys.path.insert(0, str(REPO))

import codex_verify as cv  # noqa: E402

TOKENS = ["Zorpex Quandary", "Blimfield"]
WORDS = ["Lantern"]


def _built(monkeypatch, tmp_path, diff="", target="review the parser", question=""):
    """A prompt from the real build_prompt, so the header the gate keys on cannot drift."""
    monkeypatch.setattr(cv, "gather_diff", lambda *a, **k: diff)
    monkeypatch.setattr(cv, "gather_env_facts", lambda root: "ENV FACTS")
    return cv.build_prompt(tmp_path, target, question, tmp_path / "r.md", None,
                           paths=["x.py"] if diff else [])


def test_a_token_in_the_target_blocks(monkeypatch, tmp_path):
    p = _built(monkeypatch, tmp_path, target="email Zorpex Quandary about it")
    assert cv.gate_prompt(p, TOKENS, WORDS)[1] == ["Zorpex Quandary"]


def test_a_clean_prompt_passes_unchanged(monkeypatch, tmp_path):
    p = _built(monkeypatch, tmp_path, diff="--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-a = 1\n+a = 2")
    sent, hits = cv.gate_prompt(p, TOKENS, WORDS)
    assert hits == [] and sent == p


def test_a_token_on_an_added_line_blocks(monkeypatch, tmp_path):
    p = _built(monkeypatch, tmp_path, diff="--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-old = 1\n+who = 'Blimfield'")
    assert cv.gate_prompt(p, TOKENS, WORDS)[1] == ["Blimfield"]


def test_an_added_line_starting_with_two_plus_signs_is_scanned(monkeypatch, tmp_path):
    p = _built(monkeypatch, tmp_path, diff="--- a/x.c\n+++ b/x.c\n@@ -1 +1 @@\n-x;\n++i; // Blimfield")
    assert cv.gate_prompt(p, TOKENS, WORDS)[1] == ["Blimfield"]


def test_a_new_file_name_blocks(monkeypatch, tmp_path):
    diff = ("diff --git a/output/blimfield.md b/output/Blimfield.md\nnew file mode 100644\n"
            "--- /dev/null\n+++ b/output/Blimfield.md\n@@ -0,0 +1 @@\n+hello")
    assert "Blimfield" in cv.gate_prompt(_built(monkeypatch, tmp_path, diff=diff), TOKENS, WORDS)[1]


def test_base_lines_are_redacted_in_the_sent_prompt_not_excused(monkeypatch, tmp_path):
    diff = ("--- a/x.py\n+++ b/x.py\n@@ -1,3 +1,3 @@\n owner = 'Blimfield'\n"
            "-name = 'Zorpex Quandary'\n+name = 'the owner'")
    sent, hits = cv.gate_prompt(_built(monkeypatch, tmp_path, diff=diff), TOKENS, WORDS)
    assert hits == []
    assert "Blimfield" not in sent and "Zorpex Quandary" not in sent
    assert sent.count("[redacted]") == 2


def test_a_lookalike_diff_fence_in_the_question_is_not_excused(monkeypatch, tmp_path):
    q = "see this:\n```diff\n owner = 'Blimfield'\n```"
    p = _built(monkeypatch, tmp_path, question=q,
               diff="--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-a = 1\n+a = 2")
    assert cv.gate_prompt(p, TOKENS, WORDS)[1] == ["Blimfield"]


def test_a_copy_of_the_real_header_in_the_question_makes_everything_new_text(monkeypatch, tmp_path):
    q = cv.DIFF_HEADER + " owner = 'Blimfield'\n```"
    p = _built(monkeypatch, tmp_path, question=q,
               diff="--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-a = 1\n+a = 2")
    assert cv.gate_prompt(p, TOKENS, WORDS)[1] == ["Blimfield"]


def test_a_header_with_no_closing_fence_makes_everything_new_text():
    # mutation r2 survivor: _split_diff_block's `if end < 0` guard
    p = "WHAT TO VERIFY: x\n\n" + cv.DIFF_HEADER + " owner = 'Blimfield'\n more"
    assert cv.gate_prompt(p, TOKENS, WORDS)[1] == ["Blimfield"]


def test_a_pipeline_company_word_used_as_a_name_blocks(monkeypatch, tmp_path):
    p = _built(monkeypatch, tmp_path, target="review the outreach to Lantern before Monday")
    assert cv.gate_prompt(p, TOKENS, WORDS)[1] == ["Lantern"]


def test_review_tokens_add_the_sealed_sibling_name_derived_not_spelled(tmp_path):
    root = tmp_path / "somerepo"
    (root / "tools").mkdir(parents=True)
    (root / "tools" / ".pii-denylist.txt").write_text("Blimfield\n", encoding="utf-8")
    toks = cv.review_pii_tokens(root)
    assert "Blimfield" in toks
    assert "somerepo-sealed" in toks


def test_review_tokens_fail_closed_without_a_denylist(tmp_path):
    root = tmp_path / "somerepo"
    (root / "tools").mkdir(parents=True)
    with pytest.raises(RuntimeError):
        cv.review_pii_tokens(root)


def test_only_grok_carries_the_gate():
    assert cv.MODELS["grok"].pii_gate is True
    assert cv.MODELS["codex"].pii_gate is False
    assert cv.MODELS["fable"].pii_gate is False


def test_a_gated_jail_denies_output_and_reopens_only_the_prior(tmp_path):
    prior = tmp_path / "output" / "analysis" / "prior.md"
    pol = cv.sandbox_policy(tmp_path, deny_output=True, read_allow=[prior])
    deny = f'(deny file-read* (subpath "{tmp_path.resolve()}/output"))'
    allow = f'(allow file-read* (literal "{prior.resolve()}"))'
    assert deny in pol and allow in pol
    assert pol.index(deny) > pol.index(f'(allow file-read* (subpath "{tmp_path.resolve()}/output/analysis"))')
    assert pol.index(allow) > pol.index(deny)
    assert deny not in cv.sandbox_policy(tmp_path)


def test_run_refuses_before_dispatch_when_new_text_has_a_hit(tmp_path, monkeypatch):
    monkeypatch.setattr(cv, "build_prompt", lambda *a, **k: "WHAT TO VERIFY: ask Blimfield")
    monkeypatch.setattr(cv, "review_pii_tokens", lambda root: TOKENS)
    monkeypatch.setattr(cv, "review_target_words", lambda root: WORDS)

    def no_dispatch(*a, **k):
        raise AssertionError("dispatched despite a PII hit")

    monkeypatch.setattr(cv, "jailed_argv", no_dispatch)
    monkeypatch.setattr(cv, "sandbox_policy", no_dispatch)
    with pytest.raises(SystemExit) as e:
        cv.run(tmp_path, "t", [], "", tmp_path / "r.md", None, False, model="grok")
    assert "BLOCKED" in str(e.value) and "1 " in str(e.value)


def test_run_print_only_does_not_need_the_scan(tmp_path, monkeypatch):
    monkeypatch.setattr(cv, "build_prompt", lambda *a, **k: "WHAT TO VERIFY: ask Blimfield")

    def no_scan(root):
        raise AssertionError("print-only sends nothing and must not need the denylist")

    monkeypatch.setattr(cv, "review_pii_tokens", no_scan)
    out = cv.run(tmp_path, "t", [], "", tmp_path / "r.md", None, True, model="grok")
    assert out["status"] == "printed"


# --- round 2 (Grok r2, Fable r2) ---

def test_a_removed_line_starting_with_two_dashes_and_a_hunk_header_are_redacted(monkeypatch, tmp_path):
    diff = ("--- a/x.sql\n+++ b/x.sql\n@@ -1,2 +1,2 @@ def owner(): # Blimfield\n"
            "--- note Blimfield\n+-- note moved")
    sent, hits = cv.gate_prompt(_built(monkeypatch, tmp_path, diff=diff), TOKENS, WORDS)
    assert hits == [] and "Blimfield" not in sent


def test_overlapping_tokens_are_redacted_longest_first(monkeypatch, tmp_path):
    toks = ["Zorpex", "Zorpex Quandary"]
    diff = "--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n x = 'Zorpex Quandary'\n-a = 1\n+a = 2"
    sent, _ = cv.gate_prompt(_built(monkeypatch, tmp_path, diff=diff), toks, [])
    assert "Quandary" not in sent and "Zorpex" not in sent


def test_target_words_fail_closed_when_the_list_is_missing(tmp_path):
    root = tmp_path / "somerepo"
    (root / "tools").mkdir(parents=True)
    with pytest.raises(RuntimeError):
        cv.review_target_words(root)


def test_a_gated_model_refuses_to_review_output_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(cv, "build_prompt", lambda *a, **k: "WHAT TO VERIFY: x")
    with pytest.raises(SystemExit) as e:
        cv.run(tmp_path, "t", ["output/acme/cover-letter.md"], "", tmp_path / "r.md", None, False,
               model="grok")
    assert "does not review output/" in str(e.value)


def test_a_gated_prior_outside_the_review_tree_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(cv, "build_prompt", lambda *a, **k: "WHAT TO VERIFY: x")
    with pytest.raises(SystemExit) as e:
        cv.run(tmp_path, "t", [], "", tmp_path / "r.md", "data/networking.md", False, model="grok")
    assert "--prior must sit under" in str(e.value)


def test_a_gated_prior_is_resolved_against_the_repo_and_its_folders_traversable(tmp_path, monkeypatch):
    seen = {}
    real_policy = cv.sandbox_policy

    def capture(root, extra_writable=(), **kw):
        seen.update(kw)
        raise SystemExit("stop here")

    monkeypatch.setattr(cv, "build_prompt", lambda *a, **k: "WHAT TO VERIFY: x")
    monkeypatch.setattr(cv, "review_pii_tokens", lambda root: TOKENS)
    monkeypatch.setattr(cv, "review_target_words", lambda root: WORDS)
    monkeypatch.setattr(cv, "sandbox_policy", capture)
    # P14 (2203.F1): the prior is now read and scanned, so it must exist and be clean.
    (tmp_path / "output" / "analysis").mkdir(parents=True)
    (tmp_path / "output" / "analysis" / "p.md").write_text("a clean prior review\n")
    with pytest.raises(SystemExit):
        cv.run(tmp_path, "t", [], "", tmp_path / "r.md", "output/analysis/p.md", False, model="grok")
    assert seen["read_allow"] == [(tmp_path / "output" / "analysis" / "p.md").resolve()]
    pol = real_policy(tmp_path, deny_output=True, read_allow=seen["read_allow"])
    assert f'(allow file-read-metadata (literal "{tmp_path.resolve()}/output/analysis"))' in pol


def test_reader_review_defaults_leave_out_gated_models():
    import tools.reader_review as rr
    assert "grok" not in rr.DEFAULT_MODELS and {"codex", "fable"} <= set(rr.DEFAULT_MODELS)


def test_without_a_prior_the_gated_jail_opens_nothing_in_output(tmp_path):
    # mutation r3 survivor: the `if read_allow` guard on the traversal allowance
    pol = cv.sandbox_policy(tmp_path, deny_output=True)
    assert "file-read-metadata" not in pol
    assert f'(deny file-read* (subpath "{tmp_path.resolve()}/output"))' in pol


# --- P14: the --prior file a gated model may read is scanned (2203.F1, 2026-12-02) ---

def _gated_run(tmp_path, monkeypatch, prior_text=None, prior="output/analysis/p.md"):
    """Run up to the jail. Reaching sandbox_policy means the gate let the run through."""
    reached = {}

    def capture(root, extra_writable=(), **kw):
        reached["policy"] = kw
        raise SystemExit("REACHED THE JAIL")

    monkeypatch.setattr(cv, "build_prompt", lambda *a, **k: "WHAT TO VERIFY: x")
    monkeypatch.setattr(cv, "review_pii_tokens", lambda root: TOKENS)
    monkeypatch.setattr(cv, "review_target_words", lambda root: WORDS)
    monkeypatch.setattr(cv, "sandbox_policy", capture)
    if prior_text is not None:
        (tmp_path / "output" / "analysis").mkdir(parents=True, exist_ok=True)
        (tmp_path / prior).write_text(prior_text, encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        cv.run(tmp_path, "t", [], "", tmp_path / "r.md", prior, False, model="grok")
    return str(e.value), reached


def test_a_denylist_token_in_the_prior_blocks_before_the_jail(tmp_path, monkeypatch):
    """RED on main: the prior is never read, so the run reaches the jail with it allowed."""
    msg, reached = _gated_run(tmp_path, monkeypatch, "F1: the owner emailed Blimfield\n")
    assert "BLOCKED, nothing sent" in msg and "--prior" in msg
    assert reached == {}
    assert "Blimfield" not in msg          # the block names no token


def test_a_target_word_in_the_prior_blocks(tmp_path, monkeypatch):
    msg, reached = _gated_run(tmp_path, monkeypatch, "see the Lantern dossier\n")
    assert "BLOCKED" in msg and reached == {}


def test_a_token_inside_a_diff_shaped_prior_is_not_excused(tmp_path, monkeypatch):
    """gate_prompt excuses base diff lines because it redacts them in the SENT prompt. The
    prior reaches the model from disk, unredacted, so base-shaped lines block too."""
    text = cv.DIFF_HEADER + " owner = 'Blimfield'\n-x = 'Zorpex Quandary'\n```\n"
    msg, reached = _gated_run(tmp_path, monkeypatch, text)
    assert "BLOCKED" in msg and reached == {}


def test_a_missing_prior_fails_closed(tmp_path, monkeypatch):
    msg, reached = _gated_run(tmp_path, monkeypatch, None)
    assert "BLOCKED" in msg and "cannot read --prior" in msg and reached == {}


def test_a_clean_prior_reaches_the_jail_with_read_allow(tmp_path, monkeypatch):
    msg, reached = _gated_run(tmp_path, monkeypatch, "a clean prior review\n")
    assert msg == "REACHED THE JAIL"
    assert reached["policy"]["read_allow"] == [(tmp_path / "output/analysis/p.md").resolve()]


def test_an_ungated_model_does_not_scan_the_prior(tmp_path, monkeypatch):
    monkeypatch.setattr(cv, "build_prompt", lambda *a, **k: "WHAT TO VERIFY: x")
    monkeypatch.setattr(cv, "gate_prior", lambda *a, **k: pytest.fail("scanned for codex"))

    def stop(*a, **k):
        raise SystemExit("REACHED THE JAIL")

    monkeypatch.setattr(cv, "sandbox_policy", stop)
    with pytest.raises(SystemExit) as e:
        cv.run(tmp_path, "t", [], "", tmp_path / "r.md", "output/analysis/p.md", False,
               model="codex")
    assert str(e.value) == "REACHED THE JAIL"


def test_pii_hits_is_the_one_matcher_gate_prompt_uses(monkeypatch, tmp_path):
    calls = []
    real = cv.pii_hits
    monkeypatch.setattr(cv, "pii_hits", lambda *a: calls.append(a) or real(*a))
    cv.gate_prompt("WHAT TO VERIFY: Blimfield", TOKENS, WORDS)
    assert calls


def test_a_gated_run_without_a_prior_reaches_the_jail_and_reads_nothing(tmp_path, monkeypatch):
    """Batch-2 mutation m004 (`if gated_prior is not None` forced true), org rule
    2026-12-02: with no --prior there is nothing to scan, so the gated run must reach the
    jail with an empty read_allow, not crash scanning a prior that was never given."""
    msg, reached = _gated_run(tmp_path, monkeypatch, None, prior=None)
    assert msg == "REACHED THE JAIL"
    assert reached["policy"]["read_allow"] == []
