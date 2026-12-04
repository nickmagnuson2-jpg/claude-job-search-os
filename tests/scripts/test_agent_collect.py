from tools.agent_collect import diff_unseen, render_inbox_block


def test_diff_unseen_filters_seen():
    cands = [{"name": "Acme"}, {"name": "Beta Co"}]
    fresh, updated = diff_unseen(cands, {"acme"})
    assert [c["name"] for c in fresh] == ["Beta Co"]
    assert "beta co" in updated


def test_render_inbox_block_person():
    block = render_inbox_block({"preset": "deployment-leads", "entity": "person"},
        [{"name": "Casey Doe", "role": "Deployment Lead", "company": "Acme",
          "location": "SF"}], "2026-07-24")
    assert "Deployment Lead" in block and "review-gated" in block


def test_collect_main_scores_companies_and_writes_the_queue(tmp_path, monkeypatch):
    """Collector: company preset -> Agent -> score -> new items -> discovery queue + seen.
    Discovery no longer writes the inbox (funnel-intake decision 3, 2026-11-06)."""
    import tools.agent_collect as ac

    presets = tmp_path / "presets.yaml"
    presets.write_text(
        "scoring_weights: {stage: 0.5, sector: 0.3, keyword: 0.2}\n"
        "presets:\n"
        "  lane-x:\n"
        "    entity_type: company\n"
        "    query: q\n"
        "    monitor: {cadence: weekly}\n",
        encoding="utf-8",
    )
    seen_file = tmp_path / ".agent_seen.json"
    inbox_file = tmp_path / "inbox.md"
    monkeypatch.setattr(ac, "SEEN_PATH", seen_file)
    monkeypatch.setattr(ac, "INBOX", inbox_file)
    monkeypatch.setattr(ac, "QUEUE_ROOT", tmp_path)
    monkeypatch.setattr(ac, "PIPELINE", tmp_path / "no-pipeline.md")
    monkeypatch.setattr(ac, "load_dotenv", lambda: None)
    monkeypatch.setattr(ac, "make_client", lambda: object())
    monkeypatch.setattr(ac, "load_known_names", lambda paths: set())
    # Agent returns one company; scoring stamps a score.
    monkeypatch.setattr(ac, "run_agent", lambda *a, **k: {
        "status": "completed",
        "structured": {"companies": [{"name": "Acme", "hq": "San Francisco",
                                      "funding_stage": "Series A", "description": "d"}]},
        "costDollars": {"total": 0.02}})
    monkeypatch.setattr(ac, "score_company_candidates",
                        lambda cands, weights, keywords: [{**c, "score": 7} for c in cands])

    monkeypatch.setattr("sys.argv", ["agent_collect.py", "--today", "2026-07-24",
                                     "--presets-file", str(presets)])
    ac.main()

    import tools.company_queue as cq
    assert not inbox_file.exists(), "discovery must not write the inbox any more"
    pending = cq.load(tmp_path)["pending"]
    assert [(e["name"], e["score"], e["preset"], e["entity"], e["first_seen"]) for e in pending] \
        == [("Acme", 7, "lane-x", "company", "2026-07-24")]
    import json
    assert "acme" in json.loads(seen_file.read_text(encoding="utf-8"))["lane-x"]


def test_collect_main_skips_unmonitored_and_non_completed(tmp_path, monkeypatch):
    """Unmonitored presets are skipped; a failed run writes no inbox block."""
    import tools.agent_collect as ac
    presets = tmp_path / "presets.yaml"
    presets.write_text(
        "presets:\n"
        "  no-monitor: {entity_type: company, query: q}\n"
        "  failing: {entity_type: company, query: q, monitor: {cadence: weekly}}\n",
        encoding="utf-8",
    )
    seen_file = tmp_path / ".agent_seen.json"
    inbox_file = tmp_path / "inbox.md"
    monkeypatch.setattr(ac, "SEEN_PATH", seen_file)
    monkeypatch.setattr(ac, "INBOX", inbox_file)
    monkeypatch.setattr(ac, "QUEUE_ROOT", tmp_path)
    monkeypatch.setattr(ac, "PIPELINE", tmp_path / "no-pipeline.md")
    monkeypatch.setattr(ac, "load_dotenv", lambda: None)
    monkeypatch.setattr(ac, "make_client", lambda: object())
    monkeypatch.setattr(ac, "load_known_names", lambda paths: set())
    monkeypatch.setattr(ac, "run_agent", lambda *a, **k: {"status": "failed", "run_id": "r1"})

    monkeypatch.setattr("sys.argv", ["agent_collect.py", "--today", "2026-07-24",
                                     "--presets-file", str(presets)])
    ac.main()
    # failing preset produced no queue and no inbox file (no fresh candidates written)
    assert not inbox_file.exists()
    assert not (tmp_path / "tools" / ".company-queue.json").exists()


