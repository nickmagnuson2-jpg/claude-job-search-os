"""The staged-draft artifact gate: a draft carrying an attachment or a non-bio link needs an
ARTIFACT: header that accounts for it.

Each test names the behaviour it protects: the attachment branch, the link branch, the bio
exemption, the CV exemption, both header forms, the log's reader_ask, and the entry point.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))

import check_draft_artifact as cda  # noqa: E402

SCRIPT = Path(cda.__file__).resolve()
BIO = ["bio-site.example.com", "github.com/casey-doe", "linkedin.com/in/casey-doe"]


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "tools").mkdir()
    (tmp_path / "output" / "acme").mkdir(parents=True)
    (tmp_path / "tools" / ".sent-artifact-bio.json").write_text(json.dumps({"bio_urls": BIO}))
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "profile.md").write_text("# Profile\n\n- **Name:** Casey Doe\n")
    return tmp_path


def draft(body="Hi Casey,\n\nThanks.\n", attach=(), artifact=None, subject="Quick note"):
    lines = ["TO: casey@acme.example", f"SUBJECT: {subject}"]
    lines += [f"ATTACH: {a}" for a in attach]
    if artifact is not None:
        lines.append(f"ARTIFACT: {artifact}")
    return "\n".join(lines) + "\nBODY:\n" + body


def log(repo, text, rel="output/acme/BUILD-LOG.md"):
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return rel


FILLED = 'reader: Casey Doe, VP Ops\nreader_ask: "Can you show me the intake?" (sources/jd.md:3)\n'


# --- what passes with no header ---------------------------------------------------------

def test_a_plain_text_draft_passes(repo):
    assert cda.decide(draft(), repo) is None


def test_the_bio_line_passes(repo):
    body = "Casey\nbio-site.example.com | github.com/casey-doe | linkedin.com/in/casey-doe\n"
    assert cda.decide(draft(body), repo) is None


def test_a_rendered_cv_attachment_passes(repo):
    (repo / "output" / "acme" / "102626-doe.pdf").write_bytes(b"%PDF")
    (repo / "output" / "acme" / "102626-doe.yaml").write_text("cv: {}")
    cv = repo / "output" / "acme" / "102626-doe.pdf"
    assert cda.decide(draft(attach=[str(cv)]), repo) is None


def test_a_file_that_only_shares_the_cv_name_blocks(repo):
    """699.F1: the CV pass checks the attached file, not just its name."""
    (repo / "output" / "acme" / "102626-doe.pdf").write_bytes(b"%PDF")
    (repo / "output" / "acme" / "102626-doe.yaml").write_text("cv: {}")
    assert cda.decide(draft(attach=["/tmp/other/102626-doe.pdf"]), repo)


# --- what needs a header ----------------------------------------------------------------

def test_an_attachment_with_no_header_blocks(repo):
    msg = cda.decide(draft(attach=["/tmp/planner.pdf"]), repo)
    assert msg and "BLOCKED check_draft_artifact" in msg and "/tmp/planner.pdf" in msg
    assert "no ARTIFACT: header" in msg


def test_a_cv_named_file_without_its_yaml_blocks(repo):
    (repo / "output" / "acme" / "102626-doe.pdf").write_bytes(b"%PDF")
    assert cda.decide(draft(attach=["/tmp/102626-doe.pdf"]), repo)


def test_a_custom_domain_link_blocks(repo):
    msg = cda.decide(draft("See https://acme-demo.example.app/plan for the plan.\n"), repo)
    assert msg and "acme-demo.example.app/plan" in msg


def test_a_path_on_a_bio_domain_blocks(repo):
    assert cda.decide(draft("The page: bio-site.example.com/regenerate/103\n"), repo)


def test_a_link_in_the_subject_blocks(repo):
    assert cda.decide(draft(subject="Plan at https://acme-demo.example.app"), repo)


def test_a_link_in_a_header_other_than_subject_is_not_read(repo):
    text = "TO: https://x.example.app\nSUBJECT: hi\nBODY:\nHi\n"
    assert cda.decide(text, repo) is None


def test_trailing_punctuation_does_not_make_a_second_link(repo):
    msg = cda.decide(draft("At https://acme.example.app/plan. And https://acme.example.app/plan\n"), repo)
    assert msg.count("acme.example.app/plan") == 1


# --- the header -------------------------------------------------------------------------

def test_none_with_a_reason_passes(repo):
    text = draft("The posting: https://jobs.acme.example/123\n", artifact="none (job posting link)")
    assert cda.decide(text, repo) is None


def test_none_without_a_reason_blocks(repo):
    text = draft("The posting: https://jobs.acme.example/123\n", artifact="none")
    assert "neither" in cda.decide(text, repo)


def test_none_with_an_empty_reason_blocks(repo):
    assert cda.decide(draft("https://jobs.acme.example/1\n", artifact="none ()"), repo)


def test_a_build_log_with_reader_ask_filled_passes(repo):
    rel = log(repo, FILLED)
    assert cda.decide(draft(attach=["/tmp/planner.pdf"], artifact=rel), repo) is None


def test_a_log_one_level_down_is_accepted(repo):
    rel = log(repo, FILLED, "output/acme/playbook/BUILD-LOG.md")
    assert cda.decide(draft(attach=["/tmp/p.pdf"], artifact=rel), repo) is None


def test_the_users_waiver_in_the_log_passes(repo):
    """build_check.WAIVED reads the waiver line; the line's wording is that pattern's."""
    rel = log(repo, "waived: nick 2026-10-26 (a page for family)\n")
    assert cda.decide(draft(attach=["/tmp/p.pdf"], artifact=rel), repo) is None


def test_a_log_without_reader_ask_blocks(repo):
    rel = log(repo, "# Build log\nreader: someone\n")
    assert "reader_ask is not filled" in cda.decide(draft(attach=["/tmp/p.pdf"], artifact=rel), repo)


def test_a_log_that_does_not_exist_blocks(repo):
    msg = cda.decide(draft(attach=["/tmp/p.pdf"], artifact="output/acme/BUILD-LOG.md"), repo)
    assert "does not exist" in msg


def test_a_path_that_is_not_a_build_log_blocks(repo):
    (repo / "output" / "acme" / "notes.md").write_text(FILLED)
    assert cda.decide(draft(attach=["/tmp/p.pdf"], artifact="output/acme/notes.md"), repo)


def test_the_last_artifact_header_is_the_one_read(repo):
    rel = log(repo, FILLED)
    text = draft(attach=["/tmp/p.pdf"], artifact=rel).replace(
        "ARTIFACT:", "ARTIFACT: none\nARTIFACT:", 1)
    assert cda.decide(text, repo) is None


def test_an_artifact_line_in_the_body_is_not_a_header(repo):
    text = draft("https://acme.example.app\nARTIFACT: none (x)\n")
    assert cda.decide(text, repo)


def test_headers_stop_at_body():
    text = "SUBJECT: hi\nATTACH: /a.pdf\nBODY:\nATTACH: /b.pdf\nSUBJECT: no\n"
    assert cda.headers(text) == (["/a.pdf"], [], " hi")


def test_the_first_subject_line_is_the_subject():
    assert cda.headers("SUBJECT: one\nSUBJECT: two\nBODY:\n")[2] == " one"


def test_an_empty_attach_line_is_ignored(repo):
    assert cda.decide("TO: x@acme.example\nATTACH:   \nBODY:\nHi\n", repo) is None


# --- the shipped entry point ------------------------------------------------------------
#
# The script is COPIED to a tmp tools/ folder so its DRAFT_FILE (beside the script) is a tmp
# file: these tests stage a blocking draft and must never touch the real
# tools/.pending-draft.txt. Every case stages a draft that WOULD block, so a branch that
# fails to return early is seen as an exit 2, not hidden by a missing draft.

OPEN = json.dumps({"tool_name": "Bash", "tool_input": {"command": "python3 tools/open_draft.py"}})


def _run(tmp_path, payload, staged=None, env_extra=None):
    tools = tmp_path / "hook" / "tools"
    tools.mkdir(parents=True, exist_ok=True)
    script = tools / SCRIPT.name
    script.write_text(SCRIPT.read_text(encoding="utf-8"), encoding="utf-8")
    if staged is not None:
        (tools / ".pending-draft.txt").write_text(staged, encoding="utf-8")
    env = {"PYTHONIOENCODING": "utf-8", "PATH": "/usr/bin:/bin",
           "PYTHONPATH": str(REPO_ROOT / "tools"), **(env_extra or {})}
    return subprocess.run([sys.executable, str(script)], input=payload, text=True,
                          capture_output=True, env=env, timeout=30)


BLOCKING = draft(attach=["/tmp/planner.pdf"])


def test_cli_blocks_open_draft_on_a_staged_attachment(tmp_path):
    r = _run(tmp_path, OPEN, BLOCKING)
    assert r.returncode == 2 and "BLOCKED check_draft_artifact" in r.stderr


def test_cli_ignores_a_command_that_is_not_open_draft(tmp_path):
    r = _run(tmp_path, json.dumps({"tool_name": "Bash", "tool_input": {"command": "ls"}}), BLOCKING)
    assert r.returncode == 0 and r.stderr == ""


def test_cli_override_allows(tmp_path):
    assert _run(tmp_path, OPEN, BLOCKING, {"DRAFT_OVERRIDE": "1"}).returncode == 0


def test_cli_fails_open_with_no_staged_draft(tmp_path):
    assert _run(tmp_path, OPEN).returncode == 0


def test_main_blocks_on_a_staged_draft_with_an_attachment(tmp_path, monkeypatch):
    staged = tmp_path / "draft.txt"
    staged.write_text(draft(attach=["/tmp/planner.pdf"]), encoding="utf-8")
    monkeypatch.setattr(cda, "DRAFT_FILE", staged)
    monkeypatch.setattr(cda, "read_hook_command", lambda: "python3 tools/open_draft.py")
    with pytest.raises(SystemExit) as e:
        cda.main()
    assert e.value.code == 2


def test_main_allows_a_clean_staged_draft(tmp_path, monkeypatch):
    staged = tmp_path / "draft.txt"
    staged.write_text(draft(), encoding="utf-8")
    monkeypatch.setattr(cda, "DRAFT_FILE", staged)
    monkeypatch.setattr(cda, "read_hook_command", lambda: "python3 tools/open_draft.py")
    with pytest.raises(SystemExit) as e:
        cda.main()
    assert e.value.code == 0


def test_main_fails_open_when_no_draft_is_staged(tmp_path, monkeypatch):
    monkeypatch.setattr(cda, "DRAFT_FILE", tmp_path / "missing.txt")
    monkeypatch.setattr(cda, "read_hook_command", lambda: "python3 tools/open_draft.py")
    with pytest.raises(SystemExit) as e:
        cda.main()
    assert e.value.code == 0


def test_a_log_for_another_reader_does_not_clear_the_draft(repo):
    rel = log(repo, 'reader: Jordan Roe, CTO\nreader_ask: "x y" (s)\n')
    msg = cda.decide(draft(attach=["/tmp/p.pdf"], artifact=rel), repo)
    assert msg and "whose reader is not the person" in msg


def test_the_reader_can_be_named_in_the_greeting(repo):
    rel = log(repo, FILLED)
    text = draft("Hi Casey,\n\nHere it is.\n", attach=["/tmp/p.pdf"], artifact=rel).replace(
        "TO: casey@acme.example", "TO: ops@acme.example")
    assert cda.decide(text, repo) is None


def test_a_log_with_no_reader_line_does_not_clear_the_draft(repo):
    rel = log(repo, 'reader_ask: "x y" (s)\n')
    assert cda.decide(draft(attach=["/tmp/p.pdf"], artifact=rel), repo)


def test_a_first_name_inside_another_word_does_not_match(repo):
    """grok, 2026-10-26: a log for Dan must not clear a draft to jordan@."""
    rel = log(repo, 'reader: Dan Quillon, CTO\nreader_ask: "x y" (s)\n')
    text = draft("Hi Jordan,\n", attach=["/tmp/p.pdf"], artifact=rel).replace(
        "TO: casey@acme.example", "TO: jordan@acme.example")
    assert cda.decide(text, repo)


def test_the_last_name_also_matches(repo):
    rel = log(repo, 'reader: Michael Example, CEO\nreader_ask: "x y" (s)\n')
    text = draft("Hi Mike,\n", attach=["/tmp/p.pdf"], artifact=rel).replace(
        "TO: casey@acme.example", "TO: m.example@acme.example")
    assert cda.decide(text, repo) is None


GROUP = ('reader: Northwind interviewers (Casey Doe, VP Ops; two role-players)\n'
         'reader_names: Casey Doe, Jordan Roe, Riley Poe\n'
         'reader_ask: "x y" (s)\n')


def test_a_group_log_clears_a_draft_to_any_named_reader(repo):
    """2026-10-27: a group reader line starts with the company name, so the first two words
    never matched a person and every follow-up to the other readers was blocked."""
    rel = log(repo, GROUP)
    text = draft("Hi Jordan and Riley,\n", attach=["/tmp/p.pdf"], artifact=rel).replace(
        "TO: casey@acme.example", "TO: jordan@acme.example, riley@acme.example")
    assert cda.decide(text, repo) is None


def test_a_group_log_still_blocks_a_reader_it_does_not_name(repo):
    rel = log(repo, GROUP)
    text = draft("Hi Sam,\n", attach=["/tmp/p.pdf"], artifact=rel).replace(
        "TO: casey@acme.example", "TO: sam@acme.example")
    msg = cda.decide(text, repo)
    assert msg and "whose reader is not the person" in msg


def test_reader_names_replaces_the_first_two_words(repo):
    """The company words at the start of a group reader line are not names."""
    rel = log(repo, GROUP)
    text = draft("Hi team,\n", attach=["/tmp/p.pdf"], artifact=rel).replace(
        "TO: casey@acme.example", "TO: interviewers@acme.example")
    assert cda.decide(text, repo)


def test_an_empty_reader_names_line_falls_back_to_the_reader_line(repo):
    rel = log(repo, FILLED + "reader_names:\n")
    assert cda.decide(draft(attach=["/tmp/p.pdf"], artifact=rel), repo) is None


def test_none_does_not_clear_an_attached_file(repo):
    """Round 12, 2026-10-26: `none (<reason>)` is for plain links; a file needs its log."""
    msg = cda.decide(draft(attach=["/tmp/planner.pdf"], artifact="none (job posting link)"), repo)
    assert msg and "covers links only" in msg


def test_none_still_clears_a_link_next_to_a_rendered_cv(repo):
    (repo / "output" / "acme" / "102626-doe.pdf").write_bytes(b"%PDF")
    (repo / "output" / "acme" / "102626-doe.yaml").write_text("cv: {}")
    text = draft("Posting: https://jobs.acme.example/1\n",
                 attach=[str(repo / "output" / "acme" / "102626-doe.pdf")],
                 artifact="none (job posting link)")
    assert cda.decide(text, repo) is None



# --- review round 1 (2026-10-27, runs 734/735) -------------------------------------------

def test_an_unfilled_reader_names_placeholder_falls_back_to_the_reader_line(repo):
    """735.F1: the template's placeholder words ('may go to') matched the TO: label."""
    rel = log(repo, FILLED + "reader_names: <First Last, First Last; every person a send from "
                             "this build may go to; omit for one reader>\n")
    text = draft("Hi Sam,\n", attach=["/tmp/p.pdf"], artifact=rel).replace(
        "TO: casey@acme.example", "TO: sam@other.example")
    assert cda.decide(text, repo)
    assert cda.decide(draft(attach=["/tmp/p.pdf"], artifact=rel), repo) is None


