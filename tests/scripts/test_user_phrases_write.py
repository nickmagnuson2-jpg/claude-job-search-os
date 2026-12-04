"""tools/user_phrases_write.py: the one writer of a user's own phrase list (E4).

The real entry point runs in a subprocess inside a fixture clone (a temp copy of tools/),
against that clone's data/user-phrases.txt (USER_PHRASES_PATH). The last test is the
section's target: in a fixture clone, a correction logged twice in lessons.md becomes a
row, and the next draft holding the phrase is blocked by BOTH hooks.

With STAGED_HOOKS_DIR set, the staged check_*.py files replace their copies in the clone
(the hooks are guard code, installed by the owner; brief rule 5).
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
REPO_TOOLS = REPO / "tools"


def _copy_tools(src, dest):
    """Tracked files only (tools/new_guard.copy_tracked_tools): never gitignored tokens."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("new_guard_copy", REPO_TOOLS / "new_guard.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.copy_tracked_tools(Path(src), Path(dest))


@pytest.fixture
def clone(tmp_path):
    root = tmp_path / "clone"
    tools = root / "tools"
    _copy_tools(REPO_TOOLS, tools)
    staged = os.environ.get("STAGED_HOOKS_DIR")
    if staged:
        for candidate in Path(staged).glob("check_*.py"):
            shutil.copyfile(candidate, tools / candidate.name)
    for leftover in (".pending-draft.txt", ".pending-draft.source", ".personal-recipients.txt"):
        (tools / leftover).unlink(missing_ok=True)
    (root / "data").mkdir()
    return root


def _writer(root, *args):
    env = {**os.environ, "USER_PHRASES_PATH": str(root / "data" / "user-phrases.txt"),
           "PYTHONIOENCODING": "utf-8"}
    r = subprocess.run([sys.executable, str(root / "tools" / "user_phrases_write.py"), *args],
                       capture_output=True, text=True, env=env, cwd=root)
    out = json.loads(r.stdout) if r.stdout.strip().startswith("{") else {"raw": r.stdout}
    return r.returncode, out, r.stderr


def _list_text(root):
    return (root / "data" / "user-phrases.txt").read_text(encoding="utf-8")


# --- add ---------------------------------------------------------------------------------

def test_add_writes_a_valid_row_the_hooks_load(clone):
    code, out, err = _writer(clone, "add", "--phrase", "I read how",
                             "--replacement", "say what you read and why it matters",
                             "--lesson", "lessons.md row 'I read how'")
    assert code == 0, (out, err)
    assert out["status"] == "written" and out["pattern"] == r"\bI\s+read\s+how\b"
    text = _list_text(clone)
    assert text.startswith("# Your own phrase list")
    assert "# added " in text and "from lessons.md row 'I read how': I read how" in text
    assert "\\bI\\s+read\\s+how\\b\tauthored\tsay what you read and why it matters\n" in text
    code, out, _ = _writer(clone, "check")
    assert (code, out["rows"]) == (0, 1)


@pytest.mark.parametrize("phrase,matches,misses", [
    ("I read how", ["I read  how you", "i READ how"], ["I readhow", "xI read how"]),
    ("—", ["one — two", "one—two"], ["one - two"]),
    ("per my last;", ["as per my last; ok"], ["as per my last, ok", "super my last;"]),
])
def test_the_row_matches_the_literal_phrase_and_only_it(clone, phrase, matches, misses):
    assert _writer(clone, "add", "--phrase", phrase, "--replacement", "x")[0] == 0
    sys.path.insert(0, str(clone / "tools"))
    try:
        import importlib
        cbp = importlib.import_module("check_banned_phrase")
        [(pattern, _scope, _rep)] = cbp.load_user_table(clone / "data" / "user-phrases.txt")
    finally:
        sys.path.remove(str(clone / "tools"))
        sys.modules.pop("check_banned_phrase", None)
    for text in matches:
        assert pattern.search(text), text
    for text in misses:
        assert not pattern.search(text), text


