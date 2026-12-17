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


def test_request_shares_one_frozen_instruction_block():
    r1 = fc.build_request(MSG, "model-x")
    r2 = fc.build_request({**MSG, "mid": "m2", "text": "other"}, "model-x")
    assert r1["custom_id"] == fc.custom_id(MSG["mid"])
    assert r1["params"]["system"] == r2["params"]["system"]
    assert r1["params"]["system"][0] == {"type": "text", "text": fc.INSTRUCTIONS}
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
    res = [_result(MSG["mid"], "no json here"), _result("nope", '[{"type": "NONE"}]'),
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
    assert len(fc.match(c, g)[0]) == 1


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
                               excluded=2, touches_by_class={"sibling": 1}, excluded_uuids=[])
    monkeypatch.setattr(fc.run_metrics, "nick_messages", fake)
    rows, summary = fc.collect_messages([tmp_path], "2026-02-01", 15)
    assert [(r["session"], r["line"], r["uuid"]) for r in rows] == [("s1", 3, "c")]
    assert summary["excluded"] == {"sealed_window": 4, "before_since": 1,
                                   "under_15_chars": 1, "duplicate_uuid": 1}
    assert summary["sealed_touches_by_class"] == {"sibling": 2}
    assert summary["typed_total"] == 8


@pytest.fixture
def no_write(monkeypatch):
    """These tests aim --out at a tracked file. If the refusal ever breaks, record the write
    instead of making it: a mutation run on 2026-12-11 overwrote the tool itself this way."""
    writes = []
    monkeypatch.setattr(fc, "_write_jsonl", lambda path, rows: writes.append(path) or 0)
    return writes


def test_cli_refuses_tracked_output_path(tmp_path, no_write, capsys):
    repo = Path(__file__).resolve().parents[2]
    msgs = tmp_path / "m.jsonl"
    msgs.write_text(json.dumps(MSG) + "\n")
    with pytest.raises(SystemExit) as e:
        fc.main(["--repo-root", str(repo), "requests", "--messages", str(msgs),
                 "--model", "m", "--out", str(repo / "tools" / "fact_candidates.py")])
    assert e.value.code == 2 and no_write == []
    assert "refusing --out" in capsys.readouterr().err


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
                                                                 excluded=0, touches_by_class={},
                                                                 excluded_uuids=[]),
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
                        {"type": "ruling", "subject": "s", "attribute": "a",
                         "value": "never use em dashes", "source_span": "Never use em dashes"}])
    cands, counts = fc.candidates_from([_result(MSG["mid"], reply)], {MSG["mid"]: MSG})
    assert len(cands) == 1 and counts["rejected_bad_field_type"] == 1


def test_sensitive_is_out_of_both_denominators_and_counted():
    g = [{"mid": "m1", "type": "SENSITIVE"}, {"mid": "m1", "type": "ruling", "subject": "a",
          "attribute": "b", "value": "c", "source_span": "x y"}]
    c = [{"mid": "m1", "type": "SENSITIVE"}, dict(g[1])]
    s = fc.score(g, c)
    assert (s["gold_records"], s["candidate_records"], s["matched"]) == (1, 1, 1)
    assert (s["sensitive_gold"], s["sensitive_candidates"]) == (1, 1)
    s = fc.score([g[0], g[1], g[1]], [])
    assert (s["sensitive_gold"], s["gold_records"]) == (1, 2)


def test_null_optional_fields_are_accepted():
    rec = {"type": "ruling", "subject": "s", "attribute": "a", "value": "never use em dashes",
           "form": None, "supersedes": None, "valid_from": None, "source_span": "Never use em dashes"}
    assert fc.check_record(rec, MSG["text"]) is None


def test_custom_id_meets_the_batch_pattern_and_parse_maps_it_back():
    import re
    req = fc.build_request(MSG, "m")
    assert re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", req["custom_id"])
    reply = json.dumps([{"type": "ruling", "subject": "s", "attribute": "a",
                         "value": "never use em dashes", "source_span": "Never use em dashes"}])
    cands, _ = fc.candidates_from([_result(req["custom_id"], reply)], {MSG["mid"]: MSG})
    assert cands[0]["mid"] == MSG["mid"]


