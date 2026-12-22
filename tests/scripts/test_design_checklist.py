"""tools/design_checklist.py: the 13-item design checklist and its shadow-row writer.

The writer is the only way a row reaches a run's shadow-rows.jsonl (brief 112926, run
addition "Shadow-mode recording"), so each refusal below is a malformed row that would
otherwise be counted at close-out.
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import design_checklist as dc  # noqa: E402

TOOL = ROOT / "tools" / "design_checklist.py"


def _run(*args, env_lock=None):
    env = None
    if env_lock is not None:
        import os
        env = dict(os.environ, JOBSEARCH_LOCK_DIR=str(env_lock), PYTHONIOENCODING="utf-8")
    return subprocess.run([sys.executable, str(TOOL), *args], capture_output=True, text=True, env=env)


def _good(path, **over):
    a = {"--file": str(path), "--kind": "refusal", "--section": "S2", "--item": "7",
         "--source": "tools/land_branch.py:412", "--what": "land_branch refused: no mutation record"}
    a.update(over)
    out = []
    for k, v in a.items():
        if v is not None:
            out += [k, v]
    return out


def _rows(path):
    return [json.loads(x) for x in Path(path).read_text().splitlines() if x.strip()]


# --- the 13 items -------------------------------------------------------------------------

def test_thirteen_items_numbered_one_to_thirteen():
    assert [i.n for i in dc.ITEMS] == list(range(1, 14))
    assert len({i.key for i in dc.ITEMS}) == 13


def test_landing_items_are_the_ones_the_brief_names():
    # S1 Target: land_branch reads items 3, 5, 6 and 7 at landing.
    assert {i.n for i in dc.ITEMS if "landing" in i.checked_at} == {3, 5, 6, 7}


# --- record: a well-formed row --------------------------------------------------------------

def test_record_appends_one_stamped_row(tmp_path):
    f = tmp_path / "shadow-rows.jsonl"
    r = _run("record", *_good(f), env_lock=tmp_path / "locks")
    assert r.returncode == 0, r.stdout + r.stderr
    rows = _rows(f)
    assert len(rows) == 1
    row = rows[0]
    assert row["kind"] == "refusal" and row["section"] == "S2" and row["item"] == 7
    assert row["source"] == "tools/land_branch.py:412"
    assert row["what"] == "land_branch refused: no mutation record"
    assert row["ts"][:4].isdigit() and ("+" in row["ts"][10:] or "-" in row["ts"][10:])
    assert json.loads(r.stdout)["status"] == "ok"


def test_record_appends_not_overwrites(tmp_path):
    f = tmp_path / "shadow-rows.jsonl"
    for _ in range(3):
        assert _run("record", *_good(f), env_lock=tmp_path / "l").returncode == 0
    assert len(_rows(f)) == 3


def test_item_none_is_stored_as_none(tmp_path):
    f = tmp_path / "s.jsonl"
    assert _run("record", *_good(f, **{"--item": "none"}), env_lock=tmp_path / "l").returncode == 0
    assert _rows(f)[0]["item"] == "none"


@pytest.mark.parametrize("src", ["412a86eb", "ledger:1716", "ledger:1716.F2",
                                  "data/workstreams/orchestration.md:5724",
                                  "output/overnight-112926/brief.md",
                                  "https://example.com/x"])
def test_source_shapes_accepted(tmp_path, src):
    f = tmp_path / "s.jsonl"
    r = _run("record", *_good(f, **{"--source": src}), env_lock=tmp_path / "l")
    assert r.returncode == 0, r.stdout


def test_finding_needs_p0_or_p1(tmp_path):
    f = tmp_path / "s.jsonl"
    ok = _run("record", *_good(f, **{"--kind": "finding", "--severity": "P1"}), env_lock=tmp_path / "l")
    assert ok.returncode == 0, ok.stdout
    assert _rows(f)[0]["severity"] == "P1"
    for bad in (None, "P2", "p3"):
        r = _run("record", *_good(f, **{"--kind": "finding", "--severity": bad}), env_lock=tmp_path / "l")
        assert r.returncode == 2, (bad, r.stdout)
    assert len(_rows(f)) == 1


# --- record: refusals (each one red before the module existed) ------------------------------

@pytest.mark.parametrize("over,code", [
    ({"--source": None}, "source"),
    ({"--source": ""}, "source"),
    ({"--source": "   "}, "source"),
    ({"--source": "the org said so"}, "source"),
    ({"--source": "abc"}, "source"),
    ({"--item": "14"}, "item"),
    ({"--item": "0"}, "item"),
    ({"--item": "seven"}, "item"),
    ({"--kind": "other"}, "kind"),
    ({"--section": "lane two"}, "section"),
    ({"--what": ""}, "what"),
    ({"--what": "x\ny"}, "what"),
])
def test_malformed_row_refused_and_nothing_written(tmp_path, over, code):
    f = tmp_path / "s.jsonl"
    r = _run("record", *_good(f, **over), env_lock=tmp_path / "l")
    assert r.returncode == 2, r.stdout + r.stderr
    out = json.loads(r.stdout)
    assert out["status"] == "refused" and out["field"] == code
    assert not f.exists() or f.read_text() == ""


def test_severity_on_non_finding_refused(tmp_path):
    f = tmp_path / "s.jsonl"
    r = _run("record", *_good(f, **{"--severity": "P1"}), env_lock=tmp_path / "l")
    assert r.returncode == 2
    assert json.loads(r.stdout)["field"] == "severity"


def test_file_must_be_jsonl(tmp_path):
    r = _run("record", *_good(tmp_path / "rows.md"), env_lock=tmp_path / "l")
    assert r.returncode == 2
    assert json.loads(r.stdout)["field"] == "file"


def test_existing_corrupt_file_refused_not_appended(tmp_path):
    f = tmp_path / "s.jsonl"
    f.write_text("not json\n")
    r = _run("record", *_good(f), env_lock=tmp_path / "l")
    assert r.returncode == 2
    assert json.loads(r.stdout)["field"] == "file"
    assert f.read_text() == "not json\n"


def test_validate_row_in_process():
    row = dc.validate_row(kind="rework", section="org", item="3", source="412a86eb",
                          what="second definition removed", severity=None)
    assert row["item"] == 3 and row["section"] == "org"
    with pytest.raises(dc.RowError) as e:
        dc.validate_row(kind="rework", section="S1", item="3", source="",
                        what="x", severity=None)
    assert e.value.field == "source"


def test_concurrent_writers_lose_no_row(tmp_path):
    f = tmp_path / "s.jsonl"
    procs = [subprocess.Popen([sys.executable, str(TOOL), "record", *_good(f)],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              env=__import__("os").environ | {"JOBSEARCH_LOCK_DIR": str(tmp_path / "l")})
             for _ in range(8)]
    for p in procs:
        assert p.wait() == 0
    assert len(_rows(f)) == 8


# --- launch fields (items 3-7, 9, 10 per section; 11-13 per run) -----------------------------

FULL_SECTION = """
- **One definition:** stage vocab lives in tools/stage_vocab.py; test_stage_single_source.py
- **Writer:** tools/pipe_write.py
- **Writer guard:** tests/scripts/test_pipe_write_only_writer.py
- **Reader:** /standup step 3; Nick ran it 2026-01-01
- **Breaking it:** mutation_check on tools/pipe_write.py, record via design_checklist.py mutation-record
- **Audience:** product
- **Shared files:** tools/.suite-ledger.jsonl in the main checkout only
"""
RUN_HEADER = "Review bar: threat model X\nClean base: from main\nProvider fallback: stop at last reviewed commit\n"


def _drop(body, field):
    import re
    return re.sub(rf"^- \*\*{re.escape(field)}:\*\*.*\n", "", body, flags=re.M)


def test_full_section_has_no_problems():
    assert dc.section_problems("S1", FULL_SECTION, "branch READY") == []
    assert dc.run_problems(RUN_HEADER) == []


@pytest.mark.parametrize("field,n", [("One definition", 3), ("Writer", 4), ("Writer guard", 5),
                                     ("Reader", 6), ("Breaking it", 7), ("Audience", 9),
                                     ("Shared files", 10)])
def test_each_missing_section_field_is_named(field, n):
    probs = dc.section_problems("S1", _drop(FULL_SECTION, field), "x")
    assert len(probs) == 1 and f"item {n} " in probs[0] and field in probs[0], probs


def test_empty_field_counts_as_missing():
    body = FULL_SECTION.replace("- **Writer:** tools/pipe_write.py", "- **Writer:**   ")
    assert any("item 4 " in p for p in dc.section_problems("S1", body, "x"))


@pytest.mark.parametrize("field", ["Review bar", "Clean base", "Provider fallback"])
def test_each_missing_run_line_is_named(field):
    import re
    text = re.sub(rf"^{field}:.*\n", "", RUN_HEADER, flags=re.M)
    probs = dc.run_problems(text)
    assert len(probs) == 1 and field in probs[0]


def test_run_line_left_as_placeholder_is_refused():
    assert dc.run_problems(RUN_HEADER.replace("threat model X", "<bar>"))


def test_audience_must_be_one_of_three():
    bad = FULL_SECTION.replace("- **Audience:** product", "- **Audience:** everyone")
    assert any("item 9 " in p for p in dc.section_problems("S1", bad, "x"))
    for ok in ("factory", "owner-only: Nick's data", "Product"):
        good = FULL_SECTION.replace("- **Audience:** product", f"- **Audience:** {ok}")
        assert dc.section_problems("S1", good, "x") == [], ok


def _na(body, fields):
    for f in fields:
        import re
        body = re.sub(rf"^(- \*\*{re.escape(f)}:\*\*).*$", r"\1 n/a: no state written", body, flags=re.M)
    return body


def test_research_section_may_mark_4_to_7_na():
    body = _na(FULL_SECTION, ["Writer", "Writer guard", "Reader", "Breaking it"])
    assert dc.section_problems("S9", body, "output/x/report.md exists with every row sourced") == []


@pytest.mark.parametrize("done", ["the branch is READY", "commit lands", "tools/x.py exists",
                                  "mutation record clean"])
def test_na_refused_when_done_when_builds_state(done):
    body = _na(FULL_SECTION, ["Writer"])
    probs = dc.section_problems("S9", body, done)
    assert len(probs) == 1 and "item 4 " in probs[0] and "n/a" in probs[0], probs


@pytest.mark.parametrize("field", ["One definition", "Audience", "Shared files"])
def test_na_only_for_items_4_to_7(field):
    body = _na(FULL_SECTION, [field])
    assert any("only items 4-7" in p for p in dc.section_problems("S9", body, "report exists"))


def test_items_owned_elsewhere_are_not_rechecked_here():
    # 1 (Baseline), 2 (Workarounds), 8 (rule 8) are verified by launch_swarm; one check each.
    assert {i.n for i in dc.launch_fields()} == {3, 4, 5, 6, 7, 9, 10, 11, 12, 13}


# --- item 7: mutation-record and the landing check ------------------------------------------

import hashlib  # noqa: E402
import os  # noqa: E402
import time  # noqa: E402

TARGET_SRC = "def f(x):\n    return x + 1\n"


def _g(repo, *args):
    r = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.fixture
def repo(tmp_path):
    """main with tools/t.py; branch feat changes it and its test. Records go to tmp/main."""
    r = tmp_path / "wt"
    (r / "tools").mkdir(parents=True)
    (r / "tests").mkdir()
    _g(r, "init", "-q", "-b", "main")
    _g(r, "config", "user.email", "t@example.com")
    _g(r, "config", "user.name", "t")
    (r / "tools" / "t.py").write_text("def f(x):\n    return x\n")
    (r / "tests" / "test_t.py").write_text("def test_f(): pass\n")
    _g(r, "add", "-A")
    _g(r, "commit", "-qm", "base")
    _g(r, "checkout", "-qb", "feat")
    (r / "tools" / "t.py").write_text(TARGET_SRC)
    _g(r, "commit", "-qam", "feat")
    return r


def _main_root(repo):
    return repo.parent / "main"


_DROP = object()   # _mc_json(repo, key=_DROP) removes key from the run JSON


def _mc_json(repo, **over):
    d = {"status": "ok", "target": str(repo / "tools" / "t.py"), "killed": 4, "survived": 0,
         "allowlisted": 1, "survivors": [], "unfinished": 0, "target_matched_head_at_start": True,
         "tests": [str(repo / "tests" / "test_t.py")],
         # What a clean --isolation run writes (C3: landing refuses a record without it).
         "isolation_failures": []}
    d.update(over)
    for k in [k for k, v in d.items() if v is _DROP]:
        del d[k]
    p = repo.parent / "mc.json"
    p.write_text(json.dumps(d))
    return p


def _hand_json(repo, rows=None, **over):
    blob = (repo / "tools" / "t.py").read_bytes()
    rows = rows if rows is not None else [
        {"id": "B", "old": None, "new": None, "cmd": "pytest tests/test_t.py", "rc": 0, "verdict": "baseline_pass"},
        {"id": "M0", "old": "def f(x):", "new": "raise SystemExit\ndef f(x):", "cmd": "pytest tests/test_t.py", "rc": 1, "verdict": "red_control"},
        {"id": "M1", "old": "x + 1", "new": "x - 1", "cmd": "pytest tests/test_t.py", "rc": 1, "verdict": "killed"},
        {"id": "M2", "old": "return", "new": "return 0 or", "cmd": "pytest tests/test_t.py", "rc": 1, "verdict": "killed"},
    ]
    d = {"kind": "hand-mutation", "target": "tools/t.py", "tip": _g(repo, "rev-parse", "HEAD"),
         "target_sha256_before": hashlib.sha256(blob).hexdigest(),
         "target_sha256_after": hashlib.sha256(blob).hexdigest(), "rows": rows}
    d.update(over)
    p = repo.parent / "hand.json"
    p.write_text(json.dumps(d))
    return p


def _rec(repo, src):
    return dc.mutation_record(repo, "feat", src, _main_root(repo))


def _land(repo):
    tip = _g(repo, "rev-parse", "feat")
    return dc.landing_mutation_problems(_main_root(repo), repo, "feat", tip, "main")


def test_mutation_check_record_counts_from_the_file(repo):
    row = _rec(repo, _mc_json(repo))
    assert (row["killed"], row["survived"], row["explained"], row["unexplained"]) == (4, 0, 1, 0)
    assert row["target"] == "tools/t.py" and row["tests"] == ["tests/test_t.py"]
    assert row["commit"] == _g(repo, "rev-parse", "HEAD")
    assert row["tree"] == _g(repo, "rev-parse", "HEAD^{tree}")
    assert len(dc._read_records(dc.records_path(_main_root(repo), "feat"))) == 1


def test_hand_record_counts_from_verdicts(repo):
    row = _rec(repo, _hand_json(repo))
    assert (row["kind"], row["mutants"], row["killed"], row["unexplained"]) == ("hand", 2, 2, 0)
    assert row["tests"] == ["tests/test_t.py"]


@pytest.mark.parametrize("over,needle", [
    ({"status": "error"}, "status"),
    ({"status": "isolation_unmeasured", "isolation_timed_out": ["tests/test_t.py"]}, "status"),
    ({"status": "isolation_failed", "isolation_failures": ["tests/test_t.py"]}, "status"),
    # iso-only-1220: an isolation-only run measured no mutant, so it is never a record
    ({"status": "isolation_only", "killed": 0}, "status"),
    ({"survived": 1}, "survivors list"),
    ({"target_matched_head_at_start": False}, "matching HEAD"),
    ({"killed": "4"}, "integer"),
])
def test_bad_mutation_check_json_refused(repo, over, needle):
    with pytest.raises(dc.RowError) as e:
        _rec(repo, _mc_json(repo, **over))
    assert needle in str(e.value)
    assert not dc.records_path(_main_root(repo), "feat").exists()


def test_mutation_check_json_older_than_target_commit_refused(repo):
    p = _mc_json(repo)
    old = time.time() - 3600 * 24 * 365
    os.utime(p, (old, old))
    with pytest.raises(dc.RowError) as e:
        _rec(repo, p)
    assert "another tree" in str(e.value)


def _hrows(**change):
    rows = [
        {"id": "B", "old": None, "new": None, "cmd": "pytest tests/test_t.py", "rc": 0, "verdict": "baseline_pass"},
        {"id": "M1", "old": "x + 1", "new": "x - 1", "cmd": "pytest tests/test_t.py", "rc": 1, "verdict": "killed"},
    ]
    rows[1].update(change)
    return rows


@pytest.mark.parametrize("rows,needle", [
    (_hrows(verdict="killed", rc=0), "does not follow"),
    (_hrows(verdict="survived", rc=1), "does not follow"),
    (_hrows(verdict="baseline_red"), "malformed"),
    (_hrows(rc="1"), "malformed"),
    (_hrows(old="not in file"), "old text"),
    (_hrows(new="x + 1"), "equals old"),
    (_hrows()[1:], "baseline_pass"),
    (_hrows()[:1], "no mutant rows"),
    ([], "no rows"),
    ([{"id": "B", "old": None, "cmd": "c", "rc": 1, "verdict": "baseline_pass"}] + _hrows()[1:], "does not follow"),
    ([{"id": "M0", "old": "def f", "new": "x", "cmd": "c", "rc": 0, "verdict": "red_control"}] + _hrows(), "does not follow"),
])
def test_bad_hand_json_refused(repo, rows, needle):
    with pytest.raises(dc.RowError) as e:
        _rec(repo, _hand_json(repo, rows=rows))
    assert needle in str(e.value)


def test_hand_json_not_restored_refused(repo):
    with pytest.raises(dc.RowError) as e:
        _rec(repo, _hand_json(repo, target_sha256_after="0" * 64))
    assert "restored" in str(e.value)


def test_hand_json_tip_outside_history_refused(repo):
    with pytest.raises(dc.RowError) as e:
        _rec(repo, _hand_json(repo, tip="1" * 40))
    assert "another tree" in str(e.value)


def test_hand_json_target_changed_since_tip_refused(repo):
    p = _hand_json(repo)
    (repo / "tools" / "t.py").write_text(TARGET_SRC + "# more\n")
    _g(repo, "commit", "-qam", "later")
    with pytest.raises(dc.RowError) as e:
        _rec(repo, p)
    assert "another tree" in str(e.value)


def test_explained_survivor_is_not_unexplained(repo):
    rows = _hrows(rc=0, verdict="survived", reason="equivalent: x+1 vs x-1 never read")
    row = _rec(repo, _hand_json(repo, rows=rows))
    assert (row["survived"], row["explained"], row["unexplained"]) == (1, 1, 0)
    rows = _hrows(rc=0, verdict="survived")
    assert _rec(repo, _hand_json(repo, rows=rows))["unexplained"] == 1


def test_record_refused_off_the_branch_tip(repo):
    _g(repo, "checkout", "-q", "main")
    with pytest.raises(dc.RowError) as e:
        _rec(repo, _mc_json(repo))
    assert e.value.field == "branch"


def test_cli_mutation_record_writes_row(repo):
    r = subprocess.run([sys.executable, str(TOOL), "mutation-record", "--branch", "feat",
                        "--from", str(_mc_json(repo)), "--worktree", str(repo),
                        "--main", str(_main_root(repo))], capture_output=True, text=True,
                       env=os.environ | {"JOBSEARCH_LOCK_DIR": str(repo.parent / "l")})
    assert r.returncode == 0, r.stdout + r.stderr
    assert json.loads(r.stdout)["row"]["killed"] == 4
    bad = subprocess.run([sys.executable, str(TOOL), "mutation-record", "--branch", "feat",
                          "--from", str(repo.parent / "missing.json"), "--worktree", str(repo),
                          "--main", str(_main_root(repo))], capture_output=True, text=True)
    assert bad.returncode == 2 and json.loads(bad.stdout)["field"] == "from"


# landing

def test_landing_refuses_branch_with_no_record(repo):
    out = _land(repo)
    assert not out["ok"] and "no mutation record" in out["problems"][0]


def test_landing_passes_with_clean_record(repo):
    _rec(repo, _mc_json(repo))
    out = _land(repo)
    assert out["ok"], out
    assert out["notes"] == []


def test_landing_refuses_unexplained_survivor(repo):
    _rec(repo, _mc_json(repo, survived=1, survivors=[{"line": 2}]))
    out = _land(repo)
    assert not out["ok"] and "unexplained" in out["problems"][0]


def test_landing_refuses_unfinished_mutants(repo):
    _rec(repo, _mc_json(repo, unfinished=2))
    assert not _land(repo)["ok"]


def test_landing_latest_record_per_target_wins(repo):
    _rec(repo, _mc_json(repo, survived=1, survivors=[{}]))
    _rec(repo, _mc_json(repo))
    assert _land(repo)["ok"]


def test_landing_refuses_when_target_changed_after_record(repo):
    _rec(repo, _mc_json(repo))
    (repo / "tools" / "t.py").write_text(TARGET_SRC + "# fix\n")
    _g(repo, "commit", "-qam", "review fix")
    out = _land(repo)
    assert not out["ok"] and "changed since" in out["problems"][0]


def test_landing_refuses_when_tests_changed_after_record(repo):
    _rec(repo, _mc_json(repo))
    (repo / "tests" / "test_t.py").write_text("def test_f(): assert True\n")
    _g(repo, "commit", "-qam", "test change")
    assert not _land(repo)["ok"]


def test_landing_keeps_record_when_other_files_change(repo):
    _rec(repo, _mc_json(repo))
    (repo / "README.md").write_text("docs\n")
    _g(repo, "add", "README.md")
    _g(repo, "commit", "-qm", "docs")
    assert _land(repo)["ok"]


def test_landing_refuses_record_from_another_history_with_other_content(repo):
    _rec(repo, _mc_json(repo))
    _g(repo, "reset", "-q", "--hard", "HEAD~1")
    (repo / "tools" / "t.py").write_text(TARGET_SRC + "# differs\n")
    _g(repo, "commit", "-qam", "rewritten")
    out = _land(repo)
    assert not out["ok"] and "changed since" in out["problems"][0]


def test_landing_keeps_record_from_another_history_with_same_content(repo):
    # Content decides, not ancestry (org 9f, 2026-11-28): the same bytes were measured.
    _rec(repo, _mc_json(repo))
    _g(repo, "reset", "-q", "--hard", "HEAD~1")
    (repo / "tools" / "t.py").write_text(TARGET_SRC)
    _g(repo, "commit", "-qam", "rewritten")
    assert _land(repo)["ok"]


def _add_u(repo, text="X = 1\n"):
    (repo / "tools" / "u.py").write_text(text)
    _g(repo, "add", "tools/u.py")
    _g(repo, "commit", "-qm", "u")


def test_landing_refuses_changed_tool_without_record_or_reason(repo):
    _add_u(repo)
    _rec(repo, _mc_json(repo))
    out = _land(repo)
    assert not out["ok"]
    assert out["problems"] == ["item 7: tools/u.py changed with no mutation record of its own and "
                               "no not_mutated reason (org 9f ruling, 2026-11-28)"]


def test_landing_accepts_not_mutated_with_reason_and_prints_it(repo):
    _add_u(repo)
    dc.mutation_record(repo, "feat", _mc_json(repo), _main_root(repo),
                       {"tools/u.py": "constant only, no branch"})
    out = _land(repo)
    assert out["ok"], out
    assert out["notes"] == ["item 7: tools/u.py not mutated: constant only, no branch"]


def test_not_mutated_reason_voided_by_a_later_change(repo):
    _add_u(repo)
    dc.mutation_record(repo, "feat", _mc_json(repo), _main_root(repo), {"tools/u.py": "constant only"})
    _add_u(repo, "X = 2\n")
    out = _land(repo)
    assert not out["ok"] and "changed since its not_mutated reason" in out["problems"][0]
    assert out["notes"] == []          # a voided reason is not also printed as accepted


@pytest.mark.parametrize("arg", ["tools/u.py=", "tools/u.py=   ", "tools/u.py", "u.py=docs",
                                 "tools/u.md=docs"])
def test_not_mutated_without_reason_or_bad_path_refused(arg):
    with pytest.raises(dc.RowError) as e:
        dc.parse_not_mutated([arg])
    assert e.value.field == "not_mutated"


def test_not_mutated_empty_reason_refused_in_process(repo):
    with pytest.raises(dc.RowError):
        dc.mutation_record(repo, "feat", _mc_json(repo), _main_root(repo), {"tools/u.py": " "})
    assert not dc.records_path(_main_root(repo), "feat").exists()


def test_cli_not_mutated_flag(repo):
    _add_u(repo)
    r = subprocess.run([sys.executable, str(TOOL), "mutation-record", "--branch", "feat",
                        "--from", str(_mc_json(repo)), "--worktree", str(repo),
                        "--main", str(_main_root(repo)), "--not-mutated", "tools/u.py=docstring only"],
                       capture_output=True, text=True,
                       env=os.environ | {"JOBSEARCH_LOCK_DIR": str(repo.parent / "l")})
    assert r.returncode == 0, r.stdout + r.stderr
    assert json.loads(r.stdout)["row"]["not_mutated"] == {"tools/u.py": "docstring only"}
    assert _land(repo)["ok"]


def test_landing_branch_without_tools_python_needs_no_record(repo):
    _g(repo, "checkout", "-q", "main")
    _g(repo, "checkout", "-qb", "docs")
    (repo / "README.md").write_text("docs\n")
    _g(repo, "add", "README.md")
    _g(repo, "commit", "-qm", "docs")
    tip = _g(repo, "rev-parse", "docs")
    assert dc.landing_mutation_problems(_main_root(repo), repo, "docs", tip, "main")["ok"]


# --- evaluate ---------------------------------------------------------------------------------

def _filled_brief(tmp_path, drop_field=None):
    import re
    import test_launch_swarm as tls
    t = tls.filled_template()
    if drop_field:
        t = re.sub(rf"^- \*\*{re.escape(drop_field)}:\*\*.*\n", "", t, flags=re.M)
    d = tmp_path / "output" / "overnight-010126"
    d.mkdir(parents=True, exist_ok=True)
    ws = tmp_path / "data" / "workstreams"
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "filled.md").write_text("# filled\n")
    p = d / "brief.md"
    p.write_text(t)
    return p


def test_evaluate_brief_all_items_pass_on_the_filled_template(tmp_path):
    rep = dc.evaluate_brief(_filled_brief(tmp_path))
    assert rep["sections"] == 1
    assert {n: (v["pass"], v["of"]) for n, v in rep["items"].items()} == {n: (1, 1) for n in range(1, 14)}


@pytest.mark.parametrize("field,n", [("Writer", 4), ("Audience", 9), ("Baseline", 1), ("Workarounds", 2)])
def test_evaluate_brief_names_the_missing_item(tmp_path, field, n):
    rep = dc.evaluate_brief(_filled_brief(tmp_path, field))
    assert (rep["items"][n]["pass"], rep["items"][n]["of"]) == (0, 1)
    assert rep["items"][n]["fails"]
    others = {k: v["pass"] for k, v in rep["items"].items() if k != n}
    assert set(others.values()) == {1}, others


def test_evaluate_shadow_counts_catches_misses_and_none(tmp_path):
    f = tmp_path / "s.jsonl"
    rows = [{"item": 7}, {"item": 7}, {"item": 4}, {"item": 3}, {"item": "none"}, {"item": "none"}]
    f.write_text("".join(json.dumps(r) + "\n" for r in rows) + "garbage\n")
    rep = dc.evaluate_shadow(f)
    assert (rep["rows"], rep["tagged_none"]) == (6, 2)
    assert rep["items"][7]["tagged"] == 2 and rep["items"][4]["tagged"] == 1
    assert rep["catches"] == 4 and rep["misses"] == 2
    assert rep["catch_rate"].endswith(
        "| population 6 | included 4 | excluded: tagged to an item with no built check 0, "
        "tagged none 2, no valid item 0")


def test_evaluate_shadow_catch_rate_names_every_exclusion(tmp_path, monkeypatch):
    # count_report's line must conserve: item 3 unbuilt, two none, one unknown item.
    monkeypatch.setattr(dc, "verified", lambda n: n != 3)
    f = tmp_path / "s.jsonl"
    rows = [{"item": 7}, {"item": 4}, {"item": 3}, {"item": "none"}, {"item": "none"}, {"item": 99}]
    f.write_text("".join(json.dumps(r) + "\n" for r in rows))
    rep = dc.evaluate_shadow(f)
    assert rep["catch_rate"] == (
        f"scope: shadow rows in {f}; included = tagged to an item with a built check "
        f"(a launch field, or a landing check: items {sorted(dc.LANDING_VERIFIERS)}) "
        "| population 6 | included 2 | excluded: tagged to an item with no built check 1, "
        "tagged none 2, no valid item 1")
    assert (rep["catches"], rep["misses"]) == (2, 4)


@pytest.mark.parametrize("text,want", [
    ("Organizer: job-search-x [ab12]\nOrganizer: other", "job-search-x [ab12]"),
    ("Note\nOrganizer:   spaced  \r\n", "spaced"),
    ("Organizer:\nOrganizer: later", None),  # the first line decides, as before
    ("  Organizer: indented\nxOrganizer: glued", None),
    ("organizer: lower", None),
    ("", None),
])
def test_header_reads_the_first_line_with_the_prefix(text, want):
    assert dc._header(text, "Organizer") == want


def test_verified_marks_landing_only_items_unbuilt_except_7(monkeypatch):
    assert dc.verified(7) and dc.verified(4) and dc.verified(1)
    monkeypatch.setattr(dc, "LANDING_VERIFIERS", {})
    assert dc.verified(7)  # still has a launch field
    monkeypatch.setattr(dc, "ITEMS", tuple(i if i.n != 7 else dc.Item(7, "x", "x", ("landing",)) for i in dc.ITEMS))
    monkeypatch.setattr(dc, "BY_N", {i.n: i for i in dc.ITEMS})
    assert not dc.verified(7)


def test_evaluate_branch_reports_item_7_and_unbuilt_items(repo):
    rep = dc.evaluate_branch(_main_root(repo), repo, "feat", "main")
    assert rep["items"][7]["ok"] is False
    for n in (3, 5, 6):
        assert rep["items"][n]["ok"] is None and rep["items"][n]["notes"] == ["no landing verifier built"]


def test_cli_evaluate_needs_an_input():
    r = _run("evaluate")
    assert r.returncode == 2 and json.loads(r.stdout)["status"] == "refused"


def test_cli_evaluate_shadow(tmp_path):
    f = tmp_path / "s.jsonl"
    f.write_text(json.dumps({"item": 7}) + "\n")
    r = _run("evaluate", "--shadow", str(f))
    assert r.returncode == 0
    assert json.loads(r.stdout)["shadow"]["catches"] == 1


# --- rebase keeps a record valid; content decides (S2's finding via org 9f, 2026-11-28) -------

def _rebase_onto_unrelated(repo):
    """Put an unrelated commit on main and rebase feat onto it: every feat commit restamped."""
    before = _g(repo, "rev-parse", "feat")
    _g(repo, "checkout", "-q", "main")
    (repo / "NOTES.md").write_text("unrelated\n")
    _g(repo, "add", "NOTES.md")
    _g(repo, "commit", "-qm", "unrelated")
    _g(repo, "checkout", "-q", "feat")
    time.sleep(2)  # committer times move forward by whole seconds, as a real later rebase does
    _g(repo, "rebase", "-q", "main")
    assert _g(repo, "rev-parse", "feat") != before
    return before


def _age(p, seconds=5):
    t = time.time() - seconds
    os.utime(p, (t, t))
    return p


def test_mc_run_from_before_a_rebase_records_with_run_commit(repo):
    run = _mc_json(repo)
    old = _rebase_onto_unrelated(repo)
    old_ct = int(_g(repo, "log", "-1", "--format=%ct", old))
    new_ct = int(_g(repo, "log", "-1", "--format=%ct", "HEAD"))
    assert new_ct >= old_ct + 1
    os.utime(run, (old_ct + 0.5, old_ct + 0.5))  # after the original commit, before the restamp
    with pytest.raises(dc.RowError):
        _rec(repo, run)                                   # HEAD's restamped time: refused
    row = dc.mutation_record(repo, "feat", run, _main_root(repo), run_commit=old)
    assert row["run_commit"] == old and row["commit"] == _g(repo, "rev-parse", "HEAD")


def test_mc_run_commit_with_a_different_target_is_refused(repo):
    run = _mc_json(repo)
    old = _g(repo, "rev-parse", "HEAD")
    (repo / "tools" / "t.py").write_text(TARGET_SRC.replace("1", "2"))
    _g(repo, "commit", "-qam", "one byte")
    with pytest.raises(dc.RowError) as e:
        dc.mutation_record(repo, "feat", run, _main_root(repo), run_commit=old)
    assert "tools/t.py" in str(e.value) and "another tree" in str(e.value)


def test_mc_run_commit_with_a_different_test_file_is_refused(repo):
    run = _mc_json(repo)
    old = _g(repo, "rev-parse", "HEAD")
    (repo / "tests" / "test_t.py").write_text("def test_f(): assert 1\n")
    _g(repo, "commit", "-qam", "test change")
    with pytest.raises(dc.RowError) as e:
        dc.mutation_record(repo, "feat", run, _main_root(repo), run_commit=old)
    assert "tests/test_t.py" in str(e.value)


def test_mc_run_commit_must_exist(repo):
    with pytest.raises(dc.RowError):
        dc.mutation_record(repo, "feat", _mc_json(repo), _main_root(repo), run_commit="1" * 40)


def test_mc_run_older_than_its_run_commit_is_refused(repo):
    run = _age(_mc_json(repo), 3600 * 24 * 365)
    with pytest.raises(dc.RowError) as e:
        dc.mutation_record(repo, "feat", run, _main_root(repo), run_commit=_g(repo, "rev-parse", "HEAD"))
    assert "older" in str(e.value)


def test_hand_record_survives_a_rebase(repo):
    p = _hand_json(repo)                       # tip = feat before the rebase
    _rebase_onto_unrelated(repo)
    row = _rec(repo, p)
    assert row["killed"] == 2


def test_hand_record_with_a_changed_test_file_is_refused(repo):
    p = _hand_json(repo)
    (repo / "tests" / "test_t.py").write_text("def test_f(): assert 1\n")
    _g(repo, "commit", "-qam", "test change")
    with pytest.raises(dc.RowError) as e:
        _rec(repo, p)
    assert "tests/test_t.py" in str(e.value)


def test_landing_keeps_a_record_across_a_rebase(repo):
    _rec(repo, _mc_json(repo))
    _rebase_onto_unrelated(repo)
    out = _land(repo)
    assert out["ok"], out


def test_landing_keeps_a_not_mutated_reason_across_a_rebase(repo):
    _add_u(repo)
    dc.mutation_record(repo, "feat", _mc_json(repo), _main_root(repo), {"tools/u.py": "constant only"})
    _rebase_onto_unrelated(repo)
    assert _land(repo)["ok"]


def test_landing_refuses_a_record_whose_commit_is_gone(repo):
    _rec(repo, _mc_json(repo))
    path = dc.records_path(_main_root(repo), "feat")
    row = json.loads(path.read_text())
    row["commit"] = "1" * 40
    path.write_text(json.dumps(row) + "\n")
    out = _land(repo)
    assert not out["ok"] and "does not resolve" in out["problems"][0]


# --- survivors of run 1 (output/analysis/112826-s1-mutation-design_checklist-df18d962.json) ---

def test_main_items_in_process(capsys):
    assert dc.main(["items"]) == 0
    items = json.loads(capsys.readouterr().out)
    assert [i["n"] for i in items] == list(range(1, 14))


def test_main_record_in_process_returns_zero(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("JOBSEARCH_LOCK_DIR", str(tmp_path / "l"))
    f = tmp_path / "sub" / "dir" / "s.jsonl"            # parent does not exist yet
    assert dc.main(["record", *_good(f)]) == 0
    assert len(_rows(f)) == 1
    assert dc.main(["record", *_good(tmp_path / "x.md")]) == 2


def test_main_mutation_record_in_process_returns_zero(repo, monkeypatch, capsys):
    monkeypatch.setenv("JOBSEARCH_LOCK_DIR", str(repo.parent / "l"))
    rc = dc.main(["mutation-record", "--branch", "feat", "--from", str(_mc_json(repo)),
                  "--worktree", str(repo), "--main", str(_main_root(repo))])
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["status"] == "ok"


def test_main_evaluate_shadow_only(tmp_path, capsys):
    f = tmp_path / "s.jsonl"
    f.write_text(json.dumps({"item": 3}) + "\n")
    assert dc.main(["evaluate", "--shadow", str(f)]) == 0
    rep = json.loads(capsys.readouterr().out)
    assert set(rep) == {"status", "shadow"}


def test_main_evaluate_brief_only(tmp_path, capsys):
    assert dc.main(["evaluate", "--brief", str(_filled_brief(tmp_path))]) == 0
    rep = json.loads(capsys.readouterr().out)
    assert set(rep) == {"status", "brief"} and rep["brief"]["sections"] == 1


def test_main_evaluate_branch_uses_repo_base_and_main(repo, capsys):
    dc.mutation_record(repo, "feat", _mc_json(repo), _main_root(repo))
    assert dc.main(["evaluate", "--branch", "feat", "--repo", str(repo), "--base", "main",
                    "--main", str(_main_root(repo))]) == 0
    rep = json.loads(capsys.readouterr().out)
    assert set(rep) == {"status", "branches"}
    b = rep["branches"][0]
    assert b["tip"] == _g(repo, "rev-parse", "feat")
    assert b["items"]["7"]["ok"] is True and b["items"]["7"]["records"] == 1


def test_main_evaluate_branch_against_a_base_with_the_change_needs_no_record(repo, capsys):
    # --base is used: measured against feat itself, the branch changes nothing in tools/.
    assert dc.main(["evaluate", "--branch", "feat", "--repo", str(repo), "--base", "feat",
                    "--main", str(_main_root(repo))]) == 0
    assert json.loads(capsys.readouterr().out)["branches"][0]["items"]["7"]["ok"] is True


def test_non_finding_row_has_no_severity_key():
    row = dc.validate_row(kind="refusal", section="S1", item="7", source="412a86eb",
                          what="x", severity=None)
    assert "severity" not in row


def test_rowerror_message_is_exactly_the_message():
    e = dc.RowError("file", "the message")
    assert str(e) == "the message" and e.field == "file"


def test_blank_lines_in_an_existing_shadow_file_are_allowed(tmp_path):
    f = tmp_path / "s.jsonl"
    f.write_text(json.dumps({"a": 1}) + "\n\n   \n")
    assert _run("record", *_good(f), env_lock=tmp_path / "l").returncode == 0


def test_rel_paths(tmp_path):
    wt = tmp_path / "wt"
    (wt / "tests").mkdir(parents=True)
    assert dc._rel(str(wt / "tests" / "test_x.py"), wt) == "tests/test_x.py"
    assert dc._rel("/elsewhere/clone/tests/scripts/test_y.py", wt) == "tests/scripts/test_y.py"
    assert dc._rel("/elsewhere/tools/z.py", wt) == "/elsewhere/tools/z.py"
    assert dc._rel("tools/z.py", wt) == "tools/z.py"


def test_run_commit_that_does_not_resolve_names_the_field(repo):
    with pytest.raises(dc.RowError) as e:
        dc.mutation_record(repo, "feat", _mc_json(repo), _main_root(repo), run_commit="1" * 40)
    assert e.value.field == "run_commit"


def test_target_missing_at_run_commit(repo):
    base = _g(repo, "rev-parse", "main")
    _g(repo, "checkout", "-q", "main")
    _g(repo, "checkout", "-qb", "feat2")
    (repo / "tools" / "new.py").write_text("Y = 1\n")
    _g(repo, "add", "tools/new.py")
    _g(repo, "commit", "-qm", "new")
    run = _mc_json(repo, target=str(repo / "tools" / "new.py"))
    with pytest.raises(dc.RowError) as e:
        dc.mutation_record(repo, "feat2", run, _main_root(repo), run_commit=base)
    assert "does not exist at run commit" in str(e.value)


@pytest.mark.parametrize("tip,needle", [("abc", "40-hex"), ("1" * 40, "does not resolve")])
def test_hand_tip_checks_name_their_cause(repo, tip, needle):
    with pytest.raises(dc.RowError) as e:
        _rec(repo, _hand_json(repo, tip=tip))
    assert needle in str(e.value)


def test_hand_target_missing_at_head(repo):
    with pytest.raises(dc.RowError) as e:
        _rec(repo, _hand_json(repo, target="tools/missing.py"))
    assert "does not exist at HEAD" in str(e.value)


def test_run_file_that_is_not_an_object_is_refused(repo):
    p = repo.parent / "list.json"
    p.write_text("[1, 2]")
    with pytest.raises(dc.RowError) as e:
        _rec(repo, p)
    assert "not a JSON object" in str(e.value)


def test_read_records_skips_garbage_and_incomplete_rows(tmp_path):
    p = tmp_path / "r.jsonl"
    good = {"target": "tools/t.py", "commit": "a" * 40}
    p.write_text("garbage\n" + json.dumps({"target": "tools/t.py"}) + "\n[1]\n" + json.dumps(good) + "\n")
    assert dc._read_records(p) == [good]
    assert dc._read_records(tmp_path / "none.jsonl") == []


def test_landing_no_record_is_one_exact_problem(repo):
    out = _land(repo)
    assert out["problems"] == ["item 7: no mutation record for feat in output/analysis/mutation-records/; "
                               "run design_checklist.py mutation-record --branch feat --from <run json> "
                               "in its worktree"]


def test_landing_unresolved_commit_is_one_problem(repo):
    _rec(repo, _mc_json(repo))
    path = dc.records_path(_main_root(repo), "feat")
    row = json.loads(path.read_text())
    row["commit"] = "1" * 40
    path.write_text(json.dumps(row) + "\n")
    assert len(_land(repo)["problems"]) == 1


def test_landing_hand_written_empty_reason_is_one_problem(repo):
    _add_u(repo)
    _rec(repo, _mc_json(repo))
    path = dc.records_path(_main_root(repo), "feat")
    row = json.loads(path.read_text())
    row["not_mutated"] = {"tools/u.py": "  "}
    path.write_text(json.dumps(row) + "\n")
    out = _land(repo)
    assert len(out["problems"]) == 1 and "no not_mutated reason" in out["problems"][0]


def test_evaluate_branch_reports_only_landing_items(repo):
    rep = dc.evaluate_branch(_main_root(repo), repo, "feat", "main")
    assert set(rep["items"]) == {3, 5, 6, 7}
    assert rep["tip"] == _g(repo, "rev-parse", "feat")
    assert dc.evaluate_branch(_main_root(repo), repo, "nope", "main")["tip"] is None


def test_audience_na_is_exactly_one_problem():
    body = _na(FULL_SECTION, ["Audience"])
    assert len(dc.section_problems("S9", body, "report exists")) == 1


def test_evaluate_shadow_skips_non_object_lines(tmp_path):
    f = tmp_path / "s.jsonl"
    f.write_text("[1]\n\n" + json.dumps({"item": 7}) + "\n")
    assert dc.evaluate_shadow(f)["rows"] == 1


def test_rel_resolves_relative_paths_against_the_worktree(tmp_path, monkeypatch):
    wt = tmp_path / "wt"
    (wt / "tools").mkdir(parents=True)
    monkeypatch.chdir(tmp_path)                       # cwd is NOT the worktree
    assert dc._rel("a/../tools/z.py", wt) == "tools/z.py"
    assert dc._rel("./tests/x.py", wt) == "tests/x.py"


# --- Grok r1 F1 (P0): a run recorded after a later test-only commit -------------------------

def test_run_recorded_after_a_test_only_commit_is_refused(repo):
    run = _mc_json(repo)                       # the run measured the old tests
    time.sleep(1.1)
    (repo / "tests" / "test_t.py").write_text("def test_f(): assert 2\n")
    _g(repo, "commit", "-qam", "tests after the run")
    with pytest.raises(dc.RowError) as e:
        _rec(repo, run)                        # default --run-commit HEAD
    assert "older than the last commit" in str(e.value)
    assert not dc.records_path(_main_root(repo), "feat").exists()


# --- Fable r1 F4 and F6 (silent passes; org 1e ruling) --------------------------------------

def test_landing_fails_closed_when_the_diff_cannot_run(repo):
    _rec(repo, _mc_json(repo))
    out = dc.landing_mutation_problems(_main_root(repo), repo, "feat",
                                       _g(repo, "rev-parse", "feat"), "no-such-base")
    assert not out["ok"]
    assert any("could not list" in p for p in out["problems"]), out


def test_record_after_a_last_line_without_newline_keeps_both_rows(tmp_path):
    f = tmp_path / "s.jsonl"
    f.write_text(json.dumps({"a": 1}))              # no trailing newline
    assert _run("record", *_good(f), env_lock=tmp_path / "l").returncode == 0
    lines = f.read_text().splitlines()
    assert len(lines) == 2 and json.loads(lines[0]) == {"a": 1}
    assert json.loads(lines[1])["kind"] == "refusal"


def test_mutation_record_after_a_last_line_without_newline_keeps_both_rows(repo):
    # Grok r2 F3 / Fable r2 F7: the second writer needs the same guard as record.
    path = dc.records_path(_main_root(repo), "feat")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"target": "tools/old.py", "commit": "a" * 40}))   # no newline
    _rec(repo, _mc_json(repo))
    rows = dc._read_records(path)
    assert [r["target"] for r in rows] == ["tools/old.py", "tools/t.py"]


def test_cli_landing_check_prints_the_landing_result(repo):
    tip = _g(repo, "rev-parse", "feat")
    r = subprocess.run([sys.executable, str(TOOL), "landing-check", "--main", str(_main_root(repo)),
                        "--worktree", str(repo), "--branch", "feat", "--tip", tip, "--base", "main"],
                       capture_output=True, text=True)
    assert r.returncode == 1
    assert json.loads(r.stdout)["problems"][0].startswith("item 7: no mutation record for feat")
    _rec(repo, _mc_json(repo))
    r = subprocess.run([sys.executable, str(TOOL), "landing-check", "--main", str(_main_root(repo)),
                        "--worktree", str(repo), "--branch", "feat", "--tip", tip, "--base", "main"],
                       capture_output=True, text=True)
    assert r.returncode == 0 and json.loads(r.stdout)["ok"] is True


@pytest.mark.parametrize("sep", [" ", " ", "\u0085"])
def test_line_separator_in_what_does_not_split_the_row(tmp_path, sep):
    # Fable r2 F4: written raw, these split the row under splitlines() and evaluate drops it.
    f = tmp_path / "s.jsonl"
    r = _run("record", *_good(f, **{"--what": f"before{sep}after"}), env_lock=tmp_path / "l")
    assert r.returncode == 0, r.stdout
    assert len(f.read_text().splitlines()) == 1
    assert dc.evaluate_shadow(f)["rows"] == 1


# --- Grok r3 F1 (org 1e: P1, fix): a conftest.py on the tests' paths changes what they check --

def _conftest(repo, rel, text):
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    _g(repo, "add", rel)
    _g(repo, "commit", "-qm", f"edit {rel}")


@pytest.mark.parametrize("rel", ["tests/conftest.py", "conftest.py"])
def test_landing_refuses_a_conftest_change_after_a_clean_record(repo, rel):
    _rec(repo, _mc_json(repo))
    _conftest(repo, rel, "import pytest\ncollect_ignore = ['test_t.py']\n")
    out = _land(repo)
    assert not out["ok"] and "changed since the record" in out["problems"][0], out


def test_record_refuses_a_conftest_change_between_run_commit_and_head(repo):
    run = _mc_json(repo)
    old = _g(repo, "rev-parse", "HEAD")
    _conftest(repo, "tests/conftest.py", "collect_ignore = ['test_t.py']\n")
    with pytest.raises(dc.RowError) as e:
        dc.mutation_record(repo, "feat", run, _main_root(repo), run_commit=old)
    assert "tests/conftest.py" in str(e.value)


def test_a_conftest_on_another_tree_does_not_void_the_record(repo):
    _rec(repo, _mc_json(repo))
    _conftest(repo, "docs/conftest.py", "X = 1\n")
    assert _land(repo)["ok"]


def test_conftest_paths_for_a_test_file():
    assert dc.conftest_paths(["tests/scripts/test_x.py"]) == [
        "tests/scripts/conftest.py", "tests/conftest.py", "conftest.py"]
    assert dc.conftest_paths([]) == []


def test_conftest_paths_terminates_on_an_absolute_path():
    # Fable r3 F4 (org 67: fix): Path('/').parent is '/', so the loop never ended and
    # mutation-record hung during validation, before it takes the records lock (Fable F3 on
    # e1dcf8a4 corrected an earlier claim that it held the lock). Run in a subprocess so a
    # hang fails the test instead of hanging the suite.
    code = ("import sys; sys.path.insert(0, 'tools'); import design_checklist as dc; "
            "print(dc.conftest_paths(['/elsewhere/z.py', 'tests/scripts/test_x.py']))")
    try:
        r = subprocess.run([sys.executable, "-c", code], cwd=str(ROOT), capture_output=True,
                           text=True, timeout=10)
    except subprocess.TimeoutExpired:
        pytest.fail("conftest_paths did not return within 10 s on an absolute path")
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == str(["tests/scripts/conftest.py", "tests/conftest.py", "conftest.py"])


@pytest.mark.parametrize("paths,want", [
    (["/elsewhere/z.py"], []),                                   # absolute: outside the repo
    (["/"], []),
    (["."], []),                                                  # no parent: nothing to load
    (["test_x.py"], ["conftest.py"]),
    (["tests/scripts/test_x.py"], ["tests/scripts/conftest.py", "tests/conftest.py", "conftest.py"]),
    (["tests/a/test_1.py", "tests/b/test_2.py"],
     ["tests/a/conftest.py", "tests/conftest.py", "conftest.py", "tests/b/conftest.py"]),
])
def test_conftest_walk_terminates_with_the_expected_parents(paths, want):
    # Org 67 (S1, 2026-11-28): the walk must end and return each test's parents for every
    # input. Run in a subprocess with a timeout so a non-terminating walk fails the test
    # instead of hanging the suite. Red by timeout on 732e4519 for the absolute inputs.
    code = ("import sys, json; sys.path.insert(0, 'tools'); import design_checklist as dc; "
            f"print(json.dumps(dc.conftest_paths({paths!r})))")
    try:
        r = subprocess.run([sys.executable, "-c", code], cwd=str(ROOT), capture_output=True,
                           text=True, timeout=10)
    except subprocess.TimeoutExpired:
        pytest.fail(f"conftest_paths did not return within 10 s for {paths!r}")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == want


# --- L28 (owner-approved 2026-11-29, swarm 112926b S8): every test INPUT voids a record ------
# A commit that edits a pytest config file or a helper module a mapped test imports changes
# what the tests check as surely as a conftest.py does, so it voids the record too.

@pytest.mark.parametrize("rel,text", [
    ("pytest.ini", "[pytest]\naddopts = -k 'not test_f'\n"),
    ("pyproject.toml", "[tool.pytest.ini_options]\naddopts = \"-k 'not test_f'\"\n"),
    ("setup.cfg", "[tool:pytest]\naddopts = -k 'not test_f'\n"),
    ("tox.ini", "[pytest]\naddopts = -k 'not test_f'\n"),
    ("tests/pytest.ini", "[pytest]\naddopts = -k 'not test_f'\n"),
    (".pytest.toml", "[pytest]\naddopts = [\"-k\", \"not test_f\"]\n"),
])
def test_landing_refuses_a_pytest_config_change_after_a_clean_record(repo, rel, text):
    _rec(repo, _mc_json(repo))
    _conftest(repo, rel, text)
    out = _land(repo)
    assert not out["ok"] and "changed since the record" in out["problems"][0], out


def _with_helper(repo):
    """test_t.py imports tests/helper_mod.py; committed on feat before the record."""
    (repo / "tests" / "helper_mod.py").write_text("EXPECTED = 2\n")
    (repo / "tests" / "test_t.py").write_text(
        "import helper_mod\n\ndef test_f():\n    assert helper_mod.EXPECTED\n")
    _g(repo, "add", "-A")
    _g(repo, "commit", "-qm", "helper")


def test_landing_refuses_an_imported_helper_change_after_a_clean_record(repo):
    _with_helper(repo)
    _rec(repo, _mc_json(repo))
    _conftest(repo, "tests/helper_mod.py", "EXPECTED = 0\n")
    out = _land(repo)
    assert not out["ok"] and "changed since the record" in out["problems"][0], out


def test_record_refuses_a_helper_change_between_run_commit_and_head(repo):
    _with_helper(repo)
    run = _mc_json(repo)
    old = _g(repo, "rev-parse", "HEAD")
    _conftest(repo, "tests/helper_mod.py", "EXPECTED = 0\n")
    with pytest.raises(dc.RowError) as e:
        dc.mutation_record(repo, "feat", run, _main_root(repo), run_commit=old)
    assert "tests/helper_mod.py" in str(e.value)


def test_a_helper_no_mapped_test_imports_does_not_void_the_record(repo):
    _rec(repo, _mc_json(repo))
    _conftest(repo, "tests/other_helper.py", "X = 1\n")
    assert _land(repo)["ok"]


def test_a_pytest_config_on_another_tree_does_not_void_the_record(repo):
    _rec(repo, _mc_json(repo))
    _conftest(repo, "docs/pytest.ini", "[pytest]\n")
    assert _land(repo)["ok"]


def test_test_inputs_names_config_and_helpers(repo):
    _with_helper(repo)
    _conftest(repo, "tests/pytest.ini", "[pytest]\n")   # prefix-matched: listed when present
    tip = _g(repo, "rev-parse", "HEAD")
    got = dc.record_test_inputs(repo, ["tests/test_t.py"], [tip])
    for want in ("tests/test_t.py", "tests/conftest.py", "conftest.py",
                 "pyproject.toml", "setup.cfg", "tox.ini", "tests/pytest.ini",
                 "tests/helper_mod.py"):
        assert want in got, (want, got)
    assert "tests/other_helper.py" not in got


# --- Target (c) (owner RULING 2026-11-29 14:28, swarm 112926b S8): item 12 checks ancestry ---
# Item 12 (clean_base) passed on the presence of a 'Clean base:' line. It now runs
# `git merge-base --is-ancestor <base> main` for every base a section or the Clean base line
# states ("from main <sha>", "from <branch> at <sha>", "from <sha>").

@pytest.fixture
def based(tmp_path):
    """main with two commits; side branch with one commit main does not contain."""
    r = tmp_path / "b"
    r.mkdir()
    _g(r, "init", "-q", "-b", "main")
    _g(r, "config", "user.email", "t@example.com")
    _g(r, "config", "user.name", "t")
    (r / "a").write_text("1")
    _g(r, "add", "-A")
    _g(r, "commit", "-qm", "one")
    on_main = _g(r, "rev-parse", "HEAD")
    _g(r, "checkout", "-qb", "side")
    (r / "a").write_text("2")
    _g(r, "commit", "-qam", "side")
    off_main = _g(r, "rev-parse", "HEAD")
    _g(r, "checkout", "-q", "main")
    return r, on_main, off_main


def test_item12_passes_a_section_base_that_is_on_main(based):
    r, on, _ = based
    body = f"- **Do:** branch `x` from main {on[:8]}; build it.\n"
    assert dc.base_problems(body, "S1", repo=r) == []


@pytest.mark.parametrize("phrase", ["from main {s}", "from land-x-1129 at {s}", "from {s}"])
def test_item12_fails_a_planted_base_not_on_main(based, phrase):
    r, _, off = based
    body = "- **Do:** branch `x` " + phrase.format(s=off[:8]) + ".\n"
    probs = dc.base_problems(body, "S1", repo=r)
    assert len(probs) == 1 and probs[0].startswith("S1: item 12 (clean_base): base "), probs
    assert "is not on main" in probs[0]


def test_item12_fails_a_base_that_does_not_resolve(based):
    r, _, _ = based
    probs = dc.base_problems("branch from main deadbeef0\n", "S2", repo=r)
    assert len(probs) == 1 and "does not resolve" in probs[0], probs


def test_item12_section_problems_runs_the_ancestry_check(based, monkeypatch):
    """Wiring: launch_swarm calls section_problems, so the check must run inside it."""
    r, _, off = based
    monkeypatch.setattr(dc, "REPO", r)
    body = f"- **Do:** branch `x` from main {off[:8]}.\n"
    assert any("item 12 (clean_base)" in p for p in dc.section_problems("S3", body, None))


def test_item12_run_problems_checks_the_clean_base_line(based, monkeypatch):
    r, on, off = based
    monkeypatch.setattr(dc, "REPO", r)
    good = f"Clean base: every section branches from main {on[:8]}.\n"
    bad = f"Clean base: every section branches from main {off[:8]}.\n"
    assert not [p for p in dc.run_problems(good) if p.startswith("item 12 ")]
    hit = [p for p in dc.run_problems(bad) if p.startswith("item 12 ")]
    assert len(hit) == 1 and "is not on main" in hit[0], hit


def test_item12_evaluate_counts_a_section_base_not_on_main(based, monkeypatch, tmp_path):
    r, _, off = based
    monkeypatch.setattr(dc, "REPO", r)
    brief = tmp_path / "brief.md"
    common = _g(ROOT, "rev-parse", "--path-format=absolute", "--git-common-dir")
    real = Path(common).parent / "output" / "swarm-112926b" / "brief.md"   # main checkout
    if not real.is_file():
        pytest.skip("needs a real brief to evaluate (gitignored output/)")
    text = real.read_text(encoding="utf-8").replace(
        "- **Requires:** none\n", f"- **Requires:** none; branch from main {off[:8]}\n", 1)
    brief.write_text(text, encoding="utf-8")
    fails = dc.evaluate_brief(brief)["items"][12]["fails"]
    assert any("is not on main" in f for f in fails), fails


# --- S4 Fable r1 F5 (routed by org 11, 2026-11-29): the run's own commit from its JSON ------
# mutation_check.run_identity (S4's mutcheck-hybrid-1129) adds "run_commit" and "blobs" to the
# run JSON. With --run-commit absent the record uses the JSON's run_commit, else HEAD as before,
# so the code works on main today (fields absent) and after S4 lands (fields present).

def _later_unrelated_commit(repo):
    (repo / "docs").mkdir(exist_ok=True)
    (repo / "docs" / "n.md").write_text("n\n")
    _g(repo, "add", "-A")
    _g(repo, "commit", "-qm", "unrelated")


def test_record_uses_the_run_commit_the_json_names(repo):
    run_at = _g(repo, "rev-parse", "HEAD")
    _later_unrelated_commit(repo)
    head = _g(repo, "rev-parse", "HEAD")
    assert head != run_at
    row = _rec(repo, _mc_json(repo, run_commit=run_at))
    assert row["run_commit"] == run_at


def test_record_without_a_json_run_commit_uses_head_as_before(repo):
    _later_unrelated_commit(repo)
    head = _g(repo, "rev-parse", "HEAD")
    row = _rec(repo, _mc_json(repo))
    assert row["run_commit"] == head


def test_an_explicit_run_commit_still_wins(repo):
    run_at = _g(repo, "rev-parse", "HEAD")
    _later_unrelated_commit(repo)
    head = _g(repo, "rev-parse", "HEAD")
    row = dc.mutation_record(repo, "feat", _mc_json(repo, run_commit=head), _main_root(repo),
                             run_commit=run_at)
    assert row["run_commit"] == run_at


def test_record_refuses_when_the_measured_target_blob_is_not_the_run_commits(repo):
    """blobs[target] is the content the run measured; a run over uncommitted edits names a
    blob the run commit does not hold, so the record would describe code nobody committed."""
    run_at = _g(repo, "rev-parse", "HEAD")
    with pytest.raises(dc.RowError) as e:
        _rec(repo, _mc_json(repo, run_commit=run_at, blobs={"tools/t.py": "0" * 40}))
    assert "blob" in str(e.value)


def test_record_accepts_a_matching_measured_blob(repo):
    run_at = _g(repo, "rev-parse", "HEAD")
    blob = _g(repo, "rev-parse", f"{run_at}:tools/t.py")
    row = _rec(repo, _mc_json(repo, run_commit=run_at, blobs={"tools/t.py": blob}))
    assert row["run_commit"] == run_at


# --- Fable r1 F1 (P1, 2026-11-29): item 12 reads only phrases that state a branch base -----

@pytest.mark.parametrize("prose", [
    "carry the lessons from 112926b into the template",
    "rebuilt the counts from 1700000 rows",
    "read the rulings from 2026112 and earlier",
    "copied from abcdef1234 in the old notes",
])
def test_item12_ignores_hex_or_decimal_words_after_from_in_prose(based, prose):
    r, _, _ = based
    assert dc.base_problems(f"- **Do:** {prose}.\n", "S1", repo=r) == []


@pytest.mark.parametrize("phrase", ["from main `{s}`", "branch `x` from `{s}`",
                                    "from land-x-1129 at `{s}`"])
def test_item12_checks_a_backticked_base(based, phrase):
    r, _, off = based
    probs = dc.base_problems("- **Do:** " + phrase.format(s=off[:8]) + ".\n", "S1", repo=r)
    assert len(probs) == 1 and "is not on main" in probs[0], probs


def test_item12_still_reads_the_real_brief_phrasings(based):
    r, on, _ = based
    s = on[:8]
    text = (f"S1 and S2 branch from land-s17-1129 at {s}; S4, S6 and S8 branch from main {s}; "
            f"S5's harness branches from main {s}. Branch `m` from main {s}.")
    assert dc.BASE_RE.findall(text) == [s] * 4
    assert dc.base_problems(text, "run", repo=r) == []


# --- Fable r2 F4, F5 (P1, 2026-11-29) ------------------------------------------------------

@pytest.mark.parametrize("prose", [
    "carry the branch rules from 112926b forward",
    "the branches from 112926b were landed in order",
])
def test_item12_branch_prose_with_a_swarm_id_is_not_a_base(based, prose):
    r, _, _ = based
    assert dc.base_problems(f"- **Do:** {prose}.\n", "S1", repo=r) == []


@pytest.mark.parametrize("value", ["{s}", "`{s}`", "{s} (main after push 3)"])
def test_item12_checks_a_bare_sha_leading_the_clean_base_line(based, monkeypatch, value):
    r, on, off = based
    monkeypatch.setattr(dc, "REPO", r)
    bad = [p for p in dc.run_problems("Clean base: " + value.format(s=off[:8]) + "\n")
           if p.startswith("item 12 ")]
    assert len(bad) == 1 and "is not on main" in bad[0], bad
    good = [p for p in dc.run_problems("Clean base: " + value.format(s=on[:8]) + "\n")
            if p.startswith("item 12 ")]
    assert good == []


# --- Job B survivors (mutation_check on 02ab9c9d, 2026-11-29 21:32): each test below fails
# on the engine's exact mutant named in its docstring (red proof run on a scratch copy).

def test_item12_names_a_merge_base_failure_other_than_not_an_ancestor(tmp_path):
    """base_problems IF_FALSE f9d3ae15 / DROP_CALL 8ffc3ba0: with no `main` ref, merge-base
    exits 128, which is neither 'on main' nor 'not on main'; it must be reported, not passed."""
    r = tmp_path / "nomain"
    r.mkdir()
    _g(r, "init", "-q", "-b", "trunk")
    _g(r, "config", "user.email", "t@example.com")
    _g(r, "config", "user.name", "t")
    (r / "a").write_text("1")
    _g(r, "add", "-A")
    _g(r, "commit", "-qm", "one")
    sha = _g(r, "rev-parse", "HEAD")
    probs = dc.base_problems(f"branch `x` from main {sha[:8]}\n", "S1", repo=r)
    assert len(probs) == 1 and "merge-base --is-ancestor failed (rc " in probs[0], probs


def test_item12_checks_only_the_clean_base_run_line(based, monkeypatch):
    """run_problems IF_TRUE 0a5be72e: a sha in another run line (Review bar) is not a base."""
    r, on, off = based
    monkeypatch.setattr(dc, "REPO", r)
    text = (f"Review bar: threat model X; compare with the run cut from main {off[:8]}\n"
            f"Clean base: from main {on[:8]}\n"
            "Provider fallback: stop at last reviewed commit\n")
    assert [p for p in dc.run_problems(text) if "clean_base" in p] == []


def test_dirs_of_skips_an_absolute_test_path():
    """_dirs_of IF_FALSE c4feae6b / DROP_CONTINUE eee0bbba: an absolute test path is outside
    the repo walk, so none of its parent directories are listed."""
    got = dc._dirs_of(["/abs/elsewhere/test_a.py", "tests/scripts/test_t.py"])
    assert got == ["tests/scripts", "tests", ""], got


def test_test_inputs_with_a_test_absent_at_one_commit(repo):
    """record_test_inputs IF_TRUE 8d8d9bc7: a test file added after the first commit has no
    blob there; it is still listed and the other commit's imports are still read."""
    first = _g(repo, "rev-parse", "main")
    (repo / "tests" / "helper_mod.py").write_text("EXPECTED = 2\n")
    (repo / "tests" / "test_new.py").write_text("import helper_mod\n\ndef test_n(): pass\n")
    _g(repo, "add", "-A")
    _g(repo, "commit", "-qm", "new test")
    tip = _g(repo, "rev-parse", "HEAD")
    got = dc.record_test_inputs(repo, ["tests/test_new.py"], [first, tip])
    assert "tests/test_new.py" in got and "tests/helper_mod.py" in got, got