@pytest.mark.parametrize("args,reason", [
    (["--phrase", "  ", "--replacement", "x"], "the phrase is empty"),
    (["--phrase", "a", "--replacement", " "], "the replacement is empty"),
    (["--phrase", "a\tb", "--replacement", "x"], "phrase holds a tab or a newline"),
    (["--phrase", "a", "--replacement", "x\ny"], "replacement holds a tab or a newline"),
    (["--phrase", "a", "--replacement", "x", "--scope", "sideways"], "scope must be one of"),
    (["--phrase", "a", "--replacement", "x", "--lesson", "row\n2"], "lesson reference holds a newline"),
])
def test_add_refuses_a_malformed_entry_and_writes_nothing(clone, args, reason):
    code, out, _ = _writer(clone, "add", *args)
    assert code == 1 and out["status"] == "refused", out
    assert any(reason in r for r in out["reasons"]), out
    # The writer's own check must refuse first: the loader's later refusal carries some of
    # the same words ("scope must be one of"), and passing on it hid a dead check (mutation
    # job 1, survivors at _validate lines 92-93).
    assert not any("the hooks would reject" in r for r in out["reasons"]), out
    assert not (clone / "data" / "user-phrases.txt").exists()


def test_add_refuses_a_duplicate(clone):
    assert _writer(clone, "add", "--phrase", "circle back", "--replacement", "x")[0] == 0
    before = _list_text(clone)
    code, out, _ = _writer(clone, "add", "--phrase", "Circle   back", "--replacement", "y")
    assert code == 1 and "already listed" in out["reasons"][0]
    assert _list_text(clone) == before


def test_add_refuses_when_the_existing_list_is_malformed(clone):
    """The loader runs on the result, so a broken list is never extended."""
    (clone / "data" / "user-phrases.txt").write_text("broken row\n")
    code, out, _ = _writer(clone, "add", "--phrase", "a b", "--replacement", "x")
    assert code == 1 and "the hooks would reject the result" in out["reasons"][0], out
    assert _list_text(clone) == "broken row\n"
    assert list((clone / "data").glob(".user-phrases-*.tmp")) == []


def test_add_keeps_existing_rows_and_appends(clone):
    _writer(clone, "add", "--phrase", "first one", "--replacement", "x")
    _writer(clone, "add", "--phrase", "second one", "--replacement", "y", "--scope", "all")
    code, out, _ = _writer(clone, "list")
    assert code == 0
    assert [(r["pattern"], r["scope"], r["replacement"]) for r in out["rows"]] == [
        (r"\bfirst\s+one\b", "authored", "x"), (r"\bsecond\s+one\b", "all", "y")]


# --- remove, check -----------------------------------------------------------------------

def test_remove_drops_the_row_and_its_comment(clone):
    _writer(clone, "add", "--phrase", "first one", "--replacement", "x")
    _writer(clone, "add", "--phrase", "second one", "--replacement", "y")
    code, out, _ = _writer(clone, "remove", "--phrase", "first one")
    assert (code, out["status"]) == (0, "removed")
    text = _list_text(clone)
    assert "first" not in text and "second one" in text and text.startswith("# Your own")


def test_remove_refuses_an_unlisted_or_empty_phrase(clone):
    _writer(clone, "add", "--phrase", "first one", "--replacement", "x")
    assert "not listed" in _writer(clone, "remove", "--phrase", "other")[1]["reasons"][0]
    assert "empty" in _writer(clone, "remove", "--phrase", " ")[1]["reasons"][0]


def test_check_reports_the_bad_line(clone):
    (clone / "data" / "user-phrases.txt").write_text("# ok\nfoo\tsideways\tbar\n")
    code, out, _ = _writer(clone, "check")
    assert code == 1 and "line 2" in out["reasons"][0], out


def test_check_and_list_on_a_missing_list(clone):
    assert _writer(clone, "check")[1]["rows"] == 0
    assert _writer(clone, "list")[1]["rows"] == []


# --- the section's target: a correction logged twice blocks in both hooks ----------------

