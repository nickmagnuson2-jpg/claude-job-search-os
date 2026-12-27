"""Shared support for the one-writer sent-proof tests (page DP-121326-S7-1 v582 b244cac1).

A temporary repo, a fake Gmail service passed as the `service` argument of an in-process call,
a fake terminal passed as `tty`, and helpers that open and log a draft the way open_draft.py
does. Nothing here reads live data, tools/gmail_token.json or /dev/tty.
"""
import base64
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS_DIR = REPO_ROOT / "tools"
sys.path.insert(0, str(TOOLS_DIR))

ROSTER_EMAIL = "jane@example.com"
NETWORKING = f"""\
# Networking

## Contacts

| Name | Company | Role | Relationship | Added | Last Interaction | Email |
| --- | --- | --- | --- | --- | --- | --- |
| Jane Doe | Acme Corp | PM | peer | 2026-01-01 | — | {ROSTER_EMAIL} |
| Sam Roe | Beta Inc | VP | peer | 2026-01-01 | — | — |

## Interaction Log

### Jane Doe — Acme Corp

### Sam Roe — Beta Inc

"""
OUTREACH = """\
# Outreach Log

| Date | Skill | Channel | Recipient | Company | Subject / Summary | Status | Artifact |
| --- | --- | --- | --- | --- | --- | --- | --- |
"""


def make_repo(tmp_path):
    (tmp_path / "data").mkdir(parents=True, exist_ok=True)
    (tmp_path / "data" / "networking.md").write_text(NETWORKING, encoding="utf-8")
    (tmp_path / "data" / "outreach-log.md").write_text(OUTREACH, encoding="utf-8")
    (tmp_path / "data" / "job-todos.md").write_text("# Todos\n", encoding="utf-8")
    return tmp_path


class FakeTty:
    """Stands for the controlling terminal: records what is written, answers readline."""

    def __init__(self, *lines):
        self.lines = list(lines)
        self.out = []

    def write(self, s):
        self.out.append(s)
        return len(s)

    def flush(self):
        pass

    def readline(self):
        return (self.lines.pop(0) + "\n") if self.lines else ""

    def close(self):
        pass

    @property
    def text(self):
        return "".join(self.out)


def gmail_message(mid, to, cc="", bcc="", subject="Intro", labels=("SENT",), at=None,
                  body=None):
    at = time.time() + 120 if at is None else at
    headers = [{"name": "To", "value": to}, {"name": "Subject", "value": subject}]
    if cc:
        headers.append({"name": "Cc", "value": cc})
    if bcc:
        headers.append({"name": "Bcc", "value": bcc})
    payload = {"headers": headers}
    if body is not None:
        payload.update(mimeType="text/plain", body={
            "data": base64.urlsafe_b64encode(body.encode("utf-8")).decode("ascii")})
    return {"id": mid, "labelIds": list(labels), "internalDate": str(int(at * 1000)),
            "payload": payload}


class _Exec:
    def __init__(self, fn):
        self.fn = fn

    def execute(self):
        return self.fn()


class FakeGmail:
    """users().messages().list/get, metadata only, except a message made with a
    `body`. Raises when asked for the body of any other."""

    def __init__(self, messages=(), raises=None):
        self.store = {m["id"]: m for m in messages}
        self.raises = raises
        self.calls = []

    def users(self):
        return self

    def messages(self):
        return self

    def list(self, **kw):
        self.calls.append(("list", kw))
        if self.raises:
            raise self.raises
        return _Exec(lambda: {"messages": [{"id": i} for i in self.store]})

    def get(self, userId="me", id=None, format="full", **kw):
        self.calls.append(("get", {"id": id, "format": format, **kw}))
        if self.raises:
            raise self.raises
        assert format == "metadata" or "body" in self.store.get(id, {}).get("payload", {}), \
            "match_sent must never read a body"
        if id not in self.store:
            raise KeyError(id)
        return _Exec(lambda: self.store[id])


def draft_text(to=ROSTER_EMAIL, cc="", subject="Intro", contact="Jane Doe",
               summary="Intro note", channel="email", body="Hi Jane,\n\nNick\n", extra=""):
    head = [f"CONTACT: {contact}", f"SUMMARY: {summary}", f"CHANNEL: {channel}"]
    if to is not None:
        head.append(f"TO: {to}")
    if cc:
        head.append(f"CC: {cc}")
    if subject:
        head.append(f"SUBJECT: {subject}")
    return "\n".join(head) + ("\n" + extra if extra else "") + "\nBODY:\n" + body


def run_tool(script, repo, *args, extra_env=None, stdin=None):
    """Run a tools/ script with no controlling terminal (start_new_session)."""
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "DRAFT_CAPTURE_DIR": str(repo / "captures")}
    env.update(extra_env or {})
    r = subprocess.run([sys.executable, str(TOOLS_DIR / script), *[str(a) for a in args]],
                       capture_output=True, text=True, encoding="utf-8", env=env,
                       cwd=str(REPO_ROOT), start_new_session=True,
                       input=stdin if stdin is not None else "")
    try:
        out = json.loads(r.stdout.strip().splitlines()[-1]) if r.stdout.strip() else {}
    except ValueError:
        out = {"status": "error", "code": "no_json", "stdout": r.stdout, "stderr": r.stderr}
    return out, r.returncode


