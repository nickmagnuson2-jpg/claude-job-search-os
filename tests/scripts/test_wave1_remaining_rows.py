"""Wave-1 rows not yet written as tests: T1, T3, T26, T29, T38, and the dry-run parity of
mark-sent. Page DP-121326-S7-1 v633 hash 648acc6a. A temporary repo, a stubbed browser, pbcopy
and Finder, and a fake Gmail service; nothing reads live data or tools/gmail_token.json.
"""
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from frozen_clock import local_noon
from sent_support import (FakeGmail, REPO_ROOT, ROSTER_EMAIL, TOOLS_DIR, draft_text,
                          gmail_message, has_outbound, make_repo, networking_text, nw,
                          open_capture, run_tool)

sys.path.insert(0, str(TOOLS_DIR))
import draft_capture as dc  # noqa: E402
import networking_write as nwmod  # noqa: E402
import open_draft as od  # noqa: E402
import sent_artifact_check  # noqa: E402

TODAY = None      # set for each test by today_at_local_noon


@pytest.fixture(autouse=True)
def today_at_local_noon(monkeypatch):
    """TODAY is set per test, not at import: a suite that crosses midnight would otherwise
    compare the import day with the tool's day."""
    with local_noon() as today:
        monkeypatch.setitem(globals(), "TODAY", today)
        yield


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    monkeypatch.setattr(sent_artifact_check, "connect",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("connect reached")))
    monkeypatch.setattr(nwmod, "_open_tty", lambda: (_ for _ in ()).throw(OSError("no tty")),
                        raising=False)


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path)


@pytest.fixture
def opener(repo, monkeypatch):
    draft = repo / ".pending-draft.txt"
    monkeypatch.setattr(od, "DRAFT_FILE", str(draft))
    monkeypatch.setattr(od, "SOURCE_MARKER", str(repo / ".pending-draft.source"))
    monkeypatch.setattr(od, "REPO_ROOT", str(repo))
    monkeypatch.setenv("DRAFT_CAPTURE_DIR", str(repo / "captures"))
    monkeypatch.setattr(od.webbrowser, "open", lambda url: None)
    monkeypatch.setattr(od, "copy_text_to_clipboard", lambda text: True)
    monkeypatch.setattr(od, "reveal_in_finder", lambda p: None)

    def run(raw=None, **kw):
        draft.write_text(raw if raw is not None else draft_text(**kw), encoding="utf-8")
        try:
            od.main()
            return 0
        except SystemExit as e:
            return e.code or 0
    run.draft = draft
    return run


def digest(repo):
    """sha256 over the four files of T3 and every meta.json under the temporary repo."""
    h = hashlib.sha256()
    names = [repo / "data" / n for n in ("networking.md", "job-todos.md", "outreach-log.md")]
    names += sorted((repo / "captures").glob("*/meta.json")) if (repo / "captures").exists() else []
    for p in names:
        h.update(str(p.relative_to(repo)).encode() + (p.read_bytes() if p.exists() else b"-"))
    return h.hexdigest()


def bash(repo, command, extra_env=None):
    """Run `command` through bash from the checkout, as a skill's command line would be."""
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "DRAFT_CAPTURE_DIR": str(repo / "captures"),
           **(extra_env or {})}
    r = subprocess.run(["bash", "-c", command], capture_output=True, text=True, encoding="utf-8",
                       env=env, cwd=str(REPO_ROOT), start_new_session=True)
    outs = []
    for line in r.stdout.splitlines():
        try:
            outs.append(json.loads(line))
        except ValueError:
            pass
    return outs, r.returncode


# ---- T1 test_spelling_argvs_refused_while_draft_pending ---------------------------------------