def test_a_correction_logged_twice_blocks_the_phrase_in_both_hooks(clone):
    lessons = clone / "memory" / "lessons.md"
    lessons.parent.mkdir()
    shutil.copyfile(REPO / "examples" / "memory" / "lessons.md", lessons)
    env = {**os.environ, "LESSONS_PATH": str(lessons), "PYTHONIOENCODING": "utf-8",
           "CLAUDECODE": "1"}
    lw = [sys.executable, str(clone / "tools" / "lessons_write.py")]

    r = subprocess.run(lw + ["append-row", "--pattern", "Draft opened with 'I read how'",
                             "--rule", "Say what you read and why it matters",
                             "--occurrences", "1", "--promoted", "No", "--date", "2026-11-29"],
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    r = subprocess.run(lw + ["bump", "Draft opened with 'I read how'",
                             "--evidence", "same opener in the next draft, 2026-11-30"],
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "| 2 |" in lessons.read_text()

    code, out, err = _writer(clone, "add", "--phrase", "I read how",
                             "--replacement", "say what you read and why it matters",
                             "--lesson", "lessons.md 'Draft opened with I read how'")
    assert code == 0, (out, err)

    draft_body = "Hi Sam,\n\nI read how your team rebuilt onboarding.\n"
    # Hook 1: the prose hook, on a draft file the assistant writes.
    payload = json.dumps({"tool_name": "Write", "tool_input": {
        "file_path": str(clone / "output" / "acme" / "draft.md"), "content": draft_body}})
    r = subprocess.run([sys.executable, str(clone / "tools" / "check_banned_phrase.py")],
                       input=payload, capture_output=True, text=True, cwd=clone)
    assert r.returncode == 2 and "say what you read" in r.stderr, r.stderr

    # Hook 2: the draft hook, before open_draft.py opens the email.
    (clone / "tools" / ".pending-draft.txt").write_text(
        "TO: sam@example.com\nSUBJECT: Onboarding\nBODY:\n" + draft_body)
    source = clone / "tools" / ".pending-draft.source"
    source.write_text("cold-outreach\n")
    os.utime(source, (time.time(), time.time()))
    payload = json.dumps({"tool_name": "Bash", "tool_input": {
        "command": "PYTHONIOENCODING=utf-8 python3 tools/open_draft.py"}})
    env = {k: v for k, v in os.environ.items() if k != "DRAFT_OVERRIDE"}
    r = subprocess.run([sys.executable, str(clone / "tools" / "check_draft_voice.py")],
                       input=payload, capture_output=True, text=True, cwd=clone, env=env)
    assert r.returncode == 2 and "say what you read" in r.stderr, r.stderr


# --- the private-layer template (framework/templates/private-layer/) ---------------------

TEMPLATE = REPO / "framework" / "templates" / "private-layer"


def test_the_template_phrase_list_loads_through_the_hooks_loader(clone):
    sys.path.insert(0, str(clone / "tools"))
    try:
        import importlib
        cbp = importlib.import_module("check_banned_phrase")
        rows = cbp.load_user_table(TEMPLATE / "user-phrases.txt")
    finally:
        sys.path.remove(str(clone / "tools"))
        sys.modules.pop("check_banned_phrase", None)
    assert [(p.pattern, s, r) for p, s, r in rows] == [
        (r"\bI\s+read\s+how\b", "authored", "say what you read and why it matters"),
        (r"\bper\s+my\s+last\b", "all", "ask the question again plainly")]


def test_the_template_rows_are_what_the_writer_produces(clone):
    _writer(clone, "add", "--phrase", "I read how",
            "--replacement", "say what you read and why it matters")
    written = [line for line in _list_text(clone).splitlines() if not line.startswith("#")]
    sample = (TEMPLATE / "user-phrases.txt").read_text().splitlines()
    assert written[0] in sample


def test_the_template_files_exist_and_name_the_real_paths():
    names = {p.name for p in TEMPLATE.iterdir()}
    assert {"README.md", "claude-local.template.md", "memory-rule.md", "user-phrases.txt",
            "voice-gate-section.md"} <= names
    readme = (TEMPLATE / "README.md").read_text()
    for path in ("tools/user_phrases_write.py", "tools/lessons_write.py",
                 "data/user-phrases.txt", "/new-guard", "examples/memory/"):
        assert path in readme, path
    for path in ("tools/user_phrases_write.py", "tools/lessons_write.py"):
        assert (REPO / path).exists(), path


# --- mutation job 1 survivors (output/analysis/112926-mutation-s7-user_phrases_write-ad5861f6) ---

def _upw():
    """The writer imported in-process (tests/conftest.py puts tools/ on sys.path)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("upw_t", REPO_TOOLS / "user_phrases_write.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_refused_joins_its_reasons_as_its_message():
    assert str(_upw().Refused(["first", "second"])) == "first; second"


def test_add_creates_a_missing_data_folder(tmp_path):
    target = tmp_path / "fresh" / "data" / "user-phrases.txt"
    r = subprocess.run([sys.executable, str(REPO_TOOLS / "user_phrases_write.py"), "add",
                        "--phrase", "per my last", "--replacement", "ask again"],
                       capture_output=True, text=True,
                       env={**os.environ, "USER_PHRASES_PATH": str(target)})
    assert r.returncode == 0, r.stdout + r.stderr
    assert target.is_file()


def test_add_keeps_the_lists_file_mode(clone):
    _writer(clone, "add", "--phrase", "first one", "--replacement", "x")
    path = clone / "data" / "user-phrases.txt"
    path.chmod(0o644)
    _writer(clone, "add", "--phrase", "second one", "--replacement", "y")
    assert (path.stat().st_mode & 0o777) == 0o644


def test_add_to_a_list_without_a_final_newline_keeps_every_row_intact(clone):
    path = clone / "data" / "user-phrases.txt"
    path.write_text("# mine\n\\bfoo\\b\tall\tbar")
    code, _out, _err = _writer(clone, "add", "--phrase", "baz qux", "--replacement", "zap",
                               "--lesson", "row 3")
    assert code == 0
    text = path.read_text()
    assert text.startswith("# mine\n\\bfoo\\b\tall\tbar\n# added "), repr(text)
    assert text.endswith(" from row 3: baz qux\n\\bbaz\\s+qux\\b\tauthored\tzap\n"), repr(text)
    rows = _writer(clone, "list")[1]["rows"]
    assert [r["replacement"] for r in rows] == ["bar", "zap"]
    # A list that already ends in a newline gains no blank line (add::IF_TRUE survivor).
    _writer(clone, "add", "--phrase", "next one", "--replacement", "z")
    assert "\n\n" not in path.read_text()


def test_a_held_lock_is_a_refusal_with_its_reason(clone, monkeypatch, capsys):
    path = clone / "data" / "user-phrases.txt"
    ready = clone / "lock-ready"
    holder = subprocess.Popen(
        [sys.executable, "-c",
         "import sys,time,pathlib\nsys.path.insert(0, sys.argv[1])\nimport inbox_lock\n"
         "with inbox_lock.file_lock(sys.argv[2]):\n"
         "    pathlib.Path(sys.argv[3]).write_text('x')\n    time.sleep(8)\n",
         str(REPO_TOOLS), str(path), str(ready)])
    try:
        for _ in range(100):
            if ready.exists():
                break
            time.sleep(0.05)
        assert ready.exists(), "the lock holder never started"
        upw = _upw()
        monkeypatch.setattr(upw, "LOCK_TIMEOUT", 0.2)
        monkeypatch.setenv("USER_PHRASES_PATH", str(path))
        code = upw.main(["add", "--phrase", "a b", "--replacement", "x"])
        out = json.loads(capsys.readouterr().out)
    finally:
        holder.kill()
        holder.wait()
    assert code == 1
    assert out["status"] == "refused" and "locked by another writer" in out["reasons"][0], out


def test_main_returns_zero_on_success(clone, monkeypatch, capsys):
    monkeypatch.setenv("USER_PHRASES_PATH", str(clone / "data" / "user-phrases.txt"))
    assert _upw().main(["list"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "ok"


def test_no_template_file_has_a_name_claude_code_loads_as_instructions():
    """Fable 2.F1 (P0): Claude Code loads CLAUDE.md / CLAUDE.local.md from any folder it
    reads in, so a template under that name became live instructions (its example rule
    included) as soon as /new-guard read a sibling file. No file under the template folder,
    or under examples/memory/, may carry a loadable name, in any case."""
    loadable = {"claude.md", "claude.local.md"}
    for folder in (TEMPLATE, REPO / "examples" / "memory"):
        bad = [p.name for p in folder.rglob("*") if p.name.lower() in loadable]
        assert bad == [], f"{folder}: {bad}"


def test_the_instructions_template_carries_no_live_rule():
    """The example rule must read as a placeholder even when comments are stripped."""
    text = (TEMPLATE / "claude-local.template.md").read_text()
    stripped = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    assert "No exclamation points" not in stripped
    assert "<your rule>" in stripped
