"""role_brief.py: mine the owner's sent words; check a blurb against them.

The contract that matters: a blurb sentence that is not in the owner's own sent words
and not marked as an edit fails the check, and nothing marked as an open edit passes
--send. Fixtures are synthetic (placeholder cast: Jordan Lee, Acme AI, Northwind).
"""
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))

import role_brief as rb  # noqa: E402

FILLER = " ".join(["Filler sentence about nothing in particular."] * 6)

NETWORKING = f"""# Networking

## Interaction Log

### Jordan Lee — Acme AI

#### 2026-11-20 | email (outbound) | Follow-up

> Hi Jordan, I'm looking at implementation work because it uses everything I've done. The part I want is being there when the system launches. {FILLER}

#### 2026-11-18 | email (inbound) | Their note

> I run the biggest deployment team in the world and you should join it.

### Casey Doe — Northwind

#### 2025-01-05 | email (outbound) | Old note

> I'm looking for business operations roles at consumer companies, where I can help a founder directly.
"""

MESSAGES = (
    "FROM,TO,DATE,CONTENT\n"
    "Pat Owner Magnuson,Riley Fox,2026-10-01 10:00:00 UTC,\"I'd love short, well-defined work on a consulting project. Thanks for the note.\"\n"
    "Pat Owner Magnuson,Riley Fox,2026-09-30 10:00:00 UTC,\"I'd love short, well-defined work on a consulting project. The consulting market is busy overall. Thanks again, I loved hearing about your consulting project.\"\n"
    "Riley Fox,Pat Owner Magnuson,2026-10-02 10:00:00 UTC,\"I have a consulting project for an independent contractor.\"\n"
    "Sam Owner Magnuson,Riley Fox,2026-10-03 10:00:00 UTC,\"I am another sender with the same surname and this is my sentence.\"\n"
)
PROFILE = "First Name,Last Name,Headline\nPat Owner,Magnuson,x\n"


def make_repo(tmp_path: Path) -> Path:
    (tmp_path / "data/linkedin-export/2026-12-01").mkdir(parents=True)
    (tmp_path / "data/networking.md").write_text(NETWORKING, encoding="utf-8")
    (tmp_path / "data/linkedin-export/2026-12-01/messages.csv").write_text(MESSAGES, encoding="utf-8")
    (tmp_path / "data/linkedin-export/2026-12-01/Profile.csv").write_text(PROFILE, encoding="utf-8")
    (tmp_path / "deny.txt").write_text("# header\nNorthwind\nAcme AI\n", encoding="utf-8")
    return tmp_path


def blurb(tmp_path: Path, *lines: str) -> Path:
    p = tmp_path / "blurbs.md"
    p.write_text("# Blurbs\n\n## 1. Deployment\n\n" + "\n".join("> " + ln for ln in lines) + "\n\nSources: x\n",
                 encoding="utf-8")
    return p


def run(root, *args, capsys):
    code = rb.main([str(a) for a in args] + [], root=root)
    return code, json.loads(capsys.readouterr().out)


def check(root, path, *extra, capsys):
    return run(root, "check", path, "--denylist", root / "deny.txt", *extra, capsys=capsys)


# ------------------------------------------------------------------ check

def test_verbatim_sentences_pass(tmp_path, capsys):
    root = make_repo(tmp_path)
    p = blurb(root, "I'm looking at implementation work because it uses everything I've done.",
              "The part I want is being there when the system launches.")
    code, out = check(root, p, capsys=capsys)
    assert code == 0 and out["status"] == "ok"
    assert out["blurbs"][0]["counts"]["verbatim"] == 2


def test_a_lowercase_mid_sentence_fragment_counts_as_verbatim(tmp_path, capsys):
    root = make_repo(tmp_path)
    p = blurb(root, "The part I want is being there.")  # truncation of a sent sentence
    code, out = check(root, p, capsys=capsys)
    assert code == 0


def test_a_reworded_sentence_is_unsourced_and_fails(tmp_path, capsys):
    root = make_repo(tmp_path)
    p = blurb(root, "At Acme I spearheaded deployment work that uses everything I've done.")
    code, out = check(root, p, "--allow", "Acme AI", capsys=capsys)
    assert code == 2
    assert out["blurbs"][0]["sentences"][0]["status"] == "unsourced"


