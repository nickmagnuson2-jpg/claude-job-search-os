"""ask_capture: every chat-box question and the owner's answer become one sealed row (S16, 11-29).

Shapes come from the real transcript record of AskUserQuestion results (toolUseResult:
questions[].options[].label, answers keyed by question text, annotations), with placeholder text.
Every ledger in these tests is a tmp path; nothing here touches data/run-manifest/.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import ask_capture as ac  # noqa: E402
import decision_write as dw  # noqa: E402

HOOK = ROOT / "tools" / "ask_capture.py"


def q(text, labels, header="H", multi=False):
    return {"question": text, "header": header, "multiSelect": multi,
            "options": [{"label": l, "description": "d"} for l in labels]}


def payload(questions, answers, session="s1", tool_use_id="toolu_1", tool="AskUserQuestion"):
    return {"session_id": session, "tool_use_id": tool_use_id, "tool_name": tool,
            "tool_input": {"questions": questions},
            "tool_response": {"questions": questions, "answers": answers, "annotations": {}}}


# ---------------------------------------------------------------- parsing one answer
def test_agree_with_the_recommended_option():
    rows = ac.rows_from(payload([q("Pick one?", ["Keep it (Recommended)", "Drop it"])],
                                {"Pick one?": "Keep it (Recommended)"}), source="hook")
    assert len(rows) == 1
    r = rows[0]
    assert r["shown_lean"] == "Keep it (Recommended)"
    assert r["picks"] == ["Keep it (Recommended)"]
    assert r["outcome"] == "agree"


def test_another_option_is_an_overturn():
    rows = ac.rows_from(payload([q("Pick one?", ["Keep it (Recommended)", "Drop it"])],
                                {"Pick one?": "Drop it"}), source="hook")
    assert rows[0]["outcome"] == "overturn"
    assert rows[0]["picks"] == ["Drop it"]


def test_no_recommendation_is_unscored_but_kept():
    rows = ac.rows_from(payload([q("Pick one?", ["pass", "block"])], {"Pick one?": "block"}),
                        source="hook")
    assert rows[0]["shown_lean"] is None
    assert rows[0]["outcome"] == "unscored"
    assert rows[0]["picks"] == ["block"]


def test_free_text_is_kept_verbatim_and_never_scored_as_agree():
    text = "neither, codify one reading and retire the other"
    rows = ac.rows_from(payload([q("Which?", ["A (Recommended)", "B"])], {"Which?": text}),
                        source="hook")
    assert rows[0]["answer"] == text
    assert rows[0]["picks"] == []
    assert rows[0]["outcome"] == "free-text"


def test_multi_select_with_the_lean_plus_more_is_an_extension():
    labels = ["Fix writer bugs (Recommended)", "Fix the template, both files", "Kill survivors"]
    rows = ac.rows_from(payload([q("Which?", labels, multi=True)],
                                {"Which?": "Fix writer bugs (Recommended), Fix the template, both files"}),
                        source="hook")
    assert rows[0]["picks"] == ["Fix writer bugs (Recommended)", "Fix the template, both files"]
    assert rows[0]["outcome"] == "extend"


def test_multi_select_without_the_lean_is_an_overturn():
    labels = ["A (Recommended)", "B", "C"]
    rows = ac.rows_from(payload([q("Which?", labels, multi=True)], {"Which?": "B, C"}), source="hook")
    assert rows[0]["picks"] == ["B", "C"]
    assert rows[0]["outcome"] == "overturn"


def test_multi_select_lean_alone_is_agree():
    labels = ["A (Recommended)", "B"]
    rows = ac.rows_from(payload([q("Which?", labels, multi=True)], {"Which?": "A (Recommended)"}),
                        source="hook")
    assert rows[0]["outcome"] == "agree"


def test_recommended_label_is_matched_case_insensitively():
    rows = ac.rows_from(payload([q("P?", ["x", "y (recommended)"])], {"P?": "x"}), source="hook")
    assert rows[0]["shown_lean"] == "y (recommended)"
    assert rows[0]["outcome"] == "overturn"


@pytest.mark.parametrize("label", ["Update it (queue lean)", "Keep (lean)", "Keep (org lean)",
                                   "Keep (Recommended)"])
def test_every_lean_marker_seen_in_real_labels_counts_as_shown(label):
    """Real labels since 11-16 carry three markers: (Recommended) 153, (queue lean) 15,
    (lean) 4. Reading only the first stamped Q23 and Q24's first asks blind (S16, 11-28)."""
    rows = ac.rows_from(payload([q("P?", [label, "Other"])], {"P?": "Other"}), source="hook")
    assert rows[0]["shown_lean"] == label and rows[0]["outcome"] == "overturn"