def test_the_to_label_itself_never_counts_as_a_name(repo):
    rel = log(repo, 'reader: To Whom, CEO\nreader_ask: "x y" (s)\n')
    text = draft("Hi Sam,\n", attach=["/tmp/p.pdf"], artifact=rel).replace(
        "TO: casey@acme.example", "TO: sam@other.example")
    assert cda.decide(text, repo)


def test_a_named_reader_plus_an_outsider_blocks(repo):
    """734.F1 / 735.F2: every recipient must be a named reader."""
    rel = log(repo, GROUP)
    text = draft("Hi Jordan and Sam,\n", attach=["/tmp/p.pdf"], artifact=rel).replace(
        "TO: casey@acme.example", "TO: jordan@acme.example, sam@other.example")
    msg = cda.decide(text, repo)
    assert msg and "whose reader is not the person" in msg


def test_a_single_unnamed_address_still_clears_on_the_greeting(repo):
    rel = log(repo, GROUP)
    text = draft("Hi Riley,\n", attach=["/tmp/p.pdf"], artifact=rel).replace(
        "TO: casey@acme.example", "TO: team-inbox@acme.example")
    assert cda.decide(text, repo) is None


def test_two_unnamed_addresses_do_not_clear_on_the_greeting(repo):
    rel = log(repo, GROUP)
    text = draft("Hi Riley,\n", attach=["/tmp/p.pdf"], artifact=rel).replace(
        "TO: casey@acme.example", "TO: team-inbox@acme.example, sam@other.example")
    assert cda.decide(text, repo)


