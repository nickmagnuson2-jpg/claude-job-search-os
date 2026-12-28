#!/usr/bin/env python3
"""skill_cmd.py: the fixed commands skills used to run with outside text inside them.

Each action is named, takes its values as arguments (a skill passes each one through the file
form "$(cat -- <file:NAME>)"), and starts programs from a fixed argv list, never a shell.
Every value is checked first; a bad one prints a plain message and exits 2 before any program
starts. No action runs an arbitrary command.

  repo-info O/R | repo-clone O/R | repo-clone-remove O/R   (analyze)
  inbox-remove NAME                                        (act)
  repost-check MEDIA                                       (analyze-stream)
  ashby-posting ORG ID [form]                              (apply)
  remote-heads | ignored PATH | grep-ref REF TEXT          (audit-pii)
  changed-public                                           (audit-pii: committed plus dirty files)
  render-cv SLUG CV_STEM | render-cv-clean SLUG            (generate-cv)
  trim-gate TARGET [COUNT]                                 (trim-context-file)
  reveal PATH | print PATH | pdf-text PATH [OUT]           (cover-letter, prep-interview,
                                                            research-company, review-cv-deep)
  posting-ld URL                                           (research-company: a page's JobPosting JSON-LD)
  outreach-search TEXT                                     (scan-jobs: two fixed gitignored files)
Exit: 0 ok, 2 a value refused, other codes come from the program that ran.
"""
import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

try:
    import cv_fixed_sections
    import phrase_overlap
    from count_report import report
except ImportError:  # imported as tools.skill_cmd
    from tools import cv_fixed_sections, phrase_overlap
    from tools.count_report import report

ROOT = Path(__file__).resolve().parent.parent
STREAM_CACHE = Path.home() / ".cache" / "stream-analysis"
WHISPER_MODEL = Path.home() / ".cache" / "whisper-cpp" / "ggml-large-v3-turbo.bin"
MEMORY_TIER = Path.home() / ".claude" / "projects"
CLONE_BASE = Path("/tmp")
ASHBY_URL = "https://jobs.ashbyhq.com/api/non-user-graphql?op=ApiJobPosting"
_HEAD = "id title departmentName locationName employmentType descriptionHtml"
_FORM = ("id title applicationForm { sections { title descriptionHtml fieldEntries "
         "{ ... on FormFieldEntry { isRequired descriptionHtml field } } } }")
_QUERY = ("query ApiJobPosting($organizationHostedJobsPageName: String!, $jobPostingId: String!) "
          "{ jobPosting(organizationHostedJobsPageName: $organizationHostedJobsPageName, "
          "jobPostingId: $jobPostingId) { %s } }")

OWNER = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})"
REPO = r"[A-Za-z0-9_][A-Za-z0-9._-]{0,99}"
NAME = r"[A-Za-z0-9][A-Za-z0-9._-]{0,119}"


class Refused(Exception):
    pass


def name(value, what, pattern=NAME):
    if not isinstance(value, str) or value.startswith("-") or ".." in value or not re.fullmatch(pattern, value):
        raise Refused(f"refused: {what} is not an ordinary name")
    return value


def owner_repo(value):
    if not isinstance(value, str) or value.startswith("-") or value.count("/") != 1:
        raise Refused("refused: expected OWNER/REPO")
    o, r = value.split("/")
    name(o, "owner", OWNER)
    name(r, "repo", REPO)
    return o, r


def inside(value, roots, what, exists=True):
    """Resolve value (links followed) and require it under one of roots."""
    if not isinstance(value, str) or not value or value.startswith("-") or re.search(r"[\x00-\x1f$;|&<>`\\\"']", value):
        raise Refused(f"refused: {what} is not an ordinary path")
    p = Path(value)
    p = (ROOT / p) if not p.is_absolute() else p
    real = p.resolve()
    for root in roots:
        base = Path(root).resolve()
        if real == base or base in real.parents:
            if exists and not real.exists():
                raise Refused(f"refused: {what} does not exist")
            return real
    raise Refused(f"refused: {what} is outside the folder this action may touch")


def run(argv, **kw):
    return subprocess.run(argv, stdin=subprocess.DEVNULL, **kw).returncode


# repo-clone writes this file inside the clone's .git folder; repo-clone-remove deletes nothing
# without it. git never checks out a path under .git, so a cloned repo cannot bring its own.
CLONE_MARK = "made-by-skill-cmd-repo-clone"