@pytest.mark.parametrize("label", ["Approve the recommendations", "Lean on the team",
                                   "Keep it lean", "Keep (recommended by S5, see notes)",
                                   "Drop it (not recommended)", "Drop it (no lean)",
                                   "Drop it (Not Recommended)", "Keep (non-lean)"])
def test_words_that_are_not_a_lean_marker_do_not_count(label):
    rows = ac.rows_from(payload([q("P?", [label, "Other"])], {"P?": "Other"}), source="hook")
    assert rows[0]["shown_lean"] is None


def test_unanswered_question_is_recorded_as_no_answer():
    rows = ac.rows_from(payload([q("P?", ["A (Recommended)", "B"])], {}), source="hook")
    assert rows[0]["answer"] is None
    assert rows[0]["outcome"] == "no-answer"


def test_q_ids_named_in_question_or_header_are_recorded():
    rows = ac.rows_from(payload([q("Q51: profile or config? (see Q23)", ["profile", "config"],
                                   header="Q51")], {"Q51: profile or config? (see Q23)": "profile"}),
                        source="hook")
    assert rows[0]["qids"] == ["Q23", "Q51"]


def test_options_keep_displayed_order_and_each_row_is_sealed():
    rows = ac.rows_from(payload([q("P?", ["b", "a (Recommended)"]), q("R?", ["x", "y"])],
                                {"P?": "b", "R?": "y"}), source="hook")
    assert [r["index"] for r in rows] == [0, 1]
    assert rows[0]["options"] == ["b", "a (Recommended)"]
    for r in rows:
        assert r["record_hash"] == dw.record_hash(r)
        assert r["type"] == "ask" and r["source"] == "hook"


def test_hook_and_backfill_of_one_call_share_a_key():
    p = payload([q("P?", ["a", "b"])], {"P?": "a"})
    assert ac.rows_from(p, source="hook")[0]["key"] == ac.rows_from(p, source="backfill")[0]["key"]


def test_a_reask_is_a_new_row_even_with_the_same_answer(tmp_path):
    """Grok r1 F1 (P0): the key was (session, question, answer), so an options-only re-ask with
    the same answer collapsed with the first shown ask, and the hook writing the later one first
    left only the bare row. Each call is its own row; written in either order, both stay."""
    first = ac.rows_from(payload([q("Q1: which?", ["a (Recommended)", "b"])], {"Q1: which?": "b"},
                                 tool_use_id="toolu_A"), source="backfill")
    later = ac.rows_from(payload([q("Q1: which?", ["a", "b"])], {"Q1: which?": "b"},
                                 tool_use_id="toolu_B"), source="hook")
    led = tmp_path / "asks.jsonl"
    assert ac.capture(led, later) == 1 and ac.capture(led, first) == 1
    shown = sorted(json.loads(x)["shown_lean"] or "" for x in led.read_text().splitlines())
    assert shown == ["", "a (Recommended)"]


def test_without_a_tool_use_id_the_key_includes_the_options():
    a = ac.rows_from(dict(payload([q("P?", ["a (Recommended)", "b"])], {"P?": "b"}), tool_use_id=None),
                     source="hook")[0]
    b = ac.rows_from(dict(payload([q("P?", ["a", "b"])], {"P?": "b"}), tool_use_id=None),
                     source="hook")[0]
    assert a["key"] != b["key"]


