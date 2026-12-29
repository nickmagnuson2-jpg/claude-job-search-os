"""Tests for tools/model_experiment.py, the Sonnet vs Opus paired-experiment harness.

Each test names the behavior it pins. The harness is a measurement instrument, so the
tests target the parts that could silently corrupt a result: the spend stop, the writer
guard (preregistration hash), blinding, the seeded order, the statistics and the task
picker's exclusions.
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import model_experiment as me  # noqa: E402


# ---------------------------------------------------------------- one definition

def test_prereg_constants_round_trip_to_module_constants():
    text = me.render_prereg(seed=7, base_sha="a" * 40)
    got = me.parse_prereg_constants(text)
    assert got == me.prereg_constants(seed=7, base_sha="a" * 40)
    assert got["spend_stop_usd"] == me.SPEND_STOP_USD == 700.0
    assert got["arm_cap_usd"] == me.ARM_CAP_USD == 12.0
    assert got["primary_metric"] == me.PRIMARY_METRIC
    assert got["spend_definition"] == me.SPEND_DEFINITION
    assert got["rubric"] == me.RUBRIC


def test_rubric_sums_to_ten():
    assert sum(c["max"] for c in me.RUBRIC) == 10


def test_prereg_quotes_the_rulings_verbatim():
    text = me.render_prereg(seed=1, base_sha="b" * 40)
    for ruling in me.RULINGS_VERBATIM:
        assert ruling in text


def test_real_preregistration_agrees_with_module_constants():
    """If the live preregistration exists, its constants block must equal the code's."""
    path = me.default_exp_dir() / me.PREREG_NAME
    if not path.exists():
        pytest.skip("no live preregistration yet")
    got = me.parse_prereg_constants(path.read_text(encoding="utf-8"))
    want = me.prereg_constants(seed=got["seed"], base_sha=got["base_sha"])
    assert got == want


# ---------------------------------------------------------------- writer guard

def _prereg(tmp_path: Path) -> me.Ledger:
    led = me.Ledger(tmp_path)
    led.write_prereg(seed=3, base_sha="c" * 40)
    return led


def test_append_refuses_without_preregistration(tmp_path):
    led = me.Ledger(tmp_path)
    with pytest.raises(me.HarnessRefusal, match="preregistration"):
        led.append("runs", {"type": "pair_start", "task_id": "t1", "kind": "control"})


def test_append_refuses_after_prereg_text_changes(tmp_path):
    led = _prereg(tmp_path)
    led.append("runs", {"type": "pair_start", "task_id": "t1", "kind": "control"})
    p = tmp_path / me.PREREG_NAME
    p.write_text(p.read_text(encoding="utf-8") + "\nedited after the fact\n", encoding="utf-8")
    with pytest.raises(me.HarnessRefusal, match="hash"):
        led.append("runs", {"type": "pair_start", "task_id": "t2", "kind": "control"})


def test_write_prereg_refuses_to_overwrite(tmp_path):
    led = _prereg(tmp_path)
    with pytest.raises(me.HarnessRefusal, match="exists"):
        led.write_prereg(seed=4, base_sha="d" * 40)


def test_appended_rows_carry_writer_schema_and_hash(tmp_path):
    led = _prereg(tmp_path)
    led.append("runs", {"type": "pair_start", "task_id": "t1", "kind": "control"})
    row = json.loads((tmp_path / "runs.jsonl").read_text().splitlines()[0])
    assert row["writer"] == me.WRITER
    assert row["schema"] == me.SCHEMA
    assert row["prereg_sha256"] == led.prereg_hash()
    assert me.validate_row(row, led.prereg_hash()) == []


@pytest.mark.parametrize("drop", ["writer", "schema", "prereg_sha256", "type"])
def test_validate_row_rejects_a_row_missing_a_guard_field(drop):
    row = {"writer": me.WRITER, "schema": me.SCHEMA, "prereg_sha256": "x", "type": "pair_start"}
    row.pop(drop)
    assert me.validate_row(row, "x")


def test_validate_row_rejects_a_foreign_writer_and_a_stale_hash():
    row = {"writer": "by-hand", "schema": me.SCHEMA, "prereg_sha256": "x", "type": "pair_start"}
    assert me.validate_row(row, "x")
    row["writer"] = me.WRITER
    assert me.validate_row(row, "y")


def test_live_ledgers_hold_only_harness_rows():
    """Every row in the live runs/scores ledgers was written by the harness."""
    d = me.default_exp_dir()
    prereg = d / me.PREREG_NAME
    if not prereg.exists():
        pytest.skip("no live preregistration yet")
    h = me.sha256_file(prereg)
    for name in ("runs.jsonl", "scores.jsonl"):
        f = d / name
        if not f.exists():
            continue
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            assert me.validate_row(json.loads(line), h) == [], f"{name}:{n}"


# ---------------------------------------------------------------- spend stop

def _arm(task, cost=None, killed=False):
    return {"type": "arm", "task_id": task, "cost_usd": cost, "killed": killed}


def test_killed_arm_counts_at_full_cap():
    rows = [{"type": "pair_start", "task_id": "t"}, _arm("t", 3.0), _arm("t", None, killed=True)]
    assert me.spend(rows)["spent"] == pytest.approx(3.0 + me.ARM_CAP_USD)


def test_arm_without_cost_counts_at_cap_even_if_not_marked_killed():
    rows = [{"type": "pair_start", "task_id": "t"}, _arm("t", None), _arm("t", 1.0)]
    assert me.spend(rows)["spent"] == pytest.approx(me.ARM_CAP_USD + 1.0)


def test_in_flight_pairs_reserve_full_pair_cap():
    rows = [{"type": "pair_start", "task_id": "a"}, _arm("a", 5.0),
            {"type": "pair_start", "task_id": "b"}]
    s = me.spend(rows)
    assert s["in_flight"] == ["a", "b"]
    assert s["reserved"] == pytest.approx(2 * me.PAIR_RESERVE_USD)


def test_can_start_at_exact_stop_but_not_a_cent_past_it():
    exact = me.SPEND_STOP_USD - me.PAIR_RESERVE_USD
    ok, _ = me.can_start_pair([_closed("z", exact)])
    assert ok
    ok, why = me.can_start_pair([_closed("z", exact + 0.01)])
    assert not ok and "700" in why


def test_can_start_counts_reservations_of_pairs_in_flight():
    rows = [_closed("z", me.SPEND_STOP_USD - 2 * me.PAIR_RESERVE_USD),
            {"type": "pair_start", "task_id": "open"}]
    ok, _ = me.can_start_pair(rows)
    assert ok  # spent 652 - 24 ... exactly at the stop
    rows[0] = _closed("z", me.SPEND_STOP_USD - 2 * me.PAIR_RESERVE_USD + 0.5)
    ok, _ = me.can_start_pair(rows)
    assert not ok


def _closed(task, total):
    return {"type": "_synthetic", "rows": None, "task_id": task, "cost": total}