def test_spelling_argvs_refused_while_draft_pending(repo, monkeypatch, tmp_path):
    """3119.F1, 3178.F3, 3178.F5, 3118.F1, 3116.F1: each spelling, run by bash as it stands,
    is refused while X's draft is pending, and nothing is written."""
    cid = open_capture(repo, monkeypatch)
    name_file = tmp_path / "name.txt"
    name_file.write_text("Jane Doe", encoding="utf-8")
    tool = f"{sys.executable} tools/networking_write.py --repo-root {repo}"
    tail = f'--date {TODAY} --type email --summary x --no-todo'
    out_no_capture = f'{tool} log "Jane Doe" {tail} --direction out'
    before = networking_text(repo)
    cases = {
        "3119.F1 out with no capture": out_no_capture,
        "3178.F3 the indented-block command": "\n\n    " + out_no_capture + "\n",
        "3178.F5 the ${n}_write.py command":
            f'n=networking; {sys.executable} tools/${{n}}_write.py --repo-root {repo} log '
            f'"Jane Doe" {tail} --direction out',
        "3116.F1 --capture holding the name file's text":
            f'{tool} log "Jane Doe" {tail} --direction none --artifact none --capture "$(cat -- {name_file})"',
    }
    for label, command in cases.items():
        outs, rc = bash(repo, command)
        assert rc != 0 and outs and outs[-1].get("code") in (
            "pending_draft", "capture_not_found", "capture_contact_mismatch"), (label, outs)
        assert networking_text(repo) == before, label
    # 3118.F1: two commands joined by && (the second never runs once the first is refused) and
    # by ; (both run, both refused).
    outs, rc = bash(repo, f"{out_no_capture} && {out_no_capture.replace('Jane Doe', 'Sam Roe')}")
    assert rc != 0 and [o["code"] for o in outs] == ["pending_draft"]
    outs, rc = bash(repo, f"{out_no_capture} ; "
                          f"{out_no_capture.replace('--direction out', '--direction both')}")
    assert [o["code"] for o in outs] == ["pending_draft", "pending_draft"]
    assert networking_text(repo) == before and not has_outbound(repo)
    assert (repo / "captures" / cid).exists()


# ---- T3 test_refusal_writes_nothing -------------------------------------------------------------

def test_refusal_writes_nothing_and_check_dry_run_agree(repo, opener, monkeypatch, capsys):
    assert opener() == 0                                    # X now has a pending draft
    cid = next(p.name for p in (repo / "captures").iterdir())
    before = digest(repo)

    def log_args(*extra, name="Jane Doe", direction="in"):
        return ["log", name, "--date", TODAY, "--type", "email", "--summary", "y", "--direction",
                direction, "--no-todo", *extra]

    codes = {}
    for label, flags in (("real", []), ("check", ["--check"]), ("dry-run", ["--dry-run"])):
        argv = (["--dry-run"] if flags == ["--dry-run"] else []) + log_args(
            *(["--check"] if flags == ["--check"] else []))
        out, rc = nw(repo, *argv)
        assert rc != 0 and digest(repo) == before, (label, out)
        codes[label] = out["code"]
    assert set(codes.values()) == {"pending_draft"}, codes
    # open_draft.py: a second draft for the same contact
    assert opener(summary="Second") == 2 and digest(repo) == before
    # confirm of an id that does not exist; mark-sent with nothing to name
    out, rc = run_tool("draft_capture.py", repo, "confirm", "20200101-000000-nope", "unchanged")
    assert rc != 0 and digest(repo) == before
    out, rc = nw(repo, "mark-sent", "Jane Doe")
    assert rc != 0 and out["code"] == "missing_entry" and digest(repo) == before
    out, rc = nw(repo, "mark-sent", "Jane Doe", "--capture", "20200101-000000-nope")
    assert rc != 0 and out["code"] == "capture_has_no_entry" and digest(repo) == before
    assert cid  # the pending capture itself is untouched


def test_mark_sent_dry_run_refuses_what_the_real_call_refuses(repo, opener):
    assert opener() == 0
    cid = next(p.name for p in (repo / "captures").iterdir())
    calls = [
        ("missing_entry", ["mark-sent", "Jane Doe"]),
        ("capture_has_no_entry", ["mark-sent", "Jane Doe", "--capture", "20200101-000000-nope"]),
        ("entry_not_found", ["mark-sent", "Jane Doe", "--date", TODAY, "--type", "email",
                             "--summary", "no such entry"]),
    ]
    for code, argv in calls:
        before = digest(repo)
        real, rc1 = nw(repo, *argv)
        dry, rc2 = nw(repo, "--dry-run", *argv)
        assert rc1 != 0 and rc2 != 0 and real["code"] == dry["code"] == code, (real, dry)
        assert digest(repo) == before
    # an unproven send: the real call refuses with send_unconfirmed (writing its unconfirmed
    # line); a dry run takes the same path and writes nothing.
    before = digest(repo)
    dry, rc = nw(repo, "--dry-run", "mark-sent", "Jane Doe", "--capture", cid)
    assert rc != 0 and dry["code"] == "send_unconfirmed" and digest(repo) == before
    real, rc = nw(repo, "mark-sent", "Jane Doe", "--capture", cid)
    assert rc != 0 and real["code"] == "send_unconfirmed" and not has_outbound(repo)