def test_two_questions_with_the_same_text_in_one_call_are_two_rows():
    rows = ac.rows_from(payload([q("P?", ["a", "b"]), q("P?", ["a", "b"])], {"P?": "a"}), source="hook")
    assert len({r["key"] for r in rows}) == 2


def test_another_tool_yields_no_rows():
    assert ac.rows_from(payload([q("P?", ["a", "b"])], {"P?": "a"}, tool="Bash"), source="hook") == []


def test_hook_response_without_an_answers_map_writes_nothing():
    """The PostToolUse tool_response shape for AskUserQuestion is undocumented (Step 0). With no
    answers map the hook writes no row, so the nightly backfill (shape confirmed) records it and
    no no-answer row shadows the real answer under a different key."""
    p = payload([q("P?", ["a", "b"])], {})
    for resp in ("Your questions have been answered", None, {"questions": []}):
        p["tool_response"] = resp
        assert ac.rows_from(p, source="hook") == []


# ---------------------------------------------------------------- writing
def test_capture_appends_once_per_key(tmp_path):
    led = tmp_path / "asks.jsonl"
    p = payload([q("P?", ["a (Recommended)", "b"])], {"P?": "b"})
    assert ac.capture(led, ac.rows_from(p, source="hook")) == 1
    assert ac.capture(led, ac.rows_from(p, source="backfill")) == 0
    lines = led.read_text().splitlines()
    assert len(lines) == 1 and json.loads(lines[0])["outcome"] == "overturn"


def test_report_counts_by_outcome(tmp_path):
    led = tmp_path / "asks.jsonl"
    ac.capture(led, ac.rows_from(payload([q("P?", ["a (Recommended)", "b"])], {"P?": "b"}), source="hook"))
    ac.capture(led, ac.rows_from(payload([q("R?", ["a (Recommended)", "b"])], {"R?": "a (Recommended)"},
                                         session="s2"), source="hook"))
    rep = ac.report(led)
    assert rep["rows"] == 2
    assert rep["outcomes"] == {"agree": 1, "overturn": 1}
    assert rep["edited"] == 0


def test_report_flags_an_edited_row(tmp_path):
    led = tmp_path / "asks.jsonl"
    ac.capture(led, ac.rows_from(payload([q("P?", ["a (Recommended)", "b"])], {"P?": "b"}), source="hook"))
    row = json.loads(led.read_text())
    row["outcome"] = "agree"
    led.write_text(json.dumps(row) + "\n")
    assert ac.report(led)["edited"] == 1


# ---------------------------------------------------------------- the hook process
def run_hook(stdin: str, ledger: Path):
    env = {**os.environ, "ASK_CAPTURE_LEDGER": str(ledger), "PYTHONPATH": str(HOOK.parent)}
    return subprocess.run([sys.executable, str(HOOK), "hook"], input=stdin, text=True,
                          capture_output=True, env=env, timeout=20)


def test_hook_writes_the_row_and_exits_zero(tmp_path):
    led = tmp_path / "asks.jsonl"
    r = run_hook(json.dumps(payload([q("P?", ["a (Recommended)", "b"])], {"P?": "b"})), led)
    assert r.returncode == 0
    assert json.loads(led.read_text())["outcome"] == "overturn"


def test_hook_never_blocks_on_garbage(tmp_path):
    led = tmp_path / "asks.jsonl"
    for bad in ("", "not json", "[]"):
        r = run_hook(bad, led)
        assert r.returncode == 0
    assert not led.exists()


def test_hook_never_blocks_when_the_ledger_cannot_be_written(tmp_path):
    led = tmp_path / "a_file" / "asks.jsonl"
    (tmp_path / "a_file").write_text("x")          # parent is a file: the write must fail
    r = run_hook(json.dumps(payload([q("P?", ["a", "b"])], {"P?": "a"})), led)
    assert r.returncode == 0
    assert "ask_capture" in r.stderr