def clone_dir(o, r):
    return CLONE_BASE / f"analyze-{o}-{r}"


def repo_info(arg):
    o, r = owner_repo(arg)
    cmds = [["gh", "repo", "view", f"{o}/{r}"],
            ["gh", "api", f"repos/{o}/{r}", "--jq", "{stars:.stargazers_count, forks:.forks_count, "
             "open_issues:.open_issues_count, pushed:.pushed_at, archived:.archived, license:.license.spdx_id}"],
            ["gh", "api", f"repos/{o}/{r}/git/trees/HEAD?recursive=1", "--jq", ".tree[].path"]]
    return max(run(c) for c in cmds)


def repo_clone(arg):
    o, r = owner_repo(arg)
    dest = clone_dir(o, r)
    if dest.exists() or dest.is_symlink():
        raise Refused(f"refused: {dest} already exists; run repo-clone-remove first")
    code = run(["git", "clone", "--depth", "1", f"https://github.com/{o}/{r}", str(dest)])
    if code == 0 and (dest / ".git").is_dir():
        (dest / ".git" / CLONE_MARK).write_text(f"https://github.com/{o}/{r}\n", encoding="utf-8")
    elif code and dest.is_dir() and not dest.is_symlink():
        shutil.rmtree(dest)      # what a failed clone left: dest did not exist when this action started
    print(dest)
    return code