def test_a_display_name_in_the_to_line_counts(repo):
    rel = log(repo, GROUP)
    text = draft("Hello,\n", attach=["/tmp/p.pdf"], artifact=rel).replace(
        "TO: casey@acme.example", "TO: Jordan Roe <jr@acme.example>, Riley Poe <rp@acme.example>")
    assert cda.decide(text, repo) is None


def test_an_outsider_on_cc_blocks(repo):
    """737.F4: CC recipients are recipients."""
    rel = log(repo, GROUP)
    text = draft("Hi Jordan,\n", attach=["/tmp/p.pdf"], artifact=rel).replace(
        "TO: casey@acme.example", "TO: jordan@acme.example\nCC: sam@other.example")
    assert cda.decide(text, repo)


def test_a_named_reader_on_cc_passes(repo):
    rel = log(repo, GROUP)
    text = draft("Hi Jordan,\n", attach=["/tmp/p.pdf"], artifact=rel).replace(
        "TO: casey@acme.example", "TO: jordan@acme.example\nCC: riley@acme.example")
    assert cda.decide(text, repo) is None


def test_a_cc_line_in_the_body_is_not_a_recipient(repo):
    rel = log(repo, GROUP)
    text = draft("Hi Jordan,\nCC: sam@other.example\n", attach=["/tmp/p.pdf"], artifact=rel).replace(
        "TO: casey@acme.example", "TO: jordan@acme.example")
    assert cda.decide(text, repo) is None


