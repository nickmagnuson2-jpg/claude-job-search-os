"""tests for tools/memory_write.py: the CLI that routes frontmatter state edits through
memory_frontmatter.write() and record_fire().

Every case runs the real entry point in a subprocess against a temporary memory folder,
so the shipped surface (argument parsing, the CLAUDECODE tripwire, exit codes, JSON) is
what is tested. Fixture rules are invented.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "tools" / "memory_write.py"

RULE = """---
name: feedback_example_rule
description: "An invented rule used as a fixture."
metadata:
  node_type: memory
  type: feedback
  occurrences: 2
  promoted: no
  reopen_gate: "REOPEN on the 3rd fire"
  last_cited: 2026-11-01
---

**Rule:** an invented rule.
"""


def run(args, memory_dir: Path, *, claudecode: str | None = "1"):
    env = {k: v for k, v in os.environ.items() if k != "CLAUDECODE"}
    if claudecode is not None:
        env["CLAUDECODE"] = claudecode
    env["PYTHONIOENCODING"] = "utf-8"
    p = subprocess.run([sys.executable, str(SCRIPT), "--memory-dir", str(memory_dir), *args],
                       capture_output=True, text=True, env=env, timeout=60)
    try:
        out = json.loads(p.stdout) if p.stdout.strip() else None
    except json.JSONDecodeError:
        out = None
    return p.returncode, out, p


@pytest.fixture
def mem(tmp_path):
    d = tmp_path / "memory"
    d.mkdir()
    (d / "feedback_example_rule.md").write_text(RULE, encoding="utf-8")
    return d


def text(mem):
    return (mem / "feedback_example_rule.md").read_text(encoding="utf-8")


# ------------------------------------------------------------------ tripwire

@pytest.mark.parametrize("value", [None, "0", ""])
@pytest.mark.parametrize("cmd", [["set", "feedback_example_rule.md", "promoted=partial -- hook, 2026-11-22"],
                                 ["bump", "feedback_example_rule.md", "--fire", "2026-11-22: seen"]])
def test_refuses_without_claudecode(mem, cmd, value):
    code, out, _ = run(cmd, mem, claudecode=value)
    assert code == 1
    assert out["action"] == "refused"
    assert "CLAUDECODE=1 is not set" in out["reasons"][0]
    assert "launchd" in out["reasons"][0]
    assert text(mem) == RULE


# ------------------------------------------------------------------ set

def test_set_refuses_occurrences_and_points_to_bump(mem):
    code, out, _ = run(["set", "feedback_example_rule.md", "occurrences=3"], mem)
    assert code == 1
    assert out["action"] == "refused"
    assert out["reasons"] == ["occurrences: never machine-written; record a witnessed fire "
                              "with `memory_write.py bump <file> --fire ...`"]
    assert text(mem) == RULE


def test_set_refuses_occurrences_even_beside_a_valid_key(mem):
    code, out, _ = run(["set", "feedback_example_rule.md", "promoted=hook, 2026-11-22",
                        "occurrences=9"], mem)
    assert code == 1
    assert text(mem) == RULE


def test_set_valid_promoted_writes_through_validator(mem):
    code, out, p = run(["set", "feedback_example_rule.md", "promoted=partial -- hook, 2026-11-22"], mem)
    assert code == 0, p.stdout + p.stderr
    assert out["action"] == "set"
    assert out["set"] == {"promoted": "partial -- hook, 2026-11-22"}
    new = text(mem)
    assert "partial -- hook, 2026-11-22" in new
    assert "occurrences: 2" in new
    assert new.endswith("**Rule:** an invented rule.\n")


def test_set_unknown_token_is_refused_and_file_untouched(mem):
    code, out, _ = run(["set", "feedback_example_rule.md", "promoted=maybe later"], mem)
    assert code == 1
    assert out["action"] == "refused"
    assert any("promoted" in r for r in out["reasons"])
    assert text(mem) == RULE


def test_set_pointer_without_target_is_refused(mem):
    code, out, _ = run(["set", "feedback_example_rule.md", "promoted=merged"], mem)
    assert code == 1
    assert text(mem) == RULE


def test_set_merged_into_existing_file_is_accepted(mem):
    (mem / "feedback_other_rule.md").write_text(RULE.replace("example_rule", "other_rule"),
                                                encoding="utf-8")
    code, out, p = run(["set", "feedback_example_rule.md",
                        "promoted=merged into feedback_other_rule.md"], mem)
    assert code == 0, p.stdout + p.stderr


@pytest.mark.parametrize("pairs,needle", [
    (["promoted"], "expected key=value"),
    (["=x"], "expected key=value"),
    (["promoted=hook, 2026-11-22", "promoted=no"], "given twice"),
])
def test_set_usage_errors_exit_2(mem, pairs, needle):
    code, out, _ = run(["set", "feedback_example_rule.md", *pairs], mem)
    assert code == 2
    assert out["action"] == "usage_error"
    assert any(needle in r for r in out["reasons"])
    assert text(mem) == RULE


# ------------------------------------------------------------------ bump

def test_bump_refuses_a_rule_with_no_reopen_at_and_names_set(mem):
    """record_fire refuses a fire reaching 2+ with no reopen_at (2026-11-25, S1); the CLI
    reports it as refused, exit 1, file untouched, with the set command."""
    code, out, _ = run(["bump", "feedback_example_rule.md", "--fire",
                        "2026-11-25: invented fire for the test"], mem)
    assert code == 1 and out["action"] == "refused"
    assert any("memory_write.py set" in r and "reopen_at=<n>" in r for r in out["reasons"])
    assert text(mem) == RULE


def test_bump_increments_and_appends_dated_evidence(mem):
    code, out, p = run(["set", "feedback_example_rule.md", "reopen_at=3"], mem)
    assert code == 0, p.stdout + p.stderr
    code, out, p = run(["bump", "feedback_example_rule.md", "--fire",
                        "2026-11-22: invented fire for the test"], mem)
    assert code == 0, p.stdout + p.stderr
    assert out == {"action": "bumped", "file": str(mem / "feedback_example_rule.md"),
                   "occurrences": 3}
    new = text(mem)
    assert "occurrences: 3" in new
    assert "occurrences: 2" not in new
    assert new.rstrip("\n").splitlines()[-1].startswith("- Fire 3 recorded ")
    assert new.rstrip("\n").endswith("2026-11-22: invented fire for the test")


def test_bump_without_a_date_is_refused(mem):
    code, out, _ = run(["bump", "feedback_example_rule.md", "--fire", "it happened again"], mem)
    assert code == 1
    assert out["action"] == "refused"
    # The date check, not the threshold refusal, is what refused (Grok s1 F3).
    assert any("YYYY-MM-DD" in r for r in out["reasons"])
    assert not any("reopen_at is missing" in r for r in out["reasons"])
    assert text(mem) == RULE


def test_bump_requires_fire(mem):
    code, _, p = run(["bump", "feedback_example_rule.md"], mem)
    assert code == 2
    assert "--fire" in p.stderr
    assert text(mem) == RULE


# ------------------------------------------------------------------ file resolution

def test_missing_file_is_refused(mem):
    code, out, _ = run(["set", "feedback_absent.md", "promoted=partial -- hook, 2026-11-22"], mem)
    assert code == 1
    assert out["reasons"] == [f"no such file: {mem / 'feedback_absent.md'}"]


def test_a_path_is_used_as_given(mem, tmp_path):
    other = tmp_path / "elsewhere"
    other.mkdir()
    (other / "feedback_example_rule.md").write_text(RULE, encoding="utf-8")
    code, out, p = run(["set", str(other / "feedback_example_rule.md"),
                        "promoted=partial -- hook, 2026-11-22"], mem)
    assert code == 0, p.stdout + p.stderr
    assert text(mem) == RULE
    assert "partial -- hook, 2026-11-22" in (other / "feedback_example_rule.md").read_text(encoding="utf-8")


def test_default_memory_dir_is_the_main_checkouts_live_tier():
    sys.path.insert(0, str(REPO / "tools"))
    import memory_write
    from hook_runtime import claude_project_dir
    from vault_paths import main_checkout
    assert memory_write.default_memory_dir() == claude_project_dir(main_checkout(REPO)) / "memory"
    assert memory_write.default_memory_dir().name == "memory"


def test_a_home_relative_path_is_expanded(mem, tmp_path):
    home = tmp_path / "home"
    (home / "notes").mkdir(parents=True)
    (home / "notes" / "feedback_example_rule.md").write_text(RULE, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k != "CLAUDECODE"}
    env.update({"CLAUDECODE": "1", "HOME": str(home), "PYTHONIOENCODING": "utf-8"})
    p = subprocess.run([sys.executable, str(SCRIPT), "--memory-dir", str(mem), "set",
                        "~/notes/feedback_example_rule.md", "promoted=partial -- hook, 2026-11-22"],
                       capture_output=True, text=True, env=env, timeout=60)
    assert p.returncode == 0, p.stdout + p.stderr
    assert "partial -- hook, 2026-11-22" in (home / "notes" / "feedback_example_rule.md").read_text(encoding="utf-8")
    assert text(mem) == RULE


@pytest.mark.parametrize("pairs,reasons", [
    (["promoted"], ["'promoted': expected key=value"]),
    (["promoted=hook, 2026-11-22", "promoted=no"], ["promoted: given twice"]),
])
def test_a_bad_pair_is_never_written_even_beside_a_good_one(mem, pairs, reasons):
    code, out, _ = run(["set", "feedback_example_rule.md", *pairs], mem)
    assert code == 2
    assert out["reasons"] == reasons
    assert text(mem) == RULE


def test_set_reopen_at_through_the_cli(mem):
    """Grok r1 F1: the documented CLI line wrote nothing, because "3" is not an int."""
    code, out, p = run(["set", "feedback_example_rule.md", "reopen_at=3"], mem)
    assert code == 0, p.stdout + p.stderr
    assert out["set"] == {"reopen_at": 3}
    assert "  reopen_at: 3\n" in text(mem)


@pytest.mark.parametrize("value", ["three", "-1", "0"])
def test_set_reopen_at_rejects_a_non_positive_or_non_number(mem, value):
    code, out, _ = run(["set", "feedback_example_rule.md", f"reopen_at={value}"], mem)
    assert code == 1
    assert text(mem) == RULE


# ------------------------------------------------------------------ bump-from-lessons (S6, 11-29b)
# Nick's E2 ruling (2026-11-29): automatic bumps for exact matches only; he enables the
# automatic path. Until then the subcommand prints the commands (--dry-run) and refuses to write.

LESSONS = """Last updated: 2026-11-28