def test_cli_refuses_tracked_output_without_repo_root(tmp_path, monkeypatch, no_write):
    repo = Path(__file__).resolve().parents[2]
    monkeypatch.chdir(tmp_path)
    msgs = tmp_path / "m.jsonl"
    msgs.write_text(json.dumps(MSG) + "\n")
    with pytest.raises(SystemExit) as e:
        fc.main(["requests", "--messages", str(msgs), "--model", "m",
                 "--out", str(repo / "tools" / "fact_candidates.py")])
    assert e.value.code == 2 and no_write == []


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


# ---------------------------------------------------------------- CLI, whole stages

def _jsonl(path, rows):
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n\n")   # a blank line is skipped
    return path


def test_cli_messages_writes_rows_and_prints_the_summary(tmp_path, capsys):
    folder = tmp_path / "t"
    folder.mkdir()
    _jsonl(folder / "abcdef12-0.jsonl", [_line(1, "A placeholder statement."), _line(2, "short")])
    out = tmp_path / "out.jsonl"
    assert fc.main(["messages", "--transcripts", str(folder), "--out", str(out)]) == 0
    assert [r["uuid"] for r in fc._read_jsonl(out)] == ["u-1"]
    text = capsys.readouterr()
    assert json.loads(text.out[text.out.index("{"):])["excluded"] == {
        "sealed_window": 0, "under_15_chars": 1}
    assert "population 2" in text.out + text.err


def test_cli_requests_writes_one_line_per_message(tmp_path, capsys):
    msgs, out = _jsonl(tmp_path / "m.jsonl", [MSG, {**MSG, "mid": "m2"}]), tmp_path / "r.jsonl"
    assert fc.main(["requests", "--messages", str(msgs), "--model", "model-x", "--out", str(out)]) == 0
    rows = fc._read_jsonl(out)
    assert [r["custom_id"] for r in rows] == ["abcd1234_u-1", "m2"]
    assert rows[0]["params"]["model"] == "model-x"
    assert json.loads(capsys.readouterr().out) == {
        "requests": 2, "model": "model-x", "max_tokens": fc.MAX_TOKENS,
        "instruction_chars": len(fc.INSTRUCTIONS), "message_chars": 2 * len(MSG["text"])}
    assert rows[0]["params"]["max_tokens"] == fc.MAX_TOKENS > 1024


def test_cli_requests_takes_max_tokens(tmp_path, capsys):
    msgs, out = _jsonl(tmp_path / "m.jsonl", [MSG]), tmp_path / "r.jsonl"
    assert fc.main(["requests", "--messages", str(msgs), "--model", "m", "--out", str(out),
                    "--max-tokens", "8000"]) == 0
    assert fc._read_jsonl(out)[0]["params"]["max_tokens"] == 8000
    assert json.loads(capsys.readouterr().out)["max_tokens"] == 8000


def test_a_reply_cut_off_at_the_cap_is_counted_as_truncated():
    """Review finding 3: a cut-off reply was counted as unparseable, hiding the cause."""
    res = _result(MSG["mid"], '[{"type": "NONE"}]')
    res["result"]["message"]["stop_reason"] = "max_tokens"
    cands, counts = fc.candidates_from([res], {MSG["mid"]: MSG})
    assert cands == [] and counts == {"truncated_reply": 1}
    res["result"]["message"]["stop_reason"] = "end_turn"
    assert fc.candidates_from([res], {MSG["mid"]: MSG})[1] == {"kept_NONE": 1}


