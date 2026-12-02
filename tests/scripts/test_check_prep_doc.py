"""W4 — the seven prep-doc checks.

Checks 1-3: a prep doc binds a primary AND a reserve proof, in canonically different
domains. Checks 4-6: it may not tell the user to withhold an artifact unless a stamp says
that artifact actually arrived. Check 7: the Primary proof may not name a source the user
lists in `dated_proof_sources` (gitignored data/hook-config.json) unless the doc records the
user's override with a reason.

The two cases that encode real incidents:
  * test_synonym_collapse_fails_check_3 — a "reserve" in the primary's own domain
  * test_suppressive_without_stamp_fails — the 2026-08-10 sentence itself

People and companies are placeholders; check 7 runs against a fictional config written
per test (JOBSEARCH_HOOK_CONFIG), never the user's own. This file is public.
"""
import json

import pytest

from conftest import FIXTURES_DIR, run_script_raw


@pytest.fixture(autouse=True)
def _fictional_hook_config(tmp_path_factory, monkeypatch):
    """Every run reads a fictional config: one dated source (Globex), no override token.
    The subprocess inherits os.environ, so the user's own data/hook-config.json is never read."""
    cfg = tmp_path_factory.mktemp("hookcfg") / "hook-config.json"
    cfg.write_text(json.dumps({"dated_proof_sources": [r"\bGlobex\b"]}), encoding="utf-8")
    monkeypatch.setenv("JOBSEARCH_HOOK_CONFIG", str(cfg))
    return cfg


def _set_config(monkeypatch, tmp_path, cfg) -> None:
    path = tmp_path / "custom-hook-config.json"
    path.write_text(cfg if isinstance(cfg, str) else json.dumps(cfg), encoding="utf-8")
    monkeypatch.setenv("JOBSEARCH_HOOK_CONFIG", str(path))

W4 = FIXTURES_DIR / "w4"


def check(fixture: str, *args) -> tuple[int, dict]:
    proc = run_script_raw("check_prep_doc.py", str(W4 / fixture), *args)
    assert proc.stdout.strip(), f"no stdout; stderr={proc.stderr}"
    return proc.returncode, json.loads(proc.stdout)


def failed_checks(report: dict) -> set[int]:
    return {f["check"] for f in report["failures"]}


# --------------------------------------------------------------- proofs (1-3)


def test_compliant_doc_passes():
    code, report = check("compliant-prep.md")
    assert code == 0, report["failures"]
    assert report["compliant"] is True


def test_missing_reserve_fails_check_2():
    code, report = check("missing-reserve.md")
    assert code == 1
    assert 2 in failed_checks(report)
    assert "single point of failure" in "".join(f["message"] for f in report["failures"])


def test_synonym_collapse_fails_check_3():
    """customer-experience + customer-ops name ONE domain. This is the hole W4 closes."""
    code, report = check("synonym-collapse.md")
    assert code == 1
    assert 3 in failed_checks(report)
    msg = "".join(f["message"] for f in report["failures"])
    assert "canonicalize" in msg and "customer-ops" in msg


def test_missing_domain_tag_fails_check_1():
    code, report = check("no-domain-tag.md")
    assert code == 1
    assert 1 in failed_checks(report)


def test_unknown_tag_fails_check_3_with_the_valid_list():
    code, report = check("unknown-tag.md")
    assert code == 1
    assert 3 in failed_checks(report)
    msg = "".join(f["message"] for f in report["failures"])
    assert "vibes" in msg and "product-analytics" in msg


# --------------------------------------------------------------- suppression (4-6)


def test_suppressive_without_stamp_fails():
    """The historical sentence, verbatim in shape: no stamp, no license."""
    code, report = check("081026-suppressive-no-stamp.md")
    assert code == 1
    assert 4 in failed_checks(report)
    assert "draft archive" in "".join(f["message"] for f in report["failures"])


def test_delivered_unknown_is_not_a_license():
    code, report = check("081026-suppressive-unknown.md")
    assert code == 1
    assert 4 in failed_checks(report)
    assert "delivered=true" in "".join(f["message"] for f in report["failures"])


def test_delivered_true_passes_check_4():
    code, report = check("081026-suppressive-delivered.md")
    assert code == 0, report["failures"]
    assert report["compliant"] is True