# --- C3 (120426 ready-by-morning design, R2 and 8a): isolation at landing -----------------
# A record is READY only when its run measured every test file alone and each passed. One
# row per spelling of the isolation result in the run JSON (status "ok" in every row: the
# record-time status check is a separate gate, tested above).

ISO_NONE = "no isolation result"
ISO_UNMEASURED = "isolation_unmeasured"
ISO_FAILS = "fail alone"


@pytest.mark.parametrize("over,needle", [
    ({"isolation_failures": []}, None),
    ({"isolation_failures": [], "isolation_timed_out": [], "isolation_refused": []}, None),
    ({"isolation_failures": _DROP}, ISO_NONE),                    # run without --isolation
    ({"isolation_failures": None}, ISO_NONE),
    ({"isolation_failures": "tests/test_t.py"}, ISO_NONE),        # not a list
    ({"isolation_failures": [], "isolation_timed_out": "x"}, ISO_NONE),
    ({"isolation_failures": [], "isolation_refused": None}, ISO_NONE),
    ({"isolation_failures": [], "isolation_timed_out": ["tests/test_t.py"]}, ISO_UNMEASURED),
    ({"isolation_failures": [], "isolation_refused": ["tests/test_t.py"]}, ISO_UNMEASURED),
    ({"isolation_failures": ["tests/test_t.py"]}, ISO_FAILS),
    ({"isolation_failures": ["tests/test_t.py"],
      "isolation_refused": ["tests/test_t.py"]}, ISO_UNMEASURED),
])
def test_landing_isolation_table(repo, over, needle):
    _rec(repo, _mc_json(repo, **over))
    out = _land(repo)
    if needle is None:
        assert out["ok"], out
        assert out["problems"] == []
    else:
        assert not out["ok"]
        assert len(out["problems"]) == 1 and needle in out["problems"][0], out
        assert "tools/t.py" in out["problems"][0]