def test_cli_parse_then_score(tmp_path, capsys):
    good = {"type": "ruling", "subject": "s", "attribute": "a", "value": "never use em dashes",
            "source_span": "Never use em dashes"}
    msgs = _jsonl(tmp_path / "m.jsonl", [MSG])
    res = _jsonl(tmp_path / "res.jsonl", [_result(MSG["mid"], json.dumps([good, "junk"]))])
    out = tmp_path / "c.jsonl"
    assert fc.main(["parse", "--messages", str(msgs), "--results", str(res), "--out", str(out)]) == 0
    text = capsys.readouterr()
    assert json.loads(text.out[text.out.index("{"):]) == {
        "candidates": 1, "counts": {"kept_ruling": 1, "rejected_not_object": 1}}
    assert "population 2" in text.out + text.err
    assert fc.main(["score", "--gold", str(out), "--candidates", str(out)]) == 0
    assert json.loads(capsys.readouterr().out)["matched"] == 1


def test_cli_score_reports_a_row_without_mid_as_bad_input(tmp_path, capsys):
    bad = _jsonl(tmp_path / "g.jsonl", [{"type": "ruling", "source_span": "x"}])
    assert fc.main(["score", "--gold", str(bad), "--candidates", str(bad)]) == 1
    got = capsys.readouterr()
    assert "record without mid" in got.err and got.out == ""


def test_read_jsonl_names_the_bad_line(tmp_path):
    p = tmp_path / "x.jsonl"
    p.write_text('{"a": 1}\nnot json\n')
    with pytest.raises(SystemExit) as e:
        fc._read_jsonl(p)
    assert "x.jsonl:2: bad JSON" in str(e.value)


# ---------------------------------------------------------------- small functions

@pytest.mark.parametrize("mid", ["", "x" * 65])
def test_custom_id_refuses_a_length_the_api_rejects(mid):
    with pytest.raises(ValueError):
        fc.custom_id(mid)


def test_custom_id_accepts_the_longest_length():
    assert fc.custom_id("x" * 64) == "x" * 64


@pytest.mark.parametrize("text,want", [
    ('here: [{"type": "NONE"}] done', [{"type": "NONE"}]), ("[not json]", None), (None, None),
    ("{}", None)])
def test_parse_model_text(text, want):
    assert fc.parse_model_text(text) == want


def test_two_mids_on_one_custom_id_are_refused():
    with pytest.raises(ValueError):
        fc.candidates_from([], {"a:b": {**MSG, "mid": "a:b"}, "a_b": {**MSG, "mid": "a_b"}})


def test_a_stated_valid_from_is_kept_and_sensitive_gets_no_date():
    recs = [{"type": "ruling", "subject": "s", "attribute": "a", "value": "never use em dashes",
             "valid_from": "2025-05-05", "source_span": "Never use em dashes"}, {"type": "NONE"}]
    cands, counts = fc.candidates_from([_result(MSG["mid"], json.dumps(recs))], {MSG["mid"]: MSG})
    assert cands[0]["valid_from"] == "2025-05-05"
    assert counts == {"kept_ruling": 1, "kept_NONE": 1}


@pytest.mark.parametrize("a,b,want", [
    ({"source_span": "use main"}, {"source_span": "always use main"}, 8 / 15),   # containment
    ({"source_span": "always use main"}, {"source_span": "use main"}, 8 / 15),
    ({"source_span": "one two"}, {"source_span": "two three"}, 1 / 3),           # token overlap
    ({"source_span": ""}, {"source_span": "two"}, 0.0),
    ({"value": "x y"}, {"value": "x y"}, 1.0),
])
def test_similarity(a, b, want):
    base = {"subject": "", "attribute": "", "value": ""}
    x, y = {**base, "value": "left", **a}, {**base, "value": "right", **b}
    assert fc.similarity(x, y) == pytest.approx(want)