# --- the geo flag must reach the human -------------------------------------------
#
# WHY THIS EXISTS (2026-09-14). score_company returns geo_flag, agent_discover copies
# it onto every candidate, and render_inbox_block dropped it: the company line rendered
# "name - description (score N)" and nothing else. So an unverified location was
# computed, flagged, and then made invisible at the only surface a human reads. A
# 45-company triage was run off those lines; 12 failed geography and several had HQ
# conflicts between two of their own primary sources. Note the PERSON branch has always
# rendered location and the COMPANY branch never did.

def test_company_line_surfaces_an_unverified_location():
    block = render_inbox_block(
        {"entity": "company", "preset": "lane-b"},
        [{"name": "Acme AI", "description": "AI for trades", "score": 3, "geo_flag": True}],
        "2026-09-14")
    assert "Acme AI" in block
    assert "score 3" in block
    low = block.lower()
    assert ("unverified" in low or "location?" in low or "geo?" in low), (
        "an unverified-location company must be visibly marked on its own inbox line -- "
        "the flag is already computed and carried onto the candidate, and dropping it at "
        f"render is what made the score unreadable. Got: {block!r}")


def test_company_line_is_unmarked_when_the_location_is_verified():
    block = render_inbox_block(
        {"entity": "company", "preset": "lane-b"},
        [{"name": "Acme AI", "description": "AI for trades", "score": 5, "geo_flag": False}],
        "2026-09-14")
    low = block.lower()
    assert "unverified" not in low, (
        "a verified-location company must carry no marker, or the marker means nothing")


def test_company_line_treats_a_missing_geo_flag_as_unverified():
    """A candidate that never went through the scorer has not been geo-checked either."""
    block = render_inbox_block(
        {"entity": "company", "preset": "lane-b"},
        [{"name": "Acme AI", "description": "AI for trades", "score": 4}],
        "2026-09-14")
    assert "unverified" in block.lower(), (
        "absent geo_flag must default to unverified, not to verified -- defaulting a "
        "missing check to 'passed' is the same fail-open this whole change removes")


def test_a_known_non_sf_bay_location_is_not_labelled_unverified():
    """geo_flag is a generic REVIEW flag, not an unknown-location flag.

    Found by cross-model review 2026-09-14 (F2). geo_gate sets flag=True for Oakland
    and San Mateo as well as for unknown, so labelling every flagged company
    "[location unverified]" tells the reader a verified Oakland HQ is unverified. The
    renderer must key off the BAND, not the flag.
    """
    block = render_inbox_block(
        {"entity": "company", "preset": "lane-b"},
        [{"name": "Acme AI", "description": "AI for trades", "score": 4,
          "geo_flag": True, "geo_band": "bay"}],
        "2026-09-14")
    low = block.lower()
    assert "unverified" not in low, (
        f"a KNOWN Bay-Area location must not be reported as unverified. Got: {block!r}")
    assert "region" in low, "the band the reader needs is which geography, not that a flag fired"


def test_unknown_band_still_says_unverified():
    block = render_inbox_block(
        {"entity": "company", "preset": "lane-b"},
        [{"name": "Acme AI", "description": "AI for trades", "score": 3,
          "geo_flag": True, "geo_band": "unknown"}],
        "2026-09-14")
    assert "unverified" in block.lower()


PIPE = """# Job Pipeline

## Active Pipeline

| Company | Role | Stage | Date Updated | Next Action | CV Used | Notes | URL |
|---|---|---|---|---|---|---|---|
| Acme AI | Ops Lead | Applied | 2026-01-10 | follow up | — | — | — |
| Northwind Labs | Strategist | Researching | 2026-01-10 | — | — | — | — |

## Archived

| Company | Role | Stage | Date Updated | Next Action | CV Used | Notes | URL |
|---|---|---|---|---|---|---|---|
| Globex | Chief of Staff | Rejected | 2026-01-03 | — | — | — | — |
"""