@pytest.fixture(autouse=True)
def _expand_synthetic(monkeypatch):
    real = me.spend

    def expand(rows):
        out = []
        for r in rows:
            if r.get("type") == "_synthetic":
                out += [{"type": "pair_start", "task_id": r["task_id"]},
                        _arm(r["task_id"], r["cost"] / 2), _arm(r["task_id"], r["cost"] / 2)]
            else:
                out.append(r)
        return real(out)

    monkeypatch.setattr(me, "spend", expand)


# ---------------------------------------------------------------- order and argv

SEED_SONNET_FIRST = 0  # arm_order(0, 'task3') == ('sonnet', 'opus'), computed 2026-11-29


def test_arm_order_is_seeded_and_both_orders_occur():
    orders = {me.arm_order(11, f"task{i}") for i in range(40)}
    assert orders == {("sonnet", "opus"), ("opus", "sonnet")}
    # Pinned values, not a self-comparison (mutation run 1 flagged the old line as tautological).
    # The control's pin matches the live control run's recorded order (runs.jsonl, 16:13).
    assert me.arm_order(20261129, "control#fizzbuzz") == ("sonnet", "opus")
    assert me.arm_order(11, "task3") == ("opus", "sonnet")
    assert me.arm_order(SEED_SONNET_FIRST, "task3") == ("sonnet", "opus")


def test_arm_argv_carries_model_json_and_budget_cap():
    argv = me.arm_argv("sonnet", 12.0)
    assert argv[:2] == ["claude", "-p"]
    assert argv[argv.index("--model") + 1] == "sonnet"
    assert argv[argv.index("--output-format") + 1] == "json"
    assert argv[argv.index("--max-budget-usd") + 1] == "12.0"
    assert "--dangerously-skip-permissions" not in argv


def test_arm_argv_passes_each_allowed_tool_as_its_own_argument():
    """F2 (Fable r1): one joined string splits on spaces inside a Bash(...) rule."""
    argv = me.arm_argv("opus", 3.0)
    i = argv.index("--allowedTools")
    assert argv[i + 1:i + 1 + len(me.ARM_TOOLS)] == list(me.ARM_TOOLS)
    assert "Bash(PYTHONIOENCODING=utf-8 python3:*)" in argv


def test_claude_scorer_gets_no_tools(tmp_path):
    """F1 (Fable r1): a scorer with Read could open runs.jsonl and unblind itself."""
    argv = me.scorer_argv("fable", tmp_path)
    assert argv[argv.index("--settings") + 1] == '{"promptCacheTtl": "5m"}'
    assert argv[argv.index("--tools") + 1] == ""
    assert argv[argv.index("--model") + 1].startswith("claude-fable")


def test_arm_shell_runs_in_launch_swarm_clean_env(tmp_path):
    import launch_swarm
    line = me.arm_shell(tmp_path, "opus", 3.0)
    assert line.startswith(launch_swarm.CLEAN_ENV)
    assert "--model opus" in line


def test_parse_claude_json_reads_total_cost():
    out = json.dumps({"type": "result", "is_error": False, "total_cost_usd": 1.2345,
                      "session_id": "s", "num_turns": 4})
    got = me.parse_claude_json(out)
    assert got["cost_usd"] == pytest.approx(1.2345)
    assert got["is_error"] is False


def test_parse_claude_json_on_garbage_reports_no_cost():
    got = me.parse_claude_json("not json at all")
    assert got["cost_usd"] is None and got["is_error"] is True


# ---------------------------------------------------------------- blinding

def test_blind_strips_model_identity_paths_and_times():
    diff = (
        "+++ b/tools/x.py\n"
        "+# written by Claude Sonnet 5.5 at 2026-11-29T15:34:22Z\n"
        "+Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>\n"
        "+path = '/Users/someone/Library/Caches/claude-worktrees/exp-1129/t1-opus/tools'\n"
        "+model = 'claude-sonnet-5-5'  # fable haiku\n"
        "+def add(a, b):\n"
        "+    return a + b\n"
    )
    out = me.blind(diff)
    low = out.lower()
    for leak in ("sonnet", "opus", "fable", "haiku", "co-authored-by", "exp-1129",
                 "2026-11-29t15:34", "t1-opus"):
        assert leak not in low, leak
    assert "+def add(a, b):" in out and "+    return a + b" in out


def test_blind_leaves_ordinary_code_unchanged():
    diff = "+def f(x):\n+    return x * 2\n"
    assert me.blind(diff) == diff


# ---------------------------------------------------------------- scorer parsing

def test_parse_score_takes_last_json_object():
    text = 'thinking {"score": 2}\nfinal:\n{"score": 7.5, "guess": "opus", "reason": "ok"}'
    got = me.parse_score(text)
    assert got == {"score": 7.5, "guess": "opus", "reason": "ok"}


@pytest.mark.parametrize("bad", ['{"score": 11, "guess": "opus"}', '{"score": -1, "guess": "x"}',
                                 'no json here', '{"guess": "opus"}'])
def test_parse_score_rejects_out_of_range_or_missing(bad):
    assert me.parse_score(bad) is None


def test_parse_score_normalizes_unknown_guess_to_unsure():
    assert me.parse_score('{"score": 5, "guess": "gpt"}')["guess"] == "unsure"


def test_scorer_prompt_holds_rubric_task_and_diff_but_no_arm_name():
    task = {"task_id": "t", "action": "Fix the widget parser", "done_when": "parser test passes"}
    p = me.scorer_prompt(task, "+code line\n")
    assert "Fix the widget parser" in p and "parser test passes" in p and "+code line" in p
    for c in me.RUBRIC:
        assert c["name"] in p
    # the prompt asks for a guess but never names which arm this is
    assert "this arm is" not in p.lower()


# ---------------------------------------------------------------- statistics

def test_t_cdf_matches_table_values():
    # two-sided p for t = 2.0 with 10 df is 0.0734 (standard table)
    assert 2 * (1 - me.t_cdf(2.0, 10)) == pytest.approx(0.0734, abs=5e-4)
    assert me.t_cdf(0.0, 5) == pytest.approx(0.5)
    assert me.t_cdf(-1.5, 7) == pytest.approx(1 - me.t_cdf(1.5, 7))


def test_t_ppf_matches_table_values():
    assert me.t_ppf(0.975, 33) == pytest.approx(2.0345, abs=1e-3)
    assert me.t_ppf(0.975, 1) == pytest.approx(12.706, abs=1e-2)


def test_paired_ttest_on_known_data():
    diffs = [1.0, 2.0, 3.0, 4.0, 5.0]
    r = me.paired_ttest(diffs)
    assert r["n"] == 5 and r["mean"] == pytest.approx(3.0)
    assert r["sd"] == pytest.approx(1.5811, abs=1e-4)
    assert r["t"] == pytest.approx(4.2426, abs=1e-3)
    assert r["dz"] == pytest.approx(1.8974, abs=1e-3)
    assert r["p"] == pytest.approx(0.01324, abs=5e-4)
    assert r["ci_low"] < 3.0 < r["ci_high"]
    assert r["ci_low"] == pytest.approx(3.0 - 2.7764 * 1.5811 / 5 ** 0.5, abs=1e-3)