## Mistakes

1. **Same shape again.** This is feedback_example_rule.md firing in the swarm.
2. **Unrelated lesson** naming no rule.
3. **New rule.** Captured as feedback_example_rule.md, a new rule from this incident.
"""


@pytest.fixture
def swarm(tmp_path, mem):
    (mem / "feedback_example_rule.md").write_text(
        RULE.replace("  last_cited: 2026-11-01\n", "  reopen_at: 3\n  last_cited: 2026-11-01\n"),
        encoding="utf-8")
    repo = tmp_path / "repo"
    d = repo / "output" / "lessons-1128"
    d.mkdir(parents=True)
    (d / "S1-abc.md").write_text(LESSONS, encoding="utf-8")
    return repo


def test_bump_from_lessons_dry_run_prints_one_command_and_writes_nothing(mem, swarm):
    before = text(mem)
    code, out, p = run(["bump-from-lessons", "--repo-root", str(swarm), "--dry-run"], mem)
    assert code == 0, p.stdout + p.stderr
    assert len(out["bump"]) == 1
    cmd = out["bump"][0]["command"]
    assert "memory_write.py bump feedback_example_rule.md --fire" in cmd
    assert "output/lessons-1128/S1-abc.md#1" in cmd and "2026-11-28" in cmd
    assert text(mem) == before


def test_a_lesson_that_proposes_the_rule_goes_to_nick_not_to_a_bump(mem, swarm):
    code, out, _ = run(["bump-from-lessons", "--repo-root", str(swarm), "--dry-run"], mem)
    # #2 names no rule and goes to Nick too since Q97 (2026-12-04); it was skipped before.
    assert [x["ref"] for x in out["to_nick"]] == ["output/lessons-1128/S1-abc.md#2",
                                                  "output/lessons-1128/S1-abc.md#3"]
    assert out["to_nick"][1]["why"].startswith("the lesson proposes or creates the rule")


def test_the_automatic_exact_match_bump_is_on():
    """Nick 2026-12-02 14:22 item 4 (orchestration.md): "automatic occurrence bumps for exact
    rule matches": YES. L3 unit 8 turns the switch on; this pins it on."""
    sys.path.insert(0, str(REPO / "tools"))
    import memory_write as mw
    assert mw.AUTO_BUMP_ENABLED is True