def test_match_takes_the_best_pair_first_and_honours_the_threshold():
    def r(span, value):
        return {"mid": "m", "type": "ruling", "subject": "", "attribute": "", "value": value,
                "source_span": span}
    gold = [r("alpha beta", "g1"), r("gamma delta", "g2")]
    cand = [r("gamma delta", "c1"), r("alpha beta", "c2"), r("unrelated", "c3")]
    pairs, ng, nc = fc.match(gold, cand)
    assert {(g["value"], c["value"]) for g, c, _ in pairs} == {("g1", "c2"), ("g2", "c1")}
    assert (ng, nc) == (2, 3)
    half = [r("one two", "g")], [r("two three", "c")]         # similarity 1/3
    assert len(fc.match(*half, threshold=0.33)[0]) == 1
    assert fc.match(*half, threshold=0.34)[0] == []


def test_score_figures_with_type_disagreement_and_empty_input():
    g = [{"mid": "m", "type": "ruling", "source_span": "a b"},
         {"mid": "m", "type": "ruling", "source_span": "c d"},
         {"mid": "m", "type": "ruling", "source_span": "e f"}]
    c = [{**g[0]}, {**g[1], "type": "preference"}]
    for i, row in enumerate(g):
        row["value"] = f"v{i}"
    for i, row in enumerate(c):
        row["value"] = f"v{i}"
    s = fc.score(g, c)
    assert (s["matched"], s["precision"], s["recall"], s["f1"]) == (2, 1.0, 0.667, 0.8)
    assert s["type_agreement_on_matched"] == 0.5
    c.append({**g[2]})
    assert fc.score(g, c)["type_agreement_on_matched"] == 0.667
    e = fc.score([], [])
    assert (e["precision"], e["recall"], e["f1"], e["type_agreement_on_matched"]) == (0, 0, 0, 0)


@pytest.mark.parametrize("rec", [
    _rec("fine", isSidechain=True), _rec("fine", isCompactSummary=True),
    {"type": "user", "message": {"content": [{"type": "tool_result", "content": "x"},
                                             {"type": "text", "text": "fine"}]}},
    _rec("fine", toolUseResult={}), {"type": "user", "message": {"content": "  "}}])
def test_more_records_that_are_not_operator_typed(rec):
    assert fc.is_operator_typed(rec) is False


def test_plain_string_content_without_an_origin_is_operator_typed():
    assert fc.is_operator_typed({"type": "user", "message": {"content": "fine"}}) is True


def test_the_script_runs_from_any_folder_and_returns_its_exit_code(tmp_path):
    import subprocess
    tool = Path(fc.__file__).resolve()
    bad = _jsonl(tmp_path / "g.jsonl", [{"type": "ruling", "source_span": "x"}])
    run = subprocess.run([sys.executable, str(tool), "score", "--gold", str(bad),
                          "--candidates", str(bad)], cwd=tmp_path, capture_output=True, text=True)
    assert run.returncode == 1 and "record without mid" in run.stderr
    load = ("import importlib.util as u; s = u.spec_from_file_location('fc', %r); "
            "m = u.module_from_spec(s); s.loader.exec_module(m); print(m.SOURCE_RANK)" % str(tool))
    run = subprocess.run([sys.executable, "-c", load], cwd=tmp_path, capture_output=True, text=True)
    assert run.stdout.strip() == fc.SOURCE_RANK, run.stderr


# ---------------------------------------------------------------- resumed and forked sessions

def _session_with_subagent_touch(folder, stem):
    """Turns 0..11; a subagent of this session reads the sealed set during turn 6, so only
    the subagent file, under `<stem>/`, shows the touch."""
    marker = dict(fc.run_metrics.sealed_markers())["sibling"]
    rows = [_line(i, f"Placeholder statement number {i}, long enough.") for i in range(12)]
    _jsonl(folder / f"{stem}.jsonl", rows)
    (folder / stem).mkdir()
    _jsonl(folder / stem / "agent-1.jsonl", [{"type": "assistant", "timestamp": "2026-03-01T00:06:30Z",
        "message": {"content": [{"type": "tool_use", "name": "Read",
                                 "input": {"file_path": f"/x/{marker}/note.md"}}]}}])
    return rows


