"""Tests for tools/skill_cmd.py: named actions that start fixed programs with checked values.

Every program (gh, git, ffmpeg, whisper-cli, rendercv, pdftotext, open, lpr, bash) is a stub in a
temp folder at the front of PATH; each stub appends its argv to a log. A hostile value must be
refused (exit 2) with an empty log, so no program started. The network function is replaced too.
Placeholder names only.
"""
import json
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
    (root / "data").mkdir()
    (root / "data" / "profile.md").write_text("# Profile\n")   # render-cv reads it
    cache = tmp_path / "cache"
    cache.mkdir()
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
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


def _make_clone(path, url, mark="https://github.com/acme-org/widgets\n"):
    path.mkdir()
    _git("init", "-q", str(path))
    _git("-C", str(path), "remote", "add", "origin", url)
    (path / "f").write_text("x")
    if mark is not None:
        (path / ".git" / skill_cmd.CLONE_MARK).write_text(mark)


def test_remove_deletes_a_clone_whose_origin_is_the_one_repo_clone_uses(real_git):
    dest = real_git.tmp / "clones" / "analyze-acme-org-widgets"
    _make_clone(dest, "https://github.com/acme-org/widgets")
    keep = real_git.tmp / "clones" / "analyze-other"
    keep.mkdir()
    assert skill_cmd.main(["repo-clone-remove", "acme-org/widgets"]) == 0
    assert not dest.exists() and keep.exists()


@pytest.mark.parametrize("mark", [None, "", "https://github.com/acme-org/gadgets\n"])
def test_remove_keeps_a_clone_the_user_made(real_git, mark):
    """Review 2c round 2, F1: the right origin alone does not show that repo-clone made it."""
    dest = real_git.tmp / "clones" / "analyze-acme-org-widgets"
    _make_clone(dest, "https://github.com/acme-org/widgets", mark)
    assert skill_cmd._is_clone_of(dest, "acme-org", "widgets") is False
    assert skill_cmd.main(["repo-clone-remove", "acme-org/widgets"]) == 2
    assert (dest / "f").exists()


def test_remove_keeps_a_clone_whose_mark_is_a_link(real_git):
    dest = real_git.tmp / "clones" / "analyze-acme-org-widgets"
    _make_clone(dest, "https://github.com/acme-org/widgets", None)
    (real_git.tmp / "m").write_text("https://github.com/acme-org/widgets\n")
    (dest / ".git" / skill_cmd.CLONE_MARK).symlink_to(real_git.tmp / "m")
    assert skill_cmd.main(["repo-clone-remove", "acme-org/widgets"]) == 2
    assert (dest / "f").exists()


def test_clone_then_remove(env):
    """The git stub makes the folder and answers as git would: repo-clone marks it, remove deletes it."""
    dest = env.tmp / "clones" / "analyze-acme-org-widgets"
    (env.tmp / "bin" / "git").write_text(
        '#!/bin/sh\ncase " $* " in\n'
        f'*" clone "*) mkdir -p "{dest}/.git";;\n'
        f'*" rev-parse "*) echo "{dest}";;\n'
        '*" config "*) echo https://github.com/acme-org/widgets;;\nesac\n')
    assert skill_cmd.main(["repo-clone", "acme-org/widgets"]) == 0
    assert (dest / ".git" / skill_cmd.CLONE_MARK).read_text() == "https://github.com/acme-org/widgets\n"
    assert skill_cmd.main(["repo-clone-remove", "acme-org/widgets"]) == 0
    assert not dest.exists()


def test_a_failed_clone_leaves_nothing_behind(env):
    dest = env.tmp / "clones" / "analyze-acme-org-widgets"
    (env.tmp / "bin" / "git").write_text(f'#!/bin/sh\nmkdir -p "{dest}/.git"\nexit 1\n')
    assert skill_cmd.main(["repo-clone", "acme-org/widgets"]) == 1
    assert not dest.exists()
    assert (env.tmp / "clones").is_dir()