def _clean_git_env():
    """The environment for asking git about one folder: no GIT_DIR, GIT_WORK_TREE or other GIT_*
    variable can point git at a different repository, and no user or system config is read."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    return env


def _git_here(dest, *args):
    """Run git against `dest` alone: git -C dest ... Returns (exit code, stdout)."""
    res = subprocess.run(["git", "-C", str(dest), *args], stdin=subprocess.DEVNULL,
                         capture_output=True, text=True, env=_clean_git_env())
    return res.returncode, res.stdout


def _is_clone_of(dest, o, r):
    """True only when repo-clone made dest: its .git is a real folder holding the mark repo-clone
    writes for this repo, dest is the top folder of its own git repository, and its one origin
    URL is exactly the one repo-clone passes to git clone."""
    git_dir = dest / ".git"
    if git_dir.is_symlink() or not git_dir.is_dir():
        return False
    mark = git_dir / CLONE_MARK
    if mark.is_symlink() or not mark.is_file() or \
            mark.read_text(encoding="utf-8", errors="replace") != f"https://github.com/{o}/{r}\n":
        return False
    code, top = _git_here(dest, "rev-parse", "--show-toplevel")
    if code or Path(top.strip()).resolve() != dest.resolve():
        return False
    code, urls = _git_here(dest, "config", "--local", "--get-all", "remote.origin.url")
    return code == 0 and urls.splitlines() == [f"https://github.com/{o}/{r}"]


def repo_clone_remove(arg):
    o, r = owner_repo(arg)
    dest = clone_dir(o, r)
    if dest.is_symlink() or (dest.exists() and not dest.is_dir()):
        raise Refused("refused: the clone folder is not a plain folder")
    if not dest.exists():
        print(f"nothing to remove at {dest}")
        return 0
    if not _is_clone_of(dest, o, r):
        raise Refused(f"refused: {dest} is not a clone of https://github.com/{o}/{r} made by repo-clone; nothing deleted")
    shutil.rmtree(dest)
    print(f"removed {dest}")
    return 0


def inbox_remove(filename):
    """Delete one ordinary file directly in inbox/. No program gets the name, so any character a
    file name can hold is fine; a path, a link, a folder and README.md are refused."""
    if not filename or filename in (".", "..") or "/" in filename or "\0" in filename:
        raise Refused("refused: expected the name of one file in inbox/, not a path")
    if filename.lower() == "readme.md":
        raise Refused("refused: inbox/README.md is not an inbox item")
    target = ROOT / "inbox" / filename
    if target.parent.is_symlink() or target.is_symlink() or not target.is_file():
        raise Refused("refused: no ordinary file of that name in inbox/; nothing deleted")
    target.unlink()
    print("removed 1 file from inbox/")
    return 0


def repost_check(media):
    src = inside(media, [STREAM_CACHE], "media")
    if not src.is_file():
        raise Refused("refused: media is not a file")
    wav, stem = Path(f"{src}.head.wav"), Path(f"{src}.head")
    code = run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-t", "120", "-i", str(src),
                "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(wav)])
    if code:
        return code
    code = run(["whisper-cli", "-m", str(WHISPER_MODEL), "-f", str(wav), "-l", "en", "-otxt",
                "-of", str(stem), "-np"])
    txt = Path(f"{stem}.txt")
    if not code and txt.is_file():
        print(txt.read_text(encoding="utf-8", errors="replace"))
    return code


def _post(body):
    req = urllib.request.Request(ASHBY_URL, data=json.dumps(body).encode(),
                                 headers={"content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8", errors="replace")


def ashby_posting(org, pid, mode=None):
    name(org, "org")
    name(pid, "id", r"[A-Za-z0-9][A-Za-z0-9-]{0,63}")
    if mode not in (None, "form"):
        raise Refused("refused: the third word, if given, is form")
    body = {"operationName": "ApiJobPosting",
            "variables": {"organizationHostedJobsPageName": org, "jobPostingId": pid},
            "query": _QUERY % (_FORM if mode else _HEAD)}
    print(_post(body))
    return 0


def _origin_repo():
    out = subprocess.run(["git", "-C", str(ROOT), "remote", "get-url", "origin"], stdin=subprocess.DEVNULL,
                         capture_output=True, text=True).stdout.strip()
    m = re.fullmatch(rf"(?:git@github\.com:|https://github\.com/)({OWNER})/({REPO}?)(?:\.git)?", out)
    if not m:
        raise Refused("refused: origin is not a github.com remote")
    return m.group(1), m.group(2)


def remote_heads():
    o, r = _origin_repo()
    print("== branches ==", flush=True)
    a = run(["gh", "api", "--paginate", f"repos/{o}/{r}/git/matching-refs/heads", "--jq",
             '.[].ref | sub("^refs/heads/"; "")'])
    print("== open PR heads in this repository ==", flush=True)
    b = run(["gh", "api", "--paginate", f"repos/{o}/{r}/pulls?state=open", "--jq",
             f'.[] | select(.head.repo.full_name == "{o}/{r}") | .head.ref'])
    return max(a, b)


def ignored(path):
    p = inside(path, [ROOT], "path", exists=False)
    return run(["git", "-C", str(ROOT), "check-ignore", "-v", "--", str(p.relative_to(ROOT.resolve()))])


def changed_public():
    """One path per line: files committed since origin/main plus every file git status lists.
    A git error exits 1 with no path printed, so an empty list always means nothing changed."""
    try:
        paths = phrase_overlap.changed_public_files(ROOT)
    except phrase_overlap.ScanError as exc:
        print(f"changed-public could not run: {exc}", file=sys.stderr)
        return 1
    for p in paths:
        print(p)
    return 0


def grep_ref(ref, text):
    if (not isinstance(ref, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,199}", ref)
            or ".." in ref or "//" in ref or ref.endswith(("/", ".lock"))):
        raise Refused("refused: ref is not an ordinary branch name")
    if not text or text.startswith("-") or "\0" in text or len(text) > 200:
        raise Refused("refused: text is empty, starts with a dash, or is too long")
    return run(["git", "-C", str(ROOT), "grep", "-n", "-i", "-F", "-e", text, ref, "--"])


_LD_BLOCK = re.compile(r"<script[^>]*type\s*=\s*[\"']?application/ld\+json[\"']?[^>]*>(.*?)</script>", re.I | re.S)


def _public_url(url):
    """An ordinary http(s) URL whose host resolves only to public addresses. The name is checked
    before the fetch and again at each redirect; the address the connection really reached is
    checked too (_check_peer), since a name can resolve differently the second time."""
    import ipaddress
    if (not isinstance(url, str) or not url or len(url) > 2000 or url.startswith("-")
            or re.search(r"[\x00-\x20\"'<>\\^`{|};$]", url)):
        raise Refused("refused: url is not an ordinary web address")
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password:
        raise Refused("refused: url must be http or https with a host and no login")
    try:
        port = parts.port
    except ValueError:
        raise Refused("refused: url has a bad port") from None
    if port not in (None, 80, 443):
        raise Refused("refused: url uses a port other than 80 or 443")
    try:
        infos = socket.getaddrinfo(parts.hostname, port or 443)
    except OSError:
        raise Refused("refused: host does not resolve") from None
    for info in infos:
        if not ipaddress.ip_address(info[4][0].split("%")[0]).is_global:
            raise Refused("refused: host is not a public address")
    return url


def _check_peer(sock):
    """Refuse a connection that reached a private address. Runs before any request is sent."""
    import ipaddress
    if not ipaddress.ip_address(sock.getpeername()[0].split("%")[0]).is_global:
        sock.close()
        raise Refused("refused: the connection reached an address that is not public")


class _PeerHTTP(http.client.HTTPConnection):
    def connect(self):
        super().connect()
        _check_peer(self.sock)


class _PeerHTTPS(http.client.HTTPSConnection):
    def connect(self):
        super().connect()
        _check_peer(self.sock)


class _PeerHTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(_PeerHTTP, req)


class _PeerHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_PeerHTTPS, req)


class _CheckedRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _public_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _get(url):
    """(final url, text) of one page, at most 3 MB, every redirect checked like the first URL. No
    proxy is used: with one, the address checked would be the proxy's, not the page's."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _PeerHTTPHandler,
                                         _PeerHTTPSHandler, _CheckedRedirects)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; skill_cmd)"})
    with opener.open(req, timeout=30) as resp:
        return resp.geturl(), resp.read(3_000_000).decode("utf-8", errors="replace")


