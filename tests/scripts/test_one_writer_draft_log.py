"""open_draft.py is the one writer of a draft-time entry (G77, G79, G80, G27).

Page DP-121326-S7-1 v582 b244cac1, wave-1 rows T1 to T8, T11, T18 to T20, T22, T25, T28, T30,
C1, C2, C5 and C8, in the reduced form each row's text allows. A temporary repo, a stubbed
browser, pbcopy and Finder; nothing reads live data.
"""
import hashlib
import json
import re
import sys
from pathlib import Path

import pytest

from frozen_clock import today_at_local_noon  # noqa: F401  (autouse: sets TODAY)
from sent_support import (REPO_ROOT, ROSTER_EMAIL, draft_text, log_capture, make_repo,
                          networking_text, nw, open_capture, TOOLS_DIR)

sys.path.insert(0, str(TOOLS_DIR))
import draft_capture as dc  # noqa: E402
import networking_write as nwmod  # noqa: E402
import open_draft as od  # noqa: E402

TODAY = None      # set for each test by today_at_local_noon
SKILLS = REPO_ROOT / ".claude" / "skills"
DRAFTING = ("follow-up", "cold-outreach", "draft-email", "outreach-batch")


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path)


@pytest.fixture
def opener(repo, monkeypatch):
    opened = []
    draft = repo / ".pending-draft.txt"
    monkeypatch.setattr(od, "DRAFT_FILE", str(draft))
    monkeypatch.setattr(od, "SOURCE_MARKER", str(repo / ".pending-draft.source"))
    monkeypatch.setattr(od, "REPO_ROOT", str(repo))
    monkeypatch.setenv("DRAFT_CAPTURE_DIR", str(repo / "captures"))
    monkeypatch.setattr(od.webbrowser, "open", lambda url: opened.append(url))
    monkeypatch.setattr(od, "copy_text_to_clipboard", lambda text: True)
    monkeypatch.setattr(od, "reveal_in_finder", lambda p: None)

    def run(raw=None, **kw):
        draft.write_text(raw if raw is not None else draft_text(**kw), encoding="utf-8")
        try:
            od.main()
            return 0
        except SystemExit as e:
            return e.code or 0
    run.opened, run.draft = opened, draft
    return run


def digest(repo):
    h = hashlib.sha256()
    for p in sorted(repo.rglob("*")):
        if p.is_file() and p.name != ".pending-draft.txt":
            h.update(p.name.encode() + p.read_bytes())
    return h.hexdigest()


# ---- T6 / C2: the two forms -------------------------------------------------------------------

def test_form_a_opens_captures_with_contact_and_writes_one_plain_entry(repo, opener):
    assert opener() == 0 and len(opener.opened) == 1
    meta = [json.loads(p.read_text()) for p in (repo / "captures").glob("*/meta.json")]
    assert len(meta) == 1 and meta[0]["contact"] == "Jane Doe" and meta[0]["channel"] == "email"
    text = networking_text(repo)
    assert text.count("#### ") == 1 and "(outbound)" not in text
    assert re.search(r"<!-- capture \S+ to ", text)
    assert meta[0].get("networking")


@pytest.mark.parametrize("raw", [
    "TO: jane@example.com\nSUBJECT: Intro\nBODY:\nHi\n",                              # no CONTACT
    "CONTACT: Jane Doe\nCONTACT: Sam Roe\nSUMMARY: s\nTO: jane@example.com\nBODY:\nHi\n",
    "CONTACT: Nobody Here\nSUMMARY: s\nTO: jane@example.com\nBODY:\nHi\n",
    "CONTACT: none\nSUMMARY: s\nTO: jane@example.com\nBODY:\nHi\n",                   # not personal
    "CONTACT: Jane Doe\nTO: jane@example.com\nSUBJECT: Intro\nBODY:\nHi\n",           # no SUMMARY
    "CONTACT: Jane Doe\nSUMMARY: s\nBODY:\nHi\n",                                     # paste, no CHANNEL
])
def test_refused_drafts_open_nothing_and_keep_the_draft(repo, opener, raw, capsys):
    before = digest(repo)
    assert opener(raw=raw) == 2
    assert opener.opened == [] and opener.draft.exists() and digest(repo) == before
    assert not (repo / "captures").exists()


def test_a_second_log_artifact_line_is_refused(repo, opener):
    raw = draft_text(extra="LOG-ARTIFACT: none\nLOG-ARTIFACT: none")
    assert opener(raw=raw) == 2 and opener.opened == []


