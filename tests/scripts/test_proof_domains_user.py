"""SU-13: a user outside business operations adds her own proof domains.

The canonical 8 stay the default and keep their order. A user's `proof_domains:` list in
her gitignored data/settings.yaml (template examples/data/settings.yaml) is merged after
them, so a nurse or a designer can bind a primary and a reserve proof in two of her own
domains, and check 3 of check_prep_doc still refuses two labels for one domain.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "tools" / "proof_domains.py"
sys.path.insert(0, str(REPO / "tools"))
import proof_domains  # noqa: E402


def _root(tmp_path, text):
    (tmp_path / "data").mkdir(exist_ok=True)
    (tmp_path / "data" / "settings.yaml").write_text(text, encoding="utf-8")
    return tmp_path


def _cli(root, *args):
    r = subprocess.run([sys.executable, str(SCRIPT), "--repo-root", str(root), *args],
                       capture_output=True, text=True,
                       env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    return r.returncode, r.stdout, r.stderr


def test_no_settings_file_means_the_canonical_eight(tmp_path):
    assert proof_domains.valid_tags(root=tmp_path) == list(proof_domains.CANONICAL)


def test_settings_without_the_key_means_the_canonical_eight(tmp_path):
    root = _root(tmp_path, "research_subagent_model: haiku\n")
    assert proof_domains.valid_tags(root=root) == list(proof_domains.CANONICAL)


def test_user_domains_are_merged_after_the_canonical_eight(tmp_path):
    root = _root(tmp_path, "proof_domains:\n  - Patient Care\n  - clinical_education\n")
    tags = proof_domains.valid_tags(root=root)
    assert tags[:8] == list(proof_domains.CANONICAL)
    assert tags[8:] == ["patient-care", "clinical-education"]


def test_a_user_domain_canonicalizes_and_is_valid(tmp_path):
    root = _root(tmp_path, "proof_domains: [patient-care]\n")
    assert proof_domains.canonicalize("Patient Care", root=root) == "patient-care"
    assert proof_domains.is_valid("patient_care", root=root) is True
    # Without her settings the same tag is not in the enum.
    assert proof_domains.canonicalize("patient-care", root=tmp_path / "none") is None


def test_canonical_tags_and_aliases_still_resolve_with_user_domains(tmp_path):
    root = _root(tmp_path, "proof_domains: [patient-care]\n")
    assert proof_domains.canonicalize("customer-experience", root=root) == "customer-ops"
    assert proof_domains.canonicalize("go-to-market", root=root) == "go-to-market"


@pytest.mark.parametrize("bad", [
    "proof_domains: sales\n",                 # a string, not a list
    "proof_domains: [sales]\n",               # already an alias of go-to-market
    "proof_domains: [customer-ops]\n",        # already canonical
    "proof_domains: ['  ']\n",                # folds to empty
    "proof_domains: [3]\n",                   # not a string
    "proof_domains: [a-b, A_B]\n",            # two entries, one domain
    "proof_domains: [tier2-support]\n",       # a digit: the frozen proof line cannot hold it
])
def test_a_bad_entry_is_an_error_naming_the_file(tmp_path, bad):
    root = _root(tmp_path, bad)
    with pytest.raises(proof_domains.ProofDomainsError) as e:
        proof_domains.user_domains(root=root)
    assert "data/settings.yaml" in str(e.value)


def test_a_non_list_value_is_refused_as_a_non_list(tmp_path):
    """A bare string must be refused for its shape. Iterating it would test each letter as
    a domain and fail for an unrelated reason (or, for a single letter, accept it)."""
    for text in ("proof_domains: sales\n", "proof_domains: x\n"):
        root = _root(tmp_path, text)
        with pytest.raises(proof_domains.ProofDomainsError) as e:
            proof_domains.user_domains(root=root)
        assert "must be a list" in str(e.value)


@pytest.mark.parametrize("bad", ["proof_domains: [sales]\n", "proof_domains: [patient-care\n"])
def test_a_bad_settings_file_fails_closed_for_the_gates(tmp_path, bad):
    """F3: the gates call valid_tags()/canonicalize(). A malformed settings file must not
    raise there (a raising hook exits 1, which does not block); user tags become invalid,
    so check 3 blocks, while the canonical 8 keep working."""
    root = _root(tmp_path, bad)
    assert proof_domains.valid_tags(root=root) == list(proof_domains.CANONICAL)
    assert proof_domains.canonicalize("patient-care", root=root) is None
    assert proof_domains.canonicalize("cx", root=root) == "customer-ops"
    assert "data/settings.yaml" in proof_domains.settings_error(root)
    assert proof_domains.settings_error(tmp_path / "none") is None


def test_cli_lists_user_domains(tmp_path):
    root = _root(tmp_path, "proof_domains: [patient-care]\n")
    rc, out, _ = _cli(root, "--list")
    assert rc == 0
    assert json.loads(out)["valid_tags"][-1] == "patient-care"


def test_cli_bad_settings_exits_2_naming_the_file(tmp_path):
    root = _root(tmp_path, "proof_domains: [sales]\n")
    rc, out, err = _cli(root, "--list")
    assert rc == 2
    assert "data/settings.yaml" in err


def test_check_3_accepts_two_user_domains_and_refuses_one_domain_twice(tmp_path, monkeypatch):
    """The render gate reads the merged set from the repo's own settings: two different
    user domains pass check 3; one user domain under two spellings is refused."""
    import check_prep_doc

    root = _root(tmp_path, "proof_domains: [patient-care, clinical-education]\n")
    monkeypatch.setattr(proof_domains, "REPO", root)

    def check3(name, p, r):
        path = tmp_path / name
        path.write_text("# Prep\n\n## THE ONE THING\n\n"
                        f"**Primary proof** (domain: {p}): led a ward-wide handoff redesign\n"
                        f"**Reserve proof** (domain: {r}): trained new graduate nurses\n",
                        encoding="utf-8")
        _, report = check_prep_doc.check_doc(path)
        return [f for f in report["failures"] if f["check"] == 3]

    assert check3("ok.md", "patient-care", "clinical-education") == []
    collapsed = check3("bad.md", "patient-care", "patient-care")
    assert len(collapsed) == 1 and "one domain wearing two labels" in collapsed[0]["message"]
    monkeypatch.setattr(proof_domains, "REPO", tmp_path / "no-settings")
    assert "not in the closed enum" in check3("none.md", "patient-care", "clinical-education")[0]["message"]


def test_the_example_settings_block_uncommented_is_valid(tmp_path):
    """The commented example in examples/data/settings.yaml is what a user copies; with
    its '# ' removed it must load as user domains, not error."""
    text = (REPO / "examples" / "data" / "settings.yaml").read_text(encoding="utf-8")
    lines = text.splitlines()
    start = next(i for i, l in enumerate(lines) if l.startswith("# proof_domains:"))
    block = [lines[start][2:]]
    for l in lines[start + 1:]:
        if not l.startswith("#   - "):
            break
        block.append(l[2:])
    root = _root(tmp_path, "\n".join(block) + "\n")
    assert len(proof_domains.user_domains(root)) == len(block) - 1 >= 1


def test_the_format_hook_blocks_on_a_malformed_settings_file(tmp_path, monkeypatch):
    """F3 end to end through the hook's own function: a user-domain doc with a malformed
    settings file is a block (problems listed), not an exception."""
    import check_prep_doc_format
    root = _root(tmp_path, "proof_domains: [patient-care\n")
    monkeypatch.setattr(proof_domains, "REPO", root)
    text = ("**Primary proof** (domain: patient-care): led a ward-wide handoff redesign\n"
            "**Reserve proof** (domain: clinical-education): trained new graduate nurses\n")
    problems = check_prep_doc_format.check_content(text)
    assert problems and "not in the closed enum" in problems[0]