def test_reconcile_drops_a_pipeline_company_and_marks_a_near_match(tmp_path):
    """362.F5: exact-name filtering let `Acme` through while `Acme AI` was in the pipeline."""
    from tools.agent_collect import reconcile_candidates
    pipe = tmp_path / "job-pipeline.md"
    pipe.write_text(PIPE, encoding="utf-8")
    cands = [{"name": "Northwind Labs"}, {"name": "Acme"}, {"name": "Beacon"}, {"name": "Globex"}]
    out = reconcile_candidates(cands, pipe)
    assert [c["name"] for c in out] == ["Acme", "Beacon"], "open and closed pipeline companies are known"
    assert out[0]["possible_match"] == "Acme AI"
    assert "possible_match" not in out[1]


def test_reconcile_passes_candidates_through_when_it_cannot_run(tmp_path, monkeypatch):
    import pipeline_reconcile as pr
    from tools.agent_collect import reconcile_candidates

    def broken(*a, **k):
        raise OSError("unreadable")
    monkeypatch.setattr(pr, "resolve", broken)
    cands = [{"name": "Acme"}]
    assert reconcile_candidates(cands, tmp_path / "x.md") == cands


def test_a_possible_match_is_printed_in_the_inbox_line():
    from tools.agent_collect import render_inbox_block
    block = render_inbox_block({"preset": "p", "entity": "company"},
                               [{"name": "Acme", "description": "d", "score": 7,
                                 "geo_band": "sf", "possible_match": "Acme AI"}], "2026-01-02")
    assert "**Acme**" in block and "[possible match: Acme AI in pipeline]" in block


def _collect_env(tmp_path, monkeypatch, presets_yaml, agent_result):
    import tools.agent_collect as ac
    presets = tmp_path / "presets.yaml"
    presets.write_text(presets_yaml, encoding="utf-8")
    monkeypatch.setattr(ac, "SEEN_PATH", tmp_path / ".agent_seen.json")
    monkeypatch.setattr(ac, "INBOX", tmp_path / "inbox.md")
    monkeypatch.setattr(ac, "QUEUE_ROOT", tmp_path)
    monkeypatch.setattr(ac, "PIPELINE", tmp_path / "no-pipeline.md")
    calls = []
    monkeypatch.setattr(ac, "load_dotenv", lambda: calls.append("dotenv"))
    monkeypatch.setattr(ac, "make_client", lambda: object())
    monkeypatch.setattr(ac, "load_known_names", lambda paths: set())
    monkeypatch.setattr(ac, "run_agent", lambda client, query, *a, **k: calls.append(query) or agent_result)
    monkeypatch.setattr("sys.argv", ["agent_collect.py", "--today", "2026-07-24",
                                     "--presets-file", str(presets)])
    return ac, calls


def test_an_unmonitored_preset_never_reaches_the_agent(tmp_path, monkeypatch, capsys):
    """The older test could not see this: a skipped preset and a failed one both leave no
    inbox file. Counting agent calls can."""
    import json
    ac, calls = _collect_env(tmp_path, monkeypatch,
                             "presets:\n  quiet: {entity_type: company, query: q-quiet}\n"
                             "  live: {entity_type: company, query: q-live, monitor: {cadence: weekly}}\n",
                             {"status": "failed", "run_id": "r1"})
    ac.main()
    assert calls == ["dotenv", "q-live"], "the API key loads before the first agent call"
    assert json.loads(capsys.readouterr().out) == {"summary": {"live": {"status": "failed"}}}


def test_a_person_preset_is_neither_reconciled_nor_scored_as_companies(tmp_path, monkeypatch):
    ac, _ = _collect_env(tmp_path, monkeypatch,
                         "presets:\n  people: {entity_type: person, query: q, monitor: {cadence: weekly}}\n",
                         {"status": "completed",
                          "structured": {"people": [{"name": "Casey Doe", "title": "Ops",
                                                     "company": "Acme", "location": "SF"}]}})

    def company_only(*a, **k):
        raise AssertionError("a company step ran on a person preset")
    monkeypatch.setattr(ac, "reconcile_candidates", company_only)
    monkeypatch.setattr(ac, "score_company_candidates", company_only)
    ac.main()
    import tools.company_queue as cq
    [person] = cq.load(tmp_path)["pending"]
    assert (person["name"], person["entity"], person["company"]) == ("Casey Doe", "person", "Acme")


