"""`stored` in a writer's result says whether the text of the call is in the file.

/act deletes an inbox file and the inbox drain removes a block on that field alone, so a
writer that answers ok while it dropped a note loses the note. Every case here runs the real
script on a small invented repo.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

TOOLS = Path(__file__).resolve().parents[2] / "tools"

TARGETS = """\
# hand-kept comment
companies:
  - name: Acme
    active: true
    ats: ashby
    slug: acme
    lane: lane-b
    outreach: true
    role_filters:
      - ops
      - strategy
    notes: Found at the spring fair
rejected:
  - name: Globex
    date: '2026-01-01'
    reason: wrong customer
"""
PIPELINE = """\
# Pipeline

## Active

| Company | Role | Stage | Date Updated | Next Action | CV Used | Notes | URL |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Northwind | CoS | Applied | 2026-01-02 | Wait | cv.pdf | via referral | https://example.com/a |
| Initech | Ops | Researching | 2026-01-03 | Read | — | — | — |

## Archived

| Company | Role | Stage | Date Updated | Next Action | CV Used | Notes | URL |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Umbrella | PM | Withdrawn | 2026-01-04 | — | — | — | — |
"""
NETWORKING = """\
# Networking

## Contacts

| Name | Company | Role | Relationship | Added | Last Interaction | Email |
| --- | --- | --- | --- | --- | --- | --- |
| Jordan Sample | Acme | PM | peer | 2026-01-01 | — | jordan@example.com |

## Interaction Log

### Jordan Sample — Acme