def test_bump_from_lessons_without_dry_run_bumps_by_default(mem, swarm):
    """No monkeypatch: the shipped switch bumps the one exact match, and only it."""
    code, out, p = run(["bump-from-lessons", "--repo-root", str(swarm)], mem)
    assert code == 0, p.stdout + p.stderr
    assert [b["rule"] for b in out["bumped"]] == ["feedback_example_rule.md"]
    assert [x["ref"] for x in out["to_nick"]] == ["output/lessons-1128/S1-abc.md#2",
                                                  "output/lessons-1128/S1-abc.md#3"]


def test_bump_from_lessons_leaves_a_locked_rule_and_lists_it(mem, swarm, monkeypatch, tmp_path):
    """Another writer holds the rule: it is refused by name, unchanged, and bumped the next time."""
    sys.path.insert(0, str(REPO / "tools"))
    import inbox_lock
    monkeypatch.setenv("JOBSEARCH_LOCK_DIR", str(tmp_path / "locks"))
    monkeypatch.setenv("JOBSEARCH_LOCK_TIMEOUT", "0.2")
    before = text(mem)
    with inbox_lock.file_lock(mem / "feedback_example_rule.md"):
        code, out, p = run(["bump-from-lessons", "--repo-root", str(swarm)], mem)
    assert code == 0 and out["bumped"] == [], p.stdout + p.stderr
    assert [r["rule"] for r in out["refused"]] == ["feedback_example_rule.md"]
    assert "nothing was written" in out["refused"][0]["reasons"][0]
    assert text(mem) == before
    _, out, _ = run(["bump-from-lessons", "--repo-root", str(swarm)], mem)
    assert [b["occurrences"] for b in out["bumped"]] == [3]


def test_enabled_bump_from_lessons_bumps_once_and_never_twice(mem, swarm, monkeypatch, capsys):
    """The Target's fixture: a lesson naming a rule file produces one bump through
    memory_write. A second run finds the lesson's ref in the rule body and bumps nothing."""
    sys.path.insert(0, str(REPO / "tools"))
    import memory_write as mw
    monkeypatch.setattr(mw, "AUTO_BUMP_ENABLED", True)
    monkeypatch.setenv("CLAUDECODE", "1")
    assert mw.main(["--memory-dir", str(mem), "bump-from-lessons", "--repo-root", str(swarm)]) == 0
    first = json.loads(capsys.readouterr().out)
    assert [b["occurrences"] for b in first["bumped"]] == [3]
    assert "occurrences: 3" in text(mem)
    assert mw.main(["--memory-dir", str(mem), "bump-from-lessons", "--repo-root", str(swarm)]) == 0
    second = json.loads(capsys.readouterr().out)
    assert second["bumped"] == [] and len(second["already_recorded"]) == 1
    assert "occurrences: 3" in text(mem)


def test_bump_from_lessons_uses_the_ledgers_one_match_function():
    sys.path.insert(0, str(REPO / "tools"))
    import learning_ledger as ll
    import memory_write as mw
    assert mw.exact_rule_match is ll.exact_rule_match


# ---- Fable r1 (2026-11-29) F2, F3, F10

def _swarm_with(tmp_path, mem, files: dict):
    (mem / "feedback_example_rule.md").write_text(
        RULE.replace("  last_cited: 2026-11-01\n", "  reopen_at: 9\n  last_cited: 2026-11-01\n"),
        encoding="utf-8")
    repo = tmp_path / "repo2"
    for rel, text in files.items():
        f = repo / "output" / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
    return repo


def test_F2_the_dry_run_plans_one_bump_per_rule_and_folder(tmp_path, mem):
    repo = _swarm_with(tmp_path, mem, {"lessons-1128/a.md": "Last updated: 2026-11-28\n\n"
                                       "1. **One.** feedback_example_rule.md fired.\n"
                                       "2. **Two.** feedback_example_rule.md fired again.\n"})
    code, out, _ = run(["bump-from-lessons", "--repo-root", str(repo), "--dry-run"], mem)
    assert code == 0 and len(out["bump"]) == 1
    assert [x["ref"] for x in out["already_recorded"]] == ["output/lessons-1128/a.md#2"]