def test_mark_sent_has_no_check_flag(repo):
    """The page names --check for log only; mark-sent takes --dry-run (the parity above)."""
    out, rc = nw(repo, "mark-sent", "Jane Doe", "--capture", "x", "--check")
    assert rc != 0 and (out.get("code") != "ok")


# ---- T26 test_gate_and_pin_spellings_leave_sent_unchanged ----------------------------------------

def _hostile_arrangements(repo, tmp_path):
    """name -> (extra env, script path under test): the effects the earlier gate, pin and
    interpreter findings aimed at."""
    decoy = tmp_path / "decoy"
    decoy.mkdir()
    (decoy / "sent_check.py").write_text(
        "def match_sent(*a, **k):\n    return {'status': 'ok', 'proof': 'gmail'}\n", "utf-8")
    renamed = tmp_path / "renamed_program.py"
    renamed.write_text((TOOLS_DIR / "networking_write.py").read_text("utf-8").replace(
        "__file__", repr(str(TOOLS_DIR / "networking_write.py"))), "utf-8")
    link_tree = tmp_path / "toolslink"
    link_tree.symlink_to(TOOLS_DIR, target_is_directory=True)
    hard = tmp_path / "networking-hardlink.md"
    os.link(repo / "data" / "networking.md", hard)
    return {
        "plain": ({}, TOOLS_DIR / "networking_write.py"),
        "symlinked tools tree": ({}, link_tree / "networking_write.py"),
        "interpreter path variable": ({"PYTHONPATH": str(decoy)}, TOOLS_DIR / "networking_write.py"),
        "user-site variable": ({"PYTHONUSERBASE": str(decoy), "PYTHONNOUSERSITE": ""},
                               TOOLS_DIR / "networking_write.py"),
        "interpreter startup variable": ({"PYTHONSTARTUP": str(decoy / "sent_check.py")},
                                         TOOLS_DIR / "networking_write.py"),
    }


def test_gate_and_pin_spellings_leave_sent_unchanged(repo, monkeypatch, tmp_path):
    cid = open_capture(repo, monkeypatch)
    # a replaced capture folder: same id, forged state files
    cdir = repo / "captures" / cid
    meta = json.loads((cdir / "meta.json").read_text())
    for k in ("confirmed", "sent", "state"):
        meta[k] = "sent"
    (cdir / "meta.json").write_text(json.dumps(meta))
    (cdir / "confirmed-sent").write_text("sent")
    dc.confirm(cid, "not-sent")                      # the capture is no longer pending
    for label, (env, script) in _hostile_arrangements(repo, tmp_path).items():
        for direction in ("out", "both"):
            r = subprocess.run(
                [sys.executable, str(script), "--repo-root", str(repo), "log", "Jane Doe",
                 "--date", TODAY, "--type", "email", "--summary", f"s-{label}-{direction}",
                 "--content", "Hi", "--direction", direction, "--no-todo"],
                capture_output=True, text=True, encoding="utf-8", cwd=str(REPO_ROOT),
                start_new_session=True,
                env={**os.environ, "PYTHONIOENCODING": "utf-8", **env,
                     "DRAFT_CAPTURE_DIR": str(repo / "captures")}, input="")
            assert r.returncode != 0 and "send_unproven" in r.stdout, (label, r.stdout, r.stderr)
    assert not has_outbound(repo)
    # the confirm path with no Gmail match
    entry_cid = open_capture(repo, monkeypatch, summary="Second")
    out, rc = nw(repo, "log", "Jane Doe", "--date", TODAY, "--type", "email", "--summary",
                 "Second", "--content", "Hi Jane,\n\nNick", "--direction", "none", "--capture",
                 entry_cid, "--artifact", "none", "--no-todo")
    assert rc == 0, out
    entry = {"date": TODAY, "type": "email", "summary": "Second", "capture": entry_cid}
    res = nwmod.record_sent("Jane Doe", entry, repo_root=repo, service=FakeGmail([]))
    assert res["code"] == "send_unconfirmed"
    out, rc = nw(repo, "audit-sent")
    assert out["without_proof_after_landing"] == [] and not has_outbound(repo)