@pytest.mark.parametrize("peer", ["127.0.0.1", "10.0.0.5", "169.254.1.1", "::1", "fe80::1%en0"])
def test_a_connection_that_reached_a_private_address_is_closed(peer):
    """Review 2c round 3, codex F1: the name was public when checked, private when connected."""
    closed = []

    class Sock:
        getpeername = staticmethod(lambda: (peer, 443))
        close = staticmethod(lambda: closed.append(1))
    with pytest.raises(skill_cmd.Refused):
        skill_cmd._check_peer(Sock)
    assert closed == [1]


def test_a_connection_to_a_public_address_is_kept():
    class Sock:
        getpeername = staticmethod(lambda: ("93.184.216.34", 443))
        close = staticmethod(lambda: pytest.fail("closed a public connection"))
    assert skill_cmd._check_peer(Sock) is None


def test_get_checks_the_address_it_reached_and_sends_no_request(monkeypatch):
    """The real _get with its real address check against a local server, past the name check."""
    import http.server
    import threading
    hits = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()

        def log_message(self, *a):
            pass
    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("http_proxy", f"http://127.0.0.1:{srv.server_port}")
    try:
        with pytest.raises(skill_cmd.Refused):
            skill_cmd._get(f"http://127.0.0.1:{srv.server_port}/")
    finally:
        srv.shutdown()
        srv.server_close()
    assert hits == []


def test_https_uses_the_checked_connection(monkeypatch):
    import io
    seen, sock = [], io.BytesIO()
    monkeypatch.setattr(skill_cmd.http.client.HTTPSConnection, "connect", lambda self: setattr(self, "sock", sock))

    def stop(sock):
        seen.append(sock)
        raise skill_cmd.Refused("stop")
    monkeypatch.setattr(skill_cmd, "_check_peer", stop)
    with pytest.raises(skill_cmd.Refused):
        skill_cmd._get("https://acme.example/")
    assert seen == [sock]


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


# ---- inbox-remove deletes one ordinary file directly in inbox/ ----

@pytest.fixture
def inbox(env):
    box = env.root / "inbox"
    (box / "sub").mkdir(parents=True)
    for f in (box / "keep.md", box / "README.md", box / "sub" / "deep.md", env.root / "outside.md"):
        f.write_text("x")
    (box / "link.md").symlink_to(env.root / "outside.md")
    return box


def _files(env):
    return sorted(str(p.relative_to(env.root)) for p in env.root.rglob("*") if p.is_file())


@pytest.mark.parametrize("value", ["note.md", "-rf", "a b.md", "$(id).md", "`id`;x.md", "*"])
def test_inbox_remove_deletes_that_file_only(env, inbox, value, capsys):
    before = _files(env)
    (inbox / value).write_text("x")
    assert skill_cmd.main(["inbox-remove", value]) == 0
    assert "removed 1 file from inbox/" in capsys.readouterr().out
    assert _files(env) == before and env.calls() == []


@pytest.mark.parametrize("value", ["", ".", "..", "sub", "sub/deep.md", "../outside.md", "README.md", "readme.md",
                                   "link.md", "missing.md", "*", "a\0b"])
def test_inbox_remove_refuses_everything_else(env, inbox, value):
    before = _files(env)
    refused(env, "inbox-remove", value)
    assert _files(env) == before


def test_inbox_remove_refuses_when_inbox_is_a_link(env):
    real = env.tmp / "elsewhere"
    real.mkdir()
    (real / "note.md").write_text("x")
    (env.root / "inbox").symlink_to(real)
    refused(env, "inbox-remove", "note.md")
    assert (real / "note.md").exists()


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


