"""The cross-model wrapper: prompt assembly, finding extraction, ledger landing.

WHY THIS FILE EXISTS
--------------------
Two failure modes have already cost real work and are pinned here.

1. `-o` captures Codex's closing CHAT MESSAGE, not its artifact. On 2026-09-02 that
   returned a 6-line summary while the real 318-line plan went to a path Codex chose.
   So the prompt MUST instruct it to write the file itself.
2. A sandboxed model's environment claims are false in the same confident register as
   its true findings ("automation is off, launchctl returned zero jobs" -- all ten were
   loaded). The wrapper answers those questions in the real shell and pastes the answers
   in, so the model never has to guess. If that injection breaks, the discount rule goes
   back to being something a human has to remember, which is where it failed before.
"""
import hashlib
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import time
from datetime import timedelta
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from tools import codex_verify as cv  # noqa: E402
from tools import cross_model_gate as gate  # noqa: E402


def _require_model_binary(model):
    """Skip, naming the binary, when this model's CLI is not installed on this machine.

    Asks cv.resolve_binary, the resolver the product dispatches through, and not
    shutil.which: cursor-agent installs to ~/.local/bin, which is often NOT on the PATH
    a test harness runs with, so a which-check would skip on a machine that has it."""
    binary = cv.MODELS[model].argv[0]
    try:
        cv.resolve_binary(binary)
    except RuntimeError:
        pytest.skip(f"optional dependency {binary} (the {model} CLI) is not installed")


def test_the_binary_lookup_defaults_the_skip_relies_on_are_pinned():
    # Keeps the optional-dependency skip above honest: it trusts these values, so a change
    # to them must fail here instead of silently skipping the grok tests where grok exists.
    assert cv.EXTRA_BIN_DIRS == (Path.home() / ".local" / "bin", Path.home() / "bin")
    assert cv.MODELS["grok"].argv[0] == "cursor-agent"
    assert cv.MODELS["codex"].argv[0] == "codex"


# --- the prompt ---------------------------------------------------------------

def _prompt(tmp_path, target="the drain fixes", question="", prior=None):
    return cv.build_prompt(tmp_path, target, question, tmp_path / "r.md", prior)


def test_the_prompt_tells_codex_to_write_the_file_itself(tmp_path):
    """The -o trap. Without this instruction the artifact is lost every run."""
    p = _prompt(tmp_path)
    assert "Write the FILE yourself" in p
    assert str(tmp_path / "r.md") in p


def test_the_prompt_carries_the_sandbox_warning(tmp_path):
    p = _prompt(tmp_path)
    assert "make NO claims about live environment state" in p
    assert "launchctl returned zero jobs" in p, (
        "the warning must cite the concrete false finding; an abstract caution is the "
        "kind of prose this project has measured converting at zero")


def test_the_warning_precedes_the_facts_it_points_at(tmp_path):
    """It says 'given below'. A prompt whose own cross-reference is backwards invites
    the model to go probing anyway."""
    p = _prompt(tmp_path)
    assert p.index("make NO claims") < p.index("ESTABLISHED ENVIRONMENT FACTS")


def test_environment_facts_are_gathered_in_the_real_shell(tmp_path):
    """THE FIX FOR THE SANDBOX PROBLEM. Not 'trust the model less' -- 'stop asking it
    questions its isolation guarantees it will answer wrongly'."""
    facts = cv.gather_env_facts(REPO_ROOT)
    assert "loaded launchd jobs:" in facts
    assert "git HEAD:" in facts
    # The probe ran here, so it reports the real machine, not a sandbox.
    # Only the HEAD line: on a clean tree the next line reads "working tree: <empty>", which is
    # true, and a fixed 80-character window reached it whenever the commit subject was short.
    assert "<empty>" not in facts.split("git HEAD:")[1].splitlines()[0]


def test_a_failing_probe_does_not_break_the_prompt(tmp_path, monkeypatch):
    """A wrapper that dies because one probe failed is worse than one that says so."""
    monkeypatch.setattr(cv, "ENV_PROBES", [("bogus", "exit 7 && echo nope")])
    facts = cv.gather_env_facts(tmp_path)
    assert "bogus" in facts


def test_the_prompt_demands_a_machine_readable_block(tmp_path):
    p = _prompt(tmp_path)
    assert "## FINDINGS (machine-readable)" in p
    assert "reaches nobody" in p


def test_a_prior_report_is_referenced_when_given(tmp_path):
    """Round three's value came from making it check its OWN prior review rather than
    re-derive it."""
    p = _prompt(tmp_path, prior="output/analysis/prior.md")
    assert "output/analysis/prior.md" in p and "prior review" in p


def test_no_prior_no_dangling_reference(tmp_path):
    assert "prior review" not in _prompt(tmp_path)


def test_the_prompt_asks_for_defects_not_agreement(tmp_path):
    """Measured: 'what do you think of this framing' returns thoughtful agreement,
    which is worth nothing. A falsifiable target broke the framing in one pass."""
    p = _prompt(tmp_path).lower()
    assert "assume it is wrong" in p
    assert "agreement is worth nothing" in p


# --- finding extraction -------------------------------------------------------

def _report(tmp_path, body):
    r = tmp_path / "r.md"
    r.write_text(body, encoding="utf-8")
    return r


def test_findings_are_parsed_from_the_marked_block(tmp_path):
    r = _report(tmp_path, 'prose\n\n## FINDINGS (machine-readable)\n'
                          '[{"id":"F1","severity":"P0","summary":"ack races a scan"}]\n')
    got = cv.parse_findings(r)
    assert len(got) == 1
    assert got[0]["id"] == "F1" and got[0]["severity"] == "P0"


def test_a_parsed_finding_starts_UNDISPOSITIONED(tmp_path):
    """The drain lesson. A finding that arrives already resolved is a finding nobody
    ever looks at."""
    r = _report(tmp_path, '## FINDINGS (machine-readable)\n[{"summary":"x"}]')
    assert cv.parse_findings(r)[0]["disposition"] is None


def test_nested_brackets_inside_the_array_do_not_truncate_it(tmp_path):
    r = _report(tmp_path, '## FINDINGS (machine-readable)\n'
                          '[{"summary":"see foo[0] and bar[1]","id":"F1"},'
                          '{"summary":"second","id":"F2"}]')
    assert [f["id"] for f in cv.parse_findings(r)] == ["F1", "F2"]


def test_prose_after_the_array_is_ignored(tmp_path):
    r = _report(tmp_path, '## FINDINGS (machine-readable)\n[{"summary":"x"}]\n\n'
                          'Some closing thoughts with a stray ] bracket.')
    assert len(cv.parse_findings(r)) == 1


@pytest.mark.parametrize("body", [
    "no marker at all",
    "## FINDINGS (machine-readable)\nbut no array",
    "## FINDINGS (machine-readable)\n[not, valid, json",
    "## FINDINGS (machine-readable)\n[{}]",
])
def test_malformed_findings_yield_nothing_rather_than_raising(tmp_path, body):
    assert cv.parse_findings(_report(tmp_path, body)) == []


def test_a_missing_report_yields_no_findings(tmp_path):
    assert cv.parse_findings(tmp_path / "absent.md") == []


# --- landing in the ledger ----------------------------------------------------

def test_a_run_appends_a_ledger_row_the_gate_can_read(tmp_path, monkeypatch):
    """THE CONSUMER. The owner, 2026-09-03: 'make sure the output actually feeds into
    something else.' A report with no ledger row is the career-scan drain again."""
    report = tmp_path / "out" / "r.md"

    def fake_codex(cmd, **kw):
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text('## FINDINGS (machine-readable)\n'
                          '[{"id":"F1","severity":"P0","summary":"real defect"}]',
                          encoding="utf-8")
        import subprocess
        return subprocess.CompletedProcess(cmd, 0, "closing message", "")

    # A real repo: since 2026-11-16 the row carries the reviewed tree, and the gate
    # matches it against the pushed tip's tree. Outside a repo the tree is null and
    # the row covers nothing (test_outside_a_git_repo_the_tree_is_null_not_absent).
    git = _git_repo(tmp_path)
    real_run = subprocess.run
    monkeypatch.setattr(cv.subprocess, "run",
                        lambda cmd, **kw: real_run(cmd, **kw)
                        if isinstance(cmd, str) or kw.get("shell") or cmd[0] == "git"
                        else fake_codex(cmd, **kw))
    out = cv.run(tmp_path, "the drain", ["tools/scanner.py"], "", report, None, False)
    assert out["status"] == "ok" and out["open_findings"] == 1
    tip = git("rev-parse", "HEAD")

    rows = gate.read_ledger(tmp_path)
    assert len(rows) == 1
    assert rows[0]["paths"] == ["tools/scanner.py"] and rows[0]["waived"] is False
    # ...it COVERS exactly that path, but its own open P0 blocks the push (B2,
    # 2026-09-23) until the finding carries a disposition. Then it clears.
    v = gate.check(tmp_path, [("tools/scanner.py", 200, 40)], since=0, tip=tip)
    assert v.blocked is True and "1.F1" in v.message and "Uncovered" not in v.message
    import finding_write
    finding_write.set_disposition(tmp_path, "1.F1", "fixed", "test: fixed in place")
    assert gate.check(tmp_path, [("tools/scanner.py", 200, 40)], since=0,
                      tip=tip).blocked is False


def test_a_run_that_writes_no_report_is_not_recorded_as_success(tmp_path, monkeypatch):
    """Codex answering in chat instead of writing the file is the -o trap recurring.
    It must not read as a completed verification."""
    import subprocess
    monkeypatch.setattr(cv.subprocess, "run",
                        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, "", ""))
    out = cv.run(tmp_path, "t", ["tools/x.py"], "", tmp_path / "never.md", None, False)
    assert out["status"] == "no_report_written"


def test_print_only_calls_nothing(tmp_path, monkeypatch):
    def explode(*a, **k):
        raise AssertionError("--print-only must not invoke codex")
    monkeypatch.setattr(cv.subprocess, "run", explode)
    # gather_env_facts legitimately shells out; stub it so the guard is unambiguous.
    monkeypatch.setattr(cv, "gather_env_facts", lambda root: "FACTS")
    out = cv.run(tmp_path, "t", [], "", tmp_path / "r.md", None, True)
    assert out["status"] == "printed"
    assert not (tmp_path / "r.md").exists()


# ---------------------------------------------------------------------------
# HOW MUCH TO FEED IT. The owner, 2026-09-03: "I want to make sure that codex is fed the
# right amount of information to validate."
#
# The evidence across four real runs says the payload that earns its keep is: the
# NUMBERED CLAIMS, the DIFF of what changed, the prior review, and -- the single
# highest-value ingredient, from the 2026-09-03 run -- MY OWN KNOWN ERRORS, which let
# it say which of my conclusions rested on contaminated evidence. It corrected four of
# seven claims that way. "What do you think of this framing" returns agreement.
#
# And two modes with OPPOSITE information rules, enforced here rather than remembered:
#   verify  -- check THIS work. Anchoring is required; independence comes from being a
#              different model, not from ignorance.
#   diverge -- an independent take on the same goal. Per the anti-anchoring rule, an
#              agent that has seen the artifact drifts toward it even when told not to,
#              and the contamination is SILENT. So the wrapper refuses to attach it.
# ---------------------------------------------------------------------------

def test_verify_mode_attaches_the_diff(tmp_path, monkeypatch):
    monkeypatch.setattr(cv, "gather_env_facts", lambda root: "FACTS")
    monkeypatch.setattr(cv, "gather_diff", lambda root, paths: "--- a/x.py\n+added")
    p = cv.build_prompt(tmp_path, "t", "", tmp_path / "r.md", None,
                        mode="verify", paths=["x.py"], claims=[], known_errors="")
    assert "+added" in p


def test_verify_mode_numbers_the_claims(tmp_path, monkeypatch):
    monkeypatch.setattr(cv, "gather_env_facts", lambda root: "FACTS")
    monkeypatch.setattr(cv, "gather_diff", lambda root, paths: "")
    p = cv.build_prompt(tmp_path, "t", "", tmp_path / "r.md", None, mode="verify",
                        paths=[], claims=["the queue is a pending log",
                                          "no role can be lost"], known_errors="")
    assert "1. the queue is a pending log" in p
    assert "2. no role can be lost" in p
    assert "WRONG" in p


def _mode_prompt(root, mode):
    return cv.build_prompt(root, "t", "", root / "r.md", None, mode=mode)


@pytest.mark.parametrize("mode", ["verify", "diverge"])
def test_a_linked_worktree_review_is_told_gitignored_files_are_out_of_view(tmp_path, mode):
    """2779.F1 and 2804.F1: false P0s about output/ files held in the main checkout.
    Diverge reads the same files, so it gets the note too. The main checkout gets none:
    output/analysis is readable there, so a missing file can be a real finding."""
    main, wt = tmp_path / "main", tmp_path / "wt"
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "init", "-q", str(main)], check=True)
    subprocess.run([*git, "-C", str(main), "commit", "-q", "--allow-empty", "-m", "x"], check=True)
    subprocess.run([*git, "-C", str(main), "worktree", "add", "-q", "--detach", str(wt)], check=True)
    p = " ".join(_mode_prompt(wt, mode).split())
    assert "do NOT report such a file as missing" in p
    assert "a file missing from them or from anywhere else is still a finding" in p
    assert cv.WORKTREE_WARNING not in _mode_prompt(main, mode)


@pytest.mark.parametrize("mode", ["verify", "diverge"])
def test_a_git_file_that_is_not_a_worktree_gets_no_worktree_note(tmp_path, mode):
    """--separate-git-dir also leaves a .git FILE, in a checkout that is the main one."""
    root = tmp_path / "co"
    subprocess.run(["git", "init", "-q", "--separate-git-dir", str(tmp_path / "store"),
                    str(root)], check=True)
    assert (root / ".git").is_file()
    assert cv.WORKTREE_WARNING not in _mode_prompt(root, mode)


def test_verify_mode_carries_my_own_known_errors(tmp_path, monkeypatch):
    """The highest-value ingredient measured so far. Telling it what I already got
    wrong let it identify which surviving conclusions rested on bad evidence."""
    monkeypatch.setattr(cv, "gather_env_facts", lambda root: "FACTS")
    monkeypatch.setattr(cv, "gather_diff", lambda root, paths: "")
    p = cv.build_prompt(tmp_path, "t", "", tmp_path / "r.md", None, mode="verify",
                        paths=[], claims=[], known_errors="I ran with a stripped env")
    assert "stripped env" in p
    assert "calibrate" in p.lower()


def test_diverge_mode_REFUSES_the_diff_and_the_claims(tmp_path, monkeypatch):
    """Structural anti-anchoring. The contamination is silent -- output LOOKS
    independent while drifting toward the original -- so this cannot be a reminder."""
    monkeypatch.setattr(cv, "gather_env_facts", lambda root: "FACTS")
    monkeypatch.setattr(cv, "gather_diff",
                        lambda root, paths: "SHOULD NOT APPEAR")
    p = cv.build_prompt(tmp_path, "reach the goal", "", tmp_path / "r.md", None,
                        mode="diverge", paths=["x.py"],
                        claims=["my existing conclusion"], known_errors="")
    assert "SHOULD NOT APPEAR" not in p
    assert "my existing conclusion" not in p
    assert "independent" in p.lower()


def test_diverge_mode_still_gets_the_goal_and_the_sandbox_warning(tmp_path, monkeypatch):
    monkeypatch.setattr(cv, "gather_env_facts", lambda root: "FACTS")
    p = cv.build_prompt(tmp_path, "build a role drain", "", tmp_path / "r.md", None,
                        mode="diverge", paths=[], claims=[], known_errors="")
    assert "build a role drain" in p
    assert "make NO claims about live environment state" in p