def test_record_row_carries_the_isolation_result(repo):
    row = _rec(repo, _mc_json(repo, isolation_failures=[], isolation_refused=[]))
    assert row["isolation"] == {"failures": [], "timed_out": [], "refused": []}
    assert _rec(repo, _mc_json(repo, isolation_failures=_DROP))["isolation"] is None


def test_landing_refuses_a_hand_record_without_isolation(repo):
    """A hand-mutation JSON carries no isolation pass, so its record is not READY."""
    _rec(repo, _hand_json(repo))
    out = _land(repo)
    assert not out["ok"] and ISO_NONE in out["problems"][0]


# --- Q218 b (2026-12-14): a hand record may name an isolation run --------------------------
# A hand-mutation JSON carries no isolation pass of its own. It may name `isolation_run`: the
# path of a mutation_check --isolation JSON for the same target on the same tree, validated
# with the same tree checks a mutation_check record gets. Typed isolation keys are ignored.

def _iso_json(repo, **over):
    """What `mutation_check --changed-lines-only --isolation` writes when the changed lines
    make no mutant: status no_changed_mutants, every mapped test file run alone."""
    d = {"status": "no_changed_mutants", "target": str(repo / "tools" / "t.py"),
         "killed": 0, "survived": 0, "allowlisted": 0, "survivors": [], "unfinished": 0,
         "target_matched_head_at_start": True, "run_commit": _g(repo, "rev-parse", "HEAD"),
         "tests": [str(repo / "tests" / "test_t.py")], "isolation_failures": [],
         "blobs": {x: _g(repo, "rev-parse", f"HEAD:{x}") for x in ("tools/t.py", "tests/test_t.py")}}
    d.update(over)
    for k in [k for k, v in d.items() if v is _DROP]:
        del d[k]
    p = repo.parent / "iso.json"
    p.write_text(json.dumps(d))
    return p