def test_paired_ttest_refuses_fewer_than_two():
    assert me.paired_ttest([1.0])["t"] is None


def test_primary_metric_is_mean_score_per_dollar():
    assert me.primary_value([6.0, 8.0], 2.0) == pytest.approx(3.5)
    assert me.primary_value([6.0], 0.0) is None


def test_analyze_pairs_sonnet_minus_opus_and_skips_incomplete(tmp_path):
    runs = [
        {"type": "arm", "task_id": "a", "arm": "sonnet", "cost_usd": 2.0, "kind": "real"},
        {"type": "arm", "task_id": "a", "arm": "opus", "cost_usd": 4.0, "kind": "real"},
        {"type": "arm", "task_id": "b", "arm": "sonnet", "cost_usd": 1.0, "kind": "real"},
        {"type": "arm", "task_id": "b", "arm": "opus", "cost_usd": 2.0, "kind": "real"},
    ]
    scores = []
    for t, arm, s in [("a", "sonnet", 8), ("a", "opus", 8), ("b", "sonnet", 6), ("b", "opus", 4)]:
        for sc in me.SCORERS:
            scores.append({"type": "score", "task_id": t, "arm": arm, "scorer": sc, "score": s,
                           "guess": "unsure", "kind": "real"})
    scores = [s for s in scores if not (s["task_id"] == "b" and s["scorer"] == "grok"
                                        and s["arm"] == "opus")]
    res = me.analyze(runs, scores)
    assert res["pairs_used"] == ["a"]
    assert res["pairs_skipped"] == ["b"]
    assert res["diffs"] == [pytest.approx(8 / 2 - 8 / 4)]


def test_blinding_accuracy_ignores_unsure():
    scores = [{"arm": "sonnet", "guess": "sonnet"}, {"arm": "opus", "guess": "sonnet"},
              {"arm": "opus", "guess": "unsure"}]
    b = me.blinding_check(scores)
    assert b == {"guessed": 2, "correct": 1, "unsure": 1}


# ---------------------------------------------------------------- task picker

WS_TEXT = """# Hooks

| Field | Value |
|---|---|
| **Owner** | x |

```json next
{items}
```

## 2026-11-20 10:00 by `date` | entry
"""


def _ws(tmp_path, items):
    d = tmp_path / "workstreams"
    d.mkdir(parents=True, exist_ok=True)
    (d / "hooks.md").write_text(WS_TEXT.replace("{items}", json.dumps(items)), encoding="utf-8")
    return d


def test_picker_keeps_a_plain_task_and_excludes_each_bad_shape(tmp_path):
    good = {"date": "2026-11-20", "action": "Add a --json flag to tools/widget_report.py output",
            "done_when": "widget_report --json prints valid JSON, with a test"}
    items = [
        good,
        {"date": "2026-11-20", "action": "WAITS (owner). Do the thing in tools/a.py now",
         "done_when": "the thing is done, with a test"},
        {"date": "2026-11-20", "action": "Change tools/mutation_check.py stop path please",
         "done_when": "the stop path works, with a test"},
        {"date": "2026-11-10", "action": "An old item with no done condition at all here"},
        {"date": "2026-11-20", "action": "Write a summary of the funnel state for the owner",
         "done_when": "output/analysis/summary.md exists and is dated"},
    ]
    d = _ws(tmp_path, items)
    tasks, excluded = me.load_tasks(d, owned={"tools/mutation_check.py"})
    assert [t["action"] for t in tasks] == [good["action"]]
    reasons = sorted(e["reason"] for e in excluded)
    assert reasons == sorted(["needs the owner or waits", "touches a file another section owns",
                              "no done_when", "needs a gitignored tree"])


def test_picker_excludes_a_gitignored_tree_named_in_the_action(tmp_path):
    """F13 (Fable r1): the clone has no data/ or output/, whichever field names it."""
    items = [{"date": "2026-11-20", "action": "Summarize data/job-pipeline.md rows into a table",
              "done_when": "a table exists with every row, with a test"}]
    tasks, excluded = me.load_tasks(_ws(tmp_path, items), owned=set())
    assert tasks == [] and excluded[0]["reason"] == "needs a gitignored tree"


def test_record_sample_writes_once_and_is_read_back(tmp_path):
    """F4 (Fable r1): the drawn sample is fixed in the ledger, not only printed."""
    led = _prereg(tmp_path)
    chosen = [{"task_id": "w#1-x", "workstream": "w", "action": "a" * 20, "done_when": "d" * 20}]
    me.record_sample(led, chosen, eligible=5)
    assert me.recorded_sample(led) == chosen
    with pytest.raises(me.HarnessRefusal, match="already recorded"):
        me.record_sample(led, chosen, eligible=5)


def test_picker_matches_owned_files_by_basename_too(tmp_path):
    items = [{"date": "2026-11-20", "action": "Tighten mutation_check.py's stop handling now",
              "done_when": "stop handling is tight, with a test"}]
    tasks, excluded = me.load_tasks(_ws(tmp_path, items), owned={"tools/mutation_check.py"})
    assert tasks == [] and excluded[0]["reason"] == "touches a file another section owns"


def test_pick_is_reproducible_from_seed_and_ids_are_stable(tmp_path):
    items = [{"date": "2026-11-20", "action": f"Task number {i} in tools/w{i}.py adds a flag",
              "done_when": f"flag {i} works, with a test"} for i in range(10)]
    tasks, _ = me.load_tasks(_ws(tmp_path, items), owned=set())
    a = [t["task_id"] for t in me.pick(tasks, 4, seed=5)]
    b = [t["task_id"] for t in me.pick(tasks, 4, seed=5)]
    assert a == b and len(set(a)) == 4
    assert all(t["task_id"].startswith("hooks#") for t in tasks)


def test_owned_paths_reads_every_sections_owns_line():
    brief = ("Organizer: **o**\n\n## Sections\n\n### S1: one | moves: speed\n\n"
             "- **Owns:** branch `b1`; `tools/a.py`; `tests/scripts/test_a.py`.\n\n"
             "### S2: two | moves: speed\n\n- **Owns:** `output/x/`; `tools/b.py`.\n")
    assert me.owned_paths(brief) == {"tools/a.py", "tests/scripts/test_a.py", "output/x/",
                                     "tools/b.py"}


# ---------------------------------------------------------------- phase gate and control

def test_append_refuses_when_prereg_and_sidecar_are_rewritten_together(tmp_path):
    """F8 (Fable r1): old rows carry the old hash, so a rewritten pair of files is caught."""
    led = _prereg(tmp_path)
    led.append("runs", {"type": "pair_start", "task_id": "t1", "kind": "control"})
    (tmp_path / me.PREREG_NAME).unlink()
    (tmp_path / me.HASH_NAME).unlink()
    led.write_prereg(seed=99, base_sha="e" * 40)
    with pytest.raises(me.HarnessRefusal, match="not a harness row"):
        led.append("runs", {"type": "pair_start", "task_id": "t2", "kind": "control"})