@pytest.mark.parametrize("prepare, bullet, code, said", [
    (True, "Ran the community orchard for one summer", 2, "acme.md:1"),
    (False, "x", 1, "cannot read"),                          # no profile: the check cannot run
])
def test_render_cv_renders_nothing_when_the_cv_check_refuses(env, capsys, prepare, bullet, code, said):
    folder = env.root / "output" / "acme"
    (folder / "s.yaml").write_text(json.dumps({"cv": {"sections": {"E": [{"highlights": [bullet]}]}}}))
    (folder / "s.pdf").write_text("earlier")
    (env.root / "data" / "projects").mkdir()
    (env.root / "data" / "projects" / "acme.md").write_text(
        '- Plan <!-- Approved CV wording: "Planted the community orchard for one summer" -->\n')
    if not prepare:
        (env.root / "data" / "profile.md").unlink()
    assert skill_cmd.main(["render-cv", "acme", "s"]) == code
    out = capsys.readouterr()
    assert said in out.err and "PAGES: none (refused" in out.out
    assert env.calls() == [] and (folder / "s.pdf").read_text() == "earlier"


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
    assert "population 3 | included 0" in out
    assert "data/networking.md, data/outreach-log.md" in out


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
    monkeypatch.setattr(skill_cmd, "_check_peer", lambda sock: None)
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


# ---- mutation survivors of 03f61c3a: tests that assert what each part does ----

def _stub(env, prog, body):
    p = env.tmp / "bin" / prog
    p.write_text(f'#!/bin/sh\necho "{prog} $*" >> "{env.log}"\n{body}\n')
    p.chmod(p.stat().st_mode | stat.S_IXUSR)


def test_name_returns_the_value_it_accepted():
    assert skill_cmd.name("abc-1", "x") == "abc-1"