@pytest.mark.parametrize("over,needle", [
    ({}, None),                                                    # the sec-module-1213-rd case
    ({"status": "ok"}, None),
    ({"status": "isolation_only"}, None),                          # iso-only-1220
    ({"isolation_failures": [], "isolation_timed_out": [], "isolation_refused": []}, None),
    ({"isolation_failures": ["tests/test_t.py"]}, ISO_FAILS),
    ({"isolation_timed_out": ["tests/test_t.py"]}, ISO_UNMEASURED),
    ({"isolation_refused": ["tests/test_t.py"]}, ISO_UNMEASURED),
    ({"isolation_failures": _DROP}, ISO_NONE),                     # run without --isolation
    ({"isolation_failures": "x"}, ISO_NONE),
])
def test_hand_record_with_isolation_run_lands_by_its_result(repo, over, needle):
    row = _rec(repo, _hand_json(repo, isolation_run=str(_iso_json(repo, **over))))
    assert row["kind"] == "hand" and row["killed"] == 2
    out = _land(repo)
    if needle is None:
        assert out["ok"], out
        assert row["isolation"] == {"failures": [], "timed_out": [], "refused": []}
    else:
        assert not out["ok"] and len(out["problems"]) == 1 and needle in out["problems"][0], out


@pytest.mark.parametrize("over,needle", [
    ({"status": "error"}, "status"),
    ({"status": "baseline_timeout"}, "status"),
    ({"status": "isolation_unmeasured"}, "status"),
    ({"status": "incomplete"}, "status"),                         # a capped run
    ({"status": "survivors"}, "status"),
    ({"status": "mutants_timed_out"}, "status"),
    ({"status": _DROP}, "status"),
    ({"target": "tools/other.py"}, "target"),
    ({"target": _DROP}, "target"),
    ({"run_commit": _DROP}, "run_commit"),
    ({"run_commit": "abc123"}, "run_commit"),
    ({"run_commit": "0" * 40}, "does not resolve"),
    ({"target_matched_head_at_start": False}, "HEAD"),
    ({"target_matched_head_at_start": _DROP}, "HEAD"),
    ({"tests": []}, "never ran alone"),                            # hand's test not in the run
    ({"tests": _DROP}, "never ran alone"),
    ({"blobs": {"tools/t.py": "0" * 40}}, "uncommitted"),
])
def test_hand_record_refuses_a_bad_isolation_run(repo, over, needle):
    with pytest.raises(dc.RowError) as e:
        _rec(repo, _hand_json(repo, isolation_run=str(_iso_json(repo, **over))))
    assert needle in str(e.value), str(e.value)