def test_prereg_hash_covers_the_instrument_not_only_the_numbers():
    """F3 (Fable r1): the arm prompt, tools, scorer prompt and blinding are preregistered."""
    c = me.prereg_constants(seed=1, base_sha="f" * 40)
    assert c["arm_tools"] == list(me.ARM_TOOLS)
    assert "DONE WHEN: {done_when}" in c["arm_prompt_template"]
    assert "{diff}" in c["scorer_prompt_template"]
    assert c["blind_patterns"] and c["scorer_tools"] == ""


def test_score_arms_sends_only_the_blinded_diff(tmp_path, monkeypatch):
    """F7 (Fable r1): deleting blind() in score_arms must fail a test."""
    led = _prereg(tmp_path)
    sent = []
    monkeypatch.setattr(me, "run_scorer",
                        lambda scorer, prompt: sent.append(prompt) or '{"score": 5, "guess": "unsure"}')
    task = {"task_id": "t", "action": "a" * 20, "done_when": "d" * 20}
    rows = me.score_arms(led, task, {"sonnet": "+# by Claude Opus 5.5\n+x = 1\n"},
                         kind="control", scorers=("fable",), seed=1)
    diff_part = sent[0].split("=== DIFF START ===")[1].split("=== DIFF END ===")[0]
    assert len(sent) == 1 and "opus" not in diff_part.lower() and "+x = 1" in diff_part
    assert rows[0]["score"] == 5 and rows[0]["arm"] == "sonnet"


def test_unknown_kind_is_refused(tmp_path):
    """F10 (Fable r1): only 'control' runs while Phase 2 is closed; other labels refuse."""
    led = _prereg(tmp_path)
    with pytest.raises(me.HarnessRefusal, match="unknown kind"):
        me.run_pair(led, {"task_id": "t", "action": "a" * 20, "done_when": "d" * 20},
                    kind="pilot", cap=1.0, seed=1, base_sha="c" * 40)


def test_existing_clone_refuses_before_any_pair_start_row(tmp_path, monkeypatch):
    """F9 (Fable r1): a refused re-run must not leave a reserving pair_start row."""
    led = _prereg(tmp_path)
    monkeypatch.setattr(me, "CLONE_ROOT", tmp_path / "clones")
    me.clone_path("t", "opus").mkdir(parents=True)
    with pytest.raises(me.HarnessRefusal, match="clone path"):
        me.run_pair(led, {"task_id": "t", "action": "a" * 20, "done_when": "d" * 20},
                    kind="control", cap=1.0, seed=1, base_sha="c" * 40)
    assert led.rows("runs") == []


def test_real_pairs_refuse_while_phase2_closed(tmp_path):
    led = _prereg(tmp_path)
    assert me.PHASE2_OPEN is False
    with pytest.raises(me.HarnessRefusal, match="Phase 2"):
        me.run_pair(led, {"task_id": "t", "action": "a" * 20, "done_when": "d" * 20},
                    kind="real", cap=me.ARM_CAP_USD, seed=1, base_sha="c" * 40)


def test_control_verdict_requires_broken_arm_lower():
    assert me.control_verdict({"real": 7.0, "broken": 2.0}) == "PASS"
    assert me.control_verdict({"real": 5.0, "broken": 5.0}) == "FAIL"
    assert me.control_verdict({"real": None, "broken": 2.0}) == "FAIL"


def test_planted_broken_diff_fails_its_own_done_condition():
    """The planted arm must be broken against CONTROL_TASK, not merely different."""
    ns: dict = {}
    body = "\n".join(ln[1:] for ln in me.PLANTED_BROKEN_DIFF.splitlines()
                     if ln.startswith("+") and not ln.startswith("+++"))
    exec(compile(body, "planted", "exec"), ns)  # noqa: S102 - our own constant
    assert ns["fizzbuzz"](15) != "FizzBuzz"


# ================================================================ mutation survivors (run 1, 29c0a565)
# Each test below was added because mutation_check showed the behavior unobserved.

import os
import subprocess
import time


def _git_repo(path: Path) -> str:
    path.mkdir(parents=True)
    run = lambda *a: subprocess.run(["git", *a], cwd=path, check=True, capture_output=True, text=True)
    run("init", "-q")
    run("config", "user.email", "t@example.com")
    run("config", "user.name", "t")
    (path / "a.txt").write_text("one\n")
    run("add", "-A")
    run("commit", "-qm", "init")
    return run("rev-parse", "HEAD").stdout.strip()


@pytest.fixture
def fake_main(tmp_path, monkeypatch):
    main = tmp_path / "main"
    sha = _git_repo(main)
    monkeypatch.setattr(me.vault_paths, "main_checkout", lambda root: main)
    monkeypatch.setattr(me, "CLONE_ROOT", tmp_path / "clones")
    return main, sha


def test_make_clone_checks_out_base_and_drops_origin(fake_main):
    main, sha = fake_main
    path = me.make_clone("w#1-x", "sonnet", sha)
    assert path == me.clone_path("w#1-x", "sonnet") and (path / "a.txt").read_text() == "one\n"
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=path, capture_output=True, text=True).stdout
    assert head.strip() == sha
    remotes = subprocess.run(["git", "remote"], cwd=path, capture_output=True, text=True).stdout
    assert remotes.strip() == ""
    with pytest.raises(me.HarnessRefusal, match="fresh clone"):
        me.make_clone("w#1-x", "sonnet", sha)


def test_arm_diff_includes_new_untracked_files_and_edits(fake_main):
    main, sha = fake_main
    path = me.make_clone("t", "opus", sha)
    (path / "a.txt").write_text("two\n")
    (path / "new.py").write_text("x = 1\n")
    d = me.arm_diff(path, sha)
    assert "+two" in d and "-one" in d and "+x = 1" in d and "b/new.py" in d


def test_git_returns_stdout():
    assert me._git("--version").startswith("git version")


def test_run_arm_parses_cost_from_the_shell(monkeypatch, tmp_path):
    out = json.dumps({"total_cost_usd": 0.5, "is_error": False, "session_id": "s", "num_turns": 2})
    monkeypatch.setattr(me, "arm_shell", lambda clone, model, cap: f"cat >/dev/null; echo '{out}'")
    res = me.run_arm(tmp_path, "sonnet", {"action": "a", "done_when": "d"}, 1.0)
    assert res["cost_usd"] == 0.5 and res["killed"] is False and res["returncode"] == 0
    assert res["session_id"] == "s" and res["minutes"] >= 0


def test_run_arm_timeout_kills_the_whole_process_group(monkeypatch, tmp_path):
    """F6: without killpg the backgrounded child keeps the pipe open for 20 s."""
    monkeypatch.setattr(me, "ARM_TIMEOUT_S", 1)
    monkeypatch.setattr(me, "arm_shell", lambda clone, model, cap: "sleep 20 & wait")
    t0 = time.monotonic()
    res = me.run_arm(tmp_path, "opus", {"action": "a", "done_when": "d"}, 1.0)
    assert res["killed"] is True and res["cost_usd"] is None and res["returncode"] is None
    assert time.monotonic() - t0 < 10