def test_suppression_naming_no_artifact_fails():
    """"Already handled" suppresses something unnamed — un-auditable, so it fails."""
    code, report = check("081026-no-artifact-named.md")
    assert code == 1
    assert 4 in failed_checks(report)
    assert "must name the artifact" in "".join(f["message"] for f in report["failures"])


def test_recipient_level_stamp_never_licenses_artifact_suppression():
    """artifact=none delivered=true means "they replied to something", not "got the CV"."""
    code, report = check("081026-recipient-level-stamp.md")
    assert code == 1
    assert 4 in failed_checks(report)


def test_stale_stamp_fails_check_5():
    code, report = check("081026-stale-stamp.md")
    assert code == 1
    assert 5 in failed_checks(report)
    assert "predates the doc date" in "".join(f["message"] for f in report["failures"])


def test_malformed_v1_stamp_fails_check_6_rather_than_being_ignored():
    code, report = check("081026-malformed-stamp.md")
    assert code == 1
    assert 6 in failed_checks(report)
    # and the suppression it was meant to justify is still unbacked
    assert 4 in failed_checks(report)


# --------------------------------------------------------------- CLI


def test_unreadable_doc_exits_2():
    proc = run_script_raw("check_prep_doc.py", str(W4 / "does-not-exist.md"))
    assert proc.returncode == 2
    assert json.loads(proc.stdout)["compliant"] is False


def test_bare_validate_local_parses():
    """--validate-local must work with no positional path (no argparse exit 2)."""
    proc = run_script_raw("check_prep_doc.py", "--validate-local")
    assert proc.returncode != 2, proc.stderr
    payload = json.loads(proc.stdout)
    assert "status" in payload
    if payload["status"] == "NO_CASES":
        assert proc.returncode == 3 and "absent" in payload["reason"]
    else:
        assert payload["status"] == "PASS" and proc.returncode == 0, payload


# --- No cases is a failure, not a skip (2026-10-13) ---------------------------

def _validate_local_in(cwd):
    import subprocess as _sp
    import sys as _sys
    from pathlib import Path as _P
    script = _P(__file__).resolve().parents[2] / "tools" / "check_prep_doc.py"
    r = _sp.run([_sys.executable, str(script), "--validate-local"], cwd=str(cwd),
                capture_output=True, text=True)
    return r.returncode, json.loads(r.stdout)


def test_validate_local_with_no_validators_file_is_exit_3(tmp_path):
    code, payload = _validate_local_in(tmp_path)
    assert code == 3 and payload["status"] == "NO_CASES" and "absent" in payload["reason"]


def test_validate_local_with_a_file_holding_no_cases_for_this_tool_is_exit_3(tmp_path):
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / ".local-validators.json").write_text(
        json.dumps({"other": [{"x": 1}], "w4": []}), encoding="utf-8")
    code, payload = _validate_local_in(tmp_path)
    assert code == 3 and payload["status"] == "NO_CASES"
    assert "no 'w4' cases" in payload["reason"]


def test_validate_local_with_a_case_runs_it_instead_of_reporting_no_cases(tmp_path):
    """Hermetic: the case points at something that is not there, so it must FAIL. What
    matters is that a file WITH cases is judged, and a broken case is exit 1, not 3."""
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / ".local-validators.json").write_text(
        json.dumps({"w4": [{"doc": "output/acme/no-such-prep.md"}]}), encoding="utf-8")
    code, payload = _validate_local_in(tmp_path)
    assert payload["status"] == "FAIL" and code == 1, payload
    assert len(payload["results"]) == 1 and payload["results"][0]["pass"] is False


# --- Check 7: a dated source never fills the Primary proof slot ---------------
# Two fires: a reviewer ranked an old proof first on strength alone, and the
# candidate had already rejected it as dated. The Reserve slot is exempt by design.
# The dated sources are the user's own (second-user audit SU-21), so these run against
# the fictional config above: Globex is dated.

_RECENT = "rebuilt the onboarding path at Acme and cut client ramp time by half."
_DATED = "Globex, rebuilt a quarterly reporting pack for the sales team."