def test_hand_record_refuses_an_isolation_run_on_another_tree(repo):
    """The run measured the base commit; the target changed on feat since then."""
    old = _g(repo, "rev-parse", "main")
    blobs = {x: _g(repo, "rev-parse", f"{old}:{x}") for x in ("tools/t.py", "tests/test_t.py")}
    with pytest.raises(dc.RowError) as e:
        _rec(repo, _hand_json(repo, isolation_run=str(_iso_json(repo, run_commit=old,
                                                                blobs=blobs))))
    assert "another tree" in str(e.value), str(e.value)


def test_hand_record_refuses_an_isolation_run_older_than_a_test_commit(repo):
    """A test-only commit after the run file was written: the run never saw those tests."""
    iso = _iso_json(repo)
    os.utime(iso, (1, 1))
    with pytest.raises(dc.RowError) as e:
        _rec(repo, _hand_json(repo, isolation_run=str(iso)))
    assert "older than" in str(e.value), str(e.value)


@pytest.mark.parametrize("path", ["/nonexistent/iso.json", "", 7, ["x"]])
def test_hand_record_refuses_an_unreadable_isolation_run(repo, path):
    with pytest.raises(dc.RowError) as e:
        _rec(repo, _hand_json(repo, isolation_run=path))
    assert "isolation_run" in str(e.value), str(e.value)