def _fake_arms(monkeypatch, tmp_path, costs=None):
    costs = costs or {"sonnet": 1.0, "opus": 2.0}
    made = []

    def mk(task_id, arm, base):
        p = me.clone_path(task_id, arm)
        p.mkdir(parents=True)
        made.append(arm)
        return p

    monkeypatch.setattr(me, "CLONE_ROOT", tmp_path / "clones")
    monkeypatch.setattr(me, "make_clone", mk)
    monkeypatch.setattr(me, "run_arm", lambda clone, arm, task, cap: {
        "cost_usd": costs[arm], "killed": False, "is_error": False, "returncode": 0,
        "session_id": f"sess-{arm}", "num_turns": 3, "minutes": 0.1})
    monkeypatch.setattr(me, "arm_diff", lambda clone, base: f"+diff of {clone.name}\n")
    return made


def test_run_pair_writes_start_and_both_arm_rows_and_diffs(tmp_path, monkeypatch):
    led = _prereg(tmp_path / "exp")
    made = _fake_arms(monkeypatch, tmp_path)
    task = {"task_id": "control#x", "action": "a" * 20, "done_when": "d" * 20}
    diffs = me.run_pair(led, task, kind="control", cap=3.0, seed=4, base_sha="c" * 40)
    assert made == list(me.arm_order(4, "control#x"))
    rows = led.rows("runs")
    assert [r["type"] for r in rows] == ["pair_start", "arm", "arm"]
    assert rows[0]["order"] == made
    arm_rows = {r["arm"]: r for r in rows[1:]}
    assert arm_rows["sonnet"]["cost_usd"] == 1.0 and arm_rows["opus"]["cap_usd"] == 3.0
    assert arm_rows["opus"]["transcript"] == "sess-opus"
    assert arm_rows["sonnet"]["diff_sha256"] == me.sha256_text(diffs["sonnet"])
    assert (led.root / "diffs" / "control-x-sonnet.diff").read_text() == diffs["sonnet"]
    assert set(diffs) == {"sonnet", "opus"}


def test_run_pair_refuses_past_the_stop_before_any_row(tmp_path, monkeypatch):
    led = _prereg(tmp_path / "exp")
    _fake_arms(monkeypatch, tmp_path)
    monkeypatch.setattr(me, "can_start_pair", lambda rows, reserve: (False, "would pass the stop"))
    with pytest.raises(me.HarnessRefusal, match="would pass"):
        me.run_pair(led, {"task_id": "t", "action": "a" * 20, "done_when": "d" * 20},
                    kind="control", cap=3.0, seed=1, base_sha="c" * 40)
    assert led.rows("runs") == []


def test_arm_argv_refuses_an_unknown_model():
    with pytest.raises(me.HarnessRefusal, match="unknown arm"):
        me.arm_argv("haiku", 1.0)


# ---------------------------------------------------------------- scorer dispatch

class _Proc:
    def __init__(self, out):
        self.stdout = out


def test_run_scorer_claude_sends_prompt_on_stdin_from_an_empty_cwd(monkeypatch):
    seen = {}

    def fake_run(argv, **kw):
        seen.update(argv=argv, **kw)
        seen["cwd_listing"] = os.listdir(kw["cwd"])
        return _Proc("scored")

    monkeypatch.setattr(me.subprocess, "run", fake_run)
    assert me.run_scorer("fable", "PROMPT") == "scored"
    assert seen["input"] == "PROMPT" and "PROMPT" not in seen["argv"]
    assert seen["argv"][seen["argv"].index("--tools") + 1] == ""
    assert seen["cwd_listing"] == [] and "s5-scorer-" in seen["cwd"]
    assert seen["timeout"] == me.SCORER_TIMEOUT_S


def test_run_scorer_timeout_returns_a_marker(monkeypatch):
    def boom(argv, **kw):
        raise subprocess.TimeoutExpired(argv, kw["timeout"])

    monkeypatch.setattr(me.subprocess, "run", boom)
    assert me.run_scorer("fable", "P") == f"[scorer timed out after {me.SCORER_TIMEOUT_S} s]"
    assert me.parse_score(me.run_scorer("fable", "P")) is None


def _fake_grok(monkeypatch, hits):
    import codex_verify
    monkeypatch.setattr(codex_verify, "review_pii_tokens", lambda root: ["tok"])
    monkeypatch.setattr(codex_verify, "review_target_words", lambda root: ["word"])
    monkeypatch.setattr(codex_verify, "gate_prompt", lambda p, t, w: (p, hits))
    monkeypatch.setattr(codex_verify, "jailed_argv",
                        lambda main, pf, model: ["sandbox-exec", "-f", str(pf), "grokbin"])
    return codex_verify


def test_run_scorer_grok_is_pii_gated(monkeypatch):
    _fake_grok(monkeypatch, hits=["a name"])
    monkeypatch.setattr(me.subprocess, "run", lambda *a, **k: pytest.fail("must not dispatch"))
    with pytest.raises(me.HarnessRefusal, match="PII gate"):
        me.run_scorer("grok", "P")


def test_run_scorer_grok_runs_jailed_with_prompt_as_last_argument(monkeypatch, tmp_path):
    _fake_grok(monkeypatch, hits=[])
    seen = {}

    def fake_run(argv, **kw):
        seen["argv"] = argv
        seen["policy"] = Path(argv[2]).read_text()
        seen["input"] = kw.get("input")
        return _Proc("ok")

    monkeypatch.setattr(me.subprocess, "run", fake_run)
    monkeypatch.setattr(me.vault_paths, "main_checkout", lambda root: tmp_path)
    assert me.run_scorer("grok", "THE PROMPT") == "ok"
    assert seen["argv"][0] == "sandbox-exec" and seen["argv"][-1] == "THE PROMPT"
    assert seen["input"] is None
    assert f'(deny file-read* (subpath "{me.CLONE_ROOT}"))' in seen["policy"]
    assert f'(deny file-read* (subpath "{tmp_path}/output"))' in seen["policy"]


def test_score_arms_order_is_seeded_shuffle_and_raw_is_kept(tmp_path, monkeypatch):
    led = _prereg(tmp_path)
    calls = []
    replies = iter(['{"score": 4, "guess": "opus"}', "no json"])
    monkeypatch.setattr(me, "run_scorer",
                        lambda scorer, prompt: calls.append(prompt) or next(replies))
    task = {"task_id": "w#1 x", "action": "a" * 20, "done_when": "d" * 20}
    diffs = {"a": "+AAA\n", "b": "+BBB\n"}
    seed = next(s for s in range(100) if me._score_order(s, task["task_id"], "fable", diffs) == ["b", "a"])
    rows = me.score_arms(led, task, diffs, kind="control", scorers=("fable",), seed=seed)
    assert "+BBB" in calls[0] and "+AAA" in calls[1]
    assert [r["arm"] for r in rows] == ["b", "a"]
    assert rows[0]["parsed"] is True and rows[0]["guess"] == "opus"
    assert rows[1]["parsed"] is False and rows[1]["score"] is None
    assert (led.root / "scorer-raw" / "w-1-x-a-fable.txt").read_text() == "no json"