def _tiny_repo(tmp_path):
    """A real git repo, because `git diff` is the thing under test and stubbing it
    would leave the only code path that matters unexercised."""
    import subprocess
    env = {"PATH": "/usr/bin:/bin:/usr/local/bin", "HOME": str(tmp_path),
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    def git(*a):
        return subprocess.run(["git"] + list(a), cwd=str(tmp_path), env=env,
                              capture_output=True, text=True)
    git("init", "-q")
    (tmp_path / "a.py").write_text("original\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("other\n", encoding="utf-8")
    git("add", "-A"); git("commit", "-qm", "base")
    (tmp_path / "a.py").write_text("CHANGED_A\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("CHANGED_B\n", encoding="utf-8")
    return tmp_path


def test_gather_diff_returns_the_real_diff(tmp_path):
    got = cv.gather_diff(_tiny_repo(tmp_path), ["a.py"])
    assert "CHANGED_A" in got, "the diff never reached the prompt"


def test_gather_diff_is_scoped_to_the_named_paths(tmp_path):
    """Feeding the whole repo's diff buries the signal it is supposed to surface."""
    got = cv.gather_diff(_tiny_repo(tmp_path), ["a.py"])
    assert "CHANGED_B" not in got, "an unnamed path leaked into the payload"


def test_an_unknown_mode_is_refused(tmp_path):
    with pytest.raises(ValueError):
        cv.build_prompt(tmp_path, "t", "", tmp_path / "r.md", None,
                        mode="whatever", paths=[], claims=[], known_errors="")


# --- the CLI ------------------------------------------------------------------

def _cli(args, tmp_path):
    import subprocess
    return subprocess.run(
        [sys.executable, str(REPO_ROOT / "tools" / "codex_verify.py"),
         "--repo-root", str(tmp_path)] + args,
        capture_output=True, text=True,
        env={"PYTHONIOENCODING": "utf-8", "PATH": "/usr/bin:/bin"})


def test_cli_print_only_emits_the_prompt_and_spends_nothing(tmp_path):
    r = _cli(["--target", "a thing", "--print-only",
              "--claim", "claim one"], tmp_path)
    assert r.returncode == 0, r.stderr
    assert "1. claim one" in r.stdout
    assert "Assume it is wrong" in r.stdout


def test_cli_diverge_mode_withholds_the_claims(tmp_path):
    r = _cli(["--target", "a goal", "--print-only", "--mode", "diverge",
              "--claim", "SHOULD NOT APPEAR"], tmp_path)
    assert r.returncode == 0, r.stderr
    assert "SHOULD NOT APPEAR" not in r.stdout
    assert "independent" in r.stdout.lower()


def test_cli_requires_a_target(tmp_path):
    assert _cli(["--print-only"], tmp_path).returncode != 0


def test_cli_names_the_report_after_the_target_and_the_date(tmp_path):
    from datetime import datetime
    import re
    r = _cli(["--target", "The Drain Fixes", "--print-only"], tmp_path)
    assert re.search(rf"{datetime.now().strftime('%m%d%y')}-codex-the-drain-fixes-\d{{6}}[0-9a-f]{{4}}\.md",
                     r.stdout), r.stdout


def test_two_same_day_runs_get_two_report_paths(tmp_path):
    """9a: date + model + slug alone let a second run overwrite the first report."""
    from datetime import datetime
    now = datetime(2026, 1, 7, 9, 30, 5)
    a = cv.default_report_path(tmp_path, "codex", "Same Target", now=now)
    b = cv.default_report_path(tmp_path, "codex", "Same Target", now=now)
    assert a != b and a.parent == b.parent == tmp_path / "output" / "analysis"
    assert cv.default_report_path(tmp_path, "grok", "A b", now=now, run_id="X").name == \
        "010726-grok-a-b-X.md"
    assert cv.default_report_path(tmp_path, "codex", "A b", now=now).name.startswith("010726-codex-a-b-093005")


def test_every_run_prints_the_open_p0_line(tmp_path, monkeypatch):
    monkeypatch.setattr(cv.gate, "open_p0_against", lambda root, paths: [{"addr": "1.F1"}] if "x.py" in paths else [])
    assert cv.open_p0_line(tmp_path, ["x.py"]) == "open P0s on these paths: 1; P1/P2 do not block the push"
    assert cv.open_p0_line(tmp_path, []) == "open P0s on these paths: 0; P1/P2 do not block the push"

    def boom(root, paths):
        raise OSError("ledger")
    monkeypatch.setattr(cv.gate, "open_p0_against", boom)
    assert cv.open_p0_line(tmp_path, ["x.py"]).startswith("open P0s on these paths: unknown (OSError)")


def test_the_cli_prints_the_open_p0_line(tmp_path):
    r = _cli(["--target", "t", "--print-only", "--paths", "tools/x.py"], tmp_path)
    assert "open P0s on these paths: 0; P1/P2 do not block the push" in r.stderr


def test_a_reported_run_that_wrote_nothing_exits_nonzero(tmp_path, monkeypatch):
    """Exit status is what a caller or a skill branches on. 'ok' for a run that
    produced no artifact is the -o trap reported as success."""
    import subprocess
    monkeypatch.setattr(cv.subprocess, "run",
                        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, "", ""))
    monkeypatch.setattr(cv, "gather_env_facts", lambda root: "FACTS")
    rc = cv.main(["--target", "t", "--repo-root", str(tmp_path),
                  "--report", str(tmp_path / "never.md")])
    assert rc == 1


# --- prompt hygiene (surviving-mutant coverage) -------------------------------

def _p(tmp_path, monkeypatch, **kw):
    monkeypatch.setattr(cv, "gather_env_facts", lambda root: "FACTS")
    monkeypatch.setattr(cv, "gather_diff", lambda root, paths: kw.pop("diff", ""))
    base = dict(mode="verify", paths=[], claims=[], known_errors="")
    base.update(kw)
    return cv.build_prompt(tmp_path, "t", kw.pop("question", "") if False else
                           base.pop("question", ""), tmp_path / "r.md", None, **base)


def test_no_empty_claims_section_when_there_are_no_claims(tmp_path, monkeypatch):
    """An empty labelled section is noise that trains the reader to skim the prompt."""
    assert "CLAIMS TO CHECK" not in _p(tmp_path, monkeypatch)


def test_no_empty_known_errors_section(tmp_path, monkeypatch):
    assert "MISTAKES I HAVE ALREADY MADE" not in _p(tmp_path, monkeypatch)


def test_no_empty_diff_block(tmp_path, monkeypatch):
    assert "```diff" not in _p(tmp_path, monkeypatch)


def test_a_question_is_included_when_given(tmp_path, monkeypatch):
    p = _p(tmp_path, monkeypatch, question="does the ack race a scan?")
    assert "does the ack race a scan?" in p


def test_no_empty_question_section(tmp_path, monkeypatch):
    assert "SPECIFIC QUESTIONS" not in _p(tmp_path, monkeypatch)


def test_gather_diff_returns_empty_for_no_paths(tmp_path):
    assert cv.gather_diff(tmp_path, []) == ""


def test_gather_diff_survives_a_git_failure(tmp_path):
    """tmp_path is not a git repo; the wrapper must degrade, not abort the run."""
    assert cv.gather_diff(tmp_path, ["x.py"]) == ""


def test_the_report_directory_is_created(tmp_path, monkeypatch):
    """Codex is told to write to this path; if its parent does not exist the run
    silently produces nothing and the ledger records a verification that never was."""
    import subprocess
    deep = tmp_path / "a" / "b" / "r.md"

    def fake(cmd, **kw):
        deep.write_text("## FINDINGS (machine-readable)\n[]", encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(cv.subprocess, "run", fake)
    monkeypatch.setattr(cv, "gather_env_facts", lambda root: "FACTS")
    out = cv.run(tmp_path, "t", [], "", deep, None, False)
    assert out["status"] == "ok"


def test_an_explicit_report_path_is_honoured(tmp_path, monkeypatch, capsys):
    """rc == 0 alone would pass even if --report were ignored and the dated default
    used instead -- so assert the path Codex is actually TOLD to write to."""
    monkeypatch.setattr(cv, "gather_env_facts", lambda root: "FACTS")
    chosen = tmp_path / "chosen.md"
    rc = cv.main(["--target", "t", "--repo-root", str(tmp_path), "--print-only",
                  "--report", str(chosen)])
    out = capsys.readouterr().out
    assert rc == 0
    assert str(chosen) in out
    assert "-codex-t.md" not in out, "the dated default overrode --report"


def test_the_cli_emits_json_on_a_real_run(tmp_path, monkeypatch, capsys):
    import subprocess
    monkeypatch.setattr(cv, "gather_env_facts", lambda root: "FACTS")
    monkeypatch.setattr(cv.subprocess, "run",
                        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, "", ""))
    cv.main(["--target", "t", "--repo-root", str(tmp_path),
             "--report", str(tmp_path / "r.md")])
    assert json.loads(capsys.readouterr().out)["status"] == "no_report_written"


# --- F5: a run that did not complete must not be recorded as a verification -------
# Origin: cross-model review 2026-09-03 found that codex_verify appended a
# gate-clearing ledger row unconditionally. rc and report_written were recorded and
# read by nobody; a crashed run, or one that re-read a report left behind by an
# EARLIER run, cleared the push. Fixed 2026-09-06.

def test_report_written_this_run_rejects_a_preexisting_file(tmp_path):
    """The stale-report half of F5. A file older than the run is not this run's work."""
    import time as _t
    stale = tmp_path / "old.md"
    stale.write_text("from yesterday", encoding="utf-8")
    started = _t.time() + 10  # the run began after the file was written
    assert cv.report_written_this_run(stale, started) is False


def test_report_written_this_run_accepts_a_file_written_after_the_start(tmp_path):
    import time as _t
    started = _t.time()
    fresh = tmp_path / "new.md"
    fresh.write_text("this run", encoding="utf-8")
    assert cv.report_written_this_run(fresh, started) is True


def test_report_written_this_run_is_false_when_nothing_was_written(tmp_path):
    import time as _t
    assert cv.report_written_this_run(tmp_path / "absent.md", _t.time()) is False


def test_has_findings_block_requires_the_exact_marker(tmp_path):
    """A report that ignored the output contract verified nothing this gate can read.
    Distinct from a clean review, which emits the marker with an empty array."""
    p = tmp_path / "r.md"
    p.write_text("# Report\n\nSome prose findings nobody can parse.\n", encoding="utf-8")
    assert cv.has_findings_block(p) is False
    p.write_text("# Report\n\n## FINDINGS (machine-readable)\n[]\n", encoding="utf-8")
    assert cv.has_findings_block(p) is True


def test_has_findings_block_is_false_for_a_missing_file(tmp_path):
    assert cv.has_findings_block(tmp_path / "nope.md") is False


def test_a_clean_review_with_zero_findings_still_counts_as_verified(tmp_path):
    """Zero findings is a legitimate outcome and must not read as a failed run."""
    p = tmp_path / "clean.md"
    p.write_text("## FINDINGS (machine-readable)\n[]\n", encoding="utf-8")
    assert cv.has_findings_block(p) is True
    assert cv.parse_findings(p) == []


# --- the location field (2026-09-06) --------------------------------------------
# review-findings-protocol.md requires every finding be verified at path:line before
# it enters anything. A finding with no location cannot be. 1.F12 was exactly that --
# a hedge about residual risk, no location, nothing to fix -- and it cost a full
# verification pass to discover. The field makes it visible at parse time.

def _report(tmp_path, array_json: str):
    p = tmp_path / "r.md"
    p.write_text(f"# R\n\n## FINDINGS (machine-readable)\n{array_json}\n",
                 encoding="utf-8")
    return p


def test_a_location_is_captured_when_present(tmp_path):
    p = _report(tmp_path, '[{"id":"F1","severity":"P0",'
                          '"location":"tools/x.py:42","summary":"boom"}]')
    assert cv.parse_findings(p)[0]["location"] == "tools/x.py:42"


def test_a_finding_without_a_location_is_KEPT_and_flagged_not_dropped(tmp_path):
    """Dropping it would be silent loss -- the defect class this repo has shipped
    twice, and the one the ledger itself was built in the shadow of. Flag, never
    discard: the finding may be real even though it is not yet actionable."""
    p = _report(tmp_path, '[{"id":"F1","severity":"P1","summary":"a vague worry"}]')
    found = cv.parse_findings(p)
    assert len(found) == 1
    assert found[0]["location"] is None
    assert found[0]["summary"] == "a vague worry"


@pytest.mark.parametrize("bad", ['""', '"   "', "null", "123", "[]", "{}"])
def test_a_non_string_or_blank_location_normalises_to_None(tmp_path, bad):
    p = _report(tmp_path, f'[{{"id":"F1","severity":"P1","location":{bad},'
                          f'"summary":"s"}}]')
    assert cv.parse_findings(p)[0]["location"] is None


def test_a_located_and_an_unlocated_finding_in_one_report_are_both_kept(tmp_path):
    p = _report(tmp_path, '[{"id":"F1","severity":"P0","location":"a.py:1",'
                          '"summary":"real"},'
                          '{"id":"F2","severity":"P1","summary":"vague"}]')
    found = cv.parse_findings(p)
    assert [f["location"] for f in found] == ["a.py:1", None]


def test_the_prompt_demands_a_location(tmp_path):
    """The parser records the field; the prompt is what makes the model emit it.
    If they drift apart every finding arrives unlocated and the flag becomes noise."""
    assert '"location"' in cv.REPORT_RULES
    assert "LOCATION IS REQUIRED" in cv.REPORT_RULES


def test_parse_findings_returns_empty_for_a_report_with_no_marker(tmp_path):
    """Without this the early return can be deleted and the suite stays green -- but
    the deleted version raises IndexError on `text.split(MARKER, 1)[1]`, so a report
    that ignored the output contract would crash the wrapper instead of recording an
    unverified run. Mutation survivor, 2026-09-06."""
    p = tmp_path / "no_marker.md"
    p.write_text("# Report\n\nProse only. No machine-readable section at all.\n",
                 encoding="utf-8")
    assert cv.parse_findings(p) == []


def test_parse_findings_returns_empty_for_a_missing_file(tmp_path):
    assert cv.parse_findings(tmp_path / "absent.md") == []


def test_the_prompt_permits_an_empty_findings_array():
    """The old framing ("Agreement is worth nothing") made returning zero findings feel
    like failure, and the measured result was P1 counts that never left 3-6 across
    twelve runs. A model with no legitimate way to say "nothing here" invents one."""
    assert "EMPTY ARRAY IS A VALID" in cv.REPORT_RULES
    assert "Do NOT manufacture a finding" in cv.REPORT_RULES


def test_the_prompt_defines_severity_by_consequence():
    """An undefined scale is the model's own, and it is not stable across runs."""
    for token in ("SEVERITY IS DEFINED BY CONSEQUENCE", "P0", "P1", "P2"):
        assert token in cv.REPORT_RULES


def test_a_marker_with_a_malformed_array_is_NOT_verified(tmp_path):
    """F4, cross-model review 2026-09-06. The marker alone was a fail-open inside the
    fix for a fail-open: the report parsed to zero findings, recorded verified=True,
    and cleared the push."""
    p = tmp_path / "bad.md"
    p.write_text("# R\n\n## FINDINGS (machine-readable)\n[{oops not json\n",
                 encoding="utf-8")
    assert cv.has_findings_block(p) is False
    assert cv.parse_findings(p) == []


def test_a_marker_with_a_json_object_instead_of_an_array_is_NOT_verified(tmp_path):
    p = tmp_path / "obj.md"
    p.write_text('# R\n\n## FINDINGS (machine-readable)\n{"id":"F1"}\n', encoding="utf-8")
    assert cv.has_findings_block(p) is False


def test_a_clean_empty_array_IS_still_verified(tmp_path):
    """Zero findings is a successful run. The fix for F4 must not turn it into a
    failed one, which would punish exactly the outcome REPORT_RULES asks for."""
    p = tmp_path / "clean.md"
    p.write_text("# R\n\n## FINDINGS (machine-readable)\n[]\n", encoding="utf-8")
    assert cv.has_findings_block(p) is True


@pytest.mark.parametrize("body,why", [
    ("## FINDINGS (machine-readable)\nno bracket at all\n", "marker but no array opens"),
    ("## FINDINGS (machine-readable)\n[{\"id\":\"F1\"}\n", "brackets never balance"),
    ("## FINDINGS (machine-readable)\n[[{\"id\":\"F1\"}]\n", "nested and unbalanced"),
])
def test_an_unclosed_or_absent_array_is_not_a_verified_report(tmp_path, body, why):
    """Each of these left a mutant alive in _findings_array on 2026-09-06: the scan
    could be broken at that branch and the suite stayed green."""
    p = tmp_path / "r.md"
    p.write_text(f"# R\n\n{body}", encoding="utf-8")
    assert cv.has_findings_block(p) is False, why
    assert cv.parse_findings(p) == [], why


def test_a_balanced_array_after_prose_still_parses(tmp_path):
    """The counterpart: the bracket matcher must still find a well-formed array, or
    the tests above would pass against a scanner that rejects everything."""
    p = tmp_path / "r.md"
    p.write_text('# R\n\n## FINDINGS (machine-readable)\n'
                 '[{"id":"F1","severity":"P0","location":"a.py:1","summary":"s"}]\n',
                 encoding="utf-8")
    assert cv.has_findings_block(p) is True
    assert [f["id"] for f in cv.parse_findings(p)] == ["F1"]


# --- the findings block must survive brackets inside strings -------------------
#
# Codex F6 on spec v3, 2026-09-07, verified before fixing. The scanner counted "[" and
# "]" without knowing about JSON string context, so an UNBALANCED bracket inside any
# string ended the array early, json.loads failed on the truncated slice, and the whole
# block was lost. A balanced pair such as list[0] survived, which is why this never
# fired in practice.
#
# Consequence is loss, not a false pass: has_findings_block then returns False and the
# row records verified=False, so the gate still fails closed. But the findings ARE the
# product of the run, and they vanished silently.

@pytest.mark.parametrize("summary", [
    "the trailing ] is unmatched",
    "the leading [ is unmatched",
    "a balanced list[0] index",
    'escaped " quote then ] bracket',
])
def test_findings_survive_brackets_inside_strings(tmp_path, summary):
    body = ('## FINDINGS (machine-readable)\n[{"id":"F1","summary":%s}]\n'
            % json.dumps(summary))
    got = cv.parse_findings(_report(tmp_path, body))
    assert [f["summary"] for f in got] == [summary]


def test_findings_survive_a_json_fence(tmp_path):
    """Both wired models emit the array inside a ```json fence."""
    body = ('## FINDINGS (machine-readable)\n\n```json\n'
            '[{"id":"F1","summary":"fenced ] bracket"}]\n```\n')
    assert len(cv.parse_findings(_report(tmp_path, body))) == 1


# A prose bracket ahead of the array still defeats the parse. That was considered and
# REJECTED as a fix: scanning later brackets makes an unclosed outer array succeed via
# its inner one, which is the exact fail-open the unclosed-array guard prevents.


def test_a_genuinely_malformed_array_still_yields_nothing(tmp_path):
    """Fail-closed must survive the fix: this is the guard whose loss would be a
    fail-open inside the fix for a fail-open."""
    body = '## FINDINGS (machine-readable)\n[not, valid, json'
    assert cv.parse_findings(_report(tmp_path, body)) == []
    assert cv.has_findings_block(_report(tmp_path, body)) is False


def test_a_marker_with_no_array_yields_nothing_even_if_the_text_ends_in_json(tmp_path):
    """The `at < 0` early return is load-bearing, not defensive decoration.

    Without it, raw_decode is called with index -1, which reads the LAST CHARACTER of
    the tail. A trailing digit is a valid JSON document, so the parser would return the
    integer 5 as if it were the findings array. A mutation forcing that branch false
    survived the suite until this test existed.
    """
    body = "## FINDINGS (machine-readable)\nno array here, count 5"
    assert cv.parse_findings(_report(tmp_path, body)) == []
    assert cv.has_findings_block(_report(tmp_path, body)) is False


# --- the model runs inside an OS-level jail ------------------------------------
#
# 2026-09-07. Demonstrated, not theorised: codex with --sandbox read-only and cwd set to
# an EMPTY temp dir read data/profile.md and reported its exact line count (84). Grok did
# the same and said so in its own report. Neither CLI has a read-scoping option:
# --add-dir controls WRITABLE dirs and -C sets the working root without bounding reads.
#
# So the boundary has to come from the OS. sandbox-exec denies the private trees at the
# kernel level while leaving the code under review readable, which was verified end to
# end before this was wired: PRIVATE DENIED, CODE 644, WRITE DENIED.

import shutil as _shutil

darwin_only = pytest.mark.skipif(
    sys.platform != "darwin" or not _shutil.which("sandbox-exec"),
    reason="sandbox-exec is a macOS facility")


def _fake_repo(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "secret.md").write_text("PRIVATE\n", encoding="utf-8")
    (tmp_path / "memory").mkdir()
    (tmp_path / "memory" / "note.md").write_text("PRIVATE\n", encoding="utf-8")
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "code.py").write_text("# public\n", encoding="utf-8")
    # A grok run scans its prompt against the main checkout's denylist and refuses when
    # there is none (codex_verify pii_gate, fails closed); a fictional token keeps it real.
    (tmp_path / "tools" / ".pii-denylist.txt").write_text("Zorpex Quandary\n", encoding="utf-8")
    (tmp_path / "tools" / ".pii-denylist-targetwords.txt").write_text("Lantern\n", encoding="utf-8")
    (tmp_path / "output" / "analysis").mkdir(parents=True)
    (tmp_path / "output" / "analysis" / "prior.md").write_text("prior\n", encoding="utf-8")
    (tmp_path / "output" / "acme").mkdir()
    (tmp_path / "output" / "acme" / "dossier.md").write_text("PRIVATE\n", encoding="utf-8")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    return tmp_path


def _readable(repo_root, path) -> bool:
    """Can a process jailed for a review of `repo_root` list `path`? Asked of the real
    sandbox, so the tests check what the jail does, not how the profile is spelled."""
    if sys.platform != "darwin" or not _shutil.which("sandbox-exec"):
        pytest.skip("sandbox-exec is a macOS facility")
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".sb", delete=False) as fh:
        fh.write(cv.sandbox_policy(repo_root))
    try:
        r = subprocess.run(["sandbox-exec", "-f", fh.name, "/bin/ls", str(path)],
                           capture_output=True, text=True)
    finally:
        Path(fh.name).unlink()
    assert "exceeds maximum" not in r.stderr, r.stderr      # an oversize profile is a failure
    return r.returncode == 0


@darwin_only
@pytest.mark.parametrize("rel,readable", [
    ("data/secret.md", False),
    ("memory/note.md", False),
    # CHANGED 2026-09-16: output/ is now READABLE. It holds the deliverables a
    # cross-model run is dispatched to review, and denying it produced reports written
    # without opening a single file under review. The sealed material moved to
    # seal_rules(), which is narrower and is applied last.
    ("output/acme/dossier.md", True),
    (".git/HEAD", False),                   # git objects carry the deleted history
    ("tools/code.py", True),                # code under review must stay readable
    ("output/analysis/prior.md", True),     # --prior reports must stay readable
])
def test_the_jail_denies_private_trees_and_allows_the_work(tmp_path, rel, readable):
    """The whole point: block the private trees WITHOUT blocking the review."""
    repo = _fake_repo(tmp_path)
    policy = tmp_path / "p.sb"
    policy.write_text(cv.sandbox_policy(repo), encoding="utf-8")
    proc = subprocess.run(
        ["sandbox-exec", "-f", str(policy), "/bin/cat", str(repo / rel)],
        capture_output=True, text=True)
    if readable:
        assert proc.returncode == 0, f"{rel} should be readable: {proc.stderr}"
    else:
        assert proc.returncode != 0, f"{rel} WAS READABLE -- the jail leaks"
        assert "not permitted" in proc.stderr.lower()


@darwin_only
def test_the_jail_denies_writes_into_the_repo(tmp_path):
    """codex's own sandbox is disabled inside the jail, so writes are governed here."""
    repo = _fake_repo(tmp_path)
    policy = tmp_path / "p.sb"
    policy.write_text(cv.sandbox_policy(repo), encoding="utf-8")
    proc = subprocess.run(
        ["sandbox-exec", "-f", str(policy), "/usr/bin/touch", str(repo / "tools" / "X")],
        capture_output=True, text=True)
    assert proc.returncode != 0
    assert not (repo / "tools" / "X").exists()


def test_the_dispatch_argv_is_wrapped_in_the_jail(tmp_path):
    argv = cv.jailed_argv(tmp_path, tmp_path / "p.sb")
    assert argv[0] == "sandbox-exec"
    assert argv[1] == "-f"
    # Absolute since 2026-09-16; the property is that the codex binary is what gets
    # wrapped, not that the string "codex" appears.
    assert any(Path(a).name == "codex" for a in argv)
    assert "--dangerously-bypass-approvals-and-sandbox" in argv, (
        "codex's inner sandbox must be OFF inside the jail: nesting it made codex stop "
        "attempting reads entirely (715 tokens, no shell trace)")


def test_a_missing_sandbox_binary_fails_closed(tmp_path, monkeypatch):
    """A verifier that silently loses its jail is the false-zero defect wearing a hat."""
    monkeypatch.setattr(cv.shutil, "which", lambda _n: None)
    with pytest.raises(RuntimeError, match="sandbox-exec"):
        cv.jailed_argv(tmp_path, tmp_path / "p.sb")


@darwin_only
def test_an_explicit_report_destination_is_writable_but_not_readable(tmp_path):
    """--report outside output/analysis must still work, without widening READS. A
    place to write is not a reason to open the private trees."""
    repo = _fake_repo(tmp_path)
    elsewhere = tmp_path / "reports"
    elsewhere.mkdir()
    policy = tmp_path / "p.sb"
    policy.write_text(cv.sandbox_policy(repo, extra_writable=[elsewhere]),
                      encoding="utf-8")
    wrote = subprocess.run(
        ["sandbox-exec", "-f", str(policy), "/usr/bin/touch", str(elsewhere / "r.md")],
        capture_output=True, text=True)
    assert wrote.returncode == 0, wrote.stderr
    still_denied = subprocess.run(
        ["sandbox-exec", "-f", str(policy), "/bin/cat", str(repo / "data" / "secret.md")],
        capture_output=True, text=True)
    assert still_denied.returncode != 0, "widening writes must not widen reads"


