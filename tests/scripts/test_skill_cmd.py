"""Tests for tools/skill_cmd.py: named actions that start fixed programs with checked values.

Every program (gh, git, ffmpeg, whisper-cli, rendercv, pdftotext, open, lpr, bash) is a stub in a
temp folder at the front of PATH; each stub appends its argv to a log. A hostile value must be
refused (exit 2) with an empty log, so no program started. The network function is replaced too.
Placeholder names only.
"""
import os
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools import skill_cmd  # noqa: E402

PROGRAMS = ["gh", "git", "ffmpeg", "whisper-cli", "rendercv", "pdftotext", "open", "lpr", "bash"]


@pytest.fixture
def env(tmp_path, monkeypatch):
    bin_dir, log = tmp_path / "bin", tmp_path / "calls.log"
    bin_dir.mkdir()
    for prog in PROGRAMS:
        stub = bin_dir / prog
        stub.write_text(f'#!/bin/sh\necho "{prog} $*" >> "{log}"\n'
                        'case " $* " in *" remote "*) echo git@github.com:acme-org/widgets.git;; esac\n')
        stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
    root = tmp_path / "repo"
    (root / "output" / "acme").mkdir(parents=True)
    (root / "tools").mkdir()
    cache = tmp_path / "cache"
    cache.mkdir()
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(skill_cmd, "ROOT", root)
    monkeypatch.setattr(skill_cmd, "STREAM_CACHE", cache)
    monkeypatch.setattr(skill_cmd, "CLONE_BASE", tmp_path / "clones")
    (tmp_path / "clones").mkdir()
    posted = []
    monkeypatch.setattr(skill_cmd, "_post", lambda body: posted.append(body) or "{}")
    monkeypatch.setattr(skill_cmd.tempfile, "gettempdir", lambda: str(tmp_path / "scratch"))
    (tmp_path / "scratch").mkdir()

    class E:
        pass
    e = E()
    e.tmp, e.root, e.cache, e.log, e.posted = tmp_path, root, cache, log, posted
    e.calls = lambda: log.read_text().splitlines() if log.exists() else []
    return e


def refused(env, *argv):
    assert skill_cmd.main(list(argv)) == 2
    assert env.calls() == [] and env.posted == [], "a program started or the network was used"


HOSTILE = ["-x", "--help", "$(id)", "a;b", "a b", "`id`", "a|b", "", "a\nb", "../x", "a/../b"]


@pytest.mark.parametrize("action", ["repo-info", "repo-clone", "repo-clone-remove"])
@pytest.mark.parametrize("value", HOSTILE + ["acme/widgets/extra", "acme", "-acme/widgets", "acme/-widgets",
                                             "acme/wid$(id)", "ac me/widgets", "acme//widgets", "/widgets"])
def test_repo_actions_refuse_hostile_values(env, action, value):
    refused(env, action, value)


def test_repo_info_ordinary(env):
    assert skill_cmd.main(["repo-info", "acme-org/widgets.js"]) == 0
    calls = env.calls()
    assert calls[0] == "gh repo view acme-org/widgets.js"
    assert calls[2].startswith("gh api repos/acme-org/widgets.js/git/trees/HEAD?recursive=1")


def test_repo_clone_command(env):
    assert skill_cmd.main(["repo-clone", "acme-org/widgets"]) == 0
    dest = env.tmp / "clones" / "analyze-acme-org-widgets"
    assert env.calls() == [f"git clone --depth 1 https://github.com/acme-org/widgets {dest}"]


# ---- repo-clone-remove deletes only a clone repo-clone made (C-F2) ----
# These tests use the real git: the stub is taken off PATH and clones are made with git init.