def test_hook_ignores_other_tools(tmp_path):
    led = tmp_path / "asks.jsonl"
    r = run_hook(json.dumps(payload([q("P?", ["a", "b"])], {"P?": "a"}, tool="Bash")), led)
    assert r.returncode == 0 and not led.exists()


def test_default_ledger_is_the_main_checkouts_run_manifest(monkeypatch):
    monkeypatch.delenv("ASK_CAPTURE_LEDGER", raising=False)
    led = ac.ledger_path(ROOT)
    assert led.as_posix().endswith("data/run-manifest/asks.jsonl")
    assert (led.parents[2] / ".git").is_dir()       # the MAIN checkout, never a worktree copy


# ---------------------------------------------------------------- backfill from transcripts
def transcript_lines(questions, answers, tool_use_id="toolu_9", session="s9", ts="2026-11-28T14:13:00.000Z"):
    use = {"type": "assistant", "timestamp": ts, "sessionId": session,
           "message": {"content": [{"type": "tool_use", "id": tool_use_id, "name": "AskUserQuestion",
                                    "input": {"questions": questions}}]}}
    res = {"type": "user", "timestamp": ts, "sessionId": session,
           "message": {"content": [{"type": "tool_result", "tool_use_id": tool_use_id,
                                    "content": "Your questions have been answered"}]},
           "toolUseResult": {"questions": questions, "answers": answers, "annotations": {}}}
    return [json.dumps(use), json.dumps(res)]


def test_backfill_reads_a_copy_of_transcripts(tmp_path):
    tdir = tmp_path / "proj"
    tdir.mkdir()
    lines = transcript_lines([q("P?", ["a (Recommended)", "b"])], {"P?": "b"})
    (tdir / "s9.jsonl").write_text("\n".join(["not json", *lines]) + "\n")
    led = tmp_path / "asks.jsonl"
    out = ac.backfill(tdir, led)
    assert out == {"files": 1, "asks": 1, "added": 1}
    row = json.loads(led.read_text())
    assert row["source"] == "backfill" and row["outcome"] == "overturn"
    assert row["at"] == "2026-11-28T14:13:00.000Z" and row["session_id"] == "s9"
    assert ac.backfill(tdir, led)["added"] == 0          # idempotent


def test_backfill_and_hook_do_not_double_count(tmp_path):
    tdir = tmp_path / "proj"
    tdir.mkdir()
    qs, ans = [q("P?", ["a (Recommended)", "b"])], {"P?": "b"}
    (tdir / "s9.jsonl").write_text("\n".join(transcript_lines(qs, ans)) + "\n")
    led = tmp_path / "asks.jsonl"
    ac.capture(led, ac.rows_from(payload(qs, ans, session="s9", tool_use_id="toolu_9"), source="hook"))
    assert ac.backfill(tdir, led)["added"] == 0         # the same call (toolu_9) in both


def test_backfill_skips_a_tool_use_with_no_result(tmp_path):
    tdir = tmp_path / "proj"
    tdir.mkdir()
    lines = transcript_lines([q("P?", ["a", "b"])], {"P?": "a"})
    (tdir / "s9.jsonl").write_text(lines[0] + "\n")
    assert ac.backfill(tdir, tmp_path / "asks.jsonl") == {"files": 1, "asks": 0, "added": 0}


# ---------------------------------------------------------------- predicted mutation survivors
def test_questions_come_from_the_response_when_the_input_has_none():
    p = payload([q("P?", ["a (Recommended)", "b"])], {"P?": "b"})
    p["tool_input"] = {}
    rows = ac.rows_from(p, source="backfill")
    assert len(rows) == 1 and rows[0]["outcome"] == "overturn"