@darwin_only
def test_the_review_tree_stays_writable(tmp_path):
    """The default report lands in output/analysis. Dropping that allow makes every
    run fail with nothing written, and a mutation doing exactly that survived."""
    repo = _fake_repo(tmp_path)
    policy = tmp_path / "p.sb"
    policy.write_text(cv.sandbox_policy(repo), encoding="utf-8")
    proc = subprocess.run(
        ["sandbox-exec", "-f", str(policy), "/usr/bin/touch",
         str(repo / "output" / "analysis" / "report.md")],
        capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


@darwin_only
def test_an_empty_policy_is_rejected_rather_than_ignored(tmp_path):
    """Documents WHY a dropped write_text is survivable rather than catastrophic:
    seatbelt refuses a profile with no version line instead of allowing everything.
    Recorded because 'the guard silently became a no-op' is the failure this repo has
    shipped twice, and here it provably does not."""
    empty = tmp_path / "empty.sb"
    empty.write_text("", encoding="utf-8")
    proc = subprocess.run(["sandbox-exec", "-f", str(empty), "/bin/cat",
                           str(_fake_repo(tmp_path) / "tools" / "code.py")],
                          capture_output=True, text=True)
    assert proc.returncode != 0
    assert "version" in proc.stderr.lower()


def test_run_writes_a_real_policy_and_removes_it_afterwards(tmp_path, monkeypatch):
    """Kills two survivors at once: dropping the write_text (leaving an EMPTY profile)
    and dropping the unlink (leaking a policy file per run)."""
    repo = _fake_repo(tmp_path)
    report = repo / "output" / "analysis" / "r.md"
    seen = {}
    real_run = cv.subprocess.run

    def fake_run(argv, **kw):
        if isinstance(argv, list) and argv and argv[0] == "sandbox-exec":
            policy = Path(argv[2])
            seen["path"] = policy
            seen["text"] = policy.read_text(encoding="utf-8")
            report.write_text("r\n## FINDINGS (machine-readable)\n[]\n", encoding="utf-8")

            class _P:
                returncode, stdout, stderr = 0, "", ""
            return _P()
        return real_run(argv, **kw)

    monkeypatch.setattr(cv.subprocess, "run", fake_run)
    cv.run(repo, "t", [], "", report, None, False)

    assert seen, "run() never dispatched through sandbox-exec"
    assert "(version 1)" in seen["text"], "an empty profile is not a jail"
    assert 'deny file-read*' in seen["text"]
    assert not seen["path"].exists(), "the policy file leaked"


# --- models are data ----------------------------------------------------------
#
# Until 2026-09-07 the codex argv was hardcoded at a single subprocess.run call and
# WIRED_MODELS was the one-tuple ("codex",), so models_required() silently halved every
# tier-2 and tier-3 requirement: the highest blast-radius changes were reviewed at half
# their specified rigour and had been since the gate was built.

def test_every_model_declares_a_family():
    """Cross-model review F2 (P0): the table had no family metadata while the gate
    counted model LABELS, so two aliases of one provider would have counted as two
    independent perspectives -- the anchoring failure the gate exists to defeat."""
    assert cv.MODELS
    for name, m in cv.MODELS.items():
        assert m.family.strip(), f"{name} declares no family"


def test_the_wired_models_span_more_than_one_family():
    """A second model that shares a family with the first is a second invoice, not a
    second perspective."""
    families = {m.family for m in cv.MODELS.values()}
    assert len(families) == len(cv.MODELS), f"family collision: {families}"


def test_a_same_family_verifier_is_additive_never_sufficient():
    """SUPERSEDES test_no_model_shares_the_authors_family (2026-09-16).

    The old rule refused any Anthropic verifier outright, on the reasoning that Claude
    verifying Claude is anchoring in a second opinion's coat. It was replaced on
    evidence: a Fable pass found the single most valuable defect on a real deliverable
    that neither cross-family model reached. The protection did not go away, it moved
    into the gate -- a same-family model may RAISE the count and may never BE the count.

    So the invariant is no longer "no Anthropic model exists". It is "the wired set
    still contains a model outside the author's family", which is what makes the gate's
    AUTHOR_FAMILY rule satisfiable at all.
    """
    families = {m.family for m in cv.MODELS.values()}
    assert families - {gate.AUTHOR_FAMILY}, (
        "every wired model shares the author's family; no push could ever be covered")


def test_every_wired_gate_model_exists_in_codex_verify():
    """The gate's WIRED_MODELS activates tier requirements. A name there with no Model
    behind it would demand a verification nobody can run."""
    assert set(gate.WIRED_MODELS) <= set(cv.MODELS), (
        f"gate wires {set(gate.WIRED_MODELS) - set(cv.MODELS)} with no dispatchable model")


@pytest.mark.parametrize("name", ["codex", "grok"])
def test_jailed_argv_dispatches_the_named_model(tmp_path, name):
    _require_model_binary(name)
    argv = cv.jailed_argv(tmp_path, tmp_path / "p.sb", name)
    assert argv[0] == "sandbox-exec"
    # The binary is resolved to an ABSOLUTE path (2026-09-16), so membership of the
    # bare name no longer holds. The property under test is unchanged: the argv that
    # goes to the jail is the one this model declared, and the binary it names is the
    # one whose basename the model declared.
    bare = cv.MODELS[name].argv[0]
    resolved = [a for a in argv if Path(a).name == bare]
    assert len(resolved) == 1, f"expected exactly one {bare} binary in {argv}"
    assert Path(resolved[0]).is_absolute()
    assert argv[argv.index(resolved[0]) + 1:] == list(cv.MODELS[name].argv[1:])


def test_a_fable_review_keeps_its_prompt_cache_for_five_minutes(tmp_path):
    _require_model_binary("fable")
    argv = cv.jailed_argv(tmp_path, tmp_path / "p.sb", "fable")
    assert json.loads(argv[argv.index("--settings") + 1]) == {"promptCacheTtl": "5m"}


def test_a_missing_binary_raises_instead_of_being_dispatched(monkeypatch):
    """A verifier that is not installed must not look like a verifier that agreed.

    Before 2026-09-16 the argv carried the bare name, so an absent binary produced a
    generic non-zero rc from the jail wrapper. grok lives in ~/.local/bin, which is on
    the user's interactive PATH and NOT on the PATH this harness runs with, so every grok
    dispatch from a Claude Code session failed this way and the failure was
    indistinguishable from an ordinary bad run.
    """
    monkeypatch.setattr(cv.shutil, "which", lambda n: None)
    monkeypatch.setattr(cv, "EXTRA_BIN_DIRS", ())
    with pytest.raises(RuntimeError) as e:
        cv.resolve_binary("cursor-agent")
    assert "cursor-agent" in str(e.value)
    assert "clean review" in str(e.value)


def test_a_binary_off_PATH_is_found_in_the_extra_dirs(tmp_path, monkeypatch):
    fake = tmp_path / "cursor-agent"
    fake.write_text("#!/bin/sh\n", encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setattr(cv.shutil, "which", lambda n: None)
    monkeypatch.setattr(cv, "EXTRA_BIN_DIRS", (tmp_path,))
    assert cv.resolve_binary("cursor-agent") == str(fake)


def test_a_non_executable_file_in_an_extra_dir_is_not_accepted(tmp_path, monkeypatch):
    """Presence is not runnability. A 0644 file with the right name would otherwise be
    dispatched and fail at exec time, which is the silent shape again."""
    fake = tmp_path / "cursor-agent"
    fake.write_text("#!/bin/sh\n", encoding="utf-8")
    fake.chmod(0o644)
    monkeypatch.setattr(cv.shutil, "which", lambda n: None)
    monkeypatch.setattr(cv, "EXTRA_BIN_DIRS", (tmp_path,))
    with pytest.raises(RuntimeError):
        cv.resolve_binary("cursor-agent")


def test_PATH_wins_over_the_extra_dirs(tmp_path, monkeypatch):
    monkeypatch.setattr(cv.shutil, "which", lambda n: "/usr/bin/" + n)
    monkeypatch.setattr(cv, "EXTRA_BIN_DIRS", (tmp_path,))
    assert cv.resolve_binary("codex") == "/usr/bin/codex"


def test_an_unknown_model_is_refused(tmp_path):
    with pytest.raises(KeyError):
        cv.jailed_argv(tmp_path, tmp_path / "p.sb", "gpt-fictional")


@pytest.mark.parametrize("model,prompt_in_argv,report_from_stdout", [
    ("codex", False, False),   # prompt on stdin; codex writes its own report file
    ("grok", True, True),      # prompt as argv; read-only, so WE write what it printed
])
def test_each_model_uses_its_own_transports(tmp_path, monkeypatch, model,
                                            prompt_in_argv, report_from_stdout):
    """Eight mutants survived on these two branches because no test ran a second model
    through run(). The transports are the only measured per-model variation, so they
    are the part that must not silently collapse into one."""
    _require_model_binary(model)
    repo = _fake_repo(tmp_path)
    report = repo / "output" / "analysis" / "r.md"
    block = "MODEL-STDOUT\n## FINDINGS (machine-readable)\n[]\n"
    seen = {}
    real_run = cv.subprocess.run

    def fake_run(argv, **kw):
        if isinstance(argv, list) and argv and argv[0] == "sandbox-exec":
            seen["argv_has_prompt"] = any("WHAT TO VERIFY" in a for a in argv)
            seen["used_stdin"] = "input" in kw and bool(kw.get("input"))
            sent = kw.get("input") or "\n".join(a for a in argv if isinstance(a, str))
            seen["prompt"] = sent
            if not report_from_stdout:          # emulate a model that writes its own file
                report.write_text("FILE-WRITTEN\n## FINDINGS (machine-readable)\n[]\n",
                                  encoding="utf-8")

            class _P:
                returncode, stderr = 0, ""
                stdout = block
            return _P()
        return real_run(argv, **kw)

    monkeypatch.setattr(cv.subprocess, "run", fake_run)
    cv.run(repo, "t", [], "", report, None, False, model=model)

    assert seen["argv_has_prompt"] is prompt_in_argv
    assert seen["used_stdin"] is not prompt_in_argv
    body = report.read_text(encoding="utf-8")
    assert ("MODEL-STDOUT" in body) is report_from_stdout, (
        "a stdout model's report must come from what it printed; a file model's must "
        "not be overwritten by its chat output")
    # The read-only override must reach ONLY the model that cannot write. Sending it to
    # codex would tell a model with a report file to print instead; withholding it from
    # grok leaves it under an instruction it cannot obey.
    assert ("OUTPUT OVERRIDE" in seen["prompt"]) is report_from_stdout


def test_output_is_readable_so_the_verifier_can_see_the_work(tmp_path):
    """2026-09-16: `output` was in PRIVATE_TREES, so a cross-model run could not open a
    single file of the deliverable it was reviewing, and still recorded verified=True."""
    pol = cv.sandbox_policy(tmp_path)
    root = str(tmp_path.resolve())
    assert f'(deny file-read* (subpath "{root}/output"))' not in pol
    for t in ("data", "memory", "coaching"):
        assert f'(deny file-read* (subpath "{root}/{t}"))' in pol, (
            f"{t} must stay denied; widening output is not a reason to widen the rest")


def test_gitignored_sweep_does_not_re_deny_output(tmp_path, monkeypatch):
    """The derived sweep would silently undo the PRIVATE_TREES change, because output is
    gitignored by design. Without the exemption the widening is a no-op."""
    monkeypatch.setattr(cv, "ignored_entries",
                        lambda _r: ["output", "output/acme", "data", "secrets.txt"])
    pol = cv.sandbox_policy(tmp_path)
    root = str(tmp_path.resolve())
    assert f'(deny file-read* (subpath "{root}/output"))' not in pol
    assert f'(deny file-read* (subpath "{root}/output/acme"))' not in pol
    assert f'(deny file-read* (subpath "{root}/secrets.txt"))' in pol


def test_configured_private_trees_are_sealed_by_name(tmp_path, monkeypatch):
    """A private tree in a PEER repo was reachable inside the jail: no repo-relative deny
    reached it and `(allow default)` left it readable. Sealed explicitly from a config,
    not merely covered by the peer-repo deny, so a later decision to open a peer repo
    cannot expose it. THE LIST IS GITIGNORED because this test file is public, and naming
    a sealed directory in a public repo discloses what sealing it was meant to protect."""
    repo = tmp_path / "job-search"
    (repo / "output").mkdir(parents=True)
    secret = tmp_path / "elsewhere" / "private-tree"
    secret.mkdir(parents=True)
    conf = tmp_path / "sealed.conf"
    conf.write_text(f"# a comment\n\n{secret}\n", encoding="utf-8")
    monkeypatch.setattr(cv, "SEALED_CONF", conf)
    assert f'(deny file-read* (subpath "{secret}"))' in cv.sandbox_policy(repo)


def test_a_missing_sealed_conf_is_a_valid_state(tmp_path, monkeypatch):
    """No config is a normal resting state, not an error. The peer-repo deny stands alone."""
    repo = tmp_path / "job-search"
    (repo / "output").mkdir(parents=True)
    (tmp_path / "peer").mkdir()
    monkeypatch.setattr(cv, "SEALED_CONF", tmp_path / "does-not-exist.conf")
    assert not _readable(repo, tmp_path / "peer")


def test_a_sealed_conf_that_is_a_directory_refuses(tmp_path, monkeypatch):
    """64.F1: an unreadable config used to be swallowed as "no config", which dropped every
    configured seal and built the jail anyway: a privacy boundary failing OPEN. Missing is
    the only valid absence; anything else that stops the read refuses the review."""
    repo = tmp_path / "job-search"
    (repo / "output").mkdir(parents=True)
    conf = tmp_path / "sealed.conf"
    conf.mkdir()
    monkeypatch.setattr(cv, "SEALED_CONF", conf)
    with pytest.raises(RuntimeError, match="sealed-path config"):
        cv.seal_rules(repo)


@pytest.mark.skipif(sys.platform == "win32" or getattr(__import__("os"), "geteuid", lambda: 1)() == 0,
                    reason="chmod 000 does not block root or Windows")
def test_an_unreadable_sealed_conf_refuses(tmp_path, monkeypatch):
    """64.F1: a permission error on the config is not "no config". It refuses, naming the
    file, instead of returning the peer-repo denies alone."""
    repo = tmp_path / "job-search"
    (repo / "output").mkdir(parents=True)
    conf = tmp_path / "sealed.conf"
    conf.write_text("/some/private/tree\n", encoding="utf-8")
    conf.chmod(0)
    monkeypatch.setattr(cv, "SEALED_CONF", conf)
    try:
        with pytest.raises(RuntimeError, match=str(conf)):
            cv.seal_rules(repo)
    finally:
        conf.chmod(0o600)


def test_a_dangling_sealed_conf_symlink_refuses(tmp_path, monkeypatch):
    """A symlink whose target is gone raises FileNotFoundError on read, the same as no
    config. It is a config someone put there, so it refuses (Grok/Fable r1 P1)."""
    repo = tmp_path / "job-search"
    (repo / "output").mkdir(parents=True)
    conf = tmp_path / "sealed.conf"
    conf.symlink_to(tmp_path / "moved-away.conf")
    monkeypatch.setattr(cv, "SEALED_CONF", conf)
    with pytest.raises(RuntimeError, match="sealed-path config"):
        cv.seal_rules(repo)


def test_a_sealed_conf_with_bad_bytes_is_the_named_refusal(tmp_path, monkeypatch):
    """Non-UTF-8 bytes used to escape as a UnicodeDecodeError traceback (Fable r1 P2)."""
    repo = tmp_path / "job-search"
    (repo / "output").mkdir(parents=True)
    conf = tmp_path / "sealed.conf"
    conf.write_bytes(b"/a/tree\n\xff\xfe\n")
    monkeypatch.setattr(cv, "SEALED_CONF", conf)
    with pytest.raises(RuntimeError, match="sealed-path config"):
        cv.seal_rules(repo)


def test_peer_repos_are_sealed_and_this_repo_is_not(tmp_path):
    repo = tmp_path / "job-search"
    (repo / "output").mkdir(parents=True)
    for peer in ("peer-one", "peer-two", "peer-three"):
        (tmp_path / peer).mkdir()
    for peer in ("peer-one", "peer-two", "peer-three"):
        assert not _readable(repo, tmp_path / peer), peer
    assert _readable(repo, repo / "output")
    (tmp_path / "loose.md").write_text("x\n", encoding="utf-8")
    assert not _readable(repo, tmp_path / "loose.md")       # a file beside the repo too


def test_the_seal_does_not_grow_with_the_number_of_peers(tmp_path):
    """One rule per parent folder. One rule per peer passed macOS's 64 KB profile limit once
    a parent held a few thousand folders, and sandbox-exec refused to start (2026-11-02)."""
    repo = tmp_path / "job-search"
    (repo / "output").mkdir(parents=True)
    (tmp_path / "peer-0").mkdir()
    small = len(cv.sandbox_policy(repo))
    for i in range(1, 3000):
        (tmp_path / f"peer-{i}").mkdir()
    assert len(cv.sandbox_policy(repo)) == small
    assert _readable(repo, repo / "output")
    assert not _readable(repo, tmp_path / "peer-2999")


def test_a_review_from_a_linked_worktree_seals_the_main_checkout_and_its_peers(tmp_path, monkeypatch):
    """Run from a linked worktree, repo_root.parent is the worktrees folder, so the peer-repo
    deny used to miss the main checkout (its private trees), the main checkout's peer repos,
    and the gitignored sealed-paths conf, which a worktree does not have (2026-10-30). The
    main checkout is found through git, and all three are sealed."""
    projects = tmp_path / "projects"
    main = projects / "job-search"
    (main / "tools").mkdir(parents=True)
    (projects / "peer").mkdir()
    secret = tmp_path / "elsewhere" / "private-tree"
    secret.mkdir(parents=True)
    (main / "tools" / ".sealed-paths.conf").write_text(f"{secret}\n", encoding="utf-8")
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "init", "-q", str(main)], check=True)
    (main / "README.md").write_text("x\n", encoding="utf-8")   # a checkout holds tracked files
    subprocess.run([*git, "-C", str(main), "add", "README.md"], check=True)
    subprocess.run([*git, "-C", str(main), "commit", "-q", "-m", "x"], check=True)
    wt = tmp_path / "worktrees" / "branch-wt"
    subprocess.run([*git, "-C", str(main), "worktree", "add", "-q", "--detach", str(wt)], check=True)
    monkeypatch.setattr(cv, "SEALED_CONF", tmp_path / "worktree-has-no.conf")
    # The sealed tree sits beside the main checkout as <repo name>-sealed (CLAUDE.md), and a
    # second worktree beside this one. Both must stay unreadable (job-search-47, 2026-11-02).
    sealed_home = projects / (main.name + "-sealed") / "data"
    sealed_home.mkdir(parents=True)
    other_wt = tmp_path / "worktrees" / "other-wt"
    subprocess.run([*git, "-C", str(main), "worktree", "add", "-q", "--detach", str(other_wt)],
                   check=True)
    for path in (main, main / "README.md", projects / "peer", secret, sealed_home,
                 other_wt, other_wt / "README.md"):
        assert not _readable(wt, path), path    # secret: a conf entry, used as written
    assert _readable(wt, wt / "README.md")


def test_a_worktree_of_a_separate_git_dir_checkout_refuses(tmp_path, monkeypatch):
    """With `git init --separate-git-dir`, git keeps no record of the main checkout's path, so
    from a linked worktree nothing can find it to seal it (Codex infra-1031 F1, P0,
    2026-11-01). The review refuses instead of running with the checkout readable."""
    projects = tmp_path / "projects"
    main = projects / "job-search"
    main.mkdir(parents=True)
    (tmp_path / "gitdirs").mkdir()
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "init", "-q", "--separate-git-dir", str(tmp_path / "gitdirs" / "js"),
                    str(main)], check=True)
    (main / "README.md").write_text("x\n", encoding="utf-8")
    subprocess.run([*git, "-C", str(main), "add", "README.md"], check=True)
    subprocess.run([*git, "-C", str(main), "commit", "-q", "-m", "x"], check=True)
    wt = tmp_path / "worktrees" / "branch-wt"
    subprocess.run([*git, "-C", str(main), "worktree", "add", "-q", "--detach", str(wt)], check=True)
    monkeypatch.setattr(cv, "SEALED_CONF", tmp_path / "worktree-has-no.conf")
    with pytest.raises(RuntimeError, match="main checkout"):
        cv.seal_rules(wt)


def test_a_separate_git_dir_ending_in_dot_git_refuses(tmp_path, monkeypatch):
    """--separate-git-dir aimed at <holder>/.git makes git name <holder> as the main checkout,
    and <holder>/.git exists, so it looked like a checkout while the real one stayed readable
    (Codex infra-1031 round 3 F1, P0, 2026-11-01). <holder> holds none of the repo's tracked
    files, so the review refuses."""
    main = tmp_path / "projects" / "job-search"
    main.mkdir(parents=True)
    (tmp_path / "holder").mkdir()
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "init", "-q", "--separate-git-dir", str(tmp_path / "holder" / ".git"),
                    str(main)], check=True)
    (main / "README.md").write_text("x\n", encoding="utf-8")
    subprocess.run([*git, "-C", str(main), "add", "README.md"], check=True)
    subprocess.run([*git, "-C", str(main), "commit", "-q", "-m", "x"], check=True)
    wt = tmp_path / "worktrees" / "branch-wt"
    subprocess.run([*git, "-C", str(main), "worktree", "add", "-q", "--detach", str(wt)], check=True)
    monkeypatch.setattr(cv, "SEALED_CONF", tmp_path / "worktree-has-no.conf")
    with pytest.raises(RuntimeError, match="main checkout"):
        cv.seal_rules(wt)


def test_a_worktree_inside_its_main_checkout_is_not_sealed_off_from_itself(tmp_path, monkeypatch):
    """A worktree at <main>/.worktrees/x used to get <main> sealed, and the last-match deny
    covered the review root itself: a blind review that still recorded a verified row (Codex
    infra-1031 round 3 F2, P0, 2026-11-01). The folders above the root are not sealed whole;
    everything else in them is."""
    projects = tmp_path / "projects"
    main = projects / "job-search"
    (main / "data").mkdir(parents=True)
    (main / "CLAUDE.local.md").write_text("private\n", encoding="utf-8")
    (projects / "peer").mkdir()
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "init", "-q", str(main)], check=True)
    (main / "README.md").write_text("x\n", encoding="utf-8")
    subprocess.run([*git, "-C", str(main), "add", "README.md"], check=True)
    subprocess.run([*git, "-C", str(main), "commit", "-q", "-m", "x"], check=True)
    wt = main / ".worktrees" / "x"
    subprocess.run([*git, "-C", str(main), "worktree", "add", "-q", "--detach", str(wt)], check=True)
    (main / ".worktrees" / "other").mkdir()
    monkeypatch.setattr(cv, "SEALED_CONF", tmp_path / "worktree-has-no.conf")
    assert _readable(wt, wt / "README.md"), "a seal covers the root"
    for path in (main / "data", main / "CLAUDE.local.md", main / ".worktrees" / "other",
                 projects / "peer"):
        assert not _readable(wt, path), path


def test_a_git_dir_holder_with_one_of_the_repo_files_still_refuses(tmp_path, monkeypatch):
    """One top-level name in the holder (a stray README) was enough to pass it as the main
    checkout (Codex infra-1031 round 4 F1, P0, 2026-11-01). Every top-level name is required."""
    main = tmp_path / "projects" / "job-search"
    main.mkdir(parents=True)
    holder = tmp_path / "holder"
    holder.mkdir()
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "init", "-q", "--separate-git-dir", str(holder / ".git"), str(main)],
                   check=True)
    for name in ("README.md", "tool.py"):
        (main / name).write_text("x\n", encoding="utf-8")
    subprocess.run([*git, "-C", str(main), "add", "."], check=True)
    subprocess.run([*git, "-C", str(main), "commit", "-q", "-m", "x"], check=True)
    (holder / "README.md").write_text("stray\n", encoding="utf-8")
    wt = tmp_path / "worktrees" / "branch-wt"
    subprocess.run([*git, "-C", str(main), "worktree", "add", "-q", "--detach", str(wt)], check=True)
    monkeypatch.setattr(cv, "SEALED_CONF", tmp_path / "worktree-has-no.conf")
    with pytest.raises(RuntimeError, match="main checkout"):
        cv.seal_rules(wt)


def test_a_worktree_on_an_orphan_branch_still_finds_its_main_checkout(tmp_path, monkeypatch):
    """The tracked-name check read the WORKTREE's HEAD, so a worktree on an orphan branch
    rejected its real main (Codex round 4 F2, Fable round 4 F3, 2026-11-01). It reads the
    main checkout's own HEAD."""
    main = tmp_path / "projects" / "job-search"
    main.mkdir(parents=True)
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "init", "-q", str(main)], check=True)
    (main / "README.md").write_text("x\n", encoding="utf-8")
    subprocess.run([*git, "-C", str(main), "add", "README.md"], check=True)
    subprocess.run([*git, "-C", str(main), "commit", "-q", "-m", "x"], check=True)
    wt = tmp_path / "worktrees" / "orphan-wt"
    subprocess.run([*git, "-C", str(main), "worktree", "add", "-q", "--orphan", "-b", "o", str(wt)],
                   check=True)
    monkeypatch.setattr(cv, "SEALED_CONF", tmp_path / "worktree-has-no.conf")
    assert not _readable(wt, main / "README.md")


def test_a_failed_worktree_listing_is_not_trusted_even_if_it_prints(tmp_path, monkeypatch):
    """git worktree list that exits non-zero is ignored even when it printed a worktree line;
    trusting it would let a forged checkout pass (Codex and Fable infra-1031 round 7,
    2026-11-01). The holder below passes every other check, so only the exit code stops it."""
    wt = tmp_path / "worktrees" / "branch-wt"
    wt.mkdir(parents=True)
    (wt / ".git").write_text("gitdir: /nowhere\n", encoding="utf-8")
    holder = tmp_path / "holder"
    (holder / ".git").mkdir(parents=True)
    (holder / "README.md").write_text("x\n", encoding="utf-8")

    class Done:
        def __init__(self, rc, out):
            self.returncode, self.stdout, self.stderr = rc, out, ""

    def fake(cmd, *a, **k):
        if "worktree" in cmd:
            return Done(1, f"worktree {holder}\n")
        return Done(0, "README.md\n")             # ls-tree
    monkeypatch.setattr(cv.subprocess, "run", fake)
    with pytest.raises(RuntimeError, match="main checkout"):
        cv._main_checkout(wt.resolve())


def test_a_linked_worktree_whose_main_checkout_cannot_be_found_refuses(tmp_path, monkeypatch):
    """A failed git call used to return None, and the review ran with the main checkout and
    its conf unsealed (Fable infra-1031 F3, 2026-11-01). From a linked worktree (.git is a
    file) that now refuses instead of running open."""
    wt = tmp_path / "worktrees" / "branch-wt"
    wt.mkdir(parents=True)
    (wt / ".git").write_text("gitdir: /nowhere\n", encoding="utf-8")

    def broken(*a, **k):
        raise OSError("git not found")
    monkeypatch.setattr(cv.subprocess, "run", broken)
    with pytest.raises(RuntimeError, match="main checkout"):
        cv.seal_rules(wt)


def test_an_ordinary_checkout_with_no_git_is_not_a_refusal(tmp_path, monkeypatch):
    repo = tmp_path / "projects" / "job-search"
    repo.mkdir(parents=True)

    def broken(*a, **k):
        raise OSError("git not found")
    monkeypatch.setattr(cv.subprocess, "run", broken)
    monkeypatch.setattr(cv, "SEALED_CONF", tmp_path / "none.conf")
    assert len(cv.seal_rules(repo)) == 1     # the peer rule alone: no refusal, no conf


def test_a_sandbox_refusal_exits_cleanly_and_leaves_no_policy_file(tmp_path, monkeypatch):
    """The main-checkout refusal used to raise after the policy temp file was created and
    before the try/finally that removes it: a traceback and a leaked codex-jail-*.sb
    (Fable infra-1031 round 2 F3, 2026-11-01)."""
    def refuse(*a, **k):
        raise RuntimeError("cannot find the main checkout of linked worktree x")
    made = []
    monkeypatch.setattr(cv, "sandbox_policy", refuse)
    monkeypatch.setattr(cv.tempfile, "mkstemp", lambda *a, **k: made.append(1) or (0, str(tmp_path / "p.sb")))
    with pytest.raises(SystemExit, match="main checkout"):
        cv.run(REPO_ROOT, "t", [], "", tmp_path / "r.md", None, False, model="codex")
    assert made == []


def test_the_seal_is_the_last_word(tmp_path):
    """Seatbelt applies the LAST matching rule. A seal emitted before a carve-out is not
    a seal. This asserts ordering, which is the only thing that makes the rule binding."""
    repo = tmp_path / "job-search"
    (repo / "output").mkdir(parents=True)
    (tmp_path / "peer").mkdir()
    lines = cv.sandbox_policy(repo, extra_writable=[repo / "output"]).splitlines()
    last_allow = max(i for i, ln in enumerate(lines) if ln.startswith("(allow"))
    seals = cv.seal_rules(repo)
    seal_at = min(lines.index(rule) for rule in seals)
    assert seals and seal_at > last_allow, "a seal before an allow can be overridden by it"


@pytest.mark.skipif(not _shutil.which("sandbox-exec"), reason="macOS seatbelt only")
def test_the_seal_actually_blocks_a_real_read(tmp_path):
    """Profile text is a claim. This runs the real jail and confirms the read fails,
    and that a file in output/ succeeds, which is the pair that matters."""
    repo = tmp_path / "job-search"
    (repo / "output" / "brief").mkdir(parents=True)
    (repo / "output" / "brief" / "ok.md").write_text("VISIBLE\n", encoding="utf-8")
    private = tmp_path / "peer-repo" / "private"
    private.mkdir(parents=True)
    (private / "note.md").write_text("SEALEDTOKEN\n", encoding="utf-8")

    policy = tmp_path / "p.sb"
    policy.write_text(cv.sandbox_policy(repo), encoding="utf-8")

    sealed_read = subprocess.run(
        ["sandbox-exec", "-f", str(policy), "/bin/cat", str(private / "note.md")],
        capture_output=True, text=True)
    assert sealed_read.returncode != 0, "a sealed private tree was readable inside the jail"
    assert "SEALEDTOKEN" not in sealed_read.stdout

    allowed_read = subprocess.run(
        ["sandbox-exec", "-f", str(policy), "/bin/cat",
         str(repo / "output" / "brief" / "ok.md")],
        capture_output=True, text=True)
    assert allowed_read.returncode == 0, allowed_read.stderr
    assert "VISIBLE" in allowed_read.stdout


def test_a_stdout_model_is_told_it_cannot_write(tmp_path):
    """REPORT_RULES orders the model to write a file. A read-only model cannot, so the
    prompt would contain an instruction it must disobey -- and grok flagged exactly that
    contradiction when reviewing the spec that proposed this."""
    p = cv.build_prompt(tmp_path, "t", "", tmp_path / "r.md", None, paths=[])
    assert "OUTPUT OVERRIDE" not in p
    assert cv.MODELS["grok"].report_via == "stdout"
    assert "PRINT the full report to stdout" in cv.STDOUT_REPORT_RULES


