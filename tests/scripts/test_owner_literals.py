"""facts.py owner-literals: the owner's identity literals in tracked public files.

The suite runs in a worktree with no data/, so this test builds its own git repo with a
fixture profile and a planted tracked file carrying the fixture's tokens: the check must
fail on the plant every run, which proves the wiring. The real-token run is the named
command `facts.py owner-literals` against the real profile, recorded in the run's
fresh-clone report (repo-anonymize.md, step 1). Every name here is a placeholder.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))
import facts  # noqa: E402

SCRIPT = REPO / "tools" / "facts.py"
PROFILE = ("# Profile\n\n- **Name:** Robin Quillfeather\n- **E-Mail:** robin.q@example.org\n"
           "- **Mobile:** +1 (555) 010-7788\n"
           "- **LinkedIn:** https://www.linkedin.com/in/robin-quill-xyz/\n")


def git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                   env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})


def make(tmp_path, files: dict, profile: str | None = PROFILE) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q")
    if profile is not None:
        (root / "data").mkdir()
        (root / "data/profile.md").write_text(profile)
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        git(root, "add", rel)
    return root


def run(root, *args):
    r = subprocess.run([sys.executable, str(SCRIPT), "--repo-root", str(root),
                        "owner-literals", "--full", *args], capture_output=True, text=True,
                       env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    return r, (json.loads(r.stdout) if r.stdout.strip().startswith("{") else None)


CLEAN = {"tools/a.py": "# ask the user\nx = 1\n", ".claude/skills/s/SKILL.md": "Ask the user.\n"}


def test_clean_tree_passes(tmp_path):
    r, rep = run(make(tmp_path, CLEAN))
    assert r.returncode == 0, r.stdout + r.stderr
    assert rep["counted"] == 0 and rep["files"] == 2 and rep["tokens"] >= 4


@pytest.mark.parametrize("line,kind", [
    ("ask Robin first", "name-part"),
    ("QUILLFEATHER wrote this", "name-part"),
    ("by Robin Quillfeather", "full-name"),
    ("mail robin.q@example.org", "email"),
    ("call +1 (555) 010-7788", "number"),
    ("see linkedin.com/in/robin-quill-xyz", "handle"),
    ("principal = 'robin'", "name-part"),
    ("count Robin-words only", "name-part"),
    ("--robin-deferred flag", "name-part"),
])
def test_a_planted_literal_fails_the_check(tmp_path, line, kind):
    root = make(tmp_path, {**CLEAN, "tools/b.py": f"# {line}\n"})
    r, rep = run(root)
    assert r.returncode == 1
    assert [(h["path"], h["line"], h["kind"]) for h in rep["hits"]][0] == ("tools/b.py", 1, kind)


def test_the_report_never_prints_the_token(tmp_path):
    root = make(tmp_path, {**CLEAN, "tools/b.py": "# Robin Quillfeather\n"})
    r, _ = run(root)
    assert "Quillfeather" not in r.stdout and "Robin" not in r.stdout


@pytest.mark.parametrize("line", ["robinwood lane", "a quillfeathers b", "robin@example.com",
                                  "xrobin y"])
def test_only_whole_tokens_match(tmp_path, line):
    root = make(tmp_path, {"tools/b.py": f"# {line}\n"})
    r, rep = run(root)
    assert rep["counted"] == 0, rep["hits"]


def test_untracked_files_are_not_checked(tmp_path):
    root = make(tmp_path, CLEAN)
    (root / "tools/untracked.py").write_text("# Robin\n")
    r, rep = run(root)
    assert r.returncode == 0, rep["hits"]


@pytest.mark.parametrize("rel", ["docs/x.md", "README.md", "framework/a.md", "tests/t.py",
                                 ".gitignore"])
def test_every_tracked_file_is_checked_by_default(tmp_path, rel):
    # The census covers every tracked file, not tools/ and .claude/skills/ only (S1 item 4;
    # Fable brief r1 F9): a planted token in docs/ failed nothing before.
    root = make(tmp_path, {**CLEAN, rel: "Robin\n"})
    r, rep = run(root)
    assert r.returncode == 1, rep
    assert [h["path"] for h in rep["hits"]] == [rel]
    top = rel.split("/")[0] + "/" if "/" in rel else rel
    assert rep["by_tree"][top] == 1


def test_a_named_tree_still_narrows_the_run(tmp_path):
    root = make(tmp_path, {**CLEAN, "docs/x.md": "Robin\n"})
    r, rep = run(root, "--tree", "docs/")
    assert r.returncode == 1 and rep["by_tree"] == {"docs/": 1}
    r, rep = run(root, "--tree", "tools/")
    assert r.returncode == 0, rep["hits"]


def test_an_allowlisted_file_is_reported_but_does_not_fail(tmp_path):
    allow = {"files": [{"path": "tools/b.py", "reason": "guarded; change staged",
                        "owner": "S9"}]}
    root = make(tmp_path, {**CLEAN, "tools/b.py": "# Robin\n",
                           "tools/owner-literals-allow.json": json.dumps(allow)})
    r, rep = run(root)
    assert r.returncode == 0, r.stdout + r.stderr
    assert rep["counted"] == 0 and rep["allowed"] == 1 and rep["allowed_files"] == ["tools/b.py"]


@pytest.mark.parametrize("entry", [{"path": "tools/b.py", "reason": "", "owner": "S9"},
                                   {"path": "tools/b.py", "reason": "x"},
                                   {"path": "", "reason": "x", "owner": "S9"}])
def test_an_allow_entry_without_reason_or_owner_is_an_error(tmp_path, entry):
    root = make(tmp_path, {**CLEAN, "tools/b.py": "# Robin\n",
                           "tools/owner-literals-allow.json": json.dumps({"files": [entry]})})
    r, _ = run(root)
    assert r.returncode == 2
    assert "reason and owner" in r.stderr


def test_a_stale_allow_entry_fails(tmp_path):
    allow = {"files": [{"path": "tools/a.py", "reason": "was guarded", "owner": "S9"}]}
    root = make(tmp_path, {**CLEAN, "tools/owner-literals-allow.json": json.dumps(allow)})
    r, rep = run(root)
    assert r.returncode == 1 and rep["stale_allow"] == ["tools/a.py"]


@pytest.mark.parametrize("profile", [None, "# Profile\n\nno name line\n"])
def test_no_profile_or_no_name_refuses_never_passes(tmp_path, profile):
    root = make(tmp_path, {**CLEAN, "tools/b.py": "# Robin\n"}, profile=profile)
    r, _ = run(root)
    assert r.returncode == 2
    assert r.stdout.strip() == ""


def test_tokens_come_from_the_profile_fields():
    toks = facts.owner_tokens(PROFILE)
    assert toks[0] == "Robin Quillfeather"
    assert set(toks) == {"Robin Quillfeather", "Robin", "Quillfeather", "robin.q@example.org",
                         "+1 (555) 010-7788", "robin-quill-xyz", "robinquillfeather"}



def test_the_joined_name_is_a_token(tmp_path):
    root = make(tmp_path, {**CLEAN, "tools/b.py": "LABEL = 'com.robinquillfeather.jobs'\n"})
    r, rep = run(root)
    assert r.returncode == 1 and rep["hits"][0]["path"] == "tools/b.py"


# ---------------------------------------------------------------- owner header fields

def owner(root):
    r = subprocess.run([sys.executable, str(SCRIPT), "--repo-root", str(root), "owner"],
                       capture_output=True, text=True, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    return r, (json.loads(r.stdout) if r.returncode == 0 else None)


def test_owner_header_fields_come_from_the_profile(tmp_path):
    root = make(tmp_path, {}, profile=PROFILE + "- **Location:** New York, NY. Open to hybrid.\n"
                                    "- **GitHub:** github.com/rq-builds\n")
    r, o = owner(root)
    assert r.returncode == 0, r.stderr
    assert o == {"name": "Robin Quillfeather", "header_name": "ROBIN QUILLFEATHER",
                 "location": "New York, NY", "email": "robin.q@example.org",
                 "phone": "+1 (555) 010-7788", "linkedin": "robin-quill-xyz",
                 "github": "rq-builds", "cv_stem": "quillfeather",
                 "pdf_title": "Robin Quillfeather - CV"}


@pytest.mark.parametrize("profile", [None, "# Profile\n- **Location:** Boston, MA\n"])
def test_owner_refuses_without_a_name(tmp_path, profile):
    r, _ = owner(make(tmp_path, {}, profile=profile))
    assert r.returncode == 2 and r.stdout.strip() == ""


@pytest.mark.parametrize("name,stem", [("Pat Example", "example"), ("Pat O'Brien-Smith", "obrien-smith"),
                                       ("Cher", "cher"), ("", "")])
def test_cv_stem_is_the_surname(name, stem):
    assert facts.cv_stem(name) == stem


def test_profile_flag_reads_tokens_from_another_file(tmp_path):
    root = make(tmp_path, {**CLEAN, "tools/b.py": "# Robin\n"}, profile=None)
    other = tmp_path / "elsewhere.md"
    other.write_text(PROFILE)
    r, rep = run(root, "--profile", str(other))
    assert r.returncode == 1 and rep["hits"][0]["path"] == "tools/b.py"
    r, _ = run(root, "--profile", str(tmp_path / "missing.md"))
    assert r.returncode == 2



def test_the_allowlist_file_itself_is_scanned(tmp_path):
    """The allowlist is a tracked public file: a literal in it is a leak like any other
    (audit-pii semantic pass, 2026-11-28: launchd paths and owner fields named the owner)."""
    allow = {"files": [{"path": "tools/b.py", "reason": "names Robin", "owner": "S9"}]}
    root = make(tmp_path, {**CLEAN, "tools/b.py": "# Robin\n",
                           "tools/owner-literals-allow.json": json.dumps(allow)})
    r, rep = run(root)
    assert r.returncode == 1
    assert [h["path"] for h in rep["hits"]] == ["tools/owner-literals-allow.json"]


def test_an_allow_entry_may_be_a_glob(tmp_path):
    allow = {"files": [{"path": "tools/jobs/*.plist", "reason": "job labels", "owner": "owner"}]}
    root = make(tmp_path, {**CLEAN, "tools/jobs/a.plist": "<string>com.robinquillfeather.a</string>\n",
                           "tools/jobs/sub/b.plist": "<string>com.robinquillfeather.b</string>\n",
                           "tools/owner-literals-allow.json": json.dumps(allow)})
    r, rep = run(root)
    assert r.returncode == 0, rep
    assert rep["allowed"] == 2


def test_a_glob_entry_matching_no_hit_is_stale(tmp_path):
    allow = {"files": [{"path": "tools/jobs/*.plist", "reason": "job labels", "owner": "owner"}]}
    root = make(tmp_path, {**CLEAN, "tools/owner-literals-allow.json": json.dumps(allow)})
    r, rep = run(root)
    assert r.returncode == 1 and rep["stale_allow"] == ["tools/jobs/*.plist"]


# ---------------------------------------------------------------- mutation-survivor tests (S2, 2026-11-28)

def test_tokens_are_unique_even_when_a_handle_repeats_a_name_part():
    prof = "- **Name:** Robin Quillfeather\n- **GitHub:** github.com/robin\n"
    toks = facts.owner_tokens(prof)
    assert len(toks) == len({t.lower() for t in toks})
    assert [t.lower() for t in toks].count("robin") == 1


def test_not_a_git_repo_refuses(tmp_path):
    root = tmp_path / "plain"
    (root / "data").mkdir(parents=True)
    (root / "data/profile.md").write_text(PROFILE)
    r, _ = run(root)
    assert r.returncode == 2 and "git ls-files" in r.stderr


def test_a_tracked_binary_file_is_skipped_not_fatal(tmp_path):
    root = make(tmp_path, {**CLEAN, "tools/b.py": "# Robin\n"})
    (root / "tools/blob.bin").write_bytes(b"\xff\xfe\x00Robin\x80")
    git(root, "add", "tools/blob.bin")
    r, rep = run(root)
    assert r.returncode == 1 and [h["path"] for h in rep["hits"]] == ["tools/b.py"]


def test_keep_limits_the_listed_hits_without_full(tmp_path):
    root = make(tmp_path, {**CLEAN, "tools/b.py": "# Robin\n# Robin\n# Robin\n"})
    r = subprocess.run([sys.executable, str(SCRIPT), "--repo-root", str(root), "owner-literals",
                        "--keep", "1"], capture_output=True, text=True,
                       env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    rep = json.loads(r.stdout)
    assert rep["counted"] == 3 and len(rep["hits"]) == 1
    r = subprocess.run([sys.executable, str(SCRIPT), "--repo-root", str(root), "owner-literals"],
                       capture_output=True, text=True, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    assert len(json.loads(r.stdout)["hits"]) == 3   # the default keep is 20


def _sealed_layout(tmp_path):
    root = make(tmp_path, {**CLEAN}, profile=None)
    sealed = tmp_path / (root.name + "-sealed")
    sealed.mkdir()
    (sealed / "profile.md").write_text(PROFILE)
    return root, sealed / "profile.md"


def test_a_profile_in_the_sealed_sibling_is_refused(tmp_path):
    root, sealed_profile = _sealed_layout(tmp_path)
    r, _ = run(root, "--profile", str(sealed_profile))
    assert r.returncode == 2
    (root / "data").mkdir()
    (root / "data/profile.md").symlink_to(sealed_profile)
    r, _ = owner(root)
    assert r.returncode == 2


def test_main_returns_0_for_owner_and_owner_literals(tmp_path, capsys):
    root = make(tmp_path, {**CLEAN})
    assert facts.main(["--repo-root", str(root), "owner"]) == 0
    assert facts.main(["--repo-root", str(root), "owner-literals"]) == 0


def test_an_exact_entry_matches_a_path_with_glob_characters(tmp_path):
    """fnmatch reads '[1]' as a character class, so only the exact lookup covers it."""
    allow = {"files": [{"path": "tools/x[1].py", "reason": "guarded", "owner": "S9"}]}
    root = make(tmp_path, {**CLEAN, "tools/x[1].py": "# Robin\n",
                           "tools/owner-literals-allow.json": json.dumps(allow)})
    r, rep = run(root)
    assert r.returncode == 0, rep
    assert rep["allowed"] == 1


def test_full_lists_every_hit_past_the_default_keep(tmp_path):
    root = make(tmp_path, {**CLEAN, "tools/b.py": "# Robin\n" * 25})
    r, rep = run(root)                      # run() passes --full
    assert rep["counted"] == 25 and len(rep["hits"]) == 25


# ---------------------------------------------------------------- review round 1 (S2, 2026-11-28)

def _owner_of(tmp_path, profile):
    r, o = owner(make(tmp_path, {}, profile=profile))
    assert r.returncode == 0, r.stderr
    return o


@pytest.mark.parametrize("loc,want", [
    ("St. Louis, MO. Open to remote.", "St. Louis, MO"),          # 1753.F3 / 1749.F4 (P1 item 1)
    ("Ft. Worth, TX", "Ft. Worth, TX"),
    ("Washington, D.C. Hybrid only.", "Washington, D.C."),   # r2 1353 G4 F2: keeps its period
    ("New York, NY. Wants Manhattan.", "New York, NY"),
])
def test_location_keeps_abbreviations_and_drops_the_trailing_note(tmp_path, loc, want):
    o = _owner_of(tmp_path, f"- **Name:** Pat Example\n- **Location:** {loc}\n")
    assert o["location"] == want


@pytest.mark.parametrize("name,stem", [
    ("Pat Example, MBA", "example"), ("Pat Example PhD", "example"),     # 1748.F2 / 1753.F6 (item 2)
    ("Pat Example Jr.", "example"), ("Pat Example III", "example"),
    ("Dr. Pat Example, M.D.", "example"),
    ("Anna Müller", "muller"), ("José García", "garcia"),                # 1749.F9 (item 3)
])
def test_cv_stem_skips_credentials_and_folds_accents(name, stem):
    assert facts.cv_stem(name) == stem


def test_a_non_ascii_name_part_is_a_census_token(tmp_path):            # 1753.F4 / 1749.F2 (item 3)
    prof = "- **Name:** José García\n"
    root = make(tmp_path, {**CLEAN, "tools/b.py": "# ask José\n"}, profile=prof)
    r, rep = run(root)
    assert r.returncode == 1 and rep["hits"][0]["path"] == "tools/b.py"


def test_a_phone_line_is_a_census_token_like_mobile(tmp_path):         # 1749.F3 (item 4)
    prof = "- **Name:** Robin Quillfeather\n- **Phone:** +1 (555) 010-9999\n"
    assert "+1 (555) 010-9999" in facts.owner_tokens(prof)


def test_a_handle_drops_its_query_string(tmp_path):                    # 1753.F8 (item 5)
    o = _owner_of(tmp_path, "- **Name:** Pat Example\n"
                            "- **LinkedIn:** https://www.linkedin.com/in/pat-ex/?utm_source=x#top\n")
    assert o["linkedin"] == "pat-ex"
    assert "pat-ex" in facts.owner_tokens("- **Name:** Pat Example\n"
                                          "- **LinkedIn:** linkedin.com/in/pat-ex?x=1\n")


def test_no_name_line_refuses_even_with_other_tokens(tmp_path):       # 1753.F9 (item 6)
    root = make(tmp_path, {**CLEAN}, profile="# Profile\n- **E-Mail:** a@example.org\n")
    r, _ = run(root)
    assert r.returncode == 2 and "Name" in r.stderr


# ---------------------------------------------------------------- review round 2 (S2, 2026-11-28; org 1e ruling 14:05)

@pytest.mark.parametrize("loc,want", [
    ("Washington, D.C.", "Washington, D.C."),                         # G2 F6, G4 F2
    ("U.S. remote, based in Austin, TX", "U.S. remote, based in Austin, TX"),   # G1 F6
    ("New York, NY.", "New York, NY"),
])
def test_location_keeps_a_dotted_abbreviation_and_a_lowercase_continuation(tmp_path, loc, want):
    o = _owner_of(tmp_path, f"- **Name:** Pat Example\n- **Location:** {loc}\n")
    assert o["location"] == want


@pytest.mark.parametrize("name,stem", [
    ("Anna Weiß", "weiss"), ("Søren Møller", "moller"), ("Ewa Łaszczyk", "laszczyk"),   # G1 F2, G2 F2
    ("Pat Example V", "example"), ("Pat Example CFA", "example"),
    ("Иван Петров", "петров"), ("王 小明", "小明"),                                      # G4 F3
])
def test_cv_stem_folds_unfoldable_letters_and_is_never_empty(name, stem):
    assert facts.cv_stem(name) == stem


def test_owner_never_parses_an_address_and_says_location_is_missing(tmp_path):
    """r2 G1 F5 / G4 F1 F5, then r3 1416 G1 F1 (P0): an Address is a postal line; parsing it
    gave 'P.O.' as the CV location. Org 1e ruling 14:30: no Location -> empty, said loudly."""
    prof = ("- **Name:** Pat Example\n- **Address:** P.O. Box 123, Austin, TX\n"
            "- **E-Mail:** <!-- TODO: Add email -->\n- **Mobile:** <!-- TODO: Add phone -->\n")
    r, o = owner(make(tmp_path, {}, profile=prof))
    assert r.returncode == 0, r.stderr
    assert o["location"] == ""
    assert "no Location in profile; set Location: <City, ST>" in r.stderr
    assert o["email"] == "" and o["phone"] == ""


def test_owner_with_a_location_prints_no_location_note(tmp_path):
    r, o = owner(make(tmp_path, {}, profile="- **Name:** Pat Example\n- **Location:** Austin, TX\n"))
    assert r.returncode == 0 and o["location"] == "Austin, TX"
    assert "no Location" not in r.stderr


def test_a_todo_comment_is_not_a_census_token():                       # G4 F5
    toks = facts.owner_tokens("- **Name:** Pat Example\n- **E-Mail:** <!-- TODO: Add email -->\n")
    assert not any("TODO" in t for t in toks)


# ---------------------------------------------------------------- review round 3 (S2, 2026-11-28; org 1e ruling 14:30)

@pytest.mark.parametrize("loc,want", [
    ("Austin, TX. open to remote", "Austin, TX"),                      # r3 1416 G1 F3: a regression in 38da0640
    ("U.S. remote, based in Austin, TX", "U.S. remote, based in Austin, TX"),
])
def test_a_lowercase_word_continues_only_after_a_dotted_abbreviation(loc, want):
    assert facts._first_sentence(loc) == want


@pytest.mark.parametrize("name,stem", [
    ("Пётр Йорданов", "йорданов"),          # r3 G1 F2 / G3 F2: the letters are kept, not folded
    ("Leyla Əliyeva", "əliyeva"),            # r3 G1 F1 / G1 F4: a letter with no fold is kept
    ("Pat Buħagiar", "buħagiar"),
    ("Michael V", "v"),                      # r3 G1 F3: V is the surname when it is the second word
    ("Ana Đorđević", "dordevic"), ("Kari Bjørnæs", "bjornaes"),   # r3 G3 F4: every map entry
    ("Lena Œhler", "oehler"), ("Anna Þórsdóttir", "thorsdottir"),
    ("Jon Guðmundsson", "gudmundsson"), ("Ayşe Yıldız", "yildiz"),
])
def test_cv_stem_folds_per_letter_and_keeps_letters_with_no_fold(name, stem):
    assert facts.cv_stem(name) == stem


@pytest.mark.parametrize("name", ["?", "---", "..."])
def test_a_name_with_no_letters_is_refused_not_stemmed(tmp_path, name):   # r3 G1 F7
    r, _ = owner(make(tmp_path, {}, profile=f"- **Name:** {name}\n"))
    assert r.returncode == 2
    assert "no letters" in r.stderr


# ---------------------------------------------------------------- mutation survivors (S2, 2026-11-28; org 1e ruling 15:14)

def test_no_name_line_gives_no_empty_or_name_tokens():                   # mutant L509 IF_TRUE `if name:`
    assert facts.owner_tokens("- **E-Mail:** pat@example.org\n") == ["pat@example.org"]


def test_a_one_part_name_adds_no_joined_token():                         # mutant L522 IF_TRUE
    # 'Al.' is the name token; a bare 'al' would match every word 'al' in tracked files.
    assert facts.owner_tokens("- **Name:** Al.\n") == ["Al."]


def test_owner_names_the_missing_name_line(tmp_path):                    # mutant L538 IF_FALSE
    r, _ = owner(make(tmp_path, {}, profile="- **Location:** Austin, TX\n"))
    assert r.returncode == 2
    assert "no '- **Name:**' line" in r.stderr


def test_cv_stem_suffix_loop_is_bounded(tmp_path):                       # mutant L622 DROP_CALL timed out
    """Run in a subprocess with a timeout: a loop that stops popping must fail, not hang."""
    code = ("import sys; sys.path.insert(0, %r); import facts; "
            "print(facts.cv_stem('Pat Example Jr. III'))" % str(SCRIPT.parent))
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=20,
                       env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    assert r.returncode == 0 and r.stdout.strip() == "example"
