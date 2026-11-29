"""swarm_lessons_write.py: the one writer of output/lessons-<swarm>/lessons.jsonl (S6, 2026-11-29b).

Before it, swarm sessions wrote lessons as free markdown that nothing read (0 readers of
output/lessons-*, measured 2026-11-28). learning_ledger reads the JSONL this tool writes as
part of the swarm-lessons lane, and a row without the schema is refused here, at write time.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "tools" / "swarm_lessons_write.py"
sys.path.insert(0, str(REPO / "tools"))


def run(args, root: Path):
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    p = subprocess.run([sys.executable, str(SCRIPT), "--root", str(root), *args],
                       capture_output=True, text=True, env=env, timeout=60)
    try:
        out = json.loads(p.stdout) if p.stdout.strip() else None
    except json.JSONDecodeError:
        out = None
    return p.returncode, out, p


GOOD = ["add", "--swarm", "1129b", "--session", "S6", "--kind", "mistake",
        "--lesson", "Guessed a time in a log entry instead of running date."]


def rows(root, swarm="1129b"):
    f = root / "output" / f"lessons-{swarm}" / "lessons.jsonl"
    return [json.loads(l) for l in f.read_text(encoding="utf-8").splitlines() if l.strip()]


def test_add_appends_one_schema_row(tmp_path):
    code, out, p = run(GOOD + ["--rule", "feedback_log_timestamps_from_date_not_estimates.md"], tmp_path)
    assert code == 0, p.stdout + p.stderr
    (r,) = rows(tmp_path)
    assert r["swarm"] == "1129b" and r["session"] == "S6" and r["kind"] == "mistake"
    assert r["rule"] == "feedback_log_timestamps_from_date_not_estimates.md"
    assert r["at"][:4].isdigit() and "T" in r["at"]
    assert out["action"] == "added" and out["line"] == 1


def test_a_second_add_appends_and_never_rewrites(tmp_path):
    run(GOOD, tmp_path)
    run(GOOD[:-1] + ["A second lesson, different words entirely."], tmp_path)
    assert len(rows(tmp_path)) == 2


@pytest.mark.parametrize("bad,needle", [
    (["--kind", "oops"], "kind"),
    (["--swarm", "nov29"], "swarm"),
    (["--lesson", "short"], "lesson"),
    (["--session", " "], "session"),
    (["--rule", "not_a_rule.txt"], "rule"),
])
def test_a_row_without_the_schema_is_refused_and_nothing_is_written(tmp_path, bad, needle):
    args = list(GOOD)
    flag = bad[0]
    if flag in args:
        args[args.index(flag) + 1] = bad[1]
    else:
        args += bad
    code, out, _ = run(args, tmp_path)
    assert code == 1
    assert any(needle in r for r in out["reasons"])
    assert not (tmp_path / "output" / "lessons-1129b" / "lessons.jsonl").exists()


def test_the_rule_may_be_given_without_the_extension(tmp_path):
    code, _, _ = run(GOOD + ["--rule", "feedback_x_rule"], tmp_path)
    assert code == 0
    assert rows(tmp_path)[0]["rule"] == "feedback_x_rule.md"


def test_check_passes_a_file_this_tool_wrote(tmp_path):
    run(GOOD, tmp_path)
    code, out, _ = run(["check"], tmp_path)
    assert code == 0 and out["defects"] == [] and out["rows"] == 1


def test_check_refuses_a_hand_written_row_without_the_schema(tmp_path):
    d = tmp_path / "output" / "lessons-1129b"
    d.mkdir(parents=True)
    (d / "lessons.jsonl").write_text('{"lesson": "no kind or session"}\nnot json\n', encoding="utf-8")
    code, out, _ = run(["check"], tmp_path)
    assert code == 1
    assert len(out["defects"]) == 2


def test_the_ledger_reads_what_the_writer_wrote(tmp_path):
    import learning_ledger as ll
    run(GOOD, tmp_path)
    mem = tmp_path / "mem"
    mem.mkdir()
    recs = ll.read_swarm_lessons(tmp_path, mem)
    assert len(recs) == 1 and recs[0]["what"].startswith("Guessed a time")


def test_one_validator_is_shared_with_check():
    import swarm_lessons_write as sw
    assert sw.validate({"swarm": "1129b", "session": "S6", "kind": "mistake",
                        "lesson": "long enough lesson text", "at": "2026-11-29T00:00:00+00:00"}) == []