def test_F3_a_folder_that_prefixes_another_is_not_already_recorded(tmp_path, mem):
    repo = _swarm_with(tmp_path, mem, {"lessons-1129/a.md": "Last updated: 2026-11-29\n\n"
                                       "1. **One.** feedback_example_rule.md fired.\n"})
    rule = mem / "feedback_example_rule.md"
    rule.write_text(rule.read_text(encoding="utf-8") + "\nCited from output/lessons-1129b/x.md.\n",
                    encoding="utf-8")
    code, out, _ = run(["bump-from-lessons", "--repo-root", str(repo), "--dry-run"], mem)
    assert len(out["bump"]) == 1 and out["already_recorded"] == []


@pytest.mark.parametrize("text", ["This lesson proposes feedback_example_rule.md as a rule.",
                                  "This creates feedback_example_rule.md from the incident."])
def test_F10_a_lesson_that_proposes_or_creates_the_rule_goes_to_nick(tmp_path, mem, text):
    repo = _swarm_with(tmp_path, mem, {"lessons-1128/a.md": f"Last updated: 2026-11-28\n\n1. {text}\n"})
    code, out, _ = run(["bump-from-lessons", "--repo-root", str(repo), "--dry-run"], mem)
    assert out["bump"] == [] and len(out["to_nick"]) == 1


# ---- S6 mutation survivors (11-29)
OTHER_RULE = RULE.replace("feedback_example_rule", "feedback_other_rule")


def test_a_lesson_naming_two_rules_goes_to_nick_and_is_never_bumped(tmp_path, mem):
    """Kills memory_write.py:164 IF_FALSE, :165 DROP_CALL, :166 DROP_CONTINUE."""
    (mem / "feedback_other_rule.md").write_text(OTHER_RULE, encoding="utf-8")
    repo = _swarm_with(tmp_path, mem, {"lessons-1128/a.md": "Last updated: 2026-11-28\n\n"
                                       "1. **Two.** feedback_example_rule.md or feedback_other_rule.md fired.\n"})
    code, out, p = run(["bump-from-lessons", "--repo-root", str(repo), "--dry-run"], mem)
    assert code == 0, p.stderr
    assert out["bump"] == []
    assert [x["why"] for x in out["to_nick"]] == ["names more than one rule"]


def test_a_lesson_with_no_date_goes_to_nick_and_is_never_bumped(tmp_path, mem):
    """Kills memory_write.py:171 IF_FALSE, :172 DROP_CALL, :173 DROP_CONTINUE."""
    repo = _swarm_with(tmp_path, mem, {"lessons-misc/a.md": "# Lessons\n\n"
                                       "1. **One.** feedback_example_rule.md fired.\n"})
    code, out, p = run(["bump-from-lessons", "--repo-root", str(repo), "--dry-run"], mem)
    assert code == 0, p.stderr
    assert out["bump"] == []
    assert [x["why"] for x in out["to_nick"]] == ["no YYYY-MM-DD date for the fire"]