"""
FILES = {"scan-targets.yaml": TARGETS, "job-pipeline.md": PIPELINE, "networking.md": NETWORKING,
         "job-todos.md": "# T\n\n## Active\n\n| Task | Priority | Due | Status | Notes |\n"
                         "| --- | --- | --- | --- | --- |\n\n## Completed\n\n"
                         "| Task | Priority | Completed | Notes |\n| --- | --- | --- | --- |\n"}


@pytest.fixture
def root(tmp_path):
    (tmp_path / "data").mkdir()
    for name, text in FILES.items():
        (tmp_path / "data" / name).write_text(text, encoding="utf-8")
    return tmp_path


def run(root, script, *args):
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "DRAFT_CAPTURE_DIR": str(root / "captures")}
    r = subprocess.run([sys.executable, str(TOOLS / script), "--repo-root", str(root), *args],
                       capture_output=True, text=True, encoding="utf-8", env=env, cwd=root)
    try:
        return json.loads(r.stdout.strip().splitlines()[-1]), r.returncode
    except (ValueError, IndexError):
        raise AssertionError(f"no JSON: {r.stdout!r} / {r.stderr!r}")


def data(root, name):
    return (root / "data" / name).read_text(encoding="utf-8")


def row(root, company):
    line = next(l for l in data(root, "job-pipeline.md").splitlines() if l.startswith(f"| {company} |"))
    return [c.strip() for c in line.strip("|").split("|")]


# --- target-add and target-reject on a known company ---------------------------------------

@pytest.mark.parametrize("args,lost", [
    (["target-add", "Acme"], None),
    (["target-add", "acme"], None),
    (["target-add", "Acme", "--notes", "Found at the spring fair"], None),
    (["target-add", "Acme", "--notes", "spring fair"], None),
    (["target-add", "Acme", "--lane", "lane-b", "--ats", "ashby", "--slug", "acme", "--outreach",
      "--role-filters", "ops, strategy"], None),
    (["target-add", "Acme", "--role-filters", "strategy,ops"], None),
    (["target-add", "Acme", "--ats", "ashby"], None),
    (["target-add", "Acme", "--notes", "Raised a round"], "Raised a round"),
    (["target-add", "Acme", "--notes", "spring fai"], "spring fai"),
    (["target-add", "Acme", "--lane", "lane"], "lane"),
    (["target-add", "Acme", "--ats", "lever"], "lever"),
    (["target-add", "Acme", "--ats", "ashby", "--slug", "acme-two"], "acme-two"),
    (["target-add", "Acme", "--careers-url", "https://example.com/jobs"], "https://example.com/jobs"),
    (["target-add", "Acme", "--role-filters", "ops,finance"], "finance"),
    (["target-add", "Globex"], "rejected"),
    (["target-add", "Globex", "--notes", "wrong customer"], "wrong customer"),
    (["target-reject", "Globex"], None),
    (["target-reject", "Globex", "--reason", "wrong customer"], None),
    (["target-reject", "Globex", "--reason", "too far away"], "too far away"),
    (["target-reject", "Globex", "--lane", "lane-c"], "lane-c"),
    (["target-reject", "Acme"], "companies"),
    (["target-reject", "Acme", "--reason", "too far away"], "too far away"),
], ids=lambda v: " ".join(v) if isinstance(v, list) else None)
@pytest.mark.parametrize("dry", [[], ["--dry-run"]], ids=["real", "dry"])
def test_a_known_company_is_ok_only_when_its_row_holds_the_text(root, args, lost, dry):
    out, code = run(root, "act_apply.py", *dry, *args)
    assert data(root, "scan-targets.yaml") == TARGETS
    assert out["added"] is False
    if lost:
        assert code == 1 and out["status"] == "error" and out["code"] == "not_stored", out
        assert lost in out["message"] and out["stored"] is False
    else:
        assert code == 0 and out["status"] == "ok" and out["stored"] is (not dry), out
        assert out["action"] == args[0]


@pytest.mark.parametrize("outreach", [False, True])
def test_the_outreach_mark_counts_as_text_of_the_call(root, outreach):
    p = root / "data/scan-targets.yaml"
    p.write_text(TARGETS.replace("outreach: true", "outreach: false"), encoding="utf-8")
    out, code = run(root, "act_apply.py", "target-add", "Acme", *(["--outreach"] if outreach else []))
    assert (code == 1) == outreach and (out.get("code") == "not_stored") == outreach


@pytest.mark.parametrize("args,row", [
    (["target-add", "Hooli"], {"name": "Hooli", "active": True, "outreach": False}),
    (["target-reject", "Hooli"], {"name": "Hooli"}),
], ids=["add", "reject"])
def test_a_new_row_holds_only_the_given_fields(root, args, row):
    assert run(root, "act_apply.py", *args)[1] == 0
    doc = yaml.safe_load(data(root, "scan-targets.yaml"))
    new = doc["companies" if args[0] == "target-add" else "rejected"][-1]
    new.pop("date", None)
    assert new == row


# --- the stored field of each writer -------------------------------------------------------

LOG = ["log", "Jordan Sample", "--type", "other", "--direction", "none", "--no-todo"]
STORED = [
    ("pipe_write.py", ["add", "Hooli", "PM"], True),
    ("pipe_write.py", ["add", "Northwind", "CoS"], True),
    ("pipe_write.py", ["add", "northwind", "cos", "--url", "https://example.com/a",
                       "--notes", "via referral", "--stage", "applied"], True),
    ("pipe_write.py", ["add", "Northwind", "CoS", "--url", "https://example.com/b"], False),
    ("pipe_write.py", ["add", "Northwind", "CoS", "--notes", "asks for five years"], False),
    ("pipe_write.py", ["add", "Northwind", "CoS", "--stage", "Offer"], False),
    ("pipe_write.py", ["add", "Northwind", "CoS", "--next-action", "Call them"], False),
    ("pipe_write.py", ["add", "Northwind", "CoS", "--next-action", "Wait"], True),
    ("pipe_write.py", ["add", "Northwind", "CoS", "--fit-reason", "too junior"], False),
    ("pipe_write.py", ["note", "Northwind", "--append", "asks for five years"], True),
    ("networking_write.py", ["add", "Robin Example"], True),
    ("networking_write.py", ["add", "Jordan Sample"], True),
    ("networking_write.py", ["add", "jordan sample", "--company", "acme", "--role", "PM",
                             "--email", "Jordan@example.com", "--relationship", "peer"], True),
    ("networking_write.py", ["add", "Jordan Sample", "--company", "Hooli"], False),
    ("networking_write.py", ["add", "Jordan Sample", "--role", "CEO"], False),
    ("networking_write.py", ["add", "Jordan Sample", "--email", "j@example.com"], False),
    ("networking_write.py", ["add", "Jordan Sample", "--relationship", "recruiter"], False),
    ("networking_write.py", [*LOG, "--summary", "met again"], True),
    ("networking_write.py", [*LOG, "--summary", "met again", "--check"], False),
    ("person_write.py", ["create", "Robin Example", "--company", "Hooli"], True),
    ("person_write.py", ["create", "Casey Known"], True),
    ("person_write.py", ["create", "Casey Known", "--company", "Acme", "--role", "PM",
                         "--relationship", "peer", "--profile", "p.md"], True),
    ("person_write.py", ["create", "Casey Known", "--company", "Acm"], False),
    ("person_write.py", ["create", "Casey Known", "--role", "Acme"], False),
    ("person_write.py", ["create", "Casey Known", "--relationship", "recruiter"], False),
    ("person_write.py", ["create", "Casey Known", "--profile", "q.md"], False),
    ("person_write.py", ["create", "Other Person", "--slug", "casey-known"], False),
    ("person_write.py", ["add-entry", "casey-known", "--section", "owed", "--text", "a memo"], True),
    ("act_apply.py", ["pipeline-add", "Hooli", "--url", "https://example.com/h"], True),
    ("act_apply.py", ["pipeline-add", "Northwind", "--role", "CoS"], True),
    ("act_apply.py", ["contact-add", "Robin Example", "--content", "hello"], True),
    ("act_apply.py", ["contact-add", "Jordan Sample", "--content", "hello"], True),
    ("act_apply.py", ["contact-add", "Jordan Sample", "--company", "Acme"], True),
    ("act_apply.py", ["contact-add", "Jordan Sample", "--company", "Hooli"], False),
    ("act_apply.py", ["notes-add", "--content", "hello"], True),
    ("act_apply.py", ["notes-add", "--content", "hello", "--company-slug", "acme"], True),
    ("act_apply.py", ["company-note-add", "acme", "--content", "hello"], True),
    ("act_apply.py", ["target-add", "Hooli", "--notes", "n"], True),
    ("act_apply.py", ["target-reject", "Hooli", "--reason", "n"], True),
    ("todo_write.py", ["add", "call the dentist"], True),
]


@pytest.fixture
def people(root):
    out, code = run(root, "person_write.py", "create", "Casey Known", "--company", "Acme",
                    "--role", "PM", "--relationship", "peer", "--profile", "p.md")
    assert code == 0, out
    return root


@pytest.mark.parametrize("script,args,stored", STORED, ids=lambda v: " ".join(v) if isinstance(v, list) else None)
def test_the_result_says_whether_the_text_is_in_the_file(people, script, args, stored):
    out, code = run(people, script, *args)
    assert code == 0 and out["status"] == "ok" and out["stored"] is stored, out


@pytest.mark.parametrize("script,args", [(s, a) for s, a, _ in STORED if s != "todo_write.py"],
                         ids=lambda v: " ".join(v) if isinstance(v, list) else None)
def test_a_dry_run_never_says_stored(people, script, args):
    before = {p: p.read_bytes() for p in (people / "data").rglob("*.*")}
    out, code = run(people, script, "--dry-run", *args)
    assert code == 0 and out["stored"] is False, out
    assert {p: p.read_bytes() for p in (people / "data").rglob("*.*")} == before


def test_personal_todo_add_says_stored(tmp_path, monkeypatch, capsys):
    sys.path.insert(0, str(TOOLS))
    import personal_todo_write as ptw
    p = tmp_path / "personal-todos.md"
    p.write_text("# T\n\n## Active\n\n| Task | Priority | Due | Status | Notes |\n"
                 "| --- | --- | --- | --- | --- |\n\n## Done\n\n| Task | Completed | Notes |\n"
                 "| --- | --- | --- |\n", encoding="utf-8")
    ptw.cmd_add(["water the plants"], p)
    assert json.loads(capsys.readouterr().out)["stored"] is True


@pytest.mark.parametrize("script,name", [("todo_write.py", "job-todos.md"),
                                         ("personal_todo_write.py", "personal-todos.md")])
@pytest.mark.parametrize("task,refused", [("-h", True), ("-", True), (" -x", True),
                                          ("call re-check", False)])
def test_a_flag_is_not_stored_as_a_task(root, script, name, task, refused):
    p = root / "data" / name
    p.write_text(FILES["job-todos.md"], encoding="utf-8")
    before = p.read_text(encoding="utf-8")
    where = ["--repo-root", str(root)] if script == "todo_write.py" else ["--file", str(p)]
    r = subprocess.run([sys.executable, str(TOOLS / script), *where, "add", task], cwd=root,
                       capture_output=True, text=True, encoding="utf-8",
                       env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    out = json.loads(r.stdout)
    assert (out["status"] == "error" and r.returncode == 1 and "Usage" in out["message"]) is refused, out
    assert (p.read_text(encoding="utf-8") == before) is refused


@pytest.mark.parametrize("module,call", [
    ("pipe_write", ["add", "Hooli", "PM"]),
    ("pipe_write", ["note", "Northwind", "--append", "asks for five years"]),
    ("networking_write", ["add", "Robin Example"]),
    ("networking_write", [*LOG, "--summary", "met again"]),
    ("person_write", ["create", "Robin Example"]),
    ("person_write", ["add-entry", "casey-known", "--section", "owed", "--text", "a memo"]),
    ("act_apply", ["notes-add", "--content", "hello"]),
    ("act_apply", ["notes-add", "--content", "hello", "--company-slug", "acme"]),
    ("act_apply", ["company-note-add", "acme", "--content", "hello"]),
    ("todo_write", ["add", "call the dentist"]),
], ids=lambda v: " ".join(v) if isinstance(v, list) else None)
def test_stored_is_read_back_from_the_file(people, module, call):
    """With a write that silently does nothing, the result does not say stored."""
    code = (f"import sys; sys.path.insert(0, {str(TOOLS)!r}); import {module} as m; "
            "m.write_atomic = lambda *a, **k: None; "
            "setattr(m, 'write_atomic_or_exit', lambda *a, **k: None); m.main()")
    r = subprocess.run([sys.executable, "-c", code, "--repo-root", str(people), *call],
                       capture_output=True, text=True, encoding="utf-8", cwd=people,
                       env={**os.environ, "PYTHONIOENCODING": "utf-8",
                            "DRAFT_CAPTURE_DIR": str(people / "captures")})
    assert json.loads(r.stdout.strip().splitlines()[-1]).get("stored") is not True, r.stdout + r.stderr


# --- a repeated log with no message --------------------------------------------------------

@pytest.mark.parametrize("second,entries", [
    (["--summary", "met", "--content", "one\ntwo"], 1),
    (["--summary", "met", "--content", "one\nthree"], 2),
    (["--summary", "met"], 2),
    (["--summary", "met them", "--content", "one\ntwo"], 2),
    (["--summary", "met", "--content", "one\ntwo", "--date", "2026-02-02"], 2),
], ids=["same", "other-text", "no-text", "other-summary", "other-date-named"])
def test_the_same_capture_is_logged_once(root, second, entries):
    first = [*LOG, "--summary", "met", "--content", "one\ntwo"]
    assert run(root, "networking_write.py", *first)[0]["stored"] is True
    before = data(root, "networking.md")
    out, code = run(root, "networking_write.py", *LOG, *second)
    assert code == 0 and out["stored"] is True, out
    assert data(root, "networking.md").count("\n#### ") == entries
    assert (data(root, "networking.md") == before) == (entries == 1)
    assert out.get("already_logged", False) is (entries == 1)


def test_the_same_text_on_two_days_is_kept_twice(root):
    args = [*LOG, "--summary", "sent a connect request", "--content", "hi"]
    run(root, "networking_write.py", *args, "--date", "2026-02-02")
    run(root, "networking_write.py", *args)
    assert data(root, "networking.md").count("\n#### ") == 2


@pytest.mark.parametrize("name", ["Jordan Sample", "Robin Example"], ids=["known", "new"])
def test_a_repeated_contact_add_stores_its_text_once(root, name):
    args = ["contact-add", name, "--role", "CFO", "--content", "hello there", "--source-file", "c.md"]
    for _ in range(2):
        out, code = run(root, "act_apply.py", *args)
        assert code == 0 and out["stored"] is True, out
    text = data(root, "networking.md")
    assert text.count("> hello there") == 1
    # The role that the known row does not hold is named in the entry, not dropped.
    assert ("the capture names the role CFO" in text) == (name == "Jordan Sample")


# --- a link on an existing pipeline row ----------------------------------------------------

@pytest.mark.parametrize("args,company,notes,url", [
    (["Initech", "--url", "https://example.com/i"], "Initech", "—", "https://example.com/i"),
    (["Umbrella", "--url", "https://example.com/u"], "Umbrella", "—", "https://example.com/u"),
    (["Northwind", "--url", "https://example.com/b"], "Northwind",
     "via referral https://example.com/b", "https://example.com/a"),
    (["Northwind", "--url", "https://example.com/a"], "Northwind", "via referral", "https://example.com/a"),
    (["Northwind", "--url", "https://example.com/"], "Northwind",
     "via referral https://example.com/", "https://example.com/a"),
    (["Initech", "--append", "new", "--url", "https://example.com/i"], "Initech", "new",
     "https://example.com/i"),
], ids=["empty-cell", "archived", "other-link", "same-link", "start-of-the-link", "with-a-note"])
def test_note_adds_a_link_and_leaves_stage_and_date(root, args, company, notes, url):
    before = row(root, company)
    out, code = run(root, "pipe_write.py", "note", *args)
    after = row(root, company)
    assert code == 0 and out["stored"] is True, out
    assert after == [*before[:6], notes, url]


@pytest.mark.parametrize("args", [[], ["--append", " "], ["--url", " "], ["--url", "—"]])
def test_note_with_nothing_to_add_is_refused(root, args):
    out, code = run(root, "pipe_write.py", "note", "Initech", *args)
    assert code == 1 and out["code"] == "empty_note"
    assert data(root, "job-pipeline.md") == PIPELINE


def test_a_known_job_with_a_new_link_and_note_is_stored_by_act(root):
    args = ["pipeline-add", "Northwind", "--role", "CoS", "--url", "https://example.com/b",
            "--notes", "asks for five years"]
    for _ in range(2):
        out, code = run(root, "act_apply.py", *args)
        assert code == 0 and out["stored"] is True, out
    cells = row(root, "Northwind")
    assert cells[2:4] == ["Applied", "2026-01-02"] and cells[7] == "https://example.com/a"
    assert cells[6] == "via referral asks for five years https://example.com/b"


def test_a_known_job_whose_row_refuses_the_note_is_an_error(root):
    p = root / "data/job-pipeline.md"
    broken = PIPELINE.replace("via referral |", "via | referral |")   # an unescaped pipe: 9 cells
    p.write_text(broken, encoding="utf-8")
    out, code = run(root, "act_apply.py", "pipeline-add", "Northwind", "--role", "CoS",
                    "--notes", "asks for five years")
    assert code == 1 and out["status"] == "error" and out["code"] == "malformed_row", out
    assert out.get("stored") is not True
    assert p.read_text(encoding="utf-8") == broken