def _proof_doc(tmp_path, primary: str, reserve: str, extra: str = "",
               after_primary: str = "") -> tuple[int, dict]:
    doc = tmp_path / "acme-prep.md"
    doc.write_text(
        "# Acme Corp prep\n\n## THE ONE THING\n\n"
        f"**Primary proof** (domain: customer-ops): {primary}\n"
        + (f"{after_primary}\n" if after_primary else "")
        + f"**Reserve proof** (domain: product-analytics): {reserve}\n"
        f"{extra}\n## Logistics\n\n- Camera on.\n",
        encoding="utf-8",
    )
    proc = run_script_raw("check_prep_doc.py", str(doc))
    return proc.returncode, json.loads(proc.stdout)


_MARKER = "<!-- proof_override: 2026-10-22 asked to lead with this one -->"

# Every passing case below is paired with the same doc changed in exactly one way that
# must FAIL check 7, so each test dies if check 7 is removed (final review 564.F3).


def test_dated_source_as_primary_proof_fails_check_7(tmp_path):
    code, report = _proof_doc(tmp_path, _DATED, _RECENT)
    assert code == 1
    assert 7 in failed_checks(report)
    msg = "".join(f["message"] for f in report["failures"])
    assert "`<!-- proof_override: <reason> -->`" in msg


def test_dated_source_in_reserve_only_passes(tmp_path):
    code, report = _proof_doc(tmp_path, _RECENT, _DATED)
    assert code == 0, report["failures"]
    assert 7 in failed_checks(_proof_doc(tmp_path, _DATED, _RECENT)[1])


def test_dated_primary_with_override_on_the_primary_line_passes(tmp_path):
    code, report = _proof_doc(tmp_path, _DATED, _RECENT, after_primary=_MARKER)
    assert code == 0, report["failures"]
    assert 7 in failed_checks(_proof_doc(tmp_path, _DATED, _RECENT)[1])


def test_an_override_elsewhere_in_the_doc_does_not_count(tmp_path):
    """554.F1: the override must sit with the Primary proof it excuses, not anywhere."""
    code, report = _proof_doc(tmp_path, _DATED, _RECENT, extra=_MARKER)
    assert code == 1 and 7 in failed_checks(report)


def test_override_with_no_reason_is_not_an_override(tmp_path):
    code, report = _proof_doc(tmp_path, _DATED, _RECENT,
                              after_primary="<!-- proof_override: -->")
    assert code == 1 and 7 in failed_checks(report)


def test_recent_primary_is_clean(tmp_path):
    reserve = "Initech pilot, built the business case from usage data."
    code, report = _proof_doc(
        tmp_path, "Acme, operations lead, launched one automation with a measurable result.",
        reserve)
    assert code == 0, report["failures"]
    assert 7 in failed_checks(_proof_doc(tmp_path, _DATED, reserve)[1])


def test_dated_source_match_is_word_bounded(tmp_path):
    """'Globexx' must not read as the dated source."""
    code, report = _proof_doc(tmp_path, "rebuilt a Globexx reporting pack at Acme.", _RECENT)
    assert 7 not in failed_checks(report)
    assert 7 in failed_checks(
        _proof_doc(tmp_path, "rebuilt a Globex reporting pack at Acme.", _RECENT)[1])


def test_with_no_config_no_source_is_dated(tmp_path, monkeypatch):
    """SU-21: a new user has named no dated source, so check 7 never fires; the owner's
    employers are not a default."""
    monkeypatch.setenv("JOBSEARCH_HOOK_CONFIG", str(tmp_path / "absent.json"))
    code, report = _proof_doc(tmp_path, _DATED, _RECENT)
    assert 7 not in failed_checks(report) and code == 0, report["failures"]


@pytest.mark.parametrize("body", ["{}", '{"dated_proof_sources": null}',
                                  '{"dated_proof_sources": []}'])
def test_a_config_with_no_dated_source_leaves_check_7_inert(tmp_path, monkeypatch, body):
    _set_config(monkeypatch, tmp_path, body)
    proc = run_script_raw("check_prep_doc.py", str(W4 / "compliant-prep.md"))
    assert proc.returncode == 0, proc.stderr


@pytest.mark.parametrize("body", ["{not json", '{"dated_proof_sources": ["x"],}', "\ufeff{}",
                                  "[1]", "7", '{"dated_proof_sources": "Globex"}',
                                  '{"dated_proof_sources": {"a": "Globex"}}'])