def test_hand_record_refuses_an_isolation_run_that_is_not_an_object(repo):
    p = repo.parent / "iso.json"
    p.write_text("[]")
    with pytest.raises(dc.RowError) as e:
        _rec(repo, _hand_json(repo, isolation_run=str(p)))
    assert "isolation_run" in str(e.value), str(e.value)


def test_hand_record_ignores_typed_isolation_keys(repo):
    """Isolation keys typed into the hand JSON are self-reported: the row stores none."""
    row = _rec(repo, _hand_json(repo, isolation_failures=[], isolation_timed_out=[],
                                isolation_refused=[], isolation={"failures": []}))
    assert row["isolation"] is None
    out = _land(repo)
    assert not out["ok"] and ISO_NONE in out["problems"][0]


def test_hand_record_tests_include_the_isolation_runs_tests(repo):
    """The row lists every test file the isolation run measured, so a later change to any of
    them voids the record at landing."""
    (repo / "tests" / "test_u.py").write_text("def test_u(): pass\n")
    _g(repo, "add", "-A")
    _g(repo, "commit", "-qm", "u")
    iso = _iso_json(repo, tests=[str(repo / "tests" / "test_t.py"),
                                 str(repo / "tests" / "test_u.py")],
                    blobs=_blobs(repo, **{"tests/test_u.py": _g(repo, "rev-parse",
                                                                "HEAD:tests/test_u.py")}))
    row = _rec(repo, _hand_json(repo, isolation_run=str(iso)))
    assert row["tests"] == ["tests/test_t.py", "tests/test_u.py"]
    assert _land(repo)["ok"]
    (repo / "tests" / "test_u.py").write_text("def test_u(): assert 1\n")
    _g(repo, "commit", "-qam", "u2")
    out = _land(repo)
    assert not out["ok"] and "changed since the record" in out["problems"][0], out