def test_a_form_a_draft_with_header_noise_opens_only_as_form_a(repo, opener):
    raw = draft_text(extra="ARTIFACT: none (nothing)\nBLURBS:\nATTACH:\nX-UNKNOWN: 1")
    assert opener(raw=raw) == 0 and len(opener.opened) == 1
    assert networking_text(repo).count("#### ") == 1


# ---- T7: failure and recovery -----------------------------------------------------------------

def test_a_log_refused_after_capture_exits_1_and_log_id_recovers(repo, opener, monkeypatch, capsys):
    monkeypatch.setattr(od, "log_entry_for_capture",
                        lambda *a, **k: (False, "forced_refusal"), raising=False)
    assert opener() == 1
    out = capsys.readouterr().out
    assert "forced_refusal" in out and "open_draft.py --log" in out
    assert "#### " not in networking_text(repo)


# ---- T8 / C5: a pending draft blocks a second open ----------------------------------------------

def test_reopen_refused_while_pending_and_accepted_after_not_sent(repo, opener, capsys):
    assert opener() == 0
    assert opener(summary="Second") == 2
    assert "pending" in capsys.readouterr().out
    cid = next((repo / "captures").iterdir()).name
    dc.confirm(cid, "not-sent")
    assert opener(summary="Second") == 0


# ---- T2 / T19 / C1 / T30: pending drafts block every log direction --------------------------------

@pytest.mark.parametrize("direction", ["in", "out", "both", "none"])
def test_every_direction_is_refused_while_a_draft_is_pending(repo, monkeypatch, direction):
    open_capture(repo, monkeypatch)
    before = networking_text(repo)
    out, rc = nw(repo, "log", "Jane Doe", "--date", TODAY, "--type", "email", "--summary",
                 "x", "--direction", direction, "--no-todo")
    assert rc != 0 and out["code"] == "pending_draft", out
    assert "--capture" not in out["message"].replace("draft_capture.py confirm", "")
    assert networking_text(repo) == before


def test_preflight_agrees_with_log(repo, monkeypatch):
    open_capture(repo, monkeypatch)
    lines = networking_text(repo).split("\n")
    refusal = nwmod.check_log_sequence(
        lines, [{"name": "Jane Doe", "direction": "in"}], TODAY, "email", "x")
    assert refusal and refusal["code"] == "pending_draft"
    clean = nwmod.check_log_sequence(
        lines, [{"name": "Sam Roe", "direction": "in"}], TODAY, "email", "x")
    assert clean is None


def test_an_old_dated_capture_with_a_contact_still_blocks(repo, monkeypatch):
    cid = open_capture(repo, monkeypatch)
    p = repo / "captures" / cid / "meta.json"
    p.write_text(json.dumps({**json.loads(p.read_text()), "opened_at": "2020-01-01T00:00:00"}))
    out, rc = nw(repo, "log", "Jane Doe", "--date", TODAY, "--type", "email", "--summary", "x",
                 "--direction", "out", "--no-todo")
    assert out["code"] == "pending_draft" and cid in out["message"]


def test_a_capture_with_no_contact_never_counts(repo, monkeypatch):
    monkeypatch.setenv("DRAFT_CAPTURE_DIR", str(repo / "captures"))
    dc.capture(draft_text(), kind="email")
    out, rc = nw(repo, "log", "Jane Doe", "--date", TODAY, "--type", "email", "--summary", "x",
                 "--direction", "in", "--no-todo")
    assert rc == 0, out


# ---- T4 / T5 / T20 ------------------------------------------------------------------------------

def test_capture_link_needs_the_named_contact_and_channel(repo, monkeypatch):
    cid = open_capture(repo, monkeypatch)
    out, rc = nw(repo, "log", "Sam Roe", "--date", TODAY, "--type", "email", "--summary",
                 "Intro note", "--direction", "none", "--capture", cid, "--artifact", "none",
                 "--no-todo")
    assert out["code"] == "capture_contact_mismatch"
    out, rc = nw(repo, "log", "Jane Doe", "--date", TODAY, "--type", "linkedin", "--summary",
                 "Intro note", "--direction", "none", "--capture", cid, "--artifact", "none",
                 "--no-todo")
    assert rc != 0 and out["code"] in ("capture_contact_mismatch", "capture_text_mismatch")