def test_loading_the_hook_does_not_load_gmail_fetch_or_bs4():
    """The hook runs on EVERY Bash call; only a staged draft needs sent_artifact_check, whose
    import chain (gmail_fetch -> bs4) cost 61 of the hook's ~105 ms (2026-11-16 telemetry,
    output/infra-backlog/111626-telemetry/111626-synthesis.md). Loading the module must not pull it in."""
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import check_draft_artifact; "
            "print(sorted(m for m in ('sent_artifact_check', 'gmail_fetch', 'bs4') if m in sys.modules))")
    out = subprocess.run([sys.executable, "-c", code, str(SCRIPT.parent)],
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "[]"


def test_the_entry_point_on_a_non_draft_command_does_not_load_gmail_fetch():
    """The common path: an ordinary Bash command reaches main() and must exit 0 without the
    import chain. The payload goes in on the process's real stdin, as Claude Code sends it:
    a StringIO swapped into sys.stdin has no fileno, so the hook could not read the command,
    treated it as unknown and read the user's REAL staged draft (S3 fresh-clone run, 2026-11-29:
    red whenever tools/.pending-draft.txt existed)."""
    code = ("import sys, runpy; sys.path.insert(0, sys.argv[1]);\n"
            "try:\n    runpy.run_path(sys.argv[1] + '/check_draft_artifact.py', run_name='__main__')\n"
            "except SystemExit as e:\n    assert not e.code, e.code\n"
            "print(sorted(m for m in ('sent_artifact_check', 'gmail_fetch', 'bs4') if m in sys.modules))")
    payload = json.dumps({"tool_name": "Bash", "hook_event_name": "PreToolUse",
                          "tool_input": {"command": "ls"}})
    out = subprocess.run([sys.executable, "-c", code, str(SCRIPT.parent)], input=payload,
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip().splitlines()[-1] == "[]"


# --- SU-14 (second-user audit): the user's own profile links are bio links ---------------

@pytest.fixture
def new_user(tmp_path: Path) -> Path:
    """A fresh clone: no tools/.sent-artifact-bio.json, a profile with her own links."""
    (tmp_path / "tools").mkdir()
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "profile.md").write_text(
        "# Profile\n\n- **Name:** Robin Roe\n"
        "- **LinkedIn:** https://www.linkedin.com/in/robin-roe-example/\n"
        "- **GitHub:** github.com/robin-roe-example\n", encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize("link", ["https://www.linkedin.com/in/robin-roe-example",
                                  "linkedin.com/in/robin-roe-example/",
                                  "https://github.com/robin-roe-example"])
def test_her_own_profile_link_passes_without_a_bio_file(new_user, link):
    assert cda.decide(draft(f"Robin\n{link}\n"), new_user) is None


def test_a_different_linkedin_profile_still_blocks(new_user):
    assert cda.decide(draft("See linkedin.com/in/someone-else-example\n"), new_user)


def test_a_path_under_her_profile_link_still_blocks(new_user):
    """Exact match only, as for the bio file: a post under the profile is an artifact."""
    assert cda.decide(
        draft("Post: linkedin.com/in/robin-roe-example/recent-activity\n"), new_user)


def test_no_profile_means_no_profile_links(tmp_path):
    (tmp_path / "tools").mkdir()
    assert cda.decide(draft("linkedin.com/in/robin-roe-example\n"), tmp_path)


def test_the_bio_file_and_the_profile_are_both_read(new_user):
    (new_user / "tools" / ".sent-artifact-bio.json").write_text(
        json.dumps({"bio_urls": ["bio-site.example.com"]}))
    body = "bio-site.example.com | linkedin.com/in/robin-roe-example\n"
    assert cda.decide(draft(body), new_user) is None


def test_a_profile_field_that_is_not_a_link_adds_no_bio_link(tmp_path):
    """Only a value that looks like a URL (a dot, no spaces) becomes a bio link: a
    placeholder sentence or an empty field must not widen the exemption."""
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "profile.md").write_text(
        "# Profile\n\n- **LinkedIn:** will add later\n"
        "- **GitHub:** github.com/robin-roe-example\n", encoding="utf-8")
    assert cda.profile_bio(tmp_path) == {cda_normalize("github.com/robin-roe-example")}


def cda_normalize(url):
    from sent_artifact_check import normalize_url
    return normalize_url(url)


# --- Fable run 8 F1: the profile lines come from the /import-cv template ------------------

IMPORT_CV = REPO_ROOT / ".claude" / "skills" / "import-cv" / "SKILL.md"
HER_LINK = "https://www.linkedin.com/in/robin-roe-example/"


def _template_line(label: str) -> str:
    """The `- **<label>:**` line of the /import-cv profile template."""
    lines = [l for l in IMPORT_CV.read_text(encoding="utf-8").splitlines()
             if l.startswith(f"- **{label}:**")]
    assert len(lines) == 1, (label, lines)
    return lines[0]


def _profile_from_template(tmp_path: Path, linkedin: str | None) -> Path:
    """A profile as /import-cv writes it: the LinkedIn line filled from the CV, or left as
    the template's TODO when the CV has no link."""
    _template_line("LinkedIn")
    line = f"- **LinkedIn:** {linkedin or '<!-- TODO: Add LinkedIn URL -->'}"
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "profile.md").write_text(
        f"# Profile\n\n- **Name:** Robin Roe\n{line}\n", encoding="utf-8")
    return tmp_path