def test_a_run_whose_candidates_were_all_seen_writes_nothing(tmp_path, monkeypatch):
    import json
    ac, _ = _collect_env(tmp_path, monkeypatch,
                         "presets:\n  live: {entity_type: company, query: q, monitor: {cadence: weekly}}\n",
                         {"status": "completed",
                          "structured": {"companies": [{"name": "Acme", "description": "d"}]}})
    (tmp_path / ".agent_seen.json").write_text(json.dumps({"live": ["acme"]}), encoding="utf-8")
    monkeypatch.setattr(ac, "score_company_candidates", lambda c, w, k: c)
    ac.main()
    assert not (tmp_path / "inbox.md").exists()
    assert not (tmp_path / "tools" / ".company-queue.json").exists()


def test_a_failed_queue_write_is_reported_on_stderr(tmp_path, monkeypatch, capsys):
    ac, _ = _collect_env(tmp_path, monkeypatch,
                         "presets:\n  live: {entity_type: company, query: q, monitor: {cadence: weekly}}\n",
                         {"status": "completed",
                          "structured": {"companies": [{"name": "Acme", "description": "d"}]}})
    monkeypatch.setattr(ac, "score_company_candidates", lambda c, w, k: c)

    def locked(*a, **k):
        raise ac.inbox_lock.LockTimeout("queue locked")
    monkeypatch.setattr(ac.company_queue, "add", locked)
    ac.main()
    captured = capsys.readouterr()
    assert "proposals NOT written" in captured.err
    # 582-588.F2: unwritten proposals are not marked seen, so the next run retries them
    import json
    seen = tmp_path / ".agent_seen.json"
    assert not seen.exists() or "live" not in json.loads(seen.read_text(encoding="utf-8"))
    assert json.loads(captured.out)["summary"]["live"]["unwritten"] == 1


def test_the_script_imports_and_runs_main_only_as_a_script(tmp_path):
    import subprocess
    import sys
    from pathlib import Path
    script = Path(__file__).resolve().parents[2] / "tools" / "agent_collect.py"
    imported = subprocess.run([sys.executable, "-c",
                               f"import runpy; runpy.run_path({str(script)!r}, run_name='x')"],
                              cwd=str(tmp_path), capture_output=True, text=True)
    assert imported.returncode == 0, imported.stderr
    as_script = subprocess.run([sys.executable, str(script), "--no-such-flag"],
                               cwd=str(tmp_path), capture_output=True, text=True)
    assert as_script.returncode != 0, "run as a script, main() must parse its arguments"