def _git(*argv, cwd=None):
    import subprocess
    subprocess.run(["git", *argv], cwd=cwd, check=True, capture_output=True,
                   env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.test",
                        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.test"})


@pytest.fixture
def real_git(env):
    import shutil
    (env.tmp / "bin" / "git").unlink()
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    return env


def _make_clone(path, url):
    path.mkdir()
    _git("init", "-q", str(path))
    _git("-C", str(path), "remote", "add", "origin", url)
    (path / "f").write_text("x")


def test_remove_deletes_a_clone_whose_origin_is_the_one_repo_clone_uses(real_git):
    dest = real_git.tmp / "clones" / "analyze-acme-org-widgets"
    _make_clone(dest, "https://github.com/acme-org/widgets")
    keep = real_git.tmp / "clones" / "analyze-other"
    keep.mkdir()
    assert skill_cmd.main(["repo-clone-remove", "acme-org/widgets"]) == 0
    assert not dest.exists() and keep.exists()


def test_remove_keeps_a_plain_folder_with_a_file(real_git):
    dest = real_git.tmp / "clones" / "analyze-acme-org-widgets"
    dest.mkdir()
    (dest / "notes.txt").write_text("mine")
    assert skill_cmd.main(["repo-clone-remove", "acme-org/widgets"]) == 2
    assert (dest / "notes.txt").read_text() == "mine"


def test_remove_keeps_a_clone_of_another_repo(real_git):
    dest = real_git.tmp / "clones" / "analyze-acme-org-widgets"
    _make_clone(dest, "https://github.com/acme-org/gadgets")
    assert skill_cmd.main(["repo-clone-remove", "acme-org/widgets"]) == 2
    assert (dest / "f").exists()


@pytest.mark.parametrize("url", ["https://github.com/acme-org/widgets.git", "git@github.com:acme-org/widgets.git",
                                 "https://github.com/acme-org/widgets/", "https://github.com/Acme-Org/widgets",
                                 "https://github.com/acme-org/widgets extra"])
def test_remove_keeps_a_clone_whose_origin_is_not_exactly_the_repo_clone_url(real_git, url):
    dest = real_git.tmp / "clones" / "analyze-acme-org-widgets"
    _make_clone(dest, url)
    assert skill_cmd.main(["repo-clone-remove", "acme-org/widgets"]) == 2
    assert (dest / "f").exists()


def test_remove_keeps_a_plain_folder_inside_another_repo(real_git):
    """git answers for the enclosing repo when asked from a plain folder inside it; the folder
    must be the top of its own repo."""
    outer = real_git.tmp / "clones"
    _git("init", "-q", str(outer))
    _git("-C", str(outer), "remote", "add", "origin", "https://github.com/acme-org/widgets")
    dest = outer / "analyze-acme-org-widgets"
    dest.mkdir()
    (dest / "notes.txt").write_text("mine")
    assert skill_cmd.main(["repo-clone-remove", "acme-org/widgets"]) == 2
    assert (dest / "notes.txt").exists()


def test_remove_ignores_git_dir_from_the_environment(real_git, monkeypatch):
    other = real_git.tmp / "elsewhere"
    _make_clone(other, "https://github.com/acme-org/widgets")
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    dest = real_git.tmp / "clones" / "analyze-acme-org-widgets"
    dest.mkdir()
    (dest / "notes.txt").write_text("mine")
    assert skill_cmd.main(["repo-clone-remove", "acme-org/widgets"]) == 2
    assert (dest / "notes.txt").exists()


def test_remove_refuses_a_link_to_a_right_clone(real_git):
    target = real_git.tmp / "elsewhere"
    _make_clone(target, "https://github.com/acme-org/widgets")
    (real_git.tmp / "clones" / "analyze-acme-org-widgets").symlink_to(target)
    assert skill_cmd.main(["repo-clone-remove", "acme-org/widgets"]) == 2
    assert (target / "f").exists()


def test_remove_of_a_missing_folder_deletes_nothing(real_git):
    keep = real_git.tmp / "clones" / "analyze-other"
    keep.mkdir()
    assert skill_cmd.main(["repo-clone-remove", "acme-org/widgets"]) == 0
    assert keep.exists()


def test_clone_remove_refuses_a_link_and_keeps_its_target(env):
    outside = env.tmp / "precious"
    outside.mkdir()
    (outside / "f").write_text("x")
    (env.tmp / "clones" / "analyze-acme-org-widgets").symlink_to(outside)
    assert skill_cmd.main(["repo-clone-remove", "acme-org/widgets"]) == 2
    assert (outside / "f").exists()


def test_clone_refuses_an_existing_folder(env):
    (env.tmp / "clones" / "analyze-acme-org-widgets").mkdir()
    refused(env, "repo-clone", "acme-org/widgets")


@pytest.mark.parametrize("value", ["-x", "$(id)", "a;b", "../x", "", "a b"])
def test_ashby_refuses_hostile_org_and_id(env, value):
    refused(env, "ashby-posting", value, "abc-123")
    refused(env, "ashby-posting", "acme", value)


def test_ashby_refuses_a_third_word_that_is_not_form(env):
    refused(env, "ashby-posting", "acme", "abc-123", "other")


def test_ashby_ordinary(env):
    assert skill_cmd.main(["ashby-posting", "acme", "abc-123"]) == 0
    assert skill_cmd.main(["ashby-posting", "acme", "abc-123", "form"]) == 0
    first, second = env.posted
    assert first["variables"] == {"organizationHostedJobsPageName": "acme", "jobPostingId": "abc-123"}
    assert "descriptionHtml } }" in first["query"] and "applicationForm" in second["query"]


@pytest.mark.parametrize("value", ["-x", "$(id)", "a;b", "../x", "", "/etc/passwd", "../../etc/passwd"])
def test_repost_check_refuses_paths_outside_the_cache(env, value):
    refused(env, "repost-check", value)


def test_repost_check_refuses_a_link_leading_outside(env):
    secret = env.tmp / "secret.mp4"
    secret.write_text("x")
    (env.cache / "link.mp4").symlink_to(secret)
    refused(env, "repost-check", str(env.cache / "link.mp4"))


def test_repost_check_ordinary(env):
    media = env.cache / "talk" / "talk.mp4"
    media.parent.mkdir()
    media.write_text("x")
    assert skill_cmd.main(["repost-check", str(media)]) == 0
    calls = env.calls()
    assert calls[0].startswith("ffmpeg -hide_banner -loglevel error -y -t 120 -i " + str(media.resolve()))
    assert calls[1].startswith("whisper-cli -m ") and f"-f {media.resolve()}.head.wav" in calls[1]


def test_remote_heads_ordinary(env):
    assert skill_cmd.main(["remote-heads"]) == 0
    calls = env.calls()
    assert calls[1].startswith("gh api --paginate repos/acme-org/widgets/git/matching-refs/heads")
    assert "pulls?state=open" in calls[2] and "acme-org/widgets" in calls[2]


def test_remote_heads_takes_no_values(env):
    refused(env, "remote-heads", "x")


@pytest.mark.parametrize("value", ["-x", "--help", "$(id)", "a;b", "../outside", "/etc/passwd", ""])
def test_ignored_refuses_hostile_paths(env, value):
    refused(env, "ignored", value)


def test_ignored_refuses_a_link_leading_outside(env):
    (env.root / "lnk").symlink_to(env.tmp)
    refused(env, "ignored", "lnk/x")


def test_ignored_ordinary(env):
    assert skill_cmd.main(["ignored", "data/x.md"]) == 0
    assert env.calls() == [f"git -C {env.root} check-ignore -v -- data/x.md"]


@pytest.mark.parametrize("ref", ["-x", "--help", "$(id)", "a;b", "a..b", "a b", "", "origin//main", "main/",
                                 "x.lock"])
def test_grep_ref_refuses_hostile_refs(env, ref):
    refused(env, "grep-ref", ref, "token")


@pytest.mark.parametrize("text", ["", "-e", "--open-files-in-pager=sh", "a\0b"])
def test_grep_ref_refuses_hostile_text(env, text):
    refused(env, "grep-ref", "origin/main", text)


def test_grep_ref_ordinary_keeps_text_as_one_fixed_string(env):
    assert skill_cmd.main(["grep-ref", "origin/some-branch", "tok $(x); en"]) == 0
    assert env.calls() == [f"git -C {env.root} grep -n -i -F -e tok $(x); en origin/some-branch --"]


@pytest.mark.parametrize("slug,stem", [("-x", "s"), ("$(id)", "s"), ("a;b", "s"), ("..", "s"), ("a/b", "s"),
                                       ("acme", "-x"), ("acme", "$(id)"), ("acme", "a;b"), ("acme", "../s"),
                                       ("acme", "a/b"), ("", "s"), ("acme", "")])
def test_render_cv_refuses_hostile_values(env, slug, stem):
    refused(env, "render-cv", slug, stem)


def test_render_cv_refuses_a_company_folder_that_is_a_link_outside(env):
    (env.root / "output" / "evil").symlink_to(env.tmp)
    refused(env, "render-cv", "evil", "s")
    refused(env, "render-cv-clean", "evil")


def test_render_cv_ordinary_deletes_old_pdf_renders_and_counts(env):
    from pypdf import PdfWriter
    folder = env.root / "output" / "acme"
    (folder / "121926-cv.yaml").write_text("cv: {}")
    pdf = folder / "121926-cv.pdf"
    pdf.write_text("stale")
    # the stub rendercv writes nothing: the stale file must have been removed
    assert skill_cmd.main(["render-cv", "acme", "121926-cv"]) == 1
    assert not pdf.exists()
    w = PdfWriter()
    w.add_blank_page(100, 100)
    w.add_blank_page(100, 100)
    w.write(pdf)
    keep = pdf.read_bytes()
    assert skill_cmd.main(["render-cv", "acme", "121926-cv"]) == 1  # old pdf removed again, stub made none
    assert not pdf.exists() and keep
    assert env.calls()[-1].endswith("--pdf-path 121926-cv.pdf --markdown-path 121926-cv.md "
                                    "--output-folder rendercv_output --dont-generate-html")


def test_render_cv_prints_the_page_count(env, capsys, monkeypatch):
    folder = env.root / "output" / "acme"
    (folder / "s.yaml").write_text("cv: {}")
    monkeypatch.setattr(skill_cmd, "_pages", lambda p: 1)
    real_run = skill_cmd.run
    monkeypatch.setattr(skill_cmd, "run", lambda argv, **kw: ((folder / "s.pdf").write_text("p"), real_run(argv, **kw))[1])
    assert skill_cmd.main(["render-cv", "acme", "s"]) == 0
    assert "PAGES: 1" in capsys.readouterr().out


def test_render_cv_clean_removes_only_that_folder(env):
    mine = env.root / "output" / "acme" / "rendercv_output"
    other = env.root / "output" / "zed" / "rendercv_output"
    mine.mkdir()
    other.mkdir(parents=True)
    (env.root / "output" / "acme" / "keep.pdf").write_text("x")
    assert skill_cmd.main(["render-cv-clean", "acme"]) == 0
    assert not mine.exists() and other.exists() and (env.root / "output" / "acme" / "keep.pdf").exists()


@pytest.mark.parametrize("target", ["-x", "$(id)", "a;b", "../outside.md", "/etc/passwd", "", "missing.md"])
def test_trim_gate_refuses_hostile_targets(env, target):
    refused(env, "trim-gate", target)


@pytest.mark.parametrize("count", ["-1", "1;id", "$(id)", "x", ""])
def test_trim_gate_refuses_a_bad_count(env, count):
    (env.root / "CLAUDE.md").write_text("x")
    refused(env, "trim-gate", "CLAUDE.md", count)


def test_trim_gate_ordinary(env):
    (env.root / "CLAUDE.md").write_text("x")
    assert skill_cmd.main(["trim-gate", "CLAUDE.md", "3"]) == 0
    assert env.calls() == [f"bash {env.root / 'tools' / 'trim_context_gate.sh'} {env.root.resolve() / 'CLAUDE.md'} 3"]


@pytest.mark.parametrize("action", ["reveal", "print", "pdf-text"])
@pytest.mark.parametrize("value", ["-x", "$(id)", "a;b", "../x.pdf", "/etc/passwd", "", "CLAUDE.md",
                                   "output/missing.pdf", "output/../CLAUDE.md"])
def test_output_actions_refuse_hostile_paths(env, action, value):
    (env.root / "CLAUDE.md").write_text("x")
    refused(env, action, value)


@pytest.mark.parametrize("action", ["reveal", "print", "pdf-text"])
def test_output_actions_refuse_a_link_leading_outside(env, action):
    secret = env.tmp / "secret.pdf"
    secret.write_text("x")
    (env.root / "output" / "acme" / "l.pdf").symlink_to(secret)
    refused(env, action, "output/acme/l.pdf")


def test_reveal_and_print_ordinary(env):
    f = env.root / "output" / "acme" / "a.pdf"
    f.write_text("x")
    assert skill_cmd.main(["reveal", "output/acme/a.pdf"]) == 0
    assert skill_cmd.main(["print", "output/acme/a.pdf"]) == 0
    assert env.calls() == [f"open -R {f.resolve()}", f"lpr {f.resolve()}"]


def test_pdf_text_to_stdout_and_to_a_scratch_file(env):
    f = env.root / "output" / "acme" / "a.pdf"
    f.write_text("x")
    assert skill_cmd.main(["pdf-text", "output/acme/a.pdf"]) == 0
    out = env.tmp / "scratch" / "cv-shipped.txt"
    assert skill_cmd.main(["pdf-text", "output/acme/a.pdf", str(out)]) == 0
    assert env.calls() == [f"pdftotext -layout {f.resolve()} -", f"pdftotext -layout {f.resolve()} {out}"]


@pytest.mark.parametrize("out", ["rel-shipped.txt", "/etc/x-shipped.txt", "-x-shipped.txt", "{s}/x.txt",
                                 "{s}/missing/x-shipped.txt", "{s}/../x-shipped.txt"])
def test_pdf_text_refuses_a_bad_output_file(env, out):
    f = env.root / "output" / "acme" / "a.pdf"
    f.write_text("x")
    refused(env, "pdf-text", "output/acme/a.pdf", out.format(s=env.tmp / "scratch"))


def test_unknown_action_and_wrong_value_count_are_refused(env):
    refused(env, "run", "ls")
    refused(env, "repo-info")
    refused(env, "reveal", "a", "b")
    assert skill_cmd.main([]) == 2


# ---- outreach-search: the fixed-file search /scan-jobs Step 6b uses (G-F7) ----

def _outreach_files(env, networking="", outreach=""):
    (env.root / "data").mkdir(exist_ok=True)
    if networking is not None:
        (env.root / "data" / "networking.md").write_text(networking)
    if outreach is not None:
        (env.root / "data" / "outreach-log.md").write_text(outreach)


def test_outreach_search_finds_a_match_in_a_named_file_whatever_the_case(env, capsys):
    _outreach_files(env, "- Pat Example @ Acme Widgets, sent 12/01\n- other\n", "2026-12-02 acme widgets reply\n")
    assert skill_cmd.main(["outreach-search", "ACME widgets"]) == 0
    out = capsys.readouterr().out
    assert "data/networking.md:1:" in out and "data/outreach-log.md:1:" in out
    assert "other" not in out
    assert env.calls() == [], "no program starts"


def test_outreach_search_says_what_it_searched_when_nothing_matches(env, capsys):
    _outreach_files(env, "a\nb\n", "c\n")
    assert skill_cmd.main(["outreach-search", "nothing-here"]) == 0
    out = capsys.readouterr().out
    assert "0 matches" in out and "data/networking.md (2 lines)" in out and "data/outreach-log.md (1 lines)" in out


def test_outreach_search_names_a_missing_file_loudly(env, capsys):
    _outreach_files(env, "Acme\n", None)
    assert skill_cmd.main(["outreach-search", "acme"]) == 0
    out = capsys.readouterr().out
    assert "MISSING data/outreach-log.md" in out and "data/networking.md:1:Acme" in out


def test_outreach_search_with_both_files_missing_is_not_a_clean_empty_result(env, capsys):
    assert skill_cmd.main(["outreach-search", "acme"]) == 1
    out = capsys.readouterr().out
    assert "MISSING data/networking.md" in out and "MISSING data/outreach-log.md" in out


def test_outreach_search_treats_the_text_as_plain_words(env, capsys):
    _outreach_files(env, "a.c\nabc\n[x]\n", "")
    assert skill_cmd.main(["outreach-search", "a.c"]) == 0
    out = capsys.readouterr().out
    assert "data/networking.md:1:a.c" in out and "abc" not in out
    assert skill_cmd.main(["outreach-search", "[x]"]) == 0
    assert "[x]" in capsys.readouterr().out


def test_outreach_search_refuses_a_file_that_is_a_link_out_of_data(env):
    outside = env.tmp / "secret.md"
    outside.write_text("acme\n")
    (env.root / "data").mkdir()
    (env.root / "data" / "networking.md").symlink_to(outside)
    (env.root / "data" / "outreach-log.md").write_text("")
    refused(env, "outreach-search", "acme")


@pytest.mark.parametrize("value", ["", "   ", "a\nb", "a\0b", "x" * 201])
def test_outreach_search_refuses_bad_text(env, value):
    _outreach_files(env, "acme\n", "")
    refused(env, "outreach-search", value)


# ---- posting-ld: read a careers or posting page's JSON-LD without curl (G-F8) ----

import socket  # noqa: E402

_REAL_GETADDRINFO = socket.getaddrinfo

PAGE = ('<html><head><script type="application/ld+json">{"@type": "BreadcrumbList"}</script>'
        '<script type="application/ld+json">{"@context": "https://schema.org", "@type": "JobPosting", '
        '"title": "Analyst", "datePosted": "2026-12-01", "validThrough": "2027-01-15"}</script></head></html>')


@pytest.fixture
def web(env, monkeypatch):
    asked = []

    def fake_get(url):
        asked.append(url)
        return url + "?final=1", PAGE
    monkeypatch.setattr(skill_cmd, "_get", fake_get)
    monkeypatch.setattr(skill_cmd.socket, "getaddrinfo",
                        lambda host, port, *a, **k: [(2, 1, 6, "", ("93.184.216.34", 0))])
    env.asked = asked
    return env


def test_posting_ld_prints_the_final_url_and_the_jobposting_block(web, capsys):
    assert skill_cmd.main(["posting-ld", "https://careers.example.test/jobs/123"]) == 0
    out = capsys.readouterr().out
    assert "final url: https://careers.example.test/jobs/123?final=1" in out
    assert '"datePosted": "2026-12-01"' in out and '"validThrough": "2027-01-15"' in out
    assert "BreadcrumbList" not in out.split("JobPosting", 1)[1]
    assert web.calls() == [], "curl and every other program stay unused"


def test_posting_ld_says_when_the_page_has_no_jobposting_block(web, monkeypatch, capsys):
    monkeypatch.setattr(skill_cmd, "_get", lambda url: (url, "<html>no data</html>"))
    assert skill_cmd.main(["posting-ld", "https://careers.example.test/jobs/1"]) == 1
    assert "no JobPosting block" in capsys.readouterr().out


@pytest.mark.parametrize("url", [
    "", "-x", "ftp://example.test/a", "file:///etc/passwd", "javascript:alert(1)", "example.test/a",
    "https://user:pw@example.test/a", "https://example.test:8080/a", "https://exa mple.test/a",
    "https://example.test/a b", "https://example.test/a\nb", "https://example.test/a;id", "https://example.test/$(id)",
    "https://example.test/`id`", "https://example.test/" + "a" * 2100, "https:///a", "https://example.test/a'b",
])
def test_posting_ld_refuses_bad_urls_before_any_network_use(web, url):
    refused(web, "posting-ld", url)
    assert web.asked == []


@pytest.mark.parametrize("address", ["127.0.0.1", "10.0.0.5", "192.168.1.1", "169.254.169.254", "::1", "172.16.0.9"])
def test_posting_ld_refuses_a_host_that_resolves_to_a_private_address(web, monkeypatch, address):
    monkeypatch.setattr(skill_cmd.socket, "getaddrinfo", lambda host, port, *a, **k: [(2, 1, 6, "", (address, 0))])
    refused(web, "posting-ld", "https://careers.example.test/jobs/1")
    assert web.asked == []


@pytest.mark.parametrize("url", ["http://127.0.0.1/a", "https://[::1]/a", "http://localhost/a", "https://10.1.2.3/a"])
def test_posting_ld_refuses_a_private_address_literal_with_the_real_resolver(web, monkeypatch, url):
    monkeypatch.setattr(skill_cmd.socket, "getaddrinfo", _REAL_GETADDRINFO)
    refused(web, "posting-ld", url)
    assert web.asked == []


def _serve(handler_body):
    import http.server
    import threading

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            handler_body(self)

        def log_message(self, *a):
            pass
    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_get_returns_the_page_and_follows_nothing_private(monkeypatch):
    """The real _get against a local server: a 200 is read; a redirect is checked like the first URL."""
    def ok(h):
        h.send_response(200)
        h.end_headers()
        h.wfile.write(b"hello")
    srv = _serve(ok)
    try:
        assert skill_cmd._get(f"http://127.0.0.1:{srv.server_port}/")[1] == "hello"
    finally:
        srv.shutdown()

    def redirect(h):
        h.send_response(302)
        h.send_header("Location", "http://127.0.0.1:9/secret")
        h.end_headers()
    srv = _serve(redirect)
    try:
        with pytest.raises(skill_cmd.Refused):
            skill_cmd._get(f"http://127.0.0.1:{srv.server_port}/")
    finally:
        srv.shutdown()
