"""open_draft.py refuses a draft whose blurbs did not pass role_brief.py.

The contract: a draft to an address in the introducers list opens only when it names a
blurb file (BLURBS:), that file passes check --send, and each blurb is in the body as
written. A refused draft opens nothing and is not consumed. Fixtures are synthetic.
"""
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))

import open_draft as od  # noqa: E402

FILLER = " ".join(["Filler sentence about nothing in particular."] * 6)
INTRODUCER = "agent@introducer.example"
BLURB = "I'm looking at implementation work because it uses everything I've done."


@pytest.fixture
def root(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "tools").mkdir()
    (tmp_path / "data/networking.md").write_text(
        "### Jordan Lee — Acme AI\n\n#### 2026-11-20 | email (outbound) | x\n\n"
        f"> {BLURB} {FILLER}\n", encoding="utf-8")
    (tmp_path / "tools/.pii-denylist.txt").write_text("Northwind\n", encoding="utf-8")
    return tmp_path


def blurbs(root, *lines, name="blurbs.md"):
    p = root / name
    p.write_text("## 1. Deployment\n\n" + "\n".join("> " + ln for ln in lines) + "\n", encoding="utf-8")
    return p


def gate(root, to, paths, body):
    return od.blurb_gate(to, "", [str(p) for p in paths], body, root=str(root), introducers={INTRODUCER})


def test_an_introducer_draft_with_passing_blurbs_in_the_body_is_clear(root):
    p = blurbs(root, BLURB)
    assert gate(root, f"Agent <{INTRODUCER}>", [p], f"Here is the blurb:\n\n{BLURB}\n") == []


def test_an_introducer_draft_with_no_blurbs_line_is_refused(root):
    assert gate(root, INTRODUCER, [], "Hi there") != []


def test_the_introducer_match_ignores_case_and_reads_cc(root):
    problems = od.blurb_gate("someone@else.example", INTRODUCER.upper(), [], "x",
                             root=str(root), introducers={INTRODUCER})
    assert problems


def test_other_recipients_need_no_blurbs(root):
    assert gate(root, "friend@else.example", [], "Hi") == []


def test_a_blurb_that_fails_check_send_is_refused(root):
    p = blurbs(root, "[EDIT, new wording:] I'd like to help with short projects.")
    assert gate(root, INTRODUCER, [p], "I'd like to help with short projects.") != []


def test_a_passing_blurb_missing_from_the_body_is_refused(root):
    p = blurbs(root, BLURB)
    problems = gate(root, INTRODUCER, [p], "A body that says something else.")
    assert any("not in the email body" in x for x in problems)


def test_a_blurbs_line_is_checked_for_any_recipient(root):
    p = blurbs(root, "A sentence nobody ever sent.")
    assert gate(root, "friend@else.example", [p], "A sentence nobody ever sent.") != []


def test_a_missing_blurb_file_is_refused(root):
    assert gate(root, INTRODUCER, [root / "nope.md"], BLURB) != []


def test_parse_blurb_lines_reads_headers_only(tmp_path):
    d = tmp_path / "draft.txt"
    d.write_text("TO: a@b.example\nBLURBS: output/x/blurbs.md\nBLURBS:\nSUBJECT: s\nBODY:\nBLURBS: not a header\n",
                 encoding="utf-8")
    assert od.parse_blurb_lines(str(d)) == ["output/x/blurbs.md"]


def test_introducer_addresses_reads_the_file(tmp_path):
    f = tmp_path / "introducers.txt"
    f.write_text("# who forwards blurbs\nAgent@Introducer.example\n\n", encoding="utf-8")
    assert od.introducer_addresses(str(f)) == {INTRODUCER}
    assert od.introducer_addresses(str(tmp_path / "missing.txt")) == set()


def test_main_refuses_opens_nothing_and_keeps_the_draft(root, tmp_path, monkeypatch, capsys):
    draft = tmp_path / ".pending-draft.txt"
    draft.write_text(f"TO: {INTRODUCER}\nSUBJECT: Hello\nBODY:\nHi\n", encoding="utf-8")
    intro = tmp_path / "introducers.txt"
    intro.write_text(INTRODUCER + "\n", encoding="utf-8")
    monkeypatch.setattr(od, "DRAFT_FILE", str(draft))
    monkeypatch.setattr(od, "INTRODUCERS_FILE", str(intro))
    opened = []
    monkeypatch.setattr(od.webbrowser, "open", opened.append)
    monkeypatch.setattr(od, "classify", lambda path, to, cc, subject: {
        "form": "B", "contact": None, "channel": "email", "stored_to": None,
        "mode": od.draft_mode(to, cc, subject)})  # these tests check the open modes, not the forms
    monkeypatch.setattr(od, "record_draft", lambda *a, **k: opened.append("recorded"))
    with pytest.raises(SystemExit) as e:
        od.main()
    assert e.value.code == 2
    assert opened == [] and draft.exists()
    out = capsys.readouterr().out
    assert "Nothing was opened" in out and "BLURBS: line" in out