def test_a_config_of_the_wrong_shape_fails_check_7_and_names_it(tmp_path, monkeypatch, body):
    """Fable coverage round on e88715f1, F3/F4: never a crash, never a silent pass."""
    _set_config(monkeypatch, tmp_path, body)
    proc = run_script_raw("check_prep_doc.py", str(W4 / "compliant-prep.md"))
    report = json.loads(proc.stdout)
    assert proc.returncode == 1 and failed_checks(report) == {7}, report
    msg = "".join(f["message"] for f in report["failures"] if f["check"] == 7)
    assert "cannot be read" in msg and "data/hook-config.json" in msg, msg


def test_a_directory_at_the_config_path_fails_check_7(tmp_path, monkeypatch):
    cfg = tmp_path / "custom-hook-config.json"
    cfg.mkdir()
    monkeypatch.setenv("JOBSEARCH_HOOK_CONFIG", str(cfg))
    proc = run_script_raw("check_prep_doc.py", str(W4 / "compliant-prep.md"))
    assert proc.returncode == 1 and failed_checks(json.loads(proc.stdout)) == {7}


@pytest.mark.parametrize("bad", ["(unclosed", 7])
def test_a_pattern_that_does_not_compile_fails_check_7_and_names_itself(tmp_path, monkeypatch,
                                                                        bad):
    """ORG 85 ruling on Fable r2 F1: a rule the check cannot read is never a silent pass."""
    _set_config(monkeypatch, tmp_path, {"dated_proof_sources": [bad, r"\bGlobex\b"]})
    proc = run_script_raw("check_prep_doc.py", str(W4 / "compliant-prep.md"))
    report = json.loads(proc.stdout)
    assert proc.returncode == 1 and 7 in failed_checks(report), report
    msg = "".join(f["message"] for f in report["failures"] if f["check"] == 7)
    assert "does not compile" in msg and str(bad) in msg, msg


@pytest.mark.parametrize("extra", [r"(?i)initech\s+wing", r"(?P<d>wing)\s+one"],
                         ids=["inline-flag", "reused-group-name"])
def test_patterns_valid_alone_but_not_joined_still_apply(tmp_path, monkeypatch, extra):
    """Fable r2 F1: patterns valid alone but not inside the join; check 7 must still find
    the dated source, and must not crash."""
    pats = [r"\bGlobex\b", extra]
    if "?P<d>" in extra:
        pats.append(r"(?P<d>wing)\s+two")
    _set_config(monkeypatch, tmp_path, {"dated_proof_sources": pats})
    code, report = _proof_doc(tmp_path, _DATED, _RECENT)
    assert code == 1 and 7 in failed_checks(report), report
    code, report = _proof_doc(tmp_path, _RECENT, _DATED)
    assert code == 0, report["failures"]


def test_a_configured_token_must_precede_the_reason(tmp_path, monkeypatch):
    """The owner keeps his marker form through his config paste."""
    _set_config(monkeypatch, tmp_path,
                {"dated_proof_sources": [r"\bGlobex\b"], "proof_override_token": "tok"})
    ok = "<!-- proof_override: tok asked to lead with this one -->"
    code, report = _proof_doc(tmp_path, _DATED, _RECENT, after_primary=ok)
    assert code == 0, report["failures"]
    code, report = _proof_doc(tmp_path, _DATED, _RECENT,
                              after_primary="<!-- proof_override: tok -->")
    assert 7 in failed_checks(report)
    code, report = _proof_doc(tmp_path, _DATED, _RECENT, after_primary=_MARKER)
    assert 7 in failed_checks(report), "a marker without the token must not count"
    assert "proof_override: tok <reason>" in "".join(
        f["message"] for f in report["failures"])



@pytest.mark.parametrize("tok", [5, True, ["tok"], {"tok": 1}], ids=["int", "bool", "list", "object"])
def test_a_token_that_is_not_a_string_fails_check_7_naming_the_key(tmp_path, monkeypatch, tok):
    """Fable run 8 F3: a proof_override_token that is not a string was read as no token, so
    a marker without the token passed check 7 and nothing named the bad key."""
    _set_config(monkeypatch, tmp_path,
                {"dated_proof_sources": [r"\bGlobex\b"], "proof_override_token": tok})
    code, report = _proof_doc(tmp_path, _DATED, _RECENT, after_primary=_MARKER)
    assert code == 1 and 7 in failed_checks(report), report
    assert "proof_override_token" in "".join(f["message"] for f in report["failures"])