# --- the jail must cover what is private, not what is convenient ---------------
#
# Grok F2 (P0), 2026-09-07, against the jail committed hours earlier. The deny list was
# a hand-written tuple of four repo-relative trees, so it missed two whole categories:
#
#   1. the LIVE memory corpus, which lives OUTSIDE the repo entirely at
#      ~/.claude/projects/<slug>/memory/ -- 19187 bytes read inside the jail
#   2. gitignored files sitting inside otherwise-allowed trees, most sharply
#      tools/.pii-denylist.txt, a file whose entire purpose is holding real PII
#      tokens -- 6979 bytes read inside the jail
#
# The repo already has a definition of private and it is not a hand-written list:
# CLAUDE.md says a public artifact is any file git does not ignore. So the deny list is
# DERIVED from git, with the static trees kept as a floor for when derivation fails.

@darwin_only
def test_the_jail_denies_gitignored_files_inside_allowed_trees():
    """tools/ is readable because the code under review lives there. That must not make
    a gitignored secret inside it readable."""
    repo = Path(REPO_ROOT)
    denylist = repo / "tools" / ".pii-denylist.txt"
    if not denylist.is_file():
        pytest.skip("no denylist on this machine")
    import tempfile as _tf
    with _tf.NamedTemporaryFile("w", suffix=".sb", delete=False) as fh:
        fh.write(cv.sandbox_policy(repo))
        pol = fh.name
    proc = subprocess.run(["sandbox-exec", "-f", pol, "/bin/cat", str(denylist)],
                          capture_output=True, text=True)
    Path(pol).unlink(missing_ok=True)
    assert proc.returncode != 0, "the PII denylist was READABLE inside the jail"


@darwin_only
def test_the_jail_denies_the_out_of_repo_memory_tier():
    """The live corpus is not under the repo at all, so a repo-relative deny list can
    never reach it."""
    live = Path.home() / ".claude" / "projects"
    if not live.is_dir():
        pytest.skip("no live tier on this machine")
    import tempfile as _tf
    with _tf.NamedTemporaryFile("w", suffix=".sb", delete=False) as fh:
        fh.write(cv.sandbox_policy(Path(REPO_ROOT)))
        pol = fh.name
    probe = next((p for p in live.rglob("MEMORY.md")), None)
    proc = subprocess.run(["sandbox-exec", "-f", pol, "/bin/cat", str(probe or live)],
                          capture_output=True, text=True)
    Path(pol).unlink(missing_ok=True)
    assert proc.returncode != 0, "the live memory corpus was READABLE inside the jail"


def test_the_static_trees_remain_a_floor_when_git_cannot_enumerate(tmp_path):
    """_fake_repo is not a git repo, so derivation yields nothing. The hand-written
    trees must still be denied: a derivation failure has to degrade to the floor, never
    to an empty deny list."""
    repo = _fake_repo(tmp_path)
    pol = cv.sandbox_policy(repo)
    for tree in ("data", "memory", "coaching"):
        assert f'{repo}/{tree}"' in pol, f"{tree} missing from the floor"
    # `output` left the floor deliberately on 2026-09-16 so the verifier can read the
    # work under review. Asserted as an ABSENCE so a silent re-add fails here.
    assert f'(deny file-read* (subpath "{repo}/output"))' not in pol


def test_a_failed_git_enumeration_yields_the_floor_not_its_output(tmp_path, monkeypatch):
    """A non-zero git exit means the ignore list is UNKNOWN. Parsing whatever landed on
    stdout anyway would turn a broken enumeration into a confident, wrong deny list.

    Pinned with output on a failing call, because the natural case (a non-git dir)
    produces empty stdout and cannot tell the two behaviours apart -- which is exactly
    why a mutant deleting the returncode check survived.
    """
    class _P:
        returncode, stdout, stderr = 128, "not/a/real/path\nalso/bogus\n", "fatal: ..."
    monkeypatch.setattr(cv.subprocess, "run", lambda *a, **k: _P())
    assert cv.ignored_entries(tmp_path) == []
    pol = cv.sandbox_policy(tmp_path)
    assert "not/a/real/path" not in pol
    assert f'{tmp_path}/data"' in pol, "the floor must survive a failed enumeration"


def test_an_unraisable_git_call_yields_a_LIST_not_None(tmp_path, monkeypatch):
    """sandbox_policy iterates the result. Returning None instead of [] turns a git
    failure into a TypeError mid-policy-build, which fails the run for a reason nobody
    would connect to git."""
    def _boom(*a, **k):
        raise OSError("git not found")
    monkeypatch.setattr(cv.subprocess, "run", _boom)
    assert cv.ignored_entries(tmp_path) == []
    assert isinstance(cv.ignored_entries(tmp_path), list)
    cv.sandbox_policy(tmp_path)   # must not raise


# --- images -------------------------------------------------------------------
# Added 2026-09-18. Until that day no verifier had ever SEEN a rendered page: the
# wrapper simply never passed an image, and the gap was recorded in the project's own
# notes as "Codex cannot see images", which is FALSE -- `codex exec` has taken
# `-i/--image <FILE>...` the whole time. A capability the wrapper does not use and a
# capability the model lacks are indistinguishable from the caller's side, and that is
# the defect these tests pin. The cost of the gap was measured: four rounds of blind
# cross-model review declared a deck's copy settled and the first look at the render
# found five defects none of them could see.

def test_codex_receives_images_as_repeated_flags():
    out = cv.image_argv("codex", [Path("/tmp/a.png"), Path("/tmp/b.png")])
    assert out == ["-i", "/tmp/a.png", "-i", "/tmp/b.png"]


def test_the_stdin_marker_stays_last_when_images_are_spliced_in(tmp_path):
    """`-` is codex's read-prompt-from-stdin marker and MUST remain the final argv
    entry. Appending the image flags instead of splicing them ahead of it would make
    the image path the prompt argument, and the run would read a PNG as its brief."""
    policy = tmp_path / "p.sb"
    policy.write_text("(version 1)\n")
    argv = cv.jailed_argv(REPO_ROOT, policy, "codex", images=[Path("/tmp/a.png")])
    assert argv[-1] == "-"
    assert argv[-3:-1] == ["-i", "/tmp/a.png"]


def test_a_model_that_cannot_see_images_refuses_rather_than_dropping_them():
    """THE WHOLE POINT. A verifier silently reviewing a page it cannot see returns a
    confident report about the source and presents it as a review of the render."""
    with pytest.raises(SystemExit) as exc:
        cv.image_argv("grok", [Path("/tmp/a.png")])
    msg = str(exc.value)
    assert "cannot receive an image" in msg
    assert "codex" in msg, "the refusal must name a model that CAN take one"


def test_a_blind_model_is_unaffected_when_no_images_are_passed():
    assert cv.image_argv("grok", []) == []


def test_a_path_model_gets_the_files_named_in_its_prompt_instead():
    block = cv.image_prompt_block("fable", [Path("/tmp/a.png"), Path("/tmp/b.png")])
    assert "/tmp/a.png" in block and "/tmp/b.png" in block
    assert "RENDERED PAGES" in block
    # It must be told to SAY SO rather than quietly review the source instead.
    assert "cannot open" in block.lower()
    # A flag model gets no such block: it would be instructing codex to open a file it
    # was already handed, inside a jail where that read may be denied.
    assert cv.image_prompt_block("codex", [Path("/tmp/a.png")]) == ""


def test_every_model_declares_how_it_takes_an_image():
    """Default is 'none': a model added tomorrow is assumed blind until someone reads
    its help output. An unset field that defaulted to 'flag' would invent a flag."""
    for name, spec in cv.MODELS.items():
        assert spec.image_via in ("flag", "path", "none"), name


def test_the_ledger_records_what_the_verifier_could_see(tmp_path, monkeypatch):
    """A text-only pass and a pass that looked at the page are not the same evidence.
    A ledger row that cannot tell them apart lets the first clear a gate needing the
    second, which is the cross_model_gate false-zero defect in a new costume."""
    rows = []
    monkeypatch.setattr(gate, "append_row", lambda root, row: rows.append(row))
    monkeypatch.setattr(cv.gate, "append_row", lambda root, row: rows.append(row))
    img = tmp_path / "shot.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n")

    class _Done:
        returncode, stdout, stderr = 0, "", ""

    monkeypatch.setattr(cv.subprocess, "run", lambda *a, **k: _Done())
    # The faked run() also answers the main-checkout lookup; that is not this test's
    # question, and from a linked worktree a lookup that gets no answer refuses.
    monkeypatch.setattr(cv, "_main_checkout", lambda root: None)
    monkeypatch.setattr(cv, "jailed_argv", lambda *a, **k: ["true"])
    # A tmp root: run() refuses a real ledger root inside pytest even with append stubbed.
    cv.run(tmp_path, "t", [], "", tmp_path / "r.md", None, False,
           model="codex", images=[img])
    assert rows and rows[0]["images"] == [str(img)]


def test_a_missing_image_fails_before_the_model_is_dispatched(tmp_path, monkeypatch):
    # Offline even under a mutant: on 2026-10-24 a mutant that skipped this check sent the
    # call to the real model and wrote into the real ledger.
    monkeypatch.setattr(cv, "jailed_argv", lambda *a, **k: ["true"])
    monkeypatch.setattr(cv.gate, "append_row", lambda *a, **k: None)
    with pytest.raises(SystemExit) as exc:
        cv.run(REPO_ROOT, "t", [], "", tmp_path / "r.md", None, False,
               model="codex", images=[tmp_path / "nope.png"])
    assert "does not exist" in str(exc.value)


# --- image mutants that survived the first pass, 2026-09-18 -------------------
# mutation_check reported six survivors and four were in the code above: the tests
# exercised image_prompt_block for a "path" model but never image_argv for one, and
# never the fail-fast validation call inside run(). Both gaps let a mutant that would
# break every fable image run, or silently dispatch a blind model with images, pass a
# green suite. Written from the survivor list rather than from imagination.

def test_a_path_model_returns_no_flags_rather_than_refusing():
    """fable takes its images by PATH. If this branch raised instead of returning an
    empty list, every fable run carrying a render would die at dispatch."""
    assert cv.image_argv("fable", [Path("/tmp/a.png")]) == []


def test_run_refuses_a_blind_model_before_dispatching_it(tmp_path, monkeypatch):
    """The validation call inside run() is what makes the refusal load-bearing. Without
    it the SystemExit only fires from jailed_argv, after the report path and the jail
    policy are already set up, and a caller catching broadly would proceed."""
    img = tmp_path / "shot.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n")
    called = []
    monkeypatch.setattr(cv, "jailed_argv", lambda *a, **k: called.append(1) or ["true"])
    with pytest.raises(SystemExit) as exc:
        cv.run(REPO_ROOT, "t", [], "", tmp_path / "r.md", None, False,
               model="grok", images=[img])
    assert "cannot receive an image" in str(exc.value)
    assert not called, "it must refuse BEFORE the jail is built"


def test_no_images_leaves_the_command_line_exactly_as_it_was(tmp_path):
    """Guards the splice against changing a run that passes no image at all."""
    _require_model_binary("codex")
    _require_model_binary("grok")
    policy = tmp_path / "p.sb"
    policy.write_text("(version 1)\n")
    assert (cv.jailed_argv(REPO_ROOT, policy, "codex", images=[])
            == cv.jailed_argv(REPO_ROOT, policy, "codex"))
    assert (cv.jailed_argv(REPO_ROOT, policy, "grok", images=[])
            == cv.jailed_argv(REPO_ROOT, policy, "grok"))


# --- two survivors that predate the image work, both in the jail ---------------
# Neither was mine and both sit in the boundary that keeps an external model out of
# the private trees, which is the wrong place to carry an untested line. Closed in the
# same pass rather than left in the report for someone to rediscover.

def test_a_comment_in_the_sealed_paths_conf_is_not_treated_as_a_path(tmp_path,
                                                                     monkeypatch):
    """Forcing the comment skip the other way turns '# private trees' into a sealed
    subpath, which is harmless, and turns a commented-OUT path into an active deny,
    which quietly changes the boundary without anyone editing the boundary."""
    conf = tmp_path / ".sealed-paths.conf"
    conf.write_text("# a comment\n\n/tmp/really-sealed\n", encoding="utf-8")
    monkeypatch.setattr(cv, "SEALED_CONF", conf)
    sealed = cv.seal_rules(REPO_ROOT)
    assert '(deny file-read* (subpath "/tmp/really-sealed"))' in sealed
    assert not any('(subpath "#' in rule or '(subpath "")' in rule for rule in sealed)


def test_the_policy_opens_the_review_tree_for_reading():
    """The model writes its report into output/analysis and must be able to read what
    is already there (a --prior report, its own earlier pass). Dropping this allow
    leaves the run failing with an empty report and no explanation."""
    policy = cv.sandbox_policy(REPO_ROOT)
    assert f'(allow file-read* (subpath "{REPO_ROOT}/{cv.REVIEW_TREE}"))' in policy
    # and the deny that it has to override must still come first
    assert policy.index(f'(deny file-write* (subpath "{REPO_ROOT}"))') < policy.index(
        f'(allow file-write* (subpath "{REPO_ROOT}/{cv.REVIEW_TREE}"))')


# ---------------------------------------------------------------- mutation guard
# Added 2026-09-21. A backgrounded mutation_check run was rewriting a target in place
# while two external verifiers were dispatched at that same file: git diff showed 138
# insertions / 223 deletions and the shebang was gone. Both were reading a MUTANT.
#
# This is strictly worse than the pytest case conftest.py already guards. A poisoned test
# run goes red and gets investigated; a poisoned REVIEW lands in
# tools/.cross-model-ledger.jsonl as a verification of record, and the pre-push gate then
# treats the range as covered.


def test_clean_tree_does_not_refuse(tmp_path):
    import codex_verify as cv

    assert cv.refuse_under_active_mutation(tmp_path, ["tools/x.py"]) == ""


def test_stranded_backup_refuses_and_says_why(monkeypatch, tmp_path):
    import codex_verify as cv

    fake = tmp_path / "some_target.py.mutation_backup"
    monkeypatch.setattr(cv, "refuse_under_active_mutation",
                        cv.refuse_under_active_mutation)  # keep the real one

    import conftest_guard
    monkeypatch.setattr(conftest_guard, "stranded_backups", lambda root: [fake])
    msg = cv.refuse_under_active_mutation(tmp_path, ["tools/x.py"])
    assert msg, "a stranded backup must refuse"
    assert "REFUSING TO DISPATCH" in msg
    assert "MUTANT" in msg
    assert "tools/x.py" in msg, "the refusal must name the paths it was about to cover"
    assert "Do NOT delete the backup" in msg
    # The refusal is where a session decides how to wait. A process-name poll matches the
    # poller's own shell whenever its loop body names the tool, and never exits (memory
    # feedback_a_poller_must_not_match_itself, 2 fires). Point at the state the run leaves.
    assert not re.search(r"ps aux \| grep|pgrep", msg)
    assert "stranded_backups" in msg


def test_refusal_names_the_backup_file():
    import codex_verify as cv
    import conftest_guard
    from pathlib import Path as _P

    orig = conftest_guard.stranded_backups
    try:
        conftest_guard.stranded_backups = lambda root: [_P("/tmp/evidence.mutation_backup")]
        msg = cv.refuse_under_active_mutation(_P("/tmp"), [])
    finally:
        conftest_guard.stranded_backups = orig
    assert "evidence.mutation_backup" in msg
    assert "(none named)" in msg, "no paths given must be stated, not blank"


