"""tools/phrase_overlap.py: every 4-word phrase a public file shares with an owner-fact file.

The scan reports and decides nothing. Each group prints as public FILE:LINE, owner
FILE:LINE, a word count and a short hash, never the phrase. All fixture text below is
invented placeholder text written into tmp dirs; no owner file is read by these tests.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))

import phrase_overlap as po  # noqa: E402

# Invented owner text. Every phrase here is checked against all output in test_no_phrase_*.
OWNER_PROJECT = (
    "Header line for a made-up project\n"
    "The quarterly widget audit trimmed eleven spare cogs from the gearbox line.\n"
    "Unrelated closing words about lanterns and kettles.\n"
)
OWNER_PROFILE = "A fictional person who enjoys painting blue fences on sunny afternoons.\n"
OWNER_GOALS = "Wants a role near the harbor with a short walk to the bakery.\n"
OWNER_PHRASES = [
    "quarterly widget audit trimmed",
    "eleven spare cogs from the gearbox line",
    "painting blue fences on sunny afternoons",
    "short walk to the bakery",
]


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True).stdout


def _owner_tree(root: Path) -> None:
    (root / "data" / "projects").mkdir(parents=True)
    (root / "data" / "projects" / "sample-project.md").write_text(OWNER_PROJECT, encoding="utf-8")
    (root / "data" / "profile.md").write_text(OWNER_PROFILE, encoding="utf-8")
    (root / "data" / "goals.md").write_text(OWNER_GOALS, encoding="utf-8")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A main checkout with ignored data/ owner files, one commit, and origin/main at it."""
    main = tmp_path / "main"
    main.mkdir()
    _git(main, "init", "-q", "-b", "main")
    _git(main, "config", "user.email", "fixture@example.invalid")
    _git(main, "config", "user.name", "Fixture")
    (main / ".gitignore").write_text("data/\nignored/\n", encoding="utf-8")
    (main / "README.md").write_text("Plain readme with nothing shared.\n", encoding="utf-8")
    _owner_tree(main)
    _git(main, "add", ".gitignore", "README.md")
    _git(main, "commit", "-q", "-m", "base")
    _git(main, "update-ref", "refs/remotes/origin/main", "HEAD")
    monkeypatch.chdir(main)
    return main


def _run(argv, capsys):
    code = po.main(argv)
    out, err = capsys.readouterr()
    return code, out, err


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _groups(argv, capsys):
    code, out, _ = _run([*argv, "--json"], capsys)
    return code, json.loads(out)


# ---------------------------------------------------------------- the overlap table

# (row id, public text, expected group word counts)
OVERLAP_ROWS = [
    ("no-overlap", "Nothing here matches any of the private words at all.\n", []),
    ("one-4-word", "we saw a quarterly widget audit trimmed once\n", [4]),
    ("seven-word-joined", "notes: eleven spare cogs from the gearbox line, later\n", [7]),
    ("case-and-punctuation", "PAINTING, Blue -- fences ON sunny afternoons!\n", [6]),
    ("spans-two-lines", "a short walk\nto the bakery\n", [6]),
]


@pytest.mark.parametrize("row,text,want", OVERLAP_ROWS, ids=[r[0] for r in OVERLAP_ROWS])
def test_overlap_table(repo, capsys, row, text, want):
    pub = _write(repo / "pub.md", text)
    code, data = _groups(["--public", str(pub)], capsys)
    assert [g["words"] for g in data["groups"]] == want
    assert code == (1 if want else 0)


def test_nine_words_shared_is_one_group_of_nine(repo, capsys):
    # 9 consecutive shared words make 6 overlapping windows that join into ONE group.
    pub = _write(repo / "pub.md",
                 "x the quarterly widget audit trimmed eleven spare cogs from y\n")
    code, data = _groups(["--public", str(pub)], capsys)
    assert code == 1
    assert [g["words"] for g in data["groups"]] == [9]


def test_two_separate_overlaps_are_two_groups(repo, capsys):
    pub = _write(repo / "pub.md",
                 "quarterly widget audit trimmed\nfiller words between them here\n"
                 "painting blue fences on\n")
    code, data = _groups(["--public", str(pub)], capsys)
    assert code == 1
    groups = data["groups"]
    assert [(g["public_line"], g["words"]) for g in groups] == [(1, 4), (3, 4)]
    assert groups[0]["owner"].endswith("data/projects/sample-project.md")
    assert groups[0]["owner_line"] == 2
    assert groups[1]["owner"].endswith("data/profile.md")
    assert groups[1]["owner_line"] == 1