def test_row_fields_carry_the_payload():
    rows = ac.rows_from(payload([q("P?", ["a", "b"], header="Hd", multi=True)], {"P?": "a"},
                                tool_use_id="toolu_7"), source="hook", at="2026-01-01T00:00:00")
    r = rows[0]
    assert r["multi"] is True and r["header"] == "Hd" and r["tool_use_id"] == "toolu_7"
    assert r["at"] == "2026-01-01T00:00:00" and r["session_id"] == "s1"
    assert ac.rows_from(payload([q("P?", ["a", "b"])], {"P?": "a"}), source="hook")[0]["multi"] is False


def test_q_ids_sort_by_number_not_text():
    rows = ac.rows_from(payload([q("Q10 then Q9?", ["a", "b"])], {"Q10 then Q9?": "a"}), source="hook")
    assert rows[0]["qids"] == ["Q9", "Q10"]


def test_two_identical_rows_in_one_batch_are_written_once(tmp_path):
    led = tmp_path / "asks.jsonl"
    row = ac.rows_from(payload([q("P?", ["a", "b"])], {"P?": "a"}), source="hook")[0]
    assert ac.capture(led, [row, dict(row)]) == 1
    assert len(led.read_text().splitlines()) == 1


def test_capturing_nothing_touches_nothing(tmp_path):
    assert ac.capture(tmp_path / "asks.jsonl", []) == 0
    assert list(tmp_path.iterdir()) == []


def test_split_picks_rejects_a_partial_label():
    assert ac.split_picks("a, zzz", ["a", "b"]) == []
    assert ac.split_picks("b", ["a", "b"]) == ["b"]
    assert ac.split_picks("a, b", ["a", "b", "a, b"]) == ["a, b"]       # longest label wins


def test_backfill_skips_malformed_shapes(tmp_path):
    tdir = tmp_path / "proj"
    tdir.mkdir()
    good = transcript_lines([q("P?", ["a (Recommended)", "b"])], {"P?": "b"})
    other_result = json.dumps({"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "toolu_other", "content": "x"}]},
        "toolUseResult": {"answers": {"P?": "a"}}})
    string_result = json.dumps({"type": "user", "sessionId": "s9", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "toolu_9", "content": "x"}]}, "toolUseResult": "Error"})
    noise = ["[]", json.dumps({"message": {"content": "plain text"}}),
             json.dumps({"message": {"content": ["a string block"]}}), other_result]
    (tdir / "s9.jsonl").write_text("\n".join([*noise, good[0], string_result, good[1]]) + "\n")
    out = ac.backfill(tdir, tmp_path / "asks.jsonl")
    assert out == {"files": 1, "asks": 1, "added": 1}


def test_backfill_reads_session_id_from_either_field(tmp_path):
    tdir = tmp_path / "proj"
    tdir.mkdir()
    use, res = transcript_lines([q("P?", ["a", "b"])], {"P?": "a"})
    r = json.loads(res)
    r["session_id"] = r.pop("sessionId")
    (tdir / "s.jsonl").write_text(use + "\n" + json.dumps(r) + "\n")
    led = tmp_path / "asks.jsonl"
    ac.backfill(tdir, led)
    assert json.loads(led.read_text())["session_id"] == "s9"


def test_report_counts_unreadable_lines(tmp_path):
    led = tmp_path / "asks.jsonl"
    led.write_text("not json\n")
    rep = ac.report(led)
    assert rep["rows"] == 0 and len(rep["problems"]) == 1


def test_hook_is_silent_on_garbage_and_on_a_payload_without_answers(tmp_path):
    led = tmp_path / "asks.jsonl"
    for bad in ("", "not json", "[]"):
        assert run_hook(bad, led).stderr == ""
    p = payload([q("P?", ["a", "b"])], {})
    p["tool_response"] = "Your questions have been answered"
    p["cwd"] = str(tmp_path)                               # not a checkout: ledger_path would fail
    env = {k: v for k, v in os.environ.items() if k != "ASK_CAPTURE_LEDGER"}
    env["PYTHONPATH"] = str(HOOK.parent)
    r = subprocess.run([sys.executable, str(HOOK), "hook"], input=json.dumps(p), text=True,
                       capture_output=True, env=env, timeout=20)
    assert r.returncode == 0 and r.stderr == ""