_NO_TEST_ROWS = [  # hand rows whose commands name no tests/*.py file (3015.F1)
    {"id": "B", "old": None, "new": None, "cmd": "pytest", "rc": 0, "verdict": "baseline_pass"},
    {"id": "M1", "old": "x + 1", "new": "x - 1", "cmd": "pytest", "rc": 1, "verdict": "killed"},
]


@pytest.mark.parametrize("cmd", ["pytest", 'pytest "$TEST_FILE"', "pytest tests/",
                                 "python3 -m pytest -q", "pytest tests/test_t.txt"])
def test_hand_isolation_refuses_hand_rows_naming_no_test_file(repo, cmd):
    """3015.F1 (Codex P0): an empty hand test set is a subset of any run's tests, so it
    proved nothing ran alone. One row per spelling of a command that names no test file."""
    rows = [dict(r, cmd=cmd) for r in _NO_TEST_ROWS]
    with pytest.raises(dc.RowError) as e:
        _rec(repo, _hand_json(repo, rows=rows, isolation_run=str(_iso_json(repo, tests=[]))))
    assert "no test file" in str(e.value), str(e.value)


def test_hand_isolation_refuses_a_test_path_missing_at_head(repo):
    """3015.F1: a test file named by the hand rows and repeated in the run, but absent."""
    rows = [dict(r, cmd="pytest tests/test_gone.py") for r in _NO_TEST_ROWS]
    iso = _iso_json(repo, tests=[str(repo / "tests" / "test_gone.py")])
    with pytest.raises(dc.RowError) as e:
        _rec(repo, _hand_json(repo, rows=rows, isolation_run=str(iso)))
    assert "does not exist" in str(e.value), str(e.value)