@pytest.mark.parametrize("copy_stem", ["00000000-copy", "ffffffff-copy"])
def test_a_turn_sealed_in_the_original_is_not_kept_from_a_copy(tmp_path, copy_stem):
    """Review finding 1: the copy has no subagent folder, so its own scan seals nothing.
    Either sort order must still drop turns 1 to 11."""
    rows = _session_with_subagent_touch(tmp_path, "abcdef12-orig")
    _jsonl(tmp_path / f"{copy_stem}.jsonl", rows)
    got, summary = fc.collect_messages([tmp_path], None, 15)
    assert [r["uuid"] for r in got] == ["u-0"]
    assert summary["excluded"]["sealed_in_another_copy"] == 11


def test_scoring_does_not_depend_on_which_copy_of_a_message_sorted_first(tmp_path):
    """Review finding 2: adding a copy that sorts first renamed every mid, so gold drawn
    before the copy existed matched nothing."""
    rows = [_line(i, f"Placeholder statement number {i}, long enough.") for i in range(3)]
    _jsonl(tmp_path / "c3aaaaaa-orig.jsonl", rows)
    before, _ = fc.collect_messages([tmp_path], None, 15)
    _jsonl(tmp_path / "5abbbbbb-copy.jsonl", rows)
    after, _ = fc.collect_messages([tmp_path], None, 15)
    assert before[0]["mid"] != after[0]["mid"]
    as_records = lambda ms: [{"type": "story", "mid": m["mid"], "value": m["text"],
                              "source_span": m["text"]} for m in ms]
    s = fc.score(as_records(before), as_records(after))
    assert (s["matched"], s["f1"]) == (3, 1.0)


def test_match_key_is_the_uuid():
    assert fc.match_key("abcd1234:u-1") == fc.match_key("ffff0000:u-1") == "u-1"
    assert fc.match_key("m1") == "m1"


def test_a_turn_without_a_uuid_is_never_kept(tmp_path):
    """Codex review F1 (2026-12-14): an excluded turn with no uuid could not be matched to its
    copy in another file, so a copy without the touch was kept."""
    rows = _session_with_subagent_touch(tmp_path, "abcdef12-orig")
    rows[7].pop("uuid")
    _jsonl(tmp_path / "abcdef12-orig.jsonl", rows)
    _jsonl(tmp_path / "ffffffff-copy.jsonl", rows)
    got, summary = fc.collect_messages([tmp_path], None, 15)
    assert [r["uuid"] for r in got] == ["u-0"]
    assert summary["excluded"]["no_uuid"] == 1


# ---------------------------------------------------------------- review findings 4-10 (2026-12-11)

@pytest.mark.parametrize("text,want", [
    ('[{"type": "NONE"}]\nNote: [see above]', [{"type": "NONE"}]),          # bracket after
    ('As in [1] above: [{"type": "NONE"}]', [{"type": "NONE"}]),            # bracket before
    ('[{"type": "NONE"}] and [{"type": "ruling"}]', [{"type": "NONE"}]),     # first array wins
    ('[1, 2]', [1, 2]),                                    # a non-object array is still returned
    ('[1] and [2]', [1]),                                  # ... the first of them
    ('[{"type": "NONE"}', None),                                              # cut off
])
def test_parse_model_text_decodes_the_first_complete_array(text, want):
    """Finding 4: the regex ran from the first [ to the last ], so prose with brackets around a
    valid reply discarded the whole reply."""
    assert fc.parse_model_text(text) == want


@pytest.mark.parametrize("row", [{"mid": "m1", "source_span": "x"},
                                 {"mid": "m1", "type": None, "source_span": "x"},
                                 {"mid": "m1", "type": "", "source_span": "x"}])
def test_a_row_without_a_type_is_an_error_not_a_skip(row):
    """Finding 5: a gold row with no type vanished from the denominator, overstating recall."""
    with pytest.raises(ValueError):
        fc.score([row], [])
    with pytest.raises(ValueError):
        fc.score([], [row])