def test_parse_score_skips_a_trailing_non_json_brace_group():
    assert me.parse_score('{"score": 6, "guess": "sonnet"} then {not: json}')["score"] == 6


# ---------------------------------------------------------------- ledger details

def test_parse_prereg_constants_refuses_text_without_a_block():
    with pytest.raises(me.HarnessRefusal, match="constants block"):
        me.parse_prereg_constants("# no block here\n")


def test_validate_row_rejects_a_wrong_schema():
    row = {"writer": me.WRITER, "schema": me.SCHEMA + 1, "prereg_sha256": "x", "type": "arm"}
    assert any("schema" in p for p in me.validate_row(row, "x"))


def test_write_prereg_creates_nested_dir_and_returns_the_sidecar_hash(tmp_path):
    led = me.Ledger(tmp_path / "a" / "b")
    h = led.write_prereg(seed=2, base_sha="9" * 40)
    assert h == (tmp_path / "a" / "b" / me.HASH_NAME).read_text().strip() == led.prereg_hash()


def test_constants_checks_the_hash_and_returns_the_block(tmp_path):
    led = _prereg(tmp_path)
    assert led.constants()["seed"] == 3
    led.prereg.write_text(led.prereg.read_text() + "x")
    with pytest.raises(me.HarnessRefusal, match="hash"):
        led.constants()