def nw(repo, *args, **kw):
    return run_tool("networking_write.py", repo, "--repo-root", repo, *args, **kw)


def networking_text(repo):
    return (Path(repo) / "data" / "networking.md").read_text(encoding="utf-8")


def open_capture(repo, monkeypatch, **draft_kw):
    """What open_draft.py stores for a form-A draft: the capture with its contact, channel,
    mode and cc in meta. Returns the capture id."""
    import draft_capture
    monkeypatch.setenv("DRAFT_CAPTURE_DIR", str(Path(repo) / "captures"))
    text = draft_text(**draft_kw)
    return draft_capture.capture(text, kind="email", skill="cold-outreach",
                                 contact=draft_kw.get("contact", "Jane Doe"),
                                 channel=draft_kw.get("channel", "email"), mode="compose",
                                 cc=draft_kw.get("cc", ""))


def log_capture(repo, capture_id, summary="Intro note", name="Jane Doe", body="Hi Jane,\n\nNick",
                typ="email"):
    today = datetime.now().strftime("%Y-%m-%d")
    return nw(repo, "log", name, "--date", today, "--type", typ, "--summary", summary,
              "--content", body, "--direction", "none", "--capture", capture_id,
              "--artifact", "none", "--no-todo")


def logged_entry(repo, monkeypatch, **draft_kw):
    """Open a capture and log it plain. Returns (capture id, entry dict, networking text)."""
    cid = open_capture(repo, monkeypatch, **draft_kw)
    out, rc = log_capture(repo, cid, summary=draft_kw.get("summary", "Intro note"),
                          name=draft_kw.get("contact", "Jane Doe"),
                          typ=draft_kw.get("channel", "email"))
    assert rc == 0, out
    entry = {"date": datetime.now().strftime("%Y-%m-%d"),
             "type": draft_kw.get("channel", "email"),
             "summary": draft_kw.get("summary", "Intro note"), "capture": cid}
    return cid, entry, networking_text(repo)


def has_outbound(repo):
    return "(outbound)" in networking_text(repo) or "(two-way)" in networking_text(repo)


def aware_now():
    return datetime.now(timezone.utc)


def run_with_pty(script, repo, *args, owner_line=None, extra_env=None, wait=15):
    """Run a tools/ script with a controlling terminal that the test owns. Returns
    (stdout text, text seen on the terminal, exit code). stdout is a pipe, so anything the
    tool prints to the terminal is separate from what it prints to stdout."""
    import pty
    import select
    r_fd, w_fd = os.pipe()
    env = {**os.environ, "PYTHONIOENCODING": "utf-8",
           "DRAFT_CAPTURE_DIR": str(Path(repo) / "captures"), **(extra_env or {})}
    argv = [sys.executable, str(TOOLS_DIR / script), *[str(a) for a in args]]
    pid, master = pty.fork()
    if pid == 0:                                # child: session leader on the pty
        os.close(r_fd)
        os.dup2(w_fd, 1)
        os.chdir(str(REPO_ROOT))
        os.execve(sys.executable, argv, env)
    os.close(w_fd)
    seen, sent, deadline = b"", False, time.time() + wait
    while time.time() < deadline:
        ready, _, _ = select.select([master], [], [], 0.2)
        if ready:
            try:
                chunk = os.read(master, 4096)
            except OSError:
                chunk = b""
            if not chunk:                       # the child closed its terminal: it has exited
                _, status = os.waitpid(pid, 0)
                out = os.read(r_fd, 1 << 20).decode("utf-8", "replace")
                os.close(r_fd)
                return out, seen.decode("utf-8", "replace"), os.waitstatus_to_exitcode(status)
            seen += chunk
        if owner_line is not None and not sent and b"this records" in seen \
                or owner_line is not None and not sent and b"EMAIL" in seen and b"?" in seen:
            os.write(master, (owner_line + "\n").encode())
            sent = True
        done, status = os.waitpid(pid, os.WNOHANG)
        if done:
            try:
                while select.select([master], [], [], 0.1)[0]:
                    chunk = os.read(master, 4096)
                    if not chunk:
                        break
                    seen += chunk
            except OSError:
                pass
            out = os.read(r_fd, 1 << 20).decode("utf-8", "replace")
            os.close(r_fd)
            return out, seen.decode("utf-8", "replace"), os.waitstatus_to_exitcode(status)
    os.kill(pid, 9)
    os.waitpid(pid, 0)
    raise AssertionError("pty run timed out: " + seen.decode("utf-8", "replace"))


def settle(repo, capture_id, status="unchanged"):
    """Mark a capture confirmed in its meta, so a second draft to the same contact may open
    (the real order: confirm the first, then open the second)."""
    p = Path(repo) / "captures" / capture_id / "meta.json"
    p.write_text(json.dumps({**json.loads(p.read_text()), "status": status}))
