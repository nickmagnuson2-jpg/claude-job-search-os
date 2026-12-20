"""tools/jd_diff.py: title, metadata and body compared separately, across capture formats.

Tables, one row per spelling of each input class (/verify 0c). Fixtures are generic placeholder
postings (public repo); the real-data run is recorded in the landing description.
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import jd_diff  # noqa: E402

BODY = ("Acme builds widgets for large companies. We're hiring Widget Leads to run "
        "deployments. You will own outcomes.")


# --- metadata line spellings: (line, expected (key, value) pairs) ----------------------------
META_ROWS = [
    ("- url: https://example.com/job/1", [("url", "https://example.com/job/1")]),
    ("url: https://example.com/job/1", [("url", "https://example.com/job/1")]),
    ("url https://example.com/job/1", [("url", "https://example.com/job/1")]),
    ("published 2026-01-01T00:00:00Z", [("published", "2026-01-01T00:00:00Z")]),
    ("Last updated: 2026-01-01", [("last_updated", "2026-01-01")]),
    ("Captured by S1 (session-x) on 2026-01-01.", [("captured_by", "S1 (session-x) on 2026-01-01.")]),
    ("Source: https://example.com/job/1", [("source", "https://example.com/job/1")]),
    ("Fetched by: tools/ats_board.py ashby acme --json (pay $1-$2)",
     [("fetched_by", "tools/ats_board.py ashby acme --json (pay $1-$2)")]),
    ("- **URL:** https://example.com/job/1", [("url", "https://example.com/job/1")]),
    ("**Salary:** $1 - $2", [("salary", "$1 - $2")]),
    ("- **Location:** Springfield · **Type:** Full-time",
     [("location", "Springfield"), ("type", "Full-time")]),
    ("* live_method: tools/ats_board.py", [("live_method", "tools/ats_board.py")]),
    # capture header keys real captures write with a colon (Q155: the colon rule is limited to these)
    ("Company: Acme", [("company", "Acme")]),
    ("- Apply: https://example.com/job/1/application", [("apply", "https://example.com/job/1/application")]),
    ("Apply URL: https://example.com/job/1/application",
     [("apply_url", "https://example.com/job/1/application")]),
    ("Posting URL: https://example.com/job/1", [("posting_url", "https://example.com/job/1")]),
    ("Compensation: $1 - $2 base", [("compensation", "$1 - $2 base")]),
    ("- Comp: $1 - $2", [("comp", "$1 - $2")]),
    ("Found via: a newsletter", [("found_via", "a newsletter")]),
    ("Captured: 2026-01-05 by curl", [("captured", "2026-01-05 by curl")]),
    ("- Fetched: 2026-01-01 via tools/ats_board.py", [("fetched", "2026-01-01 via tools/ats_board.py")]),
    ("Department: Sales", [("department", "Sales")]),
    ("Employment type: Full-time", [("employment_type", "Full-time")]),
    ("LOCATION: Springfield", [("location", "Springfield")]),
]


@pytest.mark.parametrize("line,want", META_ROWS)
def test_metadata_spellings(line, want):
    assert jd_diff._meta_pairs(line) == want


@pytest.mark.parametrize("line", [
    "Acme builds widgets for large companies.",
    "You will own outcomes, end to end, with the team.",
    "- Count widgets and label the shelves.",
    "https://example.com/job/1",
    # a "Word: text" body line is not metadata (Q155, 2729.F1): only capture keys are
    "Responsibilities: own the rollout end to end.",
    "- Responsibilities: own the rollout.",
    "About Acme: we build widgets for large companies.",
    "About the team: six people in Springfield.",
    "Note: this role is hybrid.",
    "What you'll do: run deployments.",
])
def test_not_metadata(line):
    assert jd_diff._meta_pairs(line) is None


@pytest.mark.parametrize("first", [
    "Responsibilities: own the rollout end to end.",
    "About Acme: we build widgets for large companies.",
])
def test_word_colon_first_body_line_stays_in_body(first):
    """2729.F1's repro: after the capture header, a "Word: text" first body line was read as
    metadata, so a change to it was counted outside the body."""
    head = "# Widget Lead\n\nLast updated: 2026-01-01\nSource: https://example.com/job/1\n\n"
    parsed = jd_diff.parse(head + first + "\n\n" + BODY)
    assert set(parsed["meta"]) == {"last_updated", "source"}
    assert parsed["body"][0] == first
    assert len(parsed["body"]) == 1 + len(jd_diff.parse(BODY)["body"])


# --- front matter: every key: value line inside a leading --- block is metadata, any key ------
FRONT_ROWS = [
    ("---\nsubject: Acme posting\ntone: plain\n---\n", {"subject", "tone"}),
    ("---\nsubject: Acme\n---\n\n# Widget Lead\n\nLast updated: 2026-01-01\n", {"subject", "last_updated"}),
    ("\n---\nAudience: hiring team\n---\n", {"audience"}),
    ("---\r\nsubject: Acme\r\n---\r\n", {"subject"}),
    # lines in the block that are not key: value (a blank line, a list item) are skipped
    ("---\nsubject: Acme\n\n- a list item\ntone: plain\n---\n", {"subject", "tone"}),
    # not front matter: a --- rule after a header line, so "subject" is not a colon key; the
    # short line is then read by the bare-line rule as the title, as before this change
    ("Last updated: 2026-01-01\n---\nsubject: Acme\n---\n", {"last_updated", "title"}),
]


@pytest.mark.parametrize("head,keys", FRONT_ROWS)
def test_front_matter_keys_are_metadata(head, keys):
    parsed = jd_diff.parse(head + "\n" + BODY)
    assert set(parsed["meta"]) == keys
    assert parsed["body"][-len(jd_diff.parse(BODY)["body"]):] == jd_diff.parse(BODY)["body"]


def test_unclosed_front_matter_is_not_metadata():
    parsed = jd_diff.parse("---\nsubject: Acme\n\n" + BODY)
    assert "subject" not in parsed["meta"]


# --- body format spellings: each renders to the same sentence list -----------------------------
SAME_BODY = [
    BODY,
    "Acme builds widgets for large\ncompanies. We're hiring Widget Leads to run deployments.\nYou will own outcomes.",
    "**Acme** builds widgets for large companies. We're hiring *Widget Leads* to run "
    "deployments. You will own _outcomes_.",
    "```\n" + BODY + "\n```",
    BODY + "```",
    " \n" + BODY + "\n ",
]


@pytest.mark.parametrize("body", SAME_BODY)
def test_body_format_is_ignored(body):
    assert jd_diff.sentences(body.splitlines()) == jd_diff.sentences(BODY.splitlines())


@pytest.mark.parametrize("bullet", ["- ", " - ", "* ", "+ ", "1. ", "2) ", "• "])
def test_bullet_spellings_strip(bullet):
    assert jd_diff.sentences([bullet + "Run deployments."]) == ["Run deployments."]


@pytest.mark.parametrize("heading", ["# ", "## ", "### ", "   ## "])
def test_heading_is_own_sentence(heading):
    assert jd_diff.sentences([heading + "About the role", "You run it."]) == \
        ["About the role", "You run it."]


def test_sentence_split_count():
    assert len(jd_diff.sentences(BODY.splitlines())) == 3


# --- capture formats: a markdown capture against a fenced ATS capture --------------------------
OLD_MD = f"""Last updated: 2026-01-01

