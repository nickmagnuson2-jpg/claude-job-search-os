"""Tests for tools/commit_msg_pii_guard.py, run through the real tracked commit-msg hook.

Each test builds a throwaway repo with the hook installed and a fake denylist, then
commits. The tokens are invented (Zorpcorp, Harbor, Quillfen); none is a real entity.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS = REPO_ROOT / "tools"
HOOK = TOOLS / "hooks" / "commit-msg"
COPIED = ("commit_msg_pii_guard.py", "precommit_pii_guard.py", "check_public_pii.py",
          "shell_tokens.py", "hook_runtime.py", "vault_paths.py")

sys.path.insert(0, str(TOOLS))
import commit_msg_pii_guard as guard  # noqa: E402


def _git(repo, *args, env=None, check=True):
    e = {k: v for k, v in os.environ.items()
         if not k.startswith("GIT_") and not k.startswith("PII_")}
    e.update({"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
              "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"})
    e.update(env or {})
    r = subprocess.run(["git", *args], cwd=repo, env=e, capture_output=True, text=True)
    if check:
        assert r.returncode == 0, r.stderr
    return r


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    (root / "tools" / "hooks").mkdir(parents=True)
    _git(root, "init", "-q", "-b", "main")
    for name in COPIED:
        (root / "tools" / name).write_bytes((TOOLS / name).read_bytes())
    (root / ".gitignore").write_text("tools/.pii-denylist*.txt\n")
    (root / "tools" / ".pii-denylist.txt").write_text("Zorpcorp\n")
    (root / "tools" / ".pii-denylist-ambiguous.txt").write_text("Harbor\n")
    (root / "tools" / ".pii-denylist-targetwords.txt").write_text("Quillfen\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "seed", "--no-verify")
    hook = root / ".git" / "hooks" / "commit-msg"
    hook.write_bytes(HOOK.read_bytes())
    hook.chmod(0o755)
    return root


def _commit(repo, message, env=None, args=()):
    p = repo / "note.md"
    p.write_text(p.read_text() + "x\n" if p.exists() else "x\n")
    _git(repo, "add", "--", "note.md")
    return _git(repo, "commit", "-q", "-m", message, *args, env=env, check=False)


def _subjects(repo):
    return _git(repo, "log", "--format=%s").stdout.split("\n")


def test_a_real_name_in_the_message_is_refused(repo):
    r = _commit(repo, "fix: a case Zorpcorp hit")
    assert r.returncode != 0
    assert "Zorpcorp" in r.stderr and "commit_msg_pii_guard" in r.stderr
    assert "fix: a case Zorpcorp hit" not in _subjects(repo)


def test_a_real_name_in_the_body_is_refused(repo):
    r = _commit(repo, "fix: a case\n\nThe replay matched Zorpcorp twice.")
    assert r.returncode != 0


def test_a_clean_message_commits(repo):
    r = _commit(repo, "fix: describe the case by kind")
    assert r.returncode == 0, r.stderr
    assert "fix: describe the case by kind" in _subjects(repo)


def test_an_ambiguous_word_warns_and_commits(repo):
    r = _commit(repo, "docs: the Harbor of the old plan")
    assert r.returncode == 0, r.stderr
    assert "Harbor" in r.stderr


def test_a_target_word_warns_and_commits(repo):
    r = _commit(repo, "docs: we met Quillfen")
    assert r.returncode == 0, r.stderr
    assert "Quillfen" in r.stderr


def test_an_override_commits_and_is_recorded(repo):
    r = _commit(repo, "fix: Zorpcorp case", env={"PII_COMMIT_OVERRIDE": "fixture name"})
    assert r.returncode == 0, r.stderr
    log = repo / ".git" / "pii-commit-overrides.jsonl"
    row = json.loads(log.read_text().splitlines()[-1])
    assert row["reason"] == "fixture name"
    assert row["blocked"] == [{"file": "<commit message>", "tokens": ["Zorpcorp"]}]


def test_a_linked_worktree_uses_the_main_checkouts_denylist(repo, tmp_path):
    """The lists are gitignored, so a worktree has none; it reads the main checkout's
    (2026-11-17). Before, this gate printed `no denylist` and passed the real name."""
    wt = tmp_path / "wt"
    _git(repo, "worktree", "add", "-q", "--detach", str(wt))
    assert not (wt / "tools" / ".pii-denylist.txt").exists()
    r = _commit(wt, "fix: a case Zorpcorp hit")
    assert r.returncode != 0
    assert "Zorpcorp" in r.stderr and "commit_msg_pii_guard" in r.stderr


def test_an_empty_denylist_refuses(repo):
    (repo / "tools" / ".pii-denylist.txt").write_text("")
    r = _commit(repo, "fix: anything")
    assert r.returncode != 0
    assert "empty" in r.stderr


def test_no_denylist_file_passes_and_says_so(repo):
    (repo / "tools" / ".pii-denylist.txt").unlink()
    r = _commit(repo, "fix: Zorpcorp case")
    assert r.returncode == 0, r.stderr
    assert "nothing to match against" in r.stderr


def test_no_verify_is_git_s_own_escape(repo):
    """Documents the boundary: --no-verify skips every client hook. The push gate remains."""
    assert _commit(repo, "fix: Zorpcorp case", args=("--no-verify",)).returncode == 0


# --- in-process: exact text handling and return codes ---

def test_comment_lines_are_dropped():
    assert guard.message_text("keep\n# Zorpcorp in a comment\nalso keep", "#") == "keep\nalso keep"


def test_no_comment_string_keeps_every_line():
    assert guard.message_text("keep\n# Zorpcorp", None) == "keep\n# Zorpcorp"


def test_everything_below_the_scissors_line_is_dropped():
    raw = ("subject\n# " + guard.SCISSORS + "\n# Do not modify the line above.\n"
           "diff --git a/x b/x\n+Zorpcorp\n")
    cut = ("# " + guard.SCISSORS,)
    assert guard.message_text(raw, "#", cut) == "subject"
    assert guard.message_text(raw, None, cut) == "subject"
    assert guard.message_text(raw, None) == raw


@pytest.mark.parametrize("config,editor,expected", [
    ({}, "vi", ["#"]), ({}, ":", []), ({"core.commentChar": ";"}, "vi", [";"]),
    ({"core.commentString": "//"}, "vi", ["//"]),
    ({"core.commentChar": "auto"}, "vi", list("#;@!$%^&|:")),
    ({"commit.cleanup": "scissors"}, "vi", ["#"]),
])
def test_scissors_lines(repo, config, editor, expected):
    for key, value in config.items():
        _git(repo, "config", key, value)
    assert guard.scissors_lines(repo, {"GIT_EDITOR": editor}) == tuple(
        f"{c} {guard.SCISSORS}" for c in expected)


@pytest.mark.parametrize("line", [
    "X " + guard.SCISSORS, "see the " + guard.SCISSORS, guard.SCISSORS, "; " + guard.SCISSORS,
    " # " + guard.SCISSORS, "## " + guard.SCISSORS, "# " + guard.SCISSORS + " x",
])
@pytest.mark.parametrize("args", [(), ("-v",)], ids=["plain", "verbose"])
def test_a_line_that_only_looks_like_the_scissors_line_hides_nothing(repo, line, args):
    """git stores the name below such a line, so the hook must read it (Codex F1)."""
    env = _editor(repo, "subject\n\n" + line + "\nZorpcorp\n")
    r = _git(repo, "commit", "-q", "--allow-empty", *args, env=env, check=False)
    assert r.returncode != 0 and "Zorpcorp" in r.stderr
    _git(repo, "commit", "-q", "--allow-empty", "--no-verify", *args, env=env)
    assert "Zorpcorp" in _stored(repo)


def test_a_custom_comment_char_is_honoured():
    assert guard.message_text("keep\n; Zorpcorp\n# kept", ";") == "keep\n# kept"


@pytest.mark.parametrize("config,editor,expected", [
    ({}, "vi", "#"),
    ({}, None, "#"),
    ({}, ":", None),
    ({"core.commentChar": ";"}, "vi", ";"),
    ({"core.commentChar": ";"}, ":", None),
    ({"core.commentString": "//"}, "vi", "//"),
    ({"core.commentString": ";", "core.commentChar": "#"}, "vi", "#"),
    ({"core.commentChar": "#", "core.commentString": ";"}, "vi", ";"),
    ({"core.commentString": ";", "core.commentChar": "auto"}, "vi", None),
    ({"core.commentChar": "auto"}, "vi", None),
    ({"commit.cleanup": "strip"}, "vi", "#"),
    ({"commit.cleanup": "default"}, "vi", "#"),
    ({"commit.cleanup": "whitespace"}, "vi", None),
    ({"commit.cleanup": "verbatim"}, "vi", None),
    ({"commit.cleanup": "scissors"}, "vi", None),
])
def test_comment_string(repo, config, editor, expected):
    for key, value in config.items():
        _git(repo, "config", key, value)
    assert guard.comment_string(repo, {} if editor is None else {"GIT_EDITOR": editor}) == expected


# --- a line that starts with the comment character, through real git (G095) ---

def _stored(repo):
    return _git(repo, "log", "-1", "--format=%B").stdout


@pytest.mark.parametrize("line", ["# Zorpcorp case", "#Zorpcorp", "## Zorpcorp", "; Zorpcorp"])
@pytest.mark.parametrize("config", [
    {}, {"core.commentChar": "auto"}, {"core.commentChar": ";"}, {"core.commentChar": "#"},
    {"commit.cleanup": "whitespace"}, {"commit.cleanup": "verbatim"},
], ids=["unset", "auto", "semicolon", "hash", "whitespace", "verbatim"])
def test_a_comment_line_given_without_an_editor_is_refused(repo, config, line):
    """git stores it, as the --no-verify commit shows, so the hook must judge it."""
    for key, value in config.items():
        _git(repo, "config", key, value)
    r = _commit(repo, "fix: a case\n\n" + line)
    assert r.returncode != 0 and "Zorpcorp" in r.stderr
    assert _commit(repo, "fix: a case\n\n" + line, args=("--no-verify",)).returncode == 0
    assert line in _stored(repo)


@pytest.mark.parametrize("args", [("-F", "msg.txt"), ("--amend", "-F", "msg.txt")],
                         ids=["file", "amend"])
def test_a_comment_line_from_a_file_is_refused(repo, args):
    (repo / "msg.txt").write_text("fix: a case\n\n# Zorpcorp\n")
    r = _git(repo, "commit", "-q", "--allow-empty", *args, check=False)
    assert r.returncode != 0 and "Zorpcorp" in r.stderr


def test_a_name_below_a_scissors_line_given_without_an_editor_is_refused(repo):
    message = "fix: a case\n\n# " + guard.SCISSORS + "\nZorpcorp"
    assert _commit(repo, message).returncode != 0
    assert _commit(repo, message, args=("--no-verify",)).returncode == 0
    assert "Zorpcorp" in _stored(repo)


def _editor(repo, text):
    """An editor that puts `text` above what git wrote into the message file."""
    p = repo.parent / "editor.py"
    p.write_text("import sys\np = sys.argv[1]\nold = open(p).read()\n"
                 f"open(p, 'w').write({text!r} + old)\n")
    return {"GIT_EDITOR": f"{sys.executable} {p}"}


@pytest.mark.parametrize("config,refused", [
    ({}, False), ({"commit.cleanup": "strip"}, False), ({"core.commentChar": "#"}, False),
    ({"commit.cleanup": "whitespace"}, True), ({"commit.cleanup": "verbatim"}, True),
    ({"commit.cleanup": "scissors"}, True),
], ids=["unset", "strip", "hash", "whitespace", "verbatim", "scissors"])
def test_a_comment_line_after_an_editor_is_refused_only_when_git_stores_it(repo, config, refused):
    for key, value in config.items():
        _git(repo, "config", key, value)
    env = _editor(repo, "fix: a case\n\n# Zorpcorp\n")
    r = _git(repo, "commit", "-q", "--allow-empty", env=env, check=False)
    assert (r.returncode != 0) is refused, r.stderr
    _git(repo, "commit", "-q", "--allow-empty", "--no-verify", env=env)
    assert ("Zorpcorp" in _stored(repo)) is refused


@pytest.mark.parametrize("keys,stored,dropped", [
    (("core.commentString", "core.commentChar"), "; Zorpcorp", "# Zorpcorp"),
    (("core.commentChar", "core.commentString"), "# Zorpcorp", "; Zorpcorp"),
], ids=["char-is-last", "string-is-last"])
def test_the_later_of_the_two_comment_keys_decides_as_in_git(repo, keys, stored, dropped):
    """Each key holds its own character; the character of the earlier key is stored text."""
    chars = {"core.commentString": ";", "core.commentChar": "#"}
    for key in keys:
        _git(repo, "config", key, chars[key])
    for line, refused in ((stored, True), (dropped, False)):
        env = _editor(repo, "fix: a case\n\n" + line + "\n")
        r = _git(repo, "commit", "-q", "--allow-empty", env=env, check=False)
        assert (r.returncode != 0) is refused, (line, r.stderr)
        _git(repo, "commit", "-q", "--allow-empty", "--no-verify", env=env)
        assert ("Zorpcorp" in _stored(repo)) is refused


def test_a_path_in_git_s_own_status_lines_does_not_block_an_edited_message(repo):
    (repo / "Zorpcorp.txt").write_text("x\n")          # untracked: git lists it as a comment
    r = _git(repo, "commit", "-q", "--allow-empty", env=_editor(repo, "fix: a case\n"), check=False)
    assert r.returncode == 0, r.stderr
    assert "Zorpcorp" not in _stored(repo)


def test_a_verbose_diff_does_not_block_an_edited_message(repo):
    (repo / "note.md").write_text("Zorpcorp\n")
    _git(repo, "add", "--", "note.md")
    r = _git(repo, "commit", "-q", "-v", env=_editor(repo, "fix: a case\n"), check=False)
    assert r.returncode == 0, r.stderr
    assert "Zorpcorp" not in _stored(repo)


def test_a_merge_message_is_judged_whole(repo):
    _git(repo, "checkout", "-q", "-b", "side")
    assert _commit(repo, "feat: side").returncode == 0
    _git(repo, "checkout", "-q", "main")
    r = _git(repo, "merge", "--no-ff", "-m", "merge side\n\n# Zorpcorp", "side", check=False)
    assert r.returncode != 0 and "Zorpcorp" in r.stderr


def test_judge_separates_block_and_warn(repo):
    got = guard.judge(repo, "Zorpcorp and Harbor and Quillfen")
    assert got == {"blocked": ["Zorpcorp"], "warned": ["Harbor", "Quillfen"]}


def test_main_returns_1_on_an_unreadable_message_file(repo, capsys):
    assert guard.main([str(repo / "missing.txt"), "--repo-root", str(repo)]) == 1
    assert "could not read the message" in capsys.readouterr().err


def test_main_returns_0_on_a_clean_message_and_prints_nothing(repo, tmp_path, capsys,
                                                              monkeypatch):
    monkeypatch.delenv("PII_COMMIT_OVERRIDE", raising=False)
    msg = tmp_path / "MSG"
    msg.write_text("fix: clean\n")
    assert guard.main([str(msg), "--repo-root", str(repo)]) == 0
    assert capsys.readouterr().err == ""


def test_main_returns_1_and_names_the_token_and_the_override(repo, tmp_path, capsys,
                                                             monkeypatch):
    monkeypatch.delenv("PII_COMMIT_OVERRIDE", raising=False)
    msg = tmp_path / "MSG"
    msg.write_text("fix: Zorpcorp\n")
    assert guard.main([str(msg), "--repo-root", str(repo)]) == 1
    err = capsys.readouterr().err
    assert "Zorpcorp" in err and "PII_COMMIT_OVERRIDE" in err


def test_the_hook_is_tracked_executable_and_calls_the_guard():
    assert os.access(HOOK, os.X_OK)
    assert "commit_msg_pii_guard.py" in HOOK.read_text()


def test_main_returns_0_with_no_denylist_file(repo, tmp_path, capsys):
    (repo / "tools" / ".pii-denylist.txt").unlink()
    msg = tmp_path / "MSG"
    msg.write_text("fix: Zorpcorp\n")
    assert guard.main([str(msg), "--repo-root", str(repo)]) == 0
    assert "nothing to match against" in capsys.readouterr().err


def test_main_override_returns_0_and_names_the_log(repo, tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("PII_COMMIT_OVERRIDE", "fixture name")
    msg = tmp_path / "MSG"
    msg.write_text("fix: Zorpcorp\n")
    assert guard.main([str(msg), "--repo-root", str(repo)]) == 0
    err = capsys.readouterr().err
    assert "OVERRIDDEN: fixture name" in err and "pii-commit-overrides.jsonl" in err