def test_the_import_cv_template_writes_the_link_lines():
    for label in ("LinkedIn", "GitHub"):
        assert "TODO" in _template_line(label), label


def test_her_link_from_an_import_cv_profile_passes(tmp_path):
    root = _profile_from_template(tmp_path, HER_LINK)
    assert cda.decide(draft(f"Robin\n{HER_LINK}\n"), root) is None


def test_without_the_profile_line_the_block_names_it(tmp_path):
    root = _profile_from_template(tmp_path, None)
    msg = cda.decide(draft(f"Robin\n{HER_LINK}\n"), root)
    assert msg and "data/profile.md" in msg and "- **LinkedIn:**" in msg, msg


# --- Fable run 8 F2: a linked worktree reads the main checkout's profile ------------------

def test_a_linked_worktree_reads_the_main_checkouts_profile(tmp_path):
    """The profile is gitignored and lives in the main checkout only, so the hook run from a
    linked worktree's tools/ must read it there, as check_prep_doc does."""
    import os
    import shutil
    main = tmp_path / "main"
    (main / ".git" / "worktrees" / "wt").mkdir(parents=True)
    _profile_from_template(main, HER_LINK)
    wt = tmp_path / "wt"
    shutil.copytree(SCRIPT.parent, wt / "tools", ignore=shutil.ignore_patterns("__pycache__", ".*"))
    (wt / ".git").write_text(f"gitdir: {main / '.git' / 'worktrees' / 'wt'}\n", encoding="utf-8")
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import check_draft_artifact as c; "
            "print(c.decide(sys.stdin.read()))")
    r = subprocess.run([sys.executable, "-c", code, str(wt / "tools")],
                       input=draft(f"Robin\n{HER_LINK}\n"), capture_output=True, text=True,
                       timeout=60, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    assert r.returncode == 0 and r.stdout.strip() == "None", (r.stdout, r.stderr)


# --- Fable run 9 F1: only the profile and the bio file come from the main checkout --------

def _linked_worktree(tmp_path: Path) -> tuple[Path, Path]:
    """main/ with a .git dir and wt/ whose .git file points at it, the hook copied to wt/tools."""
    import shutil
    main, wt = tmp_path / "main", tmp_path / "wt"
    (main / ".git" / "worktrees" / "wt").mkdir(parents=True)
    shutil.copytree(SCRIPT.parent, wt / "tools", ignore=shutil.ignore_patterns("__pycache__", ".*"))
    (wt / ".git").write_text(f"gitdir: {main / '.git' / 'worktrees' / 'wt'}\n", encoding="utf-8")
    return main, wt


def _decide_from(wt: Path, content: str) -> str:
    import os
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import check_draft_artifact as c; "
            "print(c.decide(sys.stdin.read()))")
    r = subprocess.run([sys.executable, "-c", code, str(wt / "tools")], input=content,
                       capture_output=True, text=True, timeout=60,
                       env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def test_a_build_log_in_the_worktree_clears_a_draft_staged_there(tmp_path):
    main, wt = _linked_worktree(tmp_path)
    rel = log(wt, FILLED)
    assert _decide_from(wt, draft(attach=["/tmp/p.pdf"], artifact=rel)) == "None"


def test_a_filled_log_in_main_does_not_clear_an_unfilled_worktree_log(tmp_path):
    main, wt = _linked_worktree(tmp_path)
    log(main, FILLED)
    rel = log(wt, "# Build log\nreader: Casey Doe\n")
    assert _decide_from(wt, draft(attach=["/tmp/p.pdf"], artifact=rel)) != "None"


def _cv_in(root: Path) -> Path:
    """A rendered CV for the profile name Casey Doe (stem 'doe'), PDF with its RenderCV YAML."""
    (root / "output" / "acme").mkdir(parents=True, exist_ok=True)
    (root / "output" / "acme" / "102626-doe.yaml").write_text("cv: {}")
    cv = root / "output" / "acme" / "102626-doe.pdf"
    cv.write_bytes(b"%PDF")
    return cv


def test_a_rendered_cv_built_in_the_worktree_passes_with_the_profile_in_main(tmp_path):
    """Fable run 10 F1: the CV name comes from the main checkout's profile (gitignored, the
    only copy); the CV itself is found under the draft's own tree."""
    main, wt = _linked_worktree(tmp_path)
    (main / "data").mkdir()
    (main / "data" / "profile.md").write_text("# Profile\n\n- **Name:** Casey Doe\n")
    cv = _cv_in(wt)
    assert _decide_from(wt, draft(attach=[str(cv)])) == "None"


def test_a_profile_only_in_the_worktree_does_not_name_the_cv(tmp_path):
    """The CV name is read where the profile and bio file are read, the main checkout, so a
    stray worktree copy of data/profile.md does not excuse an attachment (run 10 F1)."""
    main, wt = _linked_worktree(tmp_path)
    (wt / "data").mkdir()
    (wt / "data" / "profile.md").write_text("# Profile\n\n- **Name:** Casey Doe\n")
    cv = _cv_in(wt)
    out = _decide_from(wt, draft(attach=[str(cv)]))
    assert out.startswith("BLOCKED check_draft_artifact") and "102626-doe.pdf" in out, out
