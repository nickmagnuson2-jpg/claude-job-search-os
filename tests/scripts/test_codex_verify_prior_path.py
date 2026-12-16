"""A pii-gated review run from a linked worktree accepts a --prior from the main checkout.

RULING Q246 b (2026-12-15). The jailed model reads only its own run root, and a review's
prior usually sits in the MAIN checkout's gitignored output/analysis. The tool now finds
the prior there, scans it with gate_prior, and only after a clean scan copies it into the
run root's output/analysis, which then serves as the prior everywhere: read_allow and the
prompt's Read-first line. A prior outside both trees, or one carrying a denylist token,
is refused as before and never copied.

Fixtures are a fake main checkout (a .git DIRECTORY) and a linked worktree (a .git FILE
pointing into main/.git/worktrees/), so vault_paths.main_checkout resolves them for real.
Placeholder tokens only.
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
CLEAN = "F1: the parser drops a trailing newline\n"
DIRTY = "F1: the owner emailed Blimfield\n"


def _trees(tmp_path, worktree_output=True):
    """(main checkout, linked worktree). The worktree has no output/ unless asked."""
    main = tmp_path / "main"
    (main / ".git" / "worktrees" / "wt").mkdir(parents=True)
    wt = tmp_path / "wt"
    wt.mkdir()
    (wt / ".git").write_text(f"gitdir: {main}/.git/worktrees/wt\n", encoding="utf-8")
    if worktree_output:
        (wt / "output" / "analysis").mkdir(parents=True)
    return main, wt


def _put(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def _run(wt, monkeypatch, prior, report=None):
    """Run up to the jail with the REAL build_prompt. Returns (exit text, captured)."""
    got = {}

    def capture(root, extra_writable=(), **kw):
        got["policy"] = kw
        raise SystemExit("REACHED THE JAIL")

    real_build = cv.build_prompt

    def build(*a, **k):
        p = real_build(*a, **k)
        got["prompt"] = p
        return p

    monkeypatch.setattr(cv, "gather_diff", lambda *a, **k: "")
    monkeypatch.setattr(cv, "gather_env_facts", lambda root: "ENV FACTS")
    monkeypatch.setattr(cv, "build_prompt", build)
    monkeypatch.setattr(cv, "review_pii_tokens", lambda root: TOKENS)
    monkeypatch.setattr(cv, "review_target_words", lambda root: WORDS)
    monkeypatch.setattr(cv, "sandbox_policy", capture)
    report = report or (wt / "output" / "analysis" / "r.md")
    with pytest.raises(SystemExit) as e:
        cv.run(wt, "review the parser", [], "", report, str(prior), False, model="grok")
    return str(e.value), got


def _read_line(prompt):
    return next(l for l in prompt.splitlines() if l.startswith("Read ") and "FIRST" in l)


# --- the pass rows -----------------------------------------------------------------

@pytest.mark.parametrize("spelling", ["absolute", "repo-relative"])
def test_a_main_checkout_prior_is_scanned_copied_and_used(tmp_path, monkeypatch, spelling):
    main, wt = _trees(tmp_path)
    src = _put(main, "output/analysis/sub/prior.md", CLEAN)
    prior = src if spelling == "absolute" else "output/analysis/sub/prior.md"
    msg, got = _run(wt, monkeypatch, prior)
    copy = (wt / "output" / "analysis" / "sub" / "prior.md").resolve()
    assert msg == "REACHED THE JAIL"
    assert copy.read_text(encoding="utf-8") == CLEAN
    assert got["policy"]["read_allow"] == [copy]
    assert str(src.resolve()) not in _read_line(got["prompt"])
    assert "output/analysis/sub/prior.md" in _read_line(got["prompt"])


def test_a_run_root_prior_is_used_where_it_is(tmp_path, monkeypatch):
    main, wt = _trees(tmp_path)
    _put(wt, "output/analysis/p.md", CLEAN)
    _put(main, "output/analysis/p.md", "a different main copy\n")
    msg, got = _run(wt, monkeypatch, "output/analysis/p.md")
    assert msg == "REACHED THE JAIL"
    assert got["policy"]["read_allow"] == [(wt / "output/analysis/p.md").resolve()]
    assert (wt / "output/analysis/p.md").read_text(encoding="utf-8") == CLEAN
    assert _read_line(got["prompt"]).startswith("Read output/analysis/p.md FIRST")


def test_a_main_checkout_run_reads_its_own_prior_without_a_copy(tmp_path, monkeypatch):
    main, _ = _trees(tmp_path)
    src = _put(main, "output/analysis/p.md", CLEAN)
    msg, got = _run(main, monkeypatch, "output/analysis/p.md")
    assert msg == "REACHED THE JAIL"
    assert got["policy"]["read_allow"] == [src.resolve()]


def test_the_copy_creates_the_worktree_review_tree(tmp_path, monkeypatch):
    """A linked worktree has no output/ (WORKTREE_WARNING); --report sits elsewhere, so
    nothing but the copy step can create output/analysis."""
    main, wt = _trees(tmp_path, worktree_output=False)
    _put(main, "output/analysis/p.md", CLEAN)
    assert not (wt / "output").exists()
    msg, got = _run(wt, monkeypatch, "output/analysis/p.md",
                    report=tmp_path / "elsewhere" / "r.md")
    assert msg == "REACHED THE JAIL"
    assert (wt / "output/analysis/p.md").read_text(encoding="utf-8") == CLEAN
    assert got["policy"]["read_allow"] == [(wt / "output/analysis/p.md").resolve()]


def test_an_identical_existing_copy_is_reused(tmp_path, monkeypatch):
    main, wt = _trees(tmp_path)
    src = _put(main, "output/analysis/p.md", CLEAN)
    _put(wt, "output/analysis/p.md", CLEAN)
    msg, got = _run(wt, monkeypatch, src)
    assert msg == "REACHED THE JAIL"
    assert got["policy"]["read_allow"] == [(wt / "output/analysis/p.md").resolve()]


def test_the_gated_policy_lets_the_model_read_the_copy_and_not_the_main_file(tmp_path, monkeypatch):
    main, wt = _trees(tmp_path)
    src = _put(main, "output/analysis/p.md", CLEAN)
    _, got = _run(wt, monkeypatch, src)
    monkeypatch.undo()
    # The real policy builder asks git for a linked worktree's main checkout, which this
    # fixture does not have, so the policy is built for the read_allow the run produced
    # (that list is the run's only input to the policy's re-opened files).
    plain = tmp_path / "plain"
    plain.mkdir()
    pol = cv.sandbox_policy(plain, deny_output=True, read_allow=got["policy"]["read_allow"])
    copy = (wt / "output/analysis/p.md").resolve()
    assert f'(allow file-read* (literal "{copy}"))' in pol
    allows = [l for l in pol.splitlines() if l.startswith("(allow")]
    assert not [l for l in allows if str(src.resolve()) in l]


# --- the refuse rows ---------------------------------------------------------------

@pytest.mark.parametrize("spelling", [
    "data/networking.md",                        # run root, outside output/analysis
    "MAIN/data/networking.md",                   # main checkout, outside output/analysis
    "MAIN/output/dossier/d.md",                  # main checkout output/, not the review tree
    "output/analysis/../../data/networking.md",  # .. escaping the review tree
    "OUTSIDE/p.md",                              # neither tree
])
def test_a_prior_outside_both_review_trees_is_refused(tmp_path, monkeypatch, spelling):
    main, wt = _trees(tmp_path)
    for root in (main, wt):
        _put(root, "data/networking.md", CLEAN)
    _put(main, "output/dossier/d.md", CLEAN)
    _put(tmp_path, "OUTSIDE/p.md", CLEAN)
    prior = (spelling.replace("MAIN", str(main)).replace("OUTSIDE", str(tmp_path / "OUTSIDE")))
    msg, got = _run(wt, monkeypatch, prior)
    assert "--prior must sit under" in msg
    assert "policy" not in got
    assert sorted(p.name for p in (wt / "output/analysis").rglob("*")) == []


def test_a_dotdot_prior_into_the_main_review_tree_is_refused_when_it_escapes(tmp_path, monkeypatch):
    main, wt = _trees(tmp_path)
    _put(main, "output/analysis/p.md", CLEAN)
    msg, got = _run(wt, monkeypatch, "output/analysis/../../../main/output/x/../../data/n.md")
    assert "--prior must sit under" in msg and "policy" not in got


@pytest.mark.parametrize("text", [DIRTY, "see the Lantern dossier\n"])
@pytest.mark.parametrize("wt_output", [False, True])
def test_a_main_checkout_prior_with_pii_is_refused_and_not_copied(tmp_path, monkeypatch, text,
                                                                  wt_output):
    """Org check (a): the prompt already names the copy path, yet a refused scan leaves no
    file there and the run never reaches the jail."""
    main, wt = _trees(tmp_path, worktree_output=wt_output)
    _put(main, "output/analysis/p.md", text)
    msg, got = _run(wt, monkeypatch, "output/analysis/p.md",
                    report=tmp_path / "elsewhere" / "r.md")
    assert "BLOCKED, nothing sent" in msg and "--prior" in msg
    assert "policy" not in got
    assert "output/analysis/p.md" in _read_line(got["prompt"])
    assert not (wt / "output/analysis/p.md").exists()
    assert (wt / "output").exists() is wt_output


def test_the_scan_reads_the_main_file_before_any_copy(tmp_path, monkeypatch):
    main, wt = _trees(tmp_path)
    src = _put(main, "output/analysis/p.md", CLEAN)
    scanned = []
    real = cv.gate_prior

    def spy(path, tokens, words):
        scanned.append((Path(path).resolve(), (wt / "output/analysis/p.md").exists()))
        return real(path, tokens, words)

    monkeypatch.setattr(cv, "gate_prior", spy)
    _run(wt, monkeypatch, "output/analysis/p.md")
    assert scanned == [(src.resolve(), False)]


def test_a_missing_prior_in_both_trees_fails_closed(tmp_path, monkeypatch):
    _, wt = _trees(tmp_path)
    msg, got = _run(wt, monkeypatch, "output/analysis/nowhere.md")
    assert "BLOCKED" in msg and "cannot read --prior" in msg and "policy" not in got


def test_a_different_existing_copy_is_refused_not_overwritten(tmp_path, monkeypatch):
    main, wt = _trees(tmp_path)
    src = _put(main, "output/analysis/p.md", CLEAN)
    _put(wt, "output/analysis/p.md", "the worktree's own older review\n")
    msg, got = _run(wt, monkeypatch, src)
    assert "already exists" in msg and "policy" not in got
    # Org check (b): both paths named, so a stale hand copy is easy to clear.
    assert str(src.resolve()) in msg
    assert str((wt / "output/analysis/p.md").resolve()) in msg
    assert (wt / "output/analysis/p.md").read_text(encoding="utf-8") == \
        "the worktree's own older review\n"


def test_print_only_copies_nothing(tmp_path, monkeypatch):
    main, wt = _trees(tmp_path, worktree_output=False)
    _put(main, "output/analysis/p.md", CLEAN)
    monkeypatch.setattr(cv, "gather_diff", lambda *a, **k: "")
    monkeypatch.setattr(cv, "gather_env_facts", lambda root: "ENV FACTS")
    out = cv.run(wt, "t", [], "", tmp_path / "r.md", "output/analysis/p.md", True, model="grok")
    assert out["status"] == "printed"
    assert not (wt / "output").exists()


def test_an_ungated_model_copies_nothing(tmp_path, monkeypatch):
    main, wt = _trees(tmp_path, worktree_output=False)
    _put(main, "output/analysis/p.md", CLEAN)
    monkeypatch.setattr(cv, "gather_diff", lambda *a, **k: "")
    monkeypatch.setattr(cv, "gather_env_facts", lambda root: "ENV FACTS")

    def stop(*a, **k):
        raise SystemExit("REACHED THE JAIL")

    monkeypatch.setattr(cv, "sandbox_policy", stop)
    with pytest.raises(SystemExit):
        cv.run(wt, "t", [], "", tmp_path / "r.md", "output/analysis/p.md", False, model="codex")
    assert not (wt / "output").exists()


def test_a_prior_changed_between_the_scan_and_the_copy_is_not_copied(tmp_path, monkeypatch):
    """The copy scans the exact bytes it writes, so a token added after gate_prior passed
    cannot reach the run root."""
    main, wt = _trees(tmp_path)
    src = _put(main, "output/analysis/p.md", CLEAN)
    real = cv.gate_prior

    def scan_then_change(path, tokens, words):
        hits = real(path, tokens, words)
        src.write_text(DIRTY, encoding="utf-8")
        return hits

    monkeypatch.setattr(cv, "gate_prior", scan_then_change)
    msg, got = _run(wt, monkeypatch, "output/analysis/p.md")
    assert "BLOCKED, nothing sent" in msg and "changed after its scan" in msg
    assert "policy" not in got
    assert not (wt / "output/analysis/p.md").exists()
