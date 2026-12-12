"""Tests for tools/fact_candidates.py. Placeholder messages only (public repo)."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import fact_candidates as fc  # noqa: E402

MSG = {"mid": "abcd1234:u-1", "session": "abcd1234-0000", "line": 7, "uuid": "u-1",
       "date": "2026-01-02", "text": "My title at Example Corp was Analyst. Never use em dashes."}


def _result(mid, text, kind="succeeded"):
    return {"custom_id": fc.custom_id(mid), "result": {"type": kind, "message": {
        "content": [{"type": "text", "text": text}]}}}


def test_request_shares_one_cached_frozen_prefix():
    r1 = fc.build_request(MSG, "model-x")
    r2 = fc.build_request({**MSG, "mid": "m2", "text": "other"}, "model-x")
    assert r1["custom_id"] == fc.custom_id(MSG["mid"])
    assert r1["params"]["system"] == r2["params"]["system"]
    assert r1["params"]["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert MSG["text"] in r1["params"]["messages"][0]["content"]
    assert MSG["text"] not in r1["params"]["system"][0]["text"]


def test_parse_attaches_provenance_and_keeps_literal_span():
    reply = json.dumps([{"type": "role_title", "subject": "Example Corp role",
                         "attribute": "title", "value": "Analyst",
                         "source_span": "My title at Example Corp was Analyst"}])
    cands, counts = fc.candidates_from([_result(MSG["mid"], reply)], {MSG["mid"]: MSG})
    assert len(cands) == 1
    c = cands[0]
    assert (c["session"], c["line"], c["uuid"], c["date"]) == ("abcd1234-0000", 7, "u-1", "2026-01-02")
    assert c["source_rank"] == fc.SOURCE_RANK
    assert c["valid_from"] == "2026-01-02"
    assert counts == {"kept_role_title": 1}


def test_parse_rejects_span_not_in_message():
    reply = json.dumps([{"type": "role_title", "subject": "s", "attribute": "a",
                         "value": "Manager", "source_span": "My title was Manager"}])
    cands, counts = fc.candidates_from([_result(MSG["mid"], reply)], {MSG["mid"]: MSG})
    assert cands == []
    assert counts == {"rejected_span_not_in_message": 1}


@pytest.mark.parametrize("rec,why", [
    ({"type": "made_up", "source_span": "Never", "value": "v"}, "bad_type"),
    ({"type": "ruling", "source_span": "", "value": "v"}, "empty_span"),
    ({"type": "ruling", "source_span": "Never use em dashes", "value": ""}, "empty_value"),
    ("not a dict", "not_object"),
    ({"type": "ruling", "source_span": 7, "value": "v"}, "bad_field_type"),
    ({"type": "ruling", "source_span": "Never", "value": ["v"]}, "bad_field_type"),
])
def test_check_record_reasons(rec, why):
    assert fc.check_record(rec, MSG["text"]) == why


def test_sensitive_is_counted_with_every_field_blanked():
    reply = json.dumps([{"type": "SENSITIVE", "subject": "leak", "value": "leak",
                         "source_span": "leak"}])
    cands, _ = fc.candidates_from([_result(MSG["mid"], reply)], {MSG["mid"]: MSG})
    assert len(cands) == 1
    assert all(cands[0][k] == "" for k in fc.FIELDS if k != "type")


def test_failed_unknown_and_unparseable_are_counted():
    res = [_result(MSG["mid"], "no json here"), _result("nope", "[]"),
           _result(MSG["mid"], "", kind="errored")]
    cands, counts = fc.candidates_from(res, {MSG["mid"]: MSG})
    assert cands == []
    assert counts == {"unparseable_reply": 1, "unknown_message": 1, "request_errored": 1}


def test_score_matches_and_misses():
    gold = [{"mid": "m1", "type": "ruling", "subject": "email", "attribute": "em dashes",
             "value": "never use em dashes", "source_span": "Never use em dashes"},
            {"mid": "m1", "type": "role_title", "subject": "Example Corp", "attribute": "title",
             "value": "Analyst", "source_span": "My title at Example Corp was Analyst"}]
    cand = [{"mid": "m1", "type": "ruling", "subject": "writing", "attribute": "dashes",
             "value": "no em dashes", "source_span": "Never use em dashes"},
            {"mid": "m2", "type": "other_fact", "subject": "x", "attribute": "y", "value": "z",
             "source_span": "z"}]
    s = fc.score(gold, cand)
    assert (s["matched"], s["gold_records"], s["candidate_records"]) == (1, 2, 2)
    assert s["precision"] == 0.5 and s["recall"] == 0.5


def test_match_is_one_to_one():
    g = [{"mid": "m1", "type": "ruling", "subject": "a", "attribute": "b", "value": "c",
          "source_span": "same span"}]
    c = [dict(g[0]), dict(g[0])]
    pairs, ng, nc = fc.match(g, c)
    assert len(pairs) == 1 and (ng, nc) == (1, 2)


def test_none_records_do_not_count():
    s = fc.score([{"mid": "m1", "type": "NONE"}], [{"mid": "m1", "type": "NONE"}])
    assert (s["gold_records"], s["candidate_records"]) == (0, 0)


def test_messages_drops_short_and_early_and_keeps_loader_exclusions(monkeypatch, tmp_path):
    from types import SimpleNamespace
    (tmp_path / "s1.jsonl").write_text("")
    (tmp_path / "s2.jsonl").write_text("")
    kept = {"s1": [{"line": 1, "uuid": "a", "ts": "2026-01-01T00:00Z", "text": "x" * 40},
                   {"line": 2, "uuid": "b", "ts": "2026-03-01T00:00Z", "text": "short"},
                   {"line": 3, "uuid": "c", "ts": "2026-03-01T00:00Z", "text": "y" * 40}],
            "s2": [{"line": 9, "uuid": "c", "ts": "2026-03-01T00:00Z", "text": "y" * 40}]}

    def fake(path, is_typed=None):
        assert is_typed is fc.is_operator_typed
        return SimpleNamespace(kept=kept[path.stem], typed_total=len(kept[path.stem]) + 2,
                               excluded=2, touches_by_class={"sibling": 1})
    monkeypatch.setattr(fc.run_metrics, "nick_messages", fake)
    rows, summary = fc.collect_messages([tmp_path], "2026-02-01", 15)
    assert [(r["session"], r["line"], r["uuid"]) for r in rows] == [("s1", 3, "c")]
    assert summary["excluded"] == {"sealed_window": 4, "before_since": 1,
                                   "under_15_chars": 1, "duplicate_uuid": 1}
    assert summary["sealed_touches_by_class"] == {"sibling": 2}
    assert summary["typed_total"] == 8


def test_cli_refuses_tracked_output_path(tmp_path):
    repo = Path(__file__).resolve().parents[2]
    msgs = tmp_path / "m.jsonl"
    msgs.write_text(json.dumps(MSG) + "\n")
    with pytest.raises(SystemExit) as e:
        fc.main(["--repo-root", str(repo), "requests", "--messages", str(msgs),
                 "--model", "m", "--out", str(repo / "tools" / "fact_candidates.py")])
    assert e.value.code == 2


def _rec(text, **kw):
    return {"type": "user", "origin": {"kind": "human"},
            "message": {"content": [{"type": "text", "text": text}]}, **kw}


@pytest.mark.parametrize("rec,ok", [
    (_rec("Always cite the source file."), True),
    (_rec("<task-notification>done</task-notification>"), False),
    (_rec("<system-reminder>x</system-reminder>"), False),
    (_rec("Another Claude session sent a message"), False),
    (_rec("fine", isMeta=True), False),
    (_rec("fine", entrypoint="sdk-cli"), False),
    (_rec("fine", origin={"kind": "agent"}), False),
    ({"type": "user", "message": {"content": [{"type": "tool_result", "content": "x"}]}}, False),
    ({"type": "assistant", "message": {"content": "hi"}}, False),
])
def test_is_operator_typed(rec, ok):
    assert fc.is_operator_typed(rec) is ok


def test_clean_text_strips_injected_blocks_and_keeps_command_args():
    t = "Keep this.<system-reminder>drop</system-reminder><pasted_content id=1>drop</pasted_content id=1>"
    assert fc.clean_text(t) == "Keep this."
    assert fc.clean_text("<command-name>/x</command-name><command-args>use main</command-args>") == "use main"
    assert fc.clean_text("<command-name>/x</command-name>") == ""


def test_messages_measures_length_after_cleaning(monkeypatch, tmp_path):
    from types import SimpleNamespace
    (tmp_path / "s.jsonl").write_text("")
    kept = [{"line": 1, "uuid": "a", "ts": "2026-03-01T00:00Z",
             "text": "ok<system-reminder>" + "z" * 50 + "</system-reminder>"}]
    monkeypatch.setattr(fc.run_metrics, "nick_messages",
                        lambda p, is_typed=None: SimpleNamespace(kept=kept, typed_total=1,
                                                                 excluded=0, touches_by_class={}),
                        )
    rows, summary = fc.collect_messages([tmp_path], None, 15)
    assert rows == [] and summary["excluded"]["under_15_chars"] == 1


def test_parse_output_scores_against_gold_keyed_by_mid():
    """End to end: what parse emits must join the gold set with no caller remapping."""
    reply = json.dumps([{"type": "ruling", "subject": "email", "attribute": "em dashes",
                         "value": "never use em dashes", "source_span": "Never use em dashes"}])
    cands, _ = fc.candidates_from([_result(MSG["mid"], reply)], {MSG["mid"]: MSG})
    gold = [{"mid": MSG["mid"], "n": 1, "type": "ruling", "subject": "email",
             "attribute": "em dashes", "value": "never use em dashes",
             "source_span": "Never use em dashes"}]
    s = fc.score(gold, cands)
    assert (s["matched"], s["precision"], s["recall"]) == (1, 1.0, 1.0)


def test_score_refuses_rows_without_mid():
    with pytest.raises(ValueError):
        fc.score([{"n": 1, "type": "ruling", "source_span": "x"}], [])


def test_bad_field_type_does_not_abort_the_batch():
    reply = json.dumps([{"type": "ruling", "source_span": 7, "value": "v"},
                        {"type": "ruling", "subject": "s", "attribute": "a", "value": "v",
                         "source_span": "Never use em dashes"}])
    cands, counts = fc.candidates_from([_result(MSG["mid"], reply)], {MSG["mid"]: MSG})
    assert len(cands) == 1 and counts["rejected_bad_field_type"] == 1


def test_sensitive_is_out_of_both_denominators_and_counted():
    g = [{"mid": "m1", "type": "SENSITIVE"}, {"mid": "m1", "type": "ruling", "subject": "a",
          "attribute": "b", "value": "c", "source_span": "x y"}]
    c = [{"mid": "m1", "type": "SENSITIVE"}, dict(g[1])]
    s = fc.score(g, c)
    assert (s["gold_records"], s["candidate_records"], s["matched"]) == (1, 1, 1)
    assert (s["sensitive_gold"], s["sensitive_candidates"]) == (1, 1)


def test_null_optional_fields_are_accepted():
    rec = {"type": "ruling", "subject": "s", "attribute": "a", "value": "v", "form": None,
           "supersedes": None, "valid_from": None, "source_span": "Never use em dashes"}
    assert fc.check_record(rec, MSG["text"]) is None


def test_custom_id_meets_the_batch_pattern_and_parse_maps_it_back():
    import re
    req = fc.build_request(MSG, "m")
    assert re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", req["custom_id"])
    reply = json.dumps([{"type": "ruling", "subject": "s", "attribute": "a", "value": "v",
                         "source_span": "Never use em dashes"}])
    cands, _ = fc.candidates_from([_result(req["custom_id"], reply)], {MSG["mid"]: MSG})
    assert cands[0]["mid"] == MSG["mid"]


def test_cli_refuses_tracked_output_without_repo_root(tmp_path, monkeypatch):
    repo = Path(__file__).resolve().parents[2]
    monkeypatch.chdir(tmp_path)
    msgs = tmp_path / "m.jsonl"
    msgs.write_text(json.dumps(MSG) + "\n")
    with pytest.raises(SystemExit) as e:
        fc.main(["requests", "--messages", str(msgs), "--model", "m",
                 "--out", str(repo / "tools" / "fact_candidates.py")])
    assert e.value.code == 2


def _line(i, text, **kw):
    return {"type": "user", "uuid": f"u-{i}", "timestamp": f"2026-03-01T00:{i:02d}:00Z",
            "origin": {"kind": "human"}, "message": {"content": text}, **kw}


def test_messages_runs_the_real_sealed_filter(tmp_path):
    """No stub: a sealed read in turn 8 of 16 removes turns 3 to 13 and nothing else."""
    marker = dict(fc.run_metrics.sealed_markers())["sibling"]
    rows = []
    for i in range(16):
        rows.append(_line(i, f"Placeholder statement number {i}, long enough."))
        if i == 8:
            rows.append({"type": "assistant", "timestamp": "2026-03-01T00:08:30Z", "message": {
                "content": [{"type": "tool_use", "name": "Read",
                             "input": {"file_path": f"/x/{marker}/note.md"}}]}})
    (tmp_path / "abcdef12-0.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    got, summary = fc.collect_messages([tmp_path], None, 15)
    assert [r["uuid"] for r in got] == [f"u-{i}" for i in (0, 1, 2, 14, 15)]
    assert got[0]["mid"] == "abcdef12:u-0" and got[0]["line"] == 1
    assert (summary["typed_total"], summary["excluded"]) == (16, {"sealed_window": 11})