def test_the_other_persons_words_are_not_the_owners(tmp_path, capsys):
    root = make_repo(tmp_path)
    p = blurb(root, "I run the biggest deployment team in the world and you should join it.")
    code, out = check(root, p, capsys=capsys)
    assert code == 2


def test_linkedin_rows_sent_by_others_are_not_the_owners(tmp_path, capsys):
    root = make_repo(tmp_path)
    p = blurb(root, "I have a consulting project for an independent contractor.")
    assert check(root, p, capsys=capsys)[0] == 2
    p = blurb(root, "I'd love short, well-defined work on a consulting project.")
    assert check(root, p, capsys=capsys)[0] == 0


def test_a_marked_edit_passes_draft_and_fails_send(tmp_path, capsys):
    root = make_repo(tmp_path)
    p = blurb(root, "The part I want is being there when the system launches.",
              "[EDIT, owner's new wording:] I'd like to help with short projects next quarter.")
    code, out = check(root, p, capsys=capsys)
    assert code == 0 and out["blurbs"][0]["counts"]["pending"] == 1
    code, out = check(root, p, "--send", capsys=capsys)
    assert code == 2 and out["mode"] == "send"


@pytest.mark.parametrize("marker", ["[ASK]", "[OPTIONAL, undecided:]", "[edit]"])
def test_every_marker_kind_blocks_send(tmp_path, capsys, marker):
    root = make_repo(tmp_path)
    p = blurb(root, f"{marker} Something not yet written.")
    assert check(root, p, "--send", capsys=capsys)[0] == 2


def test_an_approved_edit_passes_send(tmp_path, capsys):
    root = make_repo(tmp_path)
    runs = root / "runs.jsonl"
    runs.write_text("not json\n"
                    + json.dumps({"event": "edit-approved", "sentence": "I'd like to help with short projects next quarter."}) + "\n"
                    + json.dumps({"event": "other-event", "sentence": "Something else entirely."}) + "\n",
                    encoding="utf-8")
    p = blurb(root, "I'd like to help with short projects next quarter.")
    code, out = check(root, p, "--send", "--approved", runs, capsys=capsys)
    assert code == 0 and out["blurbs"][0]["counts"]["approved"] == 1
    p = blurb(root, "Something else entirely.")  # a non-approval event does not approve
    assert check(root, p, "--send", "--approved", runs, capsys=capsys)[0] == 2


@pytest.mark.parametrize("text,hit", [
    ("The part I want is being there — while the thing goes live.", "em-dash"),
    ("The part I want is being there at $200 an hour.", "money"),
    ("The part I want is being there for 150K.", "money"),
    ("The part I want is being there as Engagement Manager.", "title"),
    ("The part I want is being there at Northwind.", "name:Northwind"),
])
def test_guardrails_fail_the_blurb(tmp_path, capsys, text, hit):
    root = make_repo(tmp_path)
    code, out = check(root, blurb(root, text), capsys=capsys)
    assert code == 2 and hit in out["blurbs"][0]["guardrail_hits"]


def test_names_inside_a_marker_note_are_not_guardrail_hits(tmp_path, capsys):
    root = make_repo(tmp_path)
    p = blurb(root, "[EDIT, joins a line sent to Northwind:] The part I want is being there.")
    code, out = check(root, p, capsys=capsys)
    assert out["blurbs"][0]["guardrail_hits"] == []


def test_allow_lifts_a_denylisted_name(tmp_path, capsys):
    root = make_repo(tmp_path)
    p = blurb(root, "The part I want is being there at Northwind.")
    code, out = check(root, p, "--allow", "Northwind", capsys=capsys)
    assert "name:Northwind" not in out["blurbs"][0]["guardrail_hits"]


def test_a_transcript_source_contributes_only_the_owners_lines(tmp_path, capsys):
    root = make_repo(tmp_path)
    t = root / "call.md"
    t.write_text("Me: I'm looking for one-off projects in operations.\n"
                 "Them: We bill by the week.\n", encoding="utf-8")
    assert check(root, blurb(root, "I'm looking for one-off projects in operations."),
                 "--source", t, capsys=capsys)[0] == 0
    assert check(root, blurb(root, "We bill by the week."),
                 "--source", t, capsys=capsys)[0] == 2