def posting_ld(url):
    """Print the final URL and each JobPosting block (title, datePosted, validThrough, baseSalary
    live there) of a page; exit 1 when the page has none."""
    final, html = _get(_public_url(url))
    print(f"final url: {final}")
    found = 0
    for raw in _LD_BLOCK.findall(html):
        try:
            data = json.loads(raw)
        except ValueError:
            continue
        items = data if isinstance(data, list) else data.get("@graph", [data]) if isinstance(data, dict) else []
        for item in items:
            kind = item.get("@type") if isinstance(item, dict) else None
            if kind == "JobPosting" or (isinstance(kind, list) and "JobPosting" in kind):
                found += 1
                print(json.dumps(item, indent=2, sort_keys=True))
    if not found:
        print("no JobPosting block (application/ld+json) on this page")
    return 0 if found else 1


OUTREACH_FILES = ("data/networking.md", "data/outreach-log.md")


def outreach_search(text):
    """Case-insensitive plain-text search of the two files that hold outreach in flight. The files
    are fixed; a missing one is named, never read as empty; the result always says what it read."""
    if (not isinstance(text, str) or not text.strip() or len(text) > 200
            or re.search(r"[\x00\n\r]", text)):
        raise Refused("refused: text is empty, too long, or holds a line break")
    needle = text.lower()
    reads, population, matches, missing = [], 0, 0, []
    for rel in OUTREACH_FILES:
        p = inside(rel, [ROOT / "data"], rel, exists=False)
        if not p.is_file():
            missing.append(rel)
            print(f"MISSING {rel}")
            continue
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        reads.append(rel)
        population += len(lines)
        for n, line in enumerate(lines, 1):
            if needle in line.lower():
                matches += 1
                print(f"{rel}:{n}:{line}")
    report(f"lines naming the text, in {', '.join(reads) or 'no file (none could be read)'}",
           population, matches, {"lines without it": population - matches})
    return 1 if len(missing) == len(OUTREACH_FILES) else 0


def _cv_paths(slug, stem):
    name(slug, "slug", r"[a-z0-9][a-z0-9._-]{0,99}")
    name(stem, "cv stem")
    folder = inside(f"output/{slug}", [ROOT / "output"], "folder")
    if not folder.is_dir():
        raise Refused("refused: the company folder does not exist")
    return folder


def _pages(pdf):
    from pypdf import PdfReader
    return len(PdfReader(str(pdf)).pages)


def _rendercv():
    """The installed rendercv: ~/.local/bin/rendercv when it exists, else the one on PATH."""
    local = Path.home() / ".local" / "bin" / "rendercv"
    return str(local) if local.is_file() else (shutil.which("rendercv") or str(local))