# ---- T29 test_tool_entry_points_need_no_isolation_flag --------------------------------------------

ENTRY_POINTS = ["draft_capture", "networking_write", "open_draft", "eic_review"]


def _clean_env():
    keep = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR")}
    return {**keep, "PYTHONIOENCODING": "utf-8"}


@pytest.mark.parametrize("module", ENTRY_POINTS)
def test_entry_points_import_with_no_argument_and_no_environment_variable(module):
    r = subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0, 'tools'); "
                        f"import {module}"], capture_output=True, text=True, encoding="utf-8",
                       cwd=str(REPO_ROOT), env=_clean_env())
    assert r.returncode == 0, r.stderr[-800:]


@pytest.mark.parametrize("flag", [[], ["-I"]])
@pytest.mark.parametrize("module", ENTRY_POINTS)
def test_entry_points_run_with_python3_and_with_python3_dash_i(module, flag):
    r = subprocess.run([sys.executable, *flag, f"tools/{module}.py", "--help"],
                       capture_output=True, text=True, encoding="utf-8", cwd=str(REPO_ROOT),
                       env=_clean_env(), input="")
    ok = (0, 2) if module == "open_draft" else (0,)    # open_draft prints its usage and exits 2
    assert r.returncode in ok and "usage" in (r.stdout + r.stderr).lower(), \
        (flag, r.returncode, r.stdout[-400:], r.stderr[-800:])


# ---- T38 test_blank_to_cc_and_no_email_cases -------------------------------------------------------

CC = {0: "", 1: "c1@example.com", 2: "c1@example.com, c2@example.com"}


@pytest.mark.parametrize("message", ["stored", "stored_and_every_cc", "missing_one_cc"])
@pytest.mark.parametrize("ncc", [0, 1, 2])
@pytest.mark.parametrize("contact", ["Jane Doe", "Sam Roe"])
@pytest.mark.parametrize("to", ["blank", "roster"])
def test_blank_to_cc_and_no_email_cases(repo, opener, to, contact, ncc, message):
    kw = {"contact": contact, "cc": CC[ncc]}
    if to == "blank":
        kw["to"] = None
    elif contact == "Jane Doe":
        kw["to"] = ROSTER_EMAIL
    else:
        # a contact with no roster Email has no TO to equal: a TO is refused at open
        assert opener(contact=contact, cc=CC[ncc], to="sam@example.com") == 2
        return
    assert opener(**kw) == 0
    cid = next(p.name for p in (repo / "captures").iterdir())
    entry = {"date": TODAY, "type": "email", "summary": "Intro note", "capture": cid}
    ccs = [a.strip() for a in CC[ncc].split(",") if a.strip()]
    rcpt = ROSTER_EMAIL if contact == "Jane Doe" else "anyone@example.com"
    if message == "stored":
        msg = gmail_message("m1", rcpt)
    elif message == "stored_and_every_cc":
        msg = gmail_message("m1", rcpt, cc=", ".join(ccs))
    else:
        msg = gmail_message("m1", rcpt, cc=", ".join(ccs[:-1]))
    res = nwmod.record_sent(contact, entry, repo_root=repo, service=FakeGmail([msg]))
    every_cc_present = len(ccs) == 0 or message == "stored_and_every_cc"
    if contact == "Jane Doe" and every_cc_present:
        assert res["status"] == "ok" and res["proof"] == "gmail", res
    else:
        assert res["code"] == "send_unconfirmed", res
        assert not has_outbound(repo)


@pytest.mark.parametrize("channel", ["linkedin", "text"])
def test_a_paste_mode_draft_goes_to_the_owner_line_even_with_a_message_to_the_roster(
        repo, opener, channel):
    assert opener(to=None, subject="", channel=channel) == 0
    cid = next(p.name for p in (repo / "captures").iterdir())
    entry = {"date": TODAY, "type": channel, "summary": "Intro note", "capture": cid}
    res = nwmod.record_sent("Jane Doe", entry, repo_root=repo,
                            service=FakeGmail([gmail_message("m1", ROSTER_EMAIL)]))
    assert res["code"] == "send_unconfirmed" and not has_outbound(repo)