def test_cli_backfill_and_report(tmp_path):
    tdir = tmp_path / "proj"
    tdir.mkdir()
    (tdir / "s9.jsonl").write_text("\n".join(transcript_lines([q("P?", ["a (Recommended)", "b"])],
                                                              {"P?": "b"})) + "\n")
    led = tmp_path / "asks.jsonl"
    env = {**os.environ, "PYTHONPATH": str(HOOK.parent)}
    r = subprocess.run([sys.executable, str(HOOK), "backfill", "--transcripts", str(tdir),
                        "--ledger", str(led)], text=True, capture_output=True, env=env, timeout=20)
    assert r.returncode == 0 and json.loads(r.stdout)["added"] == 1
    r = subprocess.run([sys.executable, str(HOOK), "report", "--ledger", str(led)], text=True,
                       capture_output=True, env=env, timeout=20)
    assert json.loads(r.stdout)["outcomes"] == {"overturn": 1}


def test_backfill_reads_several_transcript_folders(tmp_path):
    """Worktree sessions write their transcripts under another project folder (Fable r1 F4)."""
    dirs = []
    for n, (qt, tid) in enumerate((("P?", "toolu_1"), ("R?", "toolu_2"))):
        d = tmp_path / f"proj{n}"
        d.mkdir()
        (d / "s.jsonl").write_text("\n".join(transcript_lines([q(qt, ["a", "b"])], {qt: "a"},
                                                               tool_use_id=tid)) + "\n")
        dirs.append(d)
    led = tmp_path / "asks.jsonl"
    assert ac.backfill(dirs, led) == {"files": 2, "asks": 2, "added": 2}
    env = {**os.environ, "PYTHONPATH": str(HOOK.parent)}
    led2 = tmp_path / "asks2.jsonl"
    r = subprocess.run([sys.executable, str(HOOK), "backfill", "--transcripts", *map(str, dirs),
                        "--ledger", str(led2)], text=True, capture_output=True, env=env, timeout=20)
    assert r.returncode == 0 and json.loads(r.stdout)["added"] == 2


def test_without_a_tool_use_id_the_key_includes_the_question_index():
    rows = ac.rows_from(dict(payload([q("P?", ["a", "b"]), q("P?", ["a", "b"])], {"P?": "a"}),
                             tool_use_id=None), source="hook")
    assert len({r["key"] for r in rows}) == 2


def test_with_a_tool_use_id_the_key_ignores_answer_text():
    a = ac.rows_from(payload([q("P?", ["a", "b"])], {"P?": "a"}, tool_use_id="t1"), source="hook")[0]
    b = ac.rows_from(payload([q("P?", ["a", "b"])], {"P?": "b"}, tool_use_id="t1"), source="hook")[0]
    c = ac.rows_from(payload([q("P?", ["a", "b"])], {"P?": "a"}, tool_use_id="t2"), source="hook")[0]
    assert a["key"] == b["key"] and a["key"] != c["key"]


# ---------------------------------------------------------------- survivors of the 37596a07 mutation run
def test_imports_as_a_package_from_the_repo_root_with_no_path_help():
    """L41 sys.path.insert survived: run as a script Python adds tools/ itself; a package import
    (tools.ask_capture from the repo root) needs the line to find decision_write."""
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    r = subprocess.run([sys.executable, "-c", "import tools.ask_capture as m; print(m.TOOL)"],
                       cwd=str(ROOT), env=env, text=True, capture_output=True, timeout=20)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "AskUserQuestion"