def _blobs(repo, **over):
    b = {x: _g(repo, "rev-parse", f"HEAD:{x}") for x in ("tools/t.py", "tests/test_t.py")}
    b.update(over)
    return {k: v for k, v in b.items() if v is not _DROP}


@pytest.mark.parametrize("blobs,needle", [
    (_DROP, "blobs"),                                              # run JSON without blobs
    (None, "blobs"),
    ("x", "blobs"),
    ({}, "blobs"),
    ("no-test", "blobs"),                                          # test file not recorded
    ("dirty-test", "blobs"),                                       # test bytes not committed
    ("no-target", "blobs"),
])
def test_hand_isolation_refuses_a_run_without_committed_test_blobs(repo, blobs, needle):
    """3021.F1 (Grok P0): the run must record the blob of the target and of every test file
    it ran, each equal to run_commit's; dirty test bytes restored after the run are refused."""
    if blobs == "no-test":
        blobs = _blobs(repo, **{"tests/test_t.py": _DROP})
    elif blobs == "dirty-test":
        blobs = _blobs(repo, **{"tests/test_t.py": "0" * 40})
    elif blobs == "no-target":
        blobs = _blobs(repo, **{"tools/t.py": _DROP})
    with pytest.raises(dc.RowError) as e:
        _rec(repo, _hand_json(repo, isolation_run=str(_iso_json(repo, blobs=blobs))))
    assert needle in str(e.value), str(e.value)


def test_hand_isolation_accepts_absolute_blob_keys(repo):
    """mutation_check may key blobs by absolute path; the same file under either spelling."""
    blobs = {str(repo / k): v for k, v in _blobs(repo).items()}
    row = _rec(repo, _hand_json(repo, isolation_run=str(_iso_json(repo, blobs=blobs))))
    assert row["isolation"] == {"failures": [], "timed_out": [], "refused": []}


def test_standalone_record_without_test_blobs_unchanged(repo):
    """Org -16 ruling: the per-test blob check is on the isolation_run path only; a
    standalone mutation_check record with no blobs records as before."""
    assert _rec(repo, _mc_json(repo))["kind"] == "mutation_check"


def test_standalone_no_changed_mutants_record_still_refused(repo):
    with pytest.raises(dc.RowError) as e:
        _rec(repo, _iso_json(repo))
    assert "no_changed_mutants" in str(e.value)


def _append_row(repo, **row):
    path = dc.records_path(_main_root(repo), "feat")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.write(json.dumps(row) + "\n")


@pytest.mark.parametrize("iso,needle", [
    ({"failures": [], "timed_out": [], "refused": []}, None),
    (None, ISO_NONE),
    ("passed", ISO_NONE),
    ({}, ISO_NONE),
    ({"failures": [], "timed_out": []}, ISO_NONE),               # refused key missing
    ({"failures": [], "timed_out": [], "refused": "x"}, ISO_NONE),
    ({"failures": [], "timed_out": ["t"], "refused": []}, ISO_UNMEASURED),
    ({"failures": ["t"], "timed_out": [], "refused": []}, ISO_FAILS),
])
def test_landing_isolation_table_on_stored_rows(repo, iso, needle):
    """The same rule read off a row already on disk, including rows written before C3
    (no `isolation` key at all) and hand-edited ones."""
    row = dict(_rec(repo, _mc_json(repo)))
    path = dc.records_path(_main_root(repo), "feat")
    path.unlink()
    if iso is None:
        row.pop("isolation", None)
    else:
        row["isolation"] = iso
    _append_row(repo, **row)
    out = _land(repo)
    if needle is None:
        assert out["ok"], out
    else:
        assert not out["ok"] and len(out["problems"]) == 1 and needle in out["problems"][0], out


@pytest.mark.parametrize("run,want", [
    ({}, None),
    ({"isolation_failures": None}, None),
    ({"isolation_failures": []}, {"failures": [], "timed_out": [], "refused": []}),
    ({"isolation_failures": [], "isolation_timed_out": "x"}, None),
    ({"isolation_failures": [], "isolation_refused": None}, None),
    ({"isolation_failures": ["a"], "isolation_timed_out": ["b"], "isolation_refused": ["c"]},
     {"failures": ["a"], "timed_out": ["b"], "refused": ["c"]}),
])
def test_isolation_of_table(run, want):
    """The row stores no isolation result for a malformed field, rather than the field as
    given (landing would also refuse it, but the stored row must not carry the bad value)."""
    assert dc._isolation_of(run) == want