def render_cv(slug, stem):
    folder = _cv_paths(slug, stem)
    yaml, pdf = folder / f"{stem}.yaml", folder / f"{stem}.pdf"
    if not yaml.is_file():
        raise Refused("refused: the CV yaml does not exist")
    code = cv_fixed_sections.main([str(yaml), "--profile", str(ROOT / "data" / "profile.md"),
                                   "--projects", str(ROOT / "data" / "projects")])
    if code:
        print("PAGES: none (refused by cv_fixed_sections.py; a PDF in the folder is an earlier one)")
        return code
    pdf.unlink(missing_ok=True)  # a failed render must not leave the last PDF behind
    exe = _rendercv()
    code = run([exe, "render", str(yaml), "--pdf-path", f"{stem}.pdf", "--markdown-path", f"{stem}.md",
                "--output-folder", "rendercv_output", "--dont-generate-html"])
    if not pdf.is_file():
        print("PAGES: none (no PDF was written)")
        return code or 1
    print(f"PAGES: {_pages(pdf)}")
    return code


def render_cv_clean(slug):
    name(slug, "slug", r"[a-z0-9][a-z0-9._-]{0,99}")
    target = inside(f"output/{slug}/rendercv_output", [ROOT / "output"], "folder", exists=False)
    if target.exists() and (not target.is_dir() or target.parent.parent != (ROOT / "output").resolve()):
        raise Refused("refused: not the rendercv_output folder of a company folder")
    if target.exists():
        shutil.rmtree(target)
    print(f"removed {target}")
    return 0


def trim_gate(target, count=None):
    t = inside(target, [ROOT, MEMORY_TIER], "target")
    argv = ["bash", str(ROOT / "tools" / "trim_context_gate.sh"), str(t)]
    if count is not None:
        if not re.fullmatch(r"[0-9]{1,6}", count):
            raise Refused("refused: count is not a number")
        argv.append(count)
    return run(argv, cwd=ROOT)


def _output_file(path):
    p = inside(path, [ROOT / "output"], "path")
    if not p.is_file():
        raise Refused("refused: path is not a file")
    return p


def reveal(path):
    return run(["open", "-R", str(_output_file(path))])


def print_file(path):
    return run(["lpr", str(_output_file(path))])


def pdf_text(path, out=None):
    p = _output_file(path)
    if p.suffix.lower() != ".pdf":
        raise Refused("refused: path is not a PDF")
    if out is None:
        return run(["pdftotext", "-layout", str(p), "-"])
    o = Path(out)
    if not o.is_absolute() or not out.endswith("-shipped.txt") or out.startswith("-"):
        raise Refused("refused: the text file must be an absolute path ending in -shipped.txt")
    real = o.parent.resolve() / o.name
    temps = {Path(tempfile.gettempdir()).resolve(), Path("/tmp").resolve()}
    if not o.parent.is_dir() or not any(t in real.parents for t in temps) or real.is_symlink():
        raise Refused("refused: the text file must sit in an existing scratch folder under the temp folder")
    return run(["pdftotext", "-layout", str(p), str(real)])


ACTIONS = {"repo-info": (repo_info, 1, 1), "repo-clone": (repo_clone, 1, 1),
           "repo-clone-remove": (repo_clone_remove, 1, 1), "inbox-remove": (inbox_remove, 1, 1),
           "repost-check": (repost_check, 1, 1),
           "ashby-posting": (ashby_posting, 2, 3), "remote-heads": (remote_heads, 0, 0),
           "changed-public": (changed_public, 0, 0),
           "ignored": (ignored, 1, 1), "grep-ref": (grep_ref, 2, 2), "render-cv": (render_cv, 2, 2),
           "render-cv-clean": (render_cv_clean, 1, 1), "trim-gate": (trim_gate, 1, 2),
           "reveal": (reveal, 1, 1), "print": (print_file, 1, 1), "pdf-text": (pdf_text, 1, 2),
           "outreach-search": (outreach_search, 1, 1), "posting-ld": (posting_ld, 1, 1)}


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] not in ACTIONS:
        print("usage: skill_cmd.py ACTION [VALUE...]; actions: " + ", ".join(ACTIONS), file=sys.stderr)
        return 2
    fn, lo, hi = ACTIONS[argv[0]]
    if not lo <= len(argv) - 1 <= hi:
        print(f"refused: {argv[0]} takes {lo}-{hi} values", file=sys.stderr)
        return 2
    try:
        return fn(*argv[1:])
    except Refused as e:
        print(e, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
