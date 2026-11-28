"""ask_capture: every chat-box question and Nick's answer become one sealed row (S16, 11-29).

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
                                   "Keep it lean", "Keep (recommended by S5, see notes)"])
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


def test_key_is_content_based_so_hook_and_backfill_agree():
    p = payload([q("P?", ["a", "b"])], {"P?": "a"})
    hook_row = ac.rows_from(p, source="hook")[0]
    p2 = dict(p, tool_use_id=None)
    back_row = ac.rows_from(p2, source="backfill")[0]
    assert hook_row["key"] == back_row["key"]
    other = ac.rows_from(payload([q("P?", ["a", "b"])], {"P?": "b"}), source="hook")[0]
    assert other["key"] != hook_row["key"]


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
    ac.capture(led, ac.rows_from(payload(qs, ans, session="s9"), source="hook"))
    assert ac.backfill(tdir, led)["added"] == 0


def test_backfill_skips_a_tool_use_with_no_result(tmp_path):
    tdir = tmp_path / "proj"
    tdir.mkdir()
    lines = transcript_lines([q("P?", ["a", "b"])], {"P?": "a"})
    (tdir / "s9.jsonl").write_text(lines[0] + "\n")
    assert ac.backfill(tdir, tmp_path / "asks.jsonl") == {"files": 1, "asks": 0, "added": 0}