def test_clean_git_env_drops_git_variables_and_reads_no_config(monkeypatch):
    monkeypatch.setenv("GIT_DIR", "/nowhere")
    monkeypatch.setenv("GIT_WORK_TREE", "/nowhere")
    monkeypatch.setenv("KEEP_ME", "1")
    e = skill_cmd._clean_git_env()
    assert not [k for k in e if k.startswith("GIT_") and k not in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM")]
    assert e["GIT_CONFIG_GLOBAL"] == os.devnull and e["GIT_CONFIG_NOSYSTEM"] == "1" and e["KEEP_ME"] == "1"


def test_repo_clone_prints_the_folder_it_made(env, capsys):
    assert skill_cmd.main(["repo-clone", "acme-org/widgets"]) == 0
    assert capsys.readouterr().out.strip() == str(env.tmp / "clones" / "analyze-acme-org-widgets")


def test_remove_keeps_a_clone_whose_git_entry_is_a_link(real_git):
    """The mark and origin are right, but .git is a link to a folder elsewhere: nothing is deleted."""
    target = real_git.tmp / "elsewhere"
    _make_clone(target, "https://github.com/acme-org/widgets")
    dest = real_git.tmp / "clones" / "analyze-acme-org-widgets"
    dest.mkdir()
    (dest / ".git").symlink_to(target / ".git")
    (dest / "f").write_text("mine")
    assert skill_cmd.main(["repo-clone-remove", "acme-org/widgets"]) == 2
    assert (dest / "f").exists() and (target / "f").exists()
    assert skill_cmd._is_clone_of(dest, "acme-org", "widgets") is False


def test_remove_keeps_a_folder_whose_git_entry_is_a_file(real_git):
    dest = real_git.tmp / "clones" / "analyze-acme-org-widgets"
    dest.mkdir()
    (dest / ".git").write_text("gitdir: /nowhere\n")
    assert skill_cmd.main(["repo-clone-remove", "acme-org/widgets"]) == 2
    assert (dest / ".git").exists()
    assert skill_cmd._is_clone_of(dest, "acme-org", "widgets") is False


def test_remove_keeps_a_folder_that_is_not_the_top_of_its_own_repo(real_git):
    """dest/.git is a folder holding the mark but is no repository, so git answers for the outer
    repo, whose origin is the right one: the folder is still not a clone."""
    outer = real_git.tmp / "clones"
    _git("init", "-q", str(outer))
    _git("-C", str(outer), "remote", "add", "origin", "https://github.com/acme-org/widgets")
    dest = outer / "analyze-acme-org-widgets"
    (dest / ".git").mkdir(parents=True)
    (dest / ".git" / skill_cmd.CLONE_MARK).write_text("https://github.com/acme-org/widgets\n")
    (dest / "notes.txt").write_text("mine")
    assert skill_cmd.main(["repo-clone-remove", "acme-org/widgets"]) == 2
    assert (dest / "notes.txt").exists()
    assert skill_cmd._is_clone_of(dest, "acme-org", "widgets") is False


def test_remove_says_what_it_did(real_git, capsys):
    assert skill_cmd.main(["repo-clone-remove", "acme-org/widgets"]) == 0
    dest = real_git.tmp / "clones" / "analyze-acme-org-widgets"
    assert capsys.readouterr().out.strip() == f"nothing to remove at {dest}"
    _make_clone(dest, "https://github.com/acme-org/widgets")
    assert skill_cmd.main(["repo-clone-remove", "acme-org/widgets"]) == 0
    assert capsys.readouterr().out.strip() == f"removed {dest}"


# repost-check

def test_repost_check_refuses_a_folder(env):
    (env.cache / "talk").mkdir()
    refused(env, "repost-check", str(env.cache / "talk"))


def test_repost_check_stops_when_ffmpeg_fails(env, capsys):
    media = env.cache / "talk.mp4"
    media.write_text("x")
    (env.cache / "talk.mp4.head.txt").write_text("old words")
    _stub(env, "ffmpeg", "exit 3")
    assert skill_cmd.main(["repost-check", str(media)]) == 3
    assert [c.split()[0] for c in env.calls()] == ["ffmpeg"], "whisper-cli must not start after a failed ffmpeg"
    assert capsys.readouterr().out == ""


def test_repost_check_prints_the_text_whisper_wrote(env, capsys):
    media = env.cache / "talk.mp4"
    media.write_text("x")
    (env.cache / "talk.mp4.head.txt").write_text("the first two minutes")
    assert skill_cmd.main(["repost-check", str(media)]) == 0
    assert "the first two minutes" in capsys.readouterr().out


def test_repost_check_prints_nothing_when_whisper_fails(env, capsys):
    media = env.cache / "talk.mp4"
    media.write_text("x")
    (env.cache / "talk.mp4.head.txt").write_text("stale words")
    _stub(env, "whisper-cli", "exit 4")
    assert skill_cmd.main(["repost-check", str(media)]) == 4
    assert capsys.readouterr().out == ""


# the network post and the redirect check, against local servers

def test_post_sends_the_json_body_and_returns_the_reply(monkeypatch):
    import http.server
    import json
    import threading
    seen = {}

    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            seen["type"] = self.headers["content-type"]
            seen["body"] = self.rfile.read(int(self.headers["content-length"]))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"ok": 1}')

        def log_message(self, *a):
            pass
    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setattr(skill_cmd, "ASHBY_URL", f"http://127.0.0.1:{srv.server_port}/x")
        assert skill_cmd._post({"a": 1}) == '{"ok": 1}'
    finally:
        srv.shutdown()
    assert seen["type"] == "application/json" and json.loads(seen["body"]) == {"a": 1}


def test_get_follows_a_redirect_the_check_accepts(monkeypatch):
    def ok(h):
        h.send_response(200)
        h.end_headers()
        h.wfile.write(b"second page")
    second = _serve(ok)

    def redirect(h):
        h.send_response(302)
        h.send_header("Location", f"http://127.0.0.1:{second.server_port}/b")
        h.end_headers()
    first = _serve(redirect)
    monkeypatch.setattr(skill_cmd, "_public_url", lambda u: u)
    monkeypatch.setattr(skill_cmd, "_check_peer", lambda sock: None)
    try:
        final, text = skill_cmd._get(f"http://127.0.0.1:{first.server_port}/a")
    finally:
        first.shutdown()
        second.shutdown()
    assert text == "second page" and final.endswith(f":{second.server_port}/b")