def test_a_plain_source_file_counts_whole(tmp_path, capsys):
    root = make_repo(tmp_path)
    about = root / "about.md"
    about.write_text("## About\n\nSoftware companies sell to businesses like the ones I've worked in.\n", encoding="utf-8")
    p = blurb(root, "Software companies sell to businesses like the ones I've worked in.")
    assert check(root, p, "--source", about, capsys=capsys)[0] == 0


def test_an_empty_corpus_cannot_pass(tmp_path, capsys):
    (tmp_path / "data").mkdir()
    (tmp_path / "data/networking.md").write_text("# empty\n", encoding="utf-8")
    p = blurb(tmp_path, "Anything at all.")
    code, out = run(tmp_path, "check", p, capsys=capsys)
    assert code == 1 and "corpus" in out["error"]


def test_a_file_with_no_blurbs_cannot_pass(tmp_path, capsys):
    root = make_repo(tmp_path)
    p = root / "empty.md"
    p.write_text("# Nothing here\n\nJust prose.\n", encoding="utf-8")
    assert check(root, p, capsys=capsys)[0] == 1
    assert check(root, root / "missing.md", capsys=capsys)[0] == 1


def test_one_failing_blurb_fails_the_file(tmp_path, capsys):
    root = make_repo(tmp_path)
    p = root / "two.md"
    p.write_text("## A\n\n> The part I want is being there when the system launches.\n\n"
                 "## B\n\n> A sentence nobody ever sent.\n", encoding="utf-8")
    code, out = check(root, p, capsys=capsys)
    assert code == 2 and [b["ok"] for b in out["blurbs"]] == [True, False]


# ------------------------------------------------------------------ mine

def test_mine_returns_first_person_role_sentences_newest_first(tmp_path, capsys):
    root = make_repo(tmp_path)
    code, out = run(root, "mine", "enterprise-deployment", capsys=capsys)
    assert code == 0
    texts = [r["sentence"] for r in out["sentences"]]
    assert texts[0].startswith("Hi Jordan, I'm looking at implementation work")
    assert not any("biggest deployment team" in t for t in texts)  # inbound
    assert out["newest"] == "2026-11-20"


def test_mine_filters_by_role_type_logistics_and_date(tmp_path, capsys):
    root = make_repo(tmp_path)
    _, out = run(root, "mine", "founder-ops", capsys=capsys)
    assert [r["to"] for r in out["sentences"]] == ["Casey Doe"]
    _, out = run(root, "mine", "founder-ops", "--since", "2026-01-01", capsys=capsys)
    assert out["count"] == 0
    _, out = run(root, "mine", "subcontracting", capsys=capsys)
    assert any("short, well-defined work" in r["sentence"] for r in out["sentences"])
    assert not any(r["sentence"].startswith("Thanks") for r in out["sentences"])


def test_mine_rejects_an_unknown_role_type(tmp_path, capsys):
    root = make_repo(tmp_path)
    code, out = run(root, "mine", "astronaut", capsys=capsys)
    assert code == 1 and "role_types" in out


def test_bad_arguments_exit_1_not_0(tmp_path):
    assert rb.main(["check"], root=tmp_path) == 1


def test_mine_drops_non_first_person_and_logistics_and_duplicates(tmp_path, capsys):
    root = make_repo(tmp_path)
    _, out = run(root, "mine", "subcontracting", capsys=capsys)
    texts = [r["sentence"] for r in out["sentences"]]
    assert texts.count("I'd love short, well-defined work on a consulting project.") == 1
    assert not any("consulting market is busy" in t for t in texts)
    assert not any(t.startswith("Thanks again") for t in texts)


def test_mine_works_with_no_networking_file(tmp_path, capsys):
    root = make_repo(tmp_path)
    (root / "data/networking.md").unlink()
    code, out = run(root, "mine", "subcontracting", capsys=capsys)
    assert code == 0 and out["count"] == 1