def test_cli_score_reports_a_row_without_type_as_bad_input(tmp_path, capsys):
    gold = _jsonl(tmp_path / "g.jsonl", [{"mid": "m1", "source_span": "x"}])
    cand = _jsonl(tmp_path / "c.jsonl", [])
    assert fc.main(["score", "--gold", str(gold), "--candidates", str(cand)]) == 1
    assert "type" in capsys.readouterr().err


def test_a_null_field_and_an_empty_field_are_the_same_to_similarity():
    """Finding 6: None became the word "none", so identical records scored 0.67."""
    x = {"subject": None, "attribute": "title", "value": "Analyst", "source_span": ""}
    y = {"subject": "", "attribute": "title", "value": "Analyst", "source_span": ""}
    assert fc.similarity(x, y) == 1.0
    assert fc.similarity({**x, "attribute": None}, {**y, "attribute": ""}) == 1.0
    assert fc.similarity({**x, "value": None}, {**y, "value": ""}) == 1.0


def test_a_missing_transcript_folder_is_bad_input_and_keeps_the_old_output(tmp_path, capsys):
    """Finding 7: a wrong path yielded zero messages and overwrote --out with an empty file."""
    out = tmp_path / "out.jsonl"
    out.write_text('{"keep": 1}\n')
    for bad in (tmp_path / "missing", out):           # absent, and a file that is not a folder
        assert fc.main(["messages", "--transcripts", str(bad), "--out", str(out)]) == 1
        assert out.read_text() == '{"keep": 1}\n'
        assert f"is not a folder: {bad}" in capsys.readouterr().err
    with pytest.raises(ValueError):
        fc.collect_messages([tmp_path / "missing"], None, 15)


def test_a_value_the_quote_does_not_support_is_rejected():
    """Finding 8: the quote "Example" validated a value the message never stated."""
    rec = {"type": "role_title", "subject": "s", "attribute": "title",
           "value": "Senior PM 2019-2023", "source_span": "Example"}
    assert fc.check_record(rec, MSG["text"]) == "value_not_in_span"
    assert fc.check_record({**rec, "value": "Analyst"}, "Example") == "value_not_in_span"
    assert fc.check_record({**rec, "value": "the Senior PM", "source_span": "the"},
                           "the message") == "value_not_in_span"   # a stopword is no support
    ok = {**rec, "value": "analyst", "source_span": "was Analyst"}
    assert fc.check_record(ok, MSG["text"]) is None
    reply = json.dumps([rec])
    cands, counts = fc.candidates_from([_result(MSG["mid"], reply)], {MSG["mid"]: MSG})
    assert cands == [] and counts == {"rejected_value_not_in_span": 1}


def test_the_shared_machine_prefixes_come_from_extract_decisions():
    """Finding 9: the two prefix lists had drifted. The common ones are imported, the stricter
    extras stay here."""
    import extract_decisions as ed
    assert set(ed.NOISE_PREFIXES) <= set(fc.MACHINE_PREFIX)
    assert set(fc.MACHINE_PREFIX) - set(ed.NOISE_PREFIXES) == (set(fc.EXTRA_MACHINE_PREFIX)
                                                               - set(ed.NOISE_PREFIXES))
    for p in ed.NOISE_PREFIXES:
        if fc.clean_text(p + " body"):       # command envelopes are emptied before the test
            assert fc.is_operator_typed(_rec(p + " long enough body text")) is False


def test_requests_carry_no_cache_setting_the_api_would_ignore():
    """Finding 10: the instructions are far below the minimum cacheable prompt length, so the
    cache_control marker did nothing and the docstring claimed a shared cached prefix."""
    req = fc.build_request(MSG, "m")
    assert "cache_control" not in json.dumps(req)
    assert "cache_control" not in fc.__doc__ and "cached prefix" not in fc.__doc__


# ---------------------------------------------------------------- review round 1 of the fixes

@pytest.mark.parametrize("text,want", [
    ('Earlier I returned [] but here: [{"type": "NONE"}]', [{"type": "NONE"}]),
    ("[]", []),
])
def test_an_empty_array_does_not_hide_the_real_reply(text, want):
    """Fable r1 F1: all() over [] is True, so an empty array in prose won over the reply."""
    assert fc.parse_model_text(text) == want