def test_an_enabled_bump_the_rule_refuses_is_listed_as_refused(tmp_path, mem, monkeypatch, capsys):
    """Kills memory_write.py:204 DROP_CALL and :205 DROP_CONTINUE (refusal lost or crash)."""
    sys.path.insert(0, str(REPO / "tools"))
    import memory_write as mw
    repo = tmp_path / "repo"
    d = repo / "output" / "lessons-1128"
    d.mkdir(parents=True)
    (d / "a.md").write_text("Last updated: 2026-11-28\n\n1. **One.** feedback_example_rule.md fired.\n",
                            encoding="utf-8")
    # Q97: the planner no longer proposes a bump the writer refuses on the file as read, so the
    # refusal here is one that lands between the plan and the write (another session's edit).
    (mem / "feedback_example_rule.md").write_text(
        RULE.replace("  last_cited: 2026-11-01\n", "  reopen_at: 3\n  last_cited: 2026-11-01\n"),
        encoding="utf-8")
    before = text(mem)

    def refuse(path, evidence, **kw):
        raise mw.mf.WriteRefused(["changed under the plan"])
    monkeypatch.setattr(mw.mf, "record_fire", refuse)
    monkeypatch.setattr(mw, "AUTO_BUMP_ENABLED", True)
    monkeypatch.setenv("CLAUDECODE", "1")
    assert mw.main(["--memory-dir", str(mem), "bump-from-lessons", "--repo-root", str(repo)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["bumped"] == []
    assert [r["rule"] for r in out["refused"]] == ["feedback_example_rule.md"]
    assert out["refused"][0]["reasons"] == ["changed under the plan"]
    assert text(mem) == before


# --- L3 unit 8 follow-up (b), org ruling 2026-12-02: an automatic bump of a jsonl lesson also
# writes that lesson's `bump` disposition, so a bumped lesson does not hold the next launch. ---

def _jsonl_repo(tmp_path, mem, disposed=False):
    (mem / "feedback_example_rule.md").write_text(
        RULE.replace("  last_cited: 2026-11-01\n", "  reopen_at: 3\n  last_cited: 2026-11-01\n"),
        encoding="utf-8")
    repo = tmp_path / "repo"
    sys.path.insert(0, str(REPO / "tools"))
    import learning_ledger as ll
    row = {"at": "2026-12-02T22:00:00+00:00", "swarm": "1202", "session": "proj-a1-abc123",
           "kind": "mistake", "lesson": "Same shape again, a fire of the example rule.",
           "rule": "feedback_example_rule.md"}
    if disposed:
        row["disposition"] = ll.make_disposition("drop", "already handled by the finding ledger",
                                                 "proj-a1-abc123", row["at"])
    f = repo / "output" / "lessons-1202" / "lessons.jsonl"
    f.parent.mkdir(parents=True)
    f.write_text(json.dumps(row) + "\n", encoding="utf-8")
    return repo


def test_a_bumped_jsonl_lesson_gets_a_bump_disposition(tmp_path, mem):
    repo = _jsonl_repo(tmp_path, mem)
    code, out, p = run(["bump-from-lessons", "--repo-root", str(repo)], mem)
    assert code == 0, p.stdout + p.stderr
    assert [b["rule"] for b in out["bumped"]] == ["feedback_example_rule.md"]
    assert out["bumped"][0]["disposition"] == "disposed"
    import swarm_lessons_write as sw
    assert sw.undisposed(repo) == []
    d = sw.dispositions(sw.read_rows(repo / "output" / "lessons-1202" / "lessons.jsonl"))[1]
    assert d["kind"] == "bump" and d["detail"] == "feedback_example_rule.md"


def test_the_dry_run_plans_the_disposition_and_writes_nothing(tmp_path, mem):
    repo = _jsonl_repo(tmp_path, mem)
    f = repo / "output" / "lessons-1202" / "lessons.jsonl"
    before = f.read_text(encoding="utf-8")
    code, out, _ = run(["bump-from-lessons", "--repo-root", str(repo), "--dry-run"], mem)
    assert code == 0 and "dispose" in out["bump"][0]["dispose_command"]
    assert f.read_text(encoding="utf-8") == before


def test_an_already_disposed_lesson_is_never_bumped(tmp_path, mem):
    repo = _jsonl_repo(tmp_path, mem, disposed=True)
    before = text(mem)
    code, out, _ = run(["bump-from-lessons", "--repo-root", str(repo)], mem)
    # A drop disposition is its own bucket since Q97 (was already_recorded).
    assert code == 0 and out["bumped"] == [] and len(out["dropped"]) == 1
    assert text(mem) == before


def test_a_validated_lesson_naming_a_rule_is_never_bumped(tmp_path, mem):
    """Fable full-tip F4 (org ruling 2026-12-02): a validated lesson confirms an approach; it is
    not a fire of the rule, so it goes to Nick and occurrences stay put."""
    repo = _jsonl_repo(tmp_path, mem)
    f = repo / "output" / "lessons-1202" / "lessons.jsonl"
    row = json.loads(f.read_text(encoding="utf-8").splitlines()[0])
    row["kind"] = "validated"
    f.write_text(json.dumps(row) + "\n", encoding="utf-8")
    before = text(mem)
    code, out, _ = run(["bump-from-lessons", "--repo-root", str(repo)], mem)
    assert code == 0 and out["bumped"] == []
    assert [x["ref"] for x in out["to_nick"]] == ["output/lessons-1202/lessons.jsonl:1"]
    assert text(mem) == before


# --- Fable 2229.F1 (P0, org ruling 2026-12-02): a session-written `bump` disposition is a claim;
# it counts as recorded only when the rule body carries the evidence record_fire writes. ---

def _bump_disposed_repo(tmp_path, mem):
    repo = _jsonl_repo(tmp_path, mem)
    import learning_ledger as ll
    f = repo / "output" / "lessons-1202" / "lessons.jsonl"
    row = json.loads(f.read_text(encoding="utf-8").splitlines()[0])
    row["disposition"] = ll.make_disposition("bump", "feedback_example_rule.md",
                                             "proj-a1-abc123", row["at"])
    f.write_text(json.dumps(row) + "\n", encoding="utf-8")
    return repo


def _sw():
    sys.path.insert(0, str(REPO / "tools"))
    import swarm_lessons_write as sw
    return sw


def test_2229_direction_an_unbacked_bump_disposition_is_refused_and_the_bump_is_not_lost(tmp_path, mem):
    """Fable 2229.F1 + 2244.F1, org ruling 2026-12-02: the writer refuses a `bump`
    disposition the rule body does not back, so the lesson stays open and the automatic
    bump still counts it."""
    repo = _jsonl_repo(tmp_path, mem)
    out = _sw().dispose(repo, "1202", 1, "proj-a1-abc123", "bump", "feedback_example_rule.md",
                        memory_dir=mem)
    assert out["action"] == "refused"
    why = " ".join(out["reasons"])
    assert "memory_write.py bump" in why and "bump-from-lessons" in why
    code, res, p = run(["bump-from-lessons", "--repo-root", str(repo)], mem)
    assert code == 0, p.stdout + p.stderr
    assert [b["occurrences"] for b in res["bumped"]] == [3]
    assert res["bumped"][0]["disposition"] == "disposed"


def test_2244_direction_a_session_bump_named_in_the_fire_then_disposed_is_never_bumped_again(tmp_path, mem):
    repo = _jsonl_repo(tmp_path, mem)
    ref = "output/lessons-1202/lessons.jsonl:1"
    code, res, p = run(["bump", "feedback_example_rule.md", "--fire",
                        f"2026-12-02: my own words for the fire, lesson {ref}"], mem)
    assert code == 0, p.stdout + p.stderr
    out = _sw().dispose(repo, "1202", 1, "proj-a1-abc123", "bump", "feedback_example_rule.md",
                        memory_dir=mem)
    assert out["action"] == "disposed", out
    code, res, _ = run(["bump-from-lessons", "--repo-root", str(repo)], mem)
    assert res["bumped"] == [] and "occurrences: 3" in text(mem)


def test_add_with_an_unbacked_bump_disposition_is_refused(tmp_path, mem):
    repo = tmp_path / "repo"
    sw = _sw()
    code = sw.main(["--root", str(repo), "--memory-dir", str(mem), "add", "--swarm", "1202",
                    "--session", "proj-a1-abc123", "--kind", "mistake",
                    "--lesson", "Same shape again, a fire of the example rule.",
                    "--rule", "feedback_example_rule.md", "--disposition", "bump",
                    "--detail", "feedback_example_rule.md"])
    assert code == 1
    assert not (repo / "output" / "lessons-1202" / "lessons.jsonl").exists()


def test_a_bump_disposition_whose_rule_cites_the_folder_is_recorded(tmp_path, mem):
    repo = _bump_disposed_repo(tmp_path, mem)
    p = mem / "feedback_example_rule.md"
    p.write_text(p.read_text(encoding="utf-8") + "\nFire: swarm lesson output/lessons-1202/lessons.jsonl:1\n",
                 encoding="utf-8")
    code, out, _ = run(["bump-from-lessons", "--repo-root", str(repo), "--dry-run"], mem)
    # A disposed lesson is its own bucket since Q97 (was already_recorded).
    assert out["bump"] == [] and len(out["already_disposed"]) == 1


# --- Q97 part 1 (owner ruling 2026-12-04): the planner consumes learning_ledger's one
# classifier. A lesson naming no rule is to_nick, never skipped, and the planner never proposes
# a bump record_fire will refuse. ---

def test_Q97_a_lesson_naming_no_rule_goes_to_nick_not_skipped(mem, swarm):
    code, out, p = run(["bump-from-lessons", "--repo-root", str(swarm), "--dry-run"], mem)
    assert code == 0, p.stderr
    why = {x["ref"]: x["why"] for x in out["to_nick"]}
    assert why["output/lessons-1128/S1-abc.md#2"] == "names no rule"


def test_Q97_the_plan_accounts_for_every_lesson(mem, swarm):
    code, out, _ = run(["bump-from-lessons", "--repo-root", str(swarm), "--dry-run"], mem)
    sys.path.insert(0, str(REPO / "tools"))
    import memory_write as mw
    refs = [x["ref"] for k in mw.PLAN_BUCKETS for x in out[k]]
    assert sorted(refs) == [f"output/lessons-1128/S1-abc.md#{n}" for n in (1, 2, 3)]


def test_Q97_a_target_with_no_occurrences_is_never_proposed(tmp_path, mem):
    """10:59 apply, 2026-12-04: four reference/user files with no occurrences key were planned
    and then refused. The planner now sends them to Nick with the writer's reason."""
    (mem / "reference_no_count.md").write_text(
        RULE.replace("feedback_example_rule", "reference_no_count").replace("  occurrences: 2\n", ""),
        encoding="utf-8")
    repo = _swarm_with(tmp_path, mem, {"lessons-1128/a.md": "Last updated: 2026-11-28\n\n"
                                       "1. **Fire.** reference_no_count.md fired.\n"})
    code, out, p = run(["bump-from-lessons", "--repo-root", str(repo)], mem)
    assert code == 0, p.stderr
    assert out["bumped"] == [] and out["refused"] == []
    [n] = out["to_nick"]
    assert "occurrences" in n["why"]


def test_Q97_a_rule_with_no_reopen_at_is_never_proposed(tmp_path, mem):
    """The mem fixture's rule is at 2 with no reopen_at: a fire to 3 is refused by the writer."""
    repo = tmp_path / "repo"
    d = repo / "output" / "lessons-1128"
    d.mkdir(parents=True)
    (d / "a.md").write_text("Last updated: 2026-11-28\n\n1. **One.** feedback_example_rule.md fired.\n",
                            encoding="utf-8")
    code, out, p = run(["bump-from-lessons", "--repo-root", str(repo)], mem)
    assert code == 0, p.stderr
    assert out["bumped"] == [] and out["refused"] == []
    assert "reopen_at" in out["to_nick"][0]["why"]
    assert text(mem) == RULE



def test_bump_from_lessons_refuses_to_write_when_the_switch_is_off(mem, swarm, monkeypatch, capsys):
    """Kills the AUTO_BUMP_ENABLED refusal survivors (mutation at b4d814e2, 2026-12-04): off
    means a refusal with exit 1 and no write; the dry run still plans."""
    sys.path.insert(0, str(REPO / "tools"))
    import memory_write as mw
    before = text(mem)
    monkeypatch.setattr(mw, "AUTO_BUMP_ENABLED", False)
    monkeypatch.setenv("CLAUDECODE", "1")
    assert mw.main(["--memory-dir", str(mem), "bump-from-lessons", "--repo-root", str(swarm)]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["action"] == "refused" and "not enabled" in out["reasons"][0]
    assert text(mem) == before


# ---- swarm-120626c S1: close_refusal returns [] whenever the write leaves no close to judge ----
# (mutation survivors at 0d26dc50, lines 141-152: no test reached these branches)

sys.path.insert(0, str(REPO / "tools"))

CLOSED_BAD = RULE.replace("promoted: no", "promoted: skill")   # a skill close with no step


@pytest.mark.parametrize("body,updates,why", [
    (CLOSED_BAD, {"last_cited": "2026-12-01"}, "no close key in the update"),
    (None, {"promoted": "skill"}, "the file cannot be read"),
    ("no frontmatter here\n", {"promoted": "skill"}, "the frontmatter has a defect"),
    (RULE, {"promoted": "no"}, "the rule stays open"),
])
def test_s1_close_refusal_is_an_empty_list_when_there_is_no_close_to_judge(mem, body, updates,
                                                                            why):
    import memory_write as mw
    path = mem / "feedback_s1_case.md"
    if body is not None:
        path.write_text(body, encoding="utf-8")
    assert mw.close_refusal(path, updates, mem) == [], why


def test_s1_close_refusal_judges_a_close_the_update_makes(mem):
    import memory_write as mw
    why = mw.close_refusal(mem / "feedback_example_rule.md", {"promoted": "skill"}, mem)
    assert why and all(w.startswith("closure contract: ") for w in why)


# ------------------------------------------------------------------ start-count (S14, RULING Q233 a)
# A rule file written without the counting keys could not be bumped: set refuses occurrences
# and bump needs an existing integer. start-count gives it the keys once, with occurrences 0.

BARE = """---
name: feedback_bare_rule
description: "An invented rule with no counting keys."
metadata:
  node_type: memory
  type: feedback
  last_cited: 2026-11-01
---

**Rule:** an invented rule.
"""
START = ["start-count", "feedback_bare_rule.md", "--promoted", "no",
         "--reopen-gate", "REOPEN on the 3rd fire", "--reopen-at", "3"]


@pytest.fixture
def bare(mem):
    (mem / "feedback_bare_rule.md").write_text(BARE, encoding="utf-8")
    return mem


def _bare_text(mem):
    return (mem / "feedback_bare_rule.md").read_text(encoding="utf-8")


def test_start_count_then_one_bump_gives_one(bare):
    rc, out, p = run(START, bare)
    assert rc == 0, p.stdout + p.stderr
    assert out["action"] == "started"
    assert out["set"] == {"occurrences": 0, "promoted": "no",
                          "reopen_gate": "REOPEN on the 3rd fire", "reopen_at": 3}
    rc, out, p = run(["bump", "feedback_bare_rule.md", "--fire", "a placeholder fire, 2026-12-15"],
                     bare)
    assert rc == 0 and out["occurrences"] == 1, p.stdout + p.stderr
    assert "- Fire 1 recorded" in _bare_text(bare)


def test_start_count_leaves_every_other_line_as_it_was(bare):
    run(START, bare)
    after = _bare_text(bare)
    for line in BARE.splitlines():
        assert line in after.splitlines(), line


def test_start_count_twice_is_refused_and_the_file_unchanged(bare):
    assert run(START, bare)[0] == 0
    once = _bare_text(bare)
    rc, out, _ = run(START, bare)
    assert rc == 1 and out["action"] == "refused"
    assert "already" in out["reasons"][0]
    assert _bare_text(bare) == once


@pytest.mark.parametrize("present", [
    "  promoted: skill, 2026-11-01",
    '  reopen_gate: "REOPEN on the 2nd fire"',
    "  reopen_at: 2",
])
def test_start_count_refuses_a_file_that_has_another_counting_key(mem, present):
    """Grok r1 F3, org ruling: fail closed. A file with promoted, reopen_gate or reopen_at but
    no occurrences is refused, and its existing value is never overwritten."""
    f = mem / "feedback_bare_rule.md"
    f.write_text(BARE.replace("  last_cited:", present + "\n  last_cited:"), encoding="utf-8")
    before = f.read_text(encoding="utf-8")
    rc, out, p = run(START, mem)
    assert rc == 1 and out["action"] == "refused", p.stdout + p.stderr
    assert present.split(":")[0].strip() in out["reasons"][0]
    assert f.read_text(encoding="utf-8") == before


def test_start_count_on_a_file_that_already_counts_is_refused(mem):
    before = text(mem)
    rc, out, _ = run(["start-count", "feedback_example_rule.md", "--promoted", "no",
                      "--reopen-gate", "REOPEN on the 3rd fire", "--reopen-at", "3"], mem)
    assert rc == 1 and "occurrences: already 2" in out["reasons"][0]
    assert text(mem) == before


@pytest.mark.parametrize("args,rc,needle", [
    (["--promoted", "no", "--reopen-gate", "g 3rd", "--reopen-at", "0"], 1, "reopen_at"),
    (["--promoted", "no", "--reopen-gate", "g 3rd", "--reopen-at", "-2"], 1, "reopen_at"),
    (["--promoted", "no", "--reopen-gate", " ", "--reopen-at", "3"], 1, "reopen_gate"),
    (["--promoted", "", "--reopen-gate", "g 3rd", "--reopen-at", "3"], 1, "promoted"),
    (["--promoted", "bogus-token", "--reopen-gate", "g 3rd", "--reopen-at", "3"], 1, None),
    (["--promoted", "no", "--reopen-gate", "g 3rd", "--reopen-at", "x"], 2, None),
    (["--reopen-gate", "g 3rd", "--reopen-at", "3"], 2, None),
])
def test_start_count_bad_values_are_refused_and_nothing_written(bare, args, rc, needle):
    code, out, p = run(["start-count", "feedback_bare_rule.md", *args], bare)
    assert code == rc, p.stdout + p.stderr
    if needle:
        assert any(needle in r for r in out["reasons"])
    assert _bare_text(bare) == BARE


def test_start_count_refuses_without_claudecode(bare):
    rc, out, _ = run(START, bare, claudecode=None)
    assert rc == 1 and _bare_text(bare) == BARE


# ------------------------------------------------------------------ --gate (Nick, 2026-12-24)
# Harm: a fire that got past a closed rule's gate is counted, but nothing brings the rule back.

CLOSED = RULE.replace("promoted: no", "promoted: hook, 2026-11-25\n  promoted_date: 2026-11-25")


@pytest.mark.parametrize("answer, field", [("past", "2026-12-09, 2026-12-18"),
                                           ("stopped", "2026-12-09"), ("unknown", "2026-12-09")])
def test_bump_gate_counts_every_fire_and_dates_only_those_past_the_gate(mem, answer, field):
    import yaml
    (mem / "feedback_example_rule.md").write_text(CLOSED.replace(
        "  last_cited", '  past_gate: "2026-12-09"\n  last_cited'), encoding="utf-8")
    code, _, p = run(["bump", "feedback_example_rule.md", "--fire", "2026-12-18: again",
                      "--gate", answer], mem)
    assert code == 0, p.stdout + p.stderr
    meta = yaml.safe_load(text(mem).split("---")[1])["metadata"]
    assert (meta["occurrences"], meta["past_gate"]) == (3, field)
    assert f"2026-12-18: again [gate: {answer}]" in text(mem)


def test_bump_on_a_closed_rule_must_say_what_the_gate_did(mem):
    (mem / "feedback_example_rule.md").write_text(CLOSED, encoding="utf-8")
    code, out, _ = run(["bump", "feedback_example_rule.md", "--fire", "2026-12-18: it's back"], mem)
    assert code == 1 and out["action"] == "refused"
    assert text(mem) == CLOSED
    # The printed command, with a choice put in, is accepted as it stands.
    import shlex
    words = shlex.split(out["reasons"][0].split("tools/memory_write.py ")[1])
    assert words[1] == str(mem / "feedback_example_rule.md")   # a run on a copy stays on the copy
    code, _, p = run([w.replace("CHOICE", "past") for w in words], mem)
    assert code == 0, p.stdout + p.stderr


@pytest.mark.parametrize("fire", ["closed 2026-11-25, failed again on 2026-12-22",
                                  "2026-11-25: failed on the day it closed"])
@pytest.mark.parametrize("rule", [CLOSED, CLOSED.replace("\n  promoted_date: 2026-11-25", "")],
                         ids=["promoted_date", "date only in promoted"])
def test_bump_past_the_gate_refuses_a_date_that_would_not_count(mem, fire, rule):
    # Harm: the bump reports success, but the date is ignored and the repeat stays hidden.
    (mem / "feedback_example_rule.md").write_text(rule, encoding="utf-8")
    code, out, _ = run(["bump", "feedback_example_rule.md", "--fire", fire, "--gate", "past"], mem)
    assert code == 1 and out["action"] == "refused"
    assert text(mem) == rule


@pytest.mark.parametrize("bad, args", [
    ("2999-01-02", ["set", "feedback_example_rule.md", "promoted_date=2999-01-02"]),
    ("2999-01-02", ["set", "feedback_example_rule.md", "past_gate=2026-12-09, 2999-01-02"]),
    ("2999-01-02", ["bump", "feedback_example_rule.md", "--fire", "2999-01-02: x", "--gate", "past"]),
    ("2026-11-31", ["set", "feedback_example_rule.md", "past_gate=2026-11-31"]),
    ("2026-11-31", ["bump", "feedback_example_rule.md", "--fire", "2026-11-31: x", "--gate", "past"]),
    ("DATES", ["set", "feedback_example_rule.md", "past_gate=DATES"])])   # printed by gate_not_said
def test_a_day_that_has_not_come_or_does_not_exist_is_refused(mem, bad, args):
    # Harm: a future close hides every fire until that day; a future fire outlives each new close;
    # a value with no real day in it is saved, reported as success and never counted.
    (mem / "feedback_example_rule.md").write_text(CLOSED, encoding="utf-8")
    code, out, _ = run(args, mem)
    assert code == 1 and out["action"] == "refused"
    assert bad in out["reasons"][0]
    assert text(mem) == CLOSED


def test_bump_from_lessons_lists_a_closed_rules_fire_as_not_said(mem, swarm):
    (mem / "feedback_example_rule.md").write_text(CLOSED, encoding="utf-8")
    code, plan, _ = run(["bump-from-lessons", "--repo-root", str(swarm), "--dry-run"], mem)
    assert plan["bump"][0]["command"].endswith(" --gate unknown")   # it runs as printed
    code, out, p = run(["bump-from-lessons", "--repo-root", str(swarm)], mem)
    assert code == 0, p.stdout + p.stderr
    assert [b["occurrences"] for b in out["bumped"]] == [3]
    assert [x["rule"] for x in out["gate_not_said"]] == ["feedback_example_rule.md"]
    assert text(mem).rstrip().endswith("[gate: unknown]")   # as the printed command writes it


def test_bump_from_lessons_does_not_list_an_open_rules_fire_as_not_said(mem, swarm):
    code, out, p = run(["bump-from-lessons", "--repo-root", str(swarm)], mem)
    assert code == 0, p.stdout + p.stderr
    assert [b["occurrences"] for b in out["bumped"]] == [3] and out["gate_not_said"] == []


def test_a_counted_fire_whose_date_was_not_saved_exits_1(mem, monkeypatch, capsys):
    # Harm: exit 0 would read as saved, and the rule would not come back.
    monkeypatch.syspath_prepend(str(SCRIPT.parent))
    import memory_write as mw

    def refuse(*_a, **_k):
        raise mw.mf.WriteRefused(["refused here"])

    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setattr(mw.mf, "write", refuse)
    f = mem / "feedback_example_rule.md"
    f.write_text(CLOSED, encoding="utf-8")
    code = mw.main(["--memory-dir", str(mem), "bump", str(f), "--fire", "2026-12-18: again",
                    "--gate", "past"])
    out = json.loads(capsys.readouterr().out)
    assert code == 1 and out["action"] == "bumped_but_past_gate_not_saved"
    assert out["occurrences"] == 3 and "do not bump again" in out["reasons"][-1]