def test_group_line_and_hash(repo, capsys):
    pub = _write(repo / "pub.md", "first line\nsecond: quarterly widget audit trimmed\n")
    code, data = _groups(["--public", str(pub)], capsys)
    g = data["groups"][0]
    assert g["public"] == str(pub)
    assert g["public_line"] == 2
    want = hashlib.sha256(b"quarterly widget audit trimmed").hexdigest()[:8]
    assert g["hash"] == want


def test_text_output_line_shape(repo, capsys):
    pub = _write(repo / "pub.md", "quarterly widget audit trimmed\n")
    code, out, err = _run(["--public", str(pub)], capsys)
    assert code == 1
    lines = out.strip().splitlines()
    assert len(lines) == 1
    h = hashlib.sha256(b"quarterly widget audit trimmed").hexdigest()[:8]
    assert lines[0].startswith(f"{pub}:1 ")
    assert "sample-project.md:2" in lines[0]
    assert "words=4" in lines[0]
    assert f"hash={h}" in lines[0]
    assert "scope:" in err


# ---------------------------------------------------------------- function words

def test_function_word_only_window_is_skipped(repo, capsys):
    owner_extra = _write(repo / "data" / "extra.md", "and it was in the of to a\n")
    pub = _write(repo / "pub.md", "so it was in the end\n")
    code, data = _groups(["--public", str(pub), "--owner-file", str(owner_extra)], capsys)
    assert data["groups"] == []
    assert code == 0


def test_window_with_one_content_word_is_kept(repo, capsys):
    owner_extra = _write(repo / "data" / "extra.md", "it was in the harbor\n")
    pub = _write(repo / "pub.md", "so it was in the harbor\n")
    code, data = _groups(["--public", str(pub), "--owner-file", str(owner_extra)], capsys)
    assert code == 1
    assert [g["words"] for g in data["groups"]] == [5]


FUNCTION_ROWS = ["the", "a", "an", "and", "or", "of", "to", "in", "on", "it", "was", "is",
                 "for", "with", "that", "this", "be", "by", "as", "at"]


@pytest.mark.parametrize("word", FUNCTION_ROWS)
def test_function_words_table_rows(word):
    assert word in po.FUNCTION_WORDS


@pytest.mark.parametrize("word", ["harbor", "widget", "audit", "cogs", "bakery", "$5", "40%"])
def test_content_words_not_in_table(word):
    assert word not in po.FUNCTION_WORDS


def test_function_words_table_is_single_lowercase_words():
    assert len(po.FUNCTION_WORDS) >= 40
    for w in po.FUNCTION_WORDS:
        assert w == w.lower() and po.WORD_RE.fullmatch(w), w


# ---------------------------------------------------------------- word pattern

@pytest.mark.parametrize("text,words", [
    ("Hello, World!", ["hello", "world"]),
    ("cut $40 by 30%", ["cut", "$40", "by", "30%"]),
    ("re-org's q3", ["re", "org", "s", "q3"]),
    ("snake_case", ["snake", "case"]),
])
def test_word_pattern(text, words):
    assert [w for w, _ in po.words_with_lines(text)] == words


def test_words_carry_their_line():
    assert po.words_with_lines("a b\n\nc") == [("a", 1), ("b", 1), ("c", 3)]


def test_window_size_constant():
    assert po.WINDOW == 4


# ---------------------------------------------------------------- --keep

def test_keep_with_matching_entry_suppresses(repo, capsys):
    pub = _write(repo / "pub.md", "quarterly widget audit trimmed\n")
    h = hashlib.sha256(b"quarterly widget audit trimmed").hexdigest()[:8]
    code, data = _groups(["--public", str(pub), "--keep", f"{pub}:1:{h}"], capsys)
    assert code == 0
    assert data["groups"] == []
    assert len(data["kept"]) == 1
    assert data["keep_unused"] == []


def test_unused_keep_is_named_on_stderr(repo, capsys):
    pub = _write(repo / "pub.md", "quarterly widget audit trimmed\n")
    code, out, err = _run(["--public", str(pub), "--keep", f"{pub}:1:deadbeef"], capsys)
    assert code == 1
    assert f"--keep matched no group: {pub}:1:deadbeef" in err