def test_a_missing_denylist_means_no_name_hits(tmp_path, capsys):
    root = make_repo(tmp_path)
    p = blurb(root, "The part I want is being there when the system launches.")
    code, out = run(root, "check", p, "--denylist", root / "nope.txt", capsys=capsys)
    assert code == 0


def test_a_missing_or_empty_denylist_stops_a_send(tmp_path):
    root = make_repo(tmp_path)
    ok = "The part I want is being there when the system launches."
    p = blurb(root, ok)
    (root / "empty.txt").write_text("# header only\n", encoding="utf-8")
    for name in ("nope.txt", "empty.txt"):
        problems = rb.gate(root, p, ok, root / name)
        assert len(problems) == 1 and "no name list to check against" in problems[0], name


def test_runs_as_a_script(tmp_path):
    import subprocess
    root = make_repo(tmp_path)
    r = subprocess.run([sys.executable, str(REPO / "tools/role_brief.py"), "--repo-root", str(root),
                        "mine", "enterprise-deployment"], capture_output=True, text=True)
    assert r.returncode == 0 and json.loads(r.stdout)["count"] >= 1


def test_a_blurb_file_names_its_own_sources(tmp_path, capsys):
    root = make_repo(tmp_path)
    (root / "about.md").write_text("Software companies sell to businesses like the ones I've worked in.\n", encoding="utf-8")
    p = root / "b.md"
    p.write_text("<!-- role-brief-sources: about.md -->\n## A\n\n> Software companies sell to businesses like the ones I've worked in.\n",
                 encoding="utf-8")
    assert check(root, p, capsys=capsys)[0] == 0
    p.write_text("<!-- role-brief-sources: about.md, gone.md -->\n## A\n\n> Anything.\n", encoding="utf-8")
    code, out = check(root, p, capsys=capsys)
    assert code == 1 and out["missing"]


def test_the_runs_log_beside_the_file_is_read_by_default(tmp_path, capsys):
    root = make_repo(tmp_path)
    (root / "blurb-runs.jsonl").write_text(
        json.dumps({"event": "edit-approved", "sentence": "I'd like to help with short projects next quarter."}) + "\n", encoding="utf-8")
    p = blurb(root, "I'd like to help with short projects next quarter.")
    assert check(root, p, "--send", capsys=capsys)[0] == 0


def test_gate_clear_and_refusals(tmp_path):
    root = make_repo(tmp_path)
    ok = "The part I want is being there when the system launches."
    p = blurb(root, ok)
    assert rb.gate(root, p, f"Hi,\n\n{ok}\n", root / "deny.txt") == []
    assert any("not in the email body" in x for x in rb.gate(root, p, "something else", root / "deny.txt"))
    bad = blurb(root, "[ASK] Who to meet.")
    problems = rb.gate(root, bad, "Who to meet.", root / "deny.txt")
    assert any("pending: [ASK] Who to meet." in x for x in problems)
    assert rb.gate(root, root / "missing.md", ok, root / "deny.txt")


def test_another_sender_with_the_same_surname_is_not_the_owner(tmp_path, capsys):
    root = make_repo(tmp_path)
    p = blurb(root, "I am another sender with the same surname and this is my sentence.")
    assert check(root, p, capsys=capsys)[0] == 2


def test_an_export_with_no_profile_cannot_pass(tmp_path, capsys):
    root = make_repo(tmp_path)
    (root / "data/linkedin-export/2026-12-01/Profile.csv").unlink()
    p = blurb(root, "The part I want is being there when the system launches.")
    code, out = check(root, p, capsys=capsys)
    assert code == 1 and "Profile.csv" in out["error"]
    assert run(root, "mine", "subcontracting", capsys=capsys)[0] == 1


def test_a_profile_with_no_name_cannot_pass(tmp_path, capsys):
    root = make_repo(tmp_path)
    (root / "data/linkedin-export/2026-12-01/Profile.csv").write_text("First Name,Last Name\n,\n", encoding="utf-8")
    code, out = check(root, blurb(root, "Anything."), capsys=capsys)
    assert code == 1 and "First Name" in out["error"]