def test_backfill_skips_lines_whose_content_is_missing_or_not_a_list(tmp_path):
    tdir = tmp_path / "proj"
    tdir.mkdir()
    good = transcript_lines([q("P?", ["a", "b"])], {"P?": "a"})
    noise = [json.dumps({"message": {}}), json.dumps({"message": {"content": 5}}),
             json.dumps({"type": "user"})]
    (tdir / "s.jsonl").write_text("\n".join([*noise, *good]) + "\n")
    assert ac.backfill(tdir, tmp_path / "asks.jsonl") == {"files": 1, "asks": 1, "added": 1}


def _fake_payload(monkeypatch, **kw):
    import hook_runtime
    monkeypatch.setattr(hook_runtime, "read_payload", lambda: hook_runtime.Payload(**kw))


def test_hook_returns_zero_and_stays_silent_on_an_unread_payload(monkeypatch, capsys):
    _fake_payload(monkeypatch, ok=False, error="empty stdin")
    assert ac.hook() == 0
    assert capsys.readouterr().err == ""


def test_hook_returns_zero_on_another_tool(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("ASK_CAPTURE_LEDGER", str(tmp_path / "asks.jsonl"))
    _fake_payload(monkeypatch, ok=True, data={"tool_name": "Bash", "tool_input": {}})
    assert ac.hook() == 0
    assert capsys.readouterr().err == "" and not (tmp_path / "asks.jsonl").exists()


def test_hook_records_in_process(monkeypatch, tmp_path):
    led = tmp_path / "asks.jsonl"
    monkeypatch.setenv("ASK_CAPTURE_LEDGER", str(led))
    _fake_payload(monkeypatch, ok=True, data=payload([q("P?", ["a (Recommended)", "b"])], {"P?": "b"}))
    assert ac.hook() == 0
    assert json.loads(led.read_text())["outcome"] == "overturn"


def test_main_returns_zero_for_report_and_hook(tmp_path, monkeypatch, capsys):
    led = tmp_path / "asks.jsonl"
    assert ac.main(["report", "--ledger", str(led)]) == 0
    assert json.loads(capsys.readouterr().out)["rows"] == 0
    _fake_payload(monkeypatch, ok=False, error="empty stdin")
    assert ac.main(["hook"]) == 0


# ---------------------------------------------------------------- default transcript folders (S6, 11-29b)
# /checkout runs the backfill nightly. Naming the folders in the public skill would print one
# machine's home path; with no --transcripts, backfill resolves them itself.

def _session_folder(cfg, name, cwd):
    d = cfg / "projects" / name
    d.mkdir(parents=True)
    (d / "t.jsonl").write_text(json.dumps({"type": "x"}) + "\n" + json.dumps({"cwd": str(cwd)}) + "\n",
                               encoding="utf-8")
    return d


def test_backfill_with_no_folders_reads_only_this_repos_folders(tmp_path, monkeypatch):
    """Fable r1 F4 (P1): a '*claude-worktrees*' glob matched every repository's worktree session
    folders, so another repo's chat-box answers would be sealed into this queue's ledger."""
    import subprocess as sp
    cfg = tmp_path / "cfg"
    root = tmp_path / "repo"
    root.mkdir()
    sp.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    sp.run(["git", "-C", str(root), "commit", "-q", "--allow-empty", "-m", "x"], check=True,
           env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x",
                "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@x"})
    sp.run(["git", "-C", str(root), "branch", "gone-branch"], check=True)
    wt = tmp_path / "wts" / "live-wt"
    sp.run(["git", "-C", str(root), "worktree", "add", "-q", "-b", "live-wt", str(wt)], check=True)
    other = tmp_path / "other"
    (other / ".git").mkdir(parents=True)
    main_dir = cfg / "projects" / str(root).replace("/", "-")
    main_dir.mkdir(parents=True)
    ours_live = _session_folder(cfg, "-x-claude-worktrees-live-wt", wt)
    ours_gone = _session_folder(cfg, "-x-claude-worktrees-gone-branch", tmp_path / "wts" / "gone-branch")
    ours_inside = _session_folder(cfg, "-x-claude-worktrees-agent-1", root / ".claude" / "worktrees" / "agent-1")
    foreign = _session_folder(cfg, "-y-claude-worktrees-feature", other)
    foreign_gone = _session_folder(cfg, "-y-claude-worktrees-nope", tmp_path / "wts" / "not-a-branch")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(cfg))
    got = ac.default_transcript_dirs(root)
    assert main_dir in got and ours_live in got and ours_gone in got and ours_inside in got
    assert foreign not in got and foreign_gone not in got