@pytest.mark.parametrize("bad", ["wronghash", "LINE2", "OTHERFILE"])
def test_keep_mismatch_does_not_suppress(repo, capsys, bad):
    pub = _write(repo / "pub.md", "quarterly widget audit trimmed\n")
    h = hashlib.sha256(b"quarterly widget audit trimmed").hexdigest()[:8]
    entry = {"wronghash": f"{pub}:1:deadbeef",
             "LINE2": f"{pub}:2:{h}",
             "OTHERFILE": f"{repo / 'other.md'}:1:{h}"}[bad]
    code, data = _groups(["--public", str(pub), "--keep", entry], capsys)
    assert code == 1
    assert len(data["groups"]) == 1
    assert data["keep_unused"] == [entry]


def test_malformed_keep_is_usage_error(repo, capsys):
    pub = _write(repo / "pub.md", "nothing\n")
    code, _, err = _run(["--public", str(pub), "--keep", "no-colons"], capsys)
    assert code == 2


# ---------------------------------------------------------------- exit 2 rows

def test_missing_default_owner_file_exits_2(repo, capsys):
    (repo / "data" / "goals.md").unlink()
    pub = _write(repo / "pub.md", "nothing\n")
    code, _, err = _run(["--public", str(pub)], capsys)
    assert code == 2
    assert "goals.md" in err


def test_no_project_files_exits_2(repo, capsys):
    (repo / "data" / "projects" / "sample-project.md").unlink()
    pub = _write(repo / "pub.md", "nothing\n")
    code, _, err = _run(["--public", str(pub)], capsys)
    assert code == 2
    assert "projects" in err


def test_missing_named_owner_file_exits_2(repo, capsys):
    pub = _write(repo / "pub.md", "nothing\n")
    code, _, err = _run(["--public", str(pub), "--owner-file", str(repo / "nope.md")], capsys)
    assert code == 2
    assert "owner file missing or unreadable" in err


def test_missing_public_file_exits_2(repo, capsys):
    code, _, err = _run(["--public", str(repo / "absent.md")], capsys)
    assert code == 2
    assert "file to scan missing or unreadable" in err


def test_zero_files_scanned_exits_2(repo, capsys):
    # A clean tree with nothing changed against origin/main: --changed finds no file.
    code, _, err = _run(["--changed"], capsys)
    assert code == 2
    assert "zero" in err.lower()


def test_no_source_given_is_usage_error(repo, capsys):
    with pytest.raises(SystemExit) as e:
        po.main([])
    assert e.value.code == 2


def test_binary_public_only_counts_as_zero_scanned(repo, capsys):
    pub = repo / "blob.bin"
    pub.write_bytes(b"\xff\xfe\x00\x01binary")
    code, _, _ = _run(["--public", str(pub)], capsys)
    assert code == 2


def test_binary_public_beside_text_is_listed_as_skipped(repo, capsys):
    blob = repo / "blob.bin"
    blob.write_bytes(b"\xff\xfe\x00\x01binary")
    pub = _write(repo / "pub.md", "plain\n")
    code, data = _groups(["--public", str(blob), str(pub)], capsys)
    assert code == 0
    assert data["skipped_binary"] == [str(blob)]
    assert data["public_files"] == [str(pub)]


def test_invalid_utf8_text_is_scanned_not_skipped(repo, capsys):
    pub = _write(repo / "pub.md", "plain\n")
    bad = repo / "latin.md"
    bad.write_bytes(b"caf\xe9 note\nquarterly widget audit trimmed\n")
    code, data = _groups(["--public", str(pub), str(bad)], capsys)
    assert code == 1
    assert data["skipped_binary"] == []
    assert [(g["public"], g["public_line"]) for g in data["groups"]] == [(str(bad), 2)]


def test_invalid_utf8_owner_file_is_read(repo, capsys):
    owner = repo / "data" / "latin.md"
    owner.write_bytes(b"caf\xe9 the harbor lamp was lit\n")
    pub = _write(repo / "pub.md", "so the harbor lamp was lit\n")
    code, data = _groups(["--public", str(pub), "--owner-file", str(owner)], capsys)
    assert code == 1


def test_unused_keep_is_named_on_stderr_in_json_mode(repo, capsys):
    pub = _write(repo / "pub.md", "quarterly widget audit trimmed\n")
    code, out, err = _run(["--public", str(pub), "--keep", f"{pub}:1:deadbeef", "--json"], capsys)
    assert code == 1
    assert f"--keep matched no group: {pub}:1:deadbeef" in err