def test_locked_creates_the_dir_and_excludes_a_second_holder(tmp_path):
    import fcntl
    led = me.Ledger(tmp_path / "new")
    with led.locked():
        with open(tmp_path / "new" / ".lock", "w") as fh:
            with pytest.raises(BlockingIOError):
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    with open(tmp_path / "new" / ".lock", "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)  # released after the block


def test_append_accepts_consecutive_harness_rows_and_refuses_unknown_ledger(tmp_path):
    led = _prereg(tmp_path)
    led.append("runs", {"type": "pair_start", "task_id": "a", "kind": "control"})
    led.append("runs", {"type": "pair_start", "task_id": "b", "kind": "control"})
    assert [r["task_id"] for r in led.rows("runs")] == ["a", "b"]
    with pytest.raises(me.HarnessRefusal, match="unknown ledger"):
        led.append("results", {"type": "x"})


def test_spend_ignores_rows_that_are_not_arms_or_starts():
    rows = [{"type": "sample", "tasks": []}, {"type": "pair_start", "task_id": "t"},
            _arm("t", 1.0), _arm("t", 2.0)]
    assert me.spend(rows) == {"spent": 3.0, "reserved": 0.0, "in_flight": []}


# ---------------------------------------------------------------- statistics details

def test_t_cdf_exact_values():
    assert me.t_cdf(1.0, 1) == pytest.approx(0.75, abs=1e-9)           # Cauchy
    assert me.t_cdf(0.5, 3) == pytest.approx(0.674276, abs=1e-6)
    assert me.t_cdf(3.0, 30) == pytest.approx(0.997305, abs=1e-6)
    assert me.t_cdf(0.1, 200) == pytest.approx(0.539778, abs=1e-6)


def test_betai_edges():
    assert me._betai(2.0, 3.0, 0.0) == 0.0
    assert me._betai(2.0, 3.0, 1.0) == 1.0
    assert me._betai(2.0, 3.0, 0.9) == pytest.approx(0.9963, abs=1e-4)


def test_paired_ttest_with_zero_variance():
    r = me.paired_ttest([2.0, 2.0, 2.0])
    assert r["t"] == float("inf") and r["p"] == 0.0 and r["dz"] is None
    z = me.paired_ttest([0.0, 0.0])
    assert z["t"] == 0.0 and z["p"] == 1.0


def test_analyze_filters_by_kind_and_reports_rows_and_blinding():
    runs = [{"type": "arm", "task_id": "a", "arm": a, "cost_usd": c, "kind": "real"}
            for a, c in (("sonnet", 2.0), ("opus", 4.0))]
    runs += [{"type": "arm", "task_id": "a", "arm": "sonnet", "cost_usd": 100.0, "kind": "control"},
             {"type": "pair_start", "task_id": "a", "kind": "real"}]
    scores = [{"type": "score", "task_id": "a", "arm": arm, "scorer": sc, "score": 6,
               "guess": arm, "kind": "real"} for arm in me.ARMS for sc in me.SCORERS]
    scores.append({"type": "score", "task_id": "a", "arm": "opus", "scorer": "grok", "score": 0,
                   "guess": "sonnet", "kind": "control"})
    res = me.analyze(runs, scores)
    assert res["rows"] == [{"task_id": "a", "sonnet_qpd": 3.0, "opus_qpd": 1.5}]
    assert res["blinding"] == {"guessed": 4, "correct": 4, "unsure": 0}


def test_blinding_counts_correct_guesses_asymmetrically():
    scores = [{"arm": "sonnet", "guess": "sonnet"}, {"arm": "opus", "guess": "opus"},
              {"arm": "opus", "guess": "sonnet"}]
    assert me.blinding_check(scores) == {"guessed": 3, "correct": 2, "unsure": 0}


def test_render_results_formats_numbers_and_missing_values():
    res = {"pairs_used": ["a"], "pairs_skipped": ["b"],
           "rows": [{"task_id": "a", "sonnet_qpd": 3.0, "opus_qpd": 1.5}],
           "test": me.paired_ttest([1.5]), "blinding": {"guessed": 2, "correct": 1, "unsure": 3}}
    text = me.render_results(res)
    assert "| a | 3.000 | 1.500 |" in text
    assert "mean 1.5000, sd n/a" in text and "n 1." in text
    assert "Pairs used: 1 of 2" in text and "1 of 2 model guesses correct (3 unsure)" in text


# ---------------------------------------------------------------- picker details

def test_picker_skips_files_without_a_header_and_non_object_items(tmp_path):
    d = tmp_path / "workstreams"
    d.mkdir()
    (d / "noheader.md").write_text("# just prose\n", encoding="utf-8")
    good = {"date": "2026-11-20", "action": "Add a --json flag to tools/widget_report.py output",
            "done_when": "widget_report --json prints valid JSON, with a test"}
    (d / "mixed.md").write_text(WS_TEXT.replace("{items}", json.dumps(["a string", good])),
                                encoding="utf-8")
    tasks, excluded = me.load_tasks(d, owned=set())
    assert [t["action"] for t in tasks] == [good["action"]] and excluded == []
    assert tasks[0]["task_id"].startswith("mixed#2-")


def test_picker_excludes_an_oversized_action(tmp_path):
    items = [{"date": "2026-11-20", "action": "Add a flag to tools/w.py " + "x" * me.MAX_ACTION_CHARS,
              "done_when": "flag works, with a test"}]
    tasks, excluded = me.load_tasks(_ws(tmp_path, items), owned=set())
    assert tasks == [] and excluded[0]["reason"].startswith("action over")


def test_mentions_matches_an_owned_directory_by_full_path_only():
    assert me._mentions("see examples/memory/ for it", "examples/memory/")
    assert not me._mentions("see memory for it", "examples/memory/")


# ---------------------------------------------------------------- control and CLI

def test_run_control_scores_real_arm_against_planted_diff(tmp_path, monkeypatch):
    led = _prereg(tmp_path)
    monkeypatch.setattr(me, "run_pair", lambda led, task, **kw: {"sonnet": "+REAL\n", "opus": "+OTHER\n"})
    monkeypatch.setattr(me, "run_scorer",
                        lambda scorer, prompt: '{"score": 1}' if "if n % 15 == 0" in prompt
                        else '{"score": 8}')
    out = me.run_control(led)
    assert out["real_arm"] != out["broken_arm"] and {out["real_arm"], out["broken_arm"]} == set(me.ARMS)
    assert out["means"] == {"real": 8, "broken": 1} and out["verdict"] == "PASS"
    report = (led.root / "control.md").read_text()
    assert "Verdict: **PASS**" in report and "NOT a score" in report


def _cli(argv, capsys):
    rc = me.main(argv)
    cap = capsys.readouterr()
    return rc, cap.out, cap.err


def test_cli_prereg_uses_the_named_base(tmp_path, monkeypatch, capsys):
    seen = []
    monkeypatch.setattr(me, "_git", lambda *a, cwd=None: seen.append(a) or "abc123\n")
    rc, out, _ = _cli(["--dir", str(tmp_path), "prereg", "--seed", "5"], capsys)
    assert rc == 0 and seen == [("rev-parse", "main")]
    got = json.loads(out)
    assert got["seed"] == 5 and got["base_sha"] == "abc123" and got["sha256"]
    rc, _, err = _cli(["--dir", str(tmp_path), "prereg", "--seed", "5", "--base", "x"], capsys)
    assert rc == 2 and "exists" in err


def test_cli_status_and_refusals(tmp_path, capsys):
    rc, _, err = _cli(["--dir", str(tmp_path), "status"], capsys)
    assert rc == 0
    rc, _, err = _cli(["--dir", str(tmp_path), "analyze"], capsys)
    assert rc == 0
    _prereg(tmp_path)
    rc, out, _ = _cli(["--dir", str(tmp_path), "status"], capsys)
    assert rc == 0 and json.loads(out) == {"spent": 0.0, "reserved": 0.0, "in_flight": [],
                                           "stop_usd": me.SPEND_STOP_USD}
    rc, _, err = _cli(["--dir", str(tmp_path), "run-pair", "--task", "x"], capsys)
    assert rc == 2 and "Phase 2 is closed" in json.loads(err)["reason"]


def test_cli_run_pair_when_phase2_open_still_refuses_without_lookup(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(me, "PHASE2_OPEN", True)
    rc, _, err = _cli(["--dir", str(tmp_path), "run-pair", "--task", "x"], capsys)
    assert rc == 2 and "ships with the change" in err


def test_cli_analyze_writes_results(tmp_path, capsys):
    _prereg(tmp_path)
    rc, out, _ = _cli(["--dir", str(tmp_path), "analyze"], capsys)
    assert rc == 0 and json.loads(out)["pairs_used"] == 0
    assert (tmp_path / "results.md").read_text().startswith("# Results")


def test_cli_control_prints_the_verdict(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(me, "run_control", lambda led: {"verdict": "PASS", "dir": str(led.root)})
    rc, out, _ = _cli(["--dir", str(tmp_path), "control"], capsys)
    assert rc == 0 and json.loads(out) == {"verdict": "PASS", "dir": str(tmp_path)}


def test_cli_pick_prints_and_records_only_with_record(tmp_path, monkeypatch, capsys):
    main = tmp_path / "main"
    (main / "output/swarm-112926b").mkdir(parents=True)
    (main / "output/swarm-112926b/brief.md").write_text("## Sections\n", encoding="utf-8")
    monkeypatch.setattr(me.vault_paths, "main_checkout", lambda root: main)
    items = [{"date": "2026-11-20", "action": f"Task {i} adds a flag to tools/w{i}.py now",
              "done_when": f"flag {i} works, with a test"} for i in range(3)]
    ws = _ws(main / "data", items)
    assert ws == main / "data" / "workstreams"
    exp = tmp_path / "exp"
    _prereg(exp)
    rc, out, _ = _cli(["--dir", str(exp), "pick", "--n", "2"], capsys)
    got = json.loads(out)
    assert rc == 0 and got["recorded"] is False and got["eligible"] == 3 and len(got["picked"]) == 2
    assert me.recorded_sample(me.Ledger(exp)) is None
    rc, out, _ = _cli(["--dir", str(exp), "pick", "--n", "2", "--record"], capsys)
    assert rc == 0 and json.loads(out)["recorded"] is True
    assert [t["task_id"] for t in me.recorded_sample(me.Ledger(exp))] == got["picked"]


def test_script_entry_point_exits_with_main_status(tmp_path):
    script = Path(me.__file__)
    # -I: isolated mode puts no script dir on sys.path, so this also pins the tools/ path guard
    # (mutation run 1: without it the CLI dies on `import launch_swarm`, probe 2026-11-29).
    proc = subprocess.run([sys.executable, "-I", str(script), "--dir", str(tmp_path), "run-pair",
                           "--task", "x"], capture_output=True, text=True,
                          env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    assert proc.returncode == 2 and "Phase 2 is closed" in proc.stderr


def test_faked_paths_still_refuse_real_pairs_and_never_reach_a_fake(tmp_path, monkeypatch):
    """ORG 11 condition 3: with every subprocess/git fake installed, PHASE2_OPEN False still
    refuses a real pair before any clone, arm run or ledger row."""
    led = _prereg(tmp_path / "exp")
    called = []
    monkeypatch.setattr(me, "make_clone", lambda *a: called.append("clone"))
    monkeypatch.setattr(me, "run_arm", lambda *a: called.append("arm"))
    monkeypatch.setattr(me, "arm_diff", lambda *a: called.append("diff"))
    monkeypatch.setattr(me.subprocess, "run", lambda *a, **k: called.append("subprocess"))
    monkeypatch.setattr(me.subprocess, "Popen", lambda *a, **k: called.append("popen"))
    with pytest.raises(me.HarnessRefusal, match="Phase 2"):
        me.run_pair(led, {"task_id": "t", "action": "a" * 20, "done_when": "d" * 20},
                    kind="real", cap=me.ARM_CAP_USD, seed=1, base_sha="c" * 40)
    assert called == [] and led.rows("runs") == []


def test_betacf_stops_at_convergence():
    """Pins the early exit: iterating past convergence moves t_cdf(2, 1000) by about 2e-14
    (probe 2026-11-29: 97 grid values, max |diff| 2.05e-14), so this exact value changes."""
    assert me.t_cdf(2, 1000) == 0.9771148267533932


# ================================================================ mutation survivors (record run, 2294b6c7)

def test_run_arm_timeout_leaves_no_live_child(monkeypatch, tmp_path):
    """L442: dropping _kill_group returns at the timeout but leaves the arm's group running."""
    pidf = tmp_path / "pid"
    monkeypatch.setattr(me, "ARM_TIMEOUT_S", 1)
    monkeypatch.setattr(me, "arm_shell", lambda clone, model, cap: f"sleep 30 & echo $! > {pidf}; wait")
    me.run_arm(tmp_path, "opus", {"action": "a", "done_when": "d"}, 1.0)
    pid = int(pidf.read_text())
    try:
        deadline = time.monotonic() + 3
        alive = True
        while alive and time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
                time.sleep(0.1)
            except ProcessLookupError:
                alive = False
        assert not alive, "the arm's background child is still running after the timeout"
    finally:
        with __import__("contextlib").suppress(ProcessLookupError):
            os.kill(pid, 9)


def test_fable_scorer_never_consults_the_pii_gate(monkeypatch):
    """L536: the PII gate is grok-only (codex_verify pii_gate); a claude scorer skips it."""
    import codex_verify

    def gate(root):
        raise AssertionError("PII gate consulted for a claude scorer")

    monkeypatch.setattr(codex_verify, "review_pii_tokens", gate)
    monkeypatch.setattr(me.subprocess, "run", lambda argv, **kw: _Proc("ok"))
    assert me.run_scorer("fable", "P") == "ok"


def test_picker_skips_a_next_block_without_a_header_table(tmp_path):
    """L764-765: a file with a next block but no | Field | Value | table is not a workstream."""
    d = tmp_path / "ws"
    d.mkdir()
    item = {"date": "2026-11-20", "action": "Add a --json flag to tools/widget_report.py output",
            "done_when": "widget_report --json prints valid JSON, with a test"}
    (d / "bare.md").write_text("# Bare\n\n```json next\n" + json.dumps([item]) + "\n```\n",
                               encoding="utf-8")
    assert me.load_tasks(d, owned=set()) == ([], [])



# ================================================================ owner name read at runtime (audit-pii, 0fac15fc)

def test_owner_phrases_exclude_only_when_the_name_is_given(tmp_path):
    """The owner's name is never a literal in this tracked file: it reaches the regex at call
    time. 'Jordan' is the repo's placeholder persona."""
    items = [{"date": "2026-11-20", "action": "Jordan decides whether tools/w.py gets a flag",
              "done_when": "the flag exists, with a test"},
             {"date": "2026-11-20", "action": "Add a flag to tools/v.py, NEEDS-JORDAN sign-off",
              "done_when": "the flag exists, with a test"}]
    d = _ws(tmp_path, items)
    tasks, excluded = me.load_tasks(d, owned=set(), owner="Jordan")
    assert tasks == [] and {e["reason"] for e in excluded} == {"needs the owner or waits"}
    tasks, excluded = me.load_tasks(d, owned=set())
    assert len(tasks) == 2 and excluded == []


@pytest.mark.parametrize("text", ["WAITS on a review", "needs Touch ID", "NEEDS-OWNER",
                                  "the owner decides", "the owner's call"])
def test_generic_wait_markers_apply_without_a_name(text):
    assert me.needs_owner_re(None).search(text)


def test_owner_first_name_reads_the_profile_and_tolerates_none(tmp_path, monkeypatch):
    import facts
    monkeypatch.setattr(facts, "owner_name", lambda root: "Jordan Lee")
    assert me.owner_first_name(tmp_path) == "Jordan"
    monkeypatch.setattr(facts, "owner_name", lambda root: "")
    assert me.owner_first_name(tmp_path) is None

    def unreadable(root):
        raise facts.Unreadable("no profile")

    monkeypatch.setattr(facts, "owner_name", unreadable)
    assert me.owner_first_name(tmp_path) is None


def test_cli_pick_passes_the_profile_owner_to_the_picker(tmp_path, monkeypatch, capsys):
    main = tmp_path / "main"
    (main / "output/swarm-112926b").mkdir(parents=True)
    (main / "output/swarm-112926b/brief.md").write_text("## Sections\n", encoding="utf-8")
    monkeypatch.setattr(me.vault_paths, "main_checkout", lambda root: main)
    monkeypatch.setattr(me, "owner_first_name", lambda root: "Jordan")
    _ws(main / "data", [{"date": "2026-11-20", "action": "Jordan decides on tools/w.py flags",
                         "done_when": "flags decided, with a test"}])
    exp = tmp_path / "exp"
    _prereg(exp)
    rc, out, _ = _cli(["--dir", str(exp), "pick"], capsys)
    got = json.loads(out)
    assert rc == 0 and got["eligible"] == 0 and got["excluded_by_reason"] == {"needs the owner or waits": 1}



def test_preregistration_states_the_uncounted_skips():
    """Round 3 F1 on 0fac15fc: the frame statement must name what load_tasks skips uncounted."""
    text = me.render_prereg(seed=1, base_sha="a" * 40)
    assert "header" in text and "parseable" in text and "NOT counted" in text



def test_real_pairs_refuse_under_the_phase1_preregistration(tmp_path, monkeypatch):
    """ORG f6 ruling: Phase 2 needs a NEW preregistration; the Phase 1 file covers the control."""
    led = _prereg(tmp_path)
    monkeypatch.setattr(me, "PHASE2_OPEN", True)
    monkeypatch.setattr(me, "PHASE1_PREREG_SHA256", led.prereg_hash())
    called = []
    monkeypatch.setattr(me, "make_clone", lambda *a: called.append("clone"))
    with pytest.raises(me.HarnessRefusal, match="new preregistration"):
        me.run_pair(led, {"task_id": "t", "action": "a" * 20, "done_when": "d" * 20},
                    kind="real", cap=me.ARM_CAP_USD, seed=1, base_sha="c" * 40)
    assert called == [] and led.rows("runs") == []


def test_control_still_runs_under_the_phase1_preregistration(tmp_path, monkeypatch):
    led = _prereg(tmp_path / "exp")
    monkeypatch.setattr(me, "PHASE1_PREREG_SHA256", led.prereg_hash())
    _fake_arms(monkeypatch, tmp_path)
    diffs = me.run_pair(led, {"task_id": "control#x", "action": "a" * 20, "done_when": "d" * 20},
                        kind="control", cap=3.0, seed=4, base_sha="c" * 40)
    assert set(diffs) == {"sonnet", "opus"}


def test_phase1_hash_constant_is_the_recorded_one():
    assert me.PHASE1_PREREG_SHA256 == "93e23288c3a6214861a0d16c10f5d83d732ee817ff0532c1c5debb53a130c1e1"