def test_a_null_token_still_means_no_token(tmp_path, monkeypatch):
    """The pair of the test above: JSON null is an absent token, so the plain marker counts."""
    _set_config(monkeypatch, tmp_path,
                {"dated_proof_sources": [r"\bGlobex\b"], "proof_override_token": None})
    code, report = _proof_doc(tmp_path, _DATED, _RECENT, after_primary=_MARKER)
    assert code == 0, report["failures"]

def test_override_helper_is_false_without_a_primary_line():
    """check_doc reaches the helper only when a Primary proof exists, so the
    no-Primary branch is pinned directly: it must return False, not crash."""
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location(
        "cpd_override", Path(__file__).resolve().parents[2] / "tools" / "check_prep_doc.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod._override_beside_primary(
        "# Prep\n<!-- proof_override: a reason -->\n", {}) is False
    assert mod._override_beside_primary(
        "**Primary proof** (d): x <!-- proof_override: a reason -->", {}) is True


def test_a_linked_worktree_reads_the_main_checkouts_config(tmp_path, monkeypatch):
    """Fable r1 F1: dated sources come from the MAIN checkout's data/, so check 7 still
    fires when check_prep_doc runs from a linked worktree's tools/."""
    import shutil
    import subprocess
    import sys
    from pathlib import Path
    main = tmp_path / "main"
    (main / ".git" / "worktrees" / "wt").mkdir(parents=True)
    (main / "data").mkdir()
    (main / "data" / "hook-config.json").write_text(
        json.dumps({"dated_proof_sources": [r"\bGlobex\b"]}), encoding="utf-8")
    wt = tmp_path / "wt"
    tools = Path(__file__).resolve().parents[2] / "tools"
    shutil.copytree(tools, wt / "tools", ignore=shutil.ignore_patterns("__pycache__", ".*"))
    (wt / ".git").write_text(f"gitdir: {main / '.git' / 'worktrees' / 'wt'}\n", encoding="utf-8")
    monkeypatch.delenv("JOBSEARCH_HOOK_CONFIG", raising=False)
    doc = tmp_path / "doc" / "acme-prep.md"
    doc.parent.mkdir()
    doc.write_text(
        "# Acme Corp prep\n\n## THE ONE THING\n\n"
        f"**Primary proof** (domain: customer-ops): {_DATED}\n"
        f"**Reserve proof** (domain: product-analytics): {_RECENT}\n\n## Logistics\n\n- Camera on.\n",
        encoding="utf-8")
    import os
    env = {k: v for k, v in os.environ.items() if k != "JOBSEARCH_HOOK_CONFIG"}
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run([sys.executable, str(wt / "tools" / "check_prep_doc.py"), str(doc)],
                          capture_output=True, text=True, env=env)
    assert 7 in failed_checks(json.loads(proc.stdout)), proc.stdout


def _load_prep_doc():
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location(
        "cpd_units", Path(__file__).resolve().parents[2] / "tools" / "check_prep_doc.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_a_blank_dated_source_is_skipped_not_a_pattern_that_matches_every_proof():
    """An empty string compiles to a pattern that matches anything, so a stray "" in the
    list would mark every Primary proof as dated."""
    pats, bad = _load_prep_doc().dated_re({"dated_proof_sources": ["", "   "]})
    assert pats is None and bad == []


def test_several_dated_sources_are_searched_as_one_pattern():
    """One alternation, one search per proof; each source still matches."""
    pats, bad = _load_prep_doc().dated_re({"dated_proof_sources": ["Globex", "Initech"]})
    assert bad == [] and len(pats) == 1
    assert pats[0].search("a pack at Initech") and pats[0].search("at GLOBEX")


def test_the_override_helper_uses_the_config_it_is_given(tmp_path, monkeypatch):
    """check_doc passes the config it already read; the helper must judge with that one,
    not reread the file (which can differ from it, or be absent)."""
    monkeypatch.setenv("JOBSEARCH_HOOK_CONFIG", str(tmp_path / "absent.json"))
    mod = _load_prep_doc()
    line = "**Primary proof** (d): x <!-- proof_override: a reason -->"
    assert mod._override_beside_primary(line, {"proof_override_token": "tok"}) is False
    assert mod._override_beside_primary(
        "**Primary proof** (d): x <!-- proof_override: tok a reason -->",
        {"proof_override_token": "tok"}) is True