def test_missing_detector_does_not_invent_a_second_one(monkeypatch, tmp_path):
    """If conftest_guard cannot be imported, return "" rather than rebuilding the check.

    Two detectors for one condition drift, and the day they disagree the disagreement
    reads as corroboration.
    """
    import builtins

    import codex_verify as cv

    real_import = builtins.__import__

    def boom(name, *a, **k):
        if name == "conftest_guard":
            raise ImportError("simulated")
        return real_import(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", boom)
    assert cv.refuse_under_active_mutation(tmp_path, ["tools/x.py"]) == ""


def _repo_with_unpushed_commit(tmp_path):
    """base pushed to a bare upstream, then a.py changed AND COMMITTED locally: the
    commit-then-verify-then-push path the pre-push gate drives."""
    import subprocess
    work, bare = tmp_path / "work", tmp_path / "up.git"
    work.mkdir()
    env = {"PATH": "/usr/bin:/bin:/usr/local/bin", "HOME": str(tmp_path),
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    def git(*a, cwd=work):
        return subprocess.run(["git"] + list(a), cwd=str(cwd), env=env,
                              capture_output=True, text=True)
    git("init", "-q", "--bare", str(bare), cwd=tmp_path)
    git("init", "-q", "-b", "main")
    (work / "a.py").write_text("original\n", encoding="utf-8")
    git("add", "-A"); git("commit", "-qm", "base")
    git("remote", "add", "origin", str(bare))
    git("push", "-q", "-u", "origin", "main")
    (work / "a.py").write_text("COMMITTED_UNPUSHED\n", encoding="utf-8")
    git("commit", "-qam", "local work")
    return work


def test_gather_diff_includes_committed_but_unpushed_work(tmp_path):
    """Cross-model 2026-09-23 (Grok F3, P1). `git diff HEAD` is empty once the work is
    committed, so a verify run made before a push attached NO diff while its row still
    recorded the paths as covered. The diff is taken from the upstream merge-base."""
    got = cv.gather_diff(_repo_with_unpushed_commit(tmp_path), ["a.py"])
    assert "COMMITTED_UNPUSHED" in got


def test_gather_diff_still_includes_uncommitted_work_on_top(tmp_path):
    work = _repo_with_unpushed_commit(tmp_path)
    (work / "a.py").write_text("AND_UNCOMMITTED\n", encoding="utf-8")
    assert "AND_UNCOMMITTED" in cv.gather_diff(work, ["a.py"])


def test_diff_base_falls_back_to_HEAD_when_git_cannot_run(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise OSError("no git")
    monkeypatch.setattr(cv.subprocess, "run", boom)
    assert cv.diff_base(tmp_path) == "HEAD"


def test_diff_base_falls_back_to_HEAD_without_an_upstream(tmp_path):
    assert cv.diff_base(_tiny_repo(tmp_path)) == "HEAD"


# A bypass review of guard infrastructure needs a stated bar (2026-10-21: ~15 hours of
# review rounds on two hook fixes, converging only once the bar was written down).
@pytest.mark.parametrize("path", ["tools/check_sealed_read.py", "tools/shell_tokens.py",
                                  "tools/hook_runtime.py", ".claude/settings.json"])
def test_guard_review_without_a_bar_is_refused(path):
    msg = cv.refuse_guard_review_without_bar(["docs/x.md", path], "")
    assert msg.startswith("REFUSING TO DISPATCH") and path in msg


def test_guard_review_with_a_bar_or_no_guard_dispatches():
    bar = "accidental reads only; a finding must be an ordinary read; stop when no new class"
    assert cv.refuse_guard_review_without_bar(["tools/check_x.py"], bar) == ""
    assert cv.refuse_guard_review_without_bar(["tools/check_x.py"], "   ") != ""
    assert cv.refuse_guard_review_without_bar(["tools/check_x.py"], "x") != ""      # a placeholder
    assert cv.refuse_guard_review_without_bar(["tools/codex_verify.py", "tests/scripts/test_check_x.py"], "") == ""
    assert cv.refuse_guard_review_without_bar(None, "") == ""


# The gate's demand is printed before dispatch (2026-10-21: two pushes blocked because
# the reviewer was picked without reading the gate's tier and family rules).
def test_gate_requirement_names_tier_need_and_whether_this_run_counts():
    paths = ["tools/check_sealed_read.py"]
    after = cv.gate.FABLE_SOLE_UNTIL + timedelta(days=1)   # outside the sole window
    fable = cv.gate_requirement(paths, "fable", today=after)
    assert fable.startswith("GATE: tier 3") and "tools/check_sealed_read.py" in fable
    assert "needs 2 distinct" in fable and "(fable=anthropic) does NOT count" in fable
    assert "(codex=openai, grok=xai)" in fable
    assert "counts as one" in cv.gate_requirement(paths, "grok")
    tier1 = cv.gate_requirement(["tools/foo.py"], "codex")   # qualified by size, not path
    assert tier1.startswith("GATE: tier 1") and "only if it changes" in tier1
    assert "needs 1 distinct" not in tier1
    assert cv.gate_requirement(["data/x.md"], "codex") == ""
    assert cv.gate_requirement(None, "codex") == ""


def test_gate_requirement_says_a_fable_run_counts_inside_the_sole_window():
    # standin-1205 (owner ruling L1 c, 2026-11-29): a Fable row covers every slot until
    # FABLE_SOLE_UNTIL, so the banner must not tell a section its Fable run does not count.
    paths = ["tools/check_sealed_read.py"]
    inside = cv.gate.FABLE_SOLE_UNTIL
    banner = cv.gate_requirement(paths, "fable", today=inside)
    assert "does NOT count" not in banner
    assert f"counts for every slot until {inside.isoformat()}" in banner
    after = cv.gate_requirement(paths, "fable", today=inside + timedelta(days=1))
    assert "does NOT count (same family as the author)" in after
    assert "counts as one" in cv.gate_requirement(paths, "grok", today=inside)


def test_main_prints_the_gate_requirement(capsys):
    cv.main(["--target", "t", "--paths", "tools/foo.py", "--print-only"])
    assert "GATE: tier 1" in capsys.readouterr().err


def test_main_prints_nothing_for_a_path_the_gate_ignores(capsys):
    cv.main(["--target", "t", "--paths", "data/x.md", "--print-only"])
    assert capsys.readouterr().err == ""


def test_main_without_a_bar_adds_no_bar_block(capsys):
    cv.main(["--target", "t", "--paths", "data/x.md", "--print-only"])
    assert "BAR (threat model" not in capsys.readouterr().out


def test_imports_as_a_package_without_tools_on_the_path(tmp_path):
    # check_guard_edit_approval is imported bare; the module must put tools/ on the path
    # itself, since the test conftest does it for every in-process test.
    code = f"import sys; sys.path.insert(0, {str(REPO_ROOT)!r}); import tools.codex_verify"
    r = subprocess.run([sys.executable, "-I", "-c", code], cwd=tmp_path,
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_main_refuses_without_a_bar_and_carries_the_bar(capsys):
    assert cv.main(["--target", "t", "--paths", "tools/check_x.py", "--print-only"]) == 4
    assert "REFUSING" in capsys.readouterr().err


def test_main_puts_the_bar_into_the_prompt(capsys):
    assert cv.main(["--target", "t", "--paths", "tools/check_x.py", "--print-only",
                    "--bar", "accidental edits only; a finding must be an ordinary edit; stop when none"]) == 0
    assert "BAR (threat model, what counts as a finding, when to stop): accidental edits" \
        in capsys.readouterr().out


def test_main_refuses_while_a_mutation_run_owns_the_tree(monkeypatch, capsys):
    monkeypatch.setattr(cv, "refuse_under_active_mutation", lambda root, paths: "MUTATION OWNS IT")
    # Never dispatch for real: a mutant that skips the refusal must fail here, offline.
    monkeypatch.setattr(cv, "run", lambda *a, **k: {"status": "ok"})
    assert cv.main(["--target", "t", "--paths", "docs/x.md", "--model", "codex"]) == 3
    assert "MUTATION OWNS IT" in capsys.readouterr().err
    # --print-only dispatches nothing, so the mutation refusal does not apply
    assert cv.main(["--target", "t", "--paths", "docs/x.md", "--print-only"]) == 0


def _real_backup(monkeypatch, tmp_path, backup_text):
    """A real source file plus a real backup of it in an isolated backup store."""
    import conftest_guard
    monkeypatch.setenv("MUTATION_BACKUP_DIR", str(tmp_path / "store"))
    src = tmp_path / "repo" / "tools" / "x.py"
    src.parent.mkdir(parents=True)
    src.write_text("original\n", encoding="utf-8")
    b = conftest_guard.backup_path(src)
    b.parent.mkdir(parents=True)
    b.write_text(backup_text, encoding="utf-8")
    return tmp_path / "repo"


def test_stale_identical_backup_with_no_run_alive_does_not_refuse(monkeypatch, tmp_path, capsys):
    """A leftover backup identical to its source blocked every dispatch until deleted
    by hand (3 friction fires). With no run alive the source is not a mutant."""
    import codex_verify as cv
    repo = _real_backup(monkeypatch, tmp_path, "original\n")
    monkeypatch.setattr(cv, "_mutation_run_alive", lambda root: False)
    assert cv.refuse_under_active_mutation(repo, ["tools/x.py"]) == ""
    assert "stale mutation backup ignored" in capsys.readouterr().err, \
        "an ignored backup must be named, not skipped silently"


def test_identical_backup_still_refuses_while_a_run_is_alive(monkeypatch, tmp_path):
    """Between mutants the source is briefly restored, so identical bytes alone prove nothing."""
    import codex_verify as cv
    repo = _real_backup(monkeypatch, tmp_path, "original\n")
    monkeypatch.setattr(cv, "_mutation_run_alive", lambda root: True)
    assert "REFUSING TO DISPATCH" in cv.refuse_under_active_mutation(repo, ["tools/x.py"])


def test_differing_backup_refuses_even_with_no_run_alive(monkeypatch, tmp_path):
    """A source that differs from its backup may be a stranded mutant: never review it."""
    import codex_verify as cv
    repo = _real_backup(monkeypatch, tmp_path, "the real code\n")
    monkeypatch.setattr(cv, "_mutation_run_alive", lambda root: False)
    assert "REFUSING TO DISPATCH" in cv.refuse_under_active_mutation(repo, ["tools/x.py"])


def test_mutation_run_alive_asks_the_run_lock_for_this_repo(monkeypatch, tmp_path):
    """556.F3: the old `pgrep -f mutation_check.py` matched this very process whenever a
    review named that file. The answer now comes from mutation_check's run lock."""
    import codex_verify as cv
    import mutation_check as mc
    seen = []
    monkeypatch.setattr(mc, "run_lock_held", lambda root: seen.append(root) or True)
    assert cv._mutation_run_alive(tmp_path) is True and seen == [tmp_path]
    monkeypatch.setattr(mc, "run_lock_held", lambda root: False)
    assert cv._mutation_run_alive(tmp_path) is False


def test_mutation_run_alive_never_greps_process_names(monkeypatch, tmp_path):
    import codex_verify as cv
    import mutation_check as mc
    monkeypatch.setattr(mc, "run_lock_held", lambda root: False)

    def boom(*a, **k):
        raise AssertionError("no subprocess: a process-name grep can match its caller")
    monkeypatch.setattr(cv.subprocess, "run", boom)
    assert cv._mutation_run_alive(tmp_path) is False


def test_same_bytes_is_false_when_a_file_is_unreadable(tmp_path):
    import codex_verify as cv
    a = tmp_path / "a"
    a.write_text("x")
    assert cv._same_bytes(a, tmp_path / "missing") is False


# A path the diff cannot see is refused before dispatch (2026-10-23: six paths passed as
# one zsh argument; two review rounds ran with no diff while the ledger recorded them).
def test_a_joined_path_string_is_refused_with_the_word_split_hint(tmp_path):
    repo = _tiny_repo(tmp_path)
    msg = cv.refuse_unknown_paths(repo, ["a.py b.py"])
    assert msg.startswith("REFUSING TO DISPATCH") and "'a.py b.py'" in msg
    assert "${=VAR}" in msg


def test_real_paths_and_a_path_deleted_by_the_change_pass(tmp_path):
    repo = _tiny_repo(tmp_path)
    (repo / "b.py").unlink()                      # deleted by the change, still in HEAD
    assert cv.refuse_unknown_paths(repo, ["a.py", "b.py"]) == ""
    assert cv.refuse_unknown_paths(repo, []) == ""


def test_a_missing_path_without_spaces_is_refused_without_the_hint(tmp_path):
    msg = cv.refuse_unknown_paths(_tiny_repo(tmp_path), ["a.py", "nope.py"])
    assert "'nope.py'" in msg and "'a.py'" not in msg and "${=VAR}" not in msg


def test_main_refuses_an_unknown_path_before_dispatch(monkeypatch, capsys, tmp_path):
    repo = _tiny_repo(tmp_path)
    monkeypatch.setattr(cv, "refuse_under_active_mutation", lambda root, paths: "")
    monkeypatch.setattr(cv, "refuse_without_audit", lambda root, paths, tree: "")
    # Never dispatch for real: a mutant that skips the refusal must fail here, offline.
    monkeypatch.setattr(cv, "run", lambda *a, **k: {"status": "ok"})
    rc = cv.main(["--target", "t", "--repo-root", str(repo), "--paths", "a.py b.py",
                  "--model", "codex"])
    assert rc == 5 and "'a.py b.py'" in capsys.readouterr().err
    assert cv.main(["--target", "t", "--repo-root", str(repo), "--paths", "a.py", "b.py",
                    "--model", "codex"]) == 0


def test_an_untracked_file_is_refused_because_git_diff_cannot_show_it(tmp_path):
    """583.F1/584.F2: an untracked file passed the old on-disk check and reached the
    reviewer with no diff while the ledger recorded it as reviewed."""
    repo = _tiny_repo(tmp_path)
    (repo / "new.py").write_text("x\n", encoding="utf-8")
    msg = cv.refuse_unknown_paths(repo, ["new.py"])
    assert "'new.py'" in msg and "untracked" in msg and "git add -N" in msg


def test_a_gitignored_file_passes_because_it_can_never_be_pushed(tmp_path):
    """2026-10-26: reader_review.py sends only gitignored output/ files, and refusing them
    broke every reader review. An untracked file that is NOT ignored is still refused."""
    repo = _tiny_repo(tmp_path)
    (repo / ".gitignore").write_text("out/\n", encoding="utf-8")
    (repo / "out").mkdir()
    (repo / "out" / "doc.md").write_text("x\n", encoding="utf-8")
    (repo / "loose.md").write_text("x\n", encoding="utf-8")
    assert cv.refuse_unknown_paths(repo, ["out/doc.md"]) == ""
    msg = cv.refuse_unknown_paths(repo, ["out/doc.md", "loose.md"])
    assert "'loose.md'" in msg and "'out/doc.md'" not in msg
    # Ignored but absent is still missing: there is nothing on disk to read.
    assert "'out/gone.md'" in cv.refuse_unknown_paths(repo, ["out/gone.md"])


def test_an_intent_to_add_file_has_a_diff_and_passes(tmp_path):
    import subprocess
    repo = _tiny_repo(tmp_path)
    (repo / "new.py").write_text("x\n", encoding="utf-8")
    subprocess.run(["git", "add", "-N", "new.py"], cwd=str(repo), capture_output=True)
    assert cv.refuse_unknown_paths(repo, ["new.py"]) == ""


def test_an_unchanged_tracked_file_is_refused(tmp_path):
    repo = _tiny_repo(tmp_path)
    (repo / "a.py").write_text("original\n", encoding="utf-8")      # back to the base content
    msg = cv.refuse_unknown_paths(repo, ["a.py"])
    assert "'a.py'" in msg and "unchanged" in msg


def test_a_missing_path_says_missing(tmp_path):
    msg = cv.refuse_unknown_paths(_tiny_repo(tmp_path), ["gone.py"])
    assert "'gone.py'" in msg and "missing" in msg and "untracked" not in msg


def test_diverge_mode_never_refuses_on_paths(monkeypatch, capsys, tmp_path):
    """Diverge withholds the diff by design, so a no-diff path is not a blind review there."""
    repo = _tiny_repo(tmp_path)
    monkeypatch.setattr(cv, "refuse_under_active_mutation", lambda root, paths: "")
    monkeypatch.setattr(cv, "refuse_without_audit", lambda root, paths, tree: "")
    monkeypatch.setattr(cv, "run", lambda *a, **k: {"status": "ok"})
    assert cv.main(["--target", "t", "--repo-root", str(repo), "--paths", "gone.py",
                    "--mode", "diverge", "--model", "codex"]) == 0


def test_mutation_run_alive_says_alive_when_the_lock_check_cannot_load(monkeypatch, tmp_path):
    import codex_verify as cv
    monkeypatch.setitem(sys.modules, "mutation_check", None)    # import now raises ImportError
    assert cv._mutation_run_alive(tmp_path) is True



def test_no_real_verifier_starts_inside_a_test_run():
    """The interlock behind every refusal: pytest sets PYTEST_CURRENT_TEST, and a model
    binary anywhere in the argv is refused before subprocess runs."""
    import os
    assert os.environ.get("PYTEST_CURRENT_TEST")
    for argv in (["sandbox-exec", "-f", "p.sb", "/opt/bin/codex", "exec"],
                 ["sandbox-exec", "/Users/x/.local/bin/cursor-agent", "-p"]):
        with pytest.raises(SystemExit) as exc:
            cv.refuse_dispatch_inside_tests(argv)
        assert "inside a test run" in str(exc.value)
    cv.refuse_dispatch_inside_tests(["true"])          # a stub is fine


def test_the_interlock_is_off_outside_pytest(monkeypatch):
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    assert cv.refuse_dispatch_inside_tests(["/opt/bin/codex", "exec"]) is None


def test_run_calls_the_interlock_before_dispatch(tmp_path, monkeypatch):
    """With the REAL subprocess.run in place, a model binary never starts: the interlock
    raises first (without it, this argv would fail on a missing binary instead)."""
    monkeypatch.setattr(cv, "jailed_argv", lambda *a, **k: ["/opt/bin/codex", "exec"])
    monkeypatch.setattr(cv, "gather_env_facts", lambda root: "")
    monkeypatch.setattr(cv.gate, "append_row", lambda *a, **k: None)
    with pytest.raises(SystemExit) as exc:
        cv.run(tmp_path, "t", [], "", tmp_path / "r.md", None, False, model="codex")
    assert "inside a test run" in str(exc.value)


def test_a_faked_subprocess_is_not_refused(monkeypatch):
    monkeypatch.setattr(cv.subprocess, "run", lambda *a, **k: None)
    assert cv.refuse_dispatch_inside_tests(["/opt/bin/codex", "exec"]) is None



def test_a_test_run_never_writes_the_real_ledger(tmp_path, monkeypatch):
    """run() refuses the real repo's ledger under pytest, so no mutant can leave rows that
    the gate and /standup would then read as reviews (22 such rows, 2026-09-18..10-24)."""
    monkeypatch.setattr(cv, "jailed_argv", lambda *a, **k: ["true"])
    monkeypatch.setattr(cv, "gather_env_facts", lambda root: "")
    # The append is stubbed, so a MUTATED guard cannot write the real ledger either: on
    # 2026-11-16 a mutation run of this file let this very test write the worktree's
    # real ledger (row 1 of findings-durable-1116). The guard must refuse anyway.
    wrote = []
    monkeypatch.setattr(gate, "append_row", lambda root, row: wrote.append(root))
    with pytest.raises(SystemExit) as exc:
        cv.run(REPO_ROOT, "t", [], "", tmp_path / "r.md", None, False, model="codex")
    assert "real ledger" in str(exc.value)
    assert wrote == []


def test_diff_base_falls_back_to_origin_main_without_an_upstream(tmp_path):
    """2026-10-27: a review branch with no upstream fell back to HEAD, so after a commit the
    reviewer saw no diff and refused. origin/main's merge-base is the work under review."""
    import subprocess
    repo = _tiny_repo(tmp_path)
    env = {"PATH": "/usr/bin:/bin:/usr/local/bin", "HOME": str(tmp_path),
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    def git(*a):
        return subprocess.run(["git"] + list(a), cwd=str(repo), env=env,
                              capture_output=True, text=True).stdout.strip()
    base = git("rev-parse", "HEAD")
    git("update-ref", "refs/remotes/origin/main", base)
    git("switch", "-q", "-c", "feature")
    git("commit", "-qam", "work on the branch")
    assert cv.diff_base(repo) == base


def test_diff_base_falls_back_to_origin_master(tmp_path):
    """744.F3 / 746.F1: a default branch named master is a default branch too."""
    import subprocess
    repo = _tiny_repo(tmp_path)
    env = {"PATH": "/usr/bin:/bin:/usr/local/bin", "HOME": str(tmp_path),
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    def git(*a):
        return subprocess.run(["git"] + list(a), cwd=str(repo), env=env,
                              capture_output=True, text=True).stdout.strip()
    base = git("rev-parse", "HEAD")
    git("update-ref", "refs/remotes/origin/master", base)
    git("switch", "-q", "-c", "feature")
    git("commit", "-qam", "work on the branch")
    assert cv.diff_base(repo) == base


def test_diff_base_picks_the_nearest_default_branch(tmp_path):
    """747.F3: with origin/main AND origin/master and no origin/HEAD, use the newer base."""
    import subprocess
    repo = _tiny_repo(tmp_path)
    env = {"PATH": "/usr/bin:/bin:/usr/local/bin", "HOME": str(tmp_path),
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    def git(*a):
        return subprocess.run(["git"] + list(a), cwd=str(repo), env=env,
                              capture_output=True, text=True).stdout.strip()
    old = git("rev-parse", "HEAD")
    git("update-ref", "refs/remotes/origin/main", old)
    git("commit", "-qam", "newer default")
    new = git("rev-parse", "HEAD")
    git("update-ref", "refs/remotes/origin/master", new)
    git("switch", "-q", "-c", "feature")
    (repo / "a.py").write_text("feature\n")
    git("commit", "-qam", "work on the branch")
    assert cv.diff_base(repo) == new


def test_diff_base_prefers_the_upstream_over_origin_main(tmp_path):
    """A branch's upstream is where its unpushed work starts; origin/main is only the
    fallback. Mutation 2026-10-29: skipping the upstream branch of diff_base survived,
    because no test gave a branch an upstream that differs from origin/main."""
    import subprocess
    repo = _tiny_repo(tmp_path)
    env = {"PATH": "/usr/bin:/bin:/usr/local/bin", "HOME": str(tmp_path),
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    def git(*a):
        return subprocess.run(["git"] + list(a), cwd=str(repo), env=env,
                              capture_output=True, text=True).stdout.strip()
    old = git("rev-parse", "HEAD")
    git("update-ref", "refs/remotes/origin/main", old)
    git("commit", "-qam", "pushed to the upstream")
    pushed = git("rev-parse", "HEAD")
    git("branch", "trunk", pushed)
    git("switch", "-q", "-c", "feature")
    git("branch", "--set-upstream-to=trunk")
    (repo / "a.py").write_text("unpushed\n")
    git("commit", "-qam", "unpushed work")
    assert cv.diff_base(repo) == pushed != old


# --- evidence mirrored to the main checkout (codex-evidence-main-1109) ----------
# Run from a linked worktree, a review used to leave its report and ledger row ONLY in
# that worktree's gitignored files, so removing the worktree deleted them (lost:
# question-queue-1106's reports, 2026-11-09). The worktree copies stay, because the
# push gate reads them; main also gets each report and row.

_REAL_RUN = subprocess.run
_FINDINGS = '## FINDINGS (machine-readable)\n[{"id":"F1","severity":"P2","summary":"x"}]'


def _git(cwd, *args):
    _REAL_RUN(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True)


@pytest.fixture
def main_and_worktree(tmp_path):
    """A real main checkout with one commit, and a linked worktree of it."""
    main = tmp_path / "main"
    (main / "tools").mkdir(parents=True)
    (main / "tools" / "x.py").write_text("x = 1\n", encoding="utf-8")
    _git(main.parent, "init", "-q", "-b", "main", str(main))
    _git(main, "add", "-A")
    _git(main, "-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-q", "-m", "one")
    wt = tmp_path / "wt"
    _git(main, "worktree", "add", "-q", "-b", "feature", str(wt))
    return main.resolve(), wt.resolve()


def _fake_model(report_text=_FINDINGS):
    """Stands in for the verifier; git calls still reach real git."""
    def fake(cmd, **kw):
        if isinstance(cmd, list) and cmd and cmd[0] == "git":
            return _REAL_RUN(cmd, **kw)
        fake.calls += 1
        fake.report.parent.mkdir(parents=True, exist_ok=True)
        fake.report.write_text(report_text, encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, "closing message", "")
    fake.calls = 0
    return fake


def _review(monkeypatch, root, report, text=_FINDINGS):
    fake = _fake_model(text)
    fake.report = report
    monkeypatch.setattr(cv.subprocess, "run", fake)
    monkeypatch.setattr(cv, "gather_env_facts", lambda r: "FACTS")
    return cv.run(root, "the change", ["tools/x.py"], "", report, None, False)


def test_a_worktree_review_mirrors_its_report_and_row_to_main(main_and_worktree, monkeypatch):
    main, wt = main_and_worktree
    report = wt / "output" / "analysis" / "110926-codex-the-change-120000abcd.md"
    out = _review(monkeypatch, wt, report)
    assert out["status"] == "ok" and out["mirrored"] is True

    wt_rows, main_rows = gate.read_ledger(wt), gate.read_ledger(main)
    assert len(wt_rows) == 1 and "worktree" not in wt_rows[0]    # the gate's copy, unchanged
    assert len(main_rows) == 1
    assert main_rows[0] == {**wt_rows[0], "worktree": str(wt), "worktree_run": 1}
    rel = "output/analysis/110926-codex-the-change-120000abcd.md"
    assert main_rows[0]["report"] == rel
    assert (main / rel).read_bytes() == report.read_bytes()      # the full report, not a stub


def test_a_review_in_the_main_checkout_writes_one_row(main_and_worktree, monkeypatch):
    main, _wt = main_and_worktree
    out = _review(monkeypatch, main, main / "output" / "analysis" / "r.md")
    assert out["status"] == "ok" and out["mirrored"] is None
    assert len(gate.read_ledger(main)) == 1


def test_the_same_row_mirrored_twice_is_appended_once(main_and_worktree):
    main, wt = main_and_worktree
    report = wt / "output" / "analysis" / "r.md"
    report.parent.mkdir(parents=True)
    report.write_text(_FINDINGS, encoding="utf-8")
    row = {"recorded": "2026-11-09T20:00:00+00:00", "report": "output/analysis/r.md",
           "model": "codex", "paths": ["tools/x.py"]}
    assert cv.mirror_to_main(wt, report, row) is True
    assert cv.mirror_to_main(wt, report, row) is True
    assert len(gate.read_ledger(main)) == 1


def test_two_runs_reusing_one_report_path_both_reach_main(main_and_worktree):
    """An explicit --report reused across runs gives two rows the same report and model.
    Both are real runs, so main keeps both, and holds the second run's report."""
    main, wt = main_and_worktree
    report = wt / "output" / "analysis" / "r.md"
    report.parent.mkdir(parents=True)
    base = {"report": "output/analysis/r.md", "model": "codex", "paths": ["tools/x.py"]}
    report.write_text("first run", encoding="utf-8")
    cv.mirror_to_main(wt, report, {**base, "recorded": "2026-11-09T20:00:00+00:00"})
    report.write_text("second run", encoding="utf-8")
    cv.mirror_to_main(wt, report, {**base, "recorded": "2026-11-09T20:05:00+00:00"})
    assert [r["recorded"] for r in gate.read_ledger(main)] == [
        "2026-11-09T20:00:00+00:00", "2026-11-09T20:05:00+00:00"]
    assert (main / "output" / "analysis" / "r.md").read_text(encoding="utf-8") == "second run"


def test_a_report_outside_the_worktree_mirrors_the_row_only(main_and_worktree, tmp_path):
    main, wt = main_and_worktree
    report = tmp_path / "elsewhere" / "r.md"
    report.parent.mkdir()
    report.write_text(_FINDINGS, encoding="utf-8")
    row = {"recorded": "2026-11-09T20:00:00+00:00", "report": str(report), "model": "codex"}
    assert cv.mirror_to_main(wt, report, row) is True
    assert [r["report"] for r in gate.read_ledger(main)] == [str(report)]
    assert not (main / "output").exists()


def test_a_mirror_failure_never_fails_the_review(main_and_worktree, monkeypatch, capsys):
    main, wt = main_and_worktree

    def boom(root):
        raise RuntimeError("cannot find the main checkout")
    real_main_checkout = cv._main_checkout
    report = wt / "output" / "analysis" / "r.md"
    fake = _fake_model()
    fake.report = report
    monkeypatch.setattr(cv.subprocess, "run", fake)
    monkeypatch.setattr(cv, "gather_env_facts", lambda r: "FACTS")
    # The sandbox is built with the real resolver; only the mirror's call fails.
    monkeypatch.setattr(cv, "sandbox_policy",
                        lambda root, extra_writable=(): "(version 1)")
    monkeypatch.setattr(cv, "_main_checkout", boom)
    out = cv.run(wt, "the change", ["tools/x.py"], "", report, None, False)
    assert real_main_checkout(wt) == main
    assert out["status"] == "ok" and out["verified"] is True and out["mirrored"] is False
    assert len(gate.read_ledger(wt)) == 1 and gate.read_ledger(main) == []
    assert "could not mirror" in capsys.readouterr().err


def test_real_ledger_roots_name_this_checkout_and_its_main():
    """Run from a linked worktree (as on a build branch), the real main checkout is a
    second real ledger; both must be named."""
    roots = cv._real_ledger_roots()
    assert cv.REPO_ROOT.resolve() in roots
    git = cv.REPO_ROOT / ".git"
    if git.is_file():
        gitdir = Path(git.read_text(encoding="utf-8").split("gitdir:", 1)[1].strip())
        assert gitdir.resolve().parents[2] in roots


@pytest.mark.parametrize("which", [0, -1])
def test_a_test_run_never_mirrors_into_a_real_ledger(monkeypatch, tmp_path, capsys, which):
    """The interlock's other half: inside pytest, a mirror that resolves to this repo's
    own checkout, or to its main checkout, writes nothing."""
    target = sorted(cv._real_ledger_roots())[which]
    monkeypatch.setattr(cv, "_is_linked_worktree", lambda r: True)
    monkeypatch.setattr(cv, "_main_checkout", lambda root: target)
    wrote = []
    monkeypatch.setattr(gate, "append_row", lambda root, row: wrote.append(root))
    monkeypatch.setattr(cv, "_REAL_APPEND_ROW", gate.append_row)   # as if it were real
    row = {"recorded": "t", "report": "r", "model": "codex"}
    assert cv.mirror_to_main(tmp_path, tmp_path / "nope.md", row) is False
    assert wrote == []
    assert "real ledger" in capsys.readouterr().err


def test_ignored_entries_lists_an_ignored_directory_on_success(tmp_path):
    """The success path: the sandbox seals what git ignores, so an empty answer from a
    working `git ls-files` would silently unseal every ignored tree."""
    _git(tmp_path, "init", "-q")
    (tmp_path / ".gitignore").write_text("secret/\n", encoding="utf-8")
    (tmp_path / "secret").mkdir()
    (tmp_path / "secret" / "a.txt").write_text("x", encoding="utf-8")
    assert cv.ignored_entries(tmp_path) == ["secret"]


def test_real_ledger_roots_of_a_main_checkout_is_only_itself(main_and_worktree, monkeypatch):
    main, _wt = main_and_worktree
    monkeypatch.setattr(cv, "REPO_ROOT", main)                     # .git is a directory
    assert cv._real_ledger_roots() == {main}


def test_real_ledger_roots_of_a_worktree_adds_its_main(main_and_worktree, monkeypatch):
    main, wt = main_and_worktree
    monkeypatch.setattr(cv, "REPO_ROOT", wt)
    assert cv._real_ledger_roots() == {wt, main}


@pytest.mark.parametrize("content", ["not a pointer\n", "gitdir: /elsewhere/.git/modules/sub\n"])
def test_real_ledger_roots_ignores_a_git_file_that_names_no_worktree(tmp_path, monkeypatch,
                                                                   content):
    """A .git file without a gitdir line, or one pointing at a submodule's git dir, names
    no main checkout."""
    (tmp_path / ".git").write_text(content, encoding="utf-8")
    monkeypatch.setattr(cv, "REPO_ROOT", tmp_path)
    assert cv._real_ledger_roots() == {tmp_path.resolve()}


def test_outside_a_worktree_the_mirror_asks_no_resolver(tmp_path, monkeypatch):
    """Not a linked worktree: nothing to mirror, no git call, and None rather than the
    False that would mean a failed copy."""
    (tmp_path / ".git").mkdir()

    def boom(root):
        raise AssertionError("resolver called outside a worktree")
    monkeypatch.setattr(cv, "_main_checkout", boom)
    assert cv.mirror_to_main(tmp_path, tmp_path / "r.md", {"report": "r"}) is None


def test_a_worktree_with_no_main_checkout_mirrors_nothing(tmp_path, monkeypatch):
    (tmp_path / ".git").write_text("gitdir: /x/.git/worktrees/y\n", encoding="utf-8")
    monkeypatch.setattr(cv, "_main_checkout", lambda root: None)
    assert cv.mirror_to_main(tmp_path, tmp_path / "r.md", {"report": "r"}) is None


# --- 11/09 review of the mirror, parked P1s fixed under RULING Q20 (2026-11-16) ------------

def _rel_report(wt, text):
    rel = "output/analysis/111626-codex-mirror-r1.md"
    (wt / rel).parent.mkdir(parents=True, exist_ok=True)
    (wt / rel).write_text(text, encoding="utf-8")
    return rel


def test_a_row_already_in_main_does_not_overwrite_mains_report(main_and_worktree):
    """Codex 3.F1 (codex-evidence-main-1109): the duplicate check ran AFTER the copy, so
    mirroring a row main already holds replaced main's report with the worktree's bytes."""
    main, wt = main_and_worktree
    rel = _rel_report(wt, "OLD worktree bytes")
    row = {"recorded": "2026-11-16T00:00:00+00:00", "report": rel, "model": "codex"}
    gate.append_row(main, {**row, "worktree": str(wt)})
    (main / rel).parent.mkdir(parents=True, exist_ok=True)
    (main / rel).write_text("NEWER main bytes", encoding="utf-8")
    assert cv.mirror_to_main(wt, wt / rel, row) is True
    assert (main / rel).read_text(encoding="utf-8") == "NEWER main bytes"
    assert len(gate.read_ledger(main)) == 1


def test_the_duplicate_check_and_the_append_share_one_lock(main_and_worktree, monkeypatch):
    """Codex 3.F2: read-then-append outside one lock let two mirrors of one run both append.
    The read and the append must both happen inside the main ledger's file lock."""
    import contextlib
    import inbox_lock
    main, wt = main_and_worktree
    rel = _rel_report(wt, "r")
    events, held = [], []

    @contextlib.contextmanager
    def fake_lock(path, *a, **k):
        held.append(Path(path).resolve()); events.append(("enter", Path(path).resolve()))
        try:
            yield
        finally:
            held.pop(); events.append("exit")
    real_read, real_append = gate.read_ledger, gate.append_row
    monkeypatch.setattr(inbox_lock, "file_lock", fake_lock)
    monkeypatch.setattr(gate, "read_ledger",
                        lambda r: events.append(("read", bool(held))) or real_read(r))
    monkeypatch.setattr(gate, "append_row",
                        lambda r, row: events.append(("append", bool(held))) or real_append(r, row))
    row = {"recorded": "2026-11-16T00:00:01+00:00", "report": rel, "model": "codex"}
    assert cv.mirror_to_main(wt, wt / rel, row) is True
    assert ("read", True) in events and ("append", True) in events
    assert ("read", False) not in events and ("append", False) not in events
    first = events.index(("enter", gate.ledger_path(main).resolve()))   # main's ledger lock
    assert events.index(("read", True)) > first and events.index(("append", True)) > first


def test_a_stubbed_append_inside_a_test_still_never_copies_into_a_real_checkout(
        main_and_worktree, monkeypatch, capsys):
    """Grok 4.F3: the interlock returned early only when gate.append_row was real, so a test
    that stubbed append_row (as the warning advises) and left the resolver real could copy a
    report into a real checkout's output/. Real report file, real .git pointer."""
    main, wt = main_and_worktree
    rel = _rel_report(wt, "report body")
    monkeypatch.setattr(cv, "_real_ledger_roots", lambda: {main})
    appended = []
    monkeypatch.setattr(gate, "append_row", lambda r, row: appended.append(r))
    row = {"recorded": "2026-11-16T00:00:02+00:00", "report": rel, "model": "codex"}
    assert cv.mirror_to_main(wt, wt / rel, row) is False
    assert not (main / rel).exists()
    assert appended == []
    assert "real ledger" in capsys.readouterr().err



# --- Codex findings-durable r1 (2026-11-16): F3 and F2 -------------------------------------

def test_a_test_run_never_writes_the_main_checkouts_real_ledger_either(main_and_worktree,
                                                                       monkeypatch, tmp_path):
    """F3: run()'s guard compared only REPO_ROOT, so from a linked worktree a test could
    run() against its real MAIN checkout and append there. Both roots are real."""
    main, wt = main_and_worktree
    monkeypatch.setattr(cv, "REPO_ROOT", wt)
    monkeypatch.setattr(cv, "_real_ledger_roots", lambda: {wt, main})
    monkeypatch.setattr(cv, "jailed_argv", lambda *a, **k: ["true"])
    monkeypatch.setattr(cv, "gather_env_facts", lambda root: "")
    wrote = []
    monkeypatch.setattr(gate, "append_row", lambda root, row: wrote.append(root))
    with pytest.raises(SystemExit) as exc:
        cv.run(main, "t", [], "", tmp_path / "r.md", None, False, model="codex")
    assert "real ledger" in str(exc.value) and wrote == []


def _f(i, summary):
    return {"id": i, "severity": "P1", "summary": summary, "location": "x.py:1", "disposition": None}


def test_two_runs_sharing_report_model_and_second_are_both_mirrored(main_and_worktree):
    """F2: `recorded` has whole seconds, so two runs with one explicit --report path in one
    second share (report, model, recorded). The dedupe also compares the findings, so the
    second run is appended, not dropped as a retry."""
    main, wt = main_and_worktree
    rel = _rel_report(wt, "r")
    base = {"recorded": "2026-11-16T00:00:03+00:00", "report": rel, "model": "codex"}
    assert cv.mirror_to_main(wt, wt / rel, {**base, "findings": [_f("F1", "first")]}) is True
    assert cv.mirror_to_main(wt, wt / rel, {**base, "findings": [_f("F1", "second")]}) is True
    assert [r["findings"][0]["summary"] for r in gate.read_ledger(main)] == ["first", "second"]


def test_the_same_run_mirrored_twice_after_a_disposition_appends_once(main_and_worktree):
    """The signature covers only fields no disposition changes, so main's copy that has
    since been dispositioned still dedupes against the same run."""
    main, wt = main_and_worktree
    rel = _rel_report(wt, "r")
    row = {"recorded": "2026-11-16T00:00:04+00:00", "report": rel, "model": "codex",
           "findings": [_f("F1", "one")]}
    assert cv.mirror_to_main(wt, wt / rel, row) is True
    import json as _json
    p = gate.ledger_path(main)
    stored = _json.loads(p.read_text(encoding="utf-8").splitlines()[0])
    stored["findings"][0].update(disposition="parked", why="w", dispositioned="t")
    p.write_text(_json.dumps(stored) + "\n", encoding="utf-8")
    assert cv.mirror_to_main(wt, wt / rel, row) is True
    assert len(gate.read_ledger(main)) == 1


def test_two_zero_finding_runs_with_one_key_dedupe_harmlessly(main_and_worktree):
    """b2's edge case (i): with no findings the signature is empty, so two such runs in one
    second dedupe to one row. Harmless: there is no finding a disposition could reach."""
    main, wt = main_and_worktree
    rel = _rel_report(wt, "r")
    row = {"recorded": "2026-11-16T00:00:05+00:00", "report": rel, "model": "codex", "findings": []}
    assert cv.mirror_to_main(wt, wt / rel, row) is True
    assert cv.mirror_to_main(wt, wt / rel, {**row, "target": "another run"}) is True
    assert len(gate.read_ledger(main)) == 1


def test_findings_signature_ignores_disposition_fields():
    a = {"findings": [_f("F1", "s")]}
    b = {"findings": [{**_f("F1", "s"), "disposition": "fixed", "why": "w", "dispositioned": "t",
                       "accepted_by": "o", "accepted_at": "t", "accepted_why": "w"}]}
    assert cv.findings_signature(a) == cv.findings_signature(b)
    assert cv.findings_signature(a) != cv.findings_signature({"findings": [_f("F1", "other")]})
    assert cv.row_identity({**a, "report": "r", "model": "m", "recorded": "t"}) == \
        ("r", "m", "t", cv.findings_signature(a))


# --- Codex findings-durable r2 F1 (2026-11-16): a run is identified by its position --------

def _frozen_clock(monkeypatch):
    from datetime import datetime as _dt, timezone as _tz

    class _Frozen(_dt):
        @classmethod
        def now(cls, tz=None):
            return _dt(2026, 11, 16, 12, 0, 0, tzinfo=_tz.utc)
    monkeypatch.setattr(cv, "datetime", _Frozen)


def test_two_identical_runs_in_one_second_are_both_mirrored_and_set_apart(main_and_worktree,
                                                                          monkeypatch, capsys):
    """Codex r2 F1, the production sequence: two run() calls, one explicit --report path,
    one second, identical findings. Content cannot tell them apart; their position in the
    worktree ledger can. Both are mirrored, and a set on run 2 reaches only run 2's mirror."""
    import finding_write as fw_mod
    main, wt = main_and_worktree
    _frozen_clock(monkeypatch)
    report = wt / "output" / "analysis" / "111626-codex-same-r1.md"
    assert _review(monkeypatch, wt, report)["mirrored"] is True
    assert _review(monkeypatch, wt, report)["mirrored"] is True
    rows = gate.read_ledger(main)
    assert [r.get("worktree_run") for r in rows] == [1, 2]
    assert rows[0]["recorded"] == rows[1]["recorded"]
    assert cv.row_identity(rows[0]) == cv.row_identity(rows[1])
    out = fw_mod.set_disposition(wt, "2.F1", "rejected", "run two only")
    assert out["mirrored"] is True
    rows = gate.read_ledger(main)
    assert rows[0]["findings"][0].get("disposition") is None
    assert rows[1]["findings"][0]["why"] == "run two only"


def test_worktree_run_counts_lines_the_way_finding_write_addresses_them(main_and_worktree,
                                                                       monkeypatch):
    """A malformed line still holds a run number in finding_write's addressing, so the mirror
    must count it too, or worktree_run and the address disagree."""
    main, wt = main_and_worktree
    p = gate.ledger_path(wt)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("{not json\n", encoding="utf-8")
    report = wt / "output" / "analysis" / "111626-codex-after-malformed.md"
    assert _review(monkeypatch, wt, report)["mirrored"] is True
    assert gate.read_ledger(main)[0]["worktree_run"] == 2


def test_a_mirror_made_without_a_position_keeps_the_legacy_shape(main_and_worktree):
    """worktree_run is written only when run() supplies it. A mirror without one stays
    shaped like the rows mirrored before Part B amendment 2 (no key, not a null), which
    is what finding_write's identity-only path matches."""
    main, wt = main_and_worktree
    rel = _rel_report(wt, "r")
    row = {"recorded": "2026-11-16T00:00:06+00:00", "report": rel, "model": "codex", "findings": []}
    assert cv.mirror_to_main(wt, wt / rel, row) is True
    assert "worktree_run" not in gate.read_ledger(main)[0]
    assert cv.mirror_to_main(wt, wt / rel, {**row, "recorded": "2026-11-16T00:00:07+00:00"},
                             worktree_run=3) is True
    assert gate.read_ledger(main)[1]["worktree_run"] == 3


def test_run_holds_the_worktree_lock_through_the_first_mirror(main_and_worktree, monkeypatch):
    """Codex findings-durable r3 F1: run() released the worktree ledger lock after the append
    and before mirror_to_main, so a `set` in that gap updated the worktree, found no mirror
    yet, and the mirror then copied the stale pre-set row. The lock is now held through the
    first mirror (worktree lock, then main lock: finding_write's order)."""
    import contextlib
    main, wt = main_and_worktree
    held, at_mirror = [], []
    real_lock, real_mirror = gate.inbox_lock.file_lock, cv.mirror_to_main

    @contextlib.contextmanager
    def tracking_lock(path, *a, **k):
        with real_lock(path, *a, **k):
            held.append(Path(path).resolve())
            try:
                yield
            finally:
                held.remove(Path(path).resolve())

    def tracking_mirror(*a, **k):
        at_mirror.append(list(held))
        return real_mirror(*a, **k)
    monkeypatch.setattr(gate.inbox_lock, "file_lock", tracking_lock)
    monkeypatch.setattr(cv, "mirror_to_main", tracking_mirror)
    report = wt / "output" / "analysis" / "111626-codex-lock-r1.md"
    assert _review(monkeypatch, wt, report)["mirrored"] is True
    assert at_mirror and gate.ledger_path(wt).resolve() in at_mirror[0]


# --- TREE KEY (owner, 2026-11-16: "Tree hash") ---------------------------------
# Each row records the tree the reviewer saw, so the gate can accept a review for a
# push with the same final tree even when newer commits exist.

def _git_repo(tmp_path):
    def git(*a):
        return subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.com",
             "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *a],
            cwd=tmp_path, capture_output=True, text=True, check=True).stdout.strip()
    git("init", "-q")
    (tmp_path / "a.py").write_text("x = 1\n")
    git("add", "a.py")
    git("commit", "-qm", "c1")
    return git


def _model_only_fake(report, real_run, on_model=None):
    """Fake the MODEL call only; git commands run for real."""
    def fake(cmd, **kw):
        if isinstance(cmd, str) or kw.get("shell") or (cmd and cmd[0] == "git"):
            return real_run(cmd, **kw)
        if on_model:
            on_model()
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text("## FINDINGS (machine-readable)\n[]", encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, "ok", "")
    return fake


def test_a_row_records_the_reviewed_tree(tmp_path, monkeypatch):
    git = _git_repo(tmp_path)
    report = tmp_path / "out" / "r.md"
    monkeypatch.setattr(cv.subprocess, "run", _model_only_fake(report, subprocess.run))
    cv.run(tmp_path, "t", ["a.py"], "", report, None, False)
    assert gate.read_ledger(tmp_path)[-1]["tree"] == git("rev-parse", "HEAD^{tree}")


def test_a_dirty_checkout_records_the_tree_of_what_was_on_disk(tmp_path, monkeypatch):
    """The reviewer read the working tree, not HEAD. Recording HEAD^{tree} here would
    let a review of uncommitted content clear a push of different committed content."""
    git = _git_repo(tmp_path)
    (tmp_path / "a.py").write_text("x = 2\n")
    report = tmp_path / "out" / "r.md"
    monkeypatch.setattr(cv.subprocess, "run", _model_only_fake(report, subprocess.run))
    cv.run(tmp_path, "t", ["a.py"], "", report, None, False)
    tree = gate.read_ledger(tmp_path)[-1]["tree"]
    assert tree and tree != git("rev-parse", "HEAD^{tree}")
    git("commit", "-qam", "commit exactly what was reviewed")
    assert tree == git("rev-parse", "HEAD^{tree}")


def test_a_tree_that_changes_during_the_review_is_recorded_as_null(tmp_path, monkeypatch):
    git = _git_repo(tmp_path)
    report = tmp_path / "out" / "r.md"

    def edit():
        (tmp_path / "a.py").write_text("edited mid-review\n")
    monkeypatch.setattr(cv.subprocess, "run",
                        _model_only_fake(report, subprocess.run, on_model=edit))
    cv.run(tmp_path, "t", ["a.py"], "", report, None, False)
    row = gate.read_ledger(tmp_path)[-1]
    assert "tree" in row and row["tree"] is None


def test_outside_a_git_repo_the_tree_is_null_not_absent(tmp_path, monkeypatch):
    """A row with no `tree` key is legacy and keeps the time rule. A new row that could
    not read its tree must carry `tree: null`, which covers nothing."""
    report = tmp_path / "out" / "r.md"
    monkeypatch.setattr(cv.subprocess, "run", _model_only_fake(report, subprocess.run))
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    cv.run(tmp_path, "t", ["a.py"], "", report, None, False)
    row = gate.read_ledger(tmp_path)[-1]
    assert "tree" in row and row["tree"] is None


def test_a_failed_stash_create_records_no_tree_not_heads(tmp_path, monkeypatch):
    """`git stash create` failing means the on-disk tree is unknown. Falling back to
    HEAD^{tree} would record a tree the reviewer may not have seen (a dirty checkout)."""
    _git_repo(tmp_path)
    real = subprocess.run

    def fake(cmd, **kw):
        if isinstance(cmd, list) and cmd[:3] == ["git", "stash", "create"]:
            return subprocess.CompletedProcess(cmd, 1, "", "boom")
        return real(cmd, **kw)
    monkeypatch.setattr(cv.subprocess, "run", fake)
    assert cv.reviewed_tree(tmp_path) is None


def test_a_mirrored_row_keeps_the_tree_and_clears_the_gate_from_main(main_and_worktree,
                                                                     monkeypatch):
    """findings-durable x tree key: main's mirror copies the whole row, `tree` included.
    Tree ids are shared by every worktree of one repo, so the gate run FROM MAIN clears a
    push of the reviewed tree and blocks a push of a different one."""
    main, wt = main_and_worktree
    report = wt / "output" / "analysis" / "111626-codex-tree-mirror.md"
    assert _review(monkeypatch, wt, report)["mirrored"] is True
    monkeypatch.setattr(cv.subprocess, "run", _REAL_RUN)
    reviewed = _REAL_RUN(["git", "-C", str(wt), "rev-parse", "HEAD^{tree}"],
                         capture_output=True, text=True, check=True).stdout.strip()
    [row] = gate.read_ledger(main)
    assert row["tree"] == reviewed == gate.read_ledger(wt)[0]["tree"]

    def tip():
        return _REAL_RUN(["git", "-C", str(wt), "rev-parse", "HEAD"],
                         capture_output=True, text=True, check=True).stdout.strip()
    push = [("tools/x.py", 200, 40)]
    _git(wt, "-c", "user.email=t@example.com", "-c", "user.name=t",
         "commit", "-q", "--allow-empty", "-m", "same tree, newer commit")
    assert gate.check(main, push, since=4102444800.0, tip=tip()).blocked is False
    (wt / "tools" / "x.py").write_text("x = 2\n", encoding="utf-8")
    _git(wt, "-c", "user.email=t@example.com", "-c", "user.name=t",
         "commit", "-qam", "different tree")
    assert gate.check(main, push, since=0, tip=tip()).blocked is True


# --- no key for a reviewer: skipped, said so, never a clean review (S1 item 3, 2026-11-29) ---
# A second user may have no Codex or Grok CLI at all. The run prints "skipped: no key for
# <provider>", writes no ledger row, and exits SKIPPED_RC, so a skill step can say so and
# continue instead of stopping on a traceback.

def test_a_missing_reviewer_is_skipped_by_name_with_no_row(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cv.shutil, "which", lambda n: None)
    monkeypatch.setattr(cv, "EXTRA_BIN_DIRS", ())
    rc = cv.main(["--target", "t", "--model", "grok", "--repo-root", str(tmp_path)])
    out = capsys.readouterr().out
    assert rc == cv.SKIPPED_RC and rc not in (0, 1, 3, 4, 5)
    assert out.startswith("skipped: no key for xai (grok)")
    assert "not a clean review" in out
    assert not list(tmp_path.rglob("*.jsonl"))


def test_print_only_is_not_skipped_for_a_missing_reviewer(monkeypatch, capsys):
    monkeypatch.setattr(cv.shutil, "which", lambda n: None)
    monkeypatch.setattr(cv, "EXTRA_BIN_DIRS", ())
    assert cv.main(["--target", "t", "--model", "codex", "--print-only"]) == 0
    # The printed prompt carries the recent git log, which may say "skipped"; the skip line
    # itself is what must be absent.
    assert not capsys.readouterr().out.startswith("skipped: no key for")


def test_the_verify_skill_says_how_to_handle_a_skipped_reviewer():
    skill = (REPO_ROOT / ".claude/skills/verify/SKILL.md").read_text(encoding="utf-8")
    assert "skipped: no key for" in skill and f"exits {cv.SKIPPED_RC}" in skill



def test_missing_reviewer_is_empty_text_when_the_cli_resolves(monkeypatch):
    # mutation survivor (S1 7161c0a6): the found case returns '' exactly
    monkeypatch.setattr(cv.shutil, "which", lambda n: "/usr/bin/" + n)
    assert cv.missing_reviewer("grok") == ""


# --- BRANCH KEY (ready-by-morning design C2, 2026-12-04, Codex r2 F1 / Grok r2 F3) ----------
# land_branch counts review rounds per branch as distinct `tree` values among rows that carry
# that branch. The row records the branch the run's cwd had checked out; a detached HEAD or
# an unreadable one records None (counted for no branch), never a guessed name.

def _on_branch(git, tmp_path):
    git("checkout", "-qb", "feat-x")


def _detached(git, tmp_path):
    git("checkout", "-q", "--detach")


def _no_repo(git, tmp_path):
    _shutil.rmtree(tmp_path / ".git")


@pytest.mark.parametrize("setup,expected", [
    (_on_branch, "feat-x"),        # a named branch: its name
    (None, "master-or-main"),      # the default branch after init: whatever git named it
    (_detached, None),             # detached HEAD: `--abbrev-ref` prints "HEAD", not a branch
    (_no_repo, None),              # not a git repo: rev-parse fails
])
def test_a_row_records_the_branch_of_the_runs_cwd(tmp_path, monkeypatch, setup, expected):
    git = _git_repo(tmp_path)
    if setup:
        setup(git, tmp_path)
    if expected == "master-or-main":
        expected = git("symbolic-ref", "--short", "HEAD")
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    report = tmp_path / "out" / "r.md"
    monkeypatch.setattr(cv.subprocess, "run", _model_only_fake(report, subprocess.run))
    cv.run(tmp_path, "t", ["a.py"], "", report, None, False)
    row = gate.read_ledger(tmp_path)[-1]
    assert "branch" in row and row["branch"] == expected


@pytest.mark.parametrize("rc,out", [
    (1, "feat-x\n"),         # git failed: what it printed is not trusted
    (0, ""),                 # nothing printed
    (0, "HEAD\n"),           # detached
    (0, "a b\n"),            # not a single ref name
])
def test_an_unreadable_branch_is_null_not_guessed(tmp_path, monkeypatch, rc, out):
    real = subprocess.run

    def fake(cmd, **kw):
        if isinstance(cmd, list) and cmd[:3] == ["git", "rev-parse", "--abbrev-ref"]:
            return subprocess.CompletedProcess(cmd, rc, out, "")
        return real(cmd, **kw)
    monkeypatch.setattr(cv.subprocess, "run", fake)
    assert cv.reviewed_branch(tmp_path) is None


def test_reviewed_branch_asks_git_in_the_runs_cwd(tmp_path, monkeypatch):
    seen = {}

    def fake(cmd, **kw):
        seen.update(cmd=cmd, cwd=kw.get("cwd"))
        return subprocess.CompletedProcess(cmd, 0, "feat-x\n", "")
    monkeypatch.setattr(cv.subprocess, "run", fake)
    assert cv.reviewed_branch(tmp_path) == "feat-x"
    assert seen == {"cmd": ["git", "rev-parse", "--abbrev-ref", "HEAD"], "cwd": str(tmp_path)}


def test_reviewed_branch_survives_a_git_that_cannot_start(tmp_path, monkeypatch):
    def boom(cmd, **kw):
        raise OSError("no git")
    monkeypatch.setattr(cv.subprocess, "run", boom)
    assert cv.reviewed_branch(tmp_path) is None


def test_the_branch_key_adds_to_the_row_and_drops_nothing(tmp_path, monkeypatch):
    _git_repo(tmp_path)
    report = tmp_path / "out" / "r.md"
    monkeypatch.setattr(cv.subprocess, "run", _model_only_fake(report, subprocess.run))
    cv.run(tmp_path, "t", ["a.py"], "", report, None, False)
    row = gate.read_ledger(tmp_path)[-1]
    assert set(row) == {"recorded", "target", "report", "paths", "findings", "waived", "model",
                        "family", "images", "rc", "report_written", "report_fresh", "verified",
                        "tree", "branch", "head"}


def test_a_mirrored_row_keeps_the_worktrees_branch(main_and_worktree, monkeypatch):
    main, wt = main_and_worktree
    report = wt / "output" / "analysis" / "120426-codex-branch-mirror.md"
    assert _review(monkeypatch, wt, report)["mirrored"] is True
    [row] = gate.read_ledger(main)
    assert row["branch"] == "feature" == gate.read_ledger(wt)[0]["branch"]


# mutation survivor (ready-c2-1204, whole-file scope): gather_diff's fallbacks return the
# empty STRING, not None. build_prompt only tests truthiness today, but the function's contract
# is `-> str`, and a None would break any caller that concatenates it.
def _git_cannot_start(cmd, **kw):
    raise OSError("no git")


@pytest.mark.parametrize("paths,run", [
    ([], None),                          # no paths: nothing to diff
    (["a.py"], _git_cannot_start),       # git could not be launched
])
def test_gather_diff_fallbacks_are_the_empty_string(tmp_path, monkeypatch, paths, run):
    if run:
        monkeypatch.setattr(cv, "diff_base", lambda root: "HEAD")
        monkeypatch.setattr(cv.subprocess, "run", run)
    got = cv.gather_diff(tmp_path, paths)
    assert got == "" and isinstance(got, str)


# ---------------------------------------------------------------- brief rounds and the sweep
# Swarm 122226 S4. The counts are review_rounds' (test_review_rounds.py); this is dispatch.
BRIEF = "# Swarm run 010126\n\nSection text, version {}.\n"


def _branch_repo(tmp_path):
    """A repo on branch feat-x, one commit ahead of main, with a clean tree."""
    git = _git_repo(tmp_path)
    git("branch", "-M", "main")
    git("checkout", "-q", "-b", "feat-x")
    (tmp_path / ".gitignore").write_text("output/\ntools/.cross-model-ledger*\n")
    git("add", ".gitignore")
    git("commit", "-qm", "work")
    return git


@pytest.fixture
def sends(monkeypatch):
    """Everything before dispatch that is not under test passes; run() is recorded."""
    sent = []
    # The audit refusal has its own table (test_codex_verify_audit_and_claims.py).
    monkeypatch.setattr(cv, "refuse_without_audit", lambda root, paths, tree: "")
    monkeypatch.setattr(cv, "run", lambda *a, **k: sent.append(k) or {"status": "ok"})
    monkeypatch.setattr(cv, "missing_reviewer", lambda model: "")
    monkeypatch.setattr(cv, "refuse_under_active_mutation", lambda root, paths: "")
    monkeypatch.setattr(cv, "refuse_unknown_paths", lambda root, paths: "")
    return sent


def _brief_target(root, version, name="swarm-010126/brief.md"):
    f = root / "output" / name
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(BRIEF.format(version))
    return f"Plan review. ===BRIEF START==={f.read_text()}===BRIEF END==="


def _dispatch(root, target, *more):
    return cv.main(["--target", target, "--repo-root", str(root), "--model", "codex", *more])


def _write_rows(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))


def test_a_4th_round_of_one_brief_path_is_refused_from_the_main_checkout(tmp_path, sends, capsys):
    git = _branch_repo(tmp_path)
    git("checkout", "-q", "main")
    rows = []
    for v in range(3):
        for _model in ("codex", "grok"):              # two models on one text are one round
            assert _dispatch(tmp_path, _brief_target(tmp_path, v)) == 0
            rows.append({"tree": "%040x" % 1, "branch": "main", "paths": [],
                         "brief": sends[-1]["brief"]})
        _write_rows(gate.ledger_path(tmp_path), rows)
    assert {tuple(r["brief"]["paths"]) for r in rows} == {("output/swarm-010126/brief.md",)}
    assert len({r["brief"]["sha"] for r in rows}) == 3
    before = len(sends)
    assert _dispatch(tmp_path, _brief_target(tmp_path, 3)) == cv.ROUND_CAP_RC
    assert len(sends) == before
    err = capsys.readouterr().err
    assert "Brief output/swarm-010126/brief.md at " in err and "nothing sent" in err
    assert _dispatch(tmp_path, _brief_target(tmp_path, 9, "swarm-010226/brief.md")) == 0


def test_an_overnight_runs_brief_is_found(tmp_path, sends):
    _branch_repo(tmp_path)("checkout", "-q", "main")
    assert _dispatch(tmp_path, _brief_target(tmp_path, 1, "overnight-010126/brief.md")) == 0
    assert sends[-1]["brief"]["paths"] == ["output/overnight-010126/brief.md"]


@pytest.mark.parametrize("target,rc", [
    ("===BRIEF START===text no file holds===BRIEF END===", "refused"),
    ("text no file holds, with no frame", 0),
    ("===FRAME START===text no file holds===FRAME END===", 0),
    ("only ===BRIEF START=== and no end marker", 0),
], ids=["brief frame", "plain inline", "frame-mode markers", "one marker"])
def test_only_a_framed_brief_must_match_a_file(tmp_path, sends, capsys, target, rc):
    git = _branch_repo(tmp_path)
    git("checkout", "-q", "main")
    _brief_target(tmp_path, 1)
    want = cv.ROUND_CAP_RC if rc == "refused" else 0
    assert _dispatch(tmp_path, target) == want
    assert len(sends) == (0 if want else 1)
    if want:
        assert "equals no file under" in capsys.readouterr().err
    else:
        assert sends[0]["brief"] is None


def test_a_brief_reviewed_from_a_branch_needs_no_sweep(tmp_path, sends):
    _branch_repo(tmp_path)
    assert _dispatch(tmp_path, _brief_target(tmp_path, 1)) == 0
    assert _dispatch(tmp_path, _brief_target(tmp_path, 1), "--paths", "a.py") == cv.ROUND_CAP_RC


def test_the_row_records_the_brief(tmp_path, monkeypatch):
    _git_repo(tmp_path)
    report = tmp_path / "out" / "r.md"
    monkeypatch.setattr(cv.subprocess, "run", _model_only_fake(report, subprocess.run))
    key = {"paths": ["output/swarm-010126/brief.md"], "sha": "a" * 64}
    cv.run(tmp_path, "t", [], "", report, None, False, brief=key)
    assert gate.read_ledger(tmp_path)[-1]["brief"] == key
    cv.run(tmp_path, "t", ["a.py"], "", report, None, False)
    assert "brief" not in gate.read_ledger(tmp_path)[-1]


def _sweep_row(root, **extra):
    return {"tree": cv.reviewed_tree(root), "passed": True, **extra}


@pytest.mark.parametrize("name,rows,ok", [
    ("no record", lambda r: [], False),
    ("a passing record", lambda r: [_sweep_row(r)], True),
    ("a failed record", lambda r: [_sweep_row(r, passed=False)], False),
    ("a pass that is not true", lambda r: [_sweep_row(r, passed="yes")], False),
    ("a record of another tree", lambda r: [_sweep_row(r, tree="%040x" % 5)], False),
    ("failed, then passed", lambda r: [_sweep_row(r, passed=False), _sweep_row(r)], True),
    ("a list line, then a pass", lambda r: [[1], _sweep_row(r)], True),
])
def test_round_1_needs_a_passing_sweep_of_its_tree(tmp_path, sends, capsys, name, rows, ok):
    _branch_repo(tmp_path)
    _write_rows(cv.sweep_ledger(tmp_path), rows(tmp_path))
    assert _dispatch(tmp_path, "t") == (0 if ok else cv.ROUND_CAP_RC)
    assert len(sends) == int(ok)
    assert (cv.SWEEP_COMMAND in capsys.readouterr().err) is (not ok)


def test_a_malformed_sweep_line_is_skipped(tmp_path, sends):
    _branch_repo(tmp_path)
    p = cv.sweep_ledger(tmp_path)
    p.parent.mkdir(parents=True)
    p.write_text("{not json\n" + json.dumps(_sweep_row(tmp_path)) + "\n")
    assert _dispatch(tmp_path, "t") == 0


def test_round_2_needs_no_sweep_and_a_second_model_on_round_1_does(tmp_path, sends):
    git = _branch_repo(tmp_path)
    first = {"tree": cv.reviewed_tree(tmp_path), "branch": "feat-x",
             "head": cv.reviewed_head(tmp_path), "paths": ["a.py"]}
    _write_rows(gate.ledger_path(tmp_path), [first])
    assert _dispatch(tmp_path, "t") == cv.ROUND_CAP_RC      # the same tree is still round 1
    (tmp_path / "a.py").write_text("x = 2\n")
    git("commit", "-qam", "fix after round 1")
    assert _dispatch(tmp_path, "t") == 0


def test_no_sweep_is_asked_for_on_main_or_for_print_only(tmp_path, sends):
    git = _branch_repo(tmp_path)
    assert _dispatch(tmp_path, "t", "--print-only") == 0
    git("checkout", "-q", "main")
    assert _dispatch(tmp_path, "t") == 0


def test_the_round_count_never_reads_the_sweep_ledger(tmp_path, sends):
    """Org ruling 2026-12-22: the sweep row lives in its own file so no reader of the review
    ledger changes. Four swept trees are no rounds."""
    _branch_repo(tmp_path)
    rows = [_sweep_row(tmp_path, tree="%040x" % (i + 2), branch="feat-x") for i in range(4)]
    _write_rows(cv.sweep_ledger(tmp_path), rows + [_sweep_row(tmp_path)])
    assert _dispatch(tmp_path, "t") == 0
    assert cv.sweep_ledger(tmp_path) != gate.ledger_path(tmp_path)
    for tool in ("review_rounds.py", "land_branch.py"):
        text = (REPO_ROOT / "tools" / tool).read_text(encoding="utf-8")
        assert "SWEEP_LEDGER" not in text and cv.SWEEP_LEDGER not in text


@pytest.fixture
def sweeping(tmp_path, monkeypatch):
    """--sweep on a small repo: pytest really runs, the landing preview is a stub script."""
    git = _branch_repo(tmp_path)
    tests, tools = tmp_path / "tests" / "scripts", tmp_path / "tools"
    tests.mkdir(parents=True)
    tools.mkdir()
    (tools / "land_branch.py").write_text("print('{\"all_ready\": false}')\nraise SystemExit(1)\n")
    (tools / "widget.py").write_text("X = 1\n")
    (tests / "test_changed.py").write_text("def test_a():\n    pass\n")
    git("add", ".")
    git("commit", "-qm", "tools and a test")
    return tmp_path, git


def _sweep(root):
    return cv.main(["--sweep", "--repo-root", str(root)])


def test_a_passing_sweep_writes_the_row_dispatch_reads(sweeping, sends):
    root, _git_ = sweeping
    assert _dispatch(root, "t") == cv.ROUND_CAP_RC
    assert _sweep(root) == 0
    [row] = [json.loads(x) for x in cv.sweep_ledger(root).read_text().splitlines()]
    assert row["passed"] is True and row["tree"] == cv.reviewed_tree(root)
    assert (row["branch"], row["head"]) == ("feat-x", cv.reviewed_head(root))
    assert row["tests"] == ["tests/scripts/test_changed.py"]
    assert row["pytest"]["counts"]["passed"] == 1
    assert row["preview"] == {"ran": True, "rc": 1, "result": {"all_ready": False}}
    assert _dispatch(root, "t") == 0


@pytest.mark.parametrize("path,text", [
    ("tests/scripts/test_changed.py", "def test_a():\n    assert False\n"),
    ("tests/scripts/test_changed.py", "X = 1\n"),
    ("tests/scripts/test_changed.py", "import pytest\npytestmark = pytest.mark.skip\n"
                                      "def test_a():\n    pass\n"),
    ("tools/land_branch.py", "raise SystemExit('no json')\n"),
], ids=["a failing test", "zero collected", "all skipped", "the preview did not run"])
def test_a_sweep_that_checked_nothing_or_failed_does_not_pass(sweeping, sends, path, text):
    root, git = sweeping
    (root / path).write_text(text)
    git("commit", "-qam", "break it")
    assert _sweep(root) == 1
    assert json.loads(cv.sweep_ledger(root).read_text())["passed"] is False
    assert _dispatch(root, "t") == cv.ROUND_CAP_RC


WIDE = "# git ls-files\n"       # makes a test file repo-wide
OK, BAD = "def test_a():\n    pass\n", "def test_a():\n    assert False\n"
EMPTY = "X = 1\n"
SKIPPED = "import pytest\npytest.skip('no', allow_module_level=True)\n"


@pytest.mark.parametrize("files,timed,missing", [
    ({"test_w1.py": EMPTY}, (), ["test_w1.py"]),                          # a process of its own
    ({"test_w1.py": EMPTY, "test_w2.py": OK, "test_w3.py": OK}, (), ["test_w1.py"]),
    ({"test_w1.py": EMPTY}, ("test_w1.py",), ["test_w1.py"]),             # alone in the quick group
    ({"test_w1.py": SKIPPED}, (), []),
    ({"test_w1.py": SKIPPED, "test_w2.py": OK, "test_w3.py": OK}, (), []),
], ids=["empty alone", "empty beside others", "empty in the quick group", "skipped alone",
        "skipped beside others"])
def test_a_listed_file_without_a_result_fails_the_sweep(sweeping, files, timed, missing):
    root, git = sweeping
    _commit_tests(root, git, {k: WIDE + v for k, v in files.items()})
    if timed:
        _timed(root, {_t(k): 1 for k in timed})
    assert _sweep(root) == (1 if missing else 0)
    row = json.loads(cv.sweep_ledger(root).read_text().splitlines()[-1])
    assert row["pytest"]["counts"]["passed"] >= 1 and row["pytest"]["rc"] == 0
    assert row["pytest"]["not_run"] == [_t(k) for k in missing]
    assert row["passed"] is (not missing)


def test_a_run_that_ends_itself_with_exit_code_0_does_not_pass(sweeping):
    root, git = sweeping
    _commit_tests(root, git, {
        "test_w0.py": WIDE + "import pytest\ndef test_a():\n    pytest.exit('x', returncode=0)\n",
        **{f"test_w{i}.py": WIDE + OK for i in range(1, 9)}})
    assert _sweep(root) == 1
    row = json.loads(cv.sweep_ledger(root).read_text().splitlines()[-1])
    assert row["pytest"]["rc"] == 0 and row["pytest"]["counts"]["passed"] >= 1
    assert len(row["pytest"]["not_run"]) > 1                # the files after it in its process


@pytest.mark.parametrize("text", [
    "import nothing_of_this_name\n", BAD, "class TestIt:\n    def test_a(self):\n        assert False\n",
], ids=["broken at import", "a function", "in a class"])
def test_a_file_with_a_failure_has_a_result_and_no_time(sweeping, text):
    root, git = sweeping
    _commit_tests(root, git, {"test_w1.py": WIDE + text})
    got = cv._sweep_pytest(root, [_t("test_w1.py")])
    assert got["rc"] != 0 and got["seconds"] == {} and got["not_run"] == []


def test_a_preview_that_did_not_run_records_why(sweeping):
    root, git = sweeping
    (root / "tools" / "land_branch.py").write_text("raise SystemExit('no json')\n")
    git("commit", "-qam", "break the preview")
    assert _sweep(root) == 1
    row = json.loads(cv.sweep_ledger(root).read_text())
    assert row["preview"] == {"ran": False, "rc": 1, "error": "no json\n"}


def test_a_review_that_may_go_gets_the_empty_string(tmp_path):
    """Both refusal functions return text; a caller that prints or joins it must not get None."""
    git = _branch_repo(tmp_path)
    head, tree = cv.reviewed_head(tmp_path), cv.reviewed_tree(tmp_path)
    assert "needs a passing sweep" in cv.refuse_without_sweep(tmp_path, head, tree)
    brief = {"paths": ["output/swarm-010126/brief.md"], "sha": "a" * 64}
    assert cv.refuse_past_round_cap(tmp_path, [], brief) == ""        # a brief needs no sweep
    _write_rows(cv.sweep_ledger(tmp_path), [_sweep_row(tmp_path)])
    assert cv.refuse_without_sweep(tmp_path, head, tree) == ""
    git("checkout", "-q", "main")
    cv.sweep_ledger(tmp_path).unlink()
    assert cv.refuse_without_sweep(tmp_path, cv.reviewed_head(tmp_path), tree) == ""


def test_a_tree_that_moves_during_the_sweep_is_not_passed(sweeping):
    root, git = sweeping
    (root / "tools" / "land_branch.py").write_text(
        "import pathlib\npathlib.Path('a.py').write_text('moved')\nprint('{}')\n")
    git("commit", "-qam", "a preview that edits")
    assert _sweep(root) == 1
    row = json.loads(cv.sweep_ledger(root).read_text())
    assert row["tree"] is None and row["passed"] is False


@pytest.mark.parametrize("spoil", ["dirty", "untracked", "detached"])
def test_the_sweep_needs_a_committed_named_branch(sweeping, capsys, spoil):
    root, git = sweeping
    if spoil == "dirty":
        (root / "a.py").write_text("x = 3\n")
    if spoil == "untracked":
        (root / "new.py").write_text("x = 3\n")
    if spoil == "detached":
        git("checkout", "-q", "--detach")
    assert _sweep(root) == cv.SWEEP_RC
    assert "nothing run" in capsys.readouterr().err
    assert not cv.sweep_ledger(root).exists()


SWEPT = [
    # (file name, text, swept) in a repo whose branch changed tools/widget.py
    ("test_lists_tracked.py", 'run(["git", "ls-files"])', True),
    ("test_uses_helper.py", "from _repo_tools import repo_tool_files", True),
    ("test_globs_tools.py", 'sorted(tools_dir.glob("*.py"))', True),
    ("test_globs_skills.py", 'SKILLS.rglob("*/SKILL.md")', True),
    ("test_globs_its_tmp.py", 'tmp_path.glob("*.py")', False),
    ("test_globs_notes.py", 'inbox.glob("*.md")', False),
    ("test_x_single_source.py", "open(A); open(B)", True),
    ("test_imports_it.py", "import widget as w", True),
    ("test_imports_from_it.py", "from tools.widget import X", True),
    ("test_imports_it_from_tools.py", "from tools import widget", True),
    ("test_runs_it.py", 'run(["python3", "tools/widget.py"])', True),
    ("test_names_a_longer_module.py", "import widget_two", False),
    ("test_says_the_word.py", "# a widget is a thing", False),
]


def test_the_sweep_runs_every_test_once_over_its_shards(sweeping):
    root, _git_ = sweeping
    d = root / "tests" / "scripts"
    names = []
    for i in range(7):
        (d / f"test_s{i}.py").write_text("#" * (i * 50) + "\ndef test_a():\n    pass\n")
        names.append(f"tests/scripts/test_s{i}.py")
    shards = cv.sweep_shards(root, names, 3)
    assert sorted(t for s in shards for t in s) == names
    assert all(s == sorted(s) for s in shards)      # the suite's order, inside each process
    sizes = [sum((root / t).stat().st_size for t in s) for s in shards]
    assert len(shards) == 3 and max(sizes) - min(sizes) <= 300
    assert len(cv.sweep_shards(root, names[:2], 3)) == 2
    got = cv._sweep_pytest(root, names)
    assert got["rc"] == 0 and got["counts"]["passed"] == 7 and got["failing"] == []


@pytest.mark.parametrize("bad", ["test_s0.py", "test_s1.py", "test_s2.py"])
def test_one_failing_shard_fails_the_sweep(sweeping, bad):
    root, _git_ = sweeping
    d = root / "tests" / "scripts"
    names = [f"test_s{i}.py" for i in range(3)]
    for n in names:
        (d / n).write_text(f"{WIDE}def test_a():\n    assert {n != bad}\n")
    _timed(root, {f"tests/scripts/{n}": 1 for n in names})      # the quick group runs to its end
    got = cv._sweep_pytest(root, [f"tests/scripts/{n}" for n in names])
    assert got["rc"] == 1 and got["counts"]["failed"] == 1 and got["counts"]["passed"] == 2
    assert len(got["failing"]) == 1 and bad[:-3] in got["failing"][0]


def test_a_sweep_past_its_time_limit_has_no_pass(sweeping, monkeypatch):
    root, _git_ = sweeping
    t = root / "tests" / "scripts" / "test_slow.py"
    t.write_text("import time\ndef test_a():\n    time.sleep(60)\n")
    monkeypatch.setattr(cv, "SWEEP_TIMEOUT", 1)
    started, popen = [], cv.subprocess.Popen

    def spy(*a, **k):
        started.append(popen(*a, **k))
        return started[-1]
    monkeypatch.setattr(cv.subprocess, "Popen", spy)
    got = cv._sweep_pytest(root, ["tests/scripts/test_slow.py"])
    # returncode, not poll(): the sweep itself must have ended the process and reaped it.
    ended = [p.returncode for p in started]
    for p in started:
        p.kill()
        p.wait()
    assert ended and None not in ended
    assert got["rc"] is None and got["counts"] is None
    assert cv.sweep_passed({"pytest": got, "preview": {"ran": True}}) is False


GOOD = {"passed": 2, "failed": 0, "errors": 0}


@pytest.mark.parametrize("rc,counts,ran,not_run,passed", [
    (0, GOOD, True, [], True),
    (2, GOOD, True, [], False),
    (None, GOOD, True, [], False),
    (0, {**GOOD, "passed": 0}, True, [], False),
    (0, {**GOOD, "failed": 1}, True, [], False),
    (0, {**GOOD, "errors": 1}, True, [], False),
    (0, None, True, [], False),
    (0, GOOD, False, [], False),
    (0, GOOD, True, ["tests/test_x.py"], False),
    (0, GOOD, True, None, False),
])
def test_each_part_of_a_sweep_can_fail_it_alone(rc, counts, ran, not_run, passed):
    row = {"pytest": {"rc": rc, "counts": counts, "not_run": not_run}, "preview": {"ran": ran}}
    assert cv.sweep_passed(row) is passed


def test_a_test_run_never_writes_the_real_sweep_ledger(sweeping, monkeypatch):
    root, _git_ = sweeping
    monkeypatch.setattr(cv, "_real_ledger_roots", lambda: {root.resolve()})
    monkeypatch.setattr(cv, "_sweep_pytest", lambda *a: {"rc": 0, "counts": {"passed": 1}})
    monkeypatch.setattr(cv, "_sweep_preview", lambda *a: {"ran": True})
    with pytest.raises(SystemExit, match="real sweep ledger"):
        _sweep(root)
    assert not cv.sweep_ledger(root).exists()


IMPORTED = {     # tests/ files on main; each row below changes one of them on the branch
    "scripts/test_base.py": "def env(): pass",
    "scripts/test_from.py": "from test_base import env",
    "scripts/test_plain.py": "import test_base",
    "scripts/test_two_steps.py": "from test_from import env",
    "scripts/test_basement.py": "def other(): pass",
    "scripts/test_longer_name.py": "from test_basement import other",
    "scripts/test_only_says_it.py": "# see test_base",
    "scripts/clock.py": "def freeze(): pass",
    "scripts/test_frozen.py": "from clock import freeze",
    "scripts/wrap.py": "import clock",
    "scripts/test_by_helper.py": "from wrap import clock",
    "scripts/conftest.py": "import pytest",
    "other/test_elsewhere.py": "def test_a(): pass",
    "other/conftest.py": "from shared import x",
    "scripts/shared.py": "x = 1",
}


@pytest.mark.parametrize("changed,selected", [
    ("scripts/test_base.py", {"test_base.py", "test_from.py", "test_plain.py", "test_two_steps.py"}),
    ("scripts/test_basement.py", {"test_basement.py", "test_longer_name.py"}),
    ("scripts/clock.py", {"test_frozen.py", "test_by_helper.py"}),
    ("scripts/shared.py", {"test_elsewhere.py"}),            # through other/conftest.py
    ("other/conftest.py", {"test_elsewhere.py"}),
    ("scripts/conftest.py", {Path(f).name for f in IMPORTED if f.startswith("scripts/test_")}),
], ids=lambda v: v if isinstance(v, str) else "")
@pytest.mark.parametrize("how", ["edited", "deleted"])
def test_a_changed_test_module_selects_the_files_that_import_it(tmp_path, changed, selected, how):
    """Two files that import from edited test files broke, and only the full suite saw it."""
    git = _branch_repo(tmp_path)
    git("checkout", "-q", "main")
    for name, text in IMPORTED.items():
        f = tmp_path / "tests" / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text + "\n")
    git("add", ".")
    git("commit", "-qm", "tests on main")
    git("checkout", "-q", "-b", "edit")
    f = tmp_path / "tests" / changed
    if how == "deleted":
        f.unlink()
        selected = selected - {f.name}
    else:
        f.write_text(f.read_text() + "# edited\n")
    git("add", ".")
    git("commit", "-qm", "the change")
    assert {Path(t).name for t in cv.sweep_tests(tmp_path)} == selected


def test_a_sweep_that_cannot_compare_with_main_stops(sweeping):
    root, git = sweeping
    git("branch", "-q", "-D", "main")
    with pytest.raises(SystemExit, match="cannot list the branch's changes"):
        cv.sweep_tests(root)


def test_a_sweep_prints_its_row_with_the_number_of_test_files(sweeping, capsys):
    root, _git_ = sweeping
    assert _sweep(root) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["passed"] is True and out["tests"] == 1


def test_which_tests_a_sweep_runs(sweeping):
    root, git = sweeping
    git("checkout", "-q", "main")
    d = root / "tests" / "scripts"
    d.mkdir(parents=True, exist_ok=True)
    for name, text, _ in SWEPT:                 # on main, so none counts as changed
        (d / name).write_text(text + "\n")
    git("add", ".")
    git("commit", "-qm", "tests on main")
    git("checkout", "-q", "feat-x")
    git("merge", "-q", "--no-edit", "main")
    got = {Path(t).name for t in cv.sweep_tests(root)}
    assert got == {n for n, _, swept in SWEPT if swept} | {"test_changed.py"}


@pytest.mark.parametrize("name", ["test_tools_announce_reach.py", "test_tools_documented.py"])
def test_the_sweep_finds_the_tests_that_were_found_late(sweeping, name):
    """test_tools_announce_reach.py failed only in the full suite after two rounds. The real file
    goes in under a neutral name, on main, so only its text can select it."""
    root, git = sweeping
    git("checkout", "-q", "main")
    d = root / "tests" / "scripts"
    d.mkdir(parents=True, exist_ok=True)
    (d / "test_neutral.py").write_text((REPO_ROOT / "tests/scripts" / name).read_text("utf-8"))
    git("add", ".")
    git("commit", "-qm", "a test on main")
    git("checkout", "-q", "feat-x")
    git("merge", "-q", "--no-edit", "main")
    assert "tests/scripts/test_neutral.py" in cv.sweep_tests(root)


def test_target_is_still_required_without_sweep(capsys):
    with pytest.raises(SystemExit) as e:
        cv.main(["--model", "codex"])
    assert e.value.code == 2 and "--target" in capsys.readouterr().err


# ---------------------------------------------------------------- the sweep stops early (S2, 1226)
def _timed(root, seconds, **extra):
    _write_rows(cv.sweep_ledger(root), [{"tree": "%040x" % 7, "passed": False,
                                         "seconds": seconds, **extra}])


def _commit_tests(root, git, files):
    for name, text in files.items():
        (root / "tests" / "scripts" / name).write_text(text)
    git("add", ".")
    git("commit", "-qm", "test files")


def _t(name):
    return f"tests/scripts/{name}"


SLEEPS = "import time\ndef test_a():\n    time.sleep(20)\n"


@pytest.mark.parametrize("name,seconds,quick", [
    ("no times at all: nothing is quick", {}, ""),
    ("a file without a time is slow", {"a": 1, "b": 2}, "ab"),
    ("20 seconds is quick, more is not", {"a": 20, "b": 20.1, "c": 1, "d": 1}, "acd"),
    ("a selected file is never quick", {"a": 1, "z": 1}, "a"),
])
def test_which_files_are_quick(tmp_path, name, seconds, quick):
    d = tmp_path / "tests" / "scripts"
    d.mkdir(parents=True)
    for c in "abcd":
        (d / f"test_{c}.py").write_text(WIDE)
    (d / "test_z.py").write_text("")
    tests = [_t(f"test_{c}.py") for c in "zdcba"]
    got = cv.sweep_groups(tmp_path, tests, {_t(f"test_{c}.py"): s for c, s in seconds.items()})
    assert got[0] == [_t(f"test_{c}.py") for c in "dcba" if c in quick]
    assert got[1] == [_t(f"test_{c}.py") for c in "dcba" if c not in quick] + [_t("test_z.py")]


def test_the_quick_group_is_capped_by_its_total(tmp_path):
    """71 files of just under 20 seconds each over 2 processes would run for 12 minutes."""
    d = tmp_path / "tests" / "scripts"
    d.mkdir(parents=True)
    tests = [_t(f"test_{i:02}.py") for i in range(71)]
    for t in tests:
        (tmp_path / t).write_text(WIDE)
    quick, rest = cv.sweep_groups(tmp_path, tests, {t: 19 + i / 100 for i, t in enumerate(tests)})
    assert quick == tests[:25] and rest == tests[25:]        # 25 * ~19.1 s <= 2 * 240 s


def test_shards_are_balanced_by_time_as_soon_as_one_file_has_one(sweeping):
    """A new file has no time yet."""
    root, _git_ = sweeping
    d = root / "tests" / "scripts"
    names = [_t(f"test_s{i}.py") for i in range(3)]
    for i, n in enumerate(names):
        (root / n).write_text("#" * (300 if i == 0 else 1))
    times = dict(zip(names, (1, 5, 9)))
    assert cv.sweep_shards(root, names, 2, times) == [[names[2]], names[:2]]
    del times[names[2]]                                      # counts as 3, the mean of the others
    assert cv.sweep_shards(root, names, 2, times) == [[names[1]], [names[0], names[2]]]
    assert cv.sweep_shards(root, names, 2, {"another.py": 1}) == [[names[0]], names[1:]]  # by size


@pytest.mark.parametrize("row,known", [
    ({"seconds": {"f": 3}}, {"f": 3}), ({}, {}), ({"seconds": None}, {}), ({"seconds": [1]}, {}),
    ({"seconds": {"f": "3"}}, {}), ({"seconds": {"f": True}}, {}), ({"seconds": {"f": -1}}, {}),
])
def test_recorded_times_of_any_shape_are_read(tmp_path, row, known):
    _branch_repo(tmp_path)
    _write_rows(cv.sweep_ledger(tmp_path), [row])
    assert cv.sweep_seconds(tmp_path) == known


def test_the_newest_time_of_each_file_counts(tmp_path):
    _branch_repo(tmp_path)
    _write_rows(cv.sweep_ledger(tmp_path), [{"seconds": {"f": 3, "g": 4}}, {"seconds": {"f": 5}}])
    assert cv.sweep_seconds(tmp_path) == {"f": 5, "g": 4}


def test_a_passing_sweep_records_its_times(sweeping, capsys):
    root, git = sweeping
    _commit_tests(root, git, {
        "test_wide.py": WIDE + "import time\nclass TestIt:\n    def test_a(self):\n"
                               "        time.sleep(0.3)\n"})
    _timed(root, {_t("test_wide.py"): 1})
    assert _sweep(root) == 0
    row = json.loads(cv.sweep_ledger(root).read_text().splitlines()[-1])
    assert set(row["seconds"]) == set(row["tests"])
    assert 0.3 <= row["seconds"][_t("test_wide.py")] < 20
    assert row["seconds"][_t("test_wide.py")] <= row["duration_s"] < 60
    assert row["pytest"]["counts"]["passed"] == 2
    assert (row["pytest"]["stopped"], row["pytest"]["not_run"]) == (None, [])
    err = capsys.readouterr().err
    assert err.index("quick group, 1 of 2") < err.index("rest group, 1 of 2")


def test_a_failure_in_the_quick_group_lets_it_end_and_skips_the_rest(sweeping, capsys):
    root, git = sweeping
    _commit_tests(root, git, {"test_w1.py": WIDE + BAD, "test_w2.py": WIDE + BAD,
                              "test_w3.py": WIDE + OK, "test_changed.py": SLEEPS})
    _timed(root, {_t(f"test_w{i}.py"): 1 for i in (1, 2, 3)})
    assert _sweep(root) == 1
    row = json.loads(cv.sweep_ledger(root).read_text().splitlines()[-1])
    assert sorted(x.split("::")[0][-7:] for x in row["pytest"]["failing"]) == ["test_w1", "test_w2"]
    assert row["pytest"]["counts"]["passed"] == 1
    assert row["pytest"]["stopped"] == "quick"
    assert row["pytest"]["not_run"] == [_t("test_changed.py")]
    assert list(row["seconds"]) == [_t("test_w3.py")]      # a failing file's time may be partial
    assert row["preview"]["ran"] is False and row["passed"] is False
    assert "test_w1::test_a" in capsys.readouterr().err


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@pytest.mark.parametrize("times", [{}, {"test_other_wide.py": 1}], ids=["no times", "some times"])
def test_the_first_failure_in_the_rest_ends_the_other_process_and_its_children(sweeping, times):
    root, git = sweeping
    pid = root / "child.pid"
    _commit_tests(root, git, {
        # waits for the child of the other process, so that there is one to end
        "test_w1.py": WIDE + f"import pathlib, time\ndef test_a():\n    p = pathlib.Path({str(pid)!r})\n"
                             "    while not p.exists() or not p.read_text():\n        time.sleep(0.05)\n"
                             "    assert False\ndef test_b():\n    pass\n",
        "test_w2.py": WIDE + "import pathlib, subprocess\ndef test_a():\n"
                             "    p = subprocess.Popen(['sleep', '60'])\n"
                             f"    pathlib.Path({str(pid)!r}).write_text(str(p.pid))\n    p.wait()\n"
                             + "#" * 600,
        "test_other_wide.py": WIDE + OK})
    if times:
        _timed(root, {_t(k): v for k, v in times.items()})
    got = cv._sweep_pytest(root, [_t("test_w1.py"), _t("test_w2.py")]
                           + [_t(k) for k in times] + [_t("test_changed.py")])
    child = int(pid.read_text())
    deadline = time.monotonic() + 5
    while _alive(child) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not _alive(child)
    assert got["rc"] != 0 and got["stopped"] == "rest"
    assert [x[-15:] for x in got["failing"]] == ["test_w1::test_a"]
    assert got["counts"]["passed"] == len(times)            # test_b and test_w2 are not passes
    assert got["not_run"] == [_t("test_w2.py"), _t("test_changed.py")]
    assert cv.sweep_passed({"pytest": got, "preview": {"ran": True}}) is False


def test_an_ended_process_is_left_alone_and_a_refused_group_kill_ends_the_process(monkeypatch):
    asked = []

    def refused(pid, _sig):
        asked.append(pid)
        raise PermissionError
    monkeypatch.setattr(os, "killpg", refused)
    done = subprocess.Popen(["true"])
    done.wait()
    cv._end_group(done)
    assert asked == []                  # its id can belong to a process of someone else by now
    runs = subprocess.Popen(["sleep", "5"])
    cv._end_group(runs)
    assert asked == [runs.pid] and runs.returncode == -signal.SIGKILL


def test_the_signal_handlers_are_put_back():
    def now():
        return [signal.getsignal(x) for x in (signal.SIGTERM, signal.SIGHUP)]
    before = now()
    with cv._ended_by_signal():
        assert now() != before
    assert now() == before


def test_a_result_is_given_to_its_file(tmp_path):
    """A file skipped or broken at import has one case: no class name, the module as its name."""
    report = tmp_path / "0.xml"
    report.write_text('<testsuites><testsuite>'
                      '<testcase classname="" name="tests.scripts.test_b" time="9"/>'
                      '<testcase classname="other.test_c" name="test_a" time="9"/>'
                      '<testcase classname="tests.scripts.test_a.TestIt" name="test_a" time="1.5"/>'
                      '<testcase classname="tests.scripts.test_a" name="test_b" time="2"/>'
                      '</testsuite></testsuites>')
    assert cv._file_seconds(report, [_t(f"test_{x}.py") for x in "abc"]) == {
        _t("test_a.py"): 3.5, _t("test_b.py"): 9}


def test_a_sweep_that_is_ended_ends_its_pytest(sweeping):
    root, git = sweeping
    pid = root / "pytest.pid"
    _commit_tests(root, git, {"test_changed.py": f"import os, pathlib, time\ndef test_a():\n"
                              f"    pathlib.Path({str(pid)!r}).write_text(str(os.getpid()))\n"
                              "    time.sleep(60)\n"})
    code = (f"import sys; sys.path.insert(0, {str(REPO_ROOT / 'tools')!r}); from pathlib import Path\n"
            f"import codex_verify as cv\ncv._sweep_pytest(Path({str(root)!r}), "
            f"[{_t('test_changed.py')!r}])\n")
    p = subprocess.Popen([sys.executable, "-c", code], cwd=REPO_ROOT, stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 40
        while not (pid.exists() and pid.read_text()) and time.monotonic() < deadline:
            time.sleep(0.05)
        p.terminate()
        assert p.wait(timeout=20) == 128 + 15
        assert not _alive(int(pid.read_text()))
    finally:
        p.kill()
        p.wait()


@pytest.mark.parametrize("record,said", [
    (lambda root, tree: False, "no clean audit record covers it"),
    (lambda root, tree: True, None),
    (lambda root, tree: (_ for _ in ()).throw(OSError("no such disk")), "no such disk"),
], ids=["missing", "clean", "unreadable"])
def test_a_missing_audit_is_printed_before_the_first_test_and_the_sweep_runs(
        sweeping, capsys, monkeypatch, record, said):
    import audit_pii_record as audit
    root, _git_ = sweeping
    monkeypatch.setattr(audit, "has_clean_record", record)
    assert _sweep(root) == 0
    err = capsys.readouterr().err
    assert ("private-text audit" in err) is (said is not None)
    assert "quick group" not in err                         # no file is quick: not announced
    if said:
        assert err.index(said) < err.index("/audit-pii") < err.index("rest group, 1 of 1")


def test_the_prompt_shows_the_changed_tool_before_a_long_test_diff(tmp_path):
    git = _branch_repo(tmp_path)
    for name, lines in (("tests/test_a.py", 900), ("tools/z.py", 3), ("docs/d.md", 3)):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text(f"{name}\n" * lines)
    git("add", ".")
    git("commit", "-qm", "a tool and its tests")
    git("update-ref", "refs/remotes/origin/main", "main")
    got = cv.gather_diff(tmp_path, ["tests/test_a.py", "tools/z.py", "docs/d.md"])
    order = [x.split(" b/")[1] for x in got.splitlines() if x.startswith("diff --git")]
    assert order == ["docs/d.md", "tools/z.py", "tests/test_a.py"]
    assert got.count("+tools/z.py") == 3 and got.count("+tests/test_a.py") == 900


# Every --paths entry on a ledger row reached the reviewer (review-truth-1227): a diff over the
# cap was cut, and the files behind the cut still counted as reviewed at the push gate.
def _sized_repo(tmp_path, sizes):
    """Branch feat-x with one new file per (name, lines of its diff), and nothing else changed."""
    git = _branch_repo(tmp_path)
    git("update-ref", "refs/remotes/origin/main", "feat-x")
    for name, lines in sizes:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("x\n" * (lines - 6))      # a new file's diff has 6 more
    git("add", ".")
    git("commit", "-qm", "files of a known size")
    return git


CAP = cv.MAX_DIFF_LINES


@pytest.mark.parametrize("sizes,groups", [
    ([("a1.py", 100), ("b1.py", CAP - 100)], None),
    ([("a1.py", 100), ("b1.py", CAP - 99)], [["a1.py"], ["b1.py"]]),
    ([("a1.py", CAP + 1)], None),
    ([("a1.py", CAP * 3), ("b1.py", 10), ("c1.py", 10)], [["a1.py"], ["b1.py", "c1.py"]]),
    ([("a1.py", 500), ("b1.py", 300), ("c1.py", 300)], [["a1.py", "b1.py"], ["c1.py"]]),
    ([("tests/t1.py", 500), ("tools/z1.py", 400)], [["tools/z1.py"], ["tests/t1.py"]]),
    ([("with space.py", 500), ("z1.py", 400)], [["with space.py"], ["z1.py"]]),
], ids=["at the cap", "one line over", "one long file alone", "a long file and two short",
        "a full group", "tests last", "a name with a space"])
def test_a_diff_over_the_cap_is_refused_with_groups_that_fit(tmp_path, sizes, groups):
    _sized_repo(tmp_path, sizes)
    names = [n for n, _ in sizes]
    msg = cv.refuse_long_diff(tmp_path, names, "grok")
    if groups is None:
        assert msg == ""
        got = cv.gather_diff(tmp_path, names)
        assert len(got.splitlines()) == sum(n for _, n in sizes)
        return
    assert msg.startswith(f"REFUSING TO DISPATCH: the diff of these paths has "
                          f"{sum(n for _, n in sizes)} lines in {len(sizes)} files, over the {CAP} ")
    assert _groups(msg) == groups
    assert msg.count("codex_verify.py --model grok --target ") == len(groups)
    assert "git ignores them" not in msg
    for g in groups:                                # every printed group is accepted as it is
        assert cv.refuse_long_diff(tmp_path, g, "grok") == ""


def _groups(msg):
    return [shlex.split(x.split("--paths", 1)[1]) for x in msg.splitlines() if "--paths" in x]


def test_a_folder_over_the_cap_is_split_and_an_ignored_path_is_named(tmp_path):
    _sized_repo(tmp_path, [("lib/a1.py", 500), ("lib/b1.py", 500)])
    (tmp_path / "output").mkdir()
    (tmp_path / "output" / "n.md").write_text("x")
    msg = cv.refuse_long_diff(tmp_path, ["lib", "output/n.md"], "codex")
    assert _groups(msg) == [["lib/a1.py"], ["lib/b1.py"]]
    assert "git ignores them: ['output/n.md']" in msg


def test_a_name_that_starts_with_a_dash_is_printed_as_a_path(tmp_path):
    _sized_repo(tmp_path, [("-a.py", 500), ("b1.py", 500)])
    msg = cv.refuse_long_diff(tmp_path, ["./-a.py", "b1.py"], "codex")
    assert _groups(msg) == [["./-a.py"], ["b1.py"]]


# A change that is not plain text lines must stay reviewable, alone and in a group.
def _rename(root, git):
    git("mv", "old1.py", "new1.py")
    return ["old1.py", "new1.py"]


def _rename_and_edit(root, git):
    git("mv", "old1.py", "new1.py")
    (root / "new1.py").write_text("y\n" * 900)
    git("add", ".")
    return ["old1.py", "new1.py"]


def _delete(root, git):
    git("rm", "-q", "old1.py")
    return ["old1.py"]


def _binary(root, git):
    (root / "pic.bin").write_bytes(bytes(range(256)) * 50)
    git("add", ".")
    return ["pic.bin"]


def _mode(root, git):
    (root / "old1.py").chmod(0o755)
    git("add", ".")
    return ["old1.py"]


@pytest.mark.parametrize("change,shown", [
    (_rename, "rename from old1.py"), (_rename_and_edit, "+y"), (_delete, "deleted file mode"),
    (_binary, "Binary files"), (_mode, "new mode 100755"),
], ids=["rename", "rename and rewrite", "deletion", "binary", "mode change"])
def test_a_change_without_plain_lines_can_be_reviewed(tmp_path, change, shown):
    git = _sized_repo(tmp_path, [("old1.py", 900), ("other1.py", 900)])
    git("update-ref", "refs/remotes/origin/main", "feat-x")
    names = change(tmp_path, git)
    (tmp_path / "other1.py").write_text("z\n" * 700)
    git("commit", "-qam", "the change")
    msg = cv.refuse_long_diff(tmp_path, [*names, "other1.py"], "codex")
    groups = _groups(msg)
    assert sorted(sum(groups, [])) == sorted([*names, "other1.py"])
    for g in groups:
        assert cv.refuse_unknown_paths(tmp_path, g) == ""
        assert cv.refuse_long_diff(tmp_path, g, "codex") == ""
    assert shown in cv.gather_diff(tmp_path, names)


def test_a_file_list_git_cannot_give_is_a_refusal(tmp_path, monkeypatch):
    _sized_repo(tmp_path, [("a1.py", 500), ("b1.py", 500)])
    for answer in (None, subprocess.CompletedProcess([], 128, "", "boom")):
        monkeypatch.setattr(cv, "_git", lambda *a, answer=answer: answer)
        assert "could not list" in cv.refuse_long_diff(tmp_path, ["a1.py", "b1.py"], "codex")


@pytest.mark.parametrize("extra,rc", [([], 5), (["--print-only"], 5), (["--mode", "diverge"], 0)],
                         ids=["send", "print only", "diverge shows no diff"])
def test_main_refuses_a_long_diff_before_dispatch(tmp_path, sends, capsys, extra, rc):
    _sized_repo(tmp_path, [("a1.py", 500), ("b1.py", 500)])
    _write_rows(cv.sweep_ledger(tmp_path), [_sweep_row(tmp_path)])
    assert cv.main(["--target", "t", "--repo-root", str(tmp_path), "--model", "fable", *extra,
                    "--paths", "a1.py", "b1.py"]) == rc
    err = capsys.readouterr().err
    assert len(sends) == (0 if rc else 1)
    assert ("--model fable" in err and "--paths a1.py" in err) is bool(rc)


@pytest.mark.parametrize("sent,mode,blocked", [
    ([["tools/a1.py"], ["tools/b1.py"]], "verify", False),
    ([["tools/a1.py"]], "verify", True),
    ([["tools/b1.py"], ["tools/b1.py"]], "verify", True),
    ([["tools/a1.py", "tools/b1.py"]], "diverge", True),
], ids=["both groups", "one group missing", "one group twice", "diverge covers nothing"])
def test_the_groups_of_one_tree_are_one_round_and_clear_the_push(
        tmp_path, monkeypatch, sent, mode, blocked):
    """The real gate and land_branch's real round count, both unchanged."""
    from tools import land_branch
    git = _sized_repo(tmp_path, [("tools/a1.py", 500), ("tools/b1.py", 500)])
    for i, group in enumerate(sent):
        report = tmp_path / "output" / f"r{i}.md"
        monkeypatch.setattr(cv.subprocess, "run", _model_only_fake(report, _REAL_RUN))
        assert cv.run(tmp_path, "t", group, "", report, None, False, mode=mode)["status"] == "ok"
    monkeypatch.setattr(cv.subprocess, "run", _REAL_RUN)
    tip = git("rev-parse", "HEAD")
    push = [("tools/a1.py", 494, 0), ("tools/b1.py", 494, 0)]
    verdict = gate.check(tmp_path, push, since=0, tip=tip)
    assert (verdict.qualified, verdict.need_models, verdict.blocked) == (True, 1, blocked)
    rounds = land_branch.review_round_check(None, tmp_path, "feat-x", tip)
    assert (rounds["ok"], rounds["rounds"]) == (True, 1)


# hooks.md 0390b1b15366: a gitignored file has no diff, so the prompt names it and its bytes.
def _ignored_repo(tmp_path):
    _branch_repo(tmp_path)
    (tmp_path / "output" / "sub").mkdir(parents=True)
    (tmp_path / "output" / "new.py").write_bytes(b"the staged copy\n")
    (tmp_path / "output" / "old.py").write_bytes(b"an older copy\n")
    return tmp_path


@pytest.mark.parametrize("paths,named", [
    (["output/new.py"], ["output/new.py"]),
    (["output/new.py", "output/old.py"], ["output/new.py", "output/old.py"]),
    (["a.py", "output/new.py"], ["output/new.py"]),
    (["a.py"], []),
    ([], []),
    (["output/gone.py"], []),
], ids=["one", "two", "beside a tracked file", "tracked only", "none", "not on disk"])
def test_the_prompt_names_each_ignored_file_with_its_hash(tmp_path, capsys, paths, named):
    root = _ignored_repo(tmp_path)
    (root / "a.py").write_text("changed = 1\n")
    assert cv.main(["--target", "t", "--repo-root", str(root), "--print-only",
                    "--paths", *paths]) == 0
    out = capsys.readouterr().out
    assert (cv.IGNORED_HEADER in out) is bool(named)
    listed = re.findall(r"(?m)^  (\S+)  sha256 ([0-9a-f]{64})$", out)
    assert listed == [(n, hashlib.sha256((root / n).read_bytes()).hexdigest()) for n in named]


def test_an_ignored_folder_is_named_without_a_hash(tmp_path):
    root = _ignored_repo(tmp_path)
    p = cv.build_prompt(root, "t", "", root / "r.md", None, paths=["output/sub"])
    assert "  output/sub  (a folder" in p


def test_diverge_mode_does_not_name_ignored_files(tmp_path):
    root = _ignored_repo(tmp_path)
    p = cv.build_prompt(root, "t", "", root / "r.md", None, mode="diverge", paths=["output/new.py"])
    assert "output/new.py" not in p


# fddd3226bbe5: a mutation run in its baseline phase has changed no file yet, so neither the
# backup check nor a clean git status sees it. Its lock does.
@pytest.mark.parametrize("alive", [True, False])
def test_a_live_mutation_run_with_unchanged_files_stops_a_review_and_a_sweep(
        sweeping, monkeypatch, capsys, alive):
    root, _git_ = sweeping
    ran = []
    monkeypatch.setattr(cv, "_mutation_run_alive", lambda r: alive)
    monkeypatch.setattr(cv, "_sweep_pytest", lambda r, tests: ran.append(tests) or
                        {"rc": 1, "seconds": {}})
    msg = cv.refuse_under_active_mutation(root, ["tools/widget.py"])
    assert msg.startswith("REFUSING TO DISPATCH") is alive
    assert _sweep(root) == (cv.SWEEP_RC if alive else 1)
    assert bool(ran) is not alive
    assert cv.sweep_ledger(root).exists() is not alive
    assert ("mutation run" in capsys.readouterr().err) is alive


def test_a_sweep_beside_a_real_held_run_lock_is_refused(sweeping, monkeypatch, tmp_path_factory):
    import fcntl
    import mutation_check as mc
    root, _git_ = sweeping
    lock = tmp_path_factory.mktemp("locks") / "run.lock"
    monkeypatch.setattr(mc, "_run_lock_path", lambda r: lock)
    monkeypatch.setattr(cv, "_sweep_pytest", lambda r, tests: pytest.fail("a test was started"))
    with lock.open("w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        assert _sweep(root) == cv.SWEEP_RC