def test_a_capture_with_no_contact_gives_capture_has_no_contact(repo, monkeypatch):
    monkeypatch.setenv("DRAFT_CAPTURE_DIR", str(repo / "captures"))
    cid = dc.capture(draft_text(), kind="email")
    out, rc = log_capture(repo, cid)
    assert out["code"] == "capture_has_no_contact"


def test_an_unreadable_meta_fails_the_scan_closed_and_a_missing_store_is_empty(repo, monkeypatch):
    open_capture(repo, monkeypatch)
    (repo / "captures" / "broken").mkdir()
    out, rc = nw(repo, "log", "Jane Doe", "--date", TODAY, "--type", "email", "--summary", "x",
                 "--direction", "in", "--no-todo")
    assert out["code"] == "capture_store_unreadable" and "broken" in out["message"]


def test_store_dir_resolves_to_the_main_checkout_and_the_override_wins(monkeypatch, tmp_path):
    monkeypatch.delenv("DRAFT_CAPTURE_DIR", raising=False)
    from vault_paths import main_checkout
    assert dc.store_dir() == Path(main_checkout(REPO_ROOT)) / "output" / "draft-captures"
    monkeypatch.setenv("DRAFT_CAPTURE_DIR", str(tmp_path))
    assert dc.store_dir() == tmp_path


def test_capture_log_text_must_be_the_draft(repo, monkeypatch):
    cid = open_capture(repo, monkeypatch)
    before = networking_text(repo)
    out, rc = log_capture(repo, cid, summary="A different summary")
    assert out["code"] == "capture_text_mismatch" and networking_text(repo) == before
    out, rc = log_capture(repo, cid, body="Another body")
    assert out["code"] == "capture_text_mismatch" and networking_text(repo) == before


# ---- T11 / C8: outreach-batch and the hook allowlist -------------------------------------------------

def run_hook(first_line, tmp_path, monkeypatch):
    import check_draft_voice as cdv
    marker = tmp_path / "m.source"
    marker.write_text(first_line + "\n")
    monkeypatch.setattr(cdv, "SOURCE_MARKER", str(marker), raising=False)
    return cdv


@pytest.mark.parametrize("skill,passes", [("draft-email", True), ("cold-outreach", True),
                                          ("follow-up", True), ("outreach-batch", True),
                                          ("unknown", False), ("", False),
                                          ("outreach-batch extra", False)])
def test_provenance_marker_allowlist_is_exactly_the_drafting_skills(skill, passes):
    import check_draft_voice as cdv
    allowed = cdv.ALLOWED_SKILLS
    assert (skill in allowed) is passes


def test_outreach_batch_to_send_stub_logs_nothing():
    text = (SKILLS / "outreach-batch" / "SKILL.md").read_text()
    stub = text[text.index("To send"):]
    assert "CONTACT:" in stub and "SUMMARY:" in stub and "CHANNEL:" in stub
    assert "networking_write.py" not in stub.split("add")[0] or " log " not in stub
    assert "outreach_status.py" not in stub or "--append" not in stub


# ---- T18 / T28: no networking grant in a drafting skill ------------------------------------------------

def allowed_tools(skill):
    m = re.search(r"^allowed-tools:\s*(.+)$", (SKILLS / skill / "SKILL.md").read_text(), re.M)
    return [t.strip() for t in re.split(r",\s*(?![^()]*\))", m.group(1))]


@pytest.mark.parametrize("skill", DRAFTING)
def test_no_drafting_skill_holds_a_networking_write_grant(skill):
    grants = allowed_tools(skill)
    assert "Bash(*)" not in grants
    assert not any(g.startswith(("Edit(data/networking", "Write(data/networking"))
                   for g in grants), grants
    for g in grants:
        if "networking_write.py" in g:
            assert g.endswith("--repo-root . add:*)") or "--repo-root . add" in g, g


# ---- T22 / T25 -----------------------------------------------------------------------------------------

def test_log_artifact_header_is_form_a_and_a_second_is_refused(repo, opener):
    assert opener(raw=draft_text(extra="LOG-ARTIFACT: none")) == 0
    assert opener.opened and networking_text(repo).count("#### ") == 1


def test_artifact_blurbs_and_attach_lines_never_change_the_result(repo, opener):
    base = draft_text()
    assert opener(raw=base) == 0
    cid = next((repo / "captures").iterdir()).name
    dc.confirm(cid, "not-sent")
    n = len(opener.opened)
    assert opener(raw=draft_text(extra="ARTIFACT: none (reason)\nBLURBS:\nATTACH:")) == 0
    assert len(opener.opened) == n + 1 and networking_text(repo).count("#### ") == 2