# JD (verbatim): Widget Lead at Acme

Captured by S1 (session-x) on 2026-01-01.

- url: https://example.com/job/1
- live: True
- location: Springfield
- dept: Facilities

---

{BODY}

## What you'll do

- Run deployments.
"""

NEW_FENCED = f"""# Acme, Widget Planner (was Widget Lead) - JD as fetched 2026-01-02

Source: https://example.com/job/1
Fetched by: tools/ats_board.py ashby acme --json --comp (pay $1-$2)

```
Widget Planner
Springfield
dept Facilities / Facilities
url https://example.com/job/1

{BODY.replace("Widget Leads", "Widget Planners")}

What you'll do

 - Run deployments.```
"""


def test_format_change_reports_only_real_changes():
    r = jd_diff.compare(OLD_MD, NEW_FENCED)
    assert r["title"]["changed"]
    assert r["title"]["old"] == "JD (verbatim): Widget Lead at Acme"
    body = r["body"]
    assert [c["new"] for c in body["changed"]] == \
        ["We're hiring Widget Planners to run deployments."]
    assert body["removed"] == [] and body["added"] == []
    assert body["old_total"] == body["new_total"] == 5
    keys = {m["key"]: m for m in r["meta"]}
    assert "pay $1-$2" in keys["fetched_by"]["new"][0]       # pay surfaces in metadata
    assert keys["dept"]["kind"] == "changed"
    assert "location" not in keys                             # bare line read as location
    assert "url" not in keys                                  # same value, two spellings
    assert keys["title"]["kind"] == "only_new"                # bare first line is the title
    assert {"captured_by", "last_updated", "live"} <= {k for k, m in keys.items()
                                                       if m["kind"] == "only_old"}


def test_title_heading_not_in_body():
    r = jd_diff.compare(OLD_MD, NEW_FENCED)
    for side in ("changed", "removed", "added"):
        assert not any("JD as fetched" in json.dumps(x) for x in r["body"][side])


def test_identical_files():
    r = jd_diff.compare(OLD_MD, OLD_MD)
    assert not r["title"]["changed"] and r["meta"] == []
    assert r["body"]["changed"] == r["body"]["removed"] == r["body"]["added"] == []


@pytest.mark.parametrize("old_body,new_body,want", [
    ("A one. B two.", "A one. B two. C three.", (0, 0, 1)),
    ("A one. B two. C three.", "A one. C three.", (0, 1, 0)),
    ("A one. B two.", "A one. B 2.", (1, 0, 0)),
])
def test_body_change_kinds(old_body, new_body, want):
    b = jd_diff.compare("# T\n\n" + old_body, "# T\n\n" + new_body)["body"]
    assert (len(b["changed"]), len(b["removed"]), len(b["added"])) == want


def test_render_sections_and_counts():
    out = jd_diff.render(jd_diff.compare(OLD_MD, NEW_FENCED), "old.md", "new.md")
    assert out.index("## Title heading") < out.index("## Capture metadata") < \
        out.index("## Body sentences")
    assert ("scope: body sentences of OLD old.md | population 5 | included 4 | "
            "excluded: changed 1, removed 0") in out
    assert ("scope: body sentences of NEW new.md | population 5 | included 4 | "
            "excluded: changed 1, added 0") in out


def test_cli_exit_codes(tmp_path):
    a, b = tmp_path / "a.md", tmp_path / "b.md"
    a.write_text(OLD_MD)
    b.write_text(NEW_FENCED)
    tool = str(ROOT / "tools" / "jd_diff.py")
    ok = subprocess.run([sys.executable, tool, str(a), str(b), "--json"],
                        capture_output=True, text=True)
    assert ok.returncode == 0 and json.loads(ok.stdout)["title"]["changed"]
    missing = subprocess.run([sys.executable, tool, str(a), str(tmp_path / "none.md")],
                             capture_output=True, text=True)
    assert missing.returncode == 2 and "cannot read" in missing.stderr


# --- paragraph breaks (mutation survivors of 24a9147f) -----------------------------------------
# A sentence without end punctuation shows where a paragraph closed: a wrongly joined paragraph
# merges it with the next line.
PARA_ROWS = [
    # (lines, sentences)
    (["Line one", "", "Line two"], ["Line one", "Line two"]),            # blank line closes
    (["Line one", "   ", "Line two"], ["Line one", "Line two"]),         # whitespace-only line
    (["Intro text", "- first point"], ["Intro text", "first point"]),    # bullet opens a new one
    (["- one", "- two"], ["one", "two"]),                                # bullet after bullet
    (["Intro text", "## Heading", "After"], ["Intro text", "Heading", "After"]),
    (["Run it", "**", "now."], ["Run it now."]),                         # an empty-after-format line adds nothing
    (["Wrapped line", "continues here."], ["Wrapped line continues here."]),
    (["Last line no stop"], ["Last line no stop"]),                      # the final paragraph is kept
    ([], []),
]


@pytest.mark.parametrize("lines,want", PARA_ROWS)
def test_paragraph_breaks(lines, want):
    assert jd_diff.sentences(lines) == want


# --- render lines ------------------------------------------------------------------------------
def test_render_unchanged_title_line():
    out = jd_diff.render(jd_diff.compare(OLD_MD, OLD_MD), "a.md", "b.md").splitlines()
    title = jd_diff.parse(OLD_MD)["title"]
    assert out[:5] == ["OLD a.md", "NEW b.md", "", "## Title heading", f"unchanged: {title}"]
    assert not [ln for ln in out if ln.startswith("- old:")]
    assert "## Capture metadata (0 key(s) differ)" in out


def test_render_changed_title_and_metadata_lines():
    r = jd_diff.compare("# Old title\nurl: https://a\n\nBody one.", "# New title\nurl: https://b\n\nBody one.")
    out = jd_diff.render(r, "a.md", "b.md").splitlines()
    assert out[4:6] == ["- old: Old title", "+ new: New title"]
    assert not [ln for ln in out if ln.startswith("unchanged:")]
    assert "## Capture metadata (1 key(s) differ)" in out
    assert "url [changed]: old=['https://a'] new=['https://b']" in out


def test_main_text_mode_and_return(tmp_path, capsys):
    a, b = tmp_path / "a.md", tmp_path / "b.md"
    a.write_text(OLD_MD)
    b.write_text(NEW_FENCED)
    assert jd_diff.main([str(a), str(b)]) == 0
    out = capsys.readouterr().out
    assert out.startswith(f"OLD {a}\nNEW {b}\n") and "## Body sentences" in out
    with pytest.raises(json.JSONDecodeError):
        json.loads(out)
    assert jd_diff.main([str(a), str(b), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["title"]["changed"]


# --- 2743.F1 (S8, swarm 121326): the bold form takes only header keys -------------------------
# The bold rule took any **Key:** line, so a bold first body line was dropped from the body. The
# allowed keys are COLON_KEYS plus the 21 bold header spellings measured over 166 saved captures
# on 2026-12-13 (output/swarm-121326/s8-scratch/saved/scripts/bold_meta_keys.py), with any
# trailing parenthetical removed before the lookup.
BOLD_META_ROWS = [
    ("- **Department / Team:** Sales", [("department_/_team", "Sales")]),
    ("**Status:** open", [("status", "open")]),
    ("**Title:** Widget Lead", [("title", "Widget Lead")]),
    ("- **Salary (YC field):** $1 - $2", [("salary", "$1 - $2")]),
    ("- **Hiring manager (YC field):** a placeholder", [("hiring_manager", "a placeholder")]),
    ("**Company (Wellfound panel):** Acme", [("company", "Acme")]),
    ("- **Workplace type:** Remote · **Skill level:** Senior",
     [("workplace_type", "Remote"), ("skill_level", "Senior")]),
    ("**Compensation (posting text):** $1 - $2", [("compensation", "$1 - $2")]),
]


@pytest.mark.parametrize("line,want", BOLD_META_ROWS)
def test_bold_header_keys_stay_metadata(line, want):
    assert jd_diff._meta_pairs(line) == want


@pytest.mark.parametrize("line", [
    "- **Responsibilities:** own the rollout.",
    "**Responsibilities:** own the rollout end to end.",
    "- **What you'll do:** run deployments.",
    "**Skills:** SQL and widgets.",
    "- **Technical fluency:** read the code.",
    "**About Acme:** we build widgets.",
])
def test_bold_body_line_is_not_metadata(line):
    assert jd_diff._meta_pairs(line) is None


@pytest.mark.parametrize("first", [
    "- **Responsibilities:** own the rollout.",
    "**Skills:** SQL and widgets.",
])
def test_bold_first_body_line_stays_in_body(first):
    """2743.F1's repro."""
    head = "# Widget Lead\n\nLast updated: 2026-01-01\n- **Location:** Springfield\n\n"
    parsed = jd_diff.parse(head + first + "\n\n" + BODY)
    assert set(parsed["meta"]) == {"last_updated", "location"}
    assert len(parsed["body"]) == 1 + len(jd_diff.parse(BODY)["body"])


def test_module_imports_count_report_when_loaded_from_another_directory(tmp_path):
    """jd_diff puts its own folder on sys.path (isolated interpreter: no cwd, no PYTHONPATH)."""
    code = ("import importlib.util\n"
            f"spec = importlib.util.spec_from_file_location('jd_probe', {str(ROOT / 'tools/jd_diff.py')!r})\n"
            "m = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(m)\n"
            "print(m.format_line.__module__)\n")
    work = tmp_path / "elsewhere"
    work.mkdir()
    r = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, cwd=work)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "count_report"