def test_backfill_cli_runs_without_transcripts(tmp_path, monkeypatch):
    cfg = tmp_path / "cfg"
    (cfg / "projects").mkdir(parents=True)
    led = tmp_path / "asks.jsonl"
    env = dict(os.environ, CLAUDE_CONFIG_DIR=str(cfg), PYTHONIOENCODING="utf-8")
    p = subprocess.run([sys.executable, str(Path(ac.__file__)), "backfill", "--ledger", str(led)],
                       capture_output=True, text=True, env=env, timeout=60)
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout)["asks"] == 0


# ---------------------------------------------------------------- S6 mutation survivors (11-29)
def _fake_repo(base):
    root = base / "repo"
    (root / ".git").mkdir(parents=True)
    return root


def test_folder_cwds_skips_a_line_that_is_not_json(tmp_path):
    """Kills ask_capture.py:177 DROP_CONTINUE (a bad first line left `o` unbound)."""
    d = tmp_path / "f"
    d.mkdir()
    (d / "t.jsonl").write_text("not json\n" + json.dumps({"cwd": "/x/y"}) + "\n", encoding="utf-8")
    assert ac._folder_cwds(d) == {"/x/y"}


def test_branches_is_an_empty_set_when_git_cannot_run(monkeypatch, tmp_path):
    """Kills ask_capture.py:192 RETURN_NONE (None instead of an empty set)."""
    def boom(*a, **k):
        raise OSError("no git")
    monkeypatch.setattr(subprocess, "run", boom)
    assert ac._branches(tmp_path) == set()


def test_the_main_folder_is_listed_once_when_its_name_matches_the_worktree_glob(tmp_path, monkeypatch):
    """Kills ask_capture.py:210 IF_FALSE and :211 DROP_CONTINUE (main folder added twice)."""
    cfg = tmp_path / "cfg"
    root = _fake_repo(tmp_path / "x-claude-worktrees-y")
    main_dir = _session_folder(cfg, str(root).replace("/", "-"), root)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(cfg))
    assert ac.default_transcript_dirs(root) == [main_dir]


def test_a_live_worktree_not_named_for_a_branch_belongs(tmp_path, monkeypatch):
    """Kills ask_capture.py:214 IF_FALSE (a live worktree judged only by its folder name)."""
    cfg = tmp_path / "cfg"
    root = _fake_repo(tmp_path)
    (root / ".git" / "worktrees" / "wt1").mkdir(parents=True)
    wt = tmp_path / "wts" / "not-a-branch-name"
    wt.mkdir(parents=True)
    (wt / ".git").write_text(f"gitdir: {root}/.git/worktrees/wt1\n", encoding="utf-8")
    ours = _session_folder(cfg, "-x-claude-worktrees-not-a-branch-name", wt)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(cfg))
    assert ours in ac.default_transcript_dirs(root)


def test_local_branches_are_read_once_per_resolve(tmp_path, monkeypatch):
    """Kills ask_capture.py:218 IF_TRUE (one git call per gone worktree instead of one in all)."""
    cfg = tmp_path / "cfg"
    root = _fake_repo(tmp_path)
    _session_folder(cfg, "-x-claude-worktrees-gone-1", tmp_path / "wts" / "gone-1")
    _session_folder(cfg, "-x-claude-worktrees-gone-2", tmp_path / "wts" / "gone-2")
    calls = []
    monkeypatch.setattr(ac, "_branches", lambda main: calls.append(main) or {"gone-1", "gone-2"})
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(cfg))
    assert len(ac.default_transcript_dirs(root)) == 2
    assert len(calls) == 1