def test_count_line_states_its_reach(repo, capsys):
    blob = repo / "blob.bin"
    blob.write_bytes(b"\xff\xfe\x00\x01binary")
    pub = _write(repo / "pub.md", "one two three four five\n")
    code, out, err = _run(["--public", str(blob), str(pub)], capsys)
    assert code == 0
    assert ("scope: files given to scan | population 2 | included 1 | "
            "excluded: binary (NUL byte) 1") in err
    assert "4-word windows compared 2 against" in err
    assert "in 3 owner files | groups 0 | kept 0" in err


def test_binary_owner_file_exits_2(repo, capsys):
    owner = repo / "data" / "blob.bin"
    owner.write_bytes(b"\xff\xfe\x00\x01binary")
    pub = _write(repo / "pub.md", "plain\n")
    code, _, err = _run(["--public", str(pub), "--owner-file", str(owner)], capsys)
    assert code == 2
    assert "binary (holds a NUL byte)" in err


def test_run_from_a_subdirectory_reads_owner_files_from_the_top(repo, capsys, monkeypatch):
    sub = repo / "deep" / "er"
    sub.mkdir(parents=True)
    _write(sub / "pub.md", "quarterly widget audit trimmed\n")
    monkeypatch.chdir(sub)
    code, data = _groups(["--public", "pub.md"], capsys)
    assert code == 1
    assert data["owner_files"] == 3


def test_outside_a_git_repo_owner_files_come_from_cwd(tmp_path, capsys, monkeypatch):
    plain = tmp_path / "plain"
    _owner_tree(plain)
    _write(plain / "pub.md", "short walk to the bakery\n")
    monkeypatch.chdir(plain)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    code, data = _groups(["--public", "pub.md"], capsys)
    assert code == 1
    assert data["groups"][0]["owner"] == str(plain / "data" / "goals.md")


# ---------------------------------------------------------------- --changed

def test_changed_takes_modified_untracked_and_committed_skips_ignored(repo, capsys):
    shared = "quarterly widget audit trimmed\n"
    _write(repo / "README.md", "readme now says " + shared)           # uncommitted modified
    _write(repo / "newdir" / "untracked.py", "# " + shared)            # untracked, in a new dir
    _write(repo / "ignored" / "skip.md", shared)                        # ignored
    _write(repo / "committed.md", shared)                               # committed on branch
    _git(repo, "add", "committed.md")
    _git(repo, "commit", "-q", "-m", "add committed")
    code, data = _groups(["--changed"], capsys)
    assert code == 1
    hit = sorted({g["public"] for g in data["groups"]})
    assert hit == ["README.md", "committed.md", "newdir/untracked.py"]
    assert data["files_scanned"] == 3


def test_changed_skips_deleted_file(repo, capsys):
    (repo / "README.md").unlink()
    _write(repo / "other.md", "plain text only\n")
    code, data = _groups(["--changed"], capsys)
    assert data["files_scanned"] == 1
    assert code == 0


def test_changed_handles_a_rename(repo, capsys):
    _git(repo, "mv", "README.md", "RENAMED.md")
    code, data = _groups(["--changed"], capsys)
    assert data["files_scanned"] == 1
    assert data["public_files"] == ["RENAMED.md"]