def test_an_empty_reply_array_is_counted():
    cands, counts = fc.candidates_from([_result(MSG["mid"], "[]")], {MSG["mid"]: MSG})
    assert cands == [] and counts == {"empty_reply": 1}


def test_a_non_ascii_value_quoted_verbatim_is_supported():
    """Fable r1 F2: a value in non-Latin letters tokenized to nothing and was rejected."""
    rec = {"type": "location", "subject": "s", "attribute": "city", "value": "東京",
           "source_span": "東京"}
    assert fc.check_record(rec, "Moving to 東京 next year") is None
    assert fc.check_record({**rec, "value": "Ωμέγα"}, "Moving to 東京") == "value_not_in_span"


@pytest.mark.parametrize("word", ["from", "with", "not", "no", "by", "that", "this", "or"])
def test_a_shared_function_word_is_no_support(word):
    """Fable r1 F8."""
    rec = {"type": "ruling", "subject": "s", "attribute": "a", "value": f"{word} 2020",
           "source_span": f"{word} the start"}
    assert fc.check_record(rec, f"It began {word} the start.") == "value_not_in_span"


def test_a_transcript_folder_with_no_transcripts_is_bad_input(tmp_path, capsys):
    """Fable r1 F3: the projects/ parent instead of a project folder read as zero messages."""
    out = tmp_path / "out.jsonl"
    out.write_text('{"keep": 1}\n')
    empty = tmp_path / "parent"
    (empty / "child").mkdir(parents=True)
    assert fc.main(["messages", "--transcripts", str(empty), "--out", str(out)]) == 1
    assert out.read_text() == '{"keep": 1}\n'
    assert "no *.jsonl" in capsys.readouterr().err


@pytest.mark.parametrize("bad", ["Ruling", "NONE ", "made_up"])
def test_a_row_with_an_unknown_type_is_an_error(bad):
    """Fable r1 F7: a typo in the gold set's type entered the denominator silently."""
    with pytest.raises(ValueError):
        fc.score([{"mid": "m1", "type": bad, "source_span": "x"}], [])


def test_the_docstring_says_none_and_sensitive_skip_the_span_check():
    """Fable r1 F6: the docstring stated a rejection rule that NONE and SENSITIVE skip."""
    assert "NONE and SENSITIVE" in fc.__doc__


# ---------------------------------------------------------------- review round 2: all content words
# Owner ruling 2026-12-17 (Codex r2 F1, a repeat of Fable r1 F8): every non-stopword word of the
# value must appear in the quote, so a missing stopword can no longer let a value through.

def _rule(value, span):
    return {"type": "ruling", "subject": "s", "attribute": "a", "value": value,
            "source_span": span}


@pytest.mark.parametrize("value,span", [
    ("you 2020", "you the start"),          # Codex r2 F1, verbatim
    ("are 2020", "are the start"),          # Fable r2 F5
    ("you the start 2020", "you the start"),
    ("Senior Analyst", "was Analyst"),      # one word supported, one invented
])
def test_every_content_word_of_the_value_must_be_quoted(value, span):
    assert fc.check_record(_rule(value, span), f"It began {span}.") == "value_not_in_span"


@pytest.mark.parametrize("value,span", [
    ("you the start", "you the start"),
    ("the Analyst", "was Analyst"),         # a stopword in the value need not be quoted
    ("ANALYST", "was Analyst"),             # case is ignored
])
def test_a_value_whose_content_words_are_all_quoted_is_kept(value, span):
    assert fc.check_record(_rule(value, span), f"It began {span}.") is None