# remote-heads

def test_remote_heads_refuses_an_origin_that_is_not_github(env):
    _stub(env, "git", 'echo https://example.test/acme-org/widgets')
    assert skill_cmd.main(["remote-heads"]) == 2
    assert not [c for c in env.calls() if c.startswith("gh")], "no gh call after a refused origin"


def test_remote_heads_prints_both_headings(env, capsys):
    assert skill_cmd.main(["remote-heads"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out == ["== branches ==", "== open PR heads in this repository =="]


# posting-ld

def _page(*blocks):
    return "<html>" + "".join(f'<script type="application/ld+json">{b}</script>' for b in blocks) + "</html>"


def test_posting_ld_prints_only_the_jobposting_and_does_not_say_none(web, capsys):
    assert skill_cmd.main(["posting-ld", "https://careers.example.test/jobs/123"]) == 0
    out = capsys.readouterr().out
    assert "BreadcrumbList" not in out and "no JobPosting block" not in out


def test_posting_ld_skips_a_block_that_is_not_json_and_prints_each_posting_once(web, monkeypatch, capsys):
    good = '{"@type": "JobPosting", "title": "Analyst"}'
    monkeypatch.setattr(skill_cmd, "_get", lambda url: (url, _page(good, "{not json", )))
    assert skill_cmd.main(["posting-ld", "https://careers.example.test/jobs/1"]) == 0
    assert capsys.readouterr().out.count('"title": "Analyst"') == 1
    monkeypatch.setattr(skill_cmd, "_get", lambda url: (url, _page("{not json", good)))
    assert skill_cmd.main(["posting-ld", "https://careers.example.test/jobs/1"]) == 0
    assert capsys.readouterr().out.count('"title": "Analyst"') == 1


def test_posting_ld_reads_a_type_list_only_when_it_names_jobposting(web, monkeypatch, capsys):
    monkeypatch.setattr(skill_cmd, "_get", lambda url: (url, _page('{"@type": ["Thing", "JobPosting"], "title": "A"}')))
    assert skill_cmd.main(["posting-ld", "https://careers.example.test/jobs/1"]) == 0
    assert '"title": "A"' in capsys.readouterr().out
    monkeypatch.setattr(skill_cmd, "_get", lambda url: (url, _page('{"@type": ["Thing", "Other"], "title": "B"}',
                                                                      '{"@type": "Other", "title": "C"}')))
    assert skill_cmd.main(["posting-ld", "https://careers.example.test/jobs/1"]) == 1
    out = capsys.readouterr().out
    assert '"title"' not in out and "no JobPosting block" in out


# render-cv and render-cv-clean

def test_render_cv_refuses_an_uppercase_slug_and_a_stem_with_a_space(env):
    (env.root / "output" / "Zed").mkdir()
    (env.root / "output" / "Zed" / "s.yaml").write_text("cv: {}")
    refused(env, "render-cv", "Zed", "s")
    (env.root / "output" / "acme" / "a b.yaml").write_text("cv: {}")
    refused(env, "render-cv", "acme", "a b")


def test_render_cv_says_which_thing_is_missing(env, capsys):
    (env.root / "output" / "afile").write_text("not a folder")
    assert skill_cmd.main(["render-cv", "afile", "s"]) == 2
    assert "company folder does not exist" in capsys.readouterr().err
    assert skill_cmd.main(["render-cv", "acme", "s"]) == 2
    err = capsys.readouterr().err
    assert "CV yaml does not exist" in err and env.calls() == []


def test_pages_counts_the_pages_of_a_pdf(tmp_path):
    from pypdf import PdfWriter
    w = PdfWriter()
    for _ in range(3):
        w.add_blank_page(50, 50)
    w.write(tmp_path / "x.pdf")
    assert skill_cmd._pages(tmp_path / "x.pdf") == 3


def test_render_cv_says_when_no_pdf_was_written(env, capsys):
    (env.root / "output" / "acme" / "s.yaml").write_text("cv: {}")
    assert skill_cmd.main(["render-cv", "acme", "s"]) == 1
    assert "PAGES: none (no PDF was written)" in capsys.readouterr().out


def test_render_cv_clean_refuses_an_uppercase_slug(env):
    folder = env.root / "output" / "Zed" / "rendercv_output"
    folder.mkdir(parents=True)
    refused(env, "render-cv-clean", "Zed")
    assert folder.exists()


def test_render_cv_clean_refuses_a_file_in_place_of_the_folder(env):
    f = env.root / "output" / "acme" / "rendercv_output"
    f.write_text("mine")
    assert skill_cmd.main(["render-cv-clean", "acme"]) == 2
    assert f.read_text() == "mine"


def test_render_cv_clean_with_no_folder_removes_nothing_and_says_so(env, capsys):
    assert skill_cmd.main(["render-cv-clean", "acme"]) == 0
    assert capsys.readouterr().out.strip() == f"removed {env.root.resolve() / 'output' / 'acme' / 'rendercv_output'}"


def test_render_cv_clean_says_what_it_removed(env, capsys):
    mine = env.root / "output" / "acme" / "rendercv_output"
    mine.mkdir()
    assert skill_cmd.main(["render-cv-clean", "acme"]) == 0
    assert capsys.readouterr().out.strip() == f"removed {mine.resolve()}" and not mine.exists()


# trim-gate, output actions, main

def test_trim_gate_without_a_count_passes_none(env):
    (env.root / "CLAUDE.md").write_text("x")
    assert skill_cmd.main(["trim-gate", "CLAUDE.md"]) == 0
    assert env.calls() == [f"bash {env.root / 'tools' / 'trim_context_gate.sh'} {env.root.resolve() / 'CLAUDE.md'}"]


@pytest.mark.parametrize("action", ["reveal", "print", "pdf-text"])
def test_output_actions_refuse_a_folder(env, action):
    refused(env, action, "output/acme")


def test_pdf_text_refuses_a_file_that_is_not_a_pdf(env):
    (env.root / "output" / "acme" / "a.txt").write_text("x")
    refused(env, "pdf-text", "output/acme/a.txt")


def test_main_explains_itself_on_stderr(env, capsys):
    assert skill_cmd.main([]) == 2
    assert capsys.readouterr().err.startswith("usage: skill_cmd.py ACTION [VALUE...]; actions: repo-info")
    assert skill_cmd.main(["reveal", "a", "b"]) == 2
    assert capsys.readouterr().err.strip() == "refused: reveal takes 1-1 values"
    assert skill_cmd.main(["reveal", "output/missing.pdf"]) == 2
    assert capsys.readouterr().err.strip() == "refused: path does not exist"


def test_run_as_a_script_exits_with_the_action_code():
    import subprocess
    res = subprocess.run([sys.executable, skill_cmd.__file__, "no-such-action"], capture_output=True, text=True,
                         stdin=subprocess.DEVNULL)
    assert res.returncode == 2 and res.stderr.startswith("usage: skill_cmd.py")


def test_render_cv_prefers_the_rendercv_in_the_home_bin_folder_then_the_one_on_path(env):
    (env.root / "output" / "acme" / "s.yaml").write_text("cv: {}")
    # no ~/.local/bin/rendercv: the one on PATH runs
    assert skill_cmd.main(["render-cv", "acme", "s"]) == 1
    assert env.calls()[-1].startswith("rendercv render ")
    local = env.tmp / "home" / ".local" / "bin"
    local.mkdir(parents=True)
    (local / "rendercv").write_text(f'#!/bin/sh\necho "local-rendercv $*" >> "{env.log}"\n')
    (local / "rendercv").chmod(0o755)
    assert skill_cmd.main(["render-cv", "acme", "s"]) == 1
    assert env.calls()[-1].startswith("local-rendercv render ")