def test_collect_main_applies_each_presets_own_weight_override(tmp_path, monkeypatch):
    """A preset's scoring_weights override reaches the scorer (MERGED item 9, P0 363.F2).

    Lane B's override retires stage as a criterion (2026-08-06 decision). The collector
    used to pass only the global block, so Lane B was scored with stage 0.5 every week.
    A preset with no override must still get the global weights unchanged.
    """
    import tools.agent_collect as ac

    presets = tmp_path / "presets.yaml"
    presets.write_text(
        "scoring_weights: {stage: 0.5, sector: 0.3, keyword: 0.2}\n"
        "presets:\n"
        "  lane-plain:\n"
        "    entity_type: company\n"
        "    query: q1\n"
        "    monitor: {cadence: weekly}\n"
        "  lane-override:\n"
        "    entity_type: company\n"
        "    query: q2\n"
        "    monitor: {cadence: weekly}\n"
        "    scoring_weights: {stage: 0.0, sector: 0.55, keyword: 0.45}\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(ac, "SEEN_PATH", tmp_path / ".agent_seen.json")
    monkeypatch.setattr(ac, "INBOX", tmp_path / "inbox.md")
    monkeypatch.setattr(ac, "QUEUE_ROOT", tmp_path)
    monkeypatch.setattr(ac, "PIPELINE", tmp_path / "no-pipeline.md")
    monkeypatch.setattr(ac, "load_dotenv", lambda: None)
    monkeypatch.setattr(ac, "make_client", lambda: object())
    monkeypatch.setattr(ac, "load_known_names", lambda paths: set())
    monkeypatch.setattr(ac, "run_agent", lambda client, query, *a, **k: {
        "status": "completed",
        "structured": {"companies": [{"name": f"Co-{query}", "hq": "San Francisco",
                                      "funding_stage": "Seed", "description": "d"}]}})
    seen_weights = {}

    def fake_score(cands, weights, keywords):
        seen_weights[cands[0]["name"]] = dict(weights)
        return [{**c, "score": 1} for c in cands]

    monkeypatch.setattr(ac, "score_company_candidates", fake_score)
    monkeypatch.setattr("sys.argv", ["agent_collect.py", "--today", "2026-11-27",
                                     "--presets-file", str(presets)])
    ac.main()

    assert seen_weights == {
        "Co-q1": {"stage": 0.5, "sector": 0.3, "keyword": 0.2},
        "Co-q2": {"stage": 0.0, "sector": 0.55, "keyword": 0.45},
    }


# --- gap 14: one network failure must not lose a week of collection ---------------------
# The 2026-11-30 run died on a DNS failure resolving the Exa API (requests ConnectionError,
# a full traceback in the launchd .err log) and the next run is a week later.

def _two_presets(tmp_path, monkeypatch):
    import tools.agent_collect as ac
    presets = tmp_path / "presets.yaml"
    presets.write_text(
        "presets:\n"
        "  lane-x: {entity_type: company, query: qx, monitor: {cadence: weekly}}\n"
        "  lane-y: {entity_type: company, query: qy, monitor: {cadence: weekly}}\n",
        encoding="utf-8")
    monkeypatch.setattr(ac, "SEEN_PATH", tmp_path / ".agent_seen.json")
    monkeypatch.setattr(ac, "INBOX", tmp_path / "inbox.md")
    monkeypatch.setattr(ac, "QUEUE_ROOT", tmp_path)
    monkeypatch.setattr(ac, "PIPELINE", tmp_path / "no-pipeline.md")
    monkeypatch.setattr(ac, "load_dotenv", lambda: None)
    monkeypatch.setattr(ac, "make_client", lambda: object())
    monkeypatch.setattr(ac, "load_known_names", lambda paths: set())
    monkeypatch.setattr(ac, "score_company_candidates",
                        lambda cands, weights, keywords: [{**c, "score": 7} for c in cands])
    monkeypatch.setattr("sys.argv", ["agent_collect.py", "--today", "2026-12-07",
                                     "--presets-file", str(presets)])
    sleeps = []
    monkeypatch.setattr(ac, "_sleep", sleeps.append)
    return ac, sleeps


def _found(name):
    return {"status": "completed",
            "structured": {"companies": [{"name": name, "hq": "San Francisco",
                                          "funding_stage": "Series A", "description": "d"}]},
            "costDollars": {"total": 0.02}}


def _dns_error():
    import requests
    return requests.exceptions.ConnectionError(
        "HTTPSConnectionPool(host='api.example.test', port=443): Failed to resolve")


def test_one_connection_error_is_retried_once_after_ten_minutes(tmp_path, monkeypatch, capsys):
    ac, sleeps = _two_presets(tmp_path, monkeypatch)
    calls = []

    def agent(client, query, *a, **k):
        calls.append(query)
        if len(calls) == 1:
            raise _dns_error()
        return _found("Acme" if query == "qx" else "Beta Co")
    monkeypatch.setattr(ac, "run_agent", agent)

    ac.main()

    assert sleeps == [600]
    assert calls == ["qx", "qx", "qy"]
    import json
    seen = json.loads((tmp_path / ".agent_seen.json").read_text(encoding="utf-8"))
    assert "acme" in seen["lane-x"] and "beta co" in seen["lane-y"]


def test_a_second_connection_error_exits_1_with_one_line(tmp_path, monkeypatch, capsys):
    ac, sleeps = _two_presets(tmp_path, monkeypatch)
    calls = []

    def agent(client, query, *a, **k):
        calls.append(query)
        if query == "qy":
            raise _dns_error()
        return _found("Acme")
    monkeypatch.setattr(ac, "run_agent", agent)

    import pytest
    with pytest.raises(SystemExit) as exc:
        ac.main()
    assert exc.value.code == 1
    assert calls == ["qx", "qy", "qy"]
    assert sleeps == [600]
    err = capsys.readouterr().err
    lines = [ln for ln in err.splitlines() if ln.strip()]
    assert len(lines) == 1, err
    assert "lane-y" in lines[0] and "ConnectionError" in lines[0] and "Traceback" not in err
    # The preset that finished before the failure keeps its work.
    import json
    seen = json.loads((tmp_path / ".agent_seen.json").read_text(encoding="utf-8"))
    assert "acme" in seen["lane-x"]
    assert "lane-y" not in seen


def test_other_errors_are_not_swallowed(tmp_path, monkeypatch):
    ac, sleeps = _two_presets(tmp_path, monkeypatch)

    def agent(*a, **k):
        raise ValueError("a bug, not the network")
    monkeypatch.setattr(ac, "run_agent", agent)
    import pytest
    with pytest.raises(ValueError):
        ac.main()
    assert sleeps == []


def test_the_retry_wait_is_ten_minutes():
    import tools.agent_collect as ac
    assert ac.RETRY_WAIT_S == 600