def test_changed_takes_a_committed_rename_with_edits(repo, capsys):
    _write(repo / "other.md", "plain text only\n")
    _git(repo, "add", "other.md")
    _git(repo, "commit", "-q", "-m", "other")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    _write(repo / "README.md", "line one of a long file\n" * 20)
    _git(repo, "commit", "-q", "-am", "long readme")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    _git(repo, "mv", "README.md", "MOVED.md")
    with open(repo / "MOVED.md", "a", encoding="utf-8") as f:
        f.write("quarterly widget audit trimmed\n")
    _write(repo / "side.md", "plain side text\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "rename with an edit")
    code, data = _groups(["--changed"], capsys)
    assert code == 1
    assert sorted(data["public_files"]) == ["MOVED.md", "side.md"]
    assert [g["public"] for g in data["groups"]] == ["MOVED.md"]


def test_changed_takes_a_committed_non_ascii_path(repo, capsys):
    _write(repo / "caf\u00e9.md", "quarterly widget audit trimmed\n")
    _write(repo / "side.md", "plain side text\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "non-ascii name")
    code, data = _groups(["--changed"], capsys)
    assert code == 1
    assert sorted(data["public_files"]) == ["caf\u00e9.md", "side.md"]


def test_line_numbers_do_not_drift_after_a_long_lowercase_character(repo, capsys):
    # U+0130 lowercases to two code points; lines must still come from the original text.
    pub = _write(repo / "pub.md",
                 "\u0130" * 40 + "\nquarterly widget audit trimmed\n\n\n\n")
    code, data = _groups(["--public", str(pub)], capsys)
    assert code == 1
    assert data["groups"][0]["public_line"] == 2


def test_changed_without_origin_main_exits_2(repo, capsys):
    _git(repo, "update-ref", "-d", "refs/remotes/origin/main")
    _write(repo / "x.md", "text\n")
    code, _, err = _run(["--changed"], capsys)
    assert code == 2
    assert "failed (does origin/main resolve?)" in err


def test_linked_worktree_reads_owner_files_from_main_checkout(repo, tmp_path, capsys,
                                                               monkeypatch):
    wt = tmp_path / "wt"
    _git(repo, "worktree", "add", "-q", "-b", "side", str(wt))
    assert not (wt / "data").exists()
    _write(wt / "pub.md", "eleven spare cogs from the gearbox line\n")
    monkeypatch.chdir(wt)
    code, data = _groups(["--changed"], capsys)
    assert code == 1
    assert data["groups"][0]["public"] == "pub.md"
    owner = Path(data["groups"][0]["owner"])
    assert owner.resolve() == (repo / "data" / "projects" / "sample-project.md").resolve()


# ---------------------------------------------------------------- prompt file

def test_prompt_file_is_scanned(repo, capsys):
    prompt = _write(repo / "ignored" / "prompt.txt",
                    "Review this.\nThe goal: painting blue fences on sunny afternoons.\n")
    code, data = _groups(["--prompt-file", str(prompt)], capsys)
    assert code == 1
    assert data["groups"][0]["public"] == str(prompt)
    assert data["groups"][0]["public_line"] == 2


def test_prompt_and_public_combine(repo, capsys):
    prompt = _write(repo / "p.txt", "short walk to the bakery\n")
    pub = _write(repo / "pub.md", "quarterly widget audit trimmed\n")
    code, data = _groups(["--prompt-file", str(prompt), "--public", str(pub)], capsys)
    assert data["files_scanned"] == 2
    assert len(data["groups"]) == 2


# ---------------------------------------------------------------- denominators

def test_json_reports_denominators(repo, capsys):
    pub = _write(repo / "pub.md", "one two three four five\n")  # 5 words, 2 windows
    code, data = _groups(["--public", str(pub)], capsys)
    assert data["files_scanned"] == 1
    assert data["public_windows"] == 2
    assert data["owner_files"] == 3
    assert data["owner_windows"] > 0


# ---------------------------------------------------------------- writer guard

ALL_SHARED = ("quarterly widget audit trimmed eleven spare cogs from the gearbox line\n"
              "painting blue fences on sunny afternoons\nshort walk to the bakery\n")


@pytest.mark.parametrize("fmt", ["text", "json"])
def test_no_phrase_in_any_output(repo, capsys, fmt):
    pub = _write(repo / "pub.md", ALL_SHARED)
    argv = ["--public", str(pub)] + (["--json"] if fmt == "json" else [])
    code, out, err = _run(argv, capsys)
    assert code == 1
    blob = (out + err).lower()
    for phrase in OWNER_PHRASES:
        assert phrase not in blob
        # nor any 4-word slice of it
        ws = phrase.split()
        for i in range(len(ws) - 3):
            assert " ".join(ws[i:i + 4]) not in blob


def test_cli_entrypoint_runs(repo):
    pub = _write(repo / "pub.md", "quarterly widget audit trimmed\n")
    r = subprocess.run([sys.executable, str(REPO / "tools" / "phrase_overlap.py"),
                        "--public", str(pub)], cwd=repo, capture_output=True, text=True,
                       env={"PYTHONIOENCODING": "utf-8", "PATH": "/usr/bin:/bin"})
    assert r.returncode == 1
    assert "words=4" in r.stdout


def test_imports_as_part_of_the_tools_package():
    # Named here so mutation_check maps this file to the tool's sys.path line; the glob test
    # in test_shared_module_package_import.py names no tool.
    r = subprocess.run([sys.executable, "-c", "import tools.phrase_overlap"], cwd=REPO,
                       capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    assert r.returncode == 0, r.stderr[-800:]