@pytest.mark.parametrize("value,span,why", [
    ("$200,000", "$150k", "value_not_in_span"),          # Fable r2 F2, verbatim
    ("$5", "$50 a month", "value_not_in_span"),
    ("$", "$150k", "value_has_no_content_word"),
    # Fable r3 F1: a comma or point split one number into digit groups that matched another
    ("$10", "$10,000", "value_not_in_span"),
    ("$150,000", "$150,000,000", "value_not_in_span"),
    ("$1,500", "$1,500,000", "value_not_in_span"),
    ("$200,000", "$200 for 1,000 units", "value_not_in_span"),
    ("20%", "20 people", "value_not_in_span"),
    ("$150", "$150k", "value_not_in_span"),
    ("1.5", "1.55 years", "value_not_in_span"),
])
def test_a_figure_is_supported_only_by_the_same_figure(value, span, why):
    assert fc.check_record(_rule(value, span), f"Pay is {span}.") == why


@pytest.mark.parametrize("value,span", [
    ("$150,000", "$150,000 base"), ("150k", "$150k a year"), ("20%", "about 20%."),
    ("1.5 years", "for 1.5 years."), ("2019-2023", "from 2019-2023"),
])
def test_a_quoted_figure_is_kept(value, span):
    assert fc.check_record(_rule(value, span), f"Pay is {span}") is None


@pytest.mark.parametrize("value", ["the", "of the", "$", "--", "...", "it is"])
def test_a_value_with_no_content_word_is_rejected(value):
    """Decision: a value of only stopwords or punctuation states nothing the quote can be
    checked against, so it is rejected and counted under its own reason."""
    rec = _rule(value, "the start")
    assert fc.check_record(rec, "It began the start.") == "value_has_no_content_word"
    _, counts = fc.candidates_from([_result(MSG["mid"], json.dumps([_rule(value, "Analyst")]))],
                                   {MSG["mid"]: MSG})
    assert counts == {"rejected_value_has_no_content_word": 1}


@pytest.mark.parametrize("neg", ["not", "no"])
def test_a_negation_in_the_value_must_be_quoted(neg):
    """A negation reverses a fact, so it cannot be excused as a function word."""
    assert fc.check_record(_rule(f"{neg} remote", "fully remote"),
                           "It is fully remote.") == "value_not_in_span"
    assert fc.check_record(_rule(f"{neg} remote", f"{neg} remote"),
                           f"It is {neg} remote.") is None


def test_the_prompt_tells_the_model_the_value_is_copied_from_the_quote():
    """Owner ruling 2026-12-17 and Fable r2 F4: the model is judged by this rule, so it is
    told it."""
    text = " ".join(fc.INSTRUCTIONS.split())
    assert "every word of value" in text and "must appear in source_span" in text
    assert "do not paraphrase" in text


def test_a_none_record_is_written_blank():
    """Fable r2 F6: NONE skipped the field-type check, then its raw fields were written."""
    reply = json.dumps([{"type": "NONE", "value": {"x": 1}, "source_span": 5}])
    cands, _ = fc.candidates_from([_result(MSG["mid"], reply)], {MSG["mid"]: MSG})
    assert [{k: c[k] for k in fc.FIELDS} for c in cands] == [
        {"type": "NONE", **{k: "" for k in fc.FIELDS if k != "type"}}]


@pytest.mark.parametrize("content", [
    [{"type": "text", "text": None}], [{"type": "text", "text": 7}], "not a list", 7,
])
def test_a_malformed_reply_body_is_counted_not_fatal(content):
    """Codex r3 F1: a null text block raised TypeError and aborted the whole parse."""
    res = {"custom_id": fc.custom_id(MSG["mid"]), "result": {"type": "succeeded",
           "message": {"content": content}}}
    assert fc.candidates_from([res], {MSG["mid"]: MSG}) == ([], {"unparseable_reply": 1})


def test_the_docstring_says_the_check_is_word_containment_not_order():
    """Fable r3 F2: the span may hold the value's words in another order, or a negation the
    value drops, and nothing said so. Documented; a stricter check is an owner decision."""
    doc = " ".join(fc.__doc__.split())
    assert "not their order" in doc and "negation in the quote" in doc
